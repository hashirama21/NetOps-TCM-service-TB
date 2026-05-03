"""
trackb/knowledge/network_graph.py
-----------------------------------
Graphe réseau générique — fonctionne sur tout réseau IP quel que soit
le nombre de nœuds, les vendors, ou les protocoles.

Structures :
  Interface   — état d'un port (UP/DOWN, IP, description)
  Node        — un équipement réseau (nom, vendor, interfaces)
  Link        — un lien physique entre deux ports
  NetworkGraph — graphe complet avec BFS/DFS pour path finding

Utilisé par :
  tb_s3_state_builder.py  → construction depuis les outputs CLI
  tb_s4a_topo_solver.py   → reconstruction liens UP
  tb_s4b_path_solver.py   → BFS chemin de routage
"""

from __future__ import annotations

import ipaddress
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator


class InterfaceState(str, Enum):
    UP       = "up"
    DOWN     = "down"
    ADMIN_DOWN = "admin_down"
    UNKNOWN  = "unknown"


@dataclass
class Interface:
    """Un port sur un équipement réseau."""
    name:        str                        # "GE1/0/1", "Ethernet0/0", etc.
    state:       InterfaceState = InterfaceState.UNKNOWN
    ip_address:  str | None = None          # "192.168.1.1"
    prefix_len:  int | None = None          # 24, 30, etc.
    description: str | None = None         # "to Beta-Axis-01 GE1/0/2"
    speed:       str | None = None         # "1000M", "10G"

    @property
    def is_up(self) -> bool:
        return self.state == InterfaceState.UP

    @property
    def cidr(self) -> str | None:
        if self.ip_address and self.prefix_len:
            return f"{self.ip_address}/{self.prefix_len}"
        return None


@dataclass
class Node:
    """Un équipement réseau découvert dynamiquement."""
    name:       str
    vendor:     str = "unknown"             # "huawei", "cisco", "h3c"
    device_type: str = "unknown"            # "router", "switch", "firewall"
    interfaces: dict[str, Interface] = field(default_factory=dict)

    def add_interface(self, iface: Interface) -> None:
        self.interfaces[iface.name] = iface

    def get_up_interfaces(self) -> list[Interface]:
        return [i for i in self.interfaces.values() if i.is_up]

    def get_interface(self, name: str) -> Interface | None:
        # Cherche par nom exact ou par suffixe (ex: "1/0/1" dans "GE1/0/1")
        if name in self.interfaces:
            return self.interfaces[name]
        for iname, iface in self.interfaces.items():
            if iname.endswith(name) or name.endswith(iname):
                return iface
        return None

    def __repr__(self) -> str:
        up = len(self.get_up_interfaces())
        return f"Node({self.name}, {self.vendor}, {up} UP interfaces)"


@dataclass(frozen=True)
class Link:
    """
    Un lien physique entre deux ports.
    Invariant : src_device < dst_device (ordre lexicographique)
    pour éviter les doublons (A→B et B→A).
    """
    src_device: str
    src_port:   str
    dst_device: str
    dst_port:   str

    @classmethod
    def create(
        cls,
        device_a: str, port_a: str,
        device_b: str, port_b: str,
    ) -> "Link":
        """Crée un lien canonique (ordre lexicographique)."""
        if device_a <= device_b:
            return cls(device_a, port_a, device_b, port_b)
        return cls(device_b, port_b, device_a, port_a)

    def other_side(self, device: str) -> tuple[str, str]:
        """Retourne (device, port) de l'autre côté du lien."""
        if self.src_device == device:
            return self.dst_device, self.dst_port
        return self.src_device, self.src_port

    def involves(self, device: str) -> bool:
        return device in (self.src_device, self.dst_device)

    def format_topo(self, local_device: str) -> str:
        """Format Track B topology : 'LocalNode(port)->RemoteNode(port)'"""
        if self.src_device == local_device:
            return f"{self.src_device}({self.src_port})->{self.dst_device}({self.dst_port})"
        return f"{self.dst_device}({self.dst_port})->{self.src_device}({self.src_port})"

    def __repr__(self) -> str:
        return f"{self.src_device}({self.src_port})<->{self.dst_device}({self.dst_port})"


@dataclass
class RouteEntry:
    """Une entree de table de routage."""
    destination: str
    next_hop:    str | None = None
    interface:   str | None = None
    protocol:    str = "static"
    metric:      int = 0


#  NetworkGraph 

class NetworkGraph:
    """
    Graphe réseau générique construit dynamiquement depuis les outputs CLI.

    Supporte des réseaux de 1 à 200+ nœuds, multi-vendor.
    Fournit BFS/DFS pour path finding et reconstruction topologique.
    """

    def __init__(self) -> None:
        self._nodes:   dict[str, Node]       = {}
        self._links:   set[Link]             = set()
        # Adjacence : device → set de devices voisins directs
        self._adj:     dict[str, set[str]]   = defaultdict(set)
        # Routing : device → liste de RouteEntry
        self._routes:  dict[str, list[RouteEntry]] = defaultdict(list)
        # ARP : device → {ip: mac_or_port}
        self._arp:     dict[str, dict[str, str]] = defaultdict(dict)
        # Index IP → (device_name, interface_name) pour lookups O(1)
        self._ip_index: dict[str, tuple[str, str]] = {}

    #  Construction 

    def add_node(self, node: Node) -> None:
        self._nodes[node.name] = node

    def get_or_create_node(self, name: str, vendor: str = "unknown") -> Node:
        if name not in self._nodes:
            self._nodes[name] = Node(name=name, vendor=vendor)
        elif vendor != "unknown":
            self._nodes[name].vendor = vendor
        return self._nodes[name]

    def add_link(self, link: Link) -> None:
        """Ajoute un lien et met à jour l'adjacence."""
        self._links.add(link)
        self._adj[link.src_device].add(link.dst_device)
        self._adj[link.dst_device].add(link.src_device)

    def add_link_from_lldp(
        self,
        local_device: str, local_port: str,
        remote_device: str, remote_port: str,
    ) -> Link:
        """Crée et ajoute un lien depuis une entrée LLDP."""
        link = Link.create(local_device, local_port, remote_device, remote_port)
        self.add_link(link)
        # S'assurer que les deux nœuds existent
        self.get_or_create_node(local_device)
        self.get_or_create_node(remote_device)
        return link

    def register_interface_ip(self, device: str, iface: Interface) -> None:
        """Met à jour l'index IP quand une interface reçoit une adresse."""
        if iface.ip_address:
            self._ip_index[iface.ip_address] = (device, iface.name)

    def add_route(self, device: str, route: RouteEntry) -> None:
        self._routes[device].append(route)

    def add_arp_entry(self, device: str, ip: str, port: str) -> None:
        self._arp[device][ip] = port

    #  Requêtes 

    def get_node(self, name: str) -> Node | None:
        return self._nodes.get(name)

    def all_nodes(self) -> list[str]:
        return list(self._nodes.keys())

    def all_links(self) -> list[Link]:
        return list(self._links)

    def neighbors(self, device: str) -> set[str]:
        """Voisins directs d'un device (via liens L2)."""
        return self._adj.get(device, set())

    def links_of(self, device: str) -> list[Link]:
        """Tous les liens impliquant un device."""
        return [l for l in self._links if l.involves(device)]

    def links_up_of(self, device: str) -> list[Link]:
        """
        Liens d'un device dont l'interface locale est UP.
        Utilisé par tb_s4a_topo_solver pour la reconstruction.
        """
        node = self._nodes.get(device)
        if node is None:
            return self.links_of(device)   # fallback sans info interface

        result = []
        for link in self.links_of(device):
            # Trouver le port local
            local_port = link.src_port if link.src_device == device else link.dst_port
            iface = node.get_interface(local_port)
            if iface is None or iface.state == InterfaceState.UNKNOWN or iface.is_up:
                result.append(link)
        return result

    def get_routes(self, device: str) -> list[RouteEntry]:
        return self._routes.get(device, [])

    def get_next_hop(self, device: str, destination_ip: str) -> str | None:
        """
        Trouve le next hop pour atteindre une IP depuis un device.
        Longest prefix match simplifie.
        """
        try:
            dest = ipaddress.ip_address(destination_ip)
        except ValueError:
            return None

        best_prefix = -1
        best_hop    = None

        for route in self._routes.get(device, []):
            try:
                net = ipaddress.ip_network(route.destination, strict=False)
                if dest in net and net.prefixlen > best_prefix:
                    best_prefix = net.prefixlen
                    best_hop    = route.next_hop
            except ValueError:
                continue

        return best_hop

    def get_neighbor_for_ip(self, device: str, ip: str) -> str | None:
        """
        Retourne le device voisin qui possede une interface avec cette IP.
        Utilise pour transformer next_hop IP -> nom de device.
        """
        # 1. Lookup O(1) dans l'index IP
        entry = self._ip_index.get(ip)
        if entry and entry[0] != device:
            return entry[0]

        # 2. Trouve l'interface locale dont le subnet contient cette IP
        #    puis retourne le voisin LLDP sur cette interface
        local_node = self._nodes.get(device)
        if local_node:
            matching_port = None
            for iface in local_node.interfaces.values():
                if iface.ip_address and iface.prefix_len:
                    try:
                        net = ipaddress.ip_network(
                            f"{iface.ip_address}/{iface.prefix_len}", strict=False
                        )
                        if ipaddress.ip_address(ip) in net:
                            matching_port = iface.name
                            break
                    except ValueError:
                        continue

            if matching_port:
                for link in self._links:
                    if link.involves(device):
                        local_port = link.src_port if link.src_device == device else link.dst_port
                        neighbor = link.dst_device if link.src_device == device else link.src_device
                        if matching_port == local_port or local_port.endswith(matching_port) or matching_port.endswith(local_port):
                            return neighbor

        # 3. Cherche dans la table ARP du device : IP -> port -> voisin
        arp_table = self._arp.get(device, {})
        if ip in arp_table:
            arp_port = arp_table[ip]
            for neighbor in self.neighbors(device):
                for link in self._links:
                    if link.involves(device) and link.involves(neighbor):
                        local_port = link.src_port if link.src_device == device else link.dst_port
                        if arp_port == local_port or arp_port in local_port or local_port in arp_port:
                            return neighbor
        return None

    #  Algorithmes de graphe 

    def bfs_path(
        self,
        source:      str,
        destination: str,
        forbidden:   set[str] | None = None,
    ) -> list[str] | None:
        """
        BFS pour trouver le chemin L2 le plus court entre deux devices.
        Utilisé quand le graphe de routage n'est pas disponible.

        Args:
            source:      Device de départ.
            destination: Device d'arrivée.
            forbidden:   Devices à exclure (ex: nœuds connus inaccessibles).

        Returns:
            Liste de devices [source, ..., destination] ou None si pas de chemin.
        """
        if source not in self._adj and source not in self._nodes:
            return None
        if source == destination:
            return [source]

        forbidden = forbidden or set()
        visited   = {source}
        queue     = deque([[source]])

        while queue:
            path = queue.popleft()
            node = path[-1]

            for neighbor in self._adj.get(node, set()):
                if neighbor in visited or neighbor in forbidden:
                    continue
                new_path = path + [neighbor]
                if neighbor == destination:
                    return new_path
                visited.add(neighbor)
                queue.append(new_path)

        return None

    def routing_path(
        self,
        source:         str,
        destination_ip: str,
        max_hops:       int = 20,
    ) -> list[str] | None:
        """
        Suit les tables de routage pour trouver le chemin vers une IP.
        Simule le comportement réel du routage IP (next-hop traversal).

        Args:
            source:         Device de départ.
            destination_ip: IP destination.
            max_hops:       Limite pour détecter les boucles.

        Returns:
            Liste de devices [source, ..., destination_device] ou None.
        """
        path    = [source]
        current = source
        visited = {source}

        for _ in range(max_hops):
            next_hop_ip = self.get_next_hop(current, destination_ip)
            if next_hop_ip is None:
                # Pas de route — chemin incomplet
                return path if len(path) > 1 else None

            # Traduire IP → device name
            next_device = self.get_neighbor_for_ip(current, next_hop_ip)
            if next_device is None:
                # IP connue mais device inconnu — chemin partiel
                return path

            if next_device in visited:
                # Boucle détectée
                return None

            path.append(next_device)
            visited.add(next_device)

            # Vérifier si la destination est sur ce device
            node = self._nodes.get(next_device)
            if node:
                for iface in node.interfaces.values():
                    if iface.ip_address == destination_ip:
                        return path

            current = next_device

        return None     # max_hops dépassé

    def format_path(self, path: list[str]) -> str:
        """Formate un chemin au format Track B : 'A->B->C'"""
        return "->".join(path)

    def format_topology_links(self, device: str) -> str:
        """
        Formate les liens UP d'un device au format Track B topology.
        'LocalNode(port)->RemoteNode(port)' — une ligne par lien, trié.
        """
        links = self.links_up_of(device)
        lines = sorted(link.format_topo(device) for link in links)
        return "\n".join(lines)

    #  Debug

    def summary(self) -> dict:
        return {
            "nodes": len(self._nodes),
            "links": len(self._links),
            "devices_with_routes": len(self._routes),
            "devices_with_arp": len(self._arp),
        }

    def __repr__(self) -> str:
        s = self.summary()
        return (f"NetworkGraph({s['nodes']} nodes, {s['links']} links, "
                f"{s['devices_with_routes']} routed)")
