"""
trackb/agent/steps/tb_s1_parser.py
------------------------------------
Étape 1 : Question parser + seed extractor.

La question Track B contient TOUJOURS :
  - Le(s) device(s) cible(s) nommés explicitement
  - Le type de tâche implicite (TOPO / PATH / FAULT)
  - Le format de réponse attendu

Extraction :
  - Type de tâche (TaskType enum)
  - Devices seeds (point de départ de la découverte)
  - IP destination (pour PATH)
  - Devices intermédiaires requis (contraintes PATH)
  - Format de réponse attendu

Zéro hardcoding réseau — tout est extrait de la question.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class TaskType(str, Enum):
    TOPOLOGY     = "topology"       
    PATH         = "path"          
    FAULT        = "fault"          
    UNKNOWN      = "unknown"        


@dataclass
class ParsedQuestion:
    """Résultat du parsing d'une question Track B."""
    scenario_id:    str
    question_text:  str
    task_type:      TaskType

    # Seeds — devices mentionnés explicitement dans la question
    seed_devices:   list[str] = field(default_factory=list)

    # Pour PATH : IP destination + chemin requis
    destination_ip: str | None = None
    via_devices:    list[str] = field(default_factory=list)
    # Voisins potentiels listés dans la question (TOPO inaccessible)
    candidate_neighbors: list[str] = field(default_factory=list)

    # Pour FAULT : device suspect + IP affectée
    source_device:  str | None = None
    target_device:  str | None = None

    # Format de réponse attendu (hints extraits de la question)
    expected_format: str = ""

    @property
    def primary_device(self) -> str | None:
        """Device principal (premier seed ou source)."""
        return self.seed_devices[0] if self.seed_devices else None

    @property
    def all_devices(self) -> list[str]:
        """Tous les devices à interroger en priorité."""
        seen = set()
        result = []
        for d in (self.seed_devices + self.via_devices +
                  ([self.source_device] if self.source_device else []) +
                  ([self.target_device] if self.target_device else [])):
            if d and d not in seen:
                seen.add(d)
                result.append(d)
        return result


# Nom de device : commence par majuscule, contient tiret + chiffre
# Ex: Beta-Axis-01, Alpha-Center-02, Gamma-Portal-01
DEVICE_PATTERN = re.compile(
    r'\b([A-Z][a-z]+(?:-[A-Za-z]+)+-\d+)\b'
)

# Adresse IPv4
IPV4_PATTERN = re.compile(
    r'\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b'
)

# Subnet mask en notation décimale (255.x.x.x)
MASK_PATTERN = re.compile(
    r'\b(255\.\d{1,3}\.\d{1,3}\.\d{1,3})\b'
)

# Préfixe CIDR
CIDR_PATTERN = re.compile(
    r'\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}/\d{1,2})\b'
)

# Mots-clés de type de tâche
_TOPO_KEYWORDS  = frozenset([
    "supplement the link", "supplement the link information",
    "link planning data", "planning data of",
    "link connections", "link status of",
    "to be restored", "restore the link",
    "needs to be restored", "link status of this node",
    "physical connection", "lldp neighbor",
])
_PATH_KEYWORDS  = frozenset([
    "path from", "route from", "reach", "forwarding path",
    "packet path", "hop", "passes through", "service path",
    "provide the path", "find the path", "packet forwarding",
    "addressing",
])
_FAULT_KEYWORDS = frozenset([
    "fault", "cannot access", "failed", "problem", "issue",
    "unreachable", "not reachable", "fails to", "unable to",
    "identify", "locate", "find the fault",
])


class QuestionParser:
    """
    Parse une question Track B et extrait toutes les informations
    nécessaires pour orienter la collecte de données.
    """

    def run(self, raw: dict) -> ParsedQuestion:
        """
        Point d'entrée principal.

        Args:
            raw: Dictionnaire JSON brut d'un scénario Track B.

        Returns:
            ParsedQuestion avec toutes les informations extraites.
        """
        scenario_id   = raw.get("scenario_id", "")
        question_text = raw.get("task", {}).get("question", "")

        task_type     = self._detect_type(question_text)
        devices       = self._extract_devices(question_text)
        ips           = self._extract_ips(question_text)

        parsed = ParsedQuestion(
            scenario_id=scenario_id,
            question_text=question_text,
            task_type=task_type,
        )

        # Assigner les devices selon le type de tâche
        if task_type == TaskType.TOPOLOGY:
            self._parse_topology(parsed, question_text, devices)

        elif task_type == TaskType.PATH:
            self._parse_path(parsed, question_text, devices, ips)

        elif task_type == TaskType.FAULT:
            self._parse_fault(parsed, question_text, devices, ips)

        else:
            # UNKNOWN — donner tous les devices comme seeds
            parsed.seed_devices = devices

        # Format de réponse attendu
        parsed.expected_format = self._extract_expected_format(
            task_type, question_text
        )

        return parsed

    @staticmethod
    def _detect_type(text: str) -> TaskType:
        text_lower = text.lower()
        scores = {
            TaskType.TOPOLOGY: sum(1 for kw in _TOPO_KEYWORDS  if kw in text_lower),
            TaskType.PATH:     sum(1 for kw in _PATH_KEYWORDS  if kw in text_lower),
            TaskType.FAULT:    sum(1 for kw in _FAULT_KEYWORDS if kw in text_lower),
        }
        best_type  = max(scores, key=scores.get)
        best_score = scores[best_type]

        if best_score == 0:
            return TaskType.UNKNOWN

        # Ambiguïté : FAULT domine si score >= 2
        if scores[TaskType.FAULT] >= 2:
            return TaskType.FAULT

        return best_type


    @staticmethod
    def _extract_devices(text: str) -> list[str]:
        """Extrait tous les noms de devices en préservant l'ordre d'apparition."""
        matches = DEVICE_PATTERN.findall(text)
        seen    = set()
        result  = []
        for m in matches:
            # Filtrer les mots communs qui matchent le pattern
            if m.lower() in {"the", "for", "to", "is", "in", "and", "of"}:
                continue
            if m not in seen:
                seen.add(m)
                result.append(m)
        return result

    @staticmethod
    def _extract_ips(text: str) -> list[str]:
        """Extrait toutes les IPv4 en filtrant les masques."""
        ips   = IPV4_PATTERN.findall(text)
        masks = MASK_PATTERN.findall(text)
        # Filtrer les masques de sous-réseau (255.x.x.x)
        return [ip for ip in ips if ip not in masks]

    def _parse_topology(
        self,
        parsed:  ParsedQuestion,
        text:    str,
        devices: list[str],
    ) -> None:
        """Extrait les informations pour une question TOPO."""
        text_lower = text.lower()

        # Le device principal est souvent celui dont on restaure la topo
        # Pattern : "restore/supplement links of <device>" ou "connected to <device>"
        target_match = re.search(
            r'(?:restore|supplement|links of|topology of)\s+([A-Z][a-z]+-\w+-\d+)',
            text, re.IGNORECASE
        )

        if target_match:
            parsed.seed_devices = [target_match.group(1)]
        elif devices:
            parsed.seed_devices = [devices[0]]

        # Les autres devices listés sont les voisins candidats
        candidate_match = re.findall(
            r'(?:may be connected to|neighbors?:|candidates?:)\s*'
            r'((?:[A-Z][a-z]+-\w+-\d+(?:,\s*)?)+)',
            text, re.IGNORECASE
        )
        if candidate_match:
            for group in candidate_match:
                cands = DEVICE_PATTERN.findall(group)
                parsed.candidate_neighbors.extend(cands)
        else:
            # Tous les devices sauf le seed principal sont candidats
            seed = parsed.seed_devices[0] if parsed.seed_devices else None
            parsed.candidate_neighbors = [d for d in devices if d != seed]

    def _parse_path(
        self,
        parsed:  ParsedQuestion,
        text:    str,
        devices: list[str],
        ips:     list[str],
    ) -> None:
        """Extrait les informations pour une question PATH."""
        text_lower = text.lower()

        # Priorite 1 : detecter "addressed from X" ou "from X in ... zone"
        # Q9: "Delta-Node-03 ... addressed from Beta-Node-03"
        # Q16: "Delta-Node-04 ... addressed from Beta-Aegis-02"
        from_match = re.search(
            r'addressed\s+from\s+([A-Z][a-z]+-\w+-\d+)',
            text, re.IGNORECASE
        )
        if from_match:
            parsed.seed_devices = [from_match.group(1)]
            parsed.source_device = from_match.group(1)

        # Priorite 2 : "X is trying to reach Y"
        if not parsed.seed_devices:
            reach_match = re.search(
                r'([A-Z][a-z]+-\w+-\d+)\s+is\s+(?:trying\s+to\s+)?reach(?:ing)?\s+(?:\S+\s+)?(?:of\s+)?([A-Z][a-z]+-\w+-\d+)',
                text, re.IGNORECASE
            )
            if reach_match:
                parsed.seed_devices = [reach_match.group(1)]
                parsed.source_device = reach_match.group(1)
                parsed.target_device = reach_match.group(2)

        # Priorite 3 : "X addressing Y" ou "X addresses Y"
        if not parsed.seed_devices and len(devices) >= 2:
            addr_match = re.search(
                r'([A-Z][a-z]+-\w+-\d+)\s+(?:addressing|addresses)\s+(?:\S+\s+)?(?:of\s+)?(?:the\s+)?(?:GE\d+/\d+/\d+\s+of\s+)?([A-Z][a-z]+-\w+-\d+)',
                text, re.IGNORECASE
            )
            if addr_match:
                parsed.seed_devices = [addr_match.group(1)]
                parsed.source_device = addr_match.group(1)
                parsed.target_device = addr_match.group(2)

        # Fallback : premier device = source
        if not parsed.seed_devices and devices:
            parsed.seed_devices = [devices[0]]
            parsed.source_device = devices[0]

        # Destination IP
        if ips:
            dest_ips = [ip for ip in ips if not ip.startswith("255.")]
            if dest_ips:
                parsed.destination_ip = dest_ips[-1]

        # Nœuds intermédiaires requis ("passes through", "via")
        via_match = re.findall(
            r'(?:passes? through|via|through)\s+([A-Z][a-z]+-\w+-\d+)',
            text, re.IGNORECASE
        )
        parsed.via_devices = via_match

        # Target device si pas encore defini
        if not parsed.target_device:
            # Pattern : "to GE1/0/2 of Alpha-Center-02" ou "reach GE1/0/2 of ..."
            target_match = re.search(
                r'(?:to|reach(?:ing)?)\s+(?:the\s+)?(?:GE\d+/\d+/\d+|FE\d+/\d+/\d+|Ethernet[\d/]+|loopback[\d/]+|GE\d+/\d+)\s+of\s+([A-Z][a-z]+-\w+-\d+)',
                text, re.IGNORECASE
            )
            if not target_match:
                target_match = re.search(
                    r'addressing\s+(?:(?:the\s+)?(?:GE\d+/\d+/\d+|FE\d+/\d+/\d+)\s+of\s+)?([A-Z][a-z]+-\w+-\d+)',
                    text, re.IGNORECASE
                )
            if not target_match:
                target_match = re.search(
                    r'(?:path\s+to|address\s+)([A-Z][a-z]+-\w+-\d+)',
                    text, re.IGNORECASE
                )
            if target_match:
                parsed.target_device = target_match.group(1)
            elif len(devices) > 1:
                # Fallback : dernier device mentionné (sauf si c'est le source)
                source = parsed.seed_devices[0] if parsed.seed_devices else None
                for d in reversed(devices):
                    if d != source:
                        parsed.target_device = d
                        break

    def _parse_fault(
        self,
        parsed:  ParsedQuestion,
        text:    str,
        devices: list[str],
        ips:     list[str],
    ) -> None:
        """Extrait les informations pour une question FAULT."""
        # Tous les devices mentionnés sont des candidats à investiguer
        parsed.seed_devices = devices

        # IP affectée (destination qui ne répond pas)
        if ips:
            dest_ips = [ip for ip in ips if not ip.startswith("255.")]
            if dest_ips:
                parsed.destination_ip = dest_ips[0]

        # Identifier source et destination si possibles
        src_match = re.search(
            r'(?:from|source|src)\s+([A-Z][a-z]+-\w+-\d+)',
            text, re.IGNORECASE
        )
        dst_match = re.search(
            r'(?:to|destination|dst|access)\s+([A-Z][a-z]+-\w+-\d+)',
            text, re.IGNORECASE
        )
        if src_match:
            parsed.source_device = src_match.group(1)
        if dst_match:
            parsed.target_device = dst_match.group(1)

    @staticmethod
    def _extract_expected_format(task_type: TaskType, text: str) -> str:
        if task_type == TaskType.TOPOLOGY:
            return "LocalNode(port)->RemoteNode(port)  [one line per link, sorted]"
        elif task_type == TaskType.PATH:
            # Vérifier si contrainte de chemin
            if "passes through" in text.lower():
                return "Node1->Node2->Node3  [must pass through specified nodes]"
            return "Node1->Node2->Node3  [shortest path]"
        elif task_type == TaskType.FAULT:
            return "node;port-or-destination;fault-reason  [one line per fault]"
        return "free text"
