"""Read-only local transcript I/O and the extractor's four tuple streams."""

import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import unquote, urlparse

from .common import (
    categorize_tool,
    clean_prompt_text,
    estimate_cost_usd,
    is_subagent_tool,
    normalize_model,
    parse_ts,
    project_name,
)


def obj(value):
    return value if isinstance(value, dict) else {}


def objects(values):
    if isinstance(values, list):
        yield from (item for item in values if isinstance(item, dict))


def ident(value):
    return str(value) if isinstance(value, (str, int)) else ""


def decode(value):
    try:
        return json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return None


def read_json(path):
    try:
        return decode(path.read_bytes())
    except OSError:
        return None


def lines(path):
    try:
        with path.open("rb") as stream:
            for line in stream:
                value = decode(line)
                if isinstance(value, dict):
                    yield value
    except OSError:
        return


def number(value):
    try:
        count = int(value)
        return count if 0 <= count <= 2**63 - 1 else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def blocks_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        value = [value]
    return "\n".join(
        b["text"]
        for b in objects(value)
        if isinstance(b.get("text"), str) and b.get("type", "text") == "text"
    )


def named_calls(content, *types):
    return [b.get("name") for b in objects(content) if b.get("type") in types]


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser()


def editor_dirs(names):
    config = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser()
    for base in (Path.home() / "Library/Application Support", config):
        for name in names:
            yield base / name / "User"


def uri_project(uri):
    if not isinstance(uri, str):
        return None
    try:
        parts = urlparse(uri)
    except ValueError:
        return None
    if parts.scheme == "file":
        return project_name(unquote(parts.path))
    return project_name(uri)


@contextmanager
def database(path):
    """Hold one read transaction. For a locked DB, retry on a private stable copy."""

    def connect(file):
        db = sqlite3.connect(file.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.15)
        stack.callback(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return db

    def fingerprint():
        result = {}
        for file in (path, Path(str(path) + "-wal"), Path(str(path) + "-journal")):
            try:
                stat = file.stat()
                result[file] = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            except FileNotFoundError:
                pass
        return result

    with ExitStack() as stack:
        conn = None
        try:
            conn = connect(path)
        except sqlite3.OperationalError as exc:
            if any(k in str(exc).lower() for k in ("locked", "busy", "readonly")):
                try:
                    tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                    before = fingerprint()
                    for file in before:
                        shutil.copyfile(file, tmp / file.name)
                    if fingerprint() == before:
                        conn = connect(tmp / path.name)
                except (OSError, sqlite3.Error):
                    pass
        except (sqlite3.Error, OSError, ValueError):
            pass

        def select(query, params=()):
            if conn is not None:
                try:
                    yield from conn.execute(query, params)
                except sqlite3.Error:
                    pass  # Missing tables/columns in other schema versions.

        yield select


def rows(path, query, params=()):
    with database(path) as select:
        return list(select(query, params))


class Records:
    """Only dated observations enter the report. Units are disjoint token buckets."""

    def __init__(self, agent, start, end):
        self.agent = agent
        self.start = start
        self.end = end
        self.streams = ([], [], [], [])

    def add(
        self,
        when,
        session,
        project=None,
        model=None,
        prompt=None,
        usage=None,
        cost=None,
        calls=(),
        turn=False,
    ):
        ts = parse_ts(when)
        if ts is None or not self.start <= ts < self.end or not ident(session):
            return
        sid = self.agent + ":" + str(session)
        raw = model if isinstance(model, str) else None
        display = normalize_model(raw)
        events, prompts, turns, tools = self.streams
        events.append((ts, sid, self.agent, project, display))
        text = clean_prompt_text(prompt)
        if text:
            prompts.append((ts, text, len(text), project, sid, self.agent, display))
        if usage is not None or turn:
            counts = tuple(number(n) for n in (usage or (0, 0, 0, 0)))
            if not isinstance(cost, (float, int)) or not 0 <= cost <= 1e200:
                cost = estimate_cost_usd(raw, *counts)
            turns.append((ts, sid, self.agent, project, display, raw, *counts, cost))
        for name in calls:
            if isinstance(name, str) and name:
                tools.append(
                    (ts, sid, self.agent, display, name, categorize_tool(name), is_subagent_tool(name))
                )
