# Privacy Policy

`hr-hcwebhook-api` is a self-hosted, local-first personal heart rate webhook server and dashboard.

## Data Storage & Ownership

- **100% Self-Hosted:** All heart rate readings and webhook ingestion logs are stored exclusively in the local SQLite database configured by `DATABASE_PATH` on your own server.
- **No Third-Party Tracking or Cloud Sync:** The backend does not include ads, analytics SDKs, crash reporters, or external telemetry. No health data is ever sent to the author or any third-party service.
- **Dashboard Font Note:** The default `static/index.html` loads the `Geist Mono` font from `fonts.googleapis.com` / `fonts.gstatic.com`. If you want strict zero-external-requests offline rendering, remove those `<link>` tags from `static/index.html` and tighten `style-src` / `font-src` in `CSP_POLICY`.

## What Data Is Stored

1. **Heart Rate Records (`heart_rate_records`):**
   - Timestamp (`recorded_at`, `recorded_at_epoch`, `received_at`, `received_at_epoch`)
   - Heart rate measurement (`bpm`)
   - Deduplication hash (`record_hash`)
   - Optional client metadata (`app_version`, `source_timestamp`)
2. **Webhook Audit Logs (`webhook_events`):**
   - Salted SHA-256 prefix of the client IP (`source_ip_hash` — plaintext IP addresses are never written to the database)
   - Batch record/inserted counts, status, timestamp, and optional error summary
3. **Browser Local Preferences (`localStorage`):**
   - The web dashboard stores only your selected custom 12-hour sleep window (`sleep_start`, `sleep_end`) locally in the browser under `heart_rhr_sleep_window_12h_v2`.

## Data Retention & Deletion

- **Automatic Expiration:** When `RETENTION_DAYS` is greater than `0`, readings and webhook audit logs older than the configured number of days are automatically purged at startup and every `PURGE_INTERVAL_SECONDS`.
- **Manual Deletion:** You can purge old records and compact the database at any time using `POST /admin/purge?days=<N>&vacuum=true`, or delete the SQLite database files (`heart_rate.db`, `heart_rate.db-wal`, `heart_rate.db-shm`) directly from disk.

## Medical Disclaimer

This software is provided for personal wellness tracking only and is **not a medical device**. It should not be used to diagnose, treat, cure, or prevent any medical condition.
