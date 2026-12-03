"""
Load test for MultiStreamManager across N = 1, 2, 4, 6, 8 live MJPEG streams.
Measures actual processing FPS per stream, CPU usage, and loop/decision latency on this machine.
"""

import os
import sys
import time
import psutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "ai-engine"))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "fake_phone_streams"))

from run import FakePhoneServer, discover_sample_videos
from video.multi_stream_manager import MultiStreamManager
from detection.detector import VehicleDetector


def run_trial(n_streams: int, shared_detector: VehicleDetector, videos, duration_sec: float = 8.0):
    servers = []
    for i in range(n_streams):
        srv = FakePhoneServer(index=i + 1, video_path=videos[i % len(videos)], port=8200 + i, fps=12.0)
        srv.start()
        servers.append(srv)

    mgr = MultiStreamManager(
        stream_sources=None,
        config_path="config/config.yaml",
        sync_with_backend=False,
        detector=shared_detector
    )

    proc = psutil.Process(os.getpid())
    cpu_t0 = proc.cpu_times()
    t_start = time.time()

    try:
        for i, srv in enumerate(servers):
            mgr.add_stream({
                "streamId": f"LOAD_{i+1}",
                "name": f"Road {i+1}",
                "url": srv.url,
                "protocol": "mjpeg",
                "roadName": f"Road {i+1}",
                "junctionId": "JUNC_LOAD",
                "approach": f"APP_{i+1}"
            }, auto_start=True)

        time.sleep(duration_sec)
        wall_dt = max(0.1, time.time() - t_start)
        cpu_t1 = proc.cpu_times()
        cpu_used_sec = (cpu_t1.user - cpu_t0.user) + (cpu_t1.system - cpu_t0.system)
        cpu_pct_raw = (cpu_used_sec / wall_dt) * 100.0
        cpu_pct_norm = cpu_pct_raw / max(1, os.cpu_count() or 1)
        ov = mgr.get_live_overview()
        fps_list = [s["metrics"].get("processingFps", 0.0) for s in ov["streams"]]
        lat_list = [s["health"].get("latency_ms", 0.0) for s in ov["streams"] if s["health"].get("latency_ms")]
        skips = [s["metrics"].get("effectiveSkip", 2) for s in ov["streams"]]

        avg_fps = round(sum(fps_list) / max(1, len(fps_list)), 2)
        avg_lat = round(sum(lat_list) / max(1, len(lat_list)), 1) if lat_list else 0.0
        max_skip = max(skips) if skips else 2
        return {
            "n": n_streams,
            "avg_proc_fps": avg_fps,
            "cpu_pct_norm": round(cpu_pct_norm, 1),
            "cpu_pct_raw": round(cpu_pct_raw, 1),
            "avg_grab_latency_ms": avg_lat,
            "max_adaptive_skip": max_skip,
            "elapsed": round(wall_dt, 1)
        }
    finally:
        mgr.stop()
        for srv in servers:
            srv.stop()
        time.sleep(0.5)


def main():
    videos = discover_sample_videos()
    detector = VehicleDetector(model_name="yolov8n.pt", conf_thresh=0.35, iou_thresh=0.45, target_classes=[2, 3, 5, 7])
    results = []
    print("\nRunning Multi-Stream Load Test on this machine (N = 1, 2, 4, 6, 8)...")
    print(f"CPU cores: {os.cpu_count()}")
    for n in [1, 2, 4, 6, 8]:
        res = run_trial(n, detector, videos, duration_sec=8.0)
        results.append(res)
        print(
            f"N={res['n']} | Avg Proc FPS/stream: {res['avg_proc_fps']} | "
            f"CPU (norm%): {res['cpu_pct_norm']}% (raw {res['cpu_pct_raw']}%) | "
            f"Avg Frame Grab Latency: {res['avg_grab_latency_ms']} ms | Max Skip: {res['max_adaptive_skip']}"
        )


if __name__ == "__main__":
    main()
