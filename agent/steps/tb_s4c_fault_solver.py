"""
trackb/agent/steps/tb_s4c_fault_solver.py
-------------------------------------------
Solver FAULT — checks déterministes d'abord, LLM si nécessaire.

Stratégie à 3 niveaux :

  Niveau 1 — Déterministe (instantané) :
    - Interface admin-down → PortFault(shutdown)
    - Route manquante vers destination connue → RoutingFault(missing_static_route)
    - OSPF peer absent → RoutingFault(ospf_config_error)

  Niveau 2 — LLM guided (si niveau 1 insuffisant) :
    - Prompt structuré avec l'état réseau complet collecté
    - Liste des types de pannes possibles injectée
    - Format de sortie contraint

  Niveau 3 — Fallback :
    - Si LLM indisponible ou timeout → réponse partielle avec ce qu'on a
"""

from __future__ import annotations

import logging
from typing import Callable

from agent.steps.tb_s1_parser import ParsedQuestion
from agent.steps.tb_s2_collector import CollectedState
from knowledge.fault_catalog import (
    DeterministicFaultChecker, FaultDetectionResult,
    PortFault, PortFaultType, RoutingFault, RoutingFaultType,
)
from knowledge.network_graph import InterfaceState, NetworkGraph

log = logging.getLogger(__name__)


class FaultSolver:
    """
    Identifie les pannes réseau dans l'état collecté.

    Usage :
        solver = FaultSolver(llm_reasoner)
        answer = solver.run(graph, state, parsed)
    """

    def __init__(
        self,
        llm_reasoner: Callable[[str, str], str] | None = None,
    ) -> None:
        self._llm     = llm_reasoner
        self._checker = DeterministicFaultChecker()

    def run(
        self,
        graph:  NetworkGraph,
        state:  CollectedState,
        parsed: ParsedQuestion,
    ) -> str:
        """
        Identifie et formate les pannes.

        Returns:
            Chaîne multiline au format Track B :
            "node;destination-or-port;fault-reason"
        """
        result = FaultDetectionResult()

        self._run_deterministic_checks(graph, state, parsed, result)

        #  Niveau 2 : LLM si insuffisant
        if not result.has_findings() or result.needs_llm:
            if self._llm:
                llm_answer = self._run_llm(state, parsed)
                if llm_answer:
                    return llm_answer   # LLM a trouvé des pannes

        if result.has_findings():
            return result.format_all()

        return ""

    def _run_deterministic_checks(
        self,
        graph:  NetworkGraph,
        state:  CollectedState,
        parsed: ParsedQuestion,
        result: FaultDetectionResult,
    ) -> None:
        """Applique tous les checks déterministes sur l'état collecté."""

        for device in state.known_devices():
            node = graph.get_node(device)
            outputs = state.get_all_outputs(device)

            # Check 1 : interfaces admin-down
            for cmd, output in outputs.items():
                if "interface" in cmd.lower() and "brief" in cmd.lower():
                    faults = self._checker.check_shutdown_ports(device, output)
                    for f in faults:
                        result.add_port(f)

            # Check 2 : route manquante vers destination connue
            if parsed.destination_ip:
                for cmd, output in outputs.items():
                    if "routing" in cmd.lower() or "route" in cmd.lower():
                        fault = self._checker.check_missing_route(
                            device, parsed.destination_ip, output
                        )
                        if fault:
                            result.add_routing(fault)

            # Check 3 : OSPF peers manquants
            if node:
                for cmd, output in outputs.items():
                    if "ospf" in cmd.lower():
                        # Récupérer les IPs des voisins attendus depuis le graphe
                        expected_peers = [
                            iface.ip_address
                            for n in graph.all_nodes()
                            if n != device
                            for iface in (graph.get_node(n).interfaces.values()
                                         if graph.get_node(n) else [])
                            if iface.ip_address
                        ]
                        if expected_peers:
                            faults = self._checker.check_ospf_neighbor_down(
                                device, output, expected_peers[:3]
                            )
                            for f in faults:
                                result.add_routing(f)

        # Si on a des interfaces DOWN mais pas de panne identifiée
        # → signaler au LLM pour analyse approfondie
        if not result.has_findings():
            has_down = any(
                iface.state == InterfaceState.ADMIN_DOWN
                for node_name in graph.all_nodes()
                if (node := graph.get_node(node_name))
                for iface in node.interfaces.values()
            )
            if has_down:
                result.needs_llm = True
                result.llm_hint = "Found admin-down interfaces — LLM analysis needed"

    def _run_llm(
        self,
        state:  CollectedState,
        parsed: ParsedQuestion,
    ) -> str:
        """Delegate fault analysis to the LLM reasoner (skills injected by the reasoner)."""
        network_state_text = self._build_state_summary(state)
        try:
            raw = self._llm(network_state_text, parsed.question_text)
            return self._clean_llm_output(raw)
        except Exception as exc:
            log.exception("LLM fault analysis failed: %s", exc)
            return ""

    @staticmethod
    def _build_state_summary(state: CollectedState) -> str:
        """Formate l'état réseau collecté pour injection dans le prompt LLM."""
        sections = []
        for device, outputs in state.cli_outputs.items():
            vendor = state.vendors.get(device, "unknown")
            sections.append(f"=== {device} ({vendor}) ===")
            for cmd, output in outputs.items():
                # Tronquer les outputs très longs
                truncated = output[:800] if len(output) > 800 else output
                sections.append(f"--- {cmd} ---\n{truncated}")
        return "\n\n".join(sections)

    @staticmethod
    def _clean_llm_output(raw: str) -> str:
        """Keep only well-formed fault lines (exactly 2 semicolons = 3 fields)."""
        return "\n".join(
            line.strip()
            for line in raw.strip().split("\n")
            if line.strip().count(";") == 2
        )
