#!/bin/bash
# One-time root setup for the "ha" hostname. Run: sudo bash install.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
cp /etc/hosts /etc/hosts.bak-ha-hostname
install -o root -g root -m 755 "$DIR/ha-hosts-set" /usr/local/sbin/ha-hosts-set
tmp=$(mktemp)
echo 'user ALL=(root) NOPASSWD: /usr/local/sbin/ha-hosts-set' > "$tmp"
visudo -cf "$tmp" >/dev/null
install -o root -g root -m 440 "$tmp" /etc/sudoers.d/ha-hosts-set
rm -f "$tmp"
/usr/local/sbin/ha-hosts-set 192.168.1.x
getent hosts ha
echo "OK - ha hostname installed"
