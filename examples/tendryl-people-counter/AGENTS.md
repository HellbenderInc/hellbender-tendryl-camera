# Notes for AI coding assistants

This file is for AI assistants (Claude Code, Codex, Copilot and others) that install,
run or change the Tendryl People Counter for someone. People should start with the
[README](README.md).

## Installing on a camera

- **Check for internet first.** A Tendryl plugged straight into a computer usually has
  none. Then install from the computer: `scripts/deploy.sh <user>@<camera-ip>`, then
  `./install.sh` on the camera (README, "Install"). Cloning on the camera only works
  when it is online.
- **SSH login.** If key login is refused, ask the person to run
  `ssh-copy-id <user>@<camera-ip>` themselves. Never ask for their password in chat.
- **`sudo` is the person's step.** `install.sh` uses `sudo` once, to install packages,
  set the clock and install the systemd service. Give them the command to run, with
  their computer's time and time zone, for example
  `ssh -t <user>@<camera-ip> "cd tendryl-people-counter && ./install.sh --time $(date +%s) --timezone America/New_York"`.
  It asks before changing the clock or time zone.
- **`sudo` may seem passwordless when it isn't.** The Tendryl OS image shares one
  `sudo` login across all sessions of a user for 15 minutes. If `sudo -n true`
  succeeds, someone typed the password recently; it is not a setting, so don't record
  it as one.
- **Check it worked:** `systemctl status people-counter`,
  `.venv/bin/python -m people_counter status` on the camera, and
  `http://<camera-ip>:8080/healthz` (200 while frames are flowing).
- **Then tell them** how to place the camera and draw regions and tripwires: README,
  "System Setup", and [docs/setup.md](docs/setup.md).

## Known, and not a problem

- **Kernel warnings at start.** About 40 stack traces from `hailo_pci` in `dmesg`
  each time the counter starts come from Hailo's driver, not this code. See
  [troubleshooting](docs/troubleshooting.md).
- **The clock can be wrong.** A new or reflashed Tendryl can be months behind, and the
  time zone defaults to Europe/London. `install.sh --time` offers to fix both (above).
  Otherwise see troubleshooting, "Times on the dashboard are wrong". Don't change the
  clock or time zone without asking.

## Working on the camera

- **The service runs all the time** and restarts itself (`Restart=always`), so
  `kill` doesn't stop it. Use `sudo systemctl stop people-counter`; see
  [docs/commands.md](docs/commands.md).
- **Don't find it by name over SSH.** `pgrep -f people_counter` or `pkill -f` run
  through `ssh` also match the SSH command's own shell, whose command line holds the
  same words. Use `systemctl show -p MainPID people-counter` instead.
- **Only one process can use the camera and the Hailo-8.** Stop the service before
  running `rpicam-hello` or a second copy of the counter.
- **Uninstalling** is three commands in [docs/commands.md](docs/commands.md).

## Changing the code

- Everything after inference runs on recorded detections, so tests need no camera:
  `.venv/bin/ruff check .`, `.venv/bin/black --check .`, `.venv/bin/pytest`.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md): permissive-license dependencies only,
  never store or send images of people, and update the docs with the code.
