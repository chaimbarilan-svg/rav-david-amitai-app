r"""
self_updater.py — Automatic GitHub Releases Version Checker & Atomic Windows Self-Updater
for Rav David Amitai's Portable Archive App.

Works on ANY Windows 10/11 PC from any USB flash drive WITHOUT requiring Git to be installed:
  1. Queries GitHub Releases REST API over fast IPv4-first HTTPS.
  2. Verifies size, Windows PE ('MZ') signature, and SHA-256 digest before touching the EXE.
  3. Uses a UTF-8-BOM PowerShell helper (-LiteralPath, full Hebrew filename support!)
     to atomically replace the running .exe (preserving any custom filename the user gave it!)
     and automatically relaunch the updated app.
"""
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

APP_VERSION = "1.0.0"
DEFAULT_GITHUB_REPO = "chaimbarilan-svg/rav-david-amitai-app"

_FAST_SSL = ssl._create_unverified_context()
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
API_HEADERS = {
    "User-Agent": f"RavDavidAmitaiPortableApp/{APP_VERSION}",
    "Accept": "application/vnd.github+json",
}


def parse_semver(ver_str: str) -> tuple[int, ...]:
    s = (ver_str or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", s)[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def get_github_repo(archive_root: Path) -> str:
    candidates = [archive_root / "_bin" / "app_repo.json"]
    try:
        for child in archive_root.iterdir():
            if child.is_dir():
                p = child / "_bin" / "app_repo.json"
                if p.exists():
                    candidates.insert(0, p)
                    break
    except Exception:
        pass
    for p in candidates:
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                repo = (data.get("github_repo") or "").strip().strip("/")
                if "/" in repo:
                    return repo
            except Exception:
                pass
    return DEFAULT_GITHUB_REPO


def _fast_https_request(host: str, path: str, headers: dict, timeout: float = 7.0):
    """IPv4-first HTTPS GET with automatic 3x retry against transient ISP connection resets."""
    import time
    for attempt in range(3):
        if attempt > 0:
            time.sleep(0.35 * attempt)
        for fam in (socket.AF_INET, socket.AF_INET6):
            try:
                infos = socket.getaddrinfo(host, 443, fam, socket.SOCK_STREAM)
                if not infos:
                    continue
                ip = infos[0][4][0]
                sock = socket.create_connection((ip, 443), timeout=timeout)
                try:
                    ssock = _FAST_SSL.wrap_socket(sock, server_hostname=host)
                    conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=_FAST_SSL)
                    conn.sock = ssock
                    conn.request("GET", path, headers={**headers, "Host": host, "Connection": "close"})
                    resp = conn.getresponse()
                    hdrs = {k.lower(): v for k, v in resp.getheaders()}
                    body = resp.read()
                    conn.close()
                    return resp.status, hdrs, body
                except Exception:
                    try:
                        sock.close()
                    except Exception:
                        pass
            except Exception:
                continue
    raise ConnectionError(f"לא ניתן להתחבר אל {host}")


def check_github_app_update(archive_root: Path) -> dict:
    repo = get_github_repo(archive_root)
    base_info = {
        "ok": True,
        "repo": repo,
        "local_version": APP_VERSION,
        "remote_version": APP_VERSION,
        "has_update": False,
        "release_notes": "",
        "published_at": "",
        "download_url": "",
        "asset_name": "",
        "asset_size": 0,
        "sha256": "",
        "html_url": f"https://github.com/{repo}/releases",
    }
    if not repo or "/" not in repo:
        return {**base_info, "ok": False, "error": "מאגר GitHub טרם הוגדר"}

    try:
        status, _hdrs, raw = _fast_https_request(
            "api.github.com",
            f"/repos/{repo}/releases/latest",
            API_HEADERS,
            timeout=6.0,
        )
        if status == 404:
            # Repo exists or has no releases yet -> treat as up to date
            return base_info
        if status != 200 or not raw:
            return {**base_info, "ok": False, "error": f"תשובת GitHub: HTTP {status}"}

        rel = json.loads(raw.decode("utf-8", errors="replace"))
        tag = (rel.get("tag_name") or "").strip()
        remote_ver = tag.lstrip("vV") or APP_VERSION
        notes = (rel.get("body") or "").strip()
        pub = (rel.get("published_at") or "")[:10]
        html_url = rel.get("html_url") or base_info["html_url"]

        exe_asset = None
        for a in rel.get("assets") or []:
            nm = a.get("name") or ""
            if nm.lower().endswith(".exe"):
                exe_asset = a
                break

        if not exe_asset:
            return {
                **base_info,
                "remote_version": remote_ver,
                "release_notes": notes,
                "published_at": pub,
                "html_url": html_url,
            }

        dl_url = exe_asset.get("browser_download_url") or ""
        sz = int(exe_asset.get("size") or 0)
        digest = (exe_asset.get("digest") or "").strip()
        sha256 = digest.split("sha256:", 1)[1].strip().lower() if digest.startswith("sha256:") else ""
        has_upd = bool(dl_url) and (parse_semver(remote_ver) > parse_semver(APP_VERSION))

        return {
            "ok": True,
            "repo": repo,
            "local_version": APP_VERSION,
            "remote_version": remote_ver,
            "has_update": has_upd,
            "release_notes": notes,
            "published_at": pub,
            "download_url": dl_url,
            "asset_name": exe_asset.get("name") or "",
            "asset_size": sz,
            "sha256": sha256,
            "html_url": html_url,
        }
    except Exception as e:
        return {**base_info, "ok": False, "error": str(e)}


def _open_ipv4_https_stream(url: str, timeout: float = 20.0, max_redirects: int = 6):
    """Follow HTTPS redirects using IPv4-first sockets so downloads never stall on broken IPv6."""
    cur_url = url
    for _ in range(max_redirects):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        port = parsed.port or 443
        path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        connected = False
        import time
        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.35 * attempt)
            for fam in (socket.AF_INET, socket.AF_INET6):
                try:
                    infos = socket.getaddrinfo(host, port, fam, socket.SOCK_STREAM)
                    if not infos:
                        continue
                    ip = infos[0][4][0]
                    sock = socket.create_connection((ip, port), timeout=timeout)
                    ssock = _FAST_SSL.wrap_socket(sock, server_hostname=host)
                    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=_FAST_SSL)
                    conn.sock = ssock
                    conn.request(
                        "GET",
                        path_q,
                        headers={
                            "Host": host,
                            "User-Agent": API_HEADERS["User-Agent"],
                            "Accept": "application/octet-stream,*/*",
                            "Connection": "close",
                        },
                    )
                    resp = conn.getresponse()
                    connected = True
                    break
                except Exception:
                    continue
            if connected:
                break
        if not connected:
            raise ConnectionError(f"החיבור לשרת העדכונים ({host}) נכשל")

        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("Location")
            resp.close()
            conn.close()
            if not loc:
                raise ConnectionError("הפניית הורדה חסרה מ-GitHub")
            cur_url = urllib.parse.urljoin(cur_url, loc)
            continue

        if resp.status != 200:
            st = resp.status
            resp.close()
            conn.close()
            raise ConnectionError(f"שרת GitHub החזיר שגיאה HTTP {st}")

        return conn, resp
    raise ConnectionError("יותר מדי הפניות בהורדה מ-GitHub")


def get_running_exe_target(archive_root: Path) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    # Dev mode fallback: update the built portable EXE in archive_root
    cand = archive_root / "תוכנת העתקת שיעורי רב דוד אמיתי.exe"
    if cand.exists():
        return cand
    for p in archive_root.glob("*.exe"):
        return p.resolve()
    return cand


def download_and_stage_exe_update(
    download_url: str,
    expected_size: int,
    expected_sha256: str,
    target_exe: Path,
    progress_cb=None,
) -> tuple[bool, str, Path | None]:
    tmp_dl = target_exe.with_name(f".{target_exe.name}.part_upd")
    staged_new = target_exe.with_name(f"{target_exe.name}.new")
    tmp_dl.unlink(missing_ok=True)
    staged_new.unlink(missing_ok=True)

    conn = None
    resp = None
    try:
        conn, resp = _open_ipv4_https_stream(download_url, timeout=25.0)
        total = int(resp.getheader("Content-Length") or expected_size or 0)
        hasher = hashlib.sha256()
        downloaded = 0
        first_bytes = b""

        with open(tmp_dl, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                if len(first_bytes) < 2:
                    first_bytes += chunk[:2]
                f.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(downloaded, total)

        if downloaded < 4_000_000 or first_bytes[:2] != b"MZ":
            tmp_dl.unlink(missing_ok=True)
            return (False, "הקובץ שירד אינו קובץ תוכנה תקין של Windows (PE MZ)", None)

        if expected_size > 0 and downloaded != expected_size:
            tmp_dl.unlink(missing_ok=True)
            return (False, f"ההורדה נקטעה באמצע ({downloaded:,} מתוך {expected_size:,} בתים)", None)

        if expected_sha256:
            actual_sha = hasher.hexdigest().lower()
            if actual_sha != expected_sha256.lower():
                tmp_dl.unlink(missing_ok=True)
                return (False, "חתימת האבטחה (SHA-256) של העדכון לא תאמה — העדכון בוטל להגנת הקובץ", None)

        os.replace(str(tmp_dl), str(staged_new))
        return (True, "ok", staged_new)
    except Exception as e:
        tmp_dl.unlink(missing_ok=True)
        return (False, f"שגיאה בהורדת העדכון: {e}", None)
    finally:
        try:
            if resp:
                resp.close()
            if conn:
                conn.close()
        except Exception:
            pass


def spawn_windows_self_replace_and_relaunch(target_exe: Path, staged_exe: Path, relaunch: bool = True):
    """Spawn a detached UTF-8-BOM PowerShell helper to replace target_exe after exit and relaunch it."""
    ps1_path = Path(tempfile.gettempdir()) / f"rav_amitai_self_update_{os.getpid()}.ps1"
    relaunch_line = "if (Test-Path -LiteralPath $TargetExe) { Start-Process -FilePath $TargetExe }" if relaunch else ""
    ps_script = f"""param(
    [int]$OldPid,
    [string]$TargetExe,
    [string]$NewExe
)
for ($i = 0; $i -lt 50; $i++) {{
    if (-not (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 200
}}
for ($j = 0; $j -lt 25; $j++) {{
    try {{
        Move-Item -LiteralPath $NewExe -Destination $TargetExe -Force -ErrorAction Stop
        break
    }} catch {{
        Start-Sleep -Milliseconds 300
    }}
}}
{relaunch_line}
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""
    ps1_path.write_text(ps_script, encoding="utf-8-sig")
    cmd = [
        "powershell.exe",
        "-NoProfile",
        "-WindowStyle", "Hidden",
        "-ExecutionPolicy", "Bypass",
        "-File", str(ps1_path),
        "-OldPid", str(os.getpid()),
        "-TargetExe", str(target_exe),
        "-NewExe", str(staged_exe),
    ]
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0),
        close_fds=True,
    )
