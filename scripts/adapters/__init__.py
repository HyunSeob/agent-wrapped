"""Multi-agent local log adapters for All-Agent Wrapped 2026."""
from .claude_code import scan_claude_code
from .codex import scan_codex
from .antigravity import scan_antigravity
from .cursor import scan_cursor
from .gemini_cli import scan_gemini_cli

ADAPTERS = [
    ("claude-code", "Claude Code", scan_claude_code),
    ("codex", "Codex", scan_codex),
    ("antigravity", "Antigravity", scan_antigravity),
    ("cursor", "Cursor", scan_cursor),
    ("gemini-cli", "Gemini CLI", scan_gemini_cli),
]

from .cline_family import scan_cline, scan_roo, scan_kilo
from .common import AGENT_META
from .grok_build import scan_grok_build
from .kiro import scan_kiro
from .copilot import scan_copilot
from .local_history import scan_aider, scan_windsurf
from .opencode import scan_opencode
from .sqlite_agents import scan_crush, scan_goose, scan_zed
from .transcripts import scan_amp, scan_droid, scan_kimi, scan_pi, scan_qwen

for agent_id, scan in (
    ("opencode", scan_opencode), ("cline", scan_cline), ("roo-code", scan_roo),
    ("kilo-code", scan_kilo), ("copilot", scan_copilot), ("amp", scan_amp),
    ("droid", scan_droid), ("aider", scan_aider), ("pi", scan_pi),
    ("crush", scan_crush), ("goose", scan_goose), ("qwen-code", scan_qwen),
    ("kimi-cli", scan_kimi), ("windsurf", scan_windsurf), ("zed", scan_zed),
    ("grok-build", scan_grok_build), ("kiro", scan_kiro),
):
    ADAPTERS.append((agent_id, AGENT_META[agent_id]["name"], scan))
