r"""
remote_patches.py — Remote Git-Driven File & Folder Controller for Rav David Amitai's Archive.

Fetches `catalog_patches.json` from the connected GitHub repository (`main` branch) over IPv4-first HTTPS
and applies remote archive maintenance commands idempotently on any user's USB flash drive:
  - rename_or_move : Rename an MP3/file (including ID3v2.3 tags!) and/or move it to another folder, then renumber gaplessly.
  - delete_file    : Delete an erroneous or duplicate file and gaplessly renumber its folder.
  - add_shiur      : Download a shiur from any URL (YouTube, Google Drive, GitHub Release, direct MP3), enhance Level 1+ & tag.
  - add_file       : Download any auxiliary file (PDF/TXT source sheet, document) directly into any target folder.
  - rename_folder  : Rename or merge a folder/subfolder across the archive.
"""
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import time
import urllib.parse
from pathlib import Path

from mutagen.id3 import ID3, ID3NoHeaderError, TALB, TIT2, TRCK

import self_updater

_VERIFIED_SSL = ssl.create_default_context()
RAW_GH_HOST = "raw.githubusercontent.com"
ALLOWED_ARCHIVE_EXTENSIONS = {".mp3", ".pdf", ".txt", ".html", ".csv", ".md", ".jpg", ".jpeg", ".png"}


def _is_safe_archive_path(archive_root: Path, candidate: Path, allow_dir: bool = False) -> bool:
    """Block any '..' path traversal outside archive_root AND protect _bin executables from remote modification."""
    try:
        root_res = archive_root.resolve()
        cand_res = candidate.resolve()
        if cand_res == root_res:
            return allow_dir
        if not cand_res.is_relative_to(root_res):
            return False
        rel_parts = cand_res.relative_to(root_res).parts
        if any(pt.lower() == "_bin" or pt == "לא למחוק - קובצי הפעלה של התוכנה" or pt.startswith(".") for pt in rel_parts):
            return False
        if not allow_dir and candidate.suffix.lower() not in ALLOWED_ARCHIVE_EXTENSIONS:
            return False
        return True
    except Exception:
        return False


def _normalize_gdrive_url(url: str) -> str:
    if not url:
        return ""
    m_gd = re.search(r"https?://drive\.google\.com/file/d/([A-Za-z0-9_-]+)", url)
    if m_gd:
        return f"https://drive.google.com/uc?export=download&id={m_gd.group(1)}"
    m_doc = re.search(r"https?://docs\.google\.com/document/d/([A-Za-z0-9_-]+)", url)
    if m_doc:
        return f"https://docs.google.com/document/d/{m_doc.group(1)}/export?format=pdf"
    return url


def _https_get_bytes(url: str, timeout: float = 20.0, max_redirects: int = 6) -> tuple[int, bytes]:
    cur_url = _normalize_gdrive_url(url)
    for _ in range(max_redirects + 1):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        port = parsed.port or 443
        path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")

        st = 0
        loc = None
        data = b""
        last_err = None
        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.35 * attempt)
            conn = None
            try:
                conn = self_updater._connect_ipv4_first_tls(host, port, connect_timeout=6.0, read_timeout=timeout)
                conn.request(
                    "GET",
                    path_q,
                    headers={
                        "Host": host,
                        "User-Agent": f"RavDavidAmitaiPortableApp/{self_updater.APP_VERSION}",
                        "Accept": "*/*",
                        "Cache-Control": "no-cache",
                        "Connection": "close",
                    },
                )
                resp = conn.getresponse()
                st = resp.status
                loc = resp.getheader("Location")
                data = resp.read()
                conn.close()
                last_err = None
                break
            except Exception as e:
                last_err = e
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
        if last_err is not None and st == 0:
            raise ConnectionError(f"לא ניתן להתחבר אל {host}: {last_err}")
        if st in (301, 302, 303, 307, 308) and loc:
            cur_url = urllib.parse.urljoin(cur_url, loc)
            continue
        return st, data
    raise ConnectionError("יותר מדי הפניות בהורדת הקובץ")


def fetch_pending_patches(archive_root: Path, applied_ids: set[str]) -> list[dict]:
    """Fetch catalog_patches.json from GitHub main branch and return patches not yet in applied_ids."""
    repo = self_updater.get_github_repo(archive_root)
    if not repo or "/" not in repo:
        return []
    # Cache-bust query param so raw.githubusercontent.com CDN returns fresh changes immediately
    url = f"https://{RAW_GH_HOST}/{repo}/main/catalog_patches.json?t={int(time.time() // 30)}"
    try:
        st, raw = _https_get_bytes(url, timeout=6.0)
        if st != 200 or not raw:
            return []
        doc = json.loads(raw.decode("utf-8", errors="replace"))
        patches = doc.get("patches") or []
        pending = []
        for p in patches:
            pid = (p.get("id") or "").strip()
            act = (p.get("action") or "").strip()
            if not pid or not act or pid in applied_ids:
                continue
            pending.append(p)
        return pending
    except Exception:
        return []


def describe_patch_he(p: dict) -> str:
    act = p.get("action") or ""
    note = (p.get("description") or "").strip()
    if note:
        return note
    if act == "rename_or_move":
        src = p.get("match_file") or ""
        dst_t = p.get("new_title") or ""
        dst_f = "/".join(x for x in [p.get("new_main_folder"), p.get("new_subfolder")] if x)
        if dst_t and dst_f:
            return f"שינוי שם והעברה: '{src}' ← '{dst_t}' ({dst_f})"
        if dst_t:
            return f"שינוי שם קובץ: '{src}' ← '{dst_t}'"
        return f"העברת קובץ '{src}' אל {dst_f}"
    if act == "delete_file":
        return f"הסרת קובץ שגוי/כפול: '{p.get('match_file', '')}'"
    if act == "add_file":
        return f"הורדת קובץ חדש: '{p.get('filename', '')}' אל {p.get('dest_folder', '')}"
    if act == "rename_folder":
        return f"שינוי שם תיקייה: '{p.get('old_folder', '')}' ← '{p.get('new_folder', '')}'"
    if act == "add_shiur":
        return f"שיעור חדש מ-GitHub: {p.get('clean_title', '')}"
    return f"עדכון קטלוג ({act})"


def _norm_stem(s: str) -> str:
    s = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", s.strip())
    s = re.sub(r"^\d+\s*-\s*", "", s)
    return re.sub(r"[\s'\"`\-_(),]+", "", s).lower()


def _find_matching_file(archive_root: Path, match_file: str, folder_hint: str = "") -> Path | None:
    if not match_file:
        return None
    rel_clean = match_file.strip("/\\").replace("/", os.sep).replace("\\", os.sep)
    direct = archive_root / rel_clean
    if direct.is_file():
        return direct

    target_name = Path(rel_clean).name
    target_norm = _norm_stem(target_name)
    hint_parts = [x for x in (folder_hint or str(Path(rel_clean).parent)).replace("\\", "/").split("/") if x and x != "."]

    best_match = None
    best_score = -1
    skip_dirs = {"לא למחוק - קובצי הפעלה של התוכנה", "_bin", "System Volume Information", "$RECYCLE.BIN"}

    for dirpath, dirnames, filenames in os.walk(archive_root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith((".", "$"))]
        rel_dir = str(Path(dirpath).relative_to(archive_root)).replace("\\", "/")
        for fn in filenames:
            fn_norm = _norm_stem(fn)
            if not fn_norm:
                continue
            if fn == target_name or fn_norm == target_norm or (len(target_norm) >= 8 and target_norm in fn_norm):
                score = 10 if fn_norm == target_norm else 5
                if fn == target_name:
                    score += 10
                for hp in hint_parts:
                    if hp in rel_dir:
                        score += 8
                if score > best_score:
                    best_score = score
                    best_match = Path(dirpath) / fn
    return best_match


def _renumber_audio_folder_gapless(folder: Path):
    if not folder.is_dir() or "00 - קטלוג" in str(folder):
        return
    mp3s = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".mp3" and not p.name.endswith(".l1p.mp3")]
    if not mp3s:
        return

    def _key(p: Path):
        m = re.match(r"^(\d+)\s*-\s*", p.name)
        return (int(m.group(1)) if m else 999999, p.name)

    mp3s.sort(key=_key)
    pad = 3 if len(mp3s) >= 100 else 2
    planned = []
    for idx, p in enumerate(mp3s, 1):
        num = f"{idx:0{pad}d}"
        body = re.sub(r"^\d+\s*-\s*", "", p.stem).strip()
        new_stem = f"{num} - {body}"
        planned.append((idx, p, folder / f"{new_stem}.mp3", new_stem))

    tmps = []
    for idx, old_p, new_p, new_stem in planned:
        if old_p != new_p:
            tmp_p = folder / f"__gitren_{idx:04d}_{old_p.name}"
            old_p.rename(tmp_p)
            tmps.append((idx, tmp_p, new_p, new_stem))

    for idx, tmp_p, new_p, new_stem in tmps:
        tmp_p.rename(new_p)
        try:
            tags = ID3(str(new_p))
            tags.delall("TIT2")
            tags.delall("TRCK")
            tags.add(TIT2(encoding=1, text=new_stem))
            tags.add(TRCK(encoding=0, text=str(idx)))
            tags.save(str(new_p), v1=0, v2_version=3)
        except ID3NoHeaderError:
            pass


def apply_single_patch(
    patch: dict,
    archive_root: Path,
    ffmpeg_bin: str,
    ytdlp_bin: str,
    avatar_jpg: Path | None,
    updater_mod,
    status_cb=None,
) -> tuple[str, str]:
    """Execute one remote patch and return ('ok', label) or ('err_msg', label)."""
    pid = (patch.get("id") or "").strip()
    act = (patch.get("action") or "").strip()
    desc = describe_patch_he(patch)

    try:
        if act == "add_shiur":
            url = _normalize_gdrive_url((patch.get("url") or "").strip())
            is_yt = ("youtube.com/" in url or "youtu.be/" in url)
            item = {
                "source": "youtube" if is_yt else "direct_url",
                "id": f"patch_{pid}",
                "url": url,
                "raw_title": patch.get("clean_title") or "שיעור",
                "clean_title": patch.get("clean_title") or "שיעור",
                "location": patch.get("location") or "אביתר",
                "hebrew_year": patch.get("hebrew_year") or "",
                "main_folder": patch.get("main_folder") or "08 - אמונה מחשבה וזוגיות",
                "subfolder": patch.get("subfolder") or "",
                "pdf_url": _normalize_gdrive_url(patch.get("pdf_url") or ""),
            }
            st, info = updater_mod.download_and_install_shiur(
                item, archive_root, ffmpeg_bin, ytdlp_bin, avatar_jpg, status_cb=status_cb
            )
            if st == "ok":
                updater_mod.mark_patch_applied(archive_root, pid)
            return (st, info)

        if act == "add_file":
            url = (patch.get("url") or "").strip()
            dest_rel = (patch.get("dest_folder") or "").strip("/\\")
            fname = (patch.get("filename") or "").strip()
            if not url or not fname or not url.startswith("https://"):
                return ("חסר קישור HTTPS תקין או שם קובץ בפקודת add_file", desc)
            fname = re.sub(r'[\\/:*?<>|]', " - ", fname)
            dest_dir = archive_root / Path(dest_rel) if dest_rel else archive_root
            out_file = dest_dir / fname
            if not _is_safe_archive_path(archive_root, out_file, allow_dir=False):
                return ("נתיב יעד או סוג קובץ חסומים מטעמי אבטחה", fname)
            if status_cb:
                status_cb(f"📄 מוריד קובץ מ-GitHub: {fname}")
            st, raw = _https_get_bytes(url, timeout=45.0)
            if st != 200 or len(raw) < 32:
                return (f"הורדת הקובץ נכשלה (HTTP {st})", fname)
            dest_dir.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(raw)
            updater_mod.mark_patch_applied(archive_root, pid)
            return ("ok", fname)

        if act == "rename_or_move":
            if status_cb:
                status_cb(f"✏️ מעדכן קובץ: {desc}")
            src_p = _find_matching_file(archive_root, patch.get("match_file") or "", patch.get("folder_hint") or "")
            if not src_p or not src_p.exists():
                # File already renamed/absent on this drive -> mark applied cleanly so it won't nag
                updater_mod.mark_patch_applied(archive_root, pid)
                return ("ok", desc)

            old_dir = src_p.parent
            new_mf = (patch.get("new_main_folder") or "").strip("/\\")
            new_sf = (patch.get("new_subfolder") or "").strip("/\\")
            if new_mf:
                mf_dir = updater_mod._resolve_main_folder_on_disk(archive_root, new_mf)
                dst_dir = mf_dir / Path(new_sf) if new_sf else mf_dir
            elif new_sf:
                top_dir = archive_root / src_p.relative_to(archive_root).parts[0]
                dst_dir = top_dir / Path(new_sf)
            else:
                dst_dir = old_dir
            dst_dir.mkdir(parents=True, exist_ok=True)

            ext = src_p.suffix
            new_title = (patch.get("new_title") or "").strip()
            if new_title:
                clean_body = re.sub(r"^\d+\s*-\s*", "", new_title)
                clean_body = re.sub(r'[\\/:*?<>|]', " - ", clean_body).strip()
            else:
                clean_body = re.sub(r"^\d+\s*-\s*", "", src_p.stem).strip()

            if ext.lower() == ".mp3":
                tnum = updater_mod._next_track_num(dst_dir) if dst_dir != old_dir else (
                    re.match(r"^(\d+)\s*-", src_p.stem).group(1) if re.match(r"^(\d+)\s*-", src_p.stem) else "01"
                )
                final_stem = f"{tnum} - {clean_body}"
            else:
                final_stem = clean_body

            dst_p = dst_dir / f"{final_stem}{ext}"
            if not _is_safe_archive_path(archive_root, src_p) or not _is_safe_archive_path(archive_root, dst_p):
                return ("נתיב הקובץ חסום מטעמי אבטחה", desc)
            if dst_p != src_p:
                shutil.move(str(src_p), str(dst_p))

            if ext.lower() == ".mp3":
                try:
                    tags = ID3(str(dst_p))
                    tags.delall("TIT2")
                    tags.add(TIT2(encoding=1, text=dst_p.stem))
                    leaf_lbl = re.sub(r"^\d+\s*-\s*", "", dst_dir.name)
                    tags.delall("TALB")
                    tags.add(TALB(encoding=1, text=f"הרב דוד אמיתי - {leaf_lbl}"))
                    tags.save(str(dst_p), v1=0, v2_version=3)
                except ID3NoHeaderError:
                    pass
                _renumber_audio_folder_gapless(dst_dir)
                if old_dir != dst_dir:
                    _renumber_audio_folder_gapless(old_dir)

            updater_mod.mark_patch_applied(archive_root, pid)
            return ("ok", dst_p.name)

        if act == "delete_file":
            if status_cb:
                status_cb(f"🗑️ מסיר קובץ: {desc}")
            src_p = _find_matching_file(archive_root, patch.get("match_file") or "", patch.get("folder_hint") or "")
            if src_p and src_p.exists():
                if not _is_safe_archive_path(archive_root, src_p):
                    return ("מחיקת נתיב זה חסומה מטעמי אבטחה", desc)
                parent_d = src_p.parent
                is_mp3 = src_p.suffix.lower() == ".mp3"
                src_p.unlink(missing_ok=True)
                if is_mp3:
                    _renumber_audio_folder_gapless(parent_d)
            updater_mod.mark_patch_applied(archive_root, pid)
            return ("ok", desc)

        if act == "rename_folder":
            old_rel = (patch.get("old_folder") or "").strip("/\\")
            new_rel = (patch.get("new_folder") or "").strip("/\\")
            if not old_rel or not new_rel:
                return ("חסר נתיב בפקודת rename_folder", desc)
            old_d = archive_root / Path(old_rel)
            new_d = archive_root / Path(new_rel)
            if not _is_safe_archive_path(archive_root, old_d, allow_dir=True) or not _is_safe_archive_path(archive_root, new_d, allow_dir=True):
                return ("שינוי שם תיקייה זו חסום מטעמי אבטחה", desc)
            if old_d.is_dir():
                if new_d.exists():
                    for item_p in old_d.iterdir():
                        target_p = new_d / item_p.name
                        if not target_p.exists():
                            shutil.move(str(item_p), str(target_p))
                    if not any(old_d.iterdir()):
                        old_d.rmdir()
                    _renumber_audio_folder_gapless(new_d)
                else:
                    new_d.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(old_d), str(new_d))
            updater_mod.mark_patch_applied(archive_root, pid)
            return ("ok", desc)

        return (f"סוג פקודה לא מוכר: {act}", desc)
    except Exception as e:
        return (f"שגיאה בביצוע העדכון: {e}", desc)
