#!/usr/bin/env bash
set -euo pipefail

version=${1:?provide an image version such as v1.0.0}
output=${2:?provide an output directory}
image=${3:-ghcr.io/dlevchuk/pi-dashboard:$version}
[[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]

mkdir -p "$output"
name="pi-dashboard-$version"
source=HEAD:ansible/raspberry/roles/pi_dashboard/files
git archive --format=zip --output="$output/$name.zip" --prefix="$name/" "$source" \
    Dockerfile README.md compose.yaml compose.release.yaml compose.history.yaml compose.metrics.yaml compose.icons.yaml dashboard.example.json dashboard.schema.json \
    dashboard_config.py service_checks.py pi5_dashboard.py pi5_dashboard_history.py pi5_host_metrics.py docker_metrics.py docker_metrics_proxy.py \
    favicon-pi4.png favicon-pi4.ico favicon-pi5-v2.png favicon-pi5-v3.ico static service-icons

staging=$(mktemp -d)
trap 'rm -rf "$staging"' EXIT
starter="pi-dashboard-starter-$version"
mkdir "$staging/$starter"
git archive "$source/starter" | tar -xf - -C "$staging/$starter"
git show "$source/compose.release.yaml" > "$staging/$starter/compose.yaml"
git show "$source/dashboard.schema.json" > "$staging/$starter/dashboard.schema.json"
git show "$source/compose.metrics.yaml" > "$staging/$starter/compose.metrics.yaml"
git show "$source/compose.history.yaml" > "$staging/$starter/compose.history.yaml"
git show "$source/compose.icons.yaml" > "$staging/$starter/compose.icons.yaml"
printf 'DASHBOARD_IMAGE=%s\nDASHBOARD_BIND=127.0.0.1\nDASHBOARD_PORT=8080\n' "$image" > "$staging/$starter/.env"
(cd "$staging" && zip -qr "$starter.zip" "$starter")
mv "$staging/$starter.zip" "$output/"

(
    cd "$output"
    unzip -tq "$name.zip"
    unzip -tq "$starter.zip"
    shasum -a 256 "$name.zip" "$starter.zip" > SHA256SUMS.txt
    shasum -a 256 -c SHA256SUMS.txt
)
