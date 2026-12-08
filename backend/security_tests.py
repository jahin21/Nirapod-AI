"""Security regression tests for the fixes of 8 Dec 2026. Run against a FRESH local backend
(SQLite, default limits) started with NIRAPOD_CLIENT_IP_HEADER=cf-connecting-ip.
Standard library only. Writes results_revision/security_test_results.json."""
import json, os, secrets, statistics as st, time, urllib.error, urllib.request
from pathlib import Path

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8017").rstrip("/")
R = []


def rec(tid, ok, detail):
    R.append({"id": tid, "status": "PASS" if ok else "FAIL", "detail": detail})
    print(f"{tid:5} {'PASS' if ok else 'FAIL':5} {detail}", flush=True)


def call(method, path, body=None, token=None, headers=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(API + path, method=method, data=data)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode() or "{}"
            return r.status, (json.loads(txt) if txt[:1] in "{[" else txt), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            txt = e.read().decode() or "{}"
        except OSError:  # server may close the socket after refusing a large upload
            txt = "{}"
        try:
            return e.code, json.loads(txt), dict(e.headers)
        except Exception:
            return e.code, txt, dict(e.headers)


def ip(n):
    return {"CF-Connecting-IP": f"198.51.100.{n}"}


def register(n, email=None, pw=None):
    email = email or f"sec-{secrets.token_hex(4)}@example.com"
    pw = pw or "Test-" + secrets.token_hex(6)
    s, b, _ = call("POST", "/auth/register", {"name": "Sec Test", "email": email, "password": pw}, headers=ip(n))
    return email, pw, (b.get("token") if isinstance(b, dict) else None), s


# S1 forged X-Forwarded-For no longer bypasses the per-address limit
codes = []
for i in range(12):
    s, _, _ = call("POST", "/auth/login", {"email": f"nobody-s1-{i}@example.com", "password": "wrong-password"},
                   headers={**ip(1), "X-Forwarded-For": f"203.0.113.{i}"})
    codes.append(s)
rec("S1", codes[-1] == 429 and 429 in codes[10:], f"rotating X-Forwarded-For, fixed real address: {codes}")

# S2 per-account lockout across many addresses
email, pw, tok, _ = register(2)
codes = []
for i in range(11):
    s, _, _ = call("POST", "/auth/login", {"email": email, "password": "wrong-password"}, headers=ip(100 + i))
    codes.append(s)
s_ok, _, _ = call("POST", "/auth/login", {"email": email, "password": pw}, headers=ip(150))
rec("S2", codes[-1] == 429 and s_ok == 429, f"11 failures from 11 addresses: {codes}; correct password while locked -> {s_ok}")

# S3 email capital letters do not matter
email3, pw3, _, _ = register(3, email=f"Case-{secrets.token_hex(3)}@Example.com")
s, b, _ = call("POST", "/auth/login", {"email": email3.upper(), "password": pw3}, headers=ip(3))
rec("S3", s == 200, f"registered {email3}, signed in as {email3.upper()} -> {s}")

# S4 sign-in time does not reveal whether an account exists
def timed(e):
    t = []
    for _ in range(4):
        a = time.perf_counter()
        call("POST", "/auth/login", {"email": e, "password": "wrong-password"}, headers=ip(4))
        t.append(time.perf_counter() - a)
    return st.median(t)
email4, _, _, _ = register(4)
t_exist, t_none = timed(email4), timed("nobody-s4@example.com")
rec("S4", abs(t_exist - t_none) < 0.15, f"median existing {t_exist*1000:.0f} ms vs unknown {t_none*1000:.0f} ms")

# S5 email change needs the current password
email5, pw5, tok5, _ = register(5)
new_email = f"new-{secrets.token_hex(3)}@example.com"
s_no, _, _ = call("PUT", "/profile", {"name": "Sec", "email": new_email}, token=tok5)
s_bad, _, _ = call("PUT", "/profile", {"name": "Sec", "email": new_email, "current_password": "wrong-pass"}, token=tok5)
s_yes, b, _ = call("PUT", "/profile", {"name": "Sec", "email": new_email, "current_password": pw5}, token=tok5)
s_name, _, _ = call("PUT", "/profile", {"name": "Renamed", "email": new_email}, token=tok5)
rec("S5", s_no == 403 and s_bad == 403 and s_yes == 200 and s_name == 200,
    f"no password {s_no}; wrong {s_bad}; correct {s_yes}; name-only change {s_name}")

# S6 change password signs out every device
email6, pw6, tok6a, _ = register(6)
_, b, _ = call("POST", "/auth/login", {"email": email6, "password": pw6}, headers=ip(6)); tok6b = b["token"]
s_wrong, _, _ = call("POST", "/account/change-password", {"current_password": "nope-nope", "new_password": "New-pass-123"}, token=tok6a, headers=ip(6))
s, b, _ = call("POST", "/account/change-password", {"current_password": pw6, "new_password": "New-pass-123"}, token=tok6a, headers=ip(6))
new_tok = b.get("token") if isinstance(b, dict) else None
a1, _, _ = call("GET", "/auth/me", token=tok6a); a2, _, _ = call("GET", "/auth/me", token=tok6b); a3, _, _ = call("GET", "/auth/me", token=new_tok)
l_old, _, _ = call("POST", "/auth/login", {"email": email6, "password": pw6}, headers=ip(60))
l_new, _, _ = call("POST", "/auth/login", {"email": email6, "password": "New-pass-123"}, headers=ip(61))
rec("S6", s_wrong == 403 and s == 200 and a1 == 401 and a2 == 401 and a3 == 200 and l_old == 401 and l_new == 200,
    f"wrong current {s_wrong}; change {s}; old tokens {a1},{a2}; new token {a3}; old pw {l_old}; new pw {l_new}")

# S7 sign out of all devices
email7, pw7, tok7a, _ = register(7)
_, b, _ = call("POST", "/auth/login", {"email": email7, "password": pw7}, headers=ip(7)); tok7b = b["token"]
s, _, _ = call("POST", "/auth/logout-all", token=tok7a)
a1, _, _ = call("GET", "/auth/me", token=tok7a); a2, _, _ = call("GET", "/auth/me", token=tok7b)
rec("S7", s == 200 and a1 == 401 and a2 == 401, f"logout-all {s}; both sessions now {a1},{a2}")

# S8 scan history keeps no message text; links keep the host only; notifications hold no content
email8, pw8, tok8, _ = register(8)
secret_text = "My OTP is 482913 and my IC is 900101-14-5555, please keep private"
call("POST", "/scan/message", {"content": secret_text}, token=tok8)
call("POST", "/scan/url", {"content": "https://login.example-bank-test.com/path?session=SECRET123"}, token=tok8)
call("POST", "/scan/ocr", {"content": secret_text}, token=tok8)
_, hist, _ = call("GET", "/history", token=tok8)
_, notes, _ = call("GET", "/notifications", token=tok8)
_, export, _ = call("GET", "/export", token=tok8)
blob = json.dumps([hist, notes, export])
contents = [i.get("content") for i in hist.get("items", [])]
rec("S8", "482913" not in blob and "SECRET123" not in blob and "login.example-bank-test.com" in contents,
    f"stored contents: {contents}")

# S9 a valid payment QR is no longer rated safe
def tlv(tag, value):
    return f"{tag}{len(value):02d}{value}"
merchant = tlv("00", "A000000615") + tlv("01", "0123456789")
emv = (tlv("00", "01") + tlv("01", "12") + tlv("26", merchant) + tlv("52", "5812") + tlv("53", "458")
       + tlv("58", "MY") + tlv("59", "TEST SHOP") + tlv("60", "KUALA LUMPUR") + "6304")
crc = 0xFFFF
for byte in emv.encode():
    crc ^= byte << 8
    for _ in range(8):
        crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
s, b, _ = call("POST", "/scan/qr", {"content": emv + f"{crc:04X}"}, token=tok8)
rec("S9", s == 200 and b.get("classification") == "inconclusive" and "recipient" in (b.get("recommendation") or ""),
    f"valid payment QR -> {b.get('classification')}; {b.get('recommendation')}")

# S10 oversized and streamed bodies are refused
s_big, _, _ = call("POST", "/scan/message", raw=b'{"content": "' + b"a" * 300_000 + b'"}', token=tok8)
s_room, _, _ = call("POST", "/room-safety-check", {"stage_a_result": {"x": "y" * 5000}}, token=tok8)
rec("S10", s_big == 413 and s_room == 422, f"300 KB body -> {s_big}; oversized room data -> {s_room}")

# S11 API documentation hidden, health shows no configuration
d1, _, _ = call("GET", "/docs"); d2, _, _ = call("GET", "/openapi.json"); h, hb, hh = call("GET", "/health")
rec("S11", d1 == 404 and d2 == 404 and "google_safe_browsing" not in hb and "chatbot" not in hb,
    f"/docs {d1}; /openapi.json {d2}; health keys {sorted(hb) if isinstance(hb, dict) else hb}")

# S12 security headers
need = ["X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Cache-Control", "Strict-Transport-Security"]
low = {k.lower(): v for k, v in hh.items()}
rec("S12", all(k.lower() in low for k in need), f"{ {k: low.get(k.lower()) for k in need} }")

# S13 per-user scan limit (30 per minute)
email13, _, tok13, _ = register(13)
codes = [call("POST", "/scan/message", {"content": f"hello there number {i}"}, token=tok13)[0] for i in range(32)]
rec("S13", codes[:30].count(200) == 30 and codes[30] == 429, f"first 30 -> 200; 31st -> {codes[30]}")

# S14 registration limit per address (5 per hour)
codes = [register(14)[3] for _ in range(6)]
rec("S14", codes[:5] == [200] * 5 and codes[5] == 429, f"registrations from one address: {codes}")

summary = {"executed": len(R), "pass": sum(r["status"] == "PASS" for r in R), "fail": sum(r["status"] == "FAIL" for r in R)}
out = Path(__file__).resolve().parent / "results_revision"; out.mkdir(exist_ok=True)
(out / "security_test_results.json").write_text(json.dumps({"summary": summary, "results": R}, indent=1))
print(json.dumps(summary))
