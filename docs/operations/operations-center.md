# ORISTERA Operations Center

## Runtime boundary

The recovery host collects a small production snapshot every five minutes over a dedicated SSH key from `72.56.239.25`. On production, that key is constrained to one root-owned snapshot command, with port forwarding, agent forwarding, PTY, and all other commands disabled. The snapshot contains host and container resource totals, image IDs/revisions, Web readiness, aggregate PostgreSQL/Redis counters, Celery ready/unacknowledged lengths, notification delivery counts, Doctor state, and backup-check state. LiveKit is queried using a short-lived `roomList` token made in process; only the number of active rooms is retained. The collector does not read task payloads, application rows, environment values, request logs, message contents, room names, or secrets.

The collector stores timestamped JSON under `/var/lib/oristera-ops`, keeps 30 days, and opens or recovers an incident only on a state transition. A failed production poll leaves the last sample marked stale; after ten minutes the primary server is `UNAVAILABLE`. `UNKNOWN` values remain visible and are never promoted to `HEALTHY`.

## Read-only API

`oristera-ops-api.service` listens only on `127.0.0.1:8765` on the recovery node. Its read-only page is reachable at `https://admin.boostudy.ru/__oristera-ops/` through the existing primary HTTPS endpoint and a certificate-verified TLS connection to the recovery host; no additional public listener or firewall rule is used. `/healthz` reports API process state and contains no infrastructure details. `/api/v1/*` requires an `Authorization: Bearer` token loaded by systemd from `/etc/oristera-ops/api-token`; tokens are not accepted in URLs. `POST` requests are rejected. The static page keeps the supplied token in tab memory only. Do not share the token or store it in a URL.

Supported resources are `summary`, `servers`, `services`, `incidents`, `resources`, `backups`, `deployments`, `environments`, `queues`, `livekit`, `telegram`, and `history`.

The summary includes explicit `status_reasons`. The mobile page shows Production, Admin, Sandbox, Demo, both servers, the active Web revision, latest backup ID and time, Celery counts, LiveKit room count, notification state, and active incidents. The bearer token remains in tab memory and the page does not store it in browser storage.

## Current state and limits

The API is deliberately loopback-only; the sole remote path is the authenticated, read-only HTTPS proxy under the Admin hostname. Keep port 8765 private and preserve certificate verification on the primary-to-recovery hop. A dashboard shell may load without a token, but infrastructure data requires the bearer token.

The read-only media metric lists active rooms without returning names or participants. It does not continuously probe RTP/TURN, because that would create media traffic; the latest isolated relay-only end-to-end test passed on 2026-12-14. The poller health and the durable Telegram delivery outbox are shown separately. Outbound dispatch is intentionally paused in the production Beat configuration. The latest recorded outbox counts are 0 pending/retry/processing, 39 cancelled, and 6 historical failures; no failed rows were retried, so stale messages cannot be sent automatically.

The latest complete backup is `r-a09.1-20261215T022042Z`; all six artifacts passed Drive streamed readback and full local restore at 66 seconds RTO. The 2026-12-15 03:38 UTC Operations Center snapshot is `HEALTHY`; production, Admin, Sandbox, and recovery probes are healthy, with no active incidents. A stale incident under the old metric name `primary.sandbox_worker_quarantined` was matched to the current healthy `primary.sandbox_worker` metric and closed through a timestamped recovery event; its original opening remains in history. Sandbox background tasks are limited to two end-to-end qualified task types: isolated Python code execution and in-app notification for QA data. Nine other registered task types are excluded by the worker allowlist. Admin and Sandbox databases remain at Alembic `f7b8c9d0e1f2` and do not have the Telegram outbox table; no broad schema migration or external Telegram delivery was enabled.

Outbound production Telegram delivery remains intentionally disabled. The latest recorded aggregate snapshot reported 0 pending/retry/processing rows and 6 historical failures; those failures remain unchanged and were not retried. Do not enable dispatch or retry them without a separate decision and review. The learning Telegram Poller is active as one instance and preserves pending updates.

A separate read-only owner diagnostics bot foundation is installed on the recovery node as `oristera-technical-bot.service`, but the unit is disabled and inactive because no separate BotFather token or owner allowlist has been configured. It has no production bot token, cannot execute shell commands, and exposes only GET resources from this API. Its transport, throttling, deduplication, and allowlist behavior are covered by mock tests.

The old host's external readiness timer remains a separate probe. `UNKNOWN` values remain visible and are never promoted to `HEALTHY`. The local bot health endpoint will be available only on `127.0.0.1:8766` after the owner chooses to configure and activate the separate bot.

For a local API check on the recovery host, use `curl http://127.0.0.1:8765/healthz`. To read an authenticated API resource, use a bearer token held in a protected local credential store. The owner needs to import the root-held Operations API token into the desired phone/browser password store once; never pass the token in command-line arguments, URLs, logs, or chat. No other owner action is needed for the current monitoring services.
