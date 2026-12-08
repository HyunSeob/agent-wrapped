"""OpenCode and Kilo CLI. Sources: anomalyco/opencode session/sql.ts and session-message.ts."""

from pathlib import Path

from .common import project_name
from .storage import (
    Records,
    blocks_text,
    database,
    data_home,
    decode,
    ident,
    number,
    obj,
    objects,
    read_json,
)


def scan_store(rec, base, name):
    seen = set()

    def message(sid, mid, role, data, pieces, directory):
        key = (ident(sid), ident(mid))
        if not all(key) or key in seen or role not in ("user", "assistant"):
            return
        when = obj(data.get("time")).get("created")
        if not when:
            return
        seen.add(key)
        model = (
            data.get("modelID")
            or obj(data.get("model")).get("id")
            or obj(data.get("model")).get("modelID")
        )
        if model == "legacy" and name == "kilo":
            return
        proj = project_name(obj(data.get("path")).get("cwd") or directory)
        pieces = [p for p in objects(pieces) if not p.get("synthetic") and not p.get("ignored")]
        counts = obj(data.get("tokens"))
        cache = obj(counts.get("cache"))
        usage = (
            (
                counts.get("input"),
                number(counts.get("output")) + number(counts.get("reasoning")),
                cache.get("write"),
                cache.get("read"),
            )
            if counts
            else None
        )
        rec.add(
            when,
            sid,
            proj,
            model,
            prompt=(data.get("text") or blocks_text(pieces)) if role == "user" else None,
            usage=usage,
            cost=data.get("cost"),
            turn=role == "assistant",
            calls=[p.get("tool") or p.get("name") for p in pieces if p.get("type") == "tool"],
        )

    for db in [base / (name + ".db"), *sorted(base.glob(name + "-*.db"))]:
        with database(db) as select:
            for modern in (True, False):
                sessions, messages, parts = (
                    ("session_v2", "session_message", "session_part")
                    if modern
                    else ("session", "message", "part")
                )
                directories = dict(select(f"SELECT id,directory FROM {sessions}"))
                role_col, order = ("type", "ordinal") if modern else ("NULL", "id")
                for sid, mid, role, raw in select(
                    f"SELECT session_id,id,{role_col},data FROM {messages}"
                ):
                    if (sid, mid) in seen:
                        continue
                    data = obj(decode(raw))
                    role = role or data.get("role")
                    if role not in ("user", "assistant"):
                        continue
                    # Parts contain tool output and can be large. Keep one message at a time.
                    pieces = [
                        obj(decode(row[0]))
                        for row in select(
                            f"SELECT data FROM {parts} WHERE message_id=? ORDER BY {order}", (mid,)
                        )
                    ]
                    message(sid, mid, role, data, pieces or data.get("content"), directories.get(sid))
    storage = base / "storage"
    directories = {}
    for path in storage.glob("session/*/*.json"):
        sess = obj(read_json(path))
        directories[ident(sess.get("id"))] = sess.get("directory")
    for path in storage.glob("message/*/*.json"):
        data = obj(read_json(path))
        sid = ident(data.get("sessionID")) or path.parent.name
        mid = ident(data.get("id")) or path.stem
        pieces = [read_json(p) for p in sorted((storage / "part" / path.stem).glob("*.json"))]
        message(sid, mid, data.get("role"), data, pieces, directories.get(sid))


def scan_opencode(year_start, year_end, root=None):
    rec = Records("opencode", year_start, year_end)
    scan_store(rec, Path(root) if root else data_home() / "opencode", "opencode")
    return rec.streams
