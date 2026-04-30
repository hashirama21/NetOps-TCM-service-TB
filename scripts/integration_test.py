#!/usr/bin/env python3
"""
scripts/integration_test.py
-----------------------------
Test d'integration complet du pipeline Track B avec mock du CLIClient.
Simule les reponses CLI pour verifier que tout le pipeline fonctionne
du parsing de question a la generation de reponse.
"""

import sys, os, json
from pathlib import Path
from dataclasses import dataclass
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.pipeline_trackb import TrackBPipeline
from agent.steps.tb_s1_parser import QuestionParser, TaskType
from tools.cli_client import CLIResponse
from tools.cli_cache import CLICache


# === Simulated CLI responses for a known scenario ===
# Based on the first scenario in test.json: Gamma-Aegis-01 topology question

SIMULATED_LLDP = """
Gamma-Aegis-01> display lldp neighbor brief
LocalPort       Exp(s)  Age(s)  Neighbor-name     NeighborPort
GE1/0/1         120     100     Gamma-Portal-01   GE0/0/1
GE1/0/2         120     100     Gamma-Axis-01     GE0/0/2
GE1/0/3         120     100     Beta-Aegis-01     GE0/0/1
"""

SIMULATED_INTERFACE_BRIEF = """
Gamma-Aegis-01> display interface brief
Interface       Phy    Protocol  Description
GE1/0/1         up     up
GE1/0/2         up     up
GE1/0/3         down   down
GE1/0/4         up     up
LoopBack0       up     up(s)
"""

SIMULATED_LLDP_PORTAL = """
Gamma-Portal-01> display lldp neighbor brief
LocalPort       Exp(s)  Age(s)  Neighbor-name     NeighborPort
GE0/0/1         120     100     Gamma-Aegis-01    GE1/0/1
GE0/0/2         120     100     Gamma-Node-01     GE0/0/1
"""

SIMULATED_LLDP_AXIS = """
Gamma-Axis-01> display lldp neighbor brief
LocalPort       Exp(s)  Age(s)  Neighbor-name     NeighborPort
GE0/0/1         120     100     Gamma-Aegis-01    GE1/0/2
GE0/0/2         120     100     Gamma-Node-02     GE0/0/1
"""

SIMULATED_LLDP_BETA = """
Beta-Aegis-01> display lldp neighbor brief
LocalPort       Exp(s)  Age(s)  Neighbor-name     NeighborPort
GE0/0/1         120     100     Gamma-Aegis-01    GE1/0/3
GE0/0/2         120     100     Beta-Portal-01    GE0/0/1
"""

SIMULATED_ROUTING = """
Gamma-Aegis-01> display ip routing-table
Destination/Mask    Proto   Pre  Cost  NextHop         Interface
10.0.1.0/24        Direct  0    0     10.0.1.1        GE1/0/1
10.0.2.0/24        Static  60   0     10.0.1.2        GE1/0/1
10.0.3.0/24        OSPF    10   10    10.0.2.1        GE1/0/2
0.0.0.0/0          Static  60   0     10.0.1.1        GE1/0/1
"""

SIMULATED_ARP = """
Gamma-Aegis-01> display arp all
Protocol  Address          Age(min)  Hardware Addr     Type   Interface
IP        10.0.1.2         5         00e0-fc12-3456    I      GE1/0/1
"""

SIMULATED_OSPF = """
Gamma-Aegis-01> display ospf peer
OSPF Process 1 with Router ID 10.0.0.1
Neighbor ID     Pri   State           Dead Time   Address         Interface
10.0.1.2        1     Full/DR         00:00:35    10.0.1.2        GE1/0/1
10.0.2.1        1     Full/BDR        00:00:38    10.0.2.1        GE1/0/2
"""

SIMULATED_DOWN_IFACE = """
Beta-Node-01> display interface brief
Interface       Phy    Protocol  Description
GE1/0/1         up     up
GE1/0/2         down   admin down
GE1/0/3         up     up(s)
LoopBack0       up     up(s)
"""


def create_response(device: str, command: str, question_number: int) -> CLIResponse:
    """Simule les reponses CLI pour les devices connus."""
    cmd_lower = command.lower()
    vendor = "huawei"
    prompt = f"<{device}>"

    if "lldp" in cmd_lower:
        lldp_map = {
            "Gamma-Aegis-01": SIMULATED_LLDP,
            "Gamma-Portal-01": SIMULATED_LLDP_PORTAL,
            "Gamma-Axis-01": SIMULATED_LLDP_AXIS,
            "Beta-Aegis-01": SIMULATED_LLDP_BETA,
        }
        output = lldp_map.get(device, SIMULATED_LLDP)
    elif "routing" in cmd_lower or "route" in cmd_lower:
        output = SIMULATED_ROUTING
    elif "arp" in cmd_lower:
        output = SIMULATED_ARP
    elif "ospf" in cmd_lower:
        output = SIMULATED_OSPF
    elif "interface" in cmd_lower and "brief" in cmd_lower:
        if "Node" in device:
            output = SIMULATED_DOWN_IFACE
        else:
            output = SIMULATED_INTERFACE_BRIEF
    else:
        output = f"{prompt} {command}\n"

    return CLIResponse(
        device_name=device,
        command=command,
        status="success",
        vendor=vendor,
        result=output,
        question_number=question_number,
    )


class MockCLIClient:
    """Mock CLIClient qui retourne des reponses simulees."""

    def __init__(self, **kwargs):
        self._call_count = 0

    def execute(self, device: str, command: str, question_number: int) -> CLIResponse:
        self._call_count += 1
        return create_response(device, command, question_number)

    def close(self):
        pass


def run_integration_test():
    """Test complet du pipeline Track B avec CLI mock."""
    print("=" * 60)
    print("  Track B Integration Test (Mock CLI)")
    print("=" * 60)
    print()

    # Charger les scenarios
    test_path = ROOT / "data" / "phase_1" / "test.json"
    with open(test_path) as f:
        scenarios = json.load(f)

    parser = QuestionParser()

    # Tester les 10 premiers scenarios (couvre TOPO, PATH, FAULT)
    test_scenarios = scenarios[:10]
    results = []
    total_calls = 0

    for i, scenario in enumerate(test_scenarios):
        sid = scenario.get("scenario_id", f"unknown_{i}")
        q_num = scenario.get("task", {}).get("id", i + 1)

        parsed = parser.run(scenario)
        print(f"[{i+1}] Scenario: {sid[:12]}...")
        print(f"      Type: {parsed.task_type.value}")
        print(f"      Seeds: {parsed.seed_devices}")
        if parsed.destination_ip:
            print(f"      Dest IP: {parsed.destination_ip}")

        # Creer le pipeline avec mock client
        pipeline = TrackBPipeline(
            server_url="http://mock:7860",
            llm_reasoner=None,  # Pas de LLM pour le test
        )
        pipeline._client = MockCLIClient()

        try:
            answer = pipeline.run_one(scenario, q_num=q_num)
            total_calls += pipeline._client._call_count
            print(f"      Answer: {repr(answer[:80]) if answer else '(empty)'}")
            print(f"      Calls: {pipeline._client._call_count}")
            results.append({
                "scenario_id": sid,
                "task_type": parsed.task_type.value,
                "answer": answer,
                "calls": pipeline._client._call_count,
                "success": bool(answer),
            })
        except Exception as e:
            print(f"      ERROR: {e}")
            import traceback
            traceback.print_exc()
            results.append({
                "scenario_id": sid,
                "task_type": parsed.task_type.value,
                "answer": "",
                "calls": 0,
                "success": False,
            })
        finally:
            pipeline.close()

        print()

    # Resume
    successes = [r for r in results if r["success"]]
    failures = [r for r in results if not r["success"]]

    print("-" * 60)
    print(f"  Total scenarios: {len(results)}")
    print(f"  Success: {len(successes)}")
    print(f"  Empty:   {len(failures)}")
    print(f"  Total CLI calls: {total_calls}")
    print()

    for r in successes:
        answer_preview = r["answer"][:60] + "..." if len(r["answer"]) > 60 else r["answer"]
        print(f"  OK  [{r['task_type']:10s}] {r['scenario_id'][:12]}... -> {answer_preview}")

    for r in failures:
        print(f"  FAIL [{r['task_type']:10s}] {r['scenario_id'][:12]}...")

    print()

    # Validation specifique
    errors = []

    # TOPO: verifier que la reponse contient des liens
    for r in results:
        if r["task_type"] == "topology":
            if not r["answer"]:
                errors.append(f"TOPO scenario {r['scenario_id'][:12]}: empty answer")
            elif "->" not in r["answer"]:
                errors.append(f"TOPO scenario {r['scenario_id'][:12]}: no '->' in answer")
            else:
                lines = r["answer"].strip().split("\n")
                for line in lines:
                    if "(" not in line or ")" not in line:
                        errors.append(f"TOPO line missing parens: {line}")

    # PATH: verifier que la reponse contient "->"
    for r in results:
        if r["task_type"] == "path":
            if r["answer"] and "->" not in r["answer"]:
                errors.append(f"PATH scenario {r['scenario_id'][:12]}: no '->' in answer")

    if errors:
        print(f"  VALIDATION ERRORS ({len(errors)}):")
        for e in errors:
            print(f"    - {e}")
    else:
        print("  ALL VALIDATIONS PASSED")

    return len(errors) == 0


if __name__ == "__main__":
    ok = run_integration_test()
    sys.exit(0 if ok else 1)
