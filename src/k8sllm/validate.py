"""Cheap, oracle-free validation: YAML parsing plus Kubernetes schema validation with kubeconform.

This is what the repair loop uses as feedback. It must never look at the benchmark's unit tests or
reference YAML, otherwise the loop would leak the answer.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field

import yaml

_FENCE = re.compile(r"```(?:ya?ml)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_yaml(text: str) -> str:
    """Models sometimes wrap the answer in Markdown fences or add a sentence before it."""
    m = _FENCE.search(text)
    if m:
        return m.group(1).strip() + "\n"
    stripped = text.strip()
    if stripped.startswith("```"):  # unterminated fence
        stripped = re.sub(r"^```(?:ya?ml)?\s*\n?", "", stripped, flags=re.IGNORECASE)
    return stripped + "\n"


@dataclass
class Validation:
    ok: bool
    stage: str                      # "parse" | "structure" | "schema" | "ok"
    errors: list[str] = field(default_factory=list)


def _parse(text: str):
    try:
        docs = [d for d in yaml.safe_load_all(text) if d is not None]
    except yaml.YAMLError as e:
        return None, [f"YAML syntax error: {str(e).splitlines()[0] if str(e) else 'invalid YAML'}"]
    if not docs:
        return None, ["The output contains no YAML document."]
    return docs, []


def _structure(docs) -> list[str]:
    errs = []
    for i, d in enumerate(docs):
        if not isinstance(d, dict):
            errs.append(f"Document {i + 1} is not a mapping.")
            continue
        for key in ("apiVersion", "kind", "metadata"):
            if key not in d:
                errs.append(f"Document {i + 1} is missing required field '{key}'.")
    return errs


def _kubeconform(text: str, cache_dir: str = "/var/cache/kubeconform") -> list[str] | None:
    """Returns a list of error strings, [] if valid, or None if kubeconform is not installed."""
    exe = shutil.which("kubeconform")
    if not exe:
        return None
    cmd = [exe, "-strict", "-ignore-missing-schemas", "-summary", "-output", "json", "-cache", cache_dir, "-"]
    try:
        proc = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return ["kubeconform timed out"]
    try:
        report = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return [f"kubeconform failed: {(proc.stderr or proc.stdout).strip()[:300]}"]
    errs = []
    for r in report.get("resources", []):
        if r.get("status") in ("statusInvalid", "statusError"):
            who = f"{r.get('kind', '?')}/{r.get('name', '?')}"
            errs.append(f"{who}: {r.get('msg', 'schema validation failed')}")
    return errs


def validate(text: str) -> Validation:
    docs, errs = _parse(text)
    if errs:
        return Validation(False, "parse", errs)
    errs = _structure(docs)
    if errs:
        return Validation(False, "structure", errs)
    schema_errs = _kubeconform(text)
    if schema_errs:
        return Validation(False, "schema", schema_errs)
    return Validation(True, "ok" if schema_errs is not None else "structure")
