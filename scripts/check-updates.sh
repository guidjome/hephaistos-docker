#!/usr/bin/env bash
# Prévient via Telegram (hermes-maison) des mises à jour en attente sur l'hôte.
# N'envoie un message que si la situation a changé depuis la dernière notification.
set -euo pipefail

STATE_FILE="${HOME}/.cache/check-updates.state"
MAX_LINES=25

pkgs=$(LC_ALL=C apt list --upgradable 2>/dev/null | tail -n +2 | sort || true)
security=$(grep -c -- '-security' <<<"$pkgs" || true)
total=$(grep -c . <<<"$pkgs" || true)

reboot=""
if [[ -f /var/run/reboot-required ]]; then
  reboot="⚠️ Redémarrage requis"
  [[ -f /var/run/reboot-required.pkgs ]] && reboot+=" ($(sort -u /var/run/reboot-required.pkgs | paste -sd, -))"
fi

scheduled=""
if [[ -f /run/systemd/shutdown/scheduled ]]; then
  usec=$(sed -n 's/^USEC=//p' /run/systemd/shutdown/scheduled)
  mode=$(sed -n 's/^MODE=//p' /run/systemd/shutdown/scheduled)
  [[ -n "$usec" ]] && scheduled="⏰ ${mode:-shutdown} programmé le $(date -d "@$((usec / 1000000))" '+%a %d/%m à %H:%M')"
fi

state=$(printf '%s\n%s\n%s\n' "$pkgs" "$reboot" "$scheduled" | sha256sum | cut -d' ' -f1)
[[ -f "$STATE_FILE" && "$(cat "$STATE_FILE")" == "$state" ]] && exit 0

# Rien en attente : on mémorise l'état sans notifier
if [[ "$total" -eq 0 && -z "$reboot" && -z "$scheduled" ]]; then
  mkdir -p "$(dirname "$STATE_FILE")"
  echo "$state" > "$STATE_FILE"
  exit 0
fi

msg="🖥️ hephaistos — mises à jour"$'\n'
[[ -n "$reboot" ]] && msg+=$'\n'"$reboot"
[[ -n "$scheduled" ]] && msg+=$'\n'"$scheduled"
if [[ "$total" -gt 0 ]]; then
  msg+=$'\n'"📦 ${total} paquet(s) à mettre à jour, dont ${security} de sécurité :"$'\n'
  msg+=$(awk -F'[/ ]' '{ sec = ($2 ~ /-security/) ? " 🔒" : ""; printf "• %s %s%s\n", $1, $3, sec }' <<<"$pkgs" | head -n "$MAX_LINES")
  [[ "$total" -gt "$MAX_LINES" ]] && msg+=$'\n'"… et $((total - MAX_LINES)) autre(s)"
fi

docker exec -i hermes-maison hermes send -q --to telegram <<<"$msg"

mkdir -p "$(dirname "$STATE_FILE")"
echo "$state" > "$STATE_FILE"
