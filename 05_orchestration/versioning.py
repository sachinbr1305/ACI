"""SHA-256 manifest over inputs, rules, and plans. Also handles plan rollback."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any

from common.config import (
    FEATURE_SCHEMA_VERSION,
    OUTPUTS_DIR,
    PIPELINE_VERSION,
    PROJECT_ROOT,
    RAW_INPUTS_DIR,
    RULES_VERSION,
    sha256_file,
    utc_now_iso,
)
from common.storage import OLTPStore


def build_lineage_manifest(
    run_id: str,
    plans_v1: dict[str, dict[str, Any]],
    plans_v2: dict[str, dict[str, Any]],
    gate_summary: dict[str, Any],
) -> dict[str, Any]:
    input_digests: dict[str, str] = {}
    for p in sorted(RAW_INPUTS_DIR.rglob("*")):
        if p.is_file():
            rel = p.relative_to(PROJECT_ROOT).as_posix()
            input_digests[rel] = sha256_file(p)

    code_artifacts = [
        PROJECT_ROOT / "02_quality_gates" / "validators.py",
        PROJECT_ROOT / "02_quality_gates" / "pii_scrubber.py",
        PROJECT_ROOT / "03_features" / "transforms.py",
        PROJECT_ROOT / "04_plan_engine" / "planner.py",
        PROJECT_ROOT / "04_plan_engine" / "scheduler.py",
    ]
    code_digests = {
        p.relative_to(PROJECT_ROOT).as_posix(): sha256_file(p)
        for p in code_artifacts
        if p.exists()
    }

    plan_lineage = {}
    for emp_id, p1 in plans_v1.items():
        entry: dict[str, Any] = {
            "v1": {
                "plan_id": p1["plan_id"],
                "sha256": p1["plan_sha256"],
                "completion_week": p1["estimated_completion_week"],
            }
        }
        if emp_id in plans_v2:
            p2 = plans_v2[emp_id]
            entry["v2"] = {
                "plan_id": p2["plan_id"],
                "sha256": p2["plan_sha256"],
                "completion_week": p2["estimated_completion_week"],
                "trigger_event_id": p2.get("trigger_event_id"),
            }
        plan_lineage[emp_id] = entry

    manifest = {
        "run_id": run_id,
        "generated_at": utc_now_iso(),
        "pipeline_version": PIPELINE_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "rules_version": RULES_VERSION,
        "raw_input_checksums": input_digests,
        "logic_and_rules_checksums": code_digests,
        "quality_gate_counts": {
            "passed_to_silver": gate_summary["pass_count"],
            "quarantined": gate_summary["quarantine_count"],
        },
        "plan_versions": plan_lineage,
    }
    out_path = OUTPUTS_DIR / "lineage_manifest.json"
    out_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=True), encoding="utf-8")
    return manifest


def rollback_plan_version(oltp: OLTPStore, employee_id: str, target_version: int) -> dict[str, Any]:
    with closing(sqlite3.connect(oltp.db_path)) as conn:
        row = conn.execute(
            "SELECT plan_json FROM learning_plans WHERE employee_id = ? AND plan_version = ?",
            (employee_id, target_version),
        ).fetchone()
        if not row:
            raise KeyError(f"No plan version v{target_version} found for {employee_id}")
        plan = json.loads(row[0])
        conn.execute(
            "UPDATE learning_plans SET status = 'ROLLED_BACK_SUPERSEDED' WHERE employee_id = ? AND plan_version > ?",
            (employee_id, target_version),
        )
        conn.execute(
            "UPDATE learning_plans SET status = 'ACTIVE_RESTORED' WHERE employee_id = ? AND plan_version = ?",
            (employee_id, target_version),
        )
        conn.commit()
    plan["status"] = "ACTIVE_RESTORED"
    return plan
