# VitaShield (minibia-bot)

[![CI](https://github.com/JoseViccaro/minibia-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/JoseViccaro/minibia-bot/actions/workflows/ci.yml)

An observable, modular, safety-first agent prototype for the 2D grid MMO
**MiniBia**. It perceives the game client from the screen, builds a
structured `GameState`, and decides through a deterministic state machine.
It is designed to fail closed: when perception is unreliable, it does not
act on invented state.

> **Current status:** working prototype, not yet a reliable autonomous bot.
> The dashboard, mode system, fail-closed perception, navigation/combat
> logic and test suite (CI on Windows and Linux, Python 3.9 and 3.12) are
> implemented. Absolute player position is **not tracked yet**, so live
> movement stays blocked until position tracking lands; healing/attacking
> can use their own reliable inputs. Calibration against the real client
> is still pending. See [Limitations](#limitations) and
> [Roadmap](#roadmap).

---

## Architecture overview

```text
[ Screen / Perception ]
         │
         ▼
[ GameState Snapshot ] ──► [ WorldModel (Grid & Danger Graph) ]
         │                              ▲
         ▼                              │
[ Decision Engine & FSM ] ──────────────┤
         │
         ▼
[ Navigation & A* ]
         │
         ▼
[ Game Interface (Control) ]  <-- No-op in OBSERVE_ONLY mode
```

| Package | Responsibility |
|---|---|
| `core/` | Domain models (`Tile`, `Position`, `Entity`, `PlayerState`, `GameState`), mode permissions, exceptions, `Protocol` contracts |
| `perception/` | Screen capture and detectors (vitals, battle list, tiles, inventory) producing `GameState` with per-subsystem quality |
| `mapping/` | `WorldModel` grid, danger matrix, map/route recording |
| `decision/` | Deterministic state machine, combat and healing logic |
| `navigation/` | A* pathfinding, route following, stuck detection/recovery |
| `control/` | Actuation layer; strict no-op in `OBSERVE_ONLY`, Windows input for active modes |
| `storage/` | SQLite persistence for maps, routes and telemetry |
| `ui/` | Local web dashboard (FastAPI + WebSockets) with token auth |
| `app/` | Configuration, logging, CLI entry point and agent lifecycle |

Design notes and historical specs live in [`openspec/`](openspec/).

---

## Getting started

### Requirements

- Python 3.9 or higher
- Windows for active-mode actuation and live capture of the game client
  (other platforms run tests, simulation, and `OBSERVE_ONLY` degradation)

### Installation

```bash
git clone https://github.com/JoseViccaro/minibia-bot.git
cd minibia-bot

python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows (PowerShell):
# .venv\Scripts\Activate.ps1

pip install -e ".[dev,dashboard,perception]"

cp .env.example .env   # Windows: copy .env.example .env
```

Extras: `dev` (pytest, httpx for dashboard tests), `dashboard`
(FastAPI/Uvicorn + Pillow/NumPy for stream frames), `perception`
(NumPy/OpenCV/Pillow/MSS). Install only what you need, e.g.
`pip install -e ".[dashboard]"` for the dashboard alone.

### Running the tests

```bash
python -m pytest -q -p no:cacheprovider
```

CI runs the full suite on Ubuntu and Windows with Python 3.9 and 3.12.

### Running the dashboard

```bash
python -m app.main --dashboard
```

This opens `http://127.0.0.1:8000` in your browser (override with
`--host`/`--port` or `DASHBOARD_HOST`/`DASHBOARD_PORT` in `.env`).
If `DASHBOARD_TOKEN` is unset, opening the loopback dashboard in a local
browser creates an HttpOnly local-session cookie automatically; no token
has to be copied between browsers or people. See
[Dashboard security](#dashboard-security).

### VitaShield app (macOS, no Terminal)

Double-click `packaging/macos/Instalar Minibia Assist.command`
(right-click > Open if macOS blocks it). It backs up `.env` and
profiles, updates this repo, and creates **Minibia Assist.app** (VitaShield; the .app keeps its
original name so macOS permissions already granted are kept)
and **Parar Minibia Assist.app** in `~/Applications`. Opening the
app starts the dashboard in the background under a watchdog
(restarts on crash, bounded), opens the browser already logged
in via a one-time local code (no token copying, token never in a
URL), and optionally starts at login (LaunchAgent, off by
default). Stop it from the dashboard button or the stop app.

The dashboard banner always says whether healing is ready or
exactly what blocks it (game not foreground, chat unlocked,
unreliable vitals, missing Accessibility/Screen Recording
permission, paused, wrong mode). Startup health checks run on
every launch; the file log is human-readable and rotating
(`LOG_MAX_BYTES`/`LOG_BACKUP_COUNT`). See
[`packaging/macos/README.md`](packaging/macos/README.md).

### Running the bot (observe only)

The default mode is `OBSERVE_ONLY`: it perceives and logs but never sends
keyboard/mouse input.

```bash
python -m app.main
```

For a simulation run without the game client, use explicit mock
perception (never used as a silent fallback):

```bash
python -m app.main --mock
# or set PERCEPTION_SOURCE=mock in .env
```

Configuration is read from `.env`; see [`.env.example`](.env.example) for
all variables. Invalid values fail at startup with an error naming the
variable and the expected range.

### Character profiles

Like commercial cavebots, configuration is per character. The
dashboard's **CHARACTER PROFILE** panel lists profiles stored in
`data/profiles.json` (`PROFILES_PATH`), seeded on first use with
Impulso (fullscreen, heal-only `MANUAL_ASSIST`, F3 at 75% HP) and
Tritenks (Safari layout, `CAVEBOT`, F1/F3/F6, dwarfs/rotworms).
Each profile carries layout, allowed/initial mode, attack/heal/
mana-burn hotkeys, HP/mana thresholds, known creatures, associated
route, plus validated heal rules, per-creature targeting rules and
cave-script actions (walk/stand/rope/shovel/ladder/wait/
check_supplies/label/goto).

Since phase 2 those rules and scripts **execute**: heal rules fire
by priority with per-rule hotkey/cooldown/mana gate in both the tick
policy and the 5 Hz fast-heal thread (log: `rule=<name>`);
targeting rules order the attacker queue by creature priority and
support `ignore`, `only_if_attacking`, a per-creature spell hotkey
(cast once per target), `keep_distance` and
`ignore_if_unreachable=false` (loot is recorded as data only). The
cave-script executor runs actions step by step from the dashboard
(**▶/⏸/↺ Script**, `POST /api/script/start|pause|reset`): it pauses
during combat, delegates `walk` to click navigation + WASD fallback
+ stuck recovery, and fails closed -- `rope`/`shovel`/`ladder`
without an explicit hotkey and `check_supplies` with unknown
inventory pause with a visible reason instead of improvising.
Starting a script requires a confirmed profile and a mode that can
move, so a heal-only profile can never run one. Without a profile
(or without rules) behaviour is exactly the legacy `.env` one.

Selecting a profile is safe by construction: the bot pauses, forces
`OBSERVE_ONLY` and shows the profile summary; the profile's initial
mode only activates after pressing **Confirm character**, and modes
outside the profile's allowed ceiling are rejected (Impulso can
never enter `CAVEBOT` until its profile is edited to allow it).
Editing the active profile requires re-confirmation. **Use .env**
clears the profile and restores the plain `.env` configuration,
which remains fully supported when no profile is selected.
`ACTIVE_PROFILE=impulso` in `.env` preselects a profile at startup,
still pending dashboard confirmation.

---

## Operating modes

Each mode grants an explicit actuation ceiling (`MODE_PERMISSIONS` in
`core/models.py`); the fail-closed perception policy can still block an
allowed action when perception is unreliable.

| Mode | Move/navigate | Attack | Heal | Stuck recovery |
|---|---:|---:|---:|---:|
| `OBSERVE_ONLY` | – | – | – | – |
| `MANUAL_ASSIST` | – | – | ✓ | – |
| `TARGETING_ONLY` | – | ✓ | ✓ | – |
| `CAVEBOT` | ✓ | ✓ | ✓ | ✓ |
| `AUTONOMOUS` | ✓ | ✓ | ✓ | ✓ |

Stopping is always allowed. `MANUAL_ASSIST` is heal-only for now: there
is no notion of a user-selected target yet, so it never attacks or
moves. `TARGETING_ONLY` fights in place without autonomous navigation
or target pursuit. Switching modes at runtime swaps the real control
interface; switching to `OBSERVE_ONLY` stops actions immediately. If
an active mode cannot be honoured (e.g. not running on Windows), the
bot degrades to `OBSERVE_ONLY` and the dashboard shows the effective
mode plus the degradation reason instead of pretending to be active.

Set the starting mode with `BOT_MODE` in `.env`, or switch it from the
dashboard. Movement uses WASD by default (`MOVE_KEYS=wasd`, W/A/S/D =
north/west/south/east, as in the Minibia web client); set
`MOVE_KEYS=arrows` for an arrow-key client. `MOVE_PRESS_MS` (default
150) is how long each movement key is held for one tile step.

## Perception reliability (fail closed)

Every `GameState` carries per-subsystem quality (`capture`, `vitals`,
`battle`, `tiles`, `inventory`, `position`). Detector failures report
unknown values instead of invented healthy ones: no full HP on vitals
failure, no "empty battle list" on battle-detector failure, and no
walkable tile grid on decode failure. Low-confidence tiles are dropped
before reaching the WorldModel.

If any critical subsystem (`capture`, `vitals`, `battle`) is not
reliable, the agent does not heal, attack, recover or follow a route on
that tick; it resumes automatically when perception is reliable again.
Degraded `tiles` (e.g. a dark cave) gate movement only: healing and
attacking continue on their own reliable inputs.
Position tracking starts from a manually calibrated tile
(`INITIAL_POSITION_X/Y/Z`) and updates only on measured viewport
displacement between frames, with decaying confidence and drift. Without
calibration, or once confidence falls below the reliability floor,
movement stays blocked in live mode while healing/attacking can use
their own reliable inputs. Battle-list entities carry unknown
coordinates explicitly instead of the player's tile. Dashboard telemetry shows unknown HP/coords as
unknown and distinguishes battle-detector failure from "no enemies".

Mock perception is simulation only: enable it explicitly with
`PERCEPTION_SOURCE=mock` or `--mock`. If live perception fails to start,
the agent stays non-operational and logs the error instead of silently
using synthetic data.

## Cavebot alerts and vitals policy

The decision layer watches for the events that must reach the operator
and keeps vitals ahead of everything else:

- **Alerts** (`decision/alerts.py`): typed events for a player
  appearing in the battle list, a GM appearing or writing, a private
  message, and a local-chat mention of your character. A player
  alerts once on appearance (not every tick), repeats are suppressed
  by `ALERT_COOLDOWN_SECONDS`, and each event type has a configurable
  reaction (`notify_only` / `pause` / `stop`). Defaults: notify only,
  except GM which pauses an active bot. In `OBSERVE_ONLY` alerts are
  still reported (log + dashboard telemetry) but nothing pauses.
  GM detection is name-based and configurable (`GM_NAME_PREFIXES`,
  `GM_NAMES`); set `PLAYER_CHARACTER_NAME` to avoid self-alerts and
  enable mention detection.
- **Vitals** (`decision/vitals_policy.py`): healing at/below
  `HEAL_HP_THRESHOLD_PERCENT` (emergency at/below
  `EMERGENCY_HP_THRESHOLD_PERCENT`) outranks combat, recovery, route
  following and mana burn. Mana burn (`MANA_BURN_SPELL`, default
  `utani hur`) fires only at/above `MANA_BURN_THRESHOLD_PERCENT` mana
  with HP at/above `MANA_BURN_MIN_HP_PERCENT` -- in combat too, as
  long as no heal is due -- never on unreliable vitals, and only in
  `CAVEBOT`/`AUTONOMOUS`
  (`can_cast_spells` permission). In `OBSERVE_ONLY` the decision is a
  telemetry recommendation only. On Windows, bind the spell to a
  hotkey and configure that hotkey (e.g. `MANA_BURN_SPELL=F5`); spell
  names are not typed into chat yet.
- **Telemetry**: dashboard packets carry `alerts` (present players,
  recent alerts, pause/stop flags) and `vitals` (current decision).

Perception feeds these inputs from the battle list and chat (see
"Battle-list and chat perception" below): names, level/vocation and
HP are read with optional OCR and classified with explicit
confidence, and chat lines are parsed from the observed
`HH:MM Name [level]: text` format. Without OCR installed, names and
chat stay unknown and no player/chat alert fires on a guess.

## Persistent targeting and unreachable creatures

Combat (`decision/combat_manager.py`) keeps a queue of every attacker
with a per-target state machine (`ACQUIRED` → `ATTACKING`/`APPROACHING`
→ `CONFIRMED_DEAD_OR_GONE` / `LOST` / `UNREACHABLE`):

- **Persistence**: the locked target is never abandoned for a closer
  or weaker hostile. It leaves the active slot only when confirmed
  dead/gone (disappears from a *reliable* battle reading, or HP
  reaches 0), lost (known coordinates out of range or on another
  floor), or marked unreachable. An unreliable battle reading
  confirms nothing and drops nobody. Healing still owns its tick and
  pauses targeting without dropping the lock; mana burn never fires
  in combat.
- **Queue**: attackers are engaged one at a time in
  `TARGET_QUEUE_PRIORITY` order (`FIRST_SEEN` by default, or
  `LOWEST_HP` / `CLOSEST`). The route only resumes when no reachable
  attacker remains queued.
- **Unreachable**: evidence-based and temporary — no HP progress for
  `UNREACHABLE_NO_HP_PROGRESS_SECONDS` after at least
  `UNREACHABLE_MIN_ATTACKS` dispatched attacks, approach distance not
  closing for `UNREACHABLE_APPROACH_TIMEOUT_SECONDS`, or
  `UNREACHABLE_BLOCKED_STEPS` blocked approach steps. The creature is
  ignored for `UNREACHABLE_IGNORE_SECONDS`, then retried; it is also
  retried early if it closes in, immediately (longest-ignored first)
  while you take damage even if other hostiles are reachable, or
  after `UNREACHABLE_SOLE_HOSTILE_RETRY_SECONDS` (default 3s) when it
  is the only hostile present, so the bot never sits IDLE beside a
  hostile for the full ignore window. A damaging unreachable
  creature is always flagged in
  telemetry (`damaging_unreachable`), never silently ignored forever.
- **Modes**: `OBSERVE_ONLY` only recommends the target in telemetry;
  `TARGETING_ONLY` attacks in place and never moves to approach;
  `CAVEBOT`/`AUTONOMOUS` may approach only with real entity
  coordinates and reliable player position. Battle-list entries
  (unknown coordinates) are attacked through the list.
- **Telemetry**: dashboard packets carry `targeting` (active target
  and state, queue, unreachable with reason/expiry, recent events).

Battle-list entity ids are derived from class+name when OCR reads a
name (`monster:rotworm`, `player:mariuniu`), so identity survives row
reordering. Identical creatures get an occurrence suffix
(`monster:rat#2`); they remain indistinguishable if their order or
count changes. Without OCR, ids fall back to unstable row indices
and battle quality is DEGRADED, which blocks actuation.

## Cave route and stuck recovery

Route following (`navigation/route_controller.py`) wraps the existing
waypoint follower, A* pathfinder (known tiles only — unknown terrain
is never assumed walkable) and recovery controller:

- **Waypoints**: ordered progression with arrival confirmed only from
  a reliable position within the waypoint tolerance (or
  `ROUTE_ARRIVAL_RADIUS` override). `ROUTE_LOOP_MODE` is `route`
  (honour the route's cyclic flag), `loop` (always loop the cave) or
  `stop` (single pass). Laps, reached and skipped waypoints are
  recorded in telemetry.
- **Stuck evidence**: dispatched steps that leave the reliable
  position unchanged after a confirmation window
  (`ROUTE_STEP_CONFIRM_TICKS`, default 3 ticks -- a late odometry
  shift within the window accumulates as success and cancels the
  evidence; `ROUTE_BLOCKED_STEP_LIMIT` such steps), distance not
  improving (`ROUTE_NO_PROGRESS_SECONDS`), oscillation, no path over
  known tiles, or a waypoint not reached within
  `ROUTE_WAYPOINT_TIMEOUT_SECONDS`. Standstill while fighting,
  healing or idling is not a route stall.
- **Bounded escalation**: retry with a fresh plan → lateral sidestep
  onto a *known* walkable tile → re-route around the stalled tile /
  breadcrumb backtracking → skip the waypoint for
  `ROUTE_SKIP_COOLDOWN_SECONDS` (revisited on a later lap, at most
  `ROUTE_MAX_CONSECUTIVE_SKIPS` in a row) → stop the route and emit a
  critical `route_failed` alert. A successful recovery raises the
  ladder floor for that waypoint, so repeated stalls escalate instead
  of looping; reaching a waypoint resets it.
- **Dense recording, cardinal steps**: recording emits a waypoint
  every 3 tiles or on a turn (interpolating multi-tile ticks), and
  following dispatches cardinal WASD steps only — never diagonals
  that cut corners past holes/stairs. Direct steering without an
  A* path is allowed only when cardinal-aligned with the waypoint
  (`Route blocked: reason=direct_steering_not_cardinal_aligned`
  otherwise). An unexpected floor change or a >8-tile position
  jump (fall/teleport into another cave) stops the route with a
  critical `route_failed` alert instead of steering on.
- **Interruptions**: healing and combat own their ticks and pause the
  route (timers frozen, stale step evidence discarded); it resumes
  from the real position once no reachable attacker remains.
  Unreliable position pauses the route entirely — no arrival, no
  steering, no stuck evidence. In `OBSERVE_ONLY`/`TARGETING_ONLY`
  the route step is a telemetry recommendation only.
- **Telemetry**: dashboard packets carry `route` (status, recovery
  stage, active waypoint and distance, laps/reached/skipped, stuck
  events, skipped waypoints with cooldown remaining, recent events).

Known perception gap: route quality is bounded by position tracking
(odometry drift, calibration) and by how much of the cave the world
model has actually seen; unexplored tiles block A* by design, so a
route through unmapped terrain will escalate to skip/stop rather than
guess. Thresholds need tuning against real client frame sequences.

## Battle-list and chat perception

`perception/battle_detector.py` segments the configured battle ROI
into cards (fixed row height, or separator lines when present),
reads HP bar/target lock visually, and OCRs each card for name,
`level [vocation]` and `current / max` HP. Classification is
rule-based with confidence: level/vocation means PLAYER, configured
creature/NPC/summon names (`KNOWN_CREATURE_NAMES` etc.) mean
MONSTER/NPC/SUMMON, anything else is UNKNOWN. HP text that
contradicts the HP bar is discarded instead of confirming a death.

`perception/chat_detector.py` OCRs the chat ROI, confirms the panel
from its channel tabs, parses lines with `parse_chat_line`, detects
the active tab from its highlight border and unread channels from
red badges, and emits only newly seen lines (deduplicated across
ticks). Chat quality is a non-critical subsystem: unreadable chat
blocks no actuation, it only means chat alerts cannot fire.

OCR is optional and injected (`perception/ocr.py`): it needs
`pytesseract` (in the `perception` extra) plus the system
`tesseract` binary. Without either, battle rows/HP are still read
but names/classification stay UNKNOWN with DEGRADED quality (which
blocks actuation, fail closed), an unconfirmed empty panel is
UNKNOWN rather than "no enemies", and chat emits nothing. No test
depends on a real OCR engine; synthetic PIL fixtures plus a fake OCR
reader cover panels, parsers and degradation.

Regions are configurable ratios. `PERCEPTION_LAYOUT=web_vertical`
selects the preset observed on the web client at 786x1704 (battle
panel top-right, expanded chat in the lower half);
`PERCEPTION_LAYOUT=web_desktop` selects the preset measured from
2460x1696 Mac captures (left panels, central viewport, right column
with minimap, HP/mana bars and Battle panel, bottom chat with tabs
on top, `LVL 32 [MS]` battle cards and `says:` chat lines). Per-panel
`BATTLE_ROI_*` / `CHAT_ROI_*` overrides win over the preset.
**Calibrate at your real window size/DPI**, keep the window
layout/proportions and the Battle panel open as the bot will run,
and validate row height, header height, tab order and OCR
confidence against real captures before trusting live alerts or
targeting. On macOS: `brew install tesseract`, and grant Screen
Recording permission to the terminal/app capturing the screen if
macOS asks (System Settings > Privacy & Security > Screen
Recording); without it captures may come back blank. The preset
assumes the captured frame is the game window filling the frame at
the calibrated proportions: a full-screen capture with other windows
visible shifts every ROI. The bot logs the captured frame size when
it changes (`Captured frame size WxH`) so mismatches are visible.
Capture region resolution: an explicit `CAPTURE_LEFT/TOP/WIDTH/HEIGHT`
rectangle (all four, physical pixels) wins; otherwise a located game
window is captured; where the window cannot be located (Mac/Linux)
the full primary monitor is captured via mss -- there is no invented
fallback rectangle. On a Mac, either run the game window full-screen
or set `CAPTURE_*` to the window rectangle. Retina: mss returns
physical (2x) pixels and the ROI ratios scale with the frame, but
`CAPTURE_*` must also be physical pixels; a macOS screenshot
(Cmd+Shift+4) reports physical dimensions to measure from. At startup
the bot logs `Capture region left=.. top=.. WxH (source=env|window|monitor)`;
if mss is missing/failing, live perception stays non-operational
instead of falling back to mock data.
An unreadable backpack/inventory panel degrades only the inventory
subsystem; it never blocks vitals, battle, chat or position.

## Dashboard security

The dashboard API and WebSockets require an auth token; CORS is limited to
loopback origins and foreign-`Origin` control requests are rejected.

- By default it binds to `127.0.0.1` and, if `DASHBOARD_TOKEN` is unset,
  a same-origin loopback browser request creates a 12-hour HttpOnly
  `SameSite=Strict` local-session cookie. Foreign origins, cross-site
  fetches and non-loopback Host names cannot mint that session, so opening
  the panel in Safari after using Chrome does not ask for a copied token.
  Each computer has its own session; never share a dashboard token between
  people.
- Set `DASHBOARD_TOKEN` in `.env` for a fixed token (letters, digits and
  `. _ ~ -` only). It is **required** if `DASHBOARD_HOST` is not loopback;
  the server refuses to start otherwise. Prefer keeping it on loopback:
  over plain HTTP on a LAN the token travels in clear text.

---

## Limitations

- **Position needs calibration.** The minimap shows no numeric
  coordinates, so absolute position starts from a manually calibrated
  tile and is maintained by visual odometry. Drift accumulates until
  recalibration; uncalibrated or low-confidence position blocks live
  navigation (fail closed). Odometry thresholds still need validation
  against real client captures.
- **Real-client calibration pending.** Detector ROIs/thresholds (including
  inventory) still need calibration with real captures at the target
  resolution/DPI.
- **Windows-only actuation.** Active modes need Windows input; elsewhere
  they degrade to `OBSERVE_ONLY`.
- **Automation risk.** This is a personal prototype. Automating gameplay
  may violate the game's rules and put an account at risk; there is no
  memory injection, binary tampering or anti-cheat circumvention, but
  that does not make automated play allowed. Use `OBSERVE_ONLY` unless
  you accept that risk.

## Roadmap

### Implemented

- Core domain models, state machine, WorldModel, structured logging,
  validated configuration.
- Screen capture, debug viewer, vitals/battle/tile/inventory detectors
  with per-subsystem reliability (fail closed).
- Map recorder and SQLite persistence; route recorder and storage.
- A* navigation with strategies, route following, stuck recovery.
- Combat/healing decision logic with per-mode permissions and coherent
  runtime mode switching.
- Local web dashboard with token auth, telemetry and live stream.
- Mock perception for simulation; full test suite with CI on
  Windows/Linux, Python 3.9/3.12.

### Experimental / needs real-client validation

- Detector accuracy and ROI calibration against the real client.
- Inventory detection calibration with real captures.
- Windows actuation timing and window location in real sessions.

### Pending

- Validate position odometry and recalibration against the real client
  (minimap/landmark correction).
- Simulator environment for deterministic end-to-end testing.
- Performance and route optimization (heatmaps, hunting-zone scoring).

---

## License

MIT — see [LICENSE](LICENSE).
