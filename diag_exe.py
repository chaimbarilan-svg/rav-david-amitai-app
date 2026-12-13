import json
import subprocess
import time
import urllib.request

exe = r"D:\כל שיעורי הרב דוד אמיתי\העתקת_שיעורים_לנגן.exe"
p = subprocess.Popen([exe, "--no-browser"])
addrs = []
for _ in range(16):
    time.sleep(0.7)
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

print("Detected EXE listening addrs:", addrs)
for addr in addrs:
    print("\n--- Testing", addr, "---")
    req = urllib.request.Request(f"http://{addr}/api/start_scan", data=b"{}", method="POST")
    print("POST /api/start_scan ->", urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
    for i in range(15):
        st = json.loads(urllib.request.urlopen(f"http://{addr}/api/scan_status", timeout=5).read().decode("utf-8"))
        print(f"  poll {i}: running={st.get('running')} pct={st.get('pct')} done={st.get('done')}/{st.get('total')} cur={st.get('current')}")
        if not st.get("running"):
            res = st.get("result") or {}
            print("  FINAL RESULT:", {k: v for k, v in res.items() if k != "items"}, "items_len=", len(res.get("items") or []))
            break
        time.sleep(0.6)

# Cleanly shut down our test instance
for addr in addrs:
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://{addr}/api/shutdown", data=b"{}", method="POST"), timeout=3)
    except Exception:
        pass
p.terminate()
