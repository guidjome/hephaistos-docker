#!/usr/bin/env bash
set -euo pipefail
for d in /opt/docker/sites/*/; do
  git -C "$d" pull --ff-only --quiet
done
