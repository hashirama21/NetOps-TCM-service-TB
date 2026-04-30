#!/usr/bin/env python
"""
scripts/evaluate.py
--------------------
Evalue le pipeline Track B sur un jeu de test local.

Metriques :
  - Nombre de reponses produites
  - Taux de reponses non-vides
  - Distribution par type de tache (TOPO/PATH/FAULT)

Usage :
    python scripts/evaluate.py --test-json data/phase_1/test.json
    python scripts/evaluate.py --test-json data/phase_1/test.json --max-samples 10
    python scripts/evaluate.py --test-json data/phase_1/test.json --server-url http://...

Note : Ce script requiert que le server.py soit en cours d'execution
et que le LLM soit accessible si des questions FAULT sont presentes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.pipeline_trackb import TrackBPipeline
from agent.steps.tb_s1_parser import QuestionParser


def evaluate_trackb(
    test_path:   Path,
    server_url:  str = "http://localhost:7860",
    llm_url:     str = "http://localhost:8000/v1",
    max_samples: int | None = None,
) -> dict:
    """
    Evaluation offline du pipeline Track B.

    Retourne un dictionnaire de statistiques sur les reponses produites.
    """
    with open(test_path, encoding="utf-8") as f:
        scenarios = json.load(f)

    if max_samples:
        scenarios = scenarios[:max_samples]

    parser = QuestionParser()

    pipeline = TrackBPipeline(
        server_url=server_url,
        llm_base_url=llm_url,
    )

    results = []
    task_types = Counter()
    errors_by_type = defaultdict(list)
    total_elapsed = 0.0
    non_empty = 0

    for i, scenario in enumerate(scenarios):
        sid = scenario.get("scenario_id", f"unknown_{i}")
        q_num = scenario.get("task", {}).get("id", i + 1)

        try:
            parsed = parser.run(scenario)
            task_types[parsed.task_type.value] += 1

            t0 = time.time()
            answer = pipeline.run_one(scenario, q_num=q_num)
            elapsed = time.time() - t0
            total_elapsed += elapsed

            if answer:
                non_empty += 1

            results.append({
                "scenario_id": sid,
                "task_type": parsed.task_type.value,
                "answer": answer,
                "elapsed_s": round(elapsed, 1),
            })
        except Exception as e:
            errors_by_type[parsed.task_type.value if 'parsed' in dir() else "unknown"].append({
                "scenario_id": sid,
                "error": str(e),
            })

    pipeline.close()

    n = len(results)
    return {
        "n_evaluated":   n,
        "non_empty":     non_empty,
        "empty":         n - non_empty,
        "non_empty_pct": round(non_empty / n * 100, 1) if n else 0,
        "task_types":    dict(task_types),
        "avg_elapsed_s": round(total_elapsed / n, 1) if n else 0,
        "errors_by_type": {k: len(v) for k, v in errors_by_type.items()},
        "detailed_results": results,
        "errors": errors_by_type,
    }


def print_report(results: dict) -> None:
    print()
    print("=" * 55)
    print("  Track B — Evaluation")
    print("=" * 55)
    print(f"  Scenarios evalues   : {results['n_evaluated']}")
    print(f"  Reponses produites  : {results['non_empty']} ({results['non_empty_pct']}%)")
    print(f"  Reponses vides      : {results['empty']}")
    print(f"  Temps moyen/scenario: {results['avg_elapsed_s']}s")
    print()
    print("  Distribution par type :")
    for task_type, count in results["task_types"].items():
        print(f"    {task_type:12s} : {count}")
    print()
    if results["errors_by_type"]:
        print("  Erreurs par type :")
        for task_type, count in results["errors_by_type"].items():
            print(f"    {task_type:12s} : {count}")
    print("=" * 55)
    print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluation Track B")
    parser.add_argument(
        "--test-json", type=Path,
        default=ROOT / "data" / "phase_1" / "test.json",
    )
    parser.add_argument("--server-url", type=str, default="http://localhost:7860")
    parser.add_argument("--llm-url", type=str, default="http://localhost:8000/v1")
    parser.add_argument("--max-samples", type=int, default=None)
    args = parser.parse_args()

    test_path = args.test_json
    if not test_path.exists():
        print(f"ERROR: test.json non trouve ({test_path})")
        sys.exit(1)

    results = evaluate_trackb(
        test_path=test_path,
        server_url=args.server_url,
        llm_url=args.llm_url,
        max_samples=args.max_samples,
    )
    print_report(results)
