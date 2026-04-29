"""
trackb/knowledge/ip_commands.py
--------------------------------
Mapping vendor → commandes CLI pour les 3 vendors du challenge.

Source : README.md Track B (tableau exhaustif des commandes).

Pattern : enum d'actions + fonction get_command(vendor, action) → str.
Aucun device hardcodé — le vendor est découvert dynamiquement au runtime.

Utilisé par : tb_s2_collector.py pour choisir la bonne commande
selon le vendor retourné par chaque réponse API.
"""

from __future__ import annotations
from enum import Enum


class Vendor(str, Enum):
    HUAWEI = "huawei"
    CISCO  = "cisco"
    H3C    = "h3c"

    @classmethod
    def from_str(cls, s: str) -> "Vendor":
        """Parse une string vendor retournée par l'API."""
        s = s.strip().lower()
        if s == "huawei":   return cls.HUAWEI
        if s in ("cisco", "cisco_ios", "cisco_nxos"): return cls.CISCO
        if s in ("h3c", "comware"): return cls.H3C
        raise ValueError(f"Vendor inconnu : '{s}'")


class CLIAction(str, Enum):
    """Actions CLI disponibles — indépendantes du vendor."""
    # Infrastructure
    RUNNING_CONFIG       = "running_config"
    LOG_BUFFER           = "log_buffer"
    ALARM_ACTIVE         = "alarm_active"
    MEMORY_USAGE         = "memory_usage"
    # Voisinage / topologie
    LLDP_NEIGHBORS       = "lldp_neighbors"
    INTERFACE_BRIEF      = "interface_brief"
    INTERFACE_DESC       = "interface_desc"
    IP_INTERFACE_BRIEF   = "ip_interface_brief"
    LINK_AGGREGATION     = "link_aggregation"
    # Layer 2
    VLAN_STATUS          = "vlan_status"
    MAC_TABLE            = "mac_table"
    STP_BRIEF            = "stp_brief"
    # ARP / voisins L3
    ARP_TABLE            = "arp_table"
    IPV6_NEIGHBORS       = "ipv6_neighbors"
    # Routage
    IP_ROUTING_TABLE     = "ip_routing_table"
    IP_ROUTING_VRF       = "ip_routing_vrf"       # param: vrf_name
    IPV6_ROUTING_TABLE   = "ipv6_routing_table"
    # OSPF
    OSPF_NEIGHBORS       = "ospf_neighbors"
    OSPF_ROUTING         = "ospf_routing"
    OSPF_LSDB            = "ospf_lsdb"
    # BGP
    BGP_EVPN             = "bgp_evpn"
    BGP_VPNV4            = "bgp_vpnv4"
    # VXLAN
    VXLAN_TUNNEL         = "vxlan_tunnel"
    VXLAN_TROUBLESHOOT   = "vxlan_troubleshoot"
    # HA & Forwarding
    VRRP_VERBOSE         = "vrrp_verbose"
    BFD_SESSIONS         = "bfd_sessions"
    # DHCP
    DHCP_POOL            = "dhcp_pool"
    # SRv6
    SRV6_POLICY_STATUS   = "srv6_policy_status"
    SRV6_POLICY_DETAIL   = "srv6_policy_detail"
    SRV6_LOCAL_SID_END   = "srv6_local_sid_end"
    SRV6_LOCAL_SID_ENDX  = "srv6_local_sid_endx"


# ── Table principale
# Format : COMMANDS[action][vendor] = template de commande
# {vrf} = placeholder pour le nom VRF/VPN instance

COMMANDS: dict[CLIAction, dict[Vendor, str]] = {

    CLIAction.RUNNING_CONFIG: {
        Vendor.HUAWEI: "display current-configuration",
        Vendor.CISCO:  "show running-config",
        Vendor.H3C:    "display current-configuration",
    },
    CLIAction.LOG_BUFFER: {
        Vendor.HUAWEI: "display logbuffer",
        Vendor.CISCO:  "show logging",
        Vendor.H3C:    "display logbuffer",
    },
    CLIAction.ALARM_ACTIVE: {
        Vendor.HUAWEI: "display alarm active",
        Vendor.CISCO:  "show facility-alarm status",
        Vendor.H3C:    "display alarm active",
    },
    CLIAction.MEMORY_USAGE: {
        Vendor.HUAWEI: "display memory-usage",
        Vendor.CISCO:  "show processes memory",
        Vendor.H3C:    "display memory",
    },

    #  Topologie / voisinage 
    CLIAction.LLDP_NEIGHBORS: {
        Vendor.HUAWEI: "display lldp neighbor brief",
        Vendor.CISCO:  "show lldp neighbors",
        Vendor.H3C:    "display lldp neighbor-information",
    },
    CLIAction.INTERFACE_BRIEF: {
        Vendor.HUAWEI: "display interface brief",
        Vendor.CISCO:  "show interface brief",
        Vendor.H3C:    "display interface brief",
    },
    CLIAction.INTERFACE_DESC: {
        Vendor.HUAWEI: "display interface description",
        Vendor.CISCO:  "show interface description",
        Vendor.H3C:    None,   # Non supporté
    },
    CLIAction.IP_INTERFACE_BRIEF: {
        Vendor.HUAWEI: "display ip interface brief",
        Vendor.CISCO:  "show ip interface brief",
        Vendor.H3C:    "display ip interface brief",
    },
    CLIAction.LINK_AGGREGATION: {
        Vendor.HUAWEI: "display eth-trunk",
        Vendor.CISCO:  "show etherchannel summary",
        Vendor.H3C:    "display link-aggregation summary",
    },

    # ── Layer 2 
    CLIAction.VLAN_STATUS: {
        Vendor.HUAWEI: "display vlan",
        Vendor.CISCO:  "show vlan",
        Vendor.H3C:    "display vlan",
    },
    CLIAction.MAC_TABLE: {
        Vendor.HUAWEI: "display mac-address",
        Vendor.CISCO:  "show mac address-table",
        Vendor.H3C:    "display mac-address",
    },
    CLIAction.STP_BRIEF: {
        Vendor.HUAWEI: "display stp brief",
        Vendor.CISCO:  "show spanning-tree summary",
        Vendor.H3C:    "display stp brief",
    },

    # ── ARP / L3 
    CLIAction.ARP_TABLE: {
        Vendor.HUAWEI: "display arp all",
        Vendor.CISCO:  "show ip arp",
        Vendor.H3C:    "display arp all",
    },
    CLIAction.IPV6_NEIGHBORS: {
        Vendor.HUAWEI: "display ipv6 neighbors",
        Vendor.CISCO:  "show ipv6 neighbors",
        Vendor.H3C:    "display ipv6 neighbors",
    },

    # ── Routage
    CLIAction.IP_ROUTING_TABLE: {
        Vendor.HUAWEI: "display ip routing-table",
        Vendor.CISCO:  "show ip route",
        Vendor.H3C:    "display ip routing-table",
    },
    CLIAction.IP_ROUTING_VRF: {
        Vendor.HUAWEI: "display ip routing-table vpn-instance {vrf}",
        Vendor.CISCO:  "show ip route vrf {vrf}",
        Vendor.H3C:    "display ip routing-table vpn-instance {vrf}",
    },
    CLIAction.IPV6_ROUTING_TABLE: {
        Vendor.HUAWEI: "display ipv6 routing-table",
        Vendor.CISCO:  "show ipv6 route",
        Vendor.H3C:    "display ipv6 routing-table",
    },

    # ── OSPF 
    CLIAction.OSPF_NEIGHBORS: {
        Vendor.HUAWEI: "display ospf peer",
        Vendor.CISCO:  "show ip ospf neighbor",
        Vendor.H3C:    "display ospf peer",
    },
    CLIAction.OSPF_ROUTING: {
        Vendor.HUAWEI: "display ospf routing",
        Vendor.CISCO:  "show ip route ospf",
        Vendor.H3C:    "display ospf routing",
    },
    CLIAction.OSPF_LSDB: {
        Vendor.HUAWEI: "display ospf lsdb",
        Vendor.CISCO:  "show ip ospf database",
        Vendor.H3C:    "display ospf lsdb",
    },

    #  BGP 
    CLIAction.BGP_EVPN: {
        Vendor.HUAWEI: "display bgp evpn all routing-table",
        Vendor.CISCO:  "show bgp l2vpn evpn",
        Vendor.H3C:    "display bgp l2vpn evpn",
    },
    CLIAction.BGP_VPNV4: {
        Vendor.HUAWEI: "display bgp vpnv4 all routing-table",
        Vendor.CISCO:  "show bgp vpnv4 unicast all",
        Vendor.H3C:    "display bgp vpnv4 all routing-table",
    },

    #  VXLAN
    CLIAction.VXLAN_TUNNEL: {
        Vendor.HUAWEI: "display vxlan tunnel",
        Vendor.CISCO:  "show nve peers",
        Vendor.H3C:    "display vxlan tunnel",
    },
    CLIAction.VXLAN_TROUBLESHOOT: {
        Vendor.HUAWEI: "display vxlan troubleshooting",
        Vendor.CISCO:  None,
        Vendor.H3C:    "display vxlan troubleshooting",
    },

    #  HA & Forwarding
    CLIAction.VRRP_VERBOSE: {
        Vendor.HUAWEI: "display vrrp verbose",
        Vendor.CISCO:  "show vrrp detail",
        Vendor.H3C:    "display vrrp verbose",
    },
    CLIAction.BFD_SESSIONS: {
        Vendor.HUAWEI: "display bfd session all",
        Vendor.CISCO:  "show bfd neighbors",
        Vendor.H3C:    "display bfd session",
    },

    #  DHCP
    CLIAction.DHCP_POOL: {
        Vendor.HUAWEI: "display ip pool",
        Vendor.CISCO:  "show ip dhcp pool",
        Vendor.H3C:    "display ip pool",
    },

    #  SRv6 
    CLIAction.SRV6_POLICY_STATUS: {
        Vendor.HUAWEI: "display srv6-te policy status",
        Vendor.CISCO:  "show segment-routing srv6 policy",
        Vendor.H3C:    "display segment-routing ipv6 te policy",
    },
    CLIAction.SRV6_POLICY_DETAIL: {
        Vendor.HUAWEI: "display srv6-te policy",
        Vendor.CISCO:  None,
        Vendor.H3C:    "display segment-routing ipv6 te policy",
    },
    CLIAction.SRV6_LOCAL_SID_END: {
        Vendor.HUAWEI: "display segment-routing ipv6 local-sid end forwarding",
        Vendor.CISCO:  None,
        Vendor.H3C:    "display segment-routing ipv6 local-sid",
    },
    CLIAction.SRV6_LOCAL_SID_ENDX: {
        Vendor.HUAWEI: "display segment-routing ipv6 local-sid end-x forwarding",
        Vendor.CISCO:  None,
        Vendor.H3C:    "display segment-routing ipv6 local-sid",
    },
}


#  Helpers

def get_command(
    vendor: Vendor | str,
    action: CLIAction | str,
    **params: str,
) -> str | None:
    """
    Retourne la commande CLI pour un vendor et une action donnés.

    Args:
        vendor: Vendor enum ou string ('huawei', 'cisco', 'h3c').
        action: CLIAction enum ou string.
        **params: Paramètres à substituer dans le template (ex: vrf='VPN1').

    Returns:
        Commande CLI formatée, ou None si non supportée sur ce vendor.

    Examples:
        get_command('huawei', 'lldp_neighbors')
        => 'display lldp neighbor brief'

        get_command('cisco', 'ip_routing_vrf', vrf='MGMT')
        => 'show ip route vrf MGMT'

        get_command('cisco', 'vxlan_troubleshoot')
        => None  (non supporté)
    """
    if isinstance(vendor, str):
        vendor = Vendor.from_str(vendor)
    if isinstance(action, str):
        action = CLIAction(action)

    cmd = COMMANDS.get(action, {}).get(vendor)
    if cmd is None:
        return None

    # Substituer les paramètres
    if params:
        try:
            cmd = cmd.format(**params)
        except KeyError as e:
            raise ValueError(f"Paramètre manquant pour '{action}': {e}")

    return cmd


def get_topology_commands(vendor: Vendor | str) -> list[str]:
    """
    Retourne les commandes prioritaires pour la découverte topologique.
    Utilisé par tb_s2_collector.py en mode TOPO.
    """
    v = Vendor.from_str(vendor) if isinstance(vendor, str) else vendor
    actions = [
        CLIAction.LLDP_NEIGHBORS,
        CLIAction.INTERFACE_BRIEF,
        CLIAction.INTERFACE_DESC,
        CLIAction.ARP_TABLE,
    ]
    return [cmd for a in actions if (cmd := get_command(v, a)) is not None]


def get_routing_commands(vendor: Vendor | str) -> list[str]:
    """
    Retourne les commandes pour collecter l'état de routage.
    Utilisé par tb_s2_collector.py en mode PATH.
    """
    v = Vendor.from_str(vendor) if isinstance(vendor, str) else vendor
    actions = [
        CLIAction.IP_ROUTING_TABLE,
        CLIAction.OSPF_NEIGHBORS,
        CLIAction.ARP_TABLE,
        CLIAction.IP_INTERFACE_BRIEF,
    ]
    return [cmd for a in actions if (cmd := get_command(v, a)) is not None]


def get_fault_commands(vendor: Vendor | str) -> list[str]:
    """
    Retourne les commandes pour diagnostiquer les pannes.
    Utilisé par tb_s2_collector.py en mode FAULT.
    """
    v = Vendor.from_str(vendor) if isinstance(vendor, str) else vendor
    actions = [
        CLIAction.INTERFACE_BRIEF,
        CLIAction.IP_ROUTING_TABLE,
        CLIAction.RUNNING_CONFIG,
        CLIAction.LOG_BUFFER,
        CLIAction.OSPF_NEIGHBORS,
        CLIAction.ARP_TABLE,
    ]
    return [cmd for a in actions if (cmd := get_command(v, a)) is not None]


def is_supported(vendor: Vendor | str, action: CLIAction | str) -> bool:
    """Retourne True si l'action est supportée sur ce vendor."""
    return get_command(vendor, action) is not None
