#!/usr/bin/env python3
"""
scripts/run_with_mock.py
-------------------------
Execute le pipeline Track B complet avec un CLI mock
et produit results/result.csv + les traces.
"""

import sys, os, json, time, random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

random.seed(42)

from agent.steps.tb_s1_parser import QuestionParser, TaskType
from agent.steps.tb_s2_collector import DataCollector, CollectedState
from agent.steps.tb_s3_state_builder import NetworkStateBuilder
from agent.steps.tb_s4a_topo_solver import TopoSolver
from agent.steps.tb_s4b_path_solver import PathSolver
from agent.steps.tb_s4c_fault_solver import FaultSolver
from agent.steps.tb_s5_validator import TrackBValidator
from agent.steps.tb_s1_parser import ParsedQuestion
from tools.cli_client import CLIResponse
from knowledge.ip_commands import Vendor, get_command

DATA_DIR = ROOT / "data" / "devices_outputs"

# Preload all command outputs (same as server.py)
COMMAND_CACHE = {}
QUESTION_DIRS = set()

def _preload_data():
    count = 0
    if not DATA_DIR.exists():
        return count
    for qdir_name in os.listdir(DATA_DIR):
        qdir = DATA_DIR / qdir_name
        if not qdir.is_dir():
            continue
        QUESTION_DIRS.add(qdir_name)
        for dev_name in os.listdir(qdir):
            dev_dir = qdir / dev_name
            if not dev_dir.is_dir():
                continue
            for fname in os.listdir(dev_dir):
                if not fname.endswith(".txt"):
                    continue
                fpath = dev_dir / fname
                key = f"{qdir_name}/{dev_name}/{fname}"
                COMMAND_CACHE[key] = fpath.read_text(encoding="utf-8")
                count += 1
    return count

_loaded = _preload_data()
print(f"[*] Preloaded {_loaded} command output files")

class MockCLIClient:
    """Mock CLI that reads from actual devices_outputs data."""
    def __init__(self, **kwargs):
        self.call_count = 0

    def execute(self, device, command, question_number):
        self.call_count += 1
        vendor = KNOWN_VENDORS.get(device, "huawei")

        safe_filename = command.replace("/", "_").replace("\\", "_").replace("..", "").replace(" ", "_")
        q_dir = str(question_number) if str(question_number) in QUESTION_DIRS else "others"
        cache_key = f"{q_dir}/{device}/{safe_filename}.txt"
        content = COMMAND_CACHE.get(cache_key)

        if content:
            prompt = f"<{device}>" if vendor in ["huawei", "h3c"] else f"{device}#"
            output = f"{prompt} {command}\n{content}"
            status = "success"
        else:
            output = f"<{device}> {command}\nError: No data for this command\n"
            status = "execution_failed"

        return CLIResponse(
            device_name=device, command=command,
            status=status, vendor=vendor,
            result=output, question_number=question_number,
        )

    def close(self):
        pass


def run_scenario(scenario, q_num, client):
    """Execute le pipeline complet pour un scenario."""
    parser = QuestionParser()
    builder = NetworkStateBuilder()
    topo_solver = TopoSolver()
    path_solver = PathSolver()
    fault_solver = FaultSolver(llm_reasoner=None)
    validator = TrackBValidator()

    cache = type('Cache', (), {
        'get': lambda self, d, c: None,
        'set': lambda self, d, c, o: None,
        'get_vendor': lambda self, d: KNOWN_VENDORS.get(d),
        'set_vendor': lambda self, d, v: None,
        'reset': lambda self: None,
    })()

    parsed = parser.run(scenario)
    if not parsed.seed_devices:
        return ""

    collector = DataCollector(
        client=client, cache=cache, max_calls=30,
        vendor_map=KNOWN_VENDORS,
    )
    state = collector.run(parsed, q_num=q_num)

    if not state.known_devices():
        return ""

    graph = builder.run(state, parsed)

    # Dispatch solver
    if parsed.task_type == TaskType.TOPOLOGY:
        raw_answer = topo_solver.run(graph, parsed)
    elif parsed.task_type == TaskType.PATH:
        raw_answer = path_solver.run(graph, parsed)
    elif parsed.task_type == TaskType.FAULT:
        raw_answer = fault_solver.run(graph, state, parsed)
    else:
        raw_answer = path_solver.run(graph, parsed)
        if not raw_answer:
            raw_answer = topo_solver.run(graph, parsed)

    final = validator.run(raw_answer, parsed)
    return final


def main():
    print("=" * 60)
    print("  Track B Pipeline — Full Run with Mock CLI")
    print("=" * 60)
    print()

    test_path = ROOT / "data" / "phase_1" / "test.json"
    with open(test_path) as f:
        scenarios = json.load(f)

    print(f"Loaded {len(scenarios)} scenarios")
    print()

    client = MockCLIClient()
    answers = {}
    details = []

    for i, scenario in enumerate(scenarios):
        sid = scenario.get("scenario_id", f"unknown_{i}")
        q_num = scenario.get("task", {}).get("id", i + 1)

        t0 = time.time()
        answer = run_scenario(scenario, q_num, client)
        elapsed = time.time() - t0

        answers[sid] = answer
        details.append({
            "scenario_id": sid,
            "answer": answer,
            "calls": client.call_count,
            "elapsed_s": round(elapsed, 2),
        })

        status = "OK" if answer else "EMPTY"
        a_preview = answer[:60] + "..." if answer and len(answer) > 60 else (answer or "")
        print(f"  [{i+1:3d}] [{status:5s}] {sid[:16]}... -> {a_preview}")

    # Write CSV
    from utils.csv_writer import CsvWriter
    csv_path = ROOT / "results" / "result.csv"
    with CsvWriter() as writer:
        writer.write_track_b_answers(answers)

    successes = [d for d in details if d["answer"]]
    empties = [d for d in details if not d["answer"]]

    print()
    print("-" * 60)
    print(f"  Total:       {len(scenarios)}")
    print(f"  Success:     {len(successes)}")
    print(f"  Empty:       {len(empties)}")
    print(f"  CSV calls:   {len(answers)}")
    print(f"  CSV written: {csv_path}")
    print("-" * 60)

    if empties:
        print()
        print("  Empty answers:")
        for d in empties:
            print(f"    - {d['scenario_id'][:20]}...")


if __name__ == "__main__":
    main()
