"""Configuration loading and shared helpers."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config" / "experiment.yaml"

# Where the runner keeps working data on its EBS volume.
WORK_DIR = Path(os.environ.get("K8SLLM_WORK_DIR", "/opt/k8sllm-work"))


def load(path: str | os.PathLike | None = None) -> dict:
    path = Path(path or os.environ.get("K8SLLM_CONFIG", DEFAULT_CONFIG))
    with open(path) as f:
        cfg = yaml.safe_load(f)
    cfg["bucket"] = os.environ.get("K8SLLM_BUCKET") or cfg.get("bucket")
    cfg["region"] = (
        os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION")
        or cfg.get("region", "eu-north-1")
    )
    return cfg


def require_bucket(cfg: dict) -> str:
    if not cfg.get("bucket"):
        raise SystemExit("S3 bucket not set. Export K8SLLM_BUCKET=<bucket name> (see README).")
    return cfg["bucket"]


def model_by_name(cfg: dict, name: str) -> dict:
    for m in cfg["models"]:
        if m["name"] == name:
            return m
    raise KeyError(f"unknown model {name!r}; configured: {[m['name'] for m in cfg['models']]}")


# S3 layout (see README):
#   raw/        original CloudEval-YAML archive, untouched
#   processed/  problems.jsonl, split.json, index/ (embeddings of the train split)
#   results/    calibration.json, runs/*.jsonl, summaries/*.json, report/
#   code/       deployment tarball used by EC2 user data
RAW_PREFIX = "raw/"
PROCESSED_PREFIX = "processed/"
RESULTS_PREFIX = "results/"
