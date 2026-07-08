"""Agent invocation — the bridge between the orchestrator (plain Python)
and the Claude Code subagents (.claude/agents/*.md).

How an agent runs:

1. Read its .md file; split YAML frontmatter from the prompt body.
2. Spawn ``claude -p`` (headless mode) with:

   ``--append-system-prompt <body>``
       the agent's instructions
   ``--allowedTools <frontmatter list>``
       tool scoping enforced by the CLI harness, not by prompt hope — a
       triage agent calling Edit gets DENIED in non-interactive mode
   ``--max-turns <cap>``
       a runaway agent halts the pipeline instead of looping forever

3. Write the task (the upstream JSON document + instructions) to stdin.
4. Take the LAST ```json fenced block of stdout — every agent's contract is
   "end with exactly one JSON block" — and json.loads it.

The caller (pipeline.py) then validates that value against the expected
pydantic model, so a malformed agent response is rejected at the handoff.

``AgentInvoker`` (any ``(agent_name, task) -> parsed json`` callable) is the
seam for testing: pipeline tests inject a fake and never spawn a real model.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

AgentInvoker = Callable[[str, str], Any]

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.DOTALL)
_JSON_BLOCK_RE = re.compile(r"```json\s*(.*?)```", re.DOTALL)


@dataclass(frozen=True)
class AgentDef:
    name: str
    tools: list[str]
    system_prompt: str


def load_agent_def(file: Path) -> AgentDef:
    raw = file.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        raise ValueError(f"agent file has no frontmatter: {file}")
    frontmatter, body = m.group(1), m.group(2)
    name_m = re.search(r"^name:\s*(.+)$", frontmatter, re.MULTILINE)
    tools_m = re.search(r"^tools:\s*(.+)$", frontmatter, re.MULTILINE)
    if not name_m or not tools_m:
        raise ValueError(f"agent frontmatter needs name + tools: {file}")
    return AgentDef(
        name=name_m.group(1).strip(),
        tools=[t.strip() for t in tools_m.group(1).split(",")],
        system_prompt=body.strip(),
    )


def extract_json_block(text: str) -> Any:
    blocks = _JSON_BLOCK_RE.findall(text)
    if not blocks:
        raise ValueError(
            f"agent produced no ```json block; output tail:\n{text[-800:]}"
        )
    return json.loads(blocks[-1])


def create_claude_invoker(
    agents_dir: Path,
    cwd: Path,
    max_turns: int = 80,
) -> AgentInvoker:
    """Real invoker: spawns the ``claude`` CLI in ``cwd`` (the TARGET repo
    root, so the engineering agent edits real project code)."""

    def invoke(agent_name: str, task: str) -> Any:
        agent = load_agent_def(agents_dir / f"{agent_name}.md")
        cmd = [
            "claude",
            "-p",  # headless: run one task, print the result, exit
            "--append-system-prompt", agent.system_prompt,
            "--allowedTools", ",".join(agent.tools),
            "--max-turns", str(max_turns),
        ]
        proc = subprocess.run(
            cmd, input=task, cwd=cwd, capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"{agent_name} (claude) exited {proc.returncode}: "
                f"{proc.stderr[-800:]}"
            )
        return extract_json_block(proc.stdout)

    return invoke
