"""Experiment CLI. Run on the EC2 runner instance:

    python -m k8sllm.runner prepare     # unzip dataset from S3 raw/, write processed/ + split
    python -m k8sllm.runner index       # embed the TRAIN problems (Titan V2) for retrieval
    python -m k8sllm.runner calibrate   # reference solutions must pass the unit tests (oracle check)
    python -m k8sllm.runner run         # models x configs x repeats on the test problems
    python -m k8sllm.runner report      # tables + figures, uploaded to s3://.../results/report/
"""
from __future__ import annotations

import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config as C
from . import dataset, retrieval, s3io
from .bedrock import Bedrock
from .generate import CONFIGS, generate
from .metrics import ClusterPool, kv_wildcard
from .validate import validate


def _problems(cfg) -> tuple[dict, dict]:
    probs = {p["key"]: p for p in s3io.get_jsonl(cfg, C.PROCESSED_PREFIX + "problems.jsonl")}
    split = s3io.get_json(cfg, C.PROCESSED_PREFIX + "split.json")
    return probs, split


def cmd_prepare(cfg, args):
    print(json.dumps(dataset.prepare(cfg), indent=2))


def cmd_index(cfg, args):
    probs, split = _problems(cfg)
    train = [probs[k] for k in split["train"]]
    retrieval.build_index(cfg, train, Bedrock(cfg["region"]))
    print(f"indexed {len(train)} train problems -> s3://{cfg['bucket']}/{retrieval.INDEX_NPZ}")


def _pool(cfg) -> ClusterPool:
    ev = cfg["evaluation"]
    pool = ClusterPool(ev["clusters"], ev["unit_test_timeout_s"])
    pool.ensure()
    return pool


def cmd_calibrate(cfg, args):
    """Keep only test problems whose own reference YAML passes the unit test in OUR harness."""
    probs, split = _problems(cfg)
    pool = _pool(cfg)
    keys = split["test"]
    results = {}
    with ThreadPoolExecutor(max_workers=cfg["evaluation"]["clusters"]) as ex:
        futs = {ex.submit(pool.run_unit_test, probs[k], probs[k]["reference_code"]): k for k in keys}
        for n, f in enumerate(as_completed(futs), 1):
            k = futs[f]
            ok, out = f.result()
            results[k] = {"reference_passes": ok, "tail": "" if ok else out[-500:]}
            print(f"[{n}/{len(keys)}] {k}: {'PASS' if ok else 'FAIL'}", flush=True)
    valid = sorted(k for k, v in results.items() if v["reference_passes"])
    out = {"checked": len(keys), "oracle_valid": len(valid), "valid_keys": valid, "details": results}
    s3io.put_json(cfg, C.RESULTS_PREFIX + "calibration.json", out)
    print(f"{len(valid)}/{len(keys)} test problems have a reference that passes its unit test")


def _select_test_keys(cfg) -> list[str]:
    cal = s3io.get_json(cfg, C.RESULTS_PREFIX + "calibration.json")
    keys = list(cal["valid_keys"])
    cap = cfg["dataset"].get("max_test_problems")
    if cap and len(keys) > cap:
        random.Random(cfg["dataset"]["split_seed"]).shuffle(keys)  # fixed seed -> same subset every run
        keys = sorted(keys[:cap])
    return keys


def _cost(cfg, model_name, in_tok, out_tok):
    price = (cfg.get("pricing_usd_per_1k_tokens") or {}).get(model_name) or {}
    if price.get("input") is None or price.get("output") is None:
        return None
    return in_tok / 1000 * price["input"] + out_tok / 1000 * price["output"]


def _run_name(model, config, rep):
    return f"{model}__{config}__r{rep}"


def cmd_run(cfg, args):
    probs, _ = _problems(cfg)
    keys = _select_test_keys(cfg)
    if args.limit:
        keys = keys[: args.limit]
    models = [m for m in cfg["models"] if not args.models or m["name"] in args.models]
    configs = args.configs or cfg["configs"]
    bedrock = Bedrock(cfg["region"])
    retriever = retrieval.Retriever.from_s3(cfg, bedrock) if any(c in ("rag", "rag_loop") for c in configs) else None
    pool = _pool(cfg)
    gen_cfg = cfg["generation"]
    print(f"{len(keys)} test problems, models={[m['name'] for m in models]}, configs={configs}")

    def one(key, model, config):
        p = probs[key]
        g = generate(p["question"], config=config, model_id=model["model_id"], bedrock=bedrock, gen_cfg=gen_cfg,
                     retriever=retriever, rag_k=cfg["rag"]["k"], max_iterations=cfg["loop"]["max_iterations"],
                     exclude_key=key)
        v = validate(g.yaml)
        passed, out = pool.run_unit_test(p, g.yaml)
        return {
            "key": key, "kind": p["kind"], "model": model["name"], "config": config,
            "unit_test_pass": passed, "kv_wildcard": kv_wildcard(g.yaml, p["reference_code"]),
            "yaml_valid": v.stage not in ("parse",), "schema_valid": v.ok,
            "calls": g.calls, "repair_rounds": g.repair_rounds,
            "input_tokens": g.input_tokens, "output_tokens": g.output_tokens,
            "gen_latency_s": g.latency_s,
            "cost_usd": _cost(cfg, model["name"], g.input_tokens, g.output_tokens),
            "retrieved": g.retrieved, "generated_yaml": g.yaml,
            "unit_test_tail": "" if passed else out[-600:],
        }

    for rep in range(1, cfg["evaluation"]["repeats"] + 1):
        for model in models:
            for config in configs:
                name = _run_name(model["name"], config, rep)
                s3_key = f"{C.RESULTS_PREFIX}runs/{name}.jsonl"
                if s3io.exists(cfg, s3_key) and not args.force and not args.limit:
                    print(f"skip {name} (already in S3)")
                    continue
                t0 = time.perf_counter()
                rows = []
                with ThreadPoolExecutor(max_workers=gen_cfg["workers"]) as ex:
                    futs = [ex.submit(one, k, model, config) for k in keys]
                    for n, f in enumerate(as_completed(futs), 1):
                        rows.append(f.result())
                        if n % 10 == 0:
                            print(f"  {name}: {n}/{len(keys)}", flush=True)
                wall = time.perf_counter() - t0
                rows.sort(key=lambda r: r["key"])
                for r in rows:
                    r["repeat"], r["run_wall_s"] = rep, wall
                rate = sum(r["unit_test_pass"] for r in rows) / max(1, len(rows))
                print(f"{name}: unit-test pass {rate:.3f}  wall {wall:.0f}s", flush=True)
                if not args.limit:  # smoke tests (--limit) are never published as results
                    s3io.put_jsonl(cfg, s3_key, rows)


def cmd_report(cfg, args):
    from . import report
    report.build(cfg)


def main():
    ap = argparse.ArgumentParser(prog="k8sllm.runner")
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "index", "calibrate", "report"):
        sub.add_parser(name)
    r = sub.add_parser("run")
    r.add_argument("--models", nargs="*")
    r.add_argument("--configs", nargs="*", choices=CONFIGS)
    r.add_argument("--limit", type=int, help="smoke test on the first N problems; results are not saved to S3")
    r.add_argument("--force", action="store_true", help="re-run even if results exist in S3")
    args = ap.parse_args()
    cfg = C.load(args.config)
    C.require_bucket(cfg)
    {"prepare": cmd_prepare, "index": cmd_index, "calibrate": cmd_calibrate,
     "run": cmd_run, "report": cmd_report}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
