#!/usr/bin/env bash
# One-command install for the Tendryl People Counter. Run it on the Tendryl, from
# this folder:
#
#   ./install.sh                 # check/install dependencies, set up, start the service
#   ./install.sh --no-service    # everything except the systemd service
#
# It is safe to run again (after an update, say): every step checks before it acts.
# Steps that need root (apt, systemd) ask for your sudo password.
set -euo pipefail

cd "$(dirname "$0")"
here="$PWD"
service=1
for arg in "$@"; do
  case "$arg" in
    --no-service) service=0 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
  esac
done

bold=$'\e[1m'; red=$'\e[31m'; green=$'\e[32m'; reset=$'\e[0m'
[ -t 1 ] || { bold=; red=; green=; reset=; }
step() { echo "${bold}==> $*${reset}"; }
ok()   { echo "    ${green}ok${reset}  $*"; }
die()  { echo "${red}error:${reset} $*" >&2; exit 1; }

# ── 1. System packages ─────────────────────────────────────────────────────────
# Everything heavy comes from the OS image's apt repositories, not pip: the Hailo
# runtime and its GStreamer elements, the model files, libcamera, OpenCV and PyYAML.
step "Checking system packages"
packages=(
  hailort python3-hailort hailo-tappas-core hailo-models  # Hailo-8 runtime, GStreamer elements, models
  gstreamer1.0-libcamera gstreamer1.0-plugins-base python3-gi  # camera capture
  python3-opencv python3-yaml python3-pip                 # image encoding, config, installer
)
missing=()
for p in "${packages[@]}"; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || missing+=("$p")
done
if [ ${#missing[@]} -eq 0 ]; then
  ok "all ${#packages[@]} packages installed"
else
  echo "    missing: ${missing[*]}"
  sudo apt-get update -qq || die "apt-get update failed. Is the camera online? See docs/troubleshooting.md"
  sudo apt-get install -y "${missing[@]}" \
    || die "could not install ${missing[*]}. On a Tendryl these come with Hellbender's OS image."
  ok "installed ${missing[*]}"
fi

# ── 2. Hardware ────────────────────────────────────────────────────────────────
step "Checking the Hailo-8 and camera"
[ -e /dev/hailo0 ] || die "no Hailo device (/dev/hailo0). Check the hailort PCIe driver: see docs/troubleshooting.md"
ok "Hailo device /dev/hailo0"
gst-inspect-1.0 hailonet > /dev/null 2>&1 || die "GStreamer can't find 'hailonet' (hailo-tappas-core)"
ok "GStreamer Hailo elements"
# Read the camera list first, then search it: piping straight into `grep -q` lets grep
# quit early, rpicam-hello dies of SIGPIPE, and pipefail turns that into a failure.
cams="$(rpicam-hello --list-cameras 2>/dev/null || true)"
if grep -q '^[0-9] :' <<<"$cams"; then
  ok "camera: $(grep -m1 '^[0-9] :' <<<"$cams" | sed 's/^[0-9] : //')"
else
  echo "    warning: no camera found by libcamera. Fine for RTSP/file input; see docs/troubleshooting.md"
fi

# ── 3. Python environment ──────────────────────────────────────────────────────
step "Setting up the Python environment (.venv)"
python3 -c 'import sys; assert sys.version_info >= (3, 11)' || die "Python 3.11 or newer is required"
if [ ! -x .venv/bin/python ]; then
  rm -rf .venv
  # --system-site-packages: GStreamer, Hailo, OpenCV and PyYAML come from apt (above).
  # --without-pip: some images ship Python without ensurepip; the system pip installs into it.
  python3 -m venv --system-site-packages --without-pip .venv
fi
pip_install() { python3 -m pip --python .venv/bin/python install --quiet --disable-pip-version-check "$@"; }
if .venv/bin/python -c 'import paho.mqtt' 2>/dev/null; then
  ok "paho-mqtt already installed"
elif [ -d vendor ] && pip_install --no-index --find-links vendor paho-mqtt 2>/dev/null; then
  ok "paho-mqtt installed from vendor/ (offline)"
elif pip_install "paho-mqtt>=2.0,<3"; then
  ok "paho-mqtt installed from PyPI"
else
  die "couldn't install paho-mqtt. Without internet, run scripts/deploy.sh from a computer that has it."
fi
.venv/bin/python -c 'import gi, cv2, yaml, hailo_platform' \
  || die "the virtualenv can't import the system packages (gi, cv2, yaml, hailo_platform)"
ok "Python $(.venv/bin/python -c 'import platform; print(platform.python_version())')"

# ── 4. Config ──────────────────────────────────────────────────────────────────
step "Checking the config file"
if [ -f config.yaml ] || [ -f config.json ]; then
  ok "keeping your existing config"
else
  cp config.example.yaml config.yaml
  ok "created config.yaml from config.example.yaml"
fi
config=config.yaml; [ -f config.yaml ] || config=config.json
.venv/bin/python -m people_counter validate --config "$config" \
  || die "$config has problems (listed above). Fix them and run ./install.sh again."

# ── 5. Service ─────────────────────────────────────────────────────────────────
if [ "$service" = 1 ]; then
  step "Installing the systemd service"
  # Stop a copy started by hand, which would hold the camera.
  pkill -u "$(id -un)" -f '^\.venv/bin/python -m people_counter run' 2>/dev/null && sleep 2 || true
  sed -e "s|@USER@|$(id -un)|g" -e "s|@DIR@|$here|g" -e "s|@CONFIG@|$here/$config|g" \
    deploy/people-counter.service | sudo tee /etc/systemd/system/people-counter.service > /dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --quiet people-counter
  sudo systemctl restart people-counter
  ok "people-counter.service enabled (starts on boot, restarts on failure)"

  port=$(.venv/bin/python - "$config" <<'EOF'
import sys
from people_counter.config.loader import load_config
print(load_config(sys.argv[1], check_files=False).web.port)
EOF
)
  printf "    waiting for the dashboard"
  for _ in $(seq 30); do
    if python3 -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$port/healthz', timeout=1)" 2>/dev/null; then
      echo
      ip=$(hostname -I | awk '{print $1}')
      echo
      echo "${green}${bold}Done.${reset} Open ${bold}http://$ip:$port${reset} in a browser on the same network."
      echo "Logs: journalctl -u people-counter -f    Status: .venv/bin/python -m people_counter status"
      exit 0
    fi
    printf "."; sleep 1
  done
  echo
  die "the service didn't answer on port $port. Check: journalctl -u people-counter -n 50"
else
  echo
  echo "${green}${bold}Done.${reset} Start counting with: .venv/bin/python -m people_counter run --print"
  echo "Install the service later with ./install.sh (no options)."
fi
