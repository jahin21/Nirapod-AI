"""Before/after end-to-end evaluation on the independent fresh set (run from backend,
right after collect_fresh.py, so phishing domains are still live).
BEFORE = deployed app (original rules, 20-URL baseline model).
AFTER  = corrected rules + promoted website-address model.
Reports live-DNS results (primary) and DNS-assumed results. Writes fresh_eval_results.json."""
import importlib.util, json, math, socket, sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import urlparse
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ml_models as after_mod
import validate_url_candidate as v
from scipy_free_stats import exact_mcnemar  # local helper below

VAL = HERE / "datasets" / "validation"; TODAY = date.today().strftime("%Y%m%d")
from importlib.machinery import SourceFileLoader
spec = importlib.util.spec_from_loader("ml_before", SourceFileLoader("ml_before", str(HERE / "ml_models.py.bak")))
before_mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(before_mod)
before_mod.MODEL_MANIFEST = HERE / "models" / "__no_manifest__.json"   # deployed state = baseline

def wilson(k, n, z=1.96):
    if n == 0: return [None, None]
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]

excl = v.training_domains()
ASSET_EXT = (".css", ".js", ".mjs", ".jsx", ".woff", ".woff2", ".ttf", ".otf", ".ico", ".svg", ".png",
             ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".xml", ".json", ".webmanifest", ".map")
def is_page(u):
    path = urlparse(u).path.lower()
    return not path.endswith(ASSET_EXT) and "/_next/" not in path and "/_nuxt/" not in path and "/static/" not in path
def one_per_domain(urls):
    seen, out = set(), []
    for u in urls:
        d = v.domain(u)
        if d and d not in seen and d not in excl:
            seen.add(d); out.append(u)
    return out
ph = one_per_domain((VAL / f"fresh_phish_{TODAY}.txt").read_text(encoding="utf-8").split())
lg_all = (VAL / f"fresh_legit_{TODAY}.txt").read_text(encoding="utf-8").replace("&amp;", "&").split()
lg = one_per_domain([u for u in lg_all if is_page(u)])

hosts = {(urlparse(after_mod.normalize_url(u)).hostname or "") for u in ph + lg}
def resolve(h):
    try: socket.getaddrinfo(h, 443); return h, True
    except Exception: return h, False
with ThreadPoolExecutor(max_workers=32) as ex:
    DNS = dict(ex.map(resolve, hosts))
live = lambda h: DNS.get(h, False)

flag = lambda r: r[0] in ("suspicious", "dangerous")
results = {"date": TODAY, "phishing_domains": len(ph), "legitimate_sites": len(lg),
           "phish_resolving_at_test": sum(live(urlparse(after_mod.normalize_url(u)).hostname or "") for u in ph)}
for dns_mode, fn in (("live_dns", live), ("dns_assumed", lambda h: True)):
    before_mod.domain_resolves = fn; after_mod.domain_resolves = fn
    B = before_mod.DetectionModels(); A = after_mod.DetectionModels()
    block = {"after_model_version": A.model_version, "before_model_version": B.model_version}
    for name, urls in (("phishing", ph), ("legitimate", lg)):
        b = [flag(B.predict_url(u)) for u in urls]; a = [flag(A.predict_url(u)) for u in urls]
        n = len(urls)
        block[name] = {"n": n, "before_flagged": sum(b), "after_flagged": sum(a),
                       "before_rate": round(sum(b) / n, 3), "after_rate": round(sum(a) / n, 3),
                       "before_wilson": wilson(sum(b), n), "after_wilson": wilson(sum(a), n),
                       "mcnemar_p": exact_mcnemar(sum(1 for x, y in zip(b, a) if x and not y), sum(1 for x, y in zip(b, a) if y and not x))}
    results[dns_mode] = block
# website-address model alone on the fresh set
A = after_mod.DetectionModels()
def mflag(u):
    x = after_mod.url_features(after_mod.host_url(after_mod.normalize_url(u)))
    return A.url_model.predict_proba([x])[0][1] >= A.url_threshold
mp = sum(map(mflag, ph)); ml = sum(map(mflag, lg))
results["model_only"] = {"recall": round(mp / len(ph), 3), "recall_wilson": wilson(mp, len(ph)),
                         "fpr": round(ml / len(lg), 3), "fpr_wilson": wilson(ml, len(lg))}
# reasons behind remaining false alarms (after, live DNS)
after_mod.domain_resolves = live; A = after_mod.DetectionModels()
fa = Counter(); fa_list = []
for u in lg:
    r = A.predict_url(u)
    if flag(r):
        fa.update(x.split(":")[0][:70] for x in r[3]); fa_list.append([u, r[1], r[3][:2]])
results["after_false_alarm_reasons"] = dict(fa.most_common(10))
(HERE / "fresh_eval_results.json").write_text(json.dumps(results, indent=1))
(HERE / "fresh_eval_false_alarms.json").write_text(json.dumps(fa_list, indent=1))
print(json.dumps(results, indent=1))
