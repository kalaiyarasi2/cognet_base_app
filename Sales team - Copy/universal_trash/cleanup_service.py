import os
import time
import asyncio
import fnmatch
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .config import (
    TRASH_ROOT_PATH,
    TRASH_RETENTION_HOURS,
    CLEANUP_INTERVAL_HOURS,
    CLEANUP_WATCH_DIRS,
    CLEANUP_PROTECTED_EXT,
    CLEANUP_PROTECTED_PATTERNS,
    CLEANUP_SKIP_DIRS,
    CLEANUP_DRY_RUN,
)
from .trash_manager import logger

_active_task: Optional[asyncio.Task] = None
_active_thread: Optional[threading.Thread] = None


def _is_protected(file_path: Path) -> bool:
    """Return True if a file should never be deleted based on extension, dotfile name, or glob pattern."""
    name_lower = file_path.name.lower()
    suffix_lower = file_path.suffix.lower()

    if suffix_lower and suffix_lower in CLEANUP_PROTECTED_EXT:
        return True
    if name_lower in CLEANUP_PROTECTED_EXT:
        return True
    for pattern in CLEANUP_PROTECTED_PATTERNS:
        if fnmatch.fnmatch(name_lower, pattern):
            return True
    return False


def _get_effective_timestamp(stat_result: os.stat_result) -> datetime:
    """
    Use the more recent of mtime and ctime on Windows so files unpacked from ZIPs or copied
    with preserved historical mtimes are not deleted before their retention window expires.
    """
    ts = max(stat_result.st_mtime, stat_result.st_ctime) if os.name == "nt" else stat_result.st_mtime
    return datetime.fromtimestamp(ts)


def sweep_watch_dirs(dry_run: Optional[bool] = None) -> dict:
    """
    Directly scans specified watch directories and deletes files older than TRASH_RETENTION_HOURS.
    """
    is_dry_run = CLEANUP_DRY_RUN if dry_run is None else bool(dry_run)
    logger.info("Starting direct sweep of watched directories...")
    now = datetime.now()
    cutoff_time = now - timedelta(hours=TRASH_RETENTION_HOURS)

    total_swept = 0
    total_missing = 0
    total_deleted = 0
    total_kept = 0
    total_protected = 0
    total_locked = 0
    total_empty_dirs_removed = 0

    for watch_dir in CLEANUP_WATCH_DIRS:
        if not watch_dir.exists() or not watch_dir.is_dir():
            total_missing += 1
            logger.debug(f"Watch dir does not exist yet, skipping: {watch_dir}")
            continue

        total_swept += 1

        for root, dirs, files in os.walk(watch_dir, topdown=False):
            current_dir = Path(root)
            try:
                rel_parts = current_dir.relative_to(watch_dir).parts
            except ValueError:
                rel_parts = current_dir.parts

            if any(part.lower() in CLEANUP_SKIP_DIRS for part in rel_parts):
                continue

            for file in files:
                file_path = current_dir / file

                if _is_protected(file_path):
                    total_protected += 1
                    continue

                try:
                    effective_time = _get_effective_timestamp(file_path.stat())
                    if effective_time < cutoff_time:
                        if not is_dry_run:
                            file_path.unlink()
                        total_deleted += 1
                        dry_prefix = "[DRY-RUN] Would delete" if is_dry_run else "Deleted"
                        logger.debug(f"{dry_prefix} stale file: {file_path}")
                    else:
                        total_kept += 1
                except PermissionError:
                    total_locked += 1
                    logger.warning(f"File locked, skipping: {file_path}")
                except FileNotFoundError:
                    pass
                except Exception as e:
                    logger.error(f"Failed to check/delete {file_path}: {e}")

            # Remove empty subdirectories, but never the watched root folder itself
            if current_dir != watch_dir:
                try:
                    if not any(current_dir.iterdir()):
                        if not is_dry_run:
                            current_dir.rmdir()
                        total_empty_dirs_removed += 1
                        logger.debug(
                            f"{'[DRY-RUN] Would remove' if is_dry_run else 'Removed'} empty directory: {current_dir}"
                        )
                except Exception:
                    pass

    summary = {
        "dirs_swept": total_swept,
        "dirs_missing": total_missing,
        "deleted": total_deleted,
        "kept": total_kept,
        "protected": total_protected,
        "locked": total_locked,
        "empty_dirs_removed": total_empty_dirs_removed,
        "dry_run": is_dry_run,
    }
    logger.info(
        f"Sweep summary -> Dirs swept: {total_swept} (missing: {total_missing}) | "
        f"Deleted: {total_deleted} | Kept: {total_kept} | Protected: {total_protected} | "
        f"Locked: {total_locked} | Empty dirs removed: {total_empty_dirs_removed} | Dry-run: {is_dry_run}"
    )
    return summary


def perform_cleanup(dry_run: Optional[bool] = None) -> dict:
    """
    Synchronous function that scans the universal trash directory, deletes files older than
    TRASH_RETENTION_HOURS, and removes empty directories. Respects CLEANUP_DRY_RUN.
    """
    is_dry_run = CLEANUP_DRY_RUN if dry_run is None else bool(dry_run)
    logger.info("Universal Trash Cleanup Started")

    trash_root = Path(TRASH_ROOT_PATH)
    if not trash_root.exists():
        logger.info(f"Trash root {trash_root} does not exist. Skipping cleanup.")
        return {
            "files_scanned": 0,
            "files_deleted": 0,
            "files_skipped": 0,
            "errors": 0,
            "dry_run": is_dry_run,
        }

    now = datetime.now()
    cutoff_time = now - timedelta(hours=TRASH_RETENTION_HOURS)

    files_scanned = 0
    files_deleted = 0
    files_skipped = 0
    errors = 0

    for root, dirs, files in os.walk(trash_root, topdown=False):
        current_dir = Path(root)

        for file in files:
            files_scanned += 1
            file_path = current_dir / file

            try:
                effective_time = _get_effective_timestamp(file_path.stat())

                if effective_time < cutoff_time:
                    if not is_dry_run:
                        file_path.unlink()
                    files_deleted += 1
                    dry_prefix = "[DRY-RUN] Would delete" if is_dry_run else "Deleted"
                    logger.debug(f"{dry_prefix} old trash file: {file_path}")
                else:
                    files_skipped += 1
            except FileNotFoundError:
                pass
            except Exception as e:
                logger.error(f"Failed to delete trash file {file_path}: {e}")
                errors += 1

        # Remove empty directories inside trash root, never the root itself
        if current_dir != trash_root:
            try:
                if not any(current_dir.iterdir()):
                    if not is_dry_run:
                        current_dir.rmdir()
                    logger.debug(
                        f"{'[DRY-RUN] Would remove' if is_dry_run else 'Removed'} empty trash directory: {current_dir}"
                    )
            except Exception:
                pass

    logger.info(f"Files Scanned: {files_scanned}")
    logger.info(f"Files Deleted: {files_deleted}{' (DRY-RUN)' if is_dry_run else ''}")
    logger.info(f"Files Skipped: {files_skipped}")
    if errors > 0:
        logger.warning(f"Errors encountered during cleanup: {errors}")
    logger.info("Cleanup Completed")

    return {
        "files_scanned": files_scanned,
        "files_deleted": files_deleted,
        "files_skipped": files_skipped,
        "errors": errors,
        "dry_run": is_dry_run,
    }


def _run_cleanup_once():
    sweep_watch_dirs()
    perform_cleanup()


async def cleanup_loop():
    """
    Background asyncio task that periodically runs the cleanup logic.
    """
    logger.info(
        f"Universal Trash background cleanup service started. "
        f"Interval: {CLEANUP_INTERVAL_HOURS}h, Retention: {TRASH_RETENTION_HOURS}h, Dry-run: {CLEANUP_DRY_RUN}"
    )

    while True:
        try:
            await asyncio.to_thread(sweep_watch_dirs)
            await asyncio.to_thread(perform_cleanup)
        except asyncio.CancelledError:
            logger.info("Universal Trash cleanup task cancelled.")
            break
        except Exception as e:
            logger.error(f"Error in Universal Trash cleanup loop: {e}")

        await asyncio.sleep(CLEANUP_INTERVAL_HOURS * 3600)


def _threaded_cleanup_loop():
    """
    Background daemon thread loop for synchronous/standalone callers without an asyncio loop.
    """
    logger.info(
        f"Universal Trash threaded cleanup service started. "
        f"Interval: {CLEANUP_INTERVAL_HOURS}h, Retention: {TRASH_RETENTION_HOURS}h, Dry-run: {CLEANUP_DRY_RUN}"
    )
    while True:
        try:
            _run_cleanup_once()
        except Exception as e:
            logger.error(f"Error in Universal Trash threaded cleanup loop: {e}")
        time.sleep(CLEANUP_INTERVAL_HOURS * 3600)


def start_threaded_cleanup_service() -> threading.Thread:
    global _active_thread
    if _active_thread is not None and _active_thread.is_alive():
        logger.info("Universal Trash threaded cleanup service already running.")
        return _active_thread
    _active_thread = threading.Thread(
        target=_threaded_cleanup_loop,
        daemon=True,
        name="UniversalTrashCleanupThread",
    )
    _active_thread.start()
    return _active_thread


def start_cleanup_service():
    """
    Spawns the background cleanup service.
    Uses an asyncio.Task when called inside a running event loop, or falls back to
    a daemon thread when called from synchronous startup hooks.
    """
    global _active_task
    try:
        loop = asyncio.get_running_loop()
        if _active_task is not None and not _active_task.done():
            logger.info("Universal Trash asyncio cleanup service already running.")
            return _active_task
        _active_task = loop.create_task(cleanup_loop())
        return _active_task
    except RuntimeError:
        return start_threaded_cleanup_service()


start_scheduled_cleanup = start_cleanup_service

if __name__ == "__main__":
    _run_cleanup_once()
