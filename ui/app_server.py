"""Stdlib HTTP server for the demo GUI. Reads pipeline outputs; re-runs the
pipeline and simulates schedule events on request."""

from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.config import LOGS_DIR, OUTPUTS_DIR, QUARANTINE_DIR, RAW_INPUTS_DIR, SILVER_DIR
from common.storage import LocalVectorStore

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_gov = importlib.import_module("02_quality_gates.governance")
mod_sched = importlib.import_module("04_plan_engine.scheduler")

UI_HTML_PATH = Path(__file__).resolve().parent / "index.html"


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def load_dashboard_state() -> dict[str, Any]:
    if not (OUTPUTS_DIR / "pipeline_run_summary.json").exists():
        mod_pipe.run_full_pipeline()

    quarantine_files = sorted(QUARANTINE_DIR.glob("*_quarantine.json"))
    quarantined = [_read_json(p, {}) for p in quarantine_files]

    def _read_jsonl(p: Path) -> list[dict[str, Any]]:
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    return {
        "team": _read_json(PROJECT_ROOT / "team_config.json", {}),
        "summary": _read_json(OUTPUTS_DIR / "pipeline_run_summary.json", {}),
        "silver_profiles": _read_json(SILVER_DIR / "silver_profiles.json", []),
        "quality_gate_summary": _read_json(SILVER_DIR / "quality_gate_summary.json", []),
        "quarantined": quarantined,
        "features": _read_json(OUTPUTS_DIR / "online_features_snapshot.json", {}),
        "feature_registry": _read_json(OUTPUTS_DIR / "feature_metadata_registry.json", {}),
        "fairness_parity": _read_json(OUTPUTS_DIR / "fairness_parity_report.json", []),
        "plans_v1": _read_json(OUTPUTS_DIR / "plans_v1_before_disruption.json", {}),
        "plans_v2": _read_json(OUTPUTS_DIR / "plans_v2_after_disruption.json", {}),
        "timeline_diffs": _read_json(OUTPUTS_DIR / "timeline_diffs.json", []),
        "drift_report": _read_json(OUTPUTS_DIR / "drift_monitoring_report.json", {}),
        "lineage": _read_json(OUTPUTS_DIR / "lineage_manifest.json", {}),
        "rbac": _read_json(OUTPUTS_DIR / "rbac_dpdp_verification.json", {}),
        "logs": {
            "pass_e2e": _read_jsonl(LOGS_DIR / "run_01_pass_e2e.jsonl"),
            "quarantine_case4": _read_jsonl(LOGS_DIR / "run_02_quarantine_case4.jsonl"),
            "schedule_recalc": _read_jsonl(LOGS_DIR / "run_03_schedule_event_recalc.jsonl"),
        },
    }


def simulate_what_if_event(payload: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    emp_id = str(payload.get("employee_id", "EMP-1001"))
    affected_weeks = [int(w) for w in payload.get("affected_weeks", [2, 3])]
    new_hours = float(payload.get("new_available_hours", 1.5))
    reason = str(payload.get("reason", "Live GUI what-if release crunch simulation"))

    plans_v1 = _read_json(OUTPUTS_DIR / "plans_v1_before_disruption.json", {})
    if emp_id not in plans_v1:
        raise KeyError(f"No v1 plan found for {emp_id}")
    base_plan = plans_v1[emp_id]

    schedules_all = _read_json(RAW_INPUTS_DIR / "schedules.json", {}).get("employees", {})
    sched = copy.deepcopy(schedules_all[emp_id])
    for slot in sched["weekly_slots"]:
        if slot["week_index"] in affected_weeks and slot.get("load_tag") != "leave":
            slot["available_hours"] = new_hours
            slot["load_tag"] = "crunch"

    clean_mods = [
        {
            k: v
            for k, v in m.items()
            if k not in {"start_week", "end_week", "start_date", "end_date", "evaluation_checkpoint_date", "weekly_allocations"}
        }
        for m in base_plan["modules"]
    ]
    recalc_mods, new_end_week = mod_sched.allocate_modules_to_weeks(clean_mods, sched["weekly_slots"])
    prereq_ok = mod_sched.assert_prerequisites_preserved(recalc_mods)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    old_by_id = {m["module_id"]: m for m in base_plan["modules"]}
    diffs = []
    for m in recalc_mods:
        old_m = old_by_id[m["module_id"]]
        diffs.append(
            {
                "module_id": m["module_id"],
                "title": m["title"],
                "prerequisites": m["prerequisites"],
                "before_weeks": f"W{old_m['start_week']}-W{old_m['end_week']}",
                "after_weeks": f"W{m['start_week']}-W{m['end_week']}",
                "before_start": old_m["start_week"],
                "before_end": old_m["end_week"],
                "after_start": m["start_week"],
                "after_end": m["end_week"],
                "before_eval_date": old_m["evaluation_checkpoint_date"],
                "after_eval_date": m["evaluation_checkpoint_date"],
                "shift_weeks": m["end_week"] - old_m["end_week"],
            }
        )

    deadline = int(base_plan["target_deadline_weeks"])
    return {
        "employee_id": emp_id,
        "employee_name": base_plan["employee_name"],
        "track": base_plan["track"],
        "affected_weeks": affected_weeks,
        "new_available_hours": new_hours,
        "reason": reason,
        "before_completion_week": base_plan["estimated_completion_week"],
        "after_completion_week": new_end_week,
        "completion_delta_weeks": new_end_week - base_plan["estimated_completion_week"],
        "target_deadline_weeks": deadline,
        "deadline_breach_risk": new_end_week > deadline,
        "prerequisite_order_preserved": prereq_ok,
        "recalc_latency_ms": latency_ms,
        "module_diffs": diffs,
    }


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep terminal clean unless debugging
        pass

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_text: str) -> None:
        raw = html_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_body_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send_html(UI_HTML_PATH.read_text(encoding="utf-8"))
            return

        if parsed.path == "/api/state":
            self._send_json(load_dashboard_state())
            return

        if parsed.path == "/api/rbac":
            qs = urllib.parse.parse_qs(parsed.query)
            role = qs.get("role", ["ld_partner"])[0]
            emp_id = qs.get("employee_id", ["EMP-1001"])[0]
            silvers = _read_json(SILVER_DIR / "silver_profiles.json", [])
            rec = next((r for r in silvers if r["employee_id"] == emp_id), None)
            if not rec:
                self._send_json({"error": f"Employee {emp_id} not in Silver"}, status=404)
                return
            try:
                view = mod_gov.apply_rbac_view(rec, actor_role=role, actor_id=f"GUI-{role.upper()}", oltp=None)
                redacted = sorted(set(rec.keys()) - set(view.keys()))
                self._send_json(
                    {
                        "role": role,
                        "employee_id": emp_id,
                        "visible_fields": sorted(view.keys()),
                        "redacted_fields": redacted,
                        "projected_record": view,
                    }
                )
            except PermissionError as exc:
                self._send_json({"error": str(exc)}, status=403)
            return

        self._send_json({"error": "Not found"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/run-pipeline":
            t0 = time.perf_counter()
            summary = mod_pipe.run_full_pipeline()
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            self._send_json({"status": "ok", "elapsed_ms": elapsed_ms, "summary": summary, "state": load_dashboard_state()})
            return

        if parsed.path == "/api/simulate-event":
            try:
                body = self._read_body_json()
                res = simulate_what_if_event(body)
                self._send_json(res)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)
            return

        if parsed.path == "/api/vector-search":
            body = self._read_body_json()
            q = str(body.get("query", "")).strip()
            hits = LocalVectorStore().search(q, top_k=6) if q else []
            self._send_json({"query": q, "hits": hits})
            return

        if parsed.path == "/api/run-tests":
            t0 = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            self._send_json(
                {
                    "returncode": proc.returncode,
                    "passed": proc.returncode == 0,
                    "elapsed_ms": elapsed_ms,
                    "output": (proc.stdout + "\n" + proc.stderr).strip(),
                }
            )
            return

        self._send_json({"error": "Not found"}, status=404)


def serve_gui(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), DashboardHandler)
    return server
