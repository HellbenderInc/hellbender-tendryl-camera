# Defining regions and tripwires

There are two ways to count part of the scene, and you can use both together:

- A **region** counts the people *standing in* an area: a queue, a counter, a room.
- A **tripwire** counts the people *crossing* a line, in each direction: in and out of a
  doorway, up and down a corridor. Jump to [tripwires](#tripwires).

A **region** is a named area of the floor, drawn as a polygon on the camera picture.
The counter reports how many people are inside each region, and how many people are
in view but outside every region.

A person is inside a region when their **feet** are inside it: the bottom-centre of
their box. That is why regions should be drawn on the floor where people stand,
not around their heads. Regions may overlap; a person in two regions counts in both.

## Drawing regions on the dashboard

1. Open the dashboard (`http://<camera-ip>:8080`) and go to **Config**.
2. **Draw the region** on the live picture: press **New region** and click each corner
   of the floor area. Click the first corner again, or press Enter, to close the shape.
3. **Name it** in the box under the picture. For a queue, set **Count after … s in
   region** (`min_dwell_s`; see below).
4. **Adjust it:**
   - drag a corner to move it, or drag inside a region to move all of it;
   - click or drag the dot in the middle of an edge to add a corner;
   - double-click or right-click a corner to remove it;
   - use **Undo** (or Ctrl/Cmd+Z) to step back.
5. **Save.** The file text below the picture updates as you go. Press
   **Save & reload** to apply it. The counter picks it up within a second.

The editor rewrites only the `regions:` block of the file. Everything else, including
comments, stays as it was. Comments inside the `regions:` block itself are not kept.

## Writing regions by hand

Regions live in the config file:

```yaml
regions:
  - name: Checkout 1
    polygon: [[200, 500], [800, 500], [800, 1050], [200, 1050]]
    min_dwell_s: 5

  - name: Entrance
    polygon: [[1300, 300], [1700, 300], [1750, 1000], [1250, 1000]]
```

- `polygon` is three or more `[x, y]` points in camera-frame pixels: (0, 0) is the
  top-left corner and (1920, 1080) the bottom-right at the default size.
- **Finding coordinates:** hover over the picture on the Config page; the cursor
  readout under it shows the pixel position.

- **Region names** must be unique. They appear on the dashboard, in history and as keys
  in MQTT, so keep them short.

Save the file and the service reloads it. If something is wrong, the counter keeps
running on the last good config and reports the problem with its line number, on the
dashboard and in:

```bash
.venv/bin/python -m people_counter validate
```

## Queues: minimum dwell

`min_dwell_s` counts a person only once they have stayed inside the region for that
many seconds. People walking past or through the area aren't counted, so the number
reflects who is actually waiting. Five seconds works well for checkout queues.

The person's timer keeps running if they step outside for less than
`analytics.regions.exit_grace_s` (default 1 s). This stops people standing on the
edge from flickering in and out of the count.

Without `min_dwell_s`, a region counts everyone inside it immediately. Use that for a
doorway or an area you want to watch as a whole.

## Tips

- **Draw a little beyond the real edge.** Box positions jitter by a few pixels, so
  someone standing right on a region's boundary can flicker in and out of it.
- **Use the history.** The Regions & Tripwires page has a card for each region with its peak and
  when it happened, how many different people it counted, and a chart, over the last
  hour, 24 hours or 7 days.
- **Changing regions restarts dwell timers.** Whenever the regions change, everyone
  inside starts their dwell time again. This is harmless, but expect the queue count
  to dip for `min_dwell_s` seconds after you save.

## Tripwires

A **tripwire** is a line on the floor that counts the people who cross it, in each
direction: "in 132 · out 127 today". Use one across a doorway, a corridor or an aisle, where a region would only
tell you who is standing there.

**Drawing one:** on the Config page, press **New tripwire** and click where it starts and
where it ends, across the floor where people walk. An arrow shows which way counts
as **in**; press **Flip direction** to swap it. Name it, then **Save & reload**.

**By hand:**

```yaml
tripwires:
  - name: Front door
    points: [[700, 650], [1250, 650]]
```

Looking from the first point to the second, crossing towards the right-hand side
counts as "in". In the camera picture, a tripwire drawn left to right counts people walking
*down* the picture (usually towards the camera) as "in". Swap the points to swap the
directions.

How crossings are counted:

- **Feet.** Like regions, tripwires use where people's feet are, so draw them on the floor.
- **Not by standing on it.** Someone's side only changes once their feet are 20 px past
  the line (`analytics.tripwires.margin_px`), so a person waiting on the line, whose box
  jitters a little, isn't counted again and again.
- **Within the line.** Walking around the end of a tripwire isn't a crossing.
- **Totals restart at midnight** and survive restarts and config changes.

Where the counts go: the Overview lists today's in and out for each tripwire and draws
them on the live view; the Regions & Tripwires page has a card for each direction with
its crossings today, its busiest period and a chart over 1 h, 24 h or 7 d; MQTT sends
them under `tripwires`; history keeps crossings per minute.

**Placement matters most.** A crossing is only counted if the tracker follows the same
person from one side to the other. Mount the camera high and draw the tripwire where people
are fully visible, a metre or so inside the doorway rather than right at the edge of
the picture. People lost and picked up again with a new ID right on the line can be
missed.
