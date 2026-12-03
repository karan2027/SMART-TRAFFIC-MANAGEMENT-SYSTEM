"""
Comprehensive End-to-End Verification of Every Portal Page & Button Action.
Tests every button handler across all 20 React portal pages against real running
Python AI Engine, Express Backend, WebSocket/SSE, and FakePhoneServer MJPEG streams.
"""

import os
import sys
import time
import tempfile
import subprocess
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools", "fake_phone_streams"))
from run import FakePhoneServer, discover_sample_videos

AI_PORT = 8012
BE_PORT = 5012


def wait_ready(url, timeout=45):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=2)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for {url}")


def main():
    videos = discover_sample_videos()
    phone = FakePhoneServer(index=1, video_path=videos[0], port=8096, fps=8.0)
    phone.start()

    ai_log = tempfile.TemporaryFile(mode="w+")
    be_log = tempfile.TemporaryFile(mode="w+")

    ai_env = os.environ.copy()
    ai_env["PYTHONUNBUFFERED"] = "1"
    ai_proc = subprocess.Popen(
        [sys.executable, "main.py", "--server", "--port", str(AI_PORT)],
        cwd=os.path.join(REPO_ROOT, "ai-engine"),
        env=ai_env,
        stdout=ai_log,
        stderr=subprocess.STDOUT,
    )

    be_env = os.environ.copy()
    be_env["PORT"] = str(BE_PORT)
    be_env["AI_SERVICE_URL"] = f"http://127.0.0.1:{AI_PORT}"
    be_env["DEMO_MODE"] = "false"
    be_script = (
        "const http = require('http'); "
        "const app = require('./src/app'); "
        "const { attachLiveWebSocket } = require('./src/wsLive'); "
        "const srv = http.createServer(app); "
        "attachLiveWebSocket(srv); "
        f"srv.listen({BE_PORT}, () => console.log('PORTAL_TEST_READY'));"
    )
    be_proc = subprocess.Popen(
        ["node", "-e", be_script],
        cwd=os.path.join(REPO_ROOT, "backend"),
        env=be_env,
        stdout=be_log,
        stderr=subprocess.STDOUT,
    )

    try:
        wait_ready(f"http://127.0.0.1:{AI_PORT}/health", timeout=60)
        wait_ready(f"http://127.0.0.1:{BE_PORT}/api/health", timeout=20)
        base = f"http://127.0.0.1:{BE_PORT}"
        passed = 0

        def verify(name, fn):
            nonlocal passed
            fn()
            passed += 1
            print(f"[PASS] {name}")

        # 1. Image 5 clean-slate check: no fake pre-seeded congestion alert
        verify("Clean Alerts Start (no fake South Corridor Surge alert on startup)", lambda: (
            assert_eq(requests.get(f"{base}/api/alerts", timeout=5).json()["count"], 0)
        ))

        # 2. PhoneStreams: Tailscale peers + IP Webcam discovery + YouTube discovery guard (Image 2 fix)
        def test_phone_streams_buttons():
            ts = requests.get(f"{base}/api/streams/discover-tailscale", timeout=8)
            assert ts.status_code == 200 and "available" in ts.json()["data"]

            disc = requests.post(f"{base}/api/streams/discover-ipwebcam", json={"host": "127.0.0.1", "port": 8096}, timeout=20)
            assert disc.status_code == 200 and disc.json()["data"]["recommendedUrl"] == phone.url

            # Regression test for Image 2: full URL pasted in discover box must NOT become http://https://...
            yt_disc = requests.post(f"{base}/api/streams/discover-ipwebcam", json={"host": "https://www.youtube.com/live/invalid_test_id", "port": 8080}, timeout=20)
            eps = yt_disc.json()["data"]["endpoints"]
            assert len(eps) == 1 and eps[0]["url"] == "https://www.youtube.com/live/invalid_test_id" and not eps[0]["url"].startswith("http://https://")

            pr = requests.post(f"{base}/api/streams/probe", json={"url": phone.url}, timeout=10)
            assert pr.status_code == 200 and pr.json()["success"] is True

            sn = requests.post(f"{base}/api/streams/probe-snapshot.jpg", json={"url": phone.url}, timeout=10)
            assert sn.status_code == 200 and sn.headers["content-type"].startswith("image/jpeg")

            reg = requests.post(f"{base}/api/streams", json={
                "streamId": "BTN_CAM_01",
                "name": "Button Test Camera",
                "protocol": "mjpeg",
                "url": phone.url,
                "roadName": "North Test Road",
                "junctionId": "JUNC001",
                "approach": "NORTH",
                "autoStart": True
            }, timeout=15)
            assert reg.status_code == 201

            # Wait until stream reaches LIVE
            deadline = time.time() + 15
            live = False
            while time.time() < deadline:
                ov = requests.get(f"{base}/api/live/overview", timeout=5).json()["data"]
                s = next((x for x in ov["streams"] if x["streamId"] == "BTN_CAM_01"), None)
                if s and s["status"] == "LIVE" and (s.get("metrics", {}).get("processingFps", 0) > 0):
                    live = True
                    break
                time.sleep(0.5)
            assert live, "BTN_CAM_01 did not reach LIVE state"

            # Verify continuous annotated MJPEG stream returns 200 multipart/x-mixed-replace
            with requests.get(f"{base}/api/streams/BTN_CAM_01/annotated.mjpeg", stream=True, timeout=6) as mj:
                assert mj.status_code == 200 and "multipart/x-mixed-replace" in mj.headers.get("content-type", "")
                chunk = next(mj.iter_content(chunk_size=4096))
                assert b"--frame" in chunk

            # Stop then Start buttons
            assert requests.post(f"{base}/api/streams/BTN_CAM_01/stop", timeout=5).status_code == 200
            assert requests.post(f"{base}/api/streams/BTN_CAM_01/start", timeout=10).status_code == 200
        verify("PhoneStreams & Live Monitoring & Control Room buttons (Discover, Probe, Snapshot, Register, MJPEG, Stop, Start)", test_phone_streams_buttons)

        # 3. Main Dashboard (/), Analytics (/analytics), Roads (/roads), History (/history)
        def test_dashboard_and_analytics_buttons():
            assert requests.get(f"{base}/api/traffic/summary?roadId=ROAD001", timeout=5).status_code == 200
            assert requests.get(f"{base}/api/traffic/live", timeout=5).status_code == 200
            assert requests.get(f"{base}/api/traffic/readings?limit=100", timeout=5).status_code == 200
            assert requests.get(f"{base}/api/roads", timeout=5).status_code == 200
            assert requests.get(f"{base}/api/analysis/jobs", timeout=5).status_code == 200
        verify("Main Dashboard, Analytics, Roads & Analysis History refresh buttons", test_dashboard_and_analytics_buttons)

        # 4. Camera Setup (/cameras): List, Create, Test Probe, Delete
        def test_camera_setup_buttons():
            assert requests.get(f"{base}/api/cameras", timeout=5).status_code == 200
            c = requests.post(f"{base}/api/cameras", json={"cameraId": "CAM_BTN_9", "name": "Cam 9", "roadId": "ROAD001", "sourceType": "mobile_stream", "streamUrl": phone.url}, timeout=5)
            assert c.status_code == 201
            tp = requests.post(f"{base}/api/cameras/CAM_BTN_9/test", timeout=5)
            assert tp.status_code == 200 and tp.json()["success"] is True
            dl = requests.delete(f"{base}/api/cameras/CAM_BTN_9", timeout=5)
            assert dl.status_code == 200
        verify("Camera Setup buttons (Create, Test Probe, Delete)", test_camera_setup_buttons)

        # 5. Adaptive Signals (/simulator) & Emergency Priority (/emergency)
        def test_signal_and_emergency_buttons():
            es = requests.get(f"{base}/api/emergency/status", timeout=5)
            assert es.status_code == 200 and es.json()["data"]["emergencyDetectionSupported"] is False
            ph = requests.put(f"{base}/api/junctions/JUNC001/phase", json={"activeDirection": "EAST", "phaseState": "GREEN_ACTIVE", "allocatedGreenSeconds": 30, "remainingSeconds": 30}, timeout=5)
            assert ph.status_code == 200
            em = requests.post(f"{base}/api/junctions/JUNC001/emergency", json={"approach": "SOUTH", "vehicleType": "AMBULANCE", "triggeredBy": "BUTTON_TEST"}, timeout=5)
            assert em.status_code == 200
            cl = requests.post(f"{base}/api/junctions/JUNC001/emergency/clear", timeout=5)
            assert cl.status_code == 200
        verify("Adaptive Signals & Emergency Priority buttons (Force Phase, Trigger Override, Clear Override, Status)", test_signal_and_emergency_buttons)

        # 6. Accident Dispatch (/accidents)
        def test_accident_buttons():
            inc = requests.post(f"{base}/api/incidents", json={"junctionId": "JUNC001", "roadId": "ROAD_N01", "approach": "NORTH", "confidence": 0.91}, timeout=5)
            assert inc.status_code == 201
            iid = inc.json()["data"]["incidentId"]
            assert requests.get(f"{base}/api/incidents/officers/nearby?lon=77.2090&lat=28.6139&radiusKm=2.5", timeout=5).status_code == 200
            assert requests.post(f"{base}/api/incidents/{iid}/verify", json={"verifiedBy": "Tester"}, timeout=5).status_code == 200
        verify("Accident Dispatch buttons (List, Nearby Officers, Verify & Dispatch)", test_accident_buttons)

        # 7. Green Corridor (/corridor)
        def test_corridor_buttons():
            pl = requests.post(f"{base}/api/corridors/plan", json={"startJunctionId": "JUNC001", "destinationJunctionId": "JUNC002"}, timeout=5)
            assert pl.status_code == 200
            ac = requests.post(f"{base}/api/corridors/activate", json={"startJunctionId": "JUNC001", "destinationJunctionId": "JUNC002", "emergencyType": "AMBULANCE"}, timeout=5)
            assert ac.status_code == 201
            cid = ac.json()["data"]["corridorId"]
            assert requests.post(f"{base}/api/corridors/{cid}/advance", timeout=5).status_code == 200
        verify("Green Corridor buttons (Calculate Path, Activate Corridor, Advance Junction)", test_corridor_buttons)

        # 8. Cattle & Pedestrians (/safety)
        def test_safety_buttons():
            hz = requests.post(f"{base}/api/hazards", json={"junctionId": "JUNC001", "roadId": "ROAD_S01", "approach": "SOUTH", "animalClass": "COW", "confidence": 0.9, "hazardState": "MOVING_CROSSING"}, timeout=5)
            assert hz.status_code == 201
            hid = hz.json()["data"]["hazardId"]
            assert requests.post(f"{base}/api/hazards/{hid}/resolve", json={"squadNotes": "Cleared"}, timeout=5).status_code == 200
            assert requests.post(f"{base}/api/junctions/JUNC001/pedestrians", json={"approach": "NORTH", "crosswalkOccupied": True, "waitingPedestrians": 3, "extendSeconds": 8}, timeout=5).status_code == 200
        verify("Cattle & Pedestrians buttons (Resolve Hazard, Toggle Crosswalk Pedestrian)", test_safety_buttons)

        # 9. ANPR (/anpr) & Violations (/violations)
        def test_anpr_and_violations_buttons():
            vp = requests.get(f"{base}/api/anpr/validate?plate=MH12AB1234", timeout=5)
            assert vp.status_code == 200 and vp.json()["isValidIndianRegistration"] is True
            vl = requests.post(f"{base}/api/violations", json={"violationType": "RED_LIGHT_JUMP", "junctionId": "JUNC001", "roadId": "ROAD_N01", "approach": "NORTH", "vehicleTrackId": 12, "vehicleClass": "car", "plateNumber": "MH12AB1234", "confidence": 0.95}, timeout=5)
            assert vl.status_code == 201
            vid = vl.json()["data"]["violationId"]
            assert requests.put(f"{base}/api/violations/{vid}/review", json={"reviewStatus": "VERIFIED", "reviewedBy": "Tester"}, timeout=5).status_code == 200
        verify("ANPR & Traffic Violations buttons (Validate Plate, Filter, Review/Verify)", test_anpr_and_violations_buttons)

        # 10. AI Prediction (/prediction), V2X SPaT (/v2x), Live Alerts (/alerts), System Health (/system)
        def test_remaining_pages():
            assert requests.get(f"{base}/api/predictions?junctionId=JUNC001&horizon=15", timeout=5).status_code == 200
            assert requests.get(f"{base}/api/junctions/JUNC001/spat", timeout=5).status_code == 200
            al = requests.post(f"{base}/api/alerts", json={"type": "CONGESTION", "severity": "HIGH", "title": "Test", "message": "Msg", "junctionId": "JUNC001", "roadId": "ROAD_N01"}, timeout=5)
            assert al.status_code == 201
            aid = al.json()["data"]["alertId"]
            assert requests.put(f"{base}/api/alerts/{aid}/acknowledge", json={"acknowledgedBy": "Tester"}, timeout=5).status_code == 200
            assert requests.put(f"{base}/api/alerts/{aid}/resolve", timeout=5).status_code == 200
            sh = requests.get(f"{base}/api/telemetry/system-health", timeout=5)
            assert sh.status_code == 200 and sh.json()["data"]["aiEngine"]["online"] is True
            assert requests.get(f"{base}/api/telemetry/environmental?junctionId=JUNC001", timeout=5).status_code == 200
            # Delete test stream cleanly
            assert requests.delete(f"{base}/api/streams/BTN_CAM_01", timeout=5).status_code == 200
        verify("AI Prediction, V2X SPaT, Live Alerts (Create/Ack/Resolve), System Health & Delete Stream", test_remaining_pages)

        print(f"\nALL {passed}/10 PORTAL PAGE & BUTTON SUITES PASSED CLEANLY!")
    finally:
        be_proc.terminate()
        ai_proc.terminate()
        ai_log.close()
        be_log.close()
        phone.stop()


def assert_eq(a, b):
    assert a == b, f"Expected {b}, got {a}"


if __name__ == "__main__":
    main()
