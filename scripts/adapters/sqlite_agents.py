"""Goose session_manager.rs, Crush internal/db, and Zed agent/db.rs local databases."""

import io
import os
from pathlib import Path

from .common import parse_ts, project_name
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
    rows,
)


def _within(rec, since, until):
    start, end = parse_ts(since), parse_ts(until)
    return start is not None and end is not None and rec.start <= start <= end < rec.end


def _db_time(value):
    # SQLite CURRENT_TIMESTAMP is UTC.
    if isinstance(value, str) and len(value) == 19 and value[10] == " ":
        return value + "+00:00"
    return value


def scan_goose(start, end, root=None):
    rec = Records("goose", start, end)
    if root:
        paths = [Path(root) / "sessions.db"]
    elif os.getenv("GOOSE_PATH_ROOT"):
        paths = [Path(os.environ["GOOSE_PATH_ROOT"]) / "data/sessions/sessions.db"]
    else:
        paths = [
            d / name / "sessions/sessions.db"
            for d in (data_home(), Path.home() / "Library/Application Support")
            for name in ("goose", "Block/goose")
        ]
    seen_sessions = set()
    for db in paths:
        with database(db) as select:
            for raw in select("SELECT * FROM sessions"):
                session = dict(raw)
                sid = session.get("id")
                if not ident(sid) or sid in seen_sessions:
                    continue
                seen_sessions.add(sid)
                proj = project_name(session.get("working_dir"))
                model = obj(decode(session.get("model_config_json"))).get("model_name")
                ledger = list(select("SELECT * FROM usage_ledger WHERE session_id=?", (sid,)))
                messages = list(
                    select(
                        "SELECT role,content_json,created_timestamp FROM messages "
                        "WHERE session_id=? ORDER BY created_timestamp,id",
                        (sid,),
                    )
                )
                last_assistant = next(
                    (i for i in reversed(range(len(messages))) if messages[i][0] == "assistant"), None
                )
                for i, (role, content, ts) in enumerate(messages):
                    if role not in ("user", "assistant"):
                        continue
                    blocks = decode(content)
                    calls = [
                        obj(obj(b.get("toolCall")).get("value")).get("name")
                        for b in objects(blocks)
                        if b.get("type") == "toolRequest"
                    ]
                    counts, cost = None, None
                    if (
                        not ledger
                        and i == last_assistant
                        and _within(
                            rec, _db_time(session.get("created_at")), _db_time(session.get("updated_at"))
                        )
                    ):
                        cr = number(session.get("accumulated_cache_read_tokens"))
                        cw = number(session.get("accumulated_cache_write_tokens"))
                        counts = (
                            max(0, number(session.get("accumulated_input_tokens")) - cr - cw),
                            session.get("accumulated_output_tokens"),
                            cw,
                            cr,
                        )
                        cost = session.get("accumulated_cost")
                    rec.add(
                        ts,
                        sid,
                        proj,
                        model,
                        blocks_text(blocks) if role == "user" else None,
                        counts,
                        cost,
                        calls,
                        turn=role == "assistant" and not ledger,
                    )
                for raw_usage in ledger:
                    u = dict(raw_usage)
                    # input_tokens includes cache on the normalized Goose ledger.
                    cr, cw = number(u.get("cache_read_tokens")), number(u.get("cache_write_tokens"))
                    inp = number(u.get("input_tokens"))
                    rec.add(
                        u.get("created_timestamp"),
                        sid,
                        proj,
                        u.get("model") or model,
                        usage=(max(0, inp - cr - cw), u.get("output_tokens"), cw, cr),
                        cost=u.get("cost"),
                    )
    return rec.streams


def scan_crush(start, end, root=None):
    rec = Records("crush", start, end)
    base = Path(root) if root else data_home() / "crush"
    projects = {}
    for entry in objects(obj(read_json(base / "projects.json")).get("projects")):
        directory = entry.get("path")
        data = entry.get("data_dir") or ".crush"
        if isinstance(directory, str) and isinstance(data, str) and Path(directory).is_absolute():
            projects[Path(directory) / data / "crush.db"] = project_name(directory)
    local = base if root else Path.cwd() / ".crush"
    projects.setdefault(local / "crush.db", project_name(str(local.parent)))
    for db, proj in projects.items():
        for sid, cost, since, until in rows(
            db,
            "SELECT id,cost,created_at,updated_at FROM sessions WHERE COALESCE(parent_session_id,'')=''",
        ):
            records = rows(
                db,
                "SELECT role,parts,model,created_at FROM messages WHERE session_id=? "
                "ORDER BY created_at,id",
                (sid,),
            )
            last = next((i for i in reversed(range(len(records))) if records[i][0] == "assistant"), None)
            for i, (role, content, model, ts) in enumerate(records):
                if role not in ("user", "assistant"):
                    continue
                parts = list(objects(decode(content)))
                prompt = "\n".join(
                    ident(obj(p.get("data")).get("text"))
                    for p in parts
                    if p.get("type") == "text" and not obj(p.get("data")).get("hidden")
                )
                calls = [obj(p.get("data")).get("name") for p in parts if p.get("type") == "tool_call"]
                rec.add(
                    ts,
                    sid,
                    proj,
                    model,
                    prompt if role == "user" else None,
                    calls=calls,
                    turn=role == "assistant",
                    cost=cost if i == last and _within(rec, since, until) else 0,
                )
    return rec.streams


def _zed_json(kind, data):
    if kind == "json":
        return obj(decode(data))
    if kind == "zstd" and isinstance(data, bytes):
        try:
            from compression import zstd
        except ImportError:
            return {}
        try:
            with zstd.open(io.BytesIO(data)) as file:
                limit = 32 * 1024 * 1024
                buf = file.read(limit + 1)
                if len(buf) <= limit:
                    return obj(decode(buf))
        except (OSError, ValueError, EOFError, zstd.ZstdError):
            pass
    return {}


def scan_zed(start, end, root=None):
    rec = Records("zed", start, end)
    bases = (
        [Path(root)]
        if root
        else [Path.home() / "Library/Application Support/Zed/threads", data_home() / "zed/threads"]
    )
    for base in bases:
        with database(base / "threads.db") as select:
            for raw in select("SELECT * FROM threads WHERE data_type IN ('json','zstd')"):
                row = dict(raw)
                thread = _zed_json(row["data_type"], row.get("data"))
                if not thread or thread.get("imported"):
                    continue
                since = row.get("created_at") or obj(thread.get("initial_project_snapshot")).get(
                    "timestamp"
                )
                when = row.get("updated_at") or thread.get("updated_at")
                if since and not _within(rec, _db_time(since), _db_time(when)):
                    continue  # No per-message clocks for splitting cross-year threads.
                sid, model = row.get("id"), obj(thread.get("model")).get("model")
                proj = project_name(ident(row.get("folder_paths")).partition("\n")[0])
                usages = obj(thread.get("request_token_usage"))
                messages = list(objects(thread.get("messages")))
                last = next((i for i in reversed(range(len(messages))) if "Agent" in messages[i]), None)
                pending = {}
                for i, msg in enumerate(messages):
                    if "User" in msg:
                        user = obj(msg["User"])
                        text = "\n".join(ident(b.get("Text")) for b in objects(user.get("content")))
                        rec.add(_db_time(when), sid, proj, model, prompt=text)
                        pending = obj(usages.get(ident(user.get("id"))))
                    if "Agent" in msg:
                        calls = [
                            obj(b.get("ToolUse")).get("name")
                            for b in objects(obj(msg["Agent"]).get("content"))
                        ]
                        u = (
                            pending
                            if usages
                            else obj(thread.get("cumulative_token_usage"))
                            if i == last
                            else {}
                        )
                        rec.add(
                            _db_time(when),
                            sid,
                            proj,
                            model,
                            calls=calls,
                            turn=True,
                            usage=tuple(
                                u.get(k)
                                for k in (
                                    "input_tokens",
                                    "output_tokens",
                                    "cache_creation_input_tokens",
                                    "cache_read_input_tokens",
                                )
                            ),
                        )
                        pending = {}
    return rec.streams
