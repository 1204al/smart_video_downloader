# youtube-smart-downloader

Mini-project that keeps your 3-step pipeline and adds:
- CLI commands (`download`, `metadata`, `clean`, `pipeline`)
- Persistent queue + worker (`queue.jsonl`, `results.jsonl`)
- FastAPI service (`POST /jobs`, `POST /jobs-file`, `GET /jobs/{job_id}`)

## Setup

```bash
uv sync
cp .env.example .env
```

## CLI commands

```bash
uv run download <input>
uv run metadata <input>
uv run clean <input>
uv run pipeline <input>
uv run worker
uv run service
uv run telegram-bot
uv run stack
```

`<input>` supports:
- YouTube URL
- YouTube ID
- path to local video file
- path to text file with one input per line

## Queue uniqueness rule

This project enforces `UNIQUE(input_source)` for active jobs (`queued` or `running`).
If the same input is already active, enqueue returns the existing job id instead of creating a duplicate.

## API

- `POST /jobs` with JSON `{ "input_source": "..." }`
- `POST /jobs-file` with multipart upload (one input per line)
- `GET /jobs/{job_id}`

## Mermaid diagrams

### System interaction

```mermaid
flowchart LR
    U["User"] --> TG["Telegram Bot"]
    U --> API["FastAPI Service"]
    TG --> API

    API --> Q["queue.jsonl"]
    W["Worker"] --> Q
    W --> R["results.jsonl"]
    W --> P["Pipeline"]

    P --> D["Step 1: download"]
    P --> M["Step 2: metadata"]
    P --> C["Step 3: clean"]

    TG --> J["GET /jobs/{job_id}"]
    J --> API
```

### Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: worker claim
    running --> done: success
    running --> queued: failed and attempts < MAX_ATTEMPTS
    running --> failed: failed and attempts >= MAX_ATTEMPTS
    done --> [*]
    failed --> [*]
```

## Debug mode (`.env`)

- `DEBUG=true` enables verbose logs
- `DEBUG=true` keeps intermediate artifacts (no-delete mode in download/clean steps), including temp directories and generated command scripts
- `DEBUG=true` uses lighter download quality (`test`) in pipeline
- default (`DEBUG=false`): clean step aggressively removes temp artifacts in `clean/` (`.tmp_*`, `*.ffmpeg_commands.sh`), including stale leftovers and failure artifacts, while preserving final `*.clean.*` outputs

## Tests

Run default tests (no real network/video processing):

```bash
uv run pytest
```

Run optional real-network metadata test for provided links in `tests/data/test_links.txt`:

```bash
RUN_REAL_LINK_TESTS=true uv run pytest -m network
```

## Telegram Bot

1. Configure in `.env`:
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_SERVICE_URL` (use your service port, e.g. `http://127.0.0.1:8011`)
- `TELEGRAM_WHITELIST_FILE` (default `telegram_whitelist.txt`)

2. Whitelist file format (`telegram_whitelist.txt`):
- one user id or username per line
- comments start with `#`
- if file has no user entries, bot accepts messages from everyone
- example template: `telegram_whitelist.txt.example`

3. Run:

```bash
uv run service --port 8011
uv run worker
uv run telegram-bot --service-url http://127.0.0.1:8011
```

One-command mode (runs all three together):

```bash
uv run stack --port 8011
```

Bot behavior:
- accepts text messages
- extracts YouTube URL/ID from message
- rejects non-whitelisted users
- replies if no YouTube input found
- enqueues to service (`POST /jobs`)
- notifies chat when job becomes `done` or `failed`
- logs every incoming message with user id (temporary diagnostic logging)
- uses local single-instance lock (`.telegram_bot.lock`) to prevent double local start
- if Telegram returns `Conflict`, bot logs a clear message and stops
