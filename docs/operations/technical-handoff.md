# R-A09.2 — Technical Handoff

Обновлено: 15 декабря 2026, 00:56 UTC. Источник фактических полей — [Infrastructure Registry](infrastructure-registry.json) и [Production Release Manifest](production-release-manifest.json).

## Runtime topology

```mermaid
flowchart LR
  Client[Clients] --> Edge[Nginx TLS on production]
  Edge --> Green[Web Green a09 · active]
  Edge --> Blue[Web Blue 850d · rollback]
  Edge --> Admin[Admin Web · DB/Redis Admin]
  Edge --> Sandbox[Sandbox Web · DB/Redis Sandbox]
  Edge --> LK[LiveKit 1.13.10]
  Green --> PG[(PostgreSQL 17.8 · one writer)]
  Green --> RProd[(Production Redis · noeviction)]
  Worker[Celery Worker 212] --> RProd
  Beat[Celery Beat 212] --> RProd
  Poller[Telegram Poller 6102] --> RProd
  Sandbox --> RSandbox[(Sandbox Redis · isolated)]
  Admin --> RAdmin[(Admin Redis · isolated)]
  Recovery[Recovery host] -->|forced read-only SSH telemetry| Green
  Recovery --> API[Operations API 127.0.0.1:8765]
  Edge -->|HTTPS proxy| API
```

Production PostgreSQL contains separate `boostudy_prod`, `boostudy_admin`, and `boostudy_sandbox` databases with separate runtime roles. Production, Admin, and Sandbox Redis use separate containers, ACL files, AOF-backed named volumes, and non-overlapping networks. Production Redis has `maxmemory=256 MiB`, `noeviction`, and a 512 MiB cgroup cap; Admin and Sandbox each have 64 MiB `maxmemory`, `noeviction`, and 128 MiB cgroup caps. Queues and durable realtime keys are not evictable.

### Active versions and storage

- Web: Green `a09b78aa4e342806127d8da01e34932f71e32abc`, port 8002. Independent Blue image `850d65985095a1b811718d8ea9265f52fe0e1196`, port 8001. Same-release Green reserve image retained separately.
- Worker and Beat: `212756fa96ead34f8d941329da7a85fec43ed252`, one instance each. Current Green/Worker register the same 16 tasks; `persist_cached_board_snapshot_task(lesson_id, target_revision)` matches the active producer payload. Blue registers 15 tasks and cannot produce that extra task.
- Poller: `6102e5116281a2296bbf2446d08e538485dc342d`, one instance, `drop_pending_updates=false`, inline dispatcher disabled.
- PostgreSQL `17.8`; Redis `7-alpine`; LiveKit `1.13.10`; Python sandbox controller `2026-12-a01-v1`. Admin and Sandbox images are immutable `r-a09.2-f7-privileges-20261214`, both at schema head `f7b8c9d0e1f2`.
- 13 containers run. The separate Sandbox Celery Worker is exited with `restart=no`, not active. The four named Docker volumes are PostgreSQL plus the three Redis volumes. Nine unreferenced anonymous volumes remain preserved; four contain small `boostudy_prod` databases plus `postgres`, one catalog listing contained only `postgres` but its user relations are unknown, and four are empty. They were created near the migration rehearsal window and appear rehearsal-related, but lineage is unproven; do not remove them.
- Production Blue/Green share only `/opt/boostudy/uploads`. Admin and Sandbox each have their own upload and static-upload directories. Their shared `/opt/boostudy/data` and `/opt/boostudy/scripts` bind mounts are read-only. Beat keeps its schedule under `/opt/boostudy-infra/state/celerybeat`.

## Deployment and rollback

The production helper is installed as `/usr/local/sbin/boostudy-deploy-bluegreen` and uses `/opt/boostudy-release`, one global non-blocking lock, exact Web/DB/Redis/Worker/Beat/Poller image snapshots, `/ready`, HTTPS smoke checks, and retains the old slot through the observation window. Mutating operations must be started through `/usr/local/sbin/boostudy-release-async` (`root:root`, `0750`, SHA-256 `33a5376605df08630d1fc5a6585ee6808d7b7820faba37b5aa01987a562a6c34`); it runs them as a transient systemd service so SSH disconnects do not terminate an in-progress release. The wrapper's self-check passed with exact exit code 0; a disconnect persistence check completed successfully; an intentionally nonexistent branch stopped before build or traffic change, reported exit code 128, and Green remained active with HTTPS `/ready` 200. Do not edit the live release checkout or run an ad hoc Compose update.

Green→Blue→Green was actually exercised. Blue stayed active more than 15 minutes; `/health`, `/ready`, and `/login` returned HTTP 200 after both switches. One PostgreSQL writer remained; Worker, Beat, and Poller did not change; no DNS change or migration occurred. This qualifies rollback of Web for the recorded runtime bundle.

The active runtime bundle is Web a09 + Worker/Beat 212 + Poller 6102. The helper deliberately rejects runtime-sensitive candidates without an exact task/payload/schema qualification. A future release that changes Worker, Beat, or Poller still needs a bundle candidate, task-registration and serialization checks, schema review, safe singleton transition, and a tested recovery path. R-A05.7 is not a dependency for the current bundle; exclude unaccepted Canvas Pro. Do not roll the Worker back to an image missing any queued task contract.

## Admin, Sandbox, Demo

Admin and Sandbox `/ready` return 200 with PostgreSQL, migrations, Redis, schema, and Socket.IO checks. Isolated QA logins and protected Admin/Sandbox user flows passed. Their current readiness and data separation are verified. The Sandbox background Worker stays quarantined because a task-specific worker/schema compatibility path has not been qualified on an isolated copy; do not start its exited container or mass-upgrade the Sandbox database. Tutor Core is STRICT NO-TOUCH. Demo Experience is intentionally disabled; `demo.boostudy.ru` returns 404 with valid TLS and does not alias production data.

## Operations and Telegram

The recovery host provides the five-minute telemetry collector, transition-only incident history, external readiness timer, and authenticated read-only Operations API bound to `127.0.0.1:8765`. Production telemetry uses a source-restricted forced SSH command. The primary metrics do not include task payloads, user rows, room names, message bodies, or secrets. LiveKit reports only active room count; RTP/TURN is checked only in isolated end-to-end sessions.

Production Learning Telegram Poller is a single instance. Automatic outbound dispatch is paused by `TELEGRAM_DELIVERY_DISABLED=1` on Beat and `TELEGRAM_INLINE_DISPATCHER_ENABLED=false` on the Poller. Three 2–7-day-old pending rows contained lesson-completion notices despite `kind=lesson_scheduled`; they had no lesson reference or linked in-app notification, so their status was changed to `cancelled` while payloads were retained. Six historical `achievement` failures remain terminal: all have one attempt and the same generic stored fallback `telegram rejected message`, but no underlying transport/API error code. They were not retried because the external delivery outcome is ambiguous. No messages were sent during this work.

The future owner diagnostics bot is implemented in `scripts/ops/telegram_technical_bot.py`. It exposes only allowlisted read-only API summaries to private chats from the owner ID allowlist, persists update offsets/deduplication state with mode 0600, throttles per owner, handles bounded retries, and serves `/healthz` only on loopback `127.0.0.1:8766`. Its systemd unit is installed on recovery but disabled; no separate token or owner IDs were created. Mock transport tests use no external Telegram connection.

## Backup, restore, capacity

The latest complete backup is `r-a09.1-20261214T212354Z`. It contains six encrypted files; the Drive uploader completed full streamed size/MD5/SHA-256 readback. `release.txt` records active Web `a09b78aa`, checkout `850d6598`, and `pg_dumpall 17.8`. The full local restore of this exact set passed in 72 seconds under `MemoryMax=6G`, `MemorySwapMax=0`, isolated sockets, and tmpfs: 3 databases, 411 tables, 397,297 rows, 10 roles, 3 memberships, 3 DB ACLs, 382 sequences, 1,411 relation ACLs, 5,863 non-expired Redis keys, 669 user files, and 196 configuration files. Temporary restore data was removed; GPG source files were retained.

The 8 vCPU/16 GiB production host sample at `2026-12-14T21:30:42Z` had 13 running containers using about 1.81 GiB and 12.53 GiB MemAvailable. Beat used 182/256 MiB, Poller 170/256 MiB, Worker 300/1536 MiB, PostgreSQL 338/3072 MiB. This point sample is not a production load test. Isolated Redis saturation verified `noeviction` rejects an oversized write and preserves sentinel data; bounded production `/ready` probing and relay-only TURN WebRTC media transfer passed.

## Automated checks and limits

The infrastructure and operations unit suite passes 36 tests; Python compilation, shell syntax, JSON parsing, systemd unit verification, and `git diff --check` pass. Automated Infrastructure Doctor runs read-only; its latest stored report passes 118 of 119 checks with zero runtime errors. The sole `UNKNOWN` is the source revision of the deliberately quarantined Sandbox Worker image. Overall status remains `DEGRADED` because the registered baseline is `INCOMPLETE`.

Known limits: the Sandbox asynchronous worker remains unavailable; nine historical anonymous volumes are intentionally retained with unknown origin; full-disk encryption of the separate NTFS KeePassXC copy is unverified; mobile dashboard use requires the owner to import the root-held Operations API token once. Historical recovery images without Git labels remain preserved and are not candidates for current production.
