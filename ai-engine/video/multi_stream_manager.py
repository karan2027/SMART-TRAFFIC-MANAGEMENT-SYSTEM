"""
Multi-Stream Ingestion, Perception, and Virtual Signal Decision Manager.
Extends Stage 2 4-way manager to support any N dynamic phone/camera streams,
shared YOLOv8 inference with lock, adaptive frame-skip degrade, connected
safety/violation detectors, and per-junction recommended signal plans.

Note: Signal decisions are ADVISORY ONLY and are never connected to real traffic-light hardware.
"""

import os
import cv2
import time
import yaml
import logging
import threading
import requests
import numpy as np
from collections import deque
from typing import Dict, Any, Optional, List

from detection.detector import VehicleDetector
from detection.emergency_detector import EmergencyVehicleDetector
from detection.accident_detector import AccidentDetector
from detection.animal_hazard_detector import AnimalHazardDetector
from detection.pedestrian_safety_detector import PedestrianSafetyDetector
from detection.violation_detector import TrafficViolationDetector
from tracking.tracker import VehicleTracker
from counting.counter import VehicleCounter
from speed.estimator import SpeedEstimator
from traffic.analyzer import TrafficAnalyzer
from traffic.adaptive_controller import AdaptiveSignalController, ADVISORY_WARNING
from video.mobile_stream_ingest import (
    MobileStreamWorker,
    grab_snapshot_jpeg,
    _mask_url,
    load_env_camera_configs
)

logger = logging.getLogger("MultiStreamManager")


def classify_signal_light_hsv(frame: np.ndarray, roi_norm: Dict[str, float]) -> str:
    """
    Experimental: Classifies a real traffic light's color inside a normalized bounding box
    [x1, y1, x2, y2] using HSV masks. Returns RED, YELLOW, GREEN, or UNKNOWN.
    """
    if frame is None or not roi_norm:
        return "UNKNOWN"
    try:
        h, w = frame.shape[:2]
        x1 = max(0, min(w - 1, int(float(roi_norm.get("x1", 0)) * w)))
        y1 = max(0, min(h - 1, int(float(roi_norm.get("y1", 0)) * h)))
        x2 = max(0, min(w, int(float(roi_norm.get("x2", 0)) * w)))
        y2 = max(0, min(h, int(float(roi_norm.get("y2", 0)) * h)))
        if (x2 - x1) < 6 or (y2 - y1) < 6:
            return "UNKNOWN"

        crop = frame[y1:y2, x1:x2]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        area = float(crop.shape[0] * crop.shape[1])

        red1 = cv2.inRange(hsv, np.array([0, 120, 120]), np.array([10, 255, 255]))
        red2 = cv2.inRange(hsv, np.array([165, 120, 120]), np.array([180, 255, 255]))
        red_ratio = float(np.count_nonzero(cv2.bitwise_or(red1, red2))) / area

        yel_mask = cv2.inRange(hsv, np.array([15, 120, 120]), np.array([35, 255, 255]))
        yel_ratio = float(np.count_nonzero(yel_mask)) / area

        grn_mask = cv2.inRange(hsv, np.array([40, 90, 100]), np.array([95, 255, 255]))
        grn_ratio = float(np.count_nonzero(grn_mask)) / area

        best_color, best_val = max(
            [("RED", red_ratio), ("YELLOW", yel_ratio), ("GREEN", grn_ratio)],
            key=lambda kv: kv[1]
        )
        return best_color if best_val >= 0.06 else "UNKNOWN"
    except Exception:
        return "UNKNOWN"


class MultiStreamManager:
    """
    Unified Multi-Stream Ingestion & Adaptive Control Orchestrator.
    Supports both:
    - Dynamic runtime registration of N streams (1..8+) across junctions or standalone roads.
    - Legacy 4-way constructor signature (stream_sources={"NORTH": ..., ...}) for Stage 2 CLI/tests.
    """

    def __init__(
        self,
        stream_sources: Optional[Dict[str, str]] = None,
        junction_id: str = "JUNC001",
        config_path: str = "config/config.yaml",
        backend_api_url: str = "http://localhost:5000",
        sync_with_backend: bool = True,
        detector: Optional[VehicleDetector] = None
    ):
        self.junction_id = junction_id
        self.stream_sources = stream_sources or {}
        self.backend_api_url = backend_api_url.rstrip("/")
        self.sync_with_backend = sync_with_backend

        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cfg_file = os.path.join(base_dir, config_path) if not os.path.isabs(config_path) else config_path
        with open(cfg_file, 'r') as f:
            self.cfg = yaml.safe_load(f)

        ms_cfg = self.cfg.get("multi_stream", {})
        sig_cfg = self.cfg.get("signal_controller", {})
        det_cfg = ms_cfg.get("detectors", {})

        self.max_streams = int(ms_cfg.get("max_streams", 8))
        self.base_process_every_n = max(1, int(ms_cfg.get("process_every_n_frames", 2)))
        self.inference_size = int(ms_cfg.get("inference_size", 416))
        self.target_fps_per_stream = float(ms_cfg.get("target_fps_per_stream", 5.0))
        self.adaptive_degrade = bool(ms_cfg.get("adaptive_degrade", True))
        self.max_adaptive_skip = int(ms_cfg.get("max_adaptive_skip", 8))
        self.stalled_threshold_sec = float(ms_cfg.get("stalled_threshold_seconds", 5.0))
        self.offline_threshold_sec = float(ms_cfg.get("offline_threshold_seconds", 30.0))

        self.enabled_detectors = {
            "emergency": bool(det_cfg.get("emergency", False)),
            "accident": bool(det_cfg.get("accident", True)),
            "pedestrian": bool(det_cfg.get("pedestrian", True)),
            "animal": bool(det_cfg.get("animal", True)),
            "violation": bool(det_cfg.get("violation", True)),
            "anpr": False,  # Disabled until real OCR engine is integrated
            "signal_light_hsv": bool(det_cfg.get("signal_light_hsv", True)),
        }
        self.require_calibration_for_speed = bool(ms_cfg.get("require_calibration_for_speed", True))

        self.sig_min_green = int(sig_cfg.get("min_green", 10))
        self.sig_max_green = int(sig_cfg.get("max_green", 60))
        self.sig_yellow = int(sig_cfg.get("yellow_time", 3))
        self.sig_all_red = int(sig_cfg.get("all_red_time", 2))
        self.sig_max_red_wait = int(sig_cfg.get("max_red_wait", 120))
        self.sig_fail_safe_green = int(sig_cfg.get("fail_safe_fixed_green", 20))

        self._model_lock = threading.Lock()
        self._registry_lock = threading.RLock()

        if detector is not None:
            self.detector = detector
        else:
            logger.info("Initializing shared YOLOv8 detection model...")
            self.detector = VehicleDetector(
                model_name=self.cfg['detection']['model_name'],
                conf_thresh=self.cfg['detection']['confidence_threshold'],
                iou_thresh=self.cfg['detection']['iou_threshold'],
                target_classes=self.cfg['detection']['target_classes']
            )

        self.emergency_detector = EmergencyVehicleDetector(confidence_threshold=0.70)
        self.model_capabilities = self.detector.get_capabilities()
        self._emergency_alert_cooldown: Dict[str, float] = {}

        # Dynamic stream state dictionaries keyed by stream_id
        self.streams: Dict[str, Dict[str, Any]] = {}
        self.workers: Dict[str, MobileStreamWorker] = {}
        self.trackers: Dict[str, VehicleTracker] = {}
        self.counters: Dict[str, VehicleCounter] = {}
        self.speed_estimators: Dict[str, SpeedEstimator] = {}
        self.analyzers: Dict[str, TrafficAnalyzer] = {}
        self.accident_detectors: Dict[str, AccidentDetector] = {}
        self.animal_detectors: Dict[str, AnimalHazardDetector] = {}
        self.pedestrian_detectors: Dict[str, PedestrianSafetyDetector] = {}
        self.violation_detectors: Dict[str, TrafficViolationDetector] = {}

        self.stream_metrics: Dict[str, Dict[str, Any]] = {}
        self._annotated_jpegs: Dict[str, bytes] = {}
        self._last_processed_seq: Dict[str, int] = {}
        self._frame_counters: Dict[str, int] = {}
        self._effective_skip: Dict[str, int] = {}
        self._proc_fps_ema: Dict[str, float] = {}
        self._prev_bboxes: Dict[str, Dict[int, List[float]]] = {}
        self._recent_events: Dict[str, List[Dict[str, Any]]] = {}
        self._crossing_history: Dict[str, deque] = {}
        self._last_line_total: Dict[str, int] = {}
        self._stream_start_ts: Dict[str, float] = {}
        self._processing_errors: Dict[str, List[Dict[str, Any]]] = {}

        # Per-junction controllers + legacy single controller alias
        self.junction_controllers: Dict[str, AdaptiveSignalController] = {}
        self.junction_phases_cfg: Dict[str, Optional[List[List[str]]]] = {}

        # Legacy 4-way setup if stream_sources was passed directly
        self.directions = ["NORTH", "SOUTH", "EAST", "WEST"]
        self.approach_telemetry: Dict[str, Dict[str, Any]] = {}
        self._legacy_mode = bool(stream_sources)

        if self._legacy_mode:
            self.controller = AdaptiveSignalController(
                min_green=15,
                max_green=75,
                yellow_time=4,
                all_red_time=2,
                target_cycle=120
            )
            self.junction_controllers[self.junction_id] = self.controller
            for d in self.directions:
                url = stream_sources.get(d, "data/videos/traffic_road_01.mp4")
                if not os.path.isabs(url) and not url.startswith(("rtsp://", "http://", "https://", "rtmp://")):
                    url = os.path.join(os.path.dirname(base_dir), url)
                self.add_stream({
                    "streamId": d,
                    "name": f"{d} Approach",
                    "url": url,
                    "protocol": "file" if os.path.exists(url) else "rtsp",
                    "roadName": f"Road {d}",
                    "junctionId": self.junction_id,
                    "approach": d,
                    "laneCount": 2,
                }, auto_start=False)
                self.approach_telemetry[d] = self._default_metrics(d, d, f"Road {d}", self.junction_id)
        else:
            self.controller = AdaptiveSignalController(
                min_green=self.sig_min_green,
                max_green=self.sig_max_green,
                yellow_time=self.sig_yellow,
                all_red_time=self.sig_all_red,
                max_red_wait=self.sig_max_red_wait,
                fail_safe_fixed_green=self.sig_fail_safe_green,
                approaches=[],
                group_opposing=True
            )
            # Auto-register any cameras defined via CAMERA_* environment variables
            for env_cam in load_env_camera_configs():
                try:
                    self.add_stream(env_cam, auto_start=env_cam.get("autoStart", False))
                    logger.info(f"Registered camera {env_cam['streamId']} from environment config.")
                except Exception as env_err:
                    logger.warning(f"Failed to register env camera {env_cam.get('streamId')}: {env_err}")

        self.running = False
        self.processing_thread: Optional[threading.Thread] = None
        self.last_sync_time = 0.0

    def _default_metrics(self, stream_id: str, approach: str, road_name: str, junction_id: Optional[str]) -> Dict[str, Any]:
        return {
            "streamId": stream_id,
            "approach": approach,
            "roadName": road_name,
            "junctionId": junction_id or "",
            "activeVehicles": 0,
            "queueCount": 0,
            "lineCrossedTotal": 0,
            "intervalCount": 0,
            "vehiclesPerMinute": 0.0,
            "averageSpeedKmh": None if self.require_calibration_for_speed else 0.0,
            "speedStatus": "UNAVAILABLE_UNCALIBRATED" if self.require_calibration_for_speed else "CALIBRATED",
            "speedEstimated": False,
            "flowRateVph": 0.0,
            "densityLevel": "LOW",
            "congestionLevel": "LOW",
            "hasEmergencyVehicle": False,
            "emergencyType": "NONE",
            "emergencyDetectionSupported": self.model_capabilities.get("emergencyClassesSupported", False),
            "accidentDetected": False,
            "animalHazardDetected": False,
            "pedestrianCrosswalkOccupied": False,
            "experimentalSignalLightColor": "UNKNOWN",
            "detections": [],
            "violations": [],
            "classCounts": {"cars": 0, "motorcycles": 0, "buses": 0, "trucks": 0},
            "streamStatus": "STOPPED",
            "processingFps": 0.0,
            "effectiveSkip": self.base_process_every_n,
            "updatedAt": time.time()
        }

    def _init_stream_pipeline(self, stream_cfg: Dict[str, Any]):
        sid = stream_cfg["streamId"]
        w, h = 1280, 720

        # Counting line
        cl = stream_cfg.get("countingLine") or self.cfg['counting_line']['line_normalized']
        start_pt = cl.get("start", [0.10, 0.60])
        end_pt = cl.get("end", [0.90, 0.60])
        line_start = (int(start_pt[0] * w), int(start_pt[1] * h))
        line_end = (int(end_pt[0] * w), int(end_pt[1] * h))

        # Speed calibration: never invent speed if stream is uncalibrated
        calib = stream_cfg.get("calibration") or {}
        if calib.get("points") and len(calib["points"]) == 2 and calib.get("isCalibrated", False):
            calib_pts = [(int(p[0] * w), int(p[1] * h)) for p in calib["points"]]
            ref_dist = float(calib.get("distanceMeters") or 20.0)
            is_calib = True
        else:
            calib_pts = [(int(p[0] * w), int(p[1] * h)) for p in self.cfg['speed']['calibration_points_normalized']]
            ref_dist = float(self.cfg['speed']['reference_distance_meters'])
            is_calib = False if self.require_calibration_for_speed else bool(self.cfg['speed'].get('is_calibrated', False))

        # Disable synthetic MOG2 motion-blob fallback on real live cameras
        allow_fallback = (stream_cfg.get("protocol") == "file" or self._legacy_mode)
        self.trackers[sid] = VehicleTracker(
            model=self.detector.model,
            tracker_config=self.cfg['tracking']['tracker_type'],
            conf_thresh=self.cfg['detection']['confidence_threshold'],
            iou_thresh=self.cfg['detection']['iou_threshold'],
            target_classes=self.cfg['detection']['target_classes'],
            allow_motion_fallback=allow_fallback,
            imgsz=self.inference_size
        )
        self.counters[sid] = VehicleCounter(
            line_coords=(line_start, line_end),
            direction_a_name=self.cfg['counting_line'].get('direction_a_label', 'Inbound'),
            direction_b_name=self.cfg['counting_line'].get('direction_b_label', 'Outbound')
        )
        self.speed_estimators[sid] = SpeedEstimator(
            is_calibrated=is_calib,
            reference_distance_meters=ref_dist,
            calibration_points=calib_pts,
            fps=15.0
        )
        self.analyzers[sid] = TrafficAnalyzer(
            density_thresholds=self.cfg.get('density_thresholds'),
            congestion_thresholds=self.cfg.get('congestion_thresholds')
        )
        self.accident_detectors[sid] = AccidentDetector(buffer_seconds=5)
        self.animal_detectors[sid] = AnimalHazardDetector()
        self.pedestrian_detectors[sid] = PedestrianSafetyDetector()
        stop_line = stream_cfg.get("stopLine")
        stop_y = int(stop_line["start"][1] * h) if stop_line and stop_line.get("start") else int(0.66 * h)
        self.violation_detectors[sid] = TrafficViolationDetector(stop_line_y=stop_y)

        self._last_processed_seq[sid] = 0
        self._frame_counters[sid] = 0
        self._effective_skip[sid] = self.base_process_every_n
        self._proc_fps_ema[sid] = 0.0
        self._prev_bboxes[sid] = {}
        self._recent_events[sid] = []
        self._crossing_history[sid] = deque()
        self._last_line_total[sid] = 0
        self._stream_start_ts[sid] = time.time()
        self._processing_errors[sid] = []

    def _sync_junction_controller(self, junction_id: Optional[str]):
        if not junction_id or self._legacy_mode:
            return
        jid = junction_id.upper()
        # Gather all approaches belonging to this junction
        approaches = []
        for s in self.streams.values():
            if (s.get("junctionId") or "").upper() == jid:
                app = (s.get("approach") or s["streamId"]).upper()
                if app not in approaches:
                    approaches.append(app)

        if not approaches:
            self.junction_controllers.pop(jid, None)
            return

        custom_phases = self.junction_phases_cfg.get(jid)
        if jid not in self.junction_controllers:
            self.junction_controllers[jid] = AdaptiveSignalController(
                min_green=self.sig_min_green,
                max_green=self.sig_max_green,
                yellow_time=self.sig_yellow,
                all_red_time=self.sig_all_red,
                max_red_wait=self.sig_max_red_wait,
                fail_safe_fixed_green=self.sig_fail_safe_green,
                approaches=approaches,
                phases=custom_phases,
                group_opposing=True,
                standalone=(len(approaches) <= 1)
            )
        else:
            self.junction_controllers[jid].update_topology(
                approaches=approaches,
                phases=custom_phases,
                group_opposing=True,
                standalone=(len(approaches) <= 1)
            )

    def add_stream(self, stream_data: Dict[str, Any], auto_start: bool = False) -> Dict[str, Any]:
        with self._registry_lock:
            sid = str(stream_data.get("streamId") or stream_data.get("cameraId") or f"STR_{len(self.streams)+1}")
            url = str(stream_data.get("url") or stream_data.get("streamUrl") or "")
            if not url:
                raise ValueError("Stream url is required")

            if len(self.streams) >= self.max_streams and sid not in self.streams:
                logger.warning(
                    f"Stream count ({len(self.streams)+1}) exceeds configured max_streams ({self.max_streams}); "
                    f"CPU inference latency may degrade."
                )

            # Stop existing worker if re-registering
            if sid in self.workers:
                self.workers[sid].stop()

            approach = str(stream_data.get("approach") or sid).upper()
            junction_id = stream_data.get("junctionId")
            junction_id = junction_id.upper() if junction_id else None
            road_name = str(stream_data.get("roadName") or stream_data.get("name") or sid)

            cfg_entry = {
                "streamId": sid,
                "name": str(stream_data.get("name") or road_name),
                "url": url,
                "maskedUrl": _mask_url(url),
                "protocol": str(stream_data.get("protocol") or "mjpeg"),
                "roadName": road_name,
                "roadId": str(stream_data.get("roadId") or sid),
                "junctionId": junction_id,
                "approach": approach,
                "laneCount": int(stream_data.get("laneCount") or 2),
                "countingLine": stream_data.get("countingLine"),
                "stopLine": stream_data.get("stopLine"),
                "roi": stream_data.get("roi"),
                "calibration": stream_data.get("calibration"),
                "signalLightRoi": stream_data.get("signalLightRoi"),
                "username": stream_data.get("username"),
                "password": stream_data.get("password"),
            }
            self.streams[sid] = cfg_entry
            self._init_stream_pipeline(cfg_entry)
            self.stream_metrics[sid] = self._default_metrics(sid, approach, road_name, junction_id)

            worker = MobileStreamWorker(
                stream_url=url,
                camera_id=sid,
                reconnect_interval_sec=1.0,
                max_backoff_sec=30.0,
                stalled_threshold_sec=self.stalled_threshold_sec,
                offline_threshold_sec=self.offline_threshold_sec,
                username=cfg_entry["username"],
                password=cfg_entry["password"],
                loop_local_file=True
            )
            self.workers[sid] = worker
            self._sync_junction_controller(junction_id)

            if auto_start:
                self.start_stream(sid)

            return self._public_stream_view(sid)

    def remove_stream(self, stream_id: str) -> bool:
        with self._registry_lock:
            if stream_id not in self.streams:
                return False
            worker = self.workers.pop(stream_id, None)
            if worker:
                worker.stop()
            jid = self.streams[stream_id].get("junctionId")
            self.streams.pop(stream_id, None)
            self.trackers.pop(stream_id, None)
            self.counters.pop(stream_id, None)
            self.speed_estimators.pop(stream_id, None)
            self.analyzers.pop(stream_id, None)
            self.accident_detectors.pop(stream_id, None)
            self.animal_detectors.pop(stream_id, None)
            self.pedestrian_detectors.pop(stream_id, None)
            self.violation_detectors.pop(stream_id, None)
            self.stream_metrics.pop(stream_id, None)
            self._annotated_jpegs.pop(stream_id, None)
            self._crossing_history.pop(stream_id, None)
            self._last_line_total.pop(stream_id, None)
            self._stream_start_ts.pop(stream_id, None)
            self._processing_errors.pop(stream_id, None)
            self._sync_junction_controller(jid)
            return True

    def start_stream(self, stream_id: str) -> Dict[str, Any]:
        with self._registry_lock:
            if stream_id not in self.streams:
                raise KeyError(f"Stream {stream_id} not found")
            worker = self.workers.get(stream_id)
            if worker is None or not worker.is_alive():
                cfg_entry = self.streams[stream_id]
                worker = MobileStreamWorker(
                    stream_url=cfg_entry["url"],
                    camera_id=stream_id,
                    reconnect_interval_sec=1.0,
                    max_backoff_sec=30.0,
                    stalled_threshold_sec=self.stalled_threshold_sec,
                    offline_threshold_sec=self.offline_threshold_sec,
                    username=cfg_entry.get("username"),
                    password=cfg_entry.get("password"),
                    loop_local_file=True
                )
                self.workers[stream_id] = worker
                worker.start()

            if not self.running:
                self.start_loop()

            return self.get_stream_status(stream_id)

    def stop_stream(self, stream_id: str) -> Dict[str, Any]:
        with self._registry_lock:
            if stream_id not in self.streams:
                raise KeyError(f"Stream {stream_id} not found")
            worker = self.workers.get(stream_id)
            if worker:
                worker.stop()
            if stream_id in self.stream_metrics:
                self.stream_metrics[stream_id]["streamStatus"] = "STOPPED"
            return self.get_stream_status(stream_id)

    def start_loop(self):
        if self.running and self.processing_thread and self.processing_thread.is_alive():
            return
        self.running = True
        self.processing_thread = threading.Thread(target=self._processing_loop, daemon=True)
        self.processing_thread.start()

    def start(self):
        """Starts all registered stream workers and the processing loop."""
        self.running = True
        with self._registry_lock:
            for sid, worker in self.workers.items():
                if not worker.is_alive():
                    worker.start()
        self.start_loop()
        logger.info(f"MultiStreamManager started with {len(self.workers)} stream(s)")

    def _public_stream_view(self, stream_id: str) -> Dict[str, Any]:
        cfg = self.streams[stream_id]
        worker_status = self.workers[stream_id].get_status() if stream_id in self.workers else {}
        metrics = self.stream_metrics.get(stream_id, {})
        # Never return password or raw authenticated URL
        return {
            "streamId": cfg["streamId"],
            "name": cfg["name"],
            "url": cfg["maskedUrl"],
            "protocol": cfg["protocol"],
            "roadName": cfg["roadName"],
            "roadId": cfg["roadId"],
            "junctionId": cfg["junctionId"],
            "approach": cfg["approach"],
            "laneCount": cfg["laneCount"],
            "countingLine": cfg.get("countingLine"),
            "stopLine": cfg.get("stopLine"),
            "roi": cfg.get("roi"),
            "calibration": cfg.get("calibration"),
            "signalLightRoi": cfg.get("signalLightRoi"),
            "health": worker_status,
            "metrics": metrics,
        }

    def list_streams(self) -> List[Dict[str, Any]]:
        with self._registry_lock:
            return [self._public_stream_view(sid) for sid in self.streams]

    def get_stream_status(self, stream_id: str) -> Dict[str, Any]:
        with self._registry_lock:
            if stream_id not in self.streams:
                raise KeyError(f"Stream {stream_id} not found")
            return self._public_stream_view(stream_id)

    def get_snapshot_jpeg(self, stream_id: str) -> Optional[bytes]:
        with self._registry_lock:
            if stream_id not in self.streams:
                return None
            cfg = self.streams[stream_id]
            worker = self.workers.get(stream_id)

        if worker:
            frame = worker.get_latest_frame(copy=True)
            if frame is not None:
                ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if ok:
                    return buf.tobytes()

        res = grab_snapshot_jpeg(
            cfg["url"],
            timeout_seconds=4.0,
            username=cfg.get("username"),
            password=cfg.get("password")
        )
        return res["jpeg_bytes"] if res["success"] else None

    def get_annotated_jpeg(self, stream_id: str) -> Optional[bytes]:
        return self._annotated_jpegs.get(stream_id)

    def _process_single_stream_frame(self, sid: str, frame: np.ndarray, frame_seq: int):
        if frame is None or frame.size == 0 or len(frame.shape) < 2 or frame.shape[0] < 16 or frame.shape[1] < 16:
            return
        cfg = self.streams[sid]
        h, w = frame.shape[:2]
        self._frame_counters[sid] = self._frame_counters.get(sid, 0) + 1
        f_idx = self._frame_counters[sid]

        skip = self._effective_skip.get(sid, self.base_process_every_n)
        do_infer = (f_idx % skip == 0 or f_idx == 1)

        # ROI polygon in frame pixels
        roi_norm = cfg.get("roi") or self.cfg['roi']['polygon_normalized']
        roi_poly = np.array([[int(p[0] * w), int(p[1] * h)] for p in roi_norm], dtype=np.int32)

        cl = cfg.get("countingLine") or self.cfg['counting_line']['line_normalized']
        l_start = (int(cl['start'][0] * w), int(cl['start'][1] * h))
        l_end = (int(cl['end'][0] * w), int(cl['end'][1] * h))

        # Keep counter line synced to actual frame dimensions (must be np.ndarray for vector subtraction)
        self.counters[sid].line_start = np.array(l_start, dtype=np.float32)
        self.counters[sid].line_end = np.array(l_end, dtype=np.float32)

        if do_infer:
            infer_start = time.time()
            with self._model_lock:
                tracks = self.trackers[sid].track_frame(frame)
            infer_dt = max(0.001, time.time() - infer_start)
            inst_proc_fps = 1.0 / infer_dt
            prev_ema = self._proc_fps_ema.get(sid, 0.0)
            ema = inst_proc_fps if prev_ema == 0 else (0.75 * prev_ema + 0.25 * inst_proc_fps)
            self._proc_fps_ema[sid] = round(ema, 2)

            # Adaptive degrade when machine cannot keep up
            if self.adaptive_degrade and ema < self.target_fps_per_stream:
                if skip < self.max_adaptive_skip:
                    self._effective_skip[sid] = skip + 1
                    logger.warning(
                        f"[{sid}] Processing FPS ({ema:.1f}) below target ({self.target_fps_per_stream}). "
                        f"Adaptive degrade: skip -> {self._effective_skip[sid]}"
                    )
            elif self.adaptive_degrade and ema > (self.target_fps_per_stream * 1.6) and skip > self.base_process_every_n:
                self._effective_skip[sid] = skip - 1

            # Speed & Counting
            tracks = self.counters[sid].process_tracked_objects(tracks)

            active_in_roi = 0
            queue_count = 0
            speeds = []
            class_breakdown = {"cars": 0, "motorcycles": 0, "buses": 0, "trucks": 0}
            has_emergency = False
            emergency_type = "NONE"
            new_violations = []

            for trk in tracks:
                cx, cy = trk['centroid']
                in_roi = cv2.pointPolygonTest(roi_poly, (float(cx), float(cy)), False) >= 0
                if in_roi:
                    active_in_roi += 1

                cls_name = trk.get('class_name', '').lower()
                if 'car' in cls_name:
                    class_breakdown['cars'] += 1
                elif 'motorcycle' in cls_name or 'bike' in cls_name:
                    class_breakdown['motorcycles'] += 1
                elif 'bus' in cls_name:
                    class_breakdown['buses'] += 1
                elif 'truck' in cls_name:
                    class_breakdown['trucks'] += 1

                spd_info = self.speed_estimators[sid].estimate_speed(
                    track_id=trk['track_id'],
                    current_frame_idx=f_idx,
                    current_centroid=trk['centroid']
                )
                spd = spd_info.get('speed_kmh', 0.0)
                trk['speed_kmh'] = spd
                trk['is_stationary'] = spd_info.get('is_stationary', False)
                if spd > 0:
                    speeds.append(spd)

                if in_roi and (spd_info.get('is_stationary', False) or spd < 5.0):
                    queue_count += 1

            # Connected detectors (each switchable in config)
            approach = cfg["approach"]
            jid = cfg.get("junctionId")

            # Emergency detection: only report detections from a genuinely trained model (or explicit test simulator)
            if self._legacy_mode:
                sim_type = self.emergency_detector.is_simulated_active(approach)
                if sim_type:
                    has_emergency = True
                    emergency_type = sim_type
            elif self.enabled_detectors["emergency"] and self.model_capabilities.get("emergencyClassesSupported"):
                with self._model_lock:
                    em_preds = self.detector.detect_emergency_vehicles(frame)
                if em_preds:
                    best_em = max(em_preds, key=lambda x: x["confidence"])
                    has_emergency = True
                    emergency_type = best_em["vehicle_type"]
                    now_ts = time.time()
                    if now_ts - self._emergency_alert_cooldown.get(sid, 0.0) >= 15.0:
                        self._emergency_alert_cooldown[sid] = now_ts
                        self._recent_events[sid].append({
                            "type": "EMERGENCY",
                            "vehicleType": emergency_type,
                            "confidence": best_em["confidence"],
                            "approach": approach,
                            "timestamp": now_ts
                        })

            accident_detected = False
            if self.enabled_detectors["accident"]:
                incidents = self.accident_detectors[sid].process_tracks(tracks, frame=frame)
                if incidents:
                    accident_detected = True
                    for inc in incidents:
                        self._recent_events[sid].append({"type": "ACCIDENT", **inc})

            ped_occupied = False
            if self.enabled_detectors["pedestrian"]:
                ped_res = self.pedestrian_detectors[sid].analyze_pedestrians(tracks)
                ped_occupied = bool(ped_res.get("crosswalk_occupied", False))

            animal_detected = False
            if self.enabled_detectors["animal"]:
                _, animals = self.animal_detectors[sid].filter_raw_detections(tracks)
                if animals:
                    hazards = self.animal_detectors[sid].update(animals)
                    animal_detected = len(hazards) > 0

            # Experimental signal light HSV reader
            exp_light = "UNKNOWN"
            if self.enabled_detectors["signal_light_hsv"] and cfg.get("signalLightRoi"):
                exp_light = classify_signal_light_hsv(frame, cfg["signalLightRoi"])

            if self.enabled_detectors["violation"]:
                # Use real experimental light if calibrated, else controller decision state
                ctrl_state = "UNKNOWN"
                if jid and jid in self.junction_controllers:
                    ctrl_state = self.junction_controllers[jid].get_current_signal_states().get("signalStates", {}).get(approach, "UNKNOWN")
                effective_red = (exp_light == "RED") or (exp_light == "UNKNOWN" and ctrl_state == "RED")
                prev_map = self._prev_bboxes[sid]
                for trk in tracks:
                    tid = trk["track_id"]
                    if effective_red:
                        v = self.violation_detectors[sid].check_red_light_jump(
                            tid, trk["bbox"], prev_map.get(tid), "RED"
                        )
                        if v:
                            v["experimentalSignalSource"] = "HSV_ROI" if exp_light == "RED" else "VIRTUAL_SIGNAL"
                            new_violations.append(v)
                    if trk.get("speed_kmh", 0.0) > 0:
                        ov = self.violation_detectors[sid].check_overspeeding(tid, trk["speed_kmh"])
                        if ov:
                            new_violations.append(ov)
                    prev_map[tid] = trk["bbox"]
                if len(prev_map) > 300:
                    active_ids = {trk["track_id"] for trk in tracks}
                    self._prev_bboxes[sid] = {k: v for k, v in prev_map.items() if k in active_ids}
            if len(self._recent_events.get(sid, [])) > 50:
                del self._recent_events[sid][:-50]

            density = self.analyzers[sid].determine_density_level(active_in_roi)
            is_speed_calib = self.speed_estimators[sid].is_calibrated
            if is_speed_calib:
                avg_speed_out = round(float(np.mean(speeds)), 1) if speeds else 0.0
                speed_status = "CALIBRATED"
                congestion = self.analyzers[sid].determine_congestion_level(avg_speed_out, density) if active_in_roi > 0 else "LOW"
            else:
                avg_speed_out = None
                speed_status = "UNAVAILABLE_UNCALIBRATED"
                # Without calibrated speed, classify congestion directly from ROI density
                congestion = "SEVERE" if density == "VERY_HIGH" else ("HIGH" if density == "HIGH" else ("MODERATE" if density == "MODERATE" else "LOW"))

            counts = self.counters[sid].get_counts(tracker=self.trackers[sid])
            now_ts = time.time()
            new_crossings = max(0, counts["total"] - self._last_line_total.get(sid, 0))
            self._last_line_total[sid] = counts["total"]
            hist = self._crossing_history.setdefault(sid, deque())
            if new_crossings > 0:
                hist.append((now_ts, new_crossings))
            cutoff_60s = now_ts - 60.0
            while hist and hist[0][0] < cutoff_60s:
                hist.popleft()
            interval_count = int(sum(c for _, c in hist))
            vehicles_per_min = float(interval_count)
            flow_vph = self.analyzers[sid].calculate_flow_rate(counts["total"], max(1.0, f_idx / 10.0))

            w_status = self.workers[sid].compute_health_status() if sid in self.workers else "OFFLINE"

            live_detections = [
                {
                    "trackId": trk["track_id"],
                    "className": trk.get("class_name", "vehicle"),
                    "confidence": round(float(trk.get("confidence", 0.0)), 3),
                    "bbox": trk["bbox"]
                }
                for trk in tracks[:30]
            ]

            metrics = {
                "streamId": sid,
                "approach": approach,
                "roadName": cfg["roadName"],
                "junctionId": jid or "",
                "activeVehicles": active_in_roi,
                "queueCount": queue_count,
                "lineCrossedTotal": counts["total"],
                "intervalCount": interval_count,
                "vehiclesPerMinute": vehicles_per_min,
                "averageSpeedKmh": avg_speed_out,
                "speedStatus": speed_status,
                "speedEstimated": False,
                "flowRateVph": flow_vph,
                "densityLevel": density,
                "congestionLevel": congestion,
                "hasEmergencyVehicle": has_emergency,
                "emergencyType": emergency_type,
                "emergencyDetectionSupported": self.model_capabilities.get("emergencyClassesSupported", False),
                "accidentDetected": accident_detected,
                "animalHazardDetected": animal_detected,
                "pedestrianCrosswalkOccupied": ped_occupied,
                "experimentalSignalLightColor": exp_light,
                "detections": live_detections,
                "violations": new_violations,
                "classCounts": class_breakdown,
                "streamStatus": w_status,
                "processingFps": self._proc_fps_ema.get(sid, 0.0),
                "effectiveSkip": self._effective_skip.get(sid, self.base_process_every_n),
                "updatedAt": time.time()
            }
            self.stream_metrics[sid] = metrics
            if self._legacy_mode and approach in self.approach_telemetry:
                self.approach_telemetry[approach] = metrics

            if has_emergency and jid and jid in self.junction_controllers:
                ctrl = self.junction_controllers[jid]
                if not ctrl.emergency_active:
                    ctrl.trigger_emergency_preemption(approach=approach, vehicle_type=emergency_type)
                    if self.sync_with_backend:
                        self._sync_emergency_with_backend(approach, emergency_type)

            # Render annotated preview frame
            annotated = frame.copy()
            cv2.polylines(annotated, [roi_poly], isClosed=True, color=(255, 230, 0), thickness=2)
            cv2.line(annotated, l_start, l_end, (0, 215, 255), 2)

            if cfg.get("stopLine") and cfg["stopLine"].get("start") and cfg["stopLine"].get("end"):
                sl_s = (int(cfg["stopLine"]["start"][0] * w), int(cfg["stopLine"]["start"][1] * h))
                sl_e = (int(cfg["stopLine"]["end"][0] * w), int(cfg["stopLine"]["end"][1] * h))
                cv2.line(annotated, sl_s, sl_e, (60, 60, 255), 2)

            if cfg.get("signalLightRoi"):
                slr = cfg["signalLightRoi"]
                cv2.rectangle(
                    annotated,
                    (int(slr["x1"] * w), int(slr["y1"] * h)),
                    (int(slr["x2"] * w), int(slr["y2"] * h)),
                    (255, 0, 255),
                    2
                )

            for trk in tracks:
                x1, y1, x2, y2 = [int(v) for v in trk["bbox"]]
                color = (40, 50, 240) if trk.get("is_stationary") else (60, 220, 50)
                cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
                conf_pct = int(round(float(trk.get("confidence", 0.0)) * 100))
                spd_txt = f" {trk.get('speed_kmh', 0):.0f}km/h" if is_speed_calib else ""
                lbl = f"#{trk['track_id']} {trk.get('class_name', 'veh')} {conf_pct}%{spd_txt}"
                cv2.putText(annotated, lbl, (x1, max(18, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

            # Advisory Signal Banner on video
            sig_txt = "ADVISORY"
            sig_col = (200, 200, 200)
            if jid and jid in self.junction_controllers:
                dec = self.junction_controllers[jid].get_current_signal_states().get("approachesDecision", {}).get(approach)
                if dec:
                    sig_txt = f"{dec['state']} ({dec['secondsRemaining']}s)"
                    sig_col = (50, 220, 80) if dec["state"] == "GREEN" else ((0, 215, 255) if dec["state"] == "YELLOW" else (60, 60, 245))

            cv2.rectangle(annotated, (0, 0), (w, 44), (14, 17, 23), -1)
            hud = f"{cfg['roadName']} [{approach}] | ROI:{active_in_roi} Q:{queue_count} | {congestion} | SIGNAL:{sig_txt} (VIRTUAL)"
            cv2.putText(annotated, hud, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.52, sig_col, 2, cv2.LINE_AA)

            preview = annotated
            if w > 960:
                scale = 960.0 / float(w)
                preview = cv2.resize(annotated, (960, max(180, int(h * scale))), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
            if ok:
                self._annotated_jpegs[sid] = buf.tobytes()

    def _processing_loop(self):
        while self.running:
            loop_start = time.time()
            with self._registry_lock:
                stream_ids = list(self.streams.keys())

            for sid in stream_ids:
                worker = self.workers.get(sid)
                if not worker:
                    continue
                health = worker.compute_health_status()
                if sid in self.stream_metrics:
                    self.stream_metrics[sid]["streamStatus"] = health
                frame, seq = worker.get_latest_frame_with_seq()
                if frame is None or seq == self._last_processed_seq.get(sid, 0):
                    continue
                self._last_processed_seq[sid] = seq
                try:
                    self._process_single_stream_frame(sid, frame, seq)
                except Exception as exc:
                    logger.error(f"[{sid}] Frame processing error (isolated): {exc}")
                    errs = self._processing_errors.setdefault(sid, [])
                    errs.append({"streamId": sid, "error": str(exc), "timestamp": time.time()})
                    if len(errs) > 10:
                        del errs[:-10]

            # Tick every junction controller
            with self._registry_lock:
                jids = list(self.junction_controllers.keys())

            for jid in jids:
                ctrl = self.junction_controllers[jid]
                j_tele: Dict[str, Dict[str, Any]] = {}
                with self._registry_lock:
                    for sid, cfg in self.streams.items():
                        if (cfg.get("junctionId") or "").upper() == jid:
                            app = cfg["approach"]
                            m = dict(self.stream_metrics.get(sid, {}))
                            if sid in self.workers:
                                m["streamStatus"] = self.workers[sid].compute_health_status()
                            j_tele[app] = m
                signal_state = ctrl.tick(j_tele)
                if self._legacy_mode and jid == self.junction_id and self.sync_with_backend and (time.time() - self.last_sync_time >= 1.5):
                    self._sync_phase_with_backend(signal_state)
                    self.last_sync_time = time.time()

            elapsed = time.time() - loop_start
            time.sleep(max(0.01, 0.1 - elapsed))

    def get_junction_decision(self, junction_id: str) -> Optional[Dict[str, Any]]:
        jid = junction_id.upper()
        ctrl = self.junction_controllers.get(jid)
        if not ctrl:
            return None
        j_tele: Dict[str, Dict[str, Any]] = {}
        with self._registry_lock:
            for sid, cfg in self.streams.items():
                if (cfg.get("junctionId") or "").upper() == jid:
                    app = cfg["approach"]
                    m = dict(self.stream_metrics.get(sid, {}))
                    if sid in self.workers:
                        m["streamStatus"] = self.workers[sid].compute_health_status()
                    j_tele[app] = m
        decision = ctrl.get_current_signal_states(telemetry=j_tele)
        webster = ctrl.calculate_webster_allocations(j_tele)
        decision["junctionId"] = jid
        decision["websterCalculations"] = webster
        decision["timestamp"] = time.time()
        return decision

    def get_live_overview(self) -> Dict[str, Any]:
        streams = self.list_streams()
        decisions = {}
        for jid in list(self.junction_controllers.keys()):
            dec = self.get_junction_decision(jid)
            if dec:
                decisions[jid] = dec
        recent_errors = []
        for sid, err_list in self._processing_errors.items():
            recent_errors.extend(err_list[-5:])
        for s in streams:
            if s.get("lastError"):
                recent_errors.append({
                    "streamId": s["streamId"],
                    "error": s["lastError"],
                    "timestamp": s.get("lastFrameAt") or time.time()
                })
        recent_errors.sort(key=lambda x: x.get("timestamp", 0), reverse=True)
        return {
            "advisoryNotice": ADVISORY_WARNING,
            "modelCapabilities": self.model_capabilities,
            "streamsCount": len(streams),
            "streams": streams,
            "junctions": decisions,
            "recentErrors": recent_errors[:20],
            "timestamp": time.time()
        }

    def _sync_phase_with_backend(self, signal_state: Dict[str, Any]):
        try:
            url = f"{self.backend_api_url}/api/junctions/{self.junction_id}/phase"
            payload = {
                "activeDirection": signal_state["activeDirection"],
                "phaseState": signal_state["phaseState"],
                "allocatedGreenSeconds": signal_state["allocatedGreenSeconds"],
                "remainingSeconds": signal_state["remainingSeconds"],
                "signalStates": signal_state["signalStates"]
            }
            requests.put(url, json=payload, timeout=0.8)
        except Exception:
            pass

    def _sync_emergency_with_backend(self, approach: str, vehicle_type: str):
        try:
            url = f"{self.backend_api_url}/api/junctions/{self.junction_id}/emergency"
            payload = {
                "approach": approach,
                "vehicleType": vehicle_type,
                "triggeredBy": "AI_DETECTION"
            }
            requests.post(url, json=payload, timeout=1.0)
        except Exception:
            pass

    def set_simulated_emergency(self, approach: str, vehicle_type: str = "AMBULANCE", duration_seconds: float = 30.0):
        self.emergency_detector.set_simulated_emergency(approach, vehicle_type, duration_seconds)
        self.trigger_emergency(approach, vehicle_type)

    def clear_simulated_emergency(self, approach: Optional[str] = None):
        self.emergency_detector.clear_simulated_emergency(approach)
        self.clear_emergency()

    def get_telemetry_snapshot(self) -> Dict[str, Any]:
        signals = self.controller.get_current_signal_states()
        webster_data = self.controller.calculate_webster_allocations(self.approach_telemetry)
        return {
            "junctionId": self.junction_id,
            "timestamp": time.time(),
            "signalControl": signals,
            "websterCalculations": webster_data,
            "approaches": self.approach_telemetry,
            "emergencyStatus": {
                "isActive": self.controller.emergency_active,
                "approach": self.controller.emergency_approach,
                "vehicleType": self.controller.emergency_vehicle_type,
                "startedAt": self.controller.emergency_started_at
            }
        }

    def trigger_emergency(self, approach: str, vehicle_type: str = "AMBULANCE") -> Dict[str, Any]:
        res = self.controller.trigger_emergency_preemption(approach, vehicle_type)
        if self.sync_with_backend:
            self._sync_emergency_with_backend(approach, vehicle_type)
        return res

    def clear_emergency(self) -> Dict[str, Any]:
        res = self.controller.clear_emergency_preemption()
        if self.sync_with_backend:
            try:
                requests.post(f"{self.backend_api_url}/api/junctions/{self.junction_id}/emergency/clear", timeout=1.0)
            except Exception:
                pass
        return res

    def stop(self):
        self.running = False
        if self.processing_thread and self.processing_thread.is_alive():
            self.processing_thread.join(timeout=2.0)
        with self._registry_lock:
            workers = list(self.workers.values())
        for worker in workers:
            worker.stop()
        for worker in workers:
            if worker.is_alive() and threading.current_thread() is not worker:
                worker.join(timeout=3.0)
        logger.info("MultiStreamManager stopped")
