# Instrument modules, machine photos and the fullscreen wall (LEM v5.0.0)

Date: 2026-12-10. Approved by Ryan on the mockup canvas
(https://claude.ai/artifact/5wt6czSg5UYhNs8GgDDEuo): "Looks great build it".

## Why

Ryan's whiteboard: every instrument is a **module**. It shows its name, a picture
of the machine, and QC / PM / CAL boxes. Its checks show as
`MIN —|— TARGET —|— MAX [RESULT]` range bars with a coloured result box. He
called the current list "super... bad" and wants GC hub's look: big name, big
picture, status you can read from across the room, and a fullscreen mode that
scales to the TV.

## What changes

### 1. Equipment profile and photo (new, LEM-only)

* New store table `lem_equipment_profile(machine_uid PK, manufacturer, model,
  serial_number, photo_ext, photo_version, photo_credit, updated_at, updated_by)`,
  declared by `equipment_profile.py` and added to `snapshot_service.SCHEMA_DDL`
  (a NEW table: no `SCHEMA_MIGRATIONS` entry). It is not a snapshot arm: it is
  read on demand from the local store and held in memory, refreshed on every
  write this server makes (only this server writes it). A store without the
  table (a read-only candidate boot on an older store) reads as "no profiles",
  the one honest degrade.
* Benches never see it. `lem_machine_config` is the bench's config and a bench
  save would drop keys it does not know, so identity does not live there.
* **Photo bytes on disk, metadata in the row**, the `equipment_documents` order:
  save writes bytes (temp file + `os.replace`) then the row; delete removes the
  row then the bytes. The path is derived from the uid (slug + hash) and the
  sniffed type, never from a name the client sent. Root: `photos/` beside the
  store file (`C:\ASAPApps\lem\store\photos\` in production), so a deploy that
  swaps release folders never touches them. PNG, JPEG and WebP by magic bytes,
  8 MB at most. A read-only store refuses uploads and edits with a sentence.
* Routes (signed in for writes, as every other edit):
  * `GET /instruments/<uid>/photo` serves the file (`?v=<photo_version>` cached a
    year, otherwise `no-cache`); 404 when there is none.
  * `POST /api/ui/instruments/<uid>/photo` multipart `photo` (+ optional
    `credit`); `DELETE` the same path removes it.
  * `POST /api/ui/instruments/<uid>/profile` JSON `{manufacturer, model,
    serial_number}`, each trimmed, at most 80 characters.
* `/api/ui/instruments` rows and the record payload gain
  `profile: {manufacturer, model, serial_number, credit}` and
  `photo: "/instruments/<uid>/photo?v=…" | null`. `/api/machines` is untouched
  (GC hub reads it byte for byte).

### 2. The module (Instruments list)

* Each instrument is a module: name (largest text), manufacturer + model, serial
  number ("No serial number yet" when blank), the solid state pill, the machine
  photo sitting straight on the card (no box, no border, never cropped), and
  three boxes **QC / PM / CAL**, then one line saying why, and when QC last ran.
* `ui_instruments.boxes(m, ready)` decides the three boxes server side, so the
  list, the wall and the record cannot disagree: QC In spec (good) / Out of spec
  (bad) / Due (warn) / No verdict (warn) / Paused (bench stopped, muted) / None
  set (no QC assigned); PM and CAL from the maintenance tasks of that kind:
  Overdue / Due soon (warn), Due <day> (good), Not set.
* **Solid status colours** (Ryan: tints "fade into the background"): filled
  pills and boxes with dark text, a 2px border in the state colour, Attention
  and Stop cards carry a top bar. No data stays grey and dashed.
* Hover a module to see its checks as range bars; click (or tap) pins it open,
  Escape or a second click closes. Range bar: the band min..max, ticks at min,
  target and max with their numbers, a dot at the result, and the result in a
  box filled green in spec, red out, grey with none. The scale pads 30% of the
  band either side and clamps the dot to 1..99%. `checkcard.js` draws it.
* Groups worst first (Stop, Attention, No data, Ready) as today. The
  Needs-you card STAYS above the list (decided while building, 2026-12-10):
  the mockup left it out, but its tiles carry the "Next: ..." step and the
  "Show them" filter, which neither the chips nor the group headings say, and
  dropping a working feature to match a picture is the regression Ryan named
  with the sling. The floor map keeps its Needs-you column.
* The list takes the window (no 1240px reading width), like the floor map, so
  a 1920 desk shows four modules across. A line under the chips says "Hover a
  module for its checks. Click to keep them open." (hidden on touch screens
  and in the Maintenance table).
* Maintenance view keeps its table (due dates compare down a column).

### 3. Fullscreen = the wall

* A **Fullscreen** button in the Instruments top bar turns the same page into
  the wall: no sidebar, a header with the lab's verdict, live clock and Exit,
  and every module scaled to fit the screen with no scrolling (columns and rows
  chosen from the count and the screen's shape). It asks the browser for real
  fullscreen too; Escape or Exit leaves it.
* The header and footer scale with the screen (14px at 1080p, 28px on a 4K
  TV at 100%) and stay on one line; the modules' size cap grows with the
  screen too, so a 4K wall is filled rather than stopped at 1080p's size.
  Below 900px wide there is no screen to fit: the modules flow and scroll.
* `/wall` with no query opens that wall (a TV bookmark). `/wall?show=…`, `/floor`
  and `/qc` keep answering exactly as before.

### 4. The record

* The hero shows the photo (Replace photo… / Remove when signed in, with the
  credit under it when there is one), and a row: Equipment name, Manufacturer,
  Model, Serial number, with **Edit details…** (signed in).

### 5. QC page

* Each instrument's group on QC › Checks carries its photo beside its name.

## Not changing

Readiness rules, QC verdicts, `/api/machines`, `/api/live`, bench contract,
transfer. MAJOR because the display changes for everyone and a new `lem_*`
table appears (RELEASING.md §2).

## Testing

TDD: pytest for the profile store (save/read/delete order, sniffing, size cap,
read-only refusal, missing table), the routes (401, 400, 413, 404, cache
headers), `boxes()`, and the payloads; node tests for the range-bar maths and
the fit-to-screen grid; Selenium for the module, the pinned popover, the
fullscreen wall fitting 18 modules at 1920x1080 without scrolling, and the
record's upload and edit. Then all suites, a dev smoke boot, and a read-only
candidate boot on a store made by v4.4.0.
