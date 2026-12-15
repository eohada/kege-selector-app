# LiveKit isolated multi-room load — 2026-12-15

## Scope

This was a bounded SFU media-flow profile, not an application lesson or production capacity test. The clients used LiveKit CLI 2.20.2 against an ephemeral QA LiveKit server running the same immutable image as production: sha256:89ca9ce0791e18d6e03bf6e2c49ceb27e1c754eae8bd50c989386c1a5963791a.

Each room ran for 30 seconds after connection with two synthetic participants: one publisher sent both audio and video, and one subscriber received both tracks. Video was low resolution, VP8, without simulcast.

| Parallel rooms | Participants | Room-session logs | Media result |
| ---: | ---: | ---: | --- |
| 1 | 2 | 1 | Pass |
| 5 | 10 | 5 | Pass |
| 10 | 20 | 10 | Pass |
| 25 | 50 | 25 | Pass |

All 41 session logs contain both audio and video subscriber summaries (2/2 tracks), zero packet loss, and zero subscriber errors.

## Isolation and limits

- QA LiveKit ran on a Docker internal network with no published ports, persistent volumes, or production application data.
- The server container was read-only except a 32 MiB tmpfs, capped at 1.5 CPU and 1.5 GiB RAM; memory-swap equaled memory.
- The load generator ran in a transient systemd scope capped at 2 CPU and 2 GiB RAM with MemorySwapMax=0.
- The generated API credential was held in a mode-0600 /run configuration file and removed by cleanup.
- Production LiveKit was not the test target. Its configuration, Redis, application containers, databases, and limits were not changed.
- Before and after every profile the production room count was zero and all /ready checks passed. Readiness stayed HTTP 200 during the run. Available host memory stayed above 11.4 GiB; the highest observed load average sample was 2.79 on the 8-vCPU host. No production limit was changed.

## Cleanup qualification

The media profiles all completed, but the orchestration command exited 1 because its final `ListRooms` check still saw idle QA room records after 18 seconds. LiveKit's documented default `departure_timeout` is 20 seconds after the last participant leaves, so an 18-second check is premature unless the room explicitly overrides that value. The artifacts do not record the per-room override; treat expiry as inconclusive, not as evidence of a LiveKit failure. A repeat should set `departure_timeout=5` for QA rooms and poll for at least 15 seconds, or keep the default and poll for at least 30 seconds. Do not change production timeout settings for this test. The cleanup trap removed the QA container and private network; a post-run inventory found no QA containers, networks, or temporary config directories. The stop request sent after observing load average 2.79 arrived after the 25-room profile had already completed, so that profile was not interrupted. The 2.5 load-average guard was checked between profiles rather than continuously; treat 2.79 as an observed sample, not a threshold-enforced abort.

Logs: ./oristera-qa-lk-20261215T191521Z-1969758/
