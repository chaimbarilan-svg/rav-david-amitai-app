r"""
manage_git_patches.py — Quick Admin CLI to Publish Remote File & Folder Updates to GitHub
for all Rav David Amitai Portable App users (ZERO new EXE build required!).

Examples:
  1. Rename or move an existing file on users' USB drives:
     python manage_git_patches.py rename --match "חורבן הבית - עשרה בטבת" --new-title "חורבן הבית - עשרה בטבת (אלון מורה, תש''פ)"

  2. Add a new shiur from ANY YouTube / Google Drive / direct MP3 URL:
     python manage_git_patches.py add-shiur --url "https://www.youtube.com/watch?v=..." --title "שם השיעור" --loc "מרכז הרב" --year "תשפ''ז" --main "06 - מועדים ומעגל השנה" --sub "07 - פורים ומגילת ההסתר"

  3. Download a new PDF/TXT source sheet or file into any folder:
     python manage_git_patches.py add-file --url "https://drive.google.com/file/d/.../view" --dest-folder "01 - חומש בראשית/09 - פרשת וישב/דפי מקורות" --filename "וישב - דף מקורות.pdf"

  4. Delete a duplicate or mistaken file on users' drives:
     python manage_git_patches.py delete --match "שם הקובץ להסרה" --folder-hint "04 - חנוכה"

  5. List active patches:
     python manage_git_patches.py list
"""
import argparse
import base64
import json
from datetime import datetime
from pathlib import Path

import publish_release as pr

APP_DIR = Path(__file__).resolve().parent
PATCHES_FILE = APP_DIR / "catalog_patches.json"


def load_doc() -> dict:
    if PATCHES_FILE.exists():
        return json.loads(PATCHES_FILE.read_text(encoding="utf-8"))
    return {"schema_version": 1, "updated_at": "", "patches": []}


def save_and_push(doc: dict, commit_msg: str):
    doc["updated_at"] = datetime.now().isoformat(timespec="seconds")
    raw_txt = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    PATCHES_FILE.write_text(raw_txt, encoding="utf-8")

    user, token = pr.get_github_credentials()
    st_u, u_info = pr.gh_api_request("GET", "api.github.com", "/user", token)
    if st_u == 200 and u_info.get("login"):
        user = u_info["login"]
    repo_slug = f"{user}/rav-david-amitai-app"

    st_g, g_info = pr.gh_api_request("GET", "api.github.com", f"/repos/{repo_slug}/contents/catalog_patches.json?ref=main", token)
    body_dict = {
        "message": commit_msg,
        "content": base64.b64encode(raw_txt.encode("utf-8")).decode("ascii"),
        "branch": "main",
    }
    if st_g == 200 and g_info.get("sha"):
        body_dict["sha"] = g_info["sha"]

    st_p, p_info = pr.gh_api_request(
        "PUT",
        "api.github.com",
        f"/repos/{repo_slug}/contents/catalog_patches.json",
        token,
        body=json.dumps(body_dict, ensure_ascii=False).encode("utf-8"),
    )
    if st_p not in (200, 201):
        raise RuntimeError(f"GitHub API error {st_p}: {p_info}")
    print(f"SUCCESS! Pushed remote catalog patch to https://github.com/{repo_slug}/blob/main/catalog_patches.json", flush=True)


def main():
    ap = argparse.ArgumentParser(description="Publish remote archive file/folder updates to GitHub.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List all published remote patches")

    p_ren = sub.add_parser("rename", help="Rename and/or move a file remotely")
    p_ren.add_argument("--match", required=True, help="Existing filename, relative path, or unique title substring")
    p_ren.add_argument("--folder-hint", default="", help="Optional folder name hint")
    p_ren.add_argument("--new-title", default="", help="New title body (e.g. 'שם השיעור (אלון מורה, תשפ''ז)')")
    p_ren.add_argument("--new-main", default="", help="Optional new main folder")
    p_ren.add_argument("--new-sub", default="", help="Optional new subfolder")
    p_ren.add_argument("--desc", default="", help="Optional Hebrew explanation shown to users")

    p_shiur = sub.add_parser("add-shiur", help="Push a new shiur download from any URL")
    p_shiur.add_argument("--url", required=True, help="YouTube, Google Drive, or direct MP3 URL")
    p_shiur.add_argument("--title", required=True, help="Clean Hebrew title")
    p_shiur.add_argument("--loc", default="אביתר", help="Location (e.g. אביתר / אלון מורה)")
    p_shiur.add_argument("--year", default="", help="Hebrew year (e.g. תשפ''ז)")
    p_shiur.add_argument("--main", required=True, help="Target main folder")
    p_shiur.add_argument("--sub", default="", help="Target subfolder")
    p_shiur.add_argument("--pdf-url", default="", help="Optional attached PDF source sheet URL")
    p_shiur.add_argument("--desc", default="", help="Optional Hebrew explanation shown to users")

    p_file = sub.add_parser("add-file", help="Download any PDF/TXT/file into a target folder")
    p_file.add_argument("--url", required=True, help="Direct HTTPS, GitHub, Google Drive, or Google Docs URL")
    p_file.add_argument("--dest-folder", required=True, help="Relative folder inside archive")
    p_file.add_argument("--filename", required=True, help="Target filename with extension")
    p_file.add_argument("--desc", default="", help="Optional Hebrew explanation shown to users")

    p_del = sub.add_parser("delete", help="Delete an erroneous or duplicate file remotely")
    p_del.add_argument("--match", required=True, help="Filename or unique title substring to remove")
    p_del.add_argument("--folder-hint", default="", help="Optional folder hint for safety")
    p_del.add_argument("--desc", default="", help="Optional Hebrew explanation shown to users")

    p_fren = sub.add_parser("rename-folder", help="Rename or merge a folder remotely")
    p_fren.add_argument("--old-folder", required=True, help="Old relative folder path")
    p_fren.add_argument("--new-folder", required=True, help="New relative folder path")
    p_fren.add_argument("--desc", default="", help="Optional Hebrew explanation shown to users")

    args = ap.parse_args()
    doc = load_doc()

    if args.cmd == "list":
        print(f"Total remote patches ({len(doc['patches'])}):")
        for idx, pt in enumerate(doc["patches"], 1):
            print(f"  [{idx}] {pt['id']} | {pt['action']} | {json.dumps(pt, ensure_ascii=False)}")
        return

    pid = f"p_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{len(doc['patches']) + 1:03d}"

    if args.cmd == "rename":
        entry = {
            "id": pid,
            "action": "rename_or_move",
            "match_file": args.match,
            "folder_hint": args.folder_hint,
            "new_title": args.new_title,
            "new_main_folder": args.new_main,
            "new_subfolder": args.new_sub,
            "description": args.desc,
        }
    elif args.cmd == "add-shiur":
        entry = {
            "id": pid,
            "action": "add_shiur",
            "url": args.url,
            "clean_title": args.title,
            "location": args.loc,
            "hebrew_year": args.year,
            "main_folder": args.main,
            "subfolder": args.sub,
            "pdf_url": args.pdf_url,
            "description": args.desc,
        }
    elif args.cmd == "add-file":
        entry = {
            "id": pid,
            "action": "add-file".replace("-", "_"),
            "url": args.url,
            "dest_folder": args.dest_folder,
            "filename": args.filename,
            "description": args.desc,
        }
    elif args.cmd == "delete":
        entry = {
            "id": pid,
            "action": "delete_file",
            "match_file": args.match,
            "folder_hint": args.folder_hint,
            "description": args.desc,
        }
    elif args.cmd == "rename-folder":
        entry = {
            "id": pid,
            "action": "rename_folder",
            "old_folder": args.old_folder,
            "new_folder": args.new_folder,
            "description": args.desc,
        }
    else:
        return

    # Remove empty optional keys to keep catalog_patches.json crisp
    entry = {k: v for k, v in entry.items() if v != ""}
    doc["patches"].append(entry)
    save_and_push(doc, f"Catalog patch {pid} ({entry['action']})")


if __name__ == "__main__":
    main()
