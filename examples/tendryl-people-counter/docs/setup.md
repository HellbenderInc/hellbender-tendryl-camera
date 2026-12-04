# Setup guide

Setting up a Tendryl People Counter has three parts: knowing how it counts, putting
the camera in the right place, and then
[drawing regions and tripwires](regions.md) on the dashboard. This page covers the
first two.

## How counting works

1. **Detect.** Each camera frame is scaled to 640×640 and run through YOLOX-S on the
   Hailo-8, which returns a box for every person.
2. **Track.** A tracker follows each person from frame to frame and gives them an ID,
   so one person stays one person as they move. A new person counts once they've been
   seen in 3 frames, and keeps their ID through brief misses.
3. **Locate.** Each person's position is their **feet**: the bottom centre of their box,
   where they stand on the floor. Regions and tripwires are drawn on the floor for
   this reason.
4. **Count.**
   - **People in view:** everyone being tracked.
   - **Regions:** people whose feet are inside the area. With a minimum dwell (e.g.
     5 s), only people who have stayed that long count, so passers-by are ignored.
   - **Tripwires:** a crossing is counted when someone's feet go from one side of the
     line to the other, between its ends. The direction decides "in" or "out", and
     someone standing on the line isn't counted again and again.
   - **People seen:** how many *different* people a count saw over a period. Someone
     who stays all day counts once, not once a minute.
5. **Store and publish.** Every minute (`history.interval_s`), each count's average,
   peak and people seen are saved on the camera for 30 days. The dashboard reads from
   there, and the same counts can be published over [MQTT](mqtt.md).

On a Tendryl this runs at 30 fps at 1080p, using about 17% of the CPU and 210 MB of
memory. Most counting errors come from people being hidden behind each other: someone
who is briefly hidden can be lost and found again as a "new" person. That's why where
the camera goes matters more than any setting.

## Placing the camera

The counter is most accurate when it sees every person whole and separate.

### Height and angle

- **Mount it high: 3–4 m**, looking down at about 30–60° from horizontal. From up
  there, people in a crowd overlap less, so each one stays visible and keeps their
  track ID.
- **Avoid desk height.** At head height, the nearest person blocks everyone behind
  them. They get lost and picked up again, which shows up as extra people in the
  unique counts and as brief double counts.
- **Avoid looking straight down,** unless you've swapped in a model trained on overhead
  views. The default model (YOLOX-S, trained on COCO) knows people best from the side
  and at an angle. Straight down, people look like heads and shoulders, and it misses
  more of them.

### Framing

- **Keep the floor in view.** Regions are drawn on the floor and test where people's
  feet are, so the area you want to count must show the floor, not just heads and
  shoulders.
- **Keep people big enough.** The model sees a 640×640 copy of the frame, so a person
  should be at least about 60 pixels tall in the 1920×1080 frame, which is around 20
  in the model's input. With the Tendryl's wide lens at 3–4 m, that covers people up
  to roughly 10–12 m away.
- **Keep bright windows out of the frame.** People against a bright window turn into
  silhouettes and are detected less well. Shoot along or away from windows.
- **Leave some margin.** Point the camera so the areas you care about are not right at
  the edge of the frame, where people are only partly visible.

### Light

Normal indoor lighting is fine. Very dim scenes add noise and missed detections. If an
empty scene shows phantom people (a coat on a chair, a poster), raise
`tracker.high_confidence` a little (say 0.45 → 0.55).

### Check the view

1. Open the dashboard's Overview while you aim the camera. It shows the live picture
   with a box, ID and foot dot on every person.
2. Walk the area. Each person should get one box that follows them smoothly, with an
   ID that doesn't change as they move, and their foot dot should be visible where
   you want to count.
3. Draw your regions and tripwires on the Config page.

NOTE: The live view shows the camera's picture to anyone who opens the dashboard. It is
never stored. Where video must not leave the camera, set `web.live_video: false` and
the dashboard draws the boxes on a blank frame instead. There is no login, so run it
on a network you trust, and set `web.config_read_only: true` if viewers shouldn't
change settings.

### Reference scenarios

| Scenario | Suggested placement |
|---|---|
| Lobby or open space | High in a corner, looking across the space |
| Checkout or food stall queues | Above and in front of the queues, looking along them, so people in a line don't hide each other |
| Entrance | Inside, above and to one side of the door, looking at the doorway at an angle, so people walking through are seen for a few metres |

## Next

[Draw regions and tripwires](regions.md) on the dashboard's Config page, then let it
count for a day and fine-tune with the [configuration reference](configuration.md).
For how the code is organised and why, see the [architecture overview](architecture.md).
