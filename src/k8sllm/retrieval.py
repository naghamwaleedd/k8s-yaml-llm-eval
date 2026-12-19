"""Retrieval of similar solved problems (embedding search over the TRAIN split only)."""
from __future__ import annotations

import io
import json

import numpy as np

from . import config as C
from . import s3io
from .bedrock import Bedrock

INDEX_NPZ = C.PROCESSED_PREFIX + "index/embeddings.npz"
INDEX_META = C.PROCESSED_PREFIX + "index/meta.json"


def build_index(cfg: dict, train_problems: list[dict], bedrock: Bedrock) -> None:
    from concurrent.futures import ThreadPoolExecutor

    model = cfg["embedding_model_id"]
    dims = cfg.get("embedding_dimensions", 512)
    with ThreadPoolExecutor(max_workers=8) as ex:
        vecs = list(ex.map(lambda p: bedrock.embed(model, p["question"], dims), train_problems))
    buf = io.BytesIO()
    np.savez_compressed(buf, vectors=np.stack(vecs))
    s3io.put_bytes(cfg, INDEX_NPZ, buf.getvalue())
    s3io.put_json(cfg, INDEX_META, {
        "embedding_model_id": model, "dimensions": dims,
        "keys": [p["key"] for p in train_problems],
    })


class Retriever:
    def __init__(self, vectors: np.ndarray, problems: list[dict], bedrock: Bedrock, model_id: str, dims: int):
        self.vectors = vectors
        self.problems = problems
        self.bedrock = bedrock
        self.model_id = model_id
        self.dims = dims

    @classmethod
    def from_s3(cls, cfg: dict, bedrock: Bedrock) -> "Retriever":
        meta = s3io.get_json(cfg, INDEX_META)
        vectors = np.load(io.BytesIO(s3io.get_bytes(cfg, INDEX_NPZ)))["vectors"]
        by_key = {p["key"]: p for p in s3io.get_jsonl(cfg, C.PROCESSED_PREFIX + "problems.jsonl")}
        problems = [by_key[k] for k in meta["keys"]]
        return cls(vectors, problems, bedrock, meta["embedding_model_id"], meta["dimensions"])

    def top_k(self, question: str, k: int, exclude_key: str | None = None) -> list[dict]:
        q = self.bedrock.embed(self.model_id, question, self.dims)
        return self.top_k_from_vector(q, k, exclude_key)

    def top_k_from_vector(self, q: np.ndarray, k: int, exclude_key: str | None = None) -> list[dict]:
        sims = self.vectors @ q            # vectors are unit length -> cosine similarity
        out = []
        for idx in np.argsort(-sims):
            p = self.problems[int(idx)]
            if exclude_key is not None and p["key"] == exclude_key:
                continue
            out.append(p)
            if len(out) == k:
                break
        return out
