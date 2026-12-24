#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import importlib
import sys

STATIC_ADMIN_IDS: list[int] = [978173501]


"""
╔══════════════════════════════════════════════════════════════════════╗
║       ALL-IN-ONE TELEGRAM MEDIA & CLOUD TOOL  v5.0                  ║
╠══════════════════════════════════════════════════════════════════════╣
║  All input is taken via the Telegram Bot — no terminal prompts       ║
╠══════════════════════════════════════════════════════════════════════╣
║  Bot commands:                                                        ║
║   /start    — register & welcome (requires admin approval)           ║
║   /approve <id>  — admin: approve a pending user                     ║
║   /reject  <id>  — admin: reject a pending user                      ║
║   /channels — list all channels the userbot is in                    ║
║   /download — download media from a channel                          ║
║   /forward  — re-upload all media between two channels               ║
║   /pause  (ps) — pause current download/forward job                  ║
║   /resume (rm) — resume paused job                                   ║
║   /stop   (so) — stop & discard current job                          ║
║   /status      — show current job progress                           ║
║   /cancel      — cancel wizard conversation                          ║
╠══════════════════════════════════════════════════════════════════════╣
║  Install:                                                             ║
║   pip install telethon pyTelegramBotAPI aiohttp requests tqdm cryptography python-dotenv ║
╚══════════════════════════════════════════════════════════════════════╝

KEY CHANGES vs v4:
  • Admin approval workflow — new users must be approved before use
  • Admins have unlimited rate-limit (bypass RATE_LIMIT)
  • /channels lists chats; select by row number in wizards
  • Entity resolution fixed: handles -100xxxxxxxxxx supergroup IDs,
    plain integers, @usernames, and row-number shortcuts
  • /download asks "how many videos?" and saves progress
    to the bot chat (DB-backed) so you can check last downloaded video
  • 60-second cooldown after every 5 downloads
  • /pause (ps), /resume (rm), /stop (so) for running jobs
  • Duplicate-skip via DB (never re-download same msg_id)
  • Per-job status messages updated live in bot chat
"""

# ══════════════════════════════════════════════════════════════════════
# STDLIB
# ══════════════════════════════════════════════════════════════════════
import asyncio
import base64
import concurrent.futures
import hashlib
import hmac
import json
import logging
import math
import os
import random
import re
import secrets
import shutil
import sqlite3
import struct
import sys
import tempfile
import queue
import threading
import time
import zipfile
try:
    import py7zr
except ImportError:
    py7zr = None

from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Optional, Sequence
import urllib.parse

stdout: Any = sys.stdout
stderr: Any = sys.stderr
if hasattr(stdout, "reconfigure"):
    stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(stderr, "reconfigure"):
    stderr.reconfigure(encoding="utf-8", errors="replace")

# ══════════════════════════════════════════════════════════════════════
# THIRD-PARTY
# ══════════════════════════════════════════════════════════════════════
_REQUIRED_DEPS = (
    ("requests", "requests"),
    ("urllib3", "urllib3"),
    ("aiohttp", "aiohttp"),
    ("telebot", "pyTelegramBotAPI"),
    ("telethon", "telethon"),
    ("dotenv", "python-dotenv"),
    ("cryptography", "cryptography"),
    ("Crypto", "pycryptodome"),
)


def _is_notebook_or_colab() -> bool:
    return bool(
        os.path.exists("/content")
        or os.environ.get("COLAB_RELEASE_TAG")
        or os.environ.get("JPY_PARENT_PID")
        or "google.colab" in sys.modules
        or "ipykernel" in sys.modules
        or os.environ.get("AUTO_INSTALL_DEPS") == "1"
    )


def _find_missing_deps(deps: tuple[tuple[str, str], ...] = _REQUIRED_DEPS) -> list[str]:
    missing: list[str] = []
    for _mod, _pkg in deps:
        try:
            importlib.import_module(_mod)
        except ImportError:
            missing.append(_pkg)
    return missing


_missing_deps = _find_missing_deps()
if _missing_deps and __name__ == "__main__" and os.environ.get("_AGY_VENV_REEXEC") != "1":
    _base_dir = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    _venv_dir = os.path.abspath(os.path.join(_base_dir, ".venv"))
    if os.path.abspath(sys.prefix) != _venv_dir:
        for _venv_py in (
            os.path.join(_venv_dir, "bin", "python"),
            os.path.join(_venv_dir, "Scripts", "python.exe"),
        ):
            if os.path.isfile(_venv_py):
                os.environ["_AGY_VENV_REEXEC"] = "1"
                os.execv(_venv_py, [_venv_py, *sys.argv])

if _missing_deps and _is_notebook_or_colab():
    import subprocess
    _to_install = list(_missing_deps)
    if os.path.exists("/content"):
        try:
            importlib.import_module("cryptg")
        except ImportError:
            _to_install.append("cryptg")
    print(f"[setup] Installing missing packages: {', '.join(_to_install)} ...", flush=True)
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", *_to_install])
    importlib.invalidate_caches()
    _missing_deps = _find_missing_deps()

if _missing_deps:
    _pkg_args = " ".join(_missing_deps)
    raise ImportError(
        f"Missing required package(s): {', '.join(_missing_deps)}. "
        f"Activate .venv or run: pip install {_pkg_args}"
    )

import requests
from requests.adapters import HTTPAdapter
import urllib3
from urllib3.util.retry import Retry
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

import aiohttp

import telebot
from telebot import apihelper
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton, BotCommand

from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon.tl import types as tl_types

try:
    from tqdm.asyncio import tqdm as async_tqdm
except ImportError:
    async_tqdm = None


# ══════════════════════════════════════════════════════════════════════
# SECTION 1 — CONFIGURATION  (edit .env)
# ══════════════════════════════════════════════════════════════════════

try:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:
    _BASE_DIR = os.path.abspath(os.getcwd())

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_BASE_DIR, ".env"))
except ImportError:
    pass

try:
    from cryptography.fernet import Fernet  # type: ignore
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

def get_or_create_fernet_key():
    if not HAS_CRYPTO:
        return b"DUMMY_KEY"
    key = os.environ.get("FERNET_KEY")
    if not key:
        key = Fernet.generate_key().decode()
        env_path = os.path.join(_BASE_DIR, ".env")
        try:
            from dotenv import set_key
            set_key(env_path, "FERNET_KEY", key)
        except ImportError:
            with open(env_path, "a", encoding="utf-8") as f:
                f.write(f"\nFERNET_KEY={key}\n")
        os.environ["FERNET_KEY"] = key
    return key.encode()

FERNET = Fernet(get_or_create_fernet_key()) if HAS_CRYPTO else None

def encrypt_credential(text: str) -> str:
    if not HAS_CRYPTO or not FERNET:
        return text
    return FERNET.encrypt(text.encode()).decode()

def decrypt_credential(cipher: str) -> str:
    if not HAS_CRYPTO or not FERNET:
        return cipher
    try:
        return FERNET.decrypt(cipher.encode()).decode()
    except Exception:
        # If this isn't actually encrypted, return the original text.
        return cipher


def _get_env_int(key: str, default: int) -> int:
    val = (os.environ.get(key) or "").strip()
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        return default

# Multi-user mode: prefer environment/.env, with fallback defaults for quick local runs.
_DEFAULT_API_ID = 27363431
_DEFAULT_API_HASH = "5f1053c7e92bfb5210e93b6a4ac95588"
_DEFAULT_BOT_TOKEN = "8898235532:AAG5PtqSBwz_mpGU7xEG40QHPWRdeocdhW8"

_API_ID_ENV = _get_env_int("API_ID", 0)
_API_ID: Optional[int] = _API_ID_ENV if _API_ID_ENV > 0 else _DEFAULT_API_ID
_API_HASH: Optional[str] = (os.environ.get("API_HASH") or "").strip() or _DEFAULT_API_HASH

# Bot token: prefer environment, but allow hardcoded fallback for quick local runs
BOT_TOKEN: str = (os.environ.get("BOT_TOKEN") or _DEFAULT_BOT_TOKEN).strip()
CLAIM_ADMIN_SECRET: str = (os.environ.get("CLAIM_ADMIN_SECRET") or "").strip()


def _default_api_creds(existing_creds: Optional[tuple[Any, Any, Any]]) -> tuple[Optional[int], Optional[str]]:
    """Return consistent (api_id, api_hash) defaults from env or the user's saved record."""
    if _API_ID and _API_HASH:
        return _API_ID, _API_HASH
    if existing_creds and existing_creds[0] and existing_creds[1]:
        try:
            return int(existing_creds[0]), str(existing_creds[1])
        except (TypeError, ValueError):
            pass
    return _API_ID, _API_HASH

# ── Shared worker account ────────────────────────────────────────────
# One account that does the heavy uploads for every user, so nobody has to
# /login just to receive a large file. It cannot post as the bot into a user's
# chat, so it uploads into a private dump channel and the bot copies the
# message out to the user — copying has no 50MB cap because the file already
# lives on Telegram's servers.
WORKER_API_ID   = _get_env_int("WORKER_API_ID", 0)
WORKER_API_HASH = (os.environ.get("WORKER_API_HASH") or "").strip()
WORKER_SESSION  = (os.environ.get("WORKER_SESSION") or "").strip()
_DUMP_RAW       = (os.environ.get("DUMP_CHANNEL_ID") or "").strip()
try:
    DUMP_CHANNEL_ID: Optional[int] = int(_DUMP_RAW) if _DUMP_RAW else None
except ValueError:
    DUMP_CHANNEL_ID = None


def worker_configured() -> bool:
    return bool(WORKER_API_ID and WORKER_API_HASH and WORKER_SESSION and DUMP_CHANNEL_ID)


# No global userbot accounts by default — use per-user credentials saved in the DB.
USERBOT_ACCOUNTS: list[tuple[int, str]] = []
DOWNLOAD_DIR  = tempfile.gettempdir()
FORWARD_CACHE = os.path.join(tempfile.gettempdir(), "telegram_fwd_cache")

_HOME      = os.path.expanduser("~")
_DOCS      = os.path.join(_HOME, "Documents")
DL_BASE    = os.path.join(_DOCS, "TelegramDownloads")
STATE_DIR  = os.path.join(_DOCS, "TelegramDownloaderState")
RECORD_DIR = os.path.join(_DOCS, "TelegramForwarderRecords")

DB_FILE    = os.path.join(_BASE_DIR, "terabox_v5.db")
STATE_FILE = os.path.join(STATE_DIR, "scraper_state.json")

RATE_LIMIT              = 5          # per 10 min (non-admin users)
MAX_BOT_THREADS         = 10
# Telegram Bot API hard cap for file uploads is ~500 MB — enforce safely
CUTOFF_BLOCK_MB         = 500
AUTO_SEND_LIMIT         = 500 * 1024 * 1024    # legacy ceiling used by Mega paths
# A bot token may only upload 50 MB through the Bot API. The user's own
# account (API_ID + hash + session) talks MTProto instead and reaches 2 GB,
# so anything above the bot cap is uploaded by the userbot when one is linked.
BOT_UPLOAD_LIMIT        = 50 * 1024 * 1024          # 50 MB  — Bot API hard cap
USERBOT_UPLOAD_LIMIT    = 2 * 1024 * 1024 * 1024    # 2 GB   — MTProto cap
MAX_CONCURRENT_TASKS    = 3
COOLDOWN_SECONDS        = 20
SEND_TIMEOUT_BASE       = 300  # base seconds for bot upload operations
CLEAN_AFTER_SEND        = True
EXTRACT_WORKERS         = 4          # parallel extraction threads (queue workers)
STATUS_UPDATE_INTERVAL  = 10         # reduce Telegram edit frequency for status updates

# Downloader batch settings
DL_BATCH_SIZE           = 5          # downloads before cooldown
DL_BATCH_COOLDOWN       = 60         # seconds to wait after each batch

for _d in [DOWNLOAD_DIR, FORWARD_CACHE, DL_BASE, STATE_DIR, RECORD_DIR]:
    try:
        os.makedirs(_d, exist_ok=True)
    except OSError:
        pass


def _send_timeout_for_size(sz: int) -> int:
    """Compute an adaptive send timeout (seconds) based on file size.

    Uses `SEND_TIMEOUT_BASE` as a base unit per ~500MB block, capped at 1 hour.
    """
    try:
        if not sz or sz <= 0:
            return SEND_TIMEOUT_BASE
        blocks = max(1, int(sz / (50 * 1024 * 1024)))
        return min(3600, SEND_TIMEOUT_BASE * blocks)
    except Exception:
        return SEND_TIMEOUT_BASE


# ══════════════════════════════════════════════════════════════════════
# PREMIUM/PAYMENT CONFIGURATION
# ══════════════════════════════════════════════════════════════════════
PREMIUM_PLANS = {
    "1day":  {"days": 1,  "price": "₹1",  "display": "1 Day"},
    "7day":  {"days": 7,  "price": "₹6",  "display": "7 Days"},
    "15day": {"days": 15, "price": "₹12", "display": "15 Days"},
    "30day": {"days": 30, "price": "₹24", "display": "30 Days"},
}

UPI_ID       = "your-upi-id@upi"
UPI_NAME     = "Your Name"
QR_CODE_PATH = None

# ══════════════════════════════════════════════════════════════════════
# SECTION 2 — LOGGING
# ══════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.path.join(_BASE_DIR, "allinone_v5.log"), encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

for _tl_logger in (
    "telethon",
    "telethon.network.mtprotosender",
    "telethon.client.downloads",
    "telethon.extensions.binaryreader",
):
    logging.getLogger(_tl_logger).setLevel(logging.WARNING)


_last_backup_time = 0.0
_backup_lock = threading.Lock()
_backup_run_lock = threading.Lock()


def _collect_backup_files() -> list[str]:
    """Collect local session, DB, config, and state files without recursing into /content/drive."""
    import glob

    session_files: set[str] = set()
    for pattern in ("*.session", "../*.session", "/content/*.session", "/content/**/*.session"):
        for filepath in glob.glob(pattern, recursive=True):
            ap = os.path.abspath(filepath)
            if ap.startswith("/content/drive/") or ap == "/content/drive":
                continue
            if os.path.isfile(ap):
                session_files.add(ap)

    candidates = list(session_files) + [
        os.path.abspath(".env"),
        os.path.abspath("../.env"),
        os.path.abspath("/content/.env"),
        os.path.abspath(DB_FILE),
        os.path.abspath(STATE_FILE),
        os.path.abspath("allinone_v5.log"),
        os.path.abspath("../allinone_v5.log"),
        os.path.abspath("/content/allinone_v5.log"),
    ]
    return sorted({p for p in candidates if os.path.isfile(p)})


def _backup_to_gdrive():
    if not os.path.exists("/content"):
        return
    with _backup_run_lock:
        try:
            import glob
            from google.colab import drive  # type: ignore
            try:
                if not os.path.exists("/content/drive/MyDrive"):
                    drive.mount("/content/drive")
            except Exception as e:
                log.warning(f"[backup] Drive mount failed: {e}")
                return

            drive_folder = "/content/drive/MyDrive/TelegramBot_Files"
            os.makedirs(drive_folder, exist_ok=True)

            # Create a timestamped subfolder so we never write over ourselves
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_dir = os.path.join(drive_folder, f"backup_{ts}")
            os.makedirs(backup_dir, exist_ok=True)

            files_to_save = _collect_backup_files()
            log.info(f"[backup] Saving files to {backup_dir}:")
            copied = skipped = failed = 0
            for file_path in files_to_save:
                src = os.path.abspath(file_path)
                if not os.path.isfile(src):
                    continue
                dst = os.path.abspath(os.path.join(backup_dir, os.path.basename(file_path)))

                # Avoid same file error by comparing resolved paths
                if src == dst:
                    log.debug(f"[backup]   ℹ️ Skipped (same path): {os.path.basename(file_path)}")
                    skipped += 1
                    continue

                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    # If it's the database file, use SQLite online backup API to ensure WAL sync and prevent corruption
                    if src == os.path.abspath(DB_FILE):
                        src_conn = sqlite3.connect(src)
                        dst_conn = sqlite3.connect(dst)
                        with dst_conn:
                            src_conn.backup(dst_conn)
                        dst_conn.close()
                        src_conn.close()
                        log.info(f"[backup]   ✅ SQLite Online Backup Saved: {os.path.basename(file_path)}")
                    else:
                        shutil.copy2(src, dst)
                        log.info(f"[backup]   ✅ Saved: {os.path.basename(file_path)}")
                    copied += 1
                except Exception as e:
                    log.error(f"[backup]   ❌ Failed to copy {os.path.basename(file_path)}: {e}")
                    failed += 1

            log.info(f"[backup] Done — saved={copied}, skipped={skipped}, failed={failed} to {backup_dir}")

            # Auto-prune old backup subfolders (keep last 20)
            try:
                backups = sorted(glob.glob(os.path.join(drive_folder, "backup_*")))
                if len(backups) > 20:
                    for old_dir in backups[:-20]:
                        if os.path.isdir(old_dir):
                            try:
                                shutil.rmtree(old_dir)
                                log.info(f"[backup] Pruned old backup folder: {os.path.basename(old_dir)}")
                            except FileNotFoundError:
                                log.debug(f"[backup] Backup already pruned: {os.path.basename(old_dir)}")
            except Exception as pe:
                log.warning(f"[backup] Failed to prune old backups: {pe}")

        except Exception as e:
            log.error(f"[backup] Error: {e}")


def trigger_gdrive_backup(force: bool = False):
    """Trigger a Google Drive backup. If not forced, rate limit to once every 60 seconds."""
    global _last_backup_time
    if not os.path.exists("/content"):
        return

    now = time.time()
    if not force and ((now - _last_backup_time < 60) or _backup_run_lock.locked()):
        return

    with _backup_lock:
        _last_backup_time = now
        threading.Thread(target=_backup_to_gdrive, daemon=True, name="GDriveBackupWorker").start()


def _start_gdrive_backup_manager():
    def loop():
        time.sleep(120)
        while True:
            trigger_gdrive_backup(force=True)
            time.sleep(1800)

    if os.path.exists("/content"):
        t = threading.Thread(target=loop, daemon=True, name="GDriveBackupLoop")
        t.start()
        log.info("[backup] Google Colab environment detected. Auto-backup scheduled every 30 minutes.")


def _restore_from_gdrive():
    """Restore DB, sessions, .env, and state files from Google Drive (Colab) on startup."""
    try:
        import glob
        if not os.path.exists("/content"):
            return

        # Check if Google Drive is already mounted or try mounting
        from google.colab import drive  # type: ignore
        try:
            if not os.path.exists('/content/drive/MyDrive'):
                drive.mount('/content/drive')
        except Exception as e:
            log.warning(f"[restore] Drive mount failed: {e}")
            return

        drive_folder = '/content/drive/MyDrive/TelegramBot_Files'
        if not os.path.exists(drive_folder):
            log.info("[restore] Backup folder not found on Google Drive. Skipping restore.")
            return

        # Locate the latest backup subfolder
        backups = sorted(glob.glob(os.path.join(drive_folder, "backup_*")))
        if backups:
            restore_source_dir = backups[-1]
            log.info(f"[restore] Restoring from latest backup subfolder: {restore_source_dir}")
        else:
            log.info(f"[restore] No backup subfolders found. Restoring from root folder: {drive_folder}")
            restore_source_dir = drive_folder

        # 1. Restore .env
        env_src = os.path.join(restore_source_dir, '.env')
        if os.path.exists(env_src):
            for dest in [os.path.abspath('.env'), os.path.abspath('../.env'), os.path.abspath('/content/.env')]:
                try:
                    src_abs = os.path.abspath(env_src)
                    dst_abs = os.path.abspath(dest)
                    if src_abs == dst_abs:
                        continue
                    shutil.copy(env_src, dest)
                    log.info(f"[restore]   ✅ Restored .env to {dest}")
                except Exception:
                    pass

        # 2. Restore DB
        db_src = os.path.join(restore_source_dir, 'terabox_v5.db')
        if os.path.exists(db_src):
            try:
                src_abs = os.path.abspath(db_src)
                dst_abs = os.path.abspath(DB_FILE)
                if src_abs != dst_abs:
                    shutil.copy(db_src, DB_FILE)
                    log.info(f"[restore]   ✅ Restored database to {DB_FILE}")
            except Exception as e:
                log.error(f"[restore]   ❌ Failed to restore database: {e}")

        # 3. Restore Scraper State
        state_src = os.path.join(restore_source_dir, 'scraper_state.json')
        if os.path.exists(state_src):
            try:
                src_abs = os.path.abspath(state_src)
                dst_abs = os.path.abspath(STATE_FILE)
                if src_abs != dst_abs:
                    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
                    shutil.copy(state_src, STATE_FILE)
                    log.info(f"[restore]   ✅ Restored scraper state to {STATE_FILE}")
            except Exception as e:
                log.error(f"[restore]   ❌ Failed to restore state: {e}")

        # 4. Restore sessions
        session_files = glob.glob(os.path.join(restore_source_dir, '*.session'))
        restored_sessions = 0
        for s_file in session_files:
            dest = os.path.abspath(os.path.basename(s_file))
            try:
                src_abs = os.path.abspath(s_file)
                dst_abs = os.path.abspath(dest)
                if src_abs == dst_abs:
                    restored_sessions += 1
                    continue
                shutil.copy(s_file, dest)
                restored_sessions += 1
            except Exception as e:
                log.error(f"[restore]   ❌ Failed to restore session {os.path.basename(s_file)}: {e}")
        if restored_sessions > 0:
            log.info(f"[restore]   ✅ Restored {restored_sessions} session file(s).")

        log.info("[restore] Completed restore from Google Drive.")
    except Exception as e:
        log.error(f"[restore] Error during restore: {e}")


# ══════════════════════════════════════════════════════════════════════
# SECTION 3 — DEDICATED ASYNC LOOP  (Telethon tasks)
# ══════════════════════════════════════════════════════════════════════

_async_loop = asyncio.new_event_loop()
threading.Thread(
    target=_async_loop.run_forever, daemon=True, name="AsyncLoop"
).start()

def _log_future_exception(fut: "concurrent.futures.Future[object]") -> None:
    if fut.cancelled():
        return
    try:
        exc = fut.exception()
    except Exception:
        return
    if exc is not None:
        log.error("[async-task] Unhandled background exception", exc_info=(type(exc), exc, exc.__traceback__))


def _run_async(coro) -> "concurrent.futures.Future[object]":
    fut = asyncio.run_coroutine_threadsafe(coro, _async_loop)
    fut.add_done_callback(_log_future_exception)
    return fut

# ══════════════════════════════════════════════════════════════════════
# SECTION 3b — EXTRACTION QUEUE
# ══════════════════════════════════════════════════════════════════════

_extract_queue: queue.Queue = queue.Queue()

def _queue_position() -> int:
    return _extract_queue.qsize()

def enqueue_extraction(task_fn) -> int:
    _extract_queue.put(task_fn)
    return _extract_queue.qsize()

def _extraction_worker():
    while True:
        task_fn = _extract_queue.get()
        try:
            task_fn()
        except Exception as e:
            log.error(f"[queue-worker] Unhandled: {e}")
        finally:
            _extract_queue.task_done()

def _start_extraction_workers():
    for i in range(EXTRACT_WORKERS):
        t = threading.Thread(target=_extraction_worker,
                             daemon=True, name=f"ExtractWorker-{i+1}")
        t.start()
    log.info(f"[queue] {EXTRACT_WORKERS} extraction worker(s) started.")


# ══════════════════════════════════════════════════════════════════════
# SECTION 4 — DATABASE
# ══════════════════════════════════════════════════════════════════════

_db_lock = threading.RLock()


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()



def _get_env_admin_ids() -> list[int]:
    raw = os.environ.get("ADMIN_IDS", "")
    ids = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            continue
    return ids


ADMIN_IDS: list[int] = list(dict.fromkeys(STATIC_ADMIN_IDS + _get_env_admin_ids()))


def save_user_credentials(user_id, api_id, api_hash, session_string):
    upsert_user(user_id)
    api_id_enc = encrypt_credential(str(api_id))
    api_hash_enc = encrypt_credential(str(api_hash))
    session_enc = encrypt_credential(str(session_string))
    with _db_lock, get_db() as conn:
        conn.execute('''
            INSERT INTO user_credentials (user_id, api_id, api_hash_encrypted, session_string_encrypted, is_logged_in, updated_at)
            VALUES (?, ?, ?, ?, 1, datetime('now'))
            ON CONFLICT(user_id) DO UPDATE SET
            api_id=excluded.api_id,
            api_hash_encrypted=excluded.api_hash_encrypted,
            session_string_encrypted=excluded.session_string_encrypted,
            is_logged_in=1,
            updated_at=datetime('now')
        ''', (user_id, api_id_enc, api_hash_enc, session_enc))

def logout_user(user_id: int) -> bool:
    """Soft logout: Marks the user as logged out without deleting the session from the DB."""
    with _db_lock, get_db() as conn:
        row = conn.execute("SELECT user_id FROM user_credentials WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            return False
        conn.execute("UPDATE user_credentials SET is_logged_in=0, updated_at=datetime('now') WHERE user_id=?", (user_id,))
    return True

def save_github_token(user_id: int, token: str):
    upsert_user(user_id)
    token_enc = encrypt_credential(token)
    with _db_lock, get_db() as conn:
        conn.execute('''
            INSERT INTO user_credentials (user_id, github_token_encrypted)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            github_token_encrypted=excluded.github_token_encrypted
        ''', (user_id, token_enc))

def get_github_token(user_id: int) -> Optional[str]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT github_token_encrypted FROM user_credentials WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not row or not row["github_token_encrypted"]:
            return None
        return decrypt_credential(row["github_token_encrypted"])

def get_user_credentials(user_id):
    with get_db() as conn:
        row = conn.execute('SELECT api_id, api_hash_encrypted, session_string_encrypted FROM user_credentials WHERE user_id = ?', (user_id,)).fetchone()
        if not row:
            return None, None, None
        decrypted_api_id = decrypt_credential(row['api_id'])
        api_id = int(decrypted_api_id) if isinstance(decrypted_api_id, str) and decrypted_api_id.isdigit() else decrypted_api_id
        api_hash = decrypt_credential(row['api_hash_encrypted'])
        session_string = decrypt_credential(row['session_string_encrypted']) if row['session_string_encrypted'] else None
        return api_id, api_hash, session_string

def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE, factory=ClosingConnection, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000;")
    return conn

def _get_user_credentials(user_id: int, ignore_logout: bool = False):
    with _db_lock, get_db() as conn:
        row = conn.execute(
            "SELECT api_id, api_hash_encrypted, session_string_encrypted, is_logged_in FROM user_credentials WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not row:
            return None
        if not ignore_logout and ("is_logged_in" in row.keys() and row["is_logged_in"] == 0):
            return None
        api_id_value = decrypt_credential(row["api_id"])
        api_id = int(api_id_value) if isinstance(api_id_value, str) and api_id_value.isdigit() else api_id_value
        api_hash = decrypt_credential(row["api_hash_encrypted"])
        session_string = None
        if row["session_string_encrypted"]:
            try:
                session_string = decrypt_credential(row["session_string_encrypted"])
            except Exception:
                session_string = None
        return api_id, api_hash, session_string


def init_db() -> None:
    with _db_lock, get_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")

        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                first_name  TEXT,
                joined_at   TEXT DEFAULT (datetime('now')),
                is_banned   INTEGER DEFAULT 0,
                is_approved INTEGER DEFAULT 0,
                is_superadmin INTEGER DEFAULT 0,
                is_coadmin INTEGER DEFAULT 0,
                total_links INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS user_credentials (
                session_string_encrypted TEXT,
                user_id INTEGER PRIMARY KEY,
                api_id TEXT,
                api_hash_encrypted TEXT,
                github_token_encrypted TEXT,
                is_logged_in INTEGER DEFAULT 1,
                updated_at TEXT DEFAULT (datetime('now'))
            );            CREATE TABLE IF NOT EXISTS pending_users (
                user_id    INTEGER PRIMARY KEY,
                username   TEXT,
                first_name TEXT,
                requested_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS history (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER,
                original_url TEXT,
                filename     TEXT,
                size_human   TEXT,
                download     TEXT,
                stream_360p  TEXT,
                extracted_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE TABLE IF NOT EXISTS rate_log (
                user_id INTEGER,
                ts      REAL
            );
            CREATE TABLE IF NOT EXISTS broadcasts (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                message    TEXT,
                sent_at    TEXT DEFAULT (datetime('now')),
                sent_count INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS dl_progress (
                job_id       TEXT PRIMARY KEY,
                chat_id      INTEGER,
                src          TEXT,
                src_label    TEXT,
                status_msg_id INTEGER,
                total_wanted INTEGER DEFAULT 0,
                downloaded   INTEGER DEFAULT 0,
                failed       INTEGER DEFAULT 0,
                last_msg_id  INTEGER DEFAULT 0,
                last_filename TEXT DEFAULT '',
                state        TEXT DEFAULT 'running',
                created_at   TEXT DEFAULT (datetime('now')),
                updated_at   TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS dl_done_msgs (
                job_id  TEXT,
                msg_id  INTEGER,
                PRIMARY KEY (job_id, msg_id)
            );
            CREATE TABLE IF NOT EXISTS premium_users (
                user_id      INTEGER PRIMARY KEY,
                plan_id      TEXT,
                activated_at TEXT DEFAULT (datetime('now')),
                expires_at   TEXT,
                payment_code TEXT UNIQUE,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE TABLE IF NOT EXISTS premium_codes (
                code         TEXT PRIMARY KEY,
                plan_id      TEXT,
                created_by   INTEGER,
                used_by      INTEGER DEFAULT NULL,
                created_at   TEXT DEFAULT (datetime('now')),
                used_at      TEXT DEFAULT NULL,
                is_active    INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS processed_messages (
                source      TEXT,
                msg_id      INTEGER,
                task_type   TEXT,
                processed_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (source, msg_id, task_type)
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                chat_id     INTEGER,
                kind        TEXT,
                source_key  TEXT,
                source_raw  TEXT DEFAULT '',
                src_label   TEXT DEFAULT '',
                last_msg_id INTEGER DEFAULT 0,
                sent_count  INTEGER DEFAULT 0,
                status      TEXT DEFAULT 'running',
                updated_at  TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (chat_id, kind, source_key)
            );
            CREATE TABLE IF NOT EXISTS forward_skip_filters (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                raw_text   TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            );
        """)
        for column, definition in (
            ("session_string_encrypted", "TEXT"),
            ("api_hash_encrypted", "TEXT"),
            ("github_token_encrypted", "TEXT"),
            ("is_logged_in", "INTEGER DEFAULT 1"),
        ):
            try:
                conn.execute(f"ALTER TABLE user_credentials ADD COLUMN {column} {definition}")
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise

        # Capture jobs interrupted by a crash/restart before marking them interrupted
        stale_rows = conn.execute(
            "SELECT job_id, chat_id, src, src_label, status_msg_id, downloaded, failed, "
            "last_msg_id, last_filename, state FROM dl_progress WHERE state IN ('running', 'pause')"
        ).fetchall()
        _INTERRUPTED_JOBS_ON_BOOT.clear()
        for r in stale_rows:
            _INTERRUPTED_JOBS_ON_BOOT.append(dict(r))
        conn.execute("UPDATE dl_progress SET state='interrupted', updated_at=datetime('now') WHERE state IN ('running', 'pause')")
        conn.execute("UPDATE checkpoints SET status='interrupted', updated_at=datetime('now') WHERE status IN ('running', 'pause')")
        for admin_id in ADMIN_IDS:
            conn.execute("""
                INSERT INTO users (user_id, is_superadmin, is_coadmin, is_approved)
                VALUES (?, 1, 1, 1)
                ON CONFLICT(user_id) DO UPDATE SET is_superadmin=1, is_coadmin=1, is_approved=1
            """, (admin_id,))
            conn.execute("DELETE FROM pending_users WHERE user_id=?", (admin_id,))
    log.info("Database v5 ready. Stale jobs cleared.")
    trigger_gdrive_backup(force=True)


# ── User management ───────────────────────────────────────────────

def upsert_user(user_id: int, username: str = "", first_name: str = "") -> None:
    admin_flag = _is_lx_auth(user_id)
    with _db_lock, get_db() as conn:
        if admin_flag:
            conn.execute("""
                INSERT INTO users (user_id, username, first_name, is_approved)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET
                    username   = excluded.username,
                    first_name = excluded.first_name,
                    is_approved = 1
            """, (user_id, username, first_name))
            conn.execute("DELETE FROM pending_users WHERE user_id=?", (user_id,))
        else:
            conn.execute("""
                INSERT INTO users (user_id, username, first_name)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username   = excluded.username,
                    first_name = excluded.first_name
            """, (user_id, username, first_name))


def is_banned(user_id: int) -> bool:
    if _is_lx_auth(user_id):
        return False
    with get_db() as conn:
        row = conn.execute("SELECT is_banned FROM users WHERE user_id=?", (user_id,)).fetchone()
    return bool(row and row["is_banned"])


def _is_l1_auth(user_id: int) -> bool:
    try:
        uid_int = int(user_id)
        if uid_int in ADMIN_IDS or uid_int in _get_env_admin_ids():
            return True
    except Exception:
        pass
    try:
        with get_db() as conn:
            row = conn.execute("SELECT is_superadmin FROM users WHERE user_id=?", (user_id,)).fetchone()
        return bool(row and row["is_superadmin"])
    except Exception as exc:
        log.debug(f"[_is_l1_auth] query failed: {exc}")
        return False


def _is_l2_auth(user_id: int) -> bool:
    try:
        uid_int = int(user_id)
        if uid_int in ADMIN_IDS or uid_int in _get_env_admin_ids():
            return True
    except Exception:
        pass
    try:
        with get_db() as conn:
            row = conn.execute("SELECT is_coadmin, is_superadmin FROM users WHERE user_id=?", (user_id,)).fetchone()
        return bool(row and (row["is_coadmin"] or row["is_superadmin"]))
    except Exception as exc:
        log.debug(f"[_is_l2_auth] query failed: {exc}")
        return False


def _has_any_superadmin() -> bool:
    if ADMIN_IDS or _get_env_admin_ids():
        return True
    try:
        with get_db() as conn:
            row = conn.execute("SELECT 1 FROM users WHERE is_superadmin=1 LIMIT 1").fetchone()
        return row is not None
    except Exception:
        return False


def _is_lx_auth(user_id: int) -> bool:
    """Tier-1 and Tier-2 nodes have elevated authority."""
    return _is_l1_auth(user_id) or _is_l2_auth(user_id)


def is_admin(user_id: int) -> bool:
    """Check if user is admin (Tier-1 or Tier-2)."""
    return _is_lx_auth(user_id)


def is_superadmin(user_id: int) -> bool:
    """Check if user is superadmin (Tier-1)."""
    return _is_l1_auth(user_id)


def _get_lx_nodes() -> list[int]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id FROM users WHERE is_superadmin=1 OR is_coadmin=1"
        ).fetchall()
    admin_ids = [r["user_id"] for r in rows]
    return list(dict.fromkeys(ADMIN_IDS + admin_ids))


def _get_l1_nodes() -> list[int]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT user_id FROM users WHERE is_superadmin=1"
        ).fetchall()
    admin_ids = [r["user_id"] for r in rows]
    return list(dict.fromkeys(ADMIN_IDS + admin_ids))


def is_approved(user_id: int) -> bool:
    """Tier-1 and Tier-2 nodes never require approval."""
    if _is_lx_auth(user_id):
        return True
    with get_db() as conn:
        row = conn.execute("SELECT is_approved FROM users WHERE user_id=?", (user_id,)).fetchone()
    return bool(row and row["is_approved"])


def add_pending(user_id: int, username: str, first_name: str) -> None:
    # Tier-1 node authority
    if _is_lx_auth(user_id):
        return
    with _db_lock, get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO pending_users (user_id, username, first_name)
            VALUES (?, ?, ?)
        """, (user_id, username or "", first_name or ""))


def approve_user(user_id: int) -> bool:
    with _db_lock, get_db() as conn:
        conn.execute("DELETE FROM pending_users WHERE user_id=?", (user_id,))
        conn.execute("""
            INSERT INTO users (user_id, is_approved) VALUES (?, 1)
            ON CONFLICT(user_id) DO UPDATE SET is_approved=1
        """, (user_id,))
    return True


def _set_l1_node(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("DELETE FROM pending_users WHERE user_id=?", (user_id,))
        conn.execute("""
            INSERT INTO users (user_id, is_superadmin, is_approved) VALUES (?, 1, 1)
            ON CONFLICT(user_id) DO UPDATE SET is_superadmin=1, is_approved=1
        """, (user_id,))


def _unset_l1_node(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("UPDATE users SET is_superadmin=0 WHERE user_id=?", (user_id,))


def set_co_admin(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("DELETE FROM pending_users WHERE user_id=?", (user_id,))
        conn.execute("""
            INSERT INTO users (user_id, is_coadmin, is_approved) VALUES (?, 1, 1)
            ON CONFLICT(user_id) DO UPDATE SET is_coadmin=1, is_approved=1
        """, (user_id,))


def unset_co_admin(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("UPDATE users SET is_coadmin=0 WHERE user_id=?", (user_id,))


def reject_user(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("DELETE FROM pending_users WHERE user_id=?", (user_id,))


def get_pending_users():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM pending_users ORDER BY requested_at").fetchall()
    return [r for r in rows if not _is_lx_auth(r["user_id"])]


def get_all_saved_accounts():
    with get_db() as conn:
        return conn.execute(
            "SELECT uc.user_id, uc.api_id, uc.api_hash_encrypted, uc.session_string_encrypted, "
            "u.username, u.first_name, u.is_superadmin, u.is_coadmin "
            "FROM user_credentials uc LEFT JOIN users u ON uc.user_id=u.user_id "
            "ORDER BY uc.user_id"
        ).fetchall()


def ban_user(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("UPDATE users SET is_banned=1 WHERE user_id=?", (user_id,))


def unban_user(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("UPDATE users SET is_banned=0 WHERE user_id=?", (user_id,))


def increment_links(user_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("UPDATE users SET total_links=total_links+1 WHERE user_id=?", (user_id,))


def save_history(user_id: int, url: str, result: dict) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("""
            INSERT INTO history (user_id, original_url, filename, size_human, download, stream_360p)
            VALUES (?,?,?,?,?,?)
        """, (user_id, url,
              result.get("filename", ""), result.get("size_human", ""),
              result.get("download", ""), result.get("stream_360p", "")))


def get_user_stats(user_id: int):
    with get_db() as conn:
        return conn.execute("SELECT total_links, joined_at FROM users WHERE user_id=?", (user_id,)).fetchone()


def get_history(user_id: int, limit: int = 5):
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM history WHERE user_id=? ORDER BY extracted_at DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()


def get_admin_stats():
    with get_db() as conn:
        total   = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        approved = conn.execute("SELECT COUNT(*) FROM users WHERE is_approved=1").fetchone()[0]
        banned  = conn.execute("SELECT COUNT(*) FROM users WHERE is_banned=1").fetchone()[0]
        links   = conn.execute("SELECT SUM(total_links) FROM users").fetchone()[0] or 0
        today   = conn.execute(
            "SELECT COUNT(*) FROM history WHERE date(extracted_at)=date('now')"
        ).fetchone()[0]
        pending = conn.execute("SELECT COUNT(*) FROM pending_users").fetchone()[0]
    return total, approved, banned, links, today, pending


def get_all_user_ids() -> list[int]:
    with get_db() as conn:
        rows = conn.execute("SELECT user_id FROM users WHERE is_banned=0 AND is_approved=1").fetchall()
    return [r["user_id"] for r in rows]


def check_rate_limit(user_id: int) -> tuple[bool, int]:
    if _is_lx_auth(user_id):
        return True, 0          # admins: unlimited
    # Premium users: unlimited
    if is_premium(user_id):
        return True, 0
    now   = time.time()
    since = now - 600
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = get_db()
        conn.isolation_level = None
        with _db_lock:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM rate_log WHERE user_id=? AND ts<?", (user_id, since))
            count = conn.execute("SELECT COUNT(*) FROM rate_log WHERE user_id=?", (user_id,)).fetchone()[0]
            if count >= RATE_LIMIT:
                oldest = conn.execute("SELECT MIN(ts) FROM rate_log WHERE user_id=?", (user_id,)).fetchone()[0]
                conn.execute("ROLLBACK")
                return False, max(int(oldest + 600 - now), 0)
            conn.execute("INSERT INTO rate_log (user_id,ts) VALUES (?,?)", (user_id, now))
            conn.execute("COMMIT")
    except Exception:
        if conn is not None:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
        raise
    finally:
        if conn is not None:
            conn.close()
    return True, 0


# ── Premium user helpers ──────────────────────────────────────────

def is_premium(user_id: int) -> bool:
    """Check if user has active premium subscription or is superadmin/admin."""
    if _is_lx_auth(user_id):
        return True
    with get_db() as conn:
        row = conn.execute(
            "SELECT expires_at FROM premium_users WHERE user_id=?", (user_id,)
        ).fetchone()
    if not row:
        return False
    expires = row["expires_at"]
    return bool(expires and expires > datetime.now().isoformat())


def get_premium_info(user_id: int) -> Optional[dict]:
    """Get premium subscription details."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT plan_id, activated_at, expires_at FROM premium_users WHERE user_id=?",
            (user_id,)
        ).fetchone()
    if not row:
        return None
    return dict(row)


def activate_premium(user_id: int, plan_id: str, conn: Optional[sqlite3.Connection] = None) -> None:
    """Activate premium for a user."""
    if plan_id not in PREMIUM_PLANS:
        raise ValueError(f"Invalid plan: {plan_id}")
    days = int(PREMIUM_PLANS[plan_id]["days"])
    expires = datetime.fromtimestamp(time.time() + days * 86400).isoformat()
    if conn is None:
        with _db_lock, get_db() as conn2:
            conn2.execute("""
                INSERT INTO premium_users (user_id, plan_id, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET plan_id=excluded.plan_id, expires_at=excluded.expires_at
            """, (user_id, plan_id, expires))
    else:
        conn.execute("""
            INSERT INTO premium_users (user_id, plan_id, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET plan_id=excluded.plan_id, expires_at=excluded.expires_at
        """, (user_id, plan_id, expires))


def generate_premium_code(admin_id: int, plan_id: str) -> str:
    """Generate a premium code for distribution."""
    if plan_id not in PREMIUM_PLANS:
        raise ValueError(f"Invalid plan: {plan_id}")
    import uuid
    code = f"PREM-{uuid.uuid4().hex[:12].upper()}"
    with _db_lock, get_db() as conn:
        conn.execute("""
            INSERT INTO premium_codes (code, plan_id, created_by, is_active)
            VALUES (?, ?, ?, 1)
        """, (code, plan_id, admin_id))
    return code


def redeem_premium_code(user_id: int, code: str) -> tuple[bool, str]:
    """Redeem a premium code."""
    with _db_lock, get_db() as conn:
        row = conn.execute(
            "SELECT plan_id, is_active, used_by FROM premium_codes WHERE code=?", (code,)
        ).fetchone()
        if not row:
            return False, "❌ Code not found."
        if not row["is_active"]:
            return False, "❌ Code is inactive."
        if row["used_by"]:
            return False, f"❌ Code already used by user {row['used_by']}."

        plan_id = row["plan_id"]
        activate_premium(user_id, plan_id, conn)
        conn.execute(
            "UPDATE premium_codes SET used_by=?, used_at=datetime('now'), is_active=0 WHERE code=?",
            (user_id, code)
        )
    return True, f"✅ Premium activated! Plan: {PREMIUM_PLANS[plan_id]['display']}"


def get_all_premium_codes(admin_id: Optional[int] = None) -> list:
    """Get all premium codes."""
    with get_db() as conn:
        if admin_id:
            rows = conn.execute(
                "SELECT code, plan_id, created_by, used_by, created_at, is_active "
                "FROM premium_codes WHERE created_by=? ORDER BY created_at DESC",
                (admin_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT code, plan_id, created_by, used_by, created_at, is_active "
                "FROM premium_codes ORDER BY created_at DESC"
            ).fetchall()
    return [dict(row) for row in rows]


# ── Download-progress DB helpers ─────────────────────────────────

def dl_job_create(job_id: str, chat_id: int, src: str, src_label: str,
                  status_msg_id: int, total_wanted: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO dl_progress
              (job_id, chat_id, src, src_label, status_msg_id, total_wanted, state)
            VALUES (?,?,?,?,?,?,'running')
        """, (job_id, chat_id, src, src_label, status_msg_id, total_wanted))


def dl_job_update(job_id: str, downloaded: int, failed: int,
                  last_msg_id: int, last_filename: str, state: str = "running") -> None:
    with _db_lock, get_db() as conn:
        conn.execute("""
            UPDATE dl_progress SET
              downloaded=?, failed=?, last_msg_id=?, last_filename=?,
              state=?, updated_at=datetime('now')
            WHERE job_id=?
        """, (downloaded, failed, last_msg_id, last_filename, state, job_id))
    if state in ("done", "stopped", "failed", "complete"):
        trigger_gdrive_backup(force=True)
    else:
        trigger_gdrive_backup(force=False)


def dl_job_get(job_id: str):
    with get_db() as conn:
        return conn.execute("SELECT * FROM dl_progress WHERE job_id=?", (job_id,)).fetchone()


def dl_job_latest(chat_id: int):
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM dl_progress WHERE chat_id=? ORDER BY created_at DESC LIMIT 1",
            (chat_id,)
        ).fetchone()


def dl_done_add(job_id: str, msg_id: int) -> None:
    with _db_lock, get_db() as conn:
        conn.execute("INSERT OR IGNORE INTO dl_done_msgs (job_id,msg_id) VALUES (?,?)",
                     (job_id, msg_id))


def dl_done_check(job_id: str, msg_id: int) -> bool:
    with get_db() as conn:
        return bool(conn.execute(
            "SELECT 1 FROM dl_done_msgs WHERE job_id=? AND msg_id=?", (job_id, msg_id)
        ).fetchone())


def is_msg_processed(source: str, msg_id: int, task_type: str) -> bool:
    with get_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM processed_messages WHERE source=? AND msg_id=? AND task_type=?",
            (str(source), msg_id, task_type)
        ).fetchone()
        return row is not None


def is_any_msg_processed(sources: Sequence[str], msg_id: int, task_types: Sequence[str]) -> bool:
    clean_sources = list(dict.fromkeys(str(s) for s in sources if s is not None and str(s) != ""))
    clean_types = list(dict.fromkeys(str(t) for t in task_types if t))
    if not clean_sources or not clean_types:
        return False
    src_ph = ",".join("?" for _ in clean_sources)
    typ_ph = ",".join("?" for _ in clean_types)
    with get_db() as conn:
        row = conn.execute(
            f"SELECT 1 FROM processed_messages WHERE source IN ({src_ph}) AND msg_id=? AND task_type IN ({typ_ph}) LIMIT 1",
            (*clean_sources, msg_id, *clean_types),
        ).fetchone()
        return row is not None


def mark_msg_processed(source: str, msg_id: int, task_type: str) -> None:
    mark_msgs_processed(source, [msg_id], task_type)


_INTERRUPTED_JOBS_ON_BOOT: list[dict[str, Any]] = []


def _source_id_variants(chat_id: int, raw_src: str, src_label: str = "") -> list[str]:
    """Expand a channel identifier into all equivalent DB source keys (id, -100id, @username)."""
    candidates: list[str] = []

    def _add(val: Any) -> None:
        if val is None:
            return
        s = str(val).strip()
        if s and s not in candidates:
            candidates.append(s)

    raw = str(raw_src or "").strip()
    _add(raw)
    clean = raw.lstrip("@")
    _add(clean)
    if clean:
        _add(f"@{clean}")

    # Numeric IDs may appear as 2391576207 or -1002391576207
    if raw.lstrip("-").isdigit():
        num = int(raw)
        if str(num).startswith("-100"):
            pos = str(num)[4:]
            _add(pos)
        else:
            pos = str(abs(num))
            _add(pos)
            _add(f"-100{pos}")

    # Match cached channel metadata if available
    for c in _chat_cache.get(chat_id, []):
        cid = str(c.get("id", ""))
        uname = str(c.get("username", "") or "")
        title = str(c.get("title", "") or "")
        if raw in (cid, uname, uname.lstrip("@"), f"-100{cid}") or (src_label and src_label.startswith(title)):
            _add(cid)
            _add(f"-100{cid}")
            if uname and uname != "private":
                _add(uname)
                _add(uname.lstrip("@"))

    return candidates


def save_checkpoint(
    chat_id: int,
    kind: str,
    source_key: str,
    source_raw: str,
    src_label: str,
    last_msg_id: int,
    *,
    sent_count: int = 0,
    status: str = "running",
    allow_rewind: bool = False,
) -> None:
    """Persist the latest safe cut-off Msg ID for auto-resume."""
    msg_id_val = max(0, int(last_msg_id or 0))
    with _db_lock, get_db() as conn:
        if allow_rewind:
            conn.execute(
                """
                INSERT INTO checkpoints (chat_id, kind, source_key, source_raw, src_label, last_msg_id, sent_count, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(chat_id, kind, source_key) DO UPDATE SET
                    source_raw=excluded.source_raw,
                    src_label=excluded.src_label,
                    last_msg_id=excluded.last_msg_id,
                    sent_count=excluded.sent_count,
                    status=excluded.status,
                    updated_at=datetime('now')
                """,
                (chat_id, kind, str(source_key), str(source_raw), src_label, msg_id_val, int(sent_count), status),
            )
        else:
            conn.execute(
                """
                INSERT INTO checkpoints (chat_id, kind, source_key, source_raw, src_label, last_msg_id, sent_count, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(chat_id, kind, source_key) DO UPDATE SET
                    source_raw=excluded.source_raw,
                    src_label=excluded.src_label,
                    last_msg_id=MAX(checkpoints.last_msg_id, excluded.last_msg_id),
                    sent_count=MAX(checkpoints.sent_count, excluded.sent_count),
                    status=excluded.status,
                    updated_at=datetime('now')
                """,
                (chat_id, kind, str(source_key), str(source_raw), src_label, msg_id_val, int(sent_count), status),
            )


def _expand_checkpoint_candidates(chat_id: int, source_candidates: Sequence[str]) -> list[str]:
    """Expand raw channel IDs / -100 IDs / @usernames / t.me links into all matching DB keys."""
    out: list[str] = []

    def _push(v: Any) -> None:
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)

    for raw in source_candidates:
        s = str(raw or "").strip()
        if not s:
            continue
        _push(s)
        for v in _source_id_variants(chat_id, s):
            _push(v)
        base = s.rstrip("/")
        if base.startswith(("https://t.me/", "http://t.me/", "t.me/")):
            tail = base.split("t.me/", 1)[1].lstrip("/")
            if tail.startswith("c/"):
                parts = tail.split("/")
                if len(parts) >= 2 and parts[1].isdigit():
                    _push(parts[1])
                    _push(f"-100{parts[1]}")
            elif tail and not tail.startswith("+"):
                uname = tail.split("/")[0].lstrip("@")
                _push(uname)
                _push(f"@{uname}")
        elif s.lstrip("-").isdigit():
            if s.startswith("-100") and len(s) > 4:
                _push(s[4:])
            elif not s.startswith("-"):
                _push(f"-100{s}")
        elif not s.startswith("http"):
            uname = s.lstrip("@")
            _push(uname)
            _push(f"@{uname}")
    return out


def clear_checkpoints(chat_id: int, kind: str, source_candidates: Sequence[str]) -> None:
    """Delete saved checkpoints matching any source candidate."""
    clean = _expand_checkpoint_candidates(chat_id, source_candidates)
    if not clean:
        return
    ph = ",".join("?" for _ in clean)
    with _db_lock, get_db() as conn:
        conn.execute(
            f"DELETE FROM checkpoints WHERE chat_id=? AND kind=? AND (source_key IN ({ph}) OR source_raw IN ({ph}))",
            (chat_id, kind, *clean, *clean),
        )


def get_saved_checkpoint(
    chat_id: int,
    kind: str,
    source_candidates: Sequence[str],
    *,
    task_scopes: Sequence[str] = (),
) -> tuple[int, str, str]:
    """Return (last_msg_id, status, updated_at) from checkpoints, falling back to dl_progress/processed_messages."""
    clean = _expand_checkpoint_candidates(chat_id, source_candidates)
    if not clean:
        return 0, "", ""
    ph = ",".join("?" for _ in clean)
    best_id = 0
    best_status = ""
    best_updated = ""

    with get_db() as conn:
        row = conn.execute(
            f"SELECT last_msg_id, status, updated_at FROM checkpoints "
            f"WHERE chat_id=? AND kind=? AND (source_key IN ({ph}) OR source_raw IN ({ph})) "
            f"ORDER BY updated_at DESC, last_msg_id DESC LIMIT 1",
            (chat_id, kind, *clean, *clean),
        ).fetchone()
        if row is not None:
            return int(row["last_msg_id"] or 0), str(row["status"] or ""), str(row["updated_at"] or "")

        job_prefix = "fwd_%" if kind == "forward" else "dl_%"
        dl_row = conn.execute(
            f"SELECT last_msg_id, state, updated_at FROM dl_progress "
            f"WHERE chat_id=? AND src IN ({ph}) AND job_id LIKE ? "
            f"ORDER BY last_msg_id DESC LIMIT 1",
            (chat_id, *clean, job_prefix),
        ).fetchone()
        if dl_row and dl_row["last_msg_id"] and int(dl_row["last_msg_id"]) > best_id:
            best_id = int(dl_row["last_msg_id"])
            best_status = str(dl_row["state"] or best_status)
            best_updated = str(dl_row["updated_at"] or best_updated)

        if task_scopes:
            t_ph = ",".join("?" for _ in task_scopes)
            pm_row = conn.execute(
                f"SELECT MAX(CAST(msg_id AS INTEGER)) AS max_id FROM processed_messages "
                f"WHERE source IN ({ph}) AND task_type IN ({t_ph})",
                (*clean, *task_scopes),
            ).fetchone()
        elif kind == "download":
            pm_row = conn.execute(
                f"SELECT MAX(CAST(msg_id AS INTEGER)) AS max_id FROM processed_messages "
                f"WHERE source IN ({ph}) AND task_type='download'",
                (*clean,),
            ).fetchone()
        else:
            pm_row = conn.execute(
                f"SELECT MAX(CAST(msg_id AS INTEGER)) AS max_id FROM processed_messages "
                f"WHERE source IN ({ph}) AND (task_type LIKE ? OR task_type='forward')",
                (*clean, f"forward_{chat_id}_%"),
            ).fetchone()

        if pm_row and pm_row["max_id"] and int(pm_row["max_id"]) > best_id:
            best_id = int(pm_row["max_id"])
            if not best_status:
                best_status = "saved"

    return best_id, best_status, best_updated


def mark_msgs_processed(source: str, msg_ids: Sequence[int], task_type: str) -> None:
    if not msg_ids:
        return
    src_str = str(source)
    with _db_lock, get_db() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO processed_messages (source, msg_id, task_type) VALUES (?, ?, ?)",
            [(src_str, int(mid), task_type) for mid in msg_ids],
        )
    trigger_gdrive_backup(force=False)


def _normalize_skip_text(text: str) -> str:
    """Normalize whitespace and case for skip-filter matching."""
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def get_forward_skip_filters(user_id: int) -> list[dict[str, Any]]:
    """Return saved /forward skip filters for a user in creation order."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, raw_text, created_at FROM forward_skip_filters WHERE user_id=? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
    return [
        {"id": int(r["id"]), "raw_text": str(r["raw_text"]), "created_at": str(r["created_at"] or "")}
        for r in rows
    ]


def add_forward_skip_filter(user_id: int, raw_text: str) -> tuple[int, bool]:
    """Save a skip-filter rule for a user unless an equivalent rule already exists."""
    cleaned = (raw_text or "").strip()
    norm = _normalize_skip_text(cleaned)
    if not norm:
        return 0, False
    with _db_lock, get_db() as conn:
        rows = conn.execute(
            "SELECT id, raw_text FROM forward_skip_filters WHERE user_id=? ORDER BY id ASC",
            (int(user_id),),
        ).fetchall()
        for row in rows:
            if _normalize_skip_text(str(row["raw_text"])) == norm:
                return int(row["id"]), False
        cur = conn.execute(
            "INSERT INTO forward_skip_filters (user_id, raw_text) VALUES (?, ?)",
            (int(user_id), cleaned),
        )
        new_id = int(cur.lastrowid or 0)
    trigger_gdrive_backup(force=False)
    return new_id, True


def delete_forward_skip_filter(user_id: int, filter_id: int) -> bool:
    """Delete one saved skip-filter rule belonging to user_id."""
    with _db_lock, get_db() as conn:
        cur = conn.execute(
            "DELETE FROM forward_skip_filters WHERE id=? AND user_id=?",
            (int(filter_id), int(user_id)),
        )
        deleted = cur.rowcount > 0
    if deleted:
        trigger_gdrive_backup(force=False)
    return deleted


def clear_forward_skip_filters(user_id: int) -> int:
    """Delete all saved skip-filter rules for user_id and return count removed."""
    with _db_lock, get_db() as conn:
        cur = conn.execute(
            "DELETE FROM forward_skip_filters WHERE user_id=?",
            (int(user_id),),
        )
        count = int(cur.rowcount or 0)
    if count > 0:
        trigger_gdrive_backup(force=False)
    return count


# ══════════════════════════════════════════════════════════════════════
# SECTION 5 — MEDIA & LINK UTILITIES
# ══════════════════════════════════════════════════════════════════════

HEADERS = {
    "accept":          "*/*",
    "accept-language": "en-US,en;q=0.7",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/148.0.0.0 Safari/537.36"
    ),
}

def _make_resilient_session(retries: int = 3) -> requests.Session:
    """Create a requests session with retry logic for resilient HTTP calls."""
    session = requests.Session()
    retry_strategy = Retry(
        total=retries,
        backoff_factor=1,  # 1s, 2s, 4s backoff
        status_forcelist=[429, 500, 502, 503, 504],  # Retry on these HTTP codes
        allowed_methods=["HEAD", "GET", "OPTIONS", "POST"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def human_size(size) -> str:
    try:
        size = int(size)
    except (TypeError, ValueError):
        return "N/A"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} PB"


def _parse_size_bytes(size) -> int:
    if size is None:
        return 0
    if isinstance(size, bool):
        return 0
    if isinstance(size, (int, float)):
        try:
            return int(size)
        except (TypeError, ValueError):
            return 0
    if isinstance(size, str):
        size = size.strip()
        if size.isdigit():
            return int(size)
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(B|KB|MB|GB|TB)\b", size, re.I)
        if m:
            try:
                value = float(m.group(1))
            except ValueError:
                return 0
            unit = m.group(2).upper()
            multipliers = {
                "B": 1,
                "KB": 1024,
                "MB": 1024 ** 2,
                "GB": 1024 ** 3,
                "TB": 1024 ** 4,
            }
            return int(value * multipliers.get(unit, 1))
        m = re.search(r"([0-9]+(?:\.[0-9]+)?)", size)
        if m:
            try:
                return int(float(m.group(1)))
            except ValueError:
                return 0
    return 0


def human_duration(sec) -> str:
    if not sec:
        return "N/A"
    # Accept "HH:MM:SS" strings (from playertera) or integers
    if isinstance(sec, str) and ":" in sec:
        parts = sec.strip().split(":")
        try:
            if len(parts) == 3:
                sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            elif len(parts) == 2:
                sec = int(parts[0]) * 60 + int(parts[1])
        except ValueError:
            return sec
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return str(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return (f"{h}h {m}m {s}s" if h else f"{m}m {s}s" if m else f"{s}s")


# ══════════════════════════════════════════════════════════════════════
# MEGA.NZ HIGH-PERFORMANCE CLOUD ENGINE (FILES & FOLDERS)
# ══════════════════════════════════════════════════════════════════════

MEGA_DOMAINS = ["mega.nz", "mega.co.nz", "mega.io"]

def is_mega_url(text: str) -> bool:
    text = (text or "").strip().lower()
    return any(d in text for d in MEGA_DOMAINS)

def extract_mega_links(text: str) -> list[str]:
    if not text:
        return []
    found = []
    for url in re.findall(r"https?://[^\s]+", text):
        if any(d in url.lower() for d in MEGA_DOMAINS):
            clean = url.replace("\\", "").rstrip(")>]\"'")
            if clean not in found:
                found.append(clean)
    return found

def _mega_base64url_decode(s: str) -> bytes:
    s = s.replace("-", "+").replace("_", "/")
    pad = (4 - len(s) % 4) % 4
    return base64.b64decode(s + "=" * pad)

def _mega_base64url_encode(b: bytes) -> str:
    return base64.b64encode(b).decode().replace("+", "-").replace("/", "_").rstrip("=")

def _parse_mega_link(url: str) -> tuple[str, str, str]:
    m = re.search(r"mega\.nz/folder/([^#]+)#(.+)", url)
    if m:
        return "folder", m.group(1), m.group(2)
    m = re.search(r"mega\.nz/#F!([^!]+)!(.+)", url)
    if m:
        return "folder", m.group(1), m.group(2)
    m = re.search(r"mega\.nz/file/([^#]+)#(.+)", url)
    if m:
        return "file", m.group(1), m.group(2)
    m = re.search(r"mega\.nz/#!([^!]+)!(.+)", url)
    if m:
        return "file", m.group(1), m.group(2)
    raise ValueError("Invalid MEGA link format.")

def _derive_mega_key_iv(key_str: str) -> tuple[bytes, bytes]:
    raw = _mega_base64url_decode(key_str)
    if len(raw) != 32:
        raise ValueError(f"Invalid key length ({len(raw)} bytes).")
    k = struct.unpack(">8I", raw)
    aes_key = struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])
    iv = struct.pack(">4I", k[4], k[5], 0, 0)
    return aes_key, iv

def _derive_mega_folder_key(key_str: str) -> bytes:
    raw = _mega_base64url_decode(key_str)
    if len(raw) != 16:
        raise ValueError(f"Invalid folder key length ({len(raw)} bytes).")
    return raw

def _decrypt_mega_node_key(encrypted_key_b64: str, folder_master_key: bytes) -> bytes:
    from Crypto.Cipher import AES
    raw = _mega_base64url_decode(encrypted_key_b64)
    cipher = AES.new(folder_master_key, AES.MODE_ECB)
    return cipher.decrypt(raw)

def _decrypt_mega_attributes(at_b64: str, aes_key: bytes) -> dict:
    from Crypto.Cipher import AES
    raw = _mega_base64url_decode(at_b64)
    cipher = AES.new(aes_key, AES.MODE_CBC, iv=b"\x00" * 16)
    decrypted = cipher.decrypt(raw)
    text = decrypted.decode("utf-8", errors="ignore")
    if text.startswith("MEGA"):
        text = text[4:]
    text = text.strip("\x00").strip()
    end = text.rfind("}") + 1
    return json.loads(text[:end])

def _mega_api_request(payload: list, params: dict = None) -> list:
    url = "https://g.api.mega.co.nz/cs"
    resp = requests.post(url, json=payload, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, int):
        raise RuntimeError(f"MEGA API error {data}")
    return data

def _get_mega_file_info(file_id: str) -> dict:
    data = _mega_api_request([{"a": "g", "g": 1, "p": file_id}])
    result = data[0] if isinstance(data, list) else data
    if isinstance(result, int):
        raise RuntimeError(f"MEGA API error {result}")
    return result

def _get_mega_folder_nodes(folder_id: str) -> list:
    data = _mega_api_request([{"a": "f", "c": 1, "r": 1}], params={"n": folder_id})
    result = data[0] if isinstance(data, list) else data
    if isinstance(result, int):
        raise RuntimeError(f"MEGA API error {result}")
    return result.get("f", [])

def _get_mega_folder_file_url(node_id: str, folder_id: str) -> dict:
    data = _mega_api_request([{"a": "g", "g": 1, "n": node_id}], params={"n": folder_id})
    result = data[0] if isinstance(data, list) else data
    if isinstance(result, int):
        raise RuntimeError(f"MEGA API error {result}")
    return result

def _make_mega_ctr_cipher(aes_key: bytes, iv: bytes, offset_bytes: int = 0):
    from Crypto.Cipher import AES
    from Crypto.Util import Counter
    nonce_int = int.from_bytes(iv[:8], "big")
    block_offset = offset_bytes // 16
    initial_value = (nonce_int << 64) + block_offset
    ctr = Counter.new(128, initial_value=initial_value, little_endian=False)
    cipher = AES.new(aes_key, AES.MODE_CTR, counter=ctr)
    partial = offset_bytes % 16
    if partial:
        cipher.decrypt(b"\x00" * partial)
    return cipher

def _download_and_decrypt_mega(
    download_url: str,
    aes_key: bytes,
    iv: bytes,
    filepath: str,
    file_size: int,
    *,
    max_bytes: int = 0,
    progress: "Optional[TransferProgress]" = None,
) -> None:
    part_path = filepath + ".part"
    cipher = _make_mega_ctr_cipher(aes_key, iv, offset_bytes=0)
    written = 0
    try:
        with requests.get(download_url, stream=True, timeout=60) as resp:
            if resp.status_code not in (200, 206):
                raise RuntimeError(f"Mega download server returned HTTP {resp.status_code}")
            if progress is not None and not progress.total:
                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit():
                    progress.total = int(cl)
                elif file_size:
                    progress.total = file_size
            with open(part_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 128):
                    if chunk:
                        written += len(chunk)
                        if max_bytes and written > max_bytes:
                            raise FileTooLargeError(f"exceeds {max_bytes} bytes")
                        f.write(cipher.decrypt(chunk))
                        if progress is not None:
                            progress.update(written)
        os.replace(part_path, filepath)
    except Exception:
        _clean_file(part_path)
        raise

def process_mega_link_sync(url: str) -> dict:
    """
    Extract file or folder metadata from Mega.nz.
    """
    kind, link_id, key_str = _parse_mega_link(url)
    if kind == "file":
        info = _get_mega_file_info(link_id)
        download_url = info.get("g")
        file_size = info.get("s", 0)
        at_b64 = info.get("at", "")
        aes_key, iv = _derive_mega_key_iv(key_str)
        filename = link_id
        if at_b64:
            try:
                attrs = _decrypt_mega_attributes(at_b64, aes_key)
                filename = attrs.get("n", link_id)
            except Exception:
                pass
        return {
            "filename": filename,
            "title": filename,
            "size_bytes": file_size,
            "size": file_size,
            "size_human": human_size(file_size) if file_size else "Unknown",
            "download": download_url or url,
            "is_mega": True,
            "is_folder": False,
            "mega_url": url,
            "file_id": link_id,
            "key_str": key_str,
            "aes_key": aes_key,
            "iv": iv,
            "stream_360p": "",
            "stream_480p": "",
            "stream_720p": "",
            "stream_1080p": "",
            "direct_link": download_url or url,
            "is_hls": False,
            "extracted_by": "MegaDL-v2"
        }
    else:
        # Folder link
        folder_master_key = _derive_mega_folder_key(key_str)
        nodes = _get_mega_folder_nodes(link_id)
        node_map = {}
        all_ids = {n.get("h") for n in nodes}
        root_id = None

        for node in nodes:
            ntype = node.get("t")
            node_id = node.get("h")
            parent_id = node.get("p")
            at_b64 = node.get("a", "")
            key_b64 = node.get("k", "")
            if ":" in key_b64:
                key_b64 = key_b64.split(":")[-1]
            name = node_id
            node_key = None
            if key_b64 and folder_master_key:
                try:
                    raw_key = _decrypt_mega_node_key(key_b64, folder_master_key)
                    node_key = raw_key
                    if len(raw_key) == 32:
                        k = struct.unpack(">8I", raw_key)
                        attr_key = struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])
                    else:
                        attr_key = raw_key[:16]
                    if at_b64:
                        attrs = _decrypt_mega_attributes(at_b64, attr_key)
                        name = attrs.get("n", node_id)
                except Exception:
                    pass
            if ntype == 1 and parent_id not in all_ids:
                root_id = node_id
            node_map[node_id] = {
                "id": node_id, "parent": parent_id, "type": ntype,
                "name": name, "key": node_key, "size": node.get("s", 0)
            }

        files = []
        for n in node_map.values():
            if n["type"] == 0 and n.get("key") and len(n["key"]) >= 32:
                files.append(n)

        total_size = sum(f["size"] for f in files)
        root_name = node_map.get(root_id, {}).get("name", link_id) if root_id else link_id

        return {
            "filename": root_name,
            "title": f"📁 Folder: {root_name} ({len(files)} files)",
            "size_bytes": total_size,
            "size": total_size,
            "size_human": human_size(total_size) if total_size else "Unknown",
            "download": url,
            "is_mega": True,
            "is_folder": True,
            "mega_url": url,
            "folder_id": link_id,
            "key_str": key_str,
            "folder_files": files,
            "stream_360p": "",
            "stream_480p": "",
            "stream_720p": "",
            "stream_1080p": "",
            "direct_link": url,
            "is_hls": False,
            "extracted_by": "MegaDL-v2"
        }


# ══════════════════════════════════════════════════════════════════════
# DIRECT LINK ENGINE  (any http(s) file URL, incl. Google Drive)
# ══════════════════════════════════════════════════════════════════════
#
# The bot fetches direct URLs itself without any third-party extractor API.
# That makes it reliable, and every request is screened for SSRF first
# (see _is_safe_public_url).

GDRIVE_DOMAINS = ["drive.google.com", "docs.google.com", "drive.usercontent.google.com"]


def is_gdrive_url(text: str) -> bool:
    t = (text or "").strip().lower()
    return t.startswith("http") and any(d in t for d in GDRIVE_DOMAINS)


def _gdrive_file_id(url: str) -> Optional[str]:
    """Pull the file id out of any of Google Drive's share-link shapes."""
    for pat in (r"/file/d/([A-Za-z0-9_-]{10,})",
                r"/d/([A-Za-z0-9_-]{10,})",
                r"[?&]id=([A-Za-z0-9_-]{10,})"):
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None


def _gdrive_direct_url(url: str) -> Optional[str]:
    """Share link → direct download URL.

    Uses the usercontent host with confirm=t, which serves the file straight
    away instead of the 'virus scan warning' interstitial that the old
    /uc?export=download endpoint returns for large files.
    """
    fid = _gdrive_file_id(url)
    if not fid:
        return None
    return ("https://drive.usercontent.google.com/download"
            f"?id={fid}&export=download&confirm=t")


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    """Reject anything that is not a public http(s) address.

    The bot runs with its token and cloud credentials in the environment, so a
    user-supplied URL must never be able to reach loopback, private ranges or
    the cloud metadata service (169.254.169.254) and have the body handed back.
    """
    import ipaddress
    import socket

    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return False, "Malformed URL."
    if p.scheme not in ("http", "https"):
        return False, "Only http:// and https:// links are supported."
    host = p.hostname
    if not host:
        return False, "URL has no host."
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False, f"Cannot resolve host <code>{_esc(host)}</code>."
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return False, "That address is not publicly routable."
    return True, ""


def _filename_from_headers(url: str, headers) -> str:
    """Prefer Content-Disposition, fall back to the URL path."""
    cd = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or \
        re.search(r'filename="([^"]+)"', cd, re.I) or \
        re.search(r"filename=([^;]+)", cd, re.I)
    name = ""
    if m:
        name = urllib.parse.unquote(m.group(1).strip().strip('"'))
    if not name:
        path = urllib.parse.urlparse(url).path
        name = urllib.parse.unquote(os.path.basename(path))
    name = name.strip()
    if not name or name in (".", ".."):
        name = "file.bin"
    return _clean_name(name, 90)


# mimetypes is inconsistent across Python builds for these, so pin the ones
# that decide how Telegram renders the upload.
_MIME_EXT_OVERRIDES = {
    "video/mp4": ".mp4", "video/x-matroska": ".mkv", "video/quicktime": ".mov",
    "video/webm": ".webm", "video/x-msvideo": ".avi", "video/mpeg": ".mpeg",
    "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/ogg": ".ogg",
    "audio/flac": ".flac", "audio/x-wav": ".wav", "audio/wav": ".wav",
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/gif": ".gif",
    "application/zip": ".zip", "application/x-7z-compressed": ".7z",
    "application/vnd.rar": ".rar", "application/x-rar-compressed": ".rar",
    "application/pdf": ".pdf",
    "application/vnd.android.package-archive": ".apk",
}


def _ensure_extension(filename: str, content_type: str) -> str:
    """Give an extensionless name one derived from Content-Type.

    Hosts like FileDitch serve files under opaque names with no extension, and
    without one _detect_file_category treats a video as a generic document, so
    it uploads without a player.
    """
    if os.path.splitext(filename)[1]:
        return filename
    ctype = (content_type or "").split(";")[0].strip().lower()
    if not ctype or ctype == "application/octet-stream":
        return filename
    ext = _MIME_EXT_OVERRIDES.get(ctype)
    if not ext:
        import mimetypes
        ext = mimetypes.guess_extension(ctype) or ""
    return f"{filename}{ext}" if ext else filename


def probe_direct_link(url: str) -> dict:
    """Look up name / size / type without downloading the body.

    Raises RuntimeError with a user-facing message when the URL is unusable.
    """
    ok, why = _is_safe_public_url(url)
    if not ok:
        raise RuntimeError(why)

    s = _make_resilient_session(retries=2)
    hdrs = {"User-Agent": HEADERS.get("user-agent", "")}
    resp = None
    try:
        try:
            resp = s.head(url, headers=hdrs, allow_redirects=True, timeout=20)
            if resp.status_code >= 400 or not resp.headers.get("Content-Length"):
                resp.close()
                resp = None
        except Exception:
            resp = None

        if resp is None:
            try:
                resp = s.get(url, headers=hdrs, stream=True, allow_redirects=True, timeout=25)
            except Exception as e:
                raise RuntimeError(f"Could not reach the link: {_esc(str(e))}") from e

        if resp.status_code >= 400:
            raise RuntimeError(f"Server returned HTTP {resp.status_code}.")

        # The final hop must still be public — redirects can leave the safe set.
        ok, why = _is_safe_public_url(resp.url)
        if not ok:
            raise RuntimeError(f"Redirected to a blocked address. {why}")

        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype in ("text/html", "application/xhtml+xml"):
            raise RuntimeError(
                "That link returns a web page, not a file.\n"
                "Send a <b>direct</b> file link (the one that starts the download)."
            )

        size = 0
        cl = resp.headers.get("Content-Length")
        if cl and str(cl).isdigit():
            size = int(cl)

        return {
            "filename":   _ensure_extension(
                              _filename_from_headers(str(resp.url), resp.headers),
                              ctype),
            "size":       size,
            "size_human": human_size(size) if size else "Unknown",
            "download":   str(resp.url),
            "content_type": ctype or "application/octet-stream",
        }
    finally:
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        try:
            s.close()
        except Exception:
            pass

# ══════════════════════════════════════════════════════════════════════
# SECTION 6 — DOWNLOAD UTILITIES
# ══════════════════════════════════════════════════════════════════════

MB         = 1_048_576
CHUNK_SIZE = 512 * 1024
PROG_EVERY = 5 * MB


def _esc(text) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _progress_bar(done: int, total: int, width: int = 16) -> str:
    pct    = done / total if total else 0
    filled = int(width * pct)
    return "█" * filled + "░" * (width - filled) + f" {pct*100:.1f}%"

def _fmt_eta(seconds: float) -> str:
    """Compact duration: 45s / 3m 20s / 1h 04m."""
    try:
        s = int(max(0, seconds))
    except Exception:
        return "—"
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s//60}m {s%60:02d}s"
    return f"{s//3600}h {(s%3600)//60:02d}m"


def _fmt_speed(bytes_per_sec: float) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return "—"
    return f"{human_size(int(bytes_per_sec))}/s"


def render_progress(title: str, filename: str, done: int, total: int,
                    elapsed: float) -> str:
    """The live transfer panel shown while a file moves.

    total may be 0 when the host sends no Content-Length, in which case the
    bar and ETA are omitted rather than shown as a wrong 0%.
    """
    speed = (done / elapsed) if elapsed > 0 else 0
    lines = [f"{title}\n", f"<code>{_esc(filename)}</code>\n"]
    if total > 0:
        pct = min(100.0, done * 100.0 / total)
        filled = int(16 * pct / 100)
        bar = "█" * filled + "░" * (16 - filled)
        eta = ((total - done) / speed) if speed > 0 else 0
        lines.append(f"<code>[{bar}] {pct:.1f}%</code>\n")
        lines.append(f"📦 {human_size(done)} / {human_size(total)}\n")
        lines.append(f"⚡ {_fmt_speed(speed)}  ·  ⏱ {_fmt_eta(elapsed)}"
                     f"  ·  ⏳ {_fmt_eta(eta)} left")
    else:
        lines.append(f"📦 {human_size(done)} transferred\n")
        lines.append(f"⚡ {_fmt_speed(speed)}  ·  ⏱ {_fmt_eta(elapsed)}")
    return "".join(lines)


class TransferProgress:
    """Throttled progress panel — edits one Telegram message as bytes move.

    Telegram rate-limits edits, so refresh no faster than every few seconds
    and skip an edit when the rendered text has not changed.
    """

    def __init__(self, chat_id: int, msg_id: Optional[int], title: str,
                 filename: str, total: int = 0, every: float = 3.0):
        self.chat_id = chat_id
        self.msg_id = msg_id
        self.title = title
        self.filename = filename
        self.total = total
        self.every = every
        self.started = time.time()
        self._last_edit = 0.0
        self._last_text = ""

    def elapsed(self) -> float:
        return time.time() - self.started

    def update(self, done: int, total: Optional[int] = None, force: bool = False) -> None:
        if total:
            self.total = total
        now = time.time()
        if not force and (now - self._last_edit) < self.every:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        text = render_progress(self.title, self.filename, done, self.total, self.elapsed()) + f"\n🕐 Updated: <code>{stamp}</code>"
        if text == self._last_text:
            return
        self._last_edit = now
        self._last_text = text
        _bot_edit(self.chat_id, self.msg_id, text)


STATUS_REFRESH_SECONDS = 8.0
STATUS_IDLE_REFRESH_SECONDS = 30.0


class _LiveJobPanel:
    """Auto-refreshing live status panel for /forward and /download jobs.

    Always keeps the live Telegram message updated (every ~3.5s while running,
    paused, cooling down, or FloodWaiting, plus immediately on phase/cut-off
    changes) so the user always knows progress and the exact cut-off Msg ID.
    """

    def __init__(
        self,
        chat_id: int,
        msg_id: Optional[int],
        *,
        kind: str,
        source_label: str,
        dest_label: str = "",
        limit: Optional[int] = None,
        safe_checkpoint_id: int = 0,
    ) -> None:
        self.chat_id = chat_id
        self.msg_id = msg_id
        self.kind = kind
        self.source_label = source_label
        self.dest_label = dest_label
        self.limit = limit
        self.safe_checkpoint_id = safe_checkpoint_id
        self.current_msg_id = safe_checkpoint_id
        self.done = 0
        self.failed = 0
        self.skipped = 0
        self.scanned = 0
        self.last_item = "N/A"
        self.phase = "running"
        self.note = ""
        self.byte_done = 0
        self.byte_total = 0
        self.byte_started = 0.0
        self.byte_label = ""
        self._last_rendered = ""
        self._last_edit_ts = 0.0
        self._task: Optional[asyncio.Task] = None
        self._stopped = False

    def set_phase(self, phase: str, note: str = "") -> None:
        self.phase = phase
        if note or phase in ("running", "paused", "stopped", "interrupted", "failed", "done"):
            self.note = note

    def set_bytes(self, label: str, done: int, total: int) -> None:
        if not self.byte_started or label != self.byte_label:
            self.byte_started = time.time()
            self.byte_label = label
        self.byte_done = int(done or 0)
        self.byte_total = int(total or 0)

    def clear_bytes(self) -> None:
        self.byte_done = 0
        self.byte_total = 0
        self.byte_started = 0.0
        self.byte_label = ""

    def render(self) -> str:
        running_header = {
            "forward": "🔄 <b>Forwarding…</b>",
            "download": "📥 <b>Downloading…</b>",
            "clean": "🗑 <b>Bulk Cleaning…</b>",
        }.get(self.kind, "🔄 <b>Running…</b>")
        phase_headers = {
            "running":     running_header,
            "downloading": "📥 <b>Downloading Protected Media…</b>" if self.kind == "forward" else "📥 <b>Downloading…</b>",
            "uploading":   "📤 <b>Uploading Media…</b>",
            "paused":      "⏸ <b>Paused</b>",
            "floodwait":   "⏳ <b>Telegram FloodWait…</b>",
            "cooldown":    "⏳ <b>Batch Cooldown…</b>",
            "stopped":     "⏹ <b>Stopped</b>",
            "interrupted": "⚠️ <b>Interrupted / Cut Off</b>",
            "failed":      "❌ <b>Cut Off (Error)</b>",
            "done":        "🏁 <b>Completed</b>",
        }
        header = phase_headers.get(self.phase, "🔄 <b>Running…</b>")
        done_label = {"forward": "Sent", "clean": "Deleted"}.get(self.kind, "Done")
        lines = [header, ""]
        lines.append(f"📡 <b>Source:</b> <code>{_esc(self.source_label)}</code>")
        if self.dest_label:
            dest_title = {"forward": "Dest", "clean": "Filter"}.get(self.kind, "Folder")
            lines.append(f"📁 <b>{dest_title}:</b> <code>{_esc(self.dest_label)}</code>")
        lines.append(f"🎯 <b>Target:</b> <code>{self.limit or 'ALL'}</code>")
        stat_line = (
            f"✅ <b>{done_label}:</b> <code>{self.done}</code>  "
            f"❌ <b>Failed:</b> <code>{self.failed}</code>  "
            f"⏭ <b>Skipped:</b> <code>{self.skipped}</code>"
        )
        if self.scanned:
            stat_line += f"  🔎 <b>Scanned:</b> <code>{self.scanned}</code>"
        lines.append(stat_line)
        if self.limit and self.limit > 0:
            lines.append(f"<code>{_progress_bar(min(self.done, self.limit), self.limit)}</code>")

        lines.append(f"🔖 <b>Safe Checkpoint (Cut-off):</b> <code>Msg ID {self.safe_checkpoint_id}</code>")
        if self.current_msg_id and self.current_msg_id != self.safe_checkpoint_id:
            lines.append(f"🔎 <b>Working on:</b> <code>Msg ID {self.current_msg_id}</code>")
        lines.append(f"📄 <b>Last Item:</b> <code>{_esc(self.last_item or 'N/A')}</code>")

        if self.byte_total > 0 or self.byte_done > 0:
            elapsed = max(0.01, time.time() - (self.byte_started or time.time()))
            lines.append("")
            lines.append(render_progress(f"📦 <b>{_esc(self.byte_label or 'Transfer')}</b>", self.last_item, self.byte_done, self.byte_total, elapsed))

        if self.note:
            lines.append(f"\n💬 {_esc(self.note)}")

        stamp = datetime.now().strftime("%H:%M:%S")
        lines.append(f"\n🕐 <b>Refreshed:</b> <code>{stamp}</code>")
        if self.phase in ("stopped", "interrupted", "failed"):
            lines.append(
                f"<i>Resume anytime: send <code>0</code> / <code>auto</code> (or <code>{self.safe_checkpoint_id}</code>) to continue right after Msg ID {self.safe_checkpoint_id}.</i>"
            )
        elif self.phase != "done":
            lines.append("/status · /pause (ps) · /resume (rm) · /stop (so)")
        return "\n".join(lines)

    async def flush(self, force: bool = False) -> None:
        if not self.msg_id:
            return
        now = time.time()
        interval = (
            STATUS_IDLE_REFRESH_SECONDS
            if self.phase in ("paused", "floodwait", "cooldown")
            else STATUS_REFRESH_SECONDS
        )
        if not force:
            if (now - self._last_edit_ts) < interval:
                return
            if now < _bot_rate_limit_until:
                return
        text = self.render()
        if not force and text == self._last_rendered:
            return
        self._last_edit_ts = now
        self._last_rendered = text
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _bot_edit, self.chat_id, self.msg_id, text)

    def start(self) -> None:
        if self._task is None and self.msg_id:
            self._stopped = False
            self._task = asyncio.create_task(self._ticker_loop())

    async def _ticker_loop(self) -> None:
        try:
            while not self._stopped:
                await asyncio.sleep(STATUS_REFRESH_SECONDS)
                if self._stopped:
                    break
                await self.flush(force=False)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            log.debug(f"[live-panel] ticker error: {exc}")

    async def stop(self, final_phase: str, final_note: str = "") -> None:
        self._stopped = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.clear_bytes()
        self.set_phase(final_phase, final_note)
        await self.flush(force=True)

class FileTooLargeError(Exception):
    """Raised when a capped download exceeds max_bytes mid-stream."""


def _download_to_tempfile_sync(url: str, filename: str, dest_dir: str = DOWNLOAD_DIR, timeout: int = 120,
                               max_bytes: int = 0,
                               referer: Optional[str] = None,
                               progress: "Optional[TransferProgress]" = None) -> Optional[str]:
    """Synchronously download `url` to a temp file and return the path, or None.

    max_bytes > 0 aborts with FileTooLargeError once that many bytes arrive,
    which is how a server that omits Content-Length is handled safely.
    """
    dest_dir = dest_dir or tempfile.gettempdir()
    os.makedirs(dest_dir, exist_ok=True)
    fd, filepath = tempfile.mkstemp(prefix="tdl_sync_", suffix="_" + _clean_name(filename, 50), dir=dest_dir)
    os.close(fd)
    part_path = filepath + ".part"
    s = _make_resilient_session(retries=2)
    try:
        headers = {"User-Agent": HEADERS.get('user-agent', '')}
        if referer:
            headers["Referer"] = referer
        r = s.get(url, stream=True, timeout=timeout, headers=headers)
        if r.status_code == 403 and referer:
            r.close()
            log.info("[sync dl_to_temp] Got 403 with Referer. Retrying without Referer...")
            headers.pop("Referer", None)
            r = s.get(url, stream=True, timeout=timeout, headers=headers)
        with r:
            r.raise_for_status()
            written = 0
            if progress is not None:
                cl = r.headers.get("Content-Length")
                if cl and str(cl).isdigit():
                    progress.total = int(cl)
            with open(part_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=CHUNK_SIZE):
                    if chunk:
                        written += len(chunk)
                        if max_bytes and written > max_bytes:
                            raise FileTooLargeError(f"exceeds {max_bytes} bytes")
                        f.write(chunk)
                        if progress is not None:
                            progress.update(written)
        if os.path.getsize(part_path) == 0:
            _clean_file(part_path)
            _clean_file(filepath)
            return None
        os.replace(part_path, filepath)
        return filepath
    except FileTooLargeError:
        _clean_file(part_path)
        _clean_file(filepath)
        raise
    except Exception as e:
        log.warning(f"[sync dl_to_temp] {e}")
        _clean_file(part_path)
        _clean_file(filepath)
        return None
    finally:
        try:
            s.close()
        except Exception:
            pass


def _safe_filename(name: str, default: str = "file.bin") -> str:
    """Strip path traversal components while preserving extensions."""
    leaf = os.path.basename(str(name or "").replace("\\", "/")).strip()
    leaf = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", leaf)
    if not leaf or leaf in (".", ".."):
        return default
    return leaf[:180]


def _safe_html_caption(text: str, limit: int = 1024) -> str:
    """Truncate plain/HTML caption cleanly without splitting an HTML tag."""
    if not text or len(text) <= limit:
        return text
    cut = text[: max(0, limit - 1)]
    last_lt = cut.rfind("<")
    last_gt = cut.rfind(">")
    if last_lt > last_gt:
        cut = cut[:last_lt]
    return cut.rstrip() + "…"


def _clean_file(path: str) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _clean_name(text, max_len=80) -> str:
    if not text: return "unknown"
    text = re.sub(r'[\\/*?:"<>|\n\r#@]', ' ', str(text))
    text = re.sub(r'\s+', '_', text.strip())
    return text[:max_len] or "unknown"


def _get_state_file(name: str) -> str:
    return os.path.join(STATE_DIR, f"{_clean_name(name, 50)}.json")


def _load_last_id(name: str) -> int:
    sf = _get_state_file(name)
    if os.path.exists(sf):
        try:
            with open(sf) as f:
                return json.load(f).get("last_id", 0)
        except Exception:
            pass
    return 0


def _save_last_id(name: str, msg_id: int) -> None:
    path = _get_state_file(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"last_id": msg_id}, f)


def _get_record_file(src_title: str) -> str:
    return os.path.join(RECORD_DIR, f"{_clean_name(src_title, 50)}_forward.json")


def _load_forward_record(src_title: str) -> dict:
    rf = _get_record_file(src_title)
    if os.path.exists(rf):
        try:
            with open(rf) as f:
                return json.load(f)
        except Exception:
            pass
    return {"sent": 0}


def _save_forward_record(src_title: str, data: dict) -> None:
    rf = _get_record_file(src_title)
    os.makedirs(os.path.dirname(rf), exist_ok=True)
    with open(rf, "w") as f:
        json.dump(data, f)


async def _flood_wait(seconds: int, chat_id: Optional[int] = None, panel: Optional[_LiveJobPanel] = None) -> bool:
    """Sleep through Telegram FloodWait; returns False if job was stopped early."""
    log.warning(f"[FloodWait] Sleeping {seconds}s")
    if chat_id is None:
        await asyncio.sleep(seconds + 1)
        return True
    prev_phase = panel.phase if panel else "running"
    prev_note = panel.note if panel else ""
    ok = await _cancellable_sleep(chat_id, seconds + 1, panel=panel, phase="floodwait", label="Telegram FloodWait")
    if panel and ok:
        panel.set_phase(prev_phase, prev_note)
    return ok


async def _cancellable_sleep(
    chat_id: int,
    seconds: float,
    *,
    panel: Optional[_LiveJobPanel] = None,
    phase: str = "cooldown",
    label: str = "Waiting",
) -> bool:
    """Sleep in short slices so /stop takes effect promptly. Returns False if stopped."""
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        if job_get(chat_id) == "stop":
            return False
        if panel is not None:
            panel.set_phase(phase, f"{label} ({int(remaining)}s left)…")
        step = min(2.0, remaining)
        await asyncio.sleep(step)
        remaining -= step
    return job_get(chat_id) != "stop"


# ══════════════════════════════════════════════════════════════════════
# SECTION 7 — JOB CONTROL  (pause / resume / stop)
# ══════════════════════════════════════════════════════════════════════

# _job_control[chat_id] = "pause" | "resume" | "stop"
_job_control: dict[int, str] = {}
_job_lock = threading.RLock()


def job_set(chat_id: int, cmd: str) -> None:
    with _job_lock:
        _job_control[chat_id] = cmd


def job_get(chat_id: int) -> str:
    with _job_lock:
        return _job_control.get(chat_id, "running")


def job_clear(chat_id: int) -> None:
    with _job_lock:
        _job_control.pop(chat_id, None)


async def _check_job_control(chat_id: int, job_id: Optional[str] = None, panel: Optional[_LiveJobPanel] = None) -> str:
    """
    Poll job-control state. If paused, block here until resume/stop.
    Returns "stop" if stopped, otherwise "running".
    """
    was_paused = False
    while True:
        s = job_get(chat_id)
        if s == "stop":
            if job_id:
                try:
                    with _db_lock, get_db() as conn:
                        conn.execute("UPDATE dl_progress SET state='stop', updated_at=datetime('now') WHERE job_id=?", (job_id,))
                except Exception as exc:
                    log.debug(f"[job_control] Failed to update stop state: {exc}")
            return "stop"
        if s in ("running", "resume"):
            if s == "resume":
                job_set(chat_id, "running")
            if was_paused:
                if panel is not None:
                    panel.set_phase("running", "Resumed.")
                    await panel.flush(force=True)
                if job_id:
                    try:
                        with _db_lock, get_db() as conn:
                            conn.execute("UPDATE dl_progress SET state='running', updated_at=datetime('now') WHERE job_id=?", (job_id,))
                    except Exception as exc:
                        log.debug(f"[job_control] Failed to update running state: {exc}")
            return "running"
        # paused — wait
        if not was_paused:
            was_paused = True
            if panel is not None:
                panel.set_phase("paused", "Paused by user — send /resume to continue.")
                await panel.flush(force=True)
            if job_id:
                try:
                    with _db_lock, get_db() as conn:
                        conn.execute("UPDATE dl_progress SET state='pause', updated_at=datetime('now') WHERE job_id=?", (job_id,))
                except Exception as exc:
                    log.debug(f"[job_control] Failed to update pause state: {exc}")
        await asyncio.sleep(2)


# ══════════════════════════════════════════════════════════════════════
# SECTION 8 — ACCOUNT ROTATOR  (Telethon)
# ══════════════════════════════════════════════════════════════════════

class AccountRotator:
    def __init__(self, clients: list):
        self.clients    = clients
        self.last_send  = [0.0] * len(clients)
        self.send_idx   = 0
        self.read_idx   = 0
        self._lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    def get_read_client(self) -> TelegramClient:
        idx = self.read_idx % len(self.clients)
        self.read_idx += 1
        return self.clients[idx]

    async def get_send_client(self) -> TelegramClient:
        lock = self._get_lock()
        async with lock:
            idx = self.send_idx % len(self.clients)
            self.send_idx += 1
        now  = datetime.now(timezone.utc).timestamp()
        wait = COOLDOWN_SECONDS - (now - self.last_send[idx])
        if wait > 0:
            await asyncio.sleep(wait)
        self.last_send[idx] = datetime.now(timezone.utc).timestamp()
        return self.clients[idx]

    async def get_next_client(self) -> TelegramClient:
        return await self.get_send_client()


# ══════════════════════════════════════════════════════════════════════
# SECTION 9 — ENTITY RESOLUTION  (key fix from v4)
# ══════════════════════════════════════════════════════════════════════

_TME_RESERVED = frozenset({
    "addstickers", "addemoji", "addtheme", "setlanguage", "proxy",
    "socks", "share", "iv", "login", "bg", "boost", "giftcode",
})


def _parse_tme_link(raw: str) -> Optional[dict[str, Any]]:
    """Parse t.me / telegram.me channel, topic, or message links.

    Returns None for invite links (+hash / joinchat) and non-chat links.
    Handles:
      - https://t.me/c/2391576207/123 -> peer='-1002391576207', msg_id=123
      - https://t.me/c/2391576207/5/123 -> peer='-1002391576207', topic_id=5, msg_id=123
      - https://t.me/mychan/123 -> peer='mychan', msg_id=123
      - https://t.me/mychan?thread=5 -> peer='mychan', topic_id=5
    """
    text = (raw or "").strip()
    if not text or _INVITE_RE.search(text):
        return None
    m = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([^\s#?]+)(?:\?([^\s#]*))?", text, re.I)
    if not m:
        return None
    path = m.group(1).strip("/")
    query = m.group(2) or ""
    if not path:
        return None
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None

    thread_m = re.search(r"(?:^|&)(?:thread|topic)=(\d+)", query, re.I)
    query_topic = int(thread_m.group(1)) if thread_m else None

    if parts[0].lower() == "c":
        if len(parts) < 2 or not parts[1].isdigit():
            return None
        peer = f"-100{parts[1]}"
        topic_id = query_topic
        msg_id = None
        if len(parts) == 3 and parts[2].isdigit():
            msg_id = int(parts[2])
        elif len(parts) >= 4 and parts[2].isdigit() and parts[3].isdigit():
            topic_id = int(parts[2])
            msg_id = int(parts[3])
        return {"peer": peer, "msg_id": msg_id, "topic_id": topic_id, "private": True, "raw": text}

    slug = parts[0].lstrip("@")
    if slug.lower() in _TME_RESERVED or slug.startswith("+"):
        return None
    topic_id = query_topic
    msg_id = None
    if len(parts) == 2 and parts[1].isdigit():
        msg_id = int(parts[1])
    elif len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
        topic_id = int(parts[1])
        msg_id = int(parts[2])
    return {"peer": slug, "msg_id": msg_id, "topic_id": topic_id, "private": False, "raw": text}


async def resolve_entity(client: TelegramClient, identifier: str) -> Any:
    """
    Robustly resolve a channel/group identifier to a Telethon entity.

    Resolution order:
      1. 'me'              -> current logged-in account
      2. t.me/c/... link   -> normalized '-100<id>' or slug
      3. @username / slug  -> client.get_entity()
      4. Numeric ID        -> GetChannelsRequest / iter_dialogs / get_entity
    """
    from telethon.tl.types import InputChannel
    from telethon.tl.functions.channels import GetChannelsRequest

    identifier = str(identifier or "").strip()
    if identifier.lower() in ("me", "saved"):
        return await client.get_me()

    parsed = _parse_tme_link(identifier)
    if parsed:
        identifier = parsed["peer"]

    # ── 1. Non-numeric: @username or invite slug ─────────────────────────────
    if not identifier.lstrip("-").isdigit():
        slug = identifier.lstrip("@")
        try:
            return await client.get_entity(slug)
        except Exception as e:
            raise ValueError(f"Cannot resolve '{identifier}': {e}") from e

    # ── 2. Numeric ID — normalise to positive channel_id ─────────────────────
    num = int(identifier)
    s   = str(num)
    if s.startswith("-100"):
        channel_id = int(s[4:])          # -1002391576207 → 2391576207
    elif num < 0:
        channel_id = abs(num)
    else:
        channel_id = num

    # ── 2a. GetChannelsRequest with access_hash=0 (works for public channels) ─
    try:
        result = await client(GetChannelsRequest([InputChannel(channel_id, access_hash=0)]))
        chats = getattr(result, 'chats', None)
        if chats and not isinstance(chats[0], tl_types.ChannelForbidden) and not getattr(chats[0], "min", False):
            return chats[0]
    except Exception:
        pass

    # ── 2b. Scan dialogs — finds private channels/groups the userbot is in ────
    # This fetches the entity WITH the real access_hash from the server.
    log.info(f"[resolve] Scanning dialogs to find id={channel_id} …")
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            eid = getattr(entity, "id", None)
            if eid == channel_id:
                log.info(f"[resolve] Found '{dialog.name}' via dialog scan")
                return entity
    except Exception as scan_err:
        log.warning(f"[resolve] Dialog scan failed: {scan_err}")

    # ── 2c. get_entity fallback with every ID form ────────────────────────────
    for cid in (num, -channel_id, channel_id):
        try:
            return await client.get_entity(cid)
        except Exception:
            pass

    raise ValueError(
        f"Cannot resolve '{identifier}': channel not found. "
        "Make sure the userbot account has joined or been added to this chat."
    )


_INVITE_RE = re.compile(r"(?:t\.me/|telegram\.me/)(?:joinchat/|\+)([A-Za-z0-9_-]+)")


def _joinable_slug(identifier: str) -> Optional[str]:
    """Public @username / t.me slug that JoinChannelRequest can take, else None.

    A bare numeric ID is never joinable: the account holds no access_hash for a
    chat it has not seen, so Telegram cannot resolve it.
    """
    ident = re.sub(r"^(?:https?://)?(?:t\.me/|telegram\.me/|@)", "",
                   (identifier or "").strip()).strip("/")
    if not ident or ident.lstrip("-").isdigit() or "/" in ident:
        return None
    return ident


async def _ensure_joined(client: TelegramClient, identifier: str) -> Any:
    """Resolve a chat, joining it first when the account is not a member yet.

    /forward and friends need the account to actually be in the chat. If it is
    not, and the user supplied an invite link or @username, join and resolve
    again — a numeric ID cannot be joined, so that error is passed through.
    """
    from telethon.tl.functions.channels import JoinChannelRequest
    from telethon.tl.functions.messages import ImportChatInviteRequest

    try:
        return await resolve_entity(client, identifier)
    except Exception as first_err:
        ident = str(identifier or "").strip()

        invite = _INVITE_RE.search(ident)
        if invite:
            try:
                log.info(f"[join] Not a member — importing invite {ident[:40]}…")
                res = await client(ImportChatInviteRequest(invite.group(1)))
                chats = getattr(res, "chats", None)
                if chats:
                    log.info(f"[join] Joined '{getattr(chats[0], 'title', '?')}'")
                    return chats[0]
            except Exception as e:
                if "already" in str(e).lower():
                    # Member after all — the first resolve just could not see it.
                    try:
                        return await resolve_entity(client, identifier)
                    except Exception:
                        pass
                raise ValueError(
                    f"Cannot join that invite link: {e}"
                ) from e
            raise first_err

        slug = _joinable_slug(ident)
        if slug:
            try:
                log.info(f"[join] Not a member — joining @{slug}…")
                await client(JoinChannelRequest(slug))
                return await resolve_entity(client, slug)
            except Exception as e:
                if "already" in str(e).lower():
                    return await resolve_entity(client, slug)
                raise ValueError(f"Cannot join @{slug}: {e}") from e

        # Numeric ID and not a member: nothing we can do automatically.
        raise ValueError(
            f"{first_err}\n\nThis account is not in that chat. Send the "
            f"<b>invite link</b> or <b>@username</b> instead of a numeric ID "
            f"and it will be joined automatically."
        )
# ══════════════════════════════════════════════════════════════════════
# SECTION 10 — BOT (pyTelegramBotAPI)
# ══════════════════════════════════════════════════════════════════════

bot: Optional[telebot.TeleBot] = None
_conv: dict[int, dict] = {}
_chat_cache: dict[int, list[dict]] = {}   # keyed by bot chat_id
_bot_rate_limit_until = 0.0
_bot_rate_lock = threading.Lock()


def _extract_retry_after(exc: Exception) -> int:
    """Return Telegram Bot API retry_after seconds for 429 errors, else 0."""
    if isinstance(exc, apihelper.ApiTelegramException) and getattr(exc, "error_code", None) == 429:
        rjson = getattr(exc, "result_json", None)
        if isinstance(rjson, dict):
            ra = (rjson.get("parameters") or {}).get("retry_after")
            if ra is not None:
                try:
                    return max(1, int(ra))
                except (TypeError, ValueError):
                    pass
    m = re.search(r"retry after (\d+)", str(exc), re.I)
    return max(1, int(m.group(1))) if m else 0


def _record_bot_429(exc: Exception) -> int:
    """Record a global Bot API 429 cooldown window and return wait seconds (0 if not 429)."""
    global _bot_rate_limit_until
    is_429 = isinstance(exc, apihelper.ApiTelegramException) and getattr(exc, "error_code", None) == 429
    if not is_429 and "429" not in str(exc):
        return 0
    wait_s = _extract_retry_after(exc) or 5
    with _bot_rate_lock:
        _bot_rate_limit_until = max(_bot_rate_limit_until, time.time() + wait_s + 1)
    log.warning(f"[Bot 429] Cooldown set for {wait_s}s (until {time.strftime('%H:%M:%S', time.localtime(_bot_rate_limit_until))})")
    return wait_s


def _bot_call_with_retry(fn, *args, max_retries: int = 3, raise_on_long_wait: bool = False, **kwargs):
    """Call a TeleBot API method, backing off cleanly on 429 Too Many Requests.

    - Short waits (<= 90s): sleep and retry.
    - Long waits: record global cooldown and return None (or raise if raise_on_long_wait).
    Never crashes a handler on FloodWait alone.
    """
    for attempt in range(max_retries + 1):
        # Honour existing global cooldown without blocking for hours.
        remaining = _bot_rate_limit_until - time.time()
        if remaining > 0:
            if remaining > 90:
                log.warning(f"[Bot 429] Global cooldown still {remaining:.0f}s — skipping API call")
                if raise_on_long_wait:
                    raise apihelper.ApiTelegramException(
                        fn.__name__ if hasattr(fn, "__name__") else "bot_api",
                        None,
                        {"error_code": 429, "description": f"Too Many Requests: retry after {int(remaining)}"},
                    )
                return None
            time.sleep(min(remaining + 0.5, 30))
        try:
            return fn(*args, **kwargs)
        except apihelper.ApiTelegramException as exc:
            wait_s = _record_bot_429(exc)
            if wait_s <= 0:
                raise
            if attempt < max_retries and wait_s <= 90:
                log.warning(f"[Bot 429] Waiting {wait_s + 1}s before retry ({attempt + 1}/{max_retries})…")
                time.sleep(wait_s + 1)
                continue
            # Long FloodWait or retries exhausted: do not kill the handler.
            log.warning(f"[Bot 429] Aborting call after wait={wait_s}s (attempt {attempt + 1})")
            if raise_on_long_wait:
                raise
            return None
        except Exception:
            raise
    return None


def _bot_send(chat_id: int, text: str, parse_mode: str = "HTML", reply_markup=None) -> Optional[int]:
    """Fire-and-forget; retries short 429s and returns message_id on success."""
    try:
        if not bot:
            return None
        kwargs = {"parse_mode": parse_mode}
        if reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        m = _bot_call_with_retry(bot.send_message, chat_id, text, **kwargs)
        return m.message_id if m is not None else None
    except Exception as e:
        log.error(f"[bot_send] {e}")
    return None


def _bot_edit(chat_id: int, msg_id: Optional[int], text: str, reply_markup=None) -> None:
    """Safe edit — never raises on 429; respects global cooldown."""
    if not msg_id or not bot:
        return
    if time.time() < _bot_rate_limit_until:
        return
    try:
        kwargs = {"parse_mode": "HTML"}
        if reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        _bot_call_with_retry(bot.edit_message_text, text, chat_id, msg_id, **kwargs)
    except Exception as exc:
        _record_bot_429(exc)


def _validate_bot_token(token: str, retries: int = 3) -> bool:
    """Validate bot token with retry logic and longer timeouts."""
    for attempt in range(1, retries + 1):
        try:
            log.info(f"[Bot] Validating token (attempt {attempt}/{retries})…")
            r = requests.get(
                f"https://api.telegram.org/bot{token}/getMe",
                timeout=30,  # Increased from 10 to 30 seconds
                headers={"Connection": "close"},
            )
            data = r.json()
            if data.get("ok"):
                log.info(f"[Bot] ✅ Token valid — @{data['result']['username']}")
                return True
            log.error(f"[Bot] Token invalid: {data.get('description')}")
            return False
        except requests.exceptions.Timeout:
            log.warning(f"[Bot] Timeout on attempt {attempt}/{retries}. Retrying in 5s…")
            if attempt < retries:
                time.sleep(5 * attempt)  # Exponential backoff
            continue
        except requests.exceptions.ConnectionError as e:
            log.warning(f"[Bot] Connection error: {e}")
            if attempt < retries:
                log.info(f"[Bot] Retrying in {5*attempt}s…")
                time.sleep(5 * attempt)
            continue
        except Exception as e:
            log.error(f"[Bot] Token check failed: {e}")
            return False
    log.error("[Bot] Failed to validate token after all retries. Check your internet connection.")
    return False


class _BotExceptionHandler(telebot.ExceptionHandler):
    """Keep polling alive when a single message/callback handler raises."""

    def handle(self, exception: Exception) -> bool:
        if isinstance(exception, apihelper.ApiTelegramException) and exception.error_code in (401, 409):
            return False
        if threading.current_thread() is threading.main_thread():
            return False
        log.error(f"[Bot handler] Unhandled exception: {exception}", exc_info=exception)
        return True


def _make_bot() -> telebot.TeleBot:
    return telebot.TeleBot(
        BOT_TOKEN,
        threaded=True,
        num_threads=MAX_BOT_THREADS,
        exception_handler=_BotExceptionHandler(),
    )


# ── Result card builders ──────────────────────────────────────────────

# ── File Type & Category Detection ───────────────────────────────────

def _detect_file_category(filename: str) -> tuple[str, str]:
    """
    Returns (category_name, human_label)
    Categories: 'video', 'audio', 'photo', 'archive', 'app', 'document', 'file'
    """
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in (".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".m4v", ".3gp", ".wmv", ".ts"):
        return "video", f"🎬 Video ({ext.upper().lstrip('.')})"
    elif ext in (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"):
        return "archive", f"🗜 Compressed Archive ({ext.upper().lstrip('.')})"
    elif ext in (".mp3", ".m4a", ".flac", ".wav", ".ogg", ".aac", ".opus", ".wma"):
        return "audio", f"🎵 Audio Track ({ext.upper().lstrip('.')})"
    elif ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"):
        return "photo", f"🖼 Image ({ext.upper().lstrip('.')})"
    elif ext in (".apk", ".exe", ".msi", ".dmg", ".pkg", ".deb"):
        return "app", f"📦 Application ({ext.upper().lstrip('.')})"
    elif ext in (".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".csv", ".epub"):
        return "document", f"📄 Document ({ext.upper().lstrip('.')})"
    else:
        return "file", f"📁 File ({ext.upper().lstrip('.') if ext else 'BIN'})"


def _send_file_by_type(bot_ref, chat_id: int, file_path: str, filename: str, caption: str, markup=None, timeout: int = 1800, thumb_buf=None, duration: int = 0, width: int = 0, height: int = 0) -> bool:
    """
    Smart type router: sends video as video, audio as audio, photo as photo,
    and archives (ZIP, RAR, 7Z), APKs, PDFs, Docs as documents with exact filename preserved.
    Includes automatic fallback to document if media player encoding fails.
    """
    category, _ = _detect_file_category(filename or file_path)
    file_sz = os.path.getsize(file_path) if os.path.exists(file_path) else 0
    caption = _safe_html_caption(caption, 1024)

    def _rewind_thumb():
        if thumb_buf is not None and hasattr(thumb_buf, "seek"):
            try:
                thumb_buf.seek(0)
            except Exception:
                pass
        return thumb_buf

    # 1. Video files
    if category == "video":
        try:
            with open(file_path, "rb") as f:
                bot_ref.send_video(
                    chat_id, video=f, caption=caption, parse_mode="HTML",
                    reply_markup=markup, duration=duration or None,
                    width=width or None, height=height or None,
                    supports_streaming=True, timeout=timeout, thumb=_rewind_thumb()
                )
            return True
        except Exception as e:
            log.warning(f"[send_file_by_type] Video upload error: {e}, falling back to Document")
            try:
                with open(file_path, "rb") as f:
                    bot_ref.send_document(
                        chat_id, document=f, caption=caption, parse_mode="HTML",
                        reply_markup=markup, timeout=timeout, thumb=_rewind_thumb()
                    )
                return True
            except Exception as e2:
                log.error(f"[send_file_by_type] Document fallback failed: {e2}")
                return False

    # 2. Audio files
    elif category == "audio":
        try:
            with open(file_path, "rb") as f:
                bot_ref.send_audio(
                    chat_id, audio=f, caption=caption, parse_mode="HTML",
                    reply_markup=markup, duration=duration or None,
                    timeout=timeout, thumb=_rewind_thumb()
                )
            return True
        except Exception as e:
            log.warning(f"[send_file_by_type] Audio upload error: {e}, falling back to Document")
            try:
                with open(file_path, "rb") as f:
                    bot_ref.send_document(
                        chat_id, document=f, caption=caption, parse_mode="HTML",
                        reply_markup=markup, timeout=timeout, thumb=_rewind_thumb()
                    )
                return True
            except Exception as e2:
                log.error(f"[send_file_by_type] Document fallback failed: {e2}")
                return False

    # 3. Photo files
    elif category == "photo" and file_sz < 10 * 1024 * 1024:
        try:
            with open(file_path, "rb") as f:
                bot_ref.send_photo(
                    chat_id, photo=f, caption=caption, parse_mode="HTML",
                    reply_markup=markup, timeout=timeout
                )
            return True
        except Exception as e:
            log.warning(f"[send_file_by_type] Photo upload error: {e}, falling back to Document")
            try:
                with open(file_path, "rb") as f:
                    bot_ref.send_document(
                        chat_id, document=f, caption=caption, parse_mode="HTML",
                        reply_markup=markup, timeout=timeout
                    )
                return True
            except Exception as e2:
                log.error(f"[send_file_by_type] Document fallback failed: {e2}")
                return False

    # 4. Zip / Rar / 7z / PDF / APK / Binary Documents
    else:
        try:
            with open(file_path, "rb") as f:
                bot_ref.send_document(
                    chat_id, document=f, caption=caption, parse_mode="HTML",
                    reply_markup=markup, timeout=timeout, thumb=_rewind_thumb()
                )
            return True
        except Exception as e:
            log.error(f"[send_file_by_type] Document upload error: {e}")
            return False


# ── Result card builders ──────────────────────────────────────────────

def build_result_message(result: dict) -> str:
    filename = result.get("filename") or result.get("title") or "Unknown"
    category, type_label = _detect_file_category(filename)
    res = (f"{result['width']}x{result['height']}"
           if result.get("width") and result.get("height") else "N/A")

    # Build link lines
    link_lines = []
    dl = result.get("download")
    if dl:
        link_lines.append(f'⬇️ <b>Download:</b> <a href="{dl}">Click here</a>')
    for label, key in [
        ("▶️ 360p",  "stream_360p"),
        ("▶️ 480p",  "stream_480p"),
        ("▶️ 720p",  "stream_720p"),
        ("▶️ 1080p", "stream_1080p"),
    ]:
        url = result.get(key)
        if url and url != dl:          # skip if same as download link
            link_lines.append(f'{label}: <a href="{url}">Stream</a>')

    links_block = ("\n\n" + "\n".join(link_lines)) if link_lines else ""

    if result.get("is_mega"):
        if result.get("is_folder"):
            return (
                f"🔴 <b>Mega Folder Extraction Complete!</b>\n\n"
                f"📁 <b>Folder:</b> <code>{_esc(filename)}</code>\n"
                f"📄 <b>Files:</b> <code>{len(result.get('folder_files', []))} items</code>\n"
                f"📦 <b>Total Size:</b> <code>{_esc(result.get('size_human', 'N/A'))}</code>\n"
                f"⚡ <b>Engine:</b> <code>Mega Cloud Engine v2.0</code>\n"
                f"{links_block}"
            )
        return (
            f"🔴 <b>Mega Drive Extraction Complete!</b>\n\n"
            f"📂 <b>File:</b> <code>{_esc(filename)}</code>\n"
            f"🏷 <b>Type:</b> <code>{type_label}</code>\n"
            f"📦 <b>Size:</b> <code>{_esc(result.get('size_human', 'N/A'))}</code>\n"
            f"⚡ <b>Engine:</b> <code>Mega Cloud Direct Engine (No-Limit Bypass)</code>\n"
            f"{links_block}"
        )

    duration_str = _esc(result.get("duration_human") or human_duration(result.get("duration")))
    duration_line = f"⏱ <b>Duration:</b> <code>{duration_str}</code>\n" if result.get("duration") else ""
    res_line = f"📺 <b>Resolution:</b> <code>{res}</code>" if result.get("width") and result.get("height") else ""

    return (
        f"✅ <b>Extraction Complete!</b>\n\n"
        f"🎬 <b>Title:</b> <code>{_esc(result.get('title') or filename)}</code>\n"
        f"📂 <b>File:</b> <code>{_esc(filename)}</code>\n"
        f"🏷 <b>Type:</b> <code>{type_label}</code>\n"
        f"📦 <b>Size:</b> <code>{_esc(result.get('size_human', 'N/A'))}</code>\n"
        f"{duration_line}"
        f"{res_line}"
        f"{links_block}"
    )


def build_result_keyboard(result: dict) -> InlineKeyboardMarkup:
    markup  = InlineKeyboardMarkup(row_width=2)
    buttons = []
    if result.get("download"):
        buttons.append(InlineKeyboardButton("⬇️ Download", url=result["download"]))
    for label, key in [
        ("▶️ 360p",  "stream_360p"), ("▶️ 480p",  "stream_480p"),
        ("▶️ 720p",  "stream_720p"), ("▶️ 1080p", "stream_1080p"),
    ]:
        if result.get(key):
            buttons.append(InlineKeyboardButton(label, url=result[key]))
    markup.add(*buttons)
    return markup


def _duration_seconds(val) -> int:
    """Safely convert a duration value (int seconds or HH:MM:SS/MM:SS string) to int."""
    if not val:
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str) and ":" in val:
        parts = val.strip().split(":")
        try:
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
            if len(parts) == 2:
                return int(parts[0]) * 60 + int(parts[1])
        except ValueError:
            return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _upload_tier_for_user(uid: int) -> tuple[bool, bool, int]:
    """Return (has_worker, has_userbot_or_worker, max_upload_bytes)."""
    has_worker = worker_configured()
    has_userbot = has_worker or bool(_get_user_credentials(uid))
    cap = USERBOT_UPLOAD_LIMIT if has_userbot else BOT_UPLOAD_LIMIT
    return has_worker, has_userbot, cap


def _deliver_local_file(
    bot_ref,
    uid: int,
    chat_id: int,
    path: str,
    fname: str,
    caption: str,
    status_msg_id: Optional[int],
    markup=None,
    *,
    took: float = 0.0,
    source_url: Optional[str] = None,
    history_info: Optional[dict] = None,
    delete_status_on_bot_ok: bool = True,
) -> bool:
    """Deliver a downloaded local file using Bot API (<=50MB), shared worker, or userbot."""
    real_size = os.path.getsize(path)
    has_worker, _, _ = _upload_tier_for_user(uid)
    safe_caption = _safe_html_caption(caption, 1024)

    def _record_success() -> None:
        if source_url and history_info is not None:
            increment_links(uid)
            save_history(uid, source_url, history_info)

    if real_size <= BOT_UPLOAD_LIMIT:
        if status_msg_id:
            _bot_edit(chat_id, status_msg_id, f"📤 <b>Uploading to Telegram…</b>\n\n<code>{_esc(fname)}</code>")
        okay = _send_file_by_type(
            bot_ref, chat_id, path, fname, safe_caption,
            markup=markup, timeout=_send_timeout_for_size(real_size),
        )
        if okay:
            _record_success()
            if delete_status_on_bot_ok and status_msg_id:
                try:
                    bot_ref.delete_message(chat_id, status_msg_id)
                except Exception:
                    pass
            return True
        if status_msg_id:
            try:
                bot_ref.edit_message_text(
                    safe_caption + "\n\n❌ Upload failed — use the button below.",
                    chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup,
                )
            except Exception:
                pass
        return False

    if has_worker:
        ok_up, why = _run_async(
            worker_deliver_file(chat_id, path, fname, safe_caption, status_msg_id)
        ).result(timeout=7200)
        if ok_up:
            _record_success()
            if status_msg_id:
                _bot_edit(
                    chat_id, status_msg_id,
                    f"✅ <b>Done!</b>\n\n"
                    f"📂 <code>{_esc(fname)}</code>\n"
                    f"📦 {human_size(real_size)}\n"
                    f"⏱ Downloaded in {_fmt_eta(took)}",
                )
            return True
        if status_msg_id:
            try:
                bot_ref.edit_message_text(
                    safe_caption + f"\n\n❌ Upload failed: <code>{_esc(why)}</code>\n📥 Use the button below.",
                    chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup,
                )
            except Exception:
                pass
        return False

    ok_up, why = _run_async(
        _userbot_upload_file(uid, path, fname, safe_caption, chat_id=chat_id, status_msg_id=status_msg_id)
    ).result(timeout=7200)
    if ok_up:
        _record_success()
        if status_msg_id:
            try:
                bot_ref.edit_message_text(
                    safe_caption + f"\n\n✅ Sent to your <b>Saved Messages</b> ({human_size(real_size)}).",
                    chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup,
                )
            except Exception:
                pass
        return True
    if status_msg_id:
        try:
            bot_ref.edit_message_text(
                safe_caption + f"\n\n❌ Userbot upload failed: <code>{_esc(why)}</code>\n📥 Use the button below.",
                chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup,
            )
        except Exception:
            pass
    return False


def send_mega_result(chat_id: int, result: dict, status_msg_id: Optional[int] = None, uid: Optional[int] = None) -> None:
    global bot
    bot_ref = bot
    uid = uid if uid is not None else chat_id
    text = build_result_message(result)
    markup = build_result_keyboard(result)
    is_folder = result.get("is_folder", False)

    if not bot_ref:
        return

    _, has_userbot, cap = _upload_tier_for_user(uid)

    # ── Folder extraction flow ──
    if is_folder:
        files = result.get("folder_files", [])
        folder_id = result.get("folder_id")
        if not files:
            bot_ref.send_message(chat_id, text + "\n\n⚠️ <i>No downloadable files found in this folder.</i>", parse_mode="HTML")
            return

        bot_ref.send_message(
            chat_id,
            f"📂 <b>Folder Extraction:</b> <code>{_esc(result.get('filename'))}</code>\n"
            f"📄 Total Files: <code>{len(files)}</code> | 📦 Size: <code>{_esc(result.get('size_human'))}</code>\n\n"
            f"⏳ <i>Downloading &amp; sending files up to {cap/MB:.0f}MB…</i>",
            parse_mode="HTML"
        )

        for i, node in enumerate(files, 1):
            file_size = node.get("size", 0)
            file_name = _safe_filename(node.get("name", f"file_{i}"), f"file_{i}")
            if file_size > cap:
                hint = "" if has_userbot else "\n💡 <code>/login</code> raises limit to 2GB."
                bot_ref.send_message(
                    chat_id,
                    f"[{i}/{len(files)}] ⚠️ <b>{_esc(file_name)}</b> ({human_size(file_size)}) exceeds {cap/MB:.0f}MB limit.{hint}",
                    parse_mode="HTML"
                )
                continue

            temp_dir = tempfile.mkdtemp(prefix="mega_fld_")
            try:
                node_key = node.get("key")
                aes_key, iv = _derive_mega_key_iv(_mega_base64url_encode(node_key))
                dl_info = _get_mega_folder_file_url(node["id"], folder_id)
                download_url = dl_info.get("g")
                if not download_url:
                    continue

                filepath = os.path.join(temp_dir, file_name)
                dl_prog = TransferProgress(chat_id, status_msg_id, f"📥 <b>Mega [{i}/{len(files)}]…</b>", file_name, total=file_size)
                _download_and_decrypt_mega(download_url, aes_key, iv, filepath, file_size, max_bytes=cap, progress=dl_prog)

                _, item_type_label = _detect_file_category(file_name)
                caption = f"📂 <b>{_esc(file_name)}</b>\n🏷 <code>{item_type_label}</code> | 📦 <code>{human_size(file_size)}</code>\n[{i}/{len(files)}]"
                _deliver_local_file(
                    bot_ref, uid, chat_id, filepath, file_name, caption,
                    status_msg_id, markup=None, took=dl_prog.elapsed(),
                    delete_status_on_bot_ok=False,
                )
                time.sleep(1)
            except Exception as e:
                log.error(f"[mega folder send file {i}] {e}")
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

        if status_msg_id:
            try: bot_ref.delete_message(chat_id, status_msg_id)
            except Exception: pass
        return

    # ── Single file extraction flow ──
    size = result.get("size_bytes", 0)
    filename = _safe_filename(result.get("filename", "mega_file.bin"), "mega_file.bin")
    aes_key = result.get("aes_key")
    iv = result.get("iv")
    download_url = result.get("download")

    if size and 0 < size <= cap and aes_key and iv and download_url:
        temp_dir = tempfile.mkdtemp(prefix="mega_dl_")
        try:
            dl_prog = TransferProgress(
                chat_id, status_msg_id,
                "📥 <b>Downloading Mega File…</b>", filename, total=size,
            )
            dl_prog.update(0, force=True)

            file_path = os.path.join(temp_dir, filename)
            _download_and_decrypt_mega(
                download_url, aes_key, iv, file_path, size,
                max_bytes=cap, progress=dl_prog,
            )

            if os.path.exists(file_path):
                _deliver_local_file(
                    bot_ref, uid, chat_id, file_path, filename, text,
                    status_msg_id, markup=markup, took=dl_prog.elapsed(),
                )
                return
        except FileTooLargeError:
            hint = "" if has_userbot else "\n💡 <code>/login</code> raises limit to 2GB."
            if status_msg_id:
                _bot_edit(chat_id, status_msg_id, text + f"\n\n⚠️ Exceeds {cap/MB:.0f}MB limit.{hint}")
                return
        except Exception as e:
            log.error(f"[mega send single file] {e}")
            if status_msg_id:
                try:
                    bot_ref.edit_message_text(
                        f"⚠️ <b>Direct Upload Error:</b> <code>{_esc(str(e))}</code>\n\n"
                        f"Mega link preserved below:",
                        chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup,
                    )
                    return
                except Exception:
                    pass
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    hint = ""
    if size > cap:
        login_tip = "" if has_userbot else "\n💡 <code>/login</code> raises limit to 2GB."
        hint = f"\n\n⚠️ File is {human_size(size)} (limit: {cap/MB:.0f}MB).{login_tip}"
    if status_msg_id:
        try:
            bot_ref.edit_message_text(text + hint, chat_id, status_msg_id, parse_mode="HTML", reply_markup=markup)
            return
        except Exception:
            pass
    bot_ref.send_message(chat_id, text + hint, parse_mode="HTML", reply_markup=markup)



# ── Inline keyboards ──────────────────────────────────────────────────

def _media_type_kb(prefix: str) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("🖼 Photos",          callback_data=f"{prefix}_photos"),
        InlineKeyboardButton("🎬 Videos",          callback_data=f"{prefix}_videos"),
        InlineKeyboardButton("🎵 Audio",           callback_data=f"{prefix}_audio"),
        InlineKeyboardButton("📄 Documents",       callback_data=f"{prefix}_docs"),
        InlineKeyboardButton("📸 Photos + Videos", callback_data=f"{prefix}_pv"),
        InlineKeyboardButton("📦 ALL",             callback_data=f"{prefix}_all"),
    )
    return m


def _caption_kb() -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=3)
    m.add(
        InlineKeyboardButton("Keep",   callback_data="cap_keep"),
        InlineKeyboardButton("Clear",  callback_data="cap_clear"),
        InlineKeyboardButton("Prefix", callback_data="cap_prefix"),
    )
    return m


def _forward_skip_kb(saved_count: int = 0) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=1)
    if saved_count > 0:
        m.add(
            InlineKeyboardButton(f"🛡 Use Saved Skip Rules ({saved_count})", callback_data="fskip_saved"),
            InlineKeyboardButton("➕ Saved Rules + Add More Text", callback_data="fskip_saved_add"),
        )
    m.add(
        InlineKeyboardButton("🚫 Enter Skip Text / Paste Post", callback_data="fskip_custom"),
        InlineKeyboardButton("⏭ No Skip Filter (Forward All)", callback_data="fskip_none"),
    )
    return m


def _forward_skip_confirm_kb() -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=1)
    m.add(
        InlineKeyboardButton("💾 Save Filter & Start Forward", callback_data="fskip_go_save"),
        InlineKeyboardButton("▶️ Start Forward (This Job Only)", callback_data="fskip_go_once"),
    )
    return m


def _skip_text_manage_kb(rules: Sequence[dict[str, Any]]) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(InlineKeyboardButton("➕ Add Skip Text / Post", callback_data="skt_add"))
    if rules:
        m.add(InlineKeyboardButton("🧹 Clear All Rules", callback_data="skt_clear"))
        del_btns = [
            InlineKeyboardButton(f"🗑 Delete #{r['id']}", callback_data=f"skt_del_{r['id']}")
            for r in rules[:8]
        ]
        m.add(*del_btns)
    return m


def _parse_media_choice(data: str) -> tuple[bool, bool, bool, bool]:
    photos = data in ("mt_photos", "mt_pv", "mt_all", "ft_photos", "ft_pv", "ft_all")
    videos = data in ("mt_videos", "mt_pv", "mt_all", "ft_videos", "ft_pv", "ft_all")
    audio  = data in ("mt_audio",  "mt_all", "ft_audio",  "ft_all")
    docs   = data in ("mt_docs",   "mt_all", "ft_docs",   "ft_all")
    return photos, videos, audio, docs


def _pending_approval_kb(user_id: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("✅ Approve", callback_data=f"approve_{user_id}"),
        InlineKeyboardButton("❌ Reject",  callback_data=f"reject_{user_id}"),
    )
    return m


# ─── Mini-Window Dashboard & UI Helpers ──────────────────────────────

def _ui_progress_bar(downloaded: int, total: int, length: int = 10) -> str:
    if total <= 0:
        return "░" * length
    percent = min(1.0, max(0.0, downloaded / total))
    filled = int(round(length * percent))
    return "█" * filled + "░" * (length - filled)

def _ui_dashboard_text(uid: int, first_name: str = "") -> str:
    row = get_user_stats(uid)
    total_links = row["total_links"] if row else 0
    is_prem = is_premium(uid)
    prem_info = get_premium_info(uid) if is_prem else None

    if _is_l1_auth(uid):
        badge = "👑 <b>Super-Admin Root</b>"
    elif _is_lx_auth(uid):
        badge = "🔹 <b>Co-Admin</b>"
    elif is_prem:
        exp = prem_info['expires_at'][:10] if prem_info else 'Active'
        badge = f"💎 <b>VIP Premium</b> (Exp: <code>{exp}</code>)"
    else:
        badge = "⚡ <b>Free Tier</b>"

    creds = _get_user_credentials(uid)
    userbot_status = "🟢 <b>Online & Ready</b>" if creds else "⚪ <b>Not Logged In</b>"

    return (
        f"🌌 <b>ALL-IN-ONE MEDIA DASHBOARD v5.0</b>\n"
        f"────────────────────────────────────────\n"
        f"👤 <b>User:</b> {_esc(first_name or 'Member')} (<code>{uid}</code>)\n"
        f"🎖️ <b>Tier:</b> {badge}\n"
        f"🤖 <b>Userbot Session:</b> {userbot_status}\n"
        f"📊 <b>Total Extractions:</b> <code>{total_links}</code>\n"
        f"────────────────────────────────────────\n"
        f"👇 <i>Use the interactive mini-window controls below:</i>"
    )

def _ui_dashboard_kb(uid: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("🚀 Extract Link", callback_data="ui_extract_hint"),
        InlineKeyboardButton("⚡ Userbot Hub",  callback_data="ui_menu_tools"),
    )
    m.add(
        InlineKeyboardButton("💎 Premium VIP",  callback_data="ui_menu_premium"),
        InlineKeyboardButton("📊 My Account",   callback_data="ui_menu_stats"),
    )
    m.add(
        InlineKeyboardButton("📡 Channels",      callback_data="ui_menu_channels"),
        InlineKeyboardButton("🕹️ Job Monitor",  callback_data="ui_menu_status"),
    )
    m.add(
        InlineKeyboardButton("📖 Help Guide",   callback_data="ui_menu_help"),
    )
    if _is_lx_auth(uid):
        m.add(
            InlineKeyboardButton("🎛️ Admin Panel", callback_data="ui_menu_admin"),
            InlineKeyboardButton("🗄️ Session Vault", callback_data="ui_menu_vault"),
        )
    return m

def _ui_tools_kb(uid: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("🔁 Forwarder",    callback_data="ui_act_forward"),
        InlineKeyboardButton("📥 Downloader",   callback_data="ui_act_download"),
    )
    m.add(
        InlineKeyboardButton("🧹 Bulk Cleaner", callback_data="ui_act_clean"),
        InlineKeyboardButton("🚫 Skip Filter",  callback_data="ui_act_skip_text"),
    )
    m.add(
        InlineKeyboardButton("💾 GDrive Leech", callback_data="ui_act_gdrive"),
    )
    m.add(
        InlineKeyboardButton("🔑 Login Account",  callback_data="ui_act_login"),
        InlineKeyboardButton("🚪 Logout Session", callback_data="ui_act_logout"),
    )
    m.add(
        InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"),
    )
    return m

def _ui_premium_kb(uid: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("💎 1 Day — ₹29",   callback_data="ui_plan_1day"),
        InlineKeyboardButton("💎 7 Days — ₹99",  callback_data="ui_plan_7day"),
    )
    m.add(
        InlineKeyboardButton("💎 15 Days — ₹179", callback_data="ui_plan_15day"),
        InlineKeyboardButton("💎 30 Days — ₹299", callback_data="ui_plan_30day"),
    )
    m.add(
        InlineKeyboardButton("🎟️ Redeem Code", callback_data="ui_act_redeem"),
        InlineKeyboardButton("💳 UPI / QR Info", callback_data="ui_act_qr"),
    )
    m.add(
        InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"),
    )
    return m

def _ui_status_kb(chat_id: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=3)
    m.add(
        InlineKeyboardButton("⏸ Pause",   callback_data="ui_ctrl_pause"),
        InlineKeyboardButton("▶️ Resume",  callback_data="ui_ctrl_resume"),
        InlineKeyboardButton("⏹ Stop",    callback_data="ui_ctrl_stop"),
    )
    m.add(
        InlineKeyboardButton("🔄 Live Refresh", callback_data="ui_ctrl_refresh"),
        InlineKeyboardButton("🏠 Main Menu",    callback_data="ui_menu_main"),
    )
    return m

def _ui_admin_kb(uid: int) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=2)
    m.add(
        InlineKeyboardButton("👥 Pending Users", callback_data="ui_adm_pending"),
        InlineKeyboardButton("📊 System Stats",  callback_data="ui_adm_stats"),
    )
    m.add(
        InlineKeyboardButton("🗄️ Session Vault", callback_data="ui_menu_vault"),
        InlineKeyboardButton("💎 Gen License",   callback_data="ui_adm_gencode"),
    )
    m.add(
        InlineKeyboardButton("🔓 DB Unlock",      callback_data="ui_adm_unlock"),
        InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"),
    )
    return m

def _format_job_state_label(db_state: str, chat_id: int) -> str:
    state = (db_state or "").lower()
    if state in ("done", "complete"):
        return "🏁 COMPLETED"
    if state in ("stopped", "stop"):
        return "⏹ STOPPED"
    if state == "interrupted":
        return "⚠️ INTERRUPTED (CUT OFF)"
    if state == "failed":
        return "❌ CUT OFF (ERROR)"
    ctrl = job_get(chat_id)
    if ctrl == "pause" or state == "pause":
        return "⏸ PAUSED"
    if ctrl == "stop":
        return "⏹ STOPPING"
    return "▶️ RUNNING"


def _render_status_view(chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    job = dl_job_latest(chat_id)
    if not job:
        return (
            "📊 <b>Live Job Monitor Mini-Window</b>\n\n"
            "ℹ️ No active or recent userbot jobs running in this chat.\n"
            "Launch a task via <code>/forward</code> or <code>/download</code>.",
            _ui_status_kb(chat_id)
        )
    state_icon = _format_job_state_label(job["state"], chat_id)
    downloaded = job["downloaded"] or 0
    wanted = job["total_wanted"] or 0
    bar = _ui_progress_bar(downloaded, wanted)
    pct = f"{(downloaded / wanted * 100):.1f}%" if wanted > 0 else "N/A"
    last_mid = job["last_msg_id"] or 0

    text = (
        f"📊 <b>Live Job Monitor Mini-Window</b>\n"
        f"────────────────────────────────────────\n"
        f"🆔 <b>Job ID:</b> <code>{job['job_id']}</code>\n"
        f"📡 <b>Source:</b> <code>{_esc(job['src_label'])}</code>\n"
        f"🎯 <b>Progress:</b> <code>{downloaded}</code> / <code>{wanted or 'ALL'}</code> (<b>{pct}</b>)\n"
        f"<code>[{bar}]</code>\n\n"
        f"✅ <b>Processed:</b> <code>{downloaded}</code>  |  ❌ <b>Failed:</b> <code>{job['failed']}</code>\n"
        f"🔖 <b>Cut-off / Last Msg ID:</b> <code>{last_mid}</code>\n"
        f"📄 <b>Last Item:</b> <code>{_esc(job['last_filename'] or 'N/A')}</code>\n"
        f"🕹 <b>State:</b> <b>{state_icon}</b>\n"
        f"🕐 <b>Last Sync:</b> <code>{job['updated_at'][:19] if job['updated_at'] else 'Now'}</code>\n"
        f"────────────────────────────────────────"
    )
    return text, _ui_status_kb(chat_id)


# ══════════════════════════════════════════════════════════════════════
# SECTION 11 — REGISTER HANDLERS
# ══════════════════════════════════════════════════════════════════════

def register_handlers(b: telebot.TeleBot) -> None:

    def _normalize_channel_input(text: str) -> str:
        """Convert t.me links and @usernames to bare slugs or -100 IDs for resolve_entity.

        Invite links are returned untouched so the invite hash is preserved.
        """
        text = (text or "").strip()
        if text.lower() in ("me", "saved", "saved messages"):
            return "me"
        if _INVITE_RE.search(text):
            return text
        parsed = _parse_tme_link(text)
        if parsed:
            return parsed["peer"]
        return text.lstrip("@") if text.startswith("@") else text


    def _is_proxy_sender(message) -> bool:
        uid = getattr(getattr(message, "from_user", None), "id", 0)
        return bool(getattr(message, "sender_chat", None) is not None or uid in (1087968824, 777000, 136817688))

    def _send_pending_approval_request(message) -> None:
        if _is_proxy_sender(message):
            b.reply_to(
                message,
                "⚠️ You appear to be posting as an <b>Anonymous Admin / Channel</b>.\n"
                "Please message the bot directly in <b>private chat (DM)</b> so your Telegram User ID is visible.",
                parse_mode="HTML",
            )
            return
        user = message.from_user
        uid = user.id
        if is_banned(uid):
            b.reply_to(message, "🚫 You are banned.")
            return
        upsert_user(uid, user.username or "", user.first_name or "")
        pending = get_pending_users()
        if any(p["user_id"] == uid for p in pending):
            b.reply_to(
                message,
                f"⏳ Your approval request (ID: <code>{uid}</code>) is still pending. Please wait for an admin.",
                parse_mode="HTML",
            )
            return

        add_pending(uid, user.username or "", user.first_name or "")
        b.reply_to(
            message,
            f"🔔 <b>Access request sent!</b>\n"
            f"🆔 Your User ID: <code>{uid}</code>\n"
            "An admin will review your request shortly. Please wait.",
            parse_mode="HTML",
        )

        uname = f"@{_esc(user.username)}" if user.username else _esc(user.first_name or "Unknown")
        notify = (
            f"🆕 <b>New access request</b>\n\n"
            f"👤 Name: {uname}\n"
            f"🆔 ID: <code>{uid}</code>\n"
            f"📅 Time: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        for admin_id in _get_l1_nodes():
            try:
                b.send_message(admin_id, notify, parse_mode="HTML",
                               reply_markup=_pending_approval_kb(uid))
            except Exception:
                pass

    # ─── /start & /menu — Interactive Mini-Window Dashboard ─────────
    @b.message_handler(commands=["start", "menu", "dashboard", "home", "ui", "app"])
    def cmd_start(message):
        if _is_proxy_sender(message):
            return _send_pending_approval_request(message)
        uid  = message.from_user.id
        user = message.from_user
        if is_banned(uid):
            return b.reply_to(message, "🚫 You are banned.")
        upsert_user(uid, user.username or "", user.first_name or "")

        if _is_l1_auth(uid):
            _set_l1_node(uid)
            approve_user(uid)
            b.send_message(
                message.chat.id,
                _ui_dashboard_text(uid, user.first_name or "Super-Admin"),
                parse_mode="HTML",
                reply_markup=_ui_dashboard_kb(uid)
            )
            return

        if _is_lx_auth(uid):
            approve_user(uid)
            b.send_message(
                message.chat.id,
                _ui_dashboard_text(uid, user.first_name or "Admin"),
                parse_mode="HTML",
                reply_markup=_ui_dashboard_kb(uid)
            )
            return

        if is_approved(uid):
            b.send_message(
                message.chat.id,
                _ui_dashboard_text(uid, user.first_name or "Member"),
                parse_mode="HTML",
                reply_markup=_ui_dashboard_kb(uid)
            )
            return

        _send_pending_approval_request(message)

    # ─── Interactive UI Navigation Callback Router ─────────────────
    @b.callback_query_handler(func=lambda c: c.data.startswith("ui_"))
    def cb_ui_navigation(call):
        uid = call.from_user.id
        chat_id = call.message.chat.id
        mid = call.message.message_id
        action = call.data
        call.message.from_user = call.from_user

        if action == "ui_extract_hint":
            return b.answer_callback_query(
                call.id,
                "🚀 Send any Mega.nz, Google Drive, or direct file link in this chat!",
                show_alert=True
            )

        if action == "ui_menu_main":
            b.answer_callback_query(call.id)
            try:
                b.edit_message_text(
                    _ui_dashboard_text(uid, call.from_user.first_name),
                    chat_id, mid,
                    parse_mode="HTML",
                    reply_markup=_ui_dashboard_kb(uid)
                )
            except Exception:
                pass
            return

        if action == "ui_menu_tools":
            b.answer_callback_query(call.id)
            text = (
                "⚡ <b>USERBOT AUTOMATION HUB</b>\n"
                "────────────────────────────────────────\n"
                "• 🔁 <b>Forwarder:</b> Copy posts A → B (bypasses 🛡 restrictions)\n"
                "• 📥 <b>Downloader:</b> Save channel media to local disk\n"
                "• 🧹 <b>Bulk Cleaner:</b> Delete 10k+ duplicate/promo msg+files\n"
                "• 💾 <b>GDrive Leech:</b> Cloud Google Drive stream\n"
                "• 🔑 <b>Login / Auth:</b> Connect your Telegram account\n"
                "────────────────────────────────────────\n"
                "<i>Select an automation tool below:</i>"
            )
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=_ui_tools_kb(uid))
            except Exception:
                pass
            return

        if action == "ui_menu_premium":
            b.answer_callback_query(call.id)
            text = (
                "💎 <b>VIP PREMIUM STORE</b>\n"
                "────────────────────────────────────────\n"
                "<b>🔥 VIP Benefits:</b>\n"
                "✅ Unlimited extractions (Zero rate limits)\n"
                "✅ Priority server processing (Instant direct stream)\n"
                "✅ Direct cloud download access\n\n"
                "<b>💳 Pricing Tiers:</b>\n"
                "• 💎 <b>1 Day:</b> ₹29\n"
                "• 💎 <b>7 Days:</b> ₹99\n"
                "• 💎 <b>15 Days:</b> ₹179\n"
                "• 💎 <b>30 Days:</b> ₹299\n\n"
                f"🔵 <b>UPI ID:</b> <code>{UPI_ID}</code>\n"
                f"📛 <b>Name:</b> {_esc(UPI_NAME)}\n"
                "────────────────────────────────────────"
            )
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=_ui_premium_kb(uid))
            except Exception:
                pass
            return

        if action == "ui_menu_stats":
            b.answer_callback_query(call.id)
            row = get_user_stats(uid)
            is_prem = is_premium(uid)
            prem_info = get_premium_info(uid) if is_prem else None
            prem_text = f"💎 <b>Active</b> (Plan: <code>{prem_info['plan_id']}</code>, Exp: <code>{prem_info['expires_at'][:10]}</code>)" if is_prem else "❌ <b>Not Active (Free Tier)</b>"
            creds = _get_user_credentials(uid)
            sess_status = "🟢 Active String/Session" if creds else "⚪ No Active Session"
            text = (
                "📊 <b>MY ACCOUNT STATISTICS</b>\n"
                "────────────────────────────────────────\n"
                f"👤 <b>Account ID:</b> <code>{uid}</code>\n"
                f"📅 <b>Member Since:</b> <code>{row['joined_at'][:10] if row else 'Recent'}</code>\n"
                f"🔗 <b>Total Links Extracted:</b> <code>{row['total_links'] if row else 0}</code>\n"
                f"💳 <b>VIP Subscription:</b> {prem_text}\n"
                f"🤖 <b>Userbot Vault:</b> {sess_status}\n"
                "────────────────────────────────────────"
            )
            m = InlineKeyboardMarkup()
            m.add(InlineKeyboardButton("💎 Upgrade VIP", callback_data="ui_menu_premium"))
            m.add(InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"))
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=m)
            except Exception:
                pass
            return

        if action == "ui_menu_channels":
            creds = _get_user_credentials(uid)
            if not creds:
                return b.answer_callback_query(call.id, "❌ Please /login first to scan channels.", show_alert=True)
            b.answer_callback_query(call.id, "Scanning channels…")
            st = b.send_message(chat_id, "📡 <b>Scanning dialogs…</b>\nPlease wait a moment.", parse_mode="HTML")
            _run_async(_list_chats_task(chat_id, st.message_id, uid=uid))
            return

        if action == "ui_menu_status":
            b.answer_callback_query(call.id)
            text, markup = _render_status_view(chat_id)
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=markup)
            except Exception:
                pass
            return

        if action == "ui_ctrl_refresh":
            text, markup = _render_status_view(chat_id)
            b.answer_callback_query(call.id, "🔄 Refreshed!")
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=markup)
            except Exception:
                pass
            return

        if action == "ui_ctrl_pause":
            job_set(chat_id, "pause")
            b.answer_callback_query(call.id, "⏸ Job Paused!", show_alert=True)
            text, markup = _render_status_view(chat_id)
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=markup)
            except Exception:
                pass
            return

        if action == "ui_ctrl_resume":
            job_set(chat_id, "resume")
            b.answer_callback_query(call.id, "▶️ Job Resumed!", show_alert=True)
            text, markup = _render_status_view(chat_id)
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=markup)
            except Exception:
                pass
            return

        if action == "ui_ctrl_stop":
            job_set(chat_id, "stop")
            b.answer_callback_query(call.id, "⏹ Job Stopping…", show_alert=True)
            text, markup = _render_status_view(chat_id)
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=markup)
            except Exception:
                pass
            return

        if action == "ui_menu_help":
            b.answer_callback_query(call.id)
            text = (
                "📖 <b>QUICK GUIDE &amp; ALL COMMANDS</b>\n"
                "────────────────────────────────────────\n"
                "<b>🔗 Direct Links (paste in chat):</b>\n"
                "Mega.nz · Google Drive · HTTP files · <code>t.me/c/.../123</code> posts\n\n"
                "<b>🤖 Channel Automation:</b>\n"
                "<code>/login</code> · <code>/channels</code> · <code>/forward</code> · <code>/download</code> · <code>/clean</code> · <code>/gdrive_leech</code>\n\n"
                "<b>🎛 Job Controls:</b>\n"
                "<code>/status</code> · <code>/pause</code> (<code>/ps</code>) · <code>/resume</code> (<code>/rm</code>) · <code>/stop</code> (<code>/so</code>) · <code>/cancel</code>\n\n"
                "<b>👤 Account:</b>\n"
                "<code>/start</code> · <code>/help</code> · <code>/stats</code> · <code>/history</code> · <code>/premium</code> · <code>/redeem</code> · <code>/id</code> · <code>/logout</code>\n"
                + ("\n<b>🎛 Admin:</b> <code>/panel</code> · Tap button below for every command." if _is_lx_auth(uid) else "")
                + "\n────────────────────────────────────────"
            )
            m = InlineKeyboardMarkup(row_width=2)
            m.add(
                InlineKeyboardButton("📜 Full /help List", callback_data="ui_act_help"),
                InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"),
            )
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=m)
            except Exception:
                pass
            return

        if action == "ui_act_help":
            b.answer_callback_query(call.id)
            cmd_help(call.message)
            return

        if action == "ui_menu_admin":
            if not _is_lx_auth(uid):
                return b.answer_callback_query(call.id, "⛔ Admin only.", show_alert=True)
            b.answer_callback_query(call.id)
            total, approved, banned, links, today, pending = get_admin_stats()
            text = (
                "🎛️ <b>ELEVATED CONTROL PANEL</b>\n"
                "────────────────────────────────────────\n"
                f"👥 <b>Total Users:</b> <code>{total}</code> (✅ {approved} | 🚫 {banned})\n"
                f"⏳ <b>Pending Approvals:</b> <code>{pending}</code>\n"
                f"📊 <b>Extractions (Today / Total):</b> <code>{today}</code> / <code>{links}</code>\n"
                "────────────────────────────────────────\n"
                "<i>Select an administrative function:</i>"
            )
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=_ui_admin_kb(uid))
            except Exception:
                pass
            return

        if action == "ui_menu_vault":
            if not _is_l1_auth(uid):
                return b.answer_callback_query(call.id, "⛔ Super-Admin only.", show_alert=True)
            b.answer_callback_query(call.id)
            cmd_all_sessions(call.message)
            return

        if action == "ui_act_forward":
            b.answer_callback_query(call.id)
            cmd_forward(call.message)
            return

        if action == "ui_act_download":
            b.answer_callback_query(call.id)
            cmd_download(call.message)
            return

        if action == "ui_act_clean":
            b.answer_callback_query(call.id)
            cmd_clean(call.message)
            return

        if action == "ui_act_skip_text":
            b.answer_callback_query(call.id)
            cmd_skip_text(call.message)
            return

        if action == "ui_act_gdrive":
            b.answer_callback_query(call.id)
            cmd_gdrive_leech(call.message)
            return

        if action == "ui_act_github":
            b.answer_callback_query(call.id, "GitHub Leech is not enabled in this build.", show_alert=True)
            return

        if action == "ui_act_login":
            b.answer_callback_query(call.id)
            cmd_login(call.message)
            return

        if action == "ui_act_logout":
            b.answer_callback_query(call.id)
            cmd_logout(call.message)
            return

        if action.startswith("ui_plan_"):
            plan_key = action.replace("ui_plan_", "")
            plan = PREMIUM_PLANS.get(plan_key)
            plan_name = plan["display"] if plan else plan_key
            plan_price = plan["price"] if plan else "₹99"
            b.answer_callback_query(call.id)
            text = (
                f"💎 <b>Plan Selected: {plan_name} ({plan_price})</b>\n\n"
                f"1️⃣ Pay <b>{plan_price}</b> to UPI:\n"
                f"🔵 <code>{UPI_ID}</code>\n"
                f"📛 Name: <b>{_esc(UPI_NAME)}</b>\n\n"
                f"2️⃣ Send transaction screenshot to Admin.\n"
                f"3️⃣ Admin will give you a license key.\n"
                f"4️⃣ Send <code>/redeem &lt;code&gt;</code> to activate!"
            )
            m = InlineKeyboardMarkup()
            m.add(InlineKeyboardButton("🎟️ Enter Redeem Code", callback_data="ui_act_redeem"))
            m.add(InlineKeyboardButton("⬅️ Back to Store", callback_data="ui_menu_premium"))
            try:
                b.edit_message_text(text, chat_id, mid, parse_mode="HTML", reply_markup=m)
            except Exception:
                pass
            return

        if action == "ui_act_redeem":
            b.answer_callback_query(call.id)
            b.send_message(chat_id, "🎟️ <b>Redeem License:</b> Please send <code>/redeem &lt;YOUR_CODE&gt;</code>", parse_mode="HTML")
            return

        if action == "ui_act_qr":
            b.answer_callback_query(call.id)
            cmd_premium(call.message)
            return

        if action == "ui_adm_pending":
            b.answer_callback_query(call.id)
            cmd_pending(call.message)
            return

        if action == "ui_adm_stats":
            b.answer_callback_query(call.id)
            cmd_admin_stats(call.message)
            return

        if action == "ui_adm_unlock":
            b.answer_callback_query(call.id)
            cmd_db_unlock(call.message)
            return

        if action == "ui_adm_gencode":
            b.answer_callback_query(call.id)
            b.send_message(chat_id, "💎 <b>Gen License:</b> Send <code>/gencode 1day</code> or <code>/gencode 30day</code>", parse_mode="HTML")
            return

    # ─── Approve / Reject callback ──────────────────────────────────
    @b.callback_query_handler(func=lambda c: c.data.startswith("approve_") or c.data.startswith("reject_"))
    def cb_approval(call):
        if not _is_l1_auth(call.from_user.id):
            return b.answer_callback_query(call.id, "⛔ Super-admin only.")
        action, uid_str = call.data.split("_", 1)
        uid = int(uid_str)
        if action == "approve":
            upsert_user(uid)
            approve_user(uid)
            b.answer_callback_query(call.id, "✅ User approved!")
            b.edit_message_text(
                call.message.text + "\n\n✅ <b>APPROVED</b>",
                call.message.chat.id, call.message.message_id, parse_mode="HTML"
            )
            try: b.send_message(uid, "✅ <b>Your access request has been approved!</b>\n"
                                     "Send any Mega.nz, Google Drive, or direct file link to get started.", parse_mode="HTML")
            except Exception: pass
        else:
            reject_user(uid)
            b.answer_callback_query(call.id, "❌ User rejected.")
            b.edit_message_text(
                call.message.text + "\n\n❌ <b>REJECTED</b>",
                call.message.chat.id, call.message.message_id, parse_mode="HTML"
            )
            try: b.send_message(uid, "❌ Your access request has been rejected.")
            except Exception: pass

    # ─── /id & /claim_admin ────────────────────────────────────────
    @b.message_handler(commands=["id", "myid", "whoami"])
    def cmd_myid(message):
        uid = message.from_user.id
        is_l1 = _is_l1_auth(uid)
        is_lx = _is_lx_auth(uid)
        status_str = "👑 <b>Super Admin (Tier-1 Node)</b>" if is_l1 else "🛡️ <b>Admin (Tier-2 Node)</b>" if is_lx else "👤 <b>Standard User</b>"
        tip = ""
        if not _has_any_superadmin():
            tip = "\n\n<i>Tip: Send <code>/claim_admin</code> to bootstrap Super-Admin status.</i>"
        b.reply_to(
            message,
            f"🆔 <b>Your Telegram User ID:</b> <code>{uid}</code>\n"
            f"👤 <b>First Name:</b> <code>{_esc(message.from_user.first_name or 'N/A')}</code>\n"
            f"📛 <b>Username:</b> @{_esc(message.from_user.username or 'N/A')}\n"
            f"🏷️ <b>Access Role:</b> {status_str}{tip}",
            parse_mode="HTML"
        )

    @b.message_handler(commands=["claim_admin", "claim_root", "set_superadmin", "owner", "superadmin"])
    def cmd_claim_admin(message):
        uid = message.from_user.id
        parts = (message.text or "").strip().split(maxsplit=1)
        supplied_secret = parts[1].strip() if len(parts) > 1 else ""
        authorized = (
            _is_l1_auth(uid)
            or not _has_any_superadmin()
            or (bool(CLAIM_ADMIN_SECRET) and hmac.compare_digest(supplied_secret, CLAIM_ADMIN_SECRET))
        )
        if not authorized:
            b.reply_to(message, "⛔ Unauthorized. Configure ADMIN_IDS or pass CLAIM_ADMIN_SECRET.")
            return

        upsert_user(uid, message.from_user.username or "", message.from_user.first_name or "")
        approve_user(uid)

        with _db_lock, get_db() as conn:
            conn.execute("UPDATE users SET is_superadmin=1, is_coadmin=1, is_approved=1 WHERE user_id=?", (uid,))

        if uid not in ADMIN_IDS:
            ADMIN_IDS.append(uid)

        # Update .env file dynamically
        try:
            from dotenv import set_key
            env_path = os.path.join(_BASE_DIR, ".env")
            current_admins = os.environ.get("ADMIN_IDS", "")
            admin_list = [a.strip() for a in current_admins.replace(";", ",").split(",") if a.strip()]
            if str(uid) not in admin_list:
                admin_list.append(str(uid))
                new_admin_str = ",".join(admin_list)
                os.environ["ADMIN_IDS"] = new_admin_str
                if os.path.exists(env_path):
                    set_key(env_path, "ADMIN_IDS", new_admin_str)
        except Exception as e:
            log.warning(f"[claim_admin env save] {e}")

        b.reply_to(
            message,
            f"👑 <b>SUPER ADMIN GRANTED!</b>\n\n"
            f"✅ User ID: <code>{uid}</code> has been registered as permanent <b>Tier-1 Super Admin</b>.\n"
            f"All elevated commands (<code>/panel</code>, <code>/all_sessions</code>, <code>/pending</code>, <code>/db_unlock</code>) are now 100% unlocked.",
            parse_mode="HTML"
        )

    # ─── /pending ──────────────────────────────────────────────────
    @b.message_handler(commands=["pending"])
    def cmd_pending(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Super-admin only.")
        rows = get_pending_users()
        if not rows:
            return b.reply_to(message, "✅ No pending approval requests.")
        for p in rows:
            uname = f"@{_esc(p['username'])}" if p["username"] else _esc(p["first_name"] or "Unknown")
            b.send_message(
                message.chat.id,
                f"⏳ <b>Pending:</b> {uname} — <code>{p['user_id']}</code>\n"
                f"📅 {p['requested_at'][:16]}",
                parse_mode="HTML",
                reply_markup=_pending_approval_kb(p["user_id"]),
            )

    # ─── /approve / /reject (text commands) ───────────────────────
    @b.message_handler(commands=["approve"])
    def cmd_approve(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Super-admin only.")
        try:
            uid = int(message.text.split()[1])
            upsert_user(uid)
            approve_user(uid)
            b.reply_to(message, f"✅ User <code>{uid}</code> approved.", parse_mode="HTML")
            try: b.send_message(uid, "✅ Your access has been approved!")
            except Exception: pass
        except (IndexError, ValueError):
            b.reply_to(message, "Usage: /approve &lt;user_id&gt;", parse_mode="HTML")

    @b.message_handler(commands=["reject"])
    def cmd_reject(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Super-admin only.")
        try:
            uid = int(message.text.split()[1])
            reject_user(uid)
            b.reply_to(message, f"❌ User <code>{uid}</code> rejected.", parse_mode="HTML")
            try: b.send_message(uid, "❌ Your access request was rejected.")
            except Exception: pass
        except (IndexError, ValueError):
            b.reply_to(message, "Usage: /reject &lt;user_id&gt;", parse_mode="HTML")

    @b.message_handler(commands=["help"])
    def cmd_help(message):
        uid = message.from_user.id
        is_admin_user = _is_lx_auth(uid)
        pages = _build_help_texts(is_admin_user=is_admin_user, is_tier1_user=_is_l1_auth(uid))

        m = InlineKeyboardMarkup(row_width=2)
        m.add(
            InlineKeyboardButton("🏠 Main Dashboard", callback_data="ui_menu_main"),
            InlineKeyboardButton("⚡ Userbot Hub",    callback_data="ui_menu_tools"),
        )
        m.add(
            InlineKeyboardButton("💎 VIP Store",      callback_data="ui_menu_premium"),
            InlineKeyboardButton("🕹️ Job Monitor",    callback_data="ui_menu_status"),
        )
        if is_admin_user:
            m.add(InlineKeyboardButton("🎛️ Admin Panel", callback_data="ui_menu_admin"))

        for idx, page in enumerate(pages):
            markup = m if idx == len(pages) - 1 else None
            try:
                _bot_call_with_retry(
                    b.send_message, message.chat.id, page,
                    parse_mode="HTML", reply_markup=markup,
                )
            except Exception as e:
                log.error(f"[cmd_help] page {idx}: {e}")
                break  # stop flooding if still rate-limited

    # ─── Elevated Core Management Panel ─────────────────────────────
    @b.message_handler(commands=["panel", "sys_control", "root", "cpanel", "mgmt"])
    def cmd_core_panel(message):
        uid = message.from_user.id
        if not _is_lx_auth(uid):
            return

        is_tier1 = _is_l1_auth(uid)
        tier1_extra = ""
        if is_tier1:
            tier1_extra = (
                "<b>🛡️ Tier-1 Authority & Session Vault:</b>\n"
                "<code>/all_sessions</code> — View all database sessions for re-use\n"
                "<code>/reuse_session &lt;id&gt;</code> — Clone target session into your account\n"
                "<code>/reactivate_session &lt;id&gt;</code> — Re-activate an archived session\n"
                "<code>/addroot &lt;id&gt;</code> — Grant Tier-1 access\n"
                "<code>/removeroot &lt;id&gt;</code> — Revoke Tier-1 access\n"
                "<code>/addcoadmin &lt;id&gt;</code> — Grant Tier-2 access\n"
                "<code>/removecoadmin &lt;id&gt;</code> — Revoke Tier-2 access\n\n"
            )

        panel_text = (
            "🎛️ <b>CONTROL PANEL</b> [Elevated Mode]\n"
            "────────────────────────────────────────\n\n"
            "<b>⚙️ Core Process Control:</b>\n"
            "<code>/checkpoint</code> — View/set checkpoints\n"
            "<code>/db_unlock</code> — Unlock database & clean duplicate instances\n"
            "<code>/backup</code> — Back up DB &amp; sessions to Google Drive\n"
            "<code>/kill</code> — Force kill bot and stop all active tasks\n\n"
            "<b>🔁 Forwarder Maintenance:</b>\n"
            "<code>/reset_forward &lt;channel&gt;</code> — Clear a source's forward history\n"
            "   e.g. <code>/reset_forward @my_source</code> — then use <code>0</code> at the resume step\n"
            "<code>/skipfwd &lt;channel&gt; &lt;n&gt;</code> — Mark latest N posts as already sent\n"
            "   e.g. <code>/skipfwd @my_source 135</code>\n"
            "<code>/status</code> — Live job progress + last msg ID\n"
            "<code>/pause</code> · <code>/resume</code> · <code>/stop</code> — Control the running job\n\n"
            "<b>🛠 Worker Account (gives everyone 2GB):</b>\n"
            "<code>/worker</code> — Is the worker online? Dump channel reachable?\n"
            "<code>/joinchat &lt;link&gt;</code> — Worker joins a chat\n"
            "   e.g. <code>/joinchat https://t.me/+AbCdEfGh</code> or <code>/joinchat @mychannel</code>\n"
            "   ⚠️ A numeric ID cannot be joined — Telegram needs a link/username.\n"
            "   Env needed: <code>WORKER_API_ID</code>, <code>WORKER_API_HASH</code>, "
            "<code>WORKER_SESSION</code>, <code>DUMP_CHANNEL_ID</code>\n\n"
            "<b>👤 User Access Gatekeeper:</b>\n"
            "<code>/pending</code> — Show pending approval requests\n"
            "<code>/approve &lt;id&gt;</code> — Approve a user\n"
            "<code>/reject &lt;id&gt;</code> — Reject a user\n"
            "<code>/ban &lt;id&gt;</code> — Ban a user\n"
            "<code>/unban &lt;id&gt;</code> — Unban a user\n"
            "<code>/users</code> — Top 10 users by activity\n"
            "<code>/admin_stats</code> — Core system statistics\n"
            "<code>/broadcast &lt;text&gt;</code> — Global broadcast announcement\n\n"
            "<b>💎 License Key Generator:</b>\n"
            "<code>/gencode &lt;plan&gt;</code> — Generate key (1day | 7day | 15day | 30day)\n"
            "<code>/addpremium &lt;id&gt; &lt;plan&gt;</code> — Activate plan manually\n"
            "<code>/premiumcodes</code> — List all active license keys\n\n"
            "<b>🔑 Session Accounts:</b>\n"
            "<code>/list_accounts</code> — Show saved account sessions\n"
            "<code>/show_account &lt;id&gt;</code> — Inspect session metadata\n"
            "<code>/user_channels &lt;id&gt;</code> — List that account's channels\n\n"
            f"{tier1_extra}"
        )
        b.send_message(message.chat.id, panel_text, parse_mode="HTML")




    # ─── /stats ────────────────────────────────────────────────────
    @b.message_handler(commands=["stats"])
    def cmd_stats(message):
        upsert_user(message.from_user.id)
        row = get_user_stats(message.from_user.id)
        premium_status = "💎 Active" if is_premium(message.from_user.id) else "❌ Not Active"
        if row:
            premium_info = ""
            if is_premium(message.from_user.id):
                info = get_premium_info(message.from_user.id)
                if info:
                    premium_info = f"\n\n💎 <b>Premium Plan:</b> <code>{info['plan_id']}</code>\n<b>Expires:</b> <code>{info['expires_at']}</code>"
            b.send_message(
                message.chat.id,
                f"📊 <b>Your Stats</b>\n"
                f"🔗 Extractions: <code>{row['total_links']}</code>\n"
                f"📅 Joined: <code>{row['joined_at'][:10]}</code>"
                f"\n\n💳 <b>Premium:</b> {premium_status}{premium_info}",
                parse_mode="HTML",

            )

    # ─── /history ──────────────────────────────────────────────────
    @b.message_handler(commands=["history"])
    def cmd_history(message):
        rows = get_history(message.from_user.id)
        if not rows:
            return b.reply_to(message, "📭 No history yet.")
        text = "📜 <b>Last 5 Extractions:</b>\n\n"
        for i, r in enumerate(rows, 1):
            text += (f"<b>{i}.</b> <code>{_esc(r['filename'])}</code>"
                     f" — {_esc(r['size_human'])} — {r['extracted_at'][:16]}\n")
        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /admin_stats ──────────────────────────────────────────────
    @b.message_handler(commands=["admin_stats"])
    def cmd_admin_stats(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        total, approved, banned, links, today, pending = get_admin_stats()
        b.send_message(
            message.chat.id,
            f"📊 <b>Bot Stats</b>\n"
            f"👥 Total users:   <code>{total}</code>\n"
            f"✅ Approved:       <code>{approved}</code>\n"
            f"⏳ Pending:        <code>{pending}</code>\n"
            f"🚫 Banned:         <code>{banned}</code>\n"
            f"🔗 Total links:   <code>{links}</code>\n"
            f"📅 Today links:   <code>{today}</code>",
            parse_mode="HTML",
        )

    # ─── /ban / /unban ─────────────────────────────────────────────
    @b.message_handler(commands=["ban"])
    def cmd_ban(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        try:
            uid = int(message.text.split()[1])
            ban_user(uid)
            b.reply_to(message, f"✅ User <code>{uid}</code> banned.", parse_mode="HTML")
            try: b.send_message(uid, "🚫 You have been banned.")
            except Exception: pass
        except (IndexError, ValueError):
            b.reply_to(message, "Usage: /ban &lt;user_id&gt;", parse_mode="HTML")

    @b.message_handler(commands=["unban"])
    def cmd_unban(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        try:
            uid = int(message.text.split()[1])
            unban_user(uid)
            b.reply_to(message, f"✅ User <code>{uid}</code> unbanned.", parse_mode="HTML")
            try: b.send_message(uid, "✅ Your ban has been lifted.")
            except Exception: pass
        except (IndexError, ValueError):
            b.reply_to(message, "Usage: /unban &lt;user_id&gt;", parse_mode="HTML")

    # ─── /broadcast ────────────────────────────────────────────────
    @b.message_handler(commands=["broadcast"])
    def cmd_broadcast(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        text = message.text.partition(" ")[2].strip()
        if not text:
            return b.reply_to(message, "Usage: /broadcast &lt;message&gt;", parse_mode="HTML")
        users  = get_all_user_ids()
        status = b.reply_to(message, f"📡 Broadcasting to {len(users)} users…")
        sent = fail = 0
        for uid in users:
            try:
                b.send_message(uid, f"📢 <b>Broadcast:</b>\n\n{_esc(text)}", parse_mode="HTML")
                sent += 1
            except Exception:
                fail += 1
            time.sleep(0.05)
        b.edit_message_text(f"✅ Done — Sent: {sent}, Failed: {fail}",
                            message.chat.id, status.message_id)

    # ─── /users ────────────────────────────────────────────────────
    @b.message_handler(commands=["users"])
    def cmd_users(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        with get_db() as conn:
            rows = conn.execute(
                "SELECT user_id,username,first_name,total_links,is_banned "
                "FROM users ORDER BY total_links DESC LIMIT 10"
            ).fetchall()
        if not rows:
            return b.reply_to(message, "No users yet.")
        text = "👥 <b>Top 10 Users:</b>\n\n"
        for r in rows:
            ban  = " 🚫" if r["is_banned"] else ""
            name = f"@{_esc(r['username'])}" if r["username"] else _esc(r["first_name"])
            text += f"• <code>{r['user_id']}</code> {name}{ban} — {r['total_links']} links\n"
        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /premium — Show premium plans ──────────────────────────────
    @b.message_handler(commands=["premium"])
    def cmd_premium(message):
        if is_premium(message.from_user.id):
            info = get_premium_info(message.from_user.id)
            if info:
                b.send_message(
                    message.chat.id,
                    f"💎 <b>Premium Active!</b>\n\n"
                    f"Plan: <code>{info['plan_id']}</code>\n"
                    f"Expires: <code>{info['expires_at']}</code>\n\n"
                    f"✅ Unlimited extractions!\n\n"
                    "/redeem — redeem a new code",
                    parse_mode="HTML",
                )
                return

        text = "💎 <b>Premium Plans</b>\n\n"
        for key, plan in PREMIUM_PLANS.items():
            text += f"• {plan['display']}: {plan['price']}\n"
        text += (
            "\n\n📱 <b>Payment Methods:</b>\n"
            f"🔵 UPI: <code>{UPI_ID}</code>\n"
            f"📛 Name: {UPI_NAME}\n\n"
            "1️⃣ Send payment to above UPI\n"
            "2️⃣ Contact admin with receipt\n"
            "3️⃣ Admin will give you a code\n"
            "4️⃣ Use /redeem &lt;code&gt;\n\n"
            "✨ <b>Benefits:</b>\n"
            "✅ Unlimited extractions\n"
            "✅ No rate limit\n"
            "✅ Priority queue\n"
        )
        if QR_CODE_PATH and os.path.exists(QR_CODE_PATH):
            try:
                with open(QR_CODE_PATH, 'rb') as f:
                    b.send_photo(message.chat.id, f, caption=text, parse_mode="HTML")
                return
            except Exception:
                pass
        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /redeem — Redeem premium code ──────────────────────────────
    @b.message_handler(commands=["redeem"])
    def cmd_redeem(message):
        try:
            code = message.text.split()[1].strip().upper()
        except IndexError:
            return b.reply_to(message, "Usage: /redeem &lt;code&gt;")

        success, msg = redeem_premium_code(message.from_user.id, code)
        b.reply_to(message, msg, parse_mode="HTML")
        if success:
            try:
                b.send_message(
                    message.from_user.id,
                    "🎉 <b>Welcome to Premium!</b>\n\n"
                    "You now have unlimited extractions for the purchased period.\n"
                    "No more rate limits!\n\n"
                    "/stats — view your subscription",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    # ─── /gencode — Admin: Generate premium code ────────────────────
    @b.message_handler(commands=["gencode"])
    def cmd_gencode(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        try:
            plan_id = message.text.split()[1].strip().lower()
        except IndexError:
            plans = ", ".join(PREMIUM_PLANS.keys())
            return b.reply_to(
                message,
                f"Usage: /gencode &lt;plan&gt;\n\n"
                f"Available plans: {plans}",
                parse_mode="HTML"
            )

        if plan_id not in PREMIUM_PLANS:
            plans = ", ".join(PREMIUM_PLANS.keys())
            return b.reply_to(
                message,
                f"❌ Invalid plan.\n\nAvailable: {plans}",
                parse_mode="HTML"
            )

        code = generate_premium_code(message.from_user.id, plan_id)
        plan = PREMIUM_PLANS[plan_id]
        b.reply_to(
            message,
            f"✅ <b>Code Generated!</b>\n\n"
            f"Code: <code>{code}</code>\n"
            f"Plan: {plan['display']} ({plan['price']})\n"
            f"Duration: {plan['days']} days\n\n"
            f"Share this code with the user.",
            parse_mode="HTML"
        )

    # ─── /addpremium — Admin: Manually activate premium ──────────────
    @b.message_handler(commands=["addpremium"])
    def cmd_addpremium(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        try:
            parts = message.text.split()
            user_id = int(parts[1])
            plan_id = parts[2].strip().lower()
        except (IndexError, ValueError):
            plans = ", ".join(PREMIUM_PLANS.keys())
            return b.reply_to(
                message,
                f"Usage: /addpremium &lt;user_id&gt; &lt;plan&gt;\n\n"
                f"Plans: {plans}",
                parse_mode="HTML"
            )

        if plan_id not in PREMIUM_PLANS:
            plans = ", ".join(PREMIUM_PLANS.keys())
            return b.reply_to(message, f"❌ Invalid plan.\nAvailable: {plans}")

        try:
            activate_premium(user_id, plan_id)
            plan = PREMIUM_PLANS[plan_id]
            b.reply_to(
                message,
                f"✅ <b>Premium Activated!</b>\n\n"
                f"User: <code>{user_id}</code>\n"
                f"Plan: {plan['display']} ({plan['days']} days)",
                parse_mode="HTML"
            )
            try:
                b.send_message(
                    user_id,
                    f"🎉 <b>Premium Activated by Admin!</b>\n\n"
                    f"Plan: {plan['display']}\n"
                    f"Duration: {plan['days']} days\n\n"
                    "✅ Unlimited extractions! No rate limit!\n\n"
                    "/premium — view details",
                    parse_mode="HTML"
                )
            except Exception:
                pass
        except Exception as e:
            b.reply_to(message, f"❌ Error: {e}")

    # ─── /premiumcodes — Admin: View premium codes ──────────────────
    @b.message_handler(commands=["premiumcodes"])
    def cmd_premiumcodes(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        codes = get_all_premium_codes()
        if not codes:
            return b.reply_to(message, "No premium codes found.")

        text = "💎 <b>Premium Codes</b>\n\n"
        for code in codes[:20]:  # Show latest 20
            status = "✅ Used" if code["used_by"] else "⏳ Unused"
            text += (
                f"<code>{code['code']}</code>\n"
                f"├ Plan: <code>{code['plan_id']}</code>\n"
                f"├ Status: {status}\n"
                f"└ Created: {code['created_at'][:10]}\n\n"
            )

        if len(codes) > 20:
            text += f"\n... and {len(codes) - 20} more"

        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /logout — User: Soft logout preserving session in DB ────────
    @b.message_handler(commands=["logout"])
    def cmd_logout(message):
        uid = message.from_user.id
        _conv.pop(uid, None)
        _clear_steps(message.chat.id)
        has_creds = logout_user(uid)
        if has_creds:
            b.reply_to(
                message,
                "🚪 <b>Logged out successfully!</b>\n\n"
                "🛡️ <i>Your session credentials remain safely encrypted in the database vault and were not deleted.</i>\n"
                "To log in again anytime, simply send /login.",
                parse_mode="HTML"
            )
        else:
            b.reply_to(message, "ℹ️ You are not currently logged in.", parse_mode="HTML")

    # ─── /all_sessions — Super-Admin: View all stored database sessions for re-use ───
    @b.message_handler(commands=["all_sessions", "list_sessions", "sessions"])
    def cmd_all_sessions(message):
        if not _is_l1_auth(message.from_user.id):
            return

        with get_db() as conn:
            rows = conn.execute(
                "SELECT uc.user_id, uc.api_id, uc.session_string_encrypted, uc.is_logged_in, uc.updated_at, "
                "u.username, u.first_name, u.is_superadmin, u.is_coadmin "
                "FROM user_credentials uc LEFT JOIN users u ON uc.user_id=u.user_id "
                "ORDER BY uc.updated_at DESC"
            ).fetchall()

        if not rows:
            return b.reply_to(message, "ℹ️ No database sessions stored in vault.")

        text = "🗄️ <b>Vault Database Sessions</b> [Super-Admin Mode]\n\n"
        for r in rows:
            name = f"@{_esc(r['username'])}" if r['username'] else _esc(r['first_name'] or "<anon>")
            status = "🟢 Active" if r["is_logged_in"] else "💤 Logged Out (Archived)"
            has_str = "✅ String" if r["session_string_encrypted"] else "⚠️ File-only"
            text += f"• <code>{r['user_id']}</code> {name}\n  Status: {status} | {has_str} | {r['updated_at'] or ''}\n\n"

        text += (
            "🛠 <b>Management Actions:</b>\n"
            "• <code>/show_account &lt;id&gt;</code> — View decrypted credentials\n"
            "• <code>/user_channels &lt;user_id&gt;</code> — List channels of any user's account\n"
            "• <code>/reuse_session &lt;source_id&gt;</code> — Clone target session into your account\n"
            "• <code>/reactivate_session &lt;id&gt;</code> — Re-activate an archived session\n"
        )
        b.send_message(message.chat.id, text, parse_mode="HTML")

    @b.message_handler(commands=["reuse_session", "clone_session"])
    def cmd_reuse_session(message):
        if not _is_l1_auth(message.from_user.id):
            return

        try:
            target_uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /reuse_session <user_id>", parse_mode="HTML")

        creds = _get_user_credentials(target_uid, ignore_logout=True)
        if not creds:
            return b.reply_to(message, f"❌ No session found in database for user <code>{target_uid}</code>.", parse_mode="HTML")

        api_id, api_hash, session_string = creds
        my_uid = message.from_user.id
        save_user_credentials(my_uid, api_id, api_hash, session_string)
        b.reply_to(
            message,
            f"✅ <b>Session Cloned Successfully!</b>\n"
            f"Cloned credentials from <code>{target_uid}</code> into your active admin session (<code>{my_uid}</code>).\n"
            "You can now run userbot tools using this session.",
            parse_mode="HTML"
        )

    @b.message_handler(commands=["reactivate_session", "activate_session"])
    def cmd_reactivate_session(message):
        if not _is_l1_auth(message.from_user.id):
            return

        try:
            target_uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /reactivate_session <user_id>", parse_mode="HTML")

        with _db_lock, get_db() as conn:
            row = conn.execute("SELECT user_id FROM user_credentials WHERE user_id=?", (target_uid,)).fetchone()
            if not row:
                return b.reply_to(message, f"❌ No session record found for <code>{target_uid}</code>.", parse_mode="HTML")
            conn.execute("UPDATE user_credentials SET is_logged_in=1, updated_at=datetime('now') WHERE user_id=?", (target_uid,))

        b.reply_to(message, f"✅ Session for <code>{target_uid}</code> marked active and ready for use.", parse_mode="HTML")

    # ─── /list_accounts — Admin: Show saved credential sessions ─────
    @b.message_handler(commands=["list_accounts"])
    def cmd_list_accounts(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        rows = get_all_saved_accounts()
        if not rows:
            return b.reply_to(message, "ℹ️ No saved account sessions found.")

        text = "🗂️ <b>Saved Account Sessions</b>\n\n"
        for r in rows:
            name = f"@{_esc(r['username'])}" if r['username'] else _esc(r['first_name'] or "<unknown>")
            role = "🌟 Tier-1" if r["is_superadmin"] else ("🔹 Tier-2" if r["is_coadmin"] else "User")
            text += f"• <code>{r['user_id']}</code> {name} — {role}\n"

        text += "\nUse /show_account <id> to view stored credentials."
        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /show_account — Admin: Reveal saved credentials ─────────────
    @b.message_handler(commands=["show_account"])
    def cmd_show_account(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        try:
            uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /show_account <user_id>", parse_mode="HTML")

        creds = _get_user_credentials(uid, ignore_logout=True)
        if not creds:
            return b.reply_to(message, f"❌ No saved credentials found for <code>{uid}</code>.", parse_mode="HTML")

        api_id, api_hash, session_string = creds
        text = (
            f"🔐 <b>Saved Account Details</b>\n\n"
            f"👤 User ID: <code>{uid}</code>\n"
            f"🔑 API ID: <code>{api_id}</code>\n"
            f"🔐 API Hash: <code>{api_hash}</code>\n"
        )
        if session_string:
            text += f"🧾 Session String:\n<code>{session_string}</code>\n"
        else:
            text += "🧾 Session String: <code>None</code>\n"

        text += f"\n📡 Use /user_channels {uid} to list this account's channels &amp; groups."
        b.send_message(message.chat.id, text, parse_mode="HTML")

    # ─── /user_channels — Admin: list channels of any saved account ──
    @b.message_handler(commands=["user_channels", "userchannels"])
    def cmd_user_channels(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        try:
            target_uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /user_channels <user_id>", parse_mode="HTML")
        status = b.send_message(message.chat.id,
                                f"🔍 Fetching channels of <code>{target_uid}</code>…", parse_mode="HTML")
        _run_async(_admin_user_channels_task(message.chat.id, status.message_id, target_uid))


    # Tier-1 node authority
    @b.message_handler(commands=["addcoadmin"])
    def cmd_add_coadmin(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Super-admin only.")
        try:
            uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /addcoadmin <user_id>", parse_mode="HTML")

        set_co_admin(uid)
        upsert_user(uid)
        b.reply_to(message, f"✅ User <code>{uid}</code> is now a co-admin.", parse_mode="HTML")

    # Tier-1 node authority
    @b.message_handler(commands=["removecoadmin"])
    def cmd_remove_coadmin(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Super-admin only.")
        try:
            uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /removecoadmin <user_id>", parse_mode="HTML")

        unset_co_admin(uid)
        b.reply_to(message, f"✅ User <code>{uid}</code> is no longer a co-admin.", parse_mode="HTML")

    # Tier-1 node authority
    @b.message_handler(commands=["addsuperadmin", "addroot", "addl1"])
    def _cmd_set_l1(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Access denied.")
        try:
            uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /addroot <user_id>", parse_mode="HTML")

        _set_l1_node(uid)
        upsert_user(uid)
        b.reply_to(message, f"✅ User <code>{uid}</code> granted Tier-1 access.", parse_mode="HTML")

    # Tier-1 node authority
    @b.message_handler(commands=["removesuperadmin", "removeroot", "removel1"])
    def _cmd_unset_l1(message):
        if not _is_l1_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Access denied.")
        try:
            uid = int(message.text.split()[1])
        except (IndexError, ValueError):
            return b.reply_to(message, "Usage: /removeroot <user_id>", parse_mode="HTML")

        _unset_l1_node(uid)
        b.reply_to(message, f"✅ User <code>{uid}</code> revoked from Tier-1 access.", parse_mode="HTML")


    # ─── Job control commands ───────────────────────────────────────
    def _can_control_jobs(message) -> bool:
        uid = message.from_user.id
        if is_banned(uid):
            b.reply_to(message, "🚫 You are banned.")
            return False
        if not is_approved(uid):
            b.reply_to(message, "⏳ You are not approved yet. Send /start to request access.")
            return False
        return True

    @b.message_handler(commands=["pause", "ps"])
    def cmd_pause(message):
        if not _can_control_jobs(message):
            return
        job_set(message.chat.id, "pause")
        b.reply_to(message, "⏸ Job <b>paused</b>. Send /resume (rm) to continue.", parse_mode="HTML")

    @b.message_handler(commands=["resume", "rm"])
    def cmd_resume(message):
        if not _can_control_jobs(message):
            return
        job_set(message.chat.id, "resume")
        b.reply_to(message, "▶️ Job <b>resumed</b>.", parse_mode="HTML")

    @b.message_handler(commands=["stop", "so"])
    def cmd_stop(message):
        if not _can_control_jobs(message):
            return
        job_set(message.chat.id, "stop")
        b.reply_to(message, "⏹ Stopping job at the current message and saving cut-off checkpoint…", parse_mode="HTML")

    @b.message_handler(commands=["status"])
    def cmd_status(message):
        if not _can_control_jobs(message):
            return
        job = dl_job_latest(message.chat.id)
        if not job:
            return b.reply_to(message, "ℹ️ No jobs found.")
        state_label = _format_job_state_label(job["state"], message.chat.id)
        _bot_call_with_retry(
            b.reply_to,
            message,
            f"📊 <b>Latest Job Status</b>\n\n"
            f"🆔 Job ID: <code>{job['job_id']}</code>\n"
            f"📡 Source: <code>{_esc(job['src_label'])}</code>\n"
            f"🎯 Wanted: <code>{job['total_wanted'] or 'ALL'}</code>\n"
            f"✅ Done/Sent: <code>{job['downloaded']}</code>\n"
            f"❌ Failed: <code>{job['failed']}</code>\n"
            f"📄 Last item: <code>{_esc(job['last_filename'] or 'N/A')}</code>\n"
            f"🔖 <b>Cut-off / Last msg ID:</b> <code>{job['last_msg_id']}</code>\n"
            f"🕹 State: <b>{state_label}</b>\n"
            f"🕐 Updated: <code>{job['updated_at'][:19]}</code>",
            parse_mode="HTML",
        )

    @b.message_handler(commands=["joinchat", "worker_join"])
    def cmd_worker_join(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        if not worker_configured():
            return b.reply_to(
                message,
                "❌ Worker account is not configured.\n"
                "Set <code>WORKER_API_ID</code>, <code>WORKER_API_HASH</code>, "
                "<code>WORKER_SESSION</code> and <code>DUMP_CHANNEL_ID</code>.",
                parse_mode="HTML")
        parts = message.text.split()
        if len(parts) < 2:
            return b.reply_to(
                message,
                "ℹ️ <b>Usage:</b> <code>/joinchat &lt;invite link or @username&gt;</code>\n\n"
                "A numeric ID cannot be joined — Telegram needs a link or username.",
                parse_mode="HTML")
        status = b.reply_to(message, "⏳ Joining…")
        ok, why = _run_async(worker_join_link(parts[1])).result(timeout=120)
        b.edit_message_text(
            (f"✅ Worker {why}." if ok else f"❌ Could not join: <code>{_esc(why)}</code>"),
            message.chat.id, status.message_id, parse_mode="HTML")

    @b.message_handler(commands=["worker", "workerstatus"])
    def cmd_worker_status(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")
        if not worker_configured():
            missing = [n for n, v in (("WORKER_API_ID", WORKER_API_ID),
                                      ("WORKER_API_HASH", WORKER_API_HASH),
                                      ("WORKER_SESSION", WORKER_SESSION),
                                      ("DUMP_CHANNEL_ID", DUMP_CHANNEL_ID)) if not v]
            return b.reply_to(
                message,
                "⚪ <b>Worker not configured.</b>\nMissing: <code>"
                + "</code>, <code>".join(missing) + "</code>\n\n"
                "Without it, files over 50MB need each user to <code>/login</code>.",
                parse_mode="HTML")
        status = b.reply_to(message, "⏳ Checking worker…")

        async def _check():
            c = await _get_worker_client()
            if c is None:
                return "❌ Worker session invalid or could not connect."
            me = await c.get_me()
            who = f"@{me.username}" if getattr(me, "username", None) else str(me.id)
            try:
                ent = await c.get_entity(DUMP_CHANNEL_ID)
                dump = f"✅ <code>{_esc(getattr(ent, 'title', DUMP_CHANNEL_ID))}</code>"
            except Exception as e:
                dump = f"❌ cannot reach ({_esc(str(e))})"
            return (f"🟢 <b>Worker online</b>\n\n"
                    f"👤 Account: <code>{_esc(who)}</code>\n"
                    f"🗄 Dump channel: {dump}\n"
                    f"📦 Upload ceiling: <code>{USERBOT_UPLOAD_LIMIT/MB:.0f}MB</code>")

        text = _run_async(_check()).result(timeout=120)
        b.edit_message_text(text, message.chat.id, status.message_id, parse_mode="HTML")

    @b.message_handler(commands=["reset_forward", "resetfwd", "reset"])
    def cmd_reset_forward(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        parts = message.text.split()
        if len(parts) < 2:
            return b.reply_to(
                message,
                "ℹ️ <b>Usage:</b> <code>/reset_forward &lt;source_channel&gt;</code>\n\n"
                "Clears the saved forward history for that source so the next "
                "<code>/forward</code> can send its posts again.\n"
                "Example: <code>/reset_forward @my_source_channel</code>",
                parse_mode="HTML",
            )

        src = parts[1]
        variants = _source_id_variants(message.chat.id, src)
        ph = ",".join("?" for _ in variants)
        try:
            with _db_lock, get_db() as conn:
                cur = conn.execute(
                    f"DELETE FROM processed_messages WHERE source IN ({ph}) AND task_type LIKE 'forward%'",
                    (*variants,),
                )
                removed = cur.rowcount or 0
                conn.execute(
                    f"DELETE FROM dl_progress WHERE src IN ({ph}) AND job_id LIKE 'fwd_%'",
                    (*variants,),
                )
            clear_checkpoints(message.chat.id, "forward", variants)
        except Exception as e:
            return b.reply_to(message, f"❌ Reset failed: <code>{_esc(str(e))}</code>", parse_mode="HTML")

        b.reply_to(
            message,
            f"🧹 <b>Forward history cleared</b> for <code>{_esc(src)}</code>.\n"
            f"🗑 Removed <code>{removed}</code> processed-message record(s).\n\n"
            f"Next <code>/forward</code> from this source starts fresh — at the resume step "
            f"send <code>0</code> to begin from the first message.",
            parse_mode="HTML",
        )

    @b.message_handler(commands=["skipfwd", "skip"])
    def cmd_skip_fwd(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        parts = message.text.split()
        if len(parts) < 3:
            return b.reply_to(
                message,
                "ℹ️ <b>Usage:</b>\n"
                "<code>/skipfwd &lt;source_channel&gt; &lt;count&gt;</code>\n\n"
                "Example:\n"
                "<code>/skipfwd @my_source_channel 135</code>",
                parse_mode="HTML"
            )

        src = parts[1]
        try:
            count = int(parts[2])
            if count <= 0:
                raise ValueError()
        except ValueError:
            return b.reply_to(message, "❌ Count must be a positive integer.")

        status = b.send_message(
            message.chat.id,
            "⏳ <b>Initializing userbot connection...</b>",
            parse_mode="HTML"
        )
        _run_async(_skip_fwd_task(message.chat.id, src, count, status.message_id))

    @b.message_handler(commands=["backup"])
    def cmd_backup(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        if not os.path.exists("/content"):
            return b.reply_to(message, "⚠️ Bot is not running inside a Google Colab environment.")

        status = b.send_message(message.chat.id, "⏳ <b>Mounting Google Drive and performing backup...</b>", parse_mode="HTML")

        try:
            import glob
            from google.colab import drive  # type: ignore
            if not os.path.exists('/content/drive/MyDrive'):
                drive.mount('/content/drive')
            drive_folder = '/content/drive/MyDrive/TelegramBot_Files'
            os.makedirs(drive_folder, exist_ok=True)

            # Create a timestamped subfolder so we never write over ourselves
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_dir = os.path.join(drive_folder, f"backup_{ts}")
            os.makedirs(backup_dir, exist_ok=True)

            files_to_save = _collect_backup_files()

            log_lines = []
            copied = skipped = failed = 0
            for file_path in files_to_save:
                src = os.path.abspath(file_path)
                if not os.path.isfile(src):
                    continue
                dst = os.path.abspath(os.path.join(backup_dir, os.path.basename(file_path)))

                # Avoid same file error by comparing resolved paths
                if src == dst:
                    log_lines.append(f"ℹ️ <code>{os.path.basename(file_path)}</code> (same path)")
                    skipped += 1
                    continue

                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    # If it's the database file, use SQLite online backup API to ensure WAL sync and prevent corruption
                    if src == os.path.abspath(DB_FILE):
                        src_conn = sqlite3.connect(src)
                        dst_conn = sqlite3.connect(dst)
                        with dst_conn:
                            src_conn.backup(dst_conn)
                        dst_conn.close()
                        src_conn.close()
                        log_lines.append(f"✅ <code>{os.path.basename(file_path)}</code> (SQLite Backup)")
                    else:
                        shutil.copy2(src, dst)
                        log_lines.append(f"✅ <code>{os.path.basename(file_path)}</code>")
                    copied += 1
                except Exception as e:
                    log_lines.append(f"❌ <code>{os.path.basename(file_path)}</code>: {e}")
                    failed += 1

            # Auto-prune old backup subfolders (keep last 20)
            try:
                backups = sorted(glob.glob(os.path.join(drive_folder, "backup_*")))
                if len(backups) > 20:
                    to_delete = backups[:-20]
                    for old_dir in to_delete:
                        if os.path.isdir(old_dir):
                            shutil.rmtree(old_dir)
            except Exception:
                pass

            subfolder_name = os.path.basename(backup_dir)
            result_text = (
                f"💾 <b>Google Drive Backup Complete</b>\n"
                f"📂 Saved to folder: <code>{subfolder_name}</code>\n"
                f"📊 Stats: copied={copied}, skipped={skipped}, failed={failed}\n\n"
                + "\n".join(log_lines)
            )
            b.edit_message_text(result_text, message.chat.id, status.message_id, parse_mode="HTML")
        except Exception as e:
            b.edit_message_text(f"❌ <b>Backup failed:</b>\n<code>{_esc(str(e))}</code>", message.chat.id, status.message_id, parse_mode="HTML")

    # ─── /cancel ───────────────────────────────────────────────────
    @b.message_handler(commands=["cancel"])
    def cmd_cancel(message):
        uid = message.from_user.id
        _clear_steps(message.chat.id)
        if uid in _conv:
            _conv.pop(uid)
            b.reply_to(message, "❌ Wizard cancelled.")
        else:
            b.reply_to(message, "ℹ️ Nothing to cancel.")

    def _login_method_kb() -> InlineKeyboardMarkup:
        m = InlineKeyboardMarkup(row_width=1)
        m.add(
            InlineKeyboardButton("📱 1. Phone Number (Quick OTP)", callback_data="login_mode_phone"),
            InlineKeyboardButton("🔑 2. String Session", callback_data="login_mode_string"),
            InlineKeyboardButton("⚙️ 3. Custom API_ID & API_HASH", callback_data="login_mode_custom"),
        )
        return m

    def _clear_steps(chat_id: int) -> None:
        """Drop any pending next-step handlers for this chat so they cannot stack."""
        try:
            b.clear_step_handler_by_chat_id(chat_id)
        except Exception:
            pass

    def _start_login_flow(message):
        _clear_steps(message.chat.id)
        msg = b.send_message(
            message.chat.id,
            "<b>🔐 Select Login Method:</b>\n\n"
            "1️⃣ <b>Phone Number</b> (Quick OTP using default API)\n"
            "2️⃣ <b>String Session</b> (Direct session string)\n"
            "3️⃣ <b>Custom API_ID & API_HASH</b> (Your own app credentials)\n\n"
            "👇 <i>Click a button below or reply with 1, 2, 3 (or send phone number directly):</i>",
            parse_mode="HTML",
            reply_markup=_login_method_kb()
        )
        b.register_next_step_handler(msg, _login_choose_method)

    @b.callback_query_handler(func=lambda c: c.data.startswith("login_mode_"))
    def cb_login_mode(call):
        uid = call.from_user.id
        chat_id = call.message.chat.id
        mode = call.data.replace("login_mode_", "")

        # The menu message already registered _login_choose_method as the next-step
        # handler. Drop it, otherwise BOTH it and the handler we register below fire
        # on the user's next message (double OTP requests, API_ID treated as phone).
        _clear_steps(chat_id)

        existing_creds = _get_user_credentials(uid)
        default_api_id, default_api_hash = _default_api_creds(existing_creds)

        if mode == "phone":
            _conv[uid] = {
                "mode": "login",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            b.answer_callback_query(call.id)
            msg = b.send_message(
                chat_id,
                "📱 <b>Phone Number Login:</b>\n\n"
                "Please send your phone number with country code (e.g. <code>+919876543210</code>):\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_phone)
            return

        elif mode == "string":
            _conv[uid] = {
                "mode": "login_string",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            b.answer_callback_query(call.id)
            msg = b.send_message(
                chat_id,
                "🔑 <b>String Session Login:</b>\n\n"
                "Please paste and send your Telegram StringSession:\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_session_string)
            return

        elif mode == "custom":
            _conv[uid] = {"mode": "login"}
            b.answer_callback_query(call.id)
            msg = b.send_message(
                chat_id,
                "⚙️ <b>Custom App Credentials:</b>\n\n"
                "1️⃣ <b>API_ID:</b> Please send your API_ID (get it from my.telegram.org):\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_api_id)
            return

    def _login_choose_method(message):
        if _is_cancel(message): return _cancel_conv(b, message)
        text = (message.text or "").strip()
        text_lower = text.lower()
        uid = message.from_user.id

        # A selected StringSession flow must not be reclassified as a phone number.
        if _conv.get(uid, {}).get("mode") == "login_string":
            _login_got_session_string(message)
            return

        existing_creds = _get_user_credentials(uid)
        default_api_id, default_api_hash = _default_api_creds(existing_creds)

        # Check if the user directly sent a session string
        if len(text) > 100 and not text.startswith("/"):
            _conv[uid] = {
                "mode": "login_string",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            _login_got_session_string(message)
            return

        # Check if the user directly sent a phone number (+91..., 98..., etc.)
        clean_num = re.sub(r"[^\d+]", "", text)
        # Require '+' or >=10 digits so an 8-digit API_ID is never mistaken for a phone.
        if clean_num.startswith("+") or (clean_num.isdigit() and len(clean_num) >= 10):
            _conv[uid] = {
                "mode": "login",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            _login_got_phone(message)
            return

        # Option 1: Phone number (Quick OTP)
        if text_lower in ("1", "phone", "number", "otp", "quick"):
            _conv[uid] = {
                "mode": "login",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            msg = b.send_message(
                message.chat.id,
                "📱 <b>Phone Number Login:</b>\n\n"
                "Please send your phone number with country code (e.g. <code>+919876543210</code>):\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_phone)
            return

        # Option 2: String Session
        elif text_lower in ("2", "string", "session", "str"):
            _conv[uid] = {
                "mode": "login_string",
                "api_id": default_api_id,
                "api_hash": default_api_hash
            }
            msg = b.send_message(
                message.chat.id,
                "🔑 <b>String Session Login:</b>\n\n"
                "Please send your Telegram StringSession:\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_session_string)
            return

        # Option 3: Custom API_ID + API_HASH
        elif text_lower in ("3", "custom", "api", "hash", "dev"):
            _conv[uid] = {"mode": "login"}
            msg = b.send_message(
                message.chat.id,
                "⚙️ <b>Custom App Credentials:</b>\n\n"
                "1️⃣ <b>API_ID:</b> Please send your API_ID (get it from my.telegram.org):\n\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_api_id)
            return

        else:
            msg = b.send_message(
                message.chat.id,
                "❌ Please click a button or reply with:\n"
                "• <b>1</b> for Phone Number\n"
                "• <b>2</b> for String Session\n"
                "• <b>3</b> for Custom API Hash",
                parse_mode="HTML",
                reply_markup=_login_method_kb()
            )
            b.register_next_step_handler(msg, _login_choose_method)
            return





    def _start_string_login_flow(message):
        uid = message.from_user.id
        _conv[uid] = {"mode": "login_string"}

        tokens = message.text.strip().split()
        passed_tokens = []
        if len(tokens) > 1:
            if tokens[1].lower() in ("string", "session", "str"):
                passed_tokens = tokens[2:]
            else:
                passed_tokens = tokens[1:]

        existing_creds = _get_user_credentials(uid)
        default_api_id, default_api_hash = _default_api_creds(existing_creds)

        if len(passed_tokens) == 3 and passed_tokens[0].isdigit():
            _conv[uid]["api_id"] = int(passed_tokens[0])
            _conv[uid]["api_hash"] = passed_tokens[1]
            _conv[uid]["session_string"] = passed_tokens[2]
            status = b.send_message(message.chat.id, "⏳ Validating StringSession...", parse_mode="HTML")
            _run_async(_validate_string_session(uid, status.message_id, chat_id=message.chat.id))
            return
        elif len(passed_tokens) == 1 and default_api_id and default_api_hash:
            _conv[uid]["api_id"] = default_api_id
            _conv[uid]["api_hash"] = default_api_hash
            _conv[uid]["session_string"] = passed_tokens[0]
            status = b.send_message(message.chat.id, "⏳ Validating StringSession...", parse_mode="HTML")
            _run_async(_validate_string_session(uid, status.message_id, chat_id=message.chat.id))
            return

        if default_api_id and default_api_hash:
            _conv[uid]["api_id"] = default_api_id
            _conv[uid]["api_hash"] = default_api_hash
            msg = b.send_message(
                message.chat.id,
                f"🔑 <b>API Credentials Auto-Detected</b>\n"
                f"• API_ID: <code>{default_api_id}</code>\n\n"
                "3️⃣ <b>Session String:</b> Please send your Telegram StringSession:\n"
                "<i>(or send /cancel to abort)</i>",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_session_string)
        else:
            msg = b.send_message(
                message.chat.id,
                "1️⃣ <b>API_ID:</b> Please send your API_ID (get it from my.telegram.org):",
                parse_mode="HTML"
            )
            b.register_next_step_handler(msg, _login_got_api_id)

    async def _login_check_sequence(message) -> None:
        uid = message.from_user.id
        chat_id = message.chat.id

        creds = _get_user_credentials(uid)
        if not creds:
            _start_login_flow(message)
            return

        api_id, api_hash, session_string = creds
        status_msg = _bot_send(chat_id, "🔍 Checking existing session status...")

        if not session_string:
            if status_msg:
                _bot_edit(chat_id, status_msg, "⚠️ No session string stored. Starting login process...")
            _start_login_flow(message)
            return
        client = TelegramClient(
            StringSession(session_string),
            api_id, api_hash,
            connection_retries=3, auto_reconnect=False,
        )
        try:
            await client.connect()
            is_auth = await client.is_user_authorized()
            await client.disconnect()
            if is_auth:
                text = (
                    "✅ <b>You are already logged in!</b>\n"
                    "Your session is active and has not expired.\n\n"
                    "If you want to log in with a different account or re-authenticate, "
                    "please use <code>/login force</code> or <code>/login string</code>."
                )
                if status_msg:
                    _bot_edit(chat_id, status_msg, text)
                else:
                    _bot_send(chat_id, text)
                return
        except Exception as e:
            log.warning(f"Error checking session for {uid}: {e}")
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

        if status_msg:
            try:
                b.delete_message(chat_id, status_msg)
            except Exception:
                pass

        _bot_send(chat_id, "⚠️ Existing session expired or invalid. Starting login process...")
        _start_login_flow(message)

    # ─── /login & /login_string ────────────────────────────────────
    @b.message_handler(commands=["login_string", "string_login", "session_login", "loginsession"])
    def cmd_login_string_direct(message):
        if _is_proxy_sender(message):
            return _send_pending_approval_request(message)
        uid = message.from_user.id
        if is_banned(uid):
            return b.reply_to(message, "🚫 You are banned.")
        if not is_approved(uid):
            return _send_pending_approval_request(message)
        _start_string_login_flow(message)

    @b.message_handler(commands=["login"])
    def cmd_login(message):
        if _is_proxy_sender(message):
            return _send_pending_approval_request(message)
        uid = message.from_user.id
        if is_banned(uid):
            return b.reply_to(message, "🚫 You are banned.")
        if not is_approved(uid):
            return _send_pending_approval_request(message)

        args = message.text.split()
        if len(args) > 1 and args[1].lower() in ("string", "session", "str"):
            _start_string_login_flow(message)
            return

        force = len(args) > 1 and args[1].lower() == "force"
        if force:
            _start_login_flow(message)
        else:
            _run_async(_login_check_sequence(message))



    def _login_got_api_id(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        _conv[uid]["api_id"] = message.text.strip()
        msg = b.send_message(message.chat.id, "2️⃣ <b>API_HASH:</b> Please send your API_HASH:", parse_mode="HTML")
        b.register_next_step_handler(msg, _login_got_api_hash)

    def _login_got_api_hash(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        _conv[uid]["api_hash"] = message.text.strip()
        if _conv[uid].get("mode") == "login_string":
            msg = b.send_message(message.chat.id, "3️⃣ <b>Session String:</b> Please send your Telegram StringSession:", parse_mode="HTML")
            b.register_next_step_handler(msg, _login_got_session_string)
        else:
            msg = b.send_message(message.chat.id, "3️⃣ <b>Phone Number:</b> Please send your phone number (e.g., +1234567890):", parse_mode="HTML")
            b.register_next_step_handler(msg, _login_got_phone)

    def _login_got_phone(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        raw_phone = message.text.strip()
        phone = re.sub(r"[^\d+]", "", raw_phone)
        if uid not in _conv:
            _conv[uid] = {"mode": "login"}
        if _conv[uid].get("task_running"):
            # A login task is already polling for this user; never start a second
            # one (two send_code_requests invalidate each other's codes).
            return
        _conv[uid]["task_running"] = True
        _conv[uid]["phone"] = phone
        _conv[uid]["otp"] = None
        _conv[uid]["password"] = None

        existing_creds = _get_user_credentials(uid)
        default_api_id, default_api_hash = _default_api_creds(existing_creds)

        if not _conv[uid].get("api_id"):
            _conv[uid]["api_id"] = default_api_id
        if not _conv[uid].get("api_hash"):
            _conv[uid]["api_hash"] = default_api_hash

        # Send OTP request message and register the next-step handler HERE (sync thread)
        # so pyTelegramBotAPI correctly routes the user's reply to _login_got_otp.
        otp_prompt = b.send_message(
            message.chat.id,
            "📩 <b>Sending OTP to your Telegram app…</b>\n\n"
            "👉 <b>Reply with a SPACE between every digit:</b>\n"
            "<code>1 2 3 4 5</code>\n\n"
            "❌ <code>12345</code> (plain) → Telegram expires it instantly.\n"
            "❌ Forwarding Telegram's message → same.\n\n"
            "(/cancel to abort)",
            parse_mode="HTML"
        )
        _clear_steps(message.chat.id)
        b.register_next_step_handler(otp_prompt, _login_got_otp)
        _run_async(_login_task(message.chat.id, uid, _conv[uid], _login_got_otp, _login_got_2fa_password))

    def _login_got_session_string(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        if uid not in _conv:
            _conv[uid] = {"mode": "login_string"}
        _conv[uid]["session_string"] = message.text.strip()

        existing_creds = _get_user_credentials(uid)
        default_api_id, default_api_hash = _default_api_creds(existing_creds)

        if not _conv[uid].get("api_id"):
            _conv[uid]["api_id"] = default_api_id
        if not _conv[uid].get("api_hash"):
            _conv[uid]["api_hash"] = default_api_hash

        status = b.send_message(message.chat.id, "⏳ Validating StringSession...", parse_mode="HTML")
        _run_async(_validate_string_session(uid, status.message_id, chat_id=message.chat.id))

    async def _validate_string_session(uid: int, status_msg_id: int, chat_id: Optional[int] = None) -> None:
        target_chat = chat_id if chat_id is not None else uid
        state = _conv.get(uid)
        if not state:
            return
        api_id = state.get("api_id")
        api_hash = state.get("api_hash")
        session_string = state.get("session_string")
        client = None
        try:
            if api_id is None or api_hash is None or session_string is None:
                raise ValueError("Missing API_ID, API_HASH, or session string.")
            if str(api_id).isdigit():
                api_id = int(api_id)
            client = TelegramClient(StringSession(session_string), api_id, api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                raise RuntimeError("StringSession is not authorized. Please provide a valid session string.")
            save_user_credentials(uid, api_id, api_hash, session_string)
            if bot:
                _bot_edit(
                    target_chat, status_msg_id,
                    "✅ <b>StringSession login successful!</b> Your session has been saved.",
                )
        except Exception as e:
            if bot:
                _bot_edit(target_chat, status_msg_id, f"❌ StringSession login failed: {_esc(str(e))}")
        finally:
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            _conv.pop(uid, None)

    def _login_got_otp(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        # Set OTP for any active login state (mode guard removed — async task already validates)
        state = _conv.get(uid)
        if state is not None:
            state["otp"] = message.text.strip()

    def _login_got_2fa_password(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        # Set 2FA password for any active login state
        state = _conv.get(uid)
        if state is not None:
            state["password"] = message.text.strip()

    # ─── /channels ─────────────────────────────────────────────────
    @b.message_handler(commands=["channels", "chats"])
    def cmd_channels(message):
        uid = _require_access_and_login(message, need_login=True)
        if uid is None:
            return
        status = b.send_message(message.chat.id,
                                "🔍 <b>Fetching channels &amp; groups…</b>",
                                parse_mode="HTML")
        _run_async(_list_chats_task(message.chat.id, status.message_id, uid=uid))

    # DOWNLOADER FLOW
    # ════════════════════════════════════════════════════════════════

    def _require_access_and_login(message, *, need_login: bool = True) -> Optional[int]:
        if _is_proxy_sender(message):
            _send_pending_approval_request(message)
            return None
        uid = message.from_user.id
        if is_banned(uid):
            b.reply_to(message, "🚫 You are banned.")
            return None
        if not is_approved(uid):
            _send_pending_approval_request(message)
            return None
        if need_login and not _get_user_credentials(uid):
            b.reply_to(message, "❌ You haven't logged in. Please run /login first.")
            return None
        return uid

    def _parse_start_choice(raw_text: str) -> Optional[int]:
        """Parse user's resume input:
        -1 -> fresh start from beginning
         0 -> auto resume from saved checkpoint
        >0 -> start right after this exact Msg ID
        None -> invalid input
        """
        txt = (raw_text or "").strip().lower()
        if txt in ("fresh", "reset", "start", "begin", "from_start"):
            return -1
        if txt in ("", "0", "skip", "no", "none", "auto"):
            return 0
        m = re.search(r"(\d+)\s*/?\s*$", txt)
        if m:
            val = int(m.group(1))
            return val if val > 0 else 0
        return None

    def _build_resume_prompt(chat_id: int, kind: str, src: str, src_label: str, step_label: str) -> str:
        variants = _source_id_variants(chat_id, src, src_label)
        ckpt_id, ckpt_status, _ = get_saved_checkpoint(chat_id, kind, variants)
        if ckpt_id > 0:
            status_tag = f" ({ckpt_status})" if ckpt_status else ""
            return (
                f"{step_label} — <b>Start / Resume point</b>\n\n"
                f"🔖 <b>Saved cut-off checkpoint:</b> Msg ID <code>{ckpt_id}</code>{status_tag}\n\n"
                f"• Send <code>0</code> or <code>auto</code> → resume right after Msg ID <code>{ckpt_id}</code>\n"
                f"• Send any <b>Msg ID</b> (or <code>t.me/c/…/123</code> link) → start after that exact message\n"
                f"• Send <code>fresh</code> → start from the very beginning (Msg ID 1)"
            )
        return (
            f"{step_label} — <b>Start / Resume point</b>\n\n"
            "ℹ️ <i>No saved checkpoint yet for this source.</i>\n\n"
            "• Send <code>0</code>, <code>auto</code>, or <code>fresh</code> → start from the beginning\n"
            "• Send any <b>Msg ID</b> (or <code>t.me/c/…/123</code> link) → start after that exact message"
        )

    @b.message_handler(commands=["download"])
    def cmd_download(message):
        uid = _require_access_and_login(message, need_login=True)
        if uid is None:
            return
        _clear_steps(message.chat.id)
        _conv[uid] = {"mode": "download"}
        msg = b.send_message(
            message.chat.id,
            "📥 <b>Media Downloader Setup</b>\n\n"
            "Step 1 / 4 — <b>SOURCE</b> channel:\n" + _channel_hint(message.chat.id) +
            "\n\n<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _dl_got_src)

    def _dl_got_src(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        if uid not in _conv or _conv[uid].get("mode") != "download":
            b.send_message(message.chat.id, "This download session expired. Send /download to start again.")
            return
        resolved, label = _resolve_channel(message.chat.id, _normalize_channel_input(message.text or ""))
        _conv[uid]["src"]       = resolved
        _conv[uid]["src_label"] = label
        msg = b.send_message(
            message.chat.id,
            "Step 2 / 4 — How many <b>media items</b> to download?\n"
            "Send a number (e.g. <code>20</code>) or <code>0</code>/<code>all</code> for unlimited:",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _dl_got_limit)

    def _dl_got_limit(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "download":
            b.send_message(message.chat.id, "This download session expired. Send /download to start again.")
            return
        txt = (message.text or "").strip().lower()
        if txt in ("0", "all"):
            state["limit"] = None
        elif txt.isdigit() and int(txt) > 0:
            state["limit"] = int(txt)
        else:
            msg = b.send_message(
                message.chat.id,
                "Please send a positive number, <code>0</code>, or <code>all</code>:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _dl_got_limit)
            return
        prompt = _build_resume_prompt(
            message.chat.id, "download", state["src"], state.get("src_label", ""), "Step 3 / 4"
        )
        msg = b.send_message(message.chat.id, prompt, parse_mode="HTML")
        b.register_next_step_handler(msg, _dl_got_start_id)

    def _dl_got_start_id(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "download":
            b.send_message(message.chat.id, "This download session expired. Send /download to start again.")
            return
        parsed = _parse_start_choice(message.text or "")
        if parsed is None:
            msg = b.send_message(
                message.chat.id,
                "Please send a message ID (number), <code>0</code>/<code>auto</code>, or <code>fresh</code>:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _dl_got_start_id)
            return
        state["start_after"] = parsed
        b.send_message(message.chat.id, "Step 4 / 4 — What to download?",
                       reply_markup=_media_type_kb("mt"))

    @b.callback_query_handler(func=lambda c: c.data.startswith("mt_"))
    def cb_dl_media_type(call):
        uid = call.from_user.id
        if uid not in _conv or _conv[uid].get("mode") != "download":
            return b.answer_callback_query(call.id, "No active download session.")
        photo, video, audio, doc = _parse_media_choice(call.data)
        state = _conv.pop(uid, {})
        if not state.get("src"):
            return b.answer_callback_query(call.id, "Download session expired — send /download again.")
        b.answer_callback_query(call.id, "✅ Starting download!")
        start_val = state.get("start_after", 0)
        resume_desc = "fresh (from start)" if start_val == -1 else (f"after Msg ID {start_val}" if start_val > 0 else "auto (saved checkpoint)")
        status_msg = b.edit_message_text(
            f"✅ <b>Download started!</b>\n"
            f"📡 Source: <code>{_esc(state.get('src_label', state['src']))}</code>\n"
            f"📊 Limit:  <code>{state['limit'] or 'ALL'}</code>\n"
            f"🔖 Start:  <code>{resume_desc}</code>\n"
            f"🖼 Photos: {'✅' if photo else '❌'}  "
            f"🎬 Videos: {'✅' if video else '❌'}  "
            f"🎵 Audio: {'✅' if audio else '❌'}  "
            f"📄 Docs: {'✅' if doc else '❌'}\n\n"
            "📥 Initializing live auto-refresh status…",
            call.message.chat.id, call.message.message_id,
            parse_mode="HTML",
        )
        status_msg_id = getattr(status_msg, 'message_id', None)
        job_clear(call.message.chat.id)
        _run_async(_downloader_task(
            call.message.chat.id, state["src"],
            state.get("src_label", state["src"]),
            state["limit"], photo, video, audio, doc,
            status_msg_id or 0,
            start_after=start_val,
            uid=uid,
            dest_base=state.get("dest_base", DL_BASE),
        ))

    # ════════════════════════════════════════════════════════════════
    # GDRIVE LEECH FLOW
    # ════════════════════════════════════════════════════════════════

    @b.message_handler(commands=["gdrive_leech"])
    def cmd_gdrive_leech(message):
        uid = _require_access_and_login(message, need_login=True)
        if uid is None:
            return
        drive_root = "/content/drive/MyDrive"
        if not os.path.exists(drive_root):
            b.reply_to(
                message,
                "ℹ️ <b>Google Drive mount not detected</b> (<code>/content/drive/MyDrive</code> is only available in Google Colab).\n\n"
                "• Use <code>/download</code> to save channel media to local disk.\n"
                "• Or paste a Google Drive share link directly to fetch &amp; send it to Telegram.",
                parse_mode="HTML",
            )
            return
        leech_dir = os.path.join(drive_root, "TelegramLeech")
        os.makedirs(leech_dir, exist_ok=True)
        _clear_steps(message.chat.id)
        _conv[uid] = {"mode": "download", "dest_base": leech_dir}
        msg = b.send_message(
            message.chat.id,
            "💾 <b>GDrive Leech Setup</b>\n\n"
            f"Saving to: <code>{_esc(leech_dir)}</code>\n\n"
            "Step 1 / 3 — <b>SOURCE</b> channel:\n" + _channel_hint(message.chat.id) +
            "\n\n<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _dl_got_src)

    # ════════════════════════════════════════════════════════════════
    # FORWARDER FLOW
    # ════════════════════════════════════════════════════════════════

    @b.message_handler(commands=["forward"])
    def cmd_forward(message):
        uid = _require_access_and_login(message, need_login=True)
        if uid is None:
            return
        _clear_steps(message.chat.id)
        _conv[uid] = {"mode": "forward"}
        msg = b.send_message(
            message.chat.id,
            "🔁 <b>Media Forwarder Setup</b>\n\n"
            "Direction: <b>SOURCE → DESTINATION</b>\n"
            "(Media &amp; posts from SOURCE are forwarded/mirrored into DESTINATION)\n\n"
            "Step 1 / 5 — <b>SOURCE</b> channel:\n" + _channel_hint(message.chat.id) +
            "\n\n<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _fwd_got_src)

    def _fwd_got_src(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        if uid not in _conv or _conv[uid].get("mode") != "forward":
            b.send_message(message.chat.id, "This forward session expired. Send /forward to start again.")
            return
        raw_src = message.text or ""
        tme_src = _parse_tme_link(raw_src)
        resolved, label = _resolve_channel(message.chat.id, _normalize_channel_input(raw_src))
        _conv[uid]["src"]       = resolved
        _conv[uid]["src_label"] = label
        _conv[uid]["src_topic_id"] = tme_src["topic_id"] if tme_src else None
        msg = b.send_message(
            message.chat.id,
            "Step 2 / 5 — <b>DESTINATION</b> channel:\n" + _channel_hint(message.chat.id),
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _fwd_got_dst)

    def _fwd_got_dst(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "forward":
            b.send_message(message.chat.id, "This forward session expired. Send /forward to start again.")
            return
        raw_dst = message.text or ""
        tme_dst = _parse_tme_link(raw_dst)
        resolved, label = _resolve_channel(message.chat.id, _normalize_channel_input(raw_dst))
        if resolved == state.get("src") and not (tme_dst and tme_dst.get("topic_id") and tme_dst.get("topic_id") != state.get("src_topic_id")):
            msg = b.send_message(
                message.chat.id,
                "⚠️ Source and destination cannot be the same channel. Send a different <b>DESTINATION</b>:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _fwd_got_dst)
            return
        state["dst"]       = resolved
        state["dst_label"] = label
        state["dst_reply_to"] = tme_dst["topic_id"] if tme_dst else None
        msg = b.send_message(
            message.chat.id,
            "Step 3 / 5 — How many messages to scan?\n"
            "Send <code>0</code> or <code>all</code> for unlimited:",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _fwd_got_limit)

    def _fwd_got_limit(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "forward":
            b.send_message(message.chat.id, "This forward session expired. Send /forward to start again.")
            return

        txt = (message.text or "").strip().lower()
        if txt in ("0", "all"):
            state["limit"] = None
        elif txt.isdigit() and int(txt) > 0:
            state["limit"] = int(txt)
        else:
            msg = b.send_message(
                message.chat.id,
                "Please send a positive number, <code>0</code>, or <code>all</code>:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _fwd_got_limit)
            return
        prompt = _build_resume_prompt(
            message.chat.id, "forward", state["src"], state.get("src_label", ""), "Step 4 / 5"
        )
        msg = b.send_message(message.chat.id, prompt, parse_mode="HTML")
        b.register_next_step_handler(msg, _fwd_got_start_id)

    def _fwd_got_start_id(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "forward":
            b.send_message(message.chat.id, "This forward session expired. Send /forward to start again.")
            return

        parsed = _parse_start_choice(message.text or "")
        if parsed is None:
            msg = b.send_message(
                message.chat.id,
                "Please send a message ID (number), <code>0</code>/<code>auto</code>, or <code>fresh</code>:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _fwd_got_start_id)
            return
        state["start_after"] = parsed
        b.send_message(message.chat.id, "Step 5 / 5 — What to forward?",
                       reply_markup=_media_type_kb("ft"))

    @b.callback_query_handler(func=lambda c: c.data.startswith("ft_"))
    def cb_fwd_media_type(call):
        uid = call.from_user.id
        if uid not in _conv or _conv[uid].get("mode") != "forward":
            return b.answer_callback_query(call.id, "No active forward session.")
        photo, video, audio, doc = _parse_media_choice(call.data)
        _conv[uid].update(fwd_photo=photo, fwd_video=video, fwd_audio=audio, fwd_doc=doc,
                          mode="forward_cap")
        b.answer_callback_query(call.id)
        b.edit_message_text("📝 Caption handling for forwarded messages:",
                            call.message.chat.id, call.message.message_id,
                            reply_markup=_caption_kb())

    def _ask_fwd_skip_step(uid: int, chat_id: int, edit_msg_id: Optional[int]) -> None:
        state = _conv.get(uid)
        if not state:
            b.send_message(chat_id, "Forward session expired. Send /forward to start again.")
            return
        state["mode"] = "forward_skip"
        saved = get_forward_skip_filters(uid)
        lines = [
            "🚫 <b>Skip Text / Promo Filter (Optional)</b>\n",
            "Jis file ya post mein matching text/caption/filename hoga woh <b>skip ho jayegi</b> (forward nahi hogi).",
        ]
        if saved:
            lines.append(f"\n📌 <b>Saved Skip Rules ({len(saved)}):</b>")
            for idx, r in enumerate(saved[:4], 1):
                snippet = _normalize_skip_text(r["raw_text"])[:55]
                lines.append(f"  {idx}. <code>{_esc(snippet)}</code>")
            if len(saved) > 4:
                lines.append(f"  <i>…+{len(saved) - 4} more (manage via /skip_text)</i>")
        kb = _forward_skip_kb(len(saved))
        body = "\n".join(lines)
        if edit_msg_id is not None:
            try:
                b.edit_message_text(body, chat_id, edit_msg_id, parse_mode="HTML", reply_markup=kb)
                return
            except Exception:
                pass
        b.send_message(chat_id, body, parse_mode="HTML", reply_markup=kb)

    def _prompt_fwd_skip_input(chat_id: int) -> None:
        msg = b.send_message(
            chat_id,
            "🚫 <b>Skip Text / File Filter</b>\n\n"
            "Skip karne ke liye text bhejo — <b>ya unwanted post / file yahin forward/paste karo!</b>\n"
            "• Multiple keywords ke liye <code>||</code> lagao:\n"
            "  e.g. <code>Opossum Traffic || @opossum_admin || #ads</code>\n"
            "• Poora multi-line promo post paste karoge toh exact + similar variants skip honge.\n\n"
            "<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _fwd_got_skip_text)

    @b.callback_query_handler(func=lambda c: c.data.startswith("cap_"))
    def cb_caption(call):
        uid = call.from_user.id
        if uid not in _conv or _conv[uid].get("mode") != "forward_cap":
            return b.answer_callback_query(call.id, "No active session.")
        if call.data == "cap_prefix":
            b.answer_callback_query(call.id)
            _conv[uid]["mode"] = "forward_prefix"
            msg = b.send_message(call.message.chat.id,
                                 "Send the prefix text (prepended to every caption):")
            b.register_next_step_handler(msg, _fwd_got_prefix)
        else:
            _conv[uid]["cap_mode"]   = "keep" if call.data == "cap_keep" else "clear"
            _conv[uid]["cap_prefix"] = ""
            b.answer_callback_query(call.id, "✅")
            _ask_fwd_skip_step(uid, call.message.chat.id, call.message.message_id)

    def _fwd_got_prefix(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "forward_prefix":
            b.send_message(message.chat.id, "Forward session expired. Send /forward to start again.")
            return
        state["cap_mode"]   = "prefix"
        state["cap_prefix"] = (message.text or "").strip() + "\n\n"
        _ask_fwd_skip_step(uid, message.chat.id, None)

    @b.callback_query_handler(func=lambda c: c.data.startswith("fskip_"))
    def cb_fwd_skip(call):
        uid = call.from_user.id
        data = call.data or ""
        state = _conv.get(uid)
        if not state or not str(state.get("mode", "")).startswith("forward_skip"):
            return b.answer_callback_query(call.id, "No active forward session.")
        if data == "fskip_none":
            state["skip_texts"] = []
            b.answer_callback_query(call.id, "✅")
            _launch_forwarder(uid, call.message.chat.id, call.message.message_id)
            return
        if data == "fskip_saved":
            saved = get_forward_skip_filters(uid)
            state["skip_texts"] = [r["raw_text"] for r in saved]
            b.answer_callback_query(call.id, "✅")
            _launch_forwarder(uid, call.message.chat.id, call.message.message_id)
            return
        if data in ("fskip_custom", "fskip_saved_add"):
            state["include_saved_skip"] = (data == "fskip_saved_add")
            state["mode"] = "forward_skip_input"
            b.answer_callback_query(call.id)
            _prompt_fwd_skip_input(call.message.chat.id)
            return
        if data in ("fskip_go_once", "fskip_go_save"):
            if state.get("mode") != "forward_skip_confirm":
                return b.answer_callback_query(call.id, "Forward session expired.")
            if data == "fskip_go_save" and state.get("custom_skip_raw"):
                add_forward_skip_filter(uid, state["custom_skip_raw"])
            b.answer_callback_query(call.id, "✅")
            _launch_forwarder(uid, call.message.chat.id, call.message.message_id)

    def _fwd_got_skip_text(message):
        uid = message.from_user.id
        if _is_cancel(message): return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "forward_skip_input":
            b.send_message(message.chat.id, "Forward session expired. Send /forward to start again.")
            return
        raw_text = _extract_filter_input_from_message(message)
        if not _parse_forward_skip_rule(raw_text):
            msg = b.send_message(
                message.chat.id,
                "⚠️ Koi text, keyword, ya sample post forward/paste karein (ya /cancel bhejein):",
            )
            b.register_next_step_handler(msg, _fwd_got_skip_text)
            return
        base_rules = [r["raw_text"] for r in get_forward_skip_filters(uid)] if state.get("include_saved_skip") else []
        state["custom_skip_raw"] = raw_text
        state["skip_texts"] = base_rules + [raw_text]
        state["mode"] = "forward_skip_confirm"
        desc = _describe_forward_skip_rule(raw_text)
        extra_note = f"\n➕ Combining with <code>{len(base_rules)}</code> saved rule(s)." if base_rules else ""
        b.send_message(
            message.chat.id,
            f"🚫 <b>Skip Filter Ready</b>\n"
            f"• Rule: <code>{_esc(desc)}</code>{extra_note}\n\n"
            f"Save this filter for future forwards too, or use it only this time?",
            parse_mode="HTML",
            reply_markup=_forward_skip_confirm_kb(),
        )

    def _launch_forwarder(uid: int, chat_id: int, edit_msg_id: Optional[int]):
        state   = _conv.pop(uid, {})
        if not state.get("src") or not state.get("dst"):
            if bot:
                bot.send_message(chat_id, "Forward session expired. Send /forward to start again.")
            return
        start_val = state.get("start_after", 0)
        skip_texts = list(state.get("skip_texts") or [])
        skip_label = f"{len(skip_texts)} rule(s) active" if skip_texts else "None"
        resume_desc = (
            "fresh (from start)"
            if start_val == -1
            else (f"after Msg ID {start_val}" if start_val > 0 else "auto (saved checkpoint)")
        )
        summary = (
            f"✅ <b>Forwarder starting!</b>\n"
            f"📤 Source: <code>{_esc(state.get('src_label', state['src']))}</code>\n"
            f"📥 Dest:   <code>{_esc(state.get('dst_label', state['dst']))}</code>\n"
            f"📊 Limit:  <code>{state.get('limit') or 'ALL'}</code>\n"
            f"🖼 Photos: {'✅' if state['fwd_photo'] else '❌'}  "
            f"🎬 Videos: {'✅' if state['fwd_video'] else '❌'}\n"
            f"🎵 Audio:  {'✅' if state['fwd_audio'] else '❌'}  "
            f"📄 Docs:   {'✅' if state['fwd_doc'] else '❌'}\n"
            f"📝 Captions: <code>{_esc(state['cap_mode'])}</code>\n"
            f"🚫 Skip Filter: <code>{_esc(skip_label)}</code>\n"
            f"🔖 Start: <code>{resume_desc}</code>\n\n"
            "🔄 Live status will auto-refresh below."
        )
        status_mid = edit_msg_id
        try:
            if edit_msg_id is not None:
                b.edit_message_text(summary, chat_id, edit_msg_id, parse_mode="HTML")
            else:
                sent_m = b.send_message(chat_id, summary, parse_mode="HTML")
                status_mid = sent_m.message_id
        except Exception:
            sent_m = b.send_message(chat_id, summary, parse_mode="HTML")
            status_mid = sent_m.message_id

        job_clear(chat_id)
        _run_async(_forwarder_task(
            chat_id,
            state["src"], state["dst"], state.get("limit"),
            state["fwd_photo"], state["fwd_video"],
            state["fwd_audio"], state["fwd_doc"],
            state["cap_mode"], state.get("cap_prefix", ""),
            start_val,
            uid=uid,
            status_msg_id=status_mid,
            src_topic_id=state.get("src_topic_id"),
            dst_reply_to=state.get("dst_reply_to"),
            skip_texts=skip_texts,
        ))

    # ─── /skip_text — Saved Skip Filters for /forward ─────────────
    def _render_skip_text_panel(uid: int) -> tuple[str, InlineKeyboardMarkup]:
        rules = get_forward_skip_filters(uid)
        lines = [
            "🚫 <b>Saved /forward Skip Filters</b>",
            "Matching files/posts are skipped automatically when selected in /forward.\n",
        ]
        if not rules:
            lines.append("<i>No saved skip rules yet.</i>")
            lines.append("\n• Tap <b>➕ Add Skip Text / Post</b> or send:\n  <code>/skip_text add Opossum Traffic || @opossum_admin</code>")
        else:
            for r in rules[:15]:
                desc = _describe_forward_skip_rule(r["raw_text"])
                preview = _normalize_skip_text(r["raw_text"])[:70]
                lines.append(
                    f"• <b>#{r['id']}</b> ({_esc(desc)})\n"
                    f"  <code>{_esc(preview)}</code>"
                )
            if len(rules) > 15:
                lines.append(f"<i>…and {len(rules) - 15} more rule(s)</i>")
        return "\n".join(lines), _skip_text_manage_kb(rules)

    @b.message_handler(commands=["skip_text", "fwd_filter", "skipfilter"])
    def cmd_skip_text(message):
        uid = _require_access_and_login(message, need_login=False)
        if uid is None:
            return
        raw = (getattr(message, "text", None) or "").strip()
        parts = raw.split(maxsplit=1)
        arg = parts[1].strip() if len(parts) > 1 else ""

        if arg:
            low = arg.lower()
            if low == "clear":
                removed = clear_forward_skip_filters(uid)
                b.reply_to(message, f"🧹 Cleared <code>{removed}</code> saved skip rule(s).", parse_mode="HTML")
                return
            if low.startswith("del "):
                id_str = arg[4:].strip()
                if not id_str.isdigit():
                    b.reply_to(message, "Usage: <code>/skip_text del &lt;id&gt;</code>", parse_mode="HTML")
                    return
                ok = delete_forward_skip_filter(uid, int(id_str))
                b.reply_to(
                    message,
                    f"🗑 Deleted rule <code>#{id_str}</code>." if ok else f"⚠️ Rule <code>#{id_str}</code> not found.",
                    parse_mode="HTML",
                )
                return
            payload = arg[4:].strip() if low.startswith("add ") else arg
            if not _parse_forward_skip_rule(payload):
                b.reply_to(message, "⚠️ Please send valid skip text.")
                return
            fid, created = add_forward_skip_filter(uid, payload)
            desc = _describe_forward_skip_rule(payload)
            prefix = "✅ Saved skip rule" if created else "ℹ️ Equivalent skip rule already saved"
            b.reply_to(message, f"{prefix} <b>#{fid}</b>:\n<code>{_esc(desc)}</code>", parse_mode="HTML")
            return

        body, kb = _render_skip_text_panel(uid)
        b.send_message(message.chat.id, body, parse_mode="HTML", reply_markup=kb)

    def _skip_text_got_input(message):
        uid = message.from_user.id
        if _is_cancel(message):
            return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "skip_text_add":
            b.send_message(message.chat.id, "Session expired. Send /skip_text to start again.")
            return
        raw_text = _extract_filter_input_from_message(message)
        if not _parse_forward_skip_rule(raw_text):
            msg = b.send_message(
                message.chat.id,
                "⚠️ Koi text, keyword, ya sample post forward/paste karein (ya /cancel bhejein):",
            )
            b.register_next_step_handler(msg, _skip_text_got_input)
            return
        _conv.pop(uid, None)
        fid, created = add_forward_skip_filter(uid, raw_text)
        desc = _describe_forward_skip_rule(raw_text)
        body, kb = _render_skip_text_panel(uid)
        status_line = f"✅ Added rule <b>#{fid}</b>" if created else f"ℹ️ Already saved as <b>#{fid}</b>"
        b.send_message(
            message.chat.id,
            f"{status_line} (<code>{_esc(desc)}</code>)\n\n{body}",
            parse_mode="HTML",
            reply_markup=kb,
        )

    @b.callback_query_handler(func=lambda c: c.data.startswith("skt_"))
    def cb_skip_text(call):
        uid = call.from_user.id
        data = call.data or ""
        chat_id = call.message.chat.id
        mid = call.message.message_id
        if is_banned(uid) or not is_approved(uid):
            return b.answer_callback_query(call.id, "⛔ Not authorized.", show_alert=True)
        if data == "skt_add":
            _clear_steps(chat_id)
            _conv[uid] = {"mode": "skip_text_add"}
            b.answer_callback_query(call.id)
            msg = b.send_message(
                chat_id,
                "🚫 <b>Add Forward Skip Text</b>\n\n"
                "Koi text/keyword bhejo — <b>ya unwanted post / file yahin forward/paste karo!</b>\n"
                "• Multi-keyword OR match ke liye <code>||</code> lagao: <code>Opossum Traffic || @opossum_admin</code>\n"
                "• Poora post paste karoge toh exact + similar promo posts skip honge.\n\n"
                "<i>Send /cancel to abort.</i>",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _skip_text_got_input)
            return
        if data == "skt_clear":
            removed = clear_forward_skip_filters(uid)
            b.answer_callback_query(call.id, f"Cleared {removed} rule(s)")
        elif data.startswith("skt_del_"):
            fid_str = data[len("skt_del_"):]
            ok = fid_str.isdigit() and delete_forward_skip_filter(uid, int(fid_str))
            b.answer_callback_query(call.id, "Deleted" if ok else "Not found")
        body, kb = _render_skip_text_panel(uid)
        try:
            b.edit_message_text(body, chat_id, mid, parse_mode="HTML", reply_markup=kb)
        except Exception:
            pass

    # ─── /clean — Bulk Delete Repeated/Duplicate/Promo Msg+Files ───
    def _clean_rule_kb() -> InlineKeyboardMarkup:
        m = InlineKeyboardMarkup(row_width=1)
        m.add(
            InlineKeyboardButton("🔍 Keyword / Promo / Text Match", callback_data="cln_rule_keyword"),
            InlineKeyboardButton("♻️ Duplicates / Repeated Files & Captions", callback_data="cln_rule_duplicates"),
            InlineKeyboardButton("📄 Filename / Extension / Small Unused Files", callback_data="cln_rule_filename"),
            InlineKeyboardButton("🧹 Service Msgs (pinned / joined / left)", callback_data="cln_rule_service"),
            InlineKeyboardButton("🗑 ALL Messages/Files (Wipe up to limit)", callback_data="cln_rule_all"),
        )
        return m

    def _clean_scope_kb() -> InlineKeyboardMarkup:
        m = InlineKeyboardMarkup(row_width=1)
        m.add(
            InlineKeyboardButton("📦 Msg + Files (Both)", callback_data="cln_scope_both"),
            InlineKeyboardButton("📁 Files / Media Only", callback_data="cln_scope_files"),
            InlineKeyboardButton("💬 Text Messages Only", callback_data="cln_scope_text"),
        )
        return m

    def _ask_clean_limit(chat_id: int) -> None:
        msg = b.send_message(
            chat_id,
            "Step 4 / 5 — <b>Kitne messages/files delete karne hain?</b>\n\n"
            "• Exact count bhejo: e.g. <code>500</code>, <code>5000</code>, <code>10k</code>, ya <code>10000</code>\n"
            "• Ya <code>0</code> / <code>all</code> (jitne match ho sab)\n"
            "• <i>Optional:</i> <code>10k old</code> (oldest se start) ya <code>10k after:1234</code>\n\n"
            "<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _clean_got_limit)

    @b.message_handler(commands=["clean", "cleanup", "del", "bulkdel", "purge"])
    def cmd_clean(message):
        uid = _require_access_and_login(message, need_login=True)
        if uid is None:
            return
        _clear_steps(message.chat.id)
        _conv[uid] = {"mode": "clean"}
        msg = b.send_message(
            message.chat.id,
            "🧹 <b>Bulk Cleaner Setup (10k+ Msg+Files)</b>\n\n"
            "Step 1 / 5 — Kis <b>Channel / Group / Saved Messages (<code>me</code>)</b> ko clean karna hai?\n"
            + _channel_hint(message.chat.id)
            + "\n<i>(Note: Channel/Group me delete permissions hone chahiye; groups me bina admin ke sirf apne msgs delete honge.)</i>\n\n"
            "<i>Send /cancel to abort.</i>",
            parse_mode="HTML",
        )
        b.register_next_step_handler(msg, _clean_got_src)

    def _clean_got_src(message):
        uid = message.from_user.id
        if _is_cancel(message):
            return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "clean":
            b.send_message(message.chat.id, "Clean session expired. Send /clean to start again.")
            return
        raw_src = (message.text or "").strip()
        if not raw_src or raw_src.startswith("/"):
            msg = b.send_message(
                message.chat.id,
                "⚠️ Please send a valid channel <code>@username</code>, chat ID, invite link, <code>me</code>, or /cancel to abort:",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _clean_got_src)
            return
        resolved, label = _resolve_channel(message.chat.id, _normalize_channel_input(raw_src))
        state["src"] = resolved
        state["src_label"] = label
        state["mode"] = "clean_rule"
        b.send_message(
            message.chat.id,
            f"Step 2 / 5 — <code>{_esc(label)}</code> me <b>kya delete karna hai?</b>",
            parse_mode="HTML",
            reply_markup=_clean_rule_kb(),
        )

    def _clean_got_filter(message):
        uid = message.from_user.id
        if _is_cancel(message):
            return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or state.get("mode") != "clean_filter":
            b.send_message(message.chat.id, "Clean session expired. Send /clean to start again.")
            return
        rule = state.get("rule", "keyword")
        raw_text = _extract_filter_input_from_message(message, prefer_filename=(rule == "filename"))
        if not raw_text:
            msg = b.send_message(
                message.chat.id,
                "⚠️ Koi keyword text, filename extension, ya sample post forward/paste karein:",
            )
            b.register_next_step_handler(msg, _clean_got_filter)
            return

        patterns, max_bytes = _clean_parse_patterns(rule, raw_text)
        if rule == "keyword" and not patterns:
            msg = b.send_message(message.chat.id, "Please send valid keyword text:")
            b.register_next_step_handler(msg, _clean_got_filter)
            return
        if rule == "filename" and not patterns and max_bytes <= 0:
            msg = b.send_message(
                message.chat.id,
                "Send extension/filename words (e.g. <code>.txt, .url, spam</code>) or max size (e.g. <code>&lt;= 500kb</code>):",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _clean_got_filter)
            return

        state["filter_raw"] = raw_text
        state["patterns"] = patterns
        state["max_bytes"] = max_bytes
        if rule == "filename":
            state["scope"] = "files"
            state["mode"] = "clean_limit"
            _ask_clean_limit(message.chat.id)
        else:
            state["mode"] = "clean_scope"
            b.send_message(
                message.chat.id,
                "Step 3 / 5 — Kya target karna hai? (<b>Msg+Files</b>, <b>Files Only</b>, ya <b>Text Only</b>):",
                parse_mode="HTML",
                reply_markup=_clean_scope_kb(),
            )

    def _clean_got_limit(message):
        uid = message.from_user.id
        if _is_cancel(message):
            return _cancel_conv(b, message)
        state = _conv.get(uid)
        if not state or not str(state.get("mode", "")).startswith("clean"):
            b.send_message(message.chat.id, "Clean session expired. Send /clean to start again.")
            return
        parsed = _parse_clean_limit_input(message.text or "")
        if parsed is None:
            msg = b.send_message(
                message.chat.id,
                "Please send a valid number (e.g. <code>10000</code>, <code>10k</code>, <code>500 old</code>, or <code>0</code>/<code>all</code>):",
                parse_mode="HTML",
            )
            b.register_next_step_handler(msg, _clean_got_limit)
            return

        state.update(parsed)
        clean_cfg = _conv.pop(uid, {})
        st = b.send_message(
            message.chat.id,
            "🔎 <b>Scanning a quick sample to preview matches (0 deleted)…</b>",
            parse_mode="HTML",
        )
        _run_async(_preview_clean_samples(uid, message.chat.id, clean_cfg, st.message_id))

    @b.callback_query_handler(func=lambda c: c.data.startswith("cln_"))
    def cb_clean(call):
        uid = call.from_user.id
        data = call.data or ""
        chat_id = call.message.chat.id
        mid = call.message.message_id

        def _ack(text: str = "", *, show_alert: bool = False) -> None:
            try:
                b.answer_callback_query(call.id, text, show_alert=show_alert)
            except Exception:
                pass

        if data.startswith("cln_rule_"):
            state = _conv.get(uid)
            if not state or state.get("mode") != "clean_rule":
                return _ack("Clean session expired. Run /clean again.")
            rule = data[len("cln_rule_"):]
            state["rule"] = rule
            _ack()
            if rule == "keyword":
                state["mode"] = "clean_filter"
                prompt = b.send_message(
                    chat_id,
                    "🔍 <b>Keyword / Promo Filter</b>\n\n"
                    "Kya text / word / link delete karna hai? Type karein — <b>ya unwanted post yahin forward/paste karein!</b>\n"
                    "• Multi-match ke liye <code>||</code> lagayen:\n"
                    "  e.g. <code>Opossum Traffic || @opossum_admin || #ads</code>\n"
                    "• Ye message text/caption aur filenames dono me search karega.",
                    parse_mode="HTML",
                )
                b.register_next_step_handler(prompt, _clean_got_filter)
            elif rule == "filename":
                state["mode"] = "clean_filter"
                prompt = b.send_message(
                    chat_id,
                    "📄 <b>Filename / Unused File Filter</b>\n\n"
                    "Extensions, filename words, ya size cap bhejo:\n"
                    "• e.g. <code>.txt, .url, .apk, readme</code>\n"
                    "• Ya small unused files: <code>&lt;= 500kb</code> / <code>.rar &lt;= 1mb</code>",
                    parse_mode="HTML",
                )
                b.register_next_step_handler(prompt, _clean_got_filter)
            elif rule == "service":
                state["scope"] = "both"
                state["mode"] = "clean_limit"
                _ask_clean_limit(chat_id)
            else:
                state["mode"] = "clean_scope"
                b.edit_message_text(
                    "Step 3 / 5 — Kya target karna hai? (<b>Msg+Files</b>, <b>Files Only</b>, ya <b>Text Only</b>):",
                    chat_id, mid,
                    parse_mode="HTML",
                    reply_markup=_clean_scope_kb(),
                )
            return

        if data.startswith("cln_scope_"):
            state = _conv.get(uid)
            if not state or state.get("mode") not in ("clean_scope", "clean_rule"):
                return _ack("Clean session expired. Run /clean again.")
            scope = data[len("cln_scope_"):]
            state["scope"] = scope
            state["mode"] = "clean_limit"
            _ack()
            _ask_clean_limit(chat_id)
            return

        if data.startswith(("cln_exec_", "cln_dry_", "cln_cancel_")):
            action_kind, token = data.split("_", 2)[1], data.split("_", 2)[2]
            cfg = _clean_pending.get(token)
            if not cfg:
                return _ack("This preview expired. Run /clean again.", show_alert=True)
            if cfg.get("owner_uid") != uid:
                return _ack("⛔ Only the owner of this /clean setup can run it.", show_alert=True)
            _clean_pending.pop(token, None)
            if action_kind == "cancel":
                _ack("Cancelled")
                try:
                    b.edit_message_text("❌ <b>Bulk Cleaner cancelled.</b> 0 messages deleted.", chat_id, mid, parse_mode="HTML")
                except Exception:
                    pass
                return
            dry_run = (action_kind == "dry")
            _ack("Starting dry-run…" if dry_run else "Starting bulk delete…")
            job_clear(chat_id)
            _run_async(_bulk_clean_task(chat_id, cfg, uid=uid, status_msg_id=mid, dry_run=dry_run))
            return

    # ─── /mega /megadl /mage command handler ───────────────────────
    @b.message_handler(commands=["mega", "mage", "megadl"])
    def cmd_mega(message):
        uid = message.from_user.id
        if uid in _conv:
            return
        if is_banned(uid):
            return b.reply_to(message, "🚫 You are banned.")
        if not is_approved(uid):
            return b.reply_to(message, "⏳ You are not approved yet. Send /start to request access.")

        text = message.text.strip()
        parts = text.split(maxsplit=1)
        if len(parts) > 1:
            message.text = parts[1].strip()
            return handle_link(message)

        b.reply_to(
            message,
            "📥 <b>Mega Cloud Downloader & Streamer:</b>\n\n"
            "Simply send any <b>Mega.nz</b> file or folder link:\n\n"
            "• <code>https://mega.nz/file/xxxx#key</code>\n"
            "• <code>https://mega.nz/folder/xxxx#key</code>\n\n"
            "<i>No command required — you can also just paste the link directly in chat!</i>",
            parse_mode="HTML"
        )

    # ─── Mega & Direct link handler (catch-all text) ───────────────
    @b.message_handler(func=lambda m: True, content_types=["text"])
    def handle_link(message):
        uid = message.from_user.id
        if uid in _conv:
            return
        if is_banned(uid):
            return b.reply_to(message, "🚫 You are banned.")
        if not is_approved(uid):
            return b.reply_to(message, "⏳ You are not approved yet. Send /start to request access.")
        upsert_user(uid, message.from_user.username or "", message.from_user.first_name or "")
        text = message.text.strip()
        mega_links = extract_mega_links(text)
        if text.startswith("/"):
            parts = text.split(maxsplit=1)
            cmd = parts[0].lower()
            if cmd in ("/mega", "/mage", "/megadl") and len(parts) > 1:
                text = parts[1].strip()
                mega_links = extract_mega_links(text)
            elif not mega_links:
                return
        url = text
        # Mega.nz Link Handler
        if mega_links or is_mega_url(text):
            mega_target_url = mega_links[0] if mega_links else text.strip()
            allowed, wait = check_rate_limit(uid)
            if not allowed:
                mins, secs = divmod(wait, 60)
                return b.reply_to(
                    message,
                    f"⏳ Rate limit reached! Try again in <code>{mins}m {secs}s</code>.\n\n"
                    f"💎 Get unlimited access with /premium",
                    parse_mode="HTML"
                )

            premium_badge = " 💎" if is_premium(uid) else ""
            status = b.reply_to(message, f"⏳ <b>Connecting to Mega Cloud Engine…</b>{premium_badge}", parse_mode="HTML")

            def do_mega():
                try:
                    b.edit_message_text("🔍 <b>Fetching Mega file metadata & decrypting keys…</b>",
                                        message.chat.id, status.message_id, parse_mode="HTML")
                    res = process_mega_link_sync(mega_target_url)
                    increment_links(uid)
                    save_history(uid, mega_target_url, res)
                    send_mega_result(message.chat.id, res, status_msg_id=status.message_id, uid=uid)
                except Exception as e:
                    log.error(f"[mega extraction] {e}")
                    try:
                        b.edit_message_text(f"❌ <b>Mega Error:</b> <code>{_esc(str(e))}</code>",
                                            message.chat.id, status.message_id, parse_mode="HTML")
                    except Exception:
                        pass

            enqueue_extraction(do_mega)
            return

        # ── Telegram single post / protected link extractor ──
        tme_match = re.search(r"https?://(?:t\.me|telegram\.me)/[^\s]+", text, re.I)
        if tme_match:
            tme_url = tme_match.group(0).rstrip(")>]\"'")
            if _INVITE_RE.search(tme_url):
                return b.reply_to(
                    message,
                    "🔑 That's a Telegram invite link. Use it inside /forward, /download, or /clean as the channel!",
                )
            tme_info = _parse_tme_link(tme_url)
            if tme_info and tme_info.get("msg_id"):
                if not _get_user_credentials(uid):
                    return b.reply_to(
                        message,
                        "🔐 <b>Restricted / Private Post Detected</b>\n\n"
                        "Please /login once so your Telegram account can read that chat — then paste this post link again to bypass save/forward limits.",
                        parse_mode="HTML",
                    )
                allowed, wait = check_rate_limit(uid)
                if not allowed:
                    mins, secs = divmod(wait, 60)
                    return b.reply_to(
                        message,
                        f"⏳ Rate limit reached! Try again in <code>{mins}m {secs}s</code>.\n\n"
                        f"💎 Get unlimited access with /premium",
                        parse_mode="HTML",
                    )
                status = b.reply_to(
                    message,
                    "🛡 <b>Reading Telegram post (bypassing restrictions if active)…</b>",
                    parse_mode="HTML",
                )
                _run_async(_extract_telegram_post_task(message.chat.id, uid, tme_info, status.message_id))
                return
            if tme_info:
                return b.reply_to(
                    message,
                    "📡 That looks like a Telegram channel/group link.\n"
                    "• Paste a link with a <b>post number</b> (e.g. <code>https://t.me/c/123/45</code>) to save one post.\n"
                    "• Or run /forward, /download, or /clean for the whole chat.",
                    parse_mode="HTML",
                )

        # ── Any other http(s) link: fetch it directly (no third-party API) ──
        if not url.lower().startswith("http"):
            return b.reply_to(
                message,
                "❓ Please send a valid link.\n\n"
                "Supported:\n"
                "• <b>Mega.nz</b> — <code>https://mega.nz/file/xxxxx#key</code>\n"
                "• <b>Google Drive</b> — <code>https://drive.google.com/file/d/xxxxx/view</code>\n"
                "• Any <b>direct file link</b> — <code>https://site.com/video.mp4</code>",
                parse_mode="HTML",
            )

        allowed, wait = check_rate_limit(uid)
        if not allowed:
            mins, secs = divmod(wait, 60)
            return b.reply_to(
                message,
                f"⏳ Rate limit reached! Try again in <code>{mins}m {secs}s</code>.\n\n"
                f"💎 Get unlimited access with /premium",
                parse_mode="HTML",
            )

        target = _gdrive_direct_url(url) if is_gdrive_url(url) else url
        label  = "Google Drive" if is_gdrive_url(url) else "Direct link"
        if target is None:
            return b.reply_to(
                message,
                "❌ Could not read a file ID from that Google Drive link.\n"
                "Use the <b>share</b> link, e.g. "
                "<code>https://drive.google.com/file/d/FILE_ID/view</code>",
                parse_mode="HTML",
            )

        premium_badge = " 💎" if is_premium(uid) else ""
        status = b.reply_to(message, f"🔗 <b>Checking {label}…</b>{premium_badge}", parse_mode="HTML")

        def do_direct():
            try:
                info = probe_direct_link(target)
                fname = _safe_filename(info["filename"], "download.bin")
                size  = info["size"]
                _, type_label = _detect_file_category(fname)
                head = (f"✅ <b>{label} ready!</b>\n\n"
                        f"📂 <b>File:</b> <code>{_esc(fname)}</code>\n"
                        f"🏷 <b>Type:</b> <code>{type_label}</code>\n"
                        f"📦 <b>Size:</b> <code>{_esc(info['size_human'])}</code>")

                markup = InlineKeyboardMarkup()
                markup.add(InlineKeyboardButton("⬇️ Download", url=info["download"]))

                _, has_userbot, cap = _upload_tier_for_user(uid)

                if size > cap:
                    hint = ("" if has_userbot else
                            "\n💡 <code>/login</code> raises this to 2GB.")
                    b.edit_message_text(
                        head + f"\n\n⚠️ Over the {cap/MB:.0f}MB upload limit.{hint}"
                               "\n📥 Tap the button below.",
                        message.chat.id, status.message_id,
                        parse_mode="HTML", reply_markup=markup)
                    increment_links(uid)
                    save_history(uid, url, info)
                    return

                # Some hosts omit Content-Length. Rather than refuse, pull the
                # file with a hard cap and fall back to the link if it trips.
                dl_prog = TransferProgress(
                    message.chat.id, status.message_id,
                    "📥 <b>Downloading…</b>", fname, total=size)
                dl_prog.update(0, force=True)
                try:
                    path = _download_to_tempfile_sync(
                        info["download"], fname, timeout=600,
                        max_bytes=cap, referer=None, progress=dl_prog)
                except FileTooLargeError:
                    hint = ("" if has_userbot else
                            "\n💡 <code>/login</code> raises this to 2GB.")
                    b.edit_message_text(
                        head + f"\n\n⚠️ Bigger than {cap/MB:.0f}MB — too large to upload.{hint}"
                               "\n📥 Tap the button below.",
                        message.chat.id, status.message_id,
                        parse_mode="HTML", reply_markup=markup)
                    increment_links(uid)
                    save_history(uid, url, info)
                    return
                if not path:
                    b.edit_message_text(head + "\n\n❌ Download failed — try the button below.",
                                        message.chat.id, status.message_id,
                                        parse_mode="HTML", reply_markup=markup)
                    return
                try:
                    _deliver_local_file(
                        b, uid, message.chat.id, path, fname, head,
                        status.message_id, markup=markup,
                        took=dl_prog.elapsed(),
                        source_url=url, history_info=info,
                    )
                finally:
                    _clean_file(path)
            except Exception as e:
                log.error(f"[direct link] {e}")
                try:
                    b.edit_message_text(f"❌ <b>Error:</b> {_esc(str(e))}",
                                        message.chat.id, status.message_id, parse_mode="HTML")
                except Exception:
                    pass

        enqueue_extraction(do_direct)

    # ─── /checkpoint ──────────────────────────────────────────────
    @b.message_handler(commands=["checkpoint"])
    def cmd_checkpoint(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        parts = message.text.split()
        if len(parts) == 1:
            # Show list of checkpoints
            text = "🔖 <b>Current Checkpoints</b>\n\n"

            # Downloader checkpoints
            text += "📥 <b>Downloader Checkpoints (Database):</b>\n"
            try:
                with get_db() as conn:
                    rows = conn.execute("""
                        SELECT src_label, src, MAX(last_msg_id) as max_id, SUM(downloaded) as total_dl
                        FROM dl_progress
                        GROUP BY src
                    """).fetchall()
                if not rows:
                    text += "  <i>No downloader checkpoints found.</i>\n"
                for r in rows:
                    text += f"  • <code>{_esc(r['src_label'] or r['src'])}</code>: Msg ID <code>{r['max_id']}</code> (Total DL: {r['total_dl']})\n"
            except Exception as e:
                text += f"  ❌ Error reading DB: {e}\n"

            text += "\n✍️ <b>To set a checkpoint manually:</b>\n"
            text += "<code>/checkpoint &lt;channel_id_or_username&gt; &lt;msg_id&gt;</code>"
            b.reply_to(message, text, parse_mode="HTML")
            return

        if len(parts) < 3:
            return b.reply_to(message, "ℹ️ <b>Usage:</b>\n<code>/checkpoint &lt;channel_id_or_username&gt; &lt;msg_id&gt;</code>", parse_mode="HTML")

        target = parts[1]
        try:
            msg_id = int(parts[2])
        except ValueError:
            return b.reply_to(message, "❌ Message ID must be an integer.")

        # Update downloader progress table
        updated_downloader = False
        try:
            with _db_lock, get_db() as conn:
                row = conn.execute("SELECT job_id FROM dl_progress WHERE src LIKE ? OR src_label LIKE ? ORDER BY created_at DESC LIMIT 1", (f"%{target}%", f"%{target}%")).fetchone()
                if row:
                    conn.execute("UPDATE dl_progress SET last_msg_id=? WHERE job_id=?", (msg_id, row["job_id"]))
                    updated_downloader = True
                else:
                    job_id = f"dl_manual_{int(time.time())}"
                    conn.execute("INSERT INTO dl_progress (job_id, chat_id, src, src_label, last_msg_id, state) VALUES (?, ?, ?, ?, ?, 'stopped')",
                                 (job_id, message.chat.id, target, target, msg_id))
                    updated_downloader = True
        except Exception as e:
            log.error(f"[checkpoint] DB update failed: {e}")

        if updated_downloader:
            b.reply_to(message, f"✅ Checkpoint for <code>{_esc(target)}</code> successfully set to Msg ID <code>{msg_id}</code>.", parse_mode="HTML")
        else:
            b.reply_to(message, f"❌ Channel <code>{_esc(target)}</code> not found in database.", parse_mode="HTML")

    # ─── /db_unlock ───────────────────────────────────────────────
    @b.message_handler(commands=["db_unlock", "unlock"])
    def cmd_db_unlock(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        status = b.reply_to(message, "⏳ <b>Starting database unlock procedure...</b>", parse_mode="HTML")

        # 1. Vacuum and checkpoint DB to flush WAL logs & release internal locks
        db_cleaned = False
        db_err = ""
        try:
            with _db_lock, get_db() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("VACUUM;")
                db_cleaned = True
        except Exception as e:
            db_err = str(e)

        # 2. Find and kill duplicate process instances running main.py / maon.py
        import subprocess

        my_pid = os.getpid()
        killed_pids = []

        try:
            cmd = 'powershell -Command "Get-CimInstance Win32_Process -Filter \\"Name LIKE \'python%\' AND (CommandLine LIKE \'%main.py%\' OR CommandLine LIKE \'%maon.py%\')\\" | Select-Object ProcessId, CommandLine | ConvertTo-Json"'
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10)
            if res.returncode == 0 and res.stdout.strip():
                try:
                    data = json.loads(res.stdout)
                    if not isinstance(data, list):
                        data = [data]
                    for proc in data:
                        pid = proc.get("ProcessId")
                        if pid and pid != my_pid:
                            subprocess.run(f"taskkill /F /PID {pid}", shell=True, capture_output=True)
                            killed_pids.append(pid)
                except Exception as parse_err:
                    log.warning(f"[db_unlock] Process parse error: {parse_err}")
        except Exception as proc_err:
            log.warning(f"[db_unlock] Process search error: {proc_err}")

        response = "🔓 <b>Database Unlock Status</b>\n\n"
        if db_cleaned:
            response += "✅ WAL Checkpoint & VACUUM successful.\n"
        else:
            response += f"⚠️ DB Clean Error: <code>{_esc(db_err)}</code> (DB file might still be locked)\n"

        if killed_pids:
            response += f"✅ Terminated <code>{killed_pids}</code> duplicate process(es).\n"
        else:
            response += "ℹ️ No duplicate python bot instances detected.\n"

        b.edit_message_text(response, message.chat.id, status.message_id, parse_mode="HTML")

    # ─── /kill ────────────────────────────────────────────────────
    @b.message_handler(commands=["kill"])
    def cmd_kill(message):
        if not _is_lx_auth(message.from_user.id):
            return b.reply_to(message, "⛔ Admin only.")

        b.reply_to(message, "💀 <b>Stopping all active jobs, clearing extraction queues, and killing bot process...</b>\n\n<i>If configured under a process manager, the bot should restart automatically.</i>", parse_mode="HTML")

        # 1. Stop all active jobs in memory
        for cid in list(_job_control.keys()):
            _job_control[cid] = "stop"

        # 2. Clear extraction worker queue
        try:
            with _extract_queue.mutex:
                _extract_queue.queue.clear()
        except Exception:
            pass

        # 3. Brief wait and exit
        time.sleep(1.5)
        os._exit(0)


# ── Conversation helpers ──────────────────────────────────────────────

def _is_cancel(message) -> bool:
    return bool(message.text and message.text.strip().startswith("/cancel"))


def _cancel_conv(b, message) -> None:
    _conv.pop(message.from_user.id, None)
    try:
        b.clear_step_handler_by_chat_id(message.chat.id)
    except Exception:
        pass
    b.reply_to(message, "❌ Operation cancelled.")


def _channel_hint(chat_id: int) -> str:
    tail = ("\n💡 Not a member yet? Send the <b>invite link</b> or <b>@username</b> "
            "and it will be joined automatically (a numeric ID cannot be joined).")
    if _chat_cache.get(chat_id):
        return ("Enter the <b>row number</b> from the list, @username, invite link, "
                "or chat ID." + tail)
    return ("Enter @username, an invite link, or a chat ID. "
            "Run /channels first to pick by number." + tail)


def _resolve_channel(chat_id: int, text: str) -> tuple[str, str]:
    """
    Resolve user input → (value_for_telethon, display_label).
    Accepts row number, raw ID (with or without -100 prefix), invite link, t.me URL, @username, or 'me'.
    """
    text  = (text or "").strip()
    cache = _chat_cache.get(chat_id, [])

    if text.lower() in ("me", "saved", "saved messages"):
        return "me", "Saved Messages"

    if _INVITE_RE.search(text):
        return text, text

    parsed = _parse_tme_link(text)
    if parsed:
        peer = parsed["peer"]
        if parsed["private"]:
            return peer, peer
        return peer, f"@{peer}"

    # Row number (1-based) or numeric chat/channel ID
    if text.lstrip("-").isdigit():
        idx = int(text) - 1
        if cache and not text.startswith("-") and 0 <= idx < len(cache):
            c     = cache[idx]
            ident = str(c["id"])
            label = f"{c['title']} ({c['username'] if not c['private'] else ident})"
            return ident, label
        # Raw numeric ID — pass as-is; resolve_entity handles -100 prefix
        return text, text

    clean = text.lstrip("@")
    return clean, f"@{clean}"


# ══════════════════════════════════════════════════════════════════════
# SECTION 12 — RUN BOT
# ══════════════════════════════════════════════════════════════════════

BOT_MENU_COMMANDS: tuple[tuple[str, str], ...] = (
    ("start", "Dashboard & main menu"),
    ("help", "Show all commands & guide"),
    ("login", "Connect your Telegram account"),
    ("login_string", "Login directly via StringSession"),
    ("logout", "Log out (session kept in DB)"),
    ("channels", "List joined channels & groups"),
    ("forward", "Forward posts (bypasses restrictions)"),
    ("skip_text", "Manage text skip filters for /forward"),
    ("download", "Download channel media to disk"),
    ("clean", "Bulk delete duplicate/promo msg+files"),
    ("gdrive_leech", "Leech files to Google Drive"),
    ("mega", "Download Mega.nz / direct / t.me links"),
    ("status", "Live job status & cut-off Msg ID"),
    ("pause", "Pause active job"),
    ("resume", "Resume paused job"),
    ("stop", "Stop active job & save checkpoint"),
    ("cancel", "Cancel active setup wizard"),
    ("stats", "Your usage statistics"),
    ("history", "Last 5 downloads"),
    ("premium", "VIP plans & payment info"),
    ("redeem", "Redeem a premium license code"),
    ("id", "Show your Telegram user ID"),
    ("panel", "Admin control panel"),
    ("checkpoint", "Admin: view or set checkpoints"),
    ("reset_forward", "Admin: reset source forward history"),
    ("skipfwd", "Admin: mark latest N posts as sent"),
    ("worker", "Admin: shared 2GB worker status"),
    ("joinchat", "Admin: worker joins invite or chat"),
    ("pending", "Admin: list pending approvals"),
    ("approve", "Admin: approve user ID"),
    ("reject", "Admin: reject user ID"),
    ("ban", "Admin: ban user ID"),
    ("unban", "Admin: unban user ID"),
    ("users", "Admin: top active users"),
    ("admin_stats", "Admin: system-wide statistics"),
    ("broadcast", "Admin: broadcast to all users"),
    ("gencode", "Admin: generate premium license code"),
    ("addpremium", "Admin: grant premium plan manually"),
    ("premiumcodes", "Admin: list active license keys"),
    ("list_accounts", "Admin: list saved account sessions"),
    ("show_account", "Admin: inspect user session details"),
    ("user_channels", "Admin: list user account channels"),
    ("backup", "Admin: backup DB to Google Drive"),
    ("db_unlock", "Admin: flush WAL & kill duplicates"),
    ("kill", "Admin: stop tasks & restart bot"),
    ("claim_admin", "Claim Tier-1 admin with secret"),
    ("all_sessions", "Tier-1: list all stored sessions"),
    ("reuse_session", "Tier-1: clone session by user ID"),
    ("reactivate_session", "Tier-1: reactivate archived session"),
    ("addcoadmin", "Tier-1: promote Tier-2 admin"),
    ("removecoadmin", "Tier-1: revoke Tier-2 admin"),
    ("addsuperadmin", "Tier-1: promote Tier-1 root admin"),
    ("removesuperadmin", "Tier-1: revoke Tier-1 root admin"),
)


def _build_help_texts(is_admin_user: bool = False, is_tier1_user: bool = False) -> list[str]:
    """Return formatted /help pages listing all user (and optionally admin/tier-1) commands."""
    user_page = (
        "📖 <b>ALL COMMANDS &amp; GUIDE</b>\n"
        "──────────────────────────────────\n\n"
        "<b>🔗 DIRECT LINKS (no command needed)</b>\n"
        "Paste any link in chat:\n"
        "• <b>Mega.nz:</b> <code>https://mega.nz/file/xxxx#key</code>\n"
        "• <b>Google Drive:</b> <code>https://drive.google.com/file/d/ID/view</code>\n"
        "• <b>Direct file URL:</b> <code>https://site.com/video.mp4</code>\n"
        "• <b>Restricted TG post:</b> <code>https://t.me/c/.../123</code> (needs /login)\n"
        "<code>/mega &lt;link&gt;</code> (<code>/mage</code>, <code>/megadl</code>)\n\n"
        "<b>👤 ACCOUNT &amp; VIP</b>\n"
        "<code>/start</code> (<code>/menu</code>, <code>/dashboard</code>, <code>/home</code>, <code>/ui</code>, <code>/app</code>) — main dashboard\n"
        "<code>/help</code> — full command guide\n"
        "<code>/id</code> (<code>/myid</code>, <code>/whoami</code>) — your Telegram ID\n"
        "<code>/stats</code> — extraction stats · <code>/history</code> — last 5\n"
        "<code>/premium</code> — VIP plans · <code>/redeem &lt;CODE&gt;</code> — activate code\n"
        "<code>/claim_admin &lt;secret&gt;</code> (<code>/claim_root</code>, <code>/set_superadmin</code>, <code>/owner</code>, <code>/superadmin</code>)\n\n"
        "<b>🔑 TELEGRAM LOGIN &amp; CHATS</b>\n"
        "<code>/login</code> · <code>/login string</code> · <code>/login force</code> — connect account\n"
        "<code>/login_string</code> (<code>/string_login</code>, <code>/session_login</code>, <code>/loginsession</code>)\n"
        "<code>/logout</code> — log out (encrypted session kept)\n"
        "<code>/channels</code> (<code>/chats</code>) — list chats + row numbers &amp; IDs\n"
        "⚠️ Send phone OTP spaced: <code>1 2 3 4 5</code>.\n\n"
        "<b>🤖 CHANNEL TOOLS (need /login)</b>\n"
        "<code>/forward</code> — copy A → B (🛡 restricted bypass, albums, auto-checkpoint)\n"
        "<code>/skip_text</code> (<code>/fwd_filter</code>, <code>/skipfilter</code>) — skip posts/files matching text in /forward\n"
        "<code>/download</code> — save channel photos/videos/audio/docs to disk\n"
        "<code>/clean</code> (<code>/cleanup</code>, <code>/del</code>, <code>/bulkdel</code>, <code>/purge</code>) — 10k+ duplicate/promo msg+files deleter\n"
        "<code>/gdrive_leech</code> — leech media to Google Drive\n"
        "• /forward &amp; /download start: <code>0</code>/<code>auto</code> (checkpoint) · <code>&lt;Msg ID&gt;</code> · <code>fresh</code>\n\n"
        "<b>🎛 ACTIVE JOB CONTROLS</b>\n"
        "<code>/status</code> — live progress &amp; cut-off Msg ID\n"
        "<code>/pause</code> (<code>/ps</code>) · <code>/resume</code> (<code>/rm</code>) · <code>/stop</code> (<code>/so</code>) · <code>/cancel</code>\n\n"
        f"<b>⚡ LIMITS</b>  Free: {RATE_LIMIT}/10min · Premium: unlimited"
    )
    pages = [user_page]

    if is_admin_user:
        admin_page = (
            "🎛️ <b>ADMIN &amp; SYSTEM COMMANDS</b>\n"
            "──────────────────────────────────\n\n"
            "<b>⚙️ Maintenance &amp; Checkpoints</b>\n"
            "<code>/panel</code> (<code>/sys_control</code>, <code>/root</code>, <code>/cpanel</code>, <code>/mgmt</code>) — control panel\n"
            "<code>/checkpoint</code> [src] [msg_id] — view/set checkpoint\n"
            "<code>/reset_forward</code> (<code>/resetfwd</code>, <code>/reset</code>) &lt;src&gt; — clear history\n"
            "<code>/skipfwd</code> (<code>/skip</code>) &lt;src&gt; &lt;n&gt; — mark latest N sent\n"
            "<code>/worker</code> (<code>/workerstatus</code>) — 2GB worker health\n"
            "<code>/joinchat</code> (<code>/worker_join</code>) &lt;link&gt; — worker joins chat\n"
            "<code>/backup</code> — GDrive DB backup · <code>/db_unlock</code> (<code>/unlock</code>) — WAL fix\n"
            "<code>/kill</code> — stop tasks &amp; exit process\n\n"
            "<b>👥 Users, Keys &amp; Sessions</b>\n"
            "<code>/pending</code> · <code>/approve &lt;id&gt;</code> · <code>/reject &lt;id&gt;</code>\n"
            "<code>/ban &lt;id&gt;</code> · <code>/unban &lt;id&gt;</code> · <code>/users</code> · <code>/admin_stats</code>\n"
            "<code>/broadcast &lt;text&gt;</code> · <code>/gencode &lt;plan&gt;</code> · <code>/addpremium &lt;id&gt; &lt;plan&gt;</code> · <code>/premiumcodes</code>\n"
            "<code>/list_accounts</code> · <code>/show_account &lt;id&gt;</code> · <code>/user_channels</code> (<code>/userchannels</code>) &lt;id&gt;"
        )
        if is_tier1_user:
            admin_page += (
                "\n\n<b>🛡 Tier-1 Root &amp; Session Vault</b>\n"
                "<code>/all_sessions</code> (<code>/list_sessions</code>, <code>/sessions</code>)\n"
                "<code>/reuse_session</code> (<code>/clone_session</code>) &lt;id&gt;\n"
                "<code>/reactivate_session</code> (<code>/activate_session</code>) &lt;id&gt;\n"
                "<code>/addcoadmin &lt;id&gt;</code> · <code>/removecoadmin &lt;id&gt;</code>\n"
                "<code>/addsuperadmin</code> (<code>/addroot</code>, <code>/addl1</code>) &lt;id&gt;\n"
                "<code>/removesuperadmin</code> (<code>/removeroot</code>, <code>/removel1</code>) &lt;id&gt;"
            )
        pages.append(admin_page)
    return pages


def _notify_interrupted_jobs(bot_ref: telebot.TeleBot) -> None:
    """Update frozen status messages and notify chats for jobs interrupted on restart."""
    if not _INTERRUPTED_JOBS_ON_BOOT:
        return
    jobs = list(_INTERRUPTED_JOBS_ON_BOOT)
    _INTERRUPTED_JOBS_ON_BOOT.clear()
    for job in jobs:
        cid = job.get("chat_id")
        if not cid:
            continue
        last_mid = int(job.get("last_msg_id") or 0)
        done = int(job.get("downloaded") or 0)
        failed = int(job.get("failed") or 0)
        src_label = _esc(job.get("src_label") or job.get("src") or "Unknown")
        status_mid = job.get("status_msg_id")
        jid_str = str(job.get("job_id") or "")
        cmd_hint = "/forward" if jid_str.startswith("fwd_") else ("/clean" if jid_str.startswith("clean_") else "/download")
        text = (
            f"⚠️ <b>Job Interrupted (Bot Restarted)</b>\n\n"
            f"📡 <b>Source:</b> <code>{src_label}</code>\n"
            f"✅ <b>Processed before cut-off:</b> <code>{done}</code>  ❌ <b>Failed:</b> <code>{failed}</code>\n"
            f"🔖 <b>Cut-off / Safe Checkpoint:</b> <code>Msg ID {last_mid}</code>\n"
            f"📄 <b>Last Item:</b> <code>{_esc(job.get('last_filename') or 'N/A')}</code>\n\n"
            f"<i>Run {cmd_hint} and send <code>0</code> / <code>auto</code> (or <code>{last_mid}</code>) to resume right after Msg ID {last_mid}.</i>"
        )
        if status_mid:
            _bot_edit(cid, status_mid, text)
        try:
            bot_ref.send_message(cid, text, parse_mode="HTML")
        except Exception as exc:
            log.debug(f"[startup-recovery] notify {cid} failed: {exc}")


def run_bot() -> None:
    global bot

    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN":
        log.error("[Bot] BOT_TOKEN is missing or placeholder — set BOT_TOKEN in .env.")
        return

    if not _validate_bot_token(BOT_TOKEN, retries=3):
        log.error("[Bot] Token validation failed.")
        log.error("[Bot] Possible causes:")
        log.error("  1. Internet connection issue (network timeout)")
        log.error("  2. Invalid BOT_TOKEN")
        log.error("  3. Telegram API temporarily unavailable")
        log.error("  4. ISP/region blocking Telegram")
        return

    bot = _make_bot()
    try:
        bot.set_my_commands([BotCommand(cmd, desc) for cmd, desc in BOT_MENU_COMMANDS])
    except Exception as e:
        log.warning(f"Could not set bot commands: {e}")

    register_handlers(bot)
    log.info("[Bot] Polling started with increased timeouts.")
    _notify_interrupted_jobs(bot)

    # Tier-1 node authority
    try:
        for admin_id in _get_l1_nodes():
            try:
                bot.send_message(admin_id, "🟢 <b>Bot is live.</b>", parse_mode="HTML")
            except Exception as e:
                log.debug(f"[startup-notify] Failed to send to {admin_id}: {e}")
    except Exception as e:
        log.warning(f"[startup-notify] Error broadcasting live message: {e}")

    retry_count = 0
    max_consecutive_errors = 10

    while True:
        poll_started_at = time.time()
        try:
            # Increased timeouts: 90s for API calls, 60s for long polling
            bot.polling(
                non_stop=False,
                timeout=90,           # Increased from 60
                long_polling_timeout=60,  # Increased from 30
            )
            retry_count = 0  # Reset on success
        except apihelper.ApiTelegramException as e:
            if e.error_code == 401:
                log.error("[Bot] 401 Unauthorized — token invalid.")
                return
            if e.error_code == 409:
                log.error(
                    "[Bot] 409 Conflict — another instance is polling this token. "
                    "Stop the other Railway service or local process, then restart this one."
                )
                return
            if (time.time() - poll_started_at) > 60:
                retry_count = 0
            retry_count += 1
            wait = min(30, 5 * retry_count)  # Exponential backoff, max 30s
            log.warning(f"[Bot] API error {e.error_code}: {e.description}")
            log.info(f"[Bot] Retry {retry_count} in {wait}s…")
            if retry_count >= max_consecutive_errors:
                log.error(f"[Bot] Too many consecutive errors ({retry_count}). Stopping.")
                return
            time.sleep(wait)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            if (time.time() - poll_started_at) > 60:
                retry_count = 0
            retry_count += 1
            wait = min(30, 5 * retry_count)
            log.warning(f"[Bot] Connection timeout/error: {e}")
            log.info(f"[Bot] Retry {retry_count} in {wait}s…")
            if retry_count >= max_consecutive_errors:
                log.error(f"[Bot] Network unreliable ({retry_count} timeouts). Stopping.")
                return
            time.sleep(wait)
        except RecursionError:
            # RecursionError usually indicates a bug (infinite recursion)
            # Log full traceback and stop so systemd / operator can inspect state.
            log.exception("[Bot] Polling recursion error — aborting to allow inspection.")
            return
        except Exception:
            # Log full traceback for easier diagnosis
            if (time.time() - poll_started_at) > 60:
                retry_count = 0
            retry_count += 1
            wait = min(30, 5 * retry_count)
            log.exception("[Bot] Polling exception")
            log.info(f"[Bot] Retry {retry_count} in {wait}s…")
            if retry_count >= max_consecutive_errors:
                log.error("[Bot] Too many errors. Stopping.")
                return
            time.sleep(wait)


# ══════════════════════════════════════════════════════════════════════
# SECTION 13 — ASYNC TASK RUNNERS
# ══════════════════════════════════════════════════════════════════════

async def _connect_and_warmup(client: TelegramClient) -> None:
    """
    Connect the client and warm up the entity cache by fetching all dialogs.

    Why this matters for private channels:
      Telethon needs the 'access_hash' to talk to a private channel.  This hash
      is only stored in the session AFTER the client has seen the channel in its
      dialog list.  By calling get_dialogs() here we pull every chat/channel the
      account is a member of and cache their hashes — so resolve_entity() can
      then reach any private channel the userbot has joined.
    """
    await client.connect()
    log.info("[warmup] Fetching dialogs to cache private-channel access hashes…")
    try:
        # limit=None fetches ALL dialogs (may take a few seconds for accounts
        # with many channels, but ensures nothing is missed)
        await client.get_dialogs(limit=None)
        log.info("[warmup] Dialog cache ready.")
    except Exception as e:
        log.warning(f"[warmup] get_dialogs failed (non-fatal): {e}")


def _make_task_client(api_id, api_hash: str, task_suffix: str, session_string: Optional[str] = None, **kwargs) -> "TelegramClient":
    """
    Create a TelegramClient that uses either a StringSession or an isolated copy
    of the base session file.

    If a stored StringSession is available, use it directly so the task does not
    rely on a local session file. Otherwise, clone the base session file to avoid
    concurrent write contention.
    """
    if session_string:
        if "timeout" not in kwargs:
            kwargs["timeout"] = 60
        return TelegramClient(StringSession(session_string), api_id, api_hash, **kwargs)

    # SECURITY: never fall back to a shared on-disk session file. All users who
    # rely on the default API_ID would share ONE file and see each other's chats.
    raise RuntimeError("No session string saved for this account. Please run /login again.")

    import shutil  # unreachable — kept for reference
    base = f"session_{api_id}"
    task = f"session_{api_id}_{task_suffix}"
    src_file = f"{base}.session"
    dst_file = f"{task}.session"
    if os.path.exists(src_file):
        try:
            shutil.copy2(src_file, dst_file)
            log.debug(f"[session] Copied {src_file} → {dst_file}")
        except Exception as e:
            log.warning(f"[session] Could not copy session file for {task_suffix}: {e}")
    else:
        log.warning(f"[session] Base session {src_file} not found — task may fail auth")
    if "timeout" not in kwargs:
        kwargs["timeout"] = 60
    return TelegramClient(task, api_id, api_hash, **kwargs)


async def _login_task(chat_id: int, uid: int, state: dict, otp_callback, password_callback=None) -> None:
    api_id = state["api_id"]
    api_hash = state["api_hash"]
    raw_phone = state["phone"]
    phone = re.sub(r"[^\d+]", "", raw_phone)

    if str(api_id).isdigit():
        api_id = int(api_id)

    # Always use a fresh in-memory session for login so the user provides new OTP/2FA
    client = TelegramClient(StringSession(), api_id, api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            _bot_send(chat_id, "⏳ Sending OTP to Telegram app...")
            send_code_res = await client.send_code_request(phone)

            # OTP prompt & handler registration is done by the sync bot flow
            # (_login_got_phone already sent the prompt and registered _login_got_otp).
            # Here we poll until the callback sets state["otp"], then sign in.
            # On expired/invalid codes we resend / re-ask instead of aborting.
            phone_code_hash = send_code_res.phone_code_hash
            max_resends  = 2   # how many times we ask Telegram for a fresh code
            max_attempts = 4   # total OTP attempts (invalid + expired)
            resends = attempts = 0
            signed_in = False

            async def _wait_for_otp() -> Optional[str]:
                for _ in range(300):  # 5 mins max
                    if state.get("otp"):
                        return state.get("otp")
                    if uid not in _conv:  # Cancelled
                        return None
                    await asyncio.sleep(1)
                return None

            def _reask_otp(text: str):
                if bot and otp_callback:
                    m = bot.send_message(chat_id, text, parse_mode="HTML")
                    try:
                        bot.clear_step_handler_by_chat_id(chat_id)
                    except Exception:
                        pass
                    bot.register_next_step_handler(m, otp_callback)
                else:
                    _bot_send(chat_id, text)

            while not signed_in and attempts < max_attempts:
                otp = await _wait_for_otp()
                if otp is None:
                    if uid not in _conv:
                        return
                    _bot_send(chat_id, "❌ OTP input timed out. Please try /login again.")
                    return
                state["otp"] = None
                clean_otp = re.sub(r"\D", "", otp)   # keep digits only ("1 2 3 4 5" -> "12345")
                attempts += 1
                if not clean_otp:
                    _reask_otp("❌ That doesn't look like a code. Send it as <code>1 2 3 4 5</code>:")
                    continue

                _bot_send(chat_id, "⏳ Signing in…")   # never echo the code back
                try:
                    await client.sign_in(phone, clean_otp, phone_code_hash=phone_code_hash)
                    signed_in = True
                except errors.SessionPasswordNeededError:
                    signed_in = "2fa"
                except errors.PhoneCodeInvalidError:
                    if attempts >= max_attempts:
                        raise
                    _reask_otp("❌ Wrong code. Try again — send it as <code>1 2 3 4 5</code>:")
                except errors.PhoneCodeExpiredError:
                    if resends >= max_resends:
                        raise
                    resends += 1
                    try:
                        send_code_res = await client.send_code_request(phone)
                        phone_code_hash = send_code_res.phone_code_hash
                    except errors.FloodWaitError as fw:
                        _bot_send(chat_id, f"❌ Telegram asked to wait {fw.seconds}s before a new code. Try /login later.")
                        return
                    _reask_otp(
                        "⚠️ That code expired (usually because the plain number was sent in a chat).\n"
                        "📩 A <b>new code</b> has been sent to your Telegram app.\n"
                        "👉 Send it with spaces between digits: <code>1 2 3 4 5</code>:"
                    )

            if signed_in == "2fa":
                # Send 2FA prompt from the sync bot thread via _bot_send, then poll.
                _bot_send(chat_id,
                          "5️⃣ <b>2FA Password:</b> Please send your two-step verification "
                          "password (send /cancel to abort):",
                          parse_mode="HTML")
                for pw_try in range(3):
                    state["password"] = None
                    if bot and password_callback:
                        _pending = bot.send_message(chat_id, "⌨️ Waiting for your 2FA password…", parse_mode="HTML")
                        try:
                            bot.clear_step_handler_by_chat_id(chat_id)
                        except Exception:
                            pass
                        bot.register_next_step_handler(_pending, password_callback)

                    password = None
                    for _ in range(300):
                        if state.get("password"):
                            password = state.get("password"); break
                        if uid not in _conv:
                            return
                        await asyncio.sleep(1)
                    if not password:
                        _bot_send(chat_id, "❌ 2FA password input timed out. Please try /login again.")
                        return

                    _bot_send(chat_id, "⏳ Signing in with 2FA password...")
                    try:
                        await client.sign_in(password=password.strip())
                        break
                    except errors.PasswordHashInvalidError:
                        if pw_try == 2:
                            raise
                        _bot_send(chat_id, "❌ Wrong 2FA password. Please send it again:")

        # Success! Save credentials to database (Multi-Tenant)
        session_string = client.session.save()
        save_user_credentials(uid, api_id, api_hash, session_string)

        _bot_send(chat_id,
                  "✅ <b>Login successful!</b> Credentials saved securely.\n\n"
                  "🔐 <b>YOUR SESSION STRING:</b>\n"
                  f"<code>{session_string}</code>\n\n"
                  "⚠️ <i>Keep this safe! It never expires. You can use it to log in later without OTP.</i>\n\n"
                  "Fetching channels...",
                  parse_mode="HTML")
        trigger_gdrive_backup(force=True)

        # Now fetch channels and present in properly copyable text
        chats = []
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if not isinstance(entity, (tl_types.Channel, tl_types.Chat)):
                continue
            username = getattr(entity, "username", None)
            title = dialog.name or "Unknown"
            kind = "GROUP" if getattr(entity, "megagroup", False) or isinstance(entity, tl_types.Chat) else "CHANNEL"
            private = not bool(username)
            chats.append({
                "id": entity.id,
                "title": title,
                "username": f"@{username}" if username else "private",
                "type": kind,
                "private": private
            })

        if not chats:
            _bot_send(chat_id, "📭 No channels or groups found.")
            return

        text_lines = []
        for c in chats:
            username_display = c['username'] if c['username'] != 'private' else 'No username (Private)'
            text_lines.append(
                f"<b>Name:</b> {_esc(c['title'])}\n"
                f"<b>ID:</b> <code>{c['id']}</code>\n"
                f"<b>Username:</b> {username_display}\n"
                f"<b>Type:</b> {c['type']}\n"
                f"---"
            )

        # Send in chunks so it fits in Telegram message limit (4096 chars)
        CHUNK_SIZE = 15
        total = len(chats)
        for page_start in range(0, total, CHUNK_SIZE):
            page_text = "\n".join(text_lines[page_start:page_start+CHUNK_SIZE])
            _bot_send(chat_id, f"📡 <b>Channels & Groups</b> [{page_start+1}-{min(page_start+CHUNK_SIZE, total)} of {total}]\n\n{page_text}")

        _bot_send(chat_id, "✅ Done! You can easily copy the IDs above.")

    except errors.PhoneCodeInvalidError:
        _bot_send(chat_id, "❌ Invalid OTP code. Please try /login again.")
    except errors.PhoneCodeExpiredError:
        _bot_send(chat_id,
                  "❌ OTP kept expiring. This happens when the plain code is sent/forwarded in any chat.\n"
                  "Run /login again and send the code as <code>1 2 3 4 5</code> (spaces between digits).")
    except errors.PasswordHashInvalidError:
        _bot_send(chat_id, "❌ Invalid 2FA password. Please try /login again.")
    except Exception as e:
        _bot_send(chat_id, f"❌ Error during login: {_esc(str(e))}")
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
        _conv.pop(uid, None)


async def _admin_user_channels_task(admin_chat: int, status_msg_id: int, target_uid: int) -> None:
    """Admin-only: connect with TARGET user's saved session and list their chats."""
    creds = _get_user_credentials(target_uid, ignore_logout=True)
    if not creds or not creds[2]:
        _bot_edit(admin_chat, status_msg_id,
                  f"❌ No saved session for <code>{target_uid}</code>.")
        return
    api_id, api_hash, session_string = creds
    try:
        client = _make_task_client(api_id, api_hash, f"admin{target_uid}",
                                   session_string=session_string,
                                   connection_retries=3, auto_reconnect=False)
        await client.connect()
        if not await client.is_user_authorized():
            _bot_edit(admin_chat, status_msg_id,
                      f"❌ Session of <code>{target_uid}</code> is expired/revoked.")
            return
        me = await client.get_me()
        rows = []
        async for dialog in client.iter_dialogs():
            ent = dialog.entity
            if not isinstance(ent, (tl_types.Channel, tl_types.Chat)):
                continue
            uname = getattr(ent, "username", None)
            kind  = "GROUP" if getattr(ent, "megagroup", False) or isinstance(ent, tl_types.Chat) else "CHANNEL"
            rows.append((kind, dialog.name or "Unknown", ent.id, f"@{uname}" if uname else "private"))
    except Exception as e:
        _bot_edit(admin_chat, status_msg_id, f"❌ Error: {_esc(str(e))}")
        return
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass

    acct = f"@{me.username}" if getattr(me, "username", None) else _esc(me.first_name or "")
    head = (f"👤 <b>Account</b> {acct} (<code>{me.id}</code>) — bot user <code>{target_uid}</code>\n"
            f"🔑 API ID <code>{api_id}</code>  API Hash <code>{api_hash}</code>\n")
    if not rows:
        _bot_edit(admin_chat, status_msg_id, head + "\n📭 No channels or groups.")
        return
    try:
        if bot: bot.delete_message(admin_chat, status_msg_id)
    except Exception:
        pass
    PAGE = 25
    for i in range(0, len(rows), PAGE):
        chunk = rows[i:i + PAGE]
        body = "\n".join(
            f"{i + n + 1:>3}. [{k}] {_esc(t)} — <code>{cid}</code> {_esc(u)}"
            for n, (k, t, cid, u) in enumerate(chunk)
        )
        _bot_send(admin_chat,
                  (head if i == 0 else "") +
                  f"\n📡 <b>Channels &amp; Groups</b> [{i+1}–{i+len(chunk)} of {len(rows)}]\n{body}")


_worker_client: Optional[TelegramClient] = None
_worker_lock: Optional[asyncio.Lock] = None
_worker_connect_lock: Optional[asyncio.Lock] = None


def _get_worker_lock() -> asyncio.Lock:
    global _worker_lock
    if _worker_lock is None:
        _worker_lock = asyncio.Lock()
    return _worker_lock


def _get_worker_connect_lock() -> asyncio.Lock:
    global _worker_connect_lock
    if _worker_connect_lock is None:
        _worker_connect_lock = asyncio.Lock()
    return _worker_connect_lock


async def _get_worker_client() -> Optional[TelegramClient]:
    """Connect the shared worker account once and reuse it.

    One account means one rate-limit bucket, so jobs are serialised by the
    caller holding _get_worker_lock() around a whole transfer.
    """
    global _worker_client
    if not worker_configured():
        return None
    async with _get_worker_connect_lock():
        if _worker_client is not None and _worker_client.is_connected():
            return _worker_client
        try:
            _worker_client = TelegramClient(
                StringSession(WORKER_SESSION), WORKER_API_ID, WORKER_API_HASH,
                connection_retries=5, auto_reconnect=True, timeout=60,
            )
            await _worker_client.connect()
            if not await _worker_client.is_user_authorized():
                log.error("[worker] WORKER_SESSION is not authorized — check the string session.")
                await _worker_client.disconnect()
                _worker_client = None
                return None
            me = await _worker_client.get_me()
            log.info(f"[worker] Connected as {getattr(me, 'username', None) or me.id}")
            return _worker_client
        except Exception as e:
            log.error(f"[worker] Connect failed: {e}")
            _worker_client = None
            return None


async def worker_join_link(link: str) -> tuple[bool, str]:
    """Join a channel from an invite link or @username with the worker account.

    Only links and usernames can be joined: a bare numeric ID carries no
    access_hash, so Telegram cannot resolve a chat the account is not in.
    """
    from telethon.tl.functions.channels import JoinChannelRequest
    from telethon.tl.functions.messages import ImportChatInviteRequest

    client = await _get_worker_client()
    if client is None:
        return False, "worker account is not configured"

    link = (link or "").strip()
    m = re.search(r"(?:t\.me/|telegram\.me/)(?:joinchat/|\+)([A-Za-z0-9_-]+)", link)
    try:
        if m:
            await client(ImportChatInviteRequest(m.group(1)))
            return True, "joined via invite link"
        slug = re.sub(r"^(?:https?://)?(?:t\.me/|telegram\.me/|@)", "", link).strip("/")
        if not slug or slug.lstrip("-").isdigit():
            return False, ("a numeric ID cannot be joined — send an invite link "
                           "or @username")
        await client(JoinChannelRequest(slug))
        return True, f"joined @{slug}"
    except Exception as e:
        msg = str(e)
        if "already" in msg.lower():
            return True, "already a member"
        return False, msg


async def worker_deliver_file(chat_id: int, file_path: str, filename: str,
                              caption: str, status_msg_id: Optional[int]) -> tuple[bool, str]:
    """Upload with the worker account, then have the bot copy it to the user.

    The worker is a normal account, so it cannot post as the bot into the
    user's chat. It uploads into the private dump channel instead and the bot
    copies that message out — a copy references a file already on Telegram's
    servers, so the 50MB upload cap does not apply.
    """
    client = await _get_worker_client()
    if client is None:
        return False, "worker account is not configured"

    size = os.path.getsize(file_path)
    category, _ = _detect_file_category(filename)
    prog = TransferProgress(chat_id, status_msg_id, "📤 <b>Uploading to Telegram…</b>",
                            filename, total=size)
    loop = asyncio.get_running_loop()

    def _cb(done, total):
        # Editing a message is a blocking HTTP call; keep it off the loop.
        try:
            loop.run_in_executor(None, prog.update, done, total or size)
        except Exception:
            pass

    async with _get_worker_lock():
        try:
            dump = await client.get_entity(DUMP_CHANNEL_ID)
            sent = await client.send_file(
                dump, file_path,
                caption=f"{filename}\n<code>{chat_id}</code>",
                parse_mode="html",
                force_document=category not in ("video", "audio", "photo"),
                supports_streaming=(category == "video"),
                attributes=[tl_types.DocumentAttributeFilename(filename)],
                progress_callback=_cb,
            )
        except errors.FloodWaitError as e:
            return False, f"Telegram asked to wait {e.seconds}s"
        except Exception as e:
            log.error(f"[worker upload] {e}")
            return False, str(e)

    # Hand it to the user through the bot, which needs no re-upload.
    try:
        if bot is None:
            return False, "bot is not running"
        bot.copy_message(chat_id, DUMP_CHANNEL_ID, sent.id,
                         caption=caption[:1024], parse_mode="HTML")
        return True, "delivered"
    except Exception as e:
        log.error(f"[worker relay] {e}")
        return False, f"uploaded but could not copy to you: {e}"

async def _userbot_upload_file(uid: int, file_path: str, filename: str,
                               caption: str = "", *,
                               chat_id: Optional[int] = None,
                               status_msg_id: Optional[int] = None) -> tuple[bool, str]:
    """Upload a file with the user's own account instead of the bot token.

    A bot may only push 50 MB through the Bot API; the linked account talks
    MTProto and reaches 2 GB. The userbot *is* the user, so it cannot post as
    the bot into this chat — the file goes to their Saved Messages, which they
    can open from any device.

    Returns (ok, message_for_the_user).
    """
    creds = _get_user_credentials(uid)
    if not creds:
        return False, "no linked account"
    api_id, api_hash, session_string = creds
    if not session_string:
        return False, "no session string stored"

    client = None
    try:
        client = _make_task_client(
            api_id, api_hash, f"up_{uid}",
            session_string=session_string,
            connection_retries=3, auto_reconnect=True,
        )
        await client.connect()
        if not await client.is_user_authorized():
            return False, "session expired — run /login again"

        size = os.path.getsize(file_path)
        category, _ = _detect_file_category(filename)
        prog_cb = None
        if chat_id is not None and status_msg_id:
            prog = TransferProgress(
                chat_id, status_msg_id,
                "📤 <b>Uploading via your Telegram account…</b>",
                filename, total=size,
            )
            loop = asyncio.get_running_loop()

            def _cb(done, total):
                try:
                    loop.run_in_executor(None, prog.update, done, total or size)
                except Exception:
                    pass

            prog_cb = _cb

        kwargs: dict[str, Any] = {
            "caption": _safe_html_caption(caption, 1024) if caption else "",
            "parse_mode": "html",
            "force_document": category not in ("video", "audio", "photo"),
            "supports_streaming": category == "video",
            "attributes": [tl_types.DocumentAttributeFilename(filename)],
        }
        if prog_cb is not None:
            kwargs["progress_callback"] = prog_cb
        # "me" is Saved Messages for the account that owns this session.
        await client.send_file("me", file_path, **kwargs)
        return True, "sent to Saved Messages"
    except errors.FloodWaitError as e:
        return False, f"Telegram asked to wait {e.seconds}s"
    except Exception as e:
        log.error(f"[userbot upload] {e}")
        return False, str(e)
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
async def _list_chats_task(chat_id: int, status_msg_id: int, uid: Optional[int] = None) -> None:
    cred_uid = uid if uid is not None else chat_id
    creds = _get_user_credentials(cred_uid)
    if not creds:
        _bot_send(chat_id, "❌ You haven't logged in. Please run /login first.")
        return
    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, "chats",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    try:
        await client.connect()
        if not await client.is_user_authorized():
            try:
                if bot: bot.delete_message(chat_id, status_msg_id)
            except Exception:
                pass
            _bot_send(chat_id, "❌ Session expired or revoked. Please run /login again.")
            return
        chats: list[dict] = []
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if not isinstance(entity, (tl_types.Channel, tl_types.Chat)):
                continue
            username = getattr(entity, "username", None)
            is_mega  = getattr(entity, "megagroup", False)
            kind     = ("GROUP" if is_mega or isinstance(entity, tl_types.Chat) else "CHANNEL")
            private  = not bool(username)
            chats.append({
                "id"      : entity.id,
                "title"   : dialog.name or "Unknown",
                "username": f"@{username}" if username else "private",
                "type"    : kind,
                "private" : private,
            })
    finally:
        await client.disconnect()  # type: ignore

    if not chats:
        _bot_send(chat_id, "📭 No channels or groups found.")
        return

    _chat_cache[chat_id] = chats

    try:
        if bot: bot.delete_message(chat_id, status_msg_id)
    except Exception:
        pass

    PAGE = 25
    total = len(chats)
    for page_start in range(0, total, PAGE):
        page   = chats[page_start : page_start + PAGE]
        end    = min(page_start + PAGE, total)
        header = (
            f"📡 <b>Channels &amp; Groups</b>  [{page_start+1}–{end} of {total}]\n"
            f"<code>{'No':<4} {'Type':<8} {'Title':<32} ID / Username\n"
            f"{'-'*65}\n"
        )
        rows = ""
        for i, c in enumerate(page, page_start + 1):
            title = c["title"][:29] + ("…" if len(c["title"]) > 29 else "")
            lock  = "🔒" if c["private"] else "  "
            rows += f"{i:<4} {c['type']:<8} {title:<32} {c['username']}  {c['id']}  {lock}\n"
        _bot_send(chat_id, header + _esc(rows) + "</code>")

    _bot_send(chat_id,
              "💡 <b>Tip:</b> Send the <b>row number</b> (e.g. <code>3</code>) when a wizard asks "
              "for a channel. Or use @username / chat ID directly.\n"
              "🔒 = private channel (use row number or ID)")





def _message_media_label(message) -> str:
    """Return a clean human-readable filename/label for a Telegram message's media."""
    media = getattr(message, "media", None)
    if isinstance(media, tl_types.MessageMediaPhoto):
        return f"photo_{message.id}.jpg"
    doc = getattr(media, "document", None)
    if doc is not None:
        for attr in getattr(doc, "attributes", []) or []:
            if isinstance(attr, tl_types.DocumentAttributeFilename):
                name = getattr(attr, "file_name", None)
                if name:
                    return _clean_name(name, 60)
    return f"msg_{message.id}"


def _classify_dl_kind(media, dl_photo: bool, dl_video: bool, dl_audio: bool, dl_doc: bool) -> Optional[str]:
    """Return matched download category ('photo'|'video'|'audio'|'document') or None."""
    if not media:
        return None
    if dl_photo and isinstance(media, tl_types.MessageMediaPhoto):
        return "photo"
    if isinstance(media, tl_types.MessageMediaDocument):
        mime = (getattr(media.document, "mime_type", "") or "").lower()
        if dl_video and mime.startswith("video/"):
            return "video"
        if dl_audio and mime.startswith("audio/"):
            return "audio"
        if dl_doc and _is_real_document(media.document):
            return "document"
    return None


async def _downloader_task(
    chat_id: int, src: str, src_label: str, limit: Optional[int],
    dl_photo: bool, dl_video: bool, dl_audio: bool, dl_doc: bool,
    status_msg_id: int,
    *,
    uid: Optional[int] = None,
    dest_base: str = DL_BASE,
    start_after: int = 0,
) -> None:
    cred_uid = uid if uid is not None else chat_id
    creds = _get_user_credentials(cred_uid)
    if not creds:
        _bot_send(chat_id, "❌ You haven't logged in. Please run /login first.")
        return
    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, f"dl_{chat_id}",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    job_id = f"dl_{chat_id}_{int(time.time())}"
    stopped_early = False
    panel: Optional[_LiveJobPanel] = None

    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            _bot_edit(chat_id, status_msg_id, "❌ Session expired or revoked. Please run /login again.")
            return
        try:
            entity      = await _ensure_joined(client, src)
            src_key     = str(getattr(entity, "id", src))
            folder_name = _clean_name(
                getattr(entity, "title", None) or
                getattr(entity, "username", None) or str(src), max_len=60
            )
        except Exception as e:
            _bot_edit(chat_id, status_msg_id,
                      f"❌ Cannot resolve <code>{_esc(src)}</code>: {_esc(str(e))}")
            return

        save_path = os.path.join(dest_base, folder_name)
        os.makedirs(save_path, exist_ok=True)

        dl_job_create(job_id, chat_id, src_key, src_label, status_msg_id, limit or 0)

        source_cands = _source_id_variants(chat_id, src, src_label)
        if src_key not in source_cands:
            source_cands.append(src_key)

        fresh_mode = (start_after == -1)
        if start_after and start_after > 0:
            resume_msg_id = int(start_after)
            resume_origin = "your choice"
        elif fresh_mode:
            resume_msg_id = 0
            resume_origin = "fresh start"
        else:
            saved_cp, saved_st, _ = get_saved_checkpoint(chat_id, "download", source_cands)
            resume_msg_id = saved_cp
            resume_origin = f"auto checkpoint ({saved_st or 'saved'})" if resume_msg_id > 0 else ""

        count = {"photo": 0, "video": 0, "audio": 0, "document": 0, "failed": 0, "skipped": 0}
        total_dl  = 0
        batch_cnt = 0
        last_fn   = ""
        last_mid  = resume_msg_id
        safe_cp   = resume_msg_id
        allow_rewind_next = (start_after != 0)
        pending_slots: dict[int, bool] = {}

        panel = _LiveJobPanel(
            chat_id,
            status_msg_id,
            kind="download",
            source_label=src_label,
            dest_label=save_path,
            limit=limit,
            safe_checkpoint_id=safe_cp,
        )

        if start_after > 0:
            save_checkpoint(
                chat_id, "download", src_key, str(src), src_label,
                resume_msg_id, sent_count=0, status="running", allow_rewind=True,
            )
            allow_rewind_next = False
        elif fresh_mode:
            save_checkpoint(
                chat_id, "download", src_key, str(src), src_label,
                0, sent_count=0, status="running", allow_rewind=True,
            )
            allow_rewind_next = False
        elif resume_msg_id > 0:
            save_checkpoint(
                chat_id, "download", src_key, str(src), src_label,
                resume_msg_id, sent_count=0, status="running",
            )

        def _advance_safe_cp() -> None:
            nonlocal safe_cp
            while pending_slots:
                first_mid, first_done = next(iter(pending_slots.items()))
                if not first_done:
                    break
                pending_slots.pop(first_mid)
                if first_mid > safe_cp:
                    safe_cp = first_mid

        def _sync_status(state: str = "running", persist_cp: bool = True, note: Optional[str] = None) -> None:
            nonlocal allow_rewind_next
            panel.done = total_dl
            panel.failed = count.get("failed", 0)
            panel.skipped = count.get("skipped", 0)
            panel.safe_checkpoint_id = safe_cp
            if last_fn:
                panel.last_item = last_fn
            if note is not None:
                panel.note = note
            dl_job_update(job_id, total_dl, count.get("failed", 0), safe_cp or last_mid, last_fn, state=state)
            if persist_cp and safe_cp > 0:
                save_checkpoint(
                    chat_id, "download", src_key, str(src), src_label,
                    safe_cp, sent_count=total_dl, status=state,
                    allow_rewind=allow_rewind_next,
                )
                allow_rewind_next = False

        if resume_msg_id > 0:
            panel.set_phase("running", f"Resuming after Msg ID {resume_msg_id} ({resume_origin})…")
        elif fresh_mode:
            panel.set_phase("running", "Fresh start from beginning (checkpoints bypassed for existing messages).")
        else:
            panel.set_phase("running", "Starting from beginning…")

        panel.start()
        _sync_status("running", persist_cp=False)
        await panel.flush(force=True)

        pending_tasks: set[asyncio.Task] = set()

        async def _process_item(message):
            nonlocal total_dl, batch_cnt, last_fn, last_mid
            try:
                result = await _dl_one_message(
                    client, message, folder_name,
                    dl_photo, dl_video, dl_audio, dl_doc,
                    chat_id=chat_id, dest_base=dest_base, panel=panel,
                )

                if result and result != "failed":
                    mark_msg_processed(src_key, message.id, "download")

                if message.id in pending_slots:
                    pending_slots[message.id] = True
                _advance_safe_cp()

                if result and result != "skipped":
                    if result == "failed":
                        count["failed"] += 1
                        last_mid = max(last_mid, message.id)
                        _sync_status("running", persist_cp=True)
                    else:
                        count[result] = count.get(result, 0) + 1
                        total_dl     += 1
                        batch_cnt    += 1
                        last_fn = _message_media_label(message)
                        last_mid = max(last_mid, message.id)
                        _sync_status("running", persist_cp=True)
                elif result == "skipped":
                    count["skipped"] += 1
                    _sync_status("running", persist_cp=(count["skipped"] % 10 == 0))
            except Exception as e:
                log.error(f"[downloader task process error] {e}")
                if message.id in pending_slots:
                    pending_slots[message.id] = True
                _advance_safe_cp()
                count["failed"] += 1
                last_mid = max(last_mid, message.id)
                _sync_status("running", persist_cp=True)

        async for message in client.iter_messages(entity, limit=None, min_id=resume_msg_id, reverse=True):  # type: ignore

            ctrl = await _check_job_control(chat_id, job_id, panel=panel)
            if ctrl == "stop":
                stopped_early = True
                break

            panel.current_msg_id = message.id

            if not _classify_dl_kind(message.media, dl_photo, dl_video, dl_audio, dl_doc):
                count["skipped"] += 1
                if not pending_slots:
                    safe_cp = max(safe_cp, message.id)
                else:
                    pending_slots[message.id] = True
                _advance_safe_cp()
                panel.skipped = count["skipped"]
                panel.safe_checkpoint_id = safe_cp
                if count["skipped"] % 25 == 0:
                    _sync_status("running", persist_cp=True)
                continue

            if start_after == 0 and is_any_msg_processed((src_key, str(src)), message.id, ("download",)):
                count["skipped"] += 1
                if not pending_slots:
                    safe_cp = max(safe_cp, message.id)
                else:
                    pending_slots[message.id] = True
                _advance_safe_cp()
                panel.skipped = count["skipped"]
                panel.safe_checkpoint_id = safe_cp
                if count["skipped"] % 25 == 0:
                    _sync_status("running", persist_cp=True)
                continue

            while len(pending_tasks) >= MAX_CONCURRENT_TASKS or (limit and (total_dl + len(pending_tasks)) >= limit):
                if not pending_tasks:
                    break
                _, pending_tasks = await asyncio.wait(pending_tasks, return_when=asyncio.FIRST_COMPLETED)
                if job_get(chat_id) == "stop":
                    stopped_early = True
                    break
                if limit and total_dl >= limit:
                    break
                if batch_cnt > 0 and batch_cnt % DL_BATCH_SIZE == 0:
                    _sync_status("running", persist_cp=True)
                    if not await _cancellable_sleep(
                        chat_id, DL_BATCH_COOLDOWN,
                        panel=panel, phase="cooldown", label=f"Batch of {DL_BATCH_SIZE} done — cooldown"
                    ):
                        stopped_early = True
                        break
                    panel.set_phase("running", "")

            if stopped_early or (limit and total_dl >= limit):
                break

            pending_slots[message.id] = False
            task = asyncio.create_task(_process_item(message))
            setattr(task, "msg_id", message.id)
            pending_tasks.add(task)

        if pending_tasks:
            await asyncio.wait(pending_tasks)
            _advance_safe_cp()

        final_cp = safe_cp or resume_msg_id

        if stopped_early:
            _sync_status("stopped", persist_cp=True)
            await panel.stop("stopped", f"Cut-off saved at Msg ID {final_cp} — send 0 / auto next time to resume.")
            _bot_send(
                chat_id,
                f"⏹ <b>Download stopped.</b>\n\n"
                f"📡 Source: <code>{_esc(src_label)}</code>\n"
                f"✅ Downloaded: <code>{total_dl}</code>  ❌ Failed: <code>{count.get('failed', 0)}</code>\n"
                f"🔖 Cut-off / Safe Checkpoint Msg ID: <code>{final_cp}</code>\n"
                f"<i>Next time choose <code>0</code> / <code>auto</code> in /download to continue from here.</i>",
            )
            return

        _sync_status("done", persist_cp=True)
        await panel.stop("done", f"Completed cleanly. Last Msg ID {final_cp}.")
        _bot_send(
            chat_id,
            f"🏁 <b>Download complete!</b>\n\n"
            f"📡 Source: <code>{_esc(src_label)}</code>\n"
            f"📁 Saved to: <code>{_esc(save_path)}</code>\n\n"
            f"🖼 Photos:    <code>{count['photo']}</code>\n"
            f"🎬 Videos:    <code>{count['video']}</code>\n"
            f"🎵 Audio:     <code>{count['audio']}</code>\n"
            f"📄 Documents: <code>{count['document']}</code>\n"
            f"⏩ Skipped:   <code>{count['skipped']}</code>\n"
            f"🔖 Last Msg ID: <code>{final_cp}</code>\n\n"
            f"📊 Job ID: <code>{job_id}</code>",
        )

    except Exception as e:
        log.error(f"[downloader_task] {e}")
        err_cp = safe_cp if 'safe_cp' in locals() else (last_mid if 'last_mid' in locals() else 0)
        err_done = total_dl if 'total_dl' in locals() else 0
        err_failed = count.get("failed", 0) if 'count' in locals() else 0
        if 'src_key' in locals() and err_cp > 0:
            save_checkpoint(
                chat_id, "download", src_key, str(src), src_label,
                err_cp, sent_count=err_done, status="failed",
            )
        if panel is not None:
            panel.done = err_done
            panel.failed = err_failed
            panel.safe_checkpoint_id = err_cp
            await panel.stop("failed", f"Cut-off at Msg ID {err_cp}: {str(e)[:120]}")
        _bot_send(
            chat_id,
            f"❌ Downloader error: <code>{_esc(str(e))}</code>\n"
            + (f"🔖 Cut-off Msg ID: <code>{err_cp}</code> — choose <code>0</code> / <code>auto</code> to resume." if err_cp else ""),
        )
        dl_job_update(job_id, err_done, err_failed, err_cp, f"error: {e}", "failed")
    finally:
        if panel is not None and not panel._stopped:
            try:
                await panel.stop(panel.phase or "stopped", panel.note)
            except Exception:
                pass
        job_clear(chat_id)
        try:
            await client.disconnect()  # type: ignore
        except Exception:
            pass
def _is_real_document(doc) -> bool:
    """True only for genuine files (pdf/zip/apk/txt etc.).
    Rejects stickers, GIFs/animations, videos, photos/images and audio
    even when Telegram wraps them as MessageMediaDocument."""
    mime = (getattr(doc, "mime_type", "") or "").lower()
    for attr in getattr(doc, "attributes", []) or []:
        if isinstance(attr, (tl_types.DocumentAttributeSticker,
                             tl_types.DocumentAttributeAnimated,
                             tl_types.DocumentAttributeVideo,
                             tl_types.DocumentAttributeAudio,
                             tl_types.DocumentAttributeImageSize)):
            return False
        if isinstance(attr, tl_types.DocumentAttributeFilename):
            ext = os.path.splitext(getattr(attr, "file_name", "") or "")[1].lower()
            if ext in (".gif", ".webp", ".tgs", ".webm", ".jpg", ".jpeg", ".png",
                       ".mp4", ".mkv", ".mov", ".avi", ".mp3", ".ogg", ".m4a", ".flac"):
                return False
    if mime.startswith(("video/", "audio/", "image/")) or mime in ("application/x-tgsticker",):
        return False
    return True


async def _dl_one_message(
    client, message, folder_name: str,
    dl_photo: bool, dl_video: bool, dl_audio: bool, dl_doc: bool,
    max_retries: int = 3,
    *,
    chat_id: Optional[int] = None,
    dest_base: str = DL_BASE,
    panel: Optional[_LiveJobPanel] = None,
) -> Optional[str]:
    media = message.media
    if not media:
        return None

    date_str = message.date.strftime("%Y%m%d_%H%M%S")
    msg_id   = f"id{message.id}"
    caption  = _clean_name(getattr(message, "message", "") or "", max_len=50)
    doc_size = int(getattr(getattr(media, "document", None), "size", 0) or 0)

    def _fname(ext):
        parts = [date_str]
        if caption and caption != "unknown":
            parts.append(caption)
        parts.append(msg_id)
        return "_".join(parts) + ext

    def _folder(*sub):
        path = os.path.join(dest_base, folder_name, *sub)
        os.makedirs(path, exist_ok=True)
        return path

    _dl_prog = None
    if panel is not None and doc_size >= 5 * MB:
        disp_name = _message_media_label(message)

        def _dl_prog(received: int, total: int) -> None:
            panel.set_bytes(f"⬇️ {disp_name}", received, total or doc_size)

    async def _download_atomic(fp: str) -> bool:
        if os.path.exists(fp) and os.path.getsize(fp) > 0:
            return False
        part_fp = fp + ".part"
        try:
            if _dl_prog is not None:
                out = await client.download_media(message, file=part_fp, progress_callback=_dl_prog)
            else:
                out = await client.download_media(message, file=part_fp)
            if not out or not os.path.exists(part_fp) or os.path.getsize(part_fp) == 0:
                _clean_file(part_fp)
                raise RuntimeError("Empty media download")
            os.replace(part_fp, fp)
            return True
        except Exception:
            _clean_file(part_fp)
            raise
        finally:
            if _dl_prog is not None and panel is not None:
                panel.clear_bytes()

    try:
        if dl_photo and isinstance(media, tl_types.MessageMediaPhoto):
            fp = os.path.join(_folder("photos"), _fname(".jpg"))
            return "photo" if await _download_atomic(fp) else "skipped"

        if isinstance(media, tl_types.MessageMediaDocument):
            mime = (getattr(media.document, "mime_type", "") or "")
            if dl_video and mime.startswith("video/"):
                ext = ".mkv" if "matroska" in mime else ".mp4"
                fp  = os.path.join(_folder("videos"), _fname(ext))
                return "video" if await _download_atomic(fp) else "skipped"
            if dl_audio and mime.startswith("audio/"):
                ext = ".ogg" if "ogg" in mime else ".flac" if "flac" in mime else ".mp3"
                fp  = os.path.join(_folder("audio"), _fname(ext))
                return "audio" if await _download_atomic(fp) else "skipped"
            if dl_doc and _is_real_document(media.document):
                orig = "file"
                for attr in getattr(media.document, "attributes", []):
                    if isinstance(attr, tl_types.DocumentAttributeFilename):
                        orig = getattr(attr, "file_name", orig); break
                fp = os.path.join(_folder("documents"),
                                  f"{date_str}_{msg_id}_{_clean_name(orig, 60)}")
                return "document" if await _download_atomic(fp) else "skipped"

    except errors.FloodWaitError as e:
        if max_retries <= 0:
            return "failed"
        if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
            return "failed"
        return await _dl_one_message(client, message, folder_name,
                                     dl_photo, dl_video, dl_audio, dl_doc,
                                     max_retries - 1, chat_id=chat_id,
                                     dest_base=dest_base, panel=panel)
    except Exception as e:
        log.error(f"[dl msg {message.id}] {e}")
        return "failed"

    # If we got media but no matching download option was enabled, treat it as skipped.
    return "skipped"


def _split_media_caption(text: str, entities: Any = None, is_keep: bool = True) -> tuple[str, Any, str]:
    """Keep Telegram media caption within 1024 chars without losing longer text."""
    raw = text or ""
    if len(raw) <= 1024:
        return raw, (entities if is_keep and entities else None), ""
    return raw[:1021].rstrip() + "…", None, raw


def _extract_filter_input_from_message(message: Any, *, prefer_filename: bool = False) -> str:
    """Extract raw filter text from a bot message or forwarded file+caption."""
    doc = getattr(message, "document", None)
    video = getattr(message, "video", None)
    audio = getattr(message, "audio", None)
    media_fname = str(
        getattr(doc, "file_name", None)
        or getattr(video, "file_name", None)
        or getattr(audio, "file_name", None)
        or ""
    )
    text_val = getattr(message, "text", None)
    caption_val = getattr(message, "caption", None)
    if prefer_filename:
        return (text_val or media_fname or caption_val or "").strip()
    return (text_val or caption_val or media_fname or "").strip()


def _parse_forward_skip_rule(raw_text: str) -> Optional[dict[str, Any]]:
    """Parse a user skip input into either OR-keyword mode or multi-line template mode."""
    raw = (raw_text or "").strip()
    if not raw:
        return None
    if "||" in raw:
        terms = list(dict.fromkeys(_normalize_skip_text(c) for c in raw.split("||") if _normalize_skip_text(c)))
        if not terms:
            return None
        return {"mode": "any", "full": "", "terms": terms, "min_hits": 1, "raw": raw}

    lines = list(dict.fromkeys(_normalize_skip_text(ln) for ln in raw.splitlines() if _normalize_skip_text(ln)))
    if not lines:
        return None
    if len(lines) == 1:
        return {"mode": "any", "full": lines[0], "terms": lines, "min_hits": 1, "raw": raw}

    full = _normalize_skip_text(raw)
    # Require >=60% line overlap (min 2 lines) so a pasted post's common channel footer alone won't skip normal files.
    min_hits = max(2, math.ceil(len(lines) * 0.6))
    return {"mode": "template", "full": full, "terms": lines, "min_hits": min_hits, "raw": raw}


def _compile_forward_skip_rules(skip_texts: Any) -> list[dict[str, Any]]:
    """Compile one skip string or sequence of skip strings into active forwarder rules."""
    if not skip_texts:
        return []
    raw_items = [skip_texts] if isinstance(skip_texts, str) else list(skip_texts)
    rules: list[dict[str, Any]] = []
    for item in raw_items:
        parsed = _parse_forward_skip_rule(str(item or ""))
        if parsed:
            rules.append(parsed)
    return rules


def _describe_forward_skip_rule(raw_text: str) -> str:
    """Return a concise plain summary describing how a skip rule matches."""
    parsed = _parse_forward_skip_rule(raw_text)
    if not parsed:
        return "empty"
    if parsed["mode"] == "any":
        terms = parsed["terms"]
        if len(terms) == 1:
            short = terms[0][:60] + ("…" if len(terms[0]) > 60 else "")
            return f'keyword "{short}"'
        preview = ", ".join(t[:24] + ("…" if len(t) > 24 else "") for t in terms[:3])
        extra = f" (+{len(terms) - 3} more)" if len(terms) > 3 else ""
        return f"{len(terms)} OR keywords ({preview}{extra})"
    total = len(parsed["terms"])
    return f"{total}-line post template (full match or >={parsed['min_hits']}/{total} lines)"


def _extract_group_haystack(group: Sequence[Any]) -> str:
    """Build normalized searchable text across captions, filenames, and link URLs in a post/album."""
    parts: list[str] = []
    for m in group:
        meta = _clean_extract_msg_meta(m)
        if meta["text"]:
            parts.append(meta["text"])
        if meta["filename"]:
            parts.append(meta["filename"])
        for ent in getattr(m, "entities", None) or []:
            ent_url = getattr(ent, "url", None)
            if ent_url:
                parts.append(str(ent_url))
    return _normalize_skip_text(" ".join(parts))


def _group_matches_skip_rules(group: Sequence[Any], rules: Sequence[dict[str, Any]]) -> bool:
    """Return True if a message or album matches any configured forward skip rule."""
    if not rules:
        return False
    haystack = _extract_group_haystack(group)
    if not haystack:
        return False
    for rule in rules:
        if rule["mode"] == "any":
            if any(term in haystack for term in rule["terms"]):
                return True
        else:
            if rule["full"] and rule["full"] in haystack:
                return True
            if sum(1 for term in rule["terms"] if term in haystack) >= rule["min_hits"]:
                return True
    return False


async def _forwarder_task(
    chat_id: int, src: str, dst: str, limit: Optional[int],
    fwd_photo: bool, fwd_video: bool, fwd_audio: bool, fwd_doc: bool,
    cap_mode: str, cap_prefix: str,
    start_after: int = 0,
    *,
    uid: Optional[int] = None,
    status_msg_id: Optional[int] = None,
    src_topic_id: Optional[int] = None,
    dst_reply_to: Optional[int] = None,
    skip_texts: Optional[Sequence[str]] = None,
) -> None:
    skip_rules = _compile_forward_skip_rules(skip_texts)
    cred_uid = uid if uid is not None else chat_id
    creds = _get_user_credentials(cred_uid)
    if not creds:
        if status_msg_id:
            _bot_edit(chat_id, status_msg_id, "❌ You haven't logged in. Please run /login first.")
        else:
            _bot_send(chat_id, "❌ You haven't logged in. Please run /login first.")
        return
    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, f"fwd_{chat_id}",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    job_id = f"fwd_{chat_id}_{int(time.time())}"
    user_fwd_cache = os.path.join(FORWARD_CACHE, f"u{chat_id}_{job_id}")
    os.makedirs(user_fwd_cache, exist_ok=True)
    stopped_early = False
    panel: Optional[_LiveJobPanel] = None
    status_mid: Optional[int] = status_msg_id

    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            msg_txt = "❌ Session expired or revoked. Please run /login again."
            if status_mid:
                _bot_edit(chat_id, status_mid, msg_txt)
            else:
                _bot_send(chat_id, msg_txt)
            return
        try:
            src_entity = await _ensure_joined(client, src)
            dst_entity = await _ensure_joined(client, dst)
            src_title  = getattr(src_entity, "title", None) or getattr(src_entity, "username", None) or str(src)
            src_key    = str(getattr(src_entity, "id", src))
            dst_key    = str(getattr(dst_entity, "id", dst))
            protected_mode = bool(getattr(src_entity, "noforwards", False))
        except Exception as e:
            msg_txt = f"❌ Cannot resolve: <code>{_esc(str(e))}</code>"
            if status_mid:
                _bot_edit(chat_id, status_mid, msg_txt)
            else:
                _bot_send(chat_id, msg_txt)
            return

        if src_key == dst_key:
            msg_txt = "⚠️ Source and destination resolve to the same chat; aborting."
            if status_mid:
                _bot_edit(chat_id, status_mid, msg_txt)
            else:
                _bot_send(chat_id, msg_txt)
            return

        task_scope = f"forward_{chat_id}_{dst_key}"
        legacy_scope = f"forward_{chat_id}_{dst}"
        if not status_mid:
            status_mid = _bot_send(chat_id, f"🔄 <b>Forwarding from {_esc(src_title)}…</b>\n⏳ Initializing high-speed direct stream…")
        dl_job_create(job_id, chat_id, src_key, f"Fwd: {src_title} -> {dst}", status_mid or 0, limit or 0)

        skipped = dl_errors = sent = failed = processed = last_id = 0
        record     = _load_forward_record(src_title)
        total_ever = record.get("sent", 0)

        source_cands = _source_id_variants(chat_id, src, src_title)
        if src_key not in source_cands:
            source_cands.append(src_key)

        fresh_mode = (start_after == -1)
        dst_min_id = 0
        origin = ""

        if fresh_mode:
            dst_min_id = 0
            origin = "fresh start"
        elif start_after and start_after > 0:
            dst_min_id = int(start_after)
            origin = "your choice"
            log.info(f"[forwarder:{chat_id}] User resume point: skipping msg_id <= {dst_min_id}")
        else:
            saved_cp, saved_st, _ = get_saved_checkpoint(
                chat_id,
                "forward",
                source_cands,
                task_scopes=(task_scope, legacy_scope, "forward"),
            )
            dst_min_id = saved_cp
            origin = f"auto checkpoint ({saved_st or 'saved'})" if dst_min_id > 0 else ""
            if dst_min_id > 0:
                log.info(f"[forwarder:{chat_id}] Checkpoint: skipping msg_id <= {dst_min_id}")

        if dst_min_id > 0:
            probe = None
            probe_ok = False
            try:
                probe = await client.get_messages(src_entity, limit=1, min_id=dst_min_id)
                probe_ok = True
            except Exception as probe_err:
                log.warning(f"[forwarder:{chat_id}] Probe check failed (continuing): {probe_err}")

            if probe_ok and not probe:
                save_checkpoint(
                    chat_id, "forward", src_key, str(src), src_title,
                    dst_min_id, sent_count=total_ever, status="done",
                    allow_rewind=(start_after > 0),
                )
                if status_mid:
                    _bot_edit(
                        chat_id, status_mid,
                        f"✅ <b>{_esc(src_title)}</b> is already fully forwarded!\n\n"
                        f"🔖 Last checkpoint: Msg ID <code>{dst_min_id}</code>\n"
                        f"📭 No new messages found in the source channel.\n\n"
                        f"📦 Total ever forwarded: <code>{total_ever}</code>",
                    )
                dl_job_update(job_id, 0, 0, dst_min_id, "up-to-date", "done")
                return

        allow_rewind_next = (start_after != 0)
        if start_after > 0:
            save_checkpoint(
                chat_id, "forward", src_key, str(src), src_title,
                dst_min_id, sent_count=total_ever, status="running", allow_rewind=True,
            )
            allow_rewind_next = False
        elif fresh_mode:
            save_checkpoint(
                chat_id, "forward", src_key, str(src), src_title,
                0, sent_count=total_ever, status="running", allow_rewind=True,
            )
            allow_rewind_next = False
        elif dst_min_id > 0:
            save_checkpoint(
                chat_id, "forward", src_key, str(src), src_title,
                dst_min_id, sent_count=total_ever, status="running",
            )

        if status_mid:
            panel = _LiveJobPanel(
                chat_id,
                status_mid,
                kind="forward",
                source_label=src_title,
                dest_label=str(dst),
                limit=limit,
                safe_checkpoint_id=dst_min_id,
            )
            if protected_mode:
                prot_tag = "🛡 Protected/Restricted source — Download+Re-upload bypass active."
                if dst_min_id > 0:
                    panel.set_phase("running", f"Resuming after Msg ID {dst_min_id} ({origin}) · {prot_tag}")
                else:
                    panel.set_phase("running", prot_tag)
            elif dst_min_id > 0:
                panel.set_phase("running", f"Resuming after Msg ID {dst_min_id} ({origin})")
            elif fresh_mode:
                panel.set_phase("running", "Fresh start from beginning (bypassing old checkpoints)")
            else:
                panel.set_phase("running", "High-speed direct forwarding active.")
            if skip_rules:
                panel.note = f"{panel.note} · 🚫 Skip filter: {len(skip_rules)} rule(s)" if panel.note else f"🚫 Skip filter: {len(skip_rules)} rule(s)"
            panel.start()
            await panel.flush(force=True)

        # ALL mode (every media type ticked) also carries text-only posts so the
        # destination mirrors the source post-for-post.
        forward_text = fwd_photo and fwd_video and fwd_audio and fwd_doc

        def _classify(m):
            """(media_type, ext) under the active filters, or (None, None)."""
            media = m.media
            if isinstance(media, tl_types.MessageMediaPhoto):
                return ("photo", ".jpg") if fwd_photo else (None, None)
            if isinstance(media, tl_types.MessageMediaDocument):
                doc  = media.document
                mime = getattr(doc, "mime_type", "") or ""
                if fwd_video and mime.startswith("video/"):
                    return "video", ".mp4"
                if fwd_audio and mime.startswith("audio/"):
                    return "audio", (".ogg" if "ogg" in mime else ".mp3")
                if fwd_doc and _is_real_document(doc):
                    orig = "file.bin"
                    for attr in getattr(doc, "attributes", []):
                        if isinstance(attr, tl_types.DocumentAttributeFilename):
                            orig = getattr(attr, "file_name", orig); break
                    return "document", (os.path.splitext(orig)[1] or ".bin")
            return None, None

        def _caption_for(m) -> str:
            original = m.message or ""
            if cap_mode == "clear":
                return ""
            if cap_mode == "prefix":
                return cap_prefix + original
            return original

        def _attrs_for(m, media_type, path=None):
            media = m.media
            if not isinstance(media, tl_types.MessageMediaDocument):
                return None
            attrs = getattr(media.document, "attributes", []) or []
            if media_type == "video":
                for a in attrs:
                    if isinstance(a, tl_types.DocumentAttributeVideo):
                        return [tl_types.DocumentAttributeVideo(
                            duration=int(a.duration or 0), w=int(a.w or 0), h=int(a.h or 0),
                            supports_streaming=True)]
                return [tl_types.DocumentAttributeVideo(duration=0, w=0, h=0, supports_streaming=True)] if path else None
            if media_type == "audio":
                for a in attrs:
                    if isinstance(a, tl_types.DocumentAttributeAudio):
                        return [tl_types.DocumentAttributeAudio(
                            duration=int(a.duration or 0), performer=a.performer or "", title=a.title or "")]
                return None
            if media_type == "document":
                for a in attrs:
                    if isinstance(a, tl_types.DocumentAttributeFilename):
                        return [tl_types.DocumentAttributeFilename(str(a.file_name))]
                return [tl_types.DocumentAttributeFilename(os.path.basename(str(path)))] if path else None
            return None

        def _make_fwd_progress_cb(phase_title: str, label: str, total_hint: int = 0):
            if panel is None:
                return None

            def _cb(done, total):
                panel.set_bytes(f"{phase_title}: {label}", done, total or total_hint)

            return _cb

        def _enter_protected_mode(reason: str = "") -> None:
            nonlocal protected_mode
            if not protected_mode:
                protected_mode = True
                log.info(f"[forwarder:{chat_id}] Switching to Protected Bypass Mode ({reason})")
                if panel is not None:
                    panel.note = "🛡 Protected/Restricted source — Download+Re-upload bypass active."

        async def _send_group(group) -> str:
            """Forward one post: a single message or a whole album (same grouped_id).
            Returns 'sent' | 'skipped' | 'failed' | 'dlerr' | 'stopped'."""
            if skip_rules and _group_matches_skip_rules(group, skip_rules):
                return "skipped"
            items = [(m, mt, ext) for m in group for mt, ext in [_classify(m)] if mt]
            keep = cap_mode in ("keep", "default", "none")
            msg_protected = protected_mode or any(bool(getattr(m, "noforwards", False)) for m in group)

            # ── Text-only post ────────────────────────────────────────────────
            if not items:
                if not (forward_text and not any(m.media for m in group)):
                    return "skipped"
                m = group[0]
                text = _caption_for(m)
                if not text.strip():
                    return "skipped"
                for attempt in range(3):
                    if job_get(chat_id) == "stop":
                        return "stopped"
                    try:
                        if keep and not msg_protected and not dst_reply_to:
                            try:
                                await client.forward_messages(dst_entity, m)
                                return "sent"
                            except errors.ChatForwardsRestrictedError:
                                _enter_protected_mode("ChatForwardsRestrictedError")
                                msg_protected = True
                            except errors.ChatAdminRequiredError:
                                pass
                        send_msg_kw: dict[str, Any] = {
                            "formatting_entities": m.entities if keep else None,
                            "link_preview": False,
                        }
                        if dst_reply_to:
                            send_msg_kw["reply_to"] = dst_reply_to
                        await client.send_message(dst_entity, text, **send_msg_kw)
                        return "sent"
                    except errors.FloodWaitError as e:
                        if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                    except Exception as e:
                        log.warning(f"[fwd text] attempt {attempt+1}: {e}")
                        if not await _cancellable_sleep(chat_id, 1, panel=panel, phase="cooldown", label="Retry delay"):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                return "failed"

            msgs = [m for m, _, _ in items]
            # An album carries its caption on one member; take the first non-empty one.
            cap_msg = next((m for m in msgs if (m.message or "").strip()), msgs[0])
            caption = _caption_for(cap_msg)
            media_cap, media_entities, overflow_text = _split_media_caption(
                caption, getattr(cap_msg, "entities", None), keep
            )
            album = len(msgs) > 1
            captions = [media_cap] + [""] * (len(msgs) - 1)   # album caption shown once

            # ── PRIORITY 1: DIRECT FORWARD (keeps the album grouped) ──────────
            if keep and not msg_protected and not dst_reply_to:
                for attempt in range(3):
                    if job_get(chat_id) == "stop":
                        return "stopped"
                    try:
                        await client.forward_messages(dst_entity, msgs)
                        return "sent"
                    except errors.FloodWaitError as e:
                        if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                    except errors.ChatForwardsRestrictedError:
                        _enter_protected_mode("ChatForwardsRestrictedError")
                        msg_protected = True
                        break
                    except errors.ChatAdminRequiredError:
                        break
                    except Exception as e:
                        log.debug(f"[fwd direct] attempt {attempt+1}: {e}")
                        delay = 3 * (attempt + 1) if isinstance(e, errors.RPCError) else 1
                        if not await _cancellable_sleep(chat_id, delay, panel=panel, phase="cooldown", label="Retry delay"):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")

            # ── PRIORITY 2: CLOUD RE-SEND (no download, album preserved) ──────
            if not msg_protected:
                for attempt in range(3):
                    if job_get(chat_id) == "stop":
                        return "stopped"
                    try:
                        cloud_kw: dict[str, Any] = {"allow_cache": False}
                        if dst_reply_to:
                            cloud_kw["reply_to"] = dst_reply_to
                        if album:
                            await client.send_file(dst_entity, [m.media for m in msgs],
                                                   caption=captions, **cloud_kw)
                        else:
                            m, mt, _ = items[0]
                            await client.send_file(dst_entity, m.media, caption=media_cap,
                                                   attributes=_attrs_for(m, mt), **cloud_kw)
                        if overflow_text:
                            follow_kw: dict[str, Any] = {"link_preview": False}
                            if dst_reply_to:
                                follow_kw["reply_to"] = dst_reply_to
                            await client.send_message(dst_entity, overflow_text, **follow_kw)
                        return "sent"
                    except errors.FloodWaitError as e:
                        if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                    except errors.ChatForwardsRestrictedError:
                        _enter_protected_mode("ChatForwardsRestrictedError")
                        msg_protected = True
                        break
                    except (errors.MediaEmptyError, errors.ChatAdminRequiredError):
                        break
                    except errors.MediaCaptionTooLongError:
                        media_cap, media_entities, overflow_text = "", None, caption
                        captions = [""] * len(msgs)
                    except Exception as e:
                        log.debug(f"[fwd cloud] attempt {attempt+1}: {e}")
                        delay = 3 * (attempt + 1) if isinstance(e, errors.RPCError) else 1
                        if not await _cancellable_sleep(chat_id, delay, panel=panel, phase="cooldown", label="Retry delay"):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")

            # ── PRIORITY 3: DOWNLOAD + UPLOAD (protected / restricted bypass) ─
            paths: list[str] = []
            thumb_paths: list[str] = []
            try:
                for m, mt, ext in items:
                    if job_get(chat_id) == "stop":
                        return "stopped"
                    dest = os.path.join(user_fwd_cache, f"id{m.id}_{mt}{ext}")
                    part_dest = dest + ".part"
                    path = None
                    fsize = getattr(getattr(m.media, "document", None), "size", 0) or 0
                    dl_cb = _make_fwd_progress_cb("⬇️ Downloading", f"Msg {m.id}", fsize) if fsize >= 5 * MB else None
                    for attempt in range(3):
                        try:
                            if dl_cb is not None:
                                path = await client.download_media(m, file=part_dest, progress_callback=dl_cb)
                            else:
                                path = await client.download_media(m, file=part_dest)
                            if path and os.path.exists(str(path)) and os.path.getsize(str(path)) > 0:
                                os.replace(str(path), dest)
                                path = dest
                            else:
                                _clean_file(part_dest)
                                path = None
                            break
                        except errors.FloodWaitError as e:
                            _clean_file(part_dest)
                            if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                                return "stopped"
                            if panel is not None:
                                panel.set_phase("running", "")
                        except Exception as e:
                            _clean_file(part_dest)
                            log.warning(f"[fwd dl] attempt {attempt+1}: {e}")
                            if not await _cancellable_sleep(chat_id, 2, panel=panel, phase="cooldown", label="Download retry delay"):
                                return "stopped"
                            if panel is not None:
                                panel.set_phase("running", "")
                        finally:
                            if panel is not None:
                                panel.clear_bytes()
                    if not path or not os.path.exists(str(path)):
                        return "dlerr"
                    paths.append(str(path))

                    if not album and mt == "video" and getattr(getattr(m.media, "document", None), "thumbs", None):
                        try:
                            t_dest = os.path.join(user_fwd_cache, f"thumb_{m.id}.jpg")
                            tp = await client.download_media(m, thumb=-1, file=t_dest)
                            if tp and os.path.exists(str(tp)):
                                thumb_paths.append(str(tp))
                        except Exception:
                            pass

                for attempt in range(3):
                    if job_get(chat_id) == "stop":
                        return "stopped"
                    try:
                        total_up = sum(os.path.getsize(p) for p in paths)
                        ul_cb = _make_fwd_progress_cb("⬆️ Uploading", os.path.basename(paths[0]), total_up) if total_up >= 5 * MB else None
                        if album:
                            album_kw: dict[str, Any] = {
                                "caption": captions,
                                "supports_streaming": True,
                                "allow_cache": False,
                            }
                            if ul_cb is not None:
                                album_kw["progress_callback"] = ul_cb
                            if dst_reply_to:
                                album_kw["reply_to"] = dst_reply_to
                            await client.send_file(dst_entity, paths, **album_kw)
                        else:
                            m, mt, _ = items[0]
                            send_kw: dict[str, Any] = {
                                "caption": media_cap,
                                "attributes": _attrs_for(m, mt, paths[0]),
                                "force_document": (mt == "document"),
                                "supports_streaming": (mt == "video"),
                                "allow_cache": False,
                            }
                            if media_entities:
                                send_kw["formatting_entities"] = media_entities
                            if dst_reply_to:
                                send_kw["reply_to"] = dst_reply_to
                            if ul_cb is not None:
                                send_kw["progress_callback"] = ul_cb
                            if thumb_paths:
                                send_kw["thumb"] = thumb_paths[0]
                            await client.send_file(dst_entity, paths[0], **send_kw)
                        if overflow_text:
                            follow_kw = {"link_preview": False}
                            if dst_reply_to:
                                follow_kw["reply_to"] = dst_reply_to
                            await client.send_message(dst_entity, overflow_text, **follow_kw)
                        return "sent"
                    except errors.MediaCaptionTooLongError:
                        media_cap, media_entities, overflow_text = "", None, caption
                        captions = [""] * len(paths)
                    except errors.FloodWaitError as e:
                        if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                    except Exception as e:
                        log.warning(f"[fwd ul] attempt {attempt+1}: {e}")
                        if isinstance(e, (errors.FilePartsInvalidError, ConnectionError, OSError)):
                            try:
                                await client.disconnect()
                                await asyncio.sleep(2)
                                await client.connect()
                            except Exception:
                                pass
                        if attempt == 2:
                            raise
                        if not await _cancellable_sleep(chat_id, 3, panel=panel, phase="cooldown", label="Upload retry delay"):
                            return "stopped"
                        if panel is not None:
                            panel.set_phase("running", "")
                    finally:
                        if panel is not None:
                            panel.clear_bytes()
            except Exception as e:
                log.error(f"[fwd ul] {e}")
                return "failed"
            finally:
                if panel is not None:
                    panel.clear_bytes()
                if CLEAN_AFTER_SEND:
                    for p in paths: _clean_file(p)
                    for tp in thumb_paths: _clean_file(tp)
            return "failed"

        async def _handle(group) -> bool:
            nonlocal sent, failed, dl_errors, skipped, processed, last_id, stopped_early, allow_rewind_next
            res = await _send_group(group)
            if res == "stopped":
                stopped_early = True
                return False
            if res == "sent":
                sent += len(group)
                mark_msgs_processed(src_key, [m.id for m in group], task_scope)
            elif res == "skipped":
                skipped += len(group)
            elif res == "dlerr":
                dl_errors += len(group)
            else:
                failed += len(group)
            processed += 1
            last_id = max(last_id, group[-1].id)
            dl_job_update(job_id, sent, failed + dl_errors, last_id, f"Msg {last_id}")
            if res == "sent" or allow_rewind_next or processed % 10 == 0:
                save_checkpoint(
                    chat_id, "forward", src_key, str(src), src_title,
                    last_id, sent_count=total_ever + sent, status="running",
                    allow_rewind=allow_rewind_next,
                )
                allow_rewind_next = False
            if panel is not None:
                panel.done = sent
                panel.failed = failed + dl_errors
                panel.skipped = skipped
                panel.safe_checkpoint_id = last_id
                panel.current_msg_id = last_id
                panel.last_item = f"Msg {last_id}"
            if res == "sent" and FORWARD_ITEM_DELAY > 0:
                await asyncio.sleep(FORWARD_ITEM_DELAY)
            return True

        # Messages of one album share grouped_id and arrive consecutively when
        # iterating in ascending order, so buffer them and flush as one post.
        pending: list = []
        pending_gid = None

        iter_kw: dict[str, Any] = {"limit": limit, "min_id": dst_min_id, "reverse": True}
        if src_topic_id:
            iter_kw["reply_to"] = src_topic_id

        async for msg in client.iter_messages(src_entity, **iter_kw):  # type: ignore

            ctrl = await _check_job_control(chat_id, job_id, panel=panel)
            if ctrl == "stop":
                stopped_early = True
                pending.clear()
                break

            if panel is not None:
                panel.current_msg_id = msg.id

            # An explicit resume ID (or fresh=-1) overrides processed history:
            # forward everything after the start point, even if seen before.
            if start_after == 0 and is_any_msg_processed((src_key, str(src)), msg.id, (task_scope, legacy_scope, "forward")):
                if pending:
                    if not await _handle(pending):
                        pending.clear()
                        break
                    pending = []; pending_gid = None
                skipped += 1
                last_id = max(last_id, msg.id)
                if panel is not None:
                    panel.skipped = skipped
                    panel.safe_checkpoint_id = max(panel.safe_checkpoint_id, last_id)
                if skipped % 25 == 0:
                    save_checkpoint(
                        chat_id, "forward", src_key, str(src), src_title,
                        last_id, sent_count=total_ever + sent, status="running",
                    )
                continue

            gid = getattr(msg, "grouped_id", None)
            if pending and (gid is None or gid != pending_gid):
                if not await _handle(pending):
                    pending.clear()
                    break
                pending = []
            if gid is not None:
                pending.append(msg); pending_gid = gid
            else:
                if not await _handle([msg]):
                    break

        if pending and not stopped_early:
            await _handle(pending)

        record["sent"] = total_ever + sent
        _save_forward_record(src_title, record)

        resume_mark = last_id or dst_min_id

        if stopped_early:
            if resume_mark > 0:
                save_checkpoint(
                    chat_id, "forward", src_key, str(src), src_title,
                    resume_mark, sent_count=total_ever + sent, status="stopped",
                    allow_rewind=allow_rewind_next,
                )
            dl_job_update(job_id, sent, failed + dl_errors, resume_mark, "stopped", "stopped")
            if panel is not None:
                panel.done = sent
                panel.failed = failed + dl_errors
                panel.skipped = skipped
                panel.safe_checkpoint_id = resume_mark
                await panel.stop("stopped", f"Cut-off saved at Msg ID {resume_mark} — send 0 / auto next time to resume.")
            _bot_send(chat_id,
                      f"⏹ <b>Forwarder stopped.</b>\n"
                      f"✅ Sent: <code>{sent}</code>\n"
                      f"❌ Failed/Err: <code>{failed + dl_errors}</code>\n"
                      f"🔖 Cut-off / Safe Checkpoint Msg ID: <code>{resume_mark}</code>\n"
                      f"<i>Next time pick <code>0</code> / <code>auto</code> in /forward (or enter this ID) to continue from here.</i>")
            return

        if resume_mark > 0:
            save_checkpoint(
                chat_id, "forward", src_key, str(src), src_title,
                resume_mark, sent_count=total_ever + sent, status="done",
                allow_rewind=allow_rewind_next,
            )
        dl_job_update(job_id, sent, failed + dl_errors, resume_mark, "complete", "done")
        if panel is not None:
            panel.done = sent
            panel.failed = failed + dl_errors
            panel.skipped = skipped
            panel.safe_checkpoint_id = resume_mark
            await panel.stop("done", f"Completed cleanly. Last Msg ID {resume_mark}.")
        _bot_send(chat_id,
                  f"🏁 <b>Forwarder complete!</b>\n"
                  f"✅ Sent: <code>{sent}</code>\n"
                  f"❌ Failed: <code>{failed + dl_errors}</code>\n"
                  f"⏭ Skipped: <code>{skipped}</code>\n"
                  f"🔖 Last msg ID: <code>{resume_mark}</code>\n"
                  f"📦 Total ever forwarded: <code>{total_ever + sent}</code>\n\n"
                  f"<i>Checkpoint auto-saved — next time pick <code>0</code> / <code>auto</code> to resume from any new posts.</i>")

    except Exception as e:
        log.error(f"[forwarder_task] {e}")
        err_cp = (last_id if 'last_id' in locals() and last_id else (dst_min_id if 'dst_min_id' in locals() else 0))
        err_sent = sent if 'sent' in locals() else 0
        err_fail = (failed + dl_errors) if 'failed' in locals() and 'dl_errors' in locals() else 0
        if 'src_key' in locals() and err_cp > 0:
            save_checkpoint(
                chat_id, "forward", src_key, str(src), src_title if 'src_title' in locals() else str(src),
                err_cp, sent_count=(total_ever + err_sent) if 'total_ever' in locals() else err_sent,
                status="failed",
            )
        if panel is not None:
            panel.done = err_sent
            panel.failed = err_fail
            panel.safe_checkpoint_id = err_cp
            await panel.stop("failed", f"Cut-off at Msg ID {err_cp}: {str(e)[:120]}")
        _bot_send(
            chat_id,
            f"❌ Forwarder error: <code>{_esc(str(e))}</code>"
            + (f"\n🔖 Cut-off Msg ID: <code>{err_cp}</code> — pick <code>0</code> / <code>auto</code> next time to resume." if err_cp else ""),
        )
        dl_job_update(job_id, err_sent, err_fail, err_cp, f"error: {str(e)}", "failed")
    finally:
        if panel is not None and not panel._stopped:
            try:
                await panel.stop(panel.phase or "stopped", panel.note)
            except Exception:
                pass
        job_clear(chat_id)
        if CLEAN_AFTER_SEND:
            shutil.rmtree(user_fwd_cache, ignore_errors=True)
        try:
            await client.disconnect()  # type: ignore
        except Exception:
            pass
async def _extract_telegram_post_task(
    chat_id: int,
    uid: int,
    tme_info: dict[str, Any],
    status_msg_id: int,
) -> None:
    """Fetch a single Telegram post (or album) via userbot — bypassing noforwards restrictions."""
    creds = _get_user_credentials(uid)
    if not creds:
        _bot_edit(chat_id, status_msg_id, "❌ Please /login first to fetch Telegram posts.")
        return

    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, f"post_{chat_id}",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    tmp_dir = os.path.join(FORWARD_CACHE, f"post_{chat_id}_{int(time.time())}")
    os.makedirs(tmp_dir, exist_ok=True)
    files: list[tuple[str, str, int, str]] = []
    client_disconnected = False

    async def _disconnect_once() -> None:
        nonlocal client_disconnected
        if not client_disconnected:
            client_disconnected = True
            try:
                await client.disconnect()  # type: ignore
            except Exception:
                pass

    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            _bot_edit(chat_id, status_msg_id, "❌ Session expired or revoked. Please run /login again.")
            return

        try:
            entity = await _ensure_joined(client, tme_info["peer"])
            src_title = getattr(entity, "title", None) or getattr(entity, "username", None) or str(tme_info["peer"])
        except Exception as exc:
            _bot_edit(chat_id, status_msg_id, f"❌ Cannot open chat: <code>{_esc(str(exc))}</code>")
            return

        msg_id = int(tme_info["msg_id"])
        target = await client.get_messages(entity, ids=msg_id)
        if not target:
            _bot_edit(chat_id, status_msg_id, "❌ Post not found or access denied.")
            return

        group = [target]
        gid = getattr(target, "grouped_id", None)
        if gid:
            try:
                cand_ids = list(range(max(1, msg_id - 9), msg_id + 10))
                nearby = await client.get_messages(entity, ids=cand_ids)
                same = [m for m in (nearby or []) if m and getattr(m, "grouped_id", None) == gid]
                if same:
                    group = sorted(same, key=lambda m: m.id)
            except Exception:
                pass

        text_parts = [(getattr(m, "message", "") or "").strip() for m in group if (getattr(m, "message", "") or "").strip()]
        caption_text = "\n\n".join(text_parts)

        media_msgs = [
            m for m in group
            if getattr(m, "media", None) and not isinstance(m.media, tl_types.MessageMediaWebPage)
        ]

        if not media_msgs:
            await _disconnect_once()
            if not caption_text:
                _bot_edit(chat_id, status_msg_id, "ℹ️ That post has no text or downloadable media.")
                return
            increment_links(uid)
            save_history(uid, tme_info.get("raw", ""), {"filename": f"Post #{msg_id} ({src_title})", "size": len(caption_text)})
            body = _esc(caption_text)
            hdr = f"💬 <b>Post #{msg_id} — {_esc(src_title)}</b>\n\n"
            if len(hdr) + len(body) <= 3900:
                _bot_edit(chat_id, status_msg_id, hdr + body)
            else:
                _bot_edit(chat_id, status_msg_id, hdr + body[:3800] + "…")
                for i in range(3800, len(body), 3900):
                    _bot_send(chat_id, body[i : i + 3900])
            return

        for idx, m in enumerate(media_msgs, 1):
            label = _message_media_label(m)
            if not label or label == "file":
                ext = ".jpg" if isinstance(m.media, tl_types.MessageMediaPhoto) else ".bin"
                label = f"post_{m.id}{ext}"
            fname = _safe_filename(label, f"post_{m.id}.bin")
            doc = getattr(m.media, "document", None)
            fsize = int(getattr(doc, "size", 0) or 0)
            if "." not in fname:
                mime = (getattr(doc, "mime_type", "") or "").lower()
                if isinstance(m.media, tl_types.MessageMediaPhoto):
                    fname += ".jpg"
                elif "video/" in mime:
                    fname += ".mp4"
                elif "audio/" in mime:
                    fname += ".mp3"
            out_fp = os.path.join(tmp_dir, f"{idx}_{fname}")
            part_fp = out_fp + ".part"
            prog = TransferProgress(
                chat_id, status_msg_id,
                f"🛡 <b>Downloading Protected Post ({idx}/{len(media_msgs)})…</b>",
                fname, total=fsize, every=3.0,
            )
            loop = asyncio.get_running_loop()

            def _prog_cb(done: int, total: int) -> None:
                try:
                    loop.run_in_executor(None, prog.update, done, total or fsize)
                except Exception:
                    pass

            for attempt in range(3):
                try:
                    downloaded = await client.download_media(m, file=part_fp, progress_callback=_prog_cb)
                    if downloaded and os.path.exists(str(downloaded)) and os.path.getsize(str(downloaded)) > 0:
                        os.replace(str(downloaded), out_fp)
                        files.append((out_fp, fname, os.path.getsize(out_fp), src_title))
                        break
                    _clean_file(part_fp)
                except errors.FloodWaitError as e:
                    _clean_file(part_fp)
                    if not await _flood_wait(e.seconds, chat_id=chat_id):
                        return
                except Exception as exc:
                    _clean_file(part_fp)
                    log.warning(f"[post dl {m.id}] attempt {attempt + 1}: {exc}")
                    await asyncio.sleep(1.5)

        await _disconnect_once()

        if not files:
            _bot_edit(chat_id, status_msg_id, "❌ Failed to download media from that post.")
            return

        total_bytes = sum(item[2] for item in files)
        increment_links(uid)
        save_history(uid, tme_info.get("raw", ""), {"filename": files[0][1], "size": total_bytes})

        exec_loop = asyncio.get_running_loop()

        def _deliver_all() -> None:
            for i, (fpath, fname, _sz, stitle) in enumerate(files):
                cap = (
                    f"🛡 <b>{_esc(fname)}</b>\n"
                    f"📡 Source: <code>{_esc(stitle)}</code> (#{msg_id})"
                    + (f"\n\n{_esc(caption_text)}" if caption_text and i == 0 else "")
                )
                cap = _safe_html_caption(cap, 1024)
                use_status = status_msg_id if i == 0 else None
                if use_status is None and bot:
                    m_status = bot.send_message(chat_id, f"📤 Uploading <code>{_esc(fname)}</code>…", parse_mode="HTML")
                    use_status = m_status.message_id
                _deliver_local_file(
                    bot, uid, chat_id, fpath, fname, cap, use_status,
                    source_url=tme_info.get("raw", ""),
                    history_info={"filename": fname, "size": _sz},
                )
            if caption_text and len(caption_text) > 900:
                _bot_send(chat_id, f"📝 <b>Full Caption:</b>\n\n{_esc(caption_text[:3900])}")

        await exec_loop.run_in_executor(None, _deliver_all)
    except Exception as exc:
        log.error(f"[_extract_telegram_post_task] {exc}")
        _bot_edit(chat_id, status_msg_id, f"❌ Error reading post: <code>{_esc(str(exc))}</code>")
    finally:
        await _disconnect_once()
        shutil.rmtree(tmp_dir, ignore_errors=True)


_clean_pending: dict[str, dict[str, Any]] = {}
DELETE_BATCH_SIZE = 100
DELETE_BATCH_DELAY = 2.0
FORWARD_ITEM_DELAY = 0.5


def _parse_clean_limit_input(raw_text: str) -> Optional[dict[str, Any]]:
    """Parse target deletion count + optional order ('old') / cursor ('after:123').

    Examples: '10000', '10k', '500 old', 'all', '0 after:1500'
    """
    text = (raw_text or "").strip().lower()
    if not text:
        return None
    oldest_first = bool(re.search(r"\b(?:old|oldest|asc|start)\b", text))
    min_id = 0
    m_after = re.search(r"(?:after|from)\s*[:=]?\s*(\d+)", text)
    if m_after:
        min_id = int(m_after.group(1))
        text = text[:m_after.start()] + " " + text[m_after.end():]
    text = re.sub(r"\b(?:old|oldest|asc|start)\b", " ", text).strip()

    if not text or text in ("0", "all", "unlimited"):
        return {"delete_limit": None, "oldest_first": oldest_first, "min_id": min_id}

    m_num = re.search(r"^(\d+(?:\.\d+)?)\s*([km]?)$", text.replace(",", "").strip())
    if not m_num:
        return None
    val = float(m_num.group(1))
    suffix = m_num.group(2)
    if suffix == "k":
        val *= 1000
    elif suffix == "m":
        val *= 1_000_000
    count = int(round(val))
    if count <= 0:
        return {"delete_limit": None, "oldest_first": oldest_first, "min_id": min_id}
    return {"delete_limit": count, "oldest_first": oldest_first, "min_id": min_id}


def _clean_parse_patterns(rule: str, raw_filter: str) -> tuple[list[str], int]:
    """Parse keyword patterns or filename/extension + optional size cap (max_bytes)."""
    raw = (raw_filter or "").strip()
    if not raw or rule in ("duplicates", "service", "all"):
        return [], 0

    max_bytes = 0
    if rule == "filename":
        m_size = re.search(r"(?:<=|<|max\s*[:=]?)?\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb|b)\b", raw, re.I)
        if m_size:
            num = float(m_size.group(1))
            unit = m_size.group(2).lower()
            mult = {"b": 1, "kb": 1024, "mb": 1024 * 1024, "gb": 1024 * 1024 * 1024}[unit]
            max_bytes = int(num * mult)
            raw = (raw[:m_size.start()] + " " + raw[m_size.end():]).strip()

    if rule == "keyword":
        chunks = [c for c in re.split(r"\|\||\n+", raw) if c.strip()]
        if not chunks:
            chunks = [raw]
        patterns = [re.sub(r"\s+", " ", c).strip().lower() for c in chunks if c.strip()]
        return list(dict.fromkeys(patterns)), max_bytes

    chunks = [c.strip().lower() for c in re.split(r"[,|\n\s]+", raw) if c.strip()]
    return list(dict.fromkeys(chunks)), max_bytes


def _clean_extract_msg_meta(message: Any) -> dict[str, Any]:
    """Extract normalized text, filename, size, mime, IDs, and service flags."""
    mid = int(getattr(message, "id", 0) or 0)
    is_service = bool(isinstance(message, tl_types.MessageService) or getattr(message, "action", None) is not None)
    text = (getattr(message, "message", "") or "").strip()
    media = getattr(message, "media", None)

    is_file = False
    filename = ""
    file_size = 0
    mime = ""
    doc_id = None
    photo_id = None

    if isinstance(media, tl_types.MessageMediaPhoto):
        is_file = True
        photo_obj = getattr(media, "photo", None)
        photo_id = getattr(photo_obj, "id", None)
        mime = "image/jpeg"
    elif isinstance(media, tl_types.MessageMediaDocument):
        is_file = True
        doc = getattr(media, "document", None)
        doc_id = getattr(doc, "id", None)
        file_size = int(getattr(doc, "size", 0) or 0)
        mime = (getattr(doc, "mime_type", "") or "").lower()
        for attr in getattr(doc, "attributes", []) or []:
            if isinstance(attr, tl_types.DocumentAttributeFilename):
                filename = str(getattr(attr, "file_name", "") or "")
                break

    file_ext = os.path.splitext(filename.lower())[1] if filename else ""
    return {
        "id": mid,
        "is_service": is_service,
        "text": text,
        "is_file": is_file,
        "has_media": media is not None,
        "filename": filename,
        "file_ext": file_ext,
        "file_size": file_size,
        "mime": mime,
        "doc_id": doc_id,
        "photo_id": photo_id,
    }


def _clean_matches_scope(meta: dict[str, Any], scope: str) -> bool:
    if scope == "files":
        return bool(meta["is_file"])
    if scope == "text":
        return bool((not meta["is_file"]) and (meta["text"] or meta["is_service"]))
    return bool(meta["is_file"] or meta.get("has_media") or meta["text"] or meta["is_service"])


def _clean_build_dup_keys(meta: dict[str, Any], *, include_caption: bool = True) -> list[str]:
    """Build duplicate identity keys across Telegram media IDs, filename+size, and repeated text."""
    keys: list[str] = []
    if meta["doc_id"]:
        keys.append(f"doc:{meta['doc_id']}")
    if meta["photo_id"]:
        keys.append(f"photo:{meta['photo_id']}")
    if meta["is_file"] and meta["filename"] and meta["file_size"] > 0:
        keys.append(f"fname:{meta['filename'].strip().lower()}:{meta['file_size']}")
    if include_caption and meta["text"]:
        norm = re.sub(r"\s+", " ", meta["text"]).strip().lower()
        if len(norm) >= 24:
            digest = hashlib.sha1(norm.encode("utf-8", errors="ignore")).hexdigest()
            keys.append(f"txt:{digest}")
    return keys


def _clean_matches_rule(
    meta: dict[str, Any],
    *,
    rule: str,
    scope: str,
    patterns: Sequence[str],
    dup_seen: set[str],
    max_bytes: int = 0,
) -> bool:
    """Evaluate whether a single message/file satisfies the selected bulk-clean rule."""
    if rule == "service":
        return bool(meta["is_service"])
    if not _clean_matches_scope(meta, scope):
        return False

    if rule == "all":
        return True

    if rule == "keyword":
        if not patterns:
            return False
        haystack = re.sub(r"\s+", " ", f"{meta['text']} {meta['filename']}").strip().lower()
        return any(p in haystack for p in patterns)

    if rule == "duplicates":
        keys = _clean_build_dup_keys(meta, include_caption=(scope in ("both", "text")))
        if not keys:
            return False
        if any(k in dup_seen for k in keys):
            return True
        dup_seen.update(keys)
        return False

    if rule == "filename":
        if not meta["is_file"]:
            return False
        if max_bytes > 0 and meta["file_size"] > max_bytes:
            return False
        if not patterns:
            return max_bytes > 0
        fname_low = (meta["filename"] or "").lower()
        fext = meta["file_ext"]
        for pat in patterns:
            dot_pat = pat if pat.startswith(".") else f".{pat}"
            if (fext and fext == dot_pat) or (pat in fname_low):
                return True
        return False

    return False


def _clean_confirm_kb(token: str, target_limit: Optional[int], *, dry_done_count: Optional[int] = None) -> InlineKeyboardMarkup:
    m = InlineKeyboardMarkup(row_width=1)
    if dry_done_count is not None:
        m.add(InlineKeyboardButton(f"🗑 Now Delete {dry_done_count} Matched Items", callback_data=f"cln_exec_{token}"))
    else:
        lim_lbl = f"{target_limit}" if target_limit else "ALL"
        m.add(InlineKeyboardButton(f"🗑 Confirm & Start Bulk Delete (Limit: {lim_lbl})", callback_data=f"cln_exec_{token}"))
        m.add(InlineKeyboardButton("🧪 Dry-Run Count First (0 Deleted)", callback_data=f"cln_dry_{token}"))
    m.add(InlineKeyboardButton("❌ Cancel", callback_data=f"cln_cancel_{token}"))
    return m


def _format_clean_rule_summary(clean_cfg: dict[str, Any]) -> str:
    rule = clean_cfg.get("rule", "keyword")
    scope_map = {"both": "Msg + Files", "files": "Files Only", "text": "Text Only"}
    scope_lbl = scope_map.get(clean_cfg.get("scope", "both"), "Msg + Files")
    raw_pat = (clean_cfg.get("filter_raw") or "").strip()
    if rule == "keyword":
        short_pat = raw_pat[:45] + ("…" if len(raw_pat) > 45 else "")
        return f"Keyword '{short_pat}' ({scope_lbl})"
    if rule == "duplicates":
        return f"Duplicates / Repeats ({scope_lbl})"
    if rule == "filename":
        short_pat = raw_pat[:45] + ("…" if len(raw_pat) > 45 else "")
        return f"Filename/Ext '{short_pat}' ({scope_lbl})"
    if rule == "service":
        return "Service Messages"
    return f"ALL ({scope_lbl})"


def _store_clean_pending(cfg: dict[str, Any]) -> str:
    """Persist a pending /clean confirmation payload and cap in-memory tokens."""
    token = secrets.token_hex(4)
    _clean_pending[token] = cfg
    if len(_clean_pending) > 100:
        for old_k in list(_clean_pending.keys())[:-100]:
            _clean_pending.pop(old_k, None)
    return token


async def _delete_batch_resilient(
    client,
    entity,
    batch_ids: Sequence[int],
    *,
    chat_id: Optional[int] = None,
    panel: Optional[_LiveJobPanel] = None,
) -> tuple[int, int]:
    """Delete up to 100 messages at once, bisecting cleanly if a mixed batch has forbidden IDs."""
    ids = [int(mid) for mid in batch_ids if mid]
    if not ids:
        return 0, 0
    for attempt in range(3):
        if chat_id is not None and job_get(chat_id) == "stop":
            return 0, 0
        try:
            res = await client.delete_messages(entity, ids, revoke=True)
            if res is not None:
                items = res if isinstance(res, (list, tuple)) else [res]
                pts_vals = [getattr(item, "pts_count", None) for item in items]
                if pts_vals and all(v is not None for v in pts_vals) and sum(int(v) for v in pts_vals) == 0:
                    log.warning(
                        f"[clean] delete_messages returned pts_count=0 for {len(ids)} msg(s) "
                        f"(first={ids[0]}) — nothing deleted"
                    )
                    return 0, len(ids)
            return len(ids), 0
        except errors.FloodWaitError as e:
            if not await _flood_wait(e.seconds, chat_id=chat_id, panel=panel):
                return 0, 0
            if panel is not None:
                panel.set_phase("running", "")
        except errors.ChatAdminRequiredError as err:
            if getattr(entity, "broadcast", False):
                raise PermissionError("Admin delete permission is required in this channel.") from err
            if len(ids) == 1:
                log.debug(f"[clean] Cannot delete msg {ids[0]}: {err}")
                return 0, 1
            mid = len(ids) // 2
            d1, f1 = await _delete_batch_resilient(client, entity, ids[:mid], chat_id=chat_id, panel=panel)
            d2, f2 = await _delete_batch_resilient(client, entity, ids[mid:], chat_id=chat_id, panel=panel)
            return d1 + d2, f1 + f2
        except (errors.MessageDeleteForbiddenError, errors.MessageIdInvalidError) as err:
            if len(ids) == 1:
                log.debug(f"[clean] Cannot delete msg {ids[0]}: {err}")
                return 0, 1
            mid = len(ids) // 2
            d1, f1 = await _delete_batch_resilient(client, entity, ids[:mid], chat_id=chat_id, panel=panel)
            d2, f2 = await _delete_batch_resilient(client, entity, ids[mid:], chat_id=chat_id, panel=panel)
            return d1 + d2, f1 + f2
        except Exception as err:
            log.warning(f"[clean batch] attempt {attempt + 1}: {err}")
            if attempt == 2:
                if len(ids) > 1:
                    mid = len(ids) // 2
                    d1, f1 = await _delete_batch_resilient(client, entity, ids[:mid], chat_id=chat_id, panel=panel)
                    d2, f2 = await _delete_batch_resilient(client, entity, ids[mid:], chat_id=chat_id, panel=panel)
                    return d1 + d2, f1 + f2
                return 0, 1
            await asyncio.sleep(1.5)
    return 0, len(ids)


async def _preview_clean_samples(
    uid: int,
    chat_id: int,
    clean_cfg: dict[str, Any],
    status_msg_id: int,
) -> None:
    """Scan a small sample (<= 300 messages) to preview what /clean will delete before confirmation."""
    creds = _get_user_credentials(uid)
    if not creds:
        _bot_edit(chat_id, status_msg_id, "❌ You haven't logged in. Please run /login first.")
        return
    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, f"clnprev_{chat_id}",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            _bot_edit(chat_id, status_msg_id, "❌ Session expired or revoked. Please run /login again.")
            return
        try:
            entity = await _ensure_joined(client, clean_cfg["src"])
            src_title = getattr(entity, "title", None) or getattr(entity, "username", None) or clean_cfg.get("src_label") or clean_cfg["src"]
            clean_cfg["src_title"] = src_title
        except Exception as exc:
            _bot_edit(chat_id, status_msg_id, f"❌ Cannot open chat: <code>{_esc(str(exc))}</code>")
            return

        rule = clean_cfg.get("rule", "keyword")
        scope = clean_cfg.get("scope", "both")
        patterns = clean_cfg.get("patterns") or []
        max_bytes = int(clean_cfg.get("max_bytes") or 0)
        dup_seen: set[str] = set()
        samples: list[str] = []
        scanned = 0

        iter_kw: dict[str, Any] = {
            "limit": 300,
            "reverse": bool(clean_cfg.get("oldest_first", False)),
        }
        if clean_cfg.get("min_id"):
            iter_kw["min_id"] = int(clean_cfg["min_id"])

        try:
            async for msg in client.iter_messages(entity, **iter_kw):  # type: ignore
                scanned += 1
                meta = _clean_extract_msg_meta(msg)
                if _clean_matches_rule(meta, rule=rule, scope=scope, patterns=patterns, dup_seen=dup_seen, max_bytes=max_bytes):
                    tag = "FILE" if meta["is_file"] else ("SVC" if meta["is_service"] else "TEXT")
                    fn = meta["filename"] or (meta["text"].splitlines()[0] if meta["text"] else f"Msg {meta['id']}")
                    size_str = f" ({human_size(meta['file_size'])})" if meta["file_size"] > 0 else ""
                    snippet = _esc(fn[:45] + ("…" if len(fn) > 45 else ""))
                    samples.append(f"• <code>#{meta['id']}</code> [{tag}{size_str}]: {snippet}")
                    if len(samples) >= 5:
                        break
        except errors.FloodWaitError as fw:
            log.warning(f"[_preview_clean_samples] FloodWait {fw.seconds}s after scanning {scanned} msgs")
            if scanned == 0:
                _bot_edit(chat_id, status_msg_id, f"⏳ Telegram FloodWait ({fw.seconds}s). Please try /clean again shortly.")
                return
    except Exception as exc:
        log.exception(f"[_preview_clean_samples] {exc}")
        _bot_edit(chat_id, status_msg_id, f"❌ Bulk Cleaner preview error: <code>{_esc(str(exc))}</code>")
        return
    finally:
        try:
            await client.disconnect()  # type: ignore
        except Exception:
            pass

    token = _store_clean_pending(dict(clean_cfg, owner_uid=uid))

    order_lbl = "Oldest → Newest" if clean_cfg.get("oldest_first") else "Newest → Oldest"
    del_lim = clean_cfg.get("delete_limit")
    if samples:
        sample_block = "\n".join(samples)
    else:
        sample_block = (
            f"<i>No matches in first {scanned} messages — run Dry-Run or Start Bulk Delete to scan full chat history.</i>"
        )

    summary = (
        f"🧹 <b>Bulk Cleaner Preview</b>\n\n"
        f"📡 <b>Chat:</b> <code>{_esc(clean_cfg.get('src_title') or clean_cfg.get('src_label') or clean_cfg['src'])}</code>\n"
        f"🔍 <b>Rule:</b> <code>{_esc(_format_clean_rule_summary(clean_cfg))}</code>\n"
        f"🎯 <b>Delete Limit:</b> <code>{del_lim or 'ALL matches'}</code>  "
        f"(<code>{order_lbl}</code>)\n\n"
        f"<b>Sample matches (scanned {scanned} msgs, 0 deleted):</b>\n"
        f"{sample_block}\n\n"
        "⚠️ <b>Deleting removes messages permanently. Confirm below:</b>"
    )

    def _send_preview() -> None:
        if not bot:
            return
        kb = _clean_confirm_kb(token, del_lim)
        try:
            _bot_edit(chat_id, status_msg_id, summary, reply_markup=kb)
        except Exception:
            bot.send_message(
                chat_id, summary, parse_mode="HTML",
                reply_markup=kb,
            )

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _send_preview)


async def _bulk_clean_task(
    chat_id: int,
    clean_cfg: dict[str, Any],
    *,
    uid: int,
    status_msg_id: int,
    dry_run: bool = False,
) -> None:
    """Scan a chat/channel and delete (or dry-run count) matching msgs/files in batches of 100."""
    creds = _get_user_credentials(uid)
    if not creds:
        _bot_edit(chat_id, status_msg_id, "❌ You haven't logged in. Please run /login first.")
        return

    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, f"clean_{chat_id}",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    job_id = f"clean_{chat_id}_{int(time.time())}"
    stopped_early = False
    panel: Optional[_LiveJobPanel] = None

    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            _bot_edit(chat_id, status_msg_id, "❌ Session expired or revoked. Please run /login again.")
            return
        try:
            entity = await _ensure_joined(client, clean_cfg["src"])
            src_title = getattr(entity, "title", None) or getattr(entity, "username", None) or str(clean_cfg["src"])
            src_key = str(getattr(entity, "id", clean_cfg["src"]))
        except Exception as exc:
            _bot_edit(chat_id, status_msg_id, f"❌ Cannot open chat: <code>{_esc(str(exc))}</code>")
            return

        rule = clean_cfg.get("rule", "keyword")
        scope = clean_cfg.get("scope", "both")
        patterns = clean_cfg.get("patterns") or []
        max_bytes = int(clean_cfg.get("max_bytes") or 0)
        delete_limit: Optional[int] = clean_cfg.get("delete_limit")
        oldest_first = bool(clean_cfg.get("oldest_first", False))
        min_id = int(clean_cfg.get("min_id") or 0)

        filter_desc = _format_clean_rule_summary(clean_cfg)
        dl_job_create(job_id, chat_id, src_key, f"Clean ({'Dry' if dry_run else 'Del'}): {src_title}", status_msg_id, delete_limit or 0)

        panel = _LiveJobPanel(
            chat_id,
            status_msg_id,
            kind="clean",
            source_label=src_title,
            dest_label=filter_desc,
            limit=delete_limit,
            safe_checkpoint_id=min_id,
        )
        panel.set_phase(
            "running",
            "🧪 Dry-Run scan (counting matches only — 0 messages deleted)" if dry_run
            else f"Scanning & bulk deleting ({DELETE_BATCH_SIZE}/batch)…",
        )
        panel.start()
        await panel.flush(force=True)

        dup_seen: set[str] = set()
        batch_ids: list[int] = []
        matched = 0
        deleted = 0
        failed = 0
        skipped = 0
        scanned = 0
        last_mid = min_id
        last_item = "N/A"
        batch_delay = DELETE_BATCH_DELAY

        def _sync_clean_state(state: str = "running") -> None:
            panel.done = matched if dry_run else deleted
            panel.failed = failed
            panel.skipped = skipped
            panel.scanned = scanned
            panel.safe_checkpoint_id = last_mid
            panel.last_item = last_item
            dl_job_update(job_id, panel.done, failed, last_mid, last_item, state=state)
            if not dry_run and last_mid > 0:
                save_checkpoint(
                    chat_id, "clean", src_key, str(clean_cfg["src"]), src_title,
                    last_mid, sent_count=deleted, status=state, allow_rewind=True,
                )

        iter_kw: dict[str, Any] = {"limit": None, "reverse": oldest_first}
        if min_id > 0:
            iter_kw["min_id"] = min_id

        async for msg in client.iter_messages(entity, **iter_kw):  # type: ignore
            ctrl = await _check_job_control(chat_id, job_id, panel=panel)
            if ctrl == "stop":
                stopped_early = True
                break

            scanned += 1
            meta = _clean_extract_msg_meta(msg)
            mid = meta["id"]
            panel.current_msg_id = mid
            panel.scanned = scanned

            if _clean_matches_rule(meta, rule=rule, scope=scope, patterns=patterns, dup_seen=dup_seen, max_bytes=max_bytes):
                matched += 1
                last_item = meta["filename"] or (meta["text"][:40] if meta["text"] else f"Msg {mid}")
                panel.last_item = last_item

                if dry_run:
                    last_mid = mid
                    panel.done = matched
                    panel.safe_checkpoint_id = last_mid
                    if delete_limit and matched >= delete_limit:
                        break
                    if scanned % 100 == 0:
                        _sync_clean_state("running")
                else:
                    batch_ids.append(mid)
                    flush_batch = len(batch_ids) >= DELETE_BATCH_SIZE or bool(
                        delete_limit and (deleted + len(batch_ids)) >= delete_limit
                    )
                    if flush_batch:
                        batch_t0 = time.time()
                        d_ok, d_fail = await _delete_batch_resilient(
                            client, entity, batch_ids, chat_id=chat_id, panel=panel,
                        )
                        if (time.time() - batch_t0) > 10.0:
                            batch_delay = min(10.0, max(batch_delay * 2.0, 4.0))
                        deleted += d_ok
                        failed += d_fail
                        last_mid = batch_ids[-1]
                        batch_ids.clear()
                        _sync_clean_state("running")
                        if job_get(chat_id) == "stop":
                            stopped_early = True
                            break
                        if delete_limit and deleted >= delete_limit:
                            break
                        if not await _cancellable_sleep(chat_id, batch_delay):
                            stopped_early = True
                            break
            else:
                skipped += 1
                panel.skipped = skipped
                if not batch_ids:
                    last_mid = mid
                    panel.safe_checkpoint_id = last_mid
                if scanned % 200 == 0:
                    _sync_clean_state("running")

        if batch_ids and not dry_run and not stopped_early:
            if delete_limit and (deleted + len(batch_ids)) > delete_limit:
                batch_ids = batch_ids[: max(0, delete_limit - deleted)]
            if batch_ids:
                d_ok, d_fail = await _delete_batch_resilient(
                    client, entity, batch_ids, chat_id=chat_id, panel=panel,
                )
                deleted += d_ok
                failed += d_fail
                last_mid = batch_ids[-1]
                batch_ids.clear()

        if stopped_early:
            _sync_clean_state("stopped")
            await panel.stop("stopped", f"Cut-off at Msg ID {last_mid}.")
            _bot_send(
                chat_id,
                f"⏹ <b>Bulk Cleaner stopped.</b>\n\n"
                f"📡 Chat: <code>{_esc(src_title)}</code>\n"
                f"🔎 Scanned: <code>{scanned}</code>\n"
                f"🗑 {'Matched (Dry-Run)' if dry_run else 'Deleted'}: <code>{matched if dry_run else deleted}</code>  "
                f"❌ Failed: <code>{failed}</code>\n"
                f"🔖 Cut-off Msg ID: <code>{last_mid}</code>",
            )
            return

        _sync_clean_state("done")
        if dry_run:
            await panel.stop("done", f"Dry-Run done — matched {matched} of {scanned} scanned (0 deleted).")
            exec_token = _store_clean_pending(dict(clean_cfg, owner_uid=uid, src_title=src_title)) if matched > 0 else ""
            _bot_send(
                chat_id,
                f"🧪 <b>Dry-Run Complete (0 Deleted)</b>\n\n"
                f"📡 Chat: <code>{_esc(src_title)}</code>\n"
                f"🔍 Rule: <code>{_esc(filter_desc)}</code>\n"
                f"🔎 Scanned: <code>{scanned}</code>\n"
                f"🎯 Matched ready to delete: <code>{matched}</code>\n\n"
                + ("Click below to execute this deletion now:" if matched > 0 else "No matching messages/files found."),
            )
            if matched > 0 and bot and exec_token:
                bot.send_message(
                    chat_id,
                    f"Ready to delete <b>{matched}</b> matched items in <code>{_esc(src_title)}</code>?",
                    parse_mode="HTML",
                    reply_markup=_clean_confirm_kb(exec_token, delete_limit, dry_done_count=matched),
                )
        else:
            await panel.stop("done", f"Bulk clean finished. Deleted {deleted} items.")
            perm_hint = (
                "\n\nℹ️ <i>0 messages deleted — messages may already be deleted, or you lack admin delete rights in this chat.</i>"
                if deleted == 0 and failed > 0
                else ""
            )
            _bot_send(
                chat_id,
                f"🏁 <b>Bulk Clean Complete!</b>\n\n"
                f"📡 Chat: <code>{_esc(src_title)}</code>\n"
                f"🔍 Rule: <code>{_esc(filter_desc)}</code>\n"
                f"🔎 Scanned: <code>{scanned}</code>\n"
                f"🗑 Deleted: <code>{deleted}</code>\n"
                f"❌ Forbidden/Failed: <code>{failed}</code>\n"
                f"⏭ Kept/Skipped: <code>{skipped}</code>\n"
                f"🔖 Last Msg ID: <code>{last_mid}</code>"
                f"{perm_hint}",
            )
    except Exception as exc:
        log.error(f"[_bulk_clean_task] {exc}")
        err_mid = last_mid if "last_mid" in locals() else 0
        err_done = (matched if dry_run else deleted) if "deleted" in locals() else 0
        err_fail = failed if "failed" in locals() else 0
        if panel is not None:
            panel.done = err_done
            panel.failed = err_fail
            panel.safe_checkpoint_id = err_mid
            await panel.stop("failed", f"Cut-off at Msg ID {err_mid}: {str(exc)[:120]}")
        _bot_send(chat_id, f"❌ Bulk Cleaner error: <code>{_esc(str(exc))}</code>")
        dl_job_update(job_id, err_done, err_fail, err_mid, f"error: {exc}", "failed")
    finally:
        if panel is not None and not panel._stopped:
            try:
                await panel.stop(panel.phase or "stopped", panel.note)
            except Exception:
                pass
        job_clear(chat_id)
        try:
            await client.disconnect()  # type: ignore
        except Exception:
            pass


async def _skip_fwd_task(chat_id: int, src: str, count: int, status_msg_id: int) -> None:
    creds = _get_user_credentials(chat_id)
    if not creds:
        _bot_edit(chat_id, status_msg_id, "❌ You haven't logged in. Please run /login first.")
        return
    api_id, api_hash, session_string = creds
    client = _make_task_client(
        api_id, api_hash, "skipfwd",
        session_string=session_string,
        connection_retries=5, auto_reconnect=True,
    )
    try:
        await _connect_and_warmup(client)
        if not await client.is_user_authorized():
            _bot_edit(chat_id, status_msg_id, "❌ Session expired or revoked. Please run /login again.")
            return

        try:
            entity = await _ensure_joined(client, src)
            src_title = getattr(entity, "title", None) or str(src)
            src_key = str(getattr(entity, "id", src))
        except Exception as e:
            _bot_edit(chat_id, status_msg_id, f"❌ Cannot resolve source `{src}`: {e}")
            return

        _bot_edit(chat_id, status_msg_id, f"⏳ <b>Marking the latest {count} messages of {_esc(src_title)} as forwarded...</b>")

        ids_to_mark = []
        async for msg in client.iter_messages(entity, limit=count):  # type: ignore
            if msg.media:
                ids_to_mark.append(msg.id)
        mark_msgs_processed(src_key, ids_to_mark, "forward")
        marked = len(ids_to_mark)

        _bot_edit(
            chat_id, status_msg_id,
            f"✅ <b>Success!</b>\n\n"
            f"Processed the latest messages from <code>{_esc(src_title)}</code>.\n"
            f"Marked <code>{marked}</code> media messages as sent.\n"
            f"The forwarder will skip them on the next run."
        )
    except Exception as e:
        log.error(f"[skip_fwd_task] {e}")
        _bot_edit(chat_id, status_msg_id, f"❌ Error: <code>{_esc(str(e))}</code>")
    finally:
        await client.disconnect()  # type: ignore
# ══════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════

def main() -> None:
    _restore_from_gdrive()
    init_db()
    _start_extraction_workers()
    _start_gdrive_backup_manager()
    log.info("All-in-One Media & Cloud Tool v5.0")
    log.info("New in v5: approval workflow, unlimited admin, /pause /resume /stop,")
    log.info("           batch cooldown, DB-backed progress, fixed entity resolution")
    run_bot()


if __name__ == "__main__":
    # Register shutdown hook to flush Google Drive write cache on exit
    if os.path.exists("/content"):
        import atexit
        def _flush_gdrive_on_exit():
            try:
                from google.colab import drive  # type: ignore
                log.info("[shutdown] Flushing Google Drive writes to prevent data loss...")
                drive.flush_and_unmount()
                log.info("[shutdown] Google Drive flushed successfully.")
            except Exception as exc:
                log.warning(f"[shutdown] Failed to flush Google Drive: {exc}")
        atexit.register(_flush_gdrive_on_exit)
    # If in Colab, make sure cryptg is installed to prevent connection timeouts/drops during large file uploads
    if os.path.exists("/content"):
        try:
            import cryptg
            _ = cryptg
        except ImportError:
            import subprocess
            log.info("[startup] cryptg is missing, installing it to speed up transfers...")
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", "cryptg"])

                import cryptg
                _ = cryptg
                log.info("[startup] cryptg installed successfully.")
            except Exception as exc:
                log.warning(f"[startup] Failed to install cryptg: {exc}")

    main()