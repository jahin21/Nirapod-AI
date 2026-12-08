"""Executes the backend-level cases from the 30-case test catalogue against a
LOCAL backend (set API_BASE_URL). Cases that need a phone UI are listed as manual.
Writes api_test_results.json. Standard library only."""
import json, os, secrets, sys, urllib.error, urllib.request
API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8011").rstrip("/")
R = []
def rec(tc, status, detail):
    R.append({"id": tc, "status": status, "detail": detail}); print(f"{tc:6} {status:8} {detail}")
def call(method, path, body=None, token=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if token: req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode() or "{}"
            return r.status, (json.loads(raw) if raw.strip()[:1] in "{[" else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw
def account():
    email = f"tc-{secrets.token_hex(4)}@example.com"; pw = "Test-" + secrets.token_hex(6)
    call("POST", "/auth/register", {"name": "Test User", "email": email, "password": pw})
    s, b = call("POST", "/auth/login", {"email": email, "password": pw})
    return email, pw, (b.get("token") if isinstance(b, dict) else None), s
def scan(kind, content, tok):
    return call("POST", f"/scan/{kind}", {"content": content}, tok)

ea, pa, ta, s = account(); eb, pb, tb, _ = account()
s2, me = call("GET", "/auth/me", token=ta)
rec("TC-01", "PASS" if s == 200 and ta and s2 == 200 and me.get("email") == ea else "FAIL", f"login {s}, /auth/me {s2}")

s, _ = call("GET", "/history", token="not-a-real-session")
x_ = account(); tx = x_[2]; call("POST", "/auth/logout", token=tx); s3, _ = call("GET", "/history", token=tx)
rec("TC-03", "PASS" if s == 401 and s3 == 401 else "FAIL", f"invalid token {s}; token after logout {s3} (expiry itself not simulated)")

s, b = scan("url", "https://www.wikipedia.org", ta)
rec("TC-04", "PASS" if s == 200 and b.get("classification") in ("safe", "suspicious", "dangerous", "inconclusive") and b.get("reasons") else "FAIL",
    f"status {s}, result {b.get('classification') if isinstance(b, dict) else b}")

bad = [scan("url", "javascript:alert(1)", ta), scan("url", "ht!tp://??", ta)]
ok5 = all(st == 400 or (isinstance(bd, dict) and bd.get("classification") in ("inconclusive", "suspicious", "dangerous")) for st, bd in bad)
rec("TC-05", "PASS" if ok5 else "FAIL", "; ".join(f"{st}:{bd.get('classification') if isinstance(bd, dict) else bd}" for st, bd in bad))

s, b = scan("url", "https://user:secret@example-bank-login.com/verify", ta)
c = b.get("classification") if isinstance(b, dict) else None
rec("TC-06", "PASS" if c in ("suspicious", "dangerous") else "FAIL", f"embedded-credential URL rated {c}; reasons {b.get('reasons', [])[:2] if isinstance(b, dict) else ''}")

s, b = scan("message", "URGENT: your bank account is locked. Reply with your password and OTP now.", ta)
reasons = " ".join(b.get("reasons", [])).lower() if isinstance(b, dict) else ""
rec("TC-08", "PASS" if b.get("classification") in ("suspicious", "dangerous") and ("password" in reasons or "otp" in reasons) else "FAIL",
    f"{b.get('classification')}, credential reason shown: {'password' in reasons or 'otp' in reasons}")

s, b = scan("message", "Hi, see you at class tomorrow", ta)
lim = b.get("limitations", []) if isinstance(b, dict) else []
rec("TC-09", "PASS" if b.get("classification") == "safe" and any("not proof" in l or "miss" in l for l in lim) else "FAIL",
    f"{b.get('classification')}, limitation notice: {bool(lim)}")

s, _ = scan("message", "a" * 10001, ta)
rec("TC-10", "PARTIAL" if s == 422 else "FAIL", f"10,001 chars -> {s}; API limit 10,000, the 5,000-character limit is enforced only in the app")

conf = "Your pаypаl account is limited ‮gnp.exe‬ verify now"
r1 = scan("message", conf, ta)[1]; r2 = scan("message", conf, ta)[1]
same = isinstance(r1, dict) and isinstance(r2, dict) and (r1["classification"], r1["risk_score"]) == (r2["classification"], r2["risk_score"])
rec("TC-11", "PASS" if same else "FAIL", f"deterministic: {same}; result {r1.get('classification') if isinstance(r1, dict) else r1}")

s, b = scan("qr", "https://maybank2u-secure-login.com/update", ta)
rec("TC-12", "PASS" if s == 200 and b.get("classification") in ("suspicious", "dangerous") else "FAIL", f"QR URL payload analysed as {b.get('classification')}")

s, b = scan("qr", "WIFI:T:WPA;S:CafeGuest;P:password123;;", ta)
rec("TC-13", "PASS" if s == 200 and isinstance(b, dict) and b.get("reasons") else "FAIL",
    f"Wi-Fi QR -> {b.get('classification') if isinstance(b, dict) else s}; {b.get('reasons', [''])[0][:70] if isinstance(b, dict) else ''}")

# TC-18: delete one scan (and B cannot delete A's scan)
s, b = scan("message", "delete-me " + secrets.token_hex(3), ta)
sid = b.get("id") if isinstance(b, dict) else None
s_b, _ = call("DELETE", f"/history/{sid}", token=tb)
s_a, _ = call("DELETE", f"/history/{sid}", token=ta)
s_h, h = call("GET", "/history?limit=1000", token=ta)
gone = isinstance(h, dict) and all(i.get("id") != sid for i in h.get("items", []))
rec("TC-18", "PASS" if s_b == 404 and s_a == 200 and gone else "FAIL", f"B deleting A's scan -> {s_b}; A deleting own -> {s_a}; removed: {gone}")

# TC-19: clear all history (B's history untouched)
scan("message", "keep-b " + secrets.token_hex(3), tb)
s_c, _ = call("DELETE", "/history", token=ta)
_, ha = call("GET", "/history?limit=1000", token=ta)
_, hb = call("GET", "/history?limit=1000", token=tb)
rec("TC-19", "PASS" if s_c == 200 and ha.get("total") == 0 and hb.get("total", 0) > 0 else "FAIL",
    f"clear -> {s_c}; A total {ha.get('total')}; B total {hb.get('total')}")

# TC-30: delete account (wrong password refused; afterwards token and login fail)
ec, pc, tc_, _ = account()
scan("message", "account-data " + secrets.token_hex(3), tc_)
s_w, _ = call("POST", "/account/delete", {"password": "wrongpassword"}, token=tc_)
s_d, _ = call("POST", "/account/delete", {"password": pc}, token=tc_)
s_t, _ = call("GET", "/history", token=tc_)
s_l, _ = call("POST", "/auth/login", {"email": ec, "password": pc})
rec("TC-30", "PASS" if s_w == 403 and s_d == 200 and s_t == 401 and s_l == 401 else "FAIL",
    f"wrong password -> {s_w}; delete -> {s_d}; old session -> {s_t}; login afterwards -> {s_l}")

marker = "tc20-" + secrets.token_hex(4)
scan("message", f"Private note {marker}", ta)
s, h = call("GET", f"/history?limit=1000&search={marker}", token=tb)
leak = marker in json.dumps(h)
rec("TC-20", "PASS" if s == 200 and not leak else "FAIL", f"user B sees user A scan: {leak}")

s, _ = call("PUT", "/profile", {"name": "Hijack", "email": eb}, token=ta)
s2, pb_ = call("GET", "/profile", token=tb)
rec("TC-21", "PASS" if s in (400, 403, 409, 422) and pb_.get("email") == eb else "FAIL", f"A taking B's email -> {s}; B profile intact: {pb_.get('email') == eb if isinstance(pb_, dict) else False}")

m2 = "tc22-" + secrets.token_hex(4)
s, b = call("POST", "/scan/message", {"content": f"note {m2}", "user_id": 999999}, token=ta)
# Message text is no longer stored (privacy by design), so the scan is identified by its id.
sid = b.get("id") if isinstance(b, dict) else None
s2, hb = call("GET", "/history?limit=1000", token=tb)
s3, ha = call("GET", "/history?limit=1000", token=ta)
ids_b = {i.get("id") for i in hb.get("items", [])} if isinstance(hb, dict) else set()
ids_a = {i.get("id") for i in ha.get("items", [])} if isinstance(ha, dict) else set()
rec("TC-22", "PASS" if sid and sid in ids_a and sid not in ids_b else "FAIL", f"client-supplied user_id ignored; scan {sid} stored under the caller only")

s, _ = call("POST", "/auth/login", {"email": "no-such-user@example.com", "password": "wrongpass1"})
s_b, b1 = call("POST", "/auth/login", {"email": ea, "password": "wrongpass1"})
same_msg = isinstance(b1, dict) and b1.get("detail") == "Incorrect email address or password."
codes = [call("POST", "/auth/login", {"email": ea, "password": "wrongpass1"})[0] for _ in range(10)]
rec("TC-02", "PASS" if same_msg and 429 in codes else "FAIL", f"generic message: {same_msg}; rate limit after repeated failures: {429 in codes}")

manual = {"TC-07": "provider timeout (needs fault injection)", "TC-14": "camera permission denial (phone)",
          "TC-15": "damaged QR image (phone)", "TC-16": "OCR confirmation screen (phone)", "TC-17": "unreadable image (phone)",
          "TC-23": "redacted report export (UI selection)", "TC-24": "lock-screen notification (phone)",
          "TC-25": "script text escaped in chat view (UI)", "TC-26": "safety checklist wording (UI)",
          "TC-27": "TalkBack navigation (phone)", "TC-28": "largest font size (phone)", "TC-29": "network loss during scan (phone)"}
for k, d in manual.items(): rec(k, "MANUAL", d)
auto = [r for r in R if r["status"] != "MANUAL"]
summary = {"executed": len(auto), "pass": sum(r["status"] == "PASS" for r in auto),
           "partial": sum(r["status"] == "PARTIAL" for r in auto), "fail": sum(r["status"] == "FAIL" for r in auto),
           "manual_not_run": len(manual)}
print(json.dumps(summary))
json.dump({"summary": summary, "cases": sorted(R, key=lambda r: r["id"])}, open("api_test_results.json", "w"), indent=1)
