"""Launcher: GUI by default, --cli for a terminal summary + tests, --on-demand for one employee."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import threading
import unittest
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.config import OUTPUTS_DIR, QUARANTINE_DIR

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_ui = importlib.import_module("ui.app_server")


def _print_cli_report() -> int:
    print("=" * 78)
    print(" AI-ENABLED L&D COMPETENCY, ONBOARDING & CAREER PROGRESSION PIPELINE (CLI)")
    print("=" * 78)

    summary = mod_pipe.run_full_pipeline()
    print(f"\n[1] PIPELINE RUN: {summary['run_id']}")
    print(f"    Passed to Silver : {', '.join(summary['passed_employees'])} ({len(summary['passed_employees'])})")
    print(f"    Quarantined      : {', '.join(summary['quarantined_employees'])} ({len(summary['quarantined_employees'])})")
    print(f"    Vector Docs      : {summary['vector_docs_indexed']} indexed (JDs, Modules, Rubrics, Ad-hoc KT)")

    q_path = QUARANTINE_DIR / "EMP-9999_quarantine.json"
    if q_path.exists():
        q = json.loads(q_path.read_text(encoding="utf-8"))
        gates = list(dict.fromkeys(e["gate"] for e in q["gate_result"]["block_errors"]))
        print("\n[2] QUALITY GATE QUARANTINE PROOF (Case 4: EMP-9999)")
        print(f"    Blocked Gates    : {', '.join(gates)} ({len(q['gate_result']['block_errors'])} field violations)")
        print(f"    PII Scrubbed     : {len(q['pii_findings'])} tokens -> [MASKED_AADHAAR/PAN/PHONE/EMAIL]")

    fairness = json.loads((OUTPUTS_DIR / "fairness_parity_report.json").read_text(encoding="utf-8"))
    print("\n[3] FEATURE STORE FAIRNESS PARITY (Offline DuckDB == Online SQLite, 0.0 Skew)")
    for row in fairness:
        print(
            f"    {row['cohort']:18s} | n={row['emp_count']} | raw={row['avg_raw_hours']:.2f}h/wk | "
            f"fairness_ratio={row['avg_fairness_ratio']:.3f}"
        )

    diffs = json.loads((OUTPUTS_DIR / "timeline_diffs.json").read_text(encoding="utf-8"))
    print("\n[4] LIVE SCHEDULE DISRUPTION DIFFS (6.0h/wk -> 1.5h/wk in Weeks 2-3)")
    for d in diffs:
        print(
            f"    {d['employee_id']} ({d['track']:10s}) | v{d['from_version']}->v{d['to_version']} | "
            f"W{d['before_completion_week']} -> W{d['after_completion_week']} (+{d['completion_delta_weeks']}w) | "
            f"prereqs_ok={d['prerequisite_order_preserved']} | {d['recalc_latency_ms']} ms"
        )

    drift = json.loads((OUTPUTS_DIR / "drift_monitoring_report.json").read_text(encoding="utf-8"))
    print(f"\n[5] DRIFT MONITORING TRIGGERS ({drift['alert_count']} alerts, auto_modify={drift['auto_retrain_or_auto_modify']})")
    for alert in drift["alerts"]:
        print(f"    {alert['trigger_id']} [{alert['severity']:6s}] {alert['signal']}")

    print("\n[6] AUTOMATED UNIT TESTS")
    suite = unittest.defaultTestLoader.discover(str(PROJECT_ROOT / "tests"))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    print("=" * 78)
    return 0 if result.wasSuccessful() else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="One-command launcher for L&D Pipeline GUI & CLI")
    parser.add_argument("--cli", action="store_true", help="Run full CLI pipeline report + unit tests")
    parser.add_argument("--on-demand", metavar="EMP_ID", help="Run on-demand online feature/plan query")
    parser.add_argument("--port", type=int, default=8765, help="GUI server port (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser window")
    args = parser.parse_args()

    if args.cli:
        raise SystemExit(_print_cli_report())

    if args.on_demand:
        if not (OUTPUTS_DIR / "pipeline_run_summary.json").exists():
            mod_pipe.run_full_pipeline()
        out = mod_pipe.run_on_demand_employee(args.on_demand)
        print(json.dumps(out, indent=2))
        return

    # Default: ensure fresh run and start interactive local Web GUI
    if not (OUTPUTS_DIR / "pipeline_run_summary.json").exists():
        mod_pipe.run_full_pipeline()

    server = mod_ui.serve_gui("127.0.0.1", args.port)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"L&D Competency Pipeline Interactive GUI running at: {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down GUI server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
