"""Verify the integrated threat-intel pipeline on Fresh-3 (today) with the real code path.
OpenPhish feed lookup OFF (test URLs come from OpenPhish); DNS assumed; Safe Browsing off."""
import json, os, sys, time, statistics as st
from pathlib import Path
os.environ["NIRAPOD_OPENPHISH"] = "off"
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import ml_models as M, threat_intel as T
M.domain_resolves = lambda h: True; M.google_safe_browsing_check = lambda u: None
VAL = HERE / "datasets" / "validation"
f3p = sorted(VAL.glob("fresh3_*_phish.txt"))[-1]; f3l = sorted(VAL.glob("fresh3_*_legit.txt"))[-1]
ph, lg = f3p.read_text(encoding="utf-8").split(), f3l.read_text(encoding="utf-8").split()
det = M.DetectionModels()
def run(urls):
    out, t = [], []
    for u in urls:
        s = time.perf_counter(); r = det.predict_url(u); t.append((time.perf_counter() - s) * 1000); out.append(r)
    return out, t
rp, tp = run(ph); rl, tl = run(lg)
ages = [T.domain_age_days(M.normalize_url(u)) for u in ph]
flag = lambda r: r[0] in ("suspicious", "dangerous")
res = {"set": f3p.name, "n_phish": len(ph), "n_legit": len(lg),
       "detected": sum(map(flag, rp)), "false_alarms": sum(map(flag, rl)),
       "dangerous_legit": sum(r[0] == "dangerous" for r in rl),
       "latency_ms_first_pass_median": round(st.median(tp + tl), 1), "latency_ms_first_pass_p95": round(sorted(tp + tl)[int(.95 * len(tp + tl))], 1)}
_, t2 = run(ph[:30]); res["latency_ms_cached_median"] = round(st.median(t2), 1)
res["phish_age_known"] = sum(a is not None for a in ages); res["phish_age_le365"] = sum(a is not None and a <= 365 for a in ages)
res["detection_pct"] = round(100 * res["detected"] / len(ph), 1); res["fpr_pct"] = round(100 * res["false_alarms"] / len(lg), 1)
res["example_reasons"] = [r[3] for r in rp if any("registered" in x or "new (" in x for x in r[3])][:3]
res["legit_flagged"] = [(u, r[0], r[3]) for u, r in zip(lg, rl) if flag(r)]
# live feed sanity (not an accuracy test)
os.environ["NIRAPOD_OPENPHISH"] = "on"; T._refresh_feed(); res["feed_status"] = T.feed_status()
(HERE / "results_revision" / "intel_verify.json").write_text(json.dumps(res, indent=1)); print(json.dumps(res, indent=1))
