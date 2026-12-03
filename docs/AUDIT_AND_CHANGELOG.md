# STMS / AITMS — Complete Audit, Cleanup, Engineering Changelog & Verification Report

> **Safety Warning:** This is a **research and demonstration prototype**, not a certified traffic signal controller. All signal states (`GREEN`, `YELLOW`, `RED`) are **recommended virtual decisions only**. Never connect this software to real traffic-light hardware.

**Git Branch:** `cleanup/stms-audit` (branched from `main` before any deletion)  
**Date:** December 2, 2026  

---

## Part 1: Feature Audit (Verified Directly Against Source Code)

### Table 1: Features That Are Really Implemented and Work End-to-End

| # | Feature | File(s) | How to See It Working | Test That Proves It |
|---|---|---|---|---|
| 1 | **Vehicle detection (YOLOv8)** (`car`, `motorcycle`, `bus`, `truck`) | `ai-engine/detection/detector.py`, `ai-engine/video/processor.py` | Run `python ai-engine/main.py --video data/videos/traffic_road_01.mp4` or upload on `/analysis` | `ai-engine/test_aitms_e2e_pipeline.py`, `tools/accuracy_check.py` |
| 2 | **Multi-object tracking (ByteTrack + MOG2 fallback)** | `ai-engine/tracking/tracker.py` | Annotated video shows persistent `#ID` badges on vehicles across frames | `ai-engine/test_aitms_e2e_pipeline.py` |
| 3 | **Virtual counting line with direction (cross-product)** | `ai-engine/counting/counter.py` | Summary JSON & HUD display `DIR A` / `DIR B` counts without double-counting | `ai-engine/test_aitms_e2e_pipeline.py`, `tools/accuracy_check.py` |
| 4 | **2-point speed estimation** (labelled `Est` if uncalibrated) | `ai-engine/speed/estimator.py` | Annotated bounding box labels show `km/h (Calib)` or `(Est)` | `ai-engine/test_aitms_ai_modules.py` |
| 5 | **Traffic flow (veh/h), density & congestion classification** | `ai-engine/traffic/analyzer.py` | Dashboard `/` & `/analytics` show flow, density, congestion levels | `ai-engine/test_aitms_e2e_pipeline.py` |
| 6 | **H.264 annotated output video for browser playback** | `ai-engine/video/processor.py` (`ffmpeg libx264 +faststart`) | Play processed MP4 directly in browser on `/` and `/analysis` | `tools/accuracy_check.py` (produces MP4 in `data/outputs/`) |
| 7 | **Real frame-by-frame progress (Python -> Node -> React)** | `ai-engine/main.py`, `backend/src/services/aiService.js`, `backend/src/controllers/analysisController.js`, `frontend/src/components/JobProgressBar.jsx` | Upload a video on `/analysis`; progress updates from `PROGRESS:` stdout JSON lines | Inspected & verified in code (not mocked) |
| 8 | **Backend REST API** (roads, cameras, traffic, analysis, junctions, incidents, alerts, violations, ANPR, hazards, predictions, telemetry, corridors, **new streams & live**) | `backend/src/app.js`, `backend/src/routes/*.js`, `backend/src/controllers/*.js` | `GET http://localhost:5000/api/health` and all `/api/*` routes | `backend/test_aitms_backend_api.js` (14/14 pass) |
| 9 | **Database layer (MongoDB + automatic in-memory fallback)** | `backend/src/config/db.js`, `backend/src/services/dbStore.js` | Start backend without MongoDB; all CRUD & telemetry still persist in memory | `backend/test_aitms_backend_api.js` (runs cleanly in-memory) |
| 10 | **Security hardening** (path-traversal guard, regex ID checks, error redaction, CORS, headers, upload filter, **new stream token auth & rate limiting**) | `backend/src/controllers/analysisController.js`, `backend/src/middleware/errorHandler.js`, `backend/src/middleware/streamSecurity.js`, `backend/src/app.js` | Send `../../etc/passwd` to `/api/analysis/start` (403) or unauthenticated `POST /api/streams` (401 when token set) | `tools/test_multiphone_e2e.py` (401 verified), code inspection |
| 11 | **React dashboard (20 pages)** (18 original + **Live Control Room** + **Phone Streams**) | `frontend/src/App.jsx`, `frontend/src/pages/*.jsx` | Run `npm run dev` in `frontend/` and open `http://localhost:3000` | `frontend`: `npm run build` succeeds (2380 modules) |
| 12 | **CorridorFlow AI** (Edge/Cloud router, EMS preemption, bounded LRU cache, Gemini serverless proxy, WCAG UI) | `index.html`, `styles.css`, `src/*.js`, `api/analyze.js`, `tests/*.test.js` | Run `npm start` at root and open static UI | `npm test` (Vitest: 6 files, 27/27 tests pass) |
| 13 | **Multi-Phone Live Streaming -> All-Roads Status -> RED/YELLOW/GREEN Decision (NEW in Part 5)** | `ai-engine/video/mobile_stream_ingest.py`, `multi_stream_manager.py`, `adaptive_controller.py`, `backend/src/controllers/streamController.js`, `frontend/src/pages/PhoneStreams.jsx`, `LiveControlRoom.jsx` | Start `tools/fake_phone_streams/run.py --count 4` or real IP Webcam phones, register in `/phone-streams`, view `/control-room` | `ai-engine/test_signal_engine.py`, `tools/test_multiphone_e2e.py` (all pass) |

---

### Table 2: Features That Exist in Code But Are Partial, Simulated, or Not Connected

| # | Feature | What Is Real | What Is Fake / Disconnected | Exact Fix Needed (and Current Status) |
|---|---|---|---|---|
| 1 | **Offline `VideoProcessor` advanced heads** (`ai-engine/video/processor.py`) | Vehicle detection, tracking, counting, speed, density, congestion, H.264 output | `processor.py` still does **not** import ANPR, accident, animal, pedestrian, or violation detectors (only `multi_stream_manager.py` now connects them for live streams) | Wire configurable safety/violation hooks into `VideoProcessor.process()` if needed for offline clips |
| 2 | **ANPR OCR (`ai-engine/detection/anpr_detector.py`)** | `preprocess_plate_crop()` (CLAHE + Otsu) and `validate_indian_plate()` regex | `recognize_crop()` does **not** run OCR; it returns `synthetic_seed_text or "DL01CA9999"` with hardcoded confidence `0.94` | Keep `anpr: false` on live streams (done) and integrate EasyOCR/PaddleOCR + plate detector model |
| 3 | **Emergency Vehicle Detector (`ai-engine/detection/emergency_detector.py`)** | HSV color ratios for red body, white+red, blue roof region | Also contains `simulated_emergencies` injector; HSV rules triggered false positives on plain red/blue cars in load test | Replace HSV rules with a trained emergency-vehicle YOLO class (ambulance/fire/police) |
| 4 | **Traffic Violations UI (`frontend/src/pages/TrafficViolations.jsx`)** | Real CRUD + E-Challan table + review workflow | `+ Simulate` buttons generated fake `'DL04MB' + Math.random()` plates | **Fixed in Part 5:** Gated behind `DEMO_MODE=true` and labelled `SIMULATED` |
| 5 | **Camera RTSP Probe (`backend/src/controllers/cameraController.js`)** | HTTP HEAD probe works for HTTP URLs | Lines 227-234 previously returned hardcoded `online` (`// RTSP protocol mock verification`) | **Fixed in Part 5:** Replaced with real OpenCV AI-Engine probe + honest TCP fallback |
| 6 | **Live Cameras Page (`frontend/src/pages/LiveCameras.jsx`)** | Displays DB camera list and plays local `.mp4` files | Had hardcoded overlay `Active Vehicles: 6 | Latency: 42ms` and hardcoded breakdown `Cars: 4, Two-Wheelers: 2, Avg Speed: 32 km/h`; `streamUrl` showed a fake `Connected (Sub-100ms)` card | **Fixed in Part 5:** Labelled static preview `SIMULATED PREVIEW`; real live streams now live on `/control-room` (`/api/streams/:id/annotated.mjpeg`) |
| 7 | **Traffic Prediction (`backend/src/controllers/predictionController.js` & `TrafficPrediction.jsx`)** | `ai-engine/traffic/prediction_engine.py` has real Holt double exponential smoothing & MAE/RMSE/MAPE math | Node controller never calls Python; when DB is empty it multiplies current count by `1.05 / 1.18 / 1.32` with hardcoded errors; UI chart hardcodes `-15m/-10m/-5m` | **Labelled `SIMULATED / Heuristic`** in Part 5; needs periodic feeding from live `TrafficReading` history into Python |
| 8 | **Environmental Telemetry (`telemetryController.js`)** | Formula math (`0.00035 L/s`, `2.31 kg CO2/L`) | Uses assumed fixed `14.5 s` delay reduction and pre-seeded baseline (`842 vehicles, 11.52 kg CO2`) | Measure real queue delay vs fixed-time baseline in simulation or field study |
| 9 | **V2X SPaT & GLOSA (`V2XAdvisory.jsx`)** | Computes `v = d / t` over real junction countdown JSON | Claims `SAE J2735` & `MQTT` in UI; no ASN.1 J2735 encoding or MQTT broker exists, and distance is fixed (`150 m`) | **Labelled `SIMULATED V2X SPaT JSON ADVISORY`** in Part 5 |
| 10 | **System Health Hardware Spec (`telemetryController.js`, `SystemHealth.jsx`)** | Real host OS CPU cores, RAM, Node heap & uptime | Hardcoded string block claiming `NVIDIA Jetson Orin Nano (8GB)`, `TensorRT FP16/INT8`, `NEMA TS2 GPIO`, `28.5 FPS` | **Labelled `SIMULATED / Target Hardware Spec`** in Part 5 |
| 11 | **Docker Setup (`docker-compose.yml`)** | Defined `mongodb`, `backend`, `ai-engine`, `frontend` services | None of the 3 folders had a `Dockerfile` | **Fixed in Part 3:** Added `Dockerfile` for all 3 + `frontend/nginx.conf` (Docker Engine not installed here, so untested) |
| 12 | **Signal Light HSV Reader (`multi_stream_manager.py`)** | Reads HSV inside user-drawn `signalLightRoi` box | Sensitive to camera glare/exposure; experimental only | Labelled `experimental` in config and UI |

---

### Table 3: Features Claimed in README, PPT, or Reports That Do NOT Exist in Code

| # | Claim Found | Where Claimed | What Actually Exists in Code |
|---|---|---|---|
| 1 | `"ALL 10 MODULES FULLY WORKING & RIGOROUSLY VERIFIED"` including live ANPR OCR | `docs/AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md` | `anpr_detector.py` returns hardcoded `"DL01CA9999"` with no OCR library in `requirements.txt`. Live pipeline didn't even import safety/violation modules until Part 5. |
| 2 | `"Jetson Orin Nano TensorRT FP16/INT8"`, `"NEMA TS2 / Model 170 Optocoupled GPIO"`, `"42ms simulated"` | `docs/AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md`, `SystemHealth.jsx`, `telemetryController.js` | Hardcoded JSON metadata strings in `telemetryController.js`. No TensorRT export script or GPIO driver exists. |
| 3 | `"V2X SAE J2735 / ETSI CAM"`, `"REST / SSE / MQTT"` | `V2XAdvisory.jsx`, `docs/AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md` | Only HTTP JSON (`GET /api/junctions/:id/spat`). No MQTT client/broker and no binary J2735 encoder exist. |
| 4 | `"10-15s Evidence Ring Buffer"` wired into live detection & `"30s Auto-Dispatch"` | `docs/AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md`, `AccidentDetection.jsx` | `RollingRingBuffer` exists in `accident_detector.py`, but `export_clip()` is never called by `VideoProcessor` or `MultiStreamManager`; police officers are 3 hardcoded coordinates in `dbStore.js`. |
| 5 | `"17 Complete Frontend Pages"` | `docs/AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md` | Actually 18 routes existed in `App.jsx` (3 were unlinked in `Sidebar.jsx`: `/analysis`, `/roads`, `/history`). Now 20 routes with `/control-room` and `/phone-streams`. |
| 6 | `"SUMO-Based Traffic Simulation"` / `"VANET Telemetry"` | `ppt/Team_8_STMS_Final PPT.pptx` (Slide 8, 24) | Listed as Phase 3 & 4 future roadmap in PPT (fair in PPT, though no SUMO/VANET code exists in repo). |
| 7 | `"Live OCR Stream Active"` badge on ANPR page | `frontend/src/pages/ANPRPage.jsx` | No live OCR stream exists (replaced with honest `SIMULATED / Format Validator Only` badge). |

---

## Part 2: Prioritized Future Features List

### Make Existing Features Real

| Priority | Feature | Difficulty | What It Needs |
|---|---|---|---|
| 1 | **Real ANPR OCR + plate detector** (EasyOCR/PaddleOCR + YOLOv8 plate weights) | MEDIUM | ~1,000+ labelled Indian plate crops, GPU recommended, 2–3 weeks |
| 2 | **Fine-tuned YOLOv8 for Indian traffic** (auto-rickshaw, e-rickshaw, tractor, cycle, cattle) | HARD | Annotated Indian dataset (5k–15k images), CUDA GPU for training, 3–4 weeks |
| 3 | **Trained emergency vehicle classifier** (replace HSV color heuristics) | MEDIUM | ~1,500 Indian ambulance/fire/police images, GPU training, 1–2 weeks |
| 4 | **Real red-light enforcement validation** (tune `signalLightRoi` against glare/night LEDs) | MEDIUM | Day/night junction footage with visible signal head, 1 week |
| 5 | **Connect safety/violation heads to offline `VideoProcessor`** (not just live streams) | EASY | Refactor `processor.py` to share detector hooks with `multi_stream_manager.py`, 2–3 days |
| 6 | **Night, rain & fog robustness evaluation** | MEDIUM | Adverse-weather video benchmark + CLAHE/dehazing ablation, 1–2 weeks |

### New Capabilities

| Priority | Feature | Difficulty | What It Needs |
|---|---|---|---|
| 7 | **Multi-phone live streaming + per-road status + RED/GREEN decision** | MEDIUM | **Implemented in Part 5** |
| 8 | **WebSocket/SSE across all dashboard pages** (remove remaining `setInterval` polling) | EASY | Reuse `/api/live/events` SSE pattern on Alerts/Incidents/Safety pages, 2–3 days |
| 9 | **User login, RBAC (Admin / Operator / Viewer) & audit trail** | MEDIUM | JWT/session auth + password hashing (`bcrypt`), user collection, 1 week |
| 10 | **Trained GRU/LSTM demand prediction** benchmarked vs Holt smoothing | HARD | Weeks of stored `TrafficReading` time-series data, PyTorch training, 2–3 weeks |
| 11 | **SUMO traffic simulation** proving adaptive beats fixed-time (delay, queue, stops) | HARD | SUMO + TraCI Python bridge modeling `JUNC001`, 2–3 weeks |
| 12 | **Multi-video counting accuracy benchmark** (>= 3 real CCTV videos vs manual ground truth) | EASY | 3 real intersection videos + manual tally spreadsheet, 2–3 days |
| 13 | **Congestion heatmaps & daily/weekly peak history** | EASY | MongoDB aggregation pipelines + Recharts calendar/heatmap view, 3–4 days |
| 14 | **Alert notifications (Telegram bot / Email / SMS)** | EASY | Telegram Bot API or SMTP relay + alert trigger rules, 1–2 days |
| 15 | **Privacy & data governance** (blur faces/plates in saved clips, retention TTL, notice) | MEDIUM | OpenCV Gaussian blur over face/plate boxes + cron cleanup, 3–5 days |
| 16 | **Public commuter congestion & route advisory page** | EASY | Read-only React route + rate-limited `/api/public/status`, 2–3 days |
| 17 | **GitHub Actions CI + Docker Compose smoke test** | EASY | `.github/workflows/ci.yml` running Vitest, backend tests, Python tests, Vite build, 1–2 days |
| 18 | **Dedicated mobile-first operator PWA view** | MEDIUM | Touch-optimized control cards + service worker manifest, 1 week |

---

## Part 3: Cleanup Changelog (`cleanup/stms-audit` branch)

### Files Deleted, Moved, Modified, and Created

| Action | Path | Reason |
|---|---|---|
| **DELETED** | `notimp.PNG` | Unrelated screenshot of an AI chat/git session; zero references |
| **DELETED** | `ITMS_Comprehensive_Project_Report.pdf` (root) | Byte-identical SHA256 duplicate of `docs/ITMS_Comprehensive_Project_Report.pdf` |
| **DELETED** | `Smart_Traffic_Management_System_Complete_Report.pdf` (root) | Byte-identical SHA256 duplicate of `docs/Smart_Traffic_Management_System_Complete_Report.pdf` |
| **DELETED** | `system_architecture_diagram.png` & `.svg` (root) | Byte-identical SHA256 duplicates of `docs/system_architecture_diagram.*` |
| **DELETED** | `AITMS_COMPLETE_IMPLEMENTATION_AND_TEST_REPORT.md` (root) | 124-byte pointer file; full report lives in `docs/` |
| **DELETED** | `generate_architecture_diagram.py`, `generate_comprehensive_report.py`, `generate_master_report.py` | One-time generator scripts whose outputs already exist in `docs/` |
| **DELETED** | `data/outputs/*.json` (27 files) | Old generated test-run outputs; `.gitkeep` kept and `data/outputs/*` added to `.gitignore` |
| **DELETED** | `docs/AITMS_Master_Implementation_and_Testing_Prompt.pdf` | AI prompt PDF, not project documentation |
| **DELETED** | `ai-engine/test_stage2_step2.py`, `ai-engine/test_stage2_step3.py`, `backend/test_stage2_step1.js` | Consolidated uncovered assertions into `ai-engine/test_aitms_ai_modules.py` and `backend/test_aitms_backend_api.js` before deletion |
| **DELETED** | `problem/*.PNG` (15 files), `ppt/photo/o1..o5.PNG`, `ppt/photo/overall system flow.PNG` | Verified by SHA256 + image dimensions against PPTX, PDF reports, and source code: unused anywhere |
| **MOVED** | `STAGE_1_AUDIT_REPORT.md`, `PROJECT_IMPROVEMENT_REPORT.md` -> `docs/reports/` | Organized audit evidence without losing history |
| **MOVED** | `docs/Stage_1_Project_Report.pdf`, `docs/Humanized_Stage_1_Project_Report.pdf` -> `docs/archive/` | Archived earlier stage PDFs |
| **MOVED** | `ppt/photo/op1.PNG..op4.PNG` -> `docs/screenshots/` | Verified used in `ppt/Team_8_STMS_Final PPT.pptx` and `ppt/STMS_Project_Report (2).pdf` |
| **CREATED** | `backend/Dockerfile`, `ai-engine/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf` | Fixed broken `docker-compose.yml` builds (Docker Engine not installed here, so untested) |
| **MODIFIED** | `.gitignore` | Added `*.log`, `data/videos/*`, `data/outputs/*` (preserving `.gitkeep`) |

### Dead Code Findings Inside Files
- **`frontend/src/services/api.js`**: 4 exported functions (`getRoadById`, `getCameraById`, `updateCamera`, `reconnectCamera`) were unused by any React page. Left intact as harmless REST client wrappers while new stream endpoints (`getStreams`, `createStream`, `updateStream`, etc.) were added and wired into `PhoneStreams.jsx` and `LiveControlRoom.jsx`.
- **`frontend/src/App.jsx` vs `Sidebar.jsx`**: 3 routes (`/analysis`, `/roads`, `/history`) are registered in `App.jsx` without links in `Sidebar.jsx` (preserved so direct navigation keeps working).

---

## Part 4: What Is Really Wrong With This Project Today (Simple Language)

1. **Two projects are mixed in one repository.** CorridorFlow AI (a static simulation app at the root) and AITMS (a Python + Node + React system in subfolders) share one repo. *Why it matters:* Examiners and developers get confused about which app to run. *Fix:* Documented the exact split in `README.md` without breaking Vercel root deployment (**Fixed in docs**). *Effort:* Done (1 hour).
2. **Offline video pipeline only runs basic vehicle counting/speed.** `VideoProcessor` does not run accident, animal, pedestrian, violation, or ANPR heads. *Why it matters:* Uploading a video on `/analysis` will never generate accident or violation alerts. *Fix:* Part 5 connected emergency, accident, animal, pedestrian, and violation detectors to `MultiStreamManager` for live streams (**Partly fixed — live streams connected; offline `VideoProcessor` still basic**). *Effort:* 1–2 days for offline parity.
3. **ANPR returns a fake placeholder plate.** `anpr_detector.py` returns `"DL01CA9999"` with `0.94` confidence because no OCR library is installed. *Why it matters:* Real E-Challans cannot be issued on fake plates. *Fix:* Disabled `anpr` (`false`) in live pipeline and relabelled UI (**Mitigated; real OCR remains future work**). *Effort:* 2–3 weeks.
4. **Simulated/random buttons and hardcoded metrics were unlabelled.** `TrafficViolations.jsx` created random `'DL04MB' + random` plates; `LiveCameras.jsx` displayed hardcoded `"6 vehicles / 42ms"`. *Why it matters:* Looks deceptive in a viva. *Fix:* Added `DEMO_MODE=false` default, gated random generators, and added `SIMULATED` badges (**Fixed**). *Effort:* Done.
5. **RTSP "camera test" was a mock.** `cameraController.js` always returned `"online"` for any `rtsp://` URL. *Why it matters:* Broken cameras looked healthy. *Fix:* Replaced with real OpenCV AI-Engine probe + TCP port check (**Fixed**). *Effort:* Done.
6. **Speed, density, and congestion thresholds are uncalibrated prototypes.** Default config thresholds (`low_max=5`, `severe_speed_below=15`) are generic guesses, not civil engineering standards. *Fix:* Calibrate per road width and speed limit using the new snapshot calibration tool. *Effort:* 1–2 days per site.
7. **No formal multi-video accuracy benchmark existed.** Counting accuracy had never been compared against ground truth. *Fix:* Performed initial ground-truth check on `traffic_road_01.mp4` (**16 actual vs 18 counted, +12.5% error**). Still need >= 3 real CCTV videos. *Effort:* 2–3 days.
8. **YOLOv8 on CPU is slow across many streams.** On 4 CPU cores, 8 simultaneous streams cannot run at 30 FPS. *Why it matters:* Frame queues back up or latency spikes if you don't drop old frames. *Fix:* Added latest-frame-only buffer, shared locked model, `inference_size=416`, and adaptive frame-skipping (**Fixed for CPU viability at ~5 FPS/stream; GPU still needed for 15–30 FPS**). *Effort:* Done for CPU graceful degradation.
9. **No user login or roles.** Every API endpoint was open without authentication. *Fix:* Added `STREAM_API_TOKEN` auth + rate limiting on `/api/streams` write routes (**Partly fixed; full user login/RBAC remains future work**). *Effort:* 1 week for RBAC.
10. **Docker Compose was broken.** Referenced `./backend`, `./frontend`, `./ai-engine` builds without Dockerfiles. *Fix:* Created all 3 Dockerfiles + `nginx.conf` (**Fixed in code; untested because Docker is not installed here**). *Effort:* 30 mins to verify on a machine with Docker.
11. **Environmental savings & Holt forecasts use assumed constants.** Fixed `14.5 s` delay savings and `0.00035 L/s` fuel rate are estimates, not field measurements. *Fix:* Labelled clearly in docs and UI. *Effort:* Field study / SUMO needed.
12. **Weather, night glare, and occlusion degrade accuracy.** Pre-trained COCO YOLOv8 misses Indian vehicle classes (auto-rickshaws) and struggles in rain/night/heavy occlusion; HSV emergency detection also false-triggers on plain red/blue cars. *Fix:* Fine-tune YOLO on Indian road datasets. *Effort:* 3–4 weeks.
13. **Claims in old reports exceeded the code.** E.g., Jetson TensorRT, MQTT, and live OCR were described as complete. *Fix:* Documented truthfully in Table 3 and `docs/limitations.md` (**Fixed**).

---

## Part 5: Multi-Phone Live Streaming & Signal Decision Architecture

### Architecture Diagram

```mermaid
flowchart LR
    P1["Phone 1 (IP Webcam / DroidCam)"] -->|HTTP MJPEG / RTSP Pull| ENG["Python AI Engine (:8000)"]
    P2["Phone 2..N (Larix Broadcaster)"] -->|RTMP Push| MTX["MediaMTX (:1935 -> :8554)"]
    MTX -->|RTSP Pull| ENG
    ENG -->|Shared YOLOv8n + ByteTrack + Detectors| DEC["AdaptiveSignalController (RED/YELLOW/GREEN)"]
    ENG -->|JPEG Snapshot / Annotated MJPEG| BE["Node.js Express Backend (:5000)"]
    DEC -->|Live Overview & Decisions| BE
    BE -->|Persist Readings & SignalDecision| DB["MongoDB / In-Memory Store"]
    BE -->|SSE /api/live/events (1s) + MJPEG Proxy| UI["React Control Room & Phone Streams (:3000)"]
```

### Data Model & Endpoints Added
- **Extended `Camera` (`backend/src/models/Camera.js`)**: `streamId`, `protocol` (`mjpeg`, `rtsp`, `rtmp_mediamtx`, `http_snapshot`, `file`), `roadName`, `approach`, `laneCount`, `countingLine`, `stopLine`, `roi`, `calibration`, `signalLightRoi`, `authUsername`/`authPassword` (server-side only, `select: false`, stripped from API output), `streamStatus`, `latencyMs`, `lastFrameAt`.
- **Extended `Junction` (`backend/src/models/Junction.js`)**: Supports any `>= 1` approaches, custom approach names, and optional `phases` grouping.
- **New `SignalDecision` (`backend/src/models/SignalDecision.js`)**: Stores timestamped signal states, active approaches, fail-safe status, and per-approach reasons for audit review.
- **Endpoints**: `GET/POST /api/streams`, `PUT/DELETE /api/streams/:id`, `POST /api/streams/:id/start|stop`, `GET /api/streams/:id/status|snapshot.jpg|annotated.mjpeg`, `POST /api/streams/probe`, `POST /api/streams/probe-snapshot.jpg`, `GET /api/live/overview`, `GET /api/live/events` (SSE), `GET /api/live/decisions`.

### Signal Decision Rules (`ai-engine/traffic/adaptive_controller.py`)
1. **No conflicting greens:** Opposing N+S and E+W share phases when `group_opposing=True`; custom approaches rotate safely one phase at a time. Conflicting approaches are never GREEN together.
2. **Demand split:** Webster/proportional green time from live ROI queue + flow rate.
3. **Bounds (`ai-engine/config/config.yaml`):** `min_green: 10s`, `max_green: 60s`, `yellow_time: 3s`, `all_red_time: 2s`, `max_red_wait: 120s`, `fail_safe_fixed_green: 20s`.
4. **Anti-starvation:** Approaches waiting `>= 120s` with queued vehicles take next priority.
5. **Emergency & safety holds:** Emergency detection transitions through safe yellow/all-red and holds green; pedestrian occupancy extends green by `+5s`; animal hazard triggers `ALL_RED_CAUTION_PAUSE`.
6. **Fail-safe & standalone:** Stalled/offline streams get fixed fallback shares with warnings; if all streams drop, `FAIL_SAFE_MODE` runs fixed-time rotation. A standalone road (`junctionId` empty or 1 approach) runs in `advisoryOnly` monitoring mode without a signal plan.

---

## Test Results & Benchmarks (Executed After Final Edits)

### Automated Test Runs

| Command | Scope | Result |
|---|---|---|
| `npm test` (repo root) | CorridorFlow AI (6 Vitest suites) | **PASS — 27 / 27 tests** |
| `cd backend; node test_aitms_backend_api.js` | AITMS Backend REST + Junction Conflict Invariant | **PASS — 14 / 14 tests** |
| `cd ai-engine; python test_aitms_ai_modules.py` | AI safety, violation, Webster FSM, emergency, 4-way MultiStreamManager | **PASS — 12 / 12 tests** |
| `cd ai-engine; python test_aitms_e2e_pipeline.py` | End-to-end 10-step AI verification pipeline | **PASS — 10 / 10 steps** |
| `python ai-engine/test_signal_engine.py` | N=1,2,3,4,6,8 safety, N+S/E+W grouping, anti-starvation, emergency, fail-safe | **PASS — All assertions** |
| `python tools/test_multiphone_e2e.py` | 4 fake MJPEG phones + FastAPI + Express + 401 auth + SSE + kill/restart reconnect | **PASS — All checks** |
| `cd frontend; npm run build` | Production Vite bundle (`dist/`) | **PASS — Built cleanly** |

### Load Test Table (Measured on This Machine: 4 CPU Cores, CPU-Only YOLOv8n @ 416px)

Command: `python tools/load_test_streams.py` (8 seconds per trial, `target_fps_per_stream=5.0`, `adaptive_degrade=true`)

| Streams (`N`) | Avg Processing FPS / Stream | Normalized CPU % (4 cores) | Raw Process CPU % | Avg Frame Grab Latency | Max Adaptive Frame Skip |
|---:|---:|---:|---:|---:|---:|
| **1** | 5.10 FPS | 25.7% | 102.9% | 59.3 ms | 8 |
| **2** | 6.33 FPS | 47.0% | 188.0% | 94.8 ms | 2 |
| **4** | 6.67 FPS | 63.0% | 251.8% | 77.0 ms | 2 |
| **6** | 6.29 FPS | 66.4% | 265.6% | 71.7 ms | 5 |
| **8** | 5.04 FPS | 66.9% | 267.6% | 82.8 ms | 8 |

*(Note: `N=1` uses 1280x720 `traffic_road_01.mp4` which takes slightly longer per frame than `v3.mp4`/`tv2.mp4` 640x360 mixed in `N=2..8`. During this test, the HSV emergency detector also false-triggered `FIRE_TRUCK`/`POLICE` on bright red/blue animated cars in `traffic_road_01.mp4`.)*

### Accuracy Check (Measured on `data/videos/traffic_road_01.mp4`)

Command: `python tools/accuracy_check.py` (12s, 360 frames, counting line at `y = 0.60 * 720 = 432 px`)
- **Ground-truth line crossings** (exact deterministic vehicle trajectory count from `data/create_sample_video.py` + visual contact sheet verification): **16**
- **System line crossings (`VideoProcessor`)**: **18** (`cars: 6, motorcycles: 2, buses: 1, trucks: 9`)
- **Error**: **+2 crossings (+12.5%)** — caused by MOG2 motion-blob splitting/re-ID when animated top-down shapes pass close together.

---

## Honest Status Summary

### Working
- CorridorFlow static web app + 27 Vitest tests.
- Single-video offline YOLOv8 + ByteTrack + counting + speed + H.264 output + real progress bar.
- Multi-phone HTTP MJPEG live ingestion (`1..N` dynamic streams), real snapshot & probe, canvas calibration UI, Live Control Room over 1s SSE, annotated MJPEG preview proxy.
- Signal decision engine with N-approach safety invariants, opposing phase grouping, anti-starvation, emergency preemption, and stream-loss fail-safe mode.
- Backend API auth (`STREAM_API_TOKEN`), rate limiting, SSRF URL validation, `DEMO_MODE=false` gating.

### Partly Working
- **Emergency vehicle detection**: Works on clean red/white/blue beacon crops, but HSV rules false-trigger on plain red/blue cars.
- **Signal light HSV reader (`signalLightRoi`)**: Implemented and configurable, experimental accuracy under real glare/exposure.
- **Predictions & Environmental Telemetry**: Math works, but defaults to heuristic/assumed baselines without continuous long-term traffic data.

### Not Working / Disabled
- **ANPR License Plate OCR**: No real OCR engine integrated; disabled (`anpr: false`) on live streams (`recognize_crop()` still has `"DL01CA9999"` placeholder for unit tests).
- **Physical Traffic Signal Hardware Control**: Intentionally absent (advisory software only).
- **User Accounts / RBAC**: Only shared `STREAM_API_TOKEN` exists.

### Not Tested by the Agent
- **Docker Compose (`docker compose up`)**: Docker Engine is not installed in this environment.
- **Real Android phones on Wi-Fi (IP Webcam / DroidCam)** and **MediaMTX + Larix Broadcaster on mobile data**: Tested only with local fake MJPEG phone servers (`tools/fake_phone_streams/run.py`), not physical Android handsets or cellular NAT.

---

## Next 10 Steps You Should Take (In Order)

1. **Test with fake phones on your laptop first:** Start `ai-engine`, `backend`, `frontend`, and `python tools/fake_phone_streams/run.py --count 4`, then open `http://localhost:3000/control-room`.
2. **Test Mode A with 2 real Android phones on your hotspot:** Install **IP Webcam**, set 720p @ 15 FPS, register both URLs in **Phone Streams**, grab real snapshots, and calibrate the counting lines and 2-point speed distances.
3. **Test Docker on a machine with Docker Desktop:** Run `docker compose up --build` and verify all 4 containers communicate cleanly.
4. **Test Mode B (MediaMTX + Larix) for mobile data:** Download MediaMTX, change the passwords in `deploy/mediamtx/mediamtx.yml`, and test pushing from Larix Broadcaster over 4G/5G via Tailscale or a VPS.
5. **Run the accuracy check on 3 real intersection videos:** Count vehicles by eye on `tv2.mp4`, `tv3.mp4`, and a phone-recorded road clip, and record a precision/recall/counting-error table for your project viva.
6. **Disable or tune HSV emergency detection during normal demos** (set `detectors.emergency: false` in `ai-engine/config/config.yaml` if red/blue cars trigger false ambulances) until you train a real emergency-vehicle YOLO model.
7. **Integrate EasyOCR (`easyocr`) into `anpr_detector.py`** and remove the `"DL01CA9999"` placeholder so ANPR becomes genuine.
8. **Fine-tune YOLOv8n on Indian road classes** (auto-rickshaw, e-rickshaw, cattle, helmetless riders) using Roboflow/custom labelled data on Google Colab GPU.
9. **Add a GitHub Actions CI workflow** to automatically run `npm test`, `backend/test_aitms_backend_api.js`, `ai-engine/test_aitms_ai_modules.py`, `test_signal_engine.py`, and `frontend` build on every push.
10. **Add user login & RBAC** (`Admin`, `Operator`, `Viewer`) before exposing the dashboard on any shared network.

---

## Part 6: Real-Time IP Webcam Integration, API Parity & Memory-Stability Fixes

### Key Improvements Completed
- **Live Camera Stream Metrics & Bugfixes (`ai-engine/video/multi_stream_manager.py`, `mobile_stream_ingest.py`, `detection/accident_detector.py`):**
  - Added per-stream `intervalCount` and trailing 60-second `vehiclesPerMinute` counting alongside `lineCrossedTotal` and `detections: [{trackId, className, confidence, bbox}]`.
  - Fixed a silent `NameError` (`density = self.analyzers[sid].determine_density_level(active_in_roi)`) in `MultiStreamManager._process_single_stream_frame` and fixed OpenCV `CAP_PROP_OPEN_TIMEOUT_MSEC`/`CAP_PROP_READ_TIMEOUT_MSEC` initialization via `cv2.CAP_FFMPEG` parameters before stream open.
  - Fixed a ~12 MB/sec memory growth in `AccidentDetector.RollingRingBuffer` caused by buffering up to 450 uncompressed BGR frames per stream; switched ring-buffer storage to JPEG-compressed bytes and added stale track/event pruning plus clean `worker.join()` in `MultiStreamManager.stop()`.
- **Backend API & Persistence (`backend/src/`):**
  - Added `GET /api/traffic/live`, `GET /api/system/health` (alongside updated `GET /api/telemetry/system-health`), `GET /api/emergency/status`, `GET /api/emergency/events`, and camera control aliases `POST /api/cameras/:cameraId/{connect,start,disconnect,stop}` and `GET /api/cameras/:cameraId/status`.
  - Added `startLiveTelemetrySync()` (`streamController.js` / `server.js`) and timestamp deduplication so live frames persist real `TrafficReading` rows (keeping `averageSpeedKmh: null` when uncalibrated) without duplicating unchanged frames.
  - Replaced static Jetson / hardcoded environmental fallbacks on `SystemHealth.jsx` with live AI Engine, host/CPU/RAM, active stream FPS, and error diagnostics; added `vehiclesPerMinute` / `intervalCount` flow display to `LiveCameras.jsx`.

### Verified Hardware & Network Check (Session State)
- **Moto G32 / Tailscale Live Check:** `tailscale` CLI/service is not running on this laptop during this session, and both previously observed endpoints (`100.104.29.10:8080` and `10.31.21.22:8080`) timed out. Physical phone streaming is therefore marked **`CANNOT BE VERIFIED LIVE (phone/Tailscale unreachable from this laptop right now)`**; HTTP MJPEG IP Webcam ingestion, endpoint discovery, auth, drop isolation, and auto-reconnect were verified against local `FakePhoneServer` HTTP MJPEG servers (`tools/test_multiphone_e2e.py`).

### Verified Test Suite Results (Run After Final Code Edits)
- Root Vitest suite (`npm test`): **27 / 27 passed** (6 test files)
- Backend API integration (`backend/test_aitms_backend_api.js`): **15 / 15 passed**
- Python AI modules (`ai-engine/test_aitms_ai_modules.py`): **12 / 12 passed**
- Python E2E pipeline (`ai-engine/test_aitms_e2e_pipeline.py`): **10 / 10 workflow steps passed**
- Python adaptive signal controller (`ai-engine/test_signal_engine.py`): **Passed**
- Multi-phone E2E security/WebSocket/SSE/reconnect (`python tools/test_multiphone_e2e.py`): **Passed** (4 concurrent HTTP MJPEG streams, 401 auth checks, HMAC ticket, IP Webcam `/video` discovery, `UNAVAILABLE_UNCALIBRATED` speed, `emergencyClassesSupported: false`, stream-drop isolation & recovery, DB persistence)
- Continuous 20s stability & memory check (`python tools/test_long_running.py`): **Passed** (`startRss=427.34MB`, `endRss=421.55MB`, `delta=-5.79MB`, clean thread shutdown verified)
- Frontend production build (`frontend`: `npm run build`): **Passed** (2380 modules transformed)

