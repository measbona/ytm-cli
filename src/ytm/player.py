"""JavaScript snippets executed inside the YouTube Music page.

Selectors are centralized here so DOM changes are a one-place fix.
The <video> element API is the primary control path (more stable than
button IDs); player-bar buttons are used for next/previous.
"""

from __future__ import annotations

# Read the full player state.
STATE_JS = r"""
() => {
  const v = document.querySelector('video');

  const pick = (...sels) => {
    for (const s of sels) {
      const el = document.querySelector(s);
      if (el) {
        const t = (el.textContent || '').replace(/\s+/g, ' ').trim();
        if (t) return t;
      }
    }
    return null;
  };

  const title = pick(
    'ytmusic-player-bar #title',
    'ytmusic-player-bar .title',
    '#player-bar-title'
  );
  const artist = pick(
    'ytmusic-player-bar #subtitle',
    'ytmusic-player-bar #byline',
    'ytmusic-player-bar .byline',
    'ytmusic-player-bar .subtitle'
  );
  const album = pick(
    'ytmusic-player-bar #album',
    'ytmusic-player-bar .album'
  );

  let artUrl = null;
  const artEl = document.querySelector('ytmusic-player-bar #img img')
    || document.querySelector('ytmusic-player-bar yt-img-shadow img')
    || document.querySelector('ytmusic-player img');
  if (artEl && artEl.src && /^https?:/.test(artEl.src)) {
    artUrl = artEl.src;
  }

  let videoId = null;
  try { videoId = new URLSearchParams(location.search).get('v'); } catch (e) {}

  let loggedIn = null;
  try {
    if (window.ytcfg && typeof window.ytcfg.get === 'function') {
      loggedIn = !!window.ytcfg.get('LOGGED_IN');
    }
  } catch (e) {}
  if (loggedIn === null) {
    loggedIn = !!document.querySelector('ytmusic-nav-bar #avatar-btn');
  }

  let ad = false;
  try {
    // Structural markers first (only when actually on screen — a stale,
    // hidden node must not freeze auto mode forever).
    const visible = (sel) => {
      const el = document.querySelector(sel);
      return !!el && el.offsetParent !== null;
    };
    ad = visible('.ad-showing') || visible('ytmusic-player .ad-showing')
      || visible('.ad-overlay') || visible('ytmusic-player ad-overlay');
  } catch (e) {}
  if (!ad && (title || artist)) {
    // Then the localized ad copy the player bar shows during a break.
    // Strip zero-width chars first — Khmer text carries U+200B between
    // words ("ការ​ផ្សាយ​ពាណិជ្ជកម្ម" = advertisement).
    const blob = ((title || '') + ' ' + (artist || ''))
      .replace(/[\u200b-\u200d\ufeff]/g, '');
    ad = /ផ្សាយ|advertisement|up next after/i.test(blob);
  }

  const dur = (v && isFinite(v.duration)) ? Math.floor(v.duration) : 0;
  // Songs can mention ads; real ads are short — never trust the flag on
  // a long track.
  if (ad && dur > 75) ad = false;

  const state = !v ? 'idle' : (v.paused ? 'paused' : 'playing');
  return {
    state: state,
    title: title,
    artist: artist,
    album: album,
    art_url: artUrl,
    videoId: videoId,
    position: v ? Math.floor(v.currentTime || 0) : 0,
    duration: dur,
    ad: ad,
    // Media health: err = MediaError.code (2 network, 4 unsupported…),
    // ready = readyState (-1 = no element).  ready < 1 with a videoId and
    // a finite duration of 0 means metadata never arrived — the "paused
    // dead player" state where play() silently does nothing.
    err: (v && v.error) ? v.error.code : 0,
    ready: v ? v.readyState : -1,
    loggedIn: loggedIn,
    url: location.href,
  };
}
"""

# Play / pause / toggle. `action` is one of: 'toggle', 'play', 'pause'.
CONTROL_JS = r"""
(action) => {
  const v = document.querySelector('video');
  if (!v) {
    return {ok: false, error: 'nothing_playing', message: 'no video element found'};
  }
  try {
    if (action === 'pause') {
      v.pause();
    } else if (action === 'play') {
      const p = v.play();
      if (p && p.catch) p.catch(() => {});
    } else {
      if (v.paused) {
        const p = v.play();
        if (p && p.catch) p.catch(() => {});
      } else {
        v.pause();
      }
    }
  } catch (e) {
    return {ok: false, error: 'control_failed', message: String(e)};
  }
  return {ok: true, paused: v.paused};
}
"""

# Volume control: the HTMLMediaElement API (0..1) exposed as 0..100.
# `action`: 'get' | 'set' | 'delta' | 'apply' | 'mute' | 'unmute'.
#
# The player re-applies its own default level (and unmutes!) every time
# media loads (new track, ad, source swap), so both the level and the
# mute flag are remembered in localStorage ('ymVolume' / 'ymMuted') and an
# init script re-asserts them on loadedmetadata/volumechange (see
# DAEMON_INIT_JS).  'set'/'delta' record intent; 'apply' only sets the
# element (used when a track starts) and never writes the remembered
# level.  Mute never changes as a side effect of a level change — only
# 'mute'/'unmute' touch it, and both work even before any media exists
# (the flag lives in the page, not the element).
VOLUME_JS = r"""
(op) => {
  const v = document.querySelector('video');
  const clamp100 = (n) => Math.max(0, Math.min(100, Math.round(n)));
  const loaded = !!v && !!(v.currentSrc || v.readyState > 0);
  const rememberedMute = () => {
    try { return localStorage.getItem('ymMuted') === '1'; } catch (e) { return false; }
  };
  const rememberMute = (b) => {
    try { localStorage.setItem('ymMuted', b ? '1' : '0'); } catch (e) {}
    if (v) { try { v.muted = b; } catch (e) {} }
  };
  // The remembered level (null = never written) — page-side truth for
  // what playback will actually use.
  const savedLevel = () => {
    try {
      const s = localStorage.getItem('ymVolume');
      if (s === null) return null;
      const n = parseInt(s, 10);
      return isNaN(n) ? null : Math.max(0, Math.min(100, n));
    } catch (e) { return null; }
  };
  const info = () => ({
    ok: true,
    has_player: !!v,
    loaded: loaded,
    // With no element yet, report what set/delta just remembered so the
    // caller never has to re-derive the step.
    volume: v ? Math.round(v.volume * 100) : applied,
    // An idle <video> sits at the defaults; until media loads the
    // remembered flag is the truth (same rule as the level).
    muted: v && loaded ? !!v.muted : rememberedMute(),
    saved: savedLevel(),
  });
  let applied = null;  // level written by set/delta this call, if any
  const remember = (n) => {
    applied = n;
    try { localStorage.setItem('ymVolume', String(n)); } catch (e) {}
    if (v) { try { v.volume = n / 100; } catch (e) {} }
  };
  try {
    if (op.action === 'set') {
      remember(clamp100(op.value));
    } else if (op.action === 'delta') {
      // Loaded: the element is truth.  Idle: the remembered level if it
      // exists (config.json may be stale), else the caller's saved value.
      const base = loaded ? Math.round(v.volume * 100)
                          : (savedLevel() !== null ? savedLevel() : op.stored);
      remember(clamp100(base + op.value));
    } else if (op.action === 'apply') {
      if (v) v.volume = clamp100(op.value) / 100;
    } else if (op.action === 'mute') {
      // Toggle against the truth: the live element when media is loaded,
      // the remembered flag otherwise (nothing loaded yet).
      rememberMute(!(loaded ? !!v.muted : rememberedMute()));
    } else if (op.action === 'unmute') {
      rememberMute(false);
    }
  } catch (e) {
    return {ok: false, has_player: !!v, loaded: loaded, error: String(e)};
  }
  return info();
}
"""

# Volume fades for auto-mode transitions.  `action`:
#   'out'     ramp the current level down to 0 over `ms`
#   'in'      jump to 0, ramp up to the remembered level over `ms`
#   'restore' cancel any ramp and snap back to the remembered level
# Sets window.__ymRamp while ramping so DAEMON_INIT_JS's re-assert (which
# would otherwise instantly undo us on the next volumechange) stays out of
# the way.  Never touches mute, never writes the remembered level.
# Steps on setTimeout (not rAF): timers run even in a backgrounded window.
FADE_JS = r"""
(op) => {
  const v = document.querySelector('video');
  const ms = Math.max(200, Math.min(10000, op.ms || 2000));
  const saved = () => {
    try {
      const n = parseInt(localStorage.getItem('ymVolume'), 10);
      return isNaN(n) ? 100 : Math.max(0, Math.min(100, n));
    } catch (e) { return 100; }
  };
  if (!v) { window.__ymRamp = false; return {ok: false}; }
  try {
    if (op.action === 'restore') {
      window.__ymRamp = false;
      v.volume = saved() / 100;
      return {ok: true, volume: Math.round(v.volume * 100)};
    }
    const from = op.action === 'in' ? 0 : v.volume * 100;
    const to = op.action === 'in' ? saved() : 0;
    if (op.action === 'in') v.volume = 0;
    // A token (not a bool) so a superseding ramp cancels the old loop.
    const token = {};
    window.__ymRamp = token;
    const t0 = Date.now();
    const step = () => {
      if (window.__ymRamp !== token) return;  // superseded or cancelled
      const p = Math.min(1, (Date.now() - t0) / ms);
      try { v.volume = (from + (to - from) * p) / 100; } catch (e) {}
      if (p < 1) {
        setTimeout(step, 50);
      } else if (op.action === 'out') {
        // Fade-out deliberately leaves __ymRamp set: the level must stay
        // at 0 until the next track fades in (or restore snaps it back),
        // or the init script would instantly undo us.
      } else {
        window.__ymRamp = false;
      }
    };
    setTimeout(step, 50);
    return {ok: true};
  } catch (e) {
    window.__ymRamp = false;
    return {ok: false, error: String(e)};
  }
}
"""

# Re-assert the remembered volume AND mute around the player's own
# handling (it resets both whenever media loads), and treat a drag of the
# real volume slider as the new remembered level.  Runs at document start
# on every page of the context (via add_init_script).
DAEMON_INIT_JS = r"""
(() => {
  if (window.__ymVolHooked) return;
  window.__ymVolHooked = true;
  const KEY = 'ymVolume';
  const MUTE_KEY = 'ymMuted';
  const want = () => {
    try {
      const s = localStorage.getItem(KEY);
      if (s === null) return null;
      const n = parseInt(s, 10);
      return isNaN(n) ? null : Math.max(0, Math.min(100, n));
    } catch (e) { return null; }
  };
  const wantMute = () => {
    try { return localStorage.getItem(MUTE_KEY); } catch (e) { return null; }
  };
  const isVideo = (t) => !!t && t.tagName === 'VIDEO';
  const assert = (v) => {
    // A volume fade (auto mode) owns the level right now — hands off.
    if (window.__ymRamp) return;
    const n = want();
    if (n !== null && Math.round(v.volume * 100) !== n) {
      try { v.volume = n / 100; } catch (e) {}
    }
    // '1'/'0' = an explicit choice was made; null = never touched, leave
    // the player alone.
    const m = wantMute();
    if (m !== null && !!v.muted !== (m === '1')) {
      try { v.muted = m === '1'; } catch (e) {}
    }
  };
  document.addEventListener('loadedmetadata', (e) => {
    if (isVideo(e.target)) assert(e.target);
  }, true);
  document.addEventListener('volumechange', (e) => {
    if (isVideo(e.target)) assert(e.target);
  }, true);
  // A user drag of the volume slider becomes the new remembered level
  // (programmatic slider updates fire 'value-changed', not 'input').
  document.addEventListener('input', (e) => {
    const el = e.target;
    if (!el || el.tagName !== 'TP-YT-PAPER-SLIDER') return;
    const id = String(el.id || '').toLowerCase();
    const label = String(el.getAttribute('aria-label') || '').toLowerCase();
    if (!id.includes('volume') && !label.includes('volume')) return;
    let n = Math.round(Number(el.value) || 0);
    n = Math.max(0, Math.min(100, n));
    try { localStorage.setItem(KEY, String(n)); } catch (err) {}
  }, true);
})();
"""

# Next track: click the player-bar next button (several selector fallbacks).
NEXT_JS = r"""
() => {
  const sels = [
    'ytmusic-player-bar #next-button',
    '#next-button',
    'ytmusic-player-bar [aria-label="Next"]',
    'ytmusic-player-bar [aria-label="Next track"]',
  ];
  for (const s of sels) {
    const b = document.querySelector(s);
    if (b) { b.click(); return {ok: true}; }
  }
  const bar = document.querySelector('ytmusic-player-bar');
  if (bar) {
    // Signed-out watch pages render a video-style bar: generic ids and
    // localized labels. The leading run of id="button" is the transport
    // group (prev · [rewind] · play/pause · [forward] · next).
    const run = [];
    for (const b of bar.querySelectorAll('button')) {
      if (b.id === 'button') run.push(b); else break;
    }
    if (run.length >= 3) {
      run[run.length - 1].click();
      return {ok: true};
    }
  }
  return {ok: false, error: 'no_player', message: 'next button not found'};
}
"""

# Previous track.
PREV_JS = r"""
() => {
  const sels = [
    'ytmusic-player-bar #previous-button',
    '#previous-button',
    'ytmusic-player-bar [aria-label="Previous"]',
    'ytmusic-player-bar [aria-label="Previous track"]',
  ];
  for (const s of sels) {
    const b = document.querySelector(s);
    if (b) { b.click(); return {ok: true}; }
  }
  const bar = document.querySelector('ytmusic-player-bar');
  if (bar) {
    // See NEXT_JS: video-style bars use generic ids + localized labels —
    // the transport group's first button is "previous".
    const run = [];
    for (const b of bar.querySelectorAll('button')) {
      if (b.id === 'button') run.push(b); else break;
    }
    if (run.length >= 3) {
      run[0].click();
      return {ok: true};
    }
  }
  return {ok: false, error: 'no_player', message: 'previous button not found'};
}
"""
