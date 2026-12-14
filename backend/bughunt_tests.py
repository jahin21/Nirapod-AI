"""Nirapod AI bug hunt (14 Dec 2026). Runs against a FRESH LOCAL backend (SQLite) only.
Black-box API tests for logic, privacy, authorisation and input-handling bugs.
Standard library only. Prints one line per test and writes results_revision/bughunt_results.json."""
import json, os, secrets, time, urllib.error, urllib.request
from pathlib import Path

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8019").rstrip("/")
R = []
_ipn = [10]


def rec(tid, ok, detail, severity="medium"):
    R.append({"id": tid, "status": "PASS" if ok else "FAIL", "severity": severity, "detail": detail})
    print(f"{tid:5} {'PASS' if ok else 'FAIL':5} [{severity}] {detail}", flush=True)


def call(method, path, body=None, token=None, headers=None, raw=None, timeout=60):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(API + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode() or "{}"
            body = json.loads(txt) if txt[:1] in "{[" else txt
            return r.status, body, dict(r.headers), time.time() - t0
    except urllib.error.HTTPError as e:
        try:
            txt = e.read().decode() or "{}"
        except OSError:
            txt = "{}"
        try:
            return e.code, json.loads(txt), dict(e.headers), time.time() - t0
        except Exception:
            return e.code, txt, dict(e.headers), time.time() - t0
    except Exception as e:  # timeouts, resets
        return -1, repr(e), {}, time.time() - t0


def new_ip():
    _ipn[0] += 1
    return {"CF-Connecting-IP": f"198.51.100.{_ipn[0] % 250}"}


def register(prefix="bug"):
    email = f"{prefix}-{secrets.token_hex(4)}@example.com"
    pw = "Test-" + secrets.token_hex(6)
    s, b, _, _ = call("POST", "/auth/register", {"name": "Bug Hunt", "email": email, "password": pw}, headers=new_ip())
    tok = b.get("token") if isinstance(b, dict) else None
    return email, pw, tok, s


def scan(tok, kind, content):
    path = "/scan/url" if kind == "url" else "/scan/message" if kind == "message" else f"/scan/{kind}"
    return call("POST", path, {"content": content}, token=tok)


_pool = {"tok": None, "n": 0}


def S():
    """A scanning token that rotates every 25 scans (the per-user limit is 30/minute)."""
    if _pool["tok"] is None or _pool["n"] >= 25:
        _pool["tok"] = register("pool")[2]
        _pool["n"] = 0
    _pool["n"] += 1
    return _pool["tok"]


A_email, A_pw, A, s = register("a")
B_email, B_pw, B, s2 = register("b")
rec("B00", bool(A and B), f"setup: two accounts registered ({s}, {s2})", "info")

# ---------- authorisation / IDOR ----------
st, b, _, _ = scan(A, "url", "https://example.com/a-private-page")
a_scan = b.get("id") if isinstance(b, dict) else None
st, _, _, _ = call("DELETE", f"/history/{a_scan}", token=B)
rec("B01", st == 404, f"user B cannot delete user A's scan (HTTP {st})", "high")
st, b, _, _ = call("GET", "/history", token=B)
ids = [i.get("id") for i in b.get("items", [])] if isinstance(b, dict) else []
rec("B02", a_scan not in ids, f"user B's history does not contain A's scan", "high")
st, b, _, _ = call("GET", "/notifications", token=A)
a_notes = [n.get("id") for n in b.get("items", [])] if isinstance(b, dict) else []
if a_notes:
    st, _, _, _ = call("PUT", f"/notifications/{a_notes[0]}/read", token=B)
    st2, b2, _, _ = call("GET", "/notifications", token=A)
    still_unread = any(n.get("id") == a_notes[0] and not n.get("is_read") for n in b2.get("items", []))
    rec("B03", still_unread or st in (403, 404), f"user B cannot mark A's notification read (HTTP {st}, A unread={still_unread})", "medium")
st, b, _, _ = call("GET", "/export", token=B)
rec("B04", "a-private-page" not in json.dumps(b), "export of B contains nothing of A", "high")

# ---------- privacy settings honoured ----------
st, sets, _, _ = call("GET", "/settings", token=A)
if isinstance(sets, dict):
    body = {k: sets[k] for k in ("auto_scan_links", "scan_notifications", "wifi_scan_warning", "default_browser",
                                  "save_scan_history", "app_lock_mode", "threat_updates", "cloud_protection",
                                  "dark_mode", "text_size", "accent_color") if k in sets}
    for k in ("language",):
        if k in sets:
            body[k] = sets[k]
    body["save_scan_history"] = False
    body["scan_notifications"] = False
    st, b, _, _ = call("PUT", "/settings", body, token=A)
    _, h1, _, _ = call("GET", "/history", token=A)
    _, n1, _, _ = call("GET", "/notifications", token=A)
    scan(A, "message", "Your package is waiting, reply STOP to opt out")
    _, h2, _, _ = call("GET", "/history", token=A)
    _, n2, _, _ = call("GET", "/notifications", token=A)
    rec("B05", h1.get("total") == h2.get("total"), f"'save scan history' OFF stops saving (total {h1.get('total')} -> {h2.get('total')}; settings HTTP {st})", "high")
    rec("B06", len(n1.get("items", [])) == len(n2.get("items", [])), "'scan notifications' OFF stops notifications", "medium")
    body["save_scan_history"] = True
    body["scan_notifications"] = True
    call("PUT", "/settings", body, token=A)

# ---------- stored data minimisation ----------
scan(A, "ocr", "Your TAC is 482913. Never share this code. Transfer RM800 to 1234567890")
_, h, _, _ = call("GET", "/history?scan_type=ocr", token=A)
stored = json.dumps(h)
rec("B07", "482913" not in stored and "1234567890" not in stored, "OCR text (codes, account numbers) not stored in history", "high")
scan(A, "qr", "https://user:secretpass@example.com/pay?token=abc123")
_, h, _, _ = call("GET", "/history?scan_type=qr", token=A)
rec("B08", "secretpass" not in json.dumps(h) and "abc123" not in json.dumps(h), "QR credentials/query tokens not stored", "high")
_, n, _, _ = call("GET", "/notifications", token=A)
rec("B09", "482913" not in json.dumps(n), "notifications do not contain scanned text", "high")

# ---------- input handling (should never be HTTP 500) ----------
cases = {
    "B10 history offset overflow": ("GET", "/history?offset=99999999999999999999", None),
    "B11 history limit negative": ("GET", "/history?limit=-5", None),
    "B12 history limit huge": ("GET", "/history?limit=99999999999999999999", None),
    "B13 analytics days overflow": ("GET", "/analytics?days=99999999999999999999", None),
    "B14 analytics days negative": ("GET", "/analytics?days=-30", None),
    "B15 history search wildcard": ("GET", "/history?search=%25%25_", None),
    "B16 history unknown type": ("GET", "/history?scan_type=../../etc", None),
    "B17 delete history id overflow": ("DELETE", "/history/99999999999999999999", None),
    "B18 notification id overflow": ("PUT", "/notifications/99999999999999999999/read", None),
}
for name, (m, p, bd) in cases.items():
    st, b, _, _ = call(m, p, bd, token=A)
    rec(name.split()[0], st != 500 and st != -1, f"{name[4:]} -> HTTP {st}", "medium")

weird = {
    "B20 null byte": "hello\x00world http://exa\x00mple.com",
    "B21 RTL override": "Pay at http://evil‮txt.exe.com now",
    "B22 emoji only": "🚨🚨🚨💰💰💰",
    "B23 zero-width": "pay​​pal verify http://pay​pal.com",
    "B24 10k chars": "a" * 10000,
    "B25 bengali": "আপনার অ্যাকাউন্ট বন্ধ হবে, এখনই লিংকে ক্লিক করুন http://bkash-verify.xyz",
    "B26 only url": "http://",
    "B27 IPv6 url": "http://[::1]:8080/admin",
    "B28 IPv6 public": "http://[2001:db8::1]/login",
}
for name, text in weird.items():
    for kind in ("message", "ocr"):
        st, b, _, _ = scan(S(), kind, text)
        if st == 500 or st == -1:
            break
    rec(name.split()[0], st not in (500, -1), f"{name[4:]} -> HTTP {st}", "medium")

urls = {
    "B30 javascript scheme": "javascript:alert(document.cookie)",
    "B31 data url": "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
    "B32 file url": "file:///etc/passwd",
    "B33 localhost": "http://localhost:8000/admin",
    "B34 private ip": "http://192.168.0.1/login",
    "B35 metadata ip": "http://169.254.169.254/latest/meta-data/",
    "B36 very long host": "https://" + "a" * 300 + ".com",
    "B37 port": "https://example.com:99999/",
    "B38 mixed case scheme": "HtTpS://PayPal.com.Secure-Login.xyz/",
    "B39 trailing dot": "https://paypal.com./signin",
}
for name, u in urls.items():
    st_u, bu, _, dt = scan(S(), "url", u)
    st_q, bq, _, dq = scan(S(), "qr", u)
    bad = st_u in (500, -1) or st_q in (500, -1)
    cls = (bu.get("classification") if isinstance(bu, dict) else st_u, bq.get("classification") if isinstance(bq, dict) else st_q)
    rec(name.split()[0], not bad, f"{name[4:]} -> url {st_u}/{cls[0]}, qr {st_q}/{cls[1]} ({max(dt, dq):.1f}s)", "medium")

# Dangerous-scheme content must not be reported as plain 'safe'
st, b, _, _ = scan(S(), "qr", "javascript:alert(1)")
rec("B40", isinstance(b, dict) and b.get("classification") != "safe", f"QR with javascript: is not 'safe' ({b.get('classification') if isinstance(b, dict) else st})", "high")
st, b, _, _ = scan(S(), "qr", "http://169.254.169.254/latest/meta-data/")
rec("B41", isinstance(b, dict) and b.get("classification") != "safe", f"QR to cloud-metadata IP is not 'safe' ({b.get('classification') if isinstance(b, dict) else st})", "medium")
st, b, _, _ = scan(S(), "url", "https://paypal.com./signin")
rec("B42", isinstance(b, dict) and b.get("classification") == "safe", f"trailing-dot official domain handled ({b.get('classification') if isinstance(b, dict) else st}, {b.get('risk_score') if isinstance(b, dict) else ''})", "low")

# QR payload families
qr = {
    "B43 wifi open": ("WIFI:T:nopass;S:Free_Airport_WiFi;;", None),
    "B44 sms premium": ("SMSTO:32665:JOIN WIN", None),
    "B45 tel": ("tel:+60123456789", None),
    "B46 mailto": ("mailto:support@paypa1.xyz?subject=verify", None),
    "B47 otpauth": ("otpauth://totp/Bank:me?secret=JBSWY3DPEHPK3PXP&issuer=Bank", None),
    "B48 vcard": ("BEGIN:VCARD\nVERSION:3.0\nFN:Bank Support\nTEL:+60123456789\nURL:http://maybank-help.xyz\nEND:VCARD", None),
    "B49 geo": ("geo:3.139,101.6869", None),
    "B50 crypto": ("bitcoin:1BoatSLRHtKNngkdXEeobR76b53LETtpyT?amount=0.5", None),
}
for name, (payload, _) in qr.items():
    st, b, _, _ = scan(S(), "qr", payload)
    cls = b.get("classification") if isinstance(b, dict) else None
    rs = b.get("risk_score") if isinstance(b, dict) else None
    rec(name.split()[0], st not in (500, -1), f"{name[4:]} -> HTTP {st}, {cls} {rs}: {(b.get('reasons') or [''])[0][:90] if isinstance(b, dict) else b}", "low")
st, b, _, _ = scan(S(), "qr", "MECARD:N:Bank;URL:http://maybank-help.xyz;;")
rec("B51", isinstance(b, dict) and b.get("classification") != "safe", f"link hidden inside contact QR is checked ({b.get('classification') if isinstance(b, dict) else st})", "medium")
st, b, _, _ = scan(S(), "qr", "otpauth://totp/Bank:me?secret=JBSWY3DPEHPK3PXP")
rec("B52", isinstance(b, dict) and b.get("classification") != "safe", f"2FA-secret QR is warned about ({b.get('classification') if isinstance(b, dict) else st})", "low")

# ---------- auth/session lifecycle ----------
e, p, t1, _ = register("c")
_, s2b, _, _ = call("POST", "/auth/login", {"email": e.upper(), "password": p}, headers=new_ip())
t2 = s2b.get("token") if isinstance(s2b, dict) else None
rec("B60", bool(t2), "login works with upper-case email", "medium")
st, b, _, _ = call("POST", "/account/change-password", {"current_password": p, "new_password": "New-" + secrets.token_hex(6)}, token=t1)
newtok = b.get("token") if isinstance(b, dict) else None
st_old, _, _, _ = call("GET", "/auth/me", token=t2)
st_new, _, _, _ = call("GET", "/auth/me", token=newtok)
rec("B61", st_old == 401 and st_new == 200, f"password change revokes other sessions (old {st_old}, new {st_new})", "high")
st, _, _, _ = call("POST", "/account/change-password", {"current_password": "wrong-password", "new_password": "Another-123456"}, token=newtok)
rec("B62", st == 403, f"wrong current password refused (HTTP {st})", "high")
st, _, _, _ = call("POST", "/account/change-password", {"current_password": "x", "new_password": "short"}, token=newtok)
rec("B63", st in (400, 403, 422), f"weak new password refused (HTTP {st})", "medium")
st, _, _, _ = call("POST", "/auth/logout", token=newtok)
st2, _, _, _ = call("GET", "/auth/me", token=newtok)
rec("B64", st2 == 401, f"token invalid after logout ({st2})", "high")
# deleted account token
e, p, t, _ = register("d")
st, _, _, _ = call("POST", "/account/delete", {"password": p}, token=t)
st2, _, _, _ = call("GET", "/auth/me", token=t)
st3, _, _, _ = call("POST", "/auth/login", {"email": e, "password": p}, headers=new_ip())
rec("B65", st == 200 and st2 == 401 and st3 == 401, f"deleted account: delete {st}, old token {st2}, login {st3}", "high")
st, _, _, _ = call("POST", "/auth/register", {"name": "Re", "email": e, "password": p}, headers=new_ip())
rec("B66", st == 200, f"email can be re-registered after account deletion (HTTP {st})", "low")
# duplicate email different case
st, _, _, _ = call("POST", "/auth/register", {"name": "Dup", "email": A_email.upper(), "password": "Another-123456"}, headers=new_ip())
rec("B67", st == 409, f"same email in upper case cannot register twice (HTTP {st})", "high")
# name validation / whitespace
st, b, _, _ = call("POST", "/auth/register", {"name": "   ", "email": f"ws-{secrets.token_hex(3)}@example.com", "password": "Test-123456"}, headers=new_ip())
rec("B68", st in (400, 409, 422), f"blank (spaces-only) name refused (HTTP {st})", "low")
st, b, _, _ = call("POST", "/auth/register", {"name": "<script>alert(1)</script>", "email": f"x-{secrets.token_hex(3)}@example.com", "password": "Test-123456"}, headers=new_ip())
rec("B69", st in (200, 400, 409, 422), f"HTML in name handled (HTTP {st}; stored as text)", "info")
# malformed bearer
for tid, hdr in (("B70", "Bearer "), ("B71", "Bearer " + "x" * 5000), ("B72", "Basic abc")):
    req_h = {"Authorization": hdr}
    st, _, _, _ = call("GET", "/auth/me", headers=req_h)
    rec(tid, st == 401, f"malformed Authorization '{hdr[:12]}…' -> HTTP {st}", "medium")

# ---------- profile ----------
st, b, _, _ = call("PUT", "/profile", {"name": "Bug Hunt", "email": B_email.upper()}, token=A)
rec("B73", st in (403, 409), f"cannot change email to another user's email (HTTP {st})", "high")
st, b, _, _ = call("PUT", "/profile", {"name": "A New Name", "email": A_email}, token=A)
rec("B74", st == 200, f"name change without password works (HTTP {st})", "low")
st, b, _, _ = call("PUT", "/profile", {"name": "A", "email": A_email}, token=A)
rec("B75", st == 422, f"1-character name refused (HTTP {st})", "low")

# ---------- reports / tickets / chat ----------
st, b, _, _ = call("POST", "/reports", {"report_type": "x" * 30, "content": "http://test.example", "details": ""}, token=A)
rec("B76", st in (400, 422), f"report_type must be a known category, free text accepted? (HTTP {st})", "low")
st, b, _, _ = call("POST", "/chat", {"message": "   "}, token=A)
rec("B77", st in (400, 422), f"whitespace-only chat message refused (HTTP {st})", "low")
st, b, _, _ = call("POST", "/help/tickets", {"subject": "   x   ", "message": "          "}, token=A)
rec("B78", st in (400, 422), f"blank support ticket refused (HTTP {st})", "low")
st, b, _, _ = call("GET", "/help/articles?q=%25&category=../../")
rec("B79", st == 200, f"help search with odd input (HTTP {st})", "low")

# ---------- history pagination consistency ----------
for i in range(3):
    scan(A, "url", f"https://example.org/p{i}")
_, h1, _, _ = call("GET", "/history?limit=2&offset=0", token=A)
_, h2, _, _ = call("GET", "/history?limit=2&offset=2", token=A)
ids1 = [i["id"] for i in h1.get("items", [])]
ids2 = [i["id"] for i in h2.get("items", [])]
rec("B80", not set(ids1) & set(ids2), f"history pages do not overlap {ids1} / {ids2}", "low")
_, ha, _, _ = call("GET", "/history?search=example.org", token=A)
rec("B81", ha.get("total", 0) >= 3, f"history search finds stored hosts (total {ha.get('total')})", "low")

# ---------- timing / slow paths ----------
t0 = time.time()
st, b, _, dt = scan(S(), "url", "https://" + secrets.token_hex(8) + ".invalid-tld-zzz/")
rec("B82", dt < 8, f"unresolvable domain answers in {dt:.1f}s (HTTP {st})", "medium")
st, b, _, dt = scan(S(), "message", " ".join(f"http://x{i}.example.com" for i in range(40)))
rec("B83", dt < 15, f"message with 40 links answers in {dt:.1f}s (HTTP {st})", "medium")

# ---------- error leakage ----------
st, b, _, _ = call("POST", "/scan/url", raw=b"{not json", token=A)
rec("B84", st == 422 and "Traceback" not in json.dumps(b), f"malformed JSON -> HTTP {st}, no traceback", "medium")
st, b, _, _ = call("POST", "/scan/url", {"content": 12345}, token=A)
rec("B85", st == 422, f"wrong type for content -> HTTP {st}", "low")

out = Path(__file__).resolve().parent / "results_revision" / "bughunt_results.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(R, indent=1, ensure_ascii=False), encoding="utf-8")
fails = [r for r in R if r["status"] == "FAIL"]
print(f"\nTOTAL {len(R)}  PASS {len(R) - len(fails)}  FAIL {len(fails)}")
