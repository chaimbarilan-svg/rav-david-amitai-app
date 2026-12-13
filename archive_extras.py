r"""
archive_extras.py

Preserves 100% of the archive's rich features when transferring to a USB drive / folder:
  1. Custom folder icons & images (desktop.ini + folder_icon.ico + Windows Explorer attributes)
  2. Laser-accurate cross-folder .lnk shortcuts ('קיצורי דרך - שיעורים קשורים')
     pointing STRICTLY to MP3s that actually exist on the target drive
  3. Full '00 - קטלוג מלא וחיפוש מהיר' (interactive RTL HTML search catalog + Excel CSV +
     _bin portable tools + theme preview images) and '13 - דפי מקורות' when copying the full app
"""
import csv
import ctypes
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

from mutagen.mp3 import MP3

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
SHORTCUT_DIR_NAME = "קיצורי דרך - שיעורים קשורים"
CATALOG_DIR_NAME = "00 - קטלוג מלא וחיפוש מהיר"

FILE_ATTRIBUTE_READONLY = 0x01
FILE_ATTRIBUTE_HIDDEN = 0x02
FILE_ATTRIBUTE_SYSTEM = 0x04

# 1-to-1 strict Parsha patterns
PARSHA_EXACT = [
    ("פרשת בראשית", r"פרשת\s+בראשית|\(בראשית(?![א-ת])|(?<![א-ת])בראשית(?![א-ת])"),
    ("פרשת נח", r"פרשת\s+נח(?![א-ת])|\(נח[,)\s]|פרשת\s+נוח"),
    ("פרשת לך לך", r"לך\s*לך"),
    ("פרשת וירא", r"(?<![א-ת])וירא(?![א-ת])"),
    ("פרשת חיי שרה", r"חיי\s+שרה"),
    ("פרשת תולדות", r"(?<![א-ת])תולדות(?![א-ת])"),
    ("פרשת ויצא", r"(?<![א-ת])ויצא(?![א-ת])"),
    ("פרשת וישלח", r"(?<![א-ת])וישלח(?![א-ת])"),
    ("פרשת וישב", r"(?<![א-ת])וישב(?![א-ת])"),
    ("פרשת מקץ", r"(?<![א-ת])מקץ(?![א-ת])"),
    ("פרשת ויגש", r"(?<![א-ת])ויגש(?![א-ת])"),
    ("פרשת ויחי", r"(?<![א-ת])ויחי(?![א-ת])"),
    ("פרשת שמות", r"פרשת\s+שמות|\(שמות[,)\s]"),
    ("פרשת וארא", r"(?<![א-ת])וארא(?![א-ת])"),
    ("פרשת בא", r"פרשת\s+בא(?![א-ת])|\(בא[,)\s]"),
    ("פרשת בשלח", r"(?<![א-ת])בשלח(?![א-ת])"),
    ("פרשת יתרו", r"(?<![א-ת])יתרו(?![א-ת])"),
    ("פרשת משפטים", r"(?<![א-ת])משפטים(?![א-ת])"),
    ("פרשת תרומה", r"פרשת\s+תרומה|\(תרומה[,)\s]|(?<![א-ת])תרומה(?![א-ת])"),
    ("פרשת תצוה", r"(?<![א-ת])תצווה(?![א-ת])|(?<![א-ת])תצוה(?![א-ת])"),
    ("פרשת כי תשא", r"כי\s+תשא"),
    ("פרשת ויקהל פקודי", r"(?<![א-ת])ויקהל(?![א-ת])|(?<![א-ת])פקודי(?![א-ת])"),
    ("פרשת ויקרא", r"פרשת\s+ויקרא|\(ויקרא[,)\s]|(?<![א-ת])ויקרא(?![א-ת])"),
    ("פרשת צו", r"פרשת\s+צו(?![א-ת])|\(צו[,)\s]"),
    ("פרשת שמיני", r"פרשת\s+שמיני|\(שמיני[,)\s]"),
    ("פרשת תזריע מצורע", r"(?<![א-ת])תזריע(?![א-ת])|(?<![א-ת])מצורע(?![א-ת])"),
    ("פרשת אחרי מות קדושים", r"אחרי\s+מות|פרשת\s+קדושים|\(קדושים[,)\s]"),
    ("פרשת אמור", r"פרשת\s+אמור(?![א-ת])|\(אמור[,)\s]"),
    ("פרשת בהר בחוקותי", r"פרשת\s+בהר|\(בהר[,)\s]|(?<![א-ת])בחוקותי(?![א-ת])|(?<![א-ת])בחקותי(?![א-ת])|(?<![א-ת])בחוקתי(?![א-ת])"),
    ("פרשת במדבר", r"פרשת\s+במדבר|\(במדבר[,)\s]"),
    ("פרשת נשא", r"פרשת\s+נשא(?![א-ת])|\(נשא[,)\s]"),
    ("פרשת בהעלותך", r"בהעלותך|בהעלתך"),
    ("פרשת שלח", r"פרשת\s+שלח(?![א-ת])|\(שלח[,)\s]|שלח\s+לך"),
    ("פרשת קרח", r"פרשת\s+קורח|פרשת\s+קרח|\(קורח[,)\s]|\(קרח[,)\s]|מחלוקת\s+קורח"),
    ("פרשת חוקת", r"(?<![א-ת])חוקת(?![א-ת])|(?<![א-ת])חקת(?![א-ת])"),
    ("פרשת בלק", r"(?<![א-ת])בלק(?![א-ת])"),
    ("פרשת פנחס", r"(?<![א-ת])פנחס(?![א-ת])|(?<![א-ת])פינחס(?![א-ת])"),
    ("פרשת מטות מסעי", r"(?<![א-ת])מטות(?![א-ת])|(?<![א-ת])מסעי(?![א-ת])"),
    ("פרשת דברים", r"פרשת\s+דברים|\(דברים[,)\s]"),
    ("פרשת ואתחנן", r"(?<![א-ת])ואתחנן(?![א-ת])"),
    ("פרשת עקב", r"פרשת\s+עקב(?![א-ת])|\(עקב[,)\s]"),
    ("פרשת ראה", r"פרשת\s+ראה(?![א-ת])|\(ראה[,)\s]"),
    ("פרשת שופטים", r"פרשת\s+שופטים|\(שופטים[,)\s]"),
    ("פרשת כי תצא", r"כי\s+תצא"),
    ("פרשת כי תבוא", r"כי\s+תבוא|כי\s+תבא"),
    ("פרשת נצבים וילך", r"(?<![א-ת])ניצבים(?![א-ת])|(?<![א-ת])נצבים(?![א-ת])|פרשת\s+וילך|\(וילך[,)\s]"),
    ("פרשת האזינו", r"(?<![א-ת])האזינו(?![א-ת])"),
    ("וזאת הברכה", r"וזאת\s+הברכה"),
]

# 1-to-1 strict Moed & Topic patterns
MOADIM_EXACT = [
    ("אלול וראש השנה", r"(?<![א-ת])אלול(?![א-ת])|ראש\s+השנה|ר''ה|(?<![א-ת])סליחות(?![א-ת])|ימים\s+נוראים"),
    ("יום כיפור", r"יום\s+כיפור|יום\s+הכיפורים|יו''כ|עשרת\s+ימי\s+תשובה|עשי''ת|שבת\s+שובה"),
    ("סוכות ושמחת תורה", r"(?<![א-ת])סוכות(?![א-ת])|(?<![א-ת])הושענא|שמחת\s+תורה|שמיני\s+עצרת|ארבעת\s+המינים"),
    ("חנוכה", r"(?<![א-ת])חנוכה(?![א-ת])|חנוכיה|חשמונאים|מכבים|זאת\s+חנוכה|ראש\s+חודש\s+כסלו|ר''ח\s+כסלו"),
    ("ט''ו בשבט ושובבי''ם", r"ט''ו\s+בשבט|טו\s+בשבט|שובבי''ם|שובבים|עשרה\s+בטבת|ראש\s+חודש\s+שבט|ר''ח\s+שבט"),
    ("פורים", r"(?<![א-ת])פורים(?![א-ת])|מגילת\s+אסתר|תענית\s+אסתר|פרשת\s+זכור|מחצית\s+השקל|ראש\s+חודש\s+אדר|ר''ח\s+אדר"),
    ("פסח", r"(?<![א-ת])פסח(?![א-ת])|ליל\s+הסדר|הגדה\s+של\s+פסח|שבת\s+הגדול|חוה''מ\s+פסח|שביעי\s+של\s+פסח|ראש\s+חודש\s+ניסן|ר''ח\s+ניסן"),
    ("ספירת העומר ועצמאות", r"ספירת\s+העומר|ל''ג\s+בעומר|לג\s+בעומר|יום\s+העצמאות|יום\s+ירושלים|יום\s+הזיכרון|פסח\s+שני"),
    ("שבועות", r"(?<![א-ת])שבועות(?![א-ת])|מתן\s+תורה|מגילת\s+רות|חודש\s+סיוון|חודש\s+סיון|ר''ח\s+סיוון|ר''ח\s+סיון"),
    ("בין המצרים", r"בין\s+המצרים|תשעה\s+באב|ט'\s+באב|י''ז\s+בתמוז|יז\s+בתמוז|ט''ו\s+באב|שלושת\s+השבועות"),
    ("פתיחת זמן", r"פתיחת\s+זמן|לפתיחת\s+זמן|מבוא\s+לישיבה"),
    ("זוגיות ומשפחה", r"זוגיות|נישואין|שלום\s+בית|קרה\s+לקרבה|הורות"),
    ("ארץ ישראל וצבא", r"ארץ\s+ישראל|יישוב\s+הארץ|(?<![א-ת])צבא(?![א-ת])|גיוס|לוחמים"),
    ("סיפורי מעשיות וחסידות", r"סיפורי\s+מעשיות|תומר\s+דבורה|רבי\s+נחמן|ליקוטי\s+מוהר"),
]

ALL_EXACT_TAGS = PARSHA_EXACT + MOADIM_EXACT


def _set_win_attrs(path: Path, attrs: int):
    if os.name != "nt":
        return
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(path), int(attrs))
    except Exception:
        pass


def _copy_icon_pair(src_dir: Path, dst_dir: Path) -> bool:
    """Copy desktop.ini + folder_icon.ico from src_dir to dst_dir and activate Explorer folder icon."""
    src_ini = src_dir / "desktop.ini"
    src_ico = src_dir / "folder_icon.ico"
    if not src_ini.exists() and not src_ico.exists():
        return False
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = False
    for src_f, name in ((src_ico, "folder_icon.ico"), (src_ini, "desktop.ini")):
        if src_f.exists():
            dst_f = dst_dir / name
            # Clear hidden/system/readonly before overwrite on Windows
            if dst_f.exists():
                _set_win_attrs(dst_f, 0x80)  # FILE_ATTRIBUTE_NORMAL
            shutil.copy2(str(src_f), str(dst_f))
            _set_win_attrs(dst_f, FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM)
            copied = True
    if copied:
        _set_win_attrs(dst_dir, FILE_ATTRIBUTE_READONLY)
    return copied


def copy_folder_icons(src_root: Path, target_base: Path) -> int:
    """Copy custom folder images/icons for the archive root and every copied subfolder that has them."""
    count = 0
    if _copy_icon_pair(src_root, target_base):
        count += 1
    try:
        for dst_dir in sorted(target_base.rglob("*")):
            if not dst_dir.is_dir():
                continue
            rel = dst_dir.relative_to(target_base)
            if any(p.startswith((".", "_")) for p in rel.parts):
                continue
            src_dir = src_root / rel
            if src_dir.is_dir() and _copy_icon_pair(src_dir, dst_dir):
                count += 1
    except Exception:
        pass
    return count


def _folder_primary_tag(folder_dir: Path, out_root: Path) -> str | None:
    rel_parts = folder_dir.relative_to(out_root).parts
    if len(rel_parts) == 1:
        if rel_parts[0].startswith("07 - "):
            return "סיפורי מעשיות וחסידות"
        return None
    sub_name = rel_parts[-1]
    if rel_parts[0].startswith("12 - ") and sub_name[:2] in ("01", "02", "03", "04", "05", "16", "17", "18"):
        return None
    for tname, pat in ALL_EXACT_TAGS:
        if re.search(pat, sub_name):
            return tname
    return None


def _short_source_badge(main_folder: str) -> str:
    if main_folder.startswith(("10", "11", "12")):
        return "חיזוק קצר"
    if main_folder.startswith("06"):
        return "מועדים"
    if main_folder.startswith("09"):
        return "התוועדות"
    return re.sub(r"^\d+\s*-\s*", "", main_folder)


def build_destination_cross_shortcuts(target_base: Path) -> int:
    """
    Build Windows .lnk cross-folder shortcuts inside target_base,
    linking STRICTLY to MP3 files that actually exist in target_base!
    """
    if os.name != "nt":
        return 0

    for sc_old in list(target_base.rglob(SHORTCUT_DIR_NAME)):
        if sc_old.is_dir():
            shutil.rmtree(sc_old, ignore_errors=True)

    all_mp3s = sorted(
        p for p in target_base.rglob("*.mp3")
        if "00 - קטלוג" not in str(p) and not p.name.endswith(".l1p.mp3")
    )
    if len(all_mp3s) < 2:
        return 0

    tag_to_mp3s = defaultdict(list)
    candidate_folders = set()
    for p in all_mp3s:
        candidate_folders.add(p.parent)
        fname_clean = re.sub(r"^\d+\s*-\s*", "", p.stem)
        fname_core = re.sub(r"\([^)]*\)\s*$", "", fname_clean).strip()
        for tname, pat in ALL_EXACT_TAGS:
            if re.search(pat, fname_core):
                tag_to_mp3s[tname].append(p)

    shortcuts_to_create = []
    for folder_dir in sorted(candidate_folders):
        tag = _folder_primary_tag(folder_dir, target_base)
        if not tag:
            continue
        related = []
        seen = set()
        for cand_p in tag_to_mp3s.get(tag, []):
            if cand_p.parent == folder_dir or cand_p in seen:
                continue
            seen.add(cand_p)
            related.append(cand_p)
        if not related:
            continue

        sc_dir = folder_dir / SHORTCUT_DIR_NAME
        sc_dir.mkdir(parents=True, exist_ok=True)
        pad = 3 if len(related) >= 100 else 2
        for idx, target_p in enumerate(sorted(related, key=lambda x: x.name), 1):
            badge = _short_source_badge(target_p.relative_to(target_base).parts[0])
            clean_stem = re.sub(r"^\d+\s*-\s*", "", target_p.stem)
            lnk_name = f"{idx:0{pad}d} - {clean_stem} [{badge}].lnk"
            if len(lnk_name) > 135:
                lnk_name = lnk_name[:125].rstrip(" -") + f" [{badge}].lnk"
            shortcuts_to_create.append((str(sc_dir / lnk_name), str(target_p)))

    if not shortcuts_to_create:
        return 0

    tmp_manifest = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tf:
            json.dump(shortcuts_to_create, tf, ensure_ascii=False)
            tmp_manifest = Path(tf.name)
        ps_env = os.environ.copy()
        ps_env["RAV_SC_MANIFEST"] = str(tmp_manifest)
        ps_script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$items = Get-Content -Raw -Encoding UTF8 -LiteralPath $env:RAV_SC_MANIFEST | ConvertFrom-Json; "
            "foreach ($pair in $items) { try { "
            "$sc = $ws.CreateShortcut($pair[0]); "
            "$sc.TargetPath = $pair[1]; "
            "$sc.Save() } catch {} }"
        )
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            env=ps_env,
            creationflags=CREATE_NO_WINDOW,
        )
        return len(shortcuts_to_create)
    except Exception:
        return 0
    finally:
        if tmp_manifest:
            tmp_manifest.unlink(missing_ok=True)


def rebuild_destination_catalog_files(target_base: Path) -> int:
    """
    Generate fresh interactive HTML + Excel CSV catalog inside
    target_base\\00 - קטלוג מלא וחיפוש מהיר matching the EXACT copied files!
    """
    cat_dir = target_base / CATALOG_DIR_NAME
    cat_dir.mkdir(parents=True, exist_ok=True)

    mp3s = sorted(
        p for p in target_base.rglob("*.mp3")
        if "00 - קטלוג" not in str(p) and not p.name.endswith(".l1p.mp3")
    )
    sheets_cnt = 0
    for d in target_base.iterdir():
        if d.is_dir() and "דפי מקורות" in d.name:
            sheets_cnt = len(list(d.rglob("*.pdf")))
            break

    rows = []
    total_sec = 0.0
    total_bytes = 0
    for idx, mp in enumerate(mp3s, 1):
        rel = mp.relative_to(target_base)
        parts = rel.parts
        main_folder = parts[0] if len(parts) >= 2 else ""
        subfolder = parts[1] if len(parts) >= 3 else ""
        try:
            dur = int(round(MP3(str(mp)).info.length))
        except Exception:
            dur = max(5, int(round(mp.stat().st_size / 8000.0)))
        sz = mp.stat().st_size
        total_sec += dur
        total_bytes += sz
        mm, ss = divmod(dur, 60)
        hh, mm = divmod(mm, 60)
        dur_str = f"{hh}:{mm:02d}:{ss:02d}" if hh else f"{mm}:{ss:02d}"
        rows.append({
            "idx": idx,
            "main": main_folder,
            "sub": subfolder,
            "name": mp.stem,
            "dur_sec": dur,
            "dur": dur_str,
            "mb": round(sz / (1024 * 1024), 2),
            "rel": str(rel).replace("\\", "/"),
        })

    total_hours = round(total_sec / 3600.0, 1)
    total_gb = round(total_bytes / (1024 ** 3), 2)

    csv_path = cat_dir / "קטלוג_מלא_הרב_דוד_אמיתי.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["#", "תיקייה ראשית", "תת-תיקייה / פרשה", "שם השיעור", "משך", "גודל (MB)", "נתיב יחסי"])
        for r in rows:
            w.writerow([r["idx"], r["main"], r["sub"], r["name"], r["dur"], r["mb"], r["rel"]])

    mains = sorted({r["main"] for r in rows if r["main"]})
    data_js = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("</script>", "<\\/script>")
    mains_opts = "\n".join(f'<option value="{html.escape(m)}">{html.escape(m)}</option>' for m in mains)

    html_doc = f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>קטלוג מלא — שיעורי הרב דוד אמיתי ({len(rows):,} שיעורים)</title>
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; margin: 0; background: #0f172a; color: #f8fafc; direction: rtl; }}
  header {{ position: sticky; top: 0; background: #1e293b; border-bottom: 1px solid #334155; padding: 14px 20px; z-index: 10; }}
  .wrap {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{ margin: 0 0 6px; font-size: 20px; color: #facc15; }}
  .stats {{ font-size: 13px; color: #cbd5e1; margin-bottom: 10px; }}
  .controls {{ display: flex; gap: 10px; flex-wrap: wrap; }}
  input, select {{ padding: 8px 12px; border-radius: 8px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; font-size: 14px; }}
  input {{ flex: 1; min-width: 240px; }}
  main {{ max-width: 1200px; margin: 16px auto; padding: 0 20px 40px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #1e293b; text-align: right; }}
  th {{ background: #1e293b; color: #94a3b8; position: sticky; top: 112px; }}
  tr:hover {{ background: #1e293b88; }}
  a {{ color: #60a5fa; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .muted {{ color: #94a3b8; font-size: 12px; }}
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>מאגר שיעורי הרב דוד אמיתי — קטלוג אינטראקטיבי מלא</h1>
    <div class="stats">
      סה"כ <b>{len(rows):,}</b> הקלטות • <b>{total_hours:,}</b> שעות לימוד • <b>{total_gb} GB</b> • <b>{sheets_cnt}</b> דפי מקורות
      <span id="visCount" style="margin-right:12px;color:#4ade80;"></span>
    </div>
    <div class="controls">
      <input id="q" type="search" placeholder="חיפוש חופשי לפי פרשה, מועד, נושא, מקום או שנה (למשל: תומר דבורה / חנוכה / תשפ''ה)..." />
      <select id="mf"><option value="">כל התיקיות הראשיות ({len(mains)})</option>{mains_opts}</select>
    </div>
  </div>
</header>
<main>
  <table>
    <thead><tr><th>#</th><th>תיקייה ראשית</th><th>פרשה / נושא</th><th>שם השיעור (לחץ להפעלה)</th><th>משך</th><th>MB</th></tr></thead>
    <tbody id="tb"></tbody>
  </table>
</main>
<script>
const ROWS = {data_js};
const tb = document.getElementById("tb");
const qEl = document.getElementById("q");
const mfEl = document.getElementById("mf");
const visEl = document.getElementById("visCount");
function esc(s) {{ return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;"); }}
function render() {{
  const q = qEl.value.trim().toLowerCase();
  const mf = mfEl.value;
  const list = ROWS.filter(r => (!mf || r.main === mf) && (!q || (r.name + " " + r.main + " " + r.sub).toLowerCase().includes(q)));
  visEl.textContent = "מוצגים: " + list.length.toLocaleString();
  const slice = list.slice(0, 600);
  tb.innerHTML = slice.map(r => `<tr>
    <td class="muted">${{r.idx}}</td>
    <td class="muted">${{esc(r.main)}}</td>
    <td>${{esc(r.sub)}}</td>
    <td><a href="../${{encodeURI(r.rel)}}">${{esc(r.name)}}</a></td>
    <td class="muted">${{r.dur}}</td>
    <td class="muted">${{r.mb}}</td>
  </tr>`).join("") + (list.length > 600 ? `<tr><td colspan="6" class="muted">מוצגים 600 ראשונים מתוך ${{list.length}} — צמצם בחיפוש או בסינון תיקייה.</td></tr>` : "");
}}
qEl.oninput = render;
mfEl.onchange = render;
render();
</script>
</body>
</html>
"""
    (cat_dir / "קטלוג_אינטראקטיבי_מלא.html").write_text(html_doc, encoding="utf-8")
    return len(rows)


def copy_central_source_sheets(src_root: Path, target_base: Path, inc_txt: bool, inc_pdf: bool) -> int:
    """Copy top-level '13 - דפי מקורות (PDF + TXT לנוקיה)' library (respecting TXT/PDF flags)."""
    if not inc_txt and not inc_pdf:
        return 0
    src_sheets_root = None
    for d in src_root.iterdir():
        if d.is_dir() and "דפי מקורות" in d.name:
            src_sheets_root = d
            break
    if not src_sheets_root:
        return 0

    copied = 0
    dst_sheets_root = target_base / src_sheets_root.name
    for f in src_sheets_root.rglob("*"):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if (ext == ".txt" and inc_txt) or (ext == ".pdf" and inc_pdf):
            rel = f.relative_to(src_sheets_root)
            dst_f = dst_sheets_root / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(f), str(dst_f))
            copied += 1
    if copied > 0:
        _copy_icon_pair(src_sheets_root, dst_sheets_root)
    return copied


def copy_full_catalog_visuals(src_root: Path, target_base: Path):
    """Copy clean user-facing visual files & A4 printable posters from 00 - קטלוג מלא וחיפוש מהיר."""
    src_cat = src_root / CATALOG_DIR_NAME
    if not src_cat.is_dir():
        return
    dst_cat = target_base / CATALOG_DIR_NAME
    dst_cat.mkdir(parents=True, exist_ok=True)
    for f in src_cat.iterdir():
        if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".pdf"):
            shutil.copy2(str(f), str(dst_cat / f.name))
        elif f.is_dir() and "מודעות" in f.name:
            dst_p = dst_cat / f.name
            dst_p.mkdir(parents=True, exist_ok=True)
            for pf in f.iterdir():
                if pf.is_file() and pf.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg"):
                    shutil.copy2(str(pf), str(dst_p / pf.name))
    _copy_icon_pair(src_cat, dst_cat)
