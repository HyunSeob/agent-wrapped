"""Synthetic upstream-shaped fixtures. No tests depend on a real user's logs."""

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import extract
from adapters import ADAPTERS
from adapters.common import (
    AGENT_META,
    categorize_tool,
    estimate_cost_usd,
    model_family,
    normalize_model,
    year_bounds,
)
from adapters.storage import rows

SCAN = {aid: fn for aid, _, fn in ADAPTERS}
START, END = year_bounds(2026)
PROJECT = "/srv/atlas"
ASK = "Check the import path"
MODEL = "claude-sonnet-4-5"
YEARS = (2025, 2026, 2027)


def stamp(year):
    return f"{year}-06-03T09:00:00Z"


def epoch(year):
    return int(dt.datetime(year, 6, 3, 9, tzinfo=dt.timezone.utc).timestamp())


class AdapterFixtures(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data))
        return p

    def jsonl(self, name, data):
        return self.write(name, "broken{\nnull\n[]\n" + "\n".join(json.dumps(x) for x in data))

    def database(self, name, schema):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.executescript(schema)
        self.addCleanup(conn.close)
        return conn

    def check(
        self, aid, counts=None, prompts=1, calls=1, turns=1, project="atlas", cost=None, root=None
    ):
        ev, pr, tr, tl = SCAN[aid](START, END, root or self.root)
        self.assertTrue(ev)
        for stream, width, agent_index, session_index in (
            (ev, 5, 2, 1),
            (pr, 7, 5, 4),
            (tr, 11, 2, 1),
            (tl, 7, 2, 1),
        ):
            for item in stream:
                self.assertIsInstance(item, tuple)
                self.assertEqual(len(item), width)
                self.assertLessEqual(START, item[0])
                self.assertLess(item[0], END)
                self.assertEqual(item[agent_index], aid)
                self.assertTrue(item[session_index].startswith(aid + ":"))
        self.assertEqual([p[1] for p in pr], [ASK] * prompts)
        self.assertTrue(all(p[2] == len(ASK) and p[3] == project for p in pr))
        self.assertEqual((len(tr), len(tl)), (turns, calls))
        self.assertTrue(all(t[5] in ("read", "shell", "edit") and not t[6] for t in tl))
        for t in tr:
            self.assertTrue(all(isinstance(n, int) and n >= 0 for n in t[6:10]))
            self.assertGreaterEqual(t[10], 0)
        if counts is not None:
            self.assertEqual(tuple(sum(t[i] for t in tr) for i in range(6, 10)), counts)
        if cost is not None:
            self.assertAlmostEqual(sum(t[10] for t in tr), cost)
        return ev, pr, tr, tl


class AdapterTests(AdapterFixtures):
    def test_registry_missing_empty_and_malformed(self):
        self.assertEqual(set(SCAN), set(AGENT_META))
        self.assertEqual(len({m["color"] for m in AGENT_META.values()}), len(SCAN))
        for p in (
            "bad.jsonl",
            "task/ui_messages.json",
            "a/chats/b.json",
            "bad.json",
            "p/s/wire.jsonl",
            "s/events.jsonl",
            "s/s.messages.json",
            "opencode.db",
            "kilo.db",
            "threads.db",
            "sessions.db",
            "crush.db",
            "globalStorage/state.vscdb",
            "brain/s/.system_generated/logs/transcript.jsonl",
            "p/agent-transcripts/s.jsonl",
            "workspaceStorage/w/chatSessions/s.jsonl",
            ".aider.chat.history.md",
        ):
            self.write(p, 'null\n123\n{"broken":\n')
        for aid, scan in SCAN.items():
            with self.subTest(aid=aid):
                for base in (self.root, self.root / "missing"):
                    self.assertEqual(list(scan(START, END, base)), [[], [], [], []])

    def test_claude_env_and_streamed_usage(self):
        for y in YEARS:

            def row(role, msg):
                return dict(type=role, sessionId=str(y), timestamp=stamp(y), cwd=PROJECT, message=msg)

            msg = dict(
                model=MODEL,
                id="a",
                usage=dict(
                    input_tokens=10,
                    output_tokens=7,
                    cache_creation_input_tokens=2,
                    cache_read_input_tokens=3,
                ),
                content=[dict(type="tool_use", name="Read", id="t")],
            )
            self.jsonl(
                f"projects/project/{y}.jsonl",
                [
                    row("user", {"content": ASK}),
                    row("assistant", msg),
                    row("assistant", {**msg, "usage": {**msg["usage"], "output_tokens": 8}}),
                ],
            )
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root)):
            real = SCAN["claude-code"](START, END)
        self.assertEqual(real, self.check("claude-code", (10, 8, 2, 3), root=self.root / "projects"))

    def test_codex_archives_and_precedence(self):
        for y in YEARS:

            def row(t, p):
                return dict(type=t, timestamp=stamp(y), payload=p)

            seq = [
                row("session_meta", dict(id=str(y), cwd=PROJECT)),
                row("turn_context", dict(model="gpt-5")),
                row(
                    "response_item",
                    dict(type="message", role="user", content=[dict(type="input_text", text=ASK)]),
                ),
                row("response_item", dict(type="function_call", name="exec_command", call_id="t")),
                row(
                    "event_msg",
                    dict(type="token_count", info=dict(last_token_usage=dict(input_tokens=77))),
                ),
                row(
                    "token_usage_record",
                    dict(
                        model="gpt-5",
                        response_id="r",
                        usage=dict(
                            input_tokens=30,
                            output_tokens=8,
                            cached_input_tokens=3,
                            cache_write_input_tokens=2,
                        ),
                    ),
                ),
            ]
            for folder in ("sessions", "archived_sessions"):
                self.jsonl(f"{folder}/{y}.jsonl", seq)
        with patch.dict(os.environ, CODEX_HOME=str(self.root)):
            self.assertEqual(
                SCAN["codex"](START, END),
                self.check("codex", (27, 8, 2, 3), root=self.root / "archived_sessions"),
            )

    def test_antigravity(self):
        for y in YEARS:
            self.jsonl(
                f"brain/{y}/.system_generated/logs/transcript.jsonl",
                [
                    dict(type="USER_INPUT", created_at=stamp(y), content=ASK),
                    dict(
                        type="PLANNER_RESPONSE",
                        created_at=stamp(y),
                        model=MODEL,
                        input_tokens=20,
                        cache_read_tokens=3,
                        output_tokens=2,
                        tool_calls=[dict(name="read_file", args={"Cwd": PROJECT})],
                    ),
                ],
            )
        self.check("antigravity", (17, 2, 0, 3))

    def test_cursor_transcript(self):
        for y in YEARS:
            self.jsonl(
                f"projects/atlas/agent-transcripts/{y}.jsonl",
                [
                    dict(timestamp=stamp(y), role="user", message=dict(content=ASK)),
                    dict(
                        timestamp=stamp(y),
                        role="assistant",
                        message=dict(
                            model=MODEL,
                            usage=dict(input_tokens=10, output_tokens=4),
                            content=[dict(type="tool_use", name="Read")],
                        ),
                    ),
                ],
            )
        self.check("cursor", (10, 4, 0, 0))

    def test_cursor_sqlite_indexes_missing_tables_and_lock(self):
        self.write("workspaceStorage/w/workspace.json", {"folder": "file:///srv/atlas"})
        work = self.database("workspaceStorage/w/state.vscdb", "CREATE TABLE ItemTable(key,value);")
        work.execute(
            "INSERT INTO ItemTable VALUES(?,?)",
            (
                "composer.composerData",
                json.dumps(dict(allComposers=[dict(composerId=str(y)) for y in YEARS])),
            ),
        )
        work.commit()
        db = self.database(
            "globalStorage/state.vscdb", "CREATE TABLE cursorDiskKV(key PRIMARY KEY,value);"
        )
        for y in YEARS:
            for key, record in [
                (
                    f"composerData:{y}",
                    dict(fullConversationHeadersOnly=[dict(bubbleId="a", createdAt=stamp(y))]),
                ),
                (f"bubbleId:{y}:u", dict(type=1, createdAt=stamp(y), text=ASK)),
                (f"bubbleId:{y}:a", dict(type=2, toolFormerData=dict(name="read_file", toolCallId="t"))),
            ]:
                db.execute("INSERT INTO cursorDiskKV VALUES(?,?)", (key, json.dumps(record)))
        db.commit()
        self.check("cursor", turns=0)
        db.execute("BEGIN EXCLUSIVE")
        self.assertEqual(
            rows(self.root / "globalStorage/state.vscdb", "SELECT count(*) FROM cursorDiskKV")[0][0], 9
        )
        db.rollback()

    def test_gemini_json_jsonl_migration_and_edits(self):
        for y in YEARS:
            header = dict(sessionId=str(y), startTime=stamp(y))
            user = dict(type="user", id="u", timestamp=stamp(y), content=[{"text": ASK}])
            msg = dict(
                type="gemini",
                id="a",
                timestamp=stamp(y),
                model="gemini-2.5-pro",
                tokens=dict(input=30, cached=4, thoughts=2, output=6, total=38),
                toolCalls=[{"name": "read_file"}],
            )
            self.write(f"p/chats/{y}.json", {**header, "messages": [user, msg]})
            if y == 2026:
                self.jsonl("p/chats/2026.jsonl", [header, user, {**msg, "tokens": None}, msg])
        self.write("p/.project_root", PROJECT)
        self.check("gemini-cli", (26, 8, 0, 4))
        (self.root / "p/chats/2026.jsonl").unlink()
        self.check("gemini-cli", (26, 8, 0, 4))

    def test_opencode_files_and_two_sqlite_generations(self):
        for y in YEARS:
            sid = str(y)
            for role in ("user", "assistant"):
                mid = role + sid
                msg = dict(
                    id=mid,
                    sessionID=sid,
                    role=role,
                    time=dict(created=epoch(y) * 1000),
                    modelID=MODEL,
                    tokens=dict(input=12, output=4, reasoning=1, cache=dict(write=2, read=3))
                    if role == "assistant"
                    else None,
                    cost=0.01,
                )
                self.write(f"storage/message/{sid}/{mid}.json", msg)
                part = dict(type="text", text=ASK) if role == "user" else dict(type="tool", tool="bash")
                self.write(f"storage/part/{mid}/part.json", part)
            self.write(f"storage/session/p/{sid}.json", dict(id=sid, directory=PROJECT))
        self.check("opencode", (12, 5, 2, 3), cost=0.01)
        db = self.database(
            "opencode.db",
            "CREATE TABLE session(id,directory);CREATE TABLE message(id,session_id,data);"
            "CREATE TABLE part(id,message_id,data);CREATE TABLE session_v2(id,directory);"
            "CREATE TABLE session_message(id,session_id,type,data);",
        )
        for y in YEARS:
            sid = str(y)
            for table in ("session", "session_v2"):
                db.execute(f"INSERT INTO {table} VALUES(?,?)", (sid, PROJECT))
            for role in ("user", "assistant"):
                mid = role + sid
                msg = json.loads((self.root / f"storage/message/{sid}/{mid}.json").read_text())
                part = json.loads((self.root / f"storage/part/{mid}/part.json").read_text())
                db.execute("INSERT INTO message VALUES(?,?,?)", (mid, sid, json.dumps(msg)))
                db.execute("INSERT INTO part VALUES(?,?,?)", ("p" + mid, mid, json.dumps(part)))
                modern = {
                    **msg,
                    "text": ASK if role == "user" else "",
                    "model": {"id": MODEL},
                    "content": [{"type": "tool", "name": "bash"}] if role == "assistant" else [],
                }
                db.execute(
                    "INSERT INTO session_message VALUES(?,?,?,?)", (mid, sid, role, json.dumps(modern))
                )
        db.commit()
        self.check("opencode", (12, 5, 2, 3), cost=0.01)
        db.execute("DROP TABLE session_message")
        db.commit()
        self.check("opencode", (12, 5, 2, 3), cost=0.01)
        with sqlite3.connect(self.root / "kilo.db") as dest:
            db.backup(dest)
        self.check("kilo-code", (12, 5, 2, 3), cost=0.01)

    def test_cline_roo_kilo_extensions(self):
        self.write("_index.json", {"entries": [dict(id=str(y), workspace=PROJECT) for y in YEARS]})
        for y in YEARS:
            ts = epoch(y) * 1000
            self.write(
                f"{y}/ui_messages.json",
                [
                    dict(type="say", say="task", ts=ts, text=ASK),
                    dict(type="ask", ask="tool", ts=ts + 1, text=json.dumps({"tool": "readFile"})),
                    dict(
                        type="say",
                        say="api_req_started",
                        ts=ts + 2,
                        modelInfo=dict(modelId=MODEL),
                        text=json.dumps(
                            dict(tokensIn=20, tokensOut=4, cacheWrites=2, cacheReads=3, cost=0.04)
                        ),
                    ),
                ],
            )
        for aid in ("cline", "roo-code", "kilo-code"):
            with self.subTest(aid=aid):
                self.check(aid, (20 if aid == "cline" else 15, 4, 2, 3), cost=0.04)

    def test_cline_cli(self):
        for y in YEARS:
            self.write(f"{y}/{y}.json", {"cwd": PROJECT, "model": MODEL})
            self.write(
                f"{y}/{y}.messages.json",
                dict(
                    sessionId=str(y),
                    messages=[
                        dict(role="user", ts=epoch(y) * 1000, content=ASK),
                        dict(
                            role="assistant",
                            ts=epoch(y) * 1000,
                            metrics=dict(inputTokens=11, outputTokens=3, cost=0.09),
                            content=[dict(type="tool_use", name="execute_command")],
                        ),
                    ],
                ),
            )
        self.check("cline", (11, 3, 0, 0), cost=0.09)

    def test_copilot_json_and_patch_log(self):
        for y in YEARS:
            req = dict(
                requestId="r",
                timestamp=epoch(y) * 1000,
                modelId="copilot/gpt-5",
                message={"text": ASK},
                response=[dict(kind="toolInvocationSerialized", toolId="run_in_terminal")],
                promptTokens=13,
                completionTokens=2,
            )
            meta = dict(sessionId=str(y), workingDirectory="file:///srv/atlas", requests=[req])
            self.write(f"workspaceStorage/w/chatSessions/{y}.json", meta)
            if y == 2026:
                self.jsonl(
                    "workspaceStorage/w/chatSessions/2026.jsonl",
                    [
                        dict(kind=0, v={**meta, "requests": []}),
                        dict(kind=2, k=["requests"], v=[req]),
                        dict(kind=1, k=["requests", 0, "completionTokens"], v=7),
                    ],
                )
        self.check("copilot", (13, 7, 0, 0))
        (self.root / "workspaceStorage/w/chatSessions/2026.jsonl").unlink()
        self.check("copilot", (13, 2, 0, 0))

    def test_copilot_cli(self):
        for y in YEARS:

            def event(typ, **d):
                return dict(type=typ, timestamp=stamp(y), data=d)

            self.jsonl(
                f"{y}/events.jsonl",
                [
                    event("session.start", sessionId=str(y), context={"cwd": PROJECT}),
                    event("user.message", content=ASK),
                    event("assistant.message", toolRequests=[dict(toolCallId="t", name="bash")]),
                    event("tool.execution_start", toolCallId="t", toolName="bash"),
                    event(
                        "session.usage_record",
                        usage=dict(
                            model="gpt-5", inputTokens=20, cacheReadTokens=4, outputTokens=8, cost=1
                        ),
                    ),
                ],
            )
        self.check("copilot", (16, 8, 0, 4), cost=estimate_cost_usd("gpt-5", 16, 8, 0, 4))

    def test_amp_message_and_ledger(self):
        for y in YEARS:
            self.write(
                f"T-{y}.json",
                dict(
                    id=f"T-{y}",
                    created=epoch(y) * 1000,
                    env=dict(initial=dict(trees=[dict(uri="file:///srv/atlas")])),
                    messages=[
                        dict(messageId=1, role="user", content=[dict(type="text", text=ASK)]),
                        dict(
                            messageId=2,
                            role="assistant",
                            usage=dict(
                                model=MODEL, inputTokens=10, outputTokens=3, cacheReadInputTokens=2
                            ),
                            content=[dict(type="tool_use", name="Read")],
                        ),
                    ],
                    usageLedger=dict(
                        events=[
                            dict(
                                timestamp=stamp(y),
                                toMessageId=2,
                                model=MODEL,
                                tokens=dict(input=10, output=3, cacheReadInputTokens=2),
                            )
                        ]
                    ),
                ),
            )
        self.check("amp", (10, 3, 0, 2))

    def test_droid_session_totals(self):
        for y in YEARS:
            self.jsonl(
                f"p/{y}.jsonl",
                [
                    dict(type="session_start", id=str(y), cwd=PROJECT, timestamp=stamp(y)),
                    dict(type="message", timestamp=stamp(y), message=dict(role="user", content=ASK)),
                    dict(
                        type="message",
                        timestamp=stamp(y),
                        message=dict(
                            role="assistant",
                            modelId=MODEL,
                            content=[dict(type="tool_use", name="Execute")],
                        ),
                    ),
                ],
            )
            self.write(
                f"p/{y}.settings.json",
                dict(
                    model=MODEL,
                    tokenUsage=dict(
                        inputTokens=25,
                        outputTokens=4,
                        thinkingTokens=3,
                        cacheReadTokens=10,
                        cacheCreationTokens=2,
                    ),
                ),
            )
        self.check("droid", (25, 7, 2, 10))
        with (self.root / "p/2026.jsonl").open("a") as f:
            f.write(
                "\n"
                + json.dumps(dict(type="message", timestamp=stamp(2027), message=dict(role="assistant")))
            )
        self.check("droid", (0, 0, 0, 0))

    def test_pi_tool_result_not_a_prompt(self):
        for y in YEARS:

            def msg(role, **d):
                return dict(type="message", timestamp=stamp(y), message=dict(role=role, **d))

            self.jsonl(
                f"p/{y}.jsonl",
                [
                    dict(type="session", id=str(y), cwd=PROJECT),
                    msg("user", content=[dict(type="text", text=ASK)]),
                    msg(
                        "assistant",
                        model=MODEL,
                        content=[dict(type="toolCall", name="read")],
                        usage=dict(input=12, output=4, cacheRead=3, cacheWrite=2, cost=dict(total=0.08)),
                    ),
                    msg("toolResult", content=[dict(type="text", text="tool content")]),
                ],
            )
        self.check("pi", (12, 4, 2, 3), cost=0.08)

    def test_qwen_prompt_and_reasoning_subsets(self):
        for y in YEARS:
            base = dict(timestamp=stamp(y), sessionId=str(y), cwd=PROJECT)
            self.jsonl(
                f"p/chats/{y}.jsonl",
                [
                    dict(**base, type="user", message=dict(role="user", parts=[dict(text=ASK)])),
                    dict(
                        **base,
                        type="assistant",
                        model="qwen/qwen3-coder",
                        usageMetadata=dict(
                            promptTokenCount=24,
                            candidatesTokenCount=8,
                            cachedContentTokenCount=3,
                            thoughtsTokenCount=4,
                            totalTokenCount=32,
                        ),
                        message=dict(role="model", parts=[dict(functionCall=dict(name="read_file"))]),
                    ),
                ],
            )
        self.check("qwen-code", (21, 8, 0, 3), cost=estimate_cost_usd("qwen3-coder", 21, 8, 0, 3))

    def test_kimi_wire(self):
        for y in YEARS:

            def wire(typ, **data):
                return dict(timestamp=epoch(y), message=dict(type=typ, payload=data))

            usage = wire(
                "StatusUpdate",
                message_id="m",
                token_usage=dict(input_other=20, output=3, input_cache_creation=2, input_cache_read=4),
            )
            self.jsonl(
                f"group/{y}/wire.jsonl",
                [
                    wire("TurnBegin", user_input=ASK),
                    wire("ToolCall", function=dict(name="ReadFile")),
                    usage,
                    usage,
                ],
            )
        self.check("kimi-cli", (20, 3, 2, 4), project=None, cost=0)

    def test_aider_headings_and_fences(self):
        self.write(
            ".aider.chat.history.md",
            "".join(
                f"""
# aider chat started at {y}-05-01 12:00:00

#### {ASK}

Answer
```md
#### not a real prompt
```
"""
                for y in YEARS
            ),
        )
        self.check("aider", turns=0, calls=0, project=None)

    def test_windsurf_hook(self):
        for y in YEARS:
            p = self.jsonl(
                f"{y}.jsonl",
                [
                    dict(type="user_input", user_input=dict(user_response=ASK)),
                    dict(type="planner_response", planner_response=dict(response="done")),
                    dict(type="run_command", command_execution=dict(command_line="pwd", cwd=PROJECT)),
                ],
            )
            os.utime(p, (epoch(y), epoch(y)))
        self.check("windsurf", (0, 0, 0, 0), cost=0)

    def test_goose_messages_and_usage_ledger(self):
        db = self.database(
            "sessions.db",
            "CREATE TABLE sessions(id,working_dir,created_at,updated_at,model_config_json,"
            "accumulated_input_tokens,accumulated_output_tokens,accumulated_cost);"
            "CREATE TABLE messages(id,session_id,role,content_json,created_timestamp);"
            "CREATE TABLE usage_ledger(session_id,created_timestamp,model,input_tokens,output_tokens,"
            "cache_write_tokens,cache_read_tokens,cost);",
        )
        for y in YEARS:
            sid = str(y)
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?)",
                (sid, PROJECT, stamp(y), stamp(y), json.dumps({"model_name": MODEL}), 99, 8, 0.71),
            )
            for i, (role, content) in enumerate(
                [
                    ("user", [dict(type="text", text=ASK)]),
                    (
                        "assistant",
                        [
                            dict(
                                type="toolRequest",
                                toolCall=dict(status="success", value=dict(name="developer__shell")),
                            )
                        ],
                    ),
                ]
            ):
                db.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?)",
                    (i, sid, role, json.dumps(content), epoch(y)),
                )
            db.execute(
                "INSERT INTO usage_ledger VALUES(?,?,?,?,?,?,?,?)",
                (sid, epoch(y), MODEL, 20, 4, 2, 3, 0.12),
            )
        db.commit()
        self.check("goose", (15, 4, 2, 3), cost=0.12)
        db.execute("DROP TABLE usage_ledger")
        db.commit()
        self.check("goose", (99, 8, 0, 0), cost=0.71)

    def test_crush_registry_and_messages(self):
        self.write("projects.json", {"projects": [dict(path=PROJECT, data_dir=str(self.root / "db"))]})
        db = self.database(
            "db/crush.db",
            "CREATE TABLE sessions(id,cost,created_at,updated_at,parent_session_id);"
            "CREATE TABLE messages(id,session_id,role,parts,model,created_at);",
        )
        for y in YEARS:
            sid = str(y)
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,NULL)", (sid, 0.22, epoch(y), epoch(y)))
            for role, part in [
                ("user", dict(type="text", data=dict(text=ASK))),
                ("assistant", dict(type="tool_call", data=dict(name="bash"))),
            ]:
                db.execute(
                    "INSERT INTO messages VALUES(?,?,?,?,?,?)",
                    (role, sid, role, json.dumps([part]), MODEL, epoch(y)),
                )
        db.commit()
        self.check("crush", (0, 0, 0, 0), cost=0.22)

    def test_zed_thread_blob(self):
        db = self.database(
            "threads.db", "CREATE TABLE threads(id,created_at,updated_at,folder_paths,data_type,data);"
        )

        def thread():
            return dict(
                model=dict(provider="zed.dev", model=MODEL),
                request_token_usage={
                    "u": dict(
                        input_tokens=9,
                        output_tokens=5,
                        cache_creation_input_tokens=1,
                        cache_read_input_tokens=2,
                    )
                },
                messages=[
                    dict(User=dict(id="u", content=[{"Text": ASK}])),
                    dict(Agent=dict(content=[dict(ToolUse=dict(id="1", name="terminal"))])),
                ],
            )

        for y in YEARS:
            db.execute(
                "INSERT INTO threads VALUES(?,?,?,?,?,?)",
                (str(y), stamp(y), stamp(y), PROJECT, "json", json.dumps(thread())),
            )
        db.execute(
            "INSERT INTO threads VALUES(?,?,?,?,?,?)",
            ("cross", stamp(2025), stamp(2026), PROJECT, "json", json.dumps(thread())),
        )
        db.execute(
            "INSERT INTO threads VALUES(?,?,?,?,?,?)",
            ("bad", stamp(2026), stamp(2026), PROJECT, "zstd", b"not zstd"),
        )
        db.commit()
        self.check("zed", (9, 5, 1, 2))
        try:
            from compression import zstd
        except ImportError:
            return
        db.execute(
            "UPDATE threads SET data_type='zstd',data=? WHERE id='2026'",
            (zstd.compress(json.dumps(thread()).encode()),),
        )
        db.commit()
        self.check("zed", (9, 5, 1, 2))

    def test_model_names_pricing_and_tools(self):
        for slug, brand in [
            ("deepseek-v3.2", "deepseek"),
            ("qwen3-coder", "qwen"),
            ("kimi-k2.5", "kimi"),
            ("grok-4.7", "grok"),
            ("llama-3.3-70b-instruct", "llama"),
            ("mistral-large-2512", "mistral"),
        ]:
            model = "openrouter/vendor/" + slug
            self.assertEqual(model_family(normalize_model(model)), brand)
            self.assertGreater(estimate_cost_usd(model, 10, 10), 0)
        self.assertEqual(estimate_cost_usd("unpriced-model", 1000, 1000), 0)
        self.assertEqual(categorize_tool("apply_diff"), "edit")
        self.assertEqual(categorize_tool("new_task"), "orchestrate")

    def test_tiny_tokenless_report(self):
        self.write(
            ".aider.chat.history.md", f"# aider chat started at 2026-05-01 12:00:00\n\n#### {ASK}\n"
        )
        with patch.object(
            extract, "ADAPTERS", [("aider", "Aider", lambda a, b: SCAN["aider"](a, b, self.root))]
        ):
            d = extract.extract(2026)
        self.assertEqual(d["totals"]["tokens_total"], 0)
        self.assertEqual(d["agents"][0]["id"], "aider")
        self.assertEqual(d["totals"]["prompts"], 1)

    def test_copilot_shutdown_snapshot_and_per_call_precedence(self):
        def log(y, measured=False):
            model = "gpt-5"

            def event(kind, data):
                return dict(type=kind, data=data, timestamp=stamp(y))

            data = dict(
                modelMetrics={model: dict(usage=dict(inputTokens=20, cacheReadTokens=3, outputTokens=2))}
            )
            events = [
                event("session.start", dict(context={"cwd": PROJECT})),
                event("user.message", dict(content=ASK)),
                event("assistant.message", dict(model=model)),
                event("session.shutdown", data),
                event("session.shutdown", data),
            ]
            if measured:
                events.append(
                    event(
                        "session.usage_record",
                        dict(usage=dict(model=model, inputTokens=7, outputTokens=2)),
                    )
                )
            self.jsonl(f"{y}/events.jsonl", events)

        for y in YEARS:
            log(y)
        self.check("copilot", (17, 2, 0, 3), calls=0)
        log(2026, measured=True)
        self.check("copilot", (7, 2, 0, 0), calls=0)

    def test_kimi_code_ignores_session_aggregates(self):
        for y in YEARS:
            u = dict(inputOther=10, output=2, inputCacheRead=8, inputCacheCreation=3)
            self.jsonl(
                f"group/{y}/agents/main/wire.jsonl",
                [
                    dict(
                        type="usage.record",
                        time=epoch(y) * 1000,
                        model="kimi-k2.5",
                        usage=u,
                        usageScope=scope,
                    )
                    for scope in ("turn", "session")
                ],
            )
        self.check("kimi-cli", (10, 2, 3, 8), prompts=0, calls=0)

    def test_sqlite_wal_uri_and_readonly(self):
        db = self.database("name ?/#db", "PRAGMA journal_mode=WAL; CREATE TABLE t(v);")
        db.execute("INSERT INTO t VALUES(?)", ("committed",))
        db.commit()
        path = self.root / "name ?/#db"
        self.assertEqual(rows(path, "SELECT v FROM t")[0][0], "committed")
        self.assertEqual(rows(path, "DELETE FROM t"), [])
        self.assertEqual(db.execute("SELECT v FROM t").fetchone(), ("committed",))

    def test_discovery_from_editor_and_xdg_roots(self):
        data = self.root / "xdg-data"
        config = self.root / "xdg-config"
        env = dict(
            HOME=str(self.root),
            XDG_DATA_HOME=str(data),
            XDG_CONFIG_HOME=str(config),
            CLINE_SESSION_DATA_DIR=str(self.root / "empty"),
        )
        exts = [
            ("cline", config / "Code", "saoudrizwan.claude-dev"),
            ("roo-code", self.root / "Library/Application Support/Cursor", "rooveterinaryinc.roo-cline"),
            ("kilo-code", config / "Windsurf", "kilocode.kilo-code"),
        ]
        with patch.dict(os.environ, env):
            for aid, editor, ext in exts:
                self.write(
                    editor / f"User/globalStorage/{ext}/tasks/s/ui_messages.json",
                    [dict(type="say", say="task", ts=epoch(2026) * 1000, text=ASK)],
                )
                self.assertEqual([p[1] for p in SCAN[aid](START, END)[1]], [ASK])
            self.write(
                data / "amp/threads/T-s.json",
                dict(
                    id="s",
                    created=epoch(2026) * 1000,
                    messages=[dict(role="user", content=[dict(type="text", text=ASK)])],
                ),
            )
            self.assertEqual([p[1] for p in SCAN["amp"](START, END)[1]], [ASK])
            self.write(
                "code/organization/project/.aider.chat.history.md",
                f"# aider chat started at 2026-05-01 12:00:00\n\n#### {ASK}\n",
            )
            with patch("pathlib.Path.cwd", return_value=self.root):
                self.assertEqual([p[1] for p in SCAN["aider"](START, END)[1]], [ASK])

    def test_cursor_overlapping_sources(self):
        self.jsonl(
            "projects/atlas/agent-transcripts/s.jsonl",
            [
                dict(role="user", timestamp=stamp(2026), message=dict(content=ASK)),
                dict(
                    role="assistant",
                    timestamp=stamp(2026),
                    message=dict(
                        model=MODEL,
                        content=[dict(type="tool_use", name="Read")],
                        usage=dict(input_tokens=4, output_tokens=1),
                    ),
                ),
            ],
        )
        db = self.database(
            "globalStorage/state.vscdb", "CREATE TABLE cursorDiskKV(key PRIMARY KEY,value);"
        )
        meta = dict(workspaceIdentifier=dict(uri=dict(fsPath=PROJECT)))
        for key, data in [
            ("composerData:s", meta),
            ("bubbleId:s:u", dict(type=1, text=ASK, createdAt=stamp(2026))),
            ("bubbleId:s:a", dict(type=2, createdAt=stamp(2026), toolFormerData=dict(name="Read"))),
        ]:
            db.execute("INSERT INTO cursorDiskKV VALUES(?,?)", (key, json.dumps(data)))
        db.commit()
        streams = self.check("cursor", (4, 1, 0, 0))
        self.assertEqual(len(streams[0]), 2)

class GrokAndKiroTests(AdapterFixtures):
    def grok_update(self, sid, ts, event_id, kind, **fields):
        return dict(
            timestamp=ts,
            method="_x.ai/session/update" if kind == "turn_completed" else "session/update",
            params=dict(
                sessionId=sid,
                _meta=dict(eventId=event_id),
                update=dict(sessionUpdate=kind, **fields),
            ),
        )

    def test_grok_acp_chunks_models_usage_cache_and_replays(self):
        for year in YEARS:
            sid = str(year)
            folder = f"sessions/%2Fsrv%2Fatlas/{sid}"
            self.write(
                f"{folder}/signals.json", dict(primaryModelId="grok-4", contextTokensUsed=90000)
            )

            def event(eid, kind, **fields):
                return self.grok_update(sid, epoch(year), eid, kind, **fields)

            first = event(
                "1",
                "user_message_chunk",
                content=dict(type="text", text="Check "),
                _meta=dict(modelId="grok-4.7", promptIndex=0),
            )
            tool = event(
                "4",
                "tool_call",
                toolCallId="a",
                title="Read a file",
                _meta={"x.ai/tool": dict(name="read_file")},
            )
            usage = dict(
                inputTokens=32,
                cachedReadTokens=11,
                cacheCreationTokens=1,
                outputTokens=4,
                reasoningTokens=2,
                costUsdTicks=3000000,
            )
            terminal = event(
                "6",
                "turn_completed",
                prompt_id="p",
                usage=dict(**usage, modelUsage={"grok-4.7": usage}),
            )
            self.jsonl(
                f"{folder}/updates.jsonl",
                [
                    first,
                    first,
                    event(
                        "2",
                        "user_message_chunk",
                        content=dict(type="text", text="the import path"),
                        _meta=dict(promptIndex=0),
                    ),
                    tool,
                    event("5", "tool_call_update", toolCallId="a", status="completed"),
                    terminal,
                    terminal,
                ],
            )
            self.jsonl(f"{folder}/chat_history.jsonl", [dict(type="user", content=ASK)])
        streams = self.check("grok-build", (20, 4, 1, 11), cost=0.0003)
        self.assertEqual(streams[2][0][4], "Grok 4.7")
        with patch.dict(os.environ, GROK_HOME=str(self.root)):
            self.assertEqual(SCAN["grok-build"](START, END), streams)

    def test_grok_ledger_inherited_history_and_subagents(self):
        folder = "sessions/long-hash/fork"
        self.write("sessions/long-hash/.cwd", PROJECT)
        self.write(
            f"{folder}/summary.json",
            dict(info=dict(id="fork"), parent_session_id="parent", created_at=stamp(2026)),
        )

        def record(n, ts):
            return dict(
                turnNumber=n,
                endedAt=ts,
                primaryModelId="grok-4",
                inputTokens=9,
                cachedReadTokens=3,
                outputTokens=2,
            )

        ledger = dict(
            sessionId="fork",
            session=dict(inputTokens=2000),
            turns=[
                record(1, stamp(2025)),
                record(2, stamp(2026)),
                record(2, stamp(2026)),
                record(3, stamp(2027)),
            ],
        )
        self.write(f"{folder}/usage.json", ledger)
        self.write(
            f"{folder}/subagents/c/meta.json", dict(child_session_id="c", started_at=stamp(2026))
        )
        self.write("sessions/long-hash/c/usage.json", dict(ledger, sessionId="c"))
        self.jsonl(
            f"{folder}/updates.jsonl",
            [
                self.grok_update(
                    "fork", epoch(2025), "old", "user_message_chunk", content="copied"
                ),
                self.grok_update("fork", epoch(2026), "u", "user_message_chunk", content=ASK),
                self.grok_update(
                    "fork",
                    epoch(2026),
                    "end",
                    "turn_completed",
                    prompt_id="p",
                    usage=dict(inputTokens=9, cachedReadTokens=3, outputTokens=2),
                ),
            ],
        )
        ev, pr, tr, tl = SCAN["grok-build"](START, END, self.root)
        self.assertEqual({e[1] for e in ev}, {"grok-build:fork"})
        self.assertEqual([(p[1], p[3]) for p in pr], [(ASK, "atlas")])
        self.assertEqual([r[6:10] for r in tr], [(6, 2, 0, 3)])
        self.assertEqual([(t[4], t[6]) for t in tl], [("task", True)])

    def test_grok_undated_chat_respects_year_and_excludes_system_context(self):
        for sid, start in (("ok", 2026), ("cross", 2025)):
            folder = f"sessions/group/{sid}"
            self.write(
                f"{folder}/summary.json",
                dict(
                    info=dict(id=sid, cwd=PROJECT),
                    created_at=stamp(start),
                    updated_at=stamp(2026),
                    current_model_id="grok-4",
                ),
            )
            self.write(f"{folder}/updates.jsonl", "broken\n")
            self.jsonl(
                f"{folder}/chat_history.jsonl",
                [
                    dict(type="system", content="system"),
                    dict(
                        type="user", synthetic_reason="project_instructions", content="instructions"
                    ),
                    dict(type="user", content=[dict(type="text", text=ASK)]),
                    dict(
                        type="assistant",
                        model_id="grok-code-fast-1",
                        tool_calls=[dict(id="t", name="read_file")],
                    ),
                    dict(type="tool_result", content="result"),
                ],
            )
        self.check("grok-build", (0, 0, 0, 0))

    def test_kiro_flat_repeated_ids_and_sqlite_overlap(self):
        self.write(
            "sessions/cli/s.json",
            dict(
                session_id="s",
                cwd=PROJECT,
                session_state=dict(rts_model_state=dict(model_info=dict(model_id="grok-3"))),
            ),
        )
        events = []
        for year in YEARS:
            prompt = dict(
                version="v1",
                kind="Prompt",
                data=dict(
                    message_id=f"p{year}",
                    meta=dict(timestamp=epoch(year)),
                    content=[dict(kind="text", data=ASK)],
                ),
            )
            assistant = dict(
                version="v1",
                kind="AssistantMessage",
                data=dict(
                    message_id=f"a{year}",
                    content=[dict(kind="toolUse", data=dict(name="fs_read", toolUseId=f"t{year}"))],
                ),
            )
            events.extend((prompt, prompt, assistant, assistant, dict(kind="ToolResults", data={})))
        self.jsonl("sessions/cli/s.jsonl", events)
        self.kiro_db("s")
        streams = self.check("kiro", (0, 0, 0, 0))
        self.assertEqual(streams[2][0][4], "Grok 3")

    def kiro_db(self, sid, path="data.sqlite3"):
        db = self.database(
            path, "CREATE TABLE conversations_v2(key,conversation_id,value,created_at,updated_at);"
        )
        history = []
        for year in YEARS:
            history.append(
                dict(
                    user=dict(timestamp=stamp(year), content={"Prompt": {"prompt": ASK}}),
                    assistant={
                        "ToolUse": dict(
                            message_id=f"a{year}", tool_uses=[dict(id=f"t{year}", name="fs_read")]
                        )
                    },
                    request_metadata=dict(stream_end_timestamp_ms=epoch(year) * 1000 + 500),
                )
            )
        state = dict(
            history=history,
            transcript=[ASK],
            conversation_id=sid,
            model_info=dict(model_id="deepseek-r1"),
        )
        db.executemany(
            "INSERT INTO conversations_v2 VALUES(?,?,?,?,?)",
            [
                (PROJECT, sid, json.dumps(state), epoch(2025) * 1000, epoch(2027) * 1000),
                (PROJECT, "malformed", "{", 0, 0),
            ],
        )
        db.commit()
        return db

    def test_kiro_sqlite_locked_copy_and_corrupt_database(self):
        db = self.kiro_db("s")
        db.execute("BEGIN EXCLUSIVE")
        try:
            streams = self.check("kiro", (0, 0, 0, 0))
            self.assertEqual(streams[2][0][0], epoch(2026) + 0.5)
            self.assertEqual(streams[2][0][4], "DeepSeek R1")
            self.assertTrue(db.in_transaction)
        finally:
            db.rollback()
        self.write("damaged/data.sqlite3", "garbage")
        self.assertEqual(SCAN["kiro"](START, END, self.root / "damaged"), ([], [], [], []))

    def test_kiro_default_sqlite_discovery_on_mac_and_linux(self):
        self.kiro_db("s", "xdg/kiro-cli/data.sqlite3")
        self.kiro_db("s", "Library/Application Support/kiro-cli/data.sqlite3")
        with patch.dict(
            os.environ,
            HOME=str(self.root),
            XDG_DATA_HOME=str(self.root / "xdg"),
            KIRO_HOME=str(self.root / "empty"),
        ):
            self.assertEqual(len(SCAN["kiro"](START, END)[2]), 1)

    def test_kiro_v3_models_turns_and_usage_summary_credits(self):
        folder = "sessions/bucket/sess_a"
        self.write(
            f"{folder}/session.json", dict(id="sess_a", workspacePaths=[PROJECT], modelId="auto")
        )
        records = []
        for year in YEARS:

            def event(eid, kind, **fields):
                return dict(
                    id=f"{eid}{year}", timestamp=stamp(year), payload=dict(type=kind, **fields)
                )

            tool = event("t", "tool_call", toolCallId=str(year), toolName="execute_bash")
            records.extend(
                (
                    event("r", "model_route", toModel=MODEL),
                    event("h", "user", source="hook", content="hook"),
                    event("u", "user", content=ASK),
                    event("s", "assistant", operationType="Say", content="hi"),
                    tool,
                    tool,
                    event("t2", "tool_result", toolCallId=str(year), success=True),
                    event(
                        "x",
                        "usage_summary",
                        promptTurnSummaries=[dict(unit="credit", usage=2.4)],
                        throughput=dict(estimatedTokens=999),
                    ),
                    event("end", "turn_end", stopReason="end_turn"),
                )
            )
        self.jsonl(f"{folder}/messages.jsonl", records)
        self.check("kiro", (0, 0, 0, 0), cost=0)

    def test_deepseek_and_grok_exact_prices_names_and_unknown_tiers(self):
        known = [
            ("deepseek-v4-pro", "DeepSeek V4 Pro", 0.66, 1.98, 0.022),
            ("deepseek-v3.2", "DeepSeek V3.2", 0.28, 0.42, 0.028),
            ("deepseek-v3", "DeepSeek V3", 0.27, 1.10, 0.07),
            ("deepseek-r1", "DeepSeek R1", 0.55, 2.19, 0.14),
            ("deepseek-chat", "DeepSeek Chat", 0.14, 0.28, 0.0028),
            ("deepseek-reasoner", "DeepSeek Reasoner", 0.14, 0.28, 0.0028),
            ("deepseek-coder", "DeepSeek Coder", 0.14, 0.28, 0.014),
            ("grok-4-0709", "Grok 4", 3, 15, 0.75),
            ("grok-4.7", "Grok 4.7", 2, 6, 0.50),
            ("grok-4.7-fast", "Grok 4.7 Fast", 4, 12, 1),
            ("grok-code", "Grok Code Fast 1", 0.2, 1.5, 0.02),
            ("grok-3", "Grok 3", 3, 15, 0.75),
        ]
        for slug, name, inp, out, read in known:
            raw = "openrouter/vendor/" + slug
            with self.subTest(model=slug):
                self.assertEqual(normalize_model(raw), name)
                self.assertEqual(model_family(name), slug.split("-")[0])
                self.assertEqual(estimate_cost_usd(raw, 1_000_000, 0), inp)
                self.assertEqual(estimate_cost_usd(raw, 0, 1_000_000), out)
                self.assertEqual(estimate_cost_usd(raw, 0, 0, 0, 1_000_000), read)
                self.assertEqual(estimate_cost_usd(raw + ":free", 1000, 1000), 0)
        self.assertEqual(normalize_model("deepseek-v4"), "DeepSeek V4")
        for unknown in ("deepseek-v4", "grok-4.71", "grok-4.7:batch", "deepseek-r1-distill-gpt-5"):
            self.assertEqual(estimate_cost_usd(unknown, 1_000_000, 1_000_000), 0)
        self.assertEqual(model_family("DeepSeek R1 Distill GPT-5"), "deepseek")

    def test_wrapped_extract_with_both_new_adapters(self):
        self.kiro_db("kiro-report")
        sid = "grok-report"
        folder = f"sessions/%2Fsrv%2Fatlas/{sid}"
        self.write(f"{folder}/summary.json", {"current_model_id": "grok-4.7"})
        tool = self.grok_update(sid, epoch(2026), "s", "tool_call", toolCallId="t", title="task")
        spawn = self.grok_update(
            sid, epoch(2026), "d", "subagent_spawned", child_session_id="child"
        )
        self.jsonl(
            f"{folder}/updates.jsonl",
            [
                self.grok_update(sid, epoch(2026), "p", "user_message_chunk", content=ASK),
                tool,
                spawn,
                self.grok_update(
                    sid, epoch(2026) + 1, "a", "agent_message_chunk", content="answer"
                ),
                self.grok_update(
                    sid,
                    epoch(2026) + 2,
                    "e",
                    "turn_completed",
                    prompt_id="p",
                    usage=dict(
                        inputTokens=1000, outputTokens=100, costIsPartial=True, costUsdTicks=1
                    ),
                ),
            ],
        )
        adapters = [
            (aid, AGENT_META[aid]["name"], lambda a, b, aid=aid: SCAN[aid](a, b, self.root))
            for aid in ("grok-build", "kiro")
        ]
        with patch.object(extract, "ADAPTERS", adapters):
            report = extract.extract(2026)
        self.assertEqual(set(report["adapter_counts"]), {"kiro", "grok-build"})
        totals = report["totals"]
        self.assertEqual((totals["sessions"], totals["prompts"], totals["turns"]), (2, 2, 2))
        self.assertEqual(
            (totals["tokens_total"], totals["tool_calls"], totals["subagents"]), (1100, 2, 1)
        )
        self.assertAlmostEqual(SCAN["grok-build"](START, END, self.root)[2][0][-1], 0.0026)
