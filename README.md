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
│ Space play/pause · n next · p prev · / search · q quit · a art · t text · s size     │
╰──────────────────────────────────────────────────────────────────────────────────────╯
```

Line 1 shows the state icon (`▶`/`⏸`/`○`/`⚠`), the track, and a
right-aligned `elapsed / total` timestamp; `♪` appears while playing.
Nothing loaded? It reads `○ Ready to play — press / to search`.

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
| `a` | show/hide the extruded-spin ASCII view (status strip stays underneath) |
| `t` | change the spinning word (saved) |
| `s` | cycle art size: small → medium → large (saved) |
| `Ctrl-C` | same as `q` — so is `Ctrl-D` |

Status and timestamp refresh twice a second.

### Settings (persisted)

Two things are configurable and **saved across sessions** — quit `ym`, come
back, and your latest changes are still there (`~/.config/ytm/config.json`):

| Setting | Default | Change it |
|---|---|---|
| Art text | `YTM` | panel: press `t`, type a word (A–Z, 0–9, ≤12 chars), `Enter` · CLI: `ym set text MARTIN` |
| Art size | `small` (0.55×) | panel: press `s` to cycle small → medium → large · CLI: `ym set size large` |

```bash
ym set                 # show current settings
ym set text MARTIN     # change the spinning word
ym set size medium     # small | medium | large
```

### The ASCII view

Press `a` and the ticker swaps for a 3D extruded word (default **YTM**,
configurable — see Settings) swinging over a scrolling floor grid — ~10fps
animation with the status line and key hints kept underneath. Press `a` again
to return to the plain ticker.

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
│ Space play/pause · n next · p prev · / search · q quit · a ticker · t text · s size  │
╰──────────────────────────────────────────────────────────────────────────────────────╯
```

Ported from [ASCII Magic's "Extruded Word Spin"](https://www.ascii-magic.com/ascii/extruded-word-spin)
(MIT, by Kailash) — see `src/ytm/ascii_art.py`. It scales to fit smaller
terminals automatically.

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
ym search "daft punk"     # numbered top-10 list
ym open                   # bring the browser window forward
ym quit                   # stop daemon + close browser
```

## How it works

```
ym panel / ym commands ── unix socket ──▶ ym daemon
                                           ├── Playwright Chromium (persistent profile)
                                           ├── session imported from your real browser (Brave/Chrome)
                                           ├── transport via JS on the page's <video> element
                                           └── search via ytmusicapi (no auth needed)
```

- The daemon (`ymd`) owns one Chromium window with a persistent profile at
  `~/.config/ytm/profile`.
- **No sign-in needed**: Google blocks sign-in from automation-driven browsers
  ("This browser or app may not be secure"), so on every launch the daemon
  copies your signed-in YouTube/Google session cookies from the browser you
  already use (Brave → Chrome → Chromium, in that order). As long as you stay
  signed in there, `ym` is signed in too.
- The browser only opens when a command needs it; `search` works without it.
- Closing the browser window stops nothing — the next command relaunches it.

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

## First run

```bash
ym status
```

A Chromium window opens on music.youtube.com **already signed in** (session
imported from your Brave/Chrome profile — no login needed).

## Troubleshooting

- **Logs**: `~/.cache/ytm/ymd.log`
- **macOS Keychain prompt**: the first time a song plays, macOS may ask for
  permission to read your browser's "Safe Storage" key — click *Allow* (or
  *Always Allow*). If you deny it, cookie import is skipped; just sign in once
  inside the Chromium window and the persistent profile keeps you signed in.
- **Reset panel settings**: delete `~/.config/ytm/config.json` (back to `YTM` + `small`)
- **"This browser or app may not be secure"**: Google blocks sign-ins from
  automated browsers — that's why `ym` never asks you to sign in; it imports
  the session from your real browser instead. If you sign *out* of YouTube in
  Brave/Chrome, `ym` loses access too.
- **"not signed in"**: your real browser has no Google session (or cookie
  import failed — check the log for `session: added N/88 cookies`)
- **Reset the session**: delete `~/.config/ytm/profile` (next launch re-imports)
- **Chromium fails to start**: run `playwright install-deps chromium` (needs root) —
  or point the daemon at a system Chrome if you have one
- **Stale daemon**: `ym quit` then retry; the socket lives in `$XDG_RUNTIME_DIR/ytm/`
