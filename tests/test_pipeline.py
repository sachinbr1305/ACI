"""End-to-end verification tests covering every BITS Assignment I rubric requirement."""

from __future__ import annotations

import importlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.config import OLTP_DB_PATH, OUTPUTS_DIR, QUARANTINE_DIR, SILVER_DIR
from common.storage import OLTPStore

mod_transforms = importlib.import_module("03_features.transforms")
mod_sched = importlib.import_module("04_plan_engine.scheduler")
mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_ver = importlib.import_module("05_orchestration.versioning")


class TestLDPipeline(unittest.TestCase):
    summary: dict

    @classmethod
    def setUpClass(cls) -> None:
        cls.summary = mod_pipe.run_full_pipeline()

    def test_01_pass_and_quarantine_routing(self) -> None:
        self.assertEqual(
            self.summary["passed_employees"],
            ["EMP-1001", "EMP-1002", "EMP-1003", "EMP-1004", "EMP-1005"],
        )
        self.assertEqual(self.summary["quarantined_employees"], ["EMP-9999"])

        silver_profiles = json.loads((SILVER_DIR / "silver_profiles.json").read_text(encoding="utf-8"))
        silver_ids = {p["employee_id"] for p in silver_profiles}
        self.assertNotIn("EMP-9999", silver_ids)

        q_path = QUARANTINE_DIR / "EMP-9999_quarantine.json"
        self.assertTrue(q_path.exists())
        q_text = q_path.read_text(encoding="utf-8")
        q_data = json.loads(q_text)
        failed_gates = {e["gate"] for e in q_data["gate_result"]["block_errors"]}
        for expected_gate in (
            "DPDP_CONSENT_REQUIRED",
            "OUTDATED_JD_VERSION",
            "SHARP_FEEDBACK_CONFLICT",
            "MISSING_SCHEDULE_FEED",
            "SENSITIVE_PII_EXPOSURE",
        ):
            self.assertIn(expected_gate, failed_gates)

        # Verify statutory and contact PII were scrubbed completely
        for token in ("[MASKED_AADHAAR]", "[MASKED_PAN]", "[MASKED_PHONE]", "[MASKED_PERSONAL_EMAIL]"):
            self.assertIn(token, q_text)
        self.assertNotIn("4821 9034 7712", q_text)
        self.assertNotIn("ABCDE1234F", q_text)
        self.assertNotIn("9876543210", q_text)

    def test_02_rbac_dpdp_projections(self) -> None:
        rbac_doc = json.loads((OUTPUTS_DIR / "rbac_dpdp_verification.json").read_text(encoding="utf-8"))
        proj = rbac_doc["rbac_projections"]

        self.assertFalse(proj["ld_partner->EMP-1001"]["interview_feedback_visible"])
        self.assertFalse(proj["sme_assessor->EMP-1001"]["interview_feedback_visible"])
        self.assertTrue(proj["hiring_manager->EMP-1001"]["interview_feedback_visible"])

        self.assertFalse(proj["ld_partner->EMP-1002"]["appraisal_history_visible"])
        self.assertFalse(proj["ld_partner->EMP-1002"]["feedback_360_visible"])
        self.assertTrue(proj["reporting_manager->EMP-1002"]["appraisal_history_visible"])

    def test_03_pit_data_leakage_guard_blocks_future_outcomes(self) -> None:
        dummy_jd = {"required_skills": {"python": 4.0}}
        dummy_sched = {"shift_type": "day_standard", "approved_leave_days": [], "weekly_slots": []}

        leaked_profile = {
            "employee_id": "EMP-LEAK-1",
            "track": "promotion",
            "event_ts": "2026-04-06T09:00:00Z",
            "current_skills": {"python": 3.5},
            "promotion_outcome": "PROMOTED",
        }
        with self.assertRaises(mod_transforms.DataLeakageError):
            mod_transforms.compute_employee_features(
                leaked_profile, dummy_jd, dummy_sched, [], as_of_ts="2026-04-06T12:00:00Z"
            )

        future_profile = {
            "employee_id": "EMP-FUTURE-1",
            "track": "onboarding",
            "event_ts": "2026-05-01T00:00:00Z",
            "current_skills": {"python": 3.5},
        }
        with self.assertRaises(mod_transforms.DataLeakageError):
            mod_transforms.compute_employee_features(
                future_profile, dummy_jd, dummy_sched, [], as_of_ts="2026-04-06T12:00:00Z"
            )

    def test_04_fairness_parity_shift_and_leave(self) -> None:
        cohorts = json.loads((OUTPUTS_DIR / "fairness_parity_report.json").read_text(encoding="utf-8"))
        by_cohort = {c["cohort"]: c for c in cohorts}
        self.assertIn("rotational_shift", by_cohort)
        self.assertIn("approved_leave", by_cohort)
        self.assertGreaterEqual(by_cohort["rotational_shift"]["avg_fairness_ratio"], 0.95)
        self.assertGreaterEqual(by_cohort["approved_leave"]["avg_fairness_ratio"], 0.95)

    def test_05_prerequisite_order_and_rubrics_attached(self) -> None:
        plans_v1 = json.loads((OUTPUTS_DIR / "plans_v1_before_disruption.json").read_text(encoding="utf-8"))
        for emp_id in ("EMP-1001", "EMP-1002", "EMP-1003"):
            plan = plans_v1[emp_id]
            mods = plan["modules"]
            self.assertTrue(mod_sched.assert_prerequisites_preserved(mods))
            self.assertFalse(plan["guardrails"]["auto_approve_promotion"])
            self.assertFalse(plan["guardrails"]["auto_fail_probation"])
            for m in mods:
                self.assertTrue(m["evaluation_criteria"]["human_signoff_required"])
                self.assertGreaterEqual(m["evaluation_criteria"]["pass_threshold_pct"], 75)

        m1 = [m["module_id"] for m in plans_v1["EMP-1001"]["modules"]]
        self.assertIn("MOD-OPS-UNSAID-101", m1)
        self.assertLess(m1.index("MOD-KAFKA-101"), m1.index("MOD-KAFKA-201"))

        m3 = [m["module_id"] for m in plans_v1["EMP-1003"]["modules"]]
        self.assertLess(m3.index("MOD-PY-101"), m3.index("MOD-SPARK-101"))
        self.assertLess(m3.index("MOD-SPARK-101"), m3.index("MOD-DELTA-201"))
        self.assertLess(m3.index("MOD-DELTA-201"), m3.index("MOD-RAG-301"))

    def test_06_event_driven_schedule_recalc_and_diffs(self) -> None:
        diffs = json.loads((OUTPUTS_DIR / "timeline_diffs.json").read_text(encoding="utf-8"))
        by_emp = {d["employee_id"]: d for d in diffs}
        for emp_id in ("EMP-1001", "EMP-1002", "EMP-1003"):
            self.assertIn(emp_id, by_emp)
            d = by_emp[emp_id]
            self.assertEqual(d["from_version"], 1)
            self.assertEqual(d["to_version"], 2)
            self.assertTrue(d["prerequisite_order_preserved"])
            self.assertGreaterEqual(d["completion_delta_weeks"], 1)
            self.assertLess(d["recalc_latency_ms"], 500.0)

    def test_07_leave_weeks_have_zero_allocations(self) -> None:
        plans_v1 = json.loads((OUTPUTS_DIR / "plans_v1_before_disruption.json").read_text(encoding="utf-8"))
        emp5_mods = plans_v1["EMP-1005"]["modules"]
        allocated_weeks = {alloc["week_index"] for m in emp5_mods for alloc in m["weekly_allocations"]}
        self.assertNotIn(2, allocated_weeks)
        self.assertNotIn(3, allocated_weeks)

    def test_08_lineage_manifest_and_rollback(self) -> None:
        manifest = json.loads((OUTPUTS_DIR / "lineage_manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(len(manifest["raw_input_checksums"]) >= 6)
        self.assertTrue(len(manifest["logic_and_rules_checksums"]) >= 5)
        self.assertIn("v1", manifest["plan_versions"]["EMP-1001"])
        self.assertIn("v2", manifest["plan_versions"]["EMP-1001"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_db = Path(tmp) / "oltp_copy.db"
            shutil.copy2(OLTP_DB_PATH, tmp_db)
            restored = mod_ver.rollback_plan_version(OLTPStore(tmp_db), "EMP-1001", 1)
            self.assertEqual(restored["plan_version"], 1)
            self.assertEqual(restored["status"], "ACTIVE_RESTORED")


if __name__ == "__main__":
    unittest.main()
