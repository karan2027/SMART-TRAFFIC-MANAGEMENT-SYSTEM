import os
import sys
import time
import asyncio
import argparse
import logging
from typing import Optional, Dict, List, Any
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
import uvicorn
import requests

from video.processor import VideoProcessor
from video.multi_stream_manager import MultiStreamManager
from video.mobile_stream_ingest import (
    probe_stream_availability,
    grab_snapshot_jpeg,
    discover_tailscale_peers,
    discover_ip_webcam_endpoints
)

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s'
)
logger = logging.getLogger("TrafficAIEngine")

processor: Optional[VideoProcessor] = None
multi_stream_manager: Optional[MultiStreamManager] = None
dynamic_stream_manager: Optional[MultiStreamManager] = None


def get_dynamic_manager() -> MultiStreamManager:
    global dynamic_stream_manager, processor
    if dynamic_stream_manager is None:
        config_file = os.getenv("CONFIG_PATH", "config/config.yaml")
        det = processor.detector if processor is not None else None
        dynamic_stream_manager = MultiStreamManager(
            stream_sources=None,
            config_path=config_file,
            sync_with_backend=False,
            detector=det
        )
    return dynamic_stream_manager

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    global processor
    logger.info("Initializing VideoProcessor & loading YOLO model...")
    config_file = os.getenv("CONFIG_PATH", "config/config.yaml")
    processor = VideoProcessor(config_path=config_file)
    get_dynamic_manager()
    logger.info("AI Engine initialized and ready.")
    yield
    global multi_stream_manager, dynamic_stream_manager
    if multi_stream_manager:
        logger.info("Shutting down MultiStreamManager...")
        multi_stream_manager.stop()
    if dynamic_stream_manager:
        logger.info("Shutting down Dynamic MultiStreamManager...")
        dynamic_stream_manager.stop()

app = FastAPI(
    title="Intelligent Traffic Management - Python AI Engine",
    version="2.0.0",
    description="Computer Vision service for single-road video analysis & Stage 2 multi-stream 4-way adaptive signal control.",
    lifespan=lifespan
)

class AnalyzeRequest(BaseModel):
    videoPath: str
    cameraId: str = "CAM001"
    roadId: str = "ROAD001"
    jobId: str = None
    callbackUrl: str = None

class JunctionStartRequest(BaseModel):
    junctionId: str = "JUNC001"
    north: str = "data/videos/traffic_road_01.mp4"
    south: str = "data/videos/v3.mp4"
    east: str = "data/videos/tv2.mp4"
    west: str = "data/videos/v4.mp4"
    backendUrl: str = "http://localhost:5000"
    syncWithBackend: bool = True

class JunctionEmergencyRequest(BaseModel):
    approach: str = "NORTH"
    vehicleType: str = "AMBULANCE"

class SimulateEmergencyRequest(BaseModel):
    approach: str = "SOUTH"
    vehicleType: str = "AMBULANCE"
    duration: float = 30.0

@app.get("/health")
def health_check():
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    return {
        "status": "ok",
        "service": "traffic-ai-engine",
        "modelLoaded": processor is not None,
        "device": device,
        "version": "2.0.0",
        "stage2MultiStreamActive": multi_stream_manager is not None and multi_stream_manager.running
    }

# ==========================================
# STAGE 1: SINGLE-ROAD VIDEO ANALYSIS
# ==========================================
def run_analysis_task(req: AnalyzeRequest):
    try:
        logger.info(f"Starting background processing for video: {req.videoPath}")
        
        def progress_update(pct, stage="", frame=0, total=0):
            logger.info(f"Job {req.jobId} Progress: {pct}% ({stage}) Frame {frame}/{total}")
            if req.callbackUrl and req.jobId:
                try:
                    requests.post(f"{req.callbackUrl}/progress", json={"jobId": req.jobId, "progress": pct, "stage": stage, "frame": frame, "total": total}, timeout=2)
                except Exception as e:
                    pass

        summary = processor.process(
            video_path=req.videoPath,
            camera_id=req.cameraId,
            road_id=req.roadId,
            progress_callback=progress_update
        )

        if req.callbackUrl and req.jobId:
            try:
                requests.post(f"{req.callbackUrl}/complete", json={"jobId": req.jobId, "result": summary}, timeout=5)
            except Exception as e:
                logger.error(f"Failed to post completion callback to backend: {e}")

    except Exception as e:
        logger.error(f"Error processing video {req.videoPath}: {e}", exc_info=True)
        if req.callbackUrl and req.jobId:
            try:
                requests.post(f"{req.callbackUrl}/fail", json={"jobId": req.jobId, "error": str(e)}, timeout=5)
            except Exception:
                pass

@app.post("/analyze")
def analyze_video(req: AnalyzeRequest, background_tasks: BackgroundTasks):
    if not os.path.exists(req.videoPath):
        raise HTTPException(status_code=404, detail=f"Video file not found at path: {req.videoPath}")

    background_tasks.add_task(run_analysis_task, req)
    return {
        "success": True,
        "message": "Analysis job queued successfully",
        "jobId": req.jobId,
        "videoPath": req.videoPath
    }

@app.post("/analyze-sync")
def analyze_video_sync(req: AnalyzeRequest):
    if not os.path.exists(req.videoPath):
        raise HTTPException(status_code=404, detail=f"Video file not found at path: {req.videoPath}")

    def sync_progress(pct, stage="", frame=0, total=0):
        logger.info(f"Sync Job Progress: {pct}% ({stage}) Frame {frame}/{total}")
        if req.callbackUrl and req.jobId:
            try:
                requests.post(f"{req.callbackUrl}/progress", json={"jobId": req.jobId, "progress": pct, "stage": stage, "frame": frame, "total": total}, timeout=2)
            except Exception:
                pass

    summary = processor.process(video_path=req.videoPath, camera_id=req.cameraId, road_id=req.roadId, progress_callback=sync_progress)
    return {"success": True, "data": summary}

# ==========================================
# STAGE 2: 4-WAY MULTI-STREAM & ADAPTIVE CONTROL
# ==========================================
@app.post("/junction/start")
def start_junction_simulation(req: JunctionStartRequest):
    global multi_stream_manager
    if multi_stream_manager and multi_stream_manager.running:
        multi_stream_manager.stop()

    streams = {
        "NORTH": req.north,
        "SOUTH": req.south,
        "EAST": req.east,
        "WEST": req.west
    }

    config_file = os.getenv("CONFIG_PATH", "config/config.yaml")
    multi_stream_manager = MultiStreamManager(
        stream_sources=streams,
        junction_id=req.junctionId,
        config_path=config_file,
        backend_api_url=req.backendUrl,
        sync_with_backend=req.syncWithBackend
    )
    multi_stream_manager.start()

    return {
        "success": True,
        "message": f"4-Way Multi-Stream Processing started for junction {req.junctionId}",
        "junctionId": req.junctionId,
        "streams": streams,
        "syncWithBackend": req.syncWithBackend
    }

@app.get("/junction/status")
def get_junction_status():
    global multi_stream_manager
    if not multi_stream_manager:
        raise HTTPException(status_code=400, detail="MultiStreamManager is not active. Call /junction/start first.")

    return {
        "success": True,
        "data": multi_stream_manager.get_telemetry_snapshot()
    }

@app.post("/junction/emergency")
def trigger_junction_emergency(req: JunctionEmergencyRequest):
    global multi_stream_manager
    if not multi_stream_manager:
        raise HTTPException(status_code=400, detail="MultiStreamManager is not active.")

    res = multi_stream_manager.trigger_emergency(req.approach, req.vehicleType)
    return {
        "success": True,
        "message": f"Emergency green corridor activated on {req.approach} for {req.vehicleType}",
        "data": res
    }

@app.post("/junction/emergency/clear")
def clear_junction_emergency():
    global multi_stream_manager
    if not multi_stream_manager:
        raise HTTPException(status_code=400, detail="MultiStreamManager is not active.")

    res = multi_stream_manager.clear_emergency()
    return {
        "success": True,
        "message": "Emergency override cleared. Adaptive signal control restored.",
        "data": res
    }

@app.post("/junction/simulate-emergency")
def simulate_emergency_injection(req: SimulateEmergencyRequest):
    global multi_stream_manager
    if not multi_stream_manager:
        raise HTTPException(status_code=400, detail="MultiStreamManager is not active.")
    multi_stream_manager.set_simulated_emergency(req.approach, req.vehicleType, req.duration)
    return {
        "success": True,
        "message": f"Simulated {req.vehicleType} injected on {req.approach} approach for {req.duration}s."
    }

@app.post("/junction/simulate-emergency/clear")
def clear_simulated_emergency():
    global multi_stream_manager
    if not multi_stream_manager:
        raise HTTPException(status_code=400, detail="MultiStreamManager is not active.")
    multi_stream_manager.clear_simulated_emergency()
    return {
        "success": True,
        "message": "Simulated emergency injections cleared."
    }

@app.post("/junction/stop")
def stop_junction_simulation():
    global multi_stream_manager
    if multi_stream_manager and multi_stream_manager.running:
        multi_stream_manager.stop()
        multi_stream_manager = None
        return {"success": True, "message": "MultiStreamManager stopped successfully."}
    return {"success": True, "message": "No active MultiStreamManager was running."}


# ==========================================
# PART 5: DYNAMIC MULTI-PHONE STREAMING & SIGNAL DECISION
# ==========================================
class StreamRegisterRequest(BaseModel):
    streamId: Optional[str] = None
    name: str
    url: str
    protocol: str = "mjpeg"
    roadName: Optional[str] = None
    roadId: Optional[str] = None
    junctionId: Optional[str] = None
    approach: Optional[str] = None
    laneCount: int = 2
    countingLine: Optional[Dict[str, Any]] = None
    stopLine: Optional[Dict[str, Any]] = None
    roi: Optional[List[List[float]]] = None
    calibration: Optional[Dict[str, Any]] = None
    signalLightRoi: Optional[Dict[str, float]] = None
    username: Optional[str] = None
    password: Optional[str] = None
    autoStart: bool = False


class StreamProbeRequest(BaseModel):
    url: str
    username: Optional[str] = None
    password: Optional[str] = None
    timeoutSeconds: float = 4.0


@app.post("/streams/probe")
def probe_stream_endpoint(req: StreamProbeRequest):
    if not req.url.startswith(("http://", "https://", "rtsp://", "rtsps://", "rtmp://")) and not os.path.exists(req.url):
        raise HTTPException(status_code=400, detail="Unsupported stream URL protocol")
    res = probe_stream_availability(
        req.url,
        timeout_seconds=req.timeoutSeconds,
        username=req.username,
        password=req.password
    )
    return {"success": res["is_reachable"], "data": res}


@app.post("/streams/probe-snapshot.jpg")
def probe_stream_snapshot(req: StreamProbeRequest):
    if not req.url.startswith(("http://", "https://", "rtsp://", "rtsps://", "rtmp://")) and not os.path.exists(req.url):
        raise HTTPException(status_code=400, detail="Unsupported stream URL protocol")
    res = grab_snapshot_jpeg(
        req.url,
        timeout_seconds=req.timeoutSeconds,
        username=req.username,
        password=req.password
    )
    if not res["success"] or not res["jpeg_bytes"]:
        raise HTTPException(status_code=502, detail=res.get("error") or "Failed to grab frame from stream")
    return Response(content=res["jpeg_bytes"], media_type="image/jpeg")


@app.post("/streams")
def register_stream(req: StreamRegisterRequest):
    mgr = get_dynamic_manager()
    info = mgr.add_stream(req.model_dump(), auto_start=req.autoStart)
    return {"success": True, "data": info}


@app.get("/streams")
def list_streams():
    mgr = get_dynamic_manager()
    streams = mgr.list_streams()
    return {"success": True, "count": len(streams), "data": streams}


@app.delete("/streams/{stream_id}")
def delete_stream(stream_id: str):
    mgr = get_dynamic_manager()
    removed = mgr.remove_stream(stream_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"Stream {stream_id} not found")
    return {"success": True, "message": f"Stream {stream_id} removed"}


@app.post("/streams/{stream_id}/start")
def start_stream_endpoint(stream_id: str):
    mgr = get_dynamic_manager()
    try:
        info = mgr.start_stream(stream_id)
        return {"success": True, "data": info}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Stream {stream_id} not found")


@app.post("/streams/{stream_id}/stop")
def stop_stream_endpoint(stream_id: str):
    mgr = get_dynamic_manager()
    try:
        info = mgr.stop_stream(stream_id)
        return {"success": True, "data": info}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Stream {stream_id} not found")


@app.get("/streams/{stream_id}/status")
def get_stream_status_endpoint(stream_id: str):
    mgr = get_dynamic_manager()
    try:
        return {"success": True, "data": mgr.get_stream_status(stream_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Stream {stream_id} not found")


@app.get("/streams/{stream_id}/snapshot.jpg")
def get_stream_snapshot_endpoint(stream_id: str):
    mgr = get_dynamic_manager()
    jpeg = mgr.get_snapshot_jpeg(stream_id)
    if not jpeg:
        raise HTTPException(status_code=503, detail=f"No snapshot available for stream {stream_id}")
    return Response(content=jpeg, media_type="image/jpeg")


@app.get("/streams/{stream_id}/annotated.mjpeg")
async def stream_annotated_mjpeg(stream_id: str):
    mgr = get_dynamic_manager()
    if stream_id not in mgr.streams:
        raise HTTPException(status_code=404, detail=f"Stream {stream_id} not found")

    async def frame_generator():
        last_sent = None
        last_send_ts = 0.0
        loop = asyncio.get_running_loop()
        while stream_id in mgr.streams:
            jpeg = mgr.get_annotated_jpeg(stream_id)
            now_t = loop.time()
            if jpeg and (jpeg is not last_sent or (now_t - last_send_ts) >= 1.5):
                last_sent = jpeg
                last_send_ts = now_t
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" +
                    jpeg + b"\r\n"
                )
            await asyncio.sleep(0.05)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame"
    )


@app.get("/junctions/{junction_id}/decision")
def get_junction_decision_endpoint(junction_id: str):
    mgr = get_dynamic_manager()
    dec = mgr.get_junction_decision(junction_id)
    if not dec:
        raise HTTPException(status_code=404, detail=f"No active streams/decision for junction {junction_id}")
    return {"success": True, "data": dec}


@app.get("/live/overview")
def get_ai_live_overview():
    mgr = get_dynamic_manager()
    return {"success": True, "data": mgr.get_live_overview()}


class IpWebcamDiscoverRequest(BaseModel):
    host: str
    port: int = 8080
    username: Optional[str] = None
    password: Optional[str] = None
    timeoutSeconds: float = 2.5


@app.get("/streams/discover-tailscale")
def discover_tailscale_endpoint():
    return {"success": True, "data": discover_tailscale_peers()}


@app.post("/streams/discover-ipwebcam")
def discover_ipwebcam_endpoint(req: IpWebcamDiscoverRequest):
    try:
        data = discover_ip_webcam_endpoints(
            host=req.host,
            port=req.port,
            username=req.username,
            password=req.password,
            timeout_seconds=req.timeoutSeconds
        )
        return {"success": data["reachable"], "data": data}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.get("/model/capabilities")
def get_model_capabilities_endpoint():
    mgr = get_dynamic_manager()
    return {"success": True, "data": mgr.detector.get_capabilities()}


@app.get("/system/hardware")
def get_system_hardware_endpoint():
    import platform
    import torch
    import psutil
    return {
        "success": True,
        "data": {
            "os": platform.platform(),
            "cpuCores": os.cpu_count(),
            "ramTotalGb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
            "ramUsedPercent": psutil.virtual_memory().percent,
            "cudaAvailable": torch.cuda.is_available(),
            "gpuName": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
        }
    }

# ==========================================
# CLI ENTRYPOINT
# ==========================================
def main_cli():
    parser = argparse.ArgumentParser(description="Intelligent Traffic Management AI Engine CLI")
    parser.add_argument("--video", type=str, required=False, default=None, help="Path to input CCTV traffic video (.mp4, .avi, .mov)")
    parser.add_argument("--camera", type=str, default="CAM001", help="Camera ID")
    parser.add_argument("--road", type=str, default="ROAD001", help="Road ID")
    parser.add_argument("--config", type=str, default="config/config.yaml", help="Path to YAML config file")
    parser.add_argument("--server", action="store_true", help="Launch FastAPI HTTP server")
    parser.add_argument("--port", type=int, default=8000, help="Server port (default 8000)")

    # Stage 2 4-way junction options
    parser.add_argument("--junction", type=str, default=None, help="Run 4-way multi-stream junction CLI (e.g. JUNC001)")
    parser.add_argument("--north", type=str, default="data/videos/traffic_road_01.mp4")
    parser.add_argument("--south", type=str, default="data/videos/v3.mp4")
    parser.add_argument("--east", type=str, default="data/videos/tv2.mp4")
    parser.add_argument("--west", type=str, default="data/videos/v4.mp4")
    parser.add_argument("--duration", type=int, default=15, help="Simulation duration in seconds for CLI mode")

    args = parser.parse_args()

    if args.server:
        os.environ["CONFIG_PATH"] = args.config
        logger.info(f"Starting FastAPI AI Service on http://0.0.0.0:{args.port}")
        uvicorn.run(app, host="0.0.0.0", port=args.port)
    elif args.junction:
        # Run 4-way multi-stream in CLI mode
        logger.info(f"Starting 4-Way Multi-Stream AI Analysis on Junction {args.junction}...")
        streams = {
            "NORTH": args.north,
            "SOUTH": args.south,
            "EAST": args.east,
            "WEST": args.west
        }
        manager = MultiStreamManager(
            stream_sources=streams,
            junction_id=args.junction,
            config_path=args.config,
            sync_with_backend=False
        )
        manager.start()

        import time
        start_t = time.time()
        try:
            while time.time() - start_t < args.duration:
                time.sleep(2.0)
                snapshot = manager.get_telemetry_snapshot()
                sig = snapshot["signalControl"]
                webster = snapshot["websterCalculations"]
                print("\n" + "-"*55)
                print(f"[JUNCTION {args.junction}] ACTIVE: {sig['activeDirection']} ({sig['phaseState']}) | Remaining: {sig['remainingSeconds']}s")
                print(f"Signal States : North={sig['signalStates']['NORTH']}, South={sig['signalStates']['SOUTH']}, East={sig['signalStates']['EAST']}, West={sig['signalStates']['WEST']}")
                print(f"Queue Counts  : North={webster['queueCounts']['NORTH']}, South={webster['queueCounts']['SOUTH']}, East={webster['queueCounts']['EAST']}, West={webster['queueCounts']['WEST']}")
                print(f"Alloc Green (s): {webster['allocatedGreenSeconds']}")
                print(f"Webster Optimal Cycle: {webster['optimalCycleSeconds']}s (Total Saturation Y: {webster['totalSaturationRatio']})")
                print("-" * 55)
        finally:
            manager.stop()
            print("\n4-Way Junction Simulation Completed.")
    else:
        if not args.video:
            parser.error("Must provide --video for single-road analysis, --junction for 4-way analysis, or --server to start API.")
        vp = VideoProcessor(config_path=args.config)
        logger.info(f"Running traffic analysis on video: {args.video}")

        import json
        def cli_progress(pct, stage="", frame=0, total=0):
            print(f"PROGRESS:{json.dumps({'progress': pct, 'stage': stage, 'frame': frame, 'total': total})}", flush=True)

        summary = vp.process(video_path=args.video, camera_id=args.camera, road_id=args.road, progress_callback=cli_progress)
        print("\n" + "="*50)
        print("TRAFFIC ANALYSIS SUMMARY")
        print("="*50)
        print(f"Total Vehicles Counted : {summary['vehicles']['total']}")
        print(f"Vehicle Breakdown      : Cars={summary['vehicles']['cars']}, Motorcycles={summary['vehicles']['motorcycles']}, Buses={summary['vehicles']['buses']}, Trucks={summary['vehicles']['trucks']}")
        print(f"Average Speed          : {summary['traffic']['averageSpeedKmh']} km/h")
        print(f"Traffic Flow Rate      : {summary['traffic']['averageFlowVehiclesPerHour']} veh/hr")
        print(f"Traffic Density Level  : {summary['traffic']['densityLevel']}")
        print(f"Congestion Level       : {summary['traffic']['congestionLevel']}")
        print(f"Processed Video Output : {summary['outputs']['processedVideoPath']}")
        print("="*50 + "\n")

if __name__ == "__main__":
    if len(sys.argv) > 1 and any(arg in sys.argv for arg in ["--server", "--video", "--junction"]):
        main_cli()
    else:
        uvicorn.run(app, host="0.0.0.0", port=8000)
