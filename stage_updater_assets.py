import json
import re
import ssl
import urllib.request
from pathlib import Path

base = Path(r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive")
out_root = Path(r"C:\Users\User\Downloads\כל שיעורי הרב דוד אמיתי")
bin_dir = out_root / "00 - קטלוג מלא וחיפוש מהיר" / "_bin"
bin_dir.mkdir(parents=True, exist_ok=True)

# 1. Inspect channel names from crawl_youtube_channels.py / crawl_remaining_yt_channels.py
for fn in ["crawl_youtube_channels.py", "crawl_remaining_yt_channels.py"]:
    p = base / fn
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "UC" in line and len(line) < 160:
                print(fn, "->", line.strip())

# 2. Seed synced_ids.json with all known YouTube video IDs & Elon Moreh lesson IDs
known_yt = set()
known_em = set()
for cname in [
    "master_catalog.json",
    "website_addon_catalog.json",
    "extreme_sweep_yt_catalog.json",
    "guest_yeshivot_yt_catalog.json",
]:
    cp = base / cname
    if not cp.exists():
        continue
    items = json.loads(cp.read_text(encoding="utf-8"))
    for it in items:
        uid = str(it.get("uid", ""))
        url = str(it.get("primary_url", ""))
        m_yt = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url)
        if m_yt:
            known_yt.add(m_yt.group(1))
        if uid.startswith("yt_") and len(uid) == 14:
            known_yt.add(uid[3:])
        if uid.startswith("em_"):
            known_em.add(uid[3:])
        m_em = re.search(r"yelonmore\.s3\.[^/]+/(\d+)\.mp3", url)
        if m_em:
            known_em.add(m_em.group(1))

synced_path = bin_dir / "synced_ids.json"
synced_path.write_text(
    json.dumps(
        {"youtube_ids": sorted(known_yt), "elonmoreh_ids": sorted(known_em)},
        ensure_ascii=False,
        indent=2,
    ),
    encoding="utf-8",
)
print(f"Seeded synced_ids.json: {len(known_yt)} YouTube IDs + {len(known_em)} Elon Moreh IDs")

# 3. Download standalone portable yt-dlp.exe from official GitHub releases
ytdlp_dst = bin_dir / "yt-dlp.exe"
if not ytdlp_dst.exists() or ytdlp_dst.stat().st_size < 5_000_000:
    url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
    print("Downloading standalone portable yt-dlp.exe from GitHub Releases...", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
        ytdlp_dst.write_bytes(resp.read())
print(f"Standalone yt-dlp.exe ready: {ytdlp_dst} ({ytdlp_dst.stat().st_size/1024/1024:.1f} MB)")
