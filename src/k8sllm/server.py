"""Web tier: a small HTTP API around the same generation/validation code used in the experiments.

    GET  /health     liveness (ALB target-group health check)
    POST /validate   {"yaml": "..."}                                -> schema validation result (no Bedrock cost)
    POST /generate   {"question": "...", "config": "rag_loop", "model": "nova-lite"}  -> generated YAML

Runs on the Auto Scaling group behind the Application Load Balancer. Application logs go to
/var/log/k8sllm/app.log (shipped to CloudWatch Logs); latency and repair-round metrics go to CloudWatch.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import time
from contextlib import asynccontextmanager

import boto3
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from . import config as C
from .bedrock import Bedrock
from .generate import CONFIGS, generate
from .retrieval import Retriever
from .validate import extract_yaml, validate

LOG_PATH = os.environ.get("K8SLLM_LOG", "/var/log/k8sllm/app.log")
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
logging.basicConfig(filename=LOG_PATH, level=logging.INFO, format="%(message)s")
log = logging.getLogger("k8sllm")
HOST = socket.gethostname()
state: dict = {}


def _emit(event: str, **fields):
    log.info(json.dumps({"ts": time.time(), "host": HOST, "event": event, **fields}))


def _metric(name: str, value: float, unit: str):
    try:
        state["cw"].put_metric_data(Namespace="K8sLLM", MetricData=[{
            "MetricName": name, "Value": value, "Unit": unit}])
    except Exception as e:  # metrics must never break a request
        _emit("metric_error", error=str(e))


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = C.load()
    state["cfg"] = cfg
    state["cw"] = boto3.client("cloudwatch", region_name=cfg["region"])
    state["bedrock"] = Bedrock(cfg["region"])
    try:
        state["retriever"] = Retriever.from_s3(cfg, state["bedrock"])
        _emit("startup", retriever="loaded", train_problems=len(state["retriever"].problems))
    except Exception as e:
        state["retriever"] = None
        _emit("startup", retriever="unavailable", error=str(e))
    yield


app = FastAPI(title="K8s YAML generation service", lifespan=lifespan)


class ValidateReq(BaseModel):
    yaml: str


class GenerateReq(BaseModel):
    question: str
    config: str = "rag_loop"
    model: str | None = None


@app.get("/health")
def health():
    return {"status": "ok", "host": HOST}


@app.post("/validate")
def validate_endpoint(req: ValidateReq):
    t0 = time.perf_counter()
    v = validate(extract_yaml(req.yaml))
    dt = time.perf_counter() - t0
    _emit("validate", ok=v.ok, stage=v.stage, latency_s=dt)
    _metric("ValidateLatency", dt * 1000, "Milliseconds")
    return {"ok": v.ok, "stage": v.stage, "errors": v.errors, "host": HOST}


@app.post("/generate")
def generate_endpoint(req: GenerateReq):
    cfg = state["cfg"]
    if req.config not in CONFIGS:
        raise HTTPException(400, f"config must be one of {CONFIGS}")
    if req.config in ("rag", "rag_loop") and state["retriever"] is None:
        raise HTTPException(503, "retrieval index not available in S3 yet (run `runner index`)")
    model = C.model_by_name(cfg, req.model) if req.model else cfg["models"][0]
    res = generate(req.question, config=req.config, model_id=model["model_id"], bedrock=state["bedrock"],
                   gen_cfg=cfg["generation"], retriever=state["retriever"], rag_k=cfg["rag"]["k"],
                   max_iterations=cfg["loop"]["max_iterations"])
    _emit("generate", config=req.config, model=model["name"], calls=res.calls, repair_rounds=res.repair_rounds,
          valid=res.validation_ok, latency_s=res.latency_s, input_tokens=res.input_tokens,
          output_tokens=res.output_tokens)
    _metric("GenerateLatency", res.latency_s * 1000, "Milliseconds")
    _metric("RepairRounds", res.repair_rounds, "Count")
    return {"yaml": res.yaml, "valid": res.validation_ok, "repair_rounds": res.repair_rounds,
            "calls": res.calls, "model": model["name"], "host": HOST}
