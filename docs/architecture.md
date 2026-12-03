# System Architecture & Design — AITMS & Multi-Phone Streaming

> **Safety Warning:** Recommended virtual signal states only. Never connected to real traffic-light hardware.

## 1. High-Level 3-Tier Architecture

```text
+------------------------------------------------------------------+
|                   ANDROID PHONES / CCTV / TEST                   |
|  Mode A (PULL): IP Webcam / DroidCam HTTP MJPEG or RTSP          |
|  Mode B (PUSH): Larix Broadcaster -> MediaMTX -> RTSP Pull       |
+---------------------------------+--------------------------------+
                                  |
                                  v
+------------------------------------------------------------------+
|                  PYTHON AI ENGINE (FastAPI :8000)                |
|  - MobileStreamWorker per stream (latest frame, backoff 1..30s)  |
|  - Shared YOLOv8n (Lock-guarded) + ByteTrack per stream          |
|  - Adaptive Frame-Skip Degrade (target FPS vs CPU load)          |
|  - Connected Detectors: Emergency, Accident, Animal, Pedestrian, |
|    Violation, Experimental HSV Signal Light Reader (ANPR OFF)    |
|  - AdaptiveSignalController (N>=1 approaches, anti-starvation,   |
|    emergency hold, stream fail-safe, standalone advisory mode)   |
+---------------------------------+--------------------------------+
                                  | HTTP REST + MJPEG Proxy
                                  v
+------------------------------------------------------------------+
|                 NODE.JS EXPRESS BACKEND (:5000)                  |
|  - Auth (STREAM_API_TOKEN) + Rate Limiting + SSRF URL Guard      |
|  - MongoDB / In-Memory Fallback (Camera, Road, Junction,         |
|    TrafficReading, SignalDecision audit logs)                    |
|  - Real-Time SSE (/api/live/events) & MJPEG Stream Proxy         |
+---------------------------------+--------------------------------+
                                  | SSE (1s) + REST + MJPEG
                                  v
+------------------------------------------------------------------+
|                   REACT DASHBOARD UI (:3000)                     |
|  - Live Control Room (multi-phone grid, signals, alerts, SSE)    |
|  - Phone Streams (setup, real probe/snapshot, canvas calibration)|
|  - Video Analysis, Analytics, History, Safety & Admin Pages      |
+------------------------------------------------------------------+
```

## 2. Offline Video vs. Live Multi-Phone Pipeline

- **Offline Video (`ai-engine/video/processor.py`):** Reads `.mp4/.avi/.mov`, runs YOLOv8 + ByteTrack + counting line + speed estimator + traffic analyzer, transcodes annotated output to H.264 MP4 via FFmpeg, and writes summary JSON.
- **Live Multi-Phone (`ai-engine/video/multi_stream_manager.py`):** Dynamically manages `1..N` concurrent `MobileStreamWorker` threads, drops stale frames to bound latency, shares one YOLOv8 model across threads with a lock, feeds per-stream metrics into per-junction `AdaptiveSignalController` state machines, and serves annotated MJPEG previews + real-time decisions.
