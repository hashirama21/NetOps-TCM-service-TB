"""
trackb/knowledge/fault_catalog.py
-----------------------------------
Catalogue des types de pannes réseau Track B.

Source : texte exact des questions FAULT (Q17-Q50) du test.json.
Ces catégories sont universelles — elles s'appliquent à tout réseau IP.

Utilisé par :
  tb_s4c_fault_solver.py  → identifier le type de panne depuis l'état collecté
  tb_s5_validator.py      → valider que le format de sortie correspond
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from enum import Enum


class RoutingFaultType(str, Enum):
    """13 types de pannes de routage — texte exact requis dans la réponse."""
    BLACKHOLE_ROUTE           = "blackhole route"
    MISSING_STATIC_ROUTE      = "missing static route"
    STATIC_ROUTE_ERROR        = "static route error"
    ARP_CONFIG_ERROR          = "ARP configuration error"
    ROUTING_LOOP              = "routing loop"
    BGP_CONFIG_ERROR          = "BGP configuration error"
    OSPF_CONFIG_ERROR         = "OSPF configuration error"
    LOOPBACK_IP_CONFLICT      = "loopback IP configuration conflict"
    VXLAN_CONFIG_ERROR        = "VXLAN configuration error"
    L3VPN_CONFIG_ERROR        = "L3VPN configuration error"
    L2VPN_CONFIG_ERROR        = "L2VPN configuration error"
    ISIS_CONFIG_ERROR         = "IS-IS configuration error"
    SRV6_TUNNEL_ERROR         = "SRV6-Policy tunnel planning error"


class PortFaultType(str, Enum):
    """7 types de pannes de port — texte exact requis dans la reponse."""
    SHUTDOWN                  = "shutdown"
    INTERFACE_IP_ERROR        = "interface IP error"
    TRAFFIC_CONGESTION        = "traffic congestion on port bandwidth"
    MAC_ADDRESS_ERROR         = "MAC address configuration error"
    VPN_CONFIG_MISSING        = "VPN configuration missing"
    OSPF_PORT_CONFIG_ERROR    = "OSPF port configuration error"
    MTU_CONFIG_ERROR          = "MTU value configuration error"


@dataclass(frozen=True)
class RoutingFault:
    """Une panne de routage identifiée."""
    node:        str               # Nom du device en panne
    destination: str               # IP de destination affectée
    fault_type:  RoutingFaultType  # Type de panne

    def format(self) -> str:
        """Format Track B : 'fault-node;destination-IP;fault-reason'"""
        return f"{self.node};{self.destination};{self.fault_type.value}"


@dataclass(frozen=True)
class PortFault:
    """Une panne de port identifiée."""
    node:       str             # Nom du device en panne
    port:       str             # Interface en panne (ex: GE1/0/1)
    fault_type: PortFaultType   # Type de panne

    def format(self) -> str:
        """Format Track B : 'fault-node;fault-port;fault-reason'"""
        return f"{self.node};{self.port};{self.fault_type.value}"


# ── Détecteurs déterministes 
# Règles simples applicables avant le LLM — pour les cas évidents.

@dataclass
class FaultDetectionResult:
    routing_faults: list[RoutingFault] = field(default_factory=list)
    port_faults:    list[PortFault]    = field(default_factory=list)
    needs_llm:      bool = False
    llm_hint:       str  = ""

    def add_routing(self, fault: RoutingFault) -> None:
        if fault not in self.routing_faults:
            self.routing_faults.append(fault)

    def add_port(self, fault: PortFault) -> None:
        if fault not in self.port_faults:
            self.port_faults.append(fault)

    def has_findings(self) -> bool:
        return bool(self.routing_faults or self.port_faults)

    def format_all(self) -> str:
        """
        Formate toutes les pannes au format Track B.
        Une panne par ligne, pas de ligne vide, pas d'espace superflu.
        """
        lines = []
        for f in self.routing_faults:
            lines.append(f.format())
        for f in self.port_faults:
            lines.append(f.format())
        return "\n".join(lines)


class DeterministicFaultChecker:
    """
    Vérifications déterministes pour les pannes évidentes.
    Ne nécessite pas de LLM — réduction du coût en appels API.
    """

    @staticmethod
    def check_shutdown_ports(
        device_name: str,
        interface_output: str,
    ) -> list[PortFault]:
        """Détecte les interfaces en état admin-down (shutdown)."""
        faults = []
        lines = interface_output.split('\n')
        for line in lines:
            line_lower = line.lower()
            # Pattern 1: Cisco/H3C "administratively down"
            if 'admin' in line_lower and 'down' in line_lower:
                parts = line.split()
                if parts:
                    port = parts[0].strip()
                    if '/' in port or 'eth' in port.lower():
                        faults.append(PortFault(
                            node=device_name,
                            port=port,
                            fault_type=PortFaultType.SHUTDOWN,
                        ))
            # Pattern 2: Huawei interface brief — "*down" in PHY column = administratively down
            # Format: "GE1/0/0    *down    down    0%    0%    0    0"
            elif re.search(r'^\s*\S+\s+\*down\b', line):
                parts = line.split()
                if parts:
                    port = parts[0].strip()
                    if '/' in port or 'eth' in port.lower():
                        faults.append(PortFault(
                            node=device_name,
                            port=port,
                            fault_type=PortFaultType.SHUTDOWN,
                        ))
        return faults

    @staticmethod
    def check_missing_route(
        device_name:    str,
        destination_ip: str,
        routing_output: str,
    ) -> RoutingFault | None:
        """Detecte l'absence d'une route vers une destination."""
        # Parse toutes les destinations dans la table de routage
        cidr_pattern = re.compile(r'\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d{1,2})\b')
        found_routes = cidr_pattern.findall(routing_output)

        # Verifier si la destination exacte ou un superset couvre l'IP
        try:
            dest = ipaddress.ip_address(destination_ip)
            for route_cidr in found_routes:
                try:
                    net = ipaddress.ip_network(route_cidr, strict=False)
                    if dest in net:
                        return None
                except ValueError:
                    continue
            # Route par defaut couvre tout
            for route_cidr in found_routes:
                if "0.0.0.0/0" in route_cidr:
                    return None
        except ValueError:
            if destination_ip in routing_output or "default" in routing_output.lower():
                return None

        return RoutingFault(
            node=device_name,
            destination=destination_ip,
            fault_type=RoutingFaultType.MISSING_STATIC_ROUTE,
        )

    @staticmethod
    def check_ospf_neighbor_down(
        device_name:   str,
        ospf_output:   str,
        expected_peers: list[str],
    ) -> list[RoutingFault]:
        """Détecte les voisins OSPF manquants."""
        faults = []
        for peer_ip in expected_peers:
            if peer_ip not in ospf_output:
                faults.append(RoutingFault(
                    node=device_name,
                    destination=peer_ip,
                    fault_type=RoutingFaultType.OSPF_CONFIG_ERROR,
                ))
        return faults


# ── Prompt LLM pour FAULT 

FAULT_ANALYSIS_PROMPT = """\
You are an expert network engineer analyzing IP network faults.

## Network state collected from devices
{network_state}

## Task
{question}

## Fault types you can report

Routing faults (format: node;destination-IP;fault-reason):
{routing_fault_types}

Port faults (format: node;port;fault-reason):
{port_fault_types}

## Rules
- Report ONLY faults that are clearly evidenced by the collected data
- One fault per line, no blank lines, no extra whitespace
- Use EXACTLY the fault reason strings listed above
- If multiple fault reasons apply to the same node/destination, output each on a separate line
- Do not explain, do not add context — output only the fault lines

Output:"""


def build_fault_prompt(question: str, network_state: str) -> str:
    """Construit le prompt LLM pour l'analyse de pannes."""
    routing_types = "\n".join(
        f"  - {ft.value}" for ft in RoutingFaultType
    )
    port_types = "\n".join(
        f"  - {ft.value}" for ft in PortFaultType
    )
    return FAULT_ANALYSIS_PROMPT.format(
        network_state=network_state,
        question=question,
        routing_fault_types=routing_types,
        port_fault_types=port_types,
    )
