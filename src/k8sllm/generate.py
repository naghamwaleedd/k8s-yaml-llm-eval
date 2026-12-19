"""Generation strategies: baseline, retrieval (rag), validation-repair loop (loop), and both (rag_loop)."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

from . import prompts
from .bedrock import Bedrock
from .retrieval import Retriever
from .validate import Validation, extract_yaml, validate

CONFIGS = ("baseline", "rag", "loop", "rag_loop")


@dataclass
class GenResult:
    yaml: str
    raw: str
    calls: int
    input_tokens: int
    output_tokens: int
    latency_s: float                # wall time of the whole generate() call, retrieval included
    repair_rounds: int
    validation_ok: bool
    validation_stage: str
    validation_errors: list[str] = field(default_factory=list)
    retrieved: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def generate(question: str, *, config: str, model_id: str, bedrock: Bedrock, gen_cfg: dict,
             retriever: Retriever | None = None, rag_k: int = 3, max_iterations: int = 3,
             exclude_key: str | None = None) -> GenResult:
    if config not in CONFIGS:
        raise ValueError(f"unknown config {config!r}; choose from {CONFIGS}")
    use_rag = config in ("rag", "rag_loop")
    use_loop = config in ("loop", "rag_loop")
    if use_rag and retriever is None:
        raise ValueError("retriever required for rag configs")

    t0 = time.perf_counter()
    retrieved: list[dict] = []
    if use_rag:
        retrieved = retriever.top_k(question, rag_k, exclude_key=exclude_key)
        prompt = prompts.rag_prompt(question, retrieved)
    else:
        prompt = prompts.baseline_prompt(question)

    messages = [{"role": "user", "content": prompt}]
    calls = in_tok = out_tok = 0
    rounds = 0
    while True:
        r = bedrock.converse(model_id, messages, max_tokens=gen_cfg["max_tokens"],
                             temperature=gen_cfg["temperature"])
        calls += 1
        in_tok += r["input_tokens"]
        out_tok += r["output_tokens"]
        text = extract_yaml(r["text"])
        v: Validation = validate(text)
        if v.ok or not use_loop or rounds >= max_iterations:
            break
        rounds += 1
        messages += [{"role": "assistant", "content": r["text"]},
                     {"role": "user", "content": prompts.repair_prompt(v.errors)}]

    return GenResult(
        yaml=text, raw=r["text"], calls=calls, input_tokens=in_tok, output_tokens=out_tok,
        latency_s=time.perf_counter() - t0, repair_rounds=rounds,
        validation_ok=v.ok, validation_stage=v.stage, validation_errors=v.errors,
        retrieved=[p["key"] for p in retrieved],
    )
