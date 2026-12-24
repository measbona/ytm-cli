<p align="center">
  <img src="ytm-logo.png" width="220" alt="ytm logo">
</p>

# ytm — YouTube Music from your terminal

*Your boss sees a terminal. You hear Daft Punk.*

<p align="center">
  <img src="From-Work-Mode-to-Party-Mode.png" width="780"
       alt="Work Mode vs Party Mode: same desk, same 'ym status' command — left, a plain dark terminal; right, the same terminal with neon lights, a disco ball and Daft Punk — Get Lucky playing">
</p>

## The situation

You're at your desk. The big monitor faces the walkway — and every walk-by,
your boss included, gets a free look at your screen.

Opening YouTube is basically holding up a sign that says *"I'm not working."*
The thumbnail wall, the red progress bar, the autoplay countdown — all visible
from three meters away.

But a terminal? Nobody questions a terminal. It could be a deploy. It could be
"the build." It could be *very serious work*.

So: `ym` in your terminal → music plays, screen stays innocent.

```
┌─ what they see ─────────────┐   ┌─ what's actually happening ──────────┐
│ deploy@desk:~$ ym status    │   │ ▶ Get Lucky — Daft Punk              │
│ ▶ Get Lucky — Daft Punk     │   │   Random Access Memories  2:43/6:10  │
│ deploy@desk:~$ _            │   │ (nothing about this says "YouTube")  │
└─────────────────────────────┘   └──────────────────────────────────────┘
```

Play, pause, skip, search — everything you actually need, none of it looks
like fun.

## Quick start

```bash
ym                     # open the panel
ym play daft punk      # search & play the top result
ym toggle              # play/pause (bind it to a media key like a civilized person)
```

## The panel

A compact neon ticker — two lines of content inside a frame:

```
╭──────────────────────────────────────────────────────────────────────────────────────╮
│ ▶ ♪  Get Lucky — Daft Punk · Random Access Memories                      2:43 / 6:10 │
│ Space play · n next · p prev · / search · q quit · a art · x piece · -/+ vol │
╰──────────────────────────────────────────────────────────────────────────────────────╯
```

Line 1 shows the state icon (`▶`/`⏸`/`○`/`⚠`), the track, and a
right-aligned `elapsed / total` timestamp; `♪` appears while playing.
Nothing loaded? It reads `○ Ready to play — press / to search`.
(Hint row shown at 80 columns — on wider terminals it grows to include
`m mute`, `t text` and `s size`.)

### Search

Press `/`, type a query, `Enter` — results appear as a neon list with a
cover preview of the highlighted row:

```
╭────────────────────────────────────────────────────────────────────╮
│▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄  🔍 RESULTS  "daft punk"                            │
│▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄   ▶ 1. Get Lucky — Daft Punk  [6:10]               │
│▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄     2. Instant Crush — Daft Punk  [5:38]           │
│▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄     3. Around the World — Daft Punk  [7:09]        │
│                   … up to 10 results                               │
│────────────────────────────────────────────────────────────────────│
│ ↑/↓ select   1-9,0 pick   Enter play   / search again   Esc back   │
╰────────────────────────────────────────────────────────────────────╯
```

`↑`/`↓` (or `j`/`k`) move, `1`–`9`/`0` jump straight to a row, `Enter`
plays it, `Esc` goes back. Press `/` again **from the results** to refine
the query without returning to the ticker.

| Key | Action |
|---|---|
| `Space` | play / pause |
| `n` / `p` | next / previous |
| `/` | search → 10-result list → `↑`/`↓` (or `j`/`k`, `1`–`9`,`0`) → `Enter` plays, `Esc` back. Press `/` again **in the results** to refine the search |
| `q` | close the panel (daemon + browser keep running) |
| `a` | show/hide the ASCII art view (status strip stays underneath) |
| `x` | cycle to the next art piece (saved) |
| `t` | change the word — only for art that renders text (saved) |
| `s` | cycle art size: small → medium → large (saved) |
| `-` / `+` | volume down / up by 10 (saved) |
| `m` | mute / unmute |
| `Ctrl-C` | same as `q` — so is `Ctrl-D` |

Status and timestamp refresh twice a second.

Volume is remembered: the level **and** mute both re-apply on every track,
ad and daemon restart (the player likes to reset itself to 100% and
unmuted underneath us), and mute is its own switch — changing the level
never unmutes you.

### Settings (persisted)

Everything below is **saved across sessions** — quit `ym`, come back, and
your latest changes are still there (`~/.config/ytm/config.json`):

| Setting | Default | Change it |
|---|---|---|
| Art text | `YTM` | panel: press `t`, type a word (A–Z, 0–9, ≤12 chars), `Enter` · CLI: `ym set text MARTIN` — only offered for art that renders text |
| Art size | `small` (0.55×) | panel: press `s` to cycle small → medium → large · CLI: `ym set size large` |
| Art piece | `extruded-spin` | panel: press `x` to cycle through all ten · CLI: `ym set art spiral-galaxy` |
| Volume | `100%` | panel: `-` / `+` steps of 10, `m` mutes · CLI: `ym volume 70` (or `up` / `down` / `mute`) |

```bash
ym set                          # show current settings
ym set text MARTIN              # change the word (extruded-spin / kinetic-word-slam)
ym set size medium              # small | medium | large
ym set art spiral-galaxy        # pick a piece (ym set art bogus lists the slugs)
```

### The ASCII view

Press `a` and the ticker swaps for a full-panel ASCII animation — status
line and key hints stay underneath; `a` again returns to the ticker.
Press `x` to cycle to the next piece (it's remembered across sessions):

| Piece (`ym set art …`) | What you get |
|---|---|
| `extruded-spin` *(default)* | the swinging 3D extruded word over a scrolling floor |
| `kinetic-word-slam` | your word slammed out in chunky gradient blocks |
| `orbiting-planets` | planets circling a star with ring highlights |
| `tethered-astronaut` | an astronaut on a tether drifting past Earth |
| `spiral-galaxy` | a rotating spiral with twinkling stars |
| `earth-rotating` | a rotating globe with continents and city lights |
| `orbital-gravity` | three suns chasing a figure-eight over gravity contours |
| `heartbeat-rule` | an ECG trace sweeping across a rule, 72 bpm |
| `pulse-line` | light pulses racing along a wire |
| `bouncing-slime` | a green slime hopping around a dungeon floor |

Only `extruded-spin` and `kinetic-word-slam` render your customizable word,
so `t` (and its hint) only appears for those — the scene pieces ignore it.

```
╭──────────────────────────────────────────────────────────────────────────────────────╮
│            ▓▓   ░▓▓██████████   ██                                                   │
│            ██   ░█████████████████                                                   │
│            ████████   ██   ███████                                                   │
│             ░█████    ██   ██░████                                                   │
│               ██      ██   ██   ██                                                   │
│   ·   ·   ·   · floor grid scrolling ·   ·   ·   ·   ·   ·                           │
│                                                                                      │
│ ○  Ready to play — press / to search                                                 │
│ Space play · n next · p prev · / search · q quit · a back · x piece · t text  │
╰──────────────────────────────────────────────────────────────────────────────────────╯
```

All ten are ports of [ASCII Magic](https://www.ascii-magic.com) pieces
(MIT, by Kailash) — see `src/ytm/arts.py` for the registry and
`src/ytm/artkit.py` for the shared grid/noise/palette kit; they scale to
fit smaller terminals automatically. The heavier pieces redraw at 5–6fps,
the rest at the panel's ~10fps.

## One-shot commands

Useful for scripts, OS keybinds, or that moment when you need to skip a song
without your hand ever leaving the keyboard.

```bash
ym status                 # ▶ Get Lucky — Daft Punk  1:23/6:09
ym play                   # resume
ym play daft punk         # search & play the top result
ym pause
ym toggle
ym next
ym prev
ym volume                      # show the level: volume: 70%
ym volume 70                   # set it (0-100, saved — re-applied per track)
ym volume up                   # +10 (also: down)
ym volume mute                 # toggle mute (unmute too)
ym search "daft punk"     # numbered top-10 list
ym login                  # optional: sign in via your default browser's session
ym open                   # show the browser window (close it to go back to background)
ym quit                   # stop daemon + close browser
```

## How it works

```
ym panel / ym commands ── unix socket ──▶ ym daemon
                                           ├── Playwright Chromium, headless (persistent profile)
                                           ├── transport via JS on the page's <video> element
                                           └── search via ytmusicapi (no auth needed)
```

- The daemon (`ymd`) owns one Chromium instance with a persistent profile at
  `~/.config/ytm/profile`, running **headless by default**: no window, no dock
  icon, ever — during normal use.
- **No sign-in needed**: playback, search and controls all work signed-out.
  `ym login` never shows a window — it copies the session out of your
  **default browser's** cookie store (Chrome/Brave/Edge/Chromium). Already
  signed into YouTube Music there? It just works, silently; if not, your
  default browser opens at music.youtube.com, you sign in there, and the
  session travels back as cookies. `ym open` is the only command that
  shows a window.
- `ym open` shows the window on demand; closing it returns to headless on the
  next command.

## Install

Ubuntu and macOS:

```bash
cd ytm-cli
./install.sh
```

That creates `.venv`, installs the package, downloads Playwright's Chromium
(and its system libraries on Linux, which needs `sudo`), and links `ym` into
`~/.local/bin`. If `~/.local/bin` isn't on your `PATH`, the script prints the
line to add to your shell rc.

Manual install (what `install.sh` does):

```bash
cd ytm-cli
python3 -m venv .venv          # or: python3 -m venv --without-pip … + get-pip.py
.venv/bin/pip install -e .
.venv/bin/playwright install chromium
# Linux only:
.venv/bin/playwright install-deps chromium
```

Add `.venv/bin` to your `PATH` (or symlink `ym` into `~/.local/bin`) so `ym`
is available everywhere.

### Uninstall

```bash
./uninstall.sh          # stops the daemon, removes ym + the package; keeps your data
./uninstall.sh --purge  # also deletes ~/.config/ytm and ~/.cache/ytm
```

Your signed-in profile, settings and logs survive a plain uninstall, so
reinstalling keeps you signed in. `~/.cache/ms-playwright` is left alone —
it's shared with any other Playwright project.

## Updating

If the daemon finds newer commits on `origin/main`, it says so: the panel
shows a yellow `update available (N commits) — run ./update.sh` row (in both
the ticker and the art view) and `ym status` prints the same line. The check
runs at daemon start and every 6 hours after; git installs only — a zip
install has no checkout to compare, so it never shows the label.

To update:

```bash
cd ytm-cli
./update.sh
```

which is the three steps that matter, in order:

```bash
git pull              # the code lives in this checkout (editable install)
./install.sh          # re-links ym, refreshes dependencies
ym quit               # the daemon runs the old code until it restarts
```

- `git pull` alone nearly works — the install is editable, so new code
  loads on the next daemon restart anyway.
- `ym quit` is the step people forget: the daemon is a long-running process
  still serving the old code. Any later `ym` command restarts it, so even
  skipping this only delays the update.
- `update.sh` refuses to run over local changes (commit or stash first) and
  stops if you're not in a git checkout — zip installs: replace the folder
  and re-run `./install.sh`.
- Your settings and sign-in (`~/.config/ytm`, `~/.cache/ytm`) survive every
  update — no re-login.

After `update.sh` finishes, the next `ym` command starts the fresh daemon,
which re-checks at startup and clears the label.

## First run

```bash
ym status
```

No window appears — playback starts in the background. Signed-out playback
works out of the box; run `ym login` only if you want your library, or if a
video needs sign-in (e.g. age-restricted).

## Troubleshooting

- **Logs**: `~/.cache/ytm/ymd.log`
- **macOS Keychain prompt**: `ym login` may ask for permission to read your
  browser's "Safe Storage" key during cookie import — click *Allow* (or
  *Always Allow*).
- **"can't read … cookie store" (Full Disk Access)**: macOS blocks reading
  another app's data until you allow it — System Settings → Privacy &
  Security → Full Disk Access → add your **terminal**, quit & reopen it,
  then run `ym quit && ym login` from that terminal. (The daemon inherits
  the permission of whatever terminal started it, so the restart matters.)
- **"this video needs sign-in"**: some videos (age-restricted, certain
  region locks) require a signed-in session — run `ym login`.
- **"This browser or app may not be secure"**: you'll never hit this —
  `ym login` never signs in inside the automated browser, it copies the
  session from your own default browser instead.
- **Reset panel settings**: delete `~/.config/ytm/config.json` (back to `YTM` + `small`)
- **Reset the session**: delete `~/.config/ytm/profile` (sign in again with
  `ym login`)
- **Chromium fails to start**: run `playwright install-deps chromium` (needs root) —
  or point the daemon at a system Chrome if you have one
- **Stale daemon**: `ym quit` then retry; the socket lives in `$XDG_RUNTIME_DIR/ytm/`
