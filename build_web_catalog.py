r"""
build_web_catalog.py

Scans the verified local archive on C:\ (read-only) and generates:
  1. docs/catalog.json       - Compact, full-depth web catalog with clean ASCII Archive.org keys
  2. docs/podcast.xml        - Standard Podcast RSS feed (Spotify / Apple Podcasts / Pocket Casts)
  3. docs/logo.png & avatar.jpg - Official app branding assets
  4. archive_upload_manifest.json - Exact local-path -> Archive.org S3 key mapping for resumable upload
"""
import hashlib
import html
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from mutagen.mp3 import MP3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

APP_DIR = Path(__file__).resolve().parent
DOCS_DIR = APP_DIR / "docs"
DOCS_DIR.mkdir(parents=True, exist_ok=True)

ARCHIVE_ROOT = Path(r"C:\Users\User\Downloads\כל שיעורי הרב דוד אמיתי")
ARCHIVE_ITEM_ID = "rav-david-amitai-shiurim"
SITE_BASE_URL = "https://chaimbarilan-svg.github.io/rav-david-amitai-app"
ARCHIVE_DL_BASE = f"https://archive.org/download/{ARCHIVE_ITEM_ID}"


def stable_ascii_key(prefix: str, rel_str: str, ext: str) -> str:
    """Deterministic ASCII S3 key so re-running never changes URLs of existing files."""
    h = hashlib.sha1(rel_str.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}/{h}{ext.lower()}"


def build_all():
    assert ARCHIVE_ROOT.exists(), f"Archive root not found: {ARCHIVE_ROOT}"

    # 1. Copy branding assets into docs/
    for src_name, dst_name in [("rav_app_logo.png", "logo.png"), ("avatar_300.jpg", "avatar.jpg")]:
        src_p = APP_DIR / src_name
        if src_p.exists():
            shutil.copy2(src_p, DOCS_DIR / dst_name)

    upload_manifest = []
    seen_keys = set()

    # 2. Index per-folder source sheets (PDF + TXT)
    folder_sheets: dict[str, list[dict]] = {}
    sheet_keys_by_name: dict[tuple[str, str], str] = {}
    unique_sheet_pdfs = set()

    for sh_dir in sorted(ARCHIVE_ROOT.rglob("דפי מקורות")):
        if not sh_dir.is_dir():
            continue
        parent_rel = str(sh_dir.parent.relative_to(ARCHIVE_ROOT)).replace("\\", "/")
        if parent_rel.startswith(("00 -", "13 -")):
            continue
        items = []
        for f in sorted(sh_dir.iterdir(), key=lambda p: p.name):
            if not f.is_file() or f.suffix.lower() not in (".pdf", ".txt"):
                continue
            ext = f.suffix.lower()
            # Deduplicate identical source sheets across Archive.org by filename+ext
            dedup_id = (f.name, ext)
            if dedup_id in sheet_keys_by_name:
                key = sheet_keys_by_name[dedup_id]
            else:
                key = stable_ascii_key("sheets", f.name, ext)
                sheet_keys_by_name[dedup_id] = key
                if key not in seen_keys:
                    seen_keys.add(key)
                    upload_manifest.append({
                        "key": key,
                        "local_path": str(f),
                        "bytes": f.stat().st_size,
                        "kind": "sheet",
                        "rel": str(f.relative_to(ARCHIVE_ROOT)).replace("\\", "/"),
                    })
            if ext == ".pdf":
                unique_sheet_pdfs.add(f.name)
            items.append({
                "name": f.name,
                "ext": ext[1:],
                "key": key,
                "bytes": f.stat().st_size,
            })
        if items:
            folder_sheets[parent_rel] = items

    # 3. Index all MP3 files recursively
    skip_dirs = {"_bin", "לא למחוק - קובצי הפעלה של התוכנה", "System Volume Information", "$RECYCLE.BIN"}
    mp3s = []
    total_dur = 0.0
    total_bytes = 0

    for p in sorted(ARCHIVE_ROOT.rglob("*.mp3"), key=lambda x: str(x)):
        rel = p.relative_to(ARCHIVE_ROOT)
        parts = rel.parts
        if not parts:
            continue
        if parts[0].startswith(("00 -", "13 -", ".", "_", "$")) or any(pt in skip_dirs for pt in parts):
            continue
        if "קיצורי דרך" in str(rel) or p.name.endswith(".l1p.mp3"):
            continue
        rel_str = str(rel).replace("\\", "/")
        parent_rel = str(rel.parent).replace("\\", "/")
        sz = p.stat().st_size
        try:
            dur = int(round(MP3(str(p)).info.length))
        except Exception:
            dur = max(10, int(round(sz / 8000.0)))
        key = stable_ascii_key("mp3", rel_str, ".mp3")
        if key not in seen_keys:
            seen_keys.add(key)
            upload_manifest.append({
                "key": key,
                "local_path": str(p),
                "bytes": sz,
                "kind": "mp3",
                "rel": rel_str,
            })
        total_dur += dur
        total_bytes += sz
        mp3s.append({
            "id": key.split("/")[-1].replace(".mp3", ""),
            "rel": rel_str,
            "dir": parent_rel,
            "main": parts[0],
            "sub": " / ".join(parts[1:-1]) if len(parts) > 2 else "",
            "name": p.stem,
            "dur": dur,
            "bytes": sz,
            "key": key,
        })

    # 4. Write docs/catalog.json
    catalog_payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archive_item_id": ARCHIVE_ITEM_ID,
        "archive_dl_base": ARCHIVE_DL_BASE,
        "github_repo": "chaimbarilan-svg/rav-david-amitai-app",
        "total_files": len(mp3s),
        "total_hours": round(total_dur / 3600.0, 1),
        "total_gb": round(total_bytes / (1024 ** 3), 2),
        "total_sheets": len(unique_sheet_pdfs),
        "sheets_by_dir": folder_sheets,
        "files": mp3s,
    }
    cat_path = DOCS_DIR / "catalog.json"
    cat_path.write_text(json.dumps(catalog_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # 5. Write docs/podcast.xml (RSS 2.0 + iTunes namespace)
    now_rfc = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    rss_items = []
    # Include all full-length & highlight shiurim (newest/recent or full catalog — 1,303 items is ~450 KB XML, well under Apple/Spotify limits!)
    for idx, f in enumerate(mp3s):
        url = f"{ARCHIVE_DL_BASE}/{f['key']}"
        title = html.escape(f["name"])
        desc = html.escape(f"{f['main']} — {f['sub']}" if f["sub"] else f["main"])
        mm, ss = divmod(f["dur"], 60)
        hh, mm = divmod(mm, 60)
        dur_str = f"{hh:02d}:{mm:02d}:{ss:02d}"
        rss_items.append(
            f"    <item>\n"
            f"      <title>{title}</title>\n"
            f"      <description>{desc}</description>\n"
            f"      <guid isPermaLink=\"false\">rav-amitai-{f['id']}</guid>\n"
            f"      <enclosure url=\"{url}\" length=\"{f['bytes']}\" type=\"audio/mpeg\" />\n"
            f"      <itunes:duration>{dur_str}</itunes:duration>\n"
            f"    </item>"
        )

    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">\n'
        '  <channel>\n'
        '    <title>מאגר שיעורי הרב דוד אמיתי שליט&quot;א</title>\n'
        f'    <link>{SITE_BASE_URL}/</link>\n'
        '    <language>he</language>\n'
        '    <description>המאגר התורני המלא של שיעורי הרב דוד אמיתי שליט&quot;א — פרשות שבוע, מועדים, חסידות, אמונה וחיזוקים.</description>\n'
        '    <itunes:author>הרב דוד אמיתי שליט&quot;א</itunes:author>\n'
        f'    <itunes:image href="{SITE_BASE_URL}/logo.png" />\n'
        '    <itunes:category text="Religion &amp; Spirituality"><itunes:category text="Judaism"/></itunes:category>\n'
        f'    <lastBuildDate>{now_rfc}</lastBuildDate>\n'
        + "\n".join(rss_items)
        + "\n  </channel>\n</rss>\n"
    )
    (DOCS_DIR / "podcast.xml").write_text(rss_xml, encoding="utf-8")

    # 6. Write archive_upload_manifest.json (in scratch parent dir so it stays local/untracked)
    manifest_path = APP_DIR.parent / "archive_upload_manifest.json"
    manifest_path.write_text(json.dumps({
        "archive_item_id": ARCHIVE_ITEM_ID,
        "total_items": len(upload_manifest),
        "total_bytes": sum(x["bytes"] for x in upload_manifest),
        "items": upload_manifest,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"SUCCESS! Generated web catalog & RSS:")
    print(f"  - docs/catalog.json: {len(mp3s)} MP3s ({catalog_payload['total_hours']}h, {catalog_payload['total_gb']} GB) + {len(unique_sheet_pdfs)} sheets ({cat_path.stat().st_size // 1024} KB)")
    print(f"  - docs/podcast.xml:  {(DOCS_DIR / 'podcast.xml').stat().st_size // 1024} KB")
    print(f"  - Upload manifest:   {len(upload_manifest)} files -> {manifest_path}")


if __name__ == "__main__":
    build_all()
