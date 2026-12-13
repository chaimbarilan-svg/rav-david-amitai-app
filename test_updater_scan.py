import sys
import time
from pathlib import Path

sys.path.insert(0, r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive\portable_transfer_app")
import updater

t0 = time.time()
res = updater.scan_for_new_shiurim(Path(r"C:\Users\User\Downloads\כל שיעורי הרב דוד אמיתי"))
print(f"Live scan finished in {time.time()-t0:.2f}s | checked={res['checked_channels']} sources | found_new={res['found_count']}")
for it in res["items"][:10]:
    print(f"  [{it['source']}] {it['date']} | {it['clean_title']} -> {it['main_folder']} / {it['subfolder']} ({it['location']}, {it['hebrew_year']})")
