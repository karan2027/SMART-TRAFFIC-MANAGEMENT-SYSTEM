# SMART-TRAFFIC-MANAGEMENT-SYSTEM (CorridorFlow AI + AITMS)

> **SAFETY WARNING:** This is a **research and demonstration prototype**, not a certified traffic signal controller. All signal states (`GREEN` / `YELLOW` / `RED`) are **advisory / recommended virtual decisions** only. This software must **never** be connected to real traffic-light hardware or street cabinets.

---

## Repository Layout

This repository contains **two distinct projects**:

1. **CorridorFlow AI (Repository Root):** A zero-build static web application (`index.html`, `styles.css`, `src/`, `api/analyze.js`, `tests/`, `vercel.json`, root `package.json`). Simulates a 4-junction arterial corridor, decides Edge vs. Cloud AI routing, handles emergency preemption, and proxies optional Gemini API forecasting on Vercel.
2. **AITMS — Advanced Intelligent Traffic Management System (`ai-engine/` + `backend/` + `frontend/`):** A 3-tier full-stack computer-vision & multi-phone traffic monitoring platform:
   - `ai-engine/`: Python FastAPI + OpenCV + YOLOv8 + ByteTrack + Adaptive Signal Decision Engine.
   - `backend/`: Node.js + Express + Mongoose REST & SSE API (with automatic in-memory fallback when MongoDB is unavailable).
   - `frontend/`: React + Vite operations dashboard (20 pages including **Live Control Room** and **Phone Streams**).
   - `deploy/mediamtx/`: MediaMTX config & guide for online mobile-data streaming via Larix Broadcaster.
   - `tools/fake_phone_streams/`: Local HTTP MJPEG & RTMP test generator (`python tools/fake_phone_streams/run.py --count 4`).
   - `docs/`: Technical docs, audit & changelog (`docs/AUDIT_AND_CHANGELOG.md`), archived reports, and screenshots.

---

## Quick Start — AITMS (Full-Stack + Multi-Phone Live Streaming)

### Prerequisites
- **Python** 3.10–3.13, **Node.js** >= 20, **FFmpeg** on `PATH`
- Optional: MongoDB (automatically falls back to in-memory storage if MongoDB is not running)

### 1. Configure Environment
```bash
cp .env.example .env
# Edit .env:
#   DEMO_MODE=false                 (keep false for real-data-only mode; true enables demo generators)
#   STREAM_API_TOKEN=my-secret      (optional token protecting stream write routes)
```

### 2. Generate Sample Test Video (If Running Without a Live Camera)
```bash
python data/create_sample_video.py
```

### 3. Install & Run AI Engine (Terminal 1)
```bash
cd ai-engine
pip install -r requirements.txt
python main.py --server --port 8000
```

### 4. Install & Run Backend API (Terminal 2)
```bash
cd backend
npm install
npm start
```

### 5. Install & Run React Dashboard (Terminal 3)
```bash
cd frontend
npm install
npm run dev
```
Open **`http://localhost:3000`** and navigate to **Phone Streams**, **Live Monitoring**, or **Live Control Room** in the sidebar.

### 6. Test Without Real Phones (Fake Phone Streams)
```bash
python tools/fake_phone_streams/run.py --count 4
```
This serves looping video feeds at `http://127.0.0.1:8081/video` .. `8084/video` that you can register in **Phone Streams**.

---

## Live Streaming Modes (Phone Camera & YouTube Live)

### Mode A: Same Wi-Fi / Mobile Hotspot / Tailscale (IP Webcam / DroidCam / Android IP Camera)
1. Install **IP Webcam**, **DroidCam**, or **Android IP Camera (DigitallyRefined)** on Android.
2. Connect phone and laptop to the same Wi-Fi/hotspot or Tailscale network.
3. Open **Phone Streams** (`http://localhost:3000/phone-streams`), enter your phone's IP and port (e.g. `8080` or `4444`), click **Verify IP Webcam Endpoints**, inspect the calibration snapshot, and click **Register & Watch Live**.
   - Supported URLs: `http://<ip>:8080/video`, `https://<ip>:4444/video/mjpeg`, `rtsps://<ip>:8554/live`, `rtsp://...`.

### Mode B: Live YouTube Traffic Cam URL
1. Paste any public live YouTube traffic camera URL (`https://www.youtube.com/watch?v=...` or `https://youtube.com/live/...`) into **Verify IP Webcam Endpoints** or **Stream URL** on **Phone Streams**.
2. `ai-engine` resolves the stream URL via `yt-dlp` (included in `ai-engine/requirements.txt`) and runs live YOLOv8 + ByteTrack detection and counting.

### Mode C: Mobile Data / Online Across Networks (PUSH via MediaMTX)
1. Deploy MediaMTX using [`deploy/mediamtx/mediamtx.yml`](deploy/mediamtx/mediamtx.yml) (see [`deploy/mediamtx/README.md`](deploy/mediamtx/README.md)).
2. Install **Larix Broadcaster** on each phone and push RTMP to `rtmp://<server-ip>:1935/road1`, `/road2`, etc.
3. Register each stream in **Phone Streams** with protocol `RTMP via MediaMTX` and pull URL `rtsp://<server-ip>:8554/road1`.

---

## Quick Start — CorridorFlow AI (Root Static App)

```bash
npm install
npm test
npm start
```
See `tests/` for the 27 Vitest unit and integration tests.

---

## Current Limitations (Honest Summary)

- **Advisory Only:** Virtual signal outputs (`GREEN` / `YELLOW` / `RED`) are recommendations only; no hardware relay interface exists.
- **CPU Performance:** On a 4-core CPU without GPU, YOLOv8n processes ~5–6.7 FPS per stream across 1–8 streams using adaptive frame skipping.
- **ANPR OCR Disabled:** `anpr_detector.py` only validates Indian plate syntax (`^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}$`) and does not run real OCR in live video (`anpr: false` in `config.yaml`).
- **Heuristic Detectors:** Emergency vehicle detection uses HSV color ratios (which can false-trigger on plain red/blue cars); environmental savings and Holt predictions use assumed/heuristic parameters unless fed long-term real counts.
- **No User Accounts:** Stream write operations use a shared `STREAM_API_TOKEN`, but there is no multi-user login/RBAC yet.
- **Single-Stream Calibration Defaults:** Speed accuracy requires 2-point distance calibration per camera; uncalibrated streams are marked `(Est)`.

See [`docs/limitations.md`](docs/limitations.md) and [`docs/AUDIT_AND_CHANGELOG.md`](docs/AUDIT_AND_CHANGELOG.md) for the complete audit, test results, and roadmap.
