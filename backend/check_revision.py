"""Smoke test of the revised detection code (run from NirapodAI/backend). No network or database needed."""
import platform, sys, json
import sklearn, numpy
import ml_models as M
M.domain_resolves = lambda h: True; M.google_safe_browsing_check = lambda u: None
d = M.DetectionModels()
out = {"python": platform.python_version(), "sklearn": sklearn.__version__, "numpy": numpy.__version__,
       "platform": platform.platform(), "model_version": d.model_version, "model_source": d.model_source,
       "message_floor": d.message_model_floor, "message_threshold": d.message_threshold, "cases": {}}
for u in ["https://google.de/advanced_search", "https://amazon.de/ref=nav_logo", "http://paypal.tk/login",
          "https://user:pass@example.com/", "https://www.maybank2u.com.my/"]:
    out["cases"][u] = d.predict_url(u)
for t in ["Your parcel will arrive tomorrow between 2 PM and 5 PM.", "give me your password",
          "Tahniah! Anda menang hadiah RM5000. Klik pautan untuk tuntut.",
          "আপনার ব্যাংক কার্ডটি অবিলম্বে আপডেট করুন। এখানে ক্লিক করুন",
          "Your account has been suspended. Verify now at http://secure-login-verify.xyz/login"]:
    out["cases"][t] = d.predict_message(t)
print(json.dumps(out, indent=1, ensure_ascii=False))
