"""Checks five drift signals after a run. Alerts only — nothing auto-retrains."""

from __future__ import annotations

import json
from typing import Any

from common.config import OUTPUTS_DIR, StructuredLogger, utc_now_iso


def evaluate_drift_triggers(
    ingested: dict[str, Any],
    gate_summary: dict[str, Any],
    features_by_emp: dict[str, dict[str, Any]],
    timeline_diffs: list[dict[str, Any]],
    logger: StructuredLogger,
) -> dict[str, Any]:
    alerts: list[dict[str, Any]] = []

    # Trigger 1: Evolving / Deprecated JD references
    jd_drift_hits = [
        r["employee_id"]
        for r in gate_summary["gate_reports"]
        if any(e["gate"] == "OUTDATED_JD_VERSION" for e in r["block_errors"])
    ]
    if jd_drift_hits:
        alerts.append(
            {
                "trigger_id": "DRIFT-JD-001",
                "drift_type": "data_schema_and_jd_drift",
                "severity": "HIGH",
                "signal": f"{len(jd_drift_hits)} profile(s) referenced deprecated/unversioned JD ({jd_drift_hits}).",
                "recommended_action": "Notify HRIS owner to migrate legacy JD mappings and re-index active JDs in Vector Store.",
                "requires_human_approval": True,
            }
        )

    # Trigger 2: Promotion Bar / Competency Gap Shift
    promo_feats = [f for f in features_by_emp.values() if f["track"] == "promotion"]
    if promo_feats:
        avg_promo_gap = round(
            sum(f["promotion_readiness_gap"] for f in promo_feats) / len(promo_feats), 4
        )
        if avg_promo_gap >= 0.15:
            alerts.append(
                {
                    "trigger_id": "DRIFT-PROMO-002",
                    "drift_type": "concept_drift_promotion_bar",
                    "severity": "MEDIUM",
                    "signal": f"Mean promotion_readiness_gap is {avg_promo_gap:.3f} across {len(promo_feats)} promotion candidates.",
                    "recommended_action": "Review L6 RFC & FinOps competency calibration with L&D Partner before next promotion sweep.",
                    "requires_human_approval": True,
                }
            )

    # Trigger 3: New Tech Stack / PoC Shift Emergence
    poc_feats = [f for f in features_by_emp.values() if f["track"] == "poc_shift"]
    high_stack_delta = [f["employee_id"] for f in poc_feats if f["stack_poc_delta"] >= 0.50]
    if high_stack_delta:
        alerts.append(
            {
                "trigger_id": "DRIFT-STACK-003",
                "drift_type": "covariate_drift_new_tech_stack",
                "severity": "HIGH",
                "signal": f"High novel stack delta (>=0.50) detected for PoC cohort {high_stack_delta} (Java/Oracle -> Databricks/Delta/RAG).",
                "recommended_action": "Expand L&D catalogue with fast-track bridge labs and validate Vector RAG rubric relevance with SMEs.",
                "requires_human_approval": True,
            }
        )

    # Trigger 4: Recurring Schedule Slippage & Deadline Breach Risk
    slipping = [d for d in timeline_diffs if d["completion_delta_weeks"] >= 1 or d["deadline_breach_risk"]]
    if slipping:
        breaches = [d["employee_id"] for d in slipping if d["deadline_breach_risk"]]
        alerts.append(
            {
                "trigger_id": "DRIFT-SCHED-004",
                "drift_type": "operational_drift_schedule_slippage",
                "severity": "HIGH" if breaches else "MEDIUM",
                "signal": f"{len(slipping)}/{len(timeline_diffs)} disrupted plan(s) slipped >=1 week; deadline breach risk for {breaches or 'none'}.",
                "recommended_action": "Escalate PoC/Onboarding scope trade-off to Manager (e.g., protect 3h/wk study block or defer non-critical modules).",
                "requires_human_approval": True,
            }
        )

    # Trigger 5: Unsaid Expectations Accumulation (signals JD documentation debt)
    unsaid_cases = [
        f["employee_id"] for f in features_by_emp.values() if f["unsaid_responsibility_delta"] >= 0.40
    ]
    if unsaid_cases:
        alerts.append(
            {
                "trigger_id": "DRIFT-UNSAID-005",
                "drift_type": "documentation_drift_unsaid_expectations",
                "severity": "MEDIUM",
                "signal": f"Significant Week-1 unsaid delta (>=0.40) found for {unsaid_cases} (legacy Jenkins lock + Finance Ops CSV).",
                "recommended_action": "Propose formalizing recurring unsaid tasks into JD-BE-SR v2.4 during quarterly JD review.",
                "requires_human_approval": True,
            }
        )

    report = {
        "evaluated_at": utc_now_iso(),
        "alert_count": len(alerts),
        "auto_retrain_or_auto_modify": False,
        "alerts": alerts,
    }
    out_path = OUTPUTS_DIR / "drift_monitoring_report.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")

    logger.emit(
        stage="05_orchestration",
        event="drift_evaluation_complete",
        status="WARN" if alerts else "OK",
        details={"alert_count": len(alerts), "trigger_ids": [a["trigger_id"] for a in alerts]},
    )
    return report
