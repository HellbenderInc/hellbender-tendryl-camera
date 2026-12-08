# Troubleshooting

Start with these two commands on the camera. They answer most questions:

```bash
.venv/bin/python -m people_counter status           # fps, counts, MQTT, config problems
journalctl -u people-counter -n 100 --no-pager      # the service's log
```

## Installing

**`install.sh` says packages are missing and `apt-get` fails.** The camera needs
internet to install packages. On a Tendryl they come with Hellbender's OS image; if
yours lacks them, connect the camera to the internet once and run `./install.sh`
again.

**`couldn't install paho-mqtt`.** The camera has no internet. Copy the code from a
computer that does, which also brings the package with it:
`scripts/deploy.sh <user>@<camera-ip>`, then run `./install.sh` on the camera.

**`no Hailo device (/dev/hailo0)`.** The Hailo-8 driver isn't loaded. Check with
`lspci | grep -i hailo` and `dmesg | grep -i hailo`. Reinstall `hailort` (it includes
the PCIe driver) and reboot.

**`ensurepip is not available` or `No module named 'ensurepip'`.** Use `./install.sh`,
which works without it. If you make a virtualenv yourself, use
`python3 -m venv --system-site-packages --without-pip .venv`.

**The virtualenv can't import `gi`, `cv2` or `hailo_platform`.** It was created without
`--system-site-packages`. Delete `.venv` and run `./install.sh` again.

**SSH says `REMOTE HOST IDENTIFICATION HAS CHANGED`.** This happens after the camera is
re-imaged. Run `ssh-keygen -R <camera-ip>` and connect again.

## The camera and counting

**`No frames from the camera` banner, fps 0.**
- **The camera is busy.** Another process may be holding it: a second copy of the
  counter, or `rpicam-hello`. Check with `ps aux | grep -E "people_counter|rpicam"`.
- **The camera isn't detected.** Check that `rpicam-hello --list-cameras` lists it. If
  not, check the ribbon cable and reboot.
- **It recovers by itself.** The counter restarts its pipeline automatically, with
  backoff, so a camera that comes back starts counting again on its own.

**Warnings with stack traces in the kernel log each time the counter starts.** About
40 `WARNING` entries mentioning `find_vma` and `hailo_vdma_buffer_map [hailo_pci]`
appear in `dmesg` when the counter starts, then stop. They come from a known issue in
Hailo's PCIe driver 4.23.0 on newer kernels, fixed in driver 4.24.0, and don't affect
counting.

**`Device busy` / `HAILO_OUT_OF_PHYSICAL_DEVICES`.** Another program is using the
Hailo-8. Only one process can use it at a time. Stop the other program, or a second
copy of the counter.

**Counts are too high.**
- **Brief double counts** usually mean people are hidden behind each other. Mount the
  camera higher; see [placing the camera](setup.md#placing-the-camera).
- **Phantom people in an empty scene:** raise `tracker.high_confidence` (e.g. to 0.55).
- **Unique-people counts read high** when the tracker loses people and picks them up
  again with new IDs. Mounting the camera higher fixes most of this.

**Counts are too low.**
- **People far away are missed:** lower `tracker.high_confidence` (e.g. to 0.35) and
  check that they are at least about 60 pixels tall in the frame.
- **People only count after a moment.** That's `tracker.min_hits` (3 frames), plus
  `min_dwell_s` for regions that have it.

**A region never counts anyone.** Regions test people's feet, not their bodies:
- **Feet out of frame:** if the region is above where people's feet are, or their feet
  are cut off at the bottom of the frame, they never count.
- **How to check:** on the Overview, each person has a dot at their feet. That dot must
  fall inside the region.

## Config

**My change was ignored.**
- **Check for problems:** look at the dashboard banner, or run
  `.venv/bin/python -m people_counter validate`. An invalid file is rejected and the last
  valid config keeps running.
- **Some settings need a restart:** `history.database`, `web.host`, `web.port` and
  `web.enabled`.

**The Config page can't save.** `web.config_read_only` is `true`, or the service user
can't write the file. Check with `ls -l config.yaml`.

## Dashboard

**The page doesn't load.**
- **Is it running?** Check with `systemctl status people-counter`.
- **Does it answer on the camera?** Run `curl http://127.0.0.1:8080/healthz` there.
- **Firewall:** if it answers locally but not from your computer, a firewall may be
  blocking port 8080.
- **Address in use:** another program holds the port, so set `web.port`.

**Live video doesn't appear.**
- **Is it turned off?** Check that `web.live_video` isn't `false`. Recordings (`source: replay`) have no video.
- **It pauses when hidden.** It streams only while the Overview or Config page is open
  in a visible tab.
- **Viewer limit:** at most 3 viewers can watch at once, so close other dashboard tabs.

**Times on the dashboard are wrong.** The camera's clock or time zone is off. Without
internet it has no time server to set its clock from, and a new or reflashed camera
can be months behind. Counts already stored keep the time they were stored with.
- **Set it from your computer:** run the installer again with your computer's time.
  It shows both times, offers to set the camera's clock, and saves it to the
  battery-backed clock. Add `--timezone <Area/City>` to fix the time zone too:
  `ssh -t <user>@<camera-ip> "cd tendryl-people-counter && ./install.sh --time $(date +%s)"`
- **Keep it right for good:** point the camera at a time server on your network. Set
  `NTP=<server>` in `/etc/systemd/timesyncd.conf`, then run
  `sudo systemctl restart systemd-timesyncd`.
- **Keeping it through restarts:** the battery-backed clock (`rtc-rv3028`) keeps the
  time through a power cut only on OS images that read it at boot (v0.2.6 or later).
  On older images the clock slips by however long the camera was off.
- **Wrong time zone:** the image defaults to Europe/London. Set yours with
  `sudo timedatectl set-timezone <Area/City>` (list them with `timedatectl list-timezones`),
  then restart the counter: `sudo systemctl restart people-counter`.

## MQTT

**`status` shows MQTT not connected.** The log says why:
- **Connection refused:** the host or port is wrong, or the broker isn't listening on
  the LAN.
- **Not authorised:** the username or password is wrong.
- **TLS errors:** check `tls.ca_file`, and that `host` matches the broker's certificate
  (`tls.insecure: true` skips the hostname check for test brokers only).

**Nothing arrives at the subscriber.** Subscribe to everything, which also shows the
actual device name in the topic:
`mosquitto_sub -h <broker> -t 'tendryl/people-counter/#' -v`.

## Reporting a bug

Include the output of `status`, the relevant log lines and, if counts look wrong, a
recording of the scene: `.venv/bin/python -m people_counter run --record scene.jsonl`
for a minute or two. It holds boxes only, no images, so it's safe to share.
