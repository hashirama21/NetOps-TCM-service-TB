"""
trackb/agent/steps/tb_s2_collector.py
---------------------------------------
Étape 2 : Collecte adaptative des données CLI.

Stratégie par type de tâche :

  TOPOLOGY :
    Phase A — LLDP sur le seed device (découvrir les voisins directs)
    Phase B — LLDP sur chaque voisin découvert (validation croisée)
    Stop quand : tous les candidats de la question sont couverts

  PATH :
    Phase A — Routing table + LLDP sur le source device
    Phase B — Suivre les next-hops un par un jusqu'à la destination
    Stop quand : destination atteinte ou max_hops dépassé

  FAULT :
    Phase A — Interface status + routing table sur tous les seeds
    Phase B — OSPF/ARP sur les devices suspects
    Phase C — Config + logs sur le device en panne probable

Principes :
  - Vendor découvert au 1er appel et mis en cache
  - Aucun appel si déjà dans le cache
  - Budget d'appels configurable (Phase 1 = 1000/jour)
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent.steps.tb_s1_parser import ParsedQuestion, TaskType
from knowledge.ip_commands import (
    CLIAction, Vendor, get_command,
    get_topology_commands, get_routing_commands, get_fault_commands,
)
from tools.cli_cache import CLICache
from tools.cli_client import CLIClient, CLIResponse


@dataclass
class CollectedState:
    """État réseau collecté — entrée du NetworkStateBuilder."""
    # Outputs CLI bruts : {device: {command: output}}
    cli_outputs: dict[str, dict[str, str]] = field(default_factory=dict)
    # Vendors découverts : {device: vendor_str}
    vendors:     dict[str, str]            = field(default_factory=dict)
    # Devices connus comme inaccessibles (404)
    unreachable: set[str]                  = field(default_factory=set)
    # Nombre total d'appels CLI effectués
    calls_made:  int                       = 0

    def add_output(self, device: str, command: str, output: str) -> None:
        if device not in self.cli_outputs:
            self.cli_outputs[device] = {}
        self.cli_outputs[device][command] = output

    def get_output(self, device: str, command: str) -> str | None:
        return self.cli_outputs.get(device, {}).get(command)

    def get_all_outputs(self, device: str) -> dict[str, str]:
        return self.cli_outputs.get(device, {})

    def known_devices(self) -> list[str]:
        return list(self.cli_outputs.keys())

class DataCollector:
    """
    Collecteur de données CLI adaptatif.

    Usage :
        collector = DataCollector(client, cache, max_calls=20)
        state = collector.run(parsed_question)
    """

    def __init__(
        self,
        client:    CLIClient,
        cache:     CLICache,
        max_calls: int = 20,
    ):
        self._client    = client
        self._cache     = cache
        self._max_calls = max_calls

    def run(
        self,
        parsed:      ParsedQuestion,
        q_num:       int = 1,
    ) -> CollectedState:
        """
        Collecte toutes les données nécessaires pour répondre à la question.

        Args:
            parsed: Question parsée par tb_s1_parser.
            q_num:  Numéro de question pour le server.py.
        """
        state = CollectedState()

        if parsed.task_type == TaskType.TOPOLOGY:
            self._collect_topology(parsed, q_num, state)

        elif parsed.task_type == TaskType.PATH:
            self._collect_path(parsed, q_num, state)

        elif parsed.task_type == TaskType.FAULT:
            self._collect_fault(parsed, q_num, state)

        else:
            # UNKNOWN — collecte générale sur les seeds
            self._collect_general(parsed, q_num, state)

        return state

    def _collect_topology(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Stratégie TOPO :
        1. LLDP sur le seed device
        2. LLDP sur chaque voisin candidat (cross-validation)
        3. Interface status sur le seed (pour savoir quels ports sont UP)
        """
        if not parsed.seed_devices:
            return

        seed = parsed.seed_devices[0]

        # Phase A : collecter le seed
        self._execute_and_store(seed, CLIAction.LLDP_NEIGHBORS, q_num, state)
        self._execute_and_store(seed, CLIAction.INTERFACE_BRIEF, q_num, state)
        self._execute_and_store(seed, CLIAction.ARP_TABLE, q_num, state)

        if state.calls_made >= self._max_calls:
            return

        # Phase B : interroger chaque voisin candidat mentionné dans la question
        candidates = parsed.candidate_neighbors or []

        # Aussi inclure les voisins découverts via LLDP au step A
        lldp_output = state.get_output(seed, self._cmd(state, seed, CLIAction.LLDP_NEIGHBORS))
        if lldp_output:
            discovered = self._parse_lldp_device_names(lldp_output)
            for d in discovered:
                if d not in candidates:
                    candidates.append(d)

        for candidate in candidates:
            if state.calls_made >= self._max_calls:
                break
            if candidate in state.unreachable:
                continue
            self._execute_and_store(candidate, CLIAction.LLDP_NEIGHBORS, q_num, state)
            self._execute_and_store(candidate, CLIAction.INTERFACE_BRIEF, q_num, state)


    def _collect_path(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Stratégie PATH :
        1. Routing table + LLDP sur le source
        2. Suivre les next-hops jusqu'à la destination
        3. Collecter les nœuds intermédiaires requis (via)
        """
        if not parsed.seed_devices:
            return

        source  = parsed.seed_devices[0]
        dest_ip = parsed.destination_ip

        # Phase A : source device
        self._execute_and_store(source, CLIAction.IP_ROUTING_TABLE, q_num, state)
        self._execute_and_store(source, CLIAction.LLDP_NEIGHBORS, q_num, state)
        self._execute_and_store(source, CLIAction.ARP_TABLE, q_num, state)

        if not dest_ip or state.calls_made >= self._max_calls:
            return

        # Phase B : devices intermédiaires requis (contraintes "via")
        for via_device in parsed.via_devices:
            if state.calls_made >= self._max_calls:
                break
            self._execute_and_store(via_device, CLIAction.IP_ROUTING_TABLE, q_num, state)
            self._execute_and_store(via_device, CLIAction.LLDP_NEIGHBORS, q_num, state)

        # Phase C : suivre les next-hops depuis le routing output
        # Cette logique est simplifiée — le graph builder et path solver affineront
        if parsed.target_device:
            self._execute_and_store(
                parsed.target_device, CLIAction.IP_INTERFACE_BRIEF, q_num, state
            )

    def _collect_fault(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Stratégie FAULT :
        1. Interface brief + routing table sur tous les seeds
        2. OSPF peers + ARP sur les suspects
        3. Running config + logs sur le device en panne probable
        """
        # Phase A : état de base sur tous les devices mentionnés
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            if device in state.unreachable:
                continue
            self._execute_and_store(device, CLIAction.INTERFACE_BRIEF, q_num, state)
            self._execute_and_store(device, CLIAction.IP_ROUTING_TABLE, q_num, state)

        if state.calls_made >= self._max_calls:
            return

        # Phase B : diagnostics avancés
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            if device in state.unreachable:
                continue
            self._execute_and_store(device, CLIAction.OSPF_NEIGHBORS, q_num, state)
            self._execute_and_store(device, CLIAction.ARP_TABLE, q_num, state)

        if state.calls_made >= self._max_calls:
            return

        # Phase C : config et logs sur les suspects principaux
        suspects = parsed.seed_devices[:2]   # limiter à 2 pour économiser les appels
        for device in suspects:
            if state.calls_made >= self._max_calls:
                break
            self._execute_and_store(device, CLIAction.RUNNING_CONFIG, q_num, state)
            self._execute_and_store(device, CLIAction.LOG_BUFFER, q_num, state)


    def _collect_general(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """Collecte basique quand le type de question n'est pas déterminé."""
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            self._execute_and_store(device, CLIAction.LLDP_NEIGHBORS, q_num, state)
            self._execute_and_store(device, CLIAction.IP_ROUTING_TABLE, q_num, state)
            self._execute_and_store(device, CLIAction.INTERFACE_BRIEF, q_num, state)


    def _execute_and_store(
        self,
        device: str,
        action: CLIAction,
        q_num:  int,
        state:  CollectedState,
    ) -> str | None:
        """
        Exécute une commande CLI et stocke le résultat.
        Utilise le cache, découvre le vendor au 1er appel.
        Retourne l'output ou None en cas d'erreur.
        """
        if device in state.unreachable:
            return None

        # Découverte du vendor : essai avec commande générique puis commande spécifique
        vendor_str = state.vendors.get(device) or self._cache.get_vendor(device)

        # Si vendor inconnu, on envoie la commande Huawei par défaut
        # Le serveur retournera le vendor réel dans la réponse
        if vendor_str:
            vendor = Vendor.from_str(vendor_str)
        else:
            vendor = Vendor.HUAWEI   

        cmd = get_command(vendor, action)
        if cmd is None:
            return None   

        # Vérifier le cache
        cached = self._cache.get(device, cmd)
        if cached is not None:
            state.add_output(device, cmd, cached)
            return cached

        # Appel CLI réel
        resp = self._client.execute(device, cmd, q_num)
        state.calls_made += 1

        # Mettre à jour le vendor depuis la réponse
        if resp.vendor and resp.vendor != "unknown":
            state.vendors[device] = resp.vendor
            self._cache.set_vendor(device, resp.vendor)

            # Si le vendor réel diffère du défaut, réessayer avec la bonne commande
            real_vendor = Vendor.from_str(resp.vendor)
            if real_vendor != vendor:
                real_cmd = get_command(real_vendor, action)
                if real_cmd and real_cmd != cmd:
                    # Réexécuter avec la bonne commande
                    resp2 = self._client.execute(device, real_cmd, q_num)
                    state.calls_made += 1
                    if resp2.ok:
                        self._cache.set(device, real_cmd, resp2.result)
                        state.add_output(device, real_cmd, resp2.result)
                        return resp2.result

        # Device inaccessible
        if resp.is_device_not_found:
            state.unreachable.add(device)
            return None

        if resp.ok:
            self._cache.set(device, cmd, resp.result)
            state.add_output(device, cmd, resp.result)
            return resp.result

        return None

    @staticmethod
    def _cmd(state: CollectedState, device: str, action: CLIAction) -> str:
        """Retourne la commande stockée pour un device/action donné."""
        vendor_str = state.vendors.get(device, "huawei")
        vendor     = Vendor.from_str(vendor_str)
        return get_command(vendor, action) or ""

    @staticmethod
    def _parse_lldp_device_names(lldp_output: str) -> list[str]:
        """Extrait les noms de devices depuis une sortie LLDP."""
        import re
        pattern = re.compile(r'\b([A-Z][a-z]+(?:-[A-Za-z0-9]+){1,4})\b')
        names   = pattern.findall(lldp_output)
        seen    = set()
        result  = []
        for name in names:
            if name not in seen and len(name) > 4:
                seen.add(name)
                result.append(name)
        return result
