#!/usr/bin/env bash
# Copy this checkout to a Tendryl over SSH and run ./install.sh --no-service there.
# Works when the camera has no internet: Python wheels are downloaded here first.
#
#   scripts/deploy.sh <user>@<camera-ip> [remote_dir]
set -euo pipefail

target="${1:?usage: scripts/deploy.sh user@host [remote_dir]}"
remote_dir="${2:-tendryl-people-counter}"
here="$(cd "$(dirname "$0")/.." && pwd)"

# Pure-Python wheels only, so the same files work on the camera's aarch64 Python.
mkdir -p "$here/vendor"
python3 -m pip download --quiet --only-binary=:all: --no-deps --dest "$here/vendor" \
  "paho-mqtt>=2.0,<3"

# The camera's own config, history and backups are never overwritten or deleted.
rsync -az --delete \
  --exclude .git --exclude .venv --exclude data/ --exclude '__pycache__' \
  --exclude '.pytest_cache' --exclude '.ruff_cache' --exclude hailort.log --exclude .DS_Store \
  --exclude 'config.yaml*' --exclude 'config.json*' \
  "$here/" "$target:$remote_dir/"

# Then run the installer there, without the service (re-run ./install.sh on the
# camera to install it; that step needs your sudo password). It gets this computer's
# time and time zone, and offers to set the camera's if they differ.
tz="$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*zoneinfo/||p')"
ssh -t "$target" "cd '$remote_dir' && ./install.sh --no-service --time $(date +%s)${tz:+ --timezone '$tz'}"
