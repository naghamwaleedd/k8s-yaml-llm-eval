"""Aggregate run files from S3 into the report tables and figures (Table III, Fig. 2)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from . import config as C
from . import s3io

ORDER = ["baseline", "rag", "loop", "rag_loop"]
LABEL = {"baseline": "Baseline (zero-shot)", "rag": "+ Retrieval", "loop": "+ Validation loop",
         "rag_loop": "Retrieval + loop"}


def load_runs(cfg: dict) -> pd.DataFrame:
    rows = []
    for key in s3io.list_keys(cfg, C.RESULTS_PREFIX + "runs/"):
        if key.endswith(".jsonl"):
            rows += s3io.get_jsonl(cfg, key)
    if not rows:
        raise SystemExit("No run files under results/runs/. Run `python -m k8sllm.runner run` first.")
    return pd.DataFrame(rows)


def summarise(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(total_tokens=df.input_tokens + df.output_tokens)
    g = df.groupby(["model", "config", "repeat"])
    per_run = g.agg(n=("key", "count"), unit_test=("unit_test_pass", "mean"), kv_wildcard=("kv_wildcard", "mean"),
                    schema_valid=("schema_valid", "mean"), yaml_valid=("yaml_valid", "mean"),
                    calls=("calls", "mean"), tokens=("total_tokens", "mean"), latency_s=("gen_latency_s", "mean"),
                    cost_usd=("cost_usd", "sum"), wall_s=("run_wall_s", "first")).reset_index()
    agg = per_run.groupby(["model", "config"]).agg(
        n=("n", "first"), runs=("repeat", "count"),
        unit_test=("unit_test", "mean"), unit_test_std=("unit_test", "std"),
        kv_wildcard=("kv_wildcard", "mean"), schema_valid=("schema_valid", "mean"), yaml_valid=("yaml_valid", "mean"),
        calls=("calls", "mean"), tokens=("tokens", "mean"), latency_s=("latency_s", "mean"),
        cost_usd=("cost_usd", "mean"), wall_s=("wall_s", "mean")).reset_index()
    agg["config"] = pd.Categorical(agg["config"], ORDER, ordered=True)
    return agg.sort_values(["model", "config"]).reset_index(drop=True)


def improvements(agg: pd.DataFrame) -> pd.DataFrame:
    out = []
    for model, grp in agg.groupby("model"):
        base = grp[grp.config == "baseline"]
        if base.empty:
            continue
        b = base.iloc[0]
        for _, r in grp.iterrows():
            if r.config == "baseline":
                continue
            out.append({
                "model": model, "config": str(r.config),
                "unit_test_abs_pp": 100 * (r.unit_test - b.unit_test),
                "kv_wildcard_abs_pp": 100 * (r.kv_wildcard - b.kv_wildcard),
                "latency_rel_pct": 100 * (r.latency_s / b.latency_s - 1) if b.latency_s else math.nan,
                "tokens_rel_pct": 100 * (r.tokens / b.tokens - 1) if b.tokens else math.nan,
            })
    return pd.DataFrame(out)


def paired_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Per-problem wins/losses vs the baseline (repeat 1): shows whether gains are broad or a few flips."""
    rows = []
    d = df[df.repeat == df.repeat.min()]
    for model, grp in d.groupby("model"):
        piv = grp.pivot_table(index="key", columns="config", values="unit_test_pass", aggfunc="first")
        if "baseline" not in piv:
            continue
        for c in piv.columns:
            if c == "baseline":
                continue
            both = piv[["baseline", c]].dropna()
            rows.append({"model": model, "config": c,
                         "fixed_by_method": int(((~both.baseline.astype(bool)) & both[c].astype(bool)).sum()),
                         "broken_by_method": int((both.baseline.astype(bool) & (~both[c].astype(bool))).sum())})
    return pd.DataFrame(rows)


def figures(agg: pd.DataFrame, outdir: Path) -> list[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    paths = []
    models = list(agg.model.unique())
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    width = 0.8 / len(models)
    for ax, (col, title) in zip(axes, [("unit_test", "Unit-test pass rate"), ("kv_wildcard", "Key-value wildcard score")]):
        for i, m in enumerate(models):
            sub = agg[agg.model == m].set_index("config").reindex(ORDER).dropna(subset=[col])
            xs = [ORDER.index(c) + i * width for c in sub.index]
            ax.bar(xs, sub[col], width=width, label=m)
        ax.set_xticks([j + width * (len(models) - 1) / 2 for j in range(len(ORDER))])
        ax.set_xticklabels([LABEL[c].replace(" (", "\n(").replace("+ ", "+\n") for c in ORDER], fontsize=7)
        ax.set_ylim(0, 1)
        ax.set_title(title, fontsize=9)
        ax.set_ylabel("score (0-1)", fontsize=8)
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    p = outdir / "fig_quality.png"
    fig.savefig(p, dpi=200)
    paths.append(p)

    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    for ax, (col, title, unit) in zip(axes, [("latency_s", "Mean generation latency", "seconds / problem"),
                                             ("calls", "Mean model calls", "calls / problem")]):
        for i, m in enumerate(models):
            sub = agg[agg.model == m].set_index("config").reindex(ORDER).dropna(subset=[col])
            xs = [ORDER.index(c) + i * width for c in sub.index]
            ax.bar(xs, sub[col], width=width, label=m)
        ax.set_xticks([j + width * (len(models) - 1) / 2 for j in range(len(ORDER))])
        ax.set_xticklabels([LABEL[c].replace(" (", "\n(").replace("+ ", "+\n") for c in ORDER], fontsize=7)
        ax.set_title(title, fontsize=9)
        ax.set_ylabel(unit, fontsize=8)
    fig.tight_layout()
    p = outdir / "fig_cost_latency.png"
    fig.savefig(p, dpi=200)
    paths.append(p)
    return paths


def build(cfg: dict, outdir: Path | None = None) -> None:
    outdir = outdir or (C.WORK_DIR / "report")
    outdir.mkdir(parents=True, exist_ok=True)
    df = load_runs(cfg)
    agg = summarise(df)
    imp = improvements(agg)
    pairs = paired_counts(df)
    agg.to_csv(outdir / "summary.csv", index=False)
    imp.to_csv(outdir / "improvement_vs_baseline.csv", index=False)
    pairs.to_csv(outdir / "paired_vs_baseline.csv", index=False)
    (outdir / "summary.json").write_text(json.dumps(agg.astype({"config": str}).to_dict("records"), indent=2))
    figs = figures(agg, outdir)
    for p in [*outdir.glob("*.csv"), outdir / "summary.json", *figs]:
        s3io.upload_file(cfg, p, f"{C.RESULTS_PREFIX}report/{p.name}")
    pd.set_option("display.width", 200)
    print(agg.to_string(index=False))
    print("\nImprovement vs baseline:\n", imp.to_string(index=False))
    print("\nPaired per-problem changes:\n", pairs.to_string(index=False))
    print(f"\nUploaded to s3://{cfg['bucket']}/{C.RESULTS_PREFIX}report/")
