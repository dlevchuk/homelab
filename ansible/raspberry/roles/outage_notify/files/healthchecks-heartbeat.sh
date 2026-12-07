#!/bin/sh
set -eu
# Pass the ping URL on stdin, not in curl's command line or journal.
if ! printf 'url = "%s"\n' "$HEALTHCHECKS_PING_URL" |
    /usr/bin/curl --disable --config - --proto '=https' --fail --silent \
        --connect-timeout 4 --max-time 8 --output /dev/null; then
    echo "Healthchecks heartbeat failed" >&2
    exit 1
fi
