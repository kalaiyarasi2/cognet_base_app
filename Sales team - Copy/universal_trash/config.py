import os
from pathlib import Path
from dotenv import load_dotenv

# Workspace root: Sales team - Copy
WORKSPACE_DIR = Path(__file__).resolve().parent.parent

# Look for .env in WORKSPACE_DIR, Gpu_server, then parent
env_path = WORKSPACE_DIR / ".env"
if not env_path.exists():
    env_path = WORKSPACE_DIR / "Gpu_server" / ".env"
if not env_path.exists():
    env_path = WORKSPACE_DIR.parent / ".env"
if env_path.exists():
    load_dotenv(env_path, override=False)

# Configure trash root path (always resolve relative paths against WORKSPACE_DIR)
_raw_trash_root = os.getenv("TRASH_ROOT_PATH", "").strip()
if _raw_trash_root:
    _trash_path = Path(_raw_trash_root)
    TRASH_ROOT_PATH = str(_trash_path if _trash_path.is_absolute() else (WORKSPACE_DIR / _trash_path).resolve())
else:
    TRASH_ROOT_PATH = str((WORKSPACE_DIR / "universal_trash_bin").resolve())

# Retention in hours (prefer TRASH_RETENTION_HOURS, fallback to legacy TRASH_RETENTION_DAYS, default 48h)
_env_hours = os.getenv("TRASH_RETENTION_HOURS", "").strip()
_env_days = os.getenv("TRASH_RETENTION_DAYS", "").strip()
if _env_hours:
    TRASH_RETENTION_HOURS = int(_env_hours)
elif _env_days:
    TRASH_RETENTION_HOURS = int(_env_days) * 24
else:
    TRASH_RETENTION_HOURS = 48

# Legacy aliases for backwards compatibility with older callers
TRASH_RETENTION_DAYS = TRASH_RETENTION_HOURS / 24.0
CLEANUP_INTERVAL_HOURS = int(os.getenv("CLEANUP_INTERVAL_HOURS", "1"))
CLEANUP_INTERVAL = CLEANUP_INTERVAL_HOURS * 3600
CLEANUP_DRY_RUN = os.getenv("CLEANUP_DRY_RUN", "true").strip().lower() == "true"

# Parse, resolve, and deduplicate watched directories
_watch_dirs_str = os.getenv("CLEANUP_WATCH_DIRS", "")
_seen_watch_dirs: set[Path] = set()
CLEANUP_WATCH_DIRS: list[Path] = []
for _entry in _watch_dirs_str.split(";"):
    _entry = _entry.strip()
    if not _entry:
        continue
    _p = Path(_entry)
    _resolved = _p.resolve() if _p.is_absolute() else (WORKSPACE_DIR / _p).resolve()
    if _resolved not in _seen_watch_dirs:
        _seen_watch_dirs.add(_resolved)
        CLEANUP_WATCH_DIRS.append(_resolved)

# Protected extensions and dotfile names (matched against both suffix and full filename)
_protected_ext_str = os.getenv(
    "CLEANUP_PROTECTED_EXT",
    ".py;.pyc;.db;.db-wal;.db-shm;.env;.gitkeep",
)
CLEANUP_PROTECTED_EXT = {
    ext.strip().lower() for ext in _protected_ext_str.split(";") if ext.strip()
}

# Protected filename glob patterns (case-insensitive fnmatch against filename)
_protected_patterns_str = os.getenv(
    "CLEANUP_PROTECTED_PATTERNS",
    "processed_ids_*.json;.gitkeep;.env;*.db;*.db-wal;*.db-shm",
)
CLEANUP_PROTECTED_PATTERNS = {
    pat.strip().lower() for pat in _protected_patterns_str.split(";") if pat.strip()
}

# Directory names never traversed or deleted during sweeps
CLEANUP_SKIP_DIRS = {"__pycache__", ".git"}

# Ensure the root trash path exists
Path(TRASH_ROOT_PATH).mkdir(parents=True, exist_ok=True)
