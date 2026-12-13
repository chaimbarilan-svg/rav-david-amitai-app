r"""
updater.py — Automatic New-Shiurim Discovery, Hebrew Auto-Cataloging & Download
for Rav David Amitai's Portable Archive App.

Monitors:
  1. Official YouTube channels via fast public XML RSS feeds (0 API keys, 0 rate limits):
     - ישיבת אבינועם (אביתר / תפוח): UCVvND4s9Z1iY1Y3L54Em6wA
     - חיזוק יומי (ישיבת אבינועם): UCijA1CpbE4KBFKJTHI4LB1g
     - ישיבת ברכת יוסף אלון מורה: UCKP0R5jglggmjOipzviXdHw
     - ישיבה קדם צבאית ברוכין: UCE5C5A71vpM0INCP7IJ53hg
     - מדרשת בינת מרים - שבות רחל: UCF7Hlmp0c6B4qLsrRDHZPkw
  2. Yeshivat Elon Moreh website (yelonmoreh.co.il/privateServer.php, rabban=18, page 1)
     including direct S3 MP3s and attached PDF source sheets.
"""
import html as html_mod
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TRCK, TXXX, ID3NoHeaderError
import remote_patches

# Verified SSL context using Windows OS Trusted Root Store
_FAST_SSL = ssl.create_default_context()

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0.0.0"}

# Official channels: (channel_id, default_location, require_rav_name_in_title, display_name_he)
OFFICIAL_YT_CHANNELS = [
    ("UCVvND4s9Z1iY1Y3L54Em6wA", "אביתר", True, "ערוץ ישיבת אבינועם (אביתר)"),
    ("UCijA1CpbE4KBFKJTHI4LB1g", "אביתר", True, "ערוץ חיזוק יומי (אביתר)"),
    ("UCKP0R5jglggmjOipzviXdHw", "אלון מורה", True, "ערוץ ישיבת אלון מורה"),
    ("UCE5C5A71vpM0INCP7IJ53hg", "ברוכין", True, "ערוץ ישיבת ברוכין"),
    ("UCF7Hlmp0c6B4qLsrRDHZPkw", "מדרשת בינת", True, "ערוץ מדרשת בינת"),
]

# Strict Rav David Amitai inclusion / exclusion rules
RAV_DAVID_RE = re.compile(r"דוד\s+אמ[יי]?תי|דוויד\s+אמ[יי]?תי|הרב\s+דוד\s+אמ[יי]?תי")
EXCLUDE_RABBIS_RE = re.compile(
    r"איציק\s+אמ[יי]?תי|יצחק\s+אמ[יי]?תי|דוד\s+ג['\"]?יאמי|דוד\s+תורג['\"]?מן|"
    r"דוד\s+בנימין|דוד\s+טורנר|אליעזר\s+קשתיאל|מרדכי\s+וולנוב"
)

# All 54 Parshiyot -> (Main Folder, Subfolder, keyword regex)
PARSHA_RULES = [
    ("01 - חומש בראשית", "01 - פרשת בראשית", r"בראשית"),
    ("01 - חומש בראשית", "02 - פרשת נח", r"פרשת\s+נח|\bנח\b"),
    ("01 - חומש בראשית", "03 - פרשת לך לך", r"לך\s*לך"),
    ("01 - חומש בראשית", "04 - פרשת וירא", r"וירא"),
    ("01 - חומש בראשית", "05 - פרשת חיי שרה", r"חיי\s+שרה"),
    ("01 - חומש בראשית", "06 - פרשת תולדות", r"תולדות"),
    ("01 - חומש בראשית", "07 - פרשת ויצא", r"ויצא"),
    ("01 - חומש בראשית", "08 - פרשת וישלח", r"וישלח"),
    ("01 - חומש בראשית", "09 - פרשת וישב", r"וישב"),
    ("01 - חומש בראשית", "10 - פרשת מקץ", r"מקץ"),
    ("01 - חומש בראשית", "11 - פרשת ויגש", r"ויגש"),
    ("01 - חומש בראשית", "12 - פרשת ויחי", r"ויחי"),
    ("02 - חומש שמות", "01 - פרשת שמות", r"פרשת\s+שמות"),
    ("02 - חומש שמות", "02 - פרשת וארא", r"וארא"),
    ("02 - חומש שמות", "03 - פרשת בא", r"פרשת\s+בא"),
    ("02 - חומש שמות", "04 - פרשת בשלח", r"בשלח"),
    ("02 - חומש שמות", "05 - פרשת יתרו", r"יתרו"),
    ("02 - חומש שמות", "06 - פרשת משפטים", r"משפטים"),
    ("02 - חומש שמות", "07 - פרשת תרומה", r"תרומה"),
    ("02 - חומש שמות", "08 - פרשת תצוה", r"תצווה|תצוה"),
    ("02 - חומש שמות", "09 - פרשת כי תשא", r"כי\s+תשא"),
    ("02 - חומש שמות", "10 - פרשת ויקהל פקודי", r"ויקהל|פקודי"),
    ("03 - חומש ויקרא", "01 - פרשת ויקרא", r"ויקרא"),
    ("03 - חומש ויקרא", "02 - פרשת צו", r"פרשת\s+צו"),
    ("03 - חומש ויקרא", "03 - פרשת שמיני", r"פרשת\s+שמיני|שמיני"),
    ("03 - חומש ויקרא", "04 - פרשת תזריע מצורע", r"תזריע|מצורע"),
    ("03 - חומש ויקרא", "05 - פרשת אחרי מות קדושים", r"אחרי\s+מות|קדושים"),
    ("03 - חומש ויקרא", "06 - פרשת אמור", r"פרשת\s+אמור"),
    ("03 - חומש ויקרא", "07 - פרשת בהר בחוקותי", r"בהר|בחוקותי|בחקותי"),
    ("04 - חומש במדבר", "01 - פרשת במדבר", r"פרשת\s+במדבר"),
    ("04 - חומש במדבר", "02 - פרשת נשא", r"פרשת\s+נשא"),
    ("04 - חומש במדבר", "03 - פרשת בהעלותך", r"בהעלותך|בהעלתך"),
    ("04 - חומש במדבר", "04 - פרשת שלח", r"פרשת\s+שלח|שלח\s+לך"),
    ("04 - חומש במדבר", "05 - פרשת קרח", r"קרח|קורח"),
    ("04 - חומש במדבר", "06 - פרשת חוקת", r"חוקת|חקת"),
    ("04 - חומש במדבר", "07 - פרשת בלק", r"בלק"),
    ("04 - חומש במדבר", "08 - פרשת פנחס", r"פנחס|פינחס"),
    ("04 - חומש במדבר", "09 - פרשת מטות מסעי", r"מטות|מסעי"),
    ("05 - חומש דברים", "01 - פרשת דברים", r"פרשת\s+דברים"),
    ("05 - חומש דברים", "02 - פרשת ואתחנן", r"ואתחנן"),
    ("05 - חומש דברים", "03 - פרשת עקב", r"פרשת\s+עקב"),
    ("05 - חומש דברים", "04 - פרשת ראה", r"פרשת\s+ראה"),
    ("05 - חומש דברים", "05 - פרשת שופטים", r"שופטים"),
    ("05 - חומש דברים", "06 - פרשת כי תצא", r"כי\s+תצא"),
    ("05 - חומש דברים", "07 - פרשת כי תבוא", r"כי\s+תבוא|כי\s+תבא"),
    ("05 - חומש דברים", "08 - פרשת נצבים וילך", r"ניצבים|נצבים|וילך"),
    ("05 - חומש דברים", "09 - פרשת האזינו", r"האזינו"),
    ("05 - חומש דברים", "10 - וזאת הברכה", r"וזאת\s+הברכה"),
]

# Fixed Moadim rules matching exact reorganized Folder 06 structure on C:\
MOADIM_RULES = [
    ("01 - אלול וראש השנה", r"אלול|ראש\s+השנה|ר''ה|סליחות|ימים\s+נוראים"),
    ("02 - עשרת ימי תשובה ויום הכיפורים", r"יום\s+כיפור|יו''כ|כיפור|עשי''ת|עשרת\s+ימי\s+תשובה|שבת\s+שובה"),
    ("03 - סוכות ושמחת תורה", r"סוכות|סוכה|הושענא|שמחת\s+תורה|שמיני\s+עצרת|ארבעת\s+המינים"),
    ("04 - חנוכה", r"חנוכה|חנוכיה|נר\s+חנוכה|חשמונאים|מכבים|חודש\s+כסלו|ר''ח\s+כסלו|ראש\s+חודש\s+כסלו"),
    ("05 - חודש טבת, עשרה בטבת ומידת הכעס", r"עשרה\s+בטבת|י'\s+בטבת|י''\s*בטבת|חודש\s+טבת|ר''ח\s+טבת|ראש\s+חודש\s+טבת|(?<![א-ת])כעס(?![א-ת])|הכעס"),
    ("06 - ט''ו בשבט, ראש חודש שבט ושובבי''ם", r"ט''ו\s+בשבט|טו\s+בשבט|שובבי''ם|שובבים|חודש\s+שבט|ר''ח\s+שבט|ראש\s+חודש\s+שבט"),
    ("07 - פורים ומגילת ההסתר", r"(?<![א-ת])פורים(?![א-ת])|מגילת\s+אסתר|מגילת\s+ההסתר|חודש\s+אדר|ר''ח\s+אדר|ראש\s+חודש\s+אדר|שקלים|זכור|עמלק"),
    ("08 - פסח וניסן", r"(?<![א-ת])פסח(?![א-ת])|ליל\s+הסדר|הגדה|חודש\s+ניסן|ר''ח\s+ניסן|ראש\s+חודש\s+ניסן|יציאת\s+מצרים|שבת\s+הגדול"),
    ("09 - ימי העומר עצמאות ויום ירושלים", r"ספירת\s+העומר|ימי\s+העומר|ל''ג\s+בעומר|לג\s+בעומר|יום\s+העצמאות|יום\s+ירושלים|יום\s+הזיכרון|פסח\s+שני"),
    ("10 - שבועות ומתן תורה", r"שבועות|מתן\s+תורה|מגילת\s+רות|חודש\s+סיון|חודש\s+סיוון|ר''ח\s+סיון|ר''ח\s+סיוון|ראש\s+חודש\s+סיון|ראש\s+חודש\s+סיוון"),
    ("11 - בין המצרים תשעה באב וט''ו באב", r"בין\s+המצרים|בין\s+המיצרים|תשעה\s+באב|ט'\s+באב|י''ז\s+בתמוז|יז\s+בתמוז|ט''ו\s+באב|שלושת\s+השבועות|חודש\s+תמוז|חודש\s+אב|ר''ח\s+תמוז|ראש\s+חודש\s+תמוז|ר''ח\s+אב|ראש\s+חודש\s+אב"),
    ("12 - שיחות לפתיחת זמן", r"פתיחת\s+זמן|לפתיחת\s+זמן|מבוא\s+לישיבה"),
]

# Hebrew year conversion helper (e.g. 2026-12 -> תשפ''ז)
HEB_YEAR_UNITS = {1: "א", 2: "ב", 3: "ג", 4: "ד", 5: "ה", 6: "ו", 7: "ז", 8: "ח", 9: "ט"}
HEB_YEAR_TENS = {60: "ס", 70: "ע", 80: "פ", 90: "צ"}


def greg_to_heb_year(iso_date: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso_date or "")
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    # Approximate Tishrei start (~Sept 15-25)
    hy = y + 3761 if (mo >= 10 or (mo == 9 and d >= 20)) else y + 3760
    rem = hy - 5700  # e.g., 5787 -> 87 -> פ''ז
    tens = (rem // 10) * 10
    units = rem % 10
    t_ch = HEB_YEAR_TENS.get(tens, "")
    u_ch = HEB_YEAR_UNITS.get(units, "")
    if t_ch and u_ch:
        return f"תש{t_ch}''{u_ch}"
    if t_ch:
        return f"תש''{t_ch}"
    return ""


def clean_title_str(raw: str) -> str:
    t = raw.strip()
    t = re.sub(r"\|?\s*הרב\s+דוד\s+אמ[יי]?תי\s*\|?", " ", t)
    t = re.sub(r"\s*[-–|]\s*ישיבת\s+(?:אבינועם|תפוח|אביתר|ברכת\s+יוסף|אלון\s+מורה).*$", "", t)
    t = t.replace('"', "''")
    t = re.sub(r'[\\/:*?<>|]', " - ", t)
    t = re.sub(r"\s+", " ", t).strip(" ._-")
    t = re.sub(r"^''(.+?)''(\s*-|\s*\(|$)", r"\1\2", t)
    return t or "שיעור"


def _f12_year_bucket(heb_yr: str) -> str:
    if heb_yr in ("תשע''ח", "תשע''ט"):
        return "01 - תשע''ח–תשע''ט"
    if heb_yr in ("תש''פ", "תשפ''א"):
        return "02 - תש''פ–תשפ''א"
    if heb_yr in ("תשפ''ב", "תשפ''ג", "תשפ''ד"):
        return "03 - תשפ''ב–תשפ''ד"
    if heb_yr in ("תשפ''ה", "תשפ''ו"):
        return "04 - תשפ''ה–תשפ''ו"
    if heb_yr == "תשפ''ז" or not heb_yr:
        return "05 - תשפ''ז"
    return f"06 - {heb_yr}"


def classify_new_shiur(title: str, location: str, iso_date: str, is_short: bool = False) -> dict:
    ctitle = clean_title_str(title)
    heb_yr = greg_to_heb_year(iso_date)

    # Check if short clip by title keywords
    if re.search(r"הלכה\s+יומית", title):
        return {
            "main_folder": "10 - הלכה יומית (קצרים)",
            "subfolder": "",
            "clean_title": ctitle,
            "location": location,
            "hebrew_year": heb_yr,
        }
    if re.search(r"צו\s+וזירוז|פניני\s+חסידות", title):
        return {
            "main_folder": "11 - צו וזירוז ופניני חסידות (קצרים)",
            "subfolder": "03 - פניני חסידות נוספים",
            "clean_title": ctitle,
            "location": location,
            "hebrew_year": heb_yr,
        }
    if is_short or re.search(r"חיזוק\s+יומי|דבר\s+תורה\s+קצר|דקה\s+של|2\s+דקות", title):
        # Match exact 3-pillar hierarchy of Folder 12 on C:\
        f12_sub = f"03 - אמונה, תפילה ועבודת ה' (לפי שנים)/{_f12_year_bucket(heb_yr)}"
        for mf, sf, pat in PARSHA_RULES:
            if re.search(pat, title):
                f12_sub = f"01 - חיזוקים לפי פרשות השבוע/{mf}/{sf}"
                break
        else:
            f12_moadim = [
                ("02 - יום כיפור ועשרת ימי תשובה", r"כיפור|יו''כ|עשי''ת|שבת\s+שובה"),
                ("03 - סוכות ושמחת תורה", r"סוכות|סוכה|הושענא|שמחת\s+תורה|שמיני\s+עצרת"),
                ("01 - אלול וראש השנה", r"אלול|ראש\s+השנה|ר''ה|סליחות|ימים\s+נוראים"),
                ("04 - חנוכה", r"חנוכה|חנוכיה|נר\s+התשיעי|נר\s+חנוכה|חשמונאים|מכבים|כסלו"),
                ("05 - ט''ו בשבט, עשרה בטבת ושובבי''ם", r"ט''ו\s+בשבט|טו\s+בשבט|שובבי''ם|שובבים|טבת|חודש\s+שבט"),
                ("06 - פורים וחודש אדר", r"(?<![א-ת])פורים(?![א-ת])|אסתר|מגילה|אדר|שקלים|זכור|עמלק"),
                ("07 - פסח וחודש ניסן", r"(?<![א-ת])פסח(?![א-ת])|ליל\s+הסדר|הגדה|ניסן|יציאת\s+מצרים"),
                ("08 - ספירת העומר, ל''ג בעומר ויום העצמאות", r"העומר|ל''ג\s+בעומר|לג\s+בעומר|יום\s+העצמאות|יום\s+ירושלים|יום\s+הזיכרון"),
                ("09 - שבועות ומתן תורה", r"שבועות|מתן\s+תורה|מגילת\s+רות|סיוון|סיון"),
                ("10 - בין המצרים ותשעה באב", r"בין\s+המצרים|בין\s+המיצרים|תשעה\s+באב|ט'\s+באב|י''ז\s+בתמוז|יז\s+בתמוז|ט''ו\s+באב"),
            ]
            for sname, pat in f12_moadim:
                if re.search(pat, title):
                    f12_sub = f"02 - חיזוקים לפי מועדי השנה/{sname}"
                    break
        return {
            "main_folder": "12 - חיזוקים קצרים בפרשה ובמועדים",
            "subfolder": f12_sub,
            "clean_title": ctitle,
            "location": location,
            "hebrew_year": heb_yr,
        }

    # Full shiurim: Parsha -> Moadim -> Chasidut -> Hitvaadut -> Emuna
    for mf, sf, pat in PARSHA_RULES:
        if re.search(pat, title):
            return {"main_folder": mf, "subfolder": sf, "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}

    for sf, pat in MOADIM_RULES:
        if re.search(pat, title):
            return {"main_folder": "06 - מועדים ומעגל השנה", "subfolder": sf, "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}

    if re.search(r"תומר\s+דבורה", title):
        return {"main_folder": "07 - סיפורי מעשיות וחסידות", "subfolder": "02 - תומר דבורה", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}
    if re.search(r"השתפכות\s+הנפש", title):
        return {"main_folder": "07 - סיפורי מעשיות וחסידות", "subfolder": "03 - השתפכות הנפש", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}
    if re.search(r"בני\s+מחשבה\s+טובה", title):
        return {"main_folder": "07 - סיפורי מעשיות וחסידות", "subfolder": "04 - בני מחשבה טובה", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}
    if re.search(r"סיפורי\s+מעשיות|מעשה\s+מ|רבי\s+נחמן|חסידות|ליקוטי|מי\s+השילוח|שם\s+משמואל|שפת\s+אמת|תניא", title):
        return {"main_folder": "07 - סיפורי מעשיות וחסידות", "subfolder": "01 - סיפורי מעשיות (רבי נחמן)", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}

    if re.search(r"הילולא|הילולה|הילולת|יארצייט", title):
        return {"main_folder": "09 - התוועדויות ושיחות מלאות", "subfolder": "02 - הילולות צדיקים", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}
    if re.search(r"התוועדות|מלווה\s+מלכה|פתיחת\s+זמן|סיום\s+זמן|ערב\s+הורים", title):
        return {"main_folder": "09 - התוועדויות ושיחות מלאות", "subfolder": "01 - התוועדויות ושיחות מיוחדות", "clean_title": ctitle, "location": location, "hebrew_year": heb_yr}

    if re.search(r"זוגיות|שלום\s+בית|נישואין|חתונה|חינוך\s+ילדים|משפחה", title):
        f08_sub = "01 - זוגיות שלום בית ומשפחה"
    elif re.search(r"עם\s+ישראל|ארץ\s+ישראל|צבא|מלחמה|חיילים|גאולה|מדינה", title):
        f08_sub = "03 - עם ישראל ארץ ישראל וצבא"
    else:
        f08_sub = "02 - תורה תפילה ועבודת ה'"

    return {
        "main_folder": "08 - אמונה מחשבה וזוגיות",
        "subfolder": f08_sub,
        "clean_title": ctitle,
        "location": location,
        "hebrew_year": heb_yr,
    }


def _synced_json_path(archive_root: Path) -> Path:
    bnames = ("לא למחוק - קובצי הפעלה של התוכנה", "_bin")
    for bn in bnames:
        direct = archive_root / bn
        if direct.is_dir():
            return direct / "synced_ids.json"
    for child in archive_root.iterdir():
        if child.is_dir():
            for bn in bnames:
                cand = child / bn
                if cand.is_dir():
                    return cand / "synced_ids.json"
    return archive_root / "00 - קטלוג מלא וחיפוש מהיר" / "לא למחוק - קובצי הפעלה של התוכנה" / "synced_ids.json"


def _load_synced(archive_root: Path) -> dict:
    p = _synced_json_path(archive_root)
    data = {
        "youtube_ids": [],
        "elonmoreh_ids": [],
        "applied_patch_ids": [],
        "last_scan_at": "",
        "last_download_at": "2026-12-08T04:23:00",
    }
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            data.update(loaded)
        except Exception:
            pass
    return data


def _save_synced(archive_root: Path, data: dict):
    p = _synced_json_path(archive_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def mark_patch_applied(archive_root: Path, patch_id: str):
    if not patch_id:
        return
    synced = _load_synced(archive_root)
    applied = synced.setdefault("applied_patch_ids", [])
    if patch_id not in applied:
        applied.append(patch_id)
    synced["last_download_at"] = datetime.now().isoformat(timespec="seconds")
    _save_synced(archive_root, synced)


def _fmt_days_ago(iso_ts: str) -> str:
    if not iso_ts:
        return "טרם בוצעה"
    try:
        dt = datetime.fromisoformat(iso_ts[:19])
        days = max(0, (datetime.now() - dt).days)
        if days == 0:
            return "היום"
        if days == 1:
            return "אתמול (לפני יום)"
        return f"לפני {days} ימים"
    except Exception:
        return "לא ידוע"


def get_sync_history(archive_root: Path) -> dict:
    synced = _load_synced(archive_root)
    return {
        "last_scan_at": synced.get("last_scan_at") or "",
        "last_download_at": synced.get("last_download_at") or "",
        "last_scan_he": _fmt_days_ago(synced.get("last_scan_at") or ""),
        "last_download_he": _fmt_days_ago(synced.get("last_download_at") or ""),
    }


def _fast_https_get(host: str, path: str, timeout: float = 5.0) -> bytes:
    """Try IPv4 first (fast 0.5s on standard Wi-Fi) with automatic IPv6 fallback (never hangs 30s on dead family!)."""
    import http.client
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
                conn.request("GET", path, headers={**HEADERS, "Host": host, "Connection": "close"})
                resp = conn.getresponse()
                data = resp.read()
                conn.close()
                if resp.status == 200 and data:
                    return data
            except Exception:
                try:
                    sock.close()
                except Exception:
                    pass
        except Exception:
            continue
    return b""


def _fetch_yt_video_meta(vid: str) -> tuple[int, str]:
    """Fast InnerTube player call (IPv4-first, ~0.3s) to get exact duration_sec + any PDF/Drive source sheet URL from description."""
    import http.client
    body = json.dumps({
        "context": {"client": {"clientName": "WEB", "clientVersion": "2.20241101.00.00"}},
        "videoId": vid,
    }).encode("utf-8")
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            infos = socket.getaddrinfo("www.youtube.com", 443, fam, socket.SOCK_STREAM)
            if not infos:
                continue
            ip = infos[0][4][0]
            sock = socket.create_connection((ip, 443), timeout=4.5)
            try:
                ssock = _FAST_SSL.wrap_socket(sock, server_hostname="www.youtube.com")
                conn = http.client.HTTPSConnection("www.youtube.com", 443, timeout=4.5, context=_FAST_SSL)
                conn.sock = ssock
                conn.request(
                    "POST",
                    "/youtubei/v1/player?prettyPrint=false",
                    body=body,
                    headers={**HEADERS, "Host": "www.youtube.com", "Content-Type": "application/json", "Connection": "close"},
                )
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                if resp.status == 200 and raw:
                    data = json.loads(raw.decode("utf-8", errors="replace"))
                    vd = data.get("videoDetails") or {}
                    dur = int(vd.get("lengthSeconds") or 0)
                    desc = vd.get("shortDescription") or ""
                    pdf_url = _extract_sheet_url(desc)
                    return (dur, pdf_url)
            except Exception:
                try:
                    sock.close()
                except Exception:
                    pass
        except Exception:
            continue
    return (0, "")


def _extract_sheet_url(text: str) -> str:
    if not text:
        return ""
    # Direct PDF link
    m_pdf = re.search(r"https?://[^\s<>\"']+\.pdf(?:\?[^\s<>\"']*)?", text, re.I)
    if m_pdf:
        return m_pdf.group(0)
    # Google Drive file link -> direct download URL
    m_gd = re.search(r"https?://drive\.google\.com/file/d/([A-Za-z0-9_-]+)", text)
    if m_gd:
        return f"https://drive.google.com/uc?export=download&id={m_gd.group(1)}"
    # Google Docs link -> PDF export URL
    m_doc = re.search(r"https?://docs\.google\.com/document/d/([A-Za-z0-9_-]+)", text)
    if m_doc:
        return f"https://docs.google.com/document/d/{m_doc.group(1)}/export?format=pdf"
    return ""


def _fetch_yt_rss(chan_tuple: tuple) -> list[dict]:
    cid, default_loc, req_name, _disp = chan_tuple
    out = []
    try:
        xml_bytes = _fast_https_get("www.youtube.com", f"/feeds/videos.xml?channel_id={cid}", timeout=5.0)
        if not xml_bytes:
            return out
        root = ET.fromstring(xml_bytes)
        ns = {
            "a": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
        }
        for entry in root.findall("a:entry", ns):
            vid = entry.findtext("yt:videoId", "", ns).strip()
            title = (entry.findtext("a:title", "", ns) or "").strip()
            pub = (entry.findtext("a:published", "", ns) or "")[:10]
            if not vid or not title:
                continue
            if EXCLUDE_RABBIS_RE.search(title):
                continue
            if req_name and not RAV_DAVID_RE.search(title):
                continue
            out.append({
                "source": "youtube",
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "raw_title": title,
                "location": default_loc,
                "date": pub,
                "pdf_url": "",
            })
    except Exception:
        pass
    return out


def _fetch_elonmoreh_latest() -> list[dict]:
    out = []
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        form = urllib.parse.urlencode({"action": "getMore", "pageId": "4", "rabban": "18", "page": "1"}).encode("utf-8")
        req = urllib.request.Request(
            "https://www.yelonmoreh.co.il/privateServer.php",
            data=form,
            headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "XMLHttpRequest"},
        )
        with urllib.request.urlopen(req, timeout=7, context=_FAST_SSL) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        html_list = payload.get("htmlList") or ""
        # Extract S3 MP3 links + titles from each lesson card
        blocks = re.split(r'(?=<div[^>]+class="[^"]*shiur)', html_list)
        for blk in blocks:
            m_mp3 = re.search(r"https?://yelonmore\.s3\.[^\"'\s<>]+/(\d+)\.mp3", blk)
            if not m_mp3:
                continue
            mp3_url = m_mp3.group(0)
            em_id = m_mp3.group(1)
            m_t = re.search(r"<(?:h[2-5]|a|div)[^>]*class=\"[^\"]*title[^\"]*\"[^>]*>(.*?)</", blk, re.S)
            raw_t = html_mod.unescape(re.sub(r"<[^>]+>", "", m_t.group(1))).strip() if m_t else f"שיעור אלון מורה {em_id}"
            m_pdf = re.search(r"https?://yelonmore\.s3\.[^\"'\s<>]+\.pdf", blk, re.I)
            pdf_url = m_pdf.group(0) if m_pdf else ""
            out.append({
                "source": "elonmoreh",
                "id": em_id,
                "url": mp3_url,
                "raw_title": raw_t,
                "location": "אלון מורה",
                "date": datetime.now().strftime("%Y-%m-%d"),
                "pdf_url": pdf_url,
            })
    except Exception:
        pass
    return out


def scan_for_new_shiurim(archive_root: Path, progress_cb=None) -> dict:
    synced = _load_synced(archive_root)
    known_yt = set(synced.get("youtube_ids") or [])
    known_em = set(synced.get("elonmoreh_ids") or [])
    applied_patches = set(synced.get("applied_patch_ids") or [])

    total_steps = len(OFFICIAL_YT_CHANNELS) + 2
    if progress_cb:
        progress_cb(0, total_steps, "מכין רשימת מקורות...")

    # Fast 20ms title scan across all visible audio folders (even if top-level folders were renamed!)
    disk_titles = set()
    skip_dirs = {"לא למחוק - קובצי הפעלה של התוכנה", "_bin", "System Volume Information", "$RECYCLE.BIN"}
    try:
        for m_ent in os.scandir(archive_root):
            if not m_ent.is_dir() or m_ent.name in skip_dirs or m_ent.name.startswith((".", "_", "$")):
                continue
            if "דפי מקורות" in m_ent.name or "קיצורי דרך" in m_ent.name:
                continue
            for root_p, dirnames, filenames in os.walk(m_ent.path):
                dirnames[:] = [d for d in dirnames if "קיצורי דרך" not in d and "דפי מקורות" not in d and not d.startswith(("_", "."))]
                for fn in filenames:
                    if fn.lower().endswith(".mp3"):
                        stem = fn[:-4]
                        norm = re.sub(r"^\d+\s*-\s*", "", stem)
                        norm = re.sub(r"\([^)]*\)$", "", norm)
                        norm = re.sub(r"[\s'\"`\-_]+", "", norm)
                        if len(norm) >= 6:
                            disk_titles.add(norm)
    except Exception:
        pass

    candidates = []
    pending_patches = []
    done_steps = 0
    if progress_cb:
        progress_cb(0, total_steps, "סורק במקביל את כל המקורות הרשמיים ועדכוני GitHub...")

    with ThreadPoolExecutor(max_workers=7) as ex:
        fut_map = {ex.submit(_fetch_yt_rss, ch): ("src", ch[3]) for ch in OFFICIAL_YT_CHANNELS}
        fut_map[ex.submit(_fetch_elonmoreh_latest)] = ("src", "אתר ישיבת אלון מורה")
        fut_map[ex.submit(remote_patches.fetch_pending_patches, archive_root, applied_patches)] = ("patches", "עדכוני קטלוג וקבצים מ-GitHub")
        for fut in as_completed(fut_map):
            kind, label = fut_map[fut]
            try:
                res_val = fut.result()
                if kind == "patches":
                    pending_patches.extend(res_val)
                else:
                    candidates.extend(res_val)
            except Exception:
                pass
            done_steps += 1
            if progress_cb:
                progress_cb(done_steps, total_steps, f"הושלם: {label}")

    # Filter to truly new items first, then enrich ONLY new YouTube items with exact duration + source sheet links!
    prelim = []
    seen_batch = set()
    for c in candidates:
        key = f"{c['source']}:{c['id']}"
        if key in seen_batch:
            continue
        seen_batch.add(key)
        if c["source"] == "youtube" and c["id"] in known_yt:
            continue
        if c["source"] == "elonmoreh" and c["id"] in known_em:
            continue
        norm_c = re.sub(r"[\s'\"`\-_]+", "", clean_title_str(c["raw_title"]))
        if norm_c in disk_titles:
            continue
        prelim.append(c)

    if prelim and progress_cb:
        progress_cb(done_steps, total_steps, f"בודק אורך ודפי מקורות ל-{len(prelim)} שיעורים חדשים...")

    # Parallel InnerTube duration + description source-sheet extraction for new YouTube items (~0.4s total!)
    yt_meta_map = {}
    yt_prelim = [c for c in prelim if c["source"] == "youtube"]
    if yt_prelim:
        with ThreadPoolExecutor(max_workers=min(6, len(yt_prelim))) as ex:
            fmap = {ex.submit(_fetch_yt_video_meta, c["id"]): c["id"] for c in yt_prelim}
            for fut in as_completed(fmap):
                vid = fmap[fut]
                try:
                    yt_meta_map[vid] = fut.result()
                except Exception:
                    yt_meta_map[vid] = (0, "")

    new_items = []
    for c in prelim:
        dur_sec = int(c.get("duration_sec") or 0)
        pdf_url = c.get("pdf_url") or ""
        if c["source"] == "youtube":
            d_yt, p_yt = yt_meta_map.get(c["id"], (0, ""))
            if d_yt > 0:
                dur_sec = d_yt
            if p_yt and not pdf_url:
                pdf_url = p_yt
        # Automatically decide short (<10 min) vs full shiur based on real duration!
        is_short = (0 < dur_sec < 600)
        cls = classify_new_shiur(c["raw_title"], c["location"], c["date"], is_short=is_short)
        new_items.append({
            **c,
            **cls,
            "duration_sec": dur_sec,
            "is_short": is_short,
            "pdf_url": pdf_url,
        })

    enriched_patches = [
        {**p, "desc_he": remote_patches.describe_patch_he(p)}
        for p in pending_patches
    ]

    synced["last_scan_at"] = datetime.now().isoformat(timespec="seconds")
    _save_synced(archive_root, synced)
    hist = get_sync_history(archive_root)

    return {
        "ok": True,
        "found_count": len(new_items),
        "patches_count": len(enriched_patches),
        "checked_channels": total_steps,
        "items": new_items,
        "patches": enriched_patches,
        **hist,
    }


def _next_track_num(folder: Path) -> str:
    max_n = 0
    if folder.exists():
        for p in folder.glob("*.mp3"):
            m = re.match(r"^(\d+)\s*-", p.name)
            if m:
                max_n = max(max_n, int(m.group(1)))
    nxt = max_n + 1
    pad = 3 if nxt >= 100 else 2
    return f"{nxt:0{pad}d}"


def _resolve_main_folder_on_disk(archive_root: Path, mf: str) -> Path:
    """Resolve main_folder even if the user renamed top-level folders on disk."""
    direct = archive_root / mf
    if direct.is_dir():
        return direct
    m_num = re.match(r"^(\d{2})\s*-", mf)
    prefix = m_num.group(1) if m_num else ""
    if prefix:
        try:
            for ent in os.scandir(archive_root):
                if ent.is_dir() and (ent.name.startswith(prefix + " ") or ent.name.startswith(prefix + "-")):
                    return Path(ent.path)
        except Exception:
            pass
    return direct


def _format_yt_error(stderr_txt: str) -> str:
    low = (stderr_txt or "").lower()
    if "not a bot" in low or "sign in to confirm" in low or "captcha" in low:
        return "יוטיוב חסם זמנית הורדה אוטומטית מרשת זו (הגנת עומס של יוטיוב — נסה שוב מאוחר יותר)"
    if "video unavailable" in low or "private video" in low:
        return "הסרטון הוסר או הוגדר כפרטי ביוטיוב"
    if "timed out" in low or "connection" in low or "unable to download webpage" in low:
        return "תקלת תקשורת מול שרתי יוטיוב (בדוק חיבור אינטרנט)"
    lines = [ln.strip() for ln in (stderr_txt or "").splitlines() if "ERROR:" in ln]
    if lines:
        return lines[-1].replace("ERROR:", "").strip()[:140]
    return (stderr_txt or "שגיאת הורדה לא ידועה").strip()[-140:]


def download_and_install_shiur(
    item: dict,
    archive_root: Path,
    ffmpeg_bin: str,
    ytdlp_bin: str,
    avatar_jpg: Path | None = None,
    status_cb=None,
) -> tuple[str, str]:
    mf = item.get("main_folder") or "08 - אמונה מחשבה וזוגיות"
    sf = (item.get("subfolder") or "").strip("/\\")
    mf_dir = _resolve_main_folder_on_disk(archive_root, mf)
    dest_dir = mf_dir / Path(sf) if sf else mf_dir

    ctitle = clean_title_str(item.get("clean_title") or item.get("raw_title") or "שיעור")
    loc = item.get("location") or "אביתר"
    yr = item.get("hebrew_year") or ""
    paren = f"({loc}, {yr})" if (loc and yr) else (f"({loc})" if loc else "")
    tnum_preview = _next_track_num(dest_dir)
    preview_stem = f"{tnum_preview} - {ctitle} {paren}".strip()

    if not ffmpeg_bin or (os.path.sep in ffmpeg_bin and not os.path.exists(ffmpeg_bin) and not shutil.which("ffmpeg")):
        return ("חסר קובץ עזר ffmpeg.exe בתיקיית _bin", ctitle)
    if item.get("source") == "youtube" and (not ytdlp_bin or (os.path.sep in ytdlp_bin and not os.path.exists(ytdlp_bin) and not shutil.which("yt-dlp"))):
        return ("חסר קובץ עזר yt-dlp.exe בתיקיית _bin", ctitle)

    # Fast local OS temp dir (avoids slow USB flash writes & works even if '00 - ...' was renamed!)
    tmp_dir = Path(tempfile.gettempdir()) / "rav_amitai_upd"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(item.get("id") or "item"))
    raw_prefix = tmp_dir / f"raw_{safe_id}"

    def cleanup():
        for p in tmp_dir.glob(f"raw_{safe_id}*"):
            p.unlink(missing_ok=True)
        (tmp_dir / f"enc_{safe_id}.mp3").unlink(missing_ok=True)

    cleanup()
    raw_file = None
    try:
        if item["source"] == "youtube":
            if status_cb:
                status_cb(f"⬇ מוריד מיוטיוב: {ctitle}")
            # Try IPv4 first (-4 avoids multi-minute hangs on networks with broken IPv6!), fallback once without -4 if needed
            last_stderr = ""
            for ipv_flags in (["-4"], []):
                cleanup()
                cmd = [
                    ytdlp_bin,
                    *ipv_flags,
                    "--no-playlist",
                    "--no-check-certificates",
                    "--socket-timeout", "12",
                    "--retries", "2",
                    "-f", "bestaudio[abr<=75]/bestaudio[abr<=135]/bestaudio/best",
                    "-o", str(raw_prefix) + ".%(ext)s",
                    item["url"],
                ]
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                    creationflags=CREATE_NO_WINDOW,
                )
                cands = [
                    p for p in tmp_dir.glob(f"raw_{safe_id}.*")
                    if p.suffix not in (".part", ".ytdl") and p.stat().st_size > 2048
                ]
                if res.returncode == 0 and cands:
                    raw_file = cands[0]
                    break
                last_stderr = res.stderr or res.stdout or ""
                # Do not retry on bot/CAPTCHA gate or unavailable video
                low_err = last_stderr.lower()
                if "not a bot" in low_err or "sign in to confirm" in low_err or "unavailable" in low_err or "private video" in low_err:
                    break
            if not raw_file:
                cleanup()
                return (_format_yt_error(last_stderr), ctitle)
        else:
            if status_cb:
                status_cb(f"⬇ מוריד קובץ שמע: {ctitle}")
            raw_file = Path(str(raw_prefix) + ".mp3")
            st_dl, raw_bytes = remote_patches._https_get_bytes(item["url"], timeout=60.0)
            if st_dl != 200 or len(raw_bytes) < 2048:
                cleanup()
                return (f"הורדת השמע נכשלה (HTTP {st_dl})", ctitle)
            raw_file.write_bytes(raw_bytes)

        if status_cb:
            status_cb(f"🎛 משפר איכות קול (Level 1+) ומטמיע עטיפה: {ctitle}")

        # Encode to exact archive standard: 64kbps Mono 44100 Hz + Level 1+ Speech Enhancement!
        l1p_filter = (
            "highpass=f=90,lowpass=f=9500,afftdn=nf=-25:tn=1,"
            "equalizer=f=2800:t=q:w=1.2:g=3,"
            "acompressor=threshold=-22dB:ratio=2.8:attack=10:release=140,"
            "dynaudnorm=f=150:g=11:p=0.92:m=12"
        )
        tmp_enc = tmp_dir / f"enc_{safe_id}.mp3"
        ff_cmd = [
            ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(raw_file), "-vn",
            "-af", l1p_filter,
            "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "64k",
            "-map_metadata", "-1", str(tmp_enc),
        ]
        ff_res = subprocess.run(
            ff_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=CREATE_NO_WINDOW,
        )
        if ff_res.returncode != 0 or not tmp_enc.exists() or tmp_enc.stat().st_size < 4000:
            err_msg = (ff_res.stderr or "שגיאה בקידוד האודיו").strip()[-120:]
            cleanup()
            return (f"שגיאת עיבוד סאונד: {err_msg}", ctitle)

        # Create destination folder ONLY after audio download & encoding succeeded!
        dest_dir.mkdir(parents=True, exist_ok=True)
        tnum = _next_track_num(dest_dir)
        stem = f"{tnum} - {ctitle} {paren}".strip()
        if len(stem) > 175:
            stem = stem[:172].rstrip(" -") + "..."
        out_mp3 = dest_dir / f"{stem}.mp3"

        # Tag ID3v2.3 + Nokia 235 300x300 Baseline JPEG cover art
        tags = ID3()
        tags.add(TIT2(encoding=1, text=stem))
        tags.add(TPE1(encoding=1, text="הרב דוד אמיתי"))
        leaf_lbl = Path(sf).name if sf else mf_dir.name
        sub_lbl = re.sub(r"^\d+\s*-\s*", "", leaf_lbl)
        tags.add(TALB(encoding=1, text=f"הרב דוד אמיתי - {sub_lbl}"))
        tags.add(TRCK(encoding=0, text=str(int(tnum))))
        tags.add(TXXX(encoding=3, desc="ENHANCED", text="L1P"))
        if avatar_jpg and avatar_jpg.exists():
            tags.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=avatar_jpg.read_bytes()))
        tags.save(str(tmp_enc), v1=0, v2_version=3)

        shutil.move(str(tmp_enc), str(out_mp3))
        cleanup()

        # Download PDF source sheet if attached -> save to folder\דפי מקורות AND top-level דפי מקורות folder if present
        if item.get("pdf_url"):
            try:
                if status_cb:
                    status_cb(f"📄 מוריד דף מקורות מצורף: {ctitle}")
                req = urllib.request.Request(item["pdf_url"], headers=HEADERS)
                with urllib.request.urlopen(req, timeout=30, context=_FAST_SSL) as resp:
                    pdf_bytes = resp.read()
                if len(pdf_bytes) > 1000 and pdf_bytes[:4] == b"%PDF":
                    sh_name = f"{ctitle} ({loc}) - דף מקורות.pdf"
                    sh_dir = dest_dir / "דפי מקורות"
                    sh_dir.mkdir(parents=True, exist_ok=True)
                    (sh_dir / sh_name).write_bytes(pdf_bytes)
                    for top_d in archive_root.iterdir():
                        if top_d.is_dir() and "דפי מקורות" in top_d.name:
                            f13_pdf = top_d / "01 - דפי מקורות מקוריים (PDF)" / mf_dir.name
                            f13_pdf.mkdir(parents=True, exist_ok=True)
                            (f13_pdf / sh_name).write_bytes(pdf_bytes)
                            break
            except Exception:
                pass

        # Mark synced + update last_download_at
        synced = _load_synced(archive_root)
        if item["source"] == "youtube" and not str(item["id"]).startswith("patch_"):
            if item["id"] not in synced["youtube_ids"]:
                synced["youtube_ids"].append(item["id"])
        elif item["source"] == "elonmoreh":
            if item["id"] not in synced["elonmoreh_ids"]:
                synced["elonmoreh_ids"].append(item["id"])
        synced["last_download_at"] = datetime.now().isoformat(timespec="seconds")
        _save_synced(archive_root, synced)
        return ("ok", out_mp3.name)
    except subprocess.TimeoutExpired:
        cleanup()
        return ("תם הזמן המוקצב להורדה מיוטיוב (חיבור איטי מדי)", ctitle)
    except Exception as e:
        cleanup()
        return (f"שגיאה: {e}", preview_stem)
