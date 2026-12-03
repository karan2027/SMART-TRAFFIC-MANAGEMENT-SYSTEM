import os
import cv2
import glob
import json
import time
import queue
import shutil
import logging
import threading
import subprocess
import urllib.parse
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Callable, Tuple, List
import numpy as np

logger = logging.getLogger("MobileStreamIngest")

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}


def is_youtube_url(url: str) -> bool:
    """Returns True if URL points to youtube.com or youtu.be."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower()
        return host in YOUTUBE_HOSTS or host.endswith(".youtube.com")
    except Exception:
        return False


def _find_yt_dlp() -> Optional[str]:
    direct = shutil.which("yt-dlp")
    if direct and os.path.exists(direct):
        return direct
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        matches = glob.glob(os.path.join(local_app, "Microsoft", "WinGet", "Packages", "yt-dlp.yt-dlp*", "yt-dlp.exe"))
        if matches and os.path.exists(matches[0]):
            return matches[0]
    return None


def resolve_youtube_stream_url(
    youtube_url: str,
    max_height: int = 720,
    timeout_seconds: float = 12.0
) -> Dict[str, Any]:
    """
    Uses locally installed yt-dlp (no shell, no anti-bot bypass) to resolve a public
    YouTube live/video page URL into a direct OpenCV/FFmpeg-readable stream URL.
    """
    if not is_youtube_url(youtube_url):
        return {"success": False, "stream_url": None, "error": "Not a valid YouTube URL"}

    yt_dlp_bin = _find_yt_dlp()
    if yt_dlp_bin:
        cmd = [yt_dlp_bin]
    else:
        import sys
        cmd = [sys.executable, "-m", "yt_dlp"]

    fmt = f"best[height<={int(max_height)}][ext=mp4]/best[height<={int(max_height)}]/best"
    full_cmd = cmd + ["--no-playlist", "--no-warnings", "-g", "-f", fmt, youtube_url.strip()]
    try:
        proc = subprocess.run(full_cmd, capture_output=True, text=True, timeout=timeout_seconds)
    except FileNotFoundError:
        return {
            "success": False,
            "stream_url": None,
            "error": "yt-dlp is not installed on this host. Install yt-dlp to ingest YouTube URLs."
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "stream_url": None, "error": "yt-dlp stream resolution timed out"}
    except Exception as exc:
        return {"success": False, "stream_url": None, "error": f"yt-dlp error: {exc}"}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        low = err.lower()
        if "sign in" in low or "confirm you're not a bot" in low or "captcha" in low:
            return {
                "success": False,
                "stream_url": None,
                "error": "YouTube blocked extraction with a sign-in or anti-bot verification prompt."
            }
        return {"success": False, "stream_url": None, "error": err or f"yt-dlp exited with code {proc.returncode}"}

    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip().startswith(("http://", "https://"))]
    if not lines:
        return {"success": False, "stream_url": None, "error": "yt-dlp returned no playable stream URL"}
    return {"success": True, "stream_url": lines[0], "error": None}


def _mask_url(url: str) -> str:
    """Masks embedded userinfo credentials before logging or returning status."""
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.username or parsed.password:
            host = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            netloc = f"***:***@{host}{port}"
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return url


def _inject_credentials(url: str, username: Optional[str] = None, password: Optional[str] = None) -> str:
    """Injects optional basic/RTSP auth into URL only for OpenCV capture opening."""
    if not username and not password:
        return url
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme in ("http", "https", "rtsp", "rtsps", "rtmp") and not parsed.username:
            u = urllib.parse.quote(username or "", safe="")
            p = urllib.parse.quote(password or "", safe="")
            host = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            netloc = f"{u}:{p}@{host}{port}"
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return url


class MobileStreamWorker(threading.Thread):
    """
    Ingests live network video from an Android phone (IP Webcam, DroidCam, Larix/MediaMTX RTSP, or MJPEG).
    Features:
    - Single latest-frame buffer (drops stale frames so latency never grows).
    - Exponential backoff reconnection (1s -> 2s -> 4s ... up to 30s).
    - Health state tracking: CONNECTING, LIVE, STALLED (>5s without frame), OFFLINE (>30s), STOPPED.
    - Never logs passwords or stream keys.
    """

    def __init__(
        self,
        stream_url: str,
        camera_id: str = "CAM_MOBILE",
        reconnect_interval_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        stalled_threshold_sec: float = 5.0,
        offline_threshold_sec: float = 30.0,
        username: Optional[str] = None,
        password: Optional[str] = None,
        loop_local_file: bool = True,
        frame_callback: Optional[Callable[[np.ndarray], None]] = None
    ):
        super().__init__(daemon=True)
        self.stream_url = stream_url
        self.masked_url = _mask_url(stream_url)
        self._effective_url = _inject_credentials(stream_url, username, password)
        self.camera_id = camera_id
        self.base_reconnect_sec = max(0.5, float(reconnect_interval_sec))
        self.max_backoff_sec = max(self.base_reconnect_sec, float(max_backoff_sec))
        self.stalled_threshold_sec = float(stalled_threshold_sec)
        self.offline_threshold_sec = float(offline_threshold_sec)
        self.loop_local_file = loop_local_file
        self.frame_callback = frame_callback

        self.running = False
        self._stop_event = threading.Event()
        self.is_connected = False
        self._state = "STOPPED"
        self.last_frame_time = 0.0
        self.last_frame_at: Optional[str] = None
        self.first_connect_attempt = 0.0

        # Keep latest frame only
        self._frame_lock = threading.Lock()
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_frame_seq = 0
        self.frame_queue = queue.Queue(maxsize=1)

        self.frame_count = 0
        self.corrupted_frames = 0
        self.fps = 0.0
        self.reported_fps = 25.0
        self.latency_ms = 0.0
        self.width = 1280
        self.height = 720
        self.last_error: Optional[str] = None

    def _is_local_file(self) -> bool:
        return not (
            self.stream_url.startswith("http://")
            or self.stream_url.startswith("https://")
            or self.stream_url.startswith("rtsp://")
            or self.stream_url.startswith("rtsps://")
            or self.stream_url.startswith("rtmp://")
        )

    def run(self):
        self.running = True
        self._stop_event.clear()
        self._state = "CONNECTING"
        self.first_connect_attempt = time.time()
        backoff = self.base_reconnect_sec
        logger.info(f"[{self.camera_id}] Starting ingestion worker for stream: {self.masked_url}")

        # Set OpenCV FFMPEG capture timeout env hints (microseconds) so dropped phones unblock quickly
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;4000000|rw_timeout;4000000")

        while self.running and not self._stop_event.is_set():
            open_start = time.time()
            is_yt = is_youtube_url(self.stream_url)
            if is_yt:
                yt_res = resolve_youtube_stream_url(self.stream_url)
                if not yt_res["success"]:
                    self.is_connected = False
                    elapsed_down = time.time() - (self.last_frame_time or self.first_connect_attempt)
                    self._state = "OFFLINE" if elapsed_down >= self.offline_threshold_sec else "CONNECTING"
                    self.last_error = yt_res["error"]
                    logger.warning(f"[{self.camera_id}] YouTube resolution failed: {self.last_error}. Retrying in {backoff:.1f}s...")
                    self._stop_event.wait(backoff)
                    backoff = min(self.max_backoff_sec, backoff * 2.0)
                    continue
                capture_url = yt_res["stream_url"]
            else:
                capture_url = self._effective_url

            cap_params = []
            if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC"):
                cap_params.extend([cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000 if is_yt else 4000])
            if hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC"):
                cap_params.extend([cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000 if is_yt else 4000])
            if not self._is_local_file() and cap_params and hasattr(cv2, "CAP_FFMPEG"):
                try:
                    cap = cv2.VideoCapture(capture_url, cv2.CAP_FFMPEG, cap_params)
                except Exception:
                    cap = cv2.VideoCapture(capture_url)
            else:
                cap = cv2.VideoCapture(capture_url)
            if not cap.isOpened():
                self.is_connected = False
                elapsed_down = time.time() - (self.last_frame_time or self.first_connect_attempt)
                self._state = "OFFLINE" if elapsed_down >= self.offline_threshold_sec else "CONNECTING"
                self.last_error = f"Cannot connect to {self.masked_url}. Check stream URL and network."
                logger.warning(f"[{self.camera_id}] Connection failed: {self.last_error}. Retrying in {backoff:.1f}s...")
                self._stop_event.wait(backoff)
                backoff = min(self.max_backoff_sec, backoff * 2.0)
                continue

            self.is_connected = True
            self.last_error = None
            backoff = self.base_reconnect_sec
            self.reported_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1280
            self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 720
            open_latency = (time.time() - open_start) * 1000.0
            self.latency_ms = round(open_latency, 1)
            logger.info(f"[{self.camera_id}] Stream connected successfully! ({self.width}x{self.height} @ {self.reported_fps:.1f} FPS)")

            is_file = self._is_local_file()
            file_delay = (1.0 / max(5.0, min(60.0, self.reported_fps))) if is_file else 0.0
            prev_grab_ts = 0.0

            while self.running and not self._stop_event.is_set():
                grab_start = time.time()
                ret, frame = cap.read()
                if not ret or frame is None:
                    if is_file and self.loop_local_file:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        continue
                    logger.warning(f"[{self.camera_id}] Frame grab failed. Stream may have dropped.")
                    self.last_error = "Frame read returned EOF or timeout"
                    break

                # Validate frame dimensions and non-empty payload
                if frame.size == 0 or len(frame.shape) < 2 or frame.shape[0] < 16 or frame.shape[1] < 16:
                    self.corrupted_frames += 1
                    logger.warning(f"[{self.camera_id}] Rejected malformed/empty frame (shape={getattr(frame, 'shape', None)})")
                    continue

                now = time.time()
                if prev_grab_ts > 0:
                    dt = max(0.001, now - prev_grab_ts)
                    inst_fps = 1.0 / dt
                    self.fps = round(inst_fps if self.fps == 0 else (0.8 * self.fps + 0.2 * inst_fps), 1)
                else:
                    self.fps = round(self.reported_fps, 1)
                prev_grab_ts = now

                self.latency_ms = round((now - grab_start) * 1000.0, 1)
                self.last_frame_time = now
                self.last_frame_at = datetime.now(timezone.utc).isoformat()
                self.frame_count += 1
                self._state = "LIVE"
                self.height, self.width = frame.shape[:2]

                with self._frame_lock:
                    self._latest_frame = frame
                    self._latest_frame_seq += 1

                if self.frame_queue.full():
                    try:
                        self.frame_queue.get_nowait()
                    except queue.Empty:
                        pass
                try:
                    self.frame_queue.put_nowait(frame)
                except queue.Full:
                    pass

                if self.frame_callback:
                    try:
                        self.frame_callback(frame)
                    except Exception as e:
                        logger.error(f"Error in frame callback: {e}")

                if file_delay > 0:
                    elapsed_read = time.time() - grab_start
                    rem = file_delay - elapsed_read
                    if rem > 0.002:
                        self._stop_event.wait(rem)

            cap.release()
            self.is_connected = False
            if self.running and not self._stop_event.is_set():
                elapsed_down = time.time() - (self.last_frame_time or self.first_connect_attempt)
                self._state = "OFFLINE" if elapsed_down >= self.offline_threshold_sec else "STALLED"
                logger.info(f"[{self.camera_id}] Reconnecting after stream drop in {backoff:.1f}s...")
                self._stop_event.wait(backoff)
                backoff = min(self.max_backoff_sec, backoff * 2.0)

        self._state = "STOPPED"
        logger.info(f"[{self.camera_id}] Stream worker stopped.")

    def get_latest_frame(self, copy: bool = False) -> Optional[np.ndarray]:
        """Returns the freshest frame without blocking or building backlog."""
        with self._frame_lock:
            if self._latest_frame is None:
                return None
            return self._latest_frame.copy() if copy else self._latest_frame

    def get_latest_frame_with_seq(self) -> Tuple[Optional[np.ndarray], int]:
        with self._frame_lock:
            return self._latest_frame, self._latest_frame_seq

    def compute_health_status(self) -> str:
        if not self.running:
            return "STOPPED"
        if self.last_frame_time <= 0:
            down = time.time() - (self.first_connect_attempt or time.time())
            return "OFFLINE" if down >= self.offline_threshold_sec else "CONNECTING"
        age = time.time() - self.last_frame_time
        if age >= self.offline_threshold_sec:
            return "OFFLINE"
        if age >= self.stalled_threshold_sec or not self.is_connected:
            return "STALLED"
        return "LIVE"

    def get_status(self) -> Dict[str, Any]:
        health = self.compute_health_status()
        sec_since = round(time.time() - self.last_frame_time, 2) if self.last_frame_time > 0 else None
        return {
            "camera_id": self.camera_id,
            "stream_url": self.masked_url,
            "status": health,
            "is_connected": health == "LIVE",
            "fps": round(self.fps, 1),
            "latency_ms": self.latency_ms,
            "resolution": f"{self.width}x{self.height}",
            "width": self.width,
            "height": self.height,
            "frames_received": self.frame_count,
            "corrupted_frames": self.corrupted_frames,
            "last_frame_at": self.last_frame_at,
            "seconds_since_last_frame": sec_since,
            "last_error": self.last_error
        }

    def stop(self):
        self.running = False
        self._stop_event.set()


def probe_stream_availability(
    stream_url: str,
    timeout_seconds: float = 3.0,
    username: Optional[str] = None,
    password: Optional[str] = None
) -> Dict[str, Any]:
    """Tests whether a stream URL is reachable without launching a continuous thread."""
    res = grab_snapshot_jpeg(stream_url, timeout_seconds=timeout_seconds, username=username, password=password)
    return {
        "is_reachable": res["success"],
        "latency_ms": res["latency_ms"],
        "resolution": f"{res['width']}x{res['height']}" if res["success"] else None,
        "error": res["error"]
    }


def grab_snapshot_jpeg(
    stream_url: str,
    timeout_seconds: float = 4.0,
    username: Optional[str] = None,
    password: Optional[str] = None
) -> Dict[str, Any]:
    """Opens stream briefly, grabs one frame, encodes to JPEG bytes, and closes cleanly."""
    start_time = time.time()
    if is_youtube_url(stream_url):
        yt_res = resolve_youtube_stream_url(stream_url, timeout_seconds=max(8.0, float(timeout_seconds)))
        if not yt_res["success"]:
            return {
                "success": False,
                "jpeg_bytes": None,
                "width": 0,
                "height": 0,
                "latency_ms": round((time.time() - start_time) * 1000, 1),
                "error": yt_res["error"]
            }
        effective = yt_res["stream_url"]
    else:
        effective = _inject_credentials(stream_url, username, password)
    cap_params = []
    if hasattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC"):
        cap_params.extend([cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(max(2000, timeout_seconds * 1000))])
    if hasattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC"):
        cap_params.extend([cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(max(2000, timeout_seconds * 1000))])
    if effective.startswith(("http://", "https://", "rtsp://", "rtsps://", "rtmp://")) and cap_params and hasattr(cv2, "CAP_FFMPEG"):
        try:
            cap = cv2.VideoCapture(effective, cv2.CAP_FFMPEG, cap_params)
        except Exception:
            cap = cv2.VideoCapture(effective)
    else:
        cap = cv2.VideoCapture(effective)
    if not cap.isOpened():
        return {
            "success": False,
            "jpeg_bytes": None,
            "width": 0,
            "height": 0,
            "latency_ms": round((time.time() - start_time) * 1000, 1),
            "error": "Failed to open video capture handle"
        }

    frame = None
    ret = False
    try:
        deadline = start_time + max(1.0, timeout_seconds)
        while time.time() < deadline:
            ret, frame = cap.read()
            if ret and frame is not None:
                break
            time.sleep(0.05)
    finally:
        cap.release()

    latency = round((time.time() - start_time) * 1000, 1)
    if ret and frame is not None:
        h, w = frame.shape[:2]
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if ok:
            return {
                "success": True,
                "jpeg_bytes": buf.tobytes(),
                "width": w,
                "height": h,
                "latency_ms": latency,
                "error": None
            }
    return {
        "success": False,
        "jpeg_bytes": None,
        "width": 0,
        "height": 0,
        "latency_ms": latency,
        "error": "Capture opened but failed to read initial frame"
    }


def discover_tailscale_peers() -> Dict[str, Any]:
    """
    Discovers Tailscale peers and current 100.x.y.z Tailscale IPs via the local Tailscale CLI
    without hardcoding any IP address.
    """
    candidates = [
        shutil.which("tailscale"),
        r"C:\Program Files\Tailscale\tailscale.exe",
        r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    ]
    ts_bin = next((c for c in candidates if c and os.path.exists(c)), None)
    if not ts_bin:
        return {
            "available": False,
            "selfIp": None,
            "peers": [],
            "note": "Tailscale CLI not found on this host. Ensure Tailscale is installed and running if streaming over 4G/5G."
        }

    try:
        proc = subprocess.run([ts_bin, "status", "--json"], capture_output=True, text=True, timeout=5)
        if proc.returncode != 0:
            return {
                "available": False,
                "selfIp": None,
                "peers": [],
                "note": proc.stderr.strip() or "Tailscale daemon is not connected."
            }
        data = json.loads(proc.stdout)
        self_ips = (data.get("Self") or {}).get("TailscaleIPs") or []
        peers = []
        for peer in (data.get("Peer") or {}).values():
            ips = peer.get("TailscaleIPs") or []
            ipv4 = next((ip for ip in ips if "." in ip), None)
            peers.append({
                "hostName": peer.get("HostName"),
                "dnsName": peer.get("DNSName"),
                "os": peer.get("OS"),
                "tailscaleIp": ipv4 or (ips[0] if ips else None),
                "online": bool(peer.get("Online", False))
            })
        return {
            "available": True,
            "selfIp": next((ip for ip in self_ips if "." in ip), self_ips[0] if self_ips else None),
            "peers": peers,
            "note": None
        }
    except Exception as exc:
        return {"available": False, "selfIp": None, "peers": [], "note": str(exc)}


def discover_ip_webcam_endpoints(
    host: str,
    port: int = 8080,
    username: Optional[str] = None,
    password: Optional[str] = None,
    timeout_seconds: float = 2.5
) -> Dict[str, Any]:
    """
    Probes candidate IP Webcam streaming endpoints on a given host:port (e.g. Tailscale IP)
    and verifies which endpoints return real decodable OpenCV video frames.
    """
    clean_host = (host or "").strip()
    if not clean_host:
        raise ValueError("Host IP or hostname is required")
    port_num = int(port)

    if is_youtube_url(clean_host):
        candidates = [("youtube_live", clean_host)]
        effective_timeout = max(12.0, float(timeout_seconds))
    elif clean_host.startswith(("http://", "https://", "rtsp://", "rtsps://", "rtmp://")):
        proto = "rtsps" if clean_host.startswith("rtsps://") else ("rtsp" if clean_host.startswith("rtsp://") else "mjpeg")
        candidates = [(proto, clean_host)]
        effective_timeout = float(timeout_seconds)
    elif port_num in (4444, 8554):
        candidates = [
            ("mjpeg", f"https://{clean_host}:{port_num}/video/mjpeg"),
            ("rtsps", f"rtsps://{clean_host}:8554/live"),
            ("rtsp", f"rtsp://{clean_host}:8554/live"),
            ("mjpeg", f"http://{clean_host}:{port_num}/video"),
        ]
        effective_timeout = float(timeout_seconds)
    else:
        candidates = [
            ("mjpeg", f"http://{clean_host}:{port_num}/video"),
            ("mjpeg", f"http://{clean_host}:{port_num}/videofeed"),
            ("mjpeg", f"http://{clean_host}:{port_num}/mjpegfeed"),
            ("http_snapshot", f"http://{clean_host}:{port_num}/shot.jpg"),
            ("mjpeg", f"https://{clean_host}:4444/video/mjpeg"),
            ("rtsps", f"rtsps://{clean_host}:8554/live"),
            ("rtsp", f"rtsp://{clean_host}:{port_num}/h264_ulaw.sdp"),
            ("rtsp", f"rtsp://{clean_host}:{port_num}/h264_pcm.sdp"),
        ]
        effective_timeout = float(timeout_seconds)

    results: List[Dict[str, Any]] = []
    recommended = None
    for proto, url in candidates:
        probe = probe_stream_availability(url, timeout_seconds=effective_timeout, username=username, password=password)
        entry = {
            "protocol": proto,
            "url": url,
            "reachable": probe["is_reachable"],
            "latencyMs": probe["latency_ms"],
            "resolution": probe.get("resolution"),
            "error": probe.get("error")
        }
        results.append(entry)
        if probe["is_reachable"] and recommended is None:
            recommended = entry

    return {
        "host": clean_host,
        "port": port_num,
        "reachable": recommended is not None,
        "recommendedUrl": recommended["url"] if recommended else None,
        "recommendedProtocol": recommended["protocol"] if recommended else None,
        "endpoints": results
    }


def _load_dotenv_into_env(dotenv_path: Optional[str] = None):
    """Lightweight .env loader for standalone Python AI Engine runs (never overwrites existing env vars)."""
    if dotenv_path is None:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        dotenv_path = os.path.join(repo_root, ".env")
    if not os.path.exists(dotenv_path):
        return
    try:
        with open(dotenv_path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


def load_env_camera_configs() -> List[Dict[str, Any]]:
    """
    Reads CAMERA_* (and CAMERA_2_* .. CAMERA_8_*) camera definitions from environment variables.
    Never logs passwords or credentials.
    """
    _load_dotenv_into_env()
    configs: List[Dict[str, Any]] = []

    prefixes = ["CAMERA"] + [f"CAMERA_{i}" for i in range(2, 9)]
    for idx, pfx in enumerate(prefixes):
        host = os.getenv(f"{pfx}_HOST", "").strip()
        explicit_url = os.getenv(f"{pfx}_URL", "").strip()
        if not host and not explicit_url:
            continue

        cam_id = os.getenv(f"{pfx}_ID", f"CAM_0{idx + 1}").strip()
        cam_name = os.getenv(f"{pfx}_NAME", f"Road_{idx + 1}").strip()
        port = int(os.getenv(f"{pfx}_PORT", "8080").strip() or "8080")
        stream_path = os.getenv(f"{pfx}_STREAM_PATH", "/video").strip()
        if stream_path and not stream_path.startswith("/"):
            stream_path = "/" + stream_path
        proto = os.getenv(f"{pfx}_PROTOCOL", "mjpeg").strip().lower()

        if explicit_url:
            url = explicit_url
        elif proto == "rtsp":
            url = f"rtsp://{host}:{port}{stream_path}"
        else:
            url = f"http://{host}:{port}{stream_path}"

        configs.append({
            "streamId": cam_id,
            "name": cam_name,
            "roadName": cam_name,
            "roadId": os.getenv(f"{pfx}_ROAD_ID", f"ROAD_{cam_id}").strip(),
            "junctionId": os.getenv(f"{pfx}_JUNCTION_ID", "JUNC001").strip() or None,
            "approach": os.getenv(f"{pfx}_APPROACH", "NORTH" if idx == 0 else f"APP_{idx + 1}").strip().upper(),
            "url": url,
            "protocol": proto,
            "username": os.getenv(f"{pfx}_USERNAME", "").strip() or None,
            "password": os.getenv(f"{pfx}_PASSWORD", "").strip() or None,
            "autoStart": os.getenv(f"{pfx}_AUTO_START", "false").strip().lower() == "true",
            "fromEnv": True
        })

    return configs
