"""Stage 2: scrub, gate, then route each profile to Silver or quarantine."""

from __future__ import annotations

from typing import Any

from common.config import PROJECT_ROOT, StructuredLogger, sha256_obj, utc_now_iso
from common.storage import OLAPWarehouse, write_quarantine_record, write_silver_json

from .pii_scrubber import scrub_profile_pii
from .validators import evaluate_profile_gates


def run_quality_gates(
    ingested: dict[str, Any],
    run_id: str,
    logger: StructuredLogger,
    olap: OLAPWarehouse,
) -> dict[str, Any]:
    silver_profiles: list[dict[str, Any]] = []
    quarantined_profiles: list[dict[str, Any]] = []
    gate_reports: list[dict[str, Any]] = []

    jds = ingested["jds"]
    rubrics = ingested["rubrics"]
    schedules = ingested["schedules"]
    reconciled_map = ingested["reconciled_unstructured"]

    for raw_profile in ingested["profiles"]:
        emp_id = raw_profile.get("employee_id", "UNKNOWN")
        scrubbed_profile, pii_findings = scrub_profile_pii(raw_profile)
        gate_result = evaluate_profile_gates(
            profile=scrubbed_profile,
            jds=jds,
            rubrics=rubrics,
            schedules=schedules,
            pii_findings=pii_findings,
        )
        gate_reports.append(gate_result)

        if gate_result["passed"]:
            reconciled_items = reconciled_map.get(emp_id, [])
            sched = schedules[emp_id]
            silver_rec = {
                **scrubbed_profile,
                "reconciled_unstructured": reconciled_items,
                "schedule_capacity_summary": {
                    "shift_type": sched["shift_type"],
                    "baseline_weekly_learning_hours": sched["baseline_weekly_learning_hours"],
                    "approved_leave_days_count": len(sched["approved_leave_days"]),
                    "feed_version": ingested["schedule_feed_version"],
                },
                "quality_metadata": {
                    "run_id": run_id,
                    "validated_at": utc_now_iso(),
                    "pii_masked_count": len(pii_findings),
                    "warnings": gate_result["warnings"],
                    "silver_sha256": sha256_obj(scrubbed_profile),
                },
            }
            silver_profiles.append(silver_rec)

            olap.load_silver_employee(
                (
                    emp_id,
                    silver_rec["track"],
                    silver_rec["department"],
                    silver_rec["target_jd_id"],
                    silver_rec["target_jd_version"],
                    sched["shift_type"],
                    len(sched["approved_leave_days"]),
                    len(pii_findings),
                    sum(1 for r in reconciled_items if not r["in_formal_jd"]),
                    silver_rec["event_ts"],
                )
            )

            logger.emit(
                stage="02_quality_gates",
                event="record_passed",
                status="PASS",
                entity_id=emp_id,
                details={
                    "track": silver_rec["track"],
                    "pii_masked_count": len(pii_findings),
                    "warnings": len(gate_result["warnings"]),
                    "unsaid_delta_items": sum(1 for r in reconciled_items if not r["in_formal_jd"]),
                },
            )
        else:
            quarantine_envelope = {
                "run_id": run_id,
                "quarantined_at": utc_now_iso(),
                "employee_id": emp_id,
                "gate_result": gate_result,
                "pii_findings": pii_findings,
                "scrubbed_payload_snapshot": scrubbed_profile,
            }
            q_path = write_quarantine_record(emp_id, quarantine_envelope)
            quarantined_profiles.append(quarantine_envelope)

            logger.emit(
                stage="02_quality_gates",
                event="record_quarantined",
                status="QUARANTINE",
                entity_id=emp_id,
                details={
                    "failed_gates": list(dict.fromkeys(e["gate"] for e in gate_result["block_errors"])),
                    "violation_count": len(gate_result["block_errors"]),
                    "pii_masked_count": len(pii_findings),
                    "quarantine_file": q_path.relative_to(PROJECT_ROOT).as_posix(),
                },
            )

    write_silver_json("silver_profiles", silver_profiles)
    write_silver_json("quality_gate_summary", gate_reports)

    # Filter rubrics to active-only for Silver
    active_rubrics = {rid: r for rid, r in rubrics.items() if r.get("status") == "active"}
    write_silver_json("silver_rubrics", active_rubrics)

    return {
        "silver_profiles": silver_profiles,
        "quarantined_profiles": quarantined_profiles,
        "gate_reports": gate_reports,
        "active_rubrics": active_rubrics,
        "pass_count": len(silver_profiles),
        "quarantine_count": len(quarantined_profiles),
    }
