"""VS Code objectMutationLog.ts snapshots and Copilot CLI event journals."""

import os
from pathlib import Path

from .common import parse_ts, project_name
from .storage import Records, editor_dirs, ident, lines, number, obj, objects, read_json, uri_project


def _snapshot(path):
    if path.suffix == ".json":
        return obj(read_json(path))
    doc = {}
    for patch in lines(path):
        kind, keys, value = patch.get("kind"), patch.get("k"), patch.get("v")
        if kind == 0:
            doc = obj(value)
            continue
        if not isinstance(keys, list) or not keys:
            continue
        dst = doc
        try:
            for key in keys[:-1]:
                dst = dst[key]
            key = keys[-1]
            if kind == 1:
                dst[key] = value
            elif kind == 2 and isinstance(dst[key], list):
                index = patch.get("i", len(dst[key]))
                if isinstance(index, int) and index >= 0:
                    dst[key][index:] = value if isinstance(value, list) else []
            elif kind == 3:
                del dst[key]
        except (IndexError, TypeError, KeyError):
            continue
    return doc


def _vscode(rec, bases):
    seen = set()
    for base in bases:
        paths = sorted(
            base.glob("workspaceStorage/*/chatSessions/*.json*"), key=lambda p: p.suffix != ".jsonl"
        )
        for path in paths:
            if path.suffix not in (".json", ".jsonl"):
                continue
            doc = _snapshot(path)
            sid = ident(doc.get("sessionId")) or path.stem
            folder = obj(read_json(path.parent.parent / "workspace.json")).get("folder")
            proj = uri_project(doc.get("workingDirectory")) or uri_project(folder)
            for i, req in enumerate(objects(doc.get("requests"))):
                meta = obj(obj(req.get("result")).get("metadata"))
                agent = obj(req.get("agent"))
                extension = obj(agent.get("extensionId")).get("value") or agent.get("id")
                model = meta.get("resolvedModel") or req.get("modelId")
                if extension and "copilot" not in str(extension).lower():
                    continue
                if not extension and not (
                    "copilot" in str(doc.get("responderUsername", "")).lower()
                    or "copilot" in str(model).lower()
                    or "resolvedModel" in meta
                ):
                    continue
                key = sid, ident(req.get("requestId")) or i
                if key in seen:
                    continue
                seen.add(key)
                ts = req.get("timestamp")
                rec.add(ts, sid, proj, model, prompt=obj(req.get("message")).get("text"))
                tin = req.get("promptTokens", meta.get("promptTokens"))
                tout = req.get("completionTokens", meta.get("outputTokens"))
                calls = [
                    b.get("toolId")
                    for b in objects(req.get("response"))
                    if b.get("kind") in ("toolInvocation", "toolInvocationSerialized")
                ]
                if req.get("response") or tin is not None or tout is not None:
                    rec.add(
                        req.get("responseTimestamp") or ts,
                        sid,
                        proj,
                        model,
                        turn=True,
                        usage=(tin, tout, 0, 0),
                        calls=calls,
                    )


def _usage(u):
    cr, cw = number(u.get("cacheReadTokens")), number(u.get("cacheWriteTokens"))
    return (
        max(0, number(u.get("inputTokens")) - cr - cw),
        number(u.get("outputTokens")) + number(u.get("reasoningTokens")),
        cw,
        cr,
    )


def _cli(rec, base):
    for path in base.glob("*/events.jsonl"):
        sid, proj, model = path.parent.name, None, None
        seen, tool_ids = set(), set()
        shutdowns, assistants = {}, []
        started = None
        has_request_usage = False
        for row in lines(path):
            eid = ident(row.get("id"))
            if eid and eid in seen:
                continue
            seen.add(eid)
            typ, d, ts = row.get("type"), obj(row.get("data")), row.get("timestamp")
            if typ == "session.start":
                started = parse_ts(ts)
                proj = project_name(
                    obj(d.get("context")).get("cwd") or obj(d.get("context")).get("gitRoot")
                )
                sid = ident(d.get("sessionId")) or sid
                model = d.get("selectedModel") or model
            elif typ == "session.model_change":
                model = d.get("newModel")
            elif typ == "user.message":
                human = (
                    not row.get("agentId")
                    and not d.get("isAutopilotContinuation")
                    and d.get("source") in (None, "user")
                )
                rec.add(ts, sid, proj, model, prompt=d.get("content") if human else None)
            elif typ in ("assistant.message", "tool.execution_start"):
                calls = []
                for call in [d] if typ == "tool.execution_start" else objects(d.get("toolRequests")):
                    tid = ident(call.get("toolCallId"))
                    if not tid or tid not in tool_ids:
                        calls.append(call.get("name") or call.get("toolName"))
                    tool_ids.add(tid)
                raw = ident(d.get("model") or model)
                if typ == "assistant.message":
                    assistants.append((ts, raw))
                rec.add(ts, sid, proj, raw, calls=calls)
            elif typ == "session.usage_record":
                u = obj(d.get("usage"))
                if u:
                    # cost in Copilot events can denote premium-request units, not USD.
                    has_request_usage = True
                    rec.add(ts, sid, proj, u.get("model") or model, usage=_usage(u))
            elif typ == "session.shutdown" and started is not None:
                # This is cumulative, not a per-call log. Only attribute a snapshot if
                # its entire accounting period lies inside the requested year.
                ended = parse_ts(ts)
                if ended is not None and rec.start <= started <= ended < rec.end:
                    for key, metrics in obj(d.get("modelMetrics")).items():
                        u = obj(obj(metrics).get("usage"))
                        if u:
                            shutdowns[key] = (ts, _usage(u))
        if not has_request_usage:
            # Keep observed response counts. Put each lifetime total on its last
            # known response of that model, or on the shutdown if no response survives.
            last = {raw: i for i, (_, raw) in enumerate(assistants)}
            fallback = Records("copilot", rec.start, rec.end)
            for i, (ts, raw) in enumerate(assistants):
                summary = shutdowns.pop(raw, None) if last[raw] == i else None
                fallback.add(ts, sid, proj, raw, usage=summary[1] if summary else None, turn=True)
            rec.streams[2].extend(fallback.streams[2])
            for raw, (ts, counts) in shutdowns.items():
                rec.add(ts, sid, proj, raw, usage=counts)


def scan_copilot(start, end, root=None):
    rec = Records("copilot", start, end)
    _vscode(rec, [Path(root)] if root else editor_dirs(["Code", "Code - Insiders"]))
    home = Path(os.getenv("COPILOT_HOME") or "~/.copilot").expanduser()
    _cli(rec, Path(root) if root else home / "session-state")
    return rec.streams
