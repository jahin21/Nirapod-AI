"""Intelligence-layer experiment (run from NirapodAI/backend; needs internet). No API keys used.
Signals: (1) domain age from RDAP registration records, age measured at each set's collection date;
(2) shared-hosting platform awareness. Settings are tuned on DEV (8 Aug) + Fresh-1 (24 Nov) only and
evaluated on held-out Fresh-2 (26 Nov) and a NEW Fresh-3 collected today. OpenPhish-feed lookup is NOT
evaluated here, because all phishing test sets come from OpenPhish (that test would be circular).
Writes results_revision/intel_results.json and datasets/validation/fresh3_<date>_*.txt."""
import csv, json, math, re, sys, time, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import ml_models as M
import validate_url_candidate as v
M.domain_resolves = lambda h: True; M.google_safe_browsing_check = lambda u: None
VAL = HERE / "datasets" / "validation"; OUT = HERE / "results_revision"; OUT.mkdir(exist_ok=True)
CACHE = OUT / "rdap_cache.json"
UA = "NirapodAI-research-crawler/1.0 (academic evaluation; contact jahin2019@gmail.com)"
TODAY = date.today()
def log(*a): print(*a, flush=True)
def get(url, timeout=8, accept=None):
    h = {"User-Agent": UA}
    if accept: h["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read(600_000).decode("utf-8", "replace")
def wilson(k, n, z=1.96):
    if n == 0: return [None, None]
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]
def mcnemar(a, b):
    x = sum(1 for p, q in zip(a, b) if p and not q); y = sum(1 for p, q in zip(a, b) if q and not p); n = x + y
    return 1.0 if n == 0 else round(min(1.0, 2 * sum(math.comb(n, i) for i in range(min(x, y) + 1)) / 2 ** n), 4)

PLATFORMS = {"github.io", "vercel.app", "netlify.app", "pages.dev", "workers.dev", "web.app", "firebaseapp.com", "weebly.com",
 "wixsite.com", "blogspot.com", "glitch.me", "herokuapp.com", "onrender.com", "replit.dev", "repl.co", "square.site",
 "godaddysites.com", "webflow.io", "framer.app", "framer.website", "carrd.co", "ipfs.io", "dweb.link", "r2.dev",
 "amazonaws.com", "azurewebsites.net", "windows.net", "cloudfront.net", "appspot.com", "wordpress.com", "000webhostapp.com",
 "mystrikingly.com", "jimdosite.com", "notion.site", "canva.site", "gitbook.io", "mailchimpsites.com", "sharepoint.com",
 "translate.goog", "storage.googleapis.com", "googleapis.com", "surge.sh", "fly.dev", "railway.app", "deno.dev", "web.core.windows.net",
 "ngrok.io", "ngrok-free.app", "trycloudflare.com", "wcomhost.com", "yolasite.com", "site123.me", "webnode.page", "tilda.ws",
 "hpage.com", "start.page", "linktr.ee", "telegra.ph", "typedream.app", "codeanyapp.com", "ukit.me", "lovable.app", "bolt.host"}
def regdom(u): return v.domain(u)
def on_platform(u):
    host = (urlparse(M.normalize_url(u)).hostname or "").lower()
    return any(host == p or host.endswith("." + p) for p in PLATFORMS)

# ---------------- sets ----------------
excl = v.training_domains()
ASSET = (".css", ".js", ".mjs", ".woff", ".woff2", ".ttf", ".ico", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".xml", ".json", ".map", ".pdf", ".zip")
def is_page(u):
    p = urlparse(u).path.lower(); return not p.endswith(ASSET) and "/_next/" not in p and "/static/" not in p
def one_per_domain(urls):
    seen, out = set(), []
    for u in urls:
        d = regdom(u)
        if d and d not in seen and d not in excl: seen.add(d); out.append(u)
    return out
dev_ph = one_per_domain((VAL / "openphish-feed.txt").read_text(encoding="utf-8", errors="replace").split())[:106]
dev_lg = v.legitimate_urls(excl)[:106]
dev_lg = dev_lg + [u.rstrip("/") + "/login?next=/account" for u in dev_lg]
SETS = {
 "dev_20260808": ("2026-08-08", dev_ph, dev_lg, "tune"),
 "fresh1_20261124": ("2026-11-24", one_per_domain((VAL / "fresh_phish_20261124.txt").read_text(encoding="utf-8").split()),
                     one_per_domain([u for u in (VAL / "fresh_legit_20261124.txt").read_text(encoding="utf-8").replace("&amp;", "&").split() if is_page(u)]), "tune"),
 "fresh2_20261126": ("2026-11-26", (VAL / "fresh2_20261126_phish.txt").read_text(encoding="utf-8").split(),
                     (VAL / "fresh2_20261126_legit.txt").read_text(encoding="utf-8").split(), "test")}
# ---- Fresh-3: collected today, every domain new ----
f3p, f3l = VAL / f"fresh3_{TODAY:%Y%m%d}_phish.txt", VAL / f"fresh3_{TODAY:%Y%m%d}_legit.txt"
used = set(excl)
for _, (_, ph, lg, _) in SETS.items(): used |= {regdom(u) for u in ph + lg}
ranked = [r[1].strip() for r in csv.reader(open(VAL / "top-1m.csv", newline="")) if len(r) > 1]
used |= {regdom("https://" + d + "/") for d in ranked[:15000]}
if f3p.exists() and f3l.exists():
    ph3, lg3 = f3p.read_text(encoding="utf-8").split(), f3l.read_text(encoding="utf-8").split(); log("Reusing Fresh-3")
else:
    feed = [u.strip() for u in get("https://openphish.com/feed.txt", 30).split() if u.strip().startswith("http")]
    seen, ph3 = set(), []
    for u in feed:
        d = regdom(u)
        if d and d not in used and d not in seen: seen.add(d); ph3.append(u)
    cands = [d for d in ranked[15000:60000] if regdom("https://" + d + "/") not in used][:420]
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
            u = urljoin(base, href); p = urlparse(u)
            if p.scheme == "https" and p.hostname and (p.hostname == d or p.hostname.endswith("." + d)) and len(p.path) > 1 and is_page(u):
                if rp is None or rp.can_fetch(UA, u): return u
        return None
    with ThreadPoolExecutor(max_workers=12) as ex: lg3 = [u for u in ex.map(crawl, cands) if u][:250]
    f3p.write_text("\n".join(ph3), encoding="utf-8"); f3l.write_text("\n".join(lg3), encoding="utf-8")
SETS["fresh3_" + f"{TODAY:%Y%m%d}"] = (TODAY.isoformat(), ph3, lg3, "test")
for k, (dt, ph, lg, role) in SETS.items(): log(k, role, "phishing", len(ph), "legitimate", len(lg))

# ---------------- RDAP domain age ----------------
cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
def rdap(d):
    if d in cache: return cache[d]
    out = {"status": "error"}
    for attempt in range(3):
        try:
            j = json.loads(get(f"https://rdap.org/domain/{d}", 15, "application/rdap+json"))
            reg = next((e.get("eventDate") for e in j.get("events", []) if e.get("eventAction") == "registration"), None)
            out = {"status": "ok", "registered": reg}; break
        except urllib.error.HTTPError as e:
            if e.code == 404: out = {"status": "not_found"}; break
            if e.code == 429: time.sleep(3 + 3 * attempt); continue
            out = {"status": f"http_{e.code}"}; break
        except Exception as e:
            out = {"status": "error"}; time.sleep(1)
    cache[d] = out; return out
doms = sorted({regdom(u) for _, (_, ph, lg, _) in SETS.items() for u in ph + lg if not on_platform(u)})
log("RDAP lookups needed:", len([d for d in doms if d not in cache]))
with ThreadPoolExecutor(max_workers=4) as ex:
    for i, _ in enumerate(ex.map(rdap, doms)):
        if i % 50 == 0: CACHE.write_text(json.dumps(cache)); log("rdap", i)
CACHE.write_text(json.dumps(cache))
def age_days(u, at):
    if on_platform(u): return None
    r = cache.get(regdom(u), {})
    if r.get("status") != "ok" or not r.get("registered"): return None
    try: reg = datetime.fromisoformat(r["registered"].replace("Z", "+00:00")).date()
    except Exception: return None
    a = (date.fromisoformat(at) - reg).days
    return a if a >= 0 else None

# ---------------- scoring ----------------
det = M.DetectionModels()
base = {}
for k, (dt, ph, lg, _) in SETS.items():
    base[k] = ([det.predict_url(u) for u in ph], [det.predict_url(u) for u in lg])
def flag(cat): return cat in ("suspicious", "dangerous")
def variant(k, max_age, floor, platform_rule):
    dt, ph, lg, _ = SETS[k]; res = []
    for urls, preds in ((ph, base[k][0]), (lg, base[k][1])):
        out = []
        for u, p in zip(urls, preds):
            score = p[1] if isinstance(p, (list, tuple)) and len(p) > 1 else 0
            f = flag(p[0])
            a = age_days(u, dt)
            if max_age and a is not None and a <= max_age and floor >= 35: f = True
            if platform_rule and on_platform(u) and re.search(r"(login|signin|verify|secure|account|wallet|bank|update|password)", u, re.I): f = True
            out.append(int(f))
        res.append(out)
    return res
GRID = [(0, 0, False)] + [(a, 70, False) for a in (7, 14, 30, 60, 90, 180, 365)] + [(0, 0, True)] + [(a, 70, True) for a in (30, 90, 180)]
results = {"collected": TODAY.isoformat(), "sets": {k: {"date": d, "role": r, "n_phishing": len(p), "n_legitimate": len(l)} for k, (d, p, l, r) in SETS.items()},
           "coverage": {}, "grid": []}
for k, (dt, ph, lg, _) in SETS.items():
    ap = [age_days(u, dt) for u in ph]; al = [age_days(u, dt) for u in lg]
    results["coverage"][k] = {"phish_platform": sum(on_platform(u) for u in ph), "phish_age_known": sum(a is not None for a in ap),
        "phish_age_le30": sum(a is not None and a <= 30 for a in ap), "phish_age_median": sorted(x for x in ap if x is not None)[len([x for x in ap if x is not None]) // 2] if any(x is not None for x in ap) else None,
        "legit_age_known": sum(a is not None for a in al), "legit_age_le30": sum(a is not None and a <= 30 for a in al),
        "legit_age_le365": sum(a is not None and a <= 365 for a in al)}
for g in GRID:
    row = {"max_age_days": g[0], "floor": g[1], "platform_rule": g[2], "sets": {}}
    tp = fn = fp = tn = 0
    for k in SETS:
        p, l = variant(k, *g); b = variant(k, 0, 0, False)
        row["sets"][k] = {"detected": sum(p), "detection_pct": round(100 * sum(p) / len(p), 1), "detection_ci": wilson(sum(p), len(p)),
                          "false_alarms": sum(l), "fpr_pct": round(100 * sum(l) / len(l), 1), "fpr_ci": wilson(sum(l), len(l)),
                          "mcnemar_vs_current": {"phishing": mcnemar(b[0], p), "legitimate": mcnemar(b[1], l)}}
        if SETS[k][3] == "tune": tp += sum(p); fn += len(p) - sum(p); fp += sum(l); tn += len(l) - sum(l)
    row["tune_detection_pct"] = round(100 * tp / (tp + fn), 1); row["tune_fpr_pct"] = round(100 * fp / (fp + tn), 2)
    results["grid"].append(row); log(json.dumps({k: row[k] for k in ("max_age_days", "platform_rule", "tune_detection_pct", "tune_fpr_pct")}),
        {k: (v_["detection_pct"], v_["fpr_pct"]) for k, v_ in row["sets"].items()})
cur = results["grid"][0]
ok = [r for r in results["grid"] if r["tune_fpr_pct"] <= cur["tune_fpr_pct"] + 1.0]
best = max(ok, key=lambda r: (r["tune_detection_pct"], -r["tune_fpr_pct"]))
results["selected_on_tuning_sets"] = {k: best[k] for k in ("max_age_days", "floor", "platform_rule")}
results["selection_rule"] = "highest tuning-set detection with tuning-set FPR no more than 1 percentage point above the current app"
(OUT / "intel_results.json").write_text(json.dumps(results, indent=1)); log("SELECTED", results["selected_on_tuning_sets"])
for k in SETS: log(k, "current", (cur["sets"][k]["detection_pct"], cur["sets"][k]["fpr_pct"]), "selected", (best["sets"][k]["detection_pct"], best["sets"][k]["fpr_pct"]), best["sets"][k]["mcnemar_vs_current"])
