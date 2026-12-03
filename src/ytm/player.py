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

  const state = !v ? 'idle' : (v.paused ? 'paused' : 'playing');
  return {
    state: state,
    title: title,
    artist: artist,
    album: album,
    art_url: artUrl,
    videoId: videoId,
    position: v ? Math.floor(v.currentTime || 0) : 0,
    duration: (v && isFinite(v.duration)) ? Math.floor(v.duration) : 0,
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
