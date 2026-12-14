# Brag Demo Plan — AI-Enabled L&D Competency & Progression Pipeline

## 1. Planning Rubric
- **What is it?** An end-to-end, five-stage local data & feature pipeline (Bronze -> Silver -> DuckDB OLAP + Vector Store + SQLite OLTP) that generates prerequisite-valid learning plans, SME rubrics, and live schedule recalculations across Onboarding, Promotion, and PoC shifts.
- **Who is it for?** Enterprise L&D teams, engineering managers, and evaluators reviewing BITS Pilani WILP Assignment I.
- **What sets it apart?** Real data-engineering rigor running offline in 3 seconds: DPDP Aadhaar/PAN scrubbing & Quarantine on Case 4, 0.0 offline-vs-online feature skew, 1.000 shift/leave fairness parity, and ~1 ms live Gantt schedule recalculation that never breaks module prerequisites.
- **Visual Hook:** "Static training catalogues break on Day 1." -> snappy transition into live quality-gate quarantine catching exposed Aadhaar/PAN and a 5.0 vs 1.0 interviewer split.
- **Tone:** `polished` / `app-store` engineering studio — clean light & dark contrast matching `ui/index.html` (`#0f172a`, `#f6f8fc`, `#2563eb`, `#059669`, `#dc2626`, `#7c3aed`, `#d97706`), Segoe UI + Consolas monospace, crisp animations, smooth dips between scenes (no muddy crossfades).
- **Target Duration:** 24.0 seconds (1280x720, 30 fps) — concise, readable, and compact (<2.5 MB) to keep the complete submission archive comfortably under 8 MB.

## 2. Scene-by-Scene Storyboard (24.0s total)

| Scene | Time | Duration | Visuals & Live Data Shown | Audio Cue |
|---|---|---|---|---|
| **1. Hook & Architecture** | 0.0s – 4.0s | 4.0s | Dark slate hero (`#0f172a`): *"Static L&D breaks on Week 1."* Reveals the 5-stage pipeline bar (`Bronze -> Quality Gates -> Unified Feature Store -> DAG Plan Engine -> Live Ops`) lighting up left-to-right with `python run_app.py`. | Warm Cmaj7 synth pad swell + crisp soft pulse on each stage node |
| **2. Quality Gates & DPDP Quarantine** | 4.0s – 9.2s | 5.2s | Split studio card: Left shows 5 valid employees (`EMP-1001..1005`) green `PASS -> SILVER`. Right slams red `QUARANTINE` badge on Case 4 (`EMP-9999`), visibly masking raw Aadhaar/PAN/phone/Gmail into `[MASKED_AADHAAR] [MASKED_PAN]` + RBAC strip showing L&D Partner blocked from raw interview notes. | Gentle low-thump gate lock on Quarantine + clean chime on Pass |
| **3. 3 Tracks + Feature Fairness** | 9.2s – 14.4s | 5.2s | Three crisp track cards sliding in sequentially: **Case 1 Onboarding** (`EMP-1001`, 16h, catches Week-1 `pay_deploy.lock` + Finance CSV), **Case 2 Promotion** (`EMP-1002`, 18h, L4->L6 RFC/FinOps), **Case 3 PoC Shift** (`EMP-1003`, 25h, Java->Databricks/Delta/RAG). Bottom fairness bar proves `0.0 Skew` and `1.000 Parity` (Night Shift & Leave). | Three ascending marimba/bell notes (C5, E5, G5) synced to cards |
| **4. Live Crunch Recalculation (Gantt Diff)** | 14.4s – 20.4s | 6.0s | Interactive Gantt chart for Cases 1–3! An amber event banner drops in: `EVT-SCH-001..003 · Weeks 2–3 Crunch: 6.0h -> 1.5h/wk`. Bars smoothly animate right (`W3->W5`, `W3->W5`, `W5->W6`) in `~1 ms` while green `PREREQUISITES PRESERVED` and `HUMAN SIGN-OFF ONLY` pills lock in. | Subtle electric whoosh on crunch drop + resolving chord on shift complete |
| **5. Outro & One-Command Proof** | 20.4s – 24.0s | 3.6s | Clean dark slate closing frame (also poster candidate): `8/8 Unit Tests PASS · 0.0 Skew · DPDP Compliant · Human-in-the-Loop`. Terminal pill: `python run_app.py` (Web GUI) & `python run_app.py --cli`. | Clean final Cmaj9 chime decay |

## 3. Sound Design
Synthesized in NumPy (44.1 kHz stereo): warm soft Rhodes-style Cmaj7/Am7/Fmaj7/G6 chord progression at 105 BPM with gentle low-pass filtered sub-pulse and key-matched soft percussive chimes aligned strictly to scene beats. Attack/release envelopes clamped to segment bounds.
