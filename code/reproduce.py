#!/usr/bin/env python3
"""Reproduce the published tables, figures, and headline metrics offline."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


if os.environ.get("PYTHONHASHSEED") != "0":
    environment = os.environ.copy()
    environment["PYTHONHASHSEED"] = "0"
    os.execve(sys.executable, [sys.executable, *sys.argv], environment)

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("BIBLIO_OUTPUT_DIR", str(ROOT / "reproduced"))

from v2_common import V2_DATA_DIR, V2_FIGURES_DIR, V2_OUTPUT_DIR, V2_TABLES_DIR
from version2_results import generate_scopus_results


def as_bool(series: pd.Series) -> pd.Series:
    return series.astype(str).str.lower().isin({"true", "1", "yes"})


def source_bias_metrics() -> dict[str, object]:
    coverage = pd.read_csv(
        V2_DATA_DIR / "openalex_coverage_records.csv", keep_default_na=False
    )
    independent = pd.read_csv(
        V2_DATA_DIR / "openalex_independent_records.csv", keep_default_na=False
    )
    scopus = coverage[coverage["cohort"].isin(["scopus_openalex", "scopus_only"])]
    openalex = coverage[
        coverage["cohort"].isin(["scopus_openalex", "openalex_only"])
    ]
    oa_only = coverage[coverage["cohort"].eq("openalex_only")]

    def latin(frame: pd.DataFrame) -> int:
        return int(as_bool(frame["is_latin_affiliation"]).sum())

    def pct(numerator: int, denominator: int) -> float:
        return numerator / denominator * 100 if denominator else 0.0

    shared = int(coverage["cohort"].eq("scopus_openalex").sum())
    union = len(coverage)
    independent_shared = int(as_bool(independent["in_scopus_corpus"]).sum())
    result = {
        "scopus_total": len(scopus),
        "scopus_latin": latin(scopus),
        "scopus_latin_pct": pct(latin(scopus), len(scopus)),
        "openalex_total": len(openalex),
        "openalex_latin": latin(openalex),
        "openalex_latin_pct": pct(latin(openalex), len(openalex)),
        "openalex_independent_total": len(independent),
        "openalex_independent_shared": independent_shared,
        "openalex_independent_only": len(independent) - independent_shared,
        "openalex_independent_latin": latin(independent),
        "openalex_independent_latin_pct": pct(latin(independent), len(independent)),
        "scopus_openalex": shared,
        "scopus_only": int(coverage["cohort"].eq("scopus_only").sum()),
        "openalex_only": len(oa_only),
        "union": union,
        "openalex_covers_scopus_pct": pct(shared, len(scopus)),
        "scopus_covers_openalex_pct": pct(shared, len(openalex)),
        "jaccard_pct": pct(shared, union),
        "scopus_article_pct": pct(int(scopus["document_type"].eq("Article").sum()), len(scopus)),
        "scopus_conference_pct": pct(
            int(scopus["document_type"].eq("Conference Paper").sum()), len(scopus)
        ),
        "oa_only_article_pct": pct(int(oa_only["document_type"].eq("Article").sum()), len(oa_only)),
        "oa_only_conference_pct": pct(
            int(oa_only["document_type"].eq("Conference Paper").sum()), len(oa_only)
        ),
    }
    (V2_OUTPUT_DIR / "source_bias_metrics_reproduced.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


def main() -> None:
    for directory in (V2_OUTPUT_DIR, V2_TABLES_DIR, V2_FIGURES_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    records = pd.read_csv(
        V2_DATA_DIR / "scopus_analysis_records.csv", keep_default_na=False,
        low_memory=False,
    )
    scopus = generate_scopus_results(records, frozen_validation=True)
    bias = source_bias_metrics()
    summary = {
        "cutoff_date": "2026-07-22",
        "primary_database": "Scopus",
        "scopus": scopus,
        "source_bias": bias,
    }
    (V2_OUTPUT_DIR / "reproduction_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "scopus_records": scopus["citation_full_records"],
        "scopus_latin_records": bias["scopus_latin"],
        "openalex_independent_records": bias["openalex_independent_total"],
        "output": str(Path(V2_OUTPUT_DIR).resolve()),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
