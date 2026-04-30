"""
main.py
-------
Point d'entree unique du projet.

Requis par Phase 3 : le zip final doit contenir main.py qui lit test.json
et produit results/result.csv + les traces associees.

Usage :
    python main.py                          # Phase 1/2 : test.json par defaut
    python main.py --track B                # Track B uniquement
    python main.py --split train            # Pour tester sur le train set
    python main.py --max-samples 10         # Debug sur 10 scenarios
    python main.py --server-url http://...  # Serveur distant

Variables d'environnement (ou .env) :
    SERVER_URL      URL du Agent Tool Server
    LLM_BASE_URL    URL de l'API LLM (vLLM local)
    API_KEY         Cle d'auth
    LOG_JSON        true/false (defaut: true)
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from config.settings import settings, ROOT_DIR
from agent.pipeline_trackb import TrackBPipeline
from utils.csv_writer import CsvWriter
from utils.logger import get_logger
from utils.timer import QuestionTimer

logger = get_logger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Telco Troubleshooting Agent — Track B",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--track",
        default="B",
        choices=["A", "B", "both"],
        help="Track a executer (A, B, ou both)",
    )
    parser.add_argument(
        "--split",
        default=settings.data_split,
        choices=["test", "train"],
        help="Fichier de donnees a utiliser",
    )
    parser.add_argument(
        "--max-samples",
        type=int,
        default=None,
        help="Limite le nombre de scenarios (debug)",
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
        "--tb-test-json",
        type=Path,
        default=None,
        help="Chemin explicite vers le test.json Track B",
    )
    parser.add_argument(
        "--no-json-logs",
        action="store_true",
        help="Logs texte lisibles (desactive JSON)",
    )
    return parser.parse_args()


def find_trackb_test_json(explicit: Path | None = None) -> Path | None:
    """Cherche le fichier test.json Track B."""
    if explicit and explicit.exists():
        return explicit

    search_paths = [
        settings.data_dir / f"{settings.data_split}.json",
        ROOT_DIR / "data" / "phase_1" / f"{settings.data_split}.json",
    ]

    for p in search_paths:
        if p.exists():
            return p

    fallback = Path("data/phase_1") / f"{settings.data_split}.json"
    if fallback.exists():
        return fallback

    return None


def main() -> int:
    """
    Point d'entree principal.
    Retourne 0 si succes, 1 si erreur critique.
    """
    args = parse_args()

    random.seed(settings.seed)

    settings.data_split   = args.split
    settings.server_url   = args.server_url
    settings.llm_base_url = args.llm_url
    if args.no_json_logs:
        settings.log_json = False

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

    trackb_test = find_trackb_test_json(args.tb_test_json)
    if trackb_test is None:
        logger.error("Fichier test.json introuvable")
        return 1

    logger.info(
        "using test.json",
        extra={"path": str(trackb_test)},
    )

    trackb_answers: dict[str, str] = {}
    elapsed_times: list[float] = []

    if args.track in ('B', 'both'):
        tb_pipeline = TrackBPipeline(
            server_url=settings.server_url,
            llm_base_url=settings.llm_base_url,
            llm_model=settings.llm_model,
        )
        try:
            with QuestionTimer(
                budget=settings.question_budget_seconds,
                on_budget_exceeded=lambda t: logger.warning(
                    "budget exceeded", extra={"elapsed_s": round(t, 1)}
                ),
            ) as timer:
                tb_results = tb_pipeline.run_all(
                    trackb_test, max_samples=args.max_samples
                )
                trackb_answers = {
                    r["scenario_id"]: r["answer"] for r in tb_results
                }
                elapsed_times = [
                    r.get("elapsed_s", 0) for r in tb_results
                ]
                logger.info(
                    "track_b done",
                    extra={
                        "answered": len(trackb_answers),
                        "total_elapsed_s": round(timer.elapsed(), 1),
                    },
                )
        except KeyboardInterrupt:
            logger.warning("interruption clavier — ecriture partielle du CSV")
        except Exception as exc:
            logger.error(
                "track_b pipeline error: %s", exc, exc_info=True
            )
        finally:
            tb_pipeline.close()

    if not trackb_answers and args.track != 'A':
        logger.warning("aucune reponse Track B produite")

    with CsvWriter() as writer:
        writer.write_track_b_answers(trackb_answers)
        summary = writer.summary(trackb_answers, elapsed_times)

    logger.info("run complete", extra=summary)

    print(f"\n{'='*50}")
    print(f"  Resultats ecrits dans : {settings.result_csv_path}")
    print(f"  Total   : {summary.get('total', 0)}")
    print(f"  Succes  : {summary.get('success', 0)}")
    print(f"  Erreurs : {summary.get('errors', 0)}")
    print(f"{'='*50}\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
