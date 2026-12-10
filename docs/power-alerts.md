# light outage

[← Documentation](index.md) · [Source files](../scripts/light_outage/)

The script reads the community-maintained [Chernihivoblenergo schedule JSON](https://github.com/yaroslav2901/OE_OUTAGE_DATA/blob/main/data/Chernihivoblenergo.json) and sends a text summary to Telegram and optionally Discord. It uses the current Kyiv date and includes the next scheduled outage, the time until it, and all intervals for the selected group.

## GitHub Actions

The [power alerts workflow](../.github/workflows/power.yml) sends every six hours at 04:07, 10:07, 16:07, and 22:07 UTC (06:07, 12:07, 18:07, and 00:07 in Kyiv in winter), and can also be run manually from the Actions tab. GitHub is the default timer; Cloudflare can replace it without moving the script. The script selects the Kyiv calendar date at the actual start time.

| Setting | Where to configure it | Purpose |
| --- | --- | --- |
| `LOCATION_NAME` | Repository secret | Location label in the message |
| `OUTAGE_GROUP` | Repository variable | Chernihivoblenergo subgroup, written with a dot. Defaults to `5.1` when unset. |
| `TELEGRAM_TOKEN`, `TELEGRAM_TO` | Repository secrets | Telegram bot token and destination chat ID |
| `DISCORD_WEBHOOK_URL` | Optional repository secret | Discord destination |
| `POWER_ALERTS_TIMER` | Repository variable | Set to `cloudflare` only after verifying the external timer. Unset uses GitHub cron. |
| `HEALTHCHECKS_POWER_URL` | Optional repository secret | UUID ping URL for the `power-outage-schedule` check |

`LOCATION_URL`, `SCRAPER_API_KEY`, and `ZENROWS_API_KEY` are obsolete for this workflow. The [Pi Zero thermal dashboard](thermal-camera.md) has its own outage fetch configuration and still uses the two proxy keys as optional fallbacks.

### External schedule monitor

Create a Healthchecks.io **Cron** check named `power-outage-schedule` with
`7 4,10,16,22 * * *`, timezone **UTC** and a **45-minute grace period**. Connect
Telegram before configuring the check. Save its UUID ping URL in
`HEALTHCHECKS_POWER_URL` (no trailing `/start` or `/fail`).
The workflow reports start and success/failure for the active timer only.
Manual dispatches still run the real delivery but do not mask missed schedules.

A complete schedule, including zero outage periods, plus a Telegram API
response with `ok: true` is success. An unavailable schedule sends a warning
instead of claiming no outages and exits nonzero. A failed Telegram delivery
also exits nonzero. Discord delivery is optional. If Healthchecks already
accepted the reported failure, the workflow skips its redundant generic
Telegram failure notification. With no URL or a failed report, the original
workflow notification remains as a fallback.

### Switch the timer to Cloudflare

1. Merge support into `main` and leave `POWER_ALERTS_TIMER` unset. The existing GitHub cron keeps sending the real bulletin.
2. Deploy the [Worker](../scripts/light_outage/cloudflare-timer/) to Workers Free, with no public HTTP endpoint. Configure `GITHUB_DISPATCH_TOKEN` as a Cloudflare Worker secret: a fine-grained GitHub token for `dlevchuk/homelab` only, with repository **Actions: Read and write**. Never save the token in the repository. Using Wrangler from the Worker directory, run `npx wrangler deploy`, then `npx wrangler secret put GITHUB_DISPATCH_TOKEN`. Verify the single Cron Trigger `7 4,10,16,22 * * *` (UTC).
3. Wait for a real Cloudflare cron invocation and verify that GitHub completes the **Cloudflare timer probe (no notifications)** job and skips the delivery job. It must not send to Telegram or Discord or ping Healthchecks. A Worker log saying GitHub accepted the request is not enough.
4. Between schedule windows, once any queued power workflow runs have finished, set `POWER_ALERTS_TIMER=cloudflare`. The old GitHub cron can still create a run, but its delivery job is skipped. Cloudflare becomes the only scheduled source that can send. Verify the next Cloudflare dispatch, the Telegram API acceptance in the GitHub logs, and Healthchecks Started/OK. Manual runs with the Cloudflare input left unchecked still send a bulletin without pinging Healthchecks.
5. To roll back, unset `POWER_ALERTS_TIMER` between windows after pending runs finish. The next GitHub slot sends normally again; Cloudflare returns to probe-only until its trigger is removed. Do not retry a timed-out Worker request blindly: GitHub may already have queued it.

Cloudflare replaces GitHub's cron, not the Actions queue. The availability and delivery check stays in Healthchecks; the Worker does not report success for an accepted dispatch.

## Local run

From the repository root, run locally with:

```sh
python -m pip install -r scripts/light_outage/requirements.txt
LOCATION_NAME='<location label>' OUTAGE_GROUP=5.1 python scripts/light_outage/power.py
```

The example prints the summary. To enable delivery, export `TG_TOKEN` and `TG_CHAT_ID` for Telegram or `DISCORD_WEBHOOK_URL` for Discord.

## Schedule interpretation

The script reads 24 hourly entries for the selected subgroup, converts full and partial hours to outage intervals, and merges adjacent slots. A missing date, missing group, incomplete schedule, unknown slot value, or download failure produces «Не вдалося отримати графік». A complete schedule with zero outage slots produces «Відключень немає».
