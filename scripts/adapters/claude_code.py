"""Claude Code local log adapter (~/.claude/projects/**/*.jsonl)."""
import glob
import json
import os
from concurrent.futures import ProcessPoolExecutor

from .storage import ident, number
from .common import (
    categorize_tool,
    clean_prompt_text,
    estimate_cost_usd,
    is_subagent_tool,
    normalize_model,
    parse_ts,
    project_name,
)

AGENT_ID = "claude-code"


def _extract_user_text(content):
    if isinstance(content, str):
        return clean_prompt_text(content)
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return None
        parts = [ident(c.get("text")) for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return clean_prompt_text(" ".join(parts))
    return None


def _scan_file(args):
    path, y0, y1 = args
    events = []
    prompts = {}
    turns = {}
    tools = {}
    last_model = None
    fallback_sid = os.path.splitext(os.path.basename(path))[0]

    try:
        fh = open(path, "r", errors="ignore")
    except OSError:
        return events, list(prompts.values()), list(turns.values()), list(tools.values())

    with fh:
        for line in fh:
            if '"user"' not in line and '"assistant"' not in line:
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
            except Exception:
                continue
            typ = obj.get("type")
            if typ not in ("user", "assistant"):
                continue
            ts = parse_ts(obj.get("timestamp"))
            if ts is None or ts < y0 or ts >= y1:
                continue
            cwd = obj.get("cwd")
            proj = project_name(cwd) if cwd else None
            if cwd and proj is None:
                # Explicitly skipped temp folder
                continue
            sid = f"{AGENT_ID}:{obj.get('sessionId') or fallback_sid}"
            is_sidechain = bool(obj.get("isSidechain"))
            msg = obj.get("message") or {}
            if not isinstance(msg, dict):
                continue

            if typ == "user":
                text = _extract_user_text(msg.get("content"))
                events.append((ts, sid, AGENT_ID, proj, last_model))
                is_automated = (
                    is_sidechain
                    or bool(obj.get("isMeta"))
                    or obj.get("promptSource") in ("sdk", "system")
                    or obj.get("turnOrigin") in ("sdk", "task_notification", "system")
                    or obj.get("entrypoint") == "sdk-ts"
                )
                if text and not is_automated:
                    uid = ident(obj.get("uuid")) or f"{sid}:{ts}:{len(text)}"
                    if uid not in prompts:
                        prompts[uid] = (ts, text, len(text), proj, sid, AGENT_ID, last_model)
            else:
                raw_model = msg.get("model") or obj.get("requestedModel")
                model = normalize_model(raw_model)
                if model:
                    last_model = model
                events.append((ts, sid, AGENT_ID, proj, model or last_model))

                u = msg.get("usage")
                if isinstance(u, dict) and model:
                    mid = ident(msg.get("id")) or ident(obj.get("requestId")) or ident(obj.get("uuid")) or f"{sid}:{ts}"
                    tin = number(u.get("input_tokens") or 0)
                    tout = number(u.get("output_tokens") or 0)
                    tcw = number(u.get("cache_creation_input_tokens") or 0)
                    tcr = number(u.get("cache_read_input_tokens") or 0)
                    prev = turns.get(mid)
                    if prev is None or (tin + tout + tcw + tcr) >= (prev[6] + prev[7] + prev[8] + prev[9]):
                        cost = estimate_cost_usd(raw_model, tin, tout, tcw, tcr)
                        turns[mid] = (ts, sid, AGENT_ID, proj, model, raw_model, tin, tout, tcw, tcr, cost)

                content = msg.get("content")
                if isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") == "tool_use":
                            tname = ident(blk.get("name")) or ""
                            tid = ident(blk.get("id")) or f"{sid}:{ts}:{tname}:{len(tools)}"
                            if tid not in tools:
                                tools[tid] = (
                                    ts,
                                    sid,
                                    AGENT_ID,
                                    model or last_model,
                                    tname,
                                    categorize_tool(tname),
                                    is_subagent_tool(tname),
                                )

    return events, list(prompts.values()), list(turns.values()), list(tools.values())


def scan_claude_code(year_start, year_end, root=None):
    base = os.path.expanduser(root or os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude", "projects"))
    if not os.path.isdir(base):
        return [], [], [], []
    files = glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True)
    if not files:
        return [], [], [], []

    all_events, all_prompts, all_turns, all_tools = [], [], [], []
    tasks = [(f, year_start, year_end) for f in files]
    workers = min(8, os.cpu_count() or 4)
    if len(tasks) > 20:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for ev, pr, tr, tl in ex.map(_scan_file, tasks, chunksize=16):
                all_events.extend(ev)
                all_prompts.extend(pr)
                all_turns.extend(tr)
                all_tools.extend(tl)
    else:
        for t in tasks:
            ev, pr, tr, tl = _scan_file(t)
            all_events.extend(ev)
            all_prompts.extend(pr)
            all_turns.extend(tr)
            all_tools.extend(tl)

    return all_events, all_prompts, all_turns, all_tools
