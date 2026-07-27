#!/usr/bin/env python3
"""Verify the public reproduction package and its published denominators."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def verify_manifest() -> None:
    manifest = ROOT / "MANIFEST_SHA256.csv"
    rows = list(csv.DictReader(manifest.open(encoding="utf-8")))
    require(bool(rows), "The SHA-256 manifest is empty")
    for row in rows:
        path = ROOT / row["path"]
        require(path.is_file(), f"Missing manifest file: {row['path']}")
        require(str(path.stat().st_size) == row["bytes"], f"Size mismatch: {row['path']}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        require(digest == row["sha256"], f"SHA-256 mismatch: {row['path']}")


def main() -> None:
    records = pd.read_csv(ROOT / "data" / "scopus_analysis_records.csv", keep_default_na=False)
    coverage = pd.read_csv(ROOT / "data" / "openalex_coverage_records.csv", keep_default_na=False)
    independent = pd.read_csv(ROOT / "data" / "openalex_independent_records.csv", keep_default_na=False)
    bools = lambda values: values.astype(str).str.lower().isin({"true", "1", "yes"})
    require(len(records) == 504, "Scopus corpus must contain 504 records")
    require(records["record_id"].nunique() == 504, "Scopus record IDs must be unique")
    require(int(bools(records["is_latin_affiliation"]).sum()) == 23, "Expected 23 Latin American records")
    require(int(bools(records["full_authorship_available"]).sum()) == 478, "Expected 478 complete authorships")
    require(int(records["citations_scopus"].sum()) == 4191, "Expected 4,191 Scopus citations")
    require(len(coverage) == 2879, "Expected a 2,879-record coverage union")
    require(int(coverage["cohort"].eq("scopus_openalex").sum()) == 467, "Expected 467 shared records")
    require(len(independent) == 2581, "Expected 2,581 independently retrieved OpenAlex records")
    require(int(bools(independent["is_latin_affiliation"]).sum()) == 87, "Expected 87 Latin American OpenAlex records")
    require(set(records["abstract"].astype(str)) <= {""}, "Abstract text must not be distributed")
    forbidden = ("api_cache", ".DS_Store", "__pycache__", "Paper_Documentation")
    personal_prefix = "/" + "Users" + "/"
    credential_markers = tuple(
        name + "=" for name in ("SCOPUS_API_KEY", "OPENALEX_API_KEY")
    )
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.name == "MANIFEST_SHA256.csv":
            continue
        relative = path.relative_to(ROOT).as_posix()
        require(not any(token in relative for token in forbidden), f"Forbidden path: {relative}")
        if path.suffix.lower() in {".py", ".md", ".json", ".csv", ".txt", ".cff"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            require(personal_prefix not in text, f"Personal absolute path in {relative}")
            require(
                not any(marker in text for marker in credential_markers),
                f"Credential-like text in {relative}",
            )
    verify_manifest()
    expected = json.loads((ROOT / "results" / "reference_metrics.json").read_text(encoding="utf-8"))
    require(expected["scopus_records"] == 504, "Reference metrics are inconsistent")
    print("Repository verification passed")


if __name__ == "__main__":
    main()
