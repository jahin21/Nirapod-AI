"""Train, validate and (only if it passes the gates) promote the website-address-only
(host) URL Random Forest recommended in the manuscript.

Run from NirapodAI/backend with the backend virtual environment:
    .\\.venv\\Scripts\\python.exe promote_url_model.py

Requires datasets/raw/PhiUSIIL_Phishing_URL_Dataset.csv and
datasets/validation/openphish-feed.txt + top-1m.csv (already on your laptop).
Writes models/promoted/url_model.joblib, models/model_manifest.json and
models/promoted/promotion_report.json. The message model is NOT promoted:
the SMS-spam candidate under-scores credential requests (see manuscript).
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix, precision_recall_curve, precision_recall_fscore_support, roc_auc_score
from sklearn.model_selection import GroupShuffleSplit

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from ml_models import host_url, registered_domain, url_features  # noqa: E402
import validate_url_candidate as v  # noqa: E402

RAW = ROOT / "datasets" / "raw" / "PhiUSIIL_Phishing_URL_Dataset.csv"
MODELS = ROOT / "models"
OUT_DIR = MODELS / "promoted"
SEED = 42
GATES = {"external_f1_min": 0.65, "external_fpr_max": 0.02, "path_stress_fpr_max": 0.02, "test_f1_min": 0.85, "p95_latency_ms_max": 10.0}


def metrics(y, p, t):
    pred = (p >= t).astype(int)
    pr, rc, f1, _ = precision_recall_fscore_support(y, pred, average="binary", zero_division=0)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {"precision": round(float(pr), 4), "recall": round(float(rc), 4), "f1": round(float(f1), 4),
            "fpr": round(float(fp / max(1, fp + tn)), 4), "roc_auc": round(float(roc_auc_score(y, p)), 4),
            "confusion_matrix": [[int(tn), int(fp)], [int(fn), int(tp)]], "n": int(len(y))}


def main():
    rows = {}
    with RAW.open(encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            u = (r.get("URL") or "").strip()
            if u:
                rows.setdefault(host_url(u), set()).add(1 if int(r["label"]) == 0 else 0)
    data = [(u, next(iter(s))) for u, s in rows.items() if len(s) == 1]
    U = np.array([u for u, _ in data]); Y = np.array([y for _, y in data])
    G = np.array([registered_domain(urlparse(u).hostname or "") for u in U])
    X = np.array([url_features(u) for u in U], dtype=float)
    tr, rest = next(GroupShuffleSplit(1, test_size=0.30, random_state=SEED).split(X, Y, G))
    va_i, te_i = next(GroupShuffleSplit(1, test_size=0.5, random_state=SEED).split(X[rest], Y[rest], G[rest]))
    va, te = rest[va_i], rest[te_i]

    model = RandomForestClassifier(n_estimators=150, min_samples_leaf=5, max_depth=24,
                                   n_jobs=-1, random_state=SEED, class_weight="balanced")
    model.fit(X[tr], Y[tr])
    model.set_params(n_jobs=1)  # single-request serving: avoid thread start-up cost
    pv = model.predict_proba(X[va])[:, 1]
    P, R, T = precision_recall_curve(Y[va], pv)
    F = 2 * P[:-1] * R[:-1] / np.maximum(P[:-1] + R[:-1], 1e-9)
    threshold = float(T[int(np.argmax(F))])

    excl = v.training_domains()
    ph = v.phishing_urls(excl); lg = v.legitimate_urls(excl); n = min(len(ph), len(lg))
    Xe = np.array([url_features(host_url(u)) for u in ph[:n] + lg[:n]], dtype=float)
    # Path stress test: the same legitimate sites with paths appended must stay legitimate
    stress = [u.rstrip("/") + s for u in lg[:n] for s in ("/about/team", "/login?next=/account")]
    Xs = np.array([url_features(host_url(u)) for u in stress], dtype=float)
    Ye = np.array([1] * n + [0] * n)

    test = metrics(Y[te], model.predict_proba(X[te])[:, 1], threshold)
    external = metrics(Ye, model.predict_proba(Xe)[:, 1], threshold)
    times = []
    for u in ph[:50] + lg[:50]:
        t0 = time.perf_counter(); model.predict_proba([url_features(host_url(u))]); times.append((time.perf_counter() - t0) * 1000)
    p95 = float(np.percentile(times, 95))
    stress_fpr = float((model.predict_proba(Xs)[:, 1] >= threshold).mean())

    gates = {"external_f1": bool(external["f1"] >= GATES["external_f1_min"]),
             "external_fpr": bool(external["fpr"] <= GATES["external_fpr_max"]),
             "test_f1": bool(test["f1"] >= GATES["test_f1_min"]),
             "latency": bool(p95 <= GATES["p95_latency_ms_max"]),
             "path_stress": bool(stress_fpr <= GATES["path_stress_fpr_max"])}
    passed = bool(all(gates.values()))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    version = datetime.now(timezone.utc).strftime("url-rf-host-%Y%m%dT%H%M%SZ")
    report = {"model_version": version, "sklearn_version": sklearn.__version__, "rows": int(len(Y)),
              "split": {"train": int(len(tr)), "validation": int(len(va)), "test": int(len(te))},
              "threshold": threshold, "test": test, "external": external,
              "external_set": {"phishing": "OpenPhish community feed", "legitimate": "Tranco homepages", "per_class": n},
              "p95_latency_ms": round(p95, 3), "path_stress_fpr": round(stress_fpr, 4), "gates": gates, "gate_limits": GATES, "promoted": passed,
              "dataset_sha256": hashlib.sha256(RAW.read_bytes()).hexdigest()}
    (OUT_DIR / "promotion_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("test", "external", "path_stress_fpr", "p95_latency_ms", "gates", "promoted")}, indent=2))

    if not passed:
        print("\nGates not met: the app keeps using its current model. Nothing promoted.")
        return 1
    joblib.dump(model, OUT_DIR / "url_model.joblib")
    manifest = {"schema_version": 1, "status": "promoted", "model_version": version,
                "promoted_at": datetime.now(timezone.utc).isoformat(),
                "url_model": "promoted/url_model.joblib", "url_canonicalisation": True, "url_input": "host", "url_model_floor": 45,
                "decision_threshold": threshold, "evidence": "promoted/promotion_report.json",
                "notes": "Message model intentionally not promoted; embedded message model and rules remain."}
    (MODELS / "model_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nPromoted {version}. Restart the backend and check /health.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
