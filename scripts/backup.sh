#!/usr/bin/env bash
set -euo pipefail
export RESTIC_REPOSITORY=/mnt/nas/backups/restic
export RESTIC_PASSWORD_FILE=/root/.restic-pass

# Vérifie que le NAS est bien monté
test -d "$RESTIC_REPOSITORY" || { echo "NAS non disponible"; exit 1; }

restic backup \
  /opt/docker \
  /etc/fstab /etc/ssh/sshd_config.d /etc/systemd/resolved.conf.d \
  --exclude /opt/docker/sites \
  --tag hephaistos

# Rétention : 7 jours, 4 semaines, 6 mois
restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
restic check
