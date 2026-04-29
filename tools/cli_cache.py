"""
trackb/tools/cli_cache.py
--------------------------
Cache en mémoire pour les réponses CLI.

Objectif : éviter d'appeler deux fois la même commande sur le même device
dans le cadre d'une question. Les sorties CLI (LLDP, routing, ARP) sont
déterministes sur une fenêtre de quelques secondes.

Clé de cache : (device_name, command_normalized)
Portée : par question — réinitialisé entre chaque question.

Statistiques : hits/misses trackés pour optimiser les plans de collecte.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CacheStats:
    hits:   int = 0
    misses: int = 0
    errors: int = 0     # Réponses erreur mises en cache (non retenté)

    @property
    def total(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        return self.hits / self.total if self.total else 0.0

    def __str__(self) -> str:
        return (f"CacheStats(hits={self.hits}, misses={self.misses}, "
                f"rate={self.hit_rate:.0%})")


class CLICache:
    """
    Cache in-memory pour les sorties CLI.

    Usage :
        cache = CLICache()
        # Avant l'appel :
        cached = cache.get("Beta-Node-01", "display lldp neighbor brief")
        if cached is None:
            result = client.execute(...)
            cache.set("Beta-Node-01", "display lldp neighbor brief", result)

    Reset entre questions :
        cache.reset()
    """

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}
        self._stats = CacheStats()
        # Vendor découvert par device — persistant entre resets
        self._vendor_map: dict[str, str] = {}

    def get(self, device: str, command: str) -> str | None:
        key = self._key(device, command)
        result = self._store.get(key)
        if result is not None:
            self._stats.hits += 1
            return result
        self._stats.misses += 1
        return None

    def set(self, device: str, command: str, output: str) -> None:
        key = self._key(device, command)
        self._store[key] = output

    def has(self, device: str, command: str) -> bool:
        return self._key(device, command) in self._store


    def set_vendor(self, device: str, vendor: str) -> None:
        """Enregistre le vendor d'un device après le 1er appel."""
        if vendor and vendor != "unknown":
            self._vendor_map[device] = vendor.lower()

    def get_vendor(self, device: str) -> str | None:
        """Retourne le vendor connu d'un device, ou None si inconnu."""
        return self._vendor_map.get(device)

    def known_devices(self) -> list[str]:
        """Tous les devices dont on connaît le vendor."""
        return list(self._vendor_map.keys())

    # ── Gestion du cycle de vie 

    def reset(self) -> None:
        """
        Réinitialise le cache CLI entre deux questions.
        Conserve le vendor_map (la topologie physique ne change pas).
        """
        self._store.clear()
        self._stats = CacheStats()

    @property
    def stats(self) -> CacheStats:
        return self._stats

    def size(self) -> int:
        return len(self._store)

    #  Helpers 

    @staticmethod
    def _key(device: str, command: str) -> tuple[str, str]:
        """Normalise la clé : trim + lowercase de la commande."""
        return (device.strip(), command.strip().lower())

    def __repr__(self) -> str:
        return (f"CLICache(entries={self.size()}, "
                f"vendors={len(self._vendor_map)}, "
                f"{self._stats})")
