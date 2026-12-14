"""Round-2 revision: end-to-end server latency of POST /scan on a LOCAL backend (local SQLite, no live database).
Run after starting the backend; set API_BASE_URL. Writes results_revision/api_latency.json. Standard library only."""
import json, os, secrets, statistics as st, time, urllib.request
from pathlib import Path
API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8014").rstrip("/")
def call(method, path, body=None, token=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if token: req.add_header("Authorization", "Bearer " + token)
    s = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as r: b = r.read()
    return (time.perf_counter() - s) * 1000, json.loads(b or b"{}")
email = f"lat-{secrets.token_hex(4)}@example.com"; pw = "Test-" + secrets.token_hex(6)
call("POST", "/auth/register", {"name": "Latency Test", "email": email, "password": pw})
_, b = call("POST", "/auth/login", {"email": email, "password": pw}); tok = b.get("token")
urls = ["https://www.wikipedia.org/wiki/Phishing", "http://paypa1-secure-login.xyz/verify", "https://example.com/about",
        "http://192.168.10.5/login", "https://bit.ly/3abcXYZ"]
msgs = ["Hi, see you at class tomorrow", "URGENT: your bank account is locked. Reply with your password and OTP now.",
        "Congratulations! You won RM5000. Click http://claim-prize.top/now to claim.", "Your parcel is waiting, pay RM2 at http://poslaju-track.xyz"]
out = {}
for kind, items in (("url", urls), ("message", msgs)):
    call("POST", f"/scan/{kind}", {"content": items[0]}, tok)  # warm-up
    t = [call("POST", f"/scan/{kind}", {"content": x}, tok)[0] for _ in range(10) for x in items]
    out[kind] = {"n": len(t), "median_ms": round(st.median(t), 1), "p95_ms": round(sorted(t)[int(0.95 * len(t)) - 1], 1), "max_ms": round(max(t), 1)}
out["note"] = "Local server on the development laptop; URL scans include live DNS lookups; Safe Browsing disabled."
p = Path(__file__).resolve().parent / "results_revision"; p.mkdir(exist_ok=True)
(p / "api_latency.json").write_text(json.dumps(out, indent=1)); print(json.dumps(out, indent=1))
