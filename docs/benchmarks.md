# Benchmarks

Status as of **2026-10-23**. These are development-machine measurements for a
single local user. They are **not** Orange Pi measurements and must not be
quoted as a 2 GB memory or throughput budget.

## Environment

| Item | Value |
| --- | --- |
| Host | Windows 11 (10.0.26200), AMD64, 8 logical CPUs, 15.7 GB RAM |
| Python | 3.14.7 (venv) |
| FastAPI / Uvicorn / psutil | 0.161.1 / 0.54.0 / 7.2.2 |
| Node | 24.22.1 |
| Data | Local NTFS development directory |
| Load | One authenticated user with a dashboard open (summary polling), no other Aurora jobs, metrics interval 5 s |

The Orange Pi Zero 3 target (ARM64, 2 GB) has **not** been benchmarked.
`NOT RUN` is the correct status for every target row below.

## Method

- Server: `uvicorn --factory aurora_api.app:app_factory` on loopback, production
  frontend build served by the same process.
- API timings: `httpx` over loopback against a local instance; 20 requests for `/system/summary`, 10 for the other
  paths; one warm-up request discarded. Median and p95 are reported.
- Transfer: 32 MiB of incompressible random bytes uploaded as multipart form
  data and downloaded over loopback. Streamed to/from disk; not held in RAM by
  the server.
- Backup: one archive of the library (the 32 MiB file plus small files) written
  with `tar.gz` to the local backup folder; timing ends when the job reports
  `succeeded`. Verification re-reads the archive and checks SHA-256.
- Memory and CPU: `psutil` against the running server process after warm-up.
- Cold start: new temporary data directory, process spawn to the first `200`
  from `/api/health`.

## Results

### Startup and idle

| Metric | Development result |
| --- | --- |
| Cold start to first health response | **3.71 s** |
| Steady-state RSS | **73.7 MB** |
| Threads | 7 |
| Idle CPU | **2.3 %** of one machine (sampled over 2 s) |

Idle CPU includes the 5-second metrics collector, the automation runner, job
polling and one browser polling `/system/summary`. It is not a zero-work
baseline; close all browser tabs for a true idle reading.

### API latency (loopback, warm)

| Endpoint | Median | p95 | Response |
| --- | --- | --- | --- |
| `GET /api/v1/system/summary` | 16.0 ms | 18.9 ms | 2.8 KB |
| `GET /api/v1/system/history?range=1h` | 14.2 ms | 21.6 ms | 35.5 KB |
| `GET /api/v1/storage` | 13.1 ms | 16.7 ms | 2.0 KB |
| `GET /api/v1/storage/devices` | 11.7 ms | 19.0 ms | 1.1 KB |
| `GET /api/v1/files/list?root_id=library` | 13.8 ms | 14.6 ms | 1.9 KB |

The first dashboard request after a cold start was slower (~60 ms) because the
metrics cache and storage discovery were cold; subsequent requests are in the
table above. `/system/summary` is polled by the UI, so the warm figure is the
relevant one.

### Transfers and backups

| Operation | Size | Time | Throughput |
| --- | --- | --- | --- |
| Upload (HTTP multipart → disk) | 32 MiB | 0.35 s | **92.5 MiB/s** |
| Download (disk → HTTP) | 32 MiB | 0.29 s | **111.3 MiB/s** |
| Backup (`tar.gz`, local disk) | 32 MiB + small files, 7 members | 2.99 s | **10.7 MiB/s** |
| Integrity verification | same archive | 0.11 s | — |

The backup path is CPU-bound on gzip, not disk-bound; random data is close to
the worst case for compression. The transfer figures benefit from the NTFS
page cache and loopback networking and will be much lower over Wi-Fi and on the
board's USB bridge.

### Frontend

| Artifact | Size |
| --- | --- |
| JavaScript bundle | 302.97 KB raw / **87.88 KB gzip** |
| CSS bundle | 42.81 KB raw / **9.31 KB gzip** |
| Build | 48 modules, ~0.9 s on this machine |

## What these numbers do and do not show

They show that the API is not doing expensive work per request, that file
operations stream rather than buffering, and that the current UI payload is
small enough for a LAN browser. They do **not** establish that Aurora fits in
2 GB alongside Armbian, or that USB storage sustains these rates.

## Target-hardware measurements required

Run each row on the Orange Pi Zero 3 and record the result; do not copy the
development numbers.

| Scenario | How | Target result |
| --- | --- | --- |
| Idle RSS/CPU, no browser | `ps -o rss= -p $(pgrep -f aurora_api)` after 10 min | **NOT RUN** |
| Dashboard open, 5 min | same, with one browser polling | **NOT RUN** |
| Storage discovery, one USB drive | time `GET /api/v1/storage/devices` × 20 | **NOT RUN** |
| Upload over LAN | 1 GiB file from laptop, browser or `curl` | **NOT RUN** |
| Download over LAN | same file back | **NOT RUN** |
| Backup of 1 GiB library | Backup Centre job duration and peak RSS | **NOT RUN** |
| Restore of a filtered file | preview + restore duration | **NOT RUN** |
| Memory pressure | run with 256 MB/512 MB cgroup or `systemd` MemoryMax | **NOT RUN** |
| Cold boot to reachable UI | `systemd-analyze` plus first health response | **NOT RUN** |

Record the filesystem, USB bridge model, Wi-Fi/Ethernet link and ambient
temperature with the results. A single number without that context is not a
useful benchmark.
