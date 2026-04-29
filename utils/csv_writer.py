#!/usr/bin/env python
# -*-coding:utf-8 -*-


"""
utils/csv_writer.py
--------------------
Écriture du result.csv et des traces JSON de Phase 2/3.

Responsabilités :
- Créer les répertoires si absents
- Écrire result.csv avec les colonnes exactes attendues par Zindi
- Sauvegarder les traces JSON par scénario (requis Phase 2)
- Écriture incrémentale (au fil de l'eau, pas en une fois à la fin)

Pattern : classe CsvWriter stateful (garde le writer ouvert).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from agents.models.answer import AgentAnswer
from config.settings import settings
from utils.logger import get_logger

logger = get_logger(__name__)

# Colonnes exactes attendues par Zindi
CSV_FIELDNAMES = ["ID", "Track A", "Track B"]


class CsvWriter:
    """
    Écrit les réponses dans result.csv et les traces dans traces/.

    Usage :
        with CsvWriter() as writer:
            for answer in answers:
                writer.write(answer)
    """

    def __init__(
        self,
        result_path: Path | None = None,
        traces_dir:  Path | None = None,
    ):
        self._result_path = result_path or settings.result_csv_path
        self._traces_dir  = traces_dir  or settings.traces_dir
        self._file  = None
        self._writer = None
        self._count  = 0

    def __enter__(self) -> "CsvWriter":
        # Créer les répertoires si absents
        self._result_path.parent.mkdir(parents=True, exist_ok=True)
        self._traces_dir.mkdir(parents=True, exist_ok=True)

        self._file = open(self._result_path, "w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._file, fieldnames=CSV_FIELDNAMES)
        self._writer.writeheader()

        logger.info("csv writer open", extra={"path": str(self._result_path)})
        return self

    def __exit__(self, *_) -> None:
        if self._file:
            self._file.close()
            self._file = None
            self._writer = None
        logger.info(
            "csv writer closed",
            extra={"written": self._count, "path": str(self._result_path)},
        )


    def write(self, answer: AgentAnswer) -> None:
        """
        Écrit une ligne dans result.csv et sauvegarde la trace JSON.
        Flush immédiat pour éviter la perte en cas d'interruption.
        """
        if self._writer is None:
            raise RuntimeError("CsvWriter non initialisé — utiliser dans 'with'")

        # Ligne CSV
        row = answer.to_csv_row()
        self._writer.writerow(row)
        self._file.flush()
        self._count += 1

        # Trace JSON
        self._write_trace(answer)

        logger.debug(
            "row written",
            extra={
                "scenario_id": answer.scenario_id,
                "answer":      answer.track_a_answer,
                "n":           self._count,
            },
        )

    def write_all(self, answers: list[AgentAnswer]) -> None:
        """Écrit toutes les réponses d'un coup."""
        for answer in answers:
            self.write(answer)


    def _write_trace(self, answer: AgentAnswer) -> None:
        """Sauvegarde la trace complète d'un scénario en JSON."""
        trace_path = self._traces_dir / f"trace_{answer.scenario_id}.json"
        try:
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump(answer.to_trace(), f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(
                f"trace write error: {exc}",
                extra={"scenario_id": answer.scenario_id},
            )

    def summary(self, answers: list[AgentAnswer]) -> dict:
        """Retourne un résumé statistique pour le logging final."""
        if not answers:
            return {}

        from agents.models.answer import AnswerSource
        success  = [a for a in answers if a.success]
        rule_eng = [a for a in answers if a.source == AnswerSource.RULE_ENGINE]
        llm      = [a for a in answers if a.source == AnswerSource.LLM]
        errors   = [a for a in answers if not a.success]
        times    = [a.elapsed_seconds for a in answers if a.elapsed_seconds > 0]

        return {
            "total":           len(answers),
            "success":         len(success),
            "errors":          len(errors),
            "rule_engine":     len(rule_eng),
            "llm":             len(llm),
            "avg_elapsed_s":   round(sum(times) / len(times), 1) if times else 0,
            "max_elapsed_s":   round(max(times), 1) if times else 0,
            "result_path":     str(self._result_path),
        }
