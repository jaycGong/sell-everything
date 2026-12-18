"""Self-healing build loop — the factory's key innovation.

When a build step fails, the healer:
  1. Captures the last N lines of stderr + the failed command.
  2. Sends them to an LLM ("DevOps expert") prompted to output ONE fix command.
  3. Executes the fix, then retries the original step.
  4. Repeats up to MAX_HEAL_RETRIES times.
"""
from __future__ import annotations

import logging

from config.settings import settings
from empire.common import llm

log = logging.getLogger("empire.factory.healer")

HEALER_PROMPT = """You are a DevOps expert. A build command failed. \
Analyze the error and provide a SINGLE shell command to fix it \
(e.g. install a missing library, pin a version, set an env var, modify a file).

Context:
  Failed command: {cmd}
  Working dir: {cwd}
  Error output (last 20 lines):
  {stderr}

Respond with ONLY the fix command on a single line. No explanation, no markdown. \
If the error is unfixable with a command, respond with: GIVEUP"""


async def suggest_fix(failed_cmd: str, stderr: str, cwd: str = "/build") -> str | None:
    """Ask the LLM for a fix command. Returns the command or None if it gives up."""
    prompt = HEALER_PROMPT.format(
        cmd=failed_cmd[:500],
        cwd=cwd,
        stderr=stderr[-2000:],
    )
    raw = await llm.chat(
        messages=[
            {"role": "system", "content": "You are a concise DevOps fix generator."},
            {"role": "user", "content": prompt},
        ],
        model=settings.llm_strong_model,
        temperature=0.2,
        max_tokens=300,
    )
    raw = raw.strip()
    if not raw or raw.upper().startswith("GIVEUP"):
        return None
    # Strip markdown code fences if present
    if raw.startswith("```"):
        raw = raw.strip("`").split("\n", 1)[-1].strip()
    return raw
