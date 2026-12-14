"""Supervisor revision - message experiments (run from NirapodAI/backend).
Datasets: SMS Spam Collection (existing), Mishra & Soni 2022 SMS phishing (CC BY 4.0),
BanglaBarta 2025 Bangla smishing (CC BY-NC-SA 4.0). Stratified 70/15/15 split, seed 42,
threshold fixed on validation (max F1). End-to-end: deployed scoring vs. candidate model with floor."""
import csv, io, json, os, re, sys, time, zipfile, warnings, urllib.request
from collections import Counter
from pathlib import Path
import numpy as np
warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline, FeatureUnion
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.svm import LinearSVC
from sklearn.calibration import CalibratedClassifierCV
from sklearn.naive_bayes import MultinomialNB
from sklearn.metrics import precision_recall_curve, precision_recall_fscore_support, roc_auc_score
import ml_models as M

SEED = 42
RAW = HERE / "datasets" / "raw"; EXT = Path(os.environ.get("TEXT_EXT", RAW / "external_text")); EXT.mkdir(parents=True, exist_ok=True)
OUT = HERE / "results_revision"; OUT.mkdir(exist_ok=True)
SOURCES = {
    "mishra_soni_2022.zip": "https://data.mendeley.com/public-files/datasets/f45bkkt8pr/files/edb361de-918d-469f-9106-e84823830665/file_downloaded",
    "bangalabarta_2025.zip": "https://data.mendeley.com/public-files/datasets/jfkfbw3gzh/files/923ad40a-8e0d-4765-bfd7-ef346d6ddf0e/file_downloaded",
}

def fetch():
    for name, url in SOURCES.items():
        p = EXT / name
        if not p.exists():
            print("downloading", name, flush=True)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research script)"})
            with urllib.request.urlopen(req, timeout=60) as r: p.write_bytes(r.read())
        print(name, p.stat().st_size, "bytes")

def read_tables(zpath):
    tables = []
    with zipfile.ZipFile(zpath) as z:
        for n in z.namelist():
            low = n.lower()
            if low.endswith("/") or "__macosx" in low: continue
            raw = z.read(n)
            if low.endswith(".csv") or low.endswith(".txt") or low.endswith(".tsv"):
                for enc in ("utf-8-sig", "utf-8", "latin-1"):
                    try: text = raw.decode(enc); break
                    except UnicodeDecodeError: continue
                delim = "\t" if low.endswith(".tsv") else ","
                rows = list(csv.reader(io.StringIO(text), delimiter=delim))
                if rows: tables.append((n, rows))
            elif low.endswith(".xlsx"):
                try:
                    import openpyxl
                    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True)
                    rows = [["" if c is None else str(c) for c in r] for r in wb.active.iter_rows(values_only=True)]
                    tables.append((n, rows))
                except Exception as e: print("xlsx skipped", n, e)
            elif low.endswith(".json"):
                d = json.loads(raw.decode("utf-8-sig"))
                if isinstance(d, list) and d and isinstance(d[0], dict):
                    keys = list(d[0]); tables.append((n, [keys] + [[str(x.get(k, "")) for k in keys] for x in d]))
    return tables

def label_of(v):
    v = v.strip().lower()
    if "smish" in v or v in ("phishing", "fraud", "scam"): return "smishing"
    if "spam" in v or "promo" in v: return "spam"
    if v in ("ham", "normal", "legit", "legitimate", "0", "not spam"): return "ham"
    return None

def parse(zpath):
    """Pick the text column (longest mean length) and label column (mappable values)."""
    best = None
    for name, rows in read_tables(zpath):
        header, body = rows[0], [r for r in rows[1:] if len(r) >= len(rows[0])]
        if len(body) < 100: continue
        cols = list(range(len(header)))
        lab = max(cols, key=lambda c: sum(label_of(r[c]) is not None for r in body[:500]))
        txt = max((c for c in cols if c != lab), key=lambda c: np.mean([len(r[c]) for r in body[:500]]))
        data = [(r[txt].strip(), label_of(r[lab])) for r in body if label_of(r[lab]) and r[txt].strip()]
        if best is None or len(data) > len(best[2]): best = (name, (header[txt], header[lab]), data)
    seen, out = set(), []
    for t, l in best[2]:
        k = " ".join(t.lower().split())
        if k not in seen: seen.add(k); out.append((t, l))
    return best[0], best[1], out

def sms_spam():
    out, seen = [], set()
    for line in (RAW / "SMSSpamCollection").read_text(encoding="utf-8", errors="replace").splitlines():
        if "\t" not in line: continue
        l, t = line.split("\t", 1); k = " ".join(t.lower().split())
        if k not in seen: seen.add(k); out.append((t, "spam" if l == "spam" else "ham"))
    return out

def models():
    app = lambda: Pipeline([("features", FeatureUnion([
        ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True))])),
        ("classifier", LogisticRegression(max_iter=1500, class_weight="balanced", random_state=SEED))])
    return {
        "Word + character TF-IDF + logistic regression (app design)": app,
        "Character TF-IDF + linear SVM (calibrated)": lambda: Pipeline([
            ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=2, sublinear_tf=True)),
            ("svm", CalibratedClassifierCV(LinearSVC(class_weight="balanced", random_state=SEED), cv=3))]),
        "Word TF-IDF + multinomial naive Bayes": lambda: Pipeline([
            ("tfidf", TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)), ("nb", MultinomialNB(alpha=0.1))]),
    }

def thr(y, s):
    P, R, T = precision_recall_curve(y, s); F = 2 * P[:-1] * R[:-1] / np.maximum(P[:-1] + R[:-1], 1e-9)
    return float(T[int(np.argmax(F))])

def met(y, p, s=None):
    y = np.asarray(y); p = np.asarray(p)
    pr, rc, f1, _ = precision_recall_fscore_support(y, p, average="binary", zero_division=0)
    d = {"n": int(len(y)), "positives": int(y.sum()), "precision": round(float(pr), 4), "recall": round(float(rc), 4),
         "f1": round(float(f1), 4), "fpr": round(float(((p == 1) & (y == 0)).sum() / max(1, (y == 0).sum())), 4)}
    if s is not None:
        try: d["roc_auc"] = round(float(roc_auc_score(y, s)), 4)
        except ValueError: pass
    return d

def split(rows):
    X = np.array([t for t, _ in rows], dtype=object); y = np.array([l for _, l in rows])
    a, b, ya, yb = train_test_split(X, y, test_size=0.30, random_state=SEED, stratify=y)
    v, t, yv, yt = train_test_split(b, yb, test_size=0.5, random_state=SEED, stratify=yb)
    return (a, ya), (v, yv), (t, yt)

def task(name, rows, positive, negatives, cross=None):
    rows = [(t, l) for t, l in rows if l == positive or l in negatives]
    (Xa, la), (Xv, lv), (Xt, lt) = split(rows)
    ya, yv, yt = (la == positive).astype(int), (lv == positive).astype(int), (lt == positive).astype(int)
    res = {"task": name, "counts": dict(Counter(l for _, l in rows)), "train": int(len(ya)), "validation": int(len(yv)), "test": int(len(yt)), "models": {}}
    fitted = {}
    for mn, mk in models().items():
        m = mk().fit(Xa, ya); t = thr(yv, m.predict_proba(Xv)[:, 1]); s = m.predict_proba(Xt)[:, 1]
        res["models"][mn] = {"threshold": round(t, 4), "test": met(yt, (s >= t).astype(int), s)}
        if cross:
            for cn, (cx, cy) in cross.items():
                cs = m.predict_proba(cx)[:, 1]; res["models"][mn]["cross:" + cn] = met(cy, (cs >= t).astype(int), cs)
        fitted[mn] = (m, t); print(name, mn, res["models"][mn]["test"]["f1"], flush=True)
    return res, fitted, (Xt, yt)

def end_to_end(det, X, y, model=None, threshold=None, floor=0):
    """Score with the app's predict_message. Live DNS and Safe Browsing are disabled (DNS assumed)."""
    if model is not None: det.message_model = model; det.message_threshold = threshold; det.message_model_floor = floor
    flags, reasons_on = [], []
    for t in X:
        c, r, _, rs = det.predict_message(str(t)); flags.append(int(c in ("suspicious", "dangerous"))); reasons_on.append(rs)
    return met(y, flags), reasons_on

def main():
    t0 = time.time(); fetch()
    res = {"seed": SEED, "split": "stratified 70/15/15 after exact-duplicate removal", "datasets": {}}
    ms_file, ms_cols, mishra = parse(EXT / "mishra_soni_2022.zip")
    bb_file, bb_cols, bangla = parse(EXT / "bangalabarta_2025.zip")
    sms = sms_spam()
    for k, f, c, rows in (("mishra_soni_2022", ms_file, ms_cols, mishra), ("bangalabarta_2025", bb_file, bb_cols, bangla)):
        res["datasets"][k] = {"file": f, "columns": c, "after_dedup": dict(Counter(l for _, l in rows))}
    res["datasets"]["sms_spam_collection"] = {"after_dedup": dict(Counter(l for _, l in sms))}
    (OUT / "text_datasets_parsed.json").write_text(json.dumps(res["datasets"], indent=1))

    # cross-dataset sets
    norm = lambda t: " ".join(t.lower().split())
    in_sms = {norm(t) for t, _ in sms}
    res["overlap_mishra_in_sms_collection"] = dict(Counter(l for t, l in mishra if norm(t) in in_sms))
    novel = [(t, l) for t, l in mishra if norm(t) not in in_sms and l in ("smishing", "ham")]
    mx = np.array([t for t, l in novel], dtype=object)
    my = np.array([int(l == "smishing") for t, l in novel])
    bx = np.array([t for t, l in bangla if l in ("smishing", "ham")], dtype=object)
    by = np.array([int(l == "smishing") for t, l in bangla if l in ("smishing", "ham")])
    # 1. current training source (spam vs ham) evaluated on phishing-specific and Bangla data
    r1, f1m, _ = task("SMS Spam Collection: spam vs ham", sms, "spam", ("ham",),
                      cross={"Mishra smishing vs ham (messages absent from SMS Spam Collection)": (mx, my), "BanglaBarta smishing vs normal": (bx, by)})
    # 2. phishing-specific English
    r2, f2m, (m_xt, m_yt) = task("Mishra & Soni: smishing vs ham+spam", mishra, "smishing", ("ham", "spam"),
                                 cross={"BanglaBarta smishing vs normal": (bx, by)})
    # 3. Bangla
    r3, f3m, (b_xt, b_yt) = task("BanglaBarta: smishing vs normal+promotional", bangla, "smishing", ("ham", "spam"))
    # 4. combined multilingual (English phishing + Bangla), evaluated per language on each test split
    comb = [(t, l) for t, l in mishra] + [(t, l) for t, l in bangla]
    r4, f4m, (c_xt, c_yt) = task("Combined English + Bangla: smishing vs rest", comb, "smishing", ("ham", "spam"))
    res["experiments"] = [r1, r2, r3, r4]

    # 5. end-to-end in the app's scoring on the held-out test splits
    M.domain_resolves = lambda host: True
    M.google_safe_browsing_check = lambda url: None
    det = M.DetectionModels()
    deployed_model = det.message_model
    key = "Word + character TF-IDF + logistic regression (app design)"
    mm, mt = f4m[key]
    e2e = {}
    eng = {norm(t) for t, _ in mishra}
    is_en = np.array([norm(str(t)) in eng for t in c_xt])
    for nm, (X, y) in (("English (Mishra) part of combined test split", (c_xt[is_en], c_yt[is_en])),
                       ("Bangla (BanglaBarta) part of combined test split", (c_xt[~is_en], c_yt[~is_en]))):
        before, rs_b = end_to_end(det, X, y, deployed_model, 1.01, 0)
        after, rs_a = end_to_end(det, X, y, mm, mt, 45)
        model_only = met(y, (mm.predict_proba(X)[:, 1] >= mt).astype(int))
        e2e[nm] = {"deployed": before, "candidate_with_floor_45": after, "candidate_model_alone": model_only}
        # reason-level discriminative value (explanation audit for messages)
        audit = {}
        for rs, lab in zip(rs_a, y):
            for r in set(rs):
                a = audit.setdefault(r, [0, 0]); a[0 if lab else 1] += 1
        e2e[nm]["reason_audit_after"] = {r: {"on_smishing": a[0], "on_non_smishing": a[1],
                                             "precision": round(a[0] / max(1, sum(a)), 3)} for r, a in sorted(audit.items(), key=lambda x: -sum(x[1]))}
        print(nm, "before", before["recall"], before["fpr"], "after", after["recall"], after["fpr"], flush=True)
    res["end_to_end"] = e2e; res["candidate_threshold"] = round(mt, 4); res["candidate_model"] = key + " trained on combined English + Bangla training split"
    import joblib
    cand = HERE / "models" / "candidate_revision"; cand.mkdir(parents=True, exist_ok=True)
    joblib.dump(mm, cand / "message_model_combined.joblib")
    res["runtime_seconds"] = round(time.time() - t0, 1)
    (OUT / "text_experiments.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print("done", res["runtime_seconds"])

if __name__ == "__main__":
    main()
