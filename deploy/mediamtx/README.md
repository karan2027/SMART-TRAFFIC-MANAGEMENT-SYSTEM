# MediaMTX Online Multi-Phone Streaming Guide (Mode B: PUSH)

Use this setup when your Android phones are on **mobile data (4G/5G)** or different Wi-Fi networks and need to stream live video to your AITMS server online.

If your phones and laptop/server are on the **same Wi-Fi or mobile hotspot**, you do **not** need MediaMTX — you can use **Mode A (PULL)** directly with **IP Webcam** (`http://<phone-ip>:8080/video`) or **DroidCam** (`http://<phone-ip>:4747/video`).

---

## 1. Change Default Stream Keys First

Open `mediamtx.yml` and replace:
- `CHANGE_ME_STREAM_KEY` (the password/stream key your phones use to publish)
- `CHANGE_ME_READ_KEY` (the password the AI engine uses if running remotely)

Never commit real stream keys to Git.

---

## 2. Option A: Local Testing (Same Machine / LAN)

1. Download MediaMTX (`mediamtx` binary) from https://github.com/bluenviron/mediamtx/releases for Windows or Linux.
2. Start MediaMTX with this config:
   ```bash
   ./mediamtx deploy/mediamtx/mediamtx.yml
   ```
3. Test pushing a sample video using `ffmpeg`:
   ```bash
   ffmpeg -re -stream_loop -1 -i data/videos/traffic_road_01.mp4 -c copy -f rtsp rtsp://stms_phone:CHANGE_ME_STREAM_KEY@127.0.0.1:8554/road1
   ```
   Or via RTMP:
   ```bash
   ffmpeg -re -stream_loop -1 -i data/videos/traffic_road_01.mp4 -c:v libx264 -preset veryfast -f flv "rtmp://127.0.0.1:1935/road1?user=stms_phone&pass=CHANGE_ME_STREAM_KEY"
   ```
4. Register the stream in **Phone Streams** using:
   - Protocol: `rtmp_mediamtx`
   - Pull URL for AI engine: `rtsp://127.0.0.1:8554/road1`

---

## 3. Option B: VPS / Cloud Deployment (Mobile Data Phones)

1. Copy `deploy/mediamtx/mediamtx.yml` to your Linux VPS (Ubuntu/Debian).
2. Download the Linux `mediamtx` binary and run `./mediamtx mediamtx.yml` (or run via systemd / Docker `bluenviron/mediamtx`).
3. **Firewall / Ports (choose ONE approach):**
   - **Direct Ports:** Open TCP `1935` (RTMP ingest from phones) and `8554` (RTSP pull to AI engine; restrict `8554` to your AI engine server IP if possible).
   - **Zero-Port-Forwarding Alternative (Recommended for Home Laptops):**
     - **Tailscale:** Install Tailscale on your laptop/server and on each phone (or VPS). Use the Tailscale IP (`100.x.y.z`) without exposing ports to the public internet.
     - **Cloudflare Tunnel (`cloudflared`):** Tunnel TCP traffic (`1935` / `8554`) through Cloudflare Access so you do not open router ports on your home Wi-Fi.

---

## 4. Phone App Settings (Larix Broadcaster)

1. Install **Larix Broadcaster** on each Android phone.
2. Go to **Settings -> Connections -> New connection**:
   - **Name:** `Road 1` (or `North Approach`)
   - **URL:** `rtmp://<server-ip>:1935/road1` (use `/road2`, `/road3`, etc. for each additional phone)
   - **Mode:** Video only (audio off saves bandwidth)
   - **Login / Username:** `stms_phone`
   - **Password:** `<your stream key>`
3. Go to **Settings -> Video**: set resolution to **1280x720 (720p)** and **15 FPS** (or 10 FPS on weak mobile data), H.264, bitrate 1000–1500 kbps.
4. In AITMS **Phone Streams**, add the stream with:
   - Protocol: `rtmp_mediamtx`
   - URL: `rtsp://<server-ip>:8554/road1` (plus read username `stms_engine` and read key if AI engine is remote).
