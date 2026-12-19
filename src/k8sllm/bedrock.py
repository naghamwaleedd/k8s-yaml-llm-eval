"""Amazon Bedrock access through the Converse API (chat) and InvokeModel (embeddings)."""
from __future__ import annotations

import json
import time

import boto3
import numpy as np
from botocore.config import Config


class Bedrock:
    def __init__(self, region: str):
        # Adaptive retries absorb throttling when many worker threads call the same model.
        cfg = Config(retries={"max_attempts": 10, "mode": "adaptive"}, read_timeout=120, connect_timeout=10)
        self.rt = boto3.client("bedrock-runtime", region_name=region, config=cfg)

    def converse(self, model_id: str, messages: list[dict], max_tokens: int = 2048,
                 temperature: float = 0.0, system: str | None = None) -> dict:
        """messages: [{"role": "user"|"assistant", "content": "text"}]. Returns text, token counts, latency."""
        body = {
            "modelId": model_id,
            "messages": [{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages],
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
        }
        if system:
            body["system"] = [{"text": system}]
        t0 = time.perf_counter()
        resp = self.rt.converse(**body)
        latency = time.perf_counter() - t0
        parts = resp["output"]["message"]["content"]
        text = "".join(p.get("text", "") for p in parts)
        usage = resp.get("usage", {})
        return {
            "text": text,
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
            "latency_s": latency,
            "stop_reason": resp.get("stopReason"),
        }

    def embed(self, model_id: str, text: str, dimensions: int = 512) -> np.ndarray:
        """Titan Text Embeddings V2; returns an L2-normalised float32 vector."""
        payload = {"inputText": text[:8000], "dimensions": dimensions, "normalize": True}
        resp = self.rt.invoke_model(modelId=model_id, body=json.dumps(payload),
                                    contentType="application/json", accept="application/json")
        vec = np.asarray(json.loads(resp["body"].read())["embedding"], dtype=np.float32)
        n = np.linalg.norm(vec)
        return vec / n if n else vec
