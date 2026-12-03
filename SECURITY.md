# Security Policy

## Built-In Security Controls

- **Constant-Time Authentication:** All API keys (`WEBHOOK_API_KEY`, `DASHBOARD_API_KEY`, `ADMIN_API_KEY`) require a minimum length of 32 characters and are verified using `hmac.compare_digest` to prevent timing attacks.
- **Salted IP Hashing:** Client IP addresses are hashed with `IP_HASH_SALT` (`SHA-256`) before being stored in `webhook_events` or used for rate-limit buckets.
- **Rate Limiting:** In-memory sliding-window rate limiting runs per hashed IP on `/webhook` and `/admin/purge` before processing payloads.
- **Request & Payload Bounds:** Enforces `MAX_BODY_BYTES` both via `Content-Length` middleware and after gzip decompression, plus `MAX_RECORDS_PER_REQUEST` and physiological BPM bounds (`20`–`250`).
- **Hardened HTTP Headers:** Applies strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cross-Origin-*` isolation headers, `Permissions-Policy`, `X-Robots-Tag: noindex, nofollow`, `Cache-Control: no-store` on API routes, and optional 2-year HSTS (`FORCE_HTTPS_HEADERS=1`).
- **Reduced Attack Surface:** Interactive Swagger/ReDoc/OpenAPI endpoints (`/docs`, `/redoc`, `/openapi.json`) are disabled, `Server` headers are stripped, and exception handlers return generic sanitized messages.
- **Filesystem Hardening:** Automatically enforces `0700` on the database directory and `0600` on the SQLite database file.

## Production Deployment Checklist

1. Generate unique 64-character hex secrets (`openssl rand -hex 32`) for `WEBHOOK_API_KEY`, `DASHBOARD_API_KEY`, `ADMIN_API_KEY`, and `IP_HASH_SALT`.
2. Never commit `.env` or SQLite database files to Git. Keep `.env` at `chmod 600`.
3. Bind to `HOST=127.0.0.1` and terminate HTTPS/TLS at a reverse proxy (Nginx, Caddy, Traefik, or Cloudflare Tunnel).
4. Set `ALLOWED_HOSTS` to your exact hostname(s) instead of `*`.
5. Only enable `TRUST_PROXY=1` when `TRUSTED_PROXY_IPS` is explicitly restricted to your proxy's IP (e.g., `127.0.0.1`).
6. Enable `FORCE_HTTPS_HEADERS=1` only after verifying HTTPS works reliably on your domain.
7. Run the service under a dedicated non-root user.

## Reporting a Vulnerability

If you discover a security vulnerability in `hr-hcwebhook-api`:

- **Do not** open a public issue with exploit details.
- Report it privately via GitHub Security Advisories at [https://github.com/mskian/hr-hcwebhook-api/security/advisories/new](https://github.com/mskian/hr-hcwebhook-api/security/advisories/new).
- Include reproduction steps, affected endpoint/configuration, and potential impact. Reports are reviewed promptly and patched in a coordinated release.
