# Agent Wrapped 2026

![Agent Wrapped 2026](site/og.png)

A local-first, zero-upload Spotify-Wrapped-style 2026 story for **all** your coding agents — reading local logs from **22 coding agents** and turning them into 10 interactive story cards plus a collectible archetype print.

Live preview & runner: **[agentwrapped.pages.dev](https://agentwrapped.pages.dev)**

## Quick Start

Run directly with Python 3's standard library (zero external dependencies, nothing uploaded):

```bash
curl -fsSL https://agentwrapped.pages.dev/run.sh | sh
```

Or run from a local clone:

```bash
git clone https://github.com/HyunSeob/agent-wrapped.git
cd agent-wrapped
python3 run.py --year 2026 --open
```

## Supported Coding Agents (22)

- **Claude Code** (`~/.claude/projects/**/*.jsonl`, `$CLAUDE_CONFIG_DIR`)
- **Codex** (`~/.codex/sessions/**/*.jsonl`, `~/.codex/archived_sessions/**/*.jsonl`, `$CODEX_HOME`)
- **Antigravity** (`~/.gemini/antigravity/**/transcript.jsonl`, `~/.t3/userdata/providers/antigravity/**/transcript.jsonl`)
- **Cursor** (`~/.cursor/projects/**/agent-transcripts/**/*.jsonl`, `Cursor/User/{globalStorage,workspaceStorage}/**/state.vscdb`)
- **Gemini CLI** (`~/.gemini/tmp/**/chats/*.{json,jsonl}`)
- **OpenCode** (`~/.local/share/opencode/storage/`, `opencode*.db`)
- **Cline** (`saoudrizwan.claude-dev/tasks/`, `~/.cline/data/sessions/`)
- **Roo Code** (`rooveterinaryinc.roo-cline/tasks/`)
- **Kilo Code** (`kilocode.kilo-code/tasks/`, `~/.local/share/kilo/kilo*.db`)
- **GitHub Copilot** (`workspaceStorage/*/chatSessions/*.{json,jsonl}`, `~/.copilot/session-state/*/events.jsonl`)
- **Amp** (`~/.local/share/amp/threads/*.json`)
- **Factory Droid** (`~/.factory/sessions/**/*.jsonl`)
- **Aider** (`~/.aider.chat.history.md`, `<repo>/.aider.chat.history.md`)
- **Pi** (`~/.pi/agent/sessions/**/*.jsonl`)
- **Crush** (`~/.local/share/crush/projects.json` → `crush.db`)
- **Goose** (`sessions.db`)
- **Qwen Code** (`~/.qwen/projects/*/chats/*.jsonl`)
- **Kimi CLI / Code** (`~/.kimi/sessions/**/wire.jsonl`, `~/.kimi-code/sessions/**/wire.jsonl`)
- **Windsurf** (`~/.windsurf/transcripts/*.jsonl`)
- **Zed** (`threads/threads.db`)
- **Grok Build** (`~/.grok/sessions/*/*/`, `$GROK_HOME`)
- **Kiro CLI** (`~/.kiro/sessions/**/messages.jsonl`, `~/.kiro/sessions/cli/*.jsonl`, `kiro-cli/data.sqlite3`)

## Privacy

- All log files are opened **read-only** on your machine; agents you don't use are skipped.
- **Zero telemetry, zero uploads.** The Python scripts make no network requests.
- Outputs are written locally (`dist/wrapped-2026.json` and `dist/agent-wrapped-2026.html`, or `~/Desktop/agent-wrapped-2026` via `run.sh`).
- Card 08 includes a one-tap **Hide text** toggle for your opening prompt, and Card 10 includes **Hide $** and **Hide dir** toggles before exporting PNG posters.

## 10-Card Story Lineup

1. **The Year in Agents** — Dot-matrix `2026` coloured by agent share + real table of contents
2. **Your Time vs. Agent Time** — Desk hours vs. combined agent runtime (`N×` leverage), peak 10-minute parallel Gantt, token & cache stats, API-price estimate
3. **The Roster** — Daily agent-hours stacked by agent + per-agent breakdown
4. **Model Roles** — Behavioral role per model + 4-segment Tool DNA bars + "also in rotation" grid
5. **The Streak** — Wall calendar tinted by each day's lead agent, underlined streak, ringed peak day
6. **24-Hour Rhythm** — Dual radial clock: your desk hours inside, agent runtime stacked by agent outside
7. **Workspaces** — Top projects with per-agent contribution bars
8. **The Longest Sitting** — Longest uninterrupted sitting, opening prompt, and prompt timestamp ticks
9. **Your Archetype** — Collectible print (*The Conductor*, *The Polyglot*, *The Night Shift*, *The Marathoner*, *The Terminal Whisperer*, *The Relentless Shipper*); tap to flip for programme notes
10. **Take It With You** — Poster studio (`Card` / `Stats`, `9:16` / `4:5` / `16:9`, privacy toggles, instant PNG download)

## Development & Tests

```bash
# Run adapter unit tests
python3 -m unittest discover -s tests

# Rebuild landing site artefacts (demo.html, previews, bundle, og.png)
python3 site/build_site.py

# Optional: export all 10 cards from your story as 1080x1920 PNGs
python3 scripts/cards.py dist/agent-wrapped-2026.html --out dist/cards
```

### Adding Another Agent Adapter

Add a module in `scripts/adapters/` returning `(events, prompts, turns, tools)` and register it in `scripts/adapters/__init__.py` and `scripts/adapters/common.py`.

## License

[MIT](LICENSE)
