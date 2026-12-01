"""Song search via ytmusicapi (public search, no login required)."""

from __future__ import annotations

from .protocol import fmt_time

_yt = None


def _client():
    global _yt
    if _yt is None:
        from ytmusicapi import YTMusic

        _yt = YTMusic()
    return _yt


def _duration_text(result: dict):
    d = result.get("duration")
    if isinstance(d, (int, float)):
        return fmt_time(d)
    if isinstance(d, str) and d.strip():
        return d.strip()
    secs = result.get("duration_seconds")
    if isinstance(secs, (int, float)) and secs:
        return fmt_time(secs)
    return None


def search_songs(query: str, limit: int = 10) -> list[dict]:
    """Search YouTube Music for songs; returns at most `limit` results."""
    results = _client().search(query, filter="songs", limit=limit)
    out: list[dict] = []
    for r in results or []:
        video_id = r.get("videoId")
        if not video_id:
            continue
        artists = r.get("artists") or []
        artist = ", ".join(a.get("name", "") for a in artists if a.get("name")) or None
        album = r.get("album")
        if isinstance(album, dict):
            album = album.get("name")
        thumbs = r.get("thumbnails") or []
        art_url = None
        if thumbs:
            best = max(
                thumbs, key=lambda t: (t.get("width") or 0, t.get("height") or 0)
            )
            art_url = best.get("url")
        out.append(
            {
                "video_id": video_id,
                "title": r.get("title"),
                "artist": artist,
                "album": album or None,
                "duration": _duration_text(r),
                "art_url": art_url,
            }
        )
        if len(out) >= limit:
            break
    return out
