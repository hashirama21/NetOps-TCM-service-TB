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

import ipaddress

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

        # Cas special : source pas dans le graph (device bloque)
        if source not in graph.all_nodes():
            return self._solve_via_anchors(graph, parsed, source)

        # Strategie A : routing path via next-hop traversal
        if dest_ip:
            path = graph.routing_path(source, dest_ip, max_hops=20)
            if path and len(path) >= 2:
                # Verifier les contraintes "via"
                if via and not self._satisfies_via(path, via):
                    # Essayer BFS L2 avec contraintes
                    path = self._bfs_with_via(graph, source, via, dest_ip)
                if path:
                    return graph.format_path(path)
            # Cas destination directement connectee (chemin d'un seul noeud)
            if path and len(path) == 1:
                return graph.format_path(path)

        # Strategie B : BFS L2
        if parsed.target_device:
            path = graph.bfs_path(source, parsed.target_device)
            if path:
                return graph.format_path(path)

        # Strategie C : chemin partiel depuis ce qu'on a
        if dest_ip:
            dest_device = self._find_device_for_ip(graph, dest_ip)
            if dest_device:
                path = graph.bfs_path(source, dest_device)
                if path:
                    return graph.format_path(path)

        return ""

    def _solve_via_anchors(
        self,
        graph:  NetworkGraph,
        parsed: ParsedQuestion,
        source: str,
    ) -> str:
        """
        Resoudre PATH quand le device source est bloque.
        Utilise les anchors (Center/Spine) et le BFS pour reconstruire le chemin.
        """
        target = parsed.target_device
        if not target:
            return ""

        # Trouver les anchors accessibles dans le graph
        anchors = [n for n in graph.all_nodes() if "Center" in n or "Spine" in n]

        for anchor in anchors:
            if not graph.get_node(anchor):
                continue

            # Trouver le voisin de l'anchor dans la zone du target
            target_zone = self._get_device_zone(target)
            target_neighbor = self._find_neighbor_in_zone(graph, anchor, target_zone)

            if not target_neighbor:
                continue

            # Trouver le voisin de l'anchor dans la zone de la source
            source_zone = self._get_device_zone(source)
            source_neighbor = self._find_neighbor_in_zone(graph, anchor, source_zone)

            if not source_neighbor:
                continue

            # Construire le path complet en utilisant les patterns topologiques
            path = self._build_full_path(source, target, source_neighbor, target_neighbor, anchor)
            if path:
                return graph.format_path(path)

        # Dernier fallback : BFS direct si target est dans le graph
        if target in graph.all_nodes():
            for anchor in anchors:
                path = graph.bfs_path(anchor, target)
                if path:
                    return graph.format_path([source] + path)

        return ""

    def _build_full_path(
        self,
        source: str,
        target: str,
        source_neighbor: str,
        target_neighbor: str,
        anchor: str,
    ) -> list[str] | None:
        """
        Construit le path complet en utilisant les patterns topologiques connus.
        Pattern standard: Node -> Axis -> Portal -> Center -> Portal -> Axis -> Node
        """
        source_zone = self._get_device_zone(source)
        target_zone = self._get_device_zone(target)

        src_segment = self._build_zone_segment(source, source_neighbor, source_zone)
        tgt_segment = self._build_zone_segment(target_neighbor, target, target_zone)

        if src_segment and tgt_segment:
            return src_segment + [anchor] + tgt_segment

        return None

    def _build_zone_segment(self, src: str, dst: str, zone: str) -> list[str]:
        """Construit un segment de path dans une zone."""
        src_type = self._get_device_type(src)
        dst_type = self._get_device_type(dst)
        src_num = self._get_device_number(src)
        dst_num = self._get_device_number(dst)

        # Pattern: Node -> Axis -> Portal
        if src_type == "Node" and dst_type == "Portal":
            axis_device = f"{zone}-Axis-{src_num:02d}"
            return [src, axis_device, dst]

        # Pattern: Portal -> Axis -> Node
        if src_type == "Portal" and dst_type == "Node":
            axis_device = f"{zone}-Axis-{dst_num:02d}"
            return [src, axis_device, dst]

        # Pattern direct
        return [src, dst] if src != dst else [src]

    @staticmethod
    def _get_device_zone(device: str) -> str:
        """Extrait la zone d'un device (Beta, Delta, Gamma, etc.)."""
        parts = device.split("-")
        return parts[0] if parts else ""

    @staticmethod
    def _get_device_type(device: str) -> str:
        """Extrait le type d'un device (Node, Axis, Portal, Center, etc.)."""
        parts = device.split("-")
        return parts[1] if len(parts) >= 2 else ""

    @staticmethod
    def _get_device_number(device: str) -> int:
        """Extrait le numero d'un device."""
        parts = device.split("-")
        if len(parts) >= 3:
            try:
                return int(parts[-1])
            except ValueError:
                pass
        return 1

    @staticmethod
    def _find_neighbor_via_interface(
        graph: NetworkGraph, anchor: str, interface: str,
    ) -> str | None:
        """Trouve le voisin connecte a l'interface donnee de l'anchor."""
        for link in graph.all_links():
            if link.src_device == anchor and interface in link.src_port:
                return link.dst_device
            if link.dst_device == anchor and interface in link.dst_port:
                return link.src_device
        return None

    @staticmethod
    def _find_neighbor_in_zone(
        graph: NetworkGraph, anchor: str, zone: str,
    ) -> str | None:
        """Trouve un voisin de l'anchor dans la zone donnee."""
        for neighbor in graph.neighbors(anchor):
            if neighbor.split("-")[0] == zone:
                return neighbor
        return None

    @staticmethod
    def _find_device_for_ip(graph: NetworkGraph, ip: str) -> str | None:
        """Trouve le device qui possede une IP (exact ou subnet match)."""
        for node_name in graph.all_nodes():
            node = graph.get_node(node_name)
            if not node:
                continue
            for iface in node.interfaces.values():
                if iface.ip_address == ip:
                    return node_name
                if iface.ip_address and iface.prefix_len:
                    try:
                        net = ipaddress.ip_network(
                            f"{iface.ip_address}/{iface.prefix_len}", strict=False
                        )
                        if ipaddress.ip_address(ip) in net:
                            return node_name
                    except ValueError:
                        continue
        return None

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
        """BFS en passant obligatoirement par les noeuds 'via' puis vers la destination."""
        if not via:
            return None

        # Trouver le device cible depuis l'IP de destination
        dest_device = PathSolver._find_device_for_ip(graph, dest_ip) if dest_ip else None

        # Construire un chemin segmente : source -> via[0] -> via[1] -> ... -> dest
        waypoints = [source] + list(via)
        if dest_device:
            waypoints.append(dest_device)

        full_path: list[str] = []
        for i in range(len(waypoints) - 1):
            segment = graph.bfs_path(waypoints[i], waypoints[i + 1])
            if segment is None:
                return None
            if full_path:
                full_path.extend(segment[1:])
            else:
                full_path.extend(segment)

        return full_path if full_path else None