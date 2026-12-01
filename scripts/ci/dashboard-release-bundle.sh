#!/usr/bin/env bash
set -euo pipefail

version=${1:?provide an image version such as v1.0.0}
output=${2:?provide an output directory}
[[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]

mkdir -p "$output"
name="pi-dashboard-$version"
git archive --format=zip --output="$output/$name.zip" --prefix="$name/" \
    HEAD:ansible/raspberry/roles/pi_dashboard/files \
    Dockerfile README.md compose.yaml compose.release.yaml compose.history.yaml dashboard.example.json dashboard.schema.json \
    dashboard_config.py service_checks.py pi5_dashboard.py pi5_dashboard_history.py \
    favicon-pi4.png favicon-pi4.ico favicon-pi5-v2.png favicon-pi5-v3.ico static service-icons

(
    cd "$output"
    unzip -tq "$name.zip"
    shasum -a 256 "$name.zip" > SHA256SUMS.txt
    shasum -a 256 -c SHA256SUMS.txt
)
