"""xai-org/grok-build: session/storage, session/usage_file and extensions/notification."""

import os
from pathlib import Path
from urllib.parse import unquote

from .common import is_subagent_tool, parse_ts, project_name
from .storage import Records, blocks_text, ident, lines, number, obj, objects, read_json


def _project(group, info):
    cwd = info.get("cwd")
    if not cwd:
        try:
            cwd = (group / ".cwd").read_text().strip()
        except (OSError, UnicodeError):
            cwd = unquote(group.name)
    return project_name(cwd)


def _usage(rec, ts, sid, project, model, usage):
    # Parent usage folds in subagent calls. Cache and reasoning are subsets of
    # input and output respectively. modelUsage partitions the top-level totals.
    by_model = {m: r for m, r in obj(usage.get("modelUsage")).items() if isinstance(r, dict)}
    if not by_model:
        by_model = {ident(usage.get("primaryModelId") or model): usage}
    for name, row in by_model.items():
        inp = number(row.get("inputTokens"))
        read = min(inp, number(row.get("cachedReadTokens")))
        write = min(inp - read, number(row.get("cacheCreationTokens")))
        ticks = row.get("costUsdTicks")
        cost = None
        if (
            type(ticks) is int
            and 0 < ticks <= 2**63 - 1
            and not (row.get("costIsPartial") or usage.get("usageIsIncomplete"))
        ):
            cost = ticks / 1e10
        rec.add(
            ts,
            sid,
            project,
            name,
            usage=(inp - read - write, row.get("outputTokens"), write, read),
            cost=cost,
        )


def _chat_fallback(rec, folder, sid, project, model, summary, ledger):
    # Raw chat items have no clocks. Attribute them to a session only when
    # both endpoints are inside the requested year. A fork can inherit them.
    since = parse_ts(summary.get("created_at"))
    until = parse_ts(summary.get("updated_at"))
    if (
        since is None
        or until is None
        or not rec.start <= since <= until < rec.end
        or summary.get("parent_session_id")
    ):
        return
    for item in lines(folder / "chat_history.jsonl"):
        role = item.get("type") or item.get("role")
        if role == "user" and item.get("synthetic_reason") in (None, "interjection"):
            rec.add(since, sid, project, model, prompt=blocks_text(item.get("content")))
        elif role == "assistant":
            calls = [
                c.get("name") or obj(c.get("function")).get("name")
                for c in objects(item.get("tool_calls"))
            ]
            rec.add(until, sid, project, item.get("model_id") or model, calls=calls, turn=not ledger)


def _session(rec, folder, summary, sid, children):
    info = obj(summary.get("info"))
    project = _project(folder.parent, info)
    signals = obj(read_json(folder / "signals.json"))
    model = summary.get("current_model_id") or signals.get("primaryModelId")
    # fork_summary resets created_at when copying the parent's transcript and ledger.
    born = parse_ts(summary.get("created_at")) if summary.get("parent_session_id") else None
    usage_file = obj(read_json(folder / "usage.json"))
    ledger = {}
    for row in objects(usage_file.get("turns")):
        ts = parse_ts(row.get("endedAt"))
        idx = row.get("turnNumber")
        if (
            type(idx) is int
            and ts is not None
            and rec.start <= ts < rec.end
            and ("inputTokens" in row or "outputTokens" in row or obj(row.get("modelUsage")))
            and (born is None or ts >= born)
            and usage_file.get("sessionId", sid) == sid
        ):
            ledger[idx] = (ts, row)
    for ts, row in ledger.values():
        _usage(rec, ts, sid, project, model, row)

    seen_events, seen_tools, completed = set(), set(), set()
    pending, pending_ts, pending_index = [], None, None
    marked = observed = spawned = False
    # For older streams without turn_completed, group assistant chunks by prompt.
    responses = {}
    active_prompt = 0
    for event in lines(folder / "updates.jsonl"):
        if event.get("method") not in ("session/update", "_x.ai/session/update"):
            continue
        params = obj(event.get("params"))
        update, meta = obj(params.get("update")), obj(params.get("_meta"))
        details = obj(update.get("_meta"))
        eid = ident(meta.get("eventId"))
        ts = parse_ts(meta.get("agentTimestampMs")) or parse_ts(event.get("timestamp"))
        if (
            params.get("sessionId", sid) != sid
            or meta.get("isReplay")
            or ts is None
            or (born is not None and ts < born)
            or (eid and eid in seen_events)
        ):
            continue
        if eid:
            seen_events.add(eid)
        kind = update.get("sessionUpdate")
        index = details.get("promptIndex")
        if pending and (kind != "user_message_chunk" or index != pending_index):
            rec.add(pending_ts, sid, project, model, prompt="".join(pending))
            pending.clear()
        if kind == "user_message_chunk":
            marked = marked or index is not None
            if (
                details.get("hideFromScrollback")
                or details.get("syntheticPrompt")
                or (marked and index is None)
            ):
                continue
            observed = True
            model = details.get("modelId") or model
            if not pending:
                pending_ts, pending_index = ts, index
                active_prompt += 1
            pending.append(blocks_text(update.get("content")))
        elif kind in ("agent_message_chunk", "agent_thought_chunk"):
            observed = True
            pid = ident(meta.get("promptId")) or active_prompt
            responses[pid] = (ts, model)
        elif kind == "tool_call":
            observed = True
            call_id = ident(update.get("toolCallId"))
            if call_id and call_id in seen_tools:
                continue
            seen_tools.add(call_id)
            tool = obj(details.get("x.ai/tool")).get("name") or update.get("title")
            if is_subagent_tool(tool):
                spawned = True
            rec.add(ts, sid, project, model, calls=[tool])
        elif kind == "subagent_spawned":
            if child := ident(update.get("child_session_id")):
                children[child] = ts
        elif kind == "turn_completed":
            observed = True
            pid = ident(update.get("prompt_id")) or ident(meta.get("promptId")) or active_prompt
            if pid in completed:
                continue
            completed.add(pid)
            responses.pop(active_prompt, None)
            # A terminal and ledger write have independent timestamps and no
            # shared primary key. Prefer one dated usage source per session/year.
            if not ledger:
                _usage(rec, ts, sid, project, model, obj(update.get("usage")))
    if pending:
        rec.add(pending_ts, sid, project, model, prompt="".join(pending))
    if not ledger:
        for pid, (ts, name) in responses.items():
            if pid not in completed:
                rec.add(ts, sid, project, name, turn=True)
    if not observed:
        tool_start = len(rec.streams[3])
        _chat_fallback(rec, folder, sid, project, model, summary, ledger)
        # The raw history may already contain the spawn tool.
        spawned = any(row[6] for row in rec.streams[3][tool_start:])
    if not spawned:
        for ts in children.values():
            rec.add(ts, sid, project, model, calls=["task"])


def scan_grok_build(start, end, root=None):
    rec = Records("grok-build", start, end)
    base = Path(root or os.getenv("GROK_HOME") or "~/.grok").expanduser() / "sessions"
    groups = sorted(p for p in base.glob("*/*") if p.is_dir())
    delegated = {}
    child_ids = set()
    for folder in groups:
        children = {}
        for path in folder.glob("subagents/*/meta.json"):
            meta = obj(read_json(path))
            child = ident(meta.get("child_session_id"))
            if child:
                children[child] = meta.get("started_at")
        delegated[folder] = children
        child_ids.update(children)
    seen = set()
    for folder in groups:
        summary = obj(read_json(folder / "summary.json"))
        sid = ident(obj(summary.get("info")).get("id")) or folder.name
        if sid in seen or sid in child_ids or ident(summary.get("session_kind")).startswith("subagent"):
            continue
        before = len(rec.streams[0])
        _session(rec, folder, summary, sid, delegated[folder])
        if len(rec.streams[0]) > before:
            seen.add(sid)
    return rec.streams
