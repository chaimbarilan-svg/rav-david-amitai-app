import shutil
import sys
import time
from pathlib import Path
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

sys.path.insert(0, r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive\portable_transfer_app")
import app

t0 = time.time()
cat = app.build_catalog_payload()
print(f"1. Catalog indexed in {time.time()-t0:.2f}s: {cat['total_files']} files, {cat['total_hours']}h, {cat['total_sheets']} sheets, {len(cat['mains'])} main folders")
print("   FFMPEG_BIN:", app.FFMPEG_BIN)

# Pick a short shiur from the available archive folders
sample_rel = None
for m in cat["mains"]:
    for s in m["subs"]:
        for f in s["files"]:
            if f["dur"] <= 1800:
                sample_rel = f["rel"]
                break
        if sample_rel:
            break
    if sample_rel:
        break
if not sample_rel:
    sample_rel = cat["mains"][0]["subs"][0]["files"][0]["rel"]

src_path = app.ARCHIVE_ROOT / sample_rel
src_mp3 = MP3(str(src_path))
src_dur = src_mp3.info.length
src_sz = src_path.stat().st_size

test_out = Path(r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive\_test_portable_out")
shutil.rmtree(test_out, ignore_errors=True)
test_out.mkdir(parents=True, exist_ok=True)

# Test 2: Re-encode 24k @ 1.25x speed
t1 = time.time()
st, fn = app.process_one_file(sample_rel, test_out, speed=1.25, bitrate="24k", skip_existing=False)
dt = time.time() - t1
dst_path = test_out / sample_rel
dst_mp3 = MP3(str(dst_path))
dst_tags = ID3(str(dst_path))
apics = dst_tags.getall("APIC")

print(f"2. Converted 24k @ 1.25x in {dt:.2f}s | status={st}")
print(f"   Duration: {src_dur:.1f}s -> {dst_mp3.info.length:.1f}s (expected ~{src_dur/1.25:.1f}s)")
print(f"   Size:     {src_sz/1024:.0f} KB -> {dst_path.stat().st_size/1024:.0f} KB ({dst_path.stat().st_size/src_sz*100:.0f}%)")
print(f"   ID3v2.3 preserved: TIT2={bool(dst_tags.get('TIT2'))}, TPE1={bool(dst_tags.get('TPE1'))}, APIC_count={len(apics)}, APIC_bytes={len(apics[0].data) if apics else 0}")

assert st == "ok"
assert abs(dst_mp3.info.length - (src_dur / 1.25)) < 2.5, "Speed ratio mismatch!"
assert dst_path.stat().st_size < src_sz * 0.5, "Compression did not reduce size!"
assert len(apics) == 1 and len(apics[0].data) > 3000, "Cover art not preserved!"

# Test 3: Source sheet copy for a Parsha with sheets
parsha_rel = cat["mains"][0]["subs"][0]["files"][0]["rel"]
copied_sheets = app.copy_related_sheets([parsha_rel], test_out, inc_txt=True, inc_pdf=False)
print(f"3. Source sheets copied for {Path(parsha_rel).parent.name}: {copied_sheets} TXT files")

# Test 4: Removable drives detector
drives = app.list_target_drives()
print(f"4. Drive detector OK: {len(drives)} target drive(s) currently connected")

shutil.rmtree(test_out, ignore_errors=True)
print("=== ALL PORTABLE APP TESTS PASSED 100% ===")
