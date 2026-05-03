"""
trackb/agent/llm_reasoner_b.py
--------------------------------
LLM Reasoner pour Track B.

Charge les skills .md depuis skills/ et les injecte dans le prompt
pour guider Qwen sur le raisonnement reseau specifique a chaque type de question.

Deux usages :
  1. Fault analysis (appelé par FaultSolver)
     -> skill_fault.md + skill_vendor.md + etat reseau collecte
  2. Raisonnement general (PATH/TOPO ambigus)
     -> skill approprie + donnees CLI

Pattern : classe stateless avec methodes callable.
"""

from __future__ import annotations

import functools
import time
from pathlib import Path
from typing import Callable

import httpx
from openai import APIError, APITimeoutError, OpenAI, RateLimitError

from agent.steps.tb_s1_parser import TaskType
from utils.logger import get_logger


log = get_logger(__name__)


SKILLS_DIR = Path(__file__).parent.parent / "skills"

_SKILL_MAP: dict[TaskType, str] = {
    TaskType.TOPOLOGY: "skill_topo.md",
    TaskType.PATH:     "skill_path.md",
    TaskType.FAULT:    "skill_fault.md",
    TaskType.UNKNOWN:  "skill_fault.md",
}

_MAX_RETRIES  = 3
_RETRY_DELAYS = (2.0, 4.0)
_RETRYABLE    = (APITimeoutError, APIError)

# ── Skill loading — eager, one-shot at import time

def _load_all_skills() -> dict[str, str]:
    if not SKILLS_DIR.exists():
        log.warning("Skills directory not found: %s", SKILLS_DIR)
        return {}
    cache: dict[str, str] = {}
    for path in sorted(SKILLS_DIR.glob("*.md")):
        try:
            cache[path.name] = path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("Cannot read skill file %s: %s", path.name, exc)
    for subdir in sorted(SKILLS_DIR.iterdir()):
        if subdir.is_dir():
            skill_file = subdir / "SKILL.md"
            if skill_file.exists():
                try:
                    cache[f"{subdir.name}/SKILL.md"] = skill_file.read_text(encoding="utf-8")
                except OSError as exc:
                    log.warning("Cannot read skill file %s: %s", skill_file.name, exc)
    log.debug("Loaded %d skill files: %s", len(cache), sorted(cache))
    return cache


_SKILLS_CACHE: dict[str, str] = _load_all_skills()


def _get_skill(filename: str) -> str:
    content = _SKILLS_CACHE.get(filename, "")
    if not content:
        log.warning("Skill '%s' not found or empty in cache", filename)
    return content


@functools.lru_cache(maxsize=4)
def _load_skills_for_task(task_type: TaskType) -> str:
    parts: list[str] = []
    vendor = _get_skill("skill_vendor.md")
    if vendor:
        parts.append(vendor)
    specific = _get_skill(_SKILL_MAP[task_type])
    if specific:
        parts.append(specific)
    return "\n\n---\n\n".join(parts)


def _truncate_at_boundary(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    window   = text[:max_chars]
    boundary = window.rfind("\n===")
    if boundary > max_chars // 2:
        return window[:boundary]
    return window


SYSTEM_PROMPT_B = (
    "You are an expert network operations engineer (NOC). "
    "You analyze network CLI outputs to troubleshoot IP network issues. "
    "Follow the reasoning steps provided in the skills documentation exactly. "
    "Output ONLY the answer in the required format — no explanation, no preamble."
)

_FAULT_PROMPT = """\
{skills}

---

## Collected network state
{network_state}

## Task
{question}

## Instructions
Using the fault reasoning steps in the skills documentation above:
1. Check for admin-down interfaces -> report as shutdown faults
2. Check routing tables for missing/incorrect routes
3. Check OSPF/BGP neighbor state
4. Output ONLY fault lines in format: node;port-or-destination;fault-reason
5. Use EXACTLY the fault-reason strings from the skill — no variations

Output:"""


class LLMReasonerB:
    def __init__(
        self,
        base_url:    str   = "https://o94tp4ncqvr1ra-8000.proxy.runpod.net/v1/",
        api_key:     str   = "dummy",
        model:       str   = "Qwen/Qwen3.5-35B-A3B-GPTQ-Int4",
        max_tokens:  int   = 512,
        temperature: float = 0.1,
        timeout:     float = 120.0,
        verify_tls:  bool  = False,
    ) -> None:
        self._model       = model
        self._max_tokens  = max_tokens
        self._temperature = temperature
        self._base_url    = base_url
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            http_client=httpx.Client(verify=verify_tls, timeout=timeout),
        )
        log.info("LLMReasonerB initialized — base_url=%s, model=%s", base_url, model)
        self._test_connection()

    def _test_connection(self) -> None:
        try:
            log.info("Testing LLM connection to %s...", self._base_url)
            resp = self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": "Hi"}],
                max_tokens=5,
            )
            log.info("LLM connection OK — model=%s available", self._model)
        except Exception as exc:
            log.error("LLM connection FAILED: %s", exc)

    def as_callable(self) -> Callable[[str, str], str]:
        def _wrapped(network_state: str, question: str) -> str:
            prompt = _FAULT_PROMPT.format(
                skills=_load_skills_for_task(TaskType.FAULT),
                network_state=_truncate_at_boundary(network_state, 6000),
                question=question[:500],
            )
            return self._call(prompt)
        return _wrapped

    def _call(self, user_prompt: str) -> str:
        log.info("LLM call starting — model=%s, prompt_len=%d", self._model, len(user_prompt))
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT_B},
            {"role": "user",   "content": user_prompt},
        ]

        for attempt in range(_MAX_RETRIES):
            try:
                resp = self._client.chat.completions.create(
                    model=self._model,
                    messages=messages,
                    max_tokens=self._max_tokens,
                    temperature=self._temperature,
                )
                raw = (getattr(resp.choices[0].message, "content", "") or "").strip()
                log.info("LLM call succeeded — response_len=%d", len(raw))
                tag = "</think>"
                if tag in raw:
                    return raw.split(tag)[-1].strip()
                return raw

            except RateLimitError:
                log.warning("LLM rate limit reached — aborting")
                break

            except _RETRYABLE as exc:
                if attempt < _MAX_RETRIES - 1:
                    delay = _RETRY_DELAYS[attempt]
                    log.warning(
                        "LLM transient error (%s) on attempt %d — retrying in %.1fs",
                        type(exc).__name__, attempt + 1, delay,
                    )
                    time.sleep(delay)
                else:
                    log.error(
                        "LLM call failed after %d attempts — last error: %s",
                        _MAX_RETRIES, exc,
                    )
                    break

            except Exception as exc:
                log.exception("Unexpected LLM error: %s", exc)
                break

        log.warning("LLM call failed — returning empty string")
        return ""
