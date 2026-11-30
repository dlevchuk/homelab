#!/usr/bin/env bash
set -euo pipefail

ssh_dir="$RUNNER_TEMP/raspberry-ssh"
install -d -m 0700 "$ssh_dir"
printf '%s\n' "$SSH_PRIVATE_KEY" > "$ssh_dir/id_ansible"
chmod 600 "$ssh_dir/id_ansible"

# public key is used by the common role (authorized_key on every Pi)
ssh-keygen -y -f "$ssh_dir/id_ansible" > "$ssh_dir/id_ansible.pub"
echo "SSH_PUBLIC_KEY=$(cat "$ssh_dir/id_ansible.pub")" >> "$GITHUB_ENV"

PI4_PORT="${REMOTE_PORT:-7722}"
ZERO_PORT="${THERMAL_REMOTE_PORT:-22}"
PI5_PORT="${PI5_REMOTE_PORT:-22}"

touch "$ssh_dir/known_hosts"
chmod 600 "$ssh_dir/known_hosts"
inventory="$RUNNER_TEMP/raspberry-hosts.ini"

# Dynamic inventory: only reachable Pis are added.
# Groups are always declared (maybe empty), so plays for an offline
# host are skipped with a warning instead of failing the workflow.
: > "$inventory"
add_host() {
  local group="$1" name="$2" host="$3" port="$4"
  echo "[$group]" >> "$inventory"
  if [[ -n "$TAGS" && ",$LIMIT," != *",$name,"* ]]; then
    echo ""
    return
  fi
  if [ -n "$host" ] && nc -z -w 5 "$host" "$port" >/dev/null 2>&1; then
    if ! ssh-keyscan -T 5 -p "$port" -H "$host" >> "$ssh_dir/known_hosts" 2>/dev/null; then
      echo "::error::Could not capture the SSH host key for $name"
      exit 1
    fi
    echo "$name ansible_host=$host ansible_port=$port" >> "$inventory"
    echo "OK: $name ($host:$port) reachable"
  else
    if [[ -n "$TAGS" ]]; then
      echo "::error::$name is unreachable for scoped deployment"
      exit 1
    fi
    echo "::warning::$name ($host:$port) is unreachable, skipping"
  fi
  echo "" >> "$inventory"
}

add_host raspberry_pi4   rpi-pi4  "$REMOTE_HOST"         "$PI4_PORT"
add_host raspberry_zero  rpi-zero "$THERMAL_REMOTE_HOST" "$ZERO_PORT"
add_host raspberry_pi5   rpi-pi5  "$PI5_REMOTE_HOST"     "$PI5_PORT"

{
  echo "[raspberry:children]"
  echo "raspberry_pi4"
  echo "raspberry_zero"
  echo "raspberry_pi5"
  echo ""
  echo "[raspberry:vars]"
  echo "ansible_python_interpreter=/usr/bin/python3"
} >> "$inventory"

echo "--- Raspberry Pi inventory ---"
cat "$inventory"
