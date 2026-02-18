from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from env import load_env_file

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run service + worker + telegram bot in one command"
    )
    parser.add_argument("--host", default=os.getenv("SERVICE_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("SERVICE_PORT", "8000")))
    parser.add_argument(
        "--service-url",
        default=None,
        help="Service URL for telegram bot (default: http://127.0.0.1:<port>)",
    )
    parser.add_argument(
        "--whitelist-file",
        default=os.getenv("TELEGRAM_WHITELIST_FILE", "telegram_whitelist.txt"),
        help="Whitelist file for telegram bot",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=float(os.getenv("TELEGRAM_STATUS_POLL_SECONDS", "3")),
    )
    parser.add_argument(
        "--service-start-delay",
        type=float,
        default=1.2,
        help="Seconds to wait after service start before worker/bot",
    )
    return parser.parse_args()


def _terminate_processes(processes: list[subprocess.Popen[bytes]]) -> None:
    for proc in processes:
        if proc.poll() is None:
            proc.terminate()

    deadline = time.time() + 8.0
    for proc in processes:
        if proc.poll() is not None:
            continue
        timeout = max(0.1, deadline - time.time())
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> None:
    load_env_file(Path(".env"))
    args = parse_args()

    if not os.getenv("TELEGRAM_BOT_TOKEN"):
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN before running stack")

    service_url = args.service_url or f"http://127.0.0.1:{args.port}"

    base_env = os.environ.copy()
    py = sys.executable

    service_cmd = [
        py,
        "-m",
        "cli.service",
        "--host",
        args.host,
        "--port",
        str(args.port),
    ]
    worker_cmd = [
        py,
        "-m",
        "cli.worker",
    ]
    bot_cmd = [
        py,
        "-m",
        "cli.telegram_bot",
        "--service-url",
        service_url,
        "--whitelist-file",
        args.whitelist_file,
        "--poll-seconds",
        str(args.poll_seconds),
    ]

    processes: list[subprocess.Popen[bytes]] = []
    try:
        service_proc = subprocess.Popen(service_cmd, env=base_env)
        processes.append(service_proc)
        time.sleep(max(0.0, args.service_start_delay))

        worker_proc = subprocess.Popen(worker_cmd, env=base_env)
        processes.append(worker_proc)

        bot_proc = subprocess.Popen(bot_cmd, env=base_env)
        processes.append(bot_proc)

        print(
            "Stack started. Press Ctrl+C to stop all. "
            f"service={service_url} pids={[p.pid for p in processes]}"
        )

        while True:
            for proc in processes:
                code = proc.poll()
                if code is not None:
                    if code == 0:
                        print(f"Child process exited pid={proc.pid} code=0. Stopping stack...")
                        return
                    raise RuntimeError(f"Child process exited early pid={proc.pid} code={code}")
            time.sleep(0.8)

    except KeyboardInterrupt:
        print("Stopping stack...")
    finally:
        _terminate_processes(processes)


if __name__ == "__main__":
    main()
