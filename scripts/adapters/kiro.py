"""Kiro CLI's conversations_v2, flat v1 event log, and v3 session transcript.

Wire examples: kenn-io/agentsview internal/parser/testdata/kiro_sqlite, and
rimio-ai/rimz docs/externals/agent-adapter/kiro-reference.md (Kiro 2.30).
"""

import os
from pathlib import Path

from .common import parse_ts, project_name
from .storage import (
    Records,
    data_home,
    database,
    decode,
    ident,
    lines,
    obj,
    objects,
    read_json,
)


def _session_time(rec, start, end):
    a, b = parse_ts(start), parse_ts(end)
    if a is not None and b is not None and rec.start <= a <= b < rec.end:
        return a
    return None


def _repeated(seen, key):
    if not key:
        return False
    if key in seen:
        return True
    seen.add(key)
    return False


def _flat(rec, path, sid, meta):
    project = project_name(meta.get("cwd"))
    state = obj(meta.get("session_state"))
    model = obj(obj(state.get("rts_model_state")).get("model_info")).get("model_id") or obj(
        state.get("model_info")
    ).get("model_id")
    fallback = _session_time(rec, meta.get("created_at"), meta.get("updated_at"))
    ts = fallback
    messages, calls = set(), set()
    for event in lines(path):
        data = obj(event.get("data"))
        kind = event.get("kind")
        if event.get("version", "v1") != "v1" or kind not in ("Prompt", "AssistantMessage"):
            continue
        mid = ident(data.get("message_id"))
        if _repeated(messages, (kind, mid) if mid else None):
            continue
        blocks = list(objects(data.get("content")))
        clock = parse_ts(obj(data.get("meta")).get("timestamp"))
        if kind == "Prompt":
            ts = clock or fallback
            parts = []
            for block in blocks:
                if block.get("kind") == "text":
                    value = block.get("data")
                    parts.append(ident(obj(value).get("data") if isinstance(value, dict) else value))
            rec.add(ts, sid, project, model, prompt="\n".join(parts))
        else:
            tools = []
            for block in blocks:
                tool = obj(block.get("data"))
                key = ident(tool.get("toolUseId") or tool.get("tool_use_id"))
                if block.get("kind") == "toolUse" and not _repeated(calls, key):
                    tools.append(tool.get("name"))
            # Most v1 assistant records have no clock. Anchor to their prompt.
            rec.add(clock or ts, sid, project, model, calls=tools, turn=True)


def _current(rec, path, sid):
    meta = obj(read_json(path.parent / "session.json"))
    if meta.get("createdReason") == "subagent":
        return
    born = parse_ts(meta.get("createdAt")) if meta.get("parentSessionId") else None
    paths = meta.get("workspacePaths")
    project = project_name(paths[0]) if isinstance(paths, list) and paths else None
    model = meta.get("modelId")
    messages, calls = set(), set()
    pending = None
    for event in lines(path):
        data = obj(event.get("payload"))
        kind = ident(data.get("type"))
        ts = parse_ts(event.get("timestamp"))
        if ts is None or (born is not None and ts < born):
            continue
        # The same id may identify multiple records of different kinds.
        eid = ident(event.get("id"))
        if _repeated(messages, (kind, eid, ts) if eid else None):
            continue
        if kind == "model_route":
            model = data.get("toModel") or model
        elif kind == "user":
            if pending:
                rec.add(*pending, turn=True)
                pending = None
            if data.get("source") != "hook":
                rec.add(ts, sid, project, model, prompt=data.get("content"))
        elif kind == "assistant" and data.get("operationType") in (None, "Say", "Print"):
            model = data.get("reasoningModelId") or model
            pending = (ts, sid, project, model)
        elif kind == "tool_call":
            cid = ident(data.get("toolCallId"))
            if not _repeated(calls, cid):
                rec.add(ts, sid, project, model, calls=[data.get("toolName")])
        elif kind == "sub_agent_start":
            child = ident(data.get("subSessionId"))
            if child and not _repeated(calls, ("spawn", child)):
                rec.add(ts, sid, project, model, calls=["invoke_subagent"])
        elif kind == "turn_end":
            rec.add(ts, sid, project, model, turn=True)
            pending = None
        # usage_summary reports credits, context occupancy and estimated throughput.
    if pending:
        rec.add(*pending, turn=True)


def _sqlite(rec, path, seen):
    with database(path) as select:
        for table in ("conversations_v2", "conversations"):
            for raw in select(f"SELECT * FROM {table}"):
                row = dict(raw)
                state = obj(decode(row.get("value")))
                sid = ident(row.get("conversation_id") or state.get("conversation_id"))
                if not sid or sid in seen:
                    continue
                count = len(rec.streams[0])
                fallback = _session_time(rec, row.get("created_at"), row.get("updated_at"))
                model = obj(state.get("model_info")).get("model_id")
                replies, calls, prompts = set(), set(), set()
                for item in objects(state.get("history")):
                    user = obj(item.get("user"))
                    cwd = obj(obj(user.get("env_context")).get("env_state")).get(
                        "current_working_directory"
                    )
                    project = project_name(cwd or row.get("key"))
                    start = parse_ts(user.get("timestamp"))
                    prompt = obj(obj(user.get("content")).get("Prompt")).get("prompt")
                    if isinstance(prompt, str) and not _repeated(
                        prompts, (start, prompt) if start else None
                    ):
                        rec.add(start or fallback, sid, project, model, prompt=prompt)
                    assistant = obj(item.get("assistant"))
                    reply = obj(assistant.get("Response") or assistant.get("ToolUse"))
                    if reply and not _repeated(replies, ident(reply.get("message_id"))):
                        request = obj(item.get("request_metadata"))
                        tools = [
                            t.get("name")
                            for t in objects(reply.get("tool_uses"))
                            if not _repeated(calls, ident(t.get("id")))
                        ]
                        when = parse_ts(request.get("stream_end_timestamp_ms")) or start or fallback
                        rec.add(when, sid, project, model, calls=tools, turn=True)
                if len(rec.streams[0]) > count:
                    seen.add(sid)


def scan_kiro(start, end, root=None):
    rec = Records("kiro", start, end)
    base = Path(root or os.getenv("KIRO_HOME") or "~/.kiro").expanduser() / "sessions"
    seen = set()
    for pattern in ("*/sess_*/messages.jsonl", "sess_*/messages.jsonl"):
        for path in sorted(base.glob(pattern)):
            if path.parent.parent.name in ("snapshots", ".history"):
                continue
            sid = path.parent.name
            if sid not in seen:
                before = len(rec.streams[0])
                _current(rec, path, sid)
                if len(rec.streams[0]) > before:
                    seen.add(sid)
    for path in sorted((base / "cli").glob("*.jsonl")):
        meta = obj(read_json(path.with_suffix(".json")))
        sid = ident(meta.get("session_id")) or path.stem
        if sid not in seen:
            before = len(rec.streams[0])
            _flat(rec, path, sid, meta)
            if len(rec.streams[0]) > before:
                seen.add(sid)
    db_dirs = (
        [Path(root)]
        if root
        else [Path.home() / "Library/Application Support/kiro-cli", data_home() / "kiro-cli"]
    )
    for folder in db_dirs:
        _sqlite(rec, folder / "data.sqlite3", seen)
    return rec.streams
