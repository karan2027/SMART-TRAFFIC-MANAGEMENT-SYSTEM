"""
Accuracy Check Script:
1. Exports a 3x3 contact sheet of evenly spaced frames from data/videos/traffic_road_01.mp4
   into the brain scratch folder or data/outputs/contact_sheet.jpg for manual eye verification.
2. Runs VideoProcessor on data/videos/traffic_road_01.mp4 and prints the system counts.
"""

import os
import sys
import cv2
import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "ai-engine"))

from video.processor import VideoProcessor


def build_contact_sheet(video_path: str, out_image: str):
    cap = cv2.VideoCapture(video_path)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    indices = [int(i * (total - 1) / 8) for i in range(9)]
    thumbs = []
    for idx in indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            continue
        small = cv2.resize(frame, (426, 240))
        cv2.putText(small, f"Frame {idx}/{total}", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        thumbs.append(small)
    cap.release()
    while len(thumbs) < 9:
        thumbs.append(np.zeros((240, 426, 3), dtype=np.uint8))
    rows = [np.hstack(thumbs[r*3:(r+1)*3]) for r in range(3)]
    sheet = np.vstack(rows)
    os.makedirs(os.path.dirname(out_image), exist_ok=True)
    cv2.imwrite(out_image, sheet)
    print(f"Saved 3x3 contact sheet to: {out_image}")


def main():
    vid = os.path.join(REPO_ROOT, "data", "videos", "traffic_road_01.mp4")
    sheet_path = os.path.join(REPO_ROOT, "data", "outputs", "accuracy_contact_sheet.jpg")
    build_contact_sheet(vid, sheet_path)

    vp = VideoProcessor(config_path=os.path.join(REPO_ROOT, "ai-engine", "config", "config.yaml"))
    summary = vp.process(vid, camera_id="CAM_ACC", road_id="ROAD_ACC")
    print("SYSTEM SUMMARY:")
    print("  Line crossings total :", summary["vehicles"]["lineCrossings"])
    print("  Unique corridor total:", summary["vehicles"]["corridorMonitored"])
    print("  Avg speed km/h       :", summary["traffic"]["averageSpeedKmh"])
    print("  Duration (s)         :", summary["video"]["durationSeconds"])


if __name__ == "__main__":
    main()
