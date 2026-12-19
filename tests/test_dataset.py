"""Runs against the real CloudEval-YAML archive when CLOUDEVAL_ZIP and CLOUDEVAL_ZIP_PASSWORD are set."""
import os
from pathlib import Path

import pytest

from k8sllm import dataset
from k8sllm.metrics import kv_wildcard

ZIP, PW = os.environ.get("CLOUDEVAL_ZIP"), os.environ.get("CLOUDEVAL_ZIP_PASSWORD")
pytestmark = pytest.mark.skipif(not (ZIP and PW), reason="dataset archive not provided")


def test_load_and_split_no_leakage():
    probs, stats = dataset.load_problems(Path(ZIP), PW, "Kubernetes", "original")
    assert stats["kept"] > 200
    assert all(p["question"] and p["reference_code"] and p["unit_test"] for p in probs)
    split = dataset.stratified_split(probs, 0.3, 489)
    assert not set(split["train"]) & set(split["test"])
    assert set(split["train"]) | set(split["test"]) == {p["key"] for p in probs}
    assert split == dataset.stratified_split(probs, 0.3, 489)            # deterministic
    kinds_test = {k.split("_")[1] for k in split["test"]}
    kinds_all = {p["kind"] for p in probs}
    assert len(kinds_test) >= 0.8 * len(kinds_all)                          # stratified


def test_reference_scores_one_against_itself():
    probs, _ = dataset.load_problems(Path(ZIP), PW, "Kubernetes", "original")
    os.environ.setdefault("CLOUDEVAL_DIR", os.environ.get("CLOUDEVAL_DIR", "/home/claude/ref/CloudEval-YAML"))
    import importlib, k8sllm.metrics as m
    importlib.reload(m)
    scores = [m.kv_wildcard(p["reference_code"], p["reference_code"]) for p in probs[:40]]
    assert sum(s == 1.0 for s in scores) >= 0.9 * len(scores)
    assert m.kv_wildcard("garbage: [", probs[0]["reference_code"]) == 0.0
