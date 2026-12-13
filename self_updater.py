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

APP_VERSION = "1.0.11"
DEFAULT_GITHUB_REPO = "chaimbarilan-svg/rav-david-amitai-app"

# Strict verified TLS context using Windows OS Trusted Root Certificate Store (blocks MitM attacks on public Wi-Fi!)
_VERIFIED_SSL = ssl.create_default_context()
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if os.name == "nt" else 0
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
    bnames = ("לא למחוק - קובצי הפעלה של התוכנה", "_bin")
    candidates = [archive_root / bn / "app_repo.json" for bn in bnames]
    try:
        for child in archive_root.iterdir():
            if child.is_dir():
                for bn in bnames:
                    p = child / bn / "app_repo.json"
                    if p.exists():
                        candidates.insert(0, p)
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


def _connect_ipv4_first_tls(host: str, port: int = 443, connect_timeout: float = 6.0, read_timeout: float = 30.0):
    """
    Connect over IPv4 FIRST across all returned A-records & retries (never falling into a 25s dead-IPv6 black hole
    on transient ISP 10054 resets!). Falls back to IPv6 with a fast 3s connect timeout only if IPv4 is unavailable.
    """
    import time
    last_err = None
    # Pass 1: IPv4 with retries across all CDN IPs
    try:
        v4_infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except Exception as e:
        v4_infos = []
        last_err = e

    if v4_infos:
        v4_ips = []
        for inf in v4_infos:
            ip = inf[4][0]
            if ip not in v4_ips:
                v4_ips.append(ip)
        for attempt in range(4):
            if attempt > 0:
                time.sleep(0.3 * attempt)
            ip = v4_ips[attempt % len(v4_ips)]
            sock = None
            try:
                sock = socket.create_connection((ip, port), timeout=connect_timeout)
                sock.settimeout(read_timeout)
                ssock = _VERIFIED_SSL.wrap_socket(sock, server_hostname=host)
                ssock.settimeout(read_timeout)
                conn = http.client.HTTPSConnection(host, port, timeout=read_timeout, context=_VERIFIED_SSL)
                conn.sock = ssock
                return conn
            except Exception as e:
                last_err = e
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass

    # Pass 2: Fast IPv6 fallback ONLY if all IPv4 attempts failed
    try:
        v6_infos = socket.getaddrinfo(host, port, socket.AF_INET6, socket.SOCK_STREAM)
        for inf in v6_infos[:2]:
            sock = None
            try:
                sock = socket.create_connection((inf[4][0], port), timeout=3.0)
                sock.settimeout(read_timeout)
                ssock = _VERIFIED_SSL.wrap_socket(sock, server_hostname=host)
                ssock.settimeout(read_timeout)
                conn = http.client.HTTPSConnection(host, port, timeout=read_timeout, context=_VERIFIED_SSL)
                conn.sock = ssock
                return conn
            except Exception as e:
                last_err = e
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
    except Exception:
        pass

    raise ConnectionError(f"לא ניתן להתחבר אל {host} ({last_err})")


def _fast_https_request(host: str, path: str, headers: dict, timeout: float = 10.0):
    """IPv4-first HTTPS GET with automatic retry against transient ISP resets during request/read."""
    import time
    last_err = None
    for attempt in range(3):
        if attempt > 0:
            time.sleep(0.3 * attempt)
        conn = None
        try:
            conn = _connect_ipv4_first_tls(host, 443, connect_timeout=5.5, read_timeout=timeout)
            conn.request("GET", path, headers={**headers, "Host": host, "Connection": "close"})
            resp = conn.getresponse()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            body = resp.read()
            conn.close()
            return resp.status, hdrs, body
        except Exception as e:
            last_err = e
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass
    raise ConnectionError(f"לא ניתן להתחבר אל {host} ({last_err})")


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
        # Enforce strict HTTPS GitHub domain origin for release binary downloads
        allowed_prefixes = (
            f"https://github.com/{repo}/releases/download/",
            "https://objects.githubusercontent.com/",
            "https://release-assets.githubusercontent.com/",
        )
        if dl_url and not dl_url.startswith(allowed_prefixes):
            return {**base_info, "ok": False, "error": "מקור ההורדה אינו שרת GitHub הרשמי"}
        sz = int(exe_asset.get("size") or 0)
        digest = (exe_asset.get("digest") or "").strip()
        sha256 = digest.split("sha256:", 1)[1].strip().lower() if digest.startswith("sha256:") else ""
        has_upd = bool(dl_url) and bool(sha256) and (parse_semver(remote_ver) > parse_semver(APP_VERSION))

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


def _open_ipv4_https_stream(url: str, start_byte: int = 0, timeout: float = 35.0, max_redirects: int = 6):
    """Follow HTTPS redirects using strict IPv4-first sockets + optional HTTP Range resume."""
    import time
    cur_url = url
    for _ in range(max_redirects):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        port = parsed.port or 443
        path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")

        resp = None
        conn = None
        last_err = None
        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.35 * attempt)
            try:
                conn = _connect_ipv4_first_tls(host, port, connect_timeout=6.5, read_timeout=timeout)
                req_hdrs = {
                    "Host": host,
                    "User-Agent": API_HEADERS["User-Agent"],
                    "Accept": "application/octet-stream,*/*",
                    "Connection": "close",
                }
                if start_byte > 0:
                    req_hdrs["Range"] = f"bytes={start_byte}-"
                conn.request("GET", path_q, headers=req_hdrs)
                resp = conn.getresponse()
                break
            except Exception as e:
                last_err = e
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
                conn = None
                resp = None

        if resp is None:
            raise ConnectionError(f"החיבור לשרת העדכונים ({host}) נכשל: {last_err}")

        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("Location")
            resp.close()
            conn.close()
            if not loc:
                raise ConnectionError("הפניית הורדה חסרה מ-GitHub")
            cur_url = urllib.parse.urljoin(cur_url, loc)
            continue

        if resp.status not in (200, 206):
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


def _resolve_direct_cdn_url(download_url: str, max_redirects: int = 6) -> tuple[str, bool]:
    """Resolve GitHub Release 302 redirects once and check if CDN supports HTTP 206 Range requests."""
    import time
    cur_url = download_url
    for _ in range(max_redirects):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        port = parsed.port or 443
        path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
        conn = None
        resp = None
        last_err = None
        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.3 * attempt)
            try:
                conn = _connect_ipv4_first_tls(host, port, connect_timeout=6.5, read_timeout=20.0)
                conn.request(
                    "GET",
                    path_q,
                    headers={
                        "Host": host,
                        "User-Agent": API_HEADERS["User-Agent"],
                        "Range": "bytes=0-0",
                        "Connection": "close",
                    },
                )
                resp = conn.getresponse()
                break
            except Exception as e:
                last_err = e
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
                conn = None
        if resp is None:
            raise ConnectionError(f"החיבור לשרת העדכונים ({host}) נכשל: {last_err}")
        st = resp.status
        loc = resp.getheader("Location")
        resp.read(16)
        resp.close()
        conn.close()
        if st in (301, 302, 303, 307, 308) and loc:
            cur_url = urllib.parse.urljoin(cur_url, loc)
            continue
        return cur_url, (st == 206)
    return cur_url, False


def download_and_stage_exe_update(
    download_url: str,
    expected_size: int,
    expected_sha256: str,
    target_exe: Path,
    progress_cb=None,
) -> tuple[bool, str, Path | None]:
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor, as_completed

    tmp_dl = target_exe.with_name(f".{target_exe.name}.part_upd")
    staged_new = target_exe.with_name(f"{target_exe.name}.new")
    tmp_dl.unlink(missing_ok=True)
    staged_new.unlink(missing_ok=True)

    try:
        cdn_url, supports_range = _resolve_direct_cdn_url(download_url)

        if supports_range and expected_size > 2_000_000:
            # Fast 6-connection parallel Range downloader (3x-4x faster on Wi-Fi + independent per-part retries!)
            n_parts = 6
            part_sz = (expected_size + n_parts - 1) // n_parts
            ranges = [(i, i * part_sz, min(expected_size - 1, (i + 1) * part_sz - 1)) for i in range(n_parts)]
            prog_lock = threading.Lock()
            shared_done = [0]

            def _dl_part(tup):
                idx, lo, hi = tup
                parsed = urllib.parse.urlparse(cdn_url)
                host = parsed.hostname
                port = parsed.port or 443
                pq = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
                buf = bytearray()
                last_e = None
                for retry in range(5):
                    if lo + len(buf) > hi:
                        break
                    if retry > 0:
                        time.sleep(0.4 * retry)
                    cur_lo = lo + len(buf)
                    c = None
                    r = None
                    try:
                        c = _connect_ipv4_first_tls(host, port, connect_timeout=6.5, read_timeout=35.0)
                        c.request(
                            "GET",
                            pq,
                            headers={
                                "Host": host,
                                "User-Agent": API_HEADERS["User-Agent"],
                                "Range": f"bytes={cur_lo}-{hi}",
                                "Connection": "close",
                            },
                        )
                        r = c.getresponse()
                        if r.status != 206:
                            raise ConnectionError(f"HTTP {r.status}")
                        while True:
                            ch = r.read(65536)
                            if not ch:
                                break
                            buf.extend(ch)
                            if progress_cb:
                                with prog_lock:
                                    shared_done[0] += len(ch)
                                    cur_tot = shared_done[0]
                                progress_cb(cur_tot, expected_size)
                    except Exception as e:
                        last_e = e
                    finally:
                        try:
                            if r:
                                r.close()
                            if c:
                                c.close()
                        except Exception:
                            pass
                if lo + len(buf) <= hi:
                    raise ConnectionError(f"חלק {idx+1} בהורדה נקטע: {last_e}")
                return idx, bytes(buf)

            parts = [b""] * n_parts
            with ThreadPoolExecutor(max_workers=n_parts) as ex:
                futs = [ex.submit(_dl_part, rg) for rg in ranges]
                for fut in as_completed(futs):
                    i, p_bytes = fut.result()
                    parts[i] = p_bytes
            raw_data = b"".join(parts)
            tmp_dl.write_bytes(raw_data)
        else:
            downloaded = 0
            total = expected_size or 0
            last_err = None
            for resume_try in range(5):
                conn = None
                resp = None
                try:
                    if resume_try > 0:
                        time.sleep(0.5 * resume_try)
                    conn, resp = _open_ipv4_https_stream(download_url, start_byte=downloaded, timeout=40.0)
                    if resp.status == 200 and downloaded > 0:
                        downloaded = 0
                        tmp_dl.unlink(missing_ok=True)
                    cl = int(resp.getheader("Content-Length") or 0)
                    if resp.status == 200 and cl > 0:
                        total = cl
                    elif resp.status == 206 and cl > 0 and total == 0:
                        total = downloaded + cl
                    mode = "ab" if (resp.status == 206 and downloaded > 0) else "wb"
                    with open(tmp_dl, mode) as f:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            downloaded += len(chunk)
                            if progress_cb:
                                progress_cb(downloaded, total)
                    if total == 0 or downloaded >= total:
                        break
                except Exception as e:
                    last_err = e
                    continue
                finally:
                    try:
                        if resp:
                            resp.close()
                        if conn:
                            conn.close()
                    except Exception:
                        pass
            if not tmp_dl.exists() or (expected_size > 0 and downloaded != expected_size):
                tmp_dl.unlink(missing_ok=True)
                return (False, f"שגיאת רשת בהורדת העדכון: {last_err or 'ההורדה נקטעה'}", None)
            raw_data = tmp_dl.read_bytes()

        if len(raw_data) < 4_000_000 or raw_data[:2] != b"MZ":
            tmp_dl.unlink(missing_ok=True)
            return (False, "הקובץ שירד אינו קובץ תוכנה תקין של Windows (PE MZ)", None)

        if expected_size > 0 and len(raw_data) != expected_size:
            tmp_dl.unlink(missing_ok=True)
            return (False, f"ההורדה נקטעה באמצע ({len(raw_data):,} מתוך {expected_size:,} בתים)", None)

        if expected_sha256:
            actual_sha = hashlib.sha256(raw_data).hexdigest().lower()
            if actual_sha != expected_sha256.lower():
                tmp_dl.unlink(missing_ok=True)
                return (False, "חתימת האבטחה (SHA-256) של העדכון לא תאמה — העדכון בוטל להגנת הקובץ", None)

        os.replace(str(tmp_dl), str(staged_new))
        return (True, "ok", staged_new)
    except Exception as e:
        tmp_dl.unlink(missing_ok=True)
        return (False, f"שגיאה בהורדת העדכון: {e}", None)


def spawn_windows_self_replace_and_relaunch(target_exe: Path, staged_exe: Path, relaunch: bool = True):
    """
    Atomically replace target_exe with staged_exe and relaunch:
      1. Fast path (NTFS / exFAT): Direct in-process atomic rename (target_exe -> hidden ._old_app_*.tmp,
         staged_exe -> target_exe) in 1ms, followed by spawning target_exe + background cleanup of ._old_app_*.tmp!
      2. Fallback (FAT32 USB sticks where open .exe rename raises PermissionError): Spawn PowerShell with
         CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP (NEVER DETACHED_PROCESS!) to swap after exit and relaunch.
    """
    import ctypes
    import time

    swapped_in_process = False
    bak_path = target_exe.with_name(f"._old_app_{int(time.time())}_{os.getpid()}.tmp")
    try:
        if target_exe.exists():
            os.replace(str(target_exe), str(bak_path))
            if os.name == "nt":
                try:
                    ctypes.windll.kernel32.SetFileAttributesW(str(bak_path), 0x02)  # FILE_ATTRIBUTE_HIDDEN
                except Exception:
                    pass
        os.replace(str(staged_exe), str(target_exe))
        swapped_in_process = True
    except OSError:
        if bak_path.exists() and not target_exe.exists():
            try:
                os.replace(str(bak_path), str(target_exe))
            except OSError:
                pass

    if swapped_in_process:
        if relaunch and target_exe.exists():
            subprocess.Popen(
                [str(target_exe)],
                cwd=str(target_exe.parent),
                creationflags=CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        if bak_path.exists():
            # Pass path via environment variable (zero PowerShell string interpolation / apostrophe injection risk!)
            clean_env = dict(os.environ)
            clean_env["RAV_CLEAN_BAK"] = str(bak_path)
            clean_cmd = [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "Start-Sleep -Seconds 4; if ($env:RAV_CLEAN_BAK) { Remove-Item -LiteralPath $env:RAV_CLEAN_BAK -Force -ErrorAction SilentlyContinue }"
            ]
            try:
                subprocess.Popen(
                    clean_cmd,
                    env=clean_env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
                    close_fds=True,
                )
            except Exception:
                pass
        return

    ps1_path = Path(tempfile.gettempdir()) / f"rav_amitai_self_update_{os.getpid()}.ps1"
    relaunch_line = "if (Test-Path -LiteralPath $TargetExe) { Start-Process -FilePath $TargetExe }" if relaunch else ""
    ps_script = f"""param(
    [int]$OldPid,
    [string]$TargetExe,
    [string]$NewExe
)
Start-Sleep -Milliseconds 1000
Get-Process -ErrorAction SilentlyContinue | Where-Object {{ $_.Id -eq $OldPid -or $_.Path -eq $TargetExe }} | Stop-Process -Force -ErrorAction SilentlyContinue
for ($i = 0; $i -lt 30; $i++) {{
    $alive = Get-Process -ErrorAction SilentlyContinue | Where-Object {{ $_.Id -eq $OldPid -or $_.Path -eq $TargetExe }}
    if (-not $alive) {{ break }}
    $alive | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 250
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
        creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
