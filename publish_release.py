r"""
publish_release.py — One-Click Version Builder & GitHub Release Publisher
for Rav David Amitai's Portable Archive App.

Uses Git Credential Manager + direct IPv4 HTTPS GitHub REST API (zero reliance on gh.exe).

Usage:
  python publish_release.py 1.0.1 "שיפורי מהירות ותיקוני באגים"
"""
import base64
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import urllib.parse
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ARCHIVE_ROOT = Path(r"C:\Users\User\Downloads\כל שיעורי הרב דוד אמיתי")
EXE_PATH = ARCHIVE_ROOT / "תוכנת העתקת שיעורי רב דוד אמיתי.exe"
GIT_EXE = r"C:\Program Files\Git\cmd\git.exe" if os.path.exists(r"C:\Program Files\Git\cmd\git.exe") else "git"
_SSL = ssl._create_unverified_context()


def get_github_credentials() -> tuple[str, str]:
    env = dict(os.environ)
    env["PATH"] = r"C:\Program Files\Git\cmd;" + env.get("PATH", "")
    res = subprocess.run(
        [GIT_EXE, "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    user, token = "", ""
    for ln in res.stdout.splitlines():
        if ln.startswith("username="):
            user = ln.split("=", 1)[1].strip()
        elif ln.startswith("password="):
            token = ln.split("=", 1)[1].strip()
    if not token:
        raise RuntimeError("No GitHub token found in Git Credential Manager")
    return user, token


def gh_api_request(method: str, host: str, path: str, token: str, body: bytes | None = None, content_type: str = "application/json", timeout: float = 120.0) -> tuple[int, dict]:
    headers = {
        "Host": host,
        "User-Agent": "RavDavidAmitaiPublisher/1.0",
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "Connection": "close",
    }
    if body is not None:
        headers["Content-Type"] = content_type
        headers["Content-Length"] = str(len(body))

    import time
    for attempt in range(3):
        if attempt > 0:
            time.sleep(0.4 * attempt)
        for fam in (socket.AF_INET, socket.AF_INET6):
            try:
                infos = socket.getaddrinfo(host, 443, fam, socket.SOCK_STREAM)
                if not infos:
                    continue
                ip = infos[0][4][0]
                sock = socket.create_connection((ip, 443), timeout=timeout)
                ssock = _SSL.wrap_socket(sock, server_hostname=host)
                conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=_SSL)
                conn.sock = ssock
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                raw = resp.read()
                st = resp.status
                conn.close()
                data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
                return st, data
            except Exception:
                continue
    raise ConnectionError(f"Failed connecting to {host}")


def push_via_github_rest_api(repo_slug: str, token: str, commit_msg: str):
    """Push all git-tracked files atomically as a single commit on 'main' via official GitHub Git Data REST API."""
    ls = subprocess.run([GIT_EXE, "ls-files"], cwd=str(APP_DIR), capture_output=True, text=True, encoding="utf-8", check=True)
    tracked = [ln.strip() for ln in ls.stdout.splitlines() if ln.strip()]

    # Ensure repo has at least an initial commit so Git Data API is active
    st_ref, ref_info = gh_api_request("GET", "api.github.com", f"/repos/{repo_slug}/git/ref/heads/main", token)
    if st_ref == 404 or st_ref == 409:
        readme_b64 = base64.b64encode((APP_DIR / "README.md").read_bytes()).decode("ascii")
        init_body = json.dumps({
            "message": "Initialize repository",
            "content": readme_b64,
            "branch": "main",
        }).encode("utf-8")
        st_i, _ = gh_api_request("PUT", "api.github.com", f"/repos/{repo_slug}/contents/README.md", token, body=init_body)
        if st_i not in (200, 201):
            raise RuntimeError(f"Failed initializing repo via Contents API ({st_i})")
        st_ref, ref_info = gh_api_request("GET", "api.github.com", f"/repos/{repo_slug}/git/ref/heads/main", token)

    parent_sha = ref_info["object"]["sha"]
    tree_entries = []
    print(f"Syncing {len(tracked)} tracked files to GitHub ({repo_slug}@main) via REST API...", flush=True)
    for rel_path in tracked:
        raw_bytes = (APP_DIR / rel_path).read_bytes()
        blob_body = json.dumps({
            "content": base64.b64encode(raw_bytes).decode("ascii"),
            "encoding": "base64",
        }).encode("utf-8")
        st_b, b_info = gh_api_request("POST", "api.github.com", f"/repos/{repo_slug}/git/blobs", token, body=blob_body)
        if st_b not in (200, 201):
            raise RuntimeError(f"Blob upload failed for {rel_path}: {st_b} {b_info}")
        tree_entries.append({
            "path": rel_path.replace("\\", "/"),
            "mode": "100644",
            "type": "blob",
            "sha": b_info["sha"],
        })

    import time
    for attempt in range(4):
        if attempt > 0:
            time.sleep(1.5 * attempt)
        st_t, t_info = gh_api_request(
            "POST", "api.github.com", f"/repos/{repo_slug}/git/trees", token,
            body=json.dumps({"tree": tree_entries}).encode("utf-8"),
        )
        if st_t in (200, 201):
            break
    else:
        raise RuntimeError(f"Tree creation failed: {st_t} {t_info}")

    st_cm, cm_info = gh_api_request(
        "POST", "api.github.com", f"/repos/{repo_slug}/git/commits", token,
        body=json.dumps({"message": commit_msg, "tree": t_info["sha"], "parents": [parent_sha]}, ensure_ascii=False).encode("utf-8"),
    )
    if st_cm not in (200, 201):
        raise RuntimeError(f"Commit creation failed: {st_cm} {cm_info}")

    st_up_ref, _ = gh_api_request(
        "PATCH", "api.github.com", f"/repos/{repo_slug}/git/refs/heads/main", token,
        body=json.dumps({"sha": cm_info["sha"], "force": True}).encode("utf-8"),
    )
    if st_up_ref != 200:
        raise RuntimeError(f"Ref update failed: {st_up_ref}")
    print(f"Pushed commit {cm_info['sha'][:7]} to {repo_slug}@main!", flush=True)


def run_checked(cmd: list[str], cwd: Path = APP_DIR):
    env = dict(os.environ)
    env["PATH"] = r"C:\Program Files\Git\cmd;" + env.get("PATH", "")
    print(">>", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, cwd=str(cwd), env=env, text=True)
    if res.returncode != 0:
        sys.exit(res.returncode)


def main():
    skip_build = "--skip-build" in sys.argv
    no_local_deploy = "--no-local-deploy" in sys.argv
    args_clean = [a for a in sys.argv[1:] if a not in ("--skip-build", "--no-local-deploy")]
    if not args_clean:
        print("Usage: python publish_release.py <version> [release_notes]")
        sys.exit(1)

    ver = args_clean[0].strip().lstrip("vV")
    notes = args_clean[1].strip() if len(args_clean) >= 2 else f"עדכון גרסה v{ver} לתוכנה הניידת של שיעורי הרב דוד אמיתי"
    tag = f"v{ver}"

    user, token = get_github_credentials()
    st_u, u_info = gh_api_request("GET", "api.github.com", "/user", token)
    if st_u == 200 and u_info.get("login"):
        user = u_info["login"]
    repo_name = "rav-david-amitai-app"
    repo_slug = f"{user}/{repo_name}"
    print(f"Authenticated as GitHub user: {user} -> repo: {repo_slug}", flush=True)

    # Ensure public repository exists on GitHub
    st_r, _ = gh_api_request("GET", "api.github.com", f"/repos/{repo_slug}", token)
    if st_r == 404:
        print(f"Creating public GitHub repository {repo_slug}...", flush=True)
        payload = json.dumps({
            "name": repo_name,
            "description": "תוכנה ניידת להעתקה, כיווץ ועדכון שיעורי הרב דוד אמיתי לנגנים ולנוקיה",
            "private": False,
            "auto_init": False,
        }).encode("utf-8")
        st_c, c_info = gh_api_request("POST", "api.github.com", "/user/repos", token, body=payload)
        if st_c not in (200, 201):
            raise RuntimeError(f"Failed creating repo ({st_c}): {c_info}")

    # Update APP_VERSION & DEFAULT_GITHUB_REPO in self_updater.py
    su_path = APP_DIR / "self_updater.py"
    txt = su_path.read_text(encoding="utf-8")
    txt = re.sub(r'^APP_VERSION\s*=\s*"[^"]+"', f'APP_VERSION = "{ver}"', txt, flags=re.M)
    txt = re.sub(r'^DEFAULT_GITHUB_REPO\s*=\s*"[^"]+"', f'DEFAULT_GITHUB_REPO = "{repo_slug}"', txt, flags=re.M)
    su_path.write_text(txt, encoding="utf-8")

    # Also save _bin/app_repo.json so archive explicitly records its update repo
    bin_dir = ARCHIVE_ROOT / "00 - קטלוג מלא וחיפוש מהיר" / "_bin"
    if bin_dir.is_dir():
        (bin_dir / "app_repo.json").write_text(
            json.dumps({"github_repo": repo_slug}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Rebuild portable EXE with baked version + repo slug
    dist_exe = APP_DIR / "dist" / "rav_amitai_transfer.exe"
    build_Target_exe = dist_exe if no_local_deploy else EXE_PATH
    if not (skip_build and build_Target_exe.exists()):
        b_cmd = [sys.executable, "-u", str(APP_DIR / "build_exe.py")]
        if no_local_deploy:
            b_cmd.append("--no-local-deploy")
        run_checked(b_cmd)
    assert build_Target_exe.exists(), f"Missing built EXE: {build_Target_exe}"

    # Initialize git repo if needed, commit & push
    if not (APP_DIR / ".git").exists():
        run_checked([GIT_EXE, "init", "-b", "main"])
    run_checked([GIT_EXE, "config", "user.name", user])
    run_checked([GIT_EXE, "config", "user.email", f"{user}@users.noreply.github.com"])
    rem = subprocess.run([GIT_EXE, "remote"], cwd=str(APP_DIR), capture_output=True, text=True).stdout.split()
    remote_url = f"https://github.com/{repo_slug}.git"
    if "origin" in rem:
        run_checked([GIT_EXE, "remote", "set-url", "origin", remote_url])
    else:
        run_checked([GIT_EXE, "remote", "add", "origin", remote_url])

    run_checked([GIT_EXE, "add", "-A"])
    porcelain = subprocess.run([GIT_EXE, "status", "--porcelain"], cwd=str(APP_DIR), capture_output=True, text=True).stdout.strip()
    commit_msg = f"Release {tag}: {notes}"
    if porcelain:
        run_checked([GIT_EXE, "commit", "-m", commit_msg])

    env = dict(os.environ)
    env["PATH"] = r"C:\Program Files\Git\cmd;" + env.get("PATH", "")
    push_res = subprocess.run([GIT_EXE, "push", "-4", "-u", "origin", "HEAD:main", "--force"], cwd=str(APP_DIR), env=env)
    if push_res.returncode != 0:
        print("Direct git-receive-pack reset by ISP; pushing cleanly via GitHub Git Data REST API...", flush=True)
        push_via_github_rest_api(repo_slug, token, commit_msg)

    # Create or fetch GitHub Release for tag
    st_rel, rel_info = gh_api_request("GET", "api.github.com", f"/repos/{repo_slug}/releases/tags/{tag}", token)
    if st_rel == 404:
        rel_body = json.dumps({
            "tag_name": tag,
            "target_commitish": "main",
            "name": f"גרסה {tag} — תוכנת העתקת שיעורי הרב דוד אמיתי",
            "body": notes,
            "draft": False,
            "prerelease": False,
        }, ensure_ascii=False).encode("utf-8")
        st_rel, rel_info = gh_api_request("POST", "api.github.com", f"/repos/{repo_slug}/releases", token, body=rel_body)
        if st_rel not in (200, 201):
            raise RuntimeError(f"Failed creating release ({st_rel}): {rel_info}")
    else:
        # Delete existing .exe assets on same tag if re-publishing
        for a in rel_info.get("assets") or []:
            if (a.get("name") or "").lower().endswith(".exe"):
                gh_api_request("DELETE", "api.github.com", f"/repos/{repo_slug}/releases/assets/{a['id']}", token)

    rel_id = rel_info["id"]
    exe_bytes = build_Target_exe.read_bytes()
    asset_q = urllib.parse.urlencode({
        "name": "RavDavidAmitai_PortableApp.exe",
        "label": f"תוכנת העתקת שיעורי רב דוד אמיתי ({tag}).exe",
    })
    print(f"Uploading {len(exe_bytes)/(1024*1024):.1f} MB EXE asset to GitHub Release {tag}...", flush=True)
    st_up, up_info = gh_api_request(
        "POST",
        "uploads.github.com",
        f"/repos/{repo_slug}/releases/{rel_id}/assets?{asset_q}",
        token,
        body=exe_bytes,
        content_type="application/vnd.microsoft.portable-executable",
        timeout=240.0,
    )
    if st_up not in (200, 201):
        raise RuntimeError(f"Asset upload failed ({st_up}): {up_info}")

    print(f"\nSUCCESS! Published {tag} -> {rel_info.get('html_url')}", flush=True)
    print("Asset download URL:", up_info.get("browser_download_url"), flush=True)


if __name__ == "__main__":
    main()
