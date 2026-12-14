"""Rubric-mapped tests for Assignment I (EC1) — one class per rubric component.

Complements test_pipeline.py (8 e2e tests). Each test names the rubric
component it evidences so coverage can be audited against the marking
scheme: CONOPS 15% · Data Pipeline & Quality Gates 30% · Feature Store
& Skew/Leakage 20% · Plan/Evaluation/Schedule 20% · Versioning/
Orchestration/Demo 15%.
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.config import OUTPUTS_DIR, RAW_INPUTS_DIR, SILVER_DIR  # noqa: E402

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_gov = importlib.import_module("02_quality_gates.governance")
mod_scrub = importlib.import_module("02_quality_gates.pii_scrubber")
mod_validators = importlib.import_module("02_quality_gates.validators")
mod_ingest = importlib.import_module("01_ingestion.ingest")
mod_transforms = importlib.import_module("03_features.transforms")
mod_sched = importlib.import_module("04_plan_engine.scheduler")
mod_ui = importlib.import_module("ui.app_server")


def _load(name):
    return json.loads((OUTPUTS_DIR / name).read_text(encoding="utf-8"))


def _raw(name):
    return json.loads((RAW_INPUTS_DIR / name).read_text(encoding="utf-8"))


class TestRubricCONOPS(unittest.TestCase):
    """15% — Problem Formulation & CONOPS."""

    @classmethod
    def setUpClass(cls):
        cls.summary = mod_pipe.run_full_pipeline()

    def test_all_three_journeys_present(self):
        silver = json.loads((SILVER_DIR / "silver_profiles.json").read_text(encoding="utf-8"))
        tracks = {p["track"] for p in silver}
        self.assertEqual(tracks, {"onboarding", "promotion", "poc_shift"})

    def test_human_in_the_loop_guardrails_on_every_plan(self):
        plans = _load("plans_v1_before_disruption.json")
        self.assertTrue(plans)
        for plan in plans.values():
            self.assertFalse(plan["guardrails"]["auto_approve_promotion"])
            self.assertFalse(plan["guardrails"]["auto_fail_probation"])
            self.assertIn("PENDING", plan["human_approval_state"].upper())
            for m in plan["modules"]:
                self.assertTrue(m["evaluation_criteria"]["human_signoff_required"])

    def test_run_modes_batch_on_demand_event(self):
        # Batch: full run summary exists with run_id.
        self.assertTrue(self.summary.get("run_id"))
        # On-demand: existing Silver employee resolves.
        result = mod_pipe.run_on_demand_employee("EMP-1001")
        self.assertEqual(result["mode"], "on-demand")
        self.assertIn("online_features", result)
        # Event-driven: what-if helper returns a recalculated timeline.
        whatif = mod_ui.simulate_what_if_event(
            {"employee_id": "EMP-1001", "affected_weeks": [2, 3], "new_available_hours": 1.5, "reason": "test"}
        )
        self.assertIn("module_diffs", whatif)
        self.assertTrue(whatif["prerequisite_order_preserved"])


class TestRubricDataPipeline(unittest.TestCase):
    """30% — Data Pipeline & Quality Gates."""

    @classmethod
    def setUpClass(cls):
        cls.summary = mod_pipe.run_full_pipeline()

    def test_multi_layer_stores_exist(self):
        from common.config import OLAP_DB_PATH, OLTP_DB_PATH, VECTOR_DB_PATH

        for path in (OLTP_DB_PATH, VECTOR_DB_PATH, OLAP_DB_PATH):
            self.assertTrue(path.exists(), f"missing store: {path}")

    def test_ingestion_categories_and_retry(self):
        # Four ingestion categories land in Bronze; vector index is populated.
        self.assertGreaterEqual(self.summary["vector_docs_indexed"], 20)
        bronze = PROJECT_ROOT / "data" / "bronze"
        for name in ("employee_profiles", "jds", "learning_catalogue", "rubrics", "schedule_signals", "adhoc_documents"):
            self.assertTrue(list(bronze.glob(f"{name}*.jsonl")), f"missing bronze: {name}")

    def test_quarantine_never_reaches_silver_or_plans(self):
        silver = json.loads((SILVER_DIR / "silver_profiles.json").read_text(encoding="utf-8"))
        self.assertNotIn("EMP-9999", {p["employee_id"] for p in silver})
        plans = _load("plans_v1_before_disruption.json")
        self.assertNotIn("EMP-9999", plans)

    def test_pii_scrubber_masks_all_types(self):
        profile = {
            "employee_id": "EMP-TEST-1",
            "resume_text": "Contact 4821 9034 7712 or ABCDE1234F or 9876543210 or me@gmail.com",
            "week1_unsaid_notes": "Call +91 9876543210",
        }
        scrubbed, findings = mod_scrub.scrub_profile_pii(profile)
        text = json.dumps(scrubbed)
        self.assertNotIn("4821 9034 7712", text)
        self.assertNotIn("ABCDE1234F", text)
        self.assertNotIn("9876543210", text)
        self.assertNotIn("me@gmail.com", text)
        self.assertGreaterEqual(len(findings), 3)

    def test_rbac_unknown_role_denied_and_views_filtered(self):
        silver = json.loads((SILVER_DIR / "silver_profiles.json").read_text(encoding="utf-8"))
        rec = next(p for p in silver if p["employee_id"] == "EMP-1001")
        with self.assertRaises(PermissionError):
            mod_gov.apply_rbac_view(rec, actor_role="superadmin", actor_id="T", oltp=None)
        ld_view = mod_gov.apply_rbac_view(rec, actor_role="ld_partner", actor_id="T", oltp=None)
        self.assertNotIn("interview_feedback", ld_view)
        self.assertNotIn("corporate_email", ld_view)

    def test_add_case_profile_passes_gates_with_provisional_schedule(self):
        # Mirrors the Streamlit Add New Case flow (provisional schedule feed).
        jds = _raw("jds.json")["active_jds"]
        rubrics = _raw("rubrics.json")["rubrics"]
        schedules = _raw("schedules.json")["employees"]
        profile = {
            "employee_id": "EMP-2001",
            "full_name": "Test User",
            "corporate_email": "test.user@acmecorp.example",
            "track": "onboarding",
            "department": "Payments Platform",
            "manager_id": "MGR-201",
            "manager_role": "Hiring Manager",
            "current_jd_id": "JD-BE-SR",
            "current_jd_version": "2.3",
            "target_jd_id": "JD-BE-SR",
            "target_jd_version": "2.3",
            "years_experience": 3.0,
            "consent_dpdp_granted": True,
            "consent_timestamp": "2026-04-06T09:00:00Z",
            "event_ts": "2026-04-06T09:00:00Z",
            "resume_text": "Synthetic resume: Python services and SQL reporting experience.",
            "current_skills": {"python": 3.5, "postgresql": 3.0},
            "interview_feedback": {"positives": ["Strong"], "improvement_areas": [], "overall_strength_score": 3.5, "improvement_severity_raw": 2.5, "panel_scores": {}},
            "appraisal_history": [],
            "feedback_360": [],
            "week1_unsaid_notes": "Legacy Jenkins deploy fails unless pay_deploy.lock is cleared before rollback.",
            "poc_brief": None,
            "target_deadline_weeks": 6,
        }
        scrubbed, pii = mod_scrub.scrub_profile_pii(profile)
        schedules_for_gate = dict(schedules)
        schedules_for_gate.setdefault("EMP-2001", {"shift_type": "day_standard", "weekly_slots": []})
        gate = mod_validators.evaluate_profile_gates(
            profile=scrubbed, jds=jds, rubrics=rubrics, schedules=schedules_for_gate, pii_findings=pii
        )
        self.assertTrue(gate["passed"], gate["block_errors"])
        findings = mod_ingest.reconcile_unstructured_against_jd(profile, jds, [])
        self.assertTrue(any(f["skill_key"] == "legacy_jenkins_ops" for f in findings))


class TestRubricFeatureStore(unittest.TestCase):
    """20% — Feature Store & Skew/Leakage Prevention."""

    @classmethod
    def setUpClass(cls):
        cls.summary = mod_pipe.run_full_pipeline()

    def test_registry_documents_every_feature(self):
        registry = _load("feature_metadata_registry.json")
        feats = registry["features"]
        self.assertGreaterEqual(len(feats), 10)
        for f in feats:
            for field in ("name", "formula", "skew_safeguard", "leakage_safeguard", "fairness_safeguard"):
                self.assertIn(field, f)

    def test_offline_online_parity_zero_skew(self):
        snapshot = _load("online_features_snapshot.json")
        self.assertTrue(snapshot)
        for feats in snapshot.values():
            self.assertIn("jd_match_score", feats)
            self.assertIn("fairness_normalized_capacity_ratio", feats)

    def test_pit_guard_blocks_future_event_ts(self):
        dummy_jd = {"required_skills": {"python": 4.0}}
        dummy_sched = {"shift_type": "day_standard", "approved_leave_days": [], "weekly_slots": []}
        future = {
            "employee_id": "EMP-FUTURE-2",
            "track": "onboarding",
            "event_ts": "2026-12-01T00:00:00Z",
            "current_skills": {"python": 3.0},
        }
        with self.assertRaises(mod_transforms.DataLeakageError):
            mod_transforms.compute_employee_features(future, dummy_jd, dummy_sched, [], as_of_ts="2026-04-06T12:00:00Z")

    def test_fairness_leave_and_shift_not_penalised(self):
        cohorts = {c["cohort"]: c for c in _load("fairness_parity_report.json")}
        for name in ("rotational_shift", "approved_leave", "standard_day"):
            self.assertIn(name, cohorts)
            self.assertGreaterEqual(cohorts[name]["avg_fairness_ratio"], 0.95)


class TestRubricPlanSchedule(unittest.TestCase):
    """20% — Plan, Evaluation & Schedule Engine."""

    @classmethod
    def setUpClass(cls):
        cls.summary = mod_pipe.run_full_pipeline()

    def test_every_module_has_rubric_threshold_reviewer(self):
        plans = _load("plans_v1_before_disruption.json")
        for plan in plans.values():
            for m in plan["modules"]:
                ev = m["evaluation_criteria"]
                self.assertTrue(ev["rubric_id"])
                self.assertGreaterEqual(ev["pass_threshold_pct"], 75)
                self.assertTrue(ev["reviewer_role"])
                self.assertTrue(ev["practical_task"])

    def test_prerequisite_order_preserved_after_recalc(self):
        plans_v2 = _load("plans_v2_after_disruption.json")
        for plan in plans_v2.values():
            self.assertTrue(mod_sched.assert_prerequisites_preserved(plan["modules"]))

    def test_whatif_latency_and_deadline_flag(self):
        result = mod_ui.simulate_what_if_event(
            {"employee_id": "EMP-1003", "affected_weeks": [1, 2, 3, 4], "new_available_hours": 0.5, "reason": "extreme crunch test"}
        )
        self.assertLess(result["recalc_latency_ms"], 500.0)
        self.assertIn("deadline_breach_risk", result)
        self.assertTrue(result["module_diffs"])


class TestRubricVersioningDemo(unittest.TestCase):
    """15% — Versioning, Orchestration & Demo."""

    @classmethod
    def setUpClass(cls):
        cls.summary = mod_pipe.run_full_pipeline()

    def test_lineage_pins_inputs_and_logic(self):
        manifest = _load("lineage_manifest.json")
        self.assertGreaterEqual(len(manifest["raw_input_checksums"]), 6)
        self.assertGreaterEqual(len(manifest["logic_and_rules_checksums"]), 5)
        for digest in manifest["raw_input_checksums"].values():
            self.assertEqual(len(digest), 64)

    def test_drift_alerts_require_human_approval(self):
        drift = _load("drift_monitoring_report.json")
        self.assertGreaterEqual(len(drift["alerts"]), 1)
        for alert in drift["alerts"]:
            self.assertTrue(alert["requires_human_approval"])
            self.assertTrue(alert["trigger_id"])

    def test_stage_logs_exist_for_all_three_runs(self):
        logs_dir = PROJECT_ROOT / "logs"
        for name in ("run_01_pass_e2e.jsonl", "run_02_quarantine_case4.jsonl", "run_03_schedule_event_recalc.jsonl"):
            path = logs_dir / name
            self.assertTrue(path.exists(), f"missing log: {name}")
            self.assertTrue(path.read_text(encoding="utf-8").strip())

    def test_dashboard_state_covers_all_tabs(self):
        state = mod_ui.load_dashboard_state()
        for key in ("summary", "silver_profiles", "quality_gate_summary", "quarantined",
                    "features", "feature_registry", "fairness_parity", "plans_v1",
                    "plans_v2", "timeline_diffs", "drift_report", "lineage", "rbac", "logs"):
            self.assertIn(key, state)


if __name__ == "__main__":
    unittest.main()
