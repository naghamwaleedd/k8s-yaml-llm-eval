"""End-to-end run of calibrate -> run -> report with in-memory S3 and fake Bedrock/clusters."""
import json
from types import SimpleNamespace

import numpy as np

from k8sllm import config as C, runner, s3io, report, retrieval
from k8sllm import metrics as M

GOOD = "apiVersion: v1\nkind: Pod\nmetadata:\n  name: p\nspec:\n  containers:\n  - name: c\n    image: nginx\n"


class FakeS3:
    def __init__(self): self.d = {}


def test_pipeline(monkeypatch, tmp_path):
    store = {}
    monkeypatch.setattr(s3io, "put_bytes", lambda cfg, k, b: store.__setitem__(k, b))
    monkeypatch.setattr(s3io, "get_bytes", lambda cfg, k: store[k])
    monkeypatch.setattr(s3io, "exists", lambda cfg, k: k in store)
    monkeypatch.setattr(s3io, "list_keys", lambda cfg, p: [k for k in store if k.startswith(p)])
    monkeypatch.setattr(s3io, "upload_file", lambda cfg, src, k: store.__setitem__(k, src.read_bytes()))
    monkeypatch.setattr(C, "WORK_DIR", tmp_path)

    cfg = C.load()
    cfg["bucket"] = "b"
    cfg["models"] = [{"name": "m1", "model_id": "x"}]
    cfg["dataset"]["max_test_problems"] = None
    probs = [{"key": f"Kubernetes_pod_q{i}", "kind": "pod", "question": f"make pod {i}", "reference_code": GOOD,
              "unit_test": "echo", "context_files": {}} for i in range(6)]
    s3io.put_jsonl(cfg, C.PROCESSED_PREFIX + "problems.jsonl", probs)
    s3io.put_json(cfg, C.PROCESSED_PREFIX + "split.json", {"train": [p["key"] for p in probs[:3]],
                                                            "test": [p["key"] for p in probs[3:]]})

    class FakePool:
        def __init__(self, *a, **k): pass
        def ensure(self): pass
        def run_unit_test(self, problem, y): return ("kind: Pod" in y and "nginx" in y, "out")

    class FakeBedrock:
        def __init__(self, region): pass
        def converse(self, model_id, messages, **kw):
            text = GOOD if len(messages) > 1 or "similar" in messages[0]["content"] else "bad: [x"
            return {"text": text, "input_tokens": 10, "output_tokens": 5, "latency_s": 0.01}
        def embed(self, model_id, text, dims=512):
            v = np.random.default_rng(abs(hash(text)) % 2**32).normal(size=8).astype(np.float32)
            return v / np.linalg.norm(v)

    monkeypatch.setattr(runner, "ClusterPool", FakePool)
    monkeypatch.setattr(runner, "Bedrock", FakeBedrock)
    monkeypatch.setattr(retrieval, "Bedrock", FakeBedrock)
    monkeypatch.setattr(runner, "kv_wildcard", lambda g, r: 1.0 if g.strip() == r.strip() else 0.5)

    runner.cmd_index(cfg, None)
    runner.cmd_calibrate(cfg, None)
    assert s3io.get_json(cfg, "results/calibration.json")["oracle_valid"] == 3
    runner.cmd_run(cfg, SimpleNamespace(models=None, configs=None, limit=None, force=False))
    assert len([k for k in store if k.startswith("results/runs/")]) == 4
    rows = s3io.get_jsonl(cfg, "results/runs/m1__baseline__r1.jsonl")
    assert len(rows) == 3 and not rows[0]["unit_test_pass"]          # baseline gives bad YAML in the fake
    rows = s3io.get_jsonl(cfg, "results/runs/m1__rag_loop__r1.jsonl")
    assert all(r["unit_test_pass"] for r in rows) and all(len(r["retrieved"]) == 3 for r in rows)
    assert all(r["key"] not in r["retrieved"] for r in rows)         # no self-retrieval / test leakage
    report.build(cfg, tmp_path / "rep")
    assert (tmp_path / "rep" / "fig_quality.png").exists()
    summary = json.loads((tmp_path / "rep" / "summary.json").read_text())
    assert {s["config"] for s in summary} == {"baseline", "rag", "loop", "rag_loop"}
    # re-running skips finished runs
    runner.cmd_run(cfg, SimpleNamespace(models=None, configs=None, limit=None, force=False))
