# Setup & Installation Guide — AITMS & Multi-Phone Streaming

## 1. Prerequisites
- **Node.js**: v20.0.0 or higher
- **Python**: v3.10 to v3.13
- **FFmpeg**: Installed and available on `PATH` (for H.264 video transcoding and optional RTMP testing)
- **MongoDB**: Optional local/Atlas URI (`MONGODB_URI`); backend automatically uses an in-memory store if MongoDB is unreachable.

## 2. Environment Configuration
Copy `.env.example` to `.env` in the repository root:
```bash
cp .env.example .env
```
Key variables:
- `DEMO_MODE=false` — Disables synthetic/random UI generators by default. Set to `true` only for viva/demo simulation buttons.
- `STREAM_API_TOKEN=change-me-local-token` — Required for all `/api/streams*`, `/api/live*`, and `/ws/live` routes when set.
- `AI_SERVICE_URL=http://localhost:8000` — URL where Node backend reaches the Python AI engine.
- `CAMERA_ID`, `CAMERA_NAME`, `CAMERA_HOST`, `CAMERA_PORT`, `CAMERA_STREAM_PATH`, `CAMERA_USERNAME`, `CAMERA_PASSWORD`, `CAMERA_JUNCTION_ID`, `CAMERA_APPROACH`, `CAMERA_AUTO_START` — Optional environment-based auto-registration for your Moto G32 IP Webcam over Tailscale (never commit real passwords).
- `VITE_API_BASE_URL` (frontend build env) — Defaults to `/api` locally. For a public Vercel frontend talking to your local laptop backend, expose Node (`:5000`) over HTTPS via **Tailscale Funnel** or **Cloudflare Tunnel** (`https://your-tunnel/api`) rather than exposing the phone's IP Webcam port directly.

## 3. Install & Run Locally

### Terminal 1 — Python AI Engine
```bash
cd ai-engine
python -m pip install -r requirements.txt
python main.py --server --port 8000
```

### Terminal 2 — Node.js Backend
```bash
cd backend
npm install
npm start
```

### Terminal 3 — React Dashboard
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:3000`.

## 4. Running Without Real Phones (Fake Phone Streams)
```bash
python tools/fake_phone_streams/run.py --count 4
```
Register `http://127.0.0.1:8081/video` through `http://127.0.0.1:8084/video` in **Phone Streams**.

## 5. Online Mobile-Data Streaming (MediaMTX)
See [`deploy/mediamtx/README.md`](../deploy/mediamtx/README.md) for MediaMTX + Larix Broadcaster instructions (VPS ports 1935/8554 or Tailscale / Cloudflare Tunnel).

## 6. Docker Compose
Dockerfiles exist for `ai-engine/`, `backend/`, and `frontend/` alongside `docker-compose.yml`.
```bash
docker compose up --build
```
*(Note: Docker Engine was not installed in the verification environment, so `docker compose up` has not been executed by the agent yet.)*
