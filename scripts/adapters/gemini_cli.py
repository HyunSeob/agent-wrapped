"""Gemini chatRecordingService snapshots and append-only message revisions."""

from pathlib import Path

from .common import project_name
from .storage import Records, blocks_text, ident, lines, number, obj, objects, read_json


def scan_gemini_cli(year_start, year_end, root=None):
    base = Path(root or "~/.gemini/tmp").expanduser()
    rec = Records("gemini-cli", year_start, year_end)
    seen = set()
    for path in sorted(base.glob("**/chats/*.json*"), key=lambda p: p.suffix != ".jsonl"):
        if path.suffix == ".jsonl":
            stream = lines(path)
            header = next(stream, {})
        elif path.suffix == ".json":
            header = obj(read_json(path))
            stream = objects(header.get("messages"))
        else:
            continue
        sid = ident(header.get("sessionId")) or path.stem
        folder = None
        try:
            folder = project_name((path.parent.parent / ".project_root").read_text().strip())
        except (OSError, UnicodeError):
            pass
        latest = {}
        if header.get("type") in ("user", "gemini", "assistant", "model"):
            latest[ident(header.get("id")) or 0] = header
        for i, msg in enumerate(stream, 1):
            if msg.get("type") in ("user", "gemini", "assistant", "model"):
                latest[ident(msg.get("id")) or i] = msg
        model = None
        for mid, msg in latest.items():
            if (sid, mid) in seen:
                continue
            seen.add((sid, mid))
            model = msg.get("model") or model
            tok = obj(msg.get("tokens") or msg.get("usage"))
            usage = None
            if tok:
                inp = number(tok.get("input", tok.get("input_tokens")))
                cached = number(tok.get("cached", tok.get("cache_read_tokens")))
                out = number(tok.get("output", tok.get("output_tokens"))) + number(tok.get("thoughts"))
                tool = number(tok.get("tool"))
                # Older recordings store net prompt tokens; the total disambiguates them.
                if cached <= inp and number(tok.get("total")) == inp + out + tool:
                    inp -= cached
                usage = (inp + tool, out, 0, cached)
            rec.add(
                msg.get("timestamp"),
                sid,
                folder,
                model,
                prompt=blocks_text(msg.get("content"))
                if msg.get("type") == "user" and header.get("kind") != "subagent"
                else None,
                usage=usage,
                calls=[c.get("name") for c in objects(msg.get("toolCalls") or msg.get("tool_calls"))],
            )
    return rec.streams
