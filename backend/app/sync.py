"""Progress merge. Progress is monotonic in practice, so merge never loses learning:
items: higher Leitner box wins (tie -> later due); days: union; xp: max;
streak/last: taken from whichever side studied most recently."""


def _item(a: dict, b: dict) -> dict:
    if not a:
        return b
    if not b:
        return a
    ka, kb = (a.get("box", 0), a.get("due", 0)), (b.get("box", 0), b.get("due", 0))
    best = dict(a if ka >= kb else b)
    best["lvl"] = max(a.get("lvl", 1), b.get("lvl", 1))
    best["seen"] = max(a.get("seen", 0), b.get("seen", 0))
    return best


def merge(server: dict, client: dict) -> dict:
    out = dict(server)
    for k, v in client.items():
        if k not in ("items", "days", "xp", "streak", "last"):
            out[k] = v  # settings: client's latest wins
    items = {}
    for k in set(server.get("items", {})) | set(client.get("items", {})):
        items[k] = _item(server.get("items", {}).get(k), client.get("items", {}).get(k))
    out["items"] = items
    out["days"] = {**server.get("days", {}), **client.get("days", {})}
    out["xp"] = max(server.get("xp", 0), client.get("xp", 0))
    sl, cl = server.get("last", -1), client.get("last", -1)
    src = client if cl >= sl else server
    out["last"], out["streak"] = src.get("last", -1), src.get("streak", 0)
    return out


def sanitize(state: dict) -> dict:
    """Accept only expected shapes/sizes; clients are untrusted."""
    items = {}
    for k, v in list((state.get("items") or {}).items())[:600]:
        if isinstance(v, dict) and isinstance(k, str) and len(k) <= 60:
            items[k] = {
                "box": max(0, min(5, int(v.get("box", 0)))),
                "due": max(0, int(v.get("due", 0))),
                "lvl": max(1, min(50, int(v.get("lvl", 1)))),
                "seen": max(0, min(10**6, int(v.get("seen", 0)))),
            }
    days = {str(k): 1 for k in list((state.get("days") or {}).keys())[:120]}
    out = {k: v for k, v in state.items() if k in (
        "snd", "tr", "uz", "needs", "theme", "fsi", "hc", "rm", "city", "pm", "qori", "rem", "remT", "recent")}
    out.update(items=items, days=days,
               xp=max(0, min(10**7, int(state.get("xp", 0)))),
               streak=max(0, min(10**5, int(state.get("streak", 0)))),
               last=int(state.get("last", -1)))
    return out
