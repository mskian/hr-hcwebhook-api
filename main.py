import os
import re
import hmac
import time
import gzip
import secrets
import hashlib
import logging
import sqlite3
import asyncio
import threading
from pathlib import Path
from collections import deque
from datetime import datetime, timedelta, timezone, time as dtime
from contextlib import contextmanager, asynccontextmanager
from typing import Any, Deque, Dict, Generator, List, Optional, Tuple

import orjson
from dotenv import load_dotenv
from fastapi import FastAPI, Query, Request, BackgroundTasks
from fastapi.responses import JSONResponse, HTMLResponse, FileResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

load_dotenv()

TIME_12H_RE = re.compile(r"^\s*(0?[1-9]|1[0-2]):([0-5]\d)\s*([AaPp][Mm])\s*$")
MIN_SLEEP_WINDOW_MINUTES = 15
RHR_MAX_QUERY_ROWS = 250000

def env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()

def env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = env_str(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value

def env_bool(name: str, default: bool = False) -> bool:
    raw = env_str(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}

def env_list(name: str, default: str = "") -> List[str]:
    raw = env_str(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]

def parse_12h_time(value: str) -> Tuple[dtime, str]:
    if not isinstance(value, str):
        raise ValueError("Time must use 12-hour format (HH:MM AM/PM)")
    match = TIME_12H_RE.match(value)
    if not match:
        raise ValueError("Time must use 12-hour format (HH:MM AM/PM)")
    hour_12 = int(match.group(1))
    minute = int(match.group(2))
    period = match.group(3).upper()
    hour_24 = hour_12 % 12
    if period == "PM":
        hour_24 += 12
    canonical = f"{hour_12:02d}:{minute:02d} {period}"
    return dtime(hour_24, minute), canonical

def format_time_12h(value: dtime) -> str:
    hour_12 = value.hour % 12 or 12
    period = "PM" if value.hour >= 12 else "AM"
    return f"{hour_12:02d}:{value.minute:02d} {period}"

def window_duration_minutes(start_t: dtime, end_t: dtime) -> int:
    start_min = start_t.hour * 60 + start_t.minute
    end_min = end_t.hour * 60 + end_t.minute
    if start_min < end_min:
        return end_min - start_min
    return (1440 - start_min) + end_min

APP_NAME = env_str("APP_NAME", "Heart Rate Dashboard")
HOST = env_str("HOST", "0.0.0.0")
PORT = env_int("PORT", 8085, 1, 65535)

DATABASE_PATH = env_str("DATABASE_PATH", "./data/heart_rate.db")

WEBHOOK_API_KEY = env_str("WEBHOOK_API_KEY")
DASHBOARD_API_KEY = env_str("DASHBOARD_API_KEY")
ADMIN_API_KEY = env_str("ADMIN_API_KEY")

IP_HASH_SALT = env_str("IP_HASH_SALT")

MAX_BODY_BYTES = env_int("MAX_BODY_BYTES", 67108864, 1024, 128 * 1024 * 1024)
MAX_RECORDS_PER_REQUEST = env_int("MAX_RECORDS_PER_REQUEST", 150000, 1, 500000)

RATE_LIMIT_REQUESTS = env_int("RATE_LIMIT_REQUESTS", 120, 1, 10000)
RATE_LIMIT_WINDOW_SECONDS = env_int("RATE_LIMIT_WINDOW_SECONDS", 60, 1, 3600)

MAX_CLOCK_SKEW_SECONDS = env_int("MAX_CLOCK_SKEW_SECONDS", 900, 60, 86400)
MAX_RECORD_AGE_DAYS = env_int("MAX_RECORD_AGE_DAYS", 3650, 1, 3650)
RETENTION_DAYS = env_int("RETENTION_DAYS", 3, 0, 3650)
PURGE_INTERVAL_SECONDS = env_int("PURGE_INTERVAL_SECONDS", 3600, 60, 86400)

RAW_DEFAULT_SLEEP_START = env_str("DEFAULT_SLEEP_START", "10:45 PM")
RAW_DEFAULT_SLEEP_END = env_str("DEFAULT_SLEEP_END", "06:00 AM")

try:
    _default_start_t, DEFAULT_SLEEP_START = parse_12h_time(RAW_DEFAULT_SLEEP_START)
    _default_end_t, DEFAULT_SLEEP_END = parse_12h_time(RAW_DEFAULT_SLEEP_END)
except ValueError as exc:
    raise RuntimeError(f"Invalid DEFAULT_SLEEP_START or DEFAULT_SLEEP_END: {exc}")

if _default_start_t == _default_end_t or window_duration_minutes(_default_start_t, _default_end_t) < MIN_SLEEP_WINDOW_MINUTES:
    raise RuntimeError(f"Default sleep window must be at least {MIN_SLEEP_WINDOW_MINUTES} minutes")

TRUST_PROXY = env_bool("TRUST_PROXY", False)
TRUSTED_PROXY_IPS = set(env_list("TRUSTED_PROXY_IPS"))
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "*")
FORCE_HTTPS_HEADERS = env_bool("FORCE_HTTPS_HEADERS", False)

IST = timezone(timedelta(hours=5, minutes=30))

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATABASE_FILE = Path(DATABASE_PATH)

if not DATABASE_FILE.is_absolute():
    DATABASE_FILE = (BASE_DIR / DATABASE_FILE).resolve()

DATABASE_FILE.parent.mkdir(parents=True, exist_ok=True)

try:
    os.chmod(DATABASE_FILE.parent, 0o700)
except OSError:
    pass

if len(WEBHOOK_API_KEY) < 32:
    raise RuntimeError("WEBHOOK_API_KEY must be configured with at least 32 characters")

if DASHBOARD_API_KEY and len(DASHBOARD_API_KEY) < 32:
    raise RuntimeError("DASHBOARD_API_KEY must be at least 32 characters when set")

if ADMIN_API_KEY and len(ADMIN_API_KEY) < 32:
    raise RuntimeError("ADMIN_API_KEY must be at least 32 characters when set")

if not IP_HASH_SALT:
    IP_HASH_SALT = secrets.token_hex(16)

WEBHOOK_API_KEY_BYTES = WEBHOOK_API_KEY.encode("utf-8")
DASHBOARD_API_KEY_BYTES = DASHBOARD_API_KEY.encode("utf-8")
ADMIN_API_KEY_BYTES = (ADMIN_API_KEY or WEBHOOK_API_KEY).encode("utf-8")

if not STATIC_DIR.is_dir():
    raise RuntimeError(f"Static directory missing: {STATIC_DIR}")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("heart-rate-dashboard")

WRITE_LOCK = threading.Lock()

HISTORY_ZONE_SQL = {
    "all": ("", ()),
    "low": (" AND bpm < 50.0", ()),
    "optimal": (" AND bpm >= 50.0 AND bpm <= 65.0", ()),
    "normal": (" AND bpm > 65.0 AND bpm <= 80.0", ()),
    "elevated": (" AND bpm > 80.0 AND bpm <= 95.0", ()),
    "high": (" AND bpm > 95.0", ()),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS heart_rate_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_hash TEXT NOT NULL UNIQUE,
    recorded_at TEXT NOT NULL,
    recorded_at_epoch INTEGER NOT NULL,
    bpm REAL NOT NULL,
    received_at TEXT NOT NULL,
    received_at_epoch INTEGER NOT NULL,
    app_version TEXT,
    source_timestamp TEXT,
    CHECK (bpm >= 20 AND bpm <= 250)
);

CREATE INDEX IF NOT EXISTS idx_hr_recorded_epoch
ON heart_rate_records(recorded_at_epoch DESC);

CREATE INDEX IF NOT EXISTS idx_hr_received_epoch
ON heart_rate_records(received_at_epoch DESC);

CREATE TABLE IF NOT EXISTS webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    received_at_epoch INTEGER NOT NULL,
    source_ip_hash TEXT,
    app_version TEXT,
    record_count INTEGER NOT NULL DEFAULT 0,
    inserted_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('success', 'validation_error', 'rejected', 'error')),
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_webhook_events_received
ON webhook_events(received_at_epoch DESC);
"""

@contextmanager
def get_db(write: bool = False) -> Generator[sqlite3.Connection, None, None]:
    connection = sqlite3.connect(
        str(DATABASE_FILE),
        timeout=30,
        isolation_level="DEFERRED",
        check_same_thread=True,
    )
    connection.row_factory = sqlite3.Row
    holds_lock = False

    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA journal_mode=WAL")

        if write:
            WRITE_LOCK.acquire()
            holds_lock = True

        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if holds_lock:
            WRITE_LOCK.release()
        connection.close()

def initialize_database() -> None:
    connection = sqlite3.connect(str(DATABASE_FILE), timeout=30)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.executescript(SCHEMA)
        connection.commit()
    finally:
        connection.close()

    try:
        os.chmod(DATABASE_FILE, 0o600)
    except OSError:
        pass

def purge_expired_records(retention_days: Optional[int] = None) -> int:
    days = RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return 0

    current_ist_epoch = int(datetime.now(IST).timestamp())
    cutoff = current_ist_epoch - (days * 86400)

    with get_db(write=True) as db:
        deleted = db.execute(
            "DELETE FROM heart_rate_records WHERE recorded_at_epoch < ?", (cutoff,)
        ).rowcount
        db.execute("DELETE FROM webhook_events WHERE received_at_epoch < ?", (cutoff,))

    return max(deleted, 0)

def vacuum_database() -> None:
    with WRITE_LOCK:
        connection = sqlite3.connect(str(DATABASE_FILE), timeout=60, isolation_level=None)
        try:
            connection.execute("PRAGMA busy_timeout=60000")
            connection.execute("VACUUM")
        finally:
            connection.close()

    try:
        os.chmod(DATABASE_FILE, 0o600)
    except OSError:
        pass

async def periodic_purge_task() -> None:
    while True:
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
        try:
            purged = await asyncio.to_thread(purge_expired_records)
            if purged:
                logger.info("Periodic purge removed %s records older than %s days (IST-based)", purged, RETENTION_DAYS)
        except asyncio.CancelledError:
            raise
        except sqlite3.Error:
            logger.exception("Periodic purge failed with a database error")
        except Exception:
            logger.exception("Periodic purge failed unexpectedly")

@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    purged = purge_expired_records()
    logger.info(
        "Database ready at %s (purged %s expired records, retention=%s days, timezone=Asia/Kolkata)",
        DATABASE_FILE,
        purged,
        RETENTION_DAYS if RETENTION_DAYS > 0 else "unlimited",
    )

    background_task: Optional[asyncio.Task] = None
    if RETENTION_DAYS > 0:
        background_task = asyncio.create_task(periodic_purge_task())
    try:
        yield
    finally:
        if background_task is not None:
            background_task.cancel()
            try:
                await background_task
            except asyncio.CancelledError:
                pass

app = FastAPI(
    title=APP_NAME,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR), html=False, check_dir=True),
    name="static",
)

CSP_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self' https://fonts.googleapis.com; "
    "img-src 'self' data:; "
    "font-src 'self' https://fonts.gstatic.com; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'; "
    "upgrade-insecure-requests"
)

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers["Content-Security-Policy"] = CSP_POLICY
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "no-referrer"
        headers["Cross-Origin-Opener-Policy"] = "same-origin"
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        headers["Cross-Origin-Embedder-Policy"] = "require-corp"
        headers["X-Robots-Tag"] = "noindex, nofollow, noarchive, nosnippet"
        headers["X-Permitted-Cross-Domain-Policies"] = "none"
        headers["Permissions-Policy"] = (
            "accelerometer=(), camera=(), display-capture=(), "
            "geolocation=(), gyroscope=(), microphone=(), "
            "payment=(), usb=(), interest-cohort=()"
        )

        if FORCE_HTTPS_HEADERS:
            headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"

        if request.url.path.startswith("/static/"):
            headers["Cache-Control"] = "private, max-age=300, must-revalidate"
        else:
            headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            headers["Pragma"] = "no-cache"

        if "server" in headers:
            del headers["server"]

        return response

class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length is not None:
            if not content_length.isdigit():
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "message": "Invalid Content-Length header"},
                )
            if int(content_length) > MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"status": "error", "message": "Request body too large"},
                )
        return await call_next(request)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(BodySizeLimitMiddleware)

if ALLOWED_HOSTS and ALLOWED_HOSTS != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
SAFE_TEXT = re.compile(r"^[A-Za-z0-9 ._:+\-()/]{1,100}$")

def ist_now() -> datetime:
    return datetime.now(IST)

def ist_iso(dt: Optional[datetime] = None) -> str:
    if dt is None:
        dt = ist_now()
    return dt.astimezone(IST).isoformat(timespec="milliseconds")

def ist_12h(dt: Optional[datetime] = None) -> str:
    if dt is None:
        dt = ist_now()
    return dt.astimezone(IST).strftime("%d %b %Y, %I:%M:%S %p IST")

def epoch_to_ist_12h(epoch: Optional[int]) -> Optional[str]:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, IST).strftime("%d %b %Y, %I:%M:%S %p IST")

def serialize_hr_row(row: sqlite3.Row, include_received: bool = False) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "id": row["id"],
        "recorded_at": epoch_to_ist_12h(row["recorded_at_epoch"]),
        "recorded_at_epoch": row["recorded_at_epoch"],
        "bpm": row["bpm"],
    }
    if include_received:
        item["received_at"] = epoch_to_ist_12h(row["received_at_epoch"])
    return item

def parse_iso_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        ts = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(ts, IST)

    if not isinstance(value, str):
        raise ValueError("Timestamp must be a string or number")

    value = value.strip()
    if not value or len(value) > 40:
        raise ValueError("Timestamp has an invalid length")

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Invalid ISO-8601 timestamp")

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(IST)

def timestamp_to_epoch(dt: datetime) -> int:
    return int(dt.timestamp())

def sanitize_text(value: Any, max_length: int = 100) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Value must be a string")
    cleaned = CONTROL_CHARS.sub("", value).strip()[:max_length]
    if not cleaned:
        return None
    if not SAFE_TEXT.match(cleaned):
        raise ValueError("Value contains unsupported characters")
    return cleaned

def get_client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    if TRUST_PROXY and (not TRUSTED_PROXY_IPS or peer in TRUSTED_PROXY_IPS):
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first and len(first) <= 45:
            return first
    return peer

def hash_ip(ip: str) -> str:
    return hashlib.sha256(f"{IP_HASH_SALT}|{ip}".encode("utf-8")).hexdigest()[:32]

def error_response(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"status": "error", "message": message})

def resolve_sleep_window(
    sleep_start: str,
    sleep_end: str,
) -> Tuple[Optional[Tuple[dtime, dtime, str, str]], Optional[JSONResponse]]:
    try:
        start_t, start_str = parse_12h_time(sleep_start)
        end_t, end_str = parse_12h_time(sleep_end)
    except ValueError:
        return None, error_response(
            422,
            "Sleep window times must use 12-hour format (HH:MM AM/PM), e.g. 10:45 PM and 06:00 AM",
        )

    if start_t == end_t:
        return None, error_response(422, "Sleep start and end times must be different")

    if window_duration_minutes(start_t, end_t) < MIN_SLEEP_WINDOW_MINUTES:
        return None, error_response(
            422,
            f"Sleep window must be at least {MIN_SLEEP_WINDOW_MINUTES} minutes",
        )

    return (start_t, end_t, start_str, end_str), None

def is_in_sleep_window(t: dtime, sleep_start: dtime, sleep_end: dtime) -> bool:
    if sleep_start < sleep_end:
        return sleep_start <= t <= sleep_end
    return t >= sleep_start or t <= sleep_end

def median_sorted(values: List[float]) -> float:
    n = len(values)
    mid = n // 2
    if n % 2 != 0:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2.0

def percentile_sorted(values: List[float], p: float) -> float:
    n = len(values)
    if n == 1:
        return values[0]
    pos = (n - 1) * p
    low = int(pos)
    high = min(low + 1, n - 1)
    frac = pos - low
    return values[low] + (values[high] - values[low]) * frac

def calculate_resting_heart_rate(
    records: List[Dict[str, Any]],
    sleep_start: dtime = _default_start_t,
    sleep_end: dtime = _default_end_t,
) -> Optional[Dict[str, Any]]:
    if not records:
        return None

    duration_min = window_duration_minutes(sleep_start, sleep_end)
    start_min = sleep_start.hour * 60 + sleep_start.minute
    is_same_day = sleep_start < sleep_end

    sessions: Dict[Any, Dict[int, Tuple[int, List[float]]]] = {}
    total_sleep_records = 0

    for r in records:
        recorded_at_epoch = r.get("recorded_at_epoch")
        bpm = r.get("bpm")

        if recorded_at_epoch is None or bpm is None:
            continue

        try:
            epoch_val = int(recorded_at_epoch)
            val_bpm = float(bpm)
            if not (35.0 <= val_bpm <= 220.0):
                continue
        except (ValueError, TypeError):
            continue

        dt_ist = datetime.fromtimestamp(epoch_val, IST)
        t = dt_ist.time()

        if not is_in_sleep_window(t, sleep_start, sleep_end):
            continue

        total_sleep_records += 1
        t_min = t.hour * 60 + t.minute

        if is_same_day:
            session_key = dt_ist.date()
            offset_min = t_min - start_min
        elif t >= sleep_start:
            session_key = dt_ist.date()
            offset_min = t_min - start_min
        else:
            session_key = (dt_ist - timedelta(days=1)).date()
            offset_min = (1440 - start_min) + t_min

        minute_key = epoch_val // 60
        sess_buckets = sessions.setdefault(session_key, {})
        bucket = sess_buckets.get(minute_key)
        if bucket is None:
            sess_buckets[minute_key] = (offset_min, [val_bpm])
        else:
            bucket[1].append(val_bpm)

    if not sessions:
        return None

    if duration_min >= 180:
        trim_start, trim_end = 15, 10
    elif duration_min >= 90:
        trim_start, trim_end = 10, 5
    else:
        trim_start, trim_end = 0, 0

    session_results: List[Dict[str, Any]] = []
    all_sample_values: List[float] = []
    all_clean_values: List[float] = []
    total_minutes_analyzed = 0

    for session_key in sorted(sessions.keys(), reverse=True):
        buckets = sessions[session_key]
        minute_points: List[Tuple[int, int, float]] = []
        for minute_key, (offset_min, bpms) in buckets.items():
            bpms.sort()
            minute_points.append((minute_key, offset_min, median_sorted(bpms)))

        minute_points.sort(key=lambda item: item[0])

        if trim_start > 0 or trim_end > 0:
            trimmed = [
                pt for pt in minute_points
                if pt[1] >= trim_start and (duration_min - pt[1]) >= trim_end
            ]
            if len(trimmed) >= max(10, int(len(minute_points) * 0.5)):
                minute_points = trimmed

        if not minute_points:
            continue

        total_minutes_analyzed += len(minute_points)

        smoothed: List[float] = []
        n_pts = len(minute_points)
        left = 0
        right = 0
        for idx in range(n_pts):
            cur_min = minute_points[idx][0]
            while minute_points[left][0] < cur_min - 2:
                left += 1
            while right < n_pts and minute_points[right][0] <= cur_min + 2:
                right += 1
            win_vals = sorted(minute_points[k][2] for k in range(left, right))
            smoothed.append(median_sorted(win_vals))

        smoothed.sort()

        if len(smoothed) >= 12:
            q1 = percentile_sorted(smoothed, 0.25)
            q3 = percentile_sorted(smoothed, 0.75)
            iqr = q3 - q1
            lower_fence = max(35.0, q1 - (1.5 * iqr))
            cleaned = [v for v in smoothed if v >= lower_fence]
            if len(cleaned) < 5:
                cleaned = smoothed
        else:
            cleaned = smoothed

        m = len(cleaned)
        if m < 5:
            sample = cleaned[:max(1, min(m, 3))]
        else:
            start_idx = int(m * 0.10)
            end_idx = max(start_idx + 3, int(m * 0.25))
            end_idx = min(end_idx, m)
            sample = cleaned[start_idx:end_idx]

        if not sample:
            sample = cleaned[:1]

        med_val = median_sorted(sample)
        mean_val = sum(sample) / len(sample)
        sess_rhr = (med_val * 0.6) + (mean_val * 0.4)

        all_sample_values.extend(sample)
        all_clean_values.extend(cleaned)
        session_results.append({
            "session_rhr": sess_rhr,
            "minutes": len(minute_points),
        })

    if not session_results:
        return None

    target_full_minutes = min(180.0, float(duration_min))
    weighted_sum = 0.0
    total_weight = 0.0

    for idx, sess in enumerate(session_results):
        recency_weight = 0.7 ** idx
        coverage_weight = min(1.0, max(0.2, sess["minutes"] / target_full_minutes))
        weight = recency_weight * coverage_weight
        weighted_sum += sess["session_rhr"] * weight
        total_weight += weight

    final_rhr = round(weighted_sum / total_weight, 1)
    all_sample_values.sort()
    all_clean_values.sort()

    start_str = format_time_12h(sleep_start)
    end_str = format_time_12h(sleep_end)

    return {
        "resting_heart_rate": final_rhr,
        "sample_size": len(all_sample_values),
        "sleep_minutes_analyzed": total_minutes_analyzed,
        "sessions_analyzed": len(session_results),
        "total_sleep_records_analyzed": total_sleep_records,
        "sample_min": round(all_sample_values[0], 1),
        "sample_max": round(all_sample_values[-1], 1),
        "baseline_low": round(all_clean_values[0], 1),
        "sleep_start": start_str,
        "sleep_end": end_str,
        "window_duration_hours": round(duration_min / 60.0, 2),
        "window_applied": f"{start_str} to {end_str} IST",
        "method": "1m_bucket_5m_smooth_iqr_p10_p25_recency_weighted",
    }

def constant_time_key_match(provided: Optional[str], expected: bytes) -> bool:
    if not provided or not expected:
        return False
    if len(provided) > 512:
        return False
    try:
        candidate = provided.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(candidate, expected)

def require_webhook_auth(request: Request) -> Optional[JSONResponse]:
    if constant_time_key_match(request.headers.get("X-API-Key"), WEBHOOK_API_KEY_BYTES):
        return None
    return error_response(401, "Unauthorized")

def require_read_auth(request: Request) -> Optional[JSONResponse]:
    if not DASHBOARD_API_KEY:
        return None
    provided = request.headers.get("X-API-Key") or request.cookies.get("dashboard_key")
    if constant_time_key_match(provided, DASHBOARD_API_KEY_BYTES):
        return None
    return error_response(401, "Unauthorized")

def require_admin_auth(request: Request) -> Optional[JSONResponse]:
    if constant_time_key_match(request.headers.get("X-API-Key"), ADMIN_API_KEY_BYTES):
        return None
    return error_response(401, "Unauthorized")

RATE_BUCKETS: Dict[str, Deque[float]] = {}
RATE_LOCK = threading.Lock()

def rate_limit_exceeded(identifier: str) -> bool:
    now = time.monotonic()
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    with RATE_LOCK:
        if len(RATE_BUCKETS) > 10000:
            RATE_BUCKETS.clear()
        bucket = RATE_BUCKETS.setdefault(identifier, deque())
        while bucket and bucket[0] < window_start:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_REQUESTS:
            return True
        bucket.append(now)
        return False

def fast_process_and_insert(
    heart_rate_raw: list,
    app_version: Optional[str],
    source_timestamp: Optional[str],
    received_at: datetime,
    source_ip_hash: str,
):
    received_at_iso = ist_iso(received_at)
    received_at_epoch = timestamp_to_epoch(received_at)

    valid_rows = []
    seen_hashes = set()

    for item in heart_rate_raw:
        if not isinstance(item, dict):
            continue

        bpm_val = item.get("bpm") or item.get("heart_rate") or item.get("value")
        if bpm_val is None:
            continue
        try:
            bpm = round(float(bpm_val), 2)
            if bpm < 20 or bpm > 250:
                continue
        except (ValueError, TypeError):
            continue

        time_val = item.get("time") or item.get("timestamp") or item.get("start_time")
        if not time_val:
            continue
        try:
            recorded_dt = parse_iso_timestamp(time_val)
        except Exception:
            continue

        recorded_at_epoch = timestamp_to_epoch(recorded_dt)
        recorded_at = ist_iso(recorded_dt)

        record_hash = hashlib.sha256(f"{recorded_at}|{bpm:.2f}".encode("utf-8")).hexdigest()
        if record_hash in seen_hashes:
            continue
        seen_hashes.add(record_hash)

        valid_rows.append((
            record_hash,
            recorded_at,
            recorded_at_epoch,
            bpm,
            received_at_iso,
            received_at_epoch,
            app_version,
            source_timestamp,
        ))

    total_inserted = 0
    chunk_size = 5000
    try:
        with get_db(write=True) as db:
            before = db.total_changes
            for i in range(0, len(valid_rows), chunk_size):
                chunk = valid_rows[i:i + chunk_size]
                db.executemany(
                    """
                    INSERT OR IGNORE INTO heart_rate_records (
                        record_hash,
                        recorded_at,
                        recorded_at_epoch,
                        bpm,
                        received_at,
                        received_at_epoch,
                        app_version,
                        source_timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    chunk,
                )
            total_inserted = db.total_changes - before

        insert_webhook_event(
            source_ip_hash=source_ip_hash,
            app_version=app_version,
            record_count=len(valid_rows),
            inserted_count=total_inserted,
            status="success",
        )
        logger.info(
            "Batch inserted %s/%s records from %s (IST)",
            total_inserted, len(valid_rows), source_ip_hash,
        )
    except Exception as e:
        logger.exception("Error in background insert worker: %s", e)
        insert_webhook_event(
            source_ip_hash=source_ip_hash,
            app_version=app_version,
            record_count=len(valid_rows),
            inserted_count=0,
            status="error",
            error_message=str(e)[:300],
        )

def insert_webhook_event(
    source_ip_hash: Optional[str],
    app_version: Optional[str],
    record_count: int,
    inserted_count: int,
    status: str,
    error_message: Optional[str] = None,
) -> None:
    received_at = ist_now()
    try:
        with get_db(write=True) as db:
            db.execute(
                """
                INSERT INTO webhook_events (
                    received_at,
                    received_at_epoch,
                    source_ip_hash,
                    app_version,
                    record_count,
                    inserted_count,
                    status,
                    error_message
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ist_iso(received_at),
                    timestamp_to_epoch(received_at),
                    source_ip_hash,
                    app_version,
                    record_count,
                    inserted_count,
                    status,
                    (error_message or "")[:300] or None,
                ),
            )
    except sqlite3.Error:
        logger.exception("Failed to record webhook event")

@app.get("/health")
def health():
    try:
        with get_db() as db:
            db.execute("SELECT 1").fetchone()
        database_state = "ok"
    except sqlite3.Error:
        logger.exception("Health check database failure")
        database_state = "unavailable"

    return {
        "status": "ok" if database_state == "ok" else "degraded",
        "database": database_state,
        "time": ist_12h(),
        "timezone": "Asia/Kolkata",
    }

@app.post("/admin/purge")
async def admin_purge(
    request: Request,
    vacuum: bool = Query(False),
    days: Optional[int] = Query(None, ge=0, le=3650),
):
    auth_error = require_admin_auth(request)
    if auth_error is not None:
        return auth_error

    source_ip_hash = hash_ip(get_client_ip(request))
    if rate_limit_exceeded(f"admin:{source_ip_hash}"):
        return error_response(429, "Too many requests")

    effective_days = RETENTION_DAYS if days is None else days
    try:
        purged = await asyncio.to_thread(purge_expired_records, effective_days)
        vacuumed = False
        if vacuum:
            await asyncio.to_thread(vacuum_database)
            vacuumed = True

        return {
            "status": "ok",
            "purged_records": purged,
            "retention_days": effective_days,
            "vacuumed": vacuumed,
            "time": ist_12h(),
        }
    except Exception:
        logger.exception("Purge failure")
        return error_response(500, "Internal server error")

@app.post("/webhook")
async def receive_webhook(request: Request, background_tasks: BackgroundTasks):
    source_ip = get_client_ip(request)
    source_ip_hash = hash_ip(source_ip)

    if rate_limit_exceeded(f"webhook:{source_ip_hash}"):
        return error_response(429, "Too many requests")

    auth_error = require_webhook_auth(request)
    if auth_error is not None:
        logger.warning("Rejected webhook: bad key from %s", source_ip_hash)
        return auth_error

    received_at = ist_now()

    try:
        body = await request.body()
        if not body:
            return error_response(400, "Empty request body")

        if request.headers.get("content-encoding") == "gzip" or body[:2] == b"\x1f\x8b":
            try:
                body = gzip.decompress(body)
            except Exception:
                return error_response(400, "Corrupted Gzip payload")

        if len(body) > MAX_BODY_BYTES:
            return error_response(413, "Request body too large")

        try:
            payload = orjson.loads(body)
        except Exception:
            return error_response(400, "Invalid JSON body")

        raw_list = []
        app_version = None
        source_timestamp = None

        if isinstance(payload, dict):
            app_version = sanitize_text(payload.get("app_version"))
            raw_ts = payload.get("timestamp")
            if raw_ts:
                try:
                    source_timestamp = ist_iso(parse_iso_timestamp(raw_ts))
                except Exception:
                    pass

            raw_list = (
                payload.get("heart_rate")
                or payload.get("data")
                or payload.get("records")
                or payload.get("samples")
                or []
            )
        elif isinstance(payload, list):
            raw_list = payload

        if not isinstance(raw_list, list):
            return error_response(422, "Heart rate records must be an array")

        if len(raw_list) > MAX_RECORDS_PER_REQUEST:
            return error_response(422, f"Payload exceeded {MAX_RECORDS_PER_REQUEST} records limit")

        background_tasks.add_task(
            fast_process_and_insert,
            raw_list,
            app_version,
            source_timestamp,
            received_at,
            source_ip_hash,
        )

        return {
            "status": "ok",
            "message": "Data received and queued for batch insertion",
            "records_queued": len(raw_list),
            "received_at": ist_12h(received_at),
        }

    except Exception as exc:
        logger.exception("Unexpected error processing webhook: %s", exc)
        return error_response(500, "Internal server error")

@app.get("/api/latest")
def api_latest(
    request: Request,
    rhr_hours: int = Query(72, ge=1, le=8760),
    sleep_start: str = Query(DEFAULT_SLEEP_START),
    sleep_end: str = Query(DEFAULT_SLEEP_END),
):
    auth_error = require_read_auth(request)
    if auth_error is not None:
        return auth_error

    resolved, window_error = resolve_sleep_window(sleep_start, sleep_end)
    if window_error is not None or resolved is None:
        return window_error

    start_t, end_t, start_str, end_str = resolved

    with get_db() as db:
        row = db.execute(
            """
            SELECT id, recorded_at_epoch, bpm, received_at_epoch
            FROM heart_rate_records
            ORDER BY recorded_at_epoch DESC, id DESC
            LIMIT 1
            """
        ).fetchone()

        rhr_start_epoch = int(datetime.now(IST).timestamp()) - (rhr_hours * 3600)
        rhr_rows = db.execute(
            """
            SELECT recorded_at_epoch, bpm FROM heart_rate_records
            WHERE recorded_at_epoch >= ?
            ORDER BY recorded_at_epoch DESC
            LIMIT ?
            """,
            (rhr_start_epoch, RHR_MAX_QUERY_ROWS),
        ).fetchall()

    records_for_rhr = [{"recorded_at_epoch": r["recorded_at_epoch"], "bpm": r["bpm"]} for r in rhr_rows]
    rhr = calculate_resting_heart_rate(records_for_rhr, sleep_start=start_t, sleep_end=end_t)

    return {
        "status": "ok",
        "data": serialize_hr_row(row, include_received=True) if row is not None else None,
        "resting_heart_rate": rhr["resting_heart_rate"] if rhr else None,
        "resting_heart_rate_details": rhr,
        "rhr_window_hours": rhr_hours,
        "sleep_window": {"start": start_str, "end": end_str, "timezone": "Asia/Kolkata (IST)"},
    }

@app.get("/api/history")
def api_history(
    request: Request,
    hours: int = Query(24, ge=1, le=8760),
    page: int = Query(1, ge=1, le=100000),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    limit: int = Query(50, ge=1, le=800),
    sort: str = Query("desc"),
    zone: str = Query("all"),
    include_rhr: bool = Query(True),
    sleep_start: str = Query(DEFAULT_SLEEP_START),
    sleep_end: str = Query(DEFAULT_SLEEP_END),
):
    auth_error = require_read_auth(request)
    if auth_error is not None:
        return auth_error

    sort_key = sort.strip().lower()
    if sort_key not in {"desc", "asc"}:
        return error_response(422, "sort must be 'desc' or 'asc'")

    zone_key = zone.strip().lower()
    if zone_key not in HISTORY_ZONE_SQL:
        return error_response(422, "zone must be one of: all, low, optimal, normal, elevated, high")

    start_t = _default_start_t
    end_t = _default_end_t
    start_str = DEFAULT_SLEEP_START
    end_str = DEFAULT_SLEEP_END

    if include_rhr:
        resolved, window_error = resolve_sleep_window(sleep_start, sleep_end)
        if window_error is not None or resolved is None:
            return window_error
        start_t, end_t, start_str, end_str = resolved

    effective_page_size = page_size if page_size is not None else min(limit, 800)
    start_epoch = int(datetime.now(IST).timestamp()) - (hours * 3600)
    order_dir = "DESC" if sort_key == "desc" else "ASC"
    zone_clause, zone_params = HISTORY_ZONE_SQL[zone_key]

    with get_db() as db:
        agg = db.execute(
            """
            SELECT
                COUNT(*) AS total_count,
                ROUND(AVG(bpm), 2) AS avg_bpm,
                MIN(bpm) AS min_bpm,
                MAX(bpm) AS max_bpm,
                SUM(CASE WHEN bpm < 50.0 THEN 1 ELSE 0 END) AS z_low,
                SUM(CASE WHEN bpm >= 50.0 AND bpm <= 65.0 THEN 1 ELSE 0 END) AS z_optimal,
                SUM(CASE WHEN bpm > 65.0 AND bpm <= 80.0 THEN 1 ELSE 0 END) AS z_normal,
                SUM(CASE WHEN bpm > 80.0 AND bpm <= 95.0 THEN 1 ELSE 0 END) AS z_elevated,
                SUM(CASE WHEN bpm > 95.0 THEN 1 ELSE 0 END) AS z_high
            FROM heart_rate_records
            WHERE recorded_at_epoch >= ?
            """,
            (start_epoch,),
        ).fetchone()

        total_count = int(agg["total_count"] or 0)
        zone_counts = {
            "low": int(agg["z_low"] or 0),
            "optimal": int(agg["z_optimal"] or 0),
            "normal": int(agg["z_normal"] or 0),
            "elevated": int(agg["z_elevated"] or 0),
            "high": int(agg["z_high"] or 0),
        }
        filtered_count = total_count if zone_key == "all" else zone_counts[zone_key]
        total_pages = max(1, (filtered_count + effective_page_size - 1) // effective_page_size)
        effective_page = min(page, total_pages)
        offset = (effective_page - 1) * effective_page_size

        rows = db.execute(
            f"""
            SELECT id, recorded_at_epoch, bpm
            FROM heart_rate_records
            WHERE recorded_at_epoch >= ?{zone_clause}
            ORDER BY recorded_at_epoch {order_dir}, id {order_dir}
            LIMIT ? OFFSET ?
            """,
            (start_epoch, *zone_params, effective_page_size, offset),
        ).fetchall()

        records_for_rhr = []
        if include_rhr:
            rhr_sample_rows = db.execute(
                """
                SELECT recorded_at_epoch, bpm FROM heart_rate_records
                WHERE recorded_at_epoch >= ?
                ORDER BY recorded_at_epoch DESC
                LIMIT ?
                """,
                (start_epoch, RHR_MAX_QUERY_ROWS),
            ).fetchall()
            records_for_rhr = [{"recorded_at_epoch": r["recorded_at_epoch"], "bpm": r["bpm"]} for r in rhr_sample_rows]

    records = [serialize_hr_row(row) for row in rows]

    response: Dict[str, Any] = {
        "status": "ok",
        "count": len(records),
        "total_count": total_count,
        "filtered_count": filtered_count,
        "page": effective_page,
        "page_size": effective_page_size,
        "total_pages": total_pages,
        "has_next": effective_page < total_pages,
        "has_prev": effective_page > 1,
        "hours": hours,
        "limit": effective_page_size,
        "sort": sort_key,
        "zone": zone_key,
        "window_stats": {
            "total": total_count,
            "average": agg["avg_bpm"],
            "minimum": agg["min_bpm"],
            "maximum": agg["max_bpm"],
            "zone_counts": zone_counts,
        },
        "data": records,
    }

    if include_rhr:
        rhr = calculate_resting_heart_rate(records_for_rhr, sleep_start=start_t, sleep_end=end_t)
        response["resting_heart_rate"] = rhr["resting_heart_rate"] if rhr else None
        response["resting_heart_rate_details"] = rhr
        response["sleep_window"] = {"start": start_str, "end": end_str, "timezone": "Asia/Kolkata (IST)"}

    return response

@app.get("/api/stats")
def api_stats(
    request: Request,
    rhr_hours: int = Query(72, ge=1, le=8760),
    sleep_start: str = Query(DEFAULT_SLEEP_START),
    sleep_end: str = Query(DEFAULT_SLEEP_END),
):
    auth_error = require_read_auth(request)
    if auth_error is not None:
        return auth_error

    resolved, window_error = resolve_sleep_window(sleep_start, sleep_end)
    if window_error is not None or resolved is None:
        return window_error

    start_t, end_t, start_str, end_str = resolved
    rhr_start_epoch = int(datetime.now(IST).timestamp()) - (rhr_hours * 3600)

    with get_db() as db:
        row = db.execute(
            """
            SELECT
                COUNT(*) AS total,
                ROUND(AVG(bpm), 2) AS average,
                MIN(bpm) AS minimum,
                MAX(bpm) AS maximum,
                MIN(recorded_at_epoch) AS first_record,
                MAX(recorded_at_epoch) AS latest_record
            FROM heart_rate_records
            """
        ).fetchone()

        rhr_rows = db.execute(
            """
            SELECT recorded_at_epoch, bpm FROM heart_rate_records
            WHERE recorded_at_epoch >= ?
            ORDER BY recorded_at_epoch DESC
            LIMIT ?
            """,
            (rhr_start_epoch, RHR_MAX_QUERY_ROWS),
        ).fetchall()

    data = dict(row)
    data["first_record_ist"] = epoch_to_ist_12h(data["first_record"])
    data["latest_record_ist"] = epoch_to_ist_12h(data["latest_record"])

    records_for_rhr = [{"recorded_at_epoch": r["recorded_at_epoch"], "bpm": r["bpm"]} for r in rhr_rows]
    rhr = calculate_resting_heart_rate(records_for_rhr, sleep_start=start_t, sleep_end=end_t)

    return {
        "status": "ok",
        "data": data,
        "resting_heart_rate": rhr["resting_heart_rate"] if rhr else None,
        "resting_heart_rate_details": rhr,
        "rhr_window_hours": rhr_hours,
        "sleep_window": {"start": start_str, "end": end_str, "timezone": "Asia/Kolkata (IST)"},
    }

@app.get("/api/recent")
def api_recent(request: Request, limit: int = Query(20, ge=1, le=100)):
    auth_error = require_read_auth(request)
    if auth_error is not None:
        return auth_error

    with get_db() as db:
        rows = db.execute(
            """
            SELECT id, recorded_at_epoch, bpm
            FROM heart_rate_records
            ORDER BY recorded_at_epoch DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return {
        "status": "ok",
        "count": len(rows),
        "limit": limit,
        "data": [serialize_hr_row(row) for row in rows],
    }

@app.get("/", response_class=HTMLResponse)
def dashboard():
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        return HTMLResponse(
            content="<!doctype html><title>Unavailable</title><h1>Dashboard files are missing</h1>",
            status_code=500,
        )
    return FileResponse(index_file, media_type="text/html; charset=utf-8")

SAFE_STATUS_MESSAGES = {
    400: "Bad request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not found",
    405: "Method not allowed",
    413: "Request body too large",
    415: "Unsupported media type",
    422: "Request validation failed",
    429: "Too many requests",
}

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return error_response(422, "Request validation failed")

@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code >= 500:
        logger.warning("HTTP %s on %s", exc.status_code, request.url.path)
    return error_response(exc.status_code, SAFE_STATUS_MESSAGES.get(exc.status_code, "Request failed"))

@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled application exception on %s", request.url.path)
    return error_response(500, "Internal server error")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=HOST,
        port=PORT,
        reload=False,
        workers=1,
        server_header=False,
        date_header=True,
        proxy_headers=TRUST_PROXY,
        forwarded_allow_ips=",".join(TRUSTED_PROXY_IPS) or None,
    )
