#!/usr/bin/env bash
set -euo pipefail

limit="$MANUAL_LIMIT"
tags=""

if [[ "$EVENT" == workflow_dispatch && "${PI5_DASHBOARD_ONLY:-false}" == true ]]; then
  if [[ "$limit" != rpi-pi5 || "${HEALTHCHECKS_ONLY:-false}" == true ]]; then
    echo "::error::Pi 5 dashboard-only deployment requires limit rpi-pi5 and no Healthchecks-only option"
    exit 1
  fi
  tags=pi_dashboard
elif [[ "$EVENT" == workflow_dispatch && "${HEALTHCHECKS_ONLY:-false}" == true ]]; then
  case "$limit" in
    rpi-pi4|rpi-pi5|rpi-zero) tags=external_healthchecks ;;
    *) echo "::error::Select exactly one Pi for a Healthchecks-only deployment"; exit 1 ;;
  esac
fi

if [[ "$EVENT" == push ]]; then
  limit=all
  changed=$(mktemp)
  if git merge-base --is-ancestor "$BEFORE" "$AFTER" 2>/dev/null &&
     git diff --name-only --no-renames -z "$BEFORE" "$AFTER" -- ansible/raspberry .github/workflows/ansible.yml > "$changed"; then
    pi_dashboard=false
    thermal_cam=false
    shared=false
    while IFS= read -r -d '' path; do
      case "$path" in
        ansible/raspberry/roles/pi_dashboard/*) pi_dashboard=true ;;
        ansible/raspberry/roles/thermal_cam/*) thermal_cam=true ;;
        *) shared=true ;;
      esac
    done < "$changed"

    # Missing or superseded runs can leave changes from an earlier push pending.
    if [[ "$shared" == false ]] && { "$pi_dashboard" || "$thermal_cam"; }; then
      previous=$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/workflows/ansible.yml/runs" \
        -f branch=main -f event=push -f status=success -f head_sha="$BEFORE" \
        --jq '.total_count' 2>/dev/null) || previous=0
      if [[ "$previous" =~ ^[1-9][0-9]*$ ]]; then
        hosts=()
        roles=()
        if "$pi_dashboard"; then hosts+=(rpi-pi4 rpi-pi5); fi
        if "$thermal_cam"; then hosts+=(rpi-zero); roles+=(thermal_cam); fi
        if "$pi_dashboard"; then roles+=(pi_dashboard); fi
        limit=$(IFS=,; echo "${hosts[*]}")
        tags=$(IFS=,; echo "${roles[*]}")
      fi
    fi
  fi
  rm -f "$changed"
fi

printf 'limit=%s\ntags=%s\n' "$limit" "$tags" >> "$GITHUB_OUTPUT"
echo "Deploy limit: $limit; tags: ${tags:-all}"
