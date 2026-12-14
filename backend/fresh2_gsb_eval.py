"""Second independent fresh set + Google Safe Browsing comparison (run from NirapodAI/backend; needs internet).
1. Collects today's OpenPhish phishing URLs and page links from Tranco sites never used before
   (ranks 3,001-15,000, excluding PhiUSIIL, the development set, Fresh-1 and the 1,000-site set).
2. Scores every URL with: the Nirapod app pipeline (current code and promoted models; live DNS and DNS assumed),
   the website-address model alone, Google Safe Browsing (Lookup API v4, same day), and app + Safe Browsing.
The API key is read from the environment or backend/.env and is never printed or saved.
Writes datasets/validation/fresh2_<date>_*.txt and results_revision/fresh2_gsb_results.json."""
import csv, json, math, os, re, socket, sys, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import numpy as np
import ml_models as M
import validate_url_candidate as v

VAL = HERE / "datasets" / "validation"; OUT = HERE / "results_revision"; OUT.mkdir(exist_ok=True)
UA = "NirapodAI-research-crawler/1.0 (academic evaluation; contact jahin2019@gmail.com)"
TODAY = date.today().strftime("%Y%m%d")
ASSET = (".css", ".js", ".mjs", ".jsx", ".woff", ".woff2", ".ttf", ".otf", ".ico", ".svg", ".png", ".jpg", ".jpeg",
         ".gif", ".webp", ".avif", ".xml", ".json", ".webmanifest", ".map", ".pdf", ".zip")

def get(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(400_000).decode("utf-8", "replace")

def api_key():
    k = os.environ.get("GOOGLE_SAFE_BROWSING_API_KEY", "").strip()
    if k: return k
    keyfile = HERE / "safebrowsing_key.txt"
    if keyfile.exists():
        k = keyfile.read_text(encoding="utf-8-sig", errors="replace").strip().split("=")[-1].strip().strip('"')
        if k: return k
    for env in (HERE / ".env", HERE.parent / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip().startswith("GOOGLE_SAFE_BROWSING_API_KEY="):
                    k = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if k: return k
    return ""

def wilson(k, n, z=1.96):
    if n == 0: return [None, None]
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]

def mcnemar(a, b):
    x = sum(1 for p, q in zip(a, b) if p and not q); y = sum(1 for p, q in zip(a, b) if q and not p); n = x + y
    return 1.0 if n == 0 else round(min(1.0, 2 * sum(math.comb(n, i) for i in range(min(x, y) + 1)) / 2 ** n), 4)

# ---------- 1. collect (or reuse today's saved set) ----------
excl = v.training_domains()
_pf, _lf = VAL / f"fresh2_{TODAY}_phish.txt", VAL / f"fresh2_{TODAY}_legit.txt"
REUSE = _pf.exists() and _lf.exists()
ranked = []
with open(VAL / "top-1m.csv", newline="") as f:
    for row in csv.reader(f):
        if len(row) > 1: ranked.append(row[1].strip())
eligible = [d for d in ranked if v.domain("https://" + d + "/") not in excl]
used = {v.domain("https://" + d + "/") for d in eligible[:1300]}           # development 106 + 1,000-site set (with margin)
for fn in VAL.glob("fresh_*_2026112*.txt"):
    used |= {v.domain(u) for u in fn.read_text(encoding="utf-8", errors="replace").split()}
if REUSE:
    phish = _pf.read_text(encoding="utf-8").split(); legit = _lf.read_text(encoding="utf-8").split()
    print("Reusing saved Fresh-2 set", flush=True)
if not REUSE:
    old_feed = set((VAL / "openphish-feed.txt").read_text(encoding="utf-8", errors="replace").split())
    feed = [u.strip() for u in get("https://openphish.com/feed.txt", 30).split() if u.strip().startswith("http")]
    seen, phish = set(), []
    for u in feed:
        d = v.domain(u)
        if u in old_feed or not d or d in excl or d in used or d in seen: continue
        seen.add(d); phish.append(u)
    blocked = excl | used
    cands = [d for d in ranked[3000:15000] if v.domain("https://" + d + "/") not in blocked][:450]

    def crawl(d):
        base = f"https://{d}/"
        try:
            rp = urllib.robotparser.RobotFileParser(); rp.parse(get(urljoin(base, "/robots.txt"), 6).splitlines())
        except Exception: rp = None
        try:
            if rp and not rp.can_fetch(UA, base): return None
            html = get(base)
        except Exception: return None
        for href in re.findall(r'href=["\']([^"\'#]+)', html):
            u = urljoin(base, href.replace("&amp;", "&")); p = urlparse(u)
            if p.scheme == "https" and p.hostname and (p.hostname == d or p.hostname.endswith("." + d)) and len(p.path) > 1 \
               and not p.path.lower().endswith(ASSET) and "/static/" not in p.path and "/_next/" not in p.path:
                if rp is None or rp.can_fetch(UA, u): return u
        return None
    with ThreadPoolExecutor(max_workers=16) as ex:
        legit = [u for u in ex.map(crawl, cands) if u]
    legit = list(dict.fromkeys(legit))
    (VAL / f"fresh2_{TODAY}_phish.txt").write_text("\n".join(phish), encoding="utf-8")
    (VAL / f"fresh2_{TODAY}_legit.txt").write_text("\n".join(legit), encoding="utf-8")

print("Fresh-2 phishing domains:", len(phish), " legitimate sites:", len(legit), flush=True)
urls = phish + legit; y = [1] * len(phish) + [0] * len(legit)

# ---------- 2. Google Safe Browsing (same day) ----------
key = api_key(); gsb = None; gsb_status = "no_api_key"
if key:
    flagged = set(); gsb_status = "ok"
    try:
        for i in range(0, len(urls), 500):
            body = {"client": {"clientId": "nirapod-ai-research", "clientVersion": "1.0"},
                    "threatInfo": {"threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
                                   "platformTypes": ["ANY_PLATFORM"], "threatEntryTypes": ["URL"],
                                   "threatEntries": [{"url": u} for u in urls[i:i + 500]]}}
            req = urllib.request.Request("https://safebrowsing.googleapis.com/v4/threatMatches:find?key=" + key,
                                         data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                for m in json.loads(r.read() or b"{}").get("matches", []): flagged.add(m["threat"]["url"])
        gsb = [int(u in flagged) for u in urls]
    except urllib.error.HTTPError as e:
        gsb_status = f"http_error_{e.code}"
    except Exception as e:
        gsb_status = "error_" + type(e).__name__
print("Safe Browsing:", gsb_status, flush=True)

# ---------- 3. Nirapod ----------
hosts = {(urlparse(M.normalize_url(u)).hostname or "") for u in urls}
def res(h):
    try: socket.getaddrinfo(h, 443); return h, True
    except Exception: return h, False
with ThreadPoolExecutor(max_workers=32) as ex: DNS = dict(ex.map(res, hosts))
M.google_safe_browsing_check = lambda u: None
out = {"date": TODAY, "collected_utc": datetime.now(timezone.utc).isoformat(), "n_phishing": len(phish), "n_legitimate": len(legit),
       "phishing_resolving": sum(DNS.get(urlparse(M.normalize_url(u)).hostname or "", False) for u in phish),
       "gsb_status": gsb_status, "systems": {}}
preds = {}
for mode, fn in (("live_dns", lambda h: DNS.get(h, False)), ("dns_assumed", lambda h: True)):
    M.domain_resolves = fn; det = M.DetectionModels(); out["model_version"] = det.model_version
    preds[f"Nirapod app ({mode})"] = [int(det.predict_url(u)[0] in ("suspicious", "dangerous")) for u in urls]
det = M.DetectionModels()
X = np.array([M.url_features(M.host_url(u)) for u in urls], dtype=float)
preds["Website-address model alone"] = [int(p >= det.url_threshold) for p in det.url_model.predict_proba(X)[:, 1]]
if gsb is not None:
    preds["Google Safe Browsing"] = gsb
    for mode in ("live_dns", "dns_assumed"):
        preds[f"Nirapod app + Safe Browsing ({mode})"] = [int(a or b) for a, b in zip(preds[f"Nirapod app ({mode})"], gsb)]
for name, p in preds.items():
    tp = sum(1 for a, b in zip(p, y) if a and b); fp = sum(1 for a, b in zip(p, y) if a and not b)
    npos, nneg = len(phish), len(legit)
    out["systems"][name] = {"detected": tp, "detection_rate": round(tp / max(1, npos), 4), "detection_ci": wilson(tp, npos),
                            "false_alarms": fp, "false_alarm_rate": round(fp / max(1, nneg), 4), "false_alarm_ci": wilson(fp, nneg)}
if gsb is not None:
    ph_idx = range(len(phish))
    for mode in ("live_dns", "dns_assumed"):
        a = [preds[f"Nirapod app ({mode})"][i] for i in ph_idx]; b = [gsb[i] for i in ph_idx]
        out[f"mcnemar_phishing_app_vs_gsb_{mode}"] = mcnemar(a, b)
        out[f"only_app_{mode}"] = sum(1 for p, q in zip(a, b) if p and not q); out[f"only_gsb_{mode}"] = sum(1 for p, q in zip(a, b) if q and not p)
(OUT / "fresh2_gsb_results.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
