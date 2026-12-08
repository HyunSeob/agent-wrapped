"""Dated local transcript formats. Field references: tokscale-core/src/sessions/{amp,droid,pi,qwen,kimi}.rs."""

import os
from pathlib import Path

from .common import estimate_cost_usd, parse_ts, project_name
from .storage import (
    Records,
    blocks_text,
    data_home,
    ident,
    lines,
    named_calls,
    number,
    obj,
    objects,
    read_json,
    uri_project,
)


def scan_pi(start, end, root=None):
    rec = Records("pi", start, end)
    base = Path(
        root or Path(os.getenv("PI_CODING_AGENT_DIR") or "~/.pi/agent") / "sessions"
    ).expanduser()
    seen = set()
    for path in base.glob("**/*.jsonl"):
        sid, proj = path.stem, None
        for row in lines(path):
            if row.get("type") == "session":
                sid = ident(row.get("id")) or sid
                proj = project_name(row.get("cwd"))
            if row.get("type") != "message":
                continue
            mid = ident(row.get("id"))
            if mid and (sid, mid) in seen:
                continue
            seen.add((sid, mid))
            msg = obj(row.get("message"))
            role = msg.get("role")
            if role not in ("assistant", "user"):
                continue
            u = obj(msg.get("usage"))
            counts = (
                tuple(u.get(k) for k in ("input", "output", "cacheWrite", "cacheRead")) if u else None
            )
            content = msg.get("content")
            rec.add(
                msg.get("timestamp") or row.get("timestamp"),
                sid,
                proj,
                msg.get("model"),
                blocks_text(content) if role == "user" else None,
                counts,
                obj(u.get("cost")).get("total"),
                named_calls(content, "toolCall"),
                turn=role == "assistant",
            )
    return rec.streams


def scan_amp(start, end, root=None):
    rec = Records("amp", start, end)
    base = Path(root) if root else data_home() / "amp/threads"
    for path in base.glob("*.json"):
        thread = obj(read_json(path))
        sid = ident(thread.get("id")) or path.stem
        trees = obj(obj(thread.get("env")).get("initial")).get("trees")
        proj = uri_project(next((t.get("uri") for t in objects(trees)), None))
        ledger = list(objects(obj(thread.get("usageLedger")).get("events")))
        linked = set()
        for msg in objects(thread.get("messages")):
            role = msg.get("role")
            if role not in ("assistant", "user"):
                continue
            u = obj(msg.get("usage"))
            mid = msg.get("messageId")
            event = next(
                (
                    e
                    for e in ledger
                    if id(e) not in linked and mid is not None and e.get("toMessageId") == mid
                ),
                {},
            )
            if not event and u:
                # Older ledgers omit toMessageId. Consume at most one matching record.
                signature = [
                    number(u.get(k))
                    for k in (
                        "inputTokens",
                        "outputTokens",
                        "cacheReadInputTokens",
                        "cacheCreationInputTokens",
                    )
                ]
                for candidate in ledger:
                    t = obj(candidate.get("tokens"))
                    if (
                        id(candidate) not in linked
                        and candidate.get("model") == u.get("model")
                        and t
                        and [
                            number(t.get(k))
                            for k in (
                                "input",
                                "output",
                                "cacheReadInputTokens",
                                "cacheCreationInputTokens",
                            )
                        ]
                        == signature
                    ):
                        event = candidate
                        break
            when = (
                u.get("timestamp")
                or event.get("timestamp")
                or obj(msg.get("meta")).get("sentAt")
                or thread.get("created")
            )
            usage = None
            if u and any(k in u for k in ("inputTokens", "outputTokens")):
                usage = tuple(
                    u.get(k)
                    for k in (
                        "inputTokens",
                        "outputTokens",
                        "cacheCreationInputTokens",
                        "cacheReadInputTokens",
                    )
                )
                if event:
                    linked.add(id(event))
            content = msg.get("content")
            rec.add(
                when,
                sid,
                proj,
                u.get("model"),
                blocks_text(content) if role == "user" else None,
                usage,
                calls=named_calls(content, "tool_use"),
            )
        for e in ledger:
            t = obj(e.get("tokens"))
            if t and id(e) not in linked:
                rec.add(
                    e.get("timestamp"),
                    sid,
                    proj,
                    e.get("model"),
                    usage=tuple(
                        t.get(k)
                        for k in ("input", "output", "cacheCreationInputTokens", "cacheReadInputTokens")
                    ),
                )
    return rec.streams


def scan_droid(start, end, root=None):
    rec = Records("droid", start, end)
    for path in (
        Path(root or Path(os.getenv("FACTORY_HOME_OVERRIDE") or "~/.factory") / "sessions")
        .expanduser()
        .glob("**/*.jsonl")
    ):
        settings = obj(read_json(path.with_suffix(".settings.json")))
        model = obj(settings.get("effectiveFactoryRouterModel")).get("modelId") or settings.get("model")
        sid, proj = path.stem, None
        times, assistant_turns = [], []
        for row in lines(path):
            ts = parse_ts(row.get("timestamp"))
            if ts is not None:
                times.append(ts)
            if row.get("type") == "session_start":
                sid = ident(row.get("id")) or sid
                proj = project_name(row.get("cwd"))
            if row.get("type") != "message":
                continue
            msg = obj(row.get("message"))
            role = msg.get("role")
            if role not in ("assistant", "user"):
                continue
            if role == "assistant" and ts is not None:
                assistant_turns.append(ts)
            rec.add(
                ts,
                sid,
                proj,
                msg.get("modelId") or model,
                blocks_text(msg.get("content")) if role == "user" else None,
                turn=role == "assistant",
                calls=named_calls(msg.get("content"), "tool_use"),
            )
        # settings.tokenUsage is cumulative. Attach it once to the last assistant
        # response only if the observed session fits wholly inside this report year.
        u = obj(settings.get("tokenUsage"))
        if u and assistant_turns and times and start <= min(times) <= max(times) < end:
            turns = rec.streams[2]
            if turns:
                turn = turns[-1]
                counts = (
                    number(u.get("inputTokens")),
                    number(u.get("outputTokens")) + number(u.get("thinkingTokens")),
                    number(u.get("cacheCreationTokens")),
                    number(u.get("cacheReadTokens")),
                )
                turns[-1] = (*turn[:6], *counts, estimate_cost_usd(model, *counts))
    return rec.streams


def scan_qwen(start, end, root=None):
    rec = Records("qwen-code", start, end)
    for path in Path(root or "~/.qwen/projects").expanduser().glob("*/chats/*.jsonl"):
        for row in lines(path):
            role = row.get("type")
            if role not in ("assistant", "user") or row.get("forkedFrom"):
                continue
            parts = obj(row.get("message")).get("parts")
            t = obj(row.get("usageMetadata"))
            inp, out, cr = (
                number(t.get(k))
                for k in ("promptTokenCount", "candidatesTokenCount", "cachedContentTokenCount")
            )
            if number(t.get("totalTokenCount")) not in (0, inp + out):
                out += number(t.get("thoughtsTokenCount"))
            rec.add(
                row.get("timestamp"),
                ident(row.get("sessionId")) or path.stem,
                project_name(row.get("cwd")),
                row.get("model"),
                blocks_text(parts)
                if role == "user"
                and not row.get("isSidechain")
                and row.get("provenance", "real_user") == "real_user"
                else None,
                (max(0, inp - cr), out, 0, cr) if t else None,
                turn=role == "assistant",
                calls=[obj(p.get("functionCall")).get("name") for p in objects(parts)],
            )
    return rec.streams


def scan_kimi(start, end, root=None):
    rec = Records("kimi-cli", start, end)
    for path in Path(root or "~/.kimi/sessions").expanduser().glob("*/*/wire.jsonl"):
        seen = set()
        for row in lines(path):
            msg = obj(row.get("message"))
            typ, data = msg.get("type"), obj(msg.get("payload"))
            if typ not in ("TurnBegin", "ToolCall", "StatusUpdate"):
                continue
            u = obj(data.get("token_usage"))
            if typ == "StatusUpdate":
                mid = ident(data.get("message_id"))
                if not u or (mid and mid in seen):
                    continue
                seen.add(mid)
            rec.add(
                row.get("timestamp"),
                path.parent.name,
                prompt=blocks_text(data.get("user_input")) if typ == "TurnBegin" else None,
                usage=tuple(
                    u.get(k)
                    for k in ("input_other", "output", "input_cache_creation", "input_cache_read")
                )
                if u
                else None,
                calls=[obj(data.get("function")).get("name")] if typ == "ToolCall" else [],
            )
    modern = (
        Path(root)
        if root
        else Path(os.getenv("KIMI_CODE_HOME") or "~/.kimi-code").expanduser() / "sessions"
    )
    for path in modern.glob("*/*/agents/*/wire.jsonl"):
        for row in lines(path):
            u = obj(row.get("usage"))
            if row.get("type") == "usage.record" and row.get("usageScope") == "turn" and u:
                rec.add(
                    row.get("time"),
                    path.parents[2].name,
                    model=row.get("model"),
                    usage=tuple(
                        u.get(k)
                        for k in ("inputOther", "output", "inputCacheCreation", "inputCacheRead")
                    ),
                )
    return rec.streams
