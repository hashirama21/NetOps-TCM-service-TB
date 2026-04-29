"""
trackb/agent/steps/tb_s4b_path_solver.py
------------------------------------------
Solver PATH — 0% LLM, 100% déterministe.

Entrée  : NetworkGraph + ParsedQuestion
Sortie  : "Node1->Node2->Node3"

Deux stratégies selon les données disponibles :
  A. Routing path   : suit les next-hops IP dans les tables de routage
                      (données riches, résultat précis)
  B. BFS L2 path    : chemin dans le graphe d'adjacence physique
                      (fallback si routing incomplet)

Contraintes supportées :
  - "passes through NodeX" : le chemin doit inclure NodeX
  - Boucles détectées (visited set)
  - max_hops = 20 pour éviter les boucles infinies
"""

from __future__ import annotations

from agent.steps.tb_s1_parser import ParsedQuestion
from knowledge.network_graph import NetworkGraph


class PathSolver:
    """
    Trouve le chemin de routage entre deux nœuds.

    Usage :
        solver = PathSolver()
        answer = solver.run(graph, parsed)
        # => "Alpha-Center-01->Beta-Axis-01->Beta-Node-01"
    """

    def run(
        self,
        graph:  NetworkGraph,
        parsed: ParsedQuestion,
    ) -> str:
        source  = parsed.source_device or (parsed.seed_devices[0] if parsed.seed_devices else None)
        dest_ip = parsed.destination_ip
        via     = parsed.via_devices

        if not source:
            return ""

        # Stratégie A : routing path via next-hop traversal
        if dest_ip:
            path = graph.routing_path(source, dest_ip, max_hops=20)
            if path and len(path) >= 2:
                # Vérifier les contraintes "via"
                if via and not self._satisfies_via(path, via):
                    # Essayer BFS L2 avec contraintes
                    path = self._bfs_with_via(graph, source, via, dest_ip)
                if path:
                    return graph.format_path(path)

        # Stratégie B : BFS L2
        if parsed.target_device:
            path = graph.bfs_path(source, parsed.target_device)
            if path:
                return graph.format_path(path)

        # Stratégie C : chemin partiel depuis ce qu'on a
        if dest_ip:
            # Trouver le device qui possède l'IP destination
            for node_name in graph.all_nodes():
                node = graph.get_node(node_name)
                if node:
                    for iface in node.interfaces.values():
                        if iface.ip_address == dest_ip:
                            path = graph.bfs_path(source, node_name)
                            if path:
                                return graph.format_path(path)

        return ""

    @staticmethod
    def _satisfies_via(path: list[str], via: list[str]) -> bool:
        """Vérifie que le chemin passe par tous les nœuds requis."""
        path_set = set(path)
        return all(v in path_set for v in via)

    @staticmethod
    def _bfs_with_via(
        graph:  NetworkGraph,
        source: str,
        via:    list[str],
        dest_ip: str | None,
    ) -> list[str] | None:
        """BFS en passant obligatoirement par les nœuds 'via'."""
        if not via:
            return None
        # Construire un chemin segmenté : source → via[0] → via[1] → ... → dest
        waypoints = [source] + list(via)
        full_path = []
        for i in range(len(waypoints) - 1):
            segment = graph.bfs_path(waypoints[i], waypoints[i + 1])
            if segment is None:
                return None
            if full_path:
                full_path.extend(segment[1:])  
            else:
                full_path.extend(segment)
        return full_path if full_path else None
