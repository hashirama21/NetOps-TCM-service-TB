"""
utils/logger.py
---------------
Logging structuré pour le projet.

Pattern : logger singleton par module + handler JSON optionnel.

Deux modes :
- log_json=True  (défaut prod) : JSON Lines sur stdout — parseable, agrégeable
- log_json=False (dev/debug)   : texte coloré lisible en console

Utilisé dans chaque étape via :
    from utils.logger import get_logger
    logger = get_logger(__name__)
    logger.info("message", extra={"scenario_id": "...", "step": "s2"})
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any


class JsonFormatter(logging.Formatter):
    """
    Formate chaque log record en une ligne JSON.
    Compatible avec les systèmes de collecte de logs (ELK, Loki, etc.)
    et avec le format de trace attendu en Phase 2/3.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts":       datetime.now(tz=timezone.utc).isoformat(),
            "level":    record.levelname,
            "logger":   record.name,
            "msg":      record.getMessage(),
        }

        # Champs extra injectés via logger.info(..., extra={...})
        for key, val in record.__dict__.items():
            if key not in _RESERVED_ATTRS and not key.startswith("_"):
                payload[key] = val

        # Exception si présente
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


# Attributs internes de LogRecord à ne pas inclure dans le JSON
_RESERVED_ATTRS = frozenset({
    "name", "msg", "args", "levelname", "levelno", "pathname",
    "filename", "module", "exc_info", "exc_text", "stack_info",
    "lineno", "funcName", "created", "msecs", "relativeCreated",
    "thread", "threadName", "processName", "process", "message",
    "taskName",
})


class DevFormatter(logging.Formatter):
    """
    Formateur lisible pour le développement.
    Format : [HH:MM:SS] LEVEL  logger_name : message
    """

    LEVEL_COLORS = {
        "DEBUG":    "\033[36m",    # Cyan
        "INFO":     "\033[32m",    # Vert
        "WARNING":  "\033[33m",    # Jaune
        "ERROR":    "\033[31m",    # Rouge
        "CRITICAL": "\033[35m",    # Magenta
    }
    RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        color = self.LEVEL_COLORS.get(record.levelname, "")
        ts = datetime.now().strftime("%H:%M:%S")
        name = record.name.split(".")[-1]   # Juste le module final
        msg = record.getMessage()

        # Champs extra lisibles
        extras = {
            k: v for k, v in record.__dict__.items()
            if k not in _RESERVED_ATTRS and not k.startswith("_")
        }
        suffix = f"  {extras}" if extras else ""

        return (
            f"[{ts}] {color}{record.levelname:<8}{self.RESET} "
            f"\033[90m{name:<20}\033[0m {msg}{suffix}"
        )


_configured = False


def _configure_root(level: str = "INFO", use_json: bool = True) -> None:
    """
    Configure le root logger une seule fois.
    Appelé par get_logger() au premier appel.
    """
    global _configured
    if _configured:
        return

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Supprime les handlers existants (évite les doublons si appelé plusieurs fois)
    root.handlers.clear()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if use_json else DevFormatter())
    root.addHandler(handler)

    # Silence les loggers bruités des libs tierces
    for noisy in ("httpx", "httpcore", "openai", "uvicorn", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """
    Retourne un logger configuré pour le module `name`.

    Usage standard :
        logger = get_logger(__name__)
        logger.info("étape terminée", extra={"scenario_id": sid, "step": "s2"})

    Le settings est importé ici (pas au niveau module) pour éviter
    les imports circulaires lors du boot.
    """
    from config.settings import settings  # Import tardif intentionnel

    _configure_root(
        level=settings.log_level,
        use_json=settings.log_json,
    )
    return logging.getLogger(name)


class StepLogger:
    """
    Logger enrichi avec le contexte d'une étape du pipeline.

    Usage :
        with StepLogger("s2_classifier", scenario_id=sid) as log:
            log.info("classification démarrée")
            log.info("résultat", extra={"fault_class": "rf"})
    """

    def __init__(self, step_name: str, scenario_id: str = ""):
        self._logger = get_logger(f"agent.steps.{step_name}")
        self._ctx = {"step": step_name, "scenario_id": scenario_id}

    def __enter__(self) -> "StepLogger":
        return self

    def __exit__(self, *_: Any) -> None:
        pass

    def _merge(self, extra: dict | None) -> dict:
        merged = dict(self._ctx)
        if extra:
            merged.update(extra)
        return merged

    def debug(self, msg: str, extra: dict | None = None) -> None:
        self._logger.debug(msg, extra=self._merge(extra))

    def info(self, msg: str, extra: dict | None = None) -> None:
        self._logger.info(msg, extra=self._merge(extra))

    def warning(self, msg: str, extra: dict | None = None) -> None:
        self._logger.warning(msg, extra=self._merge(extra))

    def error(self, msg: str, extra: dict | None = None) -> None:
        self._logger.error(msg, extra=self._merge(extra))
