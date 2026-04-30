"""
utils/timer.py
--------------
Gestion du budget temps par question (contrainte Phase 3).

Pattern : context manager + dataclass de résultat.

Le timer garantit qu'on ne dépasse jamais silencieusement
le budget de 5 minutes. Il expose :
- elapsed()  : temps écoulé depuis le démarrage
- remaining() : temps restant avant le budget
- is_budget_ok() : True si on a encore du temps
- checkpoint() : log intermédiaire avec temps restant

Utilisé dans pipeline.py pour envelopper chaque question,
et dans s4_tool_executor.py pour décider d'arrêter les appels.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class TimerResult:
    """Résultat retourné à la sortie du context manager."""
    elapsed_seconds:    float
    budget_seconds:     float
    budget_respected:   bool        # True si terminé avant le budget
    discount_factor:    float       # Facteur Phase 3 applicable (1.0 / 0.8 / 0.6 / 0.0)

    @property
    def elapsed_str(self) -> str:
        m, s = divmod(int(self.elapsed_seconds), 60)
        return f"{m}m{s:02d}s"

    @property
    def discount_pct(self) -> str:
        return f"{int(self.discount_factor * 100)}%"


class QuestionTimer:
    """
    Context manager mesurant le temps d'exécution d'une question.

    Usage :
        with QuestionTimer(budget=240.0) as timer:
            # ... pipeline steps ...
            if not timer.is_budget_ok(margin=30):
                break   # Arrêt anticipé
        result = timer.result   # TimerResult

    Le budget par défaut (240s) laisse 60s de marge avant le cutoff 5min
    pour le discount 100%. Configurable via settings.question_budget_seconds.
    """

    # Seuils Phase 3 (en secondes)
    DISCOUNT_TABLE = [
        (300, 1.0),    # <= 5 min  → 100%
        (600, 0.8),    # <= 10 min → 80%
        (900, 0.6),    # <= 15 min → 60%
    ]

    def __init__(
        self,
        budget:             float = 240.0,
        on_budget_exceeded: Callable[[float], None] | None = None,
    ):
        """
        Args:
            budget: Budget en secondes (objectif interne, < 300s Phase 3).
            on_budget_exceeded: Callback appelé si le budget est dépassé.
        """
        self._budget = budget
        self._on_exceeded = on_budget_exceeded
        self._start: float = 0.0
        self._result: TimerResult | None = None

    def __enter__(self) -> "QuestionTimer":
        self._start = time.monotonic()
        return self

    def __exit__(self, *_) -> None:
        elapsed = self.elapsed()
        exceeded = elapsed > self._budget

        if exceeded and self._on_exceeded:
            self._on_exceeded(elapsed)

        self._result = TimerResult(
            elapsed_seconds=elapsed,
            budget_seconds=self._budget,
            budget_respected=not exceeded,
            discount_factor=self._compute_discount(elapsed),
        )


    def elapsed(self) -> float:
        """Secondes ecoulees depuis le demarrage."""
        if self._start == 0.0:
            return 0.0
        return time.monotonic() - self._start

    def remaining(self) -> float:
        """Secondes restantes avant la fin du budget interne."""
        return max(0.0, self._budget - self.elapsed())

    def is_budget_ok(self, margin: float = 0.0) -> bool:
        """
        True si on a encore du temps (avec marge optionnelle).

        Args:
            margin: Secondes de sécurité supplémentaires à réserver.

        Usage typique dans tool executor :
            if not timer.is_budget_ok(margin=30):
                break  # Arrêt anticipé avant dernier appel LLM
        """
        return self.remaining() > margin

    def checkpoint(self, label: str = "") -> dict:
        """
        Retourne les métriques actuelles pour logging.

        Usage :
            logger.info("checkpoint", extra=timer.checkpoint("après tools"))
        """
        el = self.elapsed()
        return {
            "checkpoint":       label,
            "elapsed_s":        round(el, 2),
            "remaining_s":      round(self.remaining(), 2),
            "discount_factor":  self._compute_discount(el),
        }

    @property
    def result(self) -> TimerResult:
        """Résultat final — disponible après __exit__."""
        if self._result is None:
            raise RuntimeError("Timer non terminé — utiliser dans un 'with' block")
        return self._result


    @classmethod
    def _compute_discount(cls, elapsed: float) -> float:
        """Calcule le facteur de discount Phase 3 selon le temps écoulé."""
        for threshold, factor in cls.DISCOUNT_TABLE:
            if elapsed < threshold:
                return factor
        return 0.0   # > 15 min → score = 0


def measure(fn: Callable, *args, **kwargs) -> tuple[Any, float]:
    """
    Exécute une fonction et retourne (résultat, elapsed_seconds).
    Utile pour mesurer des appels individuels sans context manager.

    Usage :
        result, t = measure(my_function, arg1, arg2)
        logger.info(f"terminé en {t:.2f}s")
    """
    import asyncio

    start = time.monotonic()
    if asyncio.iscoroutinefunction(fn):
        raise ValueError("Utiliser QuestionTimer pour les coroutines async")
    result = fn(*args, **kwargs)
    return result, time.monotonic() - start
