"""
main.py
-------
Point d'entrée unique du projet.

Requis par Phase 3 : le zip final doit contenir main.py qui lit test.json
et produit results/result.csv + les traces associées.

Usage :
    python main.py                          # Phase 1/2 : test.json par défaut
    python main.py --split train            # Pour tester sur le train set
    python main.py --max-samples 10         # Debug sur 10 scénarios
    python main.py --server-url http://...  # Serveur distant

Variables d'environnement (ou .env) :
    SERVER_URL      URL du Agent Tool Server
    LLM_BASE_URL    URL de l'API LLM (vLLM local)
    API_KEY         Clé d'auth
    LOG_JSON        true/false (défaut: true)
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
from pathlib import Path

from config.settings import settings
random.seed(settings.seed)

from agent.pipeline import Pipeline
from agent.pipeline_trackb import TrackBPipeline
from utils.csv_writer import CsvWriter
from utils.logger import get_logger

logger = get_logger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Telco Troubleshooting Agent — Track A",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--track",
        default="A",
        choices=["A", "B", "both"],
        help="Track à exécuter (A, B, ou both)",
    )
    parser.add_argument(
        "--split",
        default=settings.data_split,
        choices=["test", "train"],
        help="Fichier de données à utiliser",
    )
    parser.add_argument(
        "--max-samples",
        type=int,
        default=None,
        help="Limite le nombre de scénarios (debug)",
    )
    parser.add_argument(
        "--server-url",
        default=settings.server_url,
        help="URL du Agent Tool Server",
    )
    parser.add_argument(
        "--llm-url",
        default=settings.llm_base_url,
        help="URL de l'API LLM compatible OpenAI",
    )
    parser.add_argument(
        "--no-json-logs",
        action="store_true",
        help="Logs texte lisibles (désactive JSON)",
    )
    return parser.parse_args()


async def main() -> int:
    """
    Point d'entrée principal.
    Retourne 0 si succès, 1 si erreur critique.
    """
    args = parse_args()

    # Appliquer les overrides CLI sur le settings singleton
    settings.data_split  = args.split
    settings.server_url  = args.server_url
    settings.llm_base_url = args.llm_url
    if args.no_json_logs:
        settings.log_json = False

    # Créer le répertoire results/ si absent
    settings.result_csv_path.parent.mkdir(parents=True, exist_ok=True)
    settings.traces_dir.mkdir(parents=True, exist_ok=True)

    logger.info(
        "agent starting",
        extra={
            "split":       settings.data_split,
            "server_url":  settings.server_url,
            "llm_model":   settings.llm_model,
            "max_samples": args.max_samples,
            "seed":        settings.seed,
        },
    )

  
    if not settings.test_json_path.exists():
        logger.error(f"Fichier introuvable: {settings.test_json_path}")
        return 1

    # Track B — pipeline séparé, résultats mis en cache pour le CSV
    trackb_answers: dict[str, str] = {}
    if getattr(args, 'track', 'A') in ('B', 'both'):
        import os
        tb_test = Path(settings.test_json_path).parent.parent / "Track B" / "data" / "phase_1" / "test.json"
        if tb_test.exists():
            tb_pipeline = TrackBPipeline(server_url=settings.server_url)
            tb_results  = tb_pipeline.run_all(tb_test, max_samples=args.max_samples)
            trackb_answers = {r["scenario_id"]: r["answer"] for r in tb_results}
            logger.info("track_b done", extra={"answered": len(trackb_answers)})

    pipeline = Pipeline()

    try:
        answers = await pipeline.run_all(
            test_path=settings.test_json_path,
            max_samples=args.max_samples,
        )
    except KeyboardInterrupt:
        logger.warning("interruption clavier — écriture partielle du CSV")
        return 1
    except Exception as exc:
        logger.error(f"pipeline error critique: {exc}", exc_info=True)
        return 1

    with CsvWriter() as writer:
        writer.write_all(answers)
        summary = writer.summary(answers)

    logger.info("run complete", extra=summary)

    # Affichage console lisible
    print(f"\n{'='*50}")
    print(f"  Résultats écrits dans : {settings.result_csv_path}")
    print(f"  Total   : {summary.get('total', 0)}")
    print(f"  Succès  : {summary.get('success', 0)}")
    print(f"  Erreurs : {summary.get('errors', 0)}")
    print(f"  Rule engine : {summary.get('rule_engine', 0)} questions")
    print(f"  LLM         : {summary.get('llm', 0)} questions")
    print(f"  Temps moyen : {summary.get('avg_elapsed_s', 0)}s/question")
    print(f"  Temps max   : {summary.get('max_elapsed_s', 0)}s")
    print(f"{'='*50}\n")

    return 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
