# REST & SSE API Documentation — AITMS

Base URL: `http://localhost:5000/api`

---

## 1. Multi-Phone Live Streams (`/api/streams`) & WebSocket (`/ws/live`)

When `STREAM_API_TOKEN` is set in `.env`, **all** `/api/streams*`, `/api/live*`, and `/ws/live` routes require authentication (`x-api-token: <token>` or `Authorization: Bearer <token>`, or short-lived HMAC `?ticket=...` from `POST /api/streams/session-ticket` for `<img>`, `EventSource`, and `WebSocket`). Write routes are rate-limited to 60 requests/min/IP.

- **`POST /api/streams/session-ticket`**: Exchanges `x-api-token` for a 15-minute HMAC-signed ticket for browser `<img>` / SSE / WebSocket URLs.
- **`GET /api/streams/discover-tailscale`**: Runs `tailscale status --json` on the host to list active Tailscale peers (`100.x.y.z`).
- **`POST /api/streams/discover-ipwebcam`**: Probes `/video`, `/videofeed`, `/mjpegfeed`, `/shot.jpg`, and RTSP on a host:port and returns verified decodable endpoints.
- **`GET /api/streams`**: List all registered phone/live streams (including any `CAMERA_*` `.env` cameras) with health and latest CV metrics (credentials are never returned).
- **`POST /api/streams`**: Register a phone stream (`name`, `protocol`: `mjpeg | rtsp | rtmp_mediamtx | http_snapshot | file`, `url`, `roadName`, optional `junctionId`, `approach`, `laneCount`, `countingLine`, `stopLine`, `roi`, `calibration`, `signalLightRoi`, `username`, `password`, `autoStart`).
- **`PUT /api/streams/:id`**: Update stream metadata or calibration geometry and resync to AI engine.
- **`DELETE /api/streams/:id`**: Stop worker and remove stream.
- **`POST /api/streams/:id/start`** / **`POST /api/streams/:id/stop`**: Start or stop live ingestion and AI processing for a stream.
- **`GET /api/streams/:id/status`**: Get live stream health (`CONNECTING`, `LIVE`, `STALLED`, `OFFLINE`, `STOPPED`), FPS, latency, and CV metrics.
- **`POST /api/streams/probe`**: Test reachability of a stream URL using real OpenCV capture (returns `is_reachable`, `latency_ms`, `resolution`, `error`).
- **`POST /api/streams/probe-snapshot.jpg`**: Grab a real single JPEG frame from a stream URL for calibration.
- **`GET /api/streams/:id/snapshot.jpg`**: Latest raw JPEG snapshot from an active or reachable stream.
- **`GET /api/streams/:id/annotated.mjpeg`**: Live `multipart/x-mixed-replace` annotated video feed from the AI engine.

---

## 2. Live Control Room & Signal Decisions (`/api/live`) — Part 5

- **`GET /api/live/overview`**: Returns `advisoryNotice`, `aiEngineOnline`, `modelCapabilities`, `demoMode`, `streamAuthRequired`, all registered `streams` with latest CV metrics (including live `detections` with track IDs and confidences, and `averageSpeedKmh: null` when uncalibrated), and per-junction `junctions` signal decisions.
- **`WS /ws/live`**: Primary WebSocket stream pushing live `SNAPSHOT` and 1s `TICK` overviews (authenticated via `x-api-token` or `?ticket=...`).
- **`GET /api/live/events`**: Server-Sent Events (SSE) fallback pushing the live overview snapshot/tick every 1 second and persisting periodic `TrafficReading` and `SignalDecision` audit records.
- **`GET /api/live/decisions`**: Historical signal decision audit log (`?junctionId=JUNC001&limit=50`).

---

## 3. Core Roads, Cameras, Junctions & Video Analysis

- **Health:** `GET /api/health` (returns `demoMode`, `streamAuthRequired`, `advisoryNotice`, uptime).
- **Roads:** `GET /api/roads`, `GET /api/roads/:roadId`, `POST /api/roads`.
- **Cameras:** `GET /api/cameras`, `GET /api/cameras/:cameraId`, `POST /api/cameras`, `PUT /api/cameras/:cameraId`, `DELETE /api/cameras/:cameraId`, `POST /api/cameras/:cameraId/test` (real HTTP HEAD or OpenCV/TCP probe — no RTSP mock), `POST /api/cameras/:cameraId/reconnect`.
- **Junctions:** `GET /api/junctions`, `POST /api/junctions` (supports `>= 1` approaches), `GET /api/junctions/:junctionId`, `PUT /api/junctions/:junctionId/phase`, `POST /api/junctions/:junctionId/emergency`, `POST /api/junctions/:junctionId/emergency/clear`, `GET /api/junctions/:junctionId/spat`, `POST /api/junctions/:junctionId/pedestrians`, `GET /api/junctions/:junctionId/stream`.
- **Traffic & Analysis:** `GET /api/traffic/readings`, `GET /api/traffic/latest`, `GET /api/traffic/summary`, `GET /api/analysis/jobs`, `GET /api/analysis/jobs/:jobId`, `POST /api/analysis/start`, `POST /api/analysis/upload`.
- **Safety, Enforcement & Telemetry:** `/api/incidents/*`, `/api/hazards/*`, `/api/violations/*`, `/api/anpr/*`, `/api/corridors/*`, `/api/predictions/*`, `/api/alerts/*`, `/api/telemetry/*`.

---

## 4. Python AI Engine Direct Endpoints (`http://localhost:8000`)

- `GET /health`
- `POST /analyze`, `POST /analyze-sync`
- `POST /streams`, `GET /streams`, `DELETE /streams/{stream_id}`
- `POST /streams/{stream_id}/start`, `POST /streams/{stream_id}/stop`
- `GET /streams/{stream_id}/status`, `GET /streams/{stream_id}/snapshot.jpg`, `GET /streams/{stream_id}/annotated.mjpeg`
- `POST /streams/probe`, `POST /streams/probe-snapshot.jpg`
- `GET /junctions/{junction_id}/decision`, `GET /live/overview`
- Legacy Stage 2 4-way endpoints: `POST /junction/start`, `GET /junction/status`, `POST /junction/emergency`, `POST /junction/emergency/clear`, `POST /junction/stop`.
