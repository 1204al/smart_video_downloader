from __future__ import annotations

import argparse
import asyncio
import fcntl
import logging
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from telegram import Update
from telegram.error import Conflict
from telegram.ext import Application, ApplicationBuilder, CommandHandler, ContextTypes, MessageHandler, filters

from env import load_env_file
from logging_utils import setup_logger
from telegram_whitelist import TelegramWhitelist, load_whitelist

YOUTUBE_ID_RE = re.compile(r"\b([A-Za-z0-9_-]{11})\b")
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


class TelegramBotRuntime:
    def __init__(
        self,
        *,
        service_base_url: str,
        whitelist: TelegramWhitelist,
        logger: logging.Logger,
        poll_seconds: float,
    ) -> None:
        self.service_base_url = service_base_url.rstrip("/")
        self.whitelist = whitelist
        self.logger = logger
        self.poll_seconds = max(0.5, poll_seconds)
        self._watch_tasks: dict[str, asyncio.Task[None]] = {}

    @staticmethod
    def extract_youtube_input(text: str) -> str | None:
        if not text:
            return None

        for match in URL_RE.findall(text):
            cleaned = match.rstrip(").,;!?\"")
            try:
                host = (urlparse(cleaned).netloc or "").lower()
            except Exception:
                continue
            if "youtube.com" in host or "youtu.be" in host:
                return cleaned

        id_match = YOUTUBE_ID_RE.search(text)
        if id_match:
            return id_match.group(1)

        return None

    async def enqueue_job(self, input_source: str) -> list[str]:
        url = f"{self.service_base_url}/jobs"
        timeout = httpx.Timeout(connect=10.0, read=20.0, write=20.0, pool=20.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json={"input_source": input_source})
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
            return [str(item) for item in (payload.get("job_ids") or [])]

    async def get_job(self, job_id: str) -> dict[str, Any]:
        url = f"{self.service_base_url}/jobs/{job_id}"
        timeout = httpx.Timeout(connect=10.0, read=20.0, write=20.0, pool=20.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
            return payload

    async def watch_job_until_complete(self, *, app: Application, chat_id: int, job_id: str) -> None:
        try:
            while True:
                try:
                    job = await self.get_job(job_id)
                except Exception as exc:
                    self.logger.warning("Failed polling job status job_id=%s error=%s", job_id, exc)
                    await asyncio.sleep(self.poll_seconds)
                    continue

                status = str(job.get("status") or "").lower()
                if status == "done":
                    await app.bot.send_message(
                        chat_id=chat_id,
                        text=f"Done: job {job_id}",
                    )
                    return

                if status == "failed":
                    error = str(job.get("error") or "unknown error")
                    short_error = error[-800:]
                    await app.bot.send_message(
                        chat_id=chat_id,
                        text=f"Failed: job {job_id}\n{short_error}",
                    )
                    return

                await asyncio.sleep(self.poll_seconds)
        finally:
            self._watch_tasks.pop(job_id, None)

    def maybe_watch_job(self, *, app: Application, chat_id: int, job_id: str) -> None:
        if job_id in self._watch_tasks:
            return
        task = asyncio.create_task(self.watch_job_until_complete(app=app, chat_id=chat_id, job_id=job_id))
        self._watch_tasks[job_id] = task


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Telegram bot: parse YouTube links and enqueue jobs")
    parser.add_argument(
        "--whitelist-file",
        default=os.getenv("TELEGRAM_WHITELIST_FILE", "telegram_whitelist.txt"),
        help="Whitelist file path",
    )
    parser.add_argument(
        "--service-url",
        default=os.getenv("TELEGRAM_SERVICE_URL", "http://127.0.0.1:8000"),
        help="Service base URL (e.g. http://127.0.0.1:8011)",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=float(os.getenv("TELEGRAM_STATUS_POLL_SECONDS", "3")),
        help="Polling interval for job status updates",
    )
    parser.add_argument(
        "--lock-file",
        default=os.getenv("TELEGRAM_LOCK_FILE", ".telegram_bot.lock"),
        help="Single-instance lock file for telegram bot",
    )
    return parser.parse_args()


def acquire_single_instance_lock(lock_file: Path) -> object:
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = lock_file.open("a+", encoding="utf-8")
    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError(
            f"Another telegram-bot instance is already running (lock: {lock_file})."
        ) from exc
    return lock_fd


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    runtime: TelegramBotRuntime = context.application.bot_data["runtime"]
    text = (
        "Send YouTube link or ID.\n"
        "I will enqueue it to the service and notify when done/failed."
    )
    if update.message:
        await update.message.reply_text(text)
    runtime.logger.info("/start from user_id=%s username=%s", update.effective_user.id if update.effective_user else None, update.effective_user.username if update.effective_user else None)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    runtime: TelegramBotRuntime = context.application.bot_data["runtime"]

    message = update.message
    user = update.effective_user
    if message is None or user is None:
        return

    user_id = user.id
    username = user.username
    text = message.text or ""

    # Temporary diagnostic log requested by user.
    runtime.logger.info("Incoming message user_id=%s username=%s text=%r", user_id, username, text[:400])

    if not runtime.whitelist.is_allowed(user_id, username):
        runtime.logger.info("Rejected by whitelist user_id=%s username=%s", user_id, username)
        await message.reply_text("Access denied. You are not in whitelist.")
        return

    youtube_input = runtime.extract_youtube_input(text)
    if not youtube_input:
        await message.reply_text("No YouTube link/ID found in message.")
        return

    try:
        job_ids = await runtime.enqueue_job(youtube_input)
    except Exception as exc:
        runtime.logger.error("Failed enqueue user_id=%s input=%s error=%s", user_id, youtube_input, exc)
        await message.reply_text(f"Failed to enqueue: {exc}")
        return

    if not job_ids:
        await message.reply_text("Service returned no job_id.")
        return

    await message.reply_text("Enqueued:\n" + "\n".join(job_ids))

    chat_id = message.chat_id
    for job_id in job_ids:
        runtime.maybe_watch_job(app=context.application, chat_id=chat_id, job_id=job_id)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    runtime: TelegramBotRuntime = context.application.bot_data["runtime"]
    if isinstance(context.error, Conflict):
        runtime.logger.error(
            "Telegram Conflict: another getUpdates consumer uses this token. "
            "Stop the other bot instance and restart."
        )
        context.application.stop_running()
        return
    runtime.logger.exception("Unhandled telegram bot error: %s", context.error)


def main() -> None:
    load_env_file(Path(".env"))
    args = parse_args()

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN in environment or .env")

    debug = str(os.getenv("DEBUG", "")).strip().lower() in {"1", "true", "yes", "on"}
    logger = setup_logger("telegram-bot", debug)

    whitelist = load_whitelist(Path(args.whitelist_file))
    logger.info(
        "Telegram bot starting service_url=%s whitelist_ids=%s whitelist_usernames=%s",
        args.service_url,
        len(whitelist.user_ids),
        len(whitelist.usernames),
    )

    runtime = TelegramBotRuntime(
        service_base_url=args.service_url,
        whitelist=whitelist,
        logger=logger,
        poll_seconds=args.poll_seconds,
    )

    lock_fd = acquire_single_instance_lock(Path(args.lock_file))

    app = ApplicationBuilder().token(token).build()
    app.bot_data["runtime"] = runtime
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    try:
        app.run_polling(allowed_updates=Update.ALL_TYPES)
    finally:
        try:
            fcntl.flock(lock_fd.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fd.close()


if __name__ == "__main__":
    main()
