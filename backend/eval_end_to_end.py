"""What the app actually shows for the external test URLs (rules + model).
Run from NirapodAI\\backend after promoting the model:
    .\\.venv\\Scripts\\python.exe eval_end_to_end.py
Uses real DNS lookups, and Google Safe Browsing if GOOGLE_SAFE_BROWSING_API_KEY is set.
Writes end_to_end_results.json. Send that file back for the manuscript."""
import json, math, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ml_models
import validate_url_candidate as v

def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 3), round(c + h, 3)]

m = ml_models.DetectionModels()
excl = v.training_domains(); ph = v.phishing_urls(excl); lg = v.legitimate_urls(excl)
n = min(len(ph), len(lg)); ph, lg = ph[:n], lg[:n]
flag = lambda r: r[0] in ("suspicious", "dangerous")
P = [m.predict_url(u) for u in ph]; L = [m.predict_url(u) for u in lg]
tp = sum(map(flag, P)); fp = sum(map(flag, L))
out = {"model_version": m.model_version, "n_per_class": n,
       "phishing": {"flagged": tp, "recall": round(tp / n, 3), "wilson": wilson(tp, n), "classes": dict(Counter(r[0] for r in P))},
       "legit_homepages": {"flagged": fp, "fpr": round(fp / n, 3), "wilson": wilson(fp, n)}}
for suf in ("/about/team", "/login?next=/account"):
    k = sum(flag(m.predict_url(u.rstrip("/") + suf)) for u in lg)
    out["legit_plus_" + suf] = {"flagged": k, "fpr": round(k / n, 3), "wilson": wilson(k, n)}
Path("end_to_end_results.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))
