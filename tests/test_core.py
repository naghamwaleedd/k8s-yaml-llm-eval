import json
import numpy as np
import pytest

from k8sllm import prompts, validate as V
from k8sllm.generate import generate
from k8sllm.retrieval import Retriever

GOOD = "apiVersion: v1\nkind: Pod\nmetadata:\n  name: p\nspec:\n  containers:\n  - name: c\n    image: nginx\n"


def test_extract_yaml_strips_fences_and_prose():
    assert V.extract_yaml("```yaml\n" + GOOD + "```").strip() == GOOD.strip()
    assert V.extract_yaml("Here you go:\n```\n" + GOOD + "```\nHope it helps").strip() == GOOD.strip()
    assert V.extract_yaml("```yaml\n" + GOOD).strip() == GOOD.strip()   # unterminated fence
    assert V.extract_yaml(GOOD).strip() == GOOD.strip()


def test_validate_stages():
    assert V.validate("a: [unclosed").stage == "parse"
    assert V.validate("").stage == "parse"
    assert V.validate("kind: Pod\n").stage == "structure"
    assert V.validate("- just\n- a list\n").stage == "structure"
    assert V.validate(GOOD).ok


def test_strip_labels_removes_grader_annotations():
    ref = "name: x # *\nimage: y\ncpu: 100m # *"
    assert prompts.strip_labels(ref) == "name: x\nimage: y\ncpu: 100m"


class FakeBedrock:
    """Returns scripted replies and records the conversation, to test the repair loop offline."""
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def converse(self, model_id, messages, max_tokens=0, temperature=0, system=None):
        self.calls.append([m["content"] for m in messages])
        return {"text": self.replies.pop(0), "input_tokens": 10, "output_tokens": 5, "latency_s": 0.01}

    def embed(self, model_id, text, dims=512):
        v = np.zeros(4, dtype=np.float32)
        v[hash(text) % 4] = 1
        return v

GEN = {"max_tokens": 100, "temperature": 0}


def test_baseline_single_call():
    fb = FakeBedrock([GOOD])
    r = generate("q", config="baseline", model_id="m", bedrock=fb, gen_cfg=GEN)
    assert r.calls == 1 and r.validation_ok and r.repair_rounds == 0


def test_loop_repairs_then_stops():
    fb = FakeBedrock(["not: [valid", GOOD])
    r = generate("q", config="loop", model_id="m", bedrock=fb, gen_cfg=GEN)
    assert r.calls == 2 and r.repair_rounds == 1 and r.validation_ok
    assert "failed automatic validation" in fb.calls[1][-1]       # error feedback was sent back
    assert fb.calls[1][1] == "not: [valid"                          # previous answer kept in the conversation


def test_loop_respects_max_iterations_and_baseline_never_loops():
    fb = FakeBedrock(["bad: [x"] * 5)
    r = generate("q", config="loop", model_id="m", bedrock=fb, gen_cfg=GEN, max_iterations=2)
    assert r.calls == 3 and not r.validation_ok
    fb = FakeBedrock(["bad: [x"] * 5)
    assert generate("q", config="baseline", model_id="m", bedrock=fb, gen_cfg=GEN).calls == 1


def test_retriever_excludes_self_and_ranks_by_similarity():
    vecs = np.eye(4, dtype=np.float32)
    probs = [{"key": f"k{i}", "question": "q", "reference_code": "x"} for i in range(4)]
    ret = Retriever(vecs, probs, None, "m", 4)
    q = np.array([1, 0.1, 0, 0], dtype=np.float32)
    assert [p["key"] for p in ret.top_k_from_vector(q, 2)] == ["k0", "k1"]
    assert [p["key"] for p in ret.top_k_from_vector(q, 2, exclude_key="k0")] == ["k1", "k2"]


def test_rag_prompt_contains_examples_without_labels():
    ex = [{"question": "make pod", "reference_code": "name: a # *\nkind: Pod"}]
    p = prompts.rag_prompt("new question", ex)
    assert "EXAMPLE #1" in p and "name: a\n" in p and "# *" not in p and p.rstrip().endswith("new question")


def test_server_health_and_validate():
    from fastapi.testclient import TestClient
    from k8sllm import server
    with TestClient(server.app) as c:
        assert c.get("/health").json()["status"] == "ok"
        r = c.post("/validate", json={"yaml": GOOD}).json()
        assert r["ok"] is True
        bad = c.post("/validate", json={"yaml": "kind: Pod"}).json()
        assert bad["ok"] is False and bad["stage"] == "structure"
        assert c.post("/generate", json={"question": "x", "config": "nope"}).status_code == 400
