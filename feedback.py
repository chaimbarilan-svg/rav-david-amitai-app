r"""
feedback.py — Zero-Login In-App Feedback Sender for Rav David Amitai's Portable App.

Submits user feedback over IPv4-first HTTPS to our secure Google Apps Script Web App relay,
which simultaneously:
  1. Opens a numbered, labeled GitHub Issue on chaimbarilan-svg/rav-david-amitai-app/issues
     (without ever embedding any GitHub secret inside the distributed .exe!), AND
  2. Sends an immediate Hebrew email notification to the owner's Gmail (bypassing GitHub's
     suppression of self-authored token notifications).
"""
import http.client
import json
import platform
import socket
import ssl
import time
import urllib.parse
from pathlib import Path

import self_updater

# Baked-in relay URL (can also be updated remotely via feedback_endpoint.json on GitHub main branch!)
DEFAULT_FEEDBACK_RELAY_URL = "https://script.google.com/macros/s/AKfycbz_I_N8KGChZfpJIXgRIhqs9QeiaBJVqJk08QCuTvRkj81wsZbnZxm93KnxJcon-08w/exec"
REMOTE_CONFIG_HOST = "raw.githubusercontent.com"

_FAST_SSL = ssl._create_unverified_context()


def _https_request_ipv4_first(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict | None = None,
    timeout: float = 15.0,
    max_redirects: int = 5,
) -> tuple[int, bytes]:
    """Follow HTTPS redirects (including Google Apps Script 302 -> script.googleusercontent.com) over IPv4-first."""
    cur_url = url
    cur_method = method
    cur_body = body

    for _ in range(max_redirects + 1):
        parsed = urllib.parse.urlparse(cur_url)
        host = parsed.hostname
        port = parsed.port or 443
        path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")

        req_headers = {
            "Host": host,
            "User-Agent": f"RavDavidAmitaiPortableApp/{self_updater.APP_VERSION}",
            "Accept": "application/json, text/plain, */*",
            "Connection": "close",
        }
        if headers:
            req_headers.update(headers)
        if cur_body is not None:
            req_headers["Content-Length"] = str(len(cur_body))
        else:
            req_headers.pop("Content-Length", None)
            req_headers.pop("Content-Type", None)

        resp_status = 0
        resp_loc = None
        resp_bytes = b""
        connected = False

        for attempt in range(3):
            if attempt > 0:
                time.sleep(0.35 * attempt)
            for fam in (socket.AF_INET, socket.AF_INET6):
                try:
                    infos = socket.getaddrinfo(host, port, fam, socket.SOCK_STREAM)
                    if not infos:
                        continue
                    ip = infos[0][4][0]
                    sock = socket.create_connection((ip, port), timeout=timeout)
                    ssock = _FAST_SSL.wrap_socket(sock, server_hostname=host)
                    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=_FAST_SSL)
                    conn.sock = ssock
                    conn.request(cur_method, path_q, body=cur_body, headers=req_headers)
                    resp = conn.getresponse()
                    resp_status = resp.status
                    resp_loc = resp.getheader("Location")
                    resp_bytes = resp.read()
                    conn.close()
                    connected = True
                    break
                except Exception:
                    continue
            if connected:
                break

        if not connected:
            raise ConnectionError(f"לא ניתן להתחבר לשרת המשוב ({host})")

        # Google Apps Script returns HTTP 302 after executing doPost() to serve the JSON response via GET!
        if resp_status in (301, 302, 303, 307, 308) and resp_loc:
            cur_url = urllib.parse.urljoin(cur_url, resp_loc)
            if resp_status in (301, 302, 303):
                cur_method = "GET"
                cur_body = None
            continue

        return resp_status, resp_bytes

    raise ConnectionError("יותר מדי הפניות בשרת המשוב")


def resolve_feedback_relay_url(archive_root: Path) -> str:
    # 1. Local override in _bin/feedback_config.json if present
    for cand in [
        archive_root / "_bin" / "feedback_config.json",
        archive_root / "00 - קטלוג מלא וחיפוש מהיר" / "_bin" / "feedback_config.json",
    ]:
        if cand.exists():
            try:
                u = (json.loads(cand.read_text(encoding="utf-8")).get("relay_url") or "").strip()
                if u.startswith("https://"):
                    return u
            except Exception:
                pass

    if DEFAULT_FEEDBACK_RELAY_URL.startswith("https://"):
        return DEFAULT_FEEDBACK_RELAY_URL

    # 2. Remote fallback from GitHub repo main/feedback_endpoint.json (allows updating relay URL without EXE rebuild!)
    repo = self_updater.get_github_repo(archive_root)
    try:
        st, raw = _https_request_ipv4_first(
            "GET",
            f"https://{REMOTE_CONFIG_HOST}/{repo}/main/feedback_endpoint.json",
            timeout=6.0,
        )
        if st == 200 and raw:
            u = (json.loads(raw.decode("utf-8", errors="replace")).get("relay_url") or "").strip()
            if u.startswith("https://"):
                return u
    except Exception:
        pass
    return ""


def send_user_feedback(payload: dict, archive_root: Path, total_files: int = 0) -> dict:
    category = (payload.get("category") or "משוב כללי").strip()
    subject = (payload.get("subject") or "").strip()
    message = (payload.get("message") or "").strip()
    sender_name = (payload.get("sender_name") or "").strip()
    sender_contact = (payload.get("sender_contact") or "").strip()

    if len(message) < 3:
        return {"ok": False, "error": "נא לכתוב את תוכן ההודעה לפני השליחה."}

    relay_url = resolve_feedback_relay_url(archive_root)
    if not relay_url:
        return {"ok": False, "error": "כתובת שרת המשוב טרם הופעלה. נסה שוב בעוד מספר דקות."}

    outbound = {
        "category": category,
        "subject": subject or category,
        "message": message,
        "sender_name": sender_name or "משתמש אנונימי",
        "sender_contact": sender_contact or "לא צוין",
        "app_version": self_updater.APP_VERSION,
        "total_files": total_files,
        "os_info": f"Windows {platform.release()}",
    }

    try:
        body = json.dumps(outbound, ensure_ascii=False).encode("utf-8")
        st, raw = _https_request_ipv4_first(
            "POST",
            relay_url,
            body=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=20.0,
        )
        if st != 200:
            return {"ok": False, "error": f"שרת המשוב החזיר קוד שגיאה HTTP {st}"}
        data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {"ok": True}
        if not data.get("ok"):
            return {"ok": False, "error": data.get("error") or "שגיאה בשמירת המשוב בשרת"}
        return {
            "ok": True,
            "issue_number": data.get("issue_number"),
            "issue_url": data.get("issue_url") or "",
        }
    except Exception as e:
        return {"ok": False, "error": f"לא ניתן לשלוח משוב כרגע (בדוק חיבור אינטרנט): {e}"}
