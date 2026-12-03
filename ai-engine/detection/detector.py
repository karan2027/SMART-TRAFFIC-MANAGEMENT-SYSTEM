import os
import cv2
import numpy as np
import logging
from ultralytics import YOLO

logger = logging.getLogger(__name__)

EMERGENCY_CLASS_KEYWORDS = ("ambulance", "fire_truck", "fire_engine", "fire truck", "police", "emergency")


class VehicleDetector:
    """
    YOLO-based Vehicle Detector module.
    Detects target vehicle classes: Car (2), Motorcycle (3), Bus (5), Truck (7) on standard COCO weights,
    or custom classes when a fine-tuned model is loaded.
    """
    COCO_CLASS_NAMES = {
        2: "car",
        3: "motorcycle",
        5: "bus",
        7: "truck"
    }

    def __init__(self, model_name="yolov8n.pt", conf_thresh=0.35, iou_thresh=0.45, target_classes=None):
        self.model_name = model_name
        self.conf_thresh = conf_thresh
        self.iou_thresh = iou_thresh
        self.target_classes = target_classes or list(self.COCO_CLASS_NAMES.keys())

        logger.info(f"Loading YOLO model: {model_name}...")
        self.model = YOLO(model_name)
        logger.info("YOLO model loaded successfully.")

        # Optional dedicated emergency-vehicle YOLO weights (only active if user supplies trained model)
        self.emergency_model = None
        self.emergency_model_path = os.getenv("EMERGENCY_MODEL_PATH", "").strip()
        if self.emergency_model_path and os.path.exists(self.emergency_model_path):
            logger.info(f"Loading custom emergency vehicle YOLO model: {self.emergency_model_path}...")
            self.emergency_model = YOLO(self.emergency_model_path)

    def get_capabilities(self):
        """
        Inspects actual loaded YOLO weights and reports genuinely supported classes
        and whether emergency vehicle detection is trained/available.
        """
        names_dict = getattr(self.model, "names", {}) or {}
        active_classes = {
            int(cid): str(names_dict.get(cid, self.COCO_CLASS_NAMES.get(cid, "vehicle")))
            for cid in self.target_classes
        }

        all_model_labels = [str(v).lower() for v in names_dict.values()]
        main_has_emergency = any(any(k in lbl for k in EMERGENCY_CLASS_KEYWORDS) for lbl in all_model_labels)

        em_model_labels = []
        if self.emergency_model is not None:
            em_names = getattr(self.emergency_model, "names", {}) or {}
            em_model_labels = [str(v) for v in em_names.values()]

        emergency_supported = bool(main_has_emergency or (self.emergency_model is not None and len(em_model_labels) > 0))
        return {
            "modelName": self.model_name,
            "totalModelClasses": len(names_dict),
            "targetVehicleClasses": active_classes,
            "emergencyClassesSupported": emergency_supported,
            "emergencyModelLoaded": self.emergency_model is not None,
            "emergencyClasses": em_model_labels if self.emergency_model is not None else [
                str(v) for v in names_dict.values() if any(k in str(v).lower() for k in EMERGENCY_CLASS_KEYWORDS)
            ],
            "emergencyLimitation": None if emergency_supported else (
                f"Loaded model '{self.model_name}' only contains generic COCO classes "
                f"(car, motorcycle, bus, truck). It cannot reliably classify ambulance, fire engine, or police vehicles. "
                f"Fine-tune YOLOv8 on an Indian emergency vehicle dataset (1,500+ labelled images) and set EMERGENCY_MODEL_PATH."
            )
        }

    def detect(self, frame):
        """
        Run detection on a single video frame.
        Returns list of detection dicts:
        [{'bbox': [x1, y1, x2, y2], 'confidence': float, 'class_id': int, 'class_name': str}]
        """
        results = self.model.predict(
            source=frame,
            conf=self.conf_thresh,
            iou=self.iou_thresh,
            classes=self.target_classes,
            verbose=False
        )

        names_dict = getattr(self.model, "names", {}) or self.COCO_CLASS_NAMES
        detections = []
        if results and len(results) > 0 and results[0].boxes is not None:
            for box in results[0].boxes:
                x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().tolist()
                conf = float(box.conf[0].cpu().numpy())
                cls_id = int(box.cls[0].cpu().numpy())
                cls_name = str(names_dict.get(cls_id, self.COCO_CLASS_NAMES.get(cls_id, "vehicle")))

                detections.append({
                    'bbox': [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
                    'confidence': round(conf, 4),
                    'class_id': cls_id,
                    'class_name': cls_name
                })

        return detections

    def detect_emergency_vehicles(self, frame, conf_thresh=0.45):
        """
        Runs emergency vehicle inference ONLY if a genuinely trained emergency model
        (or main model with emergency classes) is loaded. Never guesses from car colors.
        """
        model_to_use = self.emergency_model
        if model_to_use is None:
            names_dict = getattr(self.model, "names", {}) or {}
            em_ids = [
                int(cid) for cid, lbl in names_dict.items()
                if any(k in str(lbl).lower() for k in EMERGENCY_CLASS_KEYWORDS)
            ]
            if not em_ids:
                return []
            results = self.model.predict(source=frame, conf=conf_thresh, classes=em_ids, verbose=False)
            names = names_dict
        else:
            results = model_to_use.predict(source=frame, conf=conf_thresh, verbose=False)
            names = getattr(model_to_use, "names", {}) or {}

        found = []
        if results and len(results) > 0 and results[0].boxes is not None:
            for box in results[0].boxes:
                x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().tolist()
                conf = float(box.conf[0].cpu().numpy())
                cls_id = int(box.cls[0].cpu().numpy())
                found.append({
                    'bbox': [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
                    'confidence': round(conf, 4),
                    'class_id': cls_id,
                    'vehicle_type': str(names.get(cls_id, "EMERGENCY")).upper()
                })
        return found
