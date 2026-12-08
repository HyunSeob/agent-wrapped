"""Antigravity local log adapter (T3 provider & standalone ~/.gemini/antigravity)."""
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor

from .storage import number, objects
from .common import (
    categorize_tool,
    clean_prompt_text,
    estimate_cost_usd,
    extract_workspace_hint,
    is_subagent_tool,
    normalize_model,
    parse_ts,
    project_name,
)

AGENT_ID = "antigravity"


_PATH_IN_CMD_RE = re.compile(r'(/(?:Users|home)/[^\s"\'`<>|;()]+)')


def _strip_json_str(v):
    if not isinstance(v, str):
        return ""
    s = v.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].strip()
    return s


def _infer_proj_from_tool_args(args):
    if not isinstance(args, dict):
        return None
    for key in ("Path", "path", "AbsolutePath", "SearchPath", "DirectoryPath", "TargetFile", "Cwd", "cwd"):
        v = _strip_json_str(args.get(key))
        if v.startswith("/"):
            p = project_name(v)
            if p and p not in ("Scratch", "~"):
                return p
    cmd = _strip_json_str(args.get("CommandLine") or args.get("command") or "")
    if "/Users/" in cmd or "/home/" in cmd:
        for m in _PATH_IN_CMD_RE.finditer(cmd):
            p = project_name(m.group(1))
            if p and p not in ("Scratch", "~"):
                return p
    return None


def _scan_file(args):
    path, y0, y1 = args
    events = []
    prompts = []
    turns = []
    tools = []

    # Conversation ID is the folder under brain/<conv-id>/.system_generated/logs/transcript.jsonl
    parts = path.split(os.sep)
    conv_id = None
    if "brain" in parts:
        bi = parts.index("brain")
        if bi + 1 < len(parts):
            conv_id = parts[bi + 1]
    if not conv_id:
        conv_id = os.path.basename(os.path.dirname(path))
    sid = f"{AGENT_ID}:{conv_id}"

    proj = None
    last_model = None
    raw_records = []

    try:
        fh = open(path, "r", errors="ignore")
    except OSError:
        return conv_id, events, prompts, turns, tools

    with fh:
        for line in fh:
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
            except Exception:
                continue
            ts = parse_ts(obj.get("created_at"))
            if ts is None or ts < y0 or ts >= y1:
                continue
            typ = obj.get("type")
            if typ == "USER_INPUT":
                content = obj.get("content") or ""
                if isinstance(content, str) and not proj:
                    ws = extract_workspace_hint(content)
                    if ws:
                        proj = project_name(ws)
            elif typ == "PLANNER_RESPONSE" and not proj:
                for tc in objects(obj.get("tool_calls")):
                    if isinstance(tc, dict):
                        p = _infer_proj_from_tool_args(tc.get("args") or tc.get("arguments"))
                        if p:
                            proj = p
                            break
            raw_records.append((ts, typ, obj))

    for idx, (ts, typ, obj) in enumerate(raw_records):
        if typ == "USER_INPUT":
            src = str(obj.get("source") or "").lower()
            content = obj.get("content") or ""
            text = clean_prompt_text(content) if isinstance(content, str) else None
            events.append((ts, sid, AGENT_ID, proj, last_model))
            # Only human-initiated prompts count toward sitting prompts
            if text and "subagent" not in src and "system" not in src:
                prompts.append((ts, text, len(text), proj, sid, AGENT_ID, last_model))

        elif typ == "PLANNER_RESPONSE":
            raw_m = obj.get("model")
            m = normalize_model(raw_m) or last_model
            if m:
                last_model = m
            events.append((ts, sid, AGENT_ID, proj, m))

            tin_raw = number(obj.get("input_tokens") or 0)
            tcr = number(obj.get("cache_read_tokens") or 0)
            tout = number(obj.get("output_tokens") or 0)
            # In Antigravity logs input_tokens often includes cached tokens; subtract safely
            tin = max(0, tin_raw - tcr) if tin_raw >= tcr else tin_raw
            if m and (tin + tout + tcr) > 0:
                cost = estimate_cost_usd(raw_m, tin, tout, 0, tcr)
                turns.append((ts, sid, AGENT_ID, proj, m, raw_m, tin, tout, 0, tcr, cost))

            for tc in objects(obj.get("tool_calls")):
                if not isinstance(tc, dict):
                    continue
                tname = tc.get("name") or tc.get("tool") or ""
                if isinstance(tname, str) and tname:
                    tools.append((
                        ts,
                        sid,
                        AGENT_ID,
                        m,
                        tname,
                        categorize_tool(tname),
                        is_subagent_tool(tname),
                    ))

    if last_model:
        prompts = [
            (p[0], p[1], p[2], p[3], p[4], p[5], p[6] or last_model)
            for p in prompts
        ]
    return conv_id, events, prompts, turns, tools


def scan_antigravity(year_start, year_end, root=None):
    roots = [os.path.expanduser(root)] if root else [
        os.path.expanduser("~/.t3/userdata/providers/antigravity"),
        os.path.expanduser("~/.gemini/antigravity"),
    ]
    files = []
    for r in roots:
        if not os.path.isdir(r):
            continue
        for dp, _, fns in os.walk(r):
            if "transcript.jsonl" in fns:
                files.append(os.path.join(dp, "transcript.jsonl"))
    if not files:
        return [], [], [], []

    seen = set()
    all_events, all_prompts, all_turns, all_tools = [], [], [], []
    tasks = [(f, year_start, year_end) for f in files]
    workers = min(8, os.cpu_count() or 4)
    if len(tasks) > 20:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_scan_file, tasks, chunksize=12))
    else:
        results = [_scan_file(t) for t in tasks]

    for cid, ev, pr, tr, tl in results:
        if not cid or cid in seen:
            continue
        seen.add(cid)
        all_events.extend(ev)
        all_prompts.extend(pr)
        all_turns.extend(tr)
        all_tools.extend(tl)

    return all_events, all_prompts, all_turns, all_tools
