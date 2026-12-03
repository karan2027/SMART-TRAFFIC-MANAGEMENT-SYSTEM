# Documented Technical Limitations — STMS / AITMS

## 1. Research / Advisory Scope
- All signal outputs (`GREEN`, `YELLOW`, `RED`, countdowns, and reasons) are **advisory virtual recommendations only**. The software does not interface with physical traffic-signal controllers or NEMA/Model-170 relays.

## 2. Multi-Phone Live Streaming & CPU Bounds
- Running YOLOv8n (`yolov8n.pt`) on a 4-core CPU without a GPU achieves ~5.0–6.7 FPS per stream across 1–8 streams by dynamically increasing frame skipping (`adaptive_degrade`, skip 2..8). Real-time 30 FPS multi-stream inference requires a CUDA GPU or TensorRT edge device.
- Wi-Fi / mobile-data jitter can cause `STALLED` (>5 s without a frame) or `OFFLINE` (>30 s) transitions; when a stream drops, the controller falls back to fixed-time shares for that approach (or `FAIL-SAFE MODE` if all streams drop).
- Mode B (Larix + MediaMTX over mobile data) is configured and documented in `deploy/mediamtx/`, but has not been tested end-to-end on cellular networks by the agent.

## 3. Speed Estimation & Perspective Calibration
- Speed in km/h relies on a 2-point pixel-to-meter reference calibration. Uncalibrated streams are explicitly labelled `Estimated` / `(Est)` and are inaccurate under oblique camera angles.

## 4. Object Detection, Indian Traffic Classes & Occlusion
- Pre-trained COCO `yolov8n.pt` detects `car`, `motorcycle`, `bus`, and `truck`, but does **not** natively distinguish Indian-specific classes such as auto-rickshaws, e-rickshaws, tractors, or hand-carts.
- Performance degrades in night glare, heavy rain, fog, and heavy occlusion (trucks hiding two-wheelers).
- On synthetic 2D animations (`traffic_road_01.mp4`), `tracker.py` falls back to MOG2 motion-blob tracking, which measured `18` line crossings vs `16` ground-truth crossings (`+12.5%` overcount due to blob splitting).

## 5. Detector & Module Limitations
- **ANPR (`anpr_detector.py`):** Real OCR is **not** integrated; `anpr` is disabled (`false`) in `config.yaml` for live streams. `recognize_crop()` still contains a placeholder default (`DL01CA9999`) for offline format-validation testing.
- **Emergency Vehicle Detector (`emergency_detector.py`):** Uses HSV color thresholds (red body, white+red, blue roof region), which produced false positives (`FIRE_TRUCK` / `POLICE`) on plain red and blue vehicles during load testing.
- **Signal Light HSV Reader (`signalLightRoi`):** Experimental heuristic sensitive to glare, camera exposure, and LED flicker.
- **Predictions & Environmental Telemetry:** Current demand forecasting uses Holt's double exponential smoothing (or heuristic baseline multipliers when DB history is empty), and environmental telemetry uses fixed literature constants (`0.00035 L/s` idle fuel, `2.31 kg CO2/L`) rather than field-measured delay reductions.
- **Authentication:** Stream write routes support a shared `STREAM_API_TOKEN`, but full user login/RBAC (Admin/Operator/Viewer) is not yet implemented.
