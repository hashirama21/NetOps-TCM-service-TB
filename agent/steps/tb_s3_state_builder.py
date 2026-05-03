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
from utils.logger import get_logger

log = get_logger(__name__)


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

                elif "interface description" in cmd_lower:
                    self._parse_interface_description(graph, device, output)

                elif "ip interface brief" in cmd_lower or "ip int brief" in cmd_lower:
                    self._parse_ip_interface_brief(graph, device, output)

                elif "interface brief" in cmd_lower:
                    self._parse_interface_brief(graph, device, vendor, output)

                elif "ip routing" in cmd_lower or "ip route" in cmd_lower:
                    self._parse_routing_table(graph, device, vendor, output)

                elif "arp" in cmd_lower:
                    self._parse_arp_table(graph, device, output)

                elif "ospf peer" in cmd_lower or "ospf neighbor" in cmd_lower:
                    self._parse_ospf_neighbors(graph, device, output)

        # Fallback: creer des liens seulement si LLDP n'a pas produit assez de liens
        if not graph.all_links():
            self._infer_links_from_routing(graph, state)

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
        Local Interface   Exptime(s)   Neighbor Interface   Neighbor Device
        GE1/0/0           101          GE1/0/4              Gamma-Portal-01

        Le dernier element est toujours le nom du device distant.
        Le port distant est le deuxieme element contenant '/'.
        """
        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line or any(h in line for h in
                               ['Local Interface', 'LocalPort', 'Exp', '---', 'Total', 'neighbor brief']):
                continue

            parts = line.split()
            if len(parts) < 4:
                continue

            local_port = parts[0]
            if '/' not in local_port:
                continue

            # Le dernier element est le device distant
            remote_device = parts[-1]
            if not re.match(r'^[A-Z][a-zA-Z0-9-]+', remote_device):
                continue

            # Le port distant = deuxieme element contenant '/' (excluant parts[0])
            remote_port = None
            for p in parts[1:-1]:
                if '/' in p:
                    remote_port = p
                    break

            if not remote_port:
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
            if len(parts) < 4:
                continue

            remote_device = parts[0]
            if not re.match(r'^[A-Z][a-zA-Z0-9-]+', remote_device):
                continue

            local_port = parts[1]

            remote_port = None
            for i in range(len(parts) - 1, 1, -1):
                if '/' in parts[i]:
                    remote_port = parts[i]
                    break

            if not remote_port:
                continue

            graph.add_link_from_lldp(
                local_device, local_port,
                remote_device, remote_port,
            )

    @staticmethod
    def _parse_interface_description(
        graph:  NetworkGraph,
        device: str,
        output: str,
    ) -> None:
        """
        Parse les descriptions d'interface pour extraire les liens.

        Format 1 : 'From_LocalDevice_LocalPort_To_RemoteDevice_RemotePort'
        Example : 'From_Beta-Portal-02_GE1/0/1_To_Beta-Axis-01_GE1/0/1'

        Format 2 : 'To-RemoteDevice-RemotePort' (avec tirets)
        Example : 'To-Janus-Prime-02-GE1/0/3' ou 'To-Spine2-GE1/0/2'
        """
        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line or 'Interface' in line or 'PHY' in line:
                continue

            parts = line.split()
            if len(parts) < 3:
                continue

            local_port = parts[0]
            # Strip speed suffix: GE1/0/2(10G) → GE1/0/2
            local_port = re.sub(r'\(\w+\)$', '', local_port)
            if '/' not in local_port and 'Loop' not in local_port and 'MEth' not in local_port and 'NULL' not in local_port:
                continue

            # Verifier l'etat physique — ne prendre que les interfaces UP
            phy_state = parts[1].lower() if len(parts) > 1 else ''
            if not phy_state.startswith('up'):
                continue

            description = ' '.join(parts[2:]) if len(parts) > 2 else ''

            # Format 1 : To_RemoteDevice_RemotePort (underscores)
            desc_match = re.search(r'To_([A-Z][a-z]+(?:-[A-Za-z]+)+-\d+)_([A-Z][a-zA-Z0-9/]+)', line)
            if desc_match:
                remote_device = desc_match.group(1)
                remote_port = desc_match.group(2)
                graph.add_link_from_lldp(device, local_port, remote_device, remote_port)
                continue

            # Format 2 : To-RemoteDevice-RemotePort (tirets ou espace apres "to")
            # Handles: "To-Janus-Prime-02-GE1/0/4" and "to Janus-Prime-01-GE1/0/5"
            desc_match2 = re.search(r'[Tt]o[-\s](.+?)-((?:GE|FE|XGE|10GE|Eth-Trunk)\d[\d/]*)$', description)
            if desc_match2:
                remote_device = desc_match2.group(1)
                remote_port = desc_match2.group(2)
                graph.add_link_from_lldp(device, local_port, remote_device, remote_port)
                continue

            # Format 3 : To-DeviceName (sans port distant)
            # e.g. "To-PX1", "To-PSS" — crée le lien avec port distant inconnu
            desc_match3 = re.search(r'[Tt]o[-\s]([A-Z][a-zA-Z0-9]+(?:-[A-Za-z0-9]+)*)\s*$', description)
            if desc_match3:
                remote_device = desc_match3.group(1)
                graph.add_link_from_lldp(device, local_port, remote_device, local_port)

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

    @staticmethod
    def _parse_ip_interface_brief(
        graph:  NetworkGraph,
        device: str,
        output: str,
    ) -> None:
        """
        Parse 'display ip interface brief' pour extraire les IPs des interfaces.

        Format Huawei :
        Interface                   IP Address/Mask    Physical Protocol VPN
        GE1/0/1                     192.168.65.146/30  up       up       --
        GE1/0/2                     192.168.65.150/30  up       up       --
        LoopBack1                   192.168.66.36/32   up       up(s)    --
        MEth0/0/0                   unassigned         up       down     --
        """
        node = graph.get_or_create_node(device)

        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if not line or 'Interface' in line or 'number of interface' in line.lower():
                continue

            parts = line.split()
            if len(parts) < 2:
                continue

            iface_name = parts[0]
            if '/' not in iface_name and 'LoopBack' not in iface_name and 'Loopback' not in iface_name and 'Lo' != iface_name[:2]:
                continue

            ip_mask = parts[1]
            if ip_mask.lower() == 'unassigned':
                continue

            ip_match = re.match(r'(\d+\.\d+\.\d+\.\d+)/(\d+)', ip_mask)
            if not ip_match:
                continue

            ip_address = ip_match.group(1)
            prefix_len = int(ip_match.group(2))

            # Update existing interface or create new one
            existing = node.interfaces.get(iface_name)
            if existing:
                existing.ip_address = ip_address
                existing.prefix_len = prefix_len
            else:
                existing = Interface(
                    name=iface_name,
                    ip_address=ip_address,
                    prefix_len=prefix_len,
                    state=InterfaceState.UNKNOWN,
                )
                node.add_interface(existing)
            # Mettre a jour l'index IP du graphe
            graph.register_interface_ip(device, existing)
    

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

        Huawei : '10.1.1.0/24  Static  60   0   RD  192.168.1.1   GE1/0/1'
        Cisco  : 'O    10.1.1.0/24 [110/2] via 192.168.1.1'
        H3C    : similaire Huawei
        """
        cidr_match = re.search(r'(\d+\.\d+\.\d+\.\d+/\d+)', line)
        if not cidr_match:
            return None

        destination = cidr_match.group(1)

        nh_match = re.search(r'via\s+(\d+\.\d+\.\d+\.\d+)', line, re.IGNORECASE)
        if nh_match:
            next_hop = nh_match.group(1)
        else:
            ips = re.findall(r'(\d+\.\d+\.\d+\.\d+)', line)
            dest_base = destination.split('/')[0]
            filtered_ips = [ip for ip in ips if ip != dest_base]
            if filtered_ips:
                next_hop = filtered_ips[-1]
            else:
                next_hop = None

        # Extraire l'interface (format Huawei : dernier token avec '/')
        interface = None
        iface_match = re.search(r'((?:GE|FE|Ethernet|Eth|XGE|10GE)\S+)', line)
        if iface_match:
            interface = iface_match.group(1)

        proto = "static"
        line_upper = line.upper()
        if "OSPF" in line_upper or line.startswith("O "):
            proto = "ospf"
        elif "BGP" in line_upper or line.startswith("B "):
            proto = "bgp"
        elif "DIRECT" in line_upper or "CONN" in line_upper:
            proto = "direct"

        if next_hop is None and proto != "direct":
            return None

        return RouteEntry(
            destination=destination,
            next_hop=next_hop,
            interface=interface,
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

    @staticmethod
    def _infer_links_from_routing(
        graph: NetworkGraph,
        state: CollectedState,
    ) -> None:
        """
        Fallback: creer des liens a partir du routing table + IP interface brief
        quand LLDP n'est pas disponible.

        Strategie:
        1. Pour chaque device avec routing table, extraire les routes Direct
        2. Pour chaque route Direct, trouver le subnet et l'interface locale
        3. Chercher d'autres devices avec une IP dans le meme subnet
        4. Creer un lien entre les deux devices
        """
        import ipaddress

        # Construire un mapping IP -> (device, interface)
        ip_to_device: dict[str, tuple[str, str]] = {}
        for device, outputs in state.cli_outputs.items():
            for cmd, output in outputs.items():
                if "ip interface brief" in cmd.lower() or "ip int brief" in cmd.lower():
                    for line in output.split('\n'):
                        ip_match = re.search(r'(\d+\.\d+\.\d+\.\d+/\d+)', line)
                        if ip_match:
                            ip_mask = ip_match.group(1)
                            ip = ip_mask.split('/')[0]
                            # Trouver l'interface
                            iface_match = re.search(r'((?:GE|FE|Ethernet|Eth|XGE|Vbdif|Vlanif|Gigabit)\S+)', line)
                            if iface_match:
                                ip_to_device[ip] = (device, iface_match.group(1))

        # Pour chaque device avec routing table, trouver les connexions
        for device, outputs in state.cli_outputs.items():
            for cmd, output in outputs.items():
                if "ip routing" not in cmd.lower() and "ip route" not in cmd.lower():
                    continue

                # Extraire les routes Direct
                for line in output.split('\n'):
                    if 'Direct' not in line:
                        continue

                    cidr_match = re.search(r'(\d+\.\d+\.\d+\.\d+/\d+)', line)
                    if not cidr_match:
                        continue

                    subnet_str = cidr_match.group(1)
                    try:
                        subnet = ipaddress.ip_network(subnet_str, strict=False)
                    except ValueError:
                        continue

                    # Trouver l'interface locale
                    iface_match = re.search(r'((?:GE|FE|Ethernet|Eth|XGE)\S+)', line)
                    if not iface_match:
                        continue

                    local_iface = iface_match.group(1)

                    # Chercher d'autres devices avec une IP dans ce subnet
                    for ip, (remote_device, remote_iface) in ip_to_device.items():
                        if remote_device == device:
                            continue
                        try:
                            if ipaddress.ip_address(ip) in subnet:
                                # Creer le lien
                                graph.add_link_from_lldp(
                                    device, local_iface,
                                    remote_device, remote_iface,
                                )
                        except ValueError:
                            continue
