"""Dataset preparation: CloudEval-YAML archive -> problems.jsonl + train/test split (stored in S3).

CloudEval-YAML (Xu et al., MIT licence) ships as a password-protected data.zip. Its authors ask that the
unzipped files are NOT published online (to avoid training-data contamination), so we keep both the archive
and the processed files in a private S3 bucket and never commit them to the repository.
"""
from __future__ import annotations

import os
import random
import zipfile
from collections import defaultdict
from pathlib import Path

from . import config as C
from . import s3io

CRITICAL = {
    "question.txt": "question",
    "labeled_code.yaml": "reference_code",
    "unit_test.sh": "unit_test",
}


def load_problems(zip_path: Path, password: str, library: str, question_type: str) -> tuple[list[dict], dict]:
    """Read problems for one library. Returns (problems, stats) where stats feeds Table I of the report."""
    qfile = {"original": "question.txt", "simplified": "question_simplified.txt",
             "translated": "question_translated.txt"}[question_type]
    stats = defaultdict(int)
    problems: dict[str, dict] = {}
    with zipfile.ZipFile(zip_path) as z:
        z.setpassword(password.encode())
        for name in z.namelist():
            if name.endswith("/"):
                continue
            parts = name.split("/")
            # data/<library>/<kind>/<qN>/<file>
            if len(parts) < 5 or parts[0] != "data" or parts[1] != library or not parts[3].startswith("q"):
                continue
            kind, q, rel = parts[2], parts[3], "/".join(parts[4:])
            key = f"{library}_{kind}_{q}"
            p = problems.setdefault(key, {"key": key, "library": library, "kind": kind, "context_files": {}})
            content = z.read(name).decode("utf-8", errors="replace")
            if rel == qfile:
                p["question"] = content
            elif rel == "labeled_code.yaml":
                p["reference_code"] = content
            elif rel == "unit_test.sh":
                p["unit_test"] = content
            elif rel in ("question.txt", "question_simplified.txt", "question_translated.txt",
                         "question_simplified_translated.txt"):
                continue  # other phrasings of the same problem: ignored to avoid train/test leakage
            else:
                p["context_files"][rel] = content

    stats["raw_problems"] = len(problems)
    clean, seen_questions = [], set()
    for p in problems.values():
        if not all(p.get(k) for k in ("question", "reference_code", "unit_test")):
            stats["dropped_incomplete"] += 1
            continue
        qn = " ".join(p["question"].split())
        if qn in seen_questions:
            stats["dropped_duplicate_question"] += 1
            continue
        seen_questions.add(qn)
        clean.append(p)
    clean.sort(key=lambda p: p["key"])
    stats["kept"] = len(clean)
    stats["kinds"] = len({p["kind"] for p in clean})
    return clean, dict(stats)


def stratified_split(problems: list[dict], test_fraction: float, seed: int) -> dict:
    """Split within each resource kind so train and test cover the same kinds."""
    rng = random.Random(seed)
    by_kind = defaultdict(list)
    for p in problems:
        by_kind[p["kind"]].append(p["key"])
    train, test = [], []
    for kind in sorted(by_kind):
        keys = sorted(by_kind[kind])
        rng.shuffle(keys)
        n_test = max(1, round(len(keys) * test_fraction)) if len(keys) > 1 else 0
        test += keys[:n_test]
        train += keys[n_test:]
    return {"seed": seed, "test_fraction": test_fraction, "train": sorted(train), "test": sorted(test)}


def prepare(cfg: dict, zip_key: str | None = None) -> dict:
    password = os.environ.get("CLOUDEVAL_ZIP_PASSWORD")
    if not password:
        raise SystemExit("Set CLOUDEVAL_ZIP_PASSWORD (the password is in upstream CloudEval-YAML benchmark.py).")
    keys = [k for k in s3io.list_keys(cfg, C.RAW_PREFIX) if k.endswith(".zip")]
    zip_key = zip_key or (keys[0] if keys else None)
    if not zip_key:
        raise SystemExit(f"No .zip under s3://{cfg['bucket']}/{C.RAW_PREFIX}. Upload data.zip first (see README).")
    local = s3io.download_file(cfg, zip_key, C.WORK_DIR / "raw" / Path(zip_key).name)
    ds = cfg["dataset"]
    problems, stats = load_problems(local, password, ds["library"], ds["question_type"])
    split = stratified_split(problems, ds["test_fraction"], ds["split_seed"])
    s3io.put_jsonl(cfg, C.PROCESSED_PREFIX + "problems.jsonl", problems)
    s3io.put_json(cfg, C.PROCESSED_PREFIX + "split.json", split)
    kinds = sorted({p["kind"] for p in problems})
    summary = {**stats, "train": len(split["train"]), "test": len(split["test"]), "kind_list": kinds,
               "source_key": zip_key}
    s3io.put_json(cfg, C.PROCESSED_PREFIX + "dataset_summary.json", summary)
    return summary
