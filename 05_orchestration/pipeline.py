"""Runs stages 1-5 in order. Full batch run by default; --mode on-demand serves one employee."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path when invoked directly as a script
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.config import LOGS_DIR, OUTPUTS_DIR, StructuredLogger, ensure_directories, utc_now_iso
from common.storage import LocalVectorStore, OLAPWarehouse, OLTPStore

# Import numbered stage packages cleanly via importlib
mod_ingest = importlib.import_module("01_ingestion.ingest")
mod_gate = importlib.import_module("02_quality_gates.gate_runner")
mod_gov = importlib.import_module("02_quality_gates.governance")
mod_fs = importlib.import_module("03_features.feature_store")
mod_plan = importlib.import_module("04_plan_engine.planner")
mod_sched = importlib.import_module("04_plan_engine.scheduler")
mod_ver = importlib.import_module("05_orchestration.versioning")
mod_drift = importlib.import_module("05_orchestration.drift_monitor")


def _export_focused_sample_logs(full_log_path: Path) -> None:
    lines = [json.loads(ln) for ln in full_log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    pass_lines = [
        ln for ln in lines
        if ln.get("entity_id") != "EMP-9999" and ln.get("event") != "schedule_recalculated"
    ]
    quarantine_lines = [
        ln for ln in lines
        if ln.get("entity_id") == "EMP-9999" or (ln.get("stage") == "01_ingestion" and ln.get("entity_id") == "profiles.json")
    ]
    schedule_lines = [
        ln for ln in lines
        if ln.get("event") in {"schedule_recalculated", "drift_evaluation_complete"}
    ]

    (LOGS_DIR / "run_01_pass_e2e.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=True) for x in pass_lines) + "\n", encoding="utf-8"
    )
    (LOGS_DIR / "run_02_quarantine_case4.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=True) for x in quarantine_lines) + "\n", encoding="utf-8"
    )
    (LOGS_DIR / "run_03_schedule_event_recalc.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=True) for x in schedule_lines) + "\n", encoding="utf-8"
    )


def run_full_pipeline(as_of_ts: str = "2026-04-06T12:00:00Z") -> dict[str, Any]:
    ensure_directories()
    run_id = "RUN-20260406-E2E"
    full_log_path = LOGS_DIR / "pipeline_full_run.jsonl"
    if full_log_path.exists():
        full_log_path.unlink()

    logger = StructuredLogger(full_log_path, run_id=run_id)
    logger.emit("05_orchestration", "pipeline_start", "INFO", details={"mode": "full", "as_of_ts": as_of_ts})

    vector_store = LocalVectorStore()
    oltp = OLTPStore()
    oltp.reset()
    olap = OLAPWarehouse()
    olap.reset()
    feature_store = mod_fs.UnifiedFeatureStore()
    feature_store.reset()

    # Stage 1: Ingestion (Bronze + Vector Store + Unstructured Reconciliation)
    ingested = mod_ingest.run_ingestion(run_id=run_id, logger=logger, vector_store=vector_store)

    # Stage 2: Quality Gates, PII Scrubbing, Silver Promotion, Quarantine Routing
    gate_summary = mod_gate.run_quality_gates(ingested=ingested, run_id=run_id, logger=logger, olap=olap)

    # Demonstrate RBAC / DPDP projection across roles on EMP-1001 & EMP-1002
    rbac_demo: dict[str, Any] = {}
    silver_by_id = {p["employee_id"]: p for p in gate_summary["silver_profiles"]}
    for role, emp_id in [
        ("employee", "EMP-1001"),
        ("hiring_manager", "EMP-1001"),
        ("ld_partner", "EMP-1001"),
        ("sme_assessor", "EMP-1001"),
        ("reporting_manager", "EMP-1002"),
        ("ld_partner", "EMP-1002"),
    ]:
        if emp_id in silver_by_id:
            view = mod_gov.apply_rbac_view(silver_by_id[emp_id], actor_role=role, actor_id=f"USR-{role.upper()}", oltp=oltp)
            rbac_demo[f"{role}->{emp_id}"] = {
                "visible_fields": sorted(view.keys()),
                "interview_feedback_visible": "interview_feedback" in view,
                "appraisal_history_visible": "appraisal_history" in view,
                "feedback_360_visible": "feedback_360" in view,
            }

    # Stage 3: Unified Feature Store (Offline DuckDB + Online SQLite + Skew & Fairness Verification)
    fs_summary = feature_store.materialize_all(
        silver_profiles=gate_summary["silver_profiles"],
        jds=ingested["jds"],
        schedules=ingested["schedules"],
        catalogue=ingested["catalogue"],
        as_of_ts=as_of_ts,
        olap=olap,
        logger=logger,
    )

    # Stage 4a: Generate Prerequisite-Aware Initial Plans (v1) + Evaluation Rubrics
    catalogue_by_id = {m["module_id"]: m for m in ingested["catalogue"]}
    plans_v1: dict[str, dict[str, Any]] = {}
    for prof in gate_summary["silver_profiles"]:
        emp_id = prof["employee_id"]
        online_feat = feature_store.get_online_features(emp_id)
        assert online_feat is not None
        plan = mod_plan.generate_initial_plan(
            profile=prof,
            features=online_feat,
            schedule=ingested["schedules"][emp_id],
            catalogue_by_id=catalogue_by_id,
            active_rubrics=gate_summary["active_rubrics"],
            vector_store=vector_store,
            oltp=oltp,
            olap=olap,
            logger=logger,
        )
        plans_v1[emp_id] = plan

    # Stage 4b: Event-Driven Schedule Recalculation Listener (v1 -> v2) for Cases 1, 2, 3
    plans_v2: dict[str, dict[str, Any]] = {}
    timeline_diffs: list[dict[str, Any]] = []
    for event in ingested["schedule_events"]:
        emp_id = event["employee_id"]
        if emp_id not in plans_v1:
            continue
        new_plan, diff = mod_sched.apply_schedule_change_event(
            existing_plan=plans_v1[emp_id],
            schedule_record=ingested["schedules"][emp_id],
            event=event,
            oltp=oltp,
            olap=olap,
            logger=logger,
        )
        plans_v2[emp_id] = new_plan
        timeline_diffs.append(diff)

    # Stage 5: Drift Monitoring + Content-Addressed SHA-256 Lineage Manifest
    drift_report = mod_drift.evaluate_drift_triggers(
        ingested=ingested,
        gate_summary=gate_summary,
        features_by_emp=fs_summary["features_by_employee"],
        timeline_diffs=timeline_diffs,
        logger=logger,
    )
    mod_ver.build_lineage_manifest(
        run_id=run_id,
        plans_v1=plans_v1,
        plans_v2=plans_v2,
        gate_summary=gate_summary,
    )

    # Persist readable JSON outputs for report generation, demo dashboard, and inspection
    for fname, payload in {
        "plans_v1_before_disruption.json": plans_v1,
        "plans_v2_after_disruption.json": plans_v2,
        "timeline_diffs.json": timeline_diffs,
        "online_features_snapshot.json": fs_summary["features_by_employee"],
        "fairness_parity_report.json": fs_summary["fairness_parity"],
        "rbac_dpdp_verification.json": {
            "dpdp_controls": mod_gov.DPDP_CONTROLS_SUMMARY,
            "rbac_projections": rbac_demo,
        },
    }.items():
        (OUTPUTS_DIR / fname).write_text(
            json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8"
        )

    summary = {
        "run_id": run_id,
        "completed_at": utc_now_iso(),
        "passed_employees": [p["employee_id"] for p in gate_summary["silver_profiles"]],
        "quarantined_employees": [q["employee_id"] for q in gate_summary["quarantined_profiles"]],
        "vector_docs_indexed": vector_store.count(),
        "plans_v1_generated": len(plans_v1),
        "plans_v2_recalculated": len(plans_v2),
        "drift_alerts": drift_report["alert_count"],
        "fairness_parity": fs_summary["fairness_parity"],
    }
    (OUTPUTS_DIR / "pipeline_run_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=True), encoding="utf-8"
    )

    logger.emit("05_orchestration", "pipeline_complete", "OK", details=summary)
    _export_focused_sample_logs(full_log_path)
    return summary


def run_on_demand_employee(employee_id: str) -> dict[str, Any]:
    oltp = OLTPStore()
    fs = mod_fs.UnifiedFeatureStore()
    feat = fs.get_online_features(employee_id)
    plan = oltp.get_latest_plan(employee_id)
    if not feat or not plan:
        raise KeyError(f"Employee '{employee_id}' has no active Silver/OLTP record (may be quarantined).")
    return {"mode": "on-demand", "employee_id": employee_id, "online_features": feat, "latest_plan": plan}


def main() -> None:
    parser = argparse.ArgumentParser(description="AI-Enabled L&D Competency & Progression Pipeline")
    parser.add_argument("--mode", choices=["full", "on-demand"], default="full")
    parser.add_argument("--employee", default="EMP-1001", help="Employee ID for on-demand mode")
    args = parser.parse_args()

    if args.mode == "full":
        result = run_full_pipeline()
        print(json.dumps(result, indent=2))
    else:
        result = run_on_demand_employee(args.employee)
        print(
            json.dumps(
                {
                    "employee_id": result["employee_id"],
                    "plan_id": result["latest_plan"]["plan_id"],
                    "version": result["latest_plan"]["plan_version"],
                    "modules": [m["module_id"] for m in result["latest_plan"]["modules"]],
                    "completion_week": result["latest_plan"]["estimated_completion_week"],
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
