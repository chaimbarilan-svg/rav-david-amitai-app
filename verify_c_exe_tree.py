import json
import subprocess
import time
import urllib.request

exe = r"C:\Users\User\Downloads\כל שיעורי הרב דוד אמיתי\העתקת_שיעורים_לנגן.exe"
p = subprocess.Popen([exe, "--no-browser"])
addrs = []
for _ in range(15):
    time.sleep(0.5)
    ns = subprocess.check_output(["netstat", "-ano"], text=True)
    ps_out = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", "Get-Process | Where-Object { $_.ProcessName -like '*שיעורים*' } | Select-Object -ExpandProperty Id"],
        text=True,
    ).strip().splitlines()
    pids = {x.strip() for x in ps_out if x.strip().isdigit()}
    for line in ns.splitlines():
        if "LISTENING" in line and "127.0.0.1:" in line:
            parts = line.split()
            if parts[-1] in pids and parts[1] not in addrs:
                addrs.append(parts[1])
    if addrs:
        break

print("Listening addrs:", addrs)
for addr in addrs:
    html = urllib.request.urlopen(f"http://{addr}/", timeout=5).read().decode("utf-8")
    print("HTML has renderNodeHtml:", "renderNodeHtml" in html, "| len:", len(html))
    cat = json.loads(urllib.request.urlopen(f"http://{addr}/api/catalog", timeout=5).read().decode("utf-8"))
    print("Catalog total_files:", cat["total_files"], "| mains:", len(cat["mains"]))
    f07 = [m for m in cat["mains"] if m["name"].startswith("07")][0]
    print("F07 keys:", list(f07.keys()))
    if "children" in f07:
        sm = f07["children"][0]
        print("  F07/01:", sm["name"], "children:", len(sm["children"]))
        bm = sm["children"][0]
        print("    F07/01/01:", bm["name"], "children:", [x["name"] for x in bm["children"]])
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://{addr}/api/shutdown", data=b"{}", method="POST"), timeout=3)
    except Exception:
        pass
p.terminate()
