"""Shared parsing, normalization, tool-categorization, and pricing helpers."""
import datetime as dt
import os
import re

HOME = os.path.expanduser("~")
SKIP_CWD = ("/private/var/folders", "/var/folders", "/tmp", "/private/tmp")
CONTAINERS = {
    "code", "src", "dev", "projects", "repos", "repositories", "work",
    "workspace", "workspaces", "github", "git", "developer", "sites",
    "documents", "desktop", "downloads", "personal", "clients", "scratch",
}
SKIP_PROMPT_PREFIXES = (
    "Caveat:",
    "[Request interrupted",
    "[T3 Code:",
    "[Image:",
    "This session is being continued",
    "Please continue the conversation",
    "[Artifact comment",
    "Base directory for this skill:",
    "You are running",
    "# AGENTS.md",
)

AGENT_META = {
    "claude-code": {"name": "Claude Code", "short": "Claude", "color": "#D97757"},
    "codex": {"name": "Codex", "short": "Codex", "color": "#10A37F"},
    "antigravity": {"name": "Antigravity", "short": "Antigravity", "color": "#4E8DF5"},
    "cursor": {"name": "Cursor", "short": "Cursor", "color": "#8B6DF6"},
    "gemini-cli": {"name": "Gemini CLI", "short": "Gemini", "color": "#E8A838"},
    "opencode": {"name": "OpenCode", "short": "OpenCode", "color": "#36536D"},
    "cline": {"name": "Cline", "short": "Cline", "color": "#59774E"},
    "roo-code": {"name": "Roo Code", "short": "Roo", "color": "#A45940"},
    "kilo-code": {"name": "Kilo Code", "short": "Kilo", "color": "#A47832"},
    "copilot": {"name": "GitHub Copilot", "short": "Copilot", "color": "#536884"},
    "amp": {"name": "Amp", "short": "Amp", "color": "#AD5366"},
    "droid": {"name": "Factory Droid", "short": "Droid", "color": "#A85A29"},
    "pi": {"name": "Pi", "short": "Pi", "color": "#687D82"},
    "aider": {"name": "Aider", "short": "Aider", "color": "#74813D"},
    "qwen-code": {"name": "Qwen Code", "short": "Qwen", "color": "#756098"},
    "kimi-cli": {"name": "Kimi CLI", "short": "Kimi", "color": "#457D87"},
    "goose": {"name": "Goose", "short": "Goose", "color": "#3C7872"},
    "crush": {"name": "Crush", "short": "Crush", "color": "#94557D"},
    "zed": {"name": "Zed", "short": "Zed", "color": "#546A66"},
    "grok-build": {"name": "Grok Build", "short": "Grok", "color": "#414151"},
    "kiro": {"name": "Kiro CLI", "short": "Kiro", "color": "#824F76"},
    "windsurf": {"name": "Windsurf", "short": "Windsurf", "color": "#427588"},
}

# Approximate per-1M-token USD API list prices: (input, output, cache_write, cache_read)
PRICE_PATTERNS = [
    # DeepSeek's published off-peak base tier (2026-12), plus historical
    # launch prices for retired SKUs. Chat and Reasoner last routed to V4 Flash
    # before retirement (2026-07), at its then-current price.
    # api-docs.deepseek.com/{quick_start/pricing,updates,news/news250120}
    ("deepseek-v4-pro", (0.66, 1.98, 0.66, 0.022)),
    ("deepseek-v4-flash", (0.15, 0.60, 0.15, 0.003)),
    ("deepseek-chat", (0.14, 0.28, 0.14, 0.0028)),
    ("deepseek-reasoner", (0.14, 0.28, 0.14, 0.0028)),
    ("deepseek-coder", (0.14, 0.28, 0.14, 0.014)),
    ("deepseek-v3", (0.27, 1.10, 0.27, 0.07)),
    ("deepseek-r1", (0.55, 2.19, 0.55, 0.14)),
    # OpenRouter /api/v1/models base-tier snapshot. Provider routing changes prices.
    ("deepseek-v3.2", (0.28, 0.42, 0.28, 0.028)),
    ("qwen3-coder", (0.30, 1.00, 0.30, 0.10)),
    ("mistral-large-2512", (0.50, 1.50, 0.50, 0.05)),
    ("kimi-k2.5", (0.50, 2.50, 0.50, 0.15)),
    # xAI base-context text prices, including the original Grok 3/4 and
    # Code Fast 1 launch SKUs for historical logs. docs.x.ai/developers/pricing
    ("grok-4", (3.00, 15.00, 3.00, 0.75)),
    ("grok-3", (3.00, 15.00, 3.00, 0.75)),
    ("grok-3-mini", (0.30, 0.50, 0.30, 0.075)),
    ("grok-code-fast-1", (0.20, 1.50, 0.20, 0.02)),
    ("grok-build-0.1", (1.00, 2.00, 1.00, 0.20)),
    ("grok-4.5", (2.00, 6.00, 2.00, 0.30)),
    ("grok-4.6", (2.00, 6.00, 2.00, 0.50)),
    ("grok-4.7-fast", (4.00, 12.00, 4.00, 1.00)),
    ("grok-4.7", (2.00, 6.00, 2.00, 0.50)),
    ("llama-3.3-70b-instruct", (0.59, 0.79, 0.59, 0.295)),
    ("claude-opus-5", (15.0, 75.0, 18.75, 1.50)),
    ("claude-opus-4", (15.0, 75.0, 18.75, 1.50)),
    ("claude-opus", (15.0, 75.0, 18.75, 1.50)),
    ("claude-fable", (5.0, 25.0, 6.25, 0.50)),
    ("claude-sonnet", (3.0, 15.0, 3.75, 0.30)),
    ("claude-haiku", (0.80, 4.0, 1.00, 0.08)),
    ("gpt-6.2-sol", (2.5, 15.0, 2.5, 0.25)),
    ("gpt-6-astra", (5.0, 25.0, 5.0, 0.50)),
    ("gpt-6-luna", (1.25, 7.5, 1.25, 0.125)),
    ("gpt-5", (2.5, 15.0, 2.5, 0.25)),
    ("gpt-6", (2.5, 15.0, 2.5, 0.25)),
    ("o3", (2.0, 8.0, 2.0, 0.50)),
    ("o4-mini", (1.1, 4.4, 1.1, 0.275)),
    ("codex", (2.0, 10.0, 2.0, 0.20)),
    ("gemini-4-neon", (2.5, 15.0, 2.5, 0.25)),
    ("gemini-4-hydrogen", (1.25, 10.0, 1.25, 0.125)),
    ("gemini-4-carbon", (0.5, 3.0, 0.5, 0.05)),
    ("gemini-3", (2.0, 12.0, 2.0, 0.20)),
    ("gemini-2.5-pro", (1.25, 10.0, 1.25, 0.31)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.30, 0.075)),
    ("gemini", (1.5, 10.0, 1.5, 0.20)),
]

_PROJ_CACHE = {}
_USER_REQ_RE = re.compile(r"<user_request>\s*(.*?)\s*</user_request>", re.S)
_T3_BLOCK_RE = re.compile(r"<t3_code_instructions>.*?</t3_code_instructions>", re.S)
_RUNTIME_RE = re.compile(r"<runtime_info>.*?</runtime_info>", re.S)
_SYS_MSG_RE = re.compile(r"<SYSTEM_MESSAGE>.*?</SYSTEM_MESSAGE>", re.S)
_META_RE = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.S)
_XML_TAG_RE = re.compile(r"<[a-zA-Z_][a-zA-Z0-9_-]*(?:\s[^>]*)?>.*?</[a-zA-Z_][a-zA-Z0-9_-]*>", re.S)
_WORKSPACE_RE = re.compile(r"Active Workspaces:\s*\n\s*-\s*([^\n]+)")
_CWD_RE = re.compile(r"Command Working Directory:\s*([^\n]+)")


def parse_ts(val):
    """Parse ISO string or numeric timestamp (sec or ms) into local float epoch seconds."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if val > 253402300799999 or val != val:
            return None
        if val > 1e12:
            return float(val) / 1000.0
        if val > 1e9:
            return float(val)
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().timestamp()
        except Exception:
            return None
    return None


def year_bounds(year):
    """Return local-timezone [start, end) epoch timestamps for a calendar year."""
    y0 = dt.datetime(year, 1, 1, 0, 0, 0).timestamp()
    y1 = dt.datetime(year + 1, 1, 1, 0, 0, 0).timestamp()
    return y0, y1


def extract_workspace_hint(text):
    """Extract workspace path from wrapper prompt metadata if present."""
    if not text or not isinstance(text, str):
        return None
    m = _CWD_RE.search(text) or _WORKSPACE_RE.search(text)
    if m:
        p = m.group(1).strip()
        if p.startswith("/"):
            return p
    return None


def clean_prompt_text(raw):
    """Strip harness/XML wrappers and return genuine human prompt text, or None."""
    if not raw or not isinstance(raw, str):
        return None
    t = raw
    m = _USER_REQ_RE.search(t)
    if m:
        t = m.group(1)
    else:
        t = _T3_BLOCK_RE.sub("", t)
        t = _RUNTIME_RE.sub("", t)
        t = _SYS_MSG_RE.sub("", t)
        t = _META_RE.sub("", t)
    t = t.strip()
    if not t:
        return None
    if t.startswith(SKIP_PROMPT_PREFIXES):
        return None
    # Skip pure XML/system wrapper messages
    if t.startswith("<") and ">" in t:
        stripped = _XML_TAG_RE.sub("", t).strip()
        if not stripped:
            return None
        t = stripped
    # Skip automated harness notices
    lower = t.lower()
    if lower.startswith(("you are an ai", "# system", "[message] timestamp=", "the following is a <system")):
        return None
    return t


def _git_root(path):
    p = path
    while p and p != "/" and p != HOME:
        if os.path.exists(os.path.join(p, ".git")):
            return p
        p = os.path.dirname(p)
    return None


def project_name(cwd):
    """Resolve a human-readable project name from a working directory or file path."""
    if not cwd or not isinstance(cwd, str):
        return None
    cwd = cwd.strip()
    if "\x00" in cwd or not cwd.startswith("/") or cwd.startswith(SKIP_CWD):
        return None
    if cwd in _PROJ_CACHE:
        return _PROJ_CACHE[cwd]

    # If it's a file path (has an extension or exists as file), move to parent dir
    path = "/" + cwd.lstrip("/")
    if os.path.isfile(path) or (not os.path.isdir(path) and "." in os.path.basename(path) and not os.path.basename(path).startswith(".")):
        path = os.path.dirname(path)

    # Collapse worktree paths
    path = re.split(r"/\.claude/worktrees/|/\.worktrees/|/\.t3/worktrees/", path)[0].rstrip("/") or "/"

    if "/.t3/scratch/" in path or "/scratch-workspaces/" in path:
        name = "Scratch"
    elif "/.t3/userdata/" in path or "/.gemini/antigravity/brain/" in path:
        name = None
    else:
        root = _git_root(path) if os.path.exists(path) else None
        if root:
            name = os.path.basename(root)
        elif path == HOME:
            name = "~"
        elif path.startswith(HOME + "/"):
            parts = [x for x in path[len(HOME) + 1:].split("/") if x]
            if not parts:
                name = "~"
            elif parts[0] == "Library" and len(parts) >= 3 and parts[1] == "Application Support":
                name = parts[2]
            elif parts[0].startswith("."):
                name = None
            else:
                name = next((x for x in parts if x.lower() not in CONTAINERS), parts[-1])
        else:
            name = os.path.basename(path) or None

    _PROJ_CACHE[cwd] = name
    return name


def normalize_model(raw):
    """Normalize raw model IDs into clean canonical display names + family."""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    if not s or s in ("<synthetic>", "unknown", "none", "auto", "default"):
        return None

    # Strip provider prefixes like anthropic/ or openai/
    if "/" in s:
        s = s.split("/")[-1]
    # Strip trailing date stamps like -20260514 or effort suffixes like -high/-medium/-low/-tiered-high
    s = re.sub(r"-20\d{6}$", "", s)
    if s.startswith(("gpt-", "claude-", "o3", "o4")):
        s = re.sub(r"-(?:tiered-)?(?:xhigh|high|medium|low|minimal|fast)$", "", s)

    # Preserve model tiers for display even when a family has no single price.
    if s.startswith(("deepseek-", "grok-")):
        bare = s.removesuffix(":free")
        slug = _MODEL_ALIASES.get(bare, bare)
        brand, _, variant = slug.partition("-")
        parts = [w.upper() if re.fullmatch(r"[vr]\d+(?:\.\d+)*", w) else w.capitalize()
                 for w in variant.split("-")]
        return " ".join(["DeepSeek" if brand == "deepseek" else "Grok", *parts])

    # Canonical pretty names
    m = re.match(r"^claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d+))?", s)
    if m:
        tier = m.group(1).capitalize()
        ver = f"{m.group(2)}.{m.group(3)}" if m.group(3) else m.group(2)
        return f"Claude {tier} {ver}"

    m = re.match(r"^gpt-(\d+(?:\.\d+)?)(?:-([a-z0-9]+))?", s)
    if m:
        ver = m.group(1)
        suf = m.group(2)
        if suf:
            suf_pretty = suf.upper() if suf in ("mini", "nano") else suf.capitalize()
            if suf == "mini":
                suf_pretty = "mini"
            elif suf == "codex":
                suf_pretty = "Codex"
            return f"GPT-{ver} {suf_pretty}"
        return f"GPT-{ver}"

    m = re.match(r"^gemini-(\d+(?:\.\d+)?)-([a-z0-9-]+)", s)
    if m:
        ver = m.group(1)
        rest = " ".join(p.capitalize() for p in m.group(2).split("-") if p not in ("preview", "exp", "latest"))
        return f"Gemini {ver} {rest}".strip()

    if s.startswith("o3") or s.startswith("o4"):
        return s

    for prefix, label in MODEL_BRANDS:
        if s.startswith(prefix):
            return (label + s[len(prefix):].replace("-", " ")).strip()

    # Fallback title case
    return raw.strip()


MODEL_BRANDS = (("deepseek", "DeepSeek"), ("qwen", "Qwen"), ("kimi", "Kimi"),
                ("grok", "Grok"), ("llama", "Llama"), ("mistral", "Mistral"),
                ("devstral", "Devstral"), ("codestral", "Codestral"))


_MODEL_ALIASES = {
    "deepseek-v4-pro-0813": "deepseek-v4-pro",
    "deepseek-flash": "deepseek-v4-flash",
    "grok-4-0709": "grok-4",
    "grok-3-latest": "grok-3",
    "grok-3-mini-latest": "grok-3-mini",
    "grok-code": "grok-code-fast-1",
}

EXACT_PRICE_MODELS = {pat for pat, _ in PRICE_PATTERNS if pat.startswith(tuple(p for p, _ in MODEL_BRANDS))}


def model_family(display_name):
    """Return provider family for color/badge styling."""
    if not display_name:
        return "other"
    low = display_name.lower()
    slug = low.rsplit("/", 1)[-1]
    for family in ("deepseek", "grok"):
        if slug.startswith(family):
            return family
    if "claude" in low or "opus" in low or "sonnet" in low or "haiku" in low or "fable" in low:
        return "claude-code"
    if "gpt" in low or "codex" in low or low.startswith(("o3", "o4")):
        return "codex"
    if "gemini" in low:
        return "antigravity"
    for prefix, _ in MODEL_BRANDS:
        if prefix in low:
            return "mistral" if prefix in ("devstral", "codestral") else prefix
    return "cursor" if "cursor" in low or "composer" in low else "other"


def estimate_cost_usd(raw_model, tok_in, tok_out, tok_cache_write=0, tok_cache_read=0):
    """Compute API-equivalent USD value from token counts."""
    if not isinstance(raw_model, str) or not raw_model:
        return 0.0
    s = raw_model.strip().lower().rsplit("/", 1)[-1]
    if s.endswith(":free"):
        return 0.0
    if s.startswith(("deepseek-", "grok-")):
        s = re.sub(r"-20\d{6}$", "", s)
        s = _MODEL_ALIASES.get(s, s)
        # No public SKU for bare DeepSeek V4, or for arbitrary/distilled variants.
        if s not in EXACT_PRICE_MODELS:
            return 0.0
    rates = None
    for pat, r in PRICE_PATTERNS:
        # Catalog snapshots added for open-weight/routed models name a specific SKU.
        # Keep variants with different prices (for example Coder Flash) separate.
        if s == pat or (pat not in EXACT_PRICE_MODELS and pat in s):
            rates = r
            break
    if rates is None:
        return 0.0
    p_in, p_out, p_cw, p_cr = rates
    return (
        (tok_in * p_in + tok_out * p_out + tok_cache_write * p_cw + tok_cache_read * p_cr)
        / 1_000_000.0
    )


def categorize_tool(tool_name):
    """Map any harness tool name into one of 5 behavioral categories for Model Roles."""
    if not tool_name or not isinstance(tool_name, str):
        return "other"
    n = tool_name.lower()
    if n in ("task", "new_task", "newtask"):
        return "orchestrate"
    if n in ("str_replace_editor", "apply_diff", "applydiff", "insertcontent"):
        return "edit"
    if n in ("listfiles", "list_files", "codebase_search", "listcodedefinitionnames"):
        return "read"
    # Orchestration / subagents / delegation / thread management
    if any(k in n for k in (
        "agent", "subagent", "delegate", "swarm", "spawn", "thread", "send_message",
        "wait_agent", "list_agents", "orchestrat", "skill", "workflow", "schedule",
        "task_status", "manage_task", "update_steps", "todowrite", "todo",
    )):
        return "orchestrate"
    # Shell / terminal execution
    if any(k in n for k in (
        "bash", "exec", "run_command", "shell", "terminal", "command", "computer", "powershell",
    )):
        return "shell"
    # Code editing / file writing
    if any(k in n for k in (
        "edit", "write", "replace", "patch", "notebook", "create_file", "apply_patch", "multiedit",
    )):
        return "edit"
    # Web / browser / external research
    if any(k in n for k in (
        "web", "search_web", "fetch", "url", "browser", "preview_", "curl", "http",
    )):
        return "web"
    # Reading / code search / inspection
    if any(k in n for k in (
        "read", "view", "grep", "glob", "find", "list_dir", "ls", "search", "inspect", "outline", "toolsearch",
    )):
        return "read"
    return "other"


def is_subagent_tool(tool_name):
    """True when a tool call spawns or delegates to a subagent."""
    if not isinstance(tool_name, str):
        return False
    n = tool_name.lower()
    return n in ("agent", "task", "new_task", "newtask", "spawn_agent", "spawn_subagent", "invoke_subagent") or "delegate_task" in n or "swarm" in n


def categorize_codex_exec(raw_args):
    """Classify Codex's unified JS/shell `exec` tool call by what it actually invokes."""
    if not raw_args or not isinstance(raw_args, str):
        return "shell"
    s = raw_args.lower()
    if any(k in s for k in ("spawn_agent", "delegate_task", "t3_thread_", "send_message")):
        return "orchestrate"
    if any(k in s for k in ("apply_patch", "write_file", "edit_file", "writefilesync", "replace_file", "fs.write", "sed -i", "cat <<")):
        return "edit"
    if any(k in s for k in ("web_search", "search_web", "fetch(", "curl ")):
        return "web"
    if any(k in s for k in ("read_file", "readfilesync", "glob", "rg ", "grep ", "find ", "ls ", "cat ", "head ", "tail ", "view_file")):
        return "read"
    return "shell"
