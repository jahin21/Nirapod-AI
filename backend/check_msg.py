import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import ml_models as M
M.domain_resolves = lambda h: True; M.google_safe_browsing_check = lambda u: None
det = M.DetectionModels()
msgs = {
 "instagram_investment": "INVESTMENT OFFER Would you like to make $5,000 in just 2 months? You just need to invest $500 and I'll take care of the rest by trading it in guaranteed shares. Accepting Cash App, Venmo, or Zelle.",
 "crypto_double": "Send 0.1 BTC to this wallet and receive 0.2 BTC back within 24 hours. Guaranteed profit, limited slots!",
 "telegram_job": "Hi, we are hiring part time. Earn RM300-RM800 daily from home by liking videos. Contact our HR on WhatsApp now.",
 "ham_invest": "Dad, I put 500 into my ASB account this month, will show you the statement later.",
}
out = {}
for k, m in msgs.items():
    r = det.predict_message(m); out[k] = {"category": r[0], "risk": r[1], "reasons": r[3] if len(r) > 3 else r}
print(json.dumps(out, indent=1, ensure_ascii=False))
