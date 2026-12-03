"""
End-to-End Integration, Security & Reconnect Test for Real-Time Camera Streaming.
Tests:
1. Unauthenticated requests to protected stream/live/snapshot/MJPEG/WS routes -> 401
2. Session ticket exchange -> WebSocket /ws/live + SSE /api/live/events + snapshot.jpg
3. IP Webcam endpoint discovery (/api/streams/discover-ipwebcam)
4. 4 live streams -> honest uncalibrated speed (null) + honest modelCapabilities (emergencySupported=false)
5. Fault isolation & auto-reconnect when 1 stream drops and restarts
"""

import os
import sys
import json
import time
import asyncio
import subprocess
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "fake_phone_streams"))
from run import FakePhoneServer, discover_sample_videos

AI_PORT = 8010
BE_PORT = 5010
TOKEN = "stms-e2e-test-token"
HEADERS = {"x-api-token": TOKEN, "Content-Type": "application/json"}


def wait_for_http(url, timeout=45):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Service did not become ready at {url}")


async def test_websocket(ws_url):
    try:
        import websockets
        try:
            async with websockets.connect(ws_url, open_timeout=5) as ws:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
                msg = json.loads(raw)
                assert "data" in msg and "streams" in msg["data"]
                return True
        except Exception:
            return False
    except ImportError:
        # Fallback raw HTTP upgrade check using Python socket if websockets package isn't installed
        import socket, base64
        host, port = "127.0.0.1", BE_PORT
        path = ws_url.split(f":{BE_PORT}", 1)[1]
        key = base64.b64encode(os.urandom(16)).decode()
        s = socket.create_connection((host, port), timeout=5)
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        s.sendall(req.encode())
        resp = s.recv(1024).decode(errors="ignore")
        s.close()
        return "101 Switching Protocols" in resp


def main():
    videos = discover_sample_videos()
    fake_phones = []
    for i in range(4):
        srv = FakePhoneServer(index=i + 1, video_path=videos[i % len(videos)], port=8091 + i, fps=6.0)
        srv.start()
        fake_phones.append(srv)
    print(f"[TEST] Started {len(fake_phones)} fake phone MJPEG servers (8091..8094)")

    import tempfile
    ai_log_f = tempfile.TemporaryFile(mode="w+")
    be_log_f = tempfile.TemporaryFile(mode="w+")

    ai_env = os.environ.copy()
    ai_env["PYTHONUNBUFFERED"] = "1"
    ai_proc = subprocess.Popen(
        [sys.executable, "main.py", "--server", "--port", str(AI_PORT)],
        cwd=os.path.join(REPO_ROOT, "ai-engine"),
        env=ai_env,
        stdout=ai_log_f,
        stderr=subprocess.STDOUT
    )

    be_env = os.environ.copy()
    be_env["PORT"] = str(BE_PORT)
    be_env["AI_SERVICE_URL"] = f"http://127.0.0.1:{AI_PORT}"
    be_env["STREAM_API_TOKEN"] = TOKEN
    be_env["DEMO_MODE"] = "false"
    be_script = (
        "const http = require('http'); "
        "const app = require('./src/app'); "
        "const { attachLiveWebSocket } = require('./src/wsLive'); "
        "const srv = http.createServer(app); "
        "attachLiveWebSocket(srv); "
        f"srv.listen({BE_PORT}, () => console.log('TEST_BACKEND_READY'));"
    )
    be_proc = subprocess.Popen(
        ["node", "-e", be_script],
        cwd=os.path.join(REPO_ROOT, "backend"),
        env=be_env,
        stdout=be_log_f,
        stderr=subprocess.STDOUT
    )

    try:
        wait_for_http(f"http://127.0.0.1:{AI_PORT}/health", timeout=60)
        wait_for_http(f"http://127.0.0.1:{BE_PORT}/api/health", timeout=20)
        print("[TEST] AI Engine & Backend + WebSocket are healthy")

        be_base = f"http://127.0.0.1:{BE_PORT}"

        # 1. Verify ALL protected stream & live endpoints reject unauthenticated requests (401)
        for method, path in [
            ("GET", "/api/streams"),
            ("POST", "/api/streams"),
            ("GET", "/api/streams/PHONE_NORTH/snapshot.jpg"),
            ("GET", "/api/streams/PHONE_NORTH/annotated.mjpeg"),
            ("GET", "/api/live/overview"),
            ("GET", "/api/live/events"),
        ]:
            r = requests.request(method, f"{be_base}{path}", json={"name": "NoAuth", "url": fake_phones[0].url}, timeout=5)
            assert r.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {r.status_code}"
        assert asyncio.run(test_websocket(f"ws://127.0.0.1:{BE_PORT}/ws/live")) is False, "Unauthenticated WS should fail"
        print("[PASS] Security check: all protected stream, MJPEG, SSE, and WebSocket routes reject unauthenticated access")

        # 2. Issue short-lived session ticket
        t_res = requests.post(f"{be_base}/api/streams/session-ticket", headers=HEADERS, timeout=5)
        assert t_res.status_code == 200
        ticket = t_res.json()["data"]["ticket"]
        assert ticket and len(ticket) > 10
        print("[PASS] Short-lived HMAC session ticket issued")

        # 3. Verify IP Webcam endpoint discovery against live local MJPEG server (8091)
        disc = requests.post(
            f"{be_base}/api/streams/discover-ipwebcam",
            json={"host": "127.0.0.1", "port": 8091},
            headers=HEADERS,
            timeout=20
        )
        assert disc.status_code == 200 and disc.json()["success"] is True
        assert disc.json()["data"]["recommendedUrl"] == "http://127.0.0.1:8091/video"
        print("[PASS] IP Webcam endpoint discovery verified http://127.0.0.1:8091/video")

        # 4. Register 4 streams & start them
        approaches = ["NORTH", "SOUTH", "EAST", "WEST"]
        for i, app_name in enumerate(approaches):
            sid = f"PHONE_{app_name}"
            payload = {
                "streamId": sid,
                "name": f"Phone {app_name}",
                "protocol": "mjpeg",
                "url": fake_phones[i].url,
                "roadName": f"{app_name} Road",
                "junctionId": "JUNC_LIVE_1",
                "approach": app_name,
                "laneCount": 2,
                "autoStart": True
            }
            r = requests.post(f"{be_base}/api/streams", json=payload, headers=HEADERS, timeout=15)
            assert r.status_code == 201, f"Register {sid} failed: {r.text}"
        print("[PASS] Registered and started 4 streams")

        # 5. Wait for all 4 streams to become LIVE and verify honest telemetry
        deadline = time.time() + 25
        overview = None
        while time.time() < deadline:
            r = requests.get(f"{be_base}/api/live/overview", headers=HEADERS, timeout=5)
            assert r.status_code == 200
            ov = r.json()["data"]
            live_cnt = sum(1 for s in ov["streams"] if s["status"] == "LIVE" and (s.get("metrics", {}).get("processingFps", 0) > 0))
            if live_cnt == 4 and "JUNC_LIVE_1" in ov["junctions"]:
                overview = ov
                break
            time.sleep(1.0)

        assert overview is not None, f"Did not reach 4 LIVE streams with active inference in time; last={ov}"
        assert len(overview.get("recentErrors", [])) == 0, f"Unexpected processing errors: {overview.get('recentErrors')}"
        assert overview["modelCapabilities"]["emergencyClassesSupported"] is False
        sample_m = overview["streams"][0]["metrics"]
        assert sample_m["averageSpeedKmh"] is None and sample_m["speedStatus"] == "UNAVAILABLE_UNCALIBRATED"
        assert sample_m["processingFps"] > 0
        assert "intervalCount" in sample_m and "vehiclesPerMinute" in sample_m
        dec = overview["junctions"]["JUNC_LIVE_1"]
        assert len(dec["signalStates"]) == 4
        print(f"[PASS] Honest telemetry verified (speedStatus=UNAVAILABLE_UNCALIBRATED, emergencySupported=False, signals={dec['signalStates']})")

        # 5b. Verify new /api/traffic/live, /api/system/health, /api/emergency/*, /api/cameras/:id/*, and persisted readings
        live_traf = requests.get(f"{be_base}/api/traffic/live", timeout=15)
        assert live_traf.status_code == 200 and live_traf.json()["data"]["summary"]["liveStreamCount"] == 4
        sys_h = requests.get(f"{be_base}/api/system/health", timeout=15)
        assert sys_h.status_code == 200 and sys_h.json()["data"]["aiEngine"]["online"] is True
        assert sys_h.json()["data"]["aiEngine"]["streamsLive"] == 4
        emg_s = requests.get(f"{be_base}/api/emergency/status", timeout=15)
        assert emg_s.status_code == 200 and emg_s.json()["data"]["emergencyDetectionSupported"] is False
        emg_e = requests.get(f"{be_base}/api/emergency/events", timeout=15)
        assert emg_e.status_code == 200 and emg_e.json()["emergencyDetectionSupported"] is False
        unauth_cam_start = requests.post(f"{be_base}/api/cameras/PHONE_NORTH/start", timeout=15)
        assert unauth_cam_start.status_code == 401
        cam_st = requests.get(f"{be_base}/api/cameras/PHONE_NORTH/status", headers=HEADERS, timeout=15)
        assert cam_st.status_code == 200
        # Wait briefly if needed so 5s reading persistence window triggers at least once
        time.sleep(5.2)
        requests.get(f"{be_base}/api/live/overview", headers=HEADERS, timeout=15)
        readings_res = requests.get(f"{be_base}/api/traffic/readings?cameraId=PHONE_NORTH", timeout=15)
        assert readings_res.status_code == 200 and readings_res.json()["count"] >= 1
        print(f"[PASS] /api/traffic/live, /api/system/health, /api/emergency/*, /api/cameras/:id/status, and DB reading persistence ({readings_res.json()['count']} rows) verified")

        # 6. Verify ticket-authenticated snapshot.jpg, WebSocket /ws/live, and SSE /api/live/events
        snap = requests.get(f"{be_base}/api/streams/PHONE_NORTH/snapshot.jpg?ticket={ticket}", timeout=5)
        assert snap.status_code == 200 and snap.headers["content-type"].startswith("image/jpeg") and len(snap.content) > 1000
        assert asyncio.run(test_websocket(f"ws://127.0.0.1:{BE_PORT}/ws/live?ticket={ticket}")) is True
        sse_events = []
        with requests.get(f"{be_base}/api/live/events?ticket={ticket}", stream=True, timeout=10) as resp:
            assert resp.status_code == 200
            for line in resp.iter_lines(decode_unicode=True):
                if line and line.startswith("data: "):
                    sse_events.append(json.loads(line[6:]))
                    if len(sse_events) >= 2:
                        break
        assert len(sse_events) >= 2
        print("[PASS] Ticket-authenticated snapshot.jpg, WebSocket /ws/live, and SSE /api/live/events verified")

        # 7. Reconnect test: kill Fake Phone #2 (SOUTH), verify isolation, restart, verify recovery
        print("[TEST] Killing Fake Phone #2 (SOUTH) to verify fault isolation...")
        fake_phones[1].stop()
        stalled_or_offline = False
        last_states = {}
        deadline = time.time() + 20
        while time.time() < deadline:
            ov = requests.get(f"{be_base}/api/live/overview", headers=HEADERS, timeout=10).json()["data"]
            by_id = {s["streamId"]: s for s in ov["streams"]}
            last_states = {k: v["status"] for k, v in by_id.items()}
            s_south = by_id["PHONE_SOUTH"]["status"]
            others_live = all(by_id[k]["status"] == "LIVE" for k in ["PHONE_NORTH", "PHONE_EAST", "PHONE_WEST"])
            if s_south in ("STALLED", "OFFLINE") and others_live:
                stalled_or_offline = True
                print(f"[PASS] Stream isolation verified: PHONE_SOUTH={s_south}, other 3 remain LIVE")
                break
            time.sleep(1.0)
        assert stalled_or_offline, f"PHONE_SOUTH did not transition to STALLED/OFFLINE while others stayed LIVE (last_states={last_states}, aiOnline={ov.get('aiEngineOnline')})"

        print("[TEST] Restarting Fake Phone #2 (SOUTH) to verify auto-reconnect...")
        fake_phones[1] = FakePhoneServer(index=2, video_path=videos[1 % len(videos)], port=8092, fps=6.0)
        fake_phones[1].start()
        recovered = False
        last_rec_states = {}
        deadline = time.time() + 45
        while time.time() < deadline:
            ov = requests.get(f"{be_base}/api/live/overview", headers=HEADERS, timeout=15).json()["data"]
            by_id = {s["streamId"]: s for s in ov["streams"]}
            last_rec_states = {k: v["status"] for k, v in by_id.items()}
            if by_id["PHONE_SOUTH"]["status"] == "LIVE":
                recovered = True
                print("[PASS] Reconnect recovery verified: PHONE_SOUTH returned to LIVE")
                break
            time.sleep(1.0)
        assert recovered, f"PHONE_SOUTH did not recover to LIVE after restart (last_rec_states={last_rec_states}, aiOnline={ov.get('aiEngineOnline')})"

        print("\n✅ ALL REAL-TIME CAMERA, SECURITY, WEBSOCKET & RECONNECT TESTS PASSED!")
    except Exception:
        try:
            ai_log_f.seek(0)
            print("\n--- AI ENGINE LOG TAIL ---\n" + "".join(ai_log_f.readlines()[-25:]))
        except Exception:
            pass
        raise
    finally:
        be_proc.terminate()
        ai_proc.terminate()
        ai_log_f.close()
        be_log_f.close()
        for srv in fake_phones:
            srv.stop()


if __name__ == "__main__":
    main()
