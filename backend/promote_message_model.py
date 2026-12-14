"""Promote the English + Bengali message model trained by exp_text.py on THIS machine.
Backs up the manifest, copies the model into models/promoted/, and sets the model floor (45)
and the validation threshold printed by exp_text.py. Run from NirapodAI/backend."""
import json, shutil
from datetime import datetime, timezone
from pathlib import Path
HERE = Path(__file__).resolve().parent
MODELS = HERE / "models"; MAN = MODELS / "model_manifest.json"
res = json.loads((HERE / "results_revision" / "text_experiments.json").read_text(encoding="utf-8"))
src = MODELS / "candidate_revision" / "message_model_combined.joblib"
dst = MODELS / "promoted" / "message_model.joblib"; dst.parent.mkdir(parents=True, exist_ok=True)
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
shutil.copy2(MAN, MODELS / f"model_manifest.backup_{stamp}.json")
shutil.copy2(src, dst)
m = json.loads(MAN.read_text(encoding="utf-8"))
m["message_model"] = "promoted/message_model.joblib"
m["message_model_floor"] = 45
m["message_threshold"] = float(res["candidate_threshold"])
m["model_version"] = m["model_version"] + "+msg-en-bn-" + stamp
m["notes"] = ("URL: website-address Random Forest. Message: word+char TF-IDF logistic regression trained on "
              "Mishra & Soni (2022) English and BanglaBarta (2025) Bengali smishing data; floor 45 above the validation threshold.")
MAN.write_text(json.dumps(m, indent=2), encoding="utf-8")
print("promoted message model; threshold", m["message_threshold"]); print(json.dumps(m, indent=2))
