"""
trackb/agent/steps/tb_s2_collector.py
---------------------------------------
Étape 2 : Collecte adaptative des données CLI.

Stratégie par type de tâche :

  TOPOLOGY :
    Phase A — LLDP sur le seed device (découvrir les voisins directs)
    Phase B — LLDP sur chaque voisin découvert (validation croisée)
    Stop quand : tous les candidats de la question sont couverts

  PATH :
    Phase A — Routing table + LLDP sur le source device
    Phase B — Suivre les next-hops un par un jusqu'à la destination
    Stop quand : destination atteinte ou max_hops dépassé

  FAULT :
    Phase A — Interface status + routing table sur tous les seeds
    Phase B — OSPF/ARP sur les devices suspects
    Phase C — Config + logs sur le device en panne probable

Principes :
  - Vendor découvert au 1er appel et mis en cache
  - Aucun appel si déjà dans le cache
  - Budget d'appels configurable (Phase 1 = 1000/jour)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.steps.tb_s1_parser import ParsedQuestion, TaskType
from knowledge.ip_commands import (
    CLIAction, Vendor, get_command,
    get_topology_commands, get_routing_commands, get_fault_commands,
)
from tools.cli_cache import CLICache
from tools.cli_client import CLIClient, CLIResponse
from utils.logger import get_logger

log = get_logger(__name__)


@dataclass
class CollectedState:
    """État réseau collecté — entrée du NetworkStateBuilder."""
    # Outputs CLI bruts : {device: {command: output}}
    cli_outputs: dict[str, dict[str, str]] = field(default_factory=dict)
    # Vendors découverts : {device: vendor_str}
    vendors:     dict[str, str]            = field(default_factory=dict)
    # Devices connus comme inaccessibles (404)
    unreachable: set[str]                  = field(default_factory=set)
    # Nombre total d'appels CLI effectués
    calls_made:  int                       = 0

    def add_output(self, device: str, command: str, output: str) -> None:
        if device not in self.cli_outputs:
            self.cli_outputs[device] = {}
        self.cli_outputs[device][command] = output

    def get_output(self, device: str, command: str) -> str | None:
        return self.cli_outputs.get(device, {}).get(command)

    def get_all_outputs(self, device: str) -> dict[str, str]:
        return self.cli_outputs.get(device, {})

    def known_devices(self) -> list[str]:
        return list(self.cli_outputs.keys())

class DataCollector:
    """
    Collecteur de données CLI adaptatif.

    Usage :
        collector = DataCollector(client, cache, max_calls=20)
        state = collector.run(parsed_question)
    """

    def __init__(
        self,
        client:    CLIClient,
        cache:     CLICache,
        max_calls: int = 20,
        vendor_map: dict[str, str] | None = None,
    ):
        self._client    = client
        self._cache     = cache
        self._max_calls = max_calls
        self._vendor_map = vendor_map or {}

    def run(
        self,
        parsed:      ParsedQuestion,
        q_num:       int = 1,
    ) -> CollectedState:
        """
        Collecte toutes les données nécessaires pour répondre à la question.

        Args:
            parsed: Question parsée par tb_s1_parser.
            q_num:  Numéro de question pour le server.py.
        """
        state = CollectedState()

        if parsed.task_type == TaskType.TOPOLOGY:
            self._collect_topology(parsed, q_num, state)

        elif parsed.task_type == TaskType.PATH:
            self._collect_path(parsed, q_num, state)

        elif parsed.task_type == TaskType.FAULT:
            self._collect_fault(parsed, q_num, state)

        else:
            # UNKNOWN — collecte générale sur les seeds
            self._collect_general(parsed, q_num, state)

        return state

    def _collect_topology(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Strategie TOPO :
        1. LLDP sur le seed device (ou interface description si LLDP non disponible)
        2. Interface status sur le seed
        3. Interface description sur le seed (methode 2 quand LLDP bloque)
        4. LLDP sur chaque voisin decouvert (cross-validation)
        5. Fallback: routing table + IP interface brief pour mapper interfaces -> voisins
        """
        if not parsed.seed_devices:
            return

        seed = parsed.seed_devices[0]

        # Phase A : collecter le seed
        self._execute_and_store(seed, CLIAction.LLDP_NEIGHBORS, q_num, state)
        self._execute_and_store(seed, CLIAction.INTERFACE_BRIEF, q_num, state)

        # Methode 2 : interface description (contient remote node + port)
        self._execute_and_store(seed, CLIAction.INTERFACE_DESC, q_num, state)

        # ARP pour resolution IP
        self._execute_and_store(seed, CLIAction.ARP_TABLE, q_num, state)

        if state.calls_made >= self._max_calls:
            return

        # Decouvrir les voisins via LLDP ou interface description
        candidates = list(parsed.candidate_neighbors) if parsed.candidate_neighbors else []

        # Voisins decouverts via LLDP
        lldp_cmd = self._cmd(state, seed, CLIAction.LLDP_NEIGHBORS)
        lldp_output = state.get_output(seed, lldp_cmd)
        if lldp_output:
            discovered = self._parse_lldp_device_names(lldp_output)
            for d in discovered:
                if d not in candidates:
                    candidates.append(d)

        # Voisins decouverts via interface description
        desc_cmd = self._cmd(state, seed, CLIAction.INTERFACE_DESC)
        desc_output = state.get_output(seed, desc_cmd)
        if desc_output:
            discovered = self._parse_interface_desc_device_names(desc_output)
            for d in discovered:
                if d not in candidates:
                    candidates.append(d)

        # Fallback: si aucun voisin decouvert, utiliser routing table
        if not candidates and seed not in state.unreachable:
            self._discover_topology_via_routing(seed, q_num, state, candidates)

        if state.calls_made >= self._max_calls:
            return

        # Collecter LLDP sur les voisins decouverts
        for neighbor in candidates[:5]:  # Limiter a 5 voisins pour economiser le budget
            if state.calls_made >= self._max_calls:
                break
            self._execute_and_store(neighbor, CLIAction.LLDP_NEIGHBORS, q_num, state)

        for candidate in candidates:
            if state.calls_made >= self._max_calls:
                break
            if candidate in state.unreachable:
                continue
            self._execute_and_store(candidate, CLIAction.LLDP_NEIGHBORS, q_num, state)
            self._execute_and_store(candidate, CLIAction.INTERFACE_BRIEF, q_num, state)


    def _collect_path(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Strategie PATH :
        1. Routing table + LLDP + IP interface brief sur le source
        2. Si dest_ip connu : suivre iterativement la chaine de next-hops
        3. Si target_device connu (sans dest_ip) :
           a. Collecter target device routing + LLDP + IP interface brief
           b. Trouver l'IP de l'interface cible
           c. Suivre la chaine de next-hops depuis source vers cette IP
        4. Collecter les noeuds intermediaires requis (via)
        """
        if not parsed.seed_devices:
            return

        source  = parsed.seed_devices[0]
        dest_ip = parsed.destination_ip

        # Phase A : source device (routing + LLDP + IP interface brief)
        self._execute_and_store(source, CLIAction.IP_ROUTING_TABLE, q_num, state)
        self._execute_and_store(source, CLIAction.LLDP_NEIGHBORS, q_num, state)
        self._execute_and_store(source, CLIAction.IP_INTERFACE_BRIEF, q_num, state)

        # Verifier si le source a des donnees collectees
        source_has_data = source in state.known_devices()
        source_reachable = source not in state.unreachable and source_has_data

        # Fallback : si le source est bloque, essayer des devices "anchor" accessibles
        # (ex: Alpha-Center-01, Alpha-Center-02 sont toujours presents dans le core)
        if not source_reachable:
            self._collect_path_via_anchors(parsed, q_num, state)
            return

        # Phase B1 : iterative path following via IP next-hops
        if dest_ip and source_reachable:
            self._follow_path_chain(source, dest_ip, q_num, state)

        # Phase B2 : target_device connu mais pas dest_ip
        if parsed.target_device:
            # Collecter d'abord le target device pour trouver l'IP de l'interface cible
            if parsed.target_device not in state.known_devices():
                self._execute_and_store(
                    parsed.target_device, CLIAction.IP_ROUTING_TABLE, q_num, state
                )
                if state.calls_made < self._max_calls - 3:
                    self._execute_and_store(
                        parsed.target_device, CLIAction.LLDP_NEIGHBORS, q_num, state
                    )
                if state.calls_made < self._max_calls - 3:
                    self._execute_and_store(
                        parsed.target_device, CLIAction.IP_INTERFACE_BRIEF, q_num, state
                    )

            # Si source reachable, suivre la chaine de next-hops
            if source_reachable:
                from agent.steps.tb_s3_state_builder import NetworkStateBuilder
                builder = NetworkStateBuilder()
                parsed_tmp = ParsedQuestion(
                    scenario_id="", question_text="", task_type=TaskType.PATH,
                )
                graph = builder.run(state, parsed_tmp)
                target_node = graph.get_node(parsed.target_device)
                if target_node:
                    # Chercher l'IP de la premiere interface UP non-loopback
                    for iface in target_node.interfaces.values():
                        if iface.ip_address and iface.prefix_len and 'Loop' not in iface.name and 'NULL' not in iface.name:
                            target_ip = iface.ip_address
                            # Suivre la chaine de next-hops depuis source vers cette IP
                            self._follow_path_chain(source, target_ip, q_num, state)
                            break

        # Phase C : devices intermediaires requis (contraintes "via")
        for via_device in parsed.via_devices:
            if state.calls_made >= self._max_calls:
                break
            if via_device in state.known_devices():
                continue
            self._execute_and_store(via_device, CLIAction.IP_ROUTING_TABLE, q_num, state)
            if state.calls_made < self._max_calls - 2:
                self._execute_and_store(via_device, CLIAction.LLDP_NEIGHBORS, q_num, state)

    def _collect_path_via_anchors(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Fallback pour PATH quand le device source est bloque.
        Strategie :
        1. Essayer des devices "anchor" du core (Alpha-Center-01/02)
        2. Collecter routing table + LLDP depuis ces anchors
        3. Essayer de collecter le target device
        """
        # Liste d'anchors potentiels a essayer
        potential_anchors = [
            "Alpha-Center-01", "Alpha-Center-02",
            "Test-Zone1-Spine01", "Test-Zone1-Spine02",
        ]

        accessible_anchors: list[str] = []

        # Trouver les anchors accessibles
        for anchor in potential_anchors:
            if state.calls_made >= self._max_calls - 2:
                break
            resp = self._client.execute(anchor, "display ip routing-table", q_num)
            state.calls_made += 1
            if resp.ok:
                state.add_output(anchor, "display ip routing-table", resp.result)
                if resp.vendor and resp.vendor != "unknown":
                    state.vendors[anchor] = resp.vendor
                    self._cache.set_vendor(anchor, resp.vendor)
                accessible_anchors.append(anchor)

        # Collecter LLDP pour chaque anchor accessible
        for anchor in accessible_anchors:
            if state.calls_made >= self._max_calls - 1:
                break
            self._execute_and_store(anchor, CLIAction.LLDP_NEIGHBORS, q_num, state)

        # Essayer de collecter le target device
        if parsed.target_device:
            self._execute_and_store(
                parsed.target_device, CLIAction.IP_ROUTING_TABLE, q_num, state
            )
            if state.calls_made < self._max_calls - 2:
                self._execute_and_store(
                    parsed.target_device, CLIAction.IP_INTERFACE_BRIEF, q_num, state
                )

    def _follow_path_chain(
        self,
        source: str,
        dest_ip: str,
        q_num: int,
        state: CollectedState,
    ) -> None:
        """
        Suit iterativement la chaine de next-hops en construisant un graphe partiel,
        decouvrant les nouveaux devices et collectant uniquement leurs donnees essentielles.
        Optimisation : LLDP uniquement sur le device courant (pas sur le next-hop).
        """
        from agent.steps.tb_s3_state_builder import NetworkStateBuilder

        visited: set[str] = set()
        current = source

        for _ in range(15):  # max 15 hops
            if state.calls_made >= self._max_calls - 1:  # reserve 1 call margin
                break

            builder = NetworkStateBuilder()
            parsed_tmp = ParsedQuestion(
                scenario_id="", question_text="", task_type=TaskType.PATH,
            )
            graph = builder.run(state, parsed_tmp)

            next_hop_ip = graph.get_next_hop(current, dest_ip)
            if not next_hop_ip:
                # Pas de route explicite — verifier si c'est une route directe
                # (le subnet contient l'IP destination)
                node = graph.get_node(current)
                if node:
                    for iface in node.interfaces.values():
                        if iface.ip_address and iface.prefix_len:
                            try:
                                import ipaddress
                                net = ipaddress.ip_network(
                                    f"{iface.ip_address}/{iface.prefix_len}", strict=False
                                )
                                if ipaddress.ip_address(dest_ip) in net:
                                    return  # Destination directement connectée
                            except ValueError:
                                continue
                break

            next_device = graph.get_neighbor_for_ip(current, next_hop_ip)
            if not next_device or next_device in visited:
                break

            visited.add(next_device)

            # Collecter uniquement routing + ip interface brief du next-hop
            # (LLDP deja collecte sur le device courant via iteration precedente)
            self._execute_and_store(next_device, CLIAction.IP_ROUTING_TABLE, q_num, state)
            if state.calls_made >= self._max_calls - 1:
                break
            self._execute_and_store(next_device, CLIAction.IP_INTERFACE_BRIEF, q_num, state)

            # Verifier si la destination est sur ce device
            builder2 = NetworkStateBuilder()
            graph2 = builder2.run(state, parsed_tmp)
            node = graph2.get_node(next_device)
            if node:
                for iface in node.interfaces.values():
                    if iface.ip_address == dest_ip:
                        return  # Destination atteinte

            # Collecter LLDP sur le next-hop pour decouvrir SES voisins (pour le prochain hop)
            if state.calls_made < self._max_calls - 2:
                self._execute_and_store(next_device, CLIAction.LLDP_NEIGHBORS, q_num, state)

            current = next_device

    def _collect_fault(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """
        Stratégie FAULT optimisée :
        1. Routing table sur TOUS les seeds (priorite maximale)
        2. Interface brief sur les seeds restants
        3. OSPF peers + ARP si budget disponible
        4. Topology discovery via LLDP depuis les devices accessibles
        5. Collecter depuis les devices decouverts
        """
        # Phase A : routing table sur tous les seeds (le plus critique pour fault detection)
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            if device in state.unreachable:
                continue
            self._execute_and_store(device, CLIAction.IP_ROUTING_TABLE, q_num, state)

        # Phase B : interface brief sur les seeds encore accessibles
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            if device in state.unreachable:
                continue
            self._execute_and_store(device, CLIAction.INTERFACE_BRIEF, q_num, state)

        # Phase C : OSPF + ARP sur les seeds si budget restant
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            if device in state.unreachable:
                continue
            self._execute_and_store(device, CLIAction.OSPF_NEIGHBORS, q_num, state)
            if state.calls_made < self._max_calls - 1:
                self._execute_and_store(device, CLIAction.ARP_TABLE, q_num, state)

        # Phase D : Topology discovery via LLDP depuis les devices accessibles
        # Utiliser LLDP pour decouvrir des devices qu'on ne peut pas atteindre directement
        discovered = set(state.known_devices())
        to_visit = list(state.known_devices())
        while to_visit and state.calls_made < self._max_calls - 4:
            device = to_visit.pop(0)

            # LLDP pour trouver les voisins (toujours executer, meme si deja visite)
            self._execute_and_store(device, CLIAction.LLDP_NEIGHBORS, q_num, state)
            lldp_output = state.get_output(device, self._cmd(state, device, CLIAction.LLDP_NEIGHBORS))
            if lldp_output:
                neighbors = self._parse_lldp_device_names(lldp_output)
                for neighbor in neighbors:
                    if neighbor not in discovered and state.calls_made < self._max_calls - 3:
                        discovered.add(neighbor)
                        to_visit.append(neighbor)
                        # Collecter depuis le voisin decouvert
                        self._execute_and_store(neighbor, CLIAction.IP_ROUTING_TABLE, q_num, state)
                        if state.calls_made < self._max_calls - 2:
                            self._execute_and_store(neighbor, CLIAction.INTERFACE_BRIEF, q_num, state)


    def _collect_general(
        self,
        parsed: ParsedQuestion,
        q_num:  int,
        state:  CollectedState,
    ) -> None:
        """Collecte basique quand le type de question n'est pas déterminé."""
        for device in parsed.seed_devices:
            if state.calls_made >= self._max_calls:
                break
            self._execute_and_store(device, CLIAction.LLDP_NEIGHBORS, q_num, state)
            self._execute_and_store(device, CLIAction.IP_ROUTING_TABLE, q_num, state)
            self._execute_and_store(device, CLIAction.INTERFACE_BRIEF, q_num, state)


    def _execute_and_store(
        self,
        device: str,
        action: CLIAction,
        q_num:  int,
        state:  CollectedState,
    ) -> str | None:
        """
        Exécute une commande CLI et stocke le résultat.
        Utilise le cache, découvre le vendor au 1er appel.
        Retourne l'output ou None en cas d'erreur.
        """
        if device in state.unreachable:
            return None

        # Ordre de priorite pour la decouverte du vendor :
        # 1. Vendor map pre-popule (ex: depuis server.py DEVICE_VENDOR_MAP)
        # 2. Vendor decouvert precedemment dans cette session
        # 3. Vendor dans le cache
        vendor_str = (
            self._vendor_map.get(device)
            or state.vendors.get(device)
            or self._cache.get_vendor(device)
        )

        # Si vendor inconnu, on envoie la commande Huawei par défaut
        # Le serveur retournera le vendor réel dans la réponse
        if vendor_str:
            vendor = Vendor.from_str(vendor_str)
        else:
            vendor = Vendor.HUAWEI

        cmd = get_command(vendor, action)
        if cmd is None:
            return None

        # Verifier le cache
        cached = self._cache.get(device, cmd)
        if cached is not None:
            state.add_output(device, cmd, cached)
            return cached

        # Appel CLI reel
        resp = self._client.execute(device, cmd, q_num)
        state.calls_made += 1

        # Mettre a jour le vendor depuis la reponse
        if resp.vendor and resp.vendor != "unknown":
            state.vendors[device] = resp.vendor
            self._cache.set_vendor(device, resp.vendor)

            # Si le vendor reel differe et que la commande a echoue (422),
            # reessayer avec la commande du bon vendor
            real_vendor = Vendor.from_str(resp.vendor)
            if real_vendor != vendor and resp.is_syntax_error:
                real_cmd = get_command(real_vendor, action)
                if real_cmd and real_cmd != cmd:
                    cached2 = self._cache.get(device, real_cmd)
                    if cached2 is not None:
                        state.add_output(device, real_cmd, cached2)
                        return cached2
                    resp2 = self._client.execute(device, real_cmd, q_num)
                    state.calls_made += 1
                    if resp2.ok:
                        self._cache.set(device, real_cmd, resp2.result)
                        state.add_output(device, real_cmd, resp2.result)
                        return resp2.result
                    if resp2.is_device_not_found:
                        state.unreachable.add(device)
                    return None

        # Device inaccessible
        if resp.is_device_not_found:
            state.unreachable.add(device)
            return None

        # Permission bloquee sur cette commande — ne pas marquer le device comme unreachable
        # car d'autres commandes peuvent fonctionner (ex: routing table, interface brief)
        if resp.is_permission_error:
            return None

        if resp.ok:
            self._cache.set(device, cmd, resp.result)
            state.add_output(device, cmd, resp.result)
            return resp.result

        return None

    @staticmethod
    def _cmd(state: CollectedState, device: str, action: CLIAction) -> str:
        """Retourne la commande stockée pour un device/action donné."""
        vendor_str = state.vendors.get(device, "huawei")
        vendor     = Vendor.from_str(vendor_str)
        return get_command(vendor, action) or ""

    @staticmethod
    def _parse_lldp_device_names(lldp_output: str) -> list[str]:
        """Extrait les noms de devices depuis une sortie LLDP."""
        pattern = re.compile(r'\b([A-Z][a-z]+(?:-[A-Za-z]+)+-\d+)\b')
        names   = pattern.findall(lldp_output)
        seen    = set()
        result  = []
        for name in names:
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    @staticmethod
    def _parse_interface_desc_device_names(desc_output: str) -> list[str]:
        """
        Extrait les noms de devices depuis les descriptions d'interface.

        Format : 'From_LocalDevice_LocalPort_To_RemoteDevice_RemotePort'
        Example : 'From_Beta-Portal-02_GE1/0/1_To_Beta-Axis-01_GE1/0/1'
        """
        pattern = re.compile(r'To_([A-Z][a-z]+(?:-[A-Za-z]+)+-\d+)_')
        names = pattern.findall(desc_output)
        seen = set()
        result = []
        for name in names:
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    def _discover_topology_via_routing(
        self,
        seed:      str,
        q_num:     int,
        state:     CollectedState,
        candidates: list[str],
    ) -> None:
        """
        Fallback TOPO quand LLDP et interface description sont bloques.
        Strategie :
        1. Collecter routing table du seed pour trouver les next-hops par interface
        2. Collecter IP interface brief des devices potentiels pour mapper IP -> device
        3. Inferer les connexions seed -> neighbor via les next-hops
        """
        # Collecter routing table si pas deja fait
        self._execute_and_store(seed, CLIAction.IP_ROUTING_TABLE, q_num, state)

        routing_output = state.get_output(seed, self._cmd(state, seed, CLIAction.IP_ROUTING_TABLE))
        if not routing_output:
            return

        # Extraire les next-hops directement connectes (routes Direct)
        # Format: '192.168.1.0/30  Direct  0    0   D   192.168.1.1   GE1/0/0'
        direct_routes = {}
        for line in routing_output.split('\n'):
            if 'Direct' in line and '/' in line:
                parts = line.split()
                if len(parts) >= 6:
                    dest = parts[0]
                    iface = parts[-1]  # Dernier element = interface
                    if '/' in iface and 'Direct' not in iface:
                        # Trouver l'IP du next-hop (dans le meme subnet)
                        ips = re.findall(r'(\d+\.\d+\.\d+\.\d+)', line)
                        dest_ip = dest.split('/')[0]
                        neighbor_ips = [ip for ip in ips if ip != dest_ip and not ip.startswith('127.')]
                        if neighbor_ips:
                            # L'IP du voisin est typiquement la premiere ou derniere du subnet
                            direct_routes[iface] = neighbor_ips[-1]  # Derniere IP = voisin

        if not direct_routes:
            return

        # Maintenant, essayer de trouver quels devices ont ces IPs
        # Tester les devices candidats d'abord
        potential_devices = list(candidates) + [
            "Atlas-Prime-02", "Janus-Prime-01", "Janus-Prime-02",
            "Demeter-Prime-01", "Demeter-Prime-02", "Aegis-Prime-01", "Aegis-Prime-02",
            "Hermes-Prime-01", "Hermes-Prime-02",
            "Beta-Portal-01", "Beta-Portal-02", "Beta-Axis-01", "Beta-Axis-02",
            "Gamma-Portal-01", "Gamma-Portal-02", "Gamma-Axis-01", "Gamma-Axis-02",
            "Delta-Portal-01", "Delta-Portal-02", "Delta-Axis-01", "Delta-Axis-02",
            # Node devices pour les topologies PJGFA
            "Atlas-Node-01", "Atlas-Node-02", "Janus-Node-01", "Janus-Node-02",
            "Demeter-Node-01", "Demeter-Node-02", "Hermes-Node-01", "Hermes-Node-02",
            "Aegis-Node-01", "Eon-Node-01", "Gaia-Node-01",
        ]

        ip_to_device = {}
        for dev in potential_devices:
            if state.calls_made >= self._max_calls - 2:
                break
            if dev in state.known_devices():
                continue
            resp = self._client.execute(dev, 'display ip interface brief', q_num)
            state.calls_made += 1
            if resp.ok:
                state.add_output(dev, 'display ip interface brief', resp.result)
                if resp.vendor and resp.vendor != "unknown":
                    state.vendors[dev] = resp.vendor
                    self._cache.set_vendor(dev, resp.vendor)
                # Parser les IPs
                for line in resp.result.split('\n'):
                    ips = re.findall(r'(\d+\.\d+\.\d+\.\d+/\d+)', line)
                    for ip_mask in ips:
                        ip = ip_mask.split('/')[0]
                        ip_to_device[ip] = dev

        # Mapper les next-hops aux devices
        for iface, neighbor_ip in direct_routes.items():
            if neighbor_ip in ip_to_device:
                dev = ip_to_device[neighbor_ip]
                if dev not in candidates:
                    candidates.append(dev)
