# Changelog

All notable changes to `hr-hcwebhook-api` will be documented in this file.

## [1.0.0] - 2026-12-03

### Added
- FastAPI + SQLite WAL webhook server designed for [Health Connect Webhook](https://github.com/mcnaveen/health-connect-webhook/).
- High-throughput `POST /webhook` ingestion supporting `orjson`, automatic `gzip` decompression, background task batching (5,000-row chunks), SHA-256 deduplication, and 100,000+ (1 lakh+) record payloads tested on 1 GB and 2 GB RAM servers.
- Upgraded Resting Heart Rate (RHR) calculation engine supporting custom 12-hour AM/PM `Asia/Kolkata` (IST) sleep windows (`sleep_start`, `sleep_end`, `>= 15` min validation) with 1-minute median bucketing, edge trimming, 5-minute rolling median smoothing, IQR outlier filtering, P10–P25 plateau extraction, and recency-weighted multi-session averaging.
- Strict 12-hour AM/PM IST timestamps across all API endpoints (`/health`, `/webhook`, `/api/latest`, `/api/history`, `/api/stats`, `/api/recent`, `/admin/purge`) and the built-in web dashboard.
- Server-side paginated `/api/history` endpoint with `hours`, `page`, `page_size`, `sort` (`desc`/`asc`), `zone` filtering (`all`, `low`, `optimal`, `normal`, `elevated`, `high`), and full-window aggregate stats (`window_stats` and `zone_counts`).
- Responsive private web dashboard (`static/index.html`, `static/app.js`, `static/style.css`) with custom 12-hour IST sleep window controls saved in `localStorage`.
- Security and privacy hardening: constant-time API key verification, salted IP hashing, sliding-window rate limiting, strict CSP/security headers, automatic periodic retention purge, and `POST /admin/purge` with optional `VACUUM`.
- Complete repository documentation (`README.md`, `PRIVACY.md`, `SECURITY.md`, `CHANGELOG.md`, `LICENSE` GPL-3.0, `.env.example`, `requirements.txt`, `.gitignore`).
