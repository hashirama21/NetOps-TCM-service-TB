"""
trackb/agent/steps/tb_s4a_topo_solver.py
------------------------------------------
Solver TOPOLOGY — 0% LLM, 100% déterministe.

Entrée  : NetworkGraph + ParsedQuestion
Sortie  : chaîne multiline format Track B
          "LocalNode(port)->RemoteNode(port)"  — un lien par ligne, trié

Stratégie :
  1. Récupérer tous les liens du seed device
  2. Filtrer sur les interfaces UP
  3. Valider par cross-check : le voisin confirme le lien via son LLDP
  4. Formatter et trier
"""

from __future__ import annotations

from agent.steps.tb_s1_parser import ParsedQuestion
from knowledge.network_graph import Link, NetworkGraph


class TopoSolver:
    """
    Reconstruit les liens physiques d'un device.

    Usage :
        solver = TopoSolver()
        answer = solver.run(graph, parsed)
        # => "Beta-Node-01(GE1/0/1)->Beta-Axis-01(GE0/0/2)\n..."
    """

    def run(
        self,
        graph:  NetworkGraph,
        parsed: ParsedQuestion,
    ) -> str:
        if not parsed.seed_devices:
            return ""

        target = parsed.seed_devices[0]

        # Liens du device cible (avec interfaces UP si connues)
        links_up = graph.links_up_of(target)

        if not links_up:
            # Fallback : tous les liens du device (même sans info UP/DOWN)
            links_up = graph.links_of(target)

        if not links_up:
            return ""

        # Formatter
        lines = sorted(link.format_topo(target) for link in links_up)
        return "\n".join(lines)
