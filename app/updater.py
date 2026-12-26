#!/usr/bin/env python3
"""Project Kestrel — stdlib-only update checker, verifier, and safe applier."""

from __future__ import annotations

import datetime
import hmac
import hashlib
import json
import ntpath
import os
import pathlib
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Callable, Mapping

APP_VERSION = "1.2.0"
GITHUB_REPO = "Smartpanda/project-kestrel"
CACHE_FILENAME = "update_check.json"
UPDATE_LOCK_FILENAME = "update.lock"
UPDATE_LOCK_STALE_S = 600.0
CACHE_TTL_S = 21600.0
API_TIMEOUT_S = 1.4
DOWNLOAD_TIMEOUT_S = 30.0
GIT_STATUS_TIMEOUT_S = 3.0
GIT_CMD_TIMEOUT_S = 30.0
MAX_MANIFEST_BYTES = 1 * 1024 * 1024
MAX_ASSET_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 4096
MAX_EXTRACT_TOTAL_BYTES = 250 * 1024 * 1024
_COPY_CHUNK_BYTES = 65536
_APPLY_THREAD_LOCK = threading.Lock()

_ALLOWED_GITHUB_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "raw.githubusercontent.com",
        "codeload.github.com",
    }
)
_PRESERVED_RUN_FILES = frozenset({"dyad_state.json", "pairing_token", "OPS_LOG.md"})
_SEMVER_RE = re.compile(
    r"^[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_SAFE_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_checked_ts(raw: Any) -> float | None:
    if isinstance(raw, (int, float)):
        return float(raw)
    if not isinstance(raw, str) or not raw.strip():
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def parse_semver(raw: Any) -> tuple[int, int, int] | None:
    """Parse semver with optional leading v/V and pre-release/build suffixes."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    m = _SEMVER_RE.fullmatch(s)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest: Any, current: str = APP_VERSION) -> bool:
    """Return True iff latest parses to a strictly higher (major, minor, patch)."""
    lat = parse_semver(latest)
    cur = parse_semver(current)
    if lat is None or cur is None:
        return False
    return lat > cur


def _find_git_root(app_dir: pathlib.Path | str | None) -> pathlib.Path | None:
    base = (
        pathlib.Path(app_dir).resolve()
        if app_dir is not None
        else pathlib.Path(__file__).resolve().parent
    )
    if (base / ".git").exists():
        return base
    if base.name == "app" and (base.parent / ".git").exists():
        return base.parent
    return None


def detect_install_mode(
    app_dir: pathlib.Path | str | None = None,
    *,
    frozen: bool | None = None,
    executable: str | None = None,
) -> dict[str, Any]:
    """Detect install mode: frozen_exe, git, or portable, plus git dirty state."""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if is_frozen:
        return {
            "install_mode": "frozen_exe",
            "git_checkout": False,
            "git_dirty": False,
            "can_auto_apply": True,
            "apply_hint": "Download verified release binary and swap in place.",
        }

    git_root = _find_git_root(app_dir)
    if git_root is not None:
        git_dirty = False
        can_apply = False
        hint = "Git checkout detected. Fast-forward update via git fetch --tags && git merge --ff-only."
        try:
            proc = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(git_root),
                capture_output=True,
                text=True,
                timeout=GIT_STATUS_TIMEOUT_S,
                check=False,
            )
            if proc.returncode == 0:
                git_dirty = bool(proc.stdout.strip())
                can_apply = not git_dirty
                if git_dirty:
                    hint = (
                        "Working tree has uncommitted changes. Commit or stash before updating "
                        "(git pull --ff-only)."
                    )
            else:
                hint = "Git checkout detected, but git status failed; update manually."
        except (OSError, subprocess.TimeoutExpired):
            hint = "Git checkout detected, but git status timed out or failed; update manually."
        return {
            "install_mode": "git",
            "git_checkout": True,
            "git_dirty": git_dirty,
            "can_auto_apply": can_apply,
            "apply_hint": hint,
        }

    return {
        "install_mode": "portable",
        "git_checkout": False,
        "git_dirty": False,
        "can_auto_apply": True,
        "apply_hint": "Download verified release archive and extract over portable install.",
    }


def _select_release_assets(
    release: Mapping[str, Any], *, frozen: bool
) -> tuple[str, str, str]:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return "", "", ""

    checksums_url = ""
    candidates: list[tuple[int, str, str]] = []
    plat = sys.platform

    for item in assets:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        if not name or not url:
            continue
        low = name.lower()
        if low == "sha256sums.txt":
            checksums_url = url
            continue
        if not checksums_url and "sha256sums" in low and low.endswith(".txt"):
            checksums_url = url
            continue

        score = -1
        if frozen:
            if plat == "win32":
                if low.endswith(".exe"):
                    score = 100
                elif low.endswith(".zip") and ("win" in low or "windows" in low):
                    score = 80
                elif low.endswith(".zip"):
                    score = 20
            elif plat == "darwin":
                if low.endswith(".zip") and ("mac" in low or "darwin" in low):
                    score = 100
                elif low.endswith(".zip"):
                    score = 30
            else:
                if low.endswith(".zip") and "linux" in low:
                    score = 100
                elif low.endswith(".zip"):
                    score = 30
        else:
            if low.endswith(".zip"):
                if "portable" in low:
                    score = 100
                elif "kestrel" in low:
                    score = 80
                else:
                    score = 50
        if score >= 0:
            candidates.append((score, name, url))

    if not candidates:
        return "", "", checksums_url
    candidates.sort(key=lambda t: (-t[0], t[1]))
    _, best_name, best_url = candidates[0]
    return best_name, best_url, checksums_url


def _base_check_result(
    mode: Mapping[str, Any],
    *,
    current_version: str,
    ok: bool = True,
    disabled: bool = False,
    cached: bool = False,
    error: str = "",
) -> dict[str, Any]:
    return {
        "ok": ok,
        "disabled": disabled,
        "install_mode": str(mode["install_mode"]),
        "git_checkout": bool(mode["git_checkout"]),
        "git_dirty": bool(mode["git_dirty"]),
        "can_auto_apply": bool(mode["can_auto_apply"]),
        "current_version": current_version,
        "latest_version": "",
        "tag_name": "",
        "update_available": False,
        "release_url": "",
        "asset_name": "",
        "asset_url": "",
        "checksums_url": "",
        "published_at": "",
        "checked_at": "",
        "apply_hint": str(mode["apply_hint"]),
        "cached": cached,
        "error": error,
    }


def _read_cache(cache_path: pathlib.Path) -> dict[str, Any] | None:
    if not cache_path.exists():
        return None
    try:
        raw = cache_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    try:
        corrupt_path = cache_path.with_name(cache_path.name + ".corrupt")
        os.replace(str(cache_path), str(corrupt_path))
    except OSError:
        pass
    return None


def _write_cache(cache_path: pathlib.Path, payload: Mapping[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".update_check.", dir=str(cache_path.parent)
        )
        tmp_path = pathlib.Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, separators=(",", ":"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, cache_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    except OSError:
        return


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if proc.returncode != 0:
                return True
            return f'"{int(pid)}"' in (proc.stdout or "")
        except (OSError, subprocess.TimeoutExpired):
            return True
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_stale_lock(lock_path: pathlib.Path, stale_s: float = UPDATE_LOCK_STALE_S) -> bool:
    try:
        raw = lock_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return True
        ts = data.get("ts")
        if not isinstance(ts, (int, float)) or (time.time() - float(ts)) > stale_s:
            return True
        pid = data.get("pid")
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and pid != os.getpid():
            if not _pid_is_alive(pid):
                return True
        return False
    except FileNotFoundError:
        return True
    except (OSError, json.JSONDecodeError, ValueError):
        try:
            return (time.time() - lock_path.stat().st_mtime) > stale_s
        except OSError:
            return True


def _acquire_update_lock(
    run_path: pathlib.Path,
    *,
    thread_lock: threading.Lock | None = None,
    stale_s: float = UPDATE_LOCK_STALE_S,
) -> tuple[bool, pathlib.Path, threading.Lock]:
    tlock = _APPLY_THREAD_LOCK if thread_lock is None else thread_lock
    lock_path = run_path / UPDATE_LOCK_FILENAME
    if not tlock.acquire(blocking=False):
        return False, lock_path, tlock
    try:
        run_path.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "ts": time.time()}, separators=(",", ":")).encode("utf-8")
        for attempt in range(2):
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                try:
                    os.write(fd, payload)
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return True, lock_path, tlock
            except FileExistsError:
                if attempt == 0 and _is_stale_lock(lock_path, stale_s=stale_s):
                    try:
                        lock_path.unlink(missing_ok=True)
                    except OSError:
                        break
                    continue
                break
    except OSError:
        pass
    tlock.release()
    return False, lock_path, tlock


def _release_update_lock(lock_path: pathlib.Path, thread_lock: threading.Lock) -> None:
    try:
        lock_path.unlink(missing_ok=True)
    except OSError:
        pass
    finally:
        if thread_lock.locked():
            thread_lock.release()


class _SafeHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect hop pre-request against the HTTPS host allowlist."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not _is_allowed_release_url(newurl):
            raise ValueError(f"Blocked redirect to untrusted URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_safe_opener() -> Callable[..., Any]:
    return urllib.request.build_opener(_SafeHttpsRedirectHandler()).open


def check_for_update(
    run_dir: pathlib.Path | str,
    *,
    force: bool = False,
    current_version: str = APP_VERSION,
    api_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    env: Mapping[str, str] | None = None,
    app_dir: pathlib.Path | str | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
) -> dict[str, Any]:
    """Check GitHub Releases for a newer version with 6h TTL cache and fail-open behavior."""
    env_map = os.environ if env is None else env
    mode = detect_install_mode(app_dir=app_dir, frozen=frozen, executable=executable)

    no_check = str(env_map.get("KESTREL_NO_UPDATE_CHECK") or "").strip().lower()
    if no_check in ("1", "true", "yes"):
        return _base_check_result(
            mode,
            current_version=current_version,
            ok=True,
            disabled=True,
            cached=False,
            error="",
        )

    cache_path = pathlib.Path(run_dir) / CACHE_FILENAME
    now_epoch = time.time()
    if not force and cache_path.is_file():
        cached_data = _read_cache(cache_path)
        if cached_data is not None and cached_data.get("ok") is True:
            checked_ts = _parse_checked_ts(cached_data.get("checked_at"))
            if checked_ts is not None and 0 <= (now_epoch - checked_ts) < CACHE_TTL_S:
                res = _base_check_result(
                    mode,
                    current_version=current_version,
                    ok=True,
                    disabled=False,
                    cached=True,
                    error="",
                )
                latest_ver = str(cached_data.get("latest_version") or "")
                tag_name = str(cached_data.get("tag_name") or "")
                res.update(
                    {
                        "latest_version": latest_ver,
                        "tag_name": tag_name,
                        "update_available": is_newer_version(
                            tag_name or latest_ver, current_version
                        ),
                        "release_url": str(cached_data.get("release_url") or ""),
                        "asset_name": str(cached_data.get("asset_name") or ""),
                        "asset_url": str(cached_data.get("asset_url") or ""),
                        "checksums_url": str(cached_data.get("checksums_url") or ""),
                        "published_at": str(cached_data.get("published_at") or ""),
                        "checked_at": str(cached_data.get("checked_at") or ""),
                    }
                )
                return res

    url = api_url or f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"project-kestrel/{current_version}",
        },
    )
    open_fn = _build_safe_opener() if opener is None else opener
    checked_at = _utc_now_iso()
    try:
        with open_fn(req, timeout=API_TIMEOUT_S) as resp:
            raw_body = resp.read(MAX_MANIFEST_BYTES)
        release = json.loads(raw_body.decode("utf-8"))
        if not isinstance(release, dict):
            raise ValueError("Release payload is not a JSON object.")
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        res = _base_check_result(
            mode,
            current_version=current_version,
            ok=False,
            disabled=False,
            cached=False,
            error=str(exc),
        )
        res["checked_at"] = checked_at
        return res

    tag_name = str(release.get("tag_name") or "").strip()
    latest_ver = tag_name.lstrip("vV") if tag_name else ""
    is_frozen = mode["install_mode"] == "frozen_exe"
    asset_name, asset_url, checksums_url = _select_release_assets(
        release, frozen=is_frozen
    )
    res = _base_check_result(
        mode,
        current_version=current_version,
        ok=True,
        disabled=False,
        cached=False,
        error="",
    )
    res.update(
        {
            "latest_version": latest_ver,
            "tag_name": tag_name,
            "update_available": is_newer_version(tag_name or latest_ver, current_version),
            "release_url": str(release.get("html_url") or ""),
            "asset_name": asset_name,
            "asset_url": asset_url,
            "checksums_url": checksums_url,
            "published_at": str(release.get("published_at") or ""),
            "checked_at": checked_at,
        }
    )
    _write_cache(cache_path, res)
    return res


def _sha256_file(file_path: pathlib.Path | str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_sha256_manifest(
    manifest_text: str, asset_name: str, file_path: pathlib.Path | str
) -> tuple[bool, str, str]:
    """Verify file SHA-256 against a sha256sum manifest using constant-time comparison."""
    actual = _sha256_file(file_path)
    target = (asset_name or "").strip()
    if not target or not isinstance(manifest_text, str):
        return False, "", actual

    expected = ""
    for raw_line in manifest_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, raw_name = parts
        if not _SHA256_HEX_RE.fullmatch(digest):
            continue
        cleaned_name = raw_name.strip()
        if cleaned_name.startswith("*"):
            cleaned_name = cleaned_name[1:]
        cleaned_norm = cleaned_name.replace("\\", "/")
        if cleaned_norm.startswith("./"):
            cleaned_norm = cleaned_norm[2:]
        if cleaned_name == target or cleaned_norm == target or posixpath.basename(cleaned_norm) == target:
            expected = digest.lower()
            break

    if not expected:
        return False, "", actual
    matched = hmac.compare_digest(expected.encode("ascii"), actual.encode("ascii"))
    return matched, expected, actual


def _validate_zip_member_path(name: str, dest_root: pathlib.Path) -> pathlib.Path:
    if not name or "\x00" in name:
        raise ValueError(f"Unsafe zip entry name: {name!r}")
    if name.startswith(("/", "\\")) or ntpath.splitdrive(name)[0] or _DRIVE_PREFIX_RE.match(name):
        raise ValueError(f"Absolute path forbidden in zip entry: {name!r}")
    normalized = name.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError(f"Path traversal forbidden in zip entry: {name!r}")
    if not parts:
        return dest_root
    target = dest_root.joinpath(*parts)
    resolved = target.resolve()
    try:
        resolved.relative_to(dest_root)
    except ValueError as exc:
        raise ValueError(f"Zip entry escapes destination root: {name!r}") from exc
    return resolved


def safe_extract_zip(
    zip_path: pathlib.Path | str,
    dest_dir: pathlib.Path | str,
    *,
    max_entries: int | None = None,
    max_total_bytes: int | None = None,
) -> list[pathlib.Path]:
    """Extract zip safely after validating every entry against Zip-Slip, symlinks, and zip-bombs."""
    if max_entries is None:
        max_entries = MAX_ARCHIVE_ENTRIES
    if max_total_bytes is None:
        max_total_bytes = MAX_EXTRACT_TOTAL_BYTES
    dest_root = pathlib.Path(dest_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[pathlib.Path] = []
    total_bytes = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ValueError(f"Zip archive exceeds {max_entries} entry limit ({len(infos)} entries).")
        validated: list[tuple[zipfile.ZipInfo, pathlib.Path]] = []
        for info in infos:
            target = _validate_zip_member_path(info.filename, dest_root)
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise ValueError(f"Symlink entry not permitted in zip archive: {info.filename!r}")
            validated.append((info, target))

        for info, target in validated:
            if target == dest_root:
                continue
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                extracted.append(target)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(_COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_total_bytes:
                        raise ValueError(
                            f"Zip archive exceeds {max_total_bytes} byte extracted limit."
                        )
                    dst.write(chunk)
            unix_mode = (info.external_attr >> 16) & 0o755
            if os.name != "nt" and unix_mode:
                try:
                    os.chmod(target, unix_mode | 0o600)
                except OSError:
                    pass
            extracted.append(target)

    return extracted


def _default_health_check(health_url: str, timeout_s: float) -> bool:
    try:
        with urllib.request.urlopen(health_url, timeout=min(1.5, max(0.2, timeout_s))) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, TimeoutError, ValueError):
        return False


def _replace_with_fallback(src: pathlib.Path, dst: pathlib.Path) -> None:
    try:
        os.replace(str(src), str(dst))
    except OSError:
        fd, tmp_name = tempfile.mkstemp(prefix=".swap.", dir=str(dst.parent))
        os.close(fd)
        tmp_path = pathlib.Path(tmp_name)
        try:
            shutil.copy2(str(src), str(tmp_path))
            os.replace(str(tmp_path), str(dst))
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def _rollback_live_tree(
    backup: pathlib.Path,
    live: pathlib.Path,
    proc: Any = None,
) -> bool:
    if proc is not None and hasattr(proc, "terminate"):
        try:
            if not hasattr(proc, "poll") or proc.poll() is None:
                proc.terminate()
                if hasattr(proc, "wait"):
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        if hasattr(proc, "kill"):
                            proc.kill()
                            proc.wait(timeout=2.0)
        except Exception:
            pass
    try:
        os.replace(str(backup), str(live))
        return True
    except OSError:
        return False


def swap_and_verify_binary(
    live_exe: pathlib.Path | str,
    new_exe: pathlib.Path | str,
    *,
    health_url: str | None = None,
    launch_args: list[str] | tuple[str, ...] | None = None,
    launch_fn: Callable[[pathlib.Path, list[str]], Any] | None = None,
    health_check_fn: Callable[[str | None], bool] | None = None,
    health_timeout_s: float = 8.0,
    poll_interval_s: float = 0.2,
) -> dict[str, Any]:
    """Atomically swap live_exe -> .old, place new_exe, relaunch, verify /health, or rollback."""
    live = pathlib.Path(live_exe)
    new = pathlib.Path(new_exe)
    backup = live.with_name(live.name + ".old")
    args_list = [str(a) for a in (launch_args or ())]

    if not new.is_file():
        return {
            "ok": False,
            "status": "missing_new_binary",
            "rolled_back": False,
            "live_path": str(live),
            "error": f"Staged binary not found: {new}",
        }
    if not live.exists():
        return {
            "ok": False,
            "status": "missing_live_binary",
            "rolled_back": False,
            "live_path": str(live),
            "error": f"Live binary not found: {live}",
        }

    orig_mode: int | None = None
    try:
        orig_mode = stat.S_IMODE(live.stat().st_mode)
    except OSError:
        pass

    if backup.exists():
        try:
            backup.unlink()
        except OSError as exc:
            return {
                "ok": False,
                "status": "backup_busy",
                "rolled_back": False,
                "live_path": str(live),
                "backup_path": str(backup),
                "error": f"Cannot remove existing backup binary: {exc}",
            }

    try:
        os.replace(str(live), str(backup))
    except OSError as exc:
        return {
            "ok": False,
            "status": "backup_failed",
            "rolled_back": False,
            "live_path": str(live),
            "error": f"Failed to move live binary to backup: {exc}",
        }

    try:
        _replace_with_fallback(new, live)
        if os.name != "nt" and orig_mode is not None:
            try:
                os.chmod(live, orig_mode | 0o100)
            except OSError:
                pass
    except OSError as exc:
        return {
            "ok": False,
            "status": "swap_failed",
            "rolled_back": _rollback_live_tree(backup, live),
            "live_path": str(live),
            "backup_path": str(backup),
            "error": f"Failed to place new binary: {exc}",
        }

    proc: Any = None
    try:
        if launch_fn is not None:
            proc = launch_fn(live, args_list)
        else:
            popen_kwargs: dict[str, Any] = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = getattr(
                    subprocess, "CREATE_NO_WINDOW", 0x08000000
                )
            proc = subprocess.Popen([str(live), *args_list], **popen_kwargs)
    except Exception as exc:
        return {
            "ok": False,
            "status": "launch_failed",
            "rolled_back": _rollback_live_tree(backup, live),
            "live_path": str(live),
            "backup_path": str(backup),
            "error": f"Failed to launch updated binary: {exc}",
        }

    healthy = True
    if health_check_fn is not None or health_url:
        healthy = False
        deadline = time.monotonic() + max(0.05, float(health_timeout_s))
        sleep_s = max(0.01, float(poll_interval_s))
        while True:
            if health_check_fn is not None:
                try:
                    healthy = bool(health_check_fn(health_url))
                except Exception:
                    healthy = False
            elif health_url:
                healthy = _default_health_check(health_url, health_timeout_s)
            if healthy:
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(min(sleep_s, max(0.01, deadline - time.monotonic())))

    if healthy:
        return {
            "ok": True,
            "status": "swapped",
            "rolled_back": False,
            "live_path": str(live),
            "backup_path": str(backup),
            "pid": getattr(proc, "pid", None),
        }

    return {
        "ok": False,
        "status": "health_check_failed",
        "rolled_back": _rollback_live_tree(backup, live, proc=proc),
        "live_path": str(live),
        "backup_path": str(backup),
        "error": "Updated binary failed /health check; rolled back to previous binary.",
    }


def _validate_tag(tag: Any) -> str | None:
    if not isinstance(tag, str):
        return None
    s = tag.strip()
    if not s or s.startswith("-") or not _SAFE_TAG_RE.fullmatch(s):
        return None
    if parse_semver(s) is None:
        return None
    return s


def _is_allowed_release_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").lower()
    return host in _ALLOWED_GITHUB_HOSTS


_validate_download_url = _is_allowed_release_url


def _download_to_file(
    url: str,
    dest_path: pathlib.Path,
    *,
    opener: Callable[..., Any] | None,
    max_bytes: int,
    timeout_s: float = DOWNLOAD_TIMEOUT_S,
) -> None:
    if opener is None and not _is_allowed_release_url(url):
        raise ValueError(f"Blocked untrusted download URL: {url}")
    open_fn = _build_safe_opener() if opener is None else opener
    req = urllib.request.Request(
        url, headers={"User-Agent": f"project-kestrel/{APP_VERSION}"}
    )
    total = 0
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with open_fn(req, timeout=timeout_s) as resp, open(dest_path, "wb") as out:
        if opener is None:
            final_url = ""
            if hasattr(resp, "geturl"):
                final_url = str(resp.geturl() or "")
            if final_url and not _is_allowed_release_url(final_url):
                raise ValueError(f"Blocked redirect to untrusted URL: {final_url}")
        while True:
            chunk = resp.read(_COPY_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Download exceeds {max_bytes} byte limit.")
            out.write(chunk)


def _validate_cmd_path(path: pathlib.Path) -> str:
    raw = str(path)
    for ch in ('"', "%", "\r", "\n"):
        if ch in raw:
            raise ValueError(f"Unsafe character {ch!r} in swap helper path: {raw!r}")
    return raw


def _write_windows_swap_helper(
    stage_dir: pathlib.Path,
    live_exe: pathlib.Path,
    new_exe: pathlib.Path,
    pid: int,
) -> pathlib.Path:
    int_pid = int(pid)
    if int_pid <= 0:
        raise ValueError(f"Invalid PID for swap helper: {pid!r}")
    helper = stage_dir / "swap_helper.cmd"
    backup = live_exe.with_name(live_exe.name + ".old")
    live_s = _validate_cmd_path(live_exe)
    new_s = _validate_cmd_path(new_exe)
    bak_s = _validate_cmd_path(backup)
    script = (
        "@echo off\r\n"
        f'set "LIVE={live_s}"\r\n'
        f'set "NEW={new_s}"\r\n'
        f'set "BAK={bak_s}"\r\n'
        ":waitloop\r\n"
        f'tasklist /FI "PID eq {int_pid}" /FO CSV /NH | findstr /I /C:"\\"{int_pid}\\"" >nul\r\n'
        "if not errorlevel 1 (\r\n"
        "  timeout /t 1 /nobreak >nul\r\n"
        "  goto waitloop\r\n"
        ")\r\n"
        'if exist "%BAK%" del /F /Q "%BAK%"\r\n'
        'move /Y "%LIVE%" "%BAK%"\r\n'
        'move /Y "%NEW%" "%LIVE%"\r\n'
        'start "" "%LIVE%"\r\n'
    )
    helper.write_text(script, encoding="utf-8")
    return helper


def _copy_portable_tree(
    src_root: pathlib.Path, target_dir: pathlib.Path, run_dir: pathlib.Path
) -> list[str]:
    run_resolved = run_dir.resolve()
    target_resolved = target_dir.resolve()

    children = [p for p in src_root.iterdir()]
    if len(children) == 1 and children[0].is_dir():
        src_root = children[0]

    updated: list[str] = []
    for root, dirs, files in os.walk(src_root):
        rel = pathlib.Path(root).relative_to(src_root)
        # Skip .run and update-stage dirs explicitly.
        dirs[:] = [d for d in dirs if d not in (".run", "update-stage", ".git")]
        for fname in files:
            src_file = pathlib.Path(root) / fname
            dst_file = (target_resolved / rel / fname).resolve()
            try:
                dst_file.relative_to(target_resolved)
            except ValueError:
                continue
            try:
                dst_file.relative_to(run_resolved)
                continue
            except ValueError:
                pass
            if fname in _PRESERVED_RUN_FILES and dst_file.parent == run_resolved:
                continue
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            _replace_with_fallback(src_file, dst_file)
            updated.append(str(rel / fname))
    return updated


def _resolve_verified_release(
    run_path: pathlib.Path,
    *,
    target_tag: str | None,
    api_url: str | None,
    opener: Callable[..., Any] | None,
    env: Mapping[str, str] | None,
    app_dir: pathlib.Path | str | None,
    frozen: bool | None,
    executable: str | None,
    extra_fields: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None, dict[str, Any] | None]:
    extra = dict(extra_fields or {})
    info = check_for_update(
        run_path,
        force=True,
        api_url=api_url,
        opener=opener,
        env=env,
        app_dir=app_dir,
        frozen=frozen,
        executable=executable,
    )
    if info.get("disabled"):
        return None, None, {
            "ok": False,
            "status": "disabled",
            **extra,
            "message": "Update checks are disabled via KESTREL_NO_UPDATE_CHECK.",
        }
    if not info.get("ok"):
        return None, None, {
            "ok": False,
            "status": "check_failed",
            **extra,
            "message": str(info.get("error") or "Failed to query latest release."),
        }
    raw_tag = target_tag if target_tag is not None else info.get("tag_name")
    tag = _validate_tag(raw_tag)
    if tag is None:
        return None, None, {
            "ok": False,
            "status": "invalid_tag",
            **extra,
            "message": f"Invalid release tag: {raw_tag!r}",
        }
    return info, tag, None


def apply_update(
    run_dir: pathlib.Path | str,
    *,
    api_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    env: Mapping[str, str] | None = None,
    app_dir: pathlib.Path | str | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
    target_tag: str | None = None,
    health_url: str | None = None,
    launch_fn: Callable[[pathlib.Path, list[str]], Any] | None = None,
    health_check_fn: Callable[[str | None], bool] | None = None,
    allow_self_swap_helper: bool = False,
    _thread_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """Apply an update safely for git checkouts, portable zips, or frozen executables."""
    run_path = pathlib.Path(run_dir)
    acquired, lock_path, tlock = _acquire_update_lock(run_path, thread_lock=_thread_lock)
    if not acquired:
        return {
            "ok": False,
            "status": "busy",
            "error": "An update is already in progress.",
            "message": "An update is already in progress.",
        }

    stage_dir: pathlib.Path | None = None
    keep_stage = False
    try:
        mode = detect_install_mode(app_dir=app_dir, frozen=frozen, executable=executable)

        if mode["install_mode"] == "git":
            if mode["git_dirty"]:
                return {
                    "ok": False,
                    "status": "blocked_dirty_git",
                    "git_checkout": True,
                    "git_dirty": True,
                    "message": "Git working tree is dirty. Commit or stash changes before updating.",
                }
            git_extra = {"git_checkout": True, "git_dirty": False}
            if target_tag is not None:
                tag = _validate_tag(target_tag)
                if tag is None:
                    return {
                        "ok": False,
                        "status": "invalid_tag",
                        **git_extra,
                        "message": f"Invalid release tag: {target_tag!r}",
                    }
            else:
                _, tag, err = _resolve_verified_release(
                    run_path,
                    target_tag=None,
                    api_url=api_url,
                    opener=opener,
                    env=env,
                    app_dir=app_dir,
                    frozen=frozen,
                    executable=executable,
                    extra_fields=git_extra,
                )
                if err is not None or tag is None:
                    return err or {"ok": False, "status": "check_failed", **git_extra}

            git_root = _find_git_root(app_dir)
            if git_root is None:
                return {
                    "ok": False,
                    "status": "git_update_failed",
                    **git_extra,
                    "message": "Could not locate git repository root.",
                }

            try:
                fetch_proc = subprocess.run(
                    ["git", "fetch", "--tags", "origin", tag],
                    cwd=str(git_root),
                    capture_output=True,
                    text=True,
                    timeout=GIT_CMD_TIMEOUT_S,
                    check=False,
                )
                if fetch_proc.returncode != 0:
                    return {
                        "ok": False,
                        "status": "git_update_failed",
                        **git_extra,
                        "tag_name": tag,
                        "message": (fetch_proc.stderr or fetch_proc.stdout or "git fetch failed").strip(),
                    }
                merge_proc = subprocess.run(
                    ["git", "merge", "--ff-only", "FETCH_HEAD"],
                    cwd=str(git_root),
                    capture_output=True,
                    text=True,
                    timeout=GIT_CMD_TIMEOUT_S,
                    check=False,
                )
                if merge_proc.returncode != 0:
                    return {
                        "ok": False,
                        "status": "git_update_failed",
                        **git_extra,
                        "tag_name": tag,
                        "message": (merge_proc.stderr or merge_proc.stdout or "git merge --ff-only failed").strip(),
                    }
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "ok": False,
                    "status": "git_update_failed",
                    **git_extra,
                    "tag_name": tag,
                    "message": str(exc),
                }

            return {
                "ok": True,
                "status": "updated",
                "install_mode": "git",
                **git_extra,
                "tag_name": tag,
                "message": f"Fast-forwarded git checkout to {tag}.",
            }

        # Packaged zip or frozen executable mode
        info, tag, err = _resolve_verified_release(
            run_path,
            target_tag=target_tag,
            api_url=api_url,
            opener=opener,
            env=env,
            app_dir=app_dir,
            frozen=frozen,
            executable=executable,
        )
        if err is not None or info is None or tag is None:
            return err or {"ok": False, "status": "check_failed"}

        asset_name = str(info.get("asset_name") or "").strip()
        asset_url = str(info.get("asset_url") or "").strip()
        checksums_url = str(info.get("checksums_url") or "").strip()

        if not checksums_url:
            return {
                "ok": False,
                "status": "missing_checksums",
                "tag_name": tag,
                "message": "Release does not provide SHA256SUMS.txt; refusing unverified update.",
            }
        if not asset_name or not asset_url:
            return {
                "ok": False,
                "status": "missing_asset",
                "tag_name": tag,
                "message": "No compatible release asset found for this install mode.",
            }
        if (
            "/" in asset_name
            or "\\" in asset_name
            or ".." in asset_name
            or "\x00" in asset_name
        ):
            return {
                "ok": False,
                "status": "invalid_archive",
                "tag_name": tag,
                "message": f"Unsafe release asset name: {asset_name!r}",
            }

        if opener is None:
            if not _is_allowed_release_url(checksums_url):
                return {
                    "ok": False,
                    "status": "disallowed_url",
                    "tag_name": tag,
                    "message": f"Untrusted checksums URL blocked: {checksums_url}",
                }
            if not _is_allowed_release_url(asset_url):
                return {
                    "ok": False,
                    "status": "disallowed_url",
                    "tag_name": tag,
                    "message": f"Untrusted asset URL blocked: {asset_url}",
                }

        stage_dir = run_path / "update-stage" / tag
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = stage_dir / "SHA256SUMS.txt"
        asset_path = stage_dir / asset_name

        try:
            _download_to_file(
                checksums_url, manifest_path, opener=opener, max_bytes=MAX_MANIFEST_BYTES
            )
            _download_to_file(
                asset_url, asset_path, opener=opener, max_bytes=MAX_ASSET_BYTES
            )
        except ValueError as exc:
            return {
                "ok": False,
                "status": "disallowed_url",
                "tag_name": tag,
                "message": str(exc),
            }
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, TimeoutError) as exc:
            return {
                "ok": False,
                "status": "download_failed",
                "tag_name": tag,
                "message": str(exc),
            }

        try:
            manifest_text = manifest_path.read_text(encoding="utf-8")
        except OSError as exc:
            return {
                "ok": False,
                "status": "download_failed",
                "tag_name": tag,
                "message": f"Cannot read downloaded checksum manifest: {exc}",
            }

        ok_hash, expected_hash, actual_hash = verify_sha256_manifest(
            manifest_text, asset_name, asset_path
        )
        if not ok_hash:
            return {
                "ok": False,
                "status": "checksum_mismatch",
                "tag_name": tag,
                "expected_sha256": expected_hash,
                "actual_sha256": actual_hash,
                "message": "SHA-256 verification failed; update aborted before modifying live files.",
            }

        extract_dir = stage_dir / "extracted"
        if asset_name.lower().endswith(".zip"):
            try:
                safe_extract_zip(asset_path, extract_dir)
            except (ValueError, zipfile.BadZipFile, OSError) as exc:
                return {
                    "ok": False,
                    "status": "invalid_archive",
                    "tag_name": tag,
                    "message": f"Zip archive rejected: {exc}",
                }

        if mode["install_mode"] == "frozen_exe":
            live_exe = pathlib.Path(executable if executable is not None else sys.executable)
            new_exe: pathlib.Path | None = None
            if asset_name.lower().endswith(".zip"):
                candidates = sorted(
                    p
                    for p in extract_dir.rglob("*")
                    if p.is_file() and (p.name == live_exe.name or p.suffix.lower() == ".exe")
                )
                if candidates:
                    new_exe = candidates[0]
            else:
                new_exe = asset_path

            if new_exe is None or not new_exe.is_file():
                return {
                    "ok": False,
                    "status": "missing_asset",
                    "tag_name": tag,
                    "message": "Release archive did not contain an executable binary.",
                }

            if (
                allow_self_swap_helper
                and sys.platform == "win32"
                and launch_fn is None
                and health_check_fn is None
            ):
                try:
                    helper_path = _write_windows_swap_helper(
                        stage_dir, live_exe, new_exe, os.getpid()
                    )
                except ValueError as exc:
                    return {
                        "ok": False,
                        "status": "swap_failed",
                        "tag_name": tag,
                        "message": str(exc),
                    }
                try:
                    subprocess.Popen(
                        ["cmd", "/c", str(helper_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                    )
                except OSError as exc:
                    return {
                        "ok": False,
                        "status": "launch_failed",
                        "tag_name": tag,
                        "message": f"Failed to launch swap helper: {exc}",
                    }
                keep_stage = True
                return {
                    "ok": True,
                    "status": "swap_scheduled",
                    "install_mode": "frozen_exe",
                    "tag_name": tag,
                    "staged_exe": str(new_exe),
                    "helper_path": str(helper_path),
                    "message": "Swap helper launched; restart in progress.",
                }

            swap_res = swap_and_verify_binary(
                live_exe,
                new_exe,
                health_url=health_url,
                launch_fn=launch_fn,
                health_check_fn=health_check_fn,
            )
            if not swap_res.get("ok"):
                return {
                    "ok": False,
                    "status": str(swap_res.get("status") or "swap_failed"),
                    "install_mode": "frozen_exe",
                    "tag_name": tag,
                    "rolled_back": bool(swap_res.get("rolled_back", False)),
                    "message": str(swap_res.get("error") or "Binary swap failed."),
                    "details": swap_res,
                }
            keep_stage = True
            return {
                "ok": True,
                "status": "updated",
                "install_mode": "frozen_exe",
                "tag_name": tag,
                "details": swap_res,
                "message": f"Updated binary to {tag}.",
            }

        # Portable zip install
        if not extract_dir.is_dir():
            return {
                "ok": False,
                "status": "invalid_archive",
                "tag_name": tag,
                "message": "Portable update requires a .zip release asset.",
            }
        target_dir = (
            pathlib.Path(app_dir).resolve()
            if app_dir is not None
            else pathlib.Path(__file__).resolve().parent
        )
        updated_files = _copy_portable_tree(extract_dir, target_dir, run_path)
        keep_stage = True
        return {
            "ok": True,
            "status": "updated",
            "install_mode": "portable",
            "tag_name": tag,
            "stage_dir": str(stage_dir),
            "updated_files": updated_files,
            "message": f"Updated portable install to {tag}.",
        }
    finally:
        if stage_dir is not None and not keep_stage:
            shutil.rmtree(stage_dir, ignore_errors=True)
        _release_update_lock(lock_path, tlock)
