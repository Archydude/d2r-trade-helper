"""Safe GitHub auto-updater for D2R Trade Helper (supports GitHub Releases ZIP & Git installs).

Always preserves user data (`data/`, `.venv/`, `.env`) when updating.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import __version__
from .config import GITHUB_REPO, PROJECT_ROOT

_ALLOWED_DOWNLOAD_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "codeload.github.com",
    "release-assets.githubusercontent.com",
}

_PRESERVE_TOP_LEVEL = {"data", ".venv", "venv", ".git", ".env", "__pycache__", ".pytest_cache"}

_CACHE_TTL_SECONDS = 900  # 15 minutes
_cached_check: tuple[float, dict[str, Any]] | None = None


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse a semantic version string like 'v0.2.1' or '0.10.0' into a comparable int tuple."""
    clean = (tag or "").strip().lstrip("vV")
    nums = [int(n) for n in re.findall(r"\d+", clean)]
    return tuple(nums) if nums else (0,)


def _read_disk_version(project_root: Path = PROJECT_ROOT) -> str:
    """Read __version__ directly from disk so we detect updates already pulled/extracted before restart."""
    init_file = project_root / "src" / "d2r_trade_helper" / "__init__.py"
    if not init_file.is_file():
        return ""
    try:
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_file.read_text(encoding="utf-8"))
        return m.group(1).strip().lstrip("vV") if m else ""
    except OSError:
        return ""


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    lv = parse_version(latest)
    cv = parse_version(current)
    max_len = max(len(lv), len(cv))
    lv_pad = lv + (0,) * (max_len - len(lv))
    cv_pad = cv + (0,) * (max_len - len(cv))
    return lv_pad > cv_pad


def _http_get_json(url: str, timeout: float = 5.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"d2r-trade-helper/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _normalize_sha256(raw: str) -> str:
    """Normalize a SHA-256 string (with optional 'sha256:' prefix) into lowercase 64-hex, or '' if invalid."""
    clean = (raw or "").strip().lower()
    if clean.startswith("sha256:"):
        clean = clean[7:].strip()
    return clean if _SHA256_HEX_RE.match(clean) else ""


def compute_file_sha256(path: Path) -> str:
    """Compute the lowercase hex SHA-256 digest of a file using streaming 64 KiB reads."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _parse_sha256sums(text: str, filename: str = "") -> str:
    """Parse a standard SHA256SUMS.txt file ('<64-hex>  <filename>') and return the matching 64-hex digest."""
    target = Path(filename).name.lower() if filename else ""
    candidates: list[tuple[str, str]] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if not m:
            continue
        digest = m.group(1).lower()
        fname = Path(m.group(2).strip()).name.lower()
        if target and fname == target:
            return digest
        candidates.append((digest, fname))
    if not target and len(candidates) == 1:
        return candidates[0][0]
    if target:
        zip_only = [d for d, fn in candidates if fn.endswith(".zip")]
        if len(zip_only) == 1 and not any(fn == target for _, fn in candidates):
            return ""
    return ""


def _pick_release_assets(release: dict[str, Any]) -> dict[str, str]:
    """Extract the release ZIP download URL, filename, GitHub API SHA-256 digest, and SHA256SUMS.txt URL."""
    dl_url = ""
    asset_name = ""
    asset_sha256 = ""
    checksum_url = ""

    for asset in release.get("assets") or []:
        name = str(asset.get("name") or "").strip()
        low = name.lower()
        dl = str(asset.get("browser_download_url") or "").strip()
        if not dl:
            continue
        if low.endswith(".zip") and not dl_url:
            dl_url = dl
            asset_name = name
            asset_sha256 = _normalize_sha256(str(asset.get("digest") or ""))
        elif low in {"sha256sums.txt", "checksums.txt"} or low.endswith((".sha256", ".sha256sum")):
            if not checksum_url:
                checksum_url = dl

    if not dl_url:
        dl_url = str(release.get("zipball_url") or "").strip()

    return {
        "download_url": dl_url,
        "asset_name": asset_name,
        "expected_sha256": asset_sha256,
        "checksum_url": checksum_url,
    }


def _pick_release_zip_url(release: dict[str, Any]) -> str:
    """Prefer an attached .zip release asset; fall back to GitHub's auto-generated zipball."""
    return _pick_release_assets(release)["download_url"]


def _extract_remote_git_release_notes(
    project_root: Path,
    env: dict[str, str],
    current_version: str = __version__,
    commit_count: int = 1,
) -> tuple[list[dict[str, Any]], str]:
    """Read upcoming release notes directly from remote @{u}'s release_notes.json, falling back to git log subjects."""
    remote_releases: list[dict[str, Any]] = []
    notes_proc = subprocess.run(
        ["git", "show", "@{u}:src/d2r_trade_helper/data/release_notes.json"],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=4,
    )
    if notes_proc.returncode == 0 and (notes_proc.stdout or "").strip():
        try:
            raw = json.loads(notes_proc.stdout)
            if isinstance(raw, list):
                for rel in raw:
                    if isinstance(rel, dict) and is_newer_version(str(rel.get("version") or ""), current_version):
                        remote_releases.append(rel)
        except Exception:
            remote_releases = []

    if remote_releases:
        blocks: list[str] = []
        for rel in remote_releases:
            ver = str(rel.get("version") or "").lstrip("vV")
            title = str(rel.get("title") or "").strip()
            header = f"v{ver} — {title}" if title else f"v{ver}"
            lines = [header]
            for h in rel.get("highlights") or []:
                lines.append(f"• {str(h).strip()}")
            blocks.append("\n".join(lines))
        return remote_releases, "\n\n".join(blocks)

    # Fallback: actual commit subjects from HEAD..@{u} instead of generic "N new commit(s)"
    log_proc = subprocess.run(
        ["git", "log", "HEAD..@{u}", "--max-count=15", "--pretty=format:• %s (%h)"],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=4,
    )
    if log_proc.returncode == 0 and (log_proc.stdout or "").strip():
        return [], (log_proc.stdout or "").strip()

    return [], f"{commit_count} new commit(s) available on GitHub."


def _check_git_ahead(
    project_root: Path = PROJECT_ROOT,
    current_version: str = __version__,
) -> dict[str, Any] | None:
    """For git-cloned installs, check whether the tracked remote branch has newer commits."""
    if not (project_root / ".git").exists():
        return None
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        fetch = subprocess.run(
            ["git", "fetch", "--quiet"],
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=6,
        )
        if fetch.returncode != 0:
            return None
        ahead = subprocess.run(
            ["git", "rev-list", "--count", "HEAD..@{u}"],
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=4,
        )
        if ahead.returncode != 0:
            return None
        count = int((ahead.stdout or "0").strip() or "0")
        short_hash = subprocess.run(
            ["git", "rev-parse", "--short", "@{u}"],
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=4,
        )
        remote_rev = (short_hash.stdout or "").strip()
        remote_ver = ""
        if count > 0:
            ver_proc = subprocess.run(
                ["git", "show", "@{u}:src/d2r_trade_helper/__init__.py"],
                cwd=str(project_root),
                env=env,
                capture_output=True,
                text=True,
                timeout=4,
            )
            if ver_proc.returncode == 0:
                m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', ver_proc.stdout or "")
                if m:
                    remote_ver = m.group(1).strip().lstrip("vV")
        if count > 0:
            latest_label = remote_ver or (f"git:{remote_rev}" if remote_rev else f"+{count} commits")
            remote_releases, notes_text = _extract_remote_git_release_notes(
                project_root=project_root,
                env=env,
                current_version=current_version,
                commit_count=count,
            )
            return {
                "status": "update_available",
                "update_available": True,
                "current_version": current_version,
                "latest_version": latest_label,
                "release_notes": notes_text,
                "remote_releases": remote_releases,
                "release_url": f"https://github.com/{GITHUB_REPO}/releases",
                "download_url": "",
                "method": "git",
                "message": (
                    f"Update available: v{remote_ver} ({count} new commit(s) on GitHub)."
                    if remote_ver
                    else f"{count} new commit(s) available on GitHub."
                ),
            }
        return {
            "status": "up_to_date",
            "update_available": False,
            "current_version": current_version,
            "latest_version": current_version,
            "release_notes": "",
            "remote_releases": [],
            "release_url": f"https://github.com/{GITHUB_REPO}",
            "download_url": "",
            "method": "git",
            "message": f"You are up to date (v{current_version}).",
        }
    except Exception:
        return None


def check_for_updates(
    repo: str = GITHUB_REPO,
    current_version: str = __version__,
    project_root: Path = PROJECT_ROOT,
    force: bool = False,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Check GitHub Releases (with Git fallback) for a newer version of D2R Trade Helper."""
    global _cached_check
    now = time.monotonic()
    if (
        not force
        and repo == GITHUB_REPO
        and current_version == __version__
        and project_root == PROJECT_ROOT
        and _cached_check is not None
        and (now - _cached_check[0]) < _CACHE_TTL_SECONDS
    ):
        return dict(_cached_check[1])

    install_method = "git" if (project_root / ".git").exists() else "zip"
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"

    result: dict[str, Any]
    try:
        release = _http_get_json(api_url, timeout=timeout)
        tag = str(release.get("tag_name") or "").strip()
        latest_clean = tag.lstrip("vV") or current_version
        assets = _pick_release_assets(release)
        dl_url = assets["download_url"]
        rel_url = str(release.get("html_url") or f"https://github.com/{repo}/releases")
        notes = str(release.get("body") or "").strip()

        if tag and is_newer_version(latest_clean, current_version):
            result = {
                "status": "update_available",
                "update_available": True,
                "current_version": current_version,
                "latest_version": latest_clean,
                "release_notes": notes,
                "release_url": rel_url,
                "download_url": dl_url,
                "asset_name": assets["asset_name"],
                "expected_sha256": assets["expected_sha256"],
                "checksum_url": assets["checksum_url"],
                "method": install_method,
                "message": f"Update available: v{latest_clean} (installed: v{current_version})",
            }
        else:
            result = {
                "status": "up_to_date",
                "update_available": False,
                "current_version": current_version,
                "latest_version": latest_clean,
                "release_notes": notes,
                "release_url": rel_url,
                "download_url": dl_url,
                "asset_name": assets["asset_name"],
                "expected_sha256": assets["expected_sha256"],
                "checksum_url": assets["checksum_url"],
                "method": install_method,
                "message": f"You are up to date (v{current_version}).",
            }
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 403):
            git_res = (
                _check_git_ahead(project_root, current_version=current_version)
                if install_method == "git"
                else None
            )
            if git_res is not None:
                result = git_res
            else:
                result = {
                    "status": "no_release",
                    "update_available": False,
                    "current_version": current_version,
                    "latest_version": current_version,
                    "release_notes": "",
                    "release_url": f"https://github.com/{repo}/releases",
                    "download_url": "",
                    "method": install_method,
                    "message": (
                        f"Running v{current_version}. No public GitHub release found yet "
                        "(publish a Release when ready)."
                    ),
                }
        else:
            result = {
                "status": "error",
                "update_available": False,
                "current_version": current_version,
                "latest_version": current_version,
                "release_notes": "",
                "release_url": f"https://github.com/{repo}/releases",
                "download_url": "",
                "method": install_method,
                "message": f"GitHub update check failed (HTTP {exc.code}).",
            }
    except Exception as exc:
        result = {
            "status": "offline",
            "update_available": False,
            "current_version": current_version,
            "latest_version": current_version,
            "release_notes": "",
            "release_url": f"https://github.com/{repo}/releases",
            "download_url": "",
            "method": install_method,
            "message": f"Could not reach GitHub ({type(exc).__name__}). Running offline on v{current_version}.",
        }

    # If a newer version is already on disk (e.g. pulled externally or via update.bat) while this process
    # is still running an older in-memory __version__, surface a clean Restart Pending state!
    disk_ver = _read_disk_version(project_root)
    if disk_ver and is_newer_version(disk_ver, current_version):
        latest_on_gh = str(result.get("latest_version") or "")
        if not result.get("update_available") or not is_newer_version(latest_on_gh, disk_ver):
            result["status"] = "restart_pending"
            result["update_available"] = True
            result["restart_pending"] = True
            result["latest_version"] = disk_ver
            result["message"] = (
                f"v{disk_ver} is already downloaded on disk (running v{current_version}). "
                "Click Restart App Now to switch to the new version."
            )

    if repo == GITHUB_REPO and current_version == __version__ and project_root == PROJECT_ROOT:
        _cached_check = (now, dict(result))
    return result


def _validate_download_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in _ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"Refusing to download update from untrusted host: {url}")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect hop stays on HTTPS and an allowlisted GitHub host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_download_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get_text(url: str, timeout: float = 10.0) -> str:
    _validate_download_url(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"d2r-trade-helper/{__version__}"},
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _download_to_file(url: str, dest: Path, timeout: float = 45.0) -> None:
    _validate_download_url(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"d2r-trade-helper/{__version__}"},
    )
    with opener.open(req, timeout=timeout) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out)


def resolve_expected_sha256(
    asset_name: str = "",
    asset_sha256: str = "",
    checksum_url: str = "",
    timeout: float = 10.0,
) -> str:
    """Resolve and cross-check the expected SHA-256 digest from GitHub API `asset.digest` and `SHA256SUMS.txt`.

    Fails closed if `SHA256SUMS.txt` is published but unreadable/missing the entry, or if both
    sources exist and disagree.
    """
    api_digest = _normalize_sha256(asset_sha256)
    sidecar_digest = ""

    if checksum_url:
        txt = _http_get_text(checksum_url, timeout=timeout)
        sidecar_digest = _parse_sha256sums(txt, filename=asset_name)
        if not sidecar_digest:
            raise RuntimeError(
                f"SHA-256 verification failed: could not find a valid digest for '{asset_name or 'release zip'}' in SHA256SUMS.txt."
            )

    if api_digest and sidecar_digest and not hmac.compare_digest(api_digest, sidecar_digest):
        raise RuntimeError(
            "SHA-256 verification failed: GitHub asset digest and SHA256SUMS.txt disagree — update aborted."
        )

    return sidecar_digest or api_digest


def verify_file_sha256(path: Path, expected_sha256: str) -> str:
    """Verify a local file's SHA-256 digest in constant time; raises ValueError on mismatch or invalid hash."""
    expected = _normalize_sha256(expected_sha256)
    if not expected:
        raise ValueError("Refusing to verify update with missing or invalid SHA-256 digest.")
    actual = compute_file_sha256(path)
    if not hmac.compare_digest(actual, expected):
        raise ValueError(
            f"SHA-256 checksum mismatch! Expected {expected}, got {actual}. Update aborted without modifying files."
        )
    return actual


def _find_extracted_root(extract_dir: Path) -> Path:
    """Locate the folder containing pyproject.toml (or src/) inside an extracted release zip."""
    if (extract_dir / "pyproject.toml").exists() or (extract_dir / "src").exists():
        return extract_dir
    for child in extract_dir.iterdir():
        if child.is_dir() and ((child / "pyproject.toml").exists() or (child / "src").exists()):
            return child
    return extract_dir


def apply_zip_update(
    zip_path: Path,
    project_root: Path = PROJECT_ROOT,
    run_uv_sync: bool = True,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Extract a downloaded release ZIP over `project_root` while strictly preserving `data/` and `.venv/`.

    When `expected_sha256` is supplied, verifies the archive's SHA-256 digest BEFORE opening or extracting it.
    """
    if not zip_path.exists():
        raise FileNotFoundError(f"Update archive not found: {zip_path}")

    sha256_verified = False
    if expected_sha256 is not None:
        actual_sha256 = verify_file_sha256(zip_path, expected_sha256)
        sha256_verified = True
    else:
        actual_sha256 = compute_file_sha256(zip_path)

    with tempfile.TemporaryDirectory(prefix="d2r_update_") as tmp:
        tmp_dir = Path(tmp)
        with zipfile.ZipFile(zip_path, "r") as zf:
            # Guard against zip-slip path traversal
            resolved_tmp = tmp_dir.resolve()
            for member in zf.infolist():
                target = (tmp_dir / member.filename).resolve()
                if not str(target).startswith(str(resolved_tmp)):
                    raise ValueError(f"Unsafe path in update archive: {member.filename}")
            zf.extractall(tmp_dir)

        src_root = _find_extracted_root(tmp_dir)
        copied = 0
        for entry in src_root.iterdir():
            if entry.name in _PRESERVE_TOP_LEVEL:
                continue
            dest = project_root / entry.name
            if entry.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(entry, dest)
            else:
                shutil.copy2(entry, dest)
            copied += 1

    sync_note = ""
    if run_uv_sync and shutil.which("uv"):
        res = subprocess.run(
            ["uv", "sync"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode != 0:
            sync_note = f" (uv sync warning: {(res.stderr or res.stdout).strip()[:160]})"

    verify_note = f" — SHA-256 verified ({actual_sha256[:12]}…)" if sha256_verified else ""
    return {
        "updated": True,
        "method": "zip",
        "copied_entries": copied,
        "sha256": actual_sha256,
        "sha256_verified": sha256_verified,
        "restart_required": True,
        "message": f"Update installed cleanly{verify_note} (user data preserved){sync_note}. Restart the app to use the new version.",
    }


def apply_git_update(project_root: Path = PROJECT_ROOT, run_uv_sync: bool = True) -> dict[str, Any]:
    """Pull fast-forward updates on a clean git checkout and sync dependencies."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    dirty_lines = [ln for ln in (status.stdout or "").splitlines() if ln.strip()]
    non_lock_dirty = [ln for ln in dirty_lines if not ln.strip().endswith("uv.lock")]
    if non_lock_dirty:
        return {
            "updated": False,
            "method": "git",
            "restart_required": False,
            "message": "Local uncommitted changes detected — commit or stash them before running git auto-update.",
        }
    if dirty_lines and not non_lock_dirty:
        subprocess.run(
            ["git", "checkout", "--", "uv.lock"],
            cwd=str(project_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    pull = subprocess.run(
        ["git", "pull", "--ff-only"],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if pull.returncode != 0:
        err = (pull.stderr or pull.stdout or "git pull failed").strip()
        return {
            "updated": False,
            "method": "git",
            "restart_required": False,
            "message": f"Git update failed: {err}",
        }

    already = "already up to date" in (pull.stdout or "").lower()
    disk_ver = _read_disk_version(project_root)
    restart_needed = (not already) or (bool(disk_ver) and is_newer_version(disk_ver, __version__))
    if restart_needed and run_uv_sync and shutil.which("uv"):
        sync_cmd = ["uv", "sync", "--frozen"] if (project_root / "uv.lock").exists() else ["uv", "sync"]
        subprocess.run(
            sync_cmd,
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=120,
        )

    if already and restart_needed:
        msg = (
            f"v{disk_ver} is already downloaded on disk (running v{__version__}). "
            "Restart the app to apply the new version."
        )
    elif already:
        msg = "Already up to date."
    else:
        msg = "Updated via git pull & uv sync! Restart the app to apply the new version."

    return {
        "updated": restart_needed,
        "method": "git",
        "restart_required": restart_needed,
        "message": msg,
    }


def apply_update(
    repo: str = GITHUB_REPO,
    project_root: Path = PROJECT_ROOT,
    run_uv_sync: bool = True,
) -> dict[str, Any]:
    """Check and install the latest update using Git (for git installs) or GitHub Releases ZIP."""
    global _cached_check
    info = check_for_updates(repo=repo, project_root=project_root, force=True)
    if not info.get("update_available"):
        return {
            "updated": False,
            "method": info.get("method", "zip"),
            "restart_required": False,
            "message": info.get("message", "Already up to date."),
        }

    if (project_root / ".git").exists():
        res = apply_git_update(project_root=project_root, run_uv_sync=run_uv_sync)
        _cached_check = None
        return res

    dl_url = str(info.get("download_url") or "")
    if not dl_url:
        return {
            "updated": False,
            "method": "zip",
            "restart_required": False,
            "message": "No downloadable release archive URL found for this version.",
        }

    _validate_download_url(dl_url)
    expected_sha256 = resolve_expected_sha256(
        asset_name=str(info.get("asset_name") or ""),
        asset_sha256=str(info.get("expected_sha256") or ""),
        checksum_url=str(info.get("checksum_url") or ""),
    )
    if not expected_sha256:
        raise RuntimeError(
            "Refusing to install unverified update: no SHA-256 digest found in GitHub Release metadata or SHA256SUMS.txt."
        )

    with tempfile.TemporaryDirectory(prefix="d2r_dl_") as tmp:
        zip_path = Path(tmp) / "release.zip"
        _download_to_file(dl_url, zip_path, timeout=45.0)
        res = apply_zip_update(
            zip_path,
            project_root=project_root,
            run_uv_sync=run_uv_sync,
            expected_sha256=expected_sha256,
        )
        _cached_check = None
        return res
