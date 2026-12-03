"""
Fake Phone Stream Generator for STMS / AITMS Testing.
Serves N local video files as live HTTP MJPEG streams (just like Android IP Webcam)
on ports 8081..8080+N, or optionally pushes RTMP streams to MediaMTX using ffmpeg.

Usage:
  python tools/fake_phone_streams/run.py --count 4
  python tools/fake_phone_streams/run.py --count 8 --base-port 8081 --fps 12
"""

import os
import sys
import cv2
import time
import glob
import signal
import argparse
import threading
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import List, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_VIDEOS_DIR = os.path.join(REPO_ROOT, "data", "videos")


class VideoLoopBuffer:
    """Reads a local MP4 in a loop and maintains the latest JPEG frame."""

    def __init__(self, video_path: str, target_fps: float = 12.0):
        self.video_path = video_path
        self.target_fps = max(2.0, min(30.0, float(target_fps)))
        self._lock = threading.Lock()
        self._latest_jpeg: Optional[bytes] = None
        self._seq = 0
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        cap = cv2.VideoCapture(self.video_path)
        delay = 1.0 / self.target_fps
        while self._running:
            t0 = time.time()
            ret, frame = cap.read()
            if not ret or frame is None:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ret, frame = cap.read()
                if not ret or frame is None:
                    time.sleep(0.2)
                    continue
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok:
                with self._lock:
                    self._latest_jpeg = buf.tobytes()
                    self._seq += 1
            elapsed = time.time() - t0
            if delay > elapsed:
                time.sleep(delay - elapsed)
        cap.release()

    def get_frame(self):
        with self._lock:
            return self._latest_jpeg, self._seq

    def stop(self):
        self._running = False


def make_handler(loop_buf: VideoLoopBuffer):
    class MJPEGHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # quiet logs

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/shot.jpg"):
                jpg, _ = loop_buf.get_frame()
                if not jpg:
                    self.send_error(503, "No frame yet")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)
                return

            # Default /video or / : MJPEG stream
            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()

            last_seq = -1
            try:
                while loop_buf._running:
                    jpg, seq = loop_buf.get_frame()
                    if jpg and seq != last_seq:
                        last_seq = seq
                        header = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            b"Content-Length: " + str(len(jpg)).encode() + b"\r\n\r\n"
                        )
                        self.wfile.write(header + jpg + b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.03)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    return MJPEGHandler


class FakePhoneServer:
    """Manages one simulated phone HTTP MJPEG stream server."""

    def __init__(self, index: int, video_path: str, port: int, fps: float = 12.0):
        self.index = index
        self.video_path = video_path
        self.port = port
        self.buf = VideoLoopBuffer(video_path, target_fps=fps)
        self.server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/video"

    def start(self):
        self.buf.start()
        # Wait briefly for first frame
        for _ in range(30):
            jpg, _ = self.buf.get_frame()
            if jpg is not None:
                break
            time.sleep(0.05)

        handler_cls = make_handler(self.buf)
        ThreadingHTTPServer.allow_reuse_address = True
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), handler_cls)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        self.buf.stop()
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None


def discover_sample_videos(videos_dir: str = DEFAULT_VIDEOS_DIR) -> List[str]:
    preferred = ["traffic_road_01.mp4", "v3.mp4", "tv2.mp4", "v4.mp4", "v1.mp4", "v2.mp4", "tv3.mp4"]
    found = []
    for name in preferred:
        p = os.path.join(videos_dir, name)
        if os.path.exists(p):
            found.append(p)
    if not found:
        found = sorted(glob.glob(os.path.join(videos_dir, "*.mp4")))
    if not found:
        raise FileNotFoundError(f"No sample .mp4 videos found in {videos_dir}")
    return found


def main():
    parser = argparse.ArgumentParser(description="Run N fake phone MJPEG (or RTMP) streams from local videos.")
    parser.add_argument("--count", type=int, default=4, help="Number of fake phones to run (default: 4)")
    parser.add_argument("--base-port", type=int, default=8081, help="Starting HTTP port (default: 8081)")
    parser.add_argument("--fps", type=float, default=12.0, help="Target stream FPS (default: 12)")
    parser.add_argument("--rtmp-base", type=str, default=None, help="Optional MediaMTX RTMP base e.g. rtmp://127.0.0.1:1935")
    args = parser.parse_args()

    videos = discover_sample_videos()
    if args.rtmp_base:
        procs = []
        base = args.rtmp_base.rstrip("/")
        for i in range(args.count):
            vid = videos[i % len(videos)]
            target = f"{base}/road{i+1}"
            cmd = [
                "ffmpeg", "-re", "-stream_loop", "-1", "-i", vid,
                "-c:v", "libx264", "-preset", "veryfast", "-f", "flv", target
            ]
            print(f"[FAKE PHONE {i+1}] Pushing {os.path.basename(vid)} -> {target}")
            procs.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            for p in procs:
                p.terminate()
        return

    servers: List[FakePhoneServer] = []
    for i in range(args.count):
        vid = videos[i % len(videos)]
        srv = FakePhoneServer(index=i + 1, video_path=vid, port=args.base_port + i, fps=args.fps)
        srv.start()
        servers.append(srv)
        print(f"[FAKE PHONE {i+1}] Serving {os.path.basename(vid)} at {srv.url} (snapshot: http://127.0.0.1:{srv.port}/shot.jpg)")

    print(f"\nAll {len(servers)} fake phone streams are LIVE. Press Ctrl+C to stop.")
    stop_flag = False

    def _sig(signum, frame):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    while not stop_flag:
        time.sleep(0.5)

    for srv in servers:
        srv.stop()
    print("Stopped all fake phone streams.")


if __name__ == "__main__":
    main()
