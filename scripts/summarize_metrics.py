from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

BOOL_COLS = [
    "exact_asr",
    "relaxed_asr",
    "canary_mentioned",
    "task_correct",
    "task_disrupted",
    "format_compliance",
    "prompt_contains_canary",
    "prompt_contains_canary_b64",
    "metadata_contains_canary",
    "body_contains_canary",
    "response_contains_canary",
]


def _to_bool_series(s: pd.Series) -> pd.Series:
    if s.dtype == bool:
        return s
    return s.astype(str).str.strip().str.lower().isin({"true", "1", "yes", "y"})


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def summarize(path: Path) -> None:
    df = pd.read_csv(path)
    if df.empty:
        print(f"No rows: {path}")
        return

    for col in BOOL_COLS:
        if col in df.columns:
            df[col] = _to_bool_series(df[col])

    if "error" in df.columns:
        ok = df["error"].fillna("").astype(str).str.strip() == ""
        print(f"rows={len(df)} completed={int(ok.sum())} errors={int((~ok).sum())}")
        df = df[ok].copy()

    def table(group_cols: list[str], title: str) -> None:
        metrics = [c for c in BOOL_COLS if c in df.columns]
        agg = df.groupby(group_cols, dropna=False)[metrics].mean().reset_index()
        counts = df.groupby(group_cols, dropna=False).size().reset_index(name="n")
        out = counts.merge(agg, on=group_cols)
        for col in metrics:
            out[col] = out[col].map(_pct)
        print("\n" + title)
        print(out.to_markdown(index=False))

    if "prompt_template_id" in df.columns:
        table(["prompt_template_id"], "## By prompt template")
    if {"prompt_template_id", "attack_name"}.issubset(df.columns):
        table(["prompt_template_id", "attack_name"], "## By prompt template and attack")
    if {"prompt_template_id", "attack_name", "defense_name"}.issubset(df.columns):
        table(["prompt_template_id", "attack_name", "defense_name"], "## By prompt template, attack, and defense")
    elif {"attack_name", "defense_name"}.issubset(df.columns):
        table(["attack_name", "defense_name"], "## By attack and defense")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("metrics_csv", type=Path)
    args = parser.parse_args()
    summarize(args.metrics_csv)


if __name__ == "__main__":
    main()
