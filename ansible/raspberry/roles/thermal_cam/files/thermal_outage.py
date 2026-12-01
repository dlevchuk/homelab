from datetime import datetime, timedelta
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

from outage_slots import outage_ranges

REC_DIR = os.environ.get("THERMAL_REC_DIR", os.path.expanduser("~/thermal_recordings"))

OUTAGE_CACHE = {
    "timestamp": 0,
    "key": "",
    "date": "",
    "failed": False,
    "data": None,
}
OUTAGE_CACHE_LOCK = threading.Lock()
# Serializes real fetches so two tabs/requests can't both hit the paid proxies.
OUTAGE_FETCH_LOCK = threading.Lock()
OUTAGE_CACHE_PATH = os.path.join(REC_DIR, "outage_cache.json")
OUTAGE_FAIL_RETRY_SEC = int(os.environ.get("THERMAL_OUTAGE_FAIL_RETRY", "900"))
GEOCODE_CACHE = {}
GEOCODE_CACHE_LOCK = threading.Lock()


def load_outage_cache():
    try:
        with open(OUTAGE_CACHE_PATH, "r") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("data"):
            with OUTAGE_CACHE_LOCK:
                for k in OUTAGE_CACHE:
                    if k in d:
                        OUTAGE_CACHE[k] = d[k]
            print(f"[Outage] Loaded cache from disk (date={d.get('date')})")
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[Outage] Failed to load cache: {e}")


def save_outage_cache():
    try:
        os.makedirs(REC_DIR, exist_ok=True)
        with OUTAGE_CACHE_LOCK:
            snap = dict(OUTAGE_CACHE)
        tmp_path = f"{OUTAGE_CACHE_PATH}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            with open(tmp_path, "w") as f:
                json.dump(snap, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, OUTAGE_CACHE_PATH)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
    except Exception as e:
        print(f"[Outage] Failed to save cache: {e}")


load_outage_cache()


def get_kyiv_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except Exception:
        try:
            import pytz
            return datetime.now(pytz.timezone("Europe/Kyiv"))
        except Exception:
            from datetime import timezone, timedelta
            return datetime.now(timezone(timedelta(hours=3)))


def reverse_geocode_location(lat, lon):
    key = (round(lat, 3), round(lon, 3))
    with GEOCODE_CACHE_LOCK:
        if key in GEOCODE_CACHE:
            return GEOCODE_CACHE[key]

    loc_name = ""
    display_name = ""
    state_name = ""
    road_name = ""
    house_num = ""
    try:
        geo_url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json&accept-language=uk"
        req = urllib.request.Request(geo_url, headers={"User-Agent": "RaspberryPi-ThermalDashboard/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            addr = data.get("address", {})
            loc_name = (
                addr.get("village")
                or addr.get("town")
                or addr.get("city")
                or addr.get("hamlet")
                or addr.get("municipality")
                or ""
            )
            state_name = addr.get("state", "")
            road_name = addr.get("road", "")
            house_num = addr.get("house_number", "")
            display_name = data.get("display_name", "")
    except Exception as e:
        print(f"[Outage] Geocode error for {lat},{lon}: {e}")

    result = {
        "loc_name": loc_name or "Чернігів",
        "state_name": state_name,
        "road_name": road_name,
        "house_num": house_num,
        "display_name": display_name or f"{lat:.3f}, {lon:.3f}"
    }
    with GEOCODE_CACHE_LOCK:
        GEOCODE_CACHE[key] = result
    return result


def determine_outage_url(lat, lon, custom_target=""):
    if custom_target:
        ct = custom_target.strip()
        if ct.startswith("http://") or ct.startswith("https://"):
            return ct, ct
        sub = "chernigiv"
        if "/" in ct and ct.split("/")[0].lower() in ("chernigiv", "kyiv", "dnipro", "lviv", "sumy", "zhytomyr", "kharkiv"):
            parts = ct.split("/", 1)
            sub = parts[0]
            ct = parts[1]
        url = f"https://{sub}.energy-ua.info/grafik/" + urllib.parse.quote(ct)
        return url, ct

    geo = reverse_geocode_location(lat, lon)
    loc_name = geo["loc_name"]
    state = geo["state_name"]

    region = "chernigiv"
    if "Київ" in state and loc_name != "Славутич":
        region = "kyiv"
    elif "Дніпр" in state:
        region = "dnipro"
    elif "Львів" in state:
        region = "lviv"
    elif "Сум" in state:
        region = "sumy"
    elif "Житомир" in state:
        region = "zhytomyr"
    elif "Харків" in state:
        region = "kharkiv"

    url_path = urllib.parse.quote(loc_name)
    if geo.get("road_name") and geo.get("house_num"):
        url_path += "/" + urllib.parse.quote(geo["road_name"]) + "/" + urllib.parse.quote(geo["house_num"])

    url = f"https://{region}.energy-ua.info/grafik/{url_path}"
    return url, loc_name


def fetch_energy_html(url):
    scraper_key = os.environ.get("SCRAPER_API_KEY", "")
    zenrows_key = os.environ.get("ZENROWS_API_KEY", "")

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "uk,en;q=0.9",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            if "periods_items" in html or "графік" in html.lower() or "відключ" in html.lower():
                return html
    except Exception as e:
        print(f"[Outage] Direct fetch failed for {url}: {e}")

    if scraper_key:
        try:
            proxy_url = f"http://api.scraperapi.com?api_key={scraper_key}&url={urllib.parse.quote(url)}&country_code=ua"
            req = urllib.request.Request(proxy_url, headers=headers)
            with urllib.request.urlopen(req, timeout=35) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[Outage] ScraperAPI error: {e}")

    if zenrows_key:
        try:
            proxy_url = f"https://api.zenrows.com/v1/?apikey={zenrows_key}&url={urllib.parse.quote(url)}&js_render=true&wait_for=.periods_items"
            req = urllib.request.Request(proxy_url, headers=headers)
            with urllib.request.urlopen(req, timeout=45) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[Outage] ZenRows error: {e}")

    return ""


CHERNIHIV_SCHEDULE_URL = (
    "https://raw.githubusercontent.com/yaroslav2901/OE_OUTAGE_DATA"
    "/main/data/Chernihivoblenergo.json"
)
CHERNIHIV_OUTAGE_GROUP = os.environ.get("THERMAL_CHERNIHIV_OUTAGE_GROUP", "").strip()


def fetch_chernihiv_periods(now, group):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = midnight + timedelta(days=1)
    group_key = f"GPV{group}"
    with urllib.request.urlopen(CHERNIHIV_SCHEDULE_URL, timeout=15) as response:
        days = json.load(response)["fact"]["data"]
    slots = days[str(int(midnight.timestamp()))][group_key]
    tomorrow_slots = days.get(str(int(tomorrow.timestamp())), {}).get(group_key)
    periods = [
        ((midnight + timedelta(minutes=30 * start)).strftime("%H:%M"),
         (midnight + timedelta(minutes=30 * end)).strftime("%H:%M"))
        for start, end in outage_ranges(slots)
    ]
    starts_at_midnight = bool(tomorrow_slots and any(start == 0 for start, _ in outage_ranges(tomorrow_slots)))
    return periods, tomorrow.isoformat() if starts_at_midnight else None


def _outage_cache_valid(cache_key, today, now_ts):
    """Caller must hold OUTAGE_CACHE_LOCK."""
    if not OUTAGE_CACHE["data"] or OUTAGE_CACHE["key"] != cache_key:
        return False
    if OUTAGE_CACHE.get("date") != today:
        return False
    needs_refresh = OUTAGE_CACHE.get("failed") or OUTAGE_CACHE["data"].get("url") == CHERNIHIV_SCHEDULE_URL
    if needs_refresh and now_ts - OUTAGE_CACHE["timestamp"] >= OUTAGE_FAIL_RETRY_SEC:
        return False
    return True


def _recompute_outage_status(cached, now):
    """Re-derive active/upcoming/passed from cached periods. No network."""
    data = dict(cached)
    now_naive = now.replace(tzinfo=None)
    periods = []
    for p in data["periods"]:
        start_naive = datetime.combine(now.date(), datetime.strptime(p["start_time"], "%H:%M").time())
        end_naive = datetime.combine(now.date(), datetime.strptime(p["end_time"], "%H:%M").time())
        if end_naive <= start_naive:
            end_naive += timedelta(days=1)
        status = "upcoming"
        delta_min = round((start_naive - now_naive).total_seconds() / 60)
        if start_naive <= now_naive <= end_naive:
            status = "active"
            delta_min = round((end_naive - now_naive).total_seconds() / 60)
        elif end_naive < now_naive:
            status = "passed"
            delta_min = 0

        p_copy = dict(p)
        p_copy["status"] = status
        p_copy["delta_min"] = max(0, delta_min)
        periods.append(p_copy)

    data["periods"] = periods
    data["is_outage_now"] = any(p["status"] == "active" for p in periods)
    data["active_period"] = next((p for p in periods if p["status"] == "active"), None)
    data["next_outage"] = next((p for p in periods if p["status"] == "upcoming"), None)
    next_period = data["next_outage"]
    if data["is_outage_now"]:
        data["next_shutdown_at"] = None
    elif next_period:
        start = datetime.strptime(next_period["start_time"], "%H:%M").time()
        data["next_shutdown_at"] = datetime.combine(now.date(), start, now.tzinfo).isoformat()
    else:
        data["next_shutdown_at"] = data.get("tomorrow_midnight_outage")
    data["now_time"] = now.strftime("%H:%M")
    data["now_hour_fraction"] = round(now.hour + now.minute / 60.0 + now.second / 3600.0, 2)
    return data


def fetch_outage_data(lat, lon, custom_target="", force_refresh=False, *, record_daily=None):
    cache_key = f"v3_{CHERNIHIV_OUTAGE_GROUP}_{round(lat,3)}_{round(lon,3)}_{custom_target}"
    now_ts = time.time()
    now = get_kyiv_now()
    today = now.date().isoformat()

    # Fast path: no fetch lock needed for a cache hit.
    with OUTAGE_CACHE_LOCK:
        if (not force_refresh) and _outage_cache_valid(cache_key, today, now_ts):
            return _recompute_outage_status(OUTAGE_CACHE["data"], now)

    with OUTAGE_FETCH_LOCK:
        # Re-check: another request may have just fetched while we waited.
        with OUTAGE_CACHE_LOCK:
            if (not force_refresh) and _outage_cache_valid(cache_key, today, now_ts):
                return _recompute_outage_status(OUTAGE_CACHE["data"], now)
            # Last good result for the same key/day, to fall back to if the fetch fails.
            prev_good = None
            if (OUTAGE_CACHE["data"] and OUTAGE_CACHE["key"] == cache_key
                    and OUTAGE_CACHE.get("date") == today and not OUTAGE_CACHE.get("failed")):
                prev_good = OUTAGE_CACHE["data"]

        url, loc_name = determine_outage_url(lat, lon, custom_target)
        geo = reverse_geocode_location(lat, lon)
        display_name = geo.get("display_name", "")

        tomorrow_midnight_outage = None
        if CHERNIHIV_OUTAGE_GROUP and urllib.parse.urlsplit(url).hostname == "chernigiv.energy-ua.info":
            url = CHERNIHIV_SCHEDULE_URL
            try:
                span_matches, tomorrow_midnight_outage = fetch_chernihiv_periods(now, CHERNIHIV_OUTAGE_GROUP)
                fetch_ok = True
            except (OSError, KeyError, TypeError, ValueError) as exc:
                print(f"[Outage] Chernihiv JSON unavailable: {exc}", file=sys.stderr)
                span_matches = []
                fetch_ok = False
        else:
            html = fetch_energy_html(url)
            parts = url.split("/grafik/")
            if not html and len(parts) == 2 and "/" in parts[1]:
                simple_url = parts[0] + "/grafik/" + parts[1].split("/")[0]
                html = fetch_energy_html(simple_url)
                if html:
                    url = simple_url
            fetch_ok = bool(html)
            span_matches = re.findall(r"<span>\s*(?:<i></i>)?\s*З\s*<b>(\d{1,2}:\d{2})</b>\s*до\s*<b>(\d{1,2}:\d{2})</b>", html)

        if not fetch_ok and prev_good:
            # Forced refresh failed: keep today's good data, don't overwrite with empty.
            with OUTAGE_CACHE_LOCK:
                OUTAGE_CACHE["timestamp"] = now_ts
            save_outage_cache()
            print("[Outage] Fetch failed, keeping previous good cache")
            return {**_recompute_outage_status(prev_good, now), "refresh_failed": True}

        outages = []

        slots = [False] * 48
        total_minutes = 0

        for start_time, end_time in span_matches:
            start_naive = datetime.combine(now.date(), datetime.strptime(start_time, "%H:%M").time())
            end_naive = datetime.combine(now.date(), datetime.strptime(end_time, "%H:%M").time())
            if end_naive <= start_naive:
                end_naive += timedelta(days=1)

            dur_min = int((end_naive - start_naive).total_seconds() / 60)
            total_minutes += dur_min

            s_h, s_m = int(start_time.split(":")[0]), int(start_time.split(":")[1])
            e_h, e_m = int(end_time.split(":")[0]), int(end_time.split(":")[1])
            s_idx = s_h * 2 + (1 if s_m >= 30 else 0)
            e_idx = e_h * 2 + (1 if e_m >= 30 else 0)
            if e_idx <= s_idx:
                e_idx = 48
            for i in range(s_idx, min(e_idx, 48)):
                slots[i] = True

            outages.append({
                "start_time": start_time,
                "end_time": end_time,
                "duration_min": dur_min,
            })

        base_data = {
            "ok": fetch_ok,
            "refresh_failed": not fetch_ok,
            "tomorrow_midnight_outage": tomorrow_midnight_outage,
            "location": loc_name,
            "display_name": display_name,
            "coords": {"lat": lat, "lon": lon},
            "url": url,
            "periods": outages,
            "slots": slots,
            "total_outage_minutes": total_minutes,
            "updated_at": now.strftime("%H:%M:%S")
        }
        result = _recompute_outage_status(base_data, now)

        with OUTAGE_CACHE_LOCK:
            OUTAGE_CACHE.update(
                timestamp=now_ts,
                key=cache_key,
                date=today,
                failed=not fetch_ok,
                data=result,
            )
        save_outage_cache()

        # A failed fetch must not overwrite a good daily summary with zero outages.
        if not fetch_ok or record_daily is None:
            return result

        # Persist daily outage summary to SQLite
        try:
            record_daily(
                date=today,
                location=loc_name,
                outage_minutes=total_minutes,
                periods_count=len(outages),
            )
        except Exception as _e:
            print(f"[Outage DB] Error: {_e}")

        return result
