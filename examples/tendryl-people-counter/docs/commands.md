# Commands

On the camera, in the app's folder, run:

```bash
.venv/bin/python -m people_counter <command>
```

| Command | Does |
|---|---|
| `status` | Live counts, fps and any config problems from the running service. `--json` for the full state. |
| `validate` | Checks the config file and lists each problem with its line |
| `export --range 24h -o history.csv` | Exports history as CSV (`1h`, `24h`, `7d` or `all`) |
| `clear-history` | Deletes all stored history, after asking (`--yes` to skip the question). Also on the dashboard's Config page, under **Data**. |
| `run --print` | Counts in the foreground and prints counts every second. The service runs this for you; [stop the service](#starting-and-stopping) first. |

Every command takes `-c <file>` to use a config file other than `config.yaml`.

## Starting and stopping

Once installed, the counter runs all the time as the systemd service
`people-counter`: it starts when the camera boots and restarts itself within a few
seconds after a failure. You don't need to keep a terminal or browser open.

On the camera:

| To | Run |
|---|---|
| See whether it's running | `systemctl status people-counter` |
| Follow its log | `journalctl -u people-counter -f` |
| Stop it until the next boot | `sudo systemctl stop people-counter` |
| Start it again | `sudo systemctl start people-counter` |
| Restart it | `sudo systemctl restart people-counter` |
| Stop it for good (it won't start on boot) | `sudo systemctl disable --now people-counter` |
| Turn starting on boot back on | `sudo systemctl enable --now people-counter` |

While it's stopped, nothing is counted, the dashboard and MQTT go quiet, and the
charts show a gap. Your config and stored history are kept, and the interval in
progress is saved as it stops.

Use `systemctl`, not `kill` or Ctrl+C: the service is set to restart, so a killed
counter is back within 3 seconds. To run it by hand instead (`run --print`, above),
stop the service first, because only one program can use the camera at a time.

**Without a terminal**, there is no stop button on the dashboard. Powering the camera
off stops the counter, and it starts again when the camera powers back on. Pulling the
power loses at most the interval in progress (a minute by default).

Config changes don't need a restart: the counter reloads `config.yaml` within a second
of it changing. The exceptions are listed in the
[configuration reference](configuration.md).

## Updating

On the camera, if it has internet:

```bash
git pull && ./install.sh
```

Without internet on the camera, run `scripts/deploy.sh <user>@<camera-ip>` again from
your computer, then `./install.sh` on the camera. Either way your `config.yaml` and
history are kept.

## Uninstalling

```bash
sudo systemctl disable --now people-counter
sudo rm /etc/systemd/system/people-counter.service && sudo systemctl daemon-reload
rm -rf ~/tendryl-people-counter      # the code, config and history
```

That last line is for a copy installed with `scripts/deploy.sh`. If you cloned
on the camera, delete `~/hellbender-tendryl-camera` instead (or just its
`examples/tendryl-people-counter` folder).
