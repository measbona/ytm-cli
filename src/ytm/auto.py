"""Auto mode: rule-based automatic song selection — no AI, just bookkeeping.

State lives in ~/.config/ytm/auto.json so pools, the shuffled rotation and
the play history survive sessions:

    {"enabled": true,
     "pools": [{"query": "daft punk",
                "items": [{"video_id": ..., "title": ..., "artist": ...}]}],
     "history": ["...", ...],    # last 50 played ids
     "order": ["...", ...]}      # remaining rotation (shuffled)

Rules — all transparent, nothing learned:
  * pools merge into ONE shuffled rotation (adding several seeds = a blend);
  * anything in the recent history is skipped until every item has cycled;
  * a reshuffle never starts with the track that just finished;
  * the last 50 played ids are remembered, so cycles don't repeat early.
"""

from __future__ import annotations

import json
import random

from .protocol import config_dir

HISTORY_LIMIT = 50
POOL_LIMIT = 20  # results kept per seed query


def _path():
    return config_dir() / "auto.json"


def _item(raw) -> dict | None:
    if not isinstance(raw, dict) or not raw.get("video_id"):
        return None
    return {
        "video_id": str(raw["video_id"]),
        "title": str(raw.get("title") or "") or None,
        "artist": str(raw.get("artist") or "") or None,
    }


def load() -> dict:
    """Read the state file; any damage degrades to a safe empty state."""
    state = {"enabled": False, "pools": [], "history": [], "order": []}
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return state
    if not isinstance(data, dict):
        return state
    state["enabled"] = bool(data.get("enabled"))
    pools = []
    for pool in data.get("pools") or []:
        if not isinstance(pool, dict):
            continue
        items = [i for i in (_item(x) for x in pool.get("items") or []) if i]
        if items:
            pools.append({"query": str(pool.get("query") or ""), "items": items})
    state["pools"] = pools
    state["history"] = [
        str(v) for v in (data.get("history") or []) if isinstance(v, str)
    ][:HISTORY_LIMIT]
    state["order"] = [
        str(v) for v in (data.get("order") or []) if isinstance(v, str)
    ]
    return state


def save(state: dict) -> None:
    out = {
        "enabled": bool(state.get("enabled")),
        "pools": state.get("pools") or [],
        "history": (state.get("history") or [])[:HISTORY_LIMIT],
        "order": state.get("order") or [],
    }
    try:
        _path().write_text(json.dumps(out, indent=2) + "\n")
    except OSError:
        pass


def _all_ids(state: dict) -> list[str]:
    ids: list[str] = []
    for pool in state.get("pools") or []:
        for item in pool.get("items") or []:
            vid = item.get("video_id")
            if vid and vid not in ids:
                ids.append(vid)
    return ids


def add_pool(state: dict, query: str, items: list[dict]) -> int:
    """Add (or refresh) a seed pool and re-blend the rotation.

    Re-adding the same query replaces its pool (fresh search results);
    history is kept so a refresh doesn't immediately replay recent picks.
    Returns the new total item count.
    """
    clean = [i for i in (_item(x) for x in items) if i][:POOL_LIMIT]
    pools = [p for p in state.get("pools") or [] if p.get("query") != query]
    pools.append({"query": query, "items": clean})
    state["pools"] = pools
    order = _all_ids(state)
    random.shuffle(order)
    state["order"] = order
    return len(_all_ids(state))


def clear(state: dict) -> None:
    """Drop pools, history and rotation (keeps the enabled flag)."""
    state["pools"] = []
    state["history"] = []
    state["order"] = []


def mark_played(state: dict, video_id: str | None) -> None:
    """Remember a track as played (moved to the end of the history)."""
    if not video_id:
        return
    hist = [v for v in (state.get("history") or []) if v != video_id]
    hist.append(video_id)
    state["history"] = hist[-HISTORY_LIMIT:]


def _pick(state: dict, consume: bool) -> dict | None:
    """Next track by the rules; `consume` removes it from the rotation."""
    index: dict[str, dict] = {}
    for pool in state.get("pools") or []:
        for item in pool.get("items") or []:
            vid = item.get("video_id")
            if vid:
                index[vid] = item
    if not index:
        return None
    # Drop ids whose pool was removed/refreshed, keep the rest in order.
    order = [v for v in (state.get("order") or []) if v in index]
    state["order"] = order
    history = state.get("history") or []
    for i, vid in enumerate(order):
        if vid not in history:
            if consume:
                return index[order.pop(i)]
            return index[vid]
    # Full cycle played — start a fresh one.  Two invariants matter here:
    #   * never open the new cycle with the track that just finished;
    #   * clear the pool's ids out of the history, or a pool smaller than
    #     HISTORY_LIMIT would stay "all played" forever and never form
    #     clean cycles again.
    # The rng is seeded from the state so `peek` (summary/fade check) and
    # `next_item` agree on which track comes next.
    ids = list(index)
    last = history[-1] if history else None
    rng = random.Random(f"{','.join(sorted(index))}:{history!r}")
    rng.shuffle(ids)
    if len(ids) > 1 and last is not None and ids[0] == last:
        j = rng.randrange(1, len(ids))
        ids[0], ids[j] = ids[j], ids[0]
    if consume:
        state["history"] = [v for v in history if v not in index]
        state["order"] = ids
        return index[ids.pop(0)]
    return index[ids[0]]


def next_item(state: dict) -> dict | None:
    """Consume the next track from the rotation (None = nothing to play)."""
    return _pick(state, consume=True)


def peek(state: dict) -> dict | None:
    """What `next_item` would return, without changing anything."""
    return _pick(state, consume=False)


def summary(state: dict) -> dict:
    """Response payload for `ym auto` and the panel toggle."""
    nxt = peek(state)
    return {
        "enabled": bool(state.get("enabled")),
        "pools": [
            {"query": p.get("query") or "", "count": len(p.get("items") or [])}
            for p in state.get("pools") or []
        ],
        "rotation": len(state.get("order") or []),
        "history": len(state.get("history") or []),
        "next": {"title": (nxt or {}).get("title"), "artist": (nxt or {}).get("artist")}
        if nxt
        else None,
    }
