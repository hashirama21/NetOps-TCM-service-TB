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

from typing import Callable

from agent.steps.tb_s1_parser import ParsedQuestion
from agent.steps.tb_s2_collector import CollectedState
from knowledge.fault_catalog import (
    DeterministicFaultChecker, FaultDetectionResult,
    PortFault, PortFaultType, RoutingFault, RoutingFaultType,
)
from knowledge.network_graph import InterfaceState, NetworkGraph
from utils.logger import get_logger

log = get_logger(__name__)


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
        # Pas de données collectées → impossible d'analyser
        if not state.known_devices():
            return ""

        result = FaultDetectionResult()

        self._run_deterministic_checks(graph, state, parsed, result)

        # Toujours appeler le LLM pour FAULT (analyse complète)
        if self._llm:
            log.info("Calling LLM for fault analysis (deterministic findings: %s)", result.has_findings())
            llm_answer = self._run_llm(state, parsed)
            if llm_answer:
                return self._limit_fault_lines(llm_answer)

        if result.has_findings():
            return self._limit_fault_lines(result.format_all())

        return ""

    @staticmethod
    def _limit_fault_lines(answer: str, max_lines: int = 20) -> str:
        """Limite le nombre de lignes de panne pour éviter les réponses trop longues."""
        lines = [l for l in answer.strip().split('\n') if l.strip()]
        if len(lines) <= max_lines:
            return answer
        return '\n'.join(lines[:max_lines])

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
                        # Récupérer les IPs des voisins DIRECTS (via LLDP) uniquement
                        neighbor_ips = []
                        for neighbor_name in graph.neighbors(device):
                            neighbor_node = graph.get_node(neighbor_name)
                            if neighbor_node:
                                for iface in neighbor_node.interfaces.values():
                                    if iface.ip_address:
                                        neighbor_ips.append(iface.ip_address)
                        if neighbor_ips:
                            faults = self._checker.check_ospf_neighbor_down(
                                device, output, neighbor_ips[:5]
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
                # Tronquer les outputs très longs (garder assez pour routing tables completes)
                truncated = output[:2000] if len(output) > 2000 else output
                sections.append(f"--- {cmd} ---\n{truncated}")
        return "\n\n".join(sections)

    @staticmethod
    def _clean_llm_output(raw: str) -> str:
        """Keep only well-formed fault lines from LLM output.

        Handles LLM thinking process by extracting fault lines that match:
        node;port-or-destination;fault-reason
        where node is a device name (e.g., Hermes-Prime-01) and port contains / or Vlanif.
        """
        import re
        # Pattern: device-name;something;fault-reason
        # Device names: multi-segment with hyphens (e.g. Hermes-Prime-01, PX1, PSS)
        fault_pattern = re.compile(
            r'([A-Z][a-zA-Z0-9]+(?:-[A-Za-z0-9]+)*);'  # device name (1+ segments)
            r'([^;]+);'                                   # port or destination
            r'([^;\n]+)'                                  # fault reason
        )

        faults = []
        seen = set()
        for match in fault_pattern.finditer(raw):
            device = match.group(1).strip()
            port_or_dest = match.group(2).strip()
            reason = match.group(3).strip()

            # Clean up markdown artifacts (backticks, periods, asterisks)
            port_or_dest = re.sub(r'[`*.\s]+$', '', port_or_dest).strip()
            reason = re.sub(r'[`*.\s]+$', '', reason).strip()

            key = (device, port_or_dest, reason)
            if key not in seen and port_or_dest and reason:
                seen.add(key)
                faults.append(f"{device};{port_or_dest};{reason}")

        return "\n".join(faults)
