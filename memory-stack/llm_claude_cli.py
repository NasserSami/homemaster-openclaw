"""
Custom mem0ai LLM provider that delegates to the `claude` CLI.
Avoids direct Anthropic API calls — reuses Claude Code's existing auth.
"""
import os
import subprocess
from typing import Dict, List, Optional

from mem0.configs.llms.base import BaseLlmConfig
from mem0.llms.base import LLMBase

_WORKDIR = "/home/user/.cache/mem0-claude-cli"


class ClaudeCLIConfig(BaseLlmConfig):
    def __init__(self, model: str = "sonnet", **kwargs):
        super().__init__(model=model, **kwargs)


class ClaudeCLILLM(LLMBase):
    """Calls `claude -p <prompt>` as a subprocess for mem0 fact extraction/dedup."""

    def generate_response(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict]] = None,
        tool_choice: str = "auto",
        **kwargs,
    ) -> str:
        system = ""
        user_parts = []
        for m in messages:
            role = m.get("role", "")
            content = m.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    p.get("text", "") for p in content if isinstance(p, dict)
                )
            if role == "system":
                system = content
            else:
                user_parts.append(content)

        prompt = "\n\n".join(user_parts) or system
        if kwargs.get("response_format", {}).get("type") == "json_object":
            system += "\n\nRespond with a single valid JSON object only, no prose or code fences."
        claude_bin = os.environ.get("CLAUDE_BIN", "/home/user/.local/bin/claude")
        # Minimal context: own system prompt, no tools/MCP/settings/skills, no saved session.
        os.makedirs(_WORKDIR, exist_ok=True)
        result = subprocess.run(
            [claude_bin, "-p", prompt, "--output-format", "text",
             "--model", self.config.model or "haiku",
             "--system-prompt", system or "You are a precise assistant.",
             "--tools", "", "--strict-mcp-config", "--setting-sources", "",
             "--disable-slash-commands", "--no-session-persistence"],
            capture_output=True, text=True, timeout=90, cwd=_WORKDIR,
        )
        if result.returncode != 0:
            raise RuntimeError(f"claude CLI failed: {result.stderr[:300]}")
        return result.stdout.strip()
