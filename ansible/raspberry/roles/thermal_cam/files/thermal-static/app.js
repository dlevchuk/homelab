let healthRequestInFlight = false;
let savedSettings = null;
let settingsLoading = false;

function switchTab(tabName){
  if(tabName === 'outage') tabName = 'weather';
  if(!document.getElementById('tab-' + tabName)) tabName = 'main';
  document.querySelectorAll('.tab-page, .nav-tab-btn').forEach(el => {
    el.classList.toggle('active', el.id === 'tab-' + tabName || el.id === 'tab-btn-' + tabName);
  });
  if(tabName === 'weather'){
    loadOutage();
    loadOutageMonthly();
    loadOutageCalendar();
  } else if(tabName === 'days'){
    updateDayCounters();
    loadMedia();
  } else if(tabName === 'main'){
    loadCharts();
  }
}

const kyivDateTime = new Intl.DateTimeFormat('en-GB', {dateStyle:'short', timeStyle:'short', timeZone:'Europe/Kyiv'});

async function loadBootHistory(){
  if(!document.getElementById('boot-history').open) return;
  const status = document.getElementById('boot-history-status');
  const list = document.getElementById('boot-history-rows');
  status.textContent = 'Loading…';
  try{
    const response = await fetch('/api/boots');
    if(!response.ok) throw new Error();
    const data = await response.json();
    list.replaceChildren(...data.rows.map(boot => {
      const row = document.createElement('li');
      const started = document.createElement('time');
      const when = new Date(boot.started * 1000);
      started.dateTime = when.toISOString();
      started.textContent = kyivDateTime.format(when);
      const duration = document.createElement('span');
      duration.textContent = (boot.current ? 'Current · ' : '') + boot.duration;
      row.append(started, duration);
      return row;
    }));
    status.textContent = data.journal_available
      ? 'Previous durations span the first and last journal entries for each boot.'
      : 'Previous boot records are unavailable.';
  }catch{
    list.replaceChildren();
    status.textContent = 'Could not load boot history.';
  }
}

let outageCalendarMonth;
let outageCalendarRequest = 0;

async function loadOutageCalendar(offset=0){
  if(!outageCalendarMonth){
    const parts = new Intl.DateTimeFormat('en', {year:'numeric', month:'numeric', timeZone:'Europe/Kyiv'})
      .formatToParts(new Date());
    const year = Number(parts.find(part => part.type === 'year').value);
    const month = Number(parts.find(part => part.type === 'month').value);
    outageCalendarMonth = new Date(Date.UTC(year, month - 1, 1));
  }
  const month = outageCalendarMonth;
  month.setUTCMonth(month.getUTCMonth() + offset);
  const key = month.toISOString().slice(0, 7);
  const request = ++outageCalendarRequest;
  const grid = document.getElementById('calendar-days');
  const status = document.getElementById('calendar-status');
  document.getElementById('calendar-month').textContent =
    month.toLocaleDateString('en-GB', {year:'numeric', month:'long', timeZone:'UTC'});
  grid.replaceChildren();
  status.textContent = 'Loading…';
  try{
    const response = await fetch('/api/db/outage_calendar?month=' + encodeURIComponent(key));
    if(!response.ok) throw new Error();
    const data = await response.json();
    if(request !== outageCalendarRequest) return;
    const recorded = new Map(data.rows.map(row => [Number(row.date.slice(-2)), row.outage_minutes]));
    const days = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + 1, 0)).getUTCDate();
    const startColumn = (month.getUTCDay() + 6) % 7 + 1;
    for(let day = 1; day <= days; day++){
      const cell = document.createElement('div');
      const label = document.createElement('span');
      const value = document.createElement('small');
      const minutes = recorded.get(day);
      label.textContent = day;
      value.textContent = minutes === undefined ? '—'
        : minutes % 60 ? Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'm' : minutes / 60 + ' h';
      cell.className = 'calendar-day ' + (minutes === undefined ? 'calendar-missing' : minutes === 0 ? 'calendar-zero' : 'calendar-outage');
      if(minutes > 0) cell.style.setProperty('--strength', Math.min(.9, .25 + minutes / 2160));
      if(day === 1) cell.style.gridColumnStart = startColumn;
      cell.title = minutes === undefined ? 'No data' : minutes + ' min of scheduled outages';
      cell.append(label, value);
      grid.append(cell);
    }
    status.textContent = 'Scheduled outages · Green: 0 h · Grey: no data';
  }catch{
    if(request === outageCalendarRequest) status.textContent = 'Could not load the calendar.';
  }
}

function calendarDuration(start, end){
  let months = (end.getUTCFullYear() - start.getUTCFullYear()) * 12 + end.getUTCMonth() - start.getUTCMonth();
  const anniversary = offset => {
    const year = start.getUTCFullYear();
    const month = start.getUTCMonth() + offset;
    const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    return new Date(Date.UTC(year, month, Math.min(start.getUTCDate(), days)));
  };
  if(anniversary(months) > end) months--;
  return {years: Math.floor(months / 12), months: months % 12, days: (end - anniversary(months)) / 86400000};
}

function updateDayWidget(prefix, startDate, today, emptyHint=''){
  const start = new Date(`${startDate}T00:00:00Z`);
  if(!startDate || Number.isNaN(start.getTime()) || start > today){
    document.getElementById(`${prefix}-days`).textContent = '—';
    document.getElementById(`${prefix}-y`).textContent = '—';
    document.getElementById(`${prefix}-m`).textContent = '—';
    document.getElementById(`${prefix}-d`).textContent = '—';
    document.getElementById(`${prefix}-sub`).textContent = startDate ? 'The date is in the future' : emptyHint;
    return null;
  }
  const days = Math.floor((today - start) / 86400000);
  const duration = calendarDuration(start, today);
  document.getElementById(`${prefix}-days`).textContent = days.toLocaleString('en-GB');
  document.getElementById(`${prefix}-y`).textContent = duration.years;
  document.getElementById(`${prefix}-m`).textContent = duration.months;
  document.getElementById(`${prefix}-d`).textContent = duration.days;
  document.getElementById(`${prefix}-sub`).textContent = `Since ${start.toLocaleDateString('en-GB', {timeZone:'UTC'})}`;
  return days;
}

function nextBirthday(birthday, today){
  const birth = new Date(`${birthday}T00:00:00Z`);
  if(!Number.isFinite(birth.getTime()) || birth > today) return null;
  const month = birth.getUTCMonth();
  const anniversary = year => {
    const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
    return new Date(Date.UTC(year, month, Math.min(birth.getUTCDate(), lastDay)));
  };
  const year = today.getUTCFullYear();
  const thisYear = anniversary(year);
  return thisYear >= today ? thisYear : anniversary(year + 1);
}

function updateDayCounters(){
  const parts = new Intl.DateTimeFormat('en', {year:'numeric', month:'numeric', day:'numeric', timeZone:'Europe/Kyiv'})
    .formatToParts(new Date());
  const part = type => Number(parts.find(item => item.type === type).value);
  const today = new Date(Date.UTC(part('year'), part('month') - 1, part('day')));
  const birthday = savedSettings?.birthday || '';
  updateDayWidget('invasion', '2014-02-19', today);
  const warDays = updateDayWidget('war', '2022-02-24', today);
  const serviceDays = updateDayWidget('srv', savedSettings?.service_start || '', today, 'Set your service start date in Settings');
  document.getElementById('srv-share').textContent = serviceDays !== null && warDays > 0
    ? `${(serviceDays / warDays).toLocaleString('en-GB', {style:'percent', maximumFractionDigits:1})} of the full-scale invasion`
    : '';
  updateDayWidget('birthday', birthday, today, 'Set your birth date in Settings');
  const next = nextBirthday(birthday, today);
  const daysUntil = next === null ? null : (next - today) / 86400000;
  document.getElementById('birthday-until').textContent = daysUntil === null ? '—' : daysUntil.toLocaleString('en-GB');
  document.getElementById('birthday-next-date').textContent = daysUntil === 0 ? 'Today!'
    : next === null ? '' : next.toLocaleDateString('en-GB', {dateStyle:'long', timeZone:'UTC'});
}

function pad(n){return n.toString().padStart(2,'0');}
function tickClock(){
  const d = new Date();
  const s = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  const el = document.getElementById('clock');
  if(el) el.textContent = s;
}
setInterval(tickClock, 1000);
tickClock();

let outageLoading = false;

function formatDelta(minutes){
  if (minutes < 60) return `${Math.round(minutes)} min`;
  const h = (minutes / 60).toFixed(1);
  return `${h} h`;
}

async function loadOutage(force=false){
  if(outageLoading) return;
  outageLoading = true;
  const btn = document.getElementById('btn-refresh-outage');
  if(btn) btn.disabled = true;
  const badge = document.getElementById('outage-updated-badge');
  if(badge && force) badge.textContent = 'Refreshing...';

  try{
    const res = await fetch(`/outage${force ? '?force=1' : ''}`);
    const data = await res.json();
    if(!data.ok){
      const locSub = document.getElementById('outage-location-sub');
      if(locSub) locSub.textContent = data.error || 'Could not fetch data';
      return;
    }

    const locSub = document.getElementById('outage-location-sub');
    if(locSub){
      locSub.textContent = `📍 ${data.location} (${data.display_name || 'based on coordinates'})`;
    }
    if(badge){
      badge.textContent = `Updated: ${data.updated_at || data.now_time}`;
    }
    const nowTimeEl = document.getElementById('outage-now-time');
    if(nowTimeEl) nowTimeEl.textContent = data.now_time;

    const heroBanner = document.getElementById('outage-hero-banner');
    const heroIcon = document.getElementById('outage-hero-icon');
    const heroTitle = document.getElementById('outage-hero-title');
    const heroDesc = document.getElementById('outage-hero-desc');

    if(data.is_outage_now){
      heroBanner.className = 'outage-hero warn';
      heroIcon.textContent = '🔴';
      heroTitle.textContent = 'POWER OUTAGE IN PROGRESS';
      const act = data.active_period;
      heroDesc.textContent = act ? `From ${act.start_time} to ${act.end_time} (${formatDelta(act.duration_min)})` : 'A scheduled outage is in progress';
    } else {
      heroBanner.className = 'outage-hero ok';
      heroIcon.textContent = '🟢';
      heroTitle.textContent = 'POWER ON';
      if(data.next_outage){
        heroDesc.textContent = `Next outage expected at ${data.next_outage.start_time} (in ${formatDelta(data.next_outage.delta_min)})`;
      } else {
        heroDesc.textContent = 'No upcoming outages scheduled';
      }
    }

    const metricNext = document.getElementById('outage-metric-next');
    const metricNextSub = document.getElementById('outage-metric-next-sub');
    if(data.next_outage){
      metricNext.textContent = `in ${formatDelta(data.next_outage.delta_min)}`;
      metricNextSub.textContent = `${data.next_outage.start_time} – ${data.next_outage.end_time}`;
    } else {
      metricNext.textContent = 'None';
      metricNextSub.textContent = 'No more outages today';
    }

    const metricTotal = document.getElementById('outage-metric-total');
    const metricTotalSub = document.getElementById('outage-metric-total-sub');
    metricTotal.textContent = `${(data.total_outage_minutes / 60).toFixed(1)} h`;
    metricTotalSub.textContent = `${data.periods.length} periods today`;

    const sourceLink = document.getElementById('outage-source-link');
    if(sourceLink && data.url){
      sourceLink.href = data.url;
      sourceLink.textContent = `${data.location} ↗`;
    }
    const metricCoords = document.getElementById('outage-metric-coords');
    if(metricCoords && data.coords){
      metricCoords.textContent = `${data.coords.lat}, ${data.coords.lon}`;
    }

    const timelineBar = document.getElementById('outage-timeline-bar');
    if(timelineBar && data.slots){
      timelineBar.innerHTML = data.slots.map((isOff, idx) => {
        const hour = Math.floor(idx / 2);
        const mins = (idx % 2) * 30;
        const timeStr = `${String(hour).padStart(2,'0')}:${String(mins).padStart(2,'0')}`;
        const title = `${timeStr}: ${isOff ? 'Power outage' : 'Power on'}`;
        return `<div class="timeline-slot ${isOff ? 'off' : 'on'}" title="${title}"></div>`;
      }).join('');
    }

    const needle = document.getElementById('outage-timeline-needle');
    if(needle && data.now_hour_fraction !== undefined){
      const pct = Math.max(0, Math.min(100, (data.now_hour_fraction / 24) * 100));
      needle.style.left = `${pct}%`;
    }

    const tbody = document.getElementById('outageTableBody');
    if(tbody){
      if(!data.periods || data.periods.length === 0){
        tbody.innerHTML = '<tr><td colspan="3" style="text-align:center;color:#4caf50;padding:16px">✅ No power outages scheduled</td></tr>';
      } else {
        tbody.innerHTML = data.periods.map(p => {
          let badgeHtml = '';
          if(p.status === 'active'){
            badgeHtml = '<span class="outage-badge active">🔴 Now</span>';
          } else if(p.status === 'upcoming'){
            badgeHtml = `<span class="outage-badge upcoming">⏳ In ${formatDelta(p.delta_min)}</span>`;
          } else {
            badgeHtml = '<span class="outage-badge passed">✓ Ended</span>';
          }
          return `
            <tr>
              <td style="font-family:monospace;font-weight:600;font-size:13px">${p.start_time} – ${p.end_time}</td>
              <td style="color:#aaa">${formatDelta(p.duration_min)}</td>
              <td>${badgeHtml}</td>
            </tr>
          `;
        }).join('');
      }
    }
  }catch(e){
    console.error('Outage load error:', e);
  }finally{
    outageLoading = false;
    if(btn) btn.disabled = false;
  }
}

/* ---------- BME280 charts (vanilla canvas, no external libs: works offline) ---------- */
let chartRangeH = 24;
let chartsLoading = false;
const chartState = {};
const CHART_IDS = ['chart-temp', 'chart-hum', 'chart-pres'];

function setChartRange(h){
  chartRangeH = h;
  document.querySelectorAll('#chart-ranges button').forEach(b=>{
    b.classList.toggle('active', Number(b.dataset.h) === h);
  });
  loadCharts();
}

function fmtChartX(ts, longRange){
  const d = new Date(ts * 1000);
  return longRange ? `${pad(d.getDate())}.${pad(d.getMonth()+1)}` : `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtChartFull(ts){
  const d = new Date(ts * 1000);
  return `${pad(d.getDate())}.${pad(d.getMonth()+1)} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function drawChart(id, pts, opt, hover){
  const cv = document.getElementById(id);
  if(!cv) return;
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  if(!W || !H) return;
  cv.width = Math.round(W * dpr);
  cv.height = Math.round(H * dpr);
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  chartState[id] = {pts, opt, W, H};

  ctx.font = '10px monospace';
  if(!pts.length){
    ctx.fillStyle = '#666';
    ctx.textAlign = 'center';
    ctx.fillText('No data', W / 2, H / 2);
    return;
  }

  const L = 42, R = 8, T = 8, B = 20;
  const pw = W - L - R, ph = H - T - B;
  let vmin = Math.min(...pts.map(p => p.v));
  let vmax = Math.max(...pts.map(p => p.v));
  if(vmax === vmin){
    vmax += 1; vmin -= 1;
  } else {
    const m = (vmax - vmin) * 0.1;
    vmin -= m; vmax += m;
  }
  const yOf = v => T + ph - (v - vmin) / (vmax - vmin) * ph;
  const t0 = pts[0].t;
  let t1 = pts[pts.length - 1].t;
  if(t1 === t0) t1 = t0 + 1;
  const n = pts.length;
  const xOf = p => L + (p.t - t0) / (t1 - t0) * pw;

  ctx.strokeStyle = '#262626';
  ctx.fillStyle = '#777';
  ctx.lineWidth = 1;
  ctx.textAlign = 'right';
  for(let i = 0; i <= 3; i++){
    const v = vmin + (vmax - vmin) * i / 3;
    const y = yOf(v);
    ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(W - R, y); ctx.stroke();
    ctx.fillText(v.toFixed(opt.dec), L - 4, y + 3);
  }

  ctx.textAlign = 'center';
  const xTicks = Math.max(2, Math.min(5, Math.floor(pw / 80)));
  for(let i = 0; i <= xTicks; i++){
    const idx = Math.round((n - 1) * i / xTicks);
    const p = pts[idx];
    ctx.fillText(fmtChartX(p.t, opt.longRange), Math.max(L + 12, Math.min(W - R - 12, xOf(p))), H - 6);
  }

  // Split into segments: a time gap bigger than opt.gap (e.g. Pi was off) breaks the line.
  const gap = opt.gap || Infinity;
  const segs = [];
  let cur = [pts[0]];
  for(let i = 1; i < n; i++){
    if(pts[i].t - pts[i - 1].t > gap){
      segs.push(cur);
      cur = [];
    }
    cur.push(pts[i]);
  }
  segs.push(cur);

  segs.forEach(seg => {
    if(seg.length === 1){
      // single point: draw a dot, otherwise the segment would be invisible
      ctx.beginPath();
      ctx.arc(xOf(seg[0]), yOf(seg[0].v), 2.5, 0, Math.PI * 2);
      ctx.fillStyle = opt.color;
      ctx.fill();
      return;
    }
    ctx.beginPath();
    seg.forEach((p, i) => {
      const x = xOf(p), y = yOf(p.v);
      if(i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = opt.color;
    ctx.lineWidth = 1.6;
    ctx.stroke();
    ctx.lineTo(xOf(seg[seg.length - 1]), T + ph);
    ctx.lineTo(xOf(seg[0]), T + ph);
    ctx.closePath();
    ctx.globalAlpha = 0.12;
    ctx.fillStyle = opt.color;
    ctx.fill();
    ctx.globalAlpha = 1;
  });

  if(hover != null && pts[hover]){
    const p = pts[hover];
    const x = xOf(p), y = yOf(p.v);
    ctx.strokeStyle = '#888';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, T); ctx.lineTo(x, T + ph); ctx.stroke();
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fillStyle = opt.color;
    ctx.fill();
    ctx.strokeStyle = '#fff';
    ctx.stroke();
  }
}

function chartNearestIdx(id, clientX){
  const st = chartState[id];
  const cv = document.getElementById(id);
  if(!st || !st.pts.length) return null;
  const rect = cv.getBoundingClientRect();
  const x = clientX - rect.left;
  const L = 42, R = 8, pw = st.W - L - R;
  const n = st.pts.length;
  const t0 = st.pts[0].t;
  const t1 = st.pts[n - 1].t;
  if(t1 === t0) return 0;
  const t = t0 + (x - L) / pw * (t1 - t0);
  let best = 0, bd = Infinity;
  for(let i = 0; i < n; i++){
    const d = Math.abs(st.pts[i].t - t);
    if(d < bd){ bd = d; best = i; }
  }
  return best;
}

function initChartHover(){
  const tip = document.getElementById('chart-tip');
  CHART_IDS.forEach(id => {
    const cv = document.getElementById(id);
    if(!cv) return;
    const show = (clientX, clientY) => {
      const st = chartState[id];
      if(!st) return;
      const i = chartNearestIdx(id, clientX);
      if(i == null) return;
      drawChart(id, st.pts, st.opt, i);
      const p = st.pts[i];
      tip.textContent = `${fmtChartFull(p.t)}: ${p.v.toFixed(st.opt.dec)} ${st.opt.unit}`;
      tip.style.display = 'block';
      tip.style.left = Math.max(4, Math.min(window.innerWidth - tip.offsetWidth - 8, clientX + 12)) + 'px';
      tip.style.top = (clientY - 34) + 'px';
    };
    const hide = () => {
      const st = chartState[id];
      tip.style.display = 'none';
      if(st) drawChart(id, st.pts, st.opt, null);
    };
    cv.addEventListener('mousemove', e => show(e.clientX, e.clientY));
    cv.addEventListener('mouseleave', hide);
    cv.addEventListener('touchstart', e => { const t = e.touches[0]; show(t.clientX, t.clientY); }, {passive: true});
    cv.addEventListener('touchmove', e => { const t = e.touches[0]; show(t.clientX, t.clientY); }, {passive: true});
    cv.addEventListener('touchend', hide);
  });
}

function chartStats(pts, unit, dec){
  if(!pts.length) return 'no data';
  const vals = pts.map(p => p.v);
  const min = Math.min(...vals), max = Math.max(...vals);
  const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
  const last = vals[vals.length - 1];
  return `now ${last.toFixed(dec)} • min ${min.toFixed(dec)} • avg ${avg.toFixed(dec)} • max ${max.toFixed(dec)} ${unit}`;
}

function redrawCharts(){
  Object.keys(chartState).forEach(id => {
    const st = chartState[id];
    drawChart(id, st.pts, st.opt, null);
  });
}

async function loadCharts(){
  if(document.body.classList.contains('bme-moved')) return;
  if(chartsLoading) return;
  chartsLoading = true;
  try{
    const bme = await fetch(`/api/db/bme280?hours=${chartRangeH}`).then(r => r.json());
    const longRange = chartRangeH > 48;
    const rows = (bme && bme.rows) || [];
    // a hole bigger than 3 sampling steps is drawn as a line break
    const gap = bme && bme.step_sec ? bme.step_sec * 3 : 0;
    const series = key => rows.filter(r => r[key] != null).map(r => ({t: r.ts, v: r[key]}));

    const temp = series('temperature'), hum = series('humidity'), pres = series('pressure');
    drawChart('chart-temp', temp, {color: '#ff7043', unit: '°C', dec: 1, longRange, gap});
    document.getElementById('chart-hum').closest('.bme-chart').hidden = !hum.length;
    if (hum.length) drawChart('chart-hum', hum, {color: '#29b6f6', unit: '%', dec: 1, longRange, gap});
    drawChart('chart-pres', pres, {color: '#ab47bc', unit: 'hPa', dec: 1, longRange, gap});
    document.getElementById('stats-temp').textContent = chartStats(temp, '°C', 1);
    document.getElementById('stats-hum').textContent = chartStats(hum, '%', 1);
    document.getElementById('stats-pres').textContent = chartStats(pres, 'hPa', 1);

    const upd = document.getElementById('chart-updated');
    if(upd){
      const b = bme && bme.bucket_sec ? ` • avg/${bme.bucket_sec >= 86400 ? '1d' : '1h'}` : '';
      upd.textContent = `${rows.length} points${b} • ${new Date().toLocaleTimeString('en-GB')}`;
    }
  }catch(e){
    console.error('Charts load error:', e);
  }finally{
    chartsLoading = false;
  }
}

/* ---------- Outage monthly infographic ---------- */
let omMonths = 12;
let omRequest = 0;
const MONTH_NAMES = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];

function setOmMonths(m){
  omMonths = m;
  document.querySelectorAll('#om-ranges button').forEach(b=>{
    b.classList.toggle('active', b.dataset.m === String(m));
    b.setAttribute('aria-pressed', String(b.dataset.m === String(m)));
  });
  loadOutageMonthly();
}

async function loadOutageMonthly(){
  const barsEl = document.getElementById('om-bars');
  const sumEl = document.getElementById('om-summary');
  const noteEl = document.getElementById('om-note');
  if(!barsEl) return;
  const request = ++omRequest;
  const daily = typeof omMonths === 'string';
  const url = daily
    ? `/api/db/outage?days=${parseInt(omMonths, 10)}&by_date=1`
    : `/api/db/outage_monthly?months=${omMonths}${omMonths === 3 ? '&calendar=1' : ''}`;
  try{
    const response = await fetch(url);
    if(!response.ok) throw new Error(`HTTP ${response.status}`);
    const j = await response.json();
    if(request !== omRequest) return;
    const rows = (j && j.rows) || [];
    if(!rows.length){
      barsEl.innerHTML = '';
      sumEl.innerHTML = '';
      noteEl.textContent = 'No outage history has been recorded yet.';
      return;
    }
    const items = rows.map(r => {
      const hours = r.outage_minutes / 60;
      if(daily){
        const [y, m, d] = r.date.split('-');
        return {label: `${d}.${m}`, full: `${d}.${m}.${y}`, hours, days: 1, dim: 1,
                partial: false, pct: hours / 24 * 100, perDay: hours};
      }
      const [y, m] = r.month.split('-').map(Number);
      const dim = new Date(y, m, 0).getDate();
      return {
        label: `${MONTH_NAMES[m - 1]} ${String(y).slice(2)}`,
        full: `${MONTH_NAMES[m - 1]} ${y}`,
        hours, days: r.days, dim,
        partial: r.days < dim,
        pct: r.days ? r.outage_minutes / (r.days * 1440) * 100 : 0,
        perDay: r.days ? hours / r.days : 0,
      };
    });
    const maxH = Math.max(...items.map(i => i.hours), 1);
    const worst = items.reduce((a, b) => (b.hours > a.hours ? b : a), items[0]);
    const best = items.reduce((a, b) => (b.hours < a.hours ? b : a), items[0]);
    const bestMinutes = Math.round(best.hours * 60);
    const bestDuration = `${Math.floor(bestMinutes / 60)} h ${bestMinutes % 60} min`;
    const totalH = items.reduce((a, i) => a + i.hours, 0);
    const totalD = items.reduce((a, i) => a + i.days, 0);
    const totalMin = totalH * 60;
    const pctAll = totalD ? totalMin / (totalD * 1440) * 100 : 0;

    sumEl.innerHTML = `
      <div class="outage-metric-card">
        <span class="stat-label">Total time without power</span>
        <span class="stat-val" style="font-size:15px;color:#ff5252">${totalH.toFixed(0)} h</span>
        <span class="stat-sub">${(totalH / 24).toFixed(1)} days across ${totalD} days of data</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">Daily average</span>
        <span class="stat-val" style="font-size:15px;color:#4fc3f7">${totalD ? (totalH / totalD).toFixed(1) : '0.0'} h</span>
        <span class="stat-sub">${pctAll.toFixed(1)}% of time without power</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">${daily ? 'Worst day' : 'Worst month'}</span>
        <span class="stat-val" style="font-size:15px;color:#ffa726">${worst.full}</span>
        <span class="stat-sub">${worst.hours.toFixed(0)} h${worst.partial ? ' (partial)' : ''}</span>
      </div>
      <div class="outage-metric-card">
        <span class="stat-label">${daily ? 'Best day' : 'Best month'}</span>
        <span class="stat-val" style="font-size:15px;color:#81c784">${best.full}</span>
        <span class="stat-sub">${bestDuration} without power${best.partial ? ' (partial)' : ''}</span>
      </div>`;

    barsEl.innerHTML = items.map(i => {
      const h = Math.max(3, Math.round(i.hours / maxH * 150));
      const cls = 'om-bar' + (i.partial ? ' partial' : '') + (i === worst ? ' worst' : '');
      const title = `${i.full}: ${i.hours.toFixed(1)} h without power • ${i.perDay.toFixed(1)} h/day • ${i.pct.toFixed(1)}% of time • data for ${i.days} of ${i.dim} days`;
      return `<div class="om-col" title="${title}">
        <span class="om-val">${daily ? Number(i.hours.toFixed(2)) : i.hours.toFixed(0)}</span>
        <div class="${cls}" style="height:${h}px"></div>
        <span class="om-label">${i.label}</span>
      </div>`;
    }).join('');

    const anyPartial = items.some(i => i.partial);
    noteEl.textContent = daily
      ? 'Scheduled outages for days with available data.'
      : anyPartial
      ? 'Striped bars mark months with incomplete data or months still in progress. Values represent scheduled outages.'
      : 'Values represent scheduled outages.';
  }catch(e){
    if(request !== omRequest) return;
    console.error('Monthly outage load error:', e);
    noteEl.textContent = 'Could not load statistics';
  }
}

const countryNames = new Intl.DisplayNames(['en-GB'], {type:'region'});
const countryNamesUk = new Intl.DisplayNames(['uk'], {type:'region'});

const countryCodes = Object.values(countryRegions).flat();
const countryChoices = countryCodes.map(code => ({code, name:countryNames.of(code), ukrainian:countryNamesUk.of(code)}))
  .sort((a,b) => a.name.localeCompare(b.name,'en-GB'));
let visitedCountries = [];
let draftCountries = [];

function renderCountries(list, codes, editable){
  list.replaceChildren();
  for(const {code,name} of countryChoices.filter(country => codes.includes(country.code))){
    const item = document.createElement('li');
    const flag = String.fromCodePoint(...Array.from(code, letter => letter.charCodeAt(0) + 127397));
    item.textContent = flag + ' ' + name;
    if(editable){
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '×';
      remove.setAttribute('aria-label', 'Remove ' + name);
      remove.onclick = () => {
        draftCountries = draftCountries.filter(country => country !== code);
        updateCountryPicker();
        document.getElementById('country-search').focus();
      };
      item.append(remove);
    }
    list.append(item);
  }
}

function updateCountryPicker(){
  const search = document.getElementById('country-search').value.trim().toLowerCase();
  const choice = document.getElementById('country-choice');
  choice.replaceChildren();
  for(const {code,name,ukrainian} of countryChoices){
    if(draftCountries.includes(code)) continue;
    if(![code,name,ukrainian].some(text => text.toLowerCase().includes(search))) continue;
    choice.add(new Option(name, code));
  }
  if(!choice.options.length) choice.add(new Option('No matches', ''));
  document.getElementById('country-add').disabled = !choice.value;
  renderCountries(document.getElementById('countries-draft'), draftCountries, true);
}

function addVisitedCountry(){
  const code = document.getElementById('country-choice').value;
  if(!code || draftCountries.includes(code)) return;
  draftCountries.push(code);
  const search = document.getElementById('country-search');
  search.value = '';
  updateCountryPicker();
  search.focus();
}

function showVisitedCountries(){
  const visited = new Set(visitedCountries);
  const regions = Object.entries(countryRegions).map(([name, codes]) => ({
    name, total: codes.length, visited: codes.filter(code => visited.has(code))
  }));
  const count = regions.reduce((total, region) => total + region.visited.length, 0);
  const regionCount = regions.filter(region => region.visited.length).length;
  document.getElementById('countries-count').textContent = count + ' of ' + countryCodes.length;
  document.getElementById('travel-region-count').textContent = regionCount + ' of ' + regions.length;
  document.getElementById('travel-world-share').textContent = (count / countryCodes.length).toLocaleString('en-GB', {
    style:'percent', maximumFractionDigits:1
  });
  const world = document.getElementById('travel-world-progress');
  world.max = countryCodes.length;
  world.value = count;

  const grid = document.getElementById('travel-regions');
  const openRegions = new Set(Array.from(grid.querySelectorAll('details[open]'), region => region.dataset.region));
  const firstRender = !grid.childElementCount;
  const mostVisited = regions.reduce((best, region) => region.visited.length > best.visited.length ? region : best, regions[0]);
  grid.replaceChildren(...regions.map(region => {
    const card = document.createElement('details');
    card.className = 'travel-region';
    card.dataset.region = region.name;
    card.open = openRegions.has(region.name) || (firstRender && region === mostVisited && region.name !== 'Europe' && region.visited.length > 0);
    const heading = document.createElement('summary');
    const stats = document.createElement('strong');
    stats.textContent = region.visited.length + ' of ' + region.total;
    heading.append(region.name + ' ', stats);
    const progress = document.createElement('progress');
    progress.className = 'travel-progress';
    progress.max = region.total;
    progress.value = region.visited.length;
    progress.setAttribute('aria-label', region.name + ': visited');
    heading.append(progress);
    card.append(heading);
    if(region.visited.length){
      const list = document.createElement('ul');
      list.className = 'country-list';
      renderCountries(list, region.visited, false);
      card.append(list);
    }else{
      const empty = document.createElement('p');
      empty.className = 'stat-sub';
      empty.textContent = 'No visited countries or territories yet.';
      card.append(empty);
    }
    return card;
  }));
}

const mediaLabels = {
  books: {total:'Read', queue:'Want to read', scale:5,
          years:'Books read by year', recent:'Recently read'},
  films: {total:'Films rated', queue:'Series rated', scale:10,
          years:'Film ratings by year', recent:'Recently rated films'}
};

function mediaElement(tag, text, className){
  const element = document.createElement(tag);
  element.textContent = text;
  if(className) element.className = className;
  return element;
}

function renderMedia(kind, summary, nextImport){
  const nextImportLabel = nextImport
    ? 'Next scheduled import ' + kyivDateTime.format(new Date(nextImport * 1000))
    : 'Next scheduled import unavailable';
  const el = document.getElementById('media-' + kind + '-content');
  const labels = mediaLabels[kind];
  el.replaceChildren();
  if(!summary){
    el.append(mediaElement('p', 'No backup imported yet.', 'stat-sub'),
      mediaElement('p', nextImportLabel, 'stat-sub'));
    return;
  }
  const stats = mediaElement('div', '', 'media-stats');
  for(const [value, label] of [
    [summary.count, labels.total], [summary.queue, labels.queue],
    [summary.average === null ? '—' : summary.average.toLocaleString('en-GB') + '/' + labels.scale, 'My average rating']
  ]){
    const stat = mediaElement('div', '', 'stat-box media-stat');
    stat.append(mediaElement('strong', value.toLocaleString('en-GB')), mediaElement('span', label, 'stat-sub'));
    stats.append(stat);
  }
  el.append(stats);
  const years = Object.keys(summary.years).map(Number).sort((a,b) => a-b);
  if(years.length){
    const last = years.at(-1);
    const first = Math.max(years[0], last - 6);
    const values = Array.from({length:last-first+1}, (_,i) => summary.years[first+i] || 0);
    const max = Math.max(...values);
    const chart = mediaElement('div', '', 'media-chart');
    values.forEach((count,index) => {
      const year = first + index;
      const bar = mediaElement('div', '', 'media-year');
      bar.title = year + ': ' + count;
      const fill = mediaElement('i', '');
      fill.style.height = (count / max * 100) + '%';
      bar.append(mediaElement('span', count), fill, mediaElement('span', year));
      chart.append(bar);
    });
    el.append(mediaElement('h4', labels.years, 'stat-sub'), chart);
  }
  if(summary.dated < summary.count){
    el.append(mediaElement('p', 'Undated: ' + (summary.count - summary.dated), 'stat-sub'));
  }
  if(summary.genres.length){
    const genres = mediaElement('div', '', 'media-genres');
    for(const [genre,count] of summary.genres) genres.append(mediaElement('span', genre + ' · ' + count));
    el.append(mediaElement('h4', 'Most-rated genres', 'stat-sub'), genres);
  }
  if(summary.recent.length){
    const recent = mediaElement('ul', '', 'media-recent');
    for(const [stamp,title] of summary.recent){
      const row = mediaElement('li', '');
      const time = mediaElement('time', stamp.split('-').reverse().join('.'));
      time.dateTime = stamp;
      row.append(mediaElement('span', title), time);
      recent.append(row);
    }
    el.append(mediaElement('h4', labels.recent, 'stat-sub'), recent);
  }
  const date = kyivDateTime.format(new Date(summary.imported*1000));
  el.append(mediaElement('p', 'Imported ' + date + ' · records in file: ' + summary.total, 'stat-sub'),
    mediaElement('p', nextImportLabel, 'stat-sub'));
}

function renderMediaFreshness(freshness){
  const el = document.getElementById('media-freshness');
  const checked = freshness?.checked;
  const stamp = value => kyivDateTime.format(new Date(value * 1000));
  const statuses = [['goodreads','Goodreads'],['imdb','IMDb'],['feedly','Feedly']].map(([key,label]) => {
    const value = freshness?.sources?.[key];
    return label + ': ' + (value ? stamp(value) : 'not reported yet');
  });
  el.textContent = (checked ? 'Last sync check: ' + stamp(checked) : 'Sync check not recorded yet')
    + ' · Last successful exports: ' + statuses.join(' · ');
}

let mediaChange = 0;

async function loadMedia(){
  const version = mediaChange;
  try{
    const response = await fetch('/api/media');
    if(!response.ok) throw new Error();
    const data = await response.json();
    if(version !== mediaChange) return;
    for(const kind of Object.keys(mediaLabels)) renderMedia(kind, data[kind], data.next_import);
    renderMediaFreshness(data.freshness);
  }catch{
    if(version === mediaChange){
      document.getElementById('media-load-status').textContent = 'Could not load data.';
    }
  }
}

async function refreshMedia(button){
  if(button.disabled) return;
  const buttons = document.querySelectorAll('[data-media-refresh]');
  const status = document.getElementById('media-' + button.dataset.mediaRefresh + '-refresh-status');
  for(const control of buttons){
    control.disabled = true;
    document.getElementById('media-' + control.dataset.mediaRefresh + '-refresh-status').textContent = '';
  }
  document.getElementById('media-load-status').textContent = '';
  mediaChange++;
  status.textContent = 'Checking backups…';
  try{
    const response = await fetch('/api/media/refresh', {
      method:'POST', headers:{'Content-Type':'application/json'}
    });
    const data = await response.json();
    if(!response.ok) throw new Error(data.error);
    for(const kind of Object.keys(mediaLabels)) renderMedia(kind, data[kind], data.next_import);
    renderMediaFreshness(data.freshness);
    status.textContent = data.changed ? 'Updated.' : (data.books && data.films ? 'No new changes.' : 'No new backups found.');
  }catch(error){
    status.textContent = error.message || 'Refresh failed.';
  }finally{
    for(const control of buttons) control.disabled = false;
  }
}

function fillSettingsForm(c){
  document.getElementById('cfg-weather-lat').value = c.weather_lat ?? 51.520;
  document.getElementById('cfg-weather-lon').value = c.weather_lon ?? 30.744;
  document.getElementById('cfg-outage-target').value = c.outage_target ?? '';
  document.getElementById('cfg-service-start').value = c.service_start ?? '';
  document.getElementById('cfg-birthday').value = c.birthday ?? '';
  document.getElementById('country-search').value = '';
  draftCountries = [...(c.visited_countries || [])];
  updateCountryPicker();
}

function applySavedSettings(c){
  savedSettings = c;
  visitedCountries = c.visited_countries || [];
  fillSettingsForm(c);
  showVisitedCountries();
  updateDayCounters();
}

function openSettings(focusId='cfg-weather-lat'){
  const dialog = document.getElementById('settings-dialog');
  const status = document.getElementById('settings-status');
  status.textContent = savedSettings ? '' : 'Loading…';
  if(savedSettings) fillSettingsForm(savedSettings);
  else loadSettings();
  dialog.showModal();
  document.getElementById(focusId).focus();
}

async function loadSettings(){
  if(settingsLoading) return;
  settingsLoading = true;
  const status = document.getElementById('settings-status');
  try{
    const response = await fetch('/settings', {cache:'no-store'});
    if(!response.ok) throw new Error();
    applySavedSettings(await response.json());
    document.getElementById('settings-save').disabled = false;
    status.textContent = '';
  }catch{
    status.textContent = 'Could not load settings. Reopen this panel to retry.';
  }finally{
    settingsLoading = false;
  }
}

async function saveSettings(){
  const save = document.getElementById('settings-save');
  if(save.disabled) return;
  save.disabled = true;
  const status = document.getElementById('settings-status');
  status.textContent = 'Saving…';
  const settings = {
    weather_lat: document.getElementById('cfg-weather-lat').value,
    weather_lon: document.getElementById('cfg-weather-lon').value,
    outage_target: document.getElementById('cfg-outage-target').value,
    service_start: document.getElementById('cfg-service-start').value,
    birthday: document.getElementById('cfg-birthday').value,
    visited_countries: draftCountries.join(',')
  };
  try{
    const response = await postJson('/settings/update', settings);
    const result = await response.json();
    if(!response.ok || !result.ok){
      status.textContent = result.error || 'Could not save settings.';
      return;
    }
    applySavedSettings(result.config);
    document.getElementById('settings-dialog').close();
    loadOutage(true);
  }catch{
    status.textContent = 'Could not save settings.';
  }finally{
    save.disabled = false;
  }
}

function postJson(path, data = {}){
  return fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
}

async function sysReboot(){
  if(!confirm("Restart Raspberry Pi?")) return;
  try{
    const response = await postJson('/sys/reboot');
    if(!response.ok) throw new Error();
    alert("Raspberry Pi is restarting...");
  }catch{
    alert('The power command could not be sent.');
  }
}
async function sysShutdown(){
  if(!confirm("Shut down Raspberry Pi?\n\nTo start it again, reconnect power manually.")) return;
  try{
    const response = await postJson('/sys/shutdown');
    if(!response.ok) throw new Error();
    alert("Raspberry Pi is shutting down...");
  }catch{
    alert('The power command could not be sent.');
  }
}

let previousHostCPU;
let lastHostHistory;

function updateOverviewHost(s) {
  const counters = s.cpu_times;
  const total = counters && previousHostCPU ? counters[0] - previousHostCPU[0] : 0;
  const cpu = total > 0 ? 100 * (1 - (counters[1] - previousHostCPU[1]) / total) : null;
  previousHostCPU = counters;
  for (const [key, value] of [['cpu', cpu], ['ram', s.memory?.percent], ['disk', s.disk?.percent]]) {
    const ring = document.getElementById('sys-' + key + '-pct');
    ring.textContent = value == null ? '—' : Math.round(value) + '%';
    ring.style.setProperty('--fill', Math.max(0, Math.min(100, value ?? 0)) + '%');
  }

  const history = s.history;
  const snapshot = JSON.stringify(history ?? null);
  if (snapshot === lastHostHistory) return;
  lastHostHistory = snapshot;
  const rows = history?.rows ?? [];
  document.getElementById('sys-history-status').textContent = !history
    ? 'History unavailable.'
    : rows.length ? 'Sampled once per minute.' : 'Waiting for the first sample…';
  for (const [index, key] of ['cpu', 'ram', 'temp'].entries()) {
    const chart = document.getElementById('sys-' + key + '-history');
    const bars = [];
    for (const row of rows) {
      const time = row[0];
      const value = row[index + 1];
      if (value == null) continue;
      const bar = document.createElement('span');
      bar.style.gridColumn = time - history.minute + 60;
      bar.style.height = Math.max(0, Math.min(value, 100)) + '%';
      bar.title = new Date(time * 60000).toLocaleTimeString() + ' · ' +
        value.toFixed(1) + (key === 'temp' ? ' °C' : '%');
      bars.push(bar);
    }
    chart.replaceChildren(...bars);
  }
}

async function pollHealth(){
  if(healthRequestInFlight) return;
  healthRequestInFlight = true;
  try{
    const r = await fetch('/health');
    if(!r.ok) throw new Error('HTTP ' + r.status);
    const h = await r.json();
    const bme = h.bme280 || {};
    const bmeStatus = document.getElementById('bme-status');
    const bmeTemp = document.getElementById('bme-temperature');
    const bmeHumidity = document.getElementById('bme-humidity');
    const bmePressure = document.getElementById('bme-pressure');
    const bmeSummary = document.getElementById('bme-summary');
    const title = document.getElementById('environment-title');
    if (title && bme.model) title.textContent = bme.model + ' • Environmental Sensor';
    if(bme.available){
      if(bmeStatus){ bmeStatus.className = 'status-badge ok'; bmeStatus.textContent = '● Connected'; }
      if(bmeTemp) bmeTemp.textContent = `${bme.temperature} °C`;
      if(bmeHumidity) {
        bmeHumidity.closest('.stat-box').hidden = bme.humidity == null;
        bmeHumidity.textContent = bme.humidity == null ? '—' : `${bme.humidity} %`;
      }
      if(bmePressure) bmePressure.textContent = `${bme.pressure} hPa`;
      if(bmeSummary) bmeSummary.textContent = `Temperature: ${bme.temperature} °C | Pressure: ${bme.pressure} hPa`;
    }else{
      if(bmeStatus){ bmeStatus.className = 'status-badge bad'; bmeStatus.textContent = '⚠ Unavailable'; }
      if(bmeTemp) bmeTemp.textContent = '-';
      if(bmeHumidity) bmeHumidity.textContent = '-';
      if(bmePressure) bmePressure.textContent = '-';
      if(bmeSummary) bmeSummary.textContent = bme.error ? `Sensor error: ${bme.error}` : 'Sensor unavailable';
    }

    if (h.sys_stats) {
      const s = h.sys_stats;
      const cpuEl = document.getElementById('sys-cpu-temp');
      if(cpuEl){
        if(s.cpu_temp != null){
          cpuEl.textContent = `${s.cpu_temp} °C`;
          cpuEl.style.color = s.cpu_temp > 70 ? '#f44336' : (s.cpu_temp > 60 ? '#ffb300' : '#4caf50');
        } else {
          cpuEl.textContent = 'N/A';
        }
      }

      if(document.getElementById('sys-load')) document.getElementById('sys-load').textContent = s.load ? s.load.join(', ') : 'N/A';

      updateOverviewHost(s);
      document.getElementById('sys-ram').textContent = s.memory
        ? `${s.memory.used_mb} / ${s.memory.total_mb} MB` : '—';
      document.getElementById('sys-disk').textContent = s.disk
        ? `${s.disk.used_gb} / ${s.disk.total_gb} GB` : '—';

      if(document.getElementById('sys-uptime-badge')) document.getElementById('sys-uptime-badge').textContent = `up: ${s.uptime || '-'}`;

      if(s.throttled){
        const tRaw = document.getElementById('sys-throttled-raw');
        const tVal = document.getElementById('sys-throttled-val');
        if(tRaw) tRaw.textContent = s.throttled.available ? (s.throttled.raw || '-') : 'N/A';
        if(tVal && s.throttled.available){
          if(s.throttled.ok){
            tVal.textContent = '✅ OK';
            tVal.style.color = '#4caf50';
          } else {
            const f = s.throttled.flags || {};
            const active = [];
            if(f.undervoltage_now)      active.push('⚡ undervoltage');
            if(f.throttled_now)         active.push('🔥 throttled');
            if(f.freq_capped_now)       active.push('📉 freq-capped');
            if(f.soft_temp_limit_now)   active.push('🌡 soft-temp-limit');
            if(f.undervoltage_occurred) active.push('⚡ uv-occurred');
            if(f.throttled_occurred)    active.push('🔥 thr-occurred');
            if(f.freq_capped_occurred)  active.push('📉 fc-occurred');
            if(f.soft_temp_limit_occurred) active.push('🌡 stl-occurred');
            tVal.textContent = active.length ? active.join(' · ') : s.throttled.raw;
            const hasNow = f.undervoltage_now || f.throttled_now || f.freq_capped_now || f.soft_temp_limit_now;
            tVal.style.color = hasNow ? '#f44336' : '#ffb300';
          }
        } else if(tVal && !s.throttled.available){
          tVal.textContent = s.throttled.error || 'N/A';
          tVal.style.color = '#888';
        }
      }

      if(s.gpio){
        updatePinoutState(s.gpio);
      }
    }
  }catch(e){
    const badge = document.getElementById('status-badge');
    if(badge){
      badge.className = 'status-badge bad';
      badge.textContent = 'NO CONNECTION';
    }
  } finally {
    healthRequestInFlight = false;
  }
}

/* 40-Pin Interactive Raspberry Pi Pinout Definition */
const PINOUT_DEFS = [
  // Pair 1: Pin 1 & Pin 2
  { pin: 1, name: "3v3 Power", sub: "3.3V DC • BMP280 VCC", type: "pwr3", isPwr: true, device: "🌡️ BMP280 VCC" },
  { pin: 2, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 2: Pin 3 & Pin 4
  { pin: 3, name: "GPIO 2", sub: "SDA / I2C1", type: "i2c", gpio: 2 },
  { pin: 4, name: "5v Power", sub: "5V DC", type: "pwr5", isPwr: true },
  // Pair 3: Pin 5 & Pin 6
  { pin: 5, name: "GPIO 3", sub: "SCL / I2C1", type: "i2c", gpio: 3 },
  { pin: 6, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 4: Pin 7 & Pin 8
  { pin: 7, name: "GPIO 4", sub: "GPCLK0", type: "gpio", gpio: 4 },
  { pin: 8, name: "GPIO 14", sub: "TXD / UART", type: "uart", gpio: 14 },
  // Pair 5: Pin 9 & Pin 10
  { pin: 9, name: "Ground", sub: "0V GND • BMP280 GND", type: "gnd", isGnd: true, device: "🌡️ BMP280 GND" },
  { pin: 10, name: "GPIO 15", sub: "RXD / UART", type: "uart", gpio: 15 },
  // Pair 6: Pin 11 & Pin 12
  { pin: 11, name: "GPIO 17", sub: "General IO", type: "gpio", gpio: 17 },
  { pin: 12, name: "GPIO 18", sub: "PCM CLK / PWM0", type: "pcm", gpio: 18 },
  // Pair 7: Pin 13 & Pin 14
  { pin: 13, name: "GPIO 27", sub: "General IO", type: "gpio", gpio: 27 },
  { pin: 14, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 8: Pin 15 & Pin 16
  { pin: 15, name: "GPIO 22", sub: "General IO", type: "gpio", gpio: 22 },
  { pin: 16, name: "GPIO 23", sub: "General IO", type: "gpio", gpio: 23 },
  // Pair 9: Pin 17 & Pin 18
  { pin: 17, name: "3v3 Power", sub: "3.3V DC", type: "pwr3", isPwr: true },
  { pin: 18, name: "GPIO 24", sub: "General IO", type: "gpio", gpio: 24 },
  // Pair 10: Pin 19 & Pin 20
  { pin: 19, name: "GPIO 10", sub: "MOSI / SPI0 • BMP280 SDA", type: "spi", gpio: 10, device: "🌡️ BMP280 SDA" },
  { pin: 20, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 11: Pin 21 & Pin 22
  { pin: 21, name: "GPIO 9", sub: "MISO / SPI0 • BMP280 SDO", type: "spi", gpio: 9, device: "🌡️ BMP280 SDO" },
  { pin: 22, name: "GPIO 25", sub: "General IO", type: "gpio", gpio: 25 },
  // Pair 12: Pin 23 & Pin 24
  { pin: 23, name: "GPIO 11", sub: "SCLK / SPI0 • BMP280 SCL", type: "spi", gpio: 11, device: "🌡️ BMP280 SCL" },
  { pin: 24, name: "GPIO 8", sub: "CE0 / SPI0 • BMP280 CSB", type: "spi", gpio: 8, device: "🌡️ BMP280 CSB" },
  // Pair 13: Pin 25 & Pin 26
  { pin: 25, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 26, name: "GPIO 7", sub: "CE1 / SPI0", type: "spi", gpio: 7 },
  // Pair 14: Pin 27 & Pin 28
  { pin: 27, name: "GPIO 0", sub: "ID_SD (EEPROM)", type: "i2c", gpio: 0 },
  { pin: 28, name: "GPIO 1", sub: "ID_SC (EEPROM)", type: "i2c", gpio: 1 },
  // Pair 15: Pin 29 & Pin 30
  { pin: 29, name: "GPIO 5", sub: "General IO", type: "gpio", gpio: 5 },
  { pin: 30, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 16: Pin 31 & Pin 32
  { pin: 31, name: "GPIO 6", sub: "General IO", type: "gpio", gpio: 6 },
  { pin: 32, name: "GPIO 12", sub: "PWM0", type: "pcm", gpio: 12 },
  // Pair 17: Pin 33 & Pin 34
  { pin: 33, name: "GPIO 13", sub: "PWM1", type: "pcm", gpio: 13 },
  { pin: 34, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  // Pair 18: Pin 35 & Pin 36
  { pin: 35, name: "GPIO 19", sub: "PCM FS / MISO", type: "pcm", gpio: 19 },
  { pin: 36, name: "GPIO 16", sub: "General IO", type: "gpio", gpio: 16 },
  // Pair 19: Pin 37 & Pin 38
  { pin: 37, name: "GPIO 26", sub: "General IO", type: "gpio", gpio: 26 },
  { pin: 38, name: "GPIO 20", sub: "PCM DIN / MOSI", type: "pcm", gpio: 20 },
  // Pair 20: Pin 39 & Pin 40
  { pin: 39, name: "Ground", sub: "0V GND", type: "gnd", isGnd: true },
  { pin: 40, name: "GPIO 21", sub: "PCM DOUT / SCLK", type: "pcm", gpio: 21 }
];

let selectedPin = null;

function renderPinButton(pin){
  const classes = [
    'pin-circle',
    `p-${pin.type}`,
    pin.pin === 1 ? 'rect' : '',
    pin.device ? 'pin-used' : '',
    selectedPin === pin.pin ? 'pin-selected' : '',
  ].filter(Boolean).join(' ');
  return `<button type="button" data-pin="${pin.pin}" class="${classes}" id="pin-c-${pin.pin}"
    aria-label="Pin ${pin.pin} ${pin.name}" onmouseover="showPinInfo(${pin.pin}, false)"
    onfocus="showPinInfo(${pin.pin})" onclick="showPinInfo(${pin.pin})">${pin.pin}</button>`;
}

function renderPinoutUI(){
  const board = document.getElementById('pinout-board');
  const showAllEl = document.getElementById('show-all-pins');
  if(!board) return;
  const hasUsedPins = PINOUT_DEFS.some(pin => pin.device);
  if(!hasUsedPins && showAllEl && !showAllEl.dataset.initialized){
    showAllEl.checked = true;
    showAllEl.disabled = true;
  }
  if(showAllEl) showAllEl.dataset.initialized = '1';
  const showAllPins = showAllEl ? showAllEl.checked : true;
  board.innerHTML = renderPinoutRows(
    PINOUT_DEFS,
    renderPinButton,
    (left, right) => showAllPins || !hasUsedPins || left.device || right.device
  );
  updatePinoutState(window.lastGpioState || {});
  if(selectedPin !== null) showPinInfo(selectedPin, false);
}

function showPinInfo(pinNum, highlight = true){
  const def = PINOUT_DEFS.find(p => p.pin === pinNum);
  const infoEl = document.getElementById('pin-info-text');
  if(!def || !infoEl) return;
  if(highlight){
    selectedPin = pinNum;
    document.querySelectorAll('#pinout-board .pin-circle').forEach(el => {
      el.classList.toggle('pin-selected', Number(el.dataset.pin) === pinNum);
    });
  }
  let txt = `<b>Pin ${def.pin}</b>: ${def.name} (${def.sub})`;
  if(def.device) txt += ` • <span style="color:#ffeb3b">Connected: ${def.device}</span>`;
  if(def.gpio !== undefined && window.lastGpioState && window.lastGpioState[def.gpio]){
    const g = window.lastGpioState[def.gpio];
    txt += ` • Mode: <b>${g.mode.toUpperCase()}</b> • Level: <b>${g.level === 1 ? 'HIGH (1)' : 'LOW (0)'}</b>`;
  } else if(def.isPwr) {
    txt += ` • Power supply`;
  } else if(def.isGnd) {
    txt += ` • Ground (GND)`;
  }
  infoEl.innerHTML = txt;
}

if (document.body.classList.contains('bme-moved')) {
  PINOUT_DEFS.forEach(pin => {
    if (pin.device && pin.device.includes('BMP280')) {
      delete pin.device;
      pin.sub = pin.sub.split(' • ')[0];
    }
  });
}

function updatePinoutState(gpioMap){
  window.lastGpioState = gpioMap;
  PINOUT_DEFS.forEach(def => {
    const tagEl = document.getElementById(`pin-tag-${def.pin}`);
    if(!tagEl) return;

    if(def.device){
      tagEl.className = 'pin-tag active-dev';
      tagEl.textContent = def.device;
      return;
    }

    if(def.gpio !== undefined && gpioMap[def.gpio]){
      const g = gpioMap[def.gpio];
      const lvl = g.level === 1 ? 'HI' : 'LO';
      tagEl.className = `pin-tag ${lvl.toLowerCase()}`;
      tagEl.textContent = `${g.mode.toUpperCase()}:${lvl}`;
    }
  });
}

renderPinoutUI();
initChartHover();
window.addEventListener('resize', redrawCharts);
setInterval(pollHealth, 1000);
pollHealth();
if (!document.body.classList.contains('bme-only')) {
  loadSettings();
  loadOutage();
  setInterval(loadOutage, 60000);
  setInterval(updateDayCounters, 60000);
}
loadCharts();
setInterval(() => {
  const tm = document.getElementById('tab-main');
  if(tm && tm.classList.contains('active')) loadCharts();
}, 60000);
