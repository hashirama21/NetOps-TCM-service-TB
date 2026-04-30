"""
trackb/agent/llm_reasoner_b.py
--------------------------------
LLM Reasoner pour Track B.

Charge les skills .md depuis skills/ et les injecte dans le prompt
pour guider Qwen sur le raisonnement réseau spécifique à chaque type de question.

Deux usages :
  1. Fault analysis (appelé par FaultSolver)
     → skill_fault.md + skill_vendor.md + état réseau collecté
  2. Raisonnement général (PATH/TOPO ambigus)
     → skill approprié + données CLI

Pattern : classe stateless avec méthodes callable.
"""

from __future__ import annotations

import functools
import logging
import time
from pathlib import Path
from typing import Callable

import httpx
from openai import APIError, APITimeoutError, OpenAI, RateLimitError

from agent.steps.tb_s1_parser import TaskType


log = logging.getLogger(__name__)

# 

SKILLS_DIR = Path(__file__).parent.parent / "skills"

_SKILL_MAP: dict[TaskType, str] = {
    TaskType.TOPOLOGY: "skill_topo.md",
    TaskType.PATH:     "skill_path.md",
    TaskType.FAULT:    "skill_fault.md",
    TaskType.UNKNOWN:  "skill_fault.md",
}

_MAX_RETRIES  = 3
_RETRY_DELAYS = (2.0, 4.0)                  # wait before attempt 2 and 3
_RETRYABLE    = (APITimeoutError, APIError)  # transient errors worth retrying

# ── Skill loading — eager, one-shot at import time 

def _load_all_skills() -> dict[str, str]:
    """
    Scan SKILLS_DIR and read every .md file into memory at module import time.
    Also scans subdirectories for SKILL.md files.
    All subsequent access is a pure dict lookup — zero I/O during inference.
    """
    if not SKILLS_DIR.exists():
        log.warning("Skills directory not found: %s", SKILLS_DIR)
        return {}
    cache: dict[str, str] = {}
    # Root level .md files
    for path in sorted(SKILLS_DIR.glob("*.md")):
        try:
            cache[path.name] = path.read_text(encoding="utf-8")
        except OSError as exc:
            log.warning("Cannot read skill file %s: %s", path.name, exc)
    # Subdirectory SKILL.md files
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
    """In-memory lookup — no I/O after module load."""
    content = _SKILLS_CACHE.get(filename, "")
    if not content:
        log.warning("Skill '%s' not found or empty in cache", filename)
    return content


@functools.lru_cache(maxsize=4)
def _load_skills_for_task(task_type: TaskType) -> str:
    """Concatenate relevant skills for a task type (result cached after first call)."""
    parts: list[str] = []
    vendor = _get_skill("skill_vendor.md")
    if vendor:
        parts.append(vendor)
    specific = _get_skill(_SKILL_MAP[task_type])
    if specific:
        parts.append(specific)
    return "\n\n---\n\n".join(parts)


def _truncate_at_boundary(text: str, max_chars: int) -> str:
    """
    Truncate text at a natural section boundary (=== device header) to avoid
    cutting a CLI output block mid-entry. Falls back to a hard character cut.
    """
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
1. Check for admin-down interfaces → report as shutdown faults
2. Check routing tables for missing/incorrect routes
3. Check OSPF/BGP neighbor state
4. Output ONLY fault lines in format: node;port-or-destination;fault-reason
5. Use EXACTLY the fault-reason strings from the skill — no variations

Output:"""

_GENERAL_PROMPT = """\
{skills}

---

## Collected network state
{network_state}

## Task
{question}

## Instructions
Follow the reasoning steps in the skill above.
Output ONLY the answer in the required format.

Output:"""


class LLMReasonerB:
    """
    LLM Reasoner for Track B — injects skill .md files into every LLM prompt.

    Interface for FaultSolver:
        reasoner = LLMReasonerB(base_url="https://ldbxpqcdcjzxl2-8000.proxy.runpod.net/v1")
        llm_fn   = reasoner.as_callable()   # Callable[[str, str], str]
        solver   = FaultSolver(llm_reasoner=llm_fn)
    """

    def __init__(
        self,
        base_url:    str   = "https://ldbxpqcdcjzxl2-8000.proxy.runpod.net/v1",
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
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            http_client=httpx.Client(verify=verify_tls, timeout=timeout),
        )

    def analyze_fault(self, network_state: str, question: str) -> str:
        """
        Analyse l'état réseau et identifie les pannes.
        Retourne les lignes de panne au format Track B.
        """
        skills = _load_skills_for_task(TaskType.FAULT)
        prompt = _FAULT_PROMPT.format(
            skills=skills,
            network_state=_truncate_at_boundary(network_state, 3000),
            question=question[:500],
        )
        return self._call(prompt)

    def analyze_general(
        self,
        network_state: str,
        question:      str,
        task_type:     TaskType = TaskType.UNKNOWN,
    ) -> str:
        """Raisonnement général pour les cas PATH/TOPO complexes."""
        skills = _load_skills_for_task(task_type)
        prompt = _GENERAL_PROMPT.format(
            skills=skills,
            network_state=_truncate_at_boundary(network_state, 3000),
            question=question[:500],
        )
        return self._call(prompt)

    def as_callable(self) -> Callable[[str, str], str]:
        """
        Retourne Callable[[network_state, question], str] pour FaultSolver.

        Les skills sont injectés par ce reasoner — l'appelant passe uniquement
        les données brutes (network_state, question), pas un prompt déjà construit.
        """
        def _wrapped(network_state: str, question: str) -> str:
            return self.analyze_fault(network_state, question)
        return _wrapped
    

    def _call(self, user_prompt: str) -> str:
        """Call LLM with exponential backoff on transient errors. Returns '' on failure."""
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
                # Qwen3.5 reasoning models output thinking process then final answer
                # Extract the final answer after the closing tag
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

        return ""
