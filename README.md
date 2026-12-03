# Heart Rate Webhook API (`hr-hcwebhook-api`)

A lightweight, self-hosted FastAPI + SQLite backend and web dashboard built for [Health Connect Webhook](https://github.com/mcnaveen/health-connect-webhook/) to receive, store, and analyze heart rate readings with accurate custom sleep-window Resting Heart Rate (RHR) calculations.

Designed for personal low-memory servers (**tested on 1 GB and 2 GB RAM VPS instances**), capable of ingesting **100,000+ (1 lakh+) heart rate records** per request using `orjson`, gzip decompression, and chunked background SQLite WAL inserts.

Repository: [https://github.com/mskian/hr-hcwebhook-api](https://github.com/mskian/hr-hcwebhook-api)

---

## Features

- **Built for Health Connect Webhook:** Accepts `heart_rate`, `data`, `records`, or `samples` arrays (plain JSON or `gzip`-compressed) from [Health Connect Webhook](https://github.com/mcnaveen/health-connect-webhook/).
- **High-Throughput Batch Ingestion:** Handles up to **150,000 records / 64 MB** per webhook call by default (configurable up to 500,000 records / 128 MB) via asynchronous background tasks and 5,000-row SQLite chunks with SHA-256 deduplication.
- **Custom 12-Hour IST Sleep-Window RHR Engine:** Computes Resting Heart Rate using 1-minute median bucketing, sleep-onset/wake edge trimming, 5-minute rolling median smoothing, IQR outlier rejection, P10–P25 resting plateau extraction, and recency-weighted multi-session averaging. Supports both overnight (`10:45 PM`–`06:00 AM`) and late/daytime (`01:30 AM`–`09:15 AM`) sleep schedules.
- **Strict 12-Hour AM/PM IST Formatting:** All API responses, sleep window query parameters, and web dashboard timestamps use 12-hour AM/PM `Asia/Kolkata` (IST) formatting.
- **Server-Side Paginated History:** `/api/history` calculates exact hour-window totals, averages, min/max, and 5-zone counts directly in SQLite and serves paginated slices (`page`, `page_size`, `zone`, `sort`) smoothly across 100k+ records.
- **Built-In Private Web Dashboard:** Responsive light dashboard at `/` with live BPM, RHR ring, custom 12-hour sleep pickers (persisted in `localStorage`), sparkline, and recent 20-reading history.
- **Privacy & Security Hardened:** Constant-time API key checks (`hmac.compare_digest`), salted IP hashing in audit logs, sliding-window rate limiting, strict CSP/security headers, automatic retention purging, and `0700`/`0600` database permissions.

---

## Requirements

- **OS:** Linux (tested on Ubuntu/Debian VPS with **1 GB and 2 GB RAM**)
- **Python:** 3.10 or newer
- **SQLite:** 3.35+ (bundled with Python `sqlite3`, WAL mode enabled automatically)
- **Client App:** [Health Connect Webhook](https://github.com/mcnaveen/health-connect-webhook/) on Android (or any HTTP client sending `POST /webhook`)

---

## Installed Pip Packages

All runtime and production server dependencies are listed in `requirements.txt`:

| Package | Purpose |
| :--- | :--- |
| `fastapi` | Web API framework, request validation, and static file serving |
| `uvicorn[standard]` | High-performance ASGI server (`httptools`, `uvloop`, `websockets`) |
| `gunicorn` | WSGI/ASGI process manager for production supervision (`UvicornWorker`) |
| `orjson` | Fast, low-memory JSON parser for 100k+ record webhook payloads |
| `python-dotenv` | Loads environment configuration from `.env` |

---

## Setup & Installation

### 1. Clone the repository

```bash
git clone [https://github.com/mskian/hr-hcwebhook-api.git](https://github.com/mskian/hr-hcwebhook-api.git)
cd hr-hcwebhook-api
```

### 2. Create a virtual environment and install packages

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy `.env.example` to `.env` and lock down file permissions:

```bash
cp .env.example .env
chmod 600 .env
```

Generate independent 64-character hex secrets for each key:

```bash
openssl rand -hex 32
```

Edit `.env` and set at minimum `WEBHOOK_API_KEY` (32+ characters required) and `IP_HASH_SALT`. Set `DASHBOARD_API_KEY` and `ADMIN_API_KEY` if the dashboard or API is publicly reachable.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `HOST` | `127.0.0.1` (`.env.example`) / `0.0.0.0` (`main.py`) | Bind interface |
| `PORT` | `8085` | TCP listening port |
| `DATABASE_PATH` | `./data/heart_rate.db` | SQLite database file path |
| `WEBHOOK_API_KEY` | *(required, >= 32 chars)* | `X-API-Key` secret for `POST /webhook` |
| `DASHBOARD_API_KEY` | *(optional, >= 32 chars)* | Protects `/` and `/api/*` via `X-API-Key` or `dashboard_key` cookie |
| `ADMIN_API_KEY` | *(optional, >= 32 chars)* | Protects `POST /admin/purge` (falls back to `WEBHOOK_API_KEY`) |
| `IP_HASH_SALT` | *(random per boot if empty)* | Salt for hashing client IPs in `webhook_events` |
| `MAX_BODY_BYTES` | `67108864` (64 MB) | Max `POST` body size (up to 128 MB) |
| `MAX_RECORDS_PER_REQUEST` | `150000` | Max records per webhook payload (up to 500,000) |
| `RATE_LIMIT_REQUESTS` | `120` | Max requests per IP per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding rate-limit window in seconds |
| `RETENTION_DAYS` | `3` | Auto-purge records older than N days (`0` disables auto-purge) |
| `PURGE_INTERVAL_SECONDS` | `3600` | Background purge check interval |
| `DEFAULT_SLEEP_START` | `10:45 PM` | Default 12-hour IST sleep start time |
| `DEFAULT_SLEEP_END` | `06:00 AM` | Default 12-hour IST wake end time |
| `TRUST_PROXY` | `0` | Set `1` behind Nginx/Caddy/Cloudflare Tunnel |
| `TRUSTED_PROXY_IPS` | `127.0.0.1` | Comma-separated proxy IPs trusted for `X-Forwarded-For` |
| `ALLOWED_HOSTS` | `*` | Allowed `Host` headers (lock down to your domain in production) |
| `FORCE_HTTPS_HEADERS` | `0` | Set `1` after TLS is enabled to send HSTS |

---

## How to Run

The app must run with **1 worker (`workers=1`)** so SQLite WAL writes and in-memory rate-limit buckets stay consistent while keeping RAM usage minimal on 1 GB / 2 GB servers.

### Run directly

```bash
source .venv/bin/activate
python main.py
```

### Run in production (Uvicorn or Gunicorn)

**Option A — Uvicorn directly** (lowest memory footprint, recommended for 1 GB RAM VPS):

```bash
source .venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8085 --workers 1 --proxy-headers --forwarded-allow-ips="127.0.0.1"
```

**Option B — Gunicorn with Uvicorn worker** (process supervision and graceful worker lifecycle):

```bash
source .venv/bin/activate
gunicorn main:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8085 --workers 1 --forwarded-allow-ips="127.0.0.1"
```

*(Bind to `127.0.0.1:8085` instead of `0.0.0.0:8085` when running behind Nginx or Caddy on the same machine.)*

### Production `systemd` service

Create `/etc/systemd/system/hr-hcwebhook-api.service` using **Gunicorn** (with `UvicornWorker`):

```ini
[Unit]
Description=Gunicorn + Uvicorn instance for HC webhook HR API
Requires=network.target
After=network.target

[Service]
WorkingDirectory=/opt/hr-hcwebhook-api
EnvironmentFile=/opt/hr-hcwebhook-api/.env
ExecStart=/opt/hr-hcwebhook-api/.venv/bin/gunicorn main:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8085 --workers 1 --forwarded-allow-ips="127.0.0.1"
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

To run **Uvicorn** directly under `systemd` instead, replace the `ExecStart` line with:

```ini
ExecStart=/opt/hr-hcwebhook-api/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8085 --workers 1 --proxy-headers --forwarded-allow-ips="127.0.0.1"
```

Enable and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hr-hcwebhook-api
sudo systemctl status hr-hcwebhook-api
```

### Nginx reverse proxy (with large payload support)

When sending 100,000+ heart rate samples, increase `client_max_body_size` to match `MAX_BODY_BYTES`:

```nginx
server {
    listen 443 ssl http2;
    server_name hr.example.com;

    client_max_body_size 64M;

    location / {
        proxy_pass [http://127.0.0.1:8085](http://127.0.0.1:8085);
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }
}
```

Set `TRUST_PROXY=1`, `TRUSTED_PROXY_IPS=127.0.0.1`, `ALLOWED_HOSTS=hr.example.com`, and `FORCE_HTTPS_HEADERS=1` in `.env` once HTTPS is active.

### Connect Health Connect Webhook (Android)

In the [Health Connect Webhook](https://github.com/mcnaveen/health-connect-webhook/) app:

1. **Webhook URL:** `https://hr.example.com/webhook`
2. **Method:** `POST`
3. **Header:** `X-API-Key: <your WEBHOOK_API_KEY>`
4. **Data Type:** Heart Rate (enable gzip compression if supported for faster uploads of large syncs)

### Dashboard Access

Open `https://hr.example.com/` in a browser. If `DASHBOARD_API_KEY` is configured, inject the `dashboard_key` cookie at your reverse proxy or once in browser DevTools:

```javascript
document.cookie = "dashboard_key=<your_dashboard_key>; path=/; secure; samesite=strict";
```

---

## API Usage & Examples

All timestamps are returned in **12-hour AM/PM `Asia/Kolkata` (IST)** format. Custom sleep window parameters (`sleep_start`, `sleep_end`) strictly require 12-hour `HH:MM AM/PM` format and a minimum duration of 15 minutes (invalid inputs return HTTP `422`).

### 1. Health Check — `GET /health`

```bash
curl -s [http://127.0.0.1:8085/health](http://127.0.0.1:8085/health)
```

```json
{
  "status": "ok",
  "database": "ok",
  "time": "03 Dec 2026, 03:15:10 PM IST",
  "timezone": "Asia/Kolkata"
}
```

### 2. Ingest Heart Rate Batch — `POST /webhook`

Accepts plain JSON or `Content-Encoding: gzip` payloads (auto-detected via header or gzip magic bytes). Valid BPM range is `20`–`250`.

```bash
curl -s -X POST [http://127.0.0.1:8085/webhook](http://127.0.0.1:8085/webhook) \
  -H "Content-Type: application/json" \
  -H "X-API-Key: YOUR_WEBHOOK_API_KEY" \
  -d '{
    "app_version": "1.9.29",
    "timestamp": "2026-12-03T08:49:26+05:30",
    "heart_rate": [
      {"time": "2026-12-03T02:15:00+05:30", "bpm": 53},
      {"time": "2026-12-03T08:27:28+05:30", "bpm": 94}
    ]
  }'
```

Gzip-compressed upload example for 100k+ records:

```bash
gzip -c payload.json | curl -s -X POST [http://127.0.0.1:8085/webhook](http://127.0.0.1:8085/webhook) \
  -H "Content-Type: application/json" \
  -H "Content-Encoding: gzip" \
  -H "X-API-Key: YOUR_WEBHOOK_API_KEY" \
  --data-binary @-
```

Response:

```json
{
  "status": "ok",
  "message": "Data received and queued for batch insertion",
  "records_queued": 2,
  "received_at": "03 Dec 2026, 08:49:26 AM IST"
}
```

### 3. Latest Reading & Custom Sleep-Window RHR — `GET /api/latest`

Query parameters: `rhr_hours` (`1`–`8760`, default `72`), `sleep_start` (default `10:45 PM`), `sleep_end` (default `06:00 AM`).

```bash
curl -s -G "[http://127.0.0.1:8085/api/latest](http://127.0.0.1:8085/api/latest)" \
  --data-urlencode "rhr_hours=72" \
  --data-urlencode "sleep_start=01:30 AM" \
  --data-urlencode "sleep_end=08:00 AM"
```

```json
{
  "status": "ok",
  "data": {
    "id": 389476,
    "recorded_at": "03 Dec 2026, 08:27:28 AM IST",
    "recorded_at_epoch": 1796266648,
    "bpm": 94.0,
    "received_at": "03 Dec 2026, 08:49:26 AM IST"
  },
  "resting_heart_rate": 54.9,
  "resting_heart_rate_details": {
    "resting_heart_rate": 54.9,
    "sample_size": 110,
    "sleep_minutes_analyzed": 732,
    "sessions_analyzed": 2,
    "total_sleep_records_analyzed": 19842,
    "sample_min": 54.0,
    "sample_max": 55.0,
    "baseline_low": 51.0,
    "sleep_start": "01:30 AM",
    "sleep_end": "08:00 AM",
    "window_duration_hours": 6.5,
    "window_applied": "01:30 AM to 08:00 AM IST",
    "method": "1m_bucket_5m_smooth_iqr_p10_p25_recency_weighted"
  },
  "rhr_window_hours": 72,
  "sleep_window": {
    "start": "01:30 AM",
    "end": "08:00 AM",
    "timezone": "Asia/Kolkata (IST)"
  }
}
```

### 4. Paginated History & Zone Analytics — `GET /api/history`

Query parameters: `hours` (`1`–`8760`, default `24`), `page` (`1`–`100000`, default `1`), `page_size` (`1`–`200`), `limit` (`1`–`800`, fallback when `page_size` omitted), `sort` (`desc` or `asc`), `zone` (`all`, `low`, `optimal`, `normal`, `elevated`, `high`), `include_rhr` (`true`/`false`), `sleep_start`, `sleep_end`.

```bash
curl -s -G "[http://127.0.0.1:8085/api/history](http://127.0.0.1:8085/api/history)" \
  --data-urlencode "hours=24" \
  --data-urlencode "page=1" \
  --data-urlencode "page_size=50" \
  --data-urlencode "sort=desc" \
  --data-urlencode "zone=all" \
  --data-urlencode "include_rhr=false"
```

```json
{
  "status": "ok",
  "count": 50,
  "total_count": 34210,
  "filtered_count": 34210,
  "page": 1,
  "page_size": 50,
  "total_pages": 685,
  "has_next": true,
  "has_prev": false,
  "hours": 24,
  "limit": 50,
  "sort": "desc",
  "zone": "all",
  "window_stats": {
    "total": 34210,
    "average": 70.84,
    "minimum": 49.0,
    "maximum": 142.0,
    "zone_counts": {
      "low": 180,
      "optimal": 14200,
      "normal": 13510,
      "elevated": 4890,
      "high": 1430
    }
  },
  "data": [
    {
      "id": 389476,
      "recorded_at": "03 Dec 2026, 08:27:28 AM IST",
      "recorded_at_epoch": 1796266648,
      "bpm": 94.0
    }
  ]
}
```

### 5. Aggregate Stats — `GET /api/stats`

```bash
curl -s -G "[http://127.0.0.1:8085/api/stats](http://127.0.0.1:8085/api/stats)" \
  --data-urlencode "rhr_hours=72" \
  --data-urlencode "sleep_start=10:45 PM" \
  --data-urlencode "sleep_end=06:00 AM"
```

```json
{
  "status": "ok",
  "data": {
    "total": 101090,
    "average": 71.42,
    "minimum": 48.0,
    "maximum": 146.0,
    "first_record": 1796008200,
    "latest_record": 1796266648,
    "first_record_ist": "30 Nov 2026, 08:40:00 AM IST",
    "latest_record_ist": "03 Dec 2026, 08:27:28 AM IST"
  },
  "resting_heart_rate": 54.9,
  "resting_heart_rate_details": {
    "resting_heart_rate": 54.9,
    "sample_size": 110,
    "sleep_minutes_analyzed": 732,
    "sessions_analyzed": 2,
    "total_sleep_records_analyzed": 19842,
    "sample_min": 54.0,
    "sample_max": 55.0,
    "baseline_low": 51.0,
    "sleep_start": "10:45 PM",
    "sleep_end": "06:00 AM",
    "window_duration_hours": 7.25,
    "window_applied": "10:45 PM to 06:00 AM IST",
    "method": "1m_bucket_5m_smooth_iqr_p10_p25_recency_weighted"
  },
  "rhr_window_hours": 72,
  "sleep_window": {
    "start": "10:45 PM",
    "end": "06:00 AM",
    "timezone": "Asia/Kolkata (IST)"
  }
}
```

### 6. Recent Readings — `GET /api/recent`

```bash
curl -s "[http://127.0.0.1:8085/api/recent?limit=20](http://127.0.0.1:8085/api/recent?limit=20)"
```

### 7. Manual Purge & Vacuum — `POST /admin/purge`

Requires `ADMIN_API_KEY` (or `WEBHOOK_API_KEY` if `ADMIN_API_KEY` is unset).

```bash
curl -s -X POST "[http://127.0.0.1:8085/admin/purge?days=3&vacuum=true](http://127.0.0.1:8085/admin/purge?days=3&vacuum=true)" \
  -H "X-API-Key: YOUR_ADMIN_OR_WEBHOOK_API_KEY"
```

```json
{
  "status": "ok",
  "purged_records": 4120,
  "retention_days": 3,
  "vacuumed": true,
  "time": "03 Dec 2026, 03:20:00 PM IST"
}
```

---

## Database Instructions

- **Engine & Mode:** SQLite in `WAL` (`Write-Ahead Logging`) mode with `synchronous=NORMAL`, `foreign_keys=ON`, `trusted_schema=OFF`, and a 30-second busy timeout.
- **Tables:**
  - `heart_rate_records`: Stores deduplicated heart rate rows (`record_hash` UNIQUE SHA-256 of `recorded_at|bpm`), indexed on `recorded_at_epoch DESC` and `received_at_epoch DESC`, with `CHECK (bpm >= 20 AND bpm <= 250)`.
  - `webhook_events`: Stores webhook ingestion audit metadata (salted IP hash, app version, record counts, status, and error message).
- **Permissions:** On startup, the parent directory is set to `0700` and the `.db` file to `0600`.
- **Safe Live Backup:** Never copy only `heart_rate.db` while the service is running without its `-wal` and `-shm` files. Use SQLite's online backup command instead:

```bash
sqlite3 ./data/heart_rate.db ".backup ./heart_rate_backup.db"
```

- **Restore:** Stop the service, remove stale `-wal`/`-shm` files, copy the backup into place, verify `chmod 600`, and restart:

```bash
sudo systemctl stop hr-hcwebhook-api
rm -f ./data/heart_rate.db-wal ./data/heart_rate.db-shm
cp ./heart_rate_backup.db ./data/heart_rate.db
chmod 600 ./data/heart_rate.db
sudo systemctl start hr-hcwebhook-api
```

- **Reclaiming Disk Space:** Deleting rows in SQLite does not shrink the file until `VACUUM` runs. Call `POST /admin/purge?vacuum=true` or run `sqlite3 ./data/heart_rate.db "VACUUM;"` during low activity.
- **Storage Placement:** Store `DATABASE_PATH` on a local filesystem (SSD/NVMe/local disk), not on `tmpfs`, NFS, or SMB shares.

---

## Privacy & Security

- **Privacy:** All heart rate data stays strictly on your own server in local SQLite storage with zero third-party analytics, telemetry, or cloud forwarding. See [PRIVACY.md](PRIVACY.md) for full details.
- **Security:** Includes constant-time API key comparison, strict CSP/HSTS headers, salted IP hashing, body-size limits, rate limiting, and disabled OpenAPI docs endpoints. See [SECURITY.md](SECURITY.md) for hardening steps and vulnerability reporting.

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for the full license text.

> **Note:** This software is a personal monitoring utility and is **not a medical device**. Do not rely on it for medical diagnosis or treatment decisions.
