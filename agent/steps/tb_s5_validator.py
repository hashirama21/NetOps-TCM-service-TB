"""
trackb/agent/steps/tb_s5_validator.py
---------------------------------------
Étape 5 : Validation et nettoyage du format de réponse Track B.

Formats attendus selon le type de question :

  TOPOLOGY :
    "LocalNode(port)->RemoteNode(port)"
    Exemple : "Beta-Node-01(GE1/0/1)->Beta-Axis-01(GE0/0/2)"
    Règles : tri lexicographique, pas de doublon, port entre parenthèses

  PATH :
    "Node1->Node2->Node3"
    Exemple : "Alpha-Center-01->Beta-Axis-01->Beta-Node-01"
    Règles : pas d'espaces autour de ->, nodes valides

  FAULT :
    "node;destination-or-port;fault-reason"
    Exemple : "Beta-Node-01;192.168.1.0/24;missing static route"
    Règles : exactement 2 points-virgules, fault-reason dans le catalogue
"""

from __future__ import annotations

import re

from agent.steps.tb_s1_parser import ParsedQuestion, TaskType
from knowledge.fault_catalog import RoutingFaultType, PortFaultType
from utils.logger import get_logger

logger = get_logger(__name__)


# Toutes les raisons de panne valides
_ALL_FAULT_REASONS = frozenset(
    [f.value for f in RoutingFaultType] +
    [f.value for f in PortFaultType]
)


class TrackBValidator:
    """
    Valide et répare les réponses Track B avant écriture dans result.csv.

    Usage :
        validator = TrackBValidator()
        final = validator.run(raw_answer, parsed_question)
    """

    def run(
        self,
        raw_answer: str,
        parsed:     ParsedQuestion,
    ) -> str:
        if not raw_answer or not raw_answer.strip():
            return ""

        if parsed.task_type == TaskType.TOPOLOGY:
            return self._validate_topology(raw_answer)
        elif parsed.task_type == TaskType.PATH:
            return self._validate_path(raw_answer)
        elif parsed.task_type == TaskType.FAULT:
            return self._validate_fault(raw_answer)
        else:
            return raw_answer.strip()
        

    def _validate_topology(self, answer: str) -> str:
        lines = []
        for line in answer.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            cleaned = self._clean_topo_line(line)
            if cleaned:
                lines.append(cleaned)

        # Dédupliquer et trier
        seen   = set()
        unique = []
        for l in lines:
            if l not in seen:
                seen.add(l)
                unique.append(l)

        return '\n'.join(sorted(unique))

    @staticmethod
    def _clean_topo_line(line: str) -> str | None:
        """
        Valide et normalise une ligne TOPO.
        Format cible : "Node(port)->Node(port)"
        """
        # Doit contenir exactement un "->"
        if '->' not in line:
            return None

        parts = line.split('->')
        if len(parts) != 2:
            return None

        left, right = parts[0].strip(), parts[1].strip()

        # Chaque côté doit avoir un port entre parenthèses
        port_pattern = re.compile(r'^(.+)\((.+)\)$')
        left_m  = port_pattern.match(left)
        right_m = port_pattern.match(right)

        if not left_m or not right_m:
            return None

        # Supprimer les espaces parasites dans les noms de nœuds et ports
        left_node  = left_m.group(1).strip()
        left_port  = left_m.group(2).strip()
        right_node = right_m.group(1).strip()
        right_port = right_m.group(2).strip()

        if not left_node or not left_port or not right_node or not right_port:
            return None

        return f"{left_node}({left_port})->{right_node}({right_port})"


    def _validate_path(self, answer: str) -> str:
        """Valide le format 'Node1->Node2->Node3'."""
        # Prendre la première ligne non vide
        for line in answer.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            cleaned = self._clean_path_line(line)
            if cleaned:
                return cleaned

        return answer.strip()

    @staticmethod
    def _clean_path_line(line: str) -> str | None:
        """Nettoie et valide une ligne de chemin."""
        if '->' not in line:
            return None

        # Supprimer les espaces autour de ->
        line = re.sub(r'\s*->\s*', '->', line)

        # Vérifier que les nœuds ont un format valide
        nodes = line.split('->')
        if len(nodes) < 2:
            return None

        # Nettoyer chaque nœud
        cleaned = [n.strip() for n in nodes if n.strip()]
        if len(cleaned) < 2:
            return None

        return '->'.join(cleaned)


    def _validate_fault(self, answer: str) -> str:
        """
        Valide le format 'node;port-or-dest;fault-reason'.
        Conserve uniquement les lignes avec des fault-reasons valides.
        """
        valid_lines = []
        for line in answer.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            cleaned = self._clean_fault_line(line)
            if cleaned:
                valid_lines.append(cleaned)

        # Dédupliquer en préservant l'ordre
        seen   = set()
        unique = []
        for l in valid_lines:
            if l not in seen:
                seen.add(l)
                unique.append(l)

        return '\n'.join(unique)

    @staticmethod
    def _clean_fault_line(line: str) -> str | None:
        """Valide et normalise une ligne de panne."""
        parts = [p.strip() for p in line.split(';')]
        if len(parts) != 3:
            return None

        node, target, reason = parts

        if not node or not target or not reason:
            return None

        # Le nœud doit ressembler à un nom de device
        if not re.match(r'^[A-Za-z]', node):
            return None

        # Valider la raison de panne (exactement dans le catalogue)
        if reason not in _ALL_FAULT_REASONS:
            # Essayer de trouver la raison la plus proche
            reason_lower = reason.lower()
            best_match   = None
            for valid_reason in _ALL_FAULT_REASONS:
                if valid_reason.lower() in reason_lower or reason_lower in valid_reason.lower():
                    best_match = valid_reason
                    break
            if best_match:
                reason = best_match
            else:
                return None   # Raison inconnue — ignorer la ligne

        return f"{node};{target};{reason}"
