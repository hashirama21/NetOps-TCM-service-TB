"""
trackb/agent/pipeline_py
---------------------------------
Pipeline Track B — orchestre les 6 etapes.

Flow complet :
  test.json  →  S1 Parser  →  S2 Collector  →  S3 State Builder
             →  S4 Solver (TOPO/PATH/FAULT)  →  S5 Validator
             →  result.csv (colonne Track B)

Principes :
  - Une question qui echoue n'arrete pas les autres
  - Budget temps respecte (QuestionTimer reutilise de Track A)
  - Cache reinitialise entre chaque question
  - Vendor map persistant sur toute la session
  - LLM utilise uniquement pour FAULT quand necessaire
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from agent.steps.tb_s1_parser import ParsedQuestion, QuestionParser, TaskType
from agent.steps.tb_s2_collector import CollectedState, DataCollector
from agent.steps.tb_s3_state_builder import NetworkStateBuilder
from agent.steps.tb_s4a_topo_solver import TopoSolver
from agent.steps.tb_s4b_path_solver import PathSolver
from agent.steps.tb_s4c_fault_solver import FaultSolver
from agent.steps.tb_s5_validator import TrackBValidator
from agent.llm_reasoner_b import LLMReasonerB
from knowledge.vendor_map import DEVICE_VENDOR_MAP as KNOWN_VENDOR_MAP
from tools.cli_cache import CLICache
from tools.cli_client import CLIClient
from utils.logger import get_logger

logger = get_logger(__name__)


class TrackBPipeline:
    """
    Pipeline complet Track B.

    Usage :
        pipeline = TrackBPipeline(server_url="http://localhost:7860")
        answers = pipeline.run_all("data/test.json")
    """

    def __init__(
        self,
        server_url:   str = "http://localhost:7860",
        server_token: str = "",
        llm_base_url: str = "https://ldbxpqcdcjzxl2-8000.proxy.runpod.net/v1",
        llm_model:    str = "Qwen/Qwen3.5-35B-A3B-GPTQ-Int4",
        llm_max_tokens: int = 4096,
        llm_temperature: float = 0.1,
        max_calls_per_question: int = 30,
        llm_reasoner=None,
    ):
        self._client = CLIClient(
            base_url=server_url,
            token=server_token,
            timeout=30.0,
        )
        self._cache   = CLICache()
        self._max_calls = max_calls_per_question

        if llm_reasoner is None:
            _reasoner_b = LLMReasonerB(
                base_url=llm_base_url,
                api_key="dummy",
                model=llm_model,
                max_tokens=llm_max_tokens,
                temperature=llm_temperature,
            )
            llm_reasoner = _reasoner_b.as_callable()

        self._parser       = QuestionParser()
        self._builder      = NetworkStateBuilder()
        self._topo_solver  = TopoSolver()
        self._path_solver  = PathSolver()
        self._fault_solver = FaultSolver(llm_reasoner=llm_reasoner)
        self._validator    = TrackBValidator()

    def run_all(
        self,
        test_path:   Path | str,
        max_samples: int | None = None,
    ) -> list[dict[str, str]]:
        """
        Traite toutes les questions du test.json.

        Returns:
            Liste de dicts {"scenario_id": ..., "answer": ..., "elapsed_s": ...}
        """
        test_path = Path(test_path)
        try:
            with open(test_path, encoding="utf-8") as f:
                scenarios = json.load(f)
        except FileNotFoundError:
            logger.error("test.json not found: %s", test_path)
            return []
        except json.JSONDecodeError as exc:
            logger.error("Invalid JSON in test.json: %s", exc)
            return []

        if max_samples:
            scenarios = scenarios[:max_samples]

        results = []
        for i, scenario in enumerate(scenarios):
            sid    = scenario.get("scenario_id", f"unknown_{i}")
            q_num  = scenario.get("task", {}).get("id", i + 1)
            t0     = time.time()

            try:
                answer = self.run_one(scenario, q_num=q_num)
            except Exception as e:
                logger.error("Failed to process scenario %s: %s", sid, e, exc_info=True)
                answer = ""

            elapsed = round(time.time() - t0, 1)
            results.append({
                "scenario_id": sid,
                "answer":      answer,
                "elapsed_s":   elapsed,
            })

            self._cache.reset()

        return results

    def run_one(
        self,
        raw:   dict[str, Any],
        q_num: int = 1,
    ) -> str:
        """
        Traite une seule question.

        Returns:
            Reponse formatee Track B ou "" si echec.
        """
        parsed = self._parser.run(raw)

        if not parsed.seed_devices:
            return ""

        collector = DataCollector(
            client=self._client,
            cache=self._cache,
            max_calls=self._max_calls,
            vendor_map=KNOWN_VENDOR_MAP,
        )
        state = collector.run(parsed, q_num=q_num)

        if not state.known_devices():
            return ""

        graph = self._builder.run(state, parsed)

        raw_answer = self._dispatch_solver(graph, state, parsed)

        final = self._validator.run(raw_answer, parsed)

        logger.info(
            "question solved",
            extra={
                "scenario_id": parsed.scenario_id,
                "task_type": parsed.task_type.value,
                "cli_calls": state.calls_made,
                "devices_collected": len(state.known_devices()),
                "answer_len": len(final),
            },
        )

        return final

    def _dispatch_solver(
        self,
        graph:  Any,
        state:  CollectedState,
        parsed: ParsedQuestion,
    ) -> str:
        if parsed.task_type == TaskType.TOPOLOGY:
            return self._topo_solver.run(graph, parsed)
        elif parsed.task_type == TaskType.PATH:
            return self._path_solver.run(graph, parsed)
        elif parsed.task_type == TaskType.FAULT:
            return self._fault_solver.run(graph, state, parsed)
        else:
            path_ans = self._path_solver.run(graph, parsed)
            if path_ans:
                return path_ans
            return self._topo_solver.run(graph, parsed)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TrackBPipeline":
        return self

    def __exit__(self, *_) -> None:
        self.close()
