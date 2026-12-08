"""Cursor local agent-transcripts adapter (~/.cursor/projects/**/agent-transcripts)."""
from collections import Counter
import glob
import json
import os
import re
from pathlib import Path

from .storage import Records, decode, editor_dirs, ident, number, obj, objects, read_json, rows, uri_project

from .common import (
    categorize_tool,
    clean_prompt_text,
    estimate_cost_usd,
    is_subagent_tool,
    normalize_model,
    parse_ts,
    project_name,
)

AGENT_ID = "cursor"


def _proj_from_cursor_path(path):
    # e.g. ~/.cursor/projects/Users-hs-code-games/agent-transcripts/...
    m = re.search(r"/projects/([^/]+)/", path)
    if not m:
        return None
    slug = m.group(1)
    reconstructed = "/" + slug.replace("-", "/")
    if os.path.exists(reconstructed):
        return project_name(reconstructed)
    parts = [p for p in slug.split("-") if p and p.lower() not in ("users", "hs", "code", "dev", "projects")]
    return parts[-1] if parts else slug


def _transcripts(year_start, year_end, root=None):
    base = os.path.expanduser(root or "~/.cursor/projects")
    if not os.path.isdir(base):
        return [], [], [], []
    files = glob.glob(os.path.join(base, "**", "agent-transcripts", "**", "*.jsonl"), recursive=True)
    if not files:
        return [], [], [], []

    events, prompts, turns, tools = [], [], [], []
    for path in files:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        proj = _proj_from_cursor_path(path)
        sid = f"{AGENT_ID}:{os.path.splitext(os.path.basename(path))[0]}"
        last_model = None
        lines = []
        try:
            with open(path, "r", errors="ignore") as fh:
                for line in fh:
                    try:
                        record = json.loads(line)
                        if isinstance(record, dict):
                            lines.append(record)
                    except Exception:
                        continue
        except OSError:
            continue
        if not lines:
            continue

        # Fallback timestamp spread if transcript lines lack per-line timestamps
        n = len(lines)
        for i, record in enumerate(lines):
            ts = parse_ts(record.get("timestamp") or record.get("created_at") or record.get("createdAt"))
            if ts is None:
                ts = mtime - max(0, (n - 1 - i) * 30)
            if ts < year_start or ts >= year_end:
                continue
            role = record.get("role") or (record["message"].get("role") if isinstance(record.get("message"), dict) else None)
            msg = record.get("message") if isinstance(record.get("message"), dict) else record
            raw_m = msg.get("model") or record.get("model")
            m = normalize_model(raw_m) or last_model
            if m:
                last_model = m

            events.append((ts, sid, AGENT_ID, proj, m))
            content = msg.get("content")
            if role == "user":
                if isinstance(content, str):
                    txt = clean_prompt_text(content)
                elif isinstance(content, list):
                    txt = clean_prompt_text(" ".join(ident(c.get("text")) for c in content if isinstance(c, dict) and c.get("type") == "text"))
                else:
                    txt = None
                if txt:
                    prompts.append((ts, txt, len(txt), proj, sid, AGENT_ID, m))
            elif role == "assistant":
                u = msg.get("usage") or record.get("usage")
                if isinstance(u, dict) and m:
                    tin = number(u.get("input_tokens") or u.get("prompt_tokens") or 0)
                    tout = number(u.get("output_tokens") or u.get("completion_tokens") or 0)
                    tcw = number(u.get("cache_creation_input_tokens") or 0)
                    tcr = number(u.get("cache_read_input_tokens") or 0)
                    cost = estimate_cost_usd(raw_m, tin, tout, tcw, tcr)
                    turns.append((ts, sid, AGENT_ID, proj, m, raw_m, tin, tout, tcw, tcr, cost))
                if isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") in ("tool_use", "tool_call"):
                            tname = blk.get("name") or ""
                            if tname:
                                tools.append((ts, sid, AGENT_ID, m, tname, categorize_tool(tname), is_subagent_tool(tname)))

    return events, prompts, turns, tools


def _workspace(meta):
    uri = obj(obj(meta.get("workspaceIdentifier")).get("uri"))
    return uri_project(uri.get("fsPath") or uri.get("external"))


def _kv(db, prefix):
    # Pages bound memory even for global DBs containing years of tool result blobs.
    last = ""
    while True:
        page = rows(db, "SELECT key,value FROM cursorDiskKV WHERE key GLOB ? AND key > ? "
                    "ORDER BY key LIMIT 32", (prefix + "*", last))
        if not page:
            return
        for last, value in page:
            yield last[len(prefix):], decode(value)


def scan_cursor(year_start, year_end, root=None):
    """Cursor 2.x/3.x layout: github.com/Callum-Ward/cursaves/docs/how-cursor-stores-chats.md."""
    legacy = _transcripts(year_start, year_end, root)
    dirs = [Path(root)] if root else editor_dirs(["Cursor"])
    rec = Records("cursor", year_start, year_end)
    seen = set()
    for base in dirs:
        workspace = {}
        databases = sorted(base.glob("workspaceStorage/*/state.vscdb"))
        databases.append(base / "globalStorage/state.vscdb")
        for db in databases:
            folder = uri_project(obj(read_json(db.parent / "workspace.json")).get("folder"))
            for row in rows(db, "SELECT value FROM ItemTable WHERE key IN "
                            "('composer.composerData','composer.composerHeaders')"):
                for meta in objects(obj(decode(row[0])).get("allComposers")):
                    sid = ident(meta.get("composerId"))
                    workspace[sid] = _workspace(meta) or folder or workspace.get(sid)
        for db in databases:
            models, headers = {}, {}
            def bubble(sid, bid, data):
                key = (sid, bid)
                if key in seen or data.get("type") not in (1, 2):
                    return
                tool = obj(data.get("toolFormerData"))
                when = (data.get("createdAt") or data.get("startedAtMs")
                        or obj(tool.get("additionalData")).get("startedAtMs")
                        or headers.get(key))
                if parse_ts(when) is None:
                    return
                seen.add(key)
                raw = obj(data.get("modelInfo")).get("modelName") or models.get(sid)
                rec.add(when, sid, workspace.get(sid), raw,
                        prompt=data.get("text") if data["type"] == 1 else None,
                        calls=[tool.get("name")] if data["type"] == 2 else [])
            for sid, value in _kv(db, "composerData:"):
                meta = obj(value)
                models[sid] = obj(meta.get("modelConfig")).get("modelName")
                workspace[sid] = _workspace(meta) or workspace.get(sid)
                for header in objects(meta.get("fullConversationHeadersOnly")):
                    headers[sid, ident(header.get("bubbleId"))] = header.get("createdAt")
                for i, item in enumerate(objects(meta.get("conversation"))):
                    bubble(sid, ident(item.get("bubbleId")) or str(i), item)
            for key, value in _kv(db, "composerConvHeaders:"):
                sid = key.partition(":")[0]
                for header in objects(value):
                    headers[sid, ident(header.get("bubbleId"))] = header.get("createdAt")
            for key, value in _kv(db, "bubbleId:"):
                sid, _, bid = key.partition(":")
                bubble(sid, bid, obj(value))
    # Transcript exports and Composer bubbles can describe the same session.
    # Use the more complete source for each metric, preserving JSONL-only tools.
    for idx, (dest, source) in enumerate(zip(legacy, rec.streams)):
        if not source:
            continue
        sid_column = 4 if idx == 1 else 1
        old_counts = Counter(item[sid_column] for item in dest)
        db_counts = Counter(item[sid_column] for item in source)
        use_db = {sid for sid, n in db_counts.items() if n >= old_counts[sid]}
        dest[:] = [item for item in dest if item[sid_column] not in use_db]
        dest.extend(item for item in source if item[sid_column] in use_db)
    return legacy
