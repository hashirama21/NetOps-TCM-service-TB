"""
trackb/agent/steps/tb_s3_state_builder.py
-------------------------------------------
Étape 3 : Construction de l'état réseau depuis les outputs CLI bruts.

Transforme CollectedState (outputs CLI texte) → NetworkGraph (structure Python).

Parsers implémentés :
  - LLDP Huawei/Cisco/H3C → liens physiques (Node + Link)
  - Interface brief Huawei/Cisco/H3C → état des ports (UP/DOWN)
  - IP routing table Huawei/Cisco/H3C → routes (RouteEntry)
  - ARP table → résolution IP → device

Design : parsers robustes face aux variations de format
(espaces multiples, headers variables, lignes tronquées).
Toujours retourner un graphe même partiel plutôt que lever une exception.
"""

from __future__ import annotations

import re
from typing import Optional

from agent.steps.tb_s1_parser import ParsedQuestion
from agent.steps.tb_s2_collector import CollectedState
from knowledge.ip_commands import CLIAction, Vendor, get_command
from knowledge.network_graph import (
    Interface, InterfaceState, Link, NetworkGraph, Node, RouteEntry,
)


class NetworkStateBuilder:
    """
    Construit un NetworkGraph depuis les outputs CLI collectés.

    Usage :
        builder = NetworkStateBuilder()
        graph = builder.run(collected_state, parsed_question)
    """

    def run(
        self,
        state:  CollectedState,
        parsed: ParsedQuestion,
    ) -> NetworkGraph:
        """Point d'entrée — construit le graphe complet."""
        graph = NetworkGraph()

        for device, outputs in state.cli_outputs.items():
            vendor_str = state.vendors.get(device, "huawei")
            try:
                vendor = Vendor.from_str(vendor_str)
            except ValueError:
                vendor = Vendor.HUAWEI

            # S'assurer que le nœud existe
            graph.get_or_create_node(device, vendor_str)

            # Parser chaque type de sortie
            for cmd, output in outputs.items():
                if not output or not output.strip():
                    continue

                cmd_lower = cmd.lower()

                if "lldp" in cmd_lower:
                    self._parse_lldp(graph, device, vendor, output)

                elif "interface brief" in cmd_lower or "interface brief" in cmd_lower:
                    self._parse_interface_brief(graph, device, vendor, output)

                elif "ip routing" in cmd_lower or "ip route" in cmd_lower:
                    self._parse_routing_table(graph, device, vendor, output)

                elif "arp" in cmd_lower:
                    self._parse_arp_table(graph, device, output)

                elif "ospf peer" in cmd_lower or "ospf neighbor" in cmd_lower:
                    self._parse_ospf_neighbors(graph, device, output)

        return graph


    def _parse_lldp(
        self,
        graph:  NetworkGraph,
        device: str,
        vendor: Vendor,
        output: str,
    ) -> None:
        """Dispatch vers le bon parser LLDP selon le vendor."""
        if vendor == Vendor.CISCO:
            self._parse_lldp_cisco(graph, device, output)
        else:
            self._parse_lldp_huawei_h3c(graph, device, output)

    def _parse_lldp_huawei_h3c(
        self,
        graph:        NetworkGraph,
        local_device: str,
        output:       str,
    ) -> None:
        """
        Parse la sortie LLDP Huawei / H3C.

        Format Huawei 'display lldp neighbor brief' :
        LocalPort       Exp(s)  Age(s)  Neighbor-name     NeighborPort
        GE1/0/1         120     100     Beta-Axis-01       GE0/0/1
        GE1/0/2         120     100     Alpha-Center-02    GE2/0/0

        Format H3C similaire avec légères variations.
        """
        lines = output.strip().split('\n')
        for line in lines:
            # Ignorer les headers et les lignes vides
            line = line.strip()
            if not line or any(h in line for h in
                               ['LocalPort', 'Exp(s)', '---', 'Total']):
                continue

            parts = line.split()
            if len(parts) < 4:
                continue

            # Extraire local_port, remote_device, remote_port
            local_port  = parts[0]
            # Le nom du device peut contenir des tirets — heuristique : dernier champ
            # avant le port (qui contient toujours un '/')
            # Format : local_port  exp  age  remote_name  remote_port
            remote_port = parts[-1]
            # Le nom du device peut être multi-mots mais en pratique est un token unique
            remote_device = parts[-2] if len(parts) >= 5 else parts[3]

            if '/' not in local_port or '/' not in remote_port:
                continue
            if not re.match(r'^[A-Z][a-z]+', remote_device):
                continue

            graph.add_link_from_lldp(
                local_device, local_port,
                remote_device, remote_port,
            )

    def _parse_lldp_cisco(
        self,
        graph:        NetworkGraph,
        local_device: str,
        output:       str,
    ) -> None:
        """
        Parse la sortie LLDP Cisco.

        Format 'show lldp neighbors' :
        Device ID          Local Intf     Hold-time  Capability   Port ID
        Beta-Axis-01       Gi0/1          120        R            Gi0/2
        """
        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line or any(h in line.lower() for h in
                               ['device id', 'capability', '---', 'total']):
                continue

            parts = line.split()
            if len(parts) < 5:
                continue

            remote_device = parts[0]
            local_port    = parts[1]
            remote_port   = parts[-1]

            if not re.match(r'^[A-Z][a-z]+', remote_device):
                continue
            if '/' not in local_port and '/' not in remote_port:
                continue

            graph.add_link_from_lldp(
                local_device, local_port,
                remote_device, remote_port,
            )

    def _parse_interface_brief(
        self,
        graph:  NetworkGraph,
        device: str,
        vendor: Vendor,
        output: str,
    ) -> None:
        node = graph.get_or_create_node(device)

        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line:
                continue

            if vendor == Vendor.CISCO:
                iface = self._parse_interface_line_cisco(line)
            else:
                iface = self._parse_interface_line_huawei(line)

            if iface:
                node.add_interface(iface)

    @staticmethod
    def _parse_interface_line_huawei(line: str) -> Optional[Interface]:
        """
        Format Huawei 'display interface brief' :
        GE1/0/1         UP        UP        10GE    1000     full
        GE1/0/2         DOWN      DOWN      10GE    --       --
        GE1/0/3         UP        UP(s)     10GE    --       --
        """
        parts = line.split()
        if len(parts) < 2:
            return None

        name = parts[0]
        if '/' not in name and 'Loopback' not in name and 'loop' not in name.lower():
            return None

        # État physique et protocole
        phy_state = parts[1].upper() if len(parts) > 1 else "UNKNOWN"
        state = InterfaceState.UP if phy_state.startswith("UP") else InterfaceState.DOWN
        if "ADMIN" in phy_state or "administratively" in line.lower():
            state = InterfaceState.ADMIN_DOWN

        return Interface(name=name, state=state)

    @staticmethod
    def _parse_interface_line_cisco(line: str) -> Optional[Interface]:
        """
        Format Cisco 'show interface brief' :
        Gi0/0   up    up    ...
        Gi0/1   administratively down   down  ...
        """
        parts = line.split()
        if len(parts) < 2:
            return None

        name = parts[0]
        if not any(prefix in name for prefix in
                   ['Gi', 'Fa', 'Te', 'Et', 'Lo', 'Vl', 'Se']):
            return None

        line_lower = line.lower()
        if 'administratively down' in line_lower:
            state = InterfaceState.ADMIN_DOWN
        elif 'up' in line_lower:
            state = InterfaceState.UP
        else:
            state = InterfaceState.DOWN

        return Interface(name=name, state=state)
    

    def _parse_routing_table(
        self,
        graph:  NetworkGraph,
        device: str,
        vendor: Vendor,
        output: str,
    ) -> None:
        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line:
                continue

            route = self._parse_route_line(line, vendor)
            if route:
                graph.add_route(device, route)

    @staticmethod
    def _parse_route_line(line: str, vendor: Vendor) -> Optional[RouteEntry]:
        """
        Parse une ligne de table de routage.

        Huawei : '10.1.1.0/24  Direct  0   GE1/0/1   192.168.1.1'
        Cisco  : 'O    10.1.1.0/24 [110/2] via 192.168.1.1'
        H3C    : similaire Huawei
        """
        # Pattern CIDR destination
        cidr_match = re.search(r'(\d+\.\d+\.\d+\.\d+/\d+)', line)
        if not cidr_match:
            return None

        destination = cidr_match.group(1)

        # Next-hop IP
        nh_match = re.search(r'via\s+(\d+\.\d+\.\d+\.\d+)', line, re.IGNORECASE)
        if not nh_match:
            # Huawei : le next-hop est souvent le dernier champ IP
            ips = re.findall(r'(\d+\.\d+\.\d+\.\d+)', line)
            if len(ips) >= 2:
                next_hop = ips[-1]
            elif len(ips) == 1 and ips[0] != destination.split('/')[0]:
                next_hop = ips[0]
            else:
                return None
        else:
            next_hop = nh_match.group(1)

        # Protocole
        proto = "static"
        line_upper = line.upper()
        if "OSPF" in line_upper or line.startswith("O "):
            proto = "ospf"
        elif "BGP" in line_upper or line.startswith("B "):
            proto = "bgp"
        elif "DIRECT" in line_upper or "CONN" in line_upper:
            proto = "direct"

        return RouteEntry(
            destination=destination,
            next_hop=next_hop,
            protocol=proto,
        )


    @staticmethod
    def _parse_arp_table(
        graph:  NetworkGraph,
        device: str,
        output: str,
    ) -> None:
        """
        Parse la table ARP pour résoudre IP → port local.

        Huawei 'display arp all' :
        192.168.1.1   54-89-98-AB-CD-EF   GE1/0/1   Dynamic   ...
        """
        lines = output.strip().split('\n')
        for line in lines:
            parts = line.split()
            if len(parts) < 3:
                continue

            ip_match = re.match(r'(\d+\.\d+\.\d+\.\d+)', parts[0])
            if not ip_match:
                continue

            ip = ip_match.group(1)

            # Trouver l'interface (contient '/')
            port = None
            for p in parts[2:]:
                if '/' in p:
                    port = p
                    break

            if port:
                graph.add_arp_entry(device, ip, port)


    @staticmethod
    def _parse_ospf_neighbors(
        graph:  NetworkGraph,
        device: str,
        output: str,
    ) -> None:
        """
        Extrait les IPs des voisins OSPF pour enrichir le graphe.
        Huawei 'display ospf peer' : 'Neighbor-id  Pri  State  Dead-time  Interface'
        """
        lines = output.strip().split('\n')
        for line in lines:
            parts = line.split()
            if not parts:
                continue
            ip_match = re.match(r'(\d+\.\d+\.\d+\.\d+)', parts[0])
            if ip_match:
                neighbor_ip = ip_match.group(1)
                graph.add_arp_entry(device, neighbor_ip, "ospf-peer")
