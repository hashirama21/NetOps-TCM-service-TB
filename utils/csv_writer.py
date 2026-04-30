#!/usr/bin/env python
# -*-coding:utf-8 -*-


"""
utils/csv_writer.py
--------------------
Ecriture du result.csv et des traces JSON de Phase 2/3.

Responsabilites :
- Creer les repertoires si absents
- Ecrire result.csv avec les colonnes exactes attendues par Zindi
- Sauvegarder les traces JSON par scenario (requis Phase 2)
- Ecriture incrementale (au fil de l'eau, pas en une fois a la fin)

Pattern : classe CsvWriter stateful (garde le writer ouvert).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from config.settings import settings
from utils.logger import get_logger

logger = get_logger(__name__)

CSV_FIELDNAMES = ["ID", "Track A", "Track B"]


class CsvWriter:
    """
    Ecrit les reponses dans result.csv et les traces dans traces/.

    Usage :
        with CsvWriter() as writer:
            for scenario_id, answer in answers.items():
                writer.write_row(scenario_id, answer)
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

    def write_row(
        self,
        scenario_id: str,
        track_a: str = "",
        track_b: str = "",
        trace: dict | None = None,
    ) -> None:
        """
        Ecrit une ligne dans result.csv et sauvegarde la trace JSON.
        Flush immediat pour eviter la perte en cas d'interruption.
        """
        if self._writer is None:
            raise RuntimeError("CsvWriter non initialise — utiliser dans 'with'")

        row = {"ID": scenario_id, "Track A": track_a, "Track B": track_b}
        self._writer.writerow(row)
        self._file.flush()
        self._count += 1

        if trace is not None:
            self._write_trace(scenario_id, trace)

        logger.debug(
            "row written",
            extra={"scenario_id": scenario_id, "n": self._count},
        )

    def write_all(self, answers: dict[str, dict[str, str]]) -> None:
        """
        Ecrit toutes les reponses d'un coup.

        Args:
            answers: {scenario_id: {"Track A": ..., "Track B": ...}}
        """
        for scenario_id, row in answers.items():
            self.write_row(
                scenario_id=scenario_id,
                track_a=row.get("Track A", ""),
                track_b=row.get("Track B", ""),
            )

    def write_track_b_answers(
        self,
        answers: dict[str, str],
        track_a_answers: dict[str, str] | None = None,
    ) -> None:
        """
        Ecrit les reponses Track B (et Track A si fourni) dans result.csv.

        Args:
            answers: {scenario_id: track_b_answer}
            track_a_answers: {scenario_id: track_a_answer}
        """
        track_a = track_a_answers or {}
        for scenario_id, tb_answer in answers.items():
            self.write_row(
                scenario_id=scenario_id,
                track_a=track_a.get(scenario_id, ""),
                track_b=tb_answer,
            )

    def _write_trace(self, scenario_id: str, trace: dict) -> None:
        """Sauvegarde la trace complete d'un scenario en JSON."""
        trace_path = self._traces_dir / f"trace_{scenario_id}.json"
        try:
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump(trace, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(
                f"trace write error: {exc}",
                extra={"scenario_id": scenario_id},
            )

    def summary(
        self,
        answers: dict[str, str],
        elapsed_times: list[float] | None = None,
    ) -> dict:
        """Retourne un resume statistique pour le logging final."""
        if not answers:
            return {}

        non_empty = [a for a in answers.values() if a]
        empty = [a for a in answers.values() if not a]

        avg_elapsed = 0.0
        max_elapsed = 0.0
        if elapsed_times:
            valid = [t for t in elapsed_times if t > 0]
            if valid:
                avg_elapsed = round(sum(valid) / len(valid), 2)
                max_elapsed = round(max(valid), 2)

        return {
            "total":       len(answers),
            "success":     len(non_empty),
            "errors":      len(empty),
            "avg_elapsed_s": avg_elapsed,
            "max_elapsed_s": max_elapsed,
            "result_path": str(self._result_path),
        }
