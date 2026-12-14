"""Round-2 revision: (1) every app version on BOTH fresh sets, (2) inference time.
Versions: original (deployed before revision: original rules, 20-URL baseline model),
corrected (24 Nov rules + validated model, before the brand-country fix), final (current code and models).
URL verdicts with DNS assumed to resolve and Safe Browsing off (as reported in the paper).
Run from NirapodAI/backend. Writes results_revision/round2_results.json."""
import importlib.util, json, math, platform, statistics as st, sys, time
from importlib.machinery import SourceFileLoader
from pathlib import Path
from urllib.parse import urlparse
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import numpy as np, sklearn
import validate_url_candidate as v
VAL = HERE / "datasets" / "validation"; OUT = HERE / "results_revision"; OUT.mkdir(exist_ok=True)

def load(name, file, manifest=True):
    spec = importlib.util.spec_from_loader(name, SourceFileLoader(name, str(HERE / file)))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    if not manifest: m.MODEL_MANIFEST = HERE / "models" / "__no_manifest__.json"
    m.domain_resolves = lambda h: True; m.google_safe_browsing_check = lambda u: None
    return m
VERS = {"original": load("v_orig", "ml_models.py.bak", manifest=False),
        "corrected": load("v_corr", "ml_models.py.pre_revision"),
        "final": load("v_final", "ml_models.py")}

def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]
def mcnemar(a, b):
    x = sum(1 for p, q in zip(a, b) if p and not q); y = sum(1 for p, q in zip(a, b) if q and not p); n = x + y
    return 1.0 if n == 0 else round(min(1.0, 2 * sum(math.comb(n, i) for i in range(min(x, y) + 1)) / 2 ** n), 4)

excl = v.training_domains()
ASSET = (".css", ".js", ".mjs", ".jsx", ".woff", ".woff2", ".ttf", ".otf", ".ico", ".svg", ".png", ".jpg", ".jpeg", ".gif",
         ".webp", ".avif", ".xml", ".json", ".webmanifest", ".map")
def is_page(u):
    p = urlparse(u).path.lower(); return not p.endswith(ASSET) and "/_next/" not in p and "/_nuxt/" not in p and "/static/" not in p
def opd(urls):
    seen, out = set(), []
    for u in urls:
        d = v.domain(u)
        if d and d not in seen and d not in excl: seen.add(d); out.append(u)
    return out
SETS = {
 "fresh1_20261124": (opd((VAL / "fresh_phish_20261124.txt").read_text(encoding="utf-8").split()),
                     opd([u for u in (VAL / "fresh_legit_20261124.txt").read_text(encoding="utf-8").replace("&amp;", "&").split() if is_page(u)])),
 "fresh2_20261126": ((VAL / "fresh2_20261126_phish.txt").read_text(encoding="utf-8").split(),
                     (VAL / "fresh2_20261126_legit.txt").read_text(encoding="utf-8").split())}
res = {"environment": {"python": platform.python_version(), "sklearn": sklearn.__version__, "platform": platform.platform(),
                       "processor": platform.processor()}, "sets": {}}
flag = lambda r: int(r[0] in ("suspicious", "dangerous"))
for sname, (ph, lg) in SETS.items():
    block = {"n_phishing": len(ph), "n_legitimate": len(lg), "versions": {}}; preds = {}
    for vname, mod in VERS.items():
        det = mod.DetectionModels(); p = [flag(det.predict_url(u)) for u in ph]; l = [flag(det.predict_url(u)) for u in lg]
        preds[vname] = (p, l)
        block["versions"][vname] = {"model_version": det.model_version,
            "detected": sum(p), "detection_pct": round(100 * sum(p) / len(ph), 1), "detection_ci": wilson(sum(p), len(ph)),
            "false_alarms": sum(l), "false_alarm_pct": round(100 * sum(l) / len(lg), 1), "false_alarm_ci": wilson(sum(l), len(lg))}
    det = VERS["final"].DetectionModels()
    X = lambda U: np.array([VERS["final"].url_features(VERS["final"].host_url(VERS["final"].normalize_url(u))) for u in U], dtype=float)
    mp = (det.url_model.predict_proba(X(ph))[:, 1] >= det.url_threshold).astype(int); ml = (det.url_model.predict_proba(X(lg))[:, 1] >= det.url_threshold).astype(int)
    block["versions"]["model_alone"] = {"detected": int(mp.sum()), "detection_pct": round(100 * mp.mean(), 1), "detection_ci": wilson(int(mp.sum()), len(ph)),
                                        "false_alarms": int(ml.sum()), "false_alarm_pct": round(100 * ml.mean(), 1), "false_alarm_ci": wilson(int(ml.sum()), len(lg))}
    block["mcnemar"] = {f"{a}_vs_{b}": {"phishing": mcnemar(preds[a][0], preds[b][0]), "legitimate": mcnemar(preds[a][1], preds[b][1])}
                        for a, b in (("original", "corrected"), ("corrected", "final"), ("original", "final"))}
    res["sets"][sname] = block; print(sname, json.dumps(block["versions"]), flush=True)

# ---- inference time (final version, in-process, single item at a time) ----
det = VERS["final"].DetectionModels()
urls = [u for ph, lg in SETS.values() for u in ph + lg]
def timeit(fn, items, reps=3):
    t = []
    for _ in range(reps):
        for x in items:
            s = time.perf_counter(); fn(x); t.append((time.perf_counter() - s) * 1000)
    return {"n_calls": len(t), "median_ms": round(st.median(t), 2), "p95_ms": round(sorted(t)[int(0.95 * len(t)) - 1], 2), "mean_ms": round(st.mean(t), 2)}
res["latency"] = {"url_pipeline_dns_assumed": timeit(det.predict_url, urls)}
fx = lambda u: VERS["final"].url_features(VERS["final"].host_url(VERS["final"].normalize_url(u)))
res["latency"]["url_features_only"] = timeit(fx, urls)
res["latency"]["url_model_only"] = timeit(lambda u: det.url_model.predict_proba([fx(u)]), urls)
import socket
def dns(u):
    h = urlparse(VERS["final"].normalize_url(u)).hostname or ""
    try: socket.getaddrinfo(h, 443)
    except Exception: pass
res["latency"]["dns_lookup_live"] = timeit(dns, urls[:120], reps=1)
import os
os.environ.setdefault("TEXT_EXT", str(HERE / "datasets" / "raw" / "external_text"))
import exp_text as T
_, _, mi = T.parse(T.EXT / "mishra_soni_2022.zip"); _, _, bb = T.parse(T.EXT / "bangalabarta_2025.zip")
msgs = [t for t, _ in mi[:150]] + [t for t, _ in bb[:150]]
res["latency"]["message_pipeline"] = timeit(lambda m: det.predict_message(m), msgs, reps=1)
res["latency"]["message_model_only"] = timeit(lambda m: det.message_model.predict_proba([m]), msgs, reps=1)
t0 = time.perf_counter(); VERS["final"].DetectionModels(); res["latency"]["model_load_ms"] = round((time.perf_counter() - t0) * 1000, 1)
rf = det.url_model
res["complexity"] = {"url_rf_trees": int(getattr(rf, "n_estimators", 0)),
                     "url_rf_mean_depth": round(float(np.mean([e.get_depth() for e in rf.estimators_])), 1) if hasattr(rf, "estimators_") else None,
                     "url_rf_total_nodes": int(sum(e.tree_.node_count for e in rf.estimators_)) if hasattr(rf, "estimators_") else None,
                     "url_features": 15,
                     "message_tfidf_features": int(sum(len(t.vocabulary_) for _, t in det.message_model.named_steps["features"].transformer_list)) if hasattr(det.message_model, "named_steps") else None,
                     "model_files_kb": {p.name: round(p.stat().st_size / 1024, 1) for p in (HERE / "models" / "promoted").glob("*.joblib")}}
(OUT / "round2_results.json").write_text(json.dumps(res, indent=1)); print(json.dumps(res["latency"], indent=1)); print(json.dumps(res["complexity"], indent=1))
