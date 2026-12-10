# Tendryl People Counter

> [!NOTE]
> This application was written with [Claude Code](https://claude.com/claude-code),
> Anthropic's AI coding agent, and tested on Tendryl hardware. It is a
> **reference solution**, meant as a starting point for further development or to use
> as is. Please contact [products@hellbender.com](mailto:products@hellbender.com) with
> inquiries regarding custom development needs.

The Tendryl People Counter turns the Hellbender Tendryl Camera into a highly
configurable on-edge people counting device. Everything runs on the Tendryl's CPU and
Hailo-8 AI accelerator, and no video or images are stored.

This application counts people in three ways:

- **People in view:** the total number of people your Tendryl can see in the scene.
- **Regions:** the number of people standing in a user-defined area, such as a queue,
  a counter or a room.
- **Tripwires:** the number of people that have crossed a user-defined line, in each
  direction, such as in and out of a doorway.

The application serves up a webpage on port 8080 that allows users to configure regions
and tripwires to track and view the data over the last 1 hour, 1 day, or 1 week.

<p align="center">
  <img src="docs/images/overview.png" width="70%" alt="The Overview page over an illustrated store: people tracked at two checkout queues and an entrance tripwire; people in view, today's peak and total; and a history chart">
</p>

## Install

You need a Tendryl running Hellbender's OS image, on a network your computer can reach.

**If the camera has internet**, on the camera:

```bash
git clone https://github.com/HellbenderInc/hellbender-tendryl-camera
cd hellbender-tendryl-camera/examples/tendryl-people-counter
./install.sh
```

**If it doesn't**, from a computer on the same network that has internet:

```bash
git clone https://github.com/HellbenderInc/hellbender-tendryl-camera
cd hellbender-tendryl-camera/examples/tendryl-people-counter
scripts/deploy.sh <user>@<camera-ip>
ssh -t <user>@<camera-ip> "cd tendryl-people-counter && ./install.sh --time $(date +%s)"
```

This copies only the people counter to `~/tendryl-people-counter` on the camera.
`$(date +%s)` sends your computer's time, because a camera without internet often
has the wrong time.

`install.sh` checks the camera's clock, the Hailo-8, camera and system packages, sets
everything up, and installs a service that starts on boot and restarts itself after a
failure. If the camera's clock or time zone differs from your computer's, it offers to
set them. It asks for your sudo password once, and ends by printing the dashboard's
address: http://\<camera-ip\>:8080.

From then on the counter runs all the time, with nothing left open on your computer.
To stop it, run `sudo systemctl stop people-counter` on the camera (or `disable --now`
to keep it from starting on boot); see [starting and stopping](docs/commands.md#starting-and-stopping).

## System Setup

1. **Aim the camera.** Open the dashboard and watch the live view while you position
   the camera. Mounted 3–4 m high and angled down, it sees people whole and separate,
   which is what makes counts accurate ([placing the camera](docs/setup.md#placing-the-camera)).
2. **Draw regions and tripwires.** On the **Config** page, press **New region** and
   click the corners of a floor area, or **New tripwire** and click either side of a
   doorway. Name them, set a minimum dwell for queues, and check the tripwire's arrow
   points the way that should count as "in".
3. **Press Save & reload.** Counting starts immediately, and the counts appear on the
   Overview and Regions & Tripwires pages.
4. **Collect data, then adjust.** After a day or so, compare the counts with what you
   saw and tune the settings on [the Config page](docs/configuration.md):

   | If you see… | Adjust |
   |---|---|
   | Passers-by counted in a queue | Raise the region's minimum dwell (`min_dwell_s`) |
   | Phantom people in an empty scene | Raise `tracker.high_confidence` (e.g. 0.45 → 0.55) |
   | People far from the camera missed | Lower `tracker.high_confidence` (e.g. 0.45 → 0.35) |
   | Someone standing on a tripwire counted more than once | Raise `analytics.tripwires.margin_px` |
   | Charts too coarse or too fine | Change `history.interval_s` (default 60 s) |

## Pages and Navigation

Navigate to http://\<camera-ip\>:8080 on a browser connected to the same network as the
Tendryl to view and manage the people counter application. It has three pages, explained
below:

| Page | Shows |
|---|---|
| **Overview** | The live view with every tracked person; people in view now, today's peak and today's total; each region's count and each tripwire's crossings; a history chart for 1 h, 24 h or 7 d. |
| **Regions & Tripwires** | A card for each region and each tripwire direction: the count now, the peak and when it happened, people seen, and a chart for 1 h, 24 h or 7 d. |
| **Config** | Draw and edit regions and tripwires on the live picture; edit the config file, with errors shown by line; clear stored history. |

<p align="center">
  <a href="docs/images/overview.png"><img src="docs/images/overview.png" width="23%" alt="The Overview page"></a>
  <a href="docs/images/regions.png"><img src="docs/images/regions.png" width="23%" alt="The Regions & Tripwires page"></a>
  <a href="docs/images/config.png"><img src="docs/images/config.png" width="23%" alt="The Config page"></a>
  <br>
  <sub>Overview · Regions &amp; Tripwires · Config (click to enlarge)</sub>
</p>

## Documentation

**Set up**
- [Setup guide](docs/setup.md): how counting works and where to put the camera
- [Regions and tripwires](docs/regions.md): drawing them, minimum dwell, directions
- [Configuration reference](docs/configuration.md): every setting

**Run it**
- [Commands](docs/commands.md): starting and stopping, status, export, clear history, updating, uninstalling
- [Troubleshooting](docs/troubleshooting.md)
- [Try it without a camera](samples/README.md): sample recordings with expected counts

**Build on it**
- [MQTT](docs/mqtt.md) and the [local API](docs/api.md): getting counts into other systems
- [Adding an analytics module](docs/adding-a-module.md): a new kind of count in one folder
- [Architecture](docs/architecture.md): how the code is organised, and why
- [Contributing](CONTRIBUTING.md)

## License

[Apache License 2.0](LICENSE). You may use, change and redistribute this code,
including in commercial and closed-source products, as long as you keep the
[license](LICENSE) and [NOTICE](NOTICE) files and mark the files you change.
