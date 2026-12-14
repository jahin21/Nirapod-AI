"""Explains end-to-end verdicts: which reasons fire on missed phishing and on
false alarms, with real DNS. Run from backend. Writes end_to_end_detail.json."""
import json, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ml_models
import validate_url_candidate as v
m = ml_models.DetectionModels()
excl = v.training_domains(); ph = v.phishing_urls(excl); lg = v.legitimate_urls(excl)
n = min(len(ph), len(lg)); ph, lg = ph[:n], lg[:n]
flag = lambda r: r[0] in ("suspicious", "dangerous")
def key(reason): return reason.split(":")[0][:70]
out = {"model_version": m.model_version}
dns_dead_ph = 0; dns_dead_lg = 0
fp_reasons = Counter(); tp_reasons = Counter(); fp_list = []
only_dns_ph = 0; only_dns_lg = 0
for label, urls in (("phish", ph), ("legit", lg)):
    for u in urls:
        r = m.predict_url(u); rs = [key(x) for x in r[3]]
        dead = any("no reachable DNS" in x for x in rs)
        others = [x for x in rs if "no reachable DNS" not in x and not x.startswith(("The URL uses", "No match", "The public domain", "No high-risk"))]
        if label == "phish":
            dns_dead_ph += dead
            if flag(r): tp_reasons.update(rs)
            if flag(r) and dead and not others: only_dns_ph += 1
        else:
            dns_dead_lg += dead
            if flag(r):
                fp_reasons.update(rs); fp_list.append([u, r[1], rs])
                if dead and not others: only_dns_lg += 1
out.update({"phish_dns_unresolved": dns_dead_ph, "legit_dns_unresolved": dns_dead_lg,
            "phish_flagged_only_because_dns": only_dns_ph, "legit_flagged_only_because_dns": only_dns_lg,
            "false_alarm_reasons": dict(fp_reasons.most_common(12)), "detected_reasons": dict(tp_reasons.most_common(12)),
            "false_alarms": fp_list})
Path("end_to_end_detail.json").write_text(json.dumps(out, indent=1))
print(json.dumps({k: out[k] for k in out if k != "false_alarms"}, indent=1))
