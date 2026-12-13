r"""
Portable Transfer & Compression App for Rav David Amitai's Shiurim Archive.
Designed to run directly from a USB flash drive on any Windows 10/11 PC
with ZERO installation (bundles UI + portrait + uses portable _bin\ffmpeg.exe).
"""
import base64
import ctypes
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mutagen.id3 import ID3, ID3NoHeaderError
import archive_extras
import feedback
import remote_patches
import self_updater
import updater

# ---------------------------------------------------------------------------
# Path resolution (works both frozen via PyInstaller and running from .py)
# ---------------------------------------------------------------------------
def get_bundle_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def get_archive_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        return exe_dir
    # Dev mode fallback (no hardcoded username!)
    default_root = Path.home() / "Downloads" / "כל שיעורי הרב דוד אמיתי"
    if default_root.exists():
        return default_root
    return Path.cwd()


DIST_BIN_DIR_NAME = "לא למחוק - קובצי הפעלה של התוכנה"
BIN_DIR_NAMES = (DIST_BIN_DIR_NAME, "_bin")


def find_bin_dir(archive_root: Path) -> Path | None:
    """Dynamically locate the portable tools dir even if '00 - קטלוג מלא וחיפוש מהיר' was renamed."""
    for bname in BIN_DIR_NAMES:
        direct = archive_root / bname
        if direct.is_dir():
            return direct
    for child in archive_root.iterdir():
        if child.is_dir():
            for bname in BIN_DIR_NAMES:
                cand = child / bname
                if cand.is_dir() and ((cand / "ffmpeg.exe").exists() or (cand / "yt-dlp.exe").exists()):
                    return cand
    return None


def find_ffmpeg(archive_root: Path) -> str:
    bdir = find_bin_dir(archive_root)
    candidates = []
    if bdir:
        candidates.append(bdir / "ffmpeg.exe")
    candidates += [
        Path(sys.executable).resolve().parent / "_bin" / "ffmpeg.exe",
        get_bundle_dir() / "ffmpeg.exe",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    which = shutil.which("ffmpeg")
    return which or "ffmpeg"


def find_ytdlp(archive_root: Path) -> str:
    bdir = find_bin_dir(archive_root)
    candidates = []
    if bdir:
        candidates.append(bdir / "yt-dlp.exe")
    candidates.append(Path(sys.executable).resolve().parent / "_bin" / "yt-dlp.exe")
    for c in candidates:
        if c.exists():
            return str(c)
    return shutil.which("yt-dlp") or "yt-dlp"


ARCHIVE_ROOT = get_archive_root()
BUNDLE_DIR = get_bundle_dir()
FFMPEG_BIN = find_ffmpeg(ARCHIVE_ROOT)
YTDLP_BIN = find_ytdlp(ARCHIVE_ROOT)

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---------------------------------------------------------------------------
# Windows native removable drive detection (instant, zero console popups)
# ---------------------------------------------------------------------------
def list_target_drives() -> list[dict]:
    drives = []
    if os.name != "nt":
        return drives

    k32 = ctypes.windll.kernel32
    bitmask = k32.GetLogicalDrives()
    src_drive = str(ARCHIVE_ROOT.resolve())[:2].upper()

    for i in range(26):
        if not (bitmask & (1 << i)):
            continue
        letter = chr(65 + i)
        root_str = f"{letter}:\\"
        dtype = k32.GetDriveTypeW(root_str)
        # 2 = DRIVE_REMOVABLE (USB flash / SD card / Nokia / MP3 player)
        # 3 = DRIVE_FIXED (show only non-C external/secondary drives)
        if dtype not in (2, 3):
            continue
        if letter == "C":
            continue
        if f"{letter}:" == src_drive and dtype == 2:
            # Never list the source USB drive itself as a target!
            continue

        vol_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        ok_vol = k32.GetVolumeInformationW(
            root_str, vol_buf, 261, None, None, None, fs_buf, 261
        )
        if not ok_vol:
            # Empty card reader slot with no media inserted
            continue

        free_bytes = ctypes.c_ulonglong(0)
        total_bytes = ctypes.c_ulonglong(0)
        k32.GetDiskFreeSpaceExW(
            root_str, None, ctypes.byref(total_bytes), ctypes.byref(free_bytes)
        )
        if total_bytes.value <= 0:
            continue

        label = vol_buf.value.strip() or ("כונן נשלף" if dtype == 2 else "כונן חיצוני")
        kind_he = "כונן נשלף / נגן (מומלץ)" if dtype == 2 else "כונן נוסף"
        drives.append({
            "path": root_str,
            "label": label,
            "kind_he": kind_he,
            "is_removable": dtype == 2,
            "free_bytes": free_bytes.value,
            "total_bytes": total_bytes.value,
        })

    # Removable drives first
    drives.sort(key=lambda d: (0 if d["is_removable"] else 1, d["path"]))
    return drives


def browse_folder_dialog() -> dict:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="בחר תיקיית יעד להעברת השיעורים")
        root.destroy()
        if not folder:
            return {"path": ""}
        p = Path(folder)
        free_b, total_b = 0, 0
        try:
            usage = shutil.disk_usage(p)
            free_b, total_b = usage.free, usage.total
        except Exception:
            pass
        return {"path": str(p), "free_bytes": free_b, "total_bytes": total_b}
    except Exception:
        return {"path": ""}


# ---------------------------------------------------------------------------
# Fast Archive Indexer (0.15s even on slow USB flash drives!)
# ---------------------------------------------------------------------------
def _scan_node(dir_path: Path, node_id: str) -> tuple[dict | None, int, float]:
    """Recursively scan any folder depth (1, 2, 3, 4+ levels) for MP3s, skipping shortcuts & source sheets."""
    files = []
    children = []
    cnt = 0
    dur_sum = 0.0

    for entry in sorted(dir_path.iterdir(), key=lambda p: p.name):
        if entry.is_file() and entry.suffix.lower() == ".mp3" and not entry.name.endswith(".l1p.mp3"):
            sz = entry.stat().st_size
            dur = max(5.0, sz / 8000.0)
            rel_str = str(entry.relative_to(ARCHIVE_ROOT)).replace("\\", "/")
            files.append({
                "rel": rel_str,
                "name": entry.stem,
                "path_str": rel_str,
                "bytes": sz,
                "dur": round(dur),
            })
            cnt += 1
            dur_sum += dur
        elif entry.is_dir():
            if entry.name == "דפי מקורות" or "קיצורי דרך" in entry.name:
                continue
            child_node, c_cnt, c_dur = _scan_node(entry, f"{node_id}_{len(children)}")
            if child_node:
                children.append(child_node)
                cnt += c_cnt
                dur_sum += c_dur

    if not files and not children:
        return (None, 0, 0.0)
    return ({"id": node_id, "name": dir_path.name, "children": children, "files": files}, cnt, dur_sum)


def build_catalog_payload() -> dict:
    mains = []
    total_files = 0
    total_dur = 0.0
    skip_dirs = {DIST_BIN_DIR_NAME, "_bin", "System Volume Information", "$RECYCLE.BIN"}

    for mdir in sorted(ARCHIVE_ROOT.iterdir(), key=lambda p: p.name):
        if not mdir.is_dir():
            continue
        if mdir.name in skip_dirs or mdir.name.startswith((".", "_", "$")):
            continue
        if "דפי מקורות" in mdir.name or "קיצורי דרך" in mdir.name:
            continue
        node, cnt, dur = _scan_node(mdir, f"n_{len(mains)}")
        if node and cnt > 0:
            mains.append(node)
            total_files += cnt
            total_dur += dur

    # Dynamically count unique PDFs in any top-level 'דפי מקורות' folder
    total_sheets = 0
    for d in ARCHIVE_ROOT.iterdir():
        if d.is_dir() and "דפי מקורות" in d.name:
            total_sheets = len(list(d.rglob("*.pdf")))
            break

    hist = updater.get_sync_history(ARCHIVE_ROOT)
    return {
        "app_version": self_updater.APP_VERSION,
        "github_repo": self_updater.get_github_repo(ARCHIVE_ROOT),
        "archive_root": str(ARCHIVE_ROOT),
        "mains": mains,
        "total_files": total_files,
        "total_hours": round(total_dur / 3600.0, 1),
        "total_sheets": total_sheets,
        **hist,
    }


# ---------------------------------------------------------------------------
# Parallel Conversion & Multi-Job Concurrent Transfer Engine
# ---------------------------------------------------------------------------
job_lock = threading.Lock()
TRANSFER_JOBS: dict[str, dict] = {}
JOB_CANCEL_EVENTS: dict[str, threading.Event] = {}
LATEST_JOB_ID: str = ""


def _snapshot_jobs_unlocked() -> list[dict]:
    items = [dict(j) for j in TRANSFER_JOBS.values()]
    items.sort(key=lambda x: x.get("started_at", 0), reverse=True)
    return items


def copy_id3_tags(src_mp3: Path, dst_mp3: Path):
    """Preserve 100% of Nokia 235 ID3v2.3 tags + 300x300 Baseline JPEG APIC cover art."""
    try:
        src_tags = ID3(str(src_mp3))
    except ID3NoHeaderError:
        return
    dst_tags = ID3()
    for frame in src_tags.values():
        dst_tags.add(frame)
    dst_tags.save(str(dst_mp3), v1=0, v2_version=3)


def build_atempo_chain(speed: float) -> str:
    """Chain FFmpeg atempo filters so any speed (e.g. 0.5x..4.0x) is valid."""
    speed = max(0.25, min(4.0, speed))
    parts = []
    cur = speed
    while cur > 2.0:
        parts.append("atempo=2.0")
        cur /= 2.0
    while cur < 0.5:
        parts.append("atempo=0.5")
        cur /= 0.5
    parts.append(f"atempo={cur:.4f}")
    return ",".join(parts)


def process_one_file(
    rel_path: str,
    target_base: Path,
    speed: float,
    bitrate: str,
    skip_existing: bool,
    cancel_ev: threading.Event,
) -> tuple[str, str]:
    if cancel_ev.is_set():
        return ("cancelled", rel_path)

    src = (ARCHIVE_ROOT / rel_path).resolve()
    dst = (target_base / rel_path).resolve()
    # Strict path-traversal & file-type guard
    if (
        not src.is_relative_to(ARCHIVE_ROOT.resolve())
        or not dst.is_relative_to(target_base.resolve())
        or src.suffix.lower() != ".mp3"
        or any(bn in src.relative_to(ARCHIVE_ROOT.resolve()).parts for bn in BIN_DIR_NAMES)
        or not src.is_file()
    ):
        return ("err:blocked_unsafe_path", Path(rel_path).name)
    dst.parent.mkdir(parents=True, exist_ok=True)

    if skip_existing and dst.exists() and dst.stat().st_size > 10_000:
        return ("skipped", src.name)

    # Fast direct copy when no speed or bitrate change!
    if bitrate == "original" and abs(speed - 1.0) < 0.01:
        tmp_dst = dst.with_suffix(".tmp_copy")
        try:
            shutil.copy2(str(src), str(tmp_dst))
            tmp_dst.replace(dst)
            return ("ok", src.name)
        except Exception as e:
            tmp_dst.unlink(missing_ok=True)
            return (f"err:{e}", src.name)

    # Re-encode with FFmpeg (fast speech mode: compression_level 7) + preserve ID3v2.3 cover!
    tmp_out = dst.with_suffix(".tmp.mp3")
    tmp_out.unlink(missing_ok=True)

    cmd = [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn"]
    if abs(speed - 1.0) >= 0.01:
        cmd += ["-af", build_atempo_chain(speed)]

    if bitrate == "original":
        cmd += ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "64k", "-compression_level", "7"]
    elif bitrate == "48k":
        cmd += ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "48k", "-compression_level", "7"]
    elif bitrate == "32k":
        cmd += ["-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "32k", "-compression_level", "7"]
    elif bitrate == "24k":
        cmd += ["-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-abr", "1", "-b:a", "24k", "-compression_level", "7"]
    elif bitrate == "16k":
        cmd += ["-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "16k", "-compression_level", "7"]
    else:  # 12k ultra-compact speech (~3 GB for entire 627h archive!)
        cmd += ["-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-abr", "1", "-b:a", "12k", "-compression_level", "7"]

    cmd += ["-map_metadata", "-1", str(tmp_out)]

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
        )
        while proc.poll() is None:
            if cancel_ev.is_set():
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                tmp_out.unlink(missing_ok=True)
                return ("cancelled", src.name)
            time.sleep(0.15)
        err_bytes = proc.stderr.read() if proc.stderr else b""
        err_txt = err_bytes.decode("utf-8", errors="replace")
        if cancel_ev.is_set():
            tmp_out.unlink(missing_ok=True)
            return ("cancelled", src.name)
        if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 2048:
            tmp_out.unlink(missing_ok=True)
            return (f"ffmpeg_err:{err_txt[:100]}", src.name)
        copy_id3_tags(src, tmp_out)
        tmp_out.replace(dst)
        return ("ok", src.name)
    except Exception as e:
        tmp_out.unlink(missing_ok=True)
        return (f"err:{e}", src.name)


def copy_related_sheets(selected_rels: list[str], target_base: Path, inc_txt: bool, inc_pdf: bool) -> int:
    if not inc_txt and not inc_pdf:
        return 0
    copied = 0
    seen_dirs = set()
    for rel in selected_rels:
        parent_rel = Path(rel).parent
        if parent_rel in seen_dirs:
            continue
        seen_dirs.add(parent_rel)
        sh_src_dir = ARCHIVE_ROOT / parent_rel / "דפי מקורות"
        if not sh_src_dir.exists():
            continue
        sh_dst_dir = target_base / parent_rel / "דפי מקורות"
        for f in sh_src_dir.iterdir():
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            if (ext == ".txt" and inc_txt) or (ext == ".pdf" and inc_pdf):
                sh_dst_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(f), str(sh_dst_dir / f.name))
                copied += 1
    return copied


def copy_portable_app_self(target_base: Path) -> bool:
    """
    Copy the COMPLETE portable app & archive experience to target_base:
      - Portable EXE
      - 00 - קטלוג מלא וחיפוש מהיר (_bin tools, theme visuals, freshly built HTML/CSV catalog)
      - 13 - דפי מקורות (central PDF + TXT library)
    """
    try:
        copied_any = False
        if getattr(sys, "frozen", False):
            exe_src = Path(sys.executable).resolve()
            shutil.copy2(str(exe_src), str(target_base / exe_src.name))
            copied_any = True
        else:
            for cand in ARCHIVE_ROOT.glob("*.exe"):
                shutil.copy2(str(cand), str(target_base / cand.name))
                copied_any = True
                break

        cat_dst = target_base / archive_extras.CATALOG_DIR_NAME
        cat_dst.mkdir(parents=True, exist_ok=True)
        bdir = find_bin_dir(ARCHIVE_ROOT)
        if bdir and bdir.is_dir():
            dst_bin = cat_dst / DIST_BIN_DIR_NAME
            dst_bin.mkdir(parents=True, exist_ok=True)
            for f in bdir.iterdir():
                if f.is_file():
                    shutil.copy2(str(f), str(dst_bin / f.name))

        archive_extras.copy_full_catalog_visuals(ARCHIVE_ROOT, target_base)
        archive_extras.copy_central_source_sheets(ARCHIVE_ROOT, target_base, inc_txt=True, inc_pdf=True)
        archive_extras.rebuild_destination_catalog_files(target_base)
        return copied_any
    except Exception:
        return False


def _resolve_target_base(payload: dict) -> Path:
    dest_root = Path(payload["dest_root"]).resolve()
    raw_dest_name = (payload.get("dest_folder_name") or "שיעורי הרב דוד אמיתי").strip()
    dest_name = re.sub(r'[\\/:*?"<>|]+', " - ", raw_dest_name).replace("..", "").strip(" .")
    target_base = (dest_root / dest_name).resolve() if dest_name else dest_root
    if not target_base.is_relative_to(dest_root):
        target_base = dest_root
    return target_base


def run_transfer_job(job_id: str, payload: dict, target_base: Path, cancel_ev: threading.Event):
    files = payload.get("files") or []
    target_base.mkdir(parents=True, exist_ok=True)

    speed = float(payload.get("speed") or 1.0)
    bitrate = str(payload.get("bitrate") or "original")
    copy_self = bool(payload.get("copy_self", False))
    inc_txt = True if copy_self else bool(payload.get("include_txt"))
    inc_pdf = True if copy_self else bool(payload.get("include_pdf"))
    inc_icons = True  # Always transfer custom folder icons & images by default
    inc_shortcuts = True if copy_self else bool(payload.get("include_shortcuts", True))
    skip_existing = bool(payload.get("skip_existing", True))

    def _upd(**kw):
        with job_lock:
            j = TRANSFER_JOBS.get(job_id)
            if j is not None:
                j.update(kw)

    try:
        workers = 2 if (bitrate == "original" and abs(speed - 1.0) < 0.01) else min(4, max(2, (os.cpu_count() or 4) // 2))

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [
                ex.submit(process_one_file, rel, target_base, speed, bitrate, skip_existing, cancel_ev)
                for rel in files
            ]
            for fut in as_completed(futs):
                status, fname = fut.result()
                with job_lock:
                    j = TRANSFER_JOBS.get(job_id)
                    if j is None:
                        continue
                    if status == "ok":
                        j["ok"] += 1
                        j["done"] += 1
                    elif status == "skipped":
                        j["skipped"] += 1
                        j["done"] += 1
                    elif status == "cancelled":
                        j["cancelled"] = True
                    else:
                        j["failed"] += 1
                        j["done"] += 1
                    j["current_file"] = fname

        sheets_n = 0
        icons_n = 0
        shortcuts_n = 0
        app_ok = False
        if not cancel_ev.is_set():
            sheets_n = copy_related_sheets(files, target_base, inc_txt, inc_pdf)
            if copy_self:
                _upd(current_file="מעתיק את התוכנה הניידת, קטלוג החיפוש ודפי המקורות...")
                app_ok = copy_portable_app_self(target_base)
            if inc_shortcuts:
                _upd(current_file="יוצר תיקיות קיצורי דרך לשיעורים קשורים...")
                shortcuts_n = archive_extras.build_destination_cross_shortcuts(target_base)
            if inc_icons:
                _upd(current_file="מעתיק ומפעיל תמונות וסמלי תיקיות מעוצבים...")
                icons_n = archive_extras.copy_folder_icons(ARCHIVE_ROOT, target_base)
        else:
            _upd(cancelled=True)

        _upd(
            sheets_copied=sheets_n,
            icons_copied=icons_n,
            shortcuts_created=shortcuts_n,
            app_copied=app_ok,
        )
    except Exception as e:
        _upd(error=str(e))
    finally:
        _upd(running=False, current_file="", finished_at=time.time())


# ---------------------------------------------------------------------------
# New-Shiurim Auto-Updater & Live Scan Job
# ---------------------------------------------------------------------------
scan_lock = threading.Lock()
scan_state = {
    "running": False,
    "done": 0,
    "total": 7,
    "pct": 0,
    "current": "",
    "result": None,
}


def run_scan_job():
    def _cb(done, total, msg):
        with scan_lock:
            scan_state["done"] = done
            scan_state["total"] = total
            scan_state["pct"] = int(round((done / max(1, total)) * 100))
            scan_state["current"] = msg

    with scan_lock:
        scan_state.update({"running": True, "done": 0, "total": 7, "pct": 0, "current": "מתחיל סריקה...", "result": None})
    try:
        res = updater.scan_for_new_shiurim(ARCHIVE_ROOT, progress_cb=_cb)
    except Exception as e:
        res = {"ok": False, "error": str(e), "items": [], "found_count": 0, "checked_channels": 0}
    with scan_lock:
        scan_state["pct"] = 100
        scan_state["result"] = res
        scan_state["running"] = False


upd_lock = threading.Lock()
upd_state = {
    "running": False,
    "total": 0,
    "done": 0,
    "ok": 0,
    "failed": 0,
    "current": "",
    "errors": [],
}


def run_download_updates(items: list[dict], patches: list[dict] | None = None):
    patches = patches or []
    tot_work = len(patches) + len(items)

    def _set_cur(msg: str):
        with upd_lock:
            upd_state["current"] = msg

    avatar_p = BUNDLE_DIR / "avatar_300.jpg"
    if not avatar_p.exists():
        avatar_p = BUNDLE_DIR / "avatar.jpg"
    ff_bin = find_ffmpeg(ARCHIVE_ROOT)
    yt_bin = find_ytdlp(ARCHIVE_ROOT)

    step_i = 0
    try:
        for pt in patches:
            step_i += 1
            desc_lbl = pt.get("desc_he") or remote_patches.describe_patch_he(pt)
            _set_cur(f"({step_i}/{tot_work}) מחיל עדכון מ-GitHub: {desc_lbl}")
            st, info = remote_patches.apply_single_patch(
                pt,
                ARCHIVE_ROOT,
                ff_bin,
                yt_bin,
                avatar_p,
                updater,
                status_cb=lambda m, i=step_i, n=tot_work: _set_cur(f"({i}/{n}) {m}"),
            )
            with upd_lock:
                upd_state["done"] += 1
                if st == "ok":
                    upd_state["ok"] += 1
                else:
                    upd_state["failed"] += 1
                    upd_state["errors"].append(f"{info}: {st}")

        for it in items:
            step_i += 1
            title_lbl = it.get("clean_title") or it.get("raw_title") or f"שיעור {step_i}"
            _set_cur(f"({step_i}/{tot_work}) מכין הורדה: {title_lbl}")
            st, info = updater.download_and_install_shiur(
                it,
                ARCHIVE_ROOT,
                ff_bin,
                yt_bin,
                avatar_p,
                status_cb=lambda m, i=step_i, n=tot_work: _set_cur(f"({i}/{n}) {m}"),
            )
            with upd_lock:
                upd_state["done"] += 1
                if st == "ok":
                    upd_state["ok"] += 1
                else:
                    upd_state["failed"] += 1
                    upd_state["errors"].append(f"{info}: {st}")
    finally:
        with upd_lock:
            upd_state["running"] = False
            upd_state["current"] = ""


# ---------------------------------------------------------------------------
# GitHub Releases Software Self-Updater Job
# ---------------------------------------------------------------------------
app_upd_lock = threading.Lock()
app_upd_state = {
    "running": False,
    "phase": "idle",  # idle | downloading | restarting | error
    "downloaded": 0,
    "total": 0,
    "pct": 0,
    "message": "",
    "error": "",
}


def run_app_self_update(payload: dict):
    relaunch = bool(payload.get("relaunch", "--no-browser" not in sys.argv))
    target_exe = self_updater.get_running_exe_target(ARCHIVE_ROOT)

    # Server-side authoritative verification against GitHub Releases API (never trust client-supplied URLs or hashes!)
    verified = self_updater.check_github_app_update(ARCHIVE_ROOT)
    dl_url = (verified.get("download_url") or "").strip()
    exp_size = int(verified.get("asset_size") or 0)
    exp_sha = (verified.get("sha256") or "").strip()
    if not verified.get("ok") or not verified.get("has_update") or not dl_url or len(exp_sha) != 64:
        err_m = verified.get("error") or "אין עדכון מאומת זמין מ-GitHub או שחסרה חתימת SHA-256"
        with app_upd_lock:
            app_upd_state.update({"running": False, "phase": "error", "error": err_m, "message": err_m})
        return

    def _prog(done_b: int, tot_b: int):
        pct = int(round((done_b / tot_b) * 100)) if tot_b > 0 else 50
        mb_d = done_b / (1024 * 1024)
        mb_t = tot_b / (1024 * 1024) if tot_b > 0 else 0
        msg = f"מוריד גרסה חדשה מ-GitHub... {mb_d:.1f} מתוך {mb_t:.1f} MB ({pct}%)" if tot_b > 0 else f"מוריד גרסה חדשה... {mb_d:.1f} MB"
        with app_upd_lock:
            app_upd_state.update({
                "downloaded": done_b,
                "total": tot_b,
                "pct": min(99, max(2, pct)),
                "message": msg,
            })

    ok, msg, staged_exe = self_updater.download_and_stage_exe_update(
        dl_url, exp_size, exp_sha, target_exe, progress_cb=_prog
    )
    if not ok or not staged_exe:
        with app_upd_lock:
            app_upd_state.update({
                "running": False,
                "phase": "error",
                "error": msg,
                "message": msg,
            })
        return

    with app_upd_lock:
        app_upd_state.update({
            "running": False,
            "phase": "restarting",
            "pct": 100,
            "message": "הגרסה החדשה הורדה ואומתה בהצלחה! התוכנה מופעלת כעת מחדש...",
            "error": "",
        })

    self_updater.spawn_windows_self_replace_and_relaunch(target_exe, staged_exe, relaunch=relaunch)

    def _exit_soon():
        time.sleep(0.9)
        try:
            if SERVER_REF["httpd"]:
                SERVER_REF["httpd"].shutdown()
        except Exception:
            pass
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()


# ---------------------------------------------------------------------------
# Embedded HTML + Portrait loader
# ---------------------------------------------------------------------------
SESSION_CSRF_TOKEN = secrets.token_urlsafe(32)


def load_ui_html() -> bytes:
    ui_path = BUNDLE_DIR / "ui.html"
    html_str = ui_path.read_text(encoding="utf-8")
    avatar_uri = ""
    for cand in [
        BUNDLE_DIR / "avatar.jpg",
        ARCHIVE_ROOT / "00 - קטלוג מלא וחיפוש מהיר" / "avatar.jpg",
    ]:
        if cand.exists():
            b64 = base64.b64encode(cand.read_bytes()).decode("ascii")
            avatar_uri = f"data:image/jpeg;base64,{b64}"
            break
    html_str = html_str.replace("__AVATAR_DATA_URI__", avatar_uri)
    fav_uri = avatar_uri
    fav_cand = BUNDLE_DIR / "rav_app_logo.png"
    if fav_cand.exists():
        fav_uri = "data:image/png;base64," + base64.b64encode(fav_cand.read_bytes()).decode("ascii")
    html_str = html_str.replace("__FAVICON_DATA_URI__", fav_uri)
    html_str = html_str.replace("__APP_VERSION__", self_updater.APP_VERSION)
    html_str = html_str.replace("__CSRF_TOKEN__", SESSION_CSRF_TOKEN)
    return html_str.encode("utf-8")


UI_HTML_BYTES = load_ui_html()
SERVER_REF = {"httpd": None}
HEARTBEAT_STATE = {"seen_client": False, "last_ts": time.time()}


def _has_active_work() -> bool:
    with job_lock:
        if any(j.get("running") for j in TRANSFER_JOBS.values()):
            return True
    with upd_lock:
        if upd_state["running"]:
            return True
    with app_upd_lock:
        if app_upd_state["running"] or app_upd_state["phase"] == "restarting":
            return True
    return False


def _watchdog_auto_exit():
    """Auto-exit background server when user closes the app window via 'X' (and no background job is active)."""
    while True:
        time.sleep(3.0)
        if not HEARTBEAT_STATE["seen_client"]:
            continue
        idle_sec = time.time() - HEARTBEAT_STATE["last_ts"]
        if idle_sec > 16.0 and not _has_active_work():
            try:
                if SERVER_REF["httpd"]:
                    SERVER_REF["httpd"].shutdown()
            except Exception:
                pass
            os._exit(0)


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Silent console

    def _is_valid_host_and_origin(self) -> bool:
        """Block DNS-rebinding and cross-origin browser requests."""
        host = (self.headers.get("Host") or "").strip().lower()
        srv_port = self.server.server_port
        if host not in (f"127.0.0.1:{srv_port}", f"localhost:{srv_port}"):
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in (f"http://127.0.0.1:{srv_port}", f"http://localhost:{srv_port}"):
            return False
        return True

    def _has_valid_csrf(self, allow_query_token: bool = False) -> bool:
        tok = (self.headers.get("X-App-Token") or "").strip()
        if not tok and allow_query_token:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            tok = (qs.get("token") or [""])[0].strip()
        return bool(tok) and secrets.compare_digest(tok, SESSION_CSRF_TOKEN)

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._is_valid_host_and_origin():
            self.send_error(403, "Forbidden Host/Origin")
            return
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )
            self.send_header("Content-Length", str(len(UI_HTML_BYTES)))
            self.end_headers()
            self.wfile.write(UI_HTML_BYTES)
        elif path == "/api/catalog":
            self._send_json(build_catalog_payload())
        elif path == "/api/drives":
            self._send_json({"drives": list_target_drives()})
        elif path == "/api/browse_folder":
            if not self._has_valid_csrf():
                self._send_json({"ok": False, "error": "forbidden_csrf"}, 403)
                return
            self._send_json(browse_folder_dialog())
        elif path == "/api/status":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            req_jid = (qs.get("job_id") or [""])[0].strip()
            with job_lock:
                jobs_list = _snapshot_jobs_unlocked()
                primary = TRANSFER_JOBS.get(req_jid) if req_jid else TRANSFER_JOBS.get(LATEST_JOB_ID)
                resp = dict(primary) if primary else {
                    "id": "",
                    "running": False,
                    "cancelled": False,
                    "total": 0,
                    "done": 0,
                    "ok": 0,
                    "skipped": 0,
                    "failed": 0,
                    "sheets_copied": 0,
                    "icons_copied": 0,
                    "shortcuts_created": 0,
                    "app_copied": False,
                    "current_file": "",
                    "target_dir": "",
                }
                resp["jobs"] = jobs_list
                resp["active_count"] = sum(1 for j in jobs_list if j.get("running"))
            self._send_json(resp)
        elif path == "/api/check_updates":
            self._send_json(updater.scan_for_new_shiurim(ARCHIVE_ROOT))
        elif path == "/api/scan_status":
            with scan_lock:
                self._send_json(dict(scan_state))
        elif path == "/api/update_status":
            with upd_lock:
                self._send_json(dict(upd_state))
        elif path == "/api/check_app_update":
            self._send_json(self_updater.check_github_app_update(ARCHIVE_ROOT))
        elif path == "/api/app_update_status":
            with app_upd_lock:
                self._send_json(dict(app_upd_state))
        elif path == "/api/heartbeat":
            HEARTBEAT_STATE["seen_client"] = True
            HEARTBEAT_STATE["last_ts"] = time.time()
            self._send_json({"ok": True})
        else:
            self.send_error(404)

    def do_POST(self):
        if not self._is_valid_host_and_origin():
            self.send_error(403, "Forbidden Host/Origin")
            return
        path = urllib.parse.urlparse(self.path).path
        allow_q = (path == "/api/window_closing")
        if not self._has_valid_csrf(allow_query_token=allow_q):
            self._send_json({"ok": False, "error": "forbidden_csrf"}, 403)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > 2_097_152:
            self._send_json({"ok": False, "error": "payload_too_large"}, 413)
            return
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            payload = {}

        if path == "/api/start":
            global LATEST_JOB_ID
            files = payload.get("files") or []
            if not files or not payload.get("dest_root"):
                self._send_json({"ok": False, "error": "missing_params"}, 400)
                return
            try:
                target_base = _resolve_target_base(payload)
            except Exception as e:
                self._send_json({"ok": False, "error": f"bad_target:{e}"}, 400)
                return
            target_key = str(target_base).lower()
            speed = float(payload.get("speed") or 1.0)
            bitrate = str(payload.get("bitrate") or "original")
            dest_label = (payload.get("dest_label") or str(target_base)).strip()
            job_id = f"job_{int(time.time() * 1000)}_{secrets.token_hex(2)}"
            cancel_ev = threading.Event()
            # Synchronously register job with running=True BEFORE spawning thread (eliminates instant-finish race condition!)
            with job_lock:
                for ex_j in TRANSFER_JOBS.values():
                    if ex_j.get("running") and str(ex_j.get("target_dir", "")).lower() == target_key:
                        self._send_json({
                            "ok": False,
                            "error": "same_target_running",
                            "message": "כבר פועלת העתקה אל תיקיית היעד הזו. ניתן לבחור כונן או תיקייה אחרת להעתקה מקבילה.",
                        }, 409)
                        return
                TRANSFER_JOBS[job_id] = {
                    "id": job_id,
                    "running": True,
                    "cancelled": False,
                    "total": len(files),
                    "done": 0,
                    "ok": 0,
                    "skipped": 0,
                    "failed": 0,
                    "sheets_copied": 0,
                    "icons_copied": 0,
                    "shortcuts_created": 0,
                    "app_copied": False,
                    "current_file": "מתחיל העברה...",
                    "target_dir": str(target_base),
                    "dest_label": dest_label,
                    "speed": speed,
                    "bitrate": bitrate,
                    "started_at": time.time(),
                    "finished_at": 0.0,
                    "error": "",
                }
                JOB_CANCEL_EVENTS[job_id] = cancel_ev
                LATEST_JOB_ID = job_id
            threading.Thread(
                target=run_transfer_job,
                args=(job_id, payload, target_base, cancel_ev),
                daemon=True,
            ).start()
            self._send_json({"ok": True, "job_id": job_id, "target_dir": str(target_base)})
        elif path == "/api/cancel":
            req_jid = (payload.get("job_id") or "").strip()
            with job_lock:
                if req_jid and req_jid in JOB_CANCEL_EVENTS:
                    JOB_CANCEL_EVENTS[req_jid].set()
                    if req_jid in TRANSFER_JOBS:
                        TRANSFER_JOBS[req_jid]["cancelled"] = True
                else:
                    for jid, ev in JOB_CANCEL_EVENTS.items():
                        ev.set()
                        if jid in TRANSFER_JOBS and TRANSFER_JOBS[jid].get("running"):
                            TRANSFER_JOBS[jid]["cancelled"] = True
            self._send_json({"ok": True})
        elif path == "/api/dismiss_job":
            req_jid = (payload.get("job_id") or "").strip()
            with job_lock:
                j = TRANSFER_JOBS.get(req_jid)
                if j and not j.get("running"):
                    TRANSFER_JOBS.pop(req_jid, None)
                    JOB_CANCEL_EVENTS.pop(req_jid, None)
            self._send_json({"ok": True})
        elif path == "/api/open_target":
            req_jid = (payload.get("job_id") or "").strip()
            with job_lock:
                j = TRANSFER_JOBS.get(req_jid) if req_jid else TRANSFER_JOBS.get(LATEST_JOB_ID)
                td = j.get("target_dir", "") if j else ""
            if td and os.path.isdir(td):
                os.startfile(td)
            self._send_json({"ok": True})
        elif path == "/api/start_scan":
            with scan_lock:
                if not scan_state["running"]:
                    scan_state.update({
                        "running": True,
                        "done": 0,
                        "total": 7,
                        "pct": 5,
                        "current": "מתחיל סריקת ערוצים ועדכוני GitHub...",
                        "result": None,
                    })
                    threading.Thread(target=run_scan_job, daemon=True).start()
            self._send_json({"ok": True})
        elif path == "/api/download_updates":
            items = payload.get("items") or []
            patches = payload.get("patches") or []
            tot_cnt = len(items) + len(patches)
            if tot_cnt == 0:
                self._send_json({"ok": False, "error": "no_items"}, 400)
                return
            with upd_lock:
                if upd_state["running"]:
                    self._send_json({"ok": False, "error": "already_running"}, 409)
                    return
                upd_state.update({
                    "running": True,
                    "total": tot_cnt,
                    "done": 0,
                    "ok": 0,
                    "failed": 0,
                    "current": "מתחיל החלת עדכונים והורדות...",
                    "errors": [],
                })
            threading.Thread(target=run_download_updates, args=(items, patches), daemon=True).start()
            self._send_json({"ok": True})
        elif path == "/api/apply_app_update":
            with app_upd_lock:
                if app_upd_state["running"] or app_upd_state["phase"] == "restarting":
                    self._send_json({"ok": False, "error": "already_running"}, 409)
                    return
                app_upd_state.update({
                    "running": True,
                    "phase": "downloading",
                    "downloaded": 0,
                    "total": int(payload.get("asset_size") or 0),
                    "pct": 3,
                    "message": "מאמת חתימת גרסה מול GitHub...",
                    "error": "",
                })
            threading.Thread(target=run_app_self_update, args=(payload,), daemon=True).start()
            self._send_json({"ok": True})
        elif path == "/api/send_feedback":
            tot = int(payload.get("total_files") or 0)
            res = feedback.send_user_feedback(payload, ARCHIVE_ROOT, total_files=tot)
            self._send_json(res, 200 if res.get("ok") else 400)
        elif path == "/api/window_closing":
            self._send_json({"ok": True})
            if not _has_active_work():
                HEARTBEAT_STATE["last_ts"] = time.time() - 13.5  # Give 2.5s grace in case it was just a page refresh (F5)!
        elif path == "/api/shutdown":
            self._send_json({"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
        else:
            self.send_error(404)


def open_app_window(url: str):
    """Prefer Edge/Chrome --app mode so it opens like a clean standalone desktop app!"""
    for exe in [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1140,860"], creationflags=CREATE_NO_WINDOW)
                return
            except Exception:
                pass
    webbrowser.open(url)


def main():
    for old_tmp in ARCHIVE_ROOT.glob("._old_app_*.tmp"):
        try:
            old_tmp.unlink()
        except OSError:
            pass
    port = 0
    for arg in sys.argv[1:]:
        if arg.startswith("--port="):
            try:
                port = int(arg.split("=", 1)[1])
            except ValueError:
                port = 0
    if port <= 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

    httpd = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    SERVER_REF["httpd"] = httpd
    url = f"http://127.0.0.1:{port}/"

    if "--no-browser" not in sys.argv:
        threading.Timer(0.4, open_app_window, args=(url,)).start()
        threading.Thread(target=_watchdog_auto_exit, daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
