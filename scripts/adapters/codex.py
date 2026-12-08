"""OpenAI Codex CLI local log adapter (~/.codex/sessions & archived_sessions)."""
import glob
import json
import os
from concurrent.futures import ProcessPoolExecutor

from .storage import ident, number
from .common import (
    categorize_codex_exec,
    categorize_tool,
    clean_prompt_text,
    estimate_cost_usd,
    is_subagent_tool,
    normalize_model,
    parse_ts,
    project_name,
)

AGENT_ID = "codex"


def _extract_codex_user_text(content):
    if isinstance(content, str):
        return clean_prompt_text(content)
    if isinstance(content, list):
        parts = []
        for c in content:
            if isinstance(c, dict) and c.get("type") in ("input_text", "text", "output_text"):
                parts.append(ident(c.get("text")))
        return clean_prompt_text(" ".join(parts))
    return None


def _scan_file(args):
    path, y0, y1 = args
    events = []
    prompts = []
    turns = {}
    fallback_turns = {}
    tools = {}
    sid_raw = os.path.splitext(os.path.basename(path))[0]
    cwd = None
    proj = None
    cur_model = None
    cur_raw_model = None
    is_subagent_session = False

    try:
        fh = open(path, "r", errors="ignore")
    except OSError:
        return None, events, prompts, [], []

    with fh:
        for idx, line in enumerate(fh):
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
            except Exception:
                continue
            typ = obj.get("type")
            p = obj.get("payload")
            if not isinstance(p, dict):
                continue

            if typ == "session_meta":
                sid_raw = ident(p.get("id")) or ident(p.get("session_id")) or sid_raw
                cwd = p.get("cwd") or cwd
                if cwd:
                    proj = project_name(cwd)
                src = p.get("source")
                if isinstance(src, dict) and "subagent" in src:
                    is_subagent_session = True
                elif isinstance(src, str) and "subagent" in src.lower():
                    is_subagent_session = True
                continue

            if typ == "turn_context":
                if p.get("cwd"):
                    cwd = p["cwd"]
                    proj = project_name(cwd)
                if p.get("model"):
                    cur_raw_model = p["model"]
                    cur_model = normalize_model(cur_raw_model) or cur_model
                continue

            ts = parse_ts(obj.get("timestamp"))
            if ts is None or ts < y0 or ts >= y1:
                continue
            sid = f"{AGENT_ID}:{sid_raw}"

            if typ == "response_item":
                rtyp = p.get("type")
                role = p.get("role")
                if rtyp == "message" and role == "user":
                    text = _extract_codex_user_text(p.get("content"))
                    events.append((ts, sid, AGENT_ID, proj, cur_model))
                    if text and not is_subagent_session:
                        prompts.append((ts, text, len(text), proj, sid, AGENT_ID, cur_model))
                elif rtyp == "message" and role == "assistant":
                    events.append((ts, sid, AGENT_ID, proj, cur_model))
                elif rtyp in ("function_call", "custom_tool_call"):
                    tname = ident(p.get("name")) or ""
                    tid = ident(p.get("call_id")) or ident(p.get("id")) or f"{sid}:{idx}:{tname}"
                    events.append((ts, sid, AGENT_ID, proj, cur_model))
                    if tid not in tools:
                        if tname == "exec":
                            raw_in = p.get("arguments") or p.get("input") or ""
                            cat = categorize_codex_exec(raw_in if isinstance(raw_in, str) else json.dumps(raw_in))
                        else:
                            cat = categorize_tool(tname)
                        tools[tid] = (
                            ts,
                            sid,
                            AGENT_ID,
                            cur_model,
                            tname,
                            cat,
                            is_subagent_tool(tname),
                        )

            elif typ == "token_usage_record":
                raw_m = p.get("model") or cur_raw_model
                m = normalize_model(raw_m) or cur_model
                if m:
                    cur_model = m
                    cur_raw_model = raw_m
                u = p.get("usage")
                if isinstance(u, dict) and m:
                    rid = p.get("response_id") or f"{sid}:{p.get('turn_id')}:{idx}"
                    tin_total = number(u.get("input_tokens") or 0)
                    tcr = number(u.get("cached_input_tokens") or 0)
                    tcw = number(u.get("cache_write_input_tokens") or 0)
                    tin = max(0, tin_total - tcr)
                    tout = number(u.get("output_tokens") or 0)
                    cost = estimate_cost_usd(raw_m, tin, tout, tcw, tcr)
                    turns[rid] = (ts, sid, AGENT_ID, proj, m, raw_m, tin, tout, tcw, tcr, cost)
                    events.append((ts, sid, AGENT_ID, proj, m))

            elif typ == "event_msg" and p.get("type") == "token_count":
                info = p.get("info")
                if isinstance(info, dict):
                    lu = info.get("last_token_usage")
                    if isinstance(lu, dict) and cur_model:
                        key = f"{sid}:{ts}:{lu.get('total_tokens')}"
                        tin_total = number(lu.get("input_tokens") or 0)
                        tcr = number(lu.get("cached_input_tokens") or 0)
                        tin = max(0, tin_total - tcr)
                        tout = number(lu.get("output_tokens") or 0)
                        cost = estimate_cost_usd(cur_raw_model, tin, tout, 0, tcr)
                        fallback_turns[key] = (ts, sid, AGENT_ID, proj, cur_model, cur_raw_model, tin, tout, 0, tcr, cost)

    final_turns = list(turns.values()) if turns else list(fallback_turns.values())
    # Backfill model onto prompts that happened before first turn_context
    if cur_model:
        prompts = [
            (p[0], p[1], p[2], p[3], p[4], p[5], p[6] or cur_model)
            for p in prompts
        ]
    return sid_raw, events, prompts, final_turns, list(tools.values())


def scan_codex(year_start, year_end, root=None):
    home = os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")
    roots = [os.path.expanduser(root)] if root else [
        os.path.join(home, "sessions"), os.path.join(home, "archived_sessions"),
    ]
    files = []
    for r in roots:
        if os.path.isdir(r):
            files.extend(glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True))
    if not files:
        return [], [], [], []

    seen_sids = set()
    all_events, all_prompts, all_turns, all_tools = [], [], [], []
    tasks = [(f, year_start, year_end) for f in files]
    workers = min(8, os.cpu_count() or 4)
    if len(tasks) > 20:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_scan_file, tasks, chunksize=16))
    else:
        results = [_scan_file(t) for t in tasks]

    for sid_raw, ev, pr, tr, tl in results:
        if not sid_raw or sid_raw in seen_sids:
            continue
        seen_sids.add(sid_raw)
        all_events.extend(ev)
        all_prompts.extend(pr)
        all_turns.extend(tr)
        all_tools.extend(tl)

    return all_events, all_prompts, all_turns, all_tools
