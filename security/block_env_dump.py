#!/usr/bin/env python3
"""PreToolUse guard: block shell commands that would print the whole environment
(and with it every API key) into the session transcript. Added Oct 14 2026 after an
`export $(true)` call dumped all gateway secrets into a log."""
import json, re, sys

try:
    payload = json.load(sys.stdin)
except Exception:
    sys.exit(0)

cmd = (payload.get("tool_input") or {}).get("command") or ""
if not isinstance(cmd, str) or not cmd:
    sys.exit(0)

# Ignore heredoc bodies and quoted string literals (docs/prose mentioning `env` are not commands)
code = re.sub(r"<<-?\s*['\"]?(\w+)['\"]?.*?\n.*?^\s*\1\s*$", "", cmd, flags=re.S | re.M)
code = re.sub(r"'[^']*'", "''", code)
code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code)

# Split into simple commands so `env FOO=1 node x` stays allowed but a bare `env` does not
segments = re.split(r"\|\||&&|[;|\n]|\$\(|`", code)
BARE = re.compile(r"^\s*(env|printenv|export|declare\s+-[a-zA-Z]*x[a-zA-Z]*|declare\s+-p|set|compgen\s+-[ve]|typeset\s+-x)\s*(\)|$)")
PATTERNS = [
    re.compile(r"\bexport\s+\$\("),          # export $(...) with empty result dumps env
    re.compile(r"/proc/(self|\d+|\$\w+)/environ"),
    re.compile(r"\bprintenv\b(?!\s+[A-Z_]*(PATH|HOME|USER|LANG|PWD|SHELL)\b)"),
]

hit = any(BARE.match(s) for s in segments) or any(p.search(code) for p in PATTERNS)
if hit:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Blocked: this command would print the full environment (API keys) into the session log. Reference single non-secret variables instead, and never echo secret values.",
        }
    }))
sys.exit(0)
