"""Effect of the investment/job/payment scam rules on real message corpora (rules ON vs OFF).
False alarms are measured on every legitimate message in the three corpora; detection on their smishing.
Threat-intel network lookups are off; links are scored offline."""
import json, os, sys, math
from pathlib import Path
os.environ["NIRAPOD_THREAT_INTEL"] = "off"
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
os.environ.setdefault("TEXT_EXT", str(HERE / "datasets" / "raw" / "external_text"))
import ml_models as M, exp_text as T
M.domain_resolves = lambda h: True; M.google_safe_browsing_check = lambda u: None
det = M.DetectionModels()
def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(100 * (c - h), 2), round(100 * (c + h), 2)]
corpora = {"sms_spam_collection": T.sms_spam(),
           "mishra_soni_2022": T.parse(T.EXT / "mishra_soni_2022.zip")[2],
           "banglabarta_2025": T.parse(T.EXT / "bangalabarta_2025.zip")[2]}
flag = lambda r: r[0] in ("suspicious", "dangerous")
res = {"corpora": {}, "new_false_alarms": [], "examples": {}}
for name, data in corpora.items():
    row = {}
    for on in (False, True):
        M.SCAM_RULES = on
        preds = [(t, l, det.predict_message(t)) for t, l in data]
        tag = "rules_on" if on else "rules_off"
        for lab in ("ham", "spam", "smishing"):
            sub = [p for p in preds if p[1] == lab]
            if not sub: continue
            k = sum(flag(p[2]) for p in sub)
            row.setdefault(lab, {"n": len(sub)})[tag] = {"flagged": k, "pct": round(100 * k / len(sub), 2), "ci": wilson(k, len(sub))}
        if on: on_preds = preds
        else: off_preds = preds
    for (t, l, a), (_, _, b) in zip(off_preds, on_preds):
        if l == "ham" and flag(b) and not flag(a): res["new_false_alarms"].append({"corpus": name, "text": t[:200], "reasons": b[3]})
    res["corpora"][name] = row; print(name, json.dumps(row), flush=True)
examples = {
 "instagram_investment_screenshot": "INVESTMENT OFFER Would you like to make $5,000 in just 2 months? You just need to invest $500 and I'll take care of the rest by trading it in guaranteed shares. Accepting Cash App, Venmo, or Zelle.",
 "crypto_double": "Send 0.1 BTC to this wallet and receive 0.2 BTC back within 24 hours. Guaranteed profit, limited slots!",
 "job_task": "Hi, we are hiring part time. Earn RM300-RM800 daily from home by liking videos. Contact our HR on WhatsApp now.",
 "malay_investment": "Pelaburan dijamin! Pulangan tinggi 30% seminggu. Hubungi kami sekarang.",
 "bengali_investment": "মাত্র ৫০০০ টাকা বিনিয়োগে নিশ্চিত লাভ! বিকাশে টাকা পাঠান।",
}
for on in (False, True):
    M.SCAM_RULES = on
    for k, t in examples.items():
        r = det.predict_message(t); res["examples"].setdefault(k, {})["rules_on" if on else "rules_off"] = [r[0], r[1]]
res["n_new_false_alarms"] = len(res["new_false_alarms"])
(HERE / "results_revision" / "scam_rules_eval.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
print(json.dumps({k: res[k] for k in ("examples", "n_new_false_alarms")}, indent=1, ensure_ascii=False))
for x in res["new_false_alarms"][:25]: print(json.dumps(x, ensure_ascii=False))
