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
  return {ok: false, error: 'no_player', message: 'previous button not found'};
}
"""
