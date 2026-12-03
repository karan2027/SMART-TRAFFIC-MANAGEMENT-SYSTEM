"""
Continuous Stability & Memory-Safety Test (Test 8):
Runs MultiStreamManager with 2 live MJPEG camera servers streaming real video frames
continuously for ~20 seconds, tracking RSS memory, frame progression, FPS, and clean shutdown.
"""

import os
import sys
import time
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "ai-engine"))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "fake_phone_streams"))

from run import FakePhoneServer, discover_sample_videos
from video.multi_stream_manager import MultiStreamManager


def get_rss_mb() -> float:
    try:
        import psutil
        return round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    except Exception:
        out = subprocess.check_output(["tasklist", "/FI", f"PID eq {os.getpid()}", "/FO", "CSV", "/NH"], text=True)
        # Format: "python.exe","1234","Console","1","234,567 K"
        mem_col = out.strip().split(",")[-1].strip().strip('"').replace(",", "").replace(" K", "")
        return round(float(mem_col) / 1024.0, 2)


def main():
    videos = discover_sample_videos()
    servers = [
        FakePhoneServer(index=1, video_path=videos[0], port=8097, fps=10.0),
        FakePhoneServer(index=2, video_path=videos[1 % len(videos)], port=8098, fps=10.0),
    ]
    for s in servers:
        s.start()

    config_path = os.path.join(REPO_ROOT, "ai-engine", "config", "config.yaml")
    mgr = MultiStreamManager(config_path=config_path, sync_with_backend=False)
    try:
        mgr.add_stream({
            "streamId": "STAB_CAM_1",
            "name": "Stability Cam 1",
            "protocol": "mjpeg",
            "url": servers[0].url,
            "roadName": "North Arterial",
            "junctionId": "JUNC_STAB",
            "approach": "NORTH",
            "autoStart": True
        })
        mgr.add_stream({
            "streamId": "STAB_CAM_2",
            "name": "Stability Cam 2",
            "protocol": "mjpeg",
            "url": servers[1].url,
            "roadName": "East Arterial",
            "junctionId": "JUNC_STAB",
            "approach": "EAST",
            "autoStart": True
        })
        mgr.start()

        # Warmup up to 15s until both streams are LIVE and first YOLOv8 inference completes
        warm_deadline = time.time() + 15.0
        while time.time() < warm_deadline:
            ov = mgr.get_live_overview()
            live_cnt = sum(1 for st in ov["streams"] if st["health"]["status"] == "LIVE")
            inferred_cnt = sum(1 for st in ov["streams"] if st["metrics"]["processingFps"] > 0)
            if live_cnt == 2 and inferred_cnt == 2:
                break
            time.sleep(0.5)

        start_rss = get_rss_mb()
        samples = []
        last_timestamps = {}
        duration_sec = 20.0
        start_t = time.time()
        while time.time() - start_t < duration_sec:
            time.sleep(2.5)
            ov = mgr.get_live_overview()
            rss = get_rss_mb()
            live_cnt = sum(1 for st in ov["streams"] if st["health"]["status"] == "LIVE")
            fps_vals = [st["metrics"]["processingFps"] for st in ov["streams"]]
            vpm_vals = [st["metrics"]["vehiclesPerMinute"] for st in ov["streams"]]
            for st in ov["streams"]:
                last_timestamps.setdefault(st["streamId"], []).append(st["metrics"]["updatedAt"])
            samples.append((round(time.time() - start_t, 1), rss, live_cnt, fps_vals, vpm_vals))
            print(f"[STABILITY t={samples[-1][0]:>4}s] rss={rss:.1f}MB live={live_cnt}/2 procFps={fps_vals} vpm={vpm_vals}")
            assert len(ov.get("recentErrors", [])) == 0, f"Unexpected processing error: {ov.get('recentErrors')}"

        end_rss = get_rss_mb()
        rss_delta = round(end_rss - start_rss, 2)
        # Ensure frames continued updating throughout the 20s run
        for sid, ts_list in last_timestamps.items():
            assert len(set(ts_list)) >= 3, f"{sid} did not advance frame timestamps continuously: {ts_list}"
        assert all(f > 0 for f in samples[-1][3]), f"Expected non-zero processingFps, got {samples[-1][3]}"
        assert rss_delta < 200.0, f"Excessive RSS memory growth detected: +{rss_delta} MB"

        # Verify clean shutdown
        mgr.stop()
        assert mgr.running is False
        for sid, worker in mgr.workers.items():
            assert not worker.is_alive(), f"Worker {sid} did not terminate cleanly"
        if mgr.processing_thread:
            assert not mgr.processing_thread.is_alive(), "Processing thread did not terminate cleanly"

        print(f"\n[PASS] Test 8 Continuous Stability Passed: 20s run, startRss={start_rss}MB, endRss={end_rss}MB (delta={rss_delta:+.2f}MB), clean shutdown verified.")
    finally:
        mgr.stop()
        for s in servers:
            s.stop()


if __name__ == "__main__":
    main()
