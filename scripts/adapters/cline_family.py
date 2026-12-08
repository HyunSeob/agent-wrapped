"""Cline/Roo/Kilo UI task journals and Cline SDK manifests (tokscale sessions/roocode.rs, cline.rs)."""

import os
import re
from pathlib import Path

from .common import parse_ts, project_name
from .opencode import scan_store
from .storage import (
    Records,
    blocks_text,
    data_home,
    decode,
    editor_dirs,
    ident,
    named_calls,
    number,
    obj,
    objects,
    read_json,
)

EXTENSIONS = {
    "cline": "saoudrizwan.claude-dev",
    "roo-code": "rooveterinaryinc.roo-cline",
    "kilo-code": "kilocode.kilo-code",
}


def _tasks(rec, base):
    history = read_json(base.parent / "state/taskHistory.json")
    index = obj(read_json(base / "_index.json")).get("entries")
    projects = {
        ident(r.get("id")): project_name(r.get("workspace") or r.get("cwdOnTaskInitialization"))
        for listing in (history, index)
        for r in objects(listing)
    }
    for path in base.glob("*/ui_messages.json"):
        sid = path.parent.name
        fallback_model = None
        entries = list(objects(read_json(path)))
        if any(
            e.get("say") == "api_req_started" and not obj(e.get("modelInfo")).get("modelId")
            for e in entries
        ):
            models = set()
            for msg in objects(read_json(path.parent / "api_conversation_history.json")):
                if msg.get("role") == "user":
                    for env in re.findall(
                        r"<environment_details>(.*?)</environment_details>",
                        blocks_text(msg.get("content")),
                        re.S,
                    ):
                        models.update(re.findall(r"<model>([^<>]+)</model>", env))
            if len(models) == 1:
                fallback_model = models.pop().strip()
        for msg in entries:
            what = msg.get("say") if msg.get("type") == "say" else msg.get("ask")
            text = msg.get("text")
            model = obj(msg.get("modelInfo")).get("modelId") or fallback_model
            data = obj(decode(text)) if what in ("api_req_started", "tool", "use_mcp_server") else {}
            counts = None
            calls = []
            if what == "api_req_started" and any(k in data for k in ("tokensIn", "tokensOut", "cost")):
                inp, cr, cw = (number(data.get(k)) for k in ("tokensIn", "cacheReads", "cacheWrites"))
                if rec.agent != "cline" and (parse_ts(msg.get("ts")) or 0) >= 1761868800:
                    inp = max(0, inp - cr - cw)
                counts = (inp, data.get("tokensOut"), cw, cr)
            elif what == "tool":
                calls = [data.get("tool")]
            elif what in ("command", "browser_action", "use_mcp_server"):
                calls = [data.get("toolName") or what]
            if msg.get("type") in ("ask", "say"):
                rec.add(
                    msg.get("ts"),
                    sid,
                    projects.get(sid),
                    model,
                    prompt=text if what in ("task", "user_feedback") else None,
                    usage=counts,
                    cost=data.get("cost"),
                    calls=calls,
                )


def _cli(rec, base):
    for path in base.glob("*/*.messages.json"):
        doc = obj(read_json(path))
        sid = ident(doc.get("sessionId")) or path.parent.name
        manifest = obj(read_json(path.with_name(path.name.replace(".messages.json", ".json"))))
        proj = project_name(manifest.get("cwd") or manifest.get("workspace_root"))
        for msg in objects(doc.get("messages")):
            role = msg.get("role")
            if role not in ("user", "assistant"):
                continue
            content = msg.get("content")
            metrics = obj(msg.get("metrics"))
            usage = (
                tuple(
                    metrics.get(k)
                    for k in ("inputTokens", "outputTokens", "cacheWriteTokens", "cacheReadTokens")
                )
                if metrics
                else None
            )
            rec.add(
                msg.get("ts"),
                sid,
                proj,
                obj(msg.get("modelInfo")).get("id") or manifest.get("model"),
                prompt=blocks_text(content) if role == "user" else None,
                usage=usage,
                cost=metrics.get("cost"),
                turn=role == "assistant",
                calls=named_calls(content, "tool_use"),
            )


def _scan(agent, start, end, root):
    rec = Records(agent, start, end)
    bases = (
        [Path(root)]
        if root
        else [
            p / "globalStorage" / EXTENSIONS[agent] / "tasks"
            for p in [
                *editor_dirs(["Code", "Code - Insiders", "Cursor", "Windsurf"]),
                Path.home() / ".vscode-server/data/User",
            ]
        ]
    )
    for base in bases:
        _tasks(rec, base)
    if agent == "cline":
        data = os.getenv("CLINE_DATA_DIR") or str(Path(os.getenv("CLINE_DIR") or "~/.cline") / "data")
        _cli(
            rec,
            Path(root or os.getenv("CLINE_SESSION_DATA_DIR") or Path(data) / "sessions").expanduser(),
        )
    if agent == "kilo-code":
        scan_store(rec, Path(root) if root else data_home() / "kilo", "kilo")
    return rec.streams


def scan_cline(start, end, root=None):
    return _scan("cline", start, end, root)


def scan_roo(start, end, root=None):
    return _scan("roo-code", start, end, root)


def scan_kilo(start, end, root=None):
    return _scan("kilo-code", start, end, root)
