#!/usr/bin/env python
"""Run the Version 2 synchronized Scopus/OpenAlex bibliometric pipeline."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import random
import re
import shutil
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

import pandas as pd

from v2_common import (
    APPLICATION_CODEBOOK,
    APPLICATION_PATTERNS,
    CACHE_DIR,
    CONFIG_PATH,
    G7_CODES,
    LATIN_AMERICA,
    METHOD_CODEBOOK,
    METHOD_PATTERNS,
    OECD_CODES,
    OPENALEX_WORKS_URL,
    ROOT,
    SCOPUS_ABSTRACT_URL,
    SCOPUS_SEARCH_URL,
    V2_DATA_DIR,
    V2_DIR,
    V2_FIGURES_DIR,
    V2_MANUSCRIPT_DIR,
    V2_OUTPUT_DIR,
    V2_TABLES_DIR,
    as_list,
    classify_codebook,
    country_code,
    dedupe_records,
    ensure_directories,
    http_json,
    latin_context,
    load_config,
    load_env_value,
    match_databases,
    normalize_doi,
    parse_authors_json,
    parse_openalex_work,
    parse_scopus_abstract,
    parse_scopus_search_entry,
    read_csv,
    screen_record,
    sha256_file,
    split_semicolon,
    stable_record_id,
    structured_country_codes,
    text,
    unique_join,
    write_csv,
    write_json,
)
from version2_results import generate_scopus_results


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read_xlsx_validation(path: Path) -> List[Dict[str, str]]:
    """Read the first XLSX worksheet containing a review_id header."""
    spreadsheet_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    relationships_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    ns = {"x": spreadsheet_ns, "r": relationships_ns, "p": package_rel_ns}

    def cell_column(reference: str) -> int:
        letters = re.match(r"[A-Z]+", reference.upper())
        if not letters:
            return 0
        value = 0
        for char in letters.group(0):
            value = value * 26 + ord(char) - ord("A") + 1
        return value - 1

    with zipfile.ZipFile(path) as archive:
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("x:si", ns):
                shared.append("".join(node.text or "" for node in item.iter("{%s}t" % spreadsheet_ns)))

        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels.findall("p:Relationship", ns)
        }
        for sheet in workbook.findall("x:sheets/x:sheet", ns):
            relationship_id = sheet.attrib.get("{%s}id" % relationships_ns, "")
            target = targets.get(relationship_id, "")
            if not target:
                continue
            sheet_path = target.lstrip("/")
            if not sheet_path.startswith("xl/"):
                sheet_path = "xl/" + sheet_path
            root = ET.fromstring(archive.read(sheet_path))
            matrix: List[List[str]] = []
            for row_node in root.findall("x:sheetData/x:row", ns):
                values: Dict[int, str] = {}
                for cell in row_node.findall("x:c", ns):
                    column = cell_column(cell.attrib.get("r", "A1"))
                    cell_type = cell.attrib.get("t", "")
                    value_node = cell.find("x:v", ns)
                    if cell_type == "inlineStr":
                        inline = cell.find("x:is", ns)
                        value = "" if inline is None else "".join(
                            node.text or "" for node in inline.iter("{%s}t" % spreadsheet_ns)
                        )
                    elif value_node is None:
                        value = ""
                    elif cell_type == "s":
                        index = int(value_node.text or 0)
                        value = shared[index] if index < len(shared) else ""
                    elif cell_type == "b":
                        value = "true" if value_node.text == "1" else "false"
                    else:
                        value = value_node.text or ""
                    values[column] = value
                if values:
                    width = max(values) + 1
                    matrix.append([values.get(index, "") for index in range(width)])
            if not matrix:
                continue
            headers = [text(value) for value in matrix[0]]
            if "review_id" not in headers:
                continue
            rows = []
            for values in matrix[1:]:
                padded = values + [""] * (len(headers) - len(values))
                row = {header: text(padded[index]) for index, header in enumerate(headers) if header}
                if any(row.values()):
                    rows.append(row)
            return rows
    raise RuntimeError("No XLSX worksheet with a review_id header: %s" % path)


def read_validation_input(path: Path) -> List[Dict[str, str]]:
    if path.suffix.lower() == ".xlsx":
        rows = read_xlsx_validation(path)
        for row in rows:
            value = text(row.get("review_date"))
            if re.fullmatch(r"\d+(?:\.0+)?", value):
                serial = int(float(value))
                if 20000 <= serial <= 80000:
                    row["review_date"] = (datetime(1899, 12, 30) + timedelta(days=serial)).date().isoformat()
        return rows
    return read_csv(path)


def cache_payload(namespace: str, key: str, payload: Dict[str, Any]) -> None:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)[:160]
    write_json(CACHE_DIR / namespace / (safe + ".json"), payload)


def scopus_page(api_key: str, query: str, start: int, count: int = 25) -> Dict[str, Any]:
    params = {
        "query": query,
        "start": str(start),
        "count": str(count),
        "view": "COMPLETE",
        "httpAccept": "application/json",
    }
    url = "%s?%s" % (SCOPUS_SEARCH_URL, urllib.parse.urlencode(params))
    try:
        payload = http_json(url, headers={"X-ELS-APIKey": api_key, "Accept": "application/json"})
        payload["_pipeline_search_view"] = "COMPLETE"
        return payload
    except RuntimeError as exc:
        if "HTTP 401" not in str(exc):
            raise
        params["view"] = "STANDARD"
        fallback_url = "%s?%s" % (SCOPUS_SEARCH_URL, urllib.parse.urlencode(params))
        payload = http_json(fallback_url, headers={"X-ELS-APIKey": api_key, "Accept": "application/json"})
        payload["_pipeline_search_view"] = "STANDARD_after_COMPLETE_401"
        return payload


def fetch_scopus_tier(api_key: str, name: str, query: str, retrieved_at: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    start = 0
    total = None
    page_size = 25
    search_views = set()
    while total is None or start < total:
        payload = scopus_page(api_key, query, start=start, count=page_size)
        search_views.add(text(payload.get("_pipeline_search_view")) or "unknown")
        cache_payload("scopus_search/%s" % name, "%06d" % start, payload)
        search_results = payload.get("search-results", {})
        if total is None:
            total = int(search_results.get("opensearch:totalResults", 0))
        entries = [entry for entry in as_list(search_results.get("entry")) if isinstance(entry, dict) and "error" not in entry]
        if not entries:
            break
        rows.extend(parse_scopus_search_entry(entry, name, retrieved_at) for entry in entries)
        start += len(entries)
        print("scopus tier=%s fetched=%d total=%d" % (name, len(rows), total), flush=True)
        time.sleep(0.15)
    return rows, {
        "tier": name, "query": query, "reported_results": total or 0,
        "retrieved_results": len(rows), "search_views": sorted(search_views),
    }


def load_scopus_tier_cache(name: str, query: str, retrieved_at: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]] | None:
    """Return a complete cached Scopus tier, or None when a live fetch is required."""
    files = sorted((CACHE_DIR / "scopus_search" / name).glob("*.json"))
    if not files:
        return None
    rows: List[Dict[str, Any]] = []
    reported_total = None
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        search_results = payload.get("search-results", {})
        page_total = int(search_results.get("opensearch:totalResults", 0))
        if reported_total is None:
            reported_total = page_total
        entries = [
            entry for entry in as_list(search_results.get("entry"))
            if isinstance(entry, dict) and "error" not in entry
        ]
        rows.extend(parse_scopus_search_entry(entry, name, retrieved_at) for entry in entries)
    if reported_total is None or len(rows) < reported_total:
        return None
    rows = rows[:reported_total]
    return rows, {
        "tier": name, "query": query, "reported_results": reported_total,
        "retrieved_results": len(rows), "cache": "reused_complete",
    }


def fetch_scopus_abstract(api_key: str, scopus_id: str) -> Dict[str, Any]:
    params = {"view": "META_ABS", "httpAccept": "application/json"}
    url = "%s/%s?%s" % (SCOPUS_ABSTRACT_URL, urllib.parse.quote(scopus_id), urllib.parse.urlencode(params))
    return http_json(url, headers={"X-ELS-APIKey": api_key, "Accept": "application/json"})


def merge_openalex_metadata_into_scopus(scopus: Dict[str, Any], openalex: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(scopus)
    for field in ("abstract", "keywords", "affiliations", "countries", "language"):
        if not text(merged.get(field)) and text(openalex.get(field)):
            merged[field] = openalex[field]
    scopus_authors = parse_authors_json(merged)
    openalex_authors = parse_authors_json(openalex)
    if len(openalex_authors) > len(scopus_authors):
        merged["authors_json"] = openalex.get("authors_json", "[]")
        merged["authors"] = openalex.get("authors", "")
    merged["openalex_id"] = openalex.get("openalex_id", "")
    merged["openalex_scopus_id"] = openalex.get("openalex_scopus_id", "")
    merged["citations_openalex"] = openalex.get("citations_openalex", "")
    merged["scopus_enrichment_status"] = "openalex_doi_fallback"
    return merged


def enrich_scopus_from_openalex(
    api_key: str, rows: Sequence[Dict[str, Any]], retrieved_at: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    """Complete Scopus search records through DOI-targeted OpenAlex lookups."""
    config = load_config()
    counts = Counter()
    openalex_rows: List[Dict[str, Any]] = []
    dois = sorted({normalize_doi(row.get("doi")) for row in rows if normalize_doi(row.get("doi"))})
    for start in range(0, len(dois), 50):
        batch = dois[start:start + 50]
        signature = hashlib.sha1("|".join(batch).encode("utf-8")).hexdigest()[:20]
        cache_path = CACHE_DIR / "scopus_fallback_openalex_doi" / (signature + ".json")
        if cache_path.exists():
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            counts["openalex_batches_reused"] += 1
        else:
            payload = openalex_doi_batch(api_key, batch, config)
            cache_payload("scopus_fallback_openalex_doi", signature, payload)
            counts["openalex_batches_fetched"] += 1
            time.sleep(0.12)
        for item in as_list(payload.get("results")):
            if isinstance(item, dict):
                parsed = parse_openalex_work(item, "scopus_doi_fallback", retrieved_at)
                parsed["source_record_id"] = stable_record_id("openalex", parsed)
                openalex_rows.append(parsed)
    by_doi = {normalize_doi(row.get("doi")): row for row in openalex_rows if normalize_doi(row.get("doi"))}
    output = []
    for original in rows:
        doi = normalize_doi(original.get("doi"))
        if doi and doi in by_doi:
            output.append(merge_openalex_metadata_into_scopus(original, by_doi[doi]))
            counts["records_matched"] += 1
            if parse_authors_json(by_doi[doi]):
                counts["full_authorship"] += 1
        else:
            row = dict(original)
            row["scopus_enrichment_status"] = "scopus_standard_only"
            output.append(row)
            counts["records_unmatched"] += 1
    return output, openalex_rows, dict(counts)


def enrich_scopus_records(
    api_key: str, rows: Sequence[Dict[str, Any]], sleep_seconds: float,
    openalex_api_key: str = "", retrieved_at: str = "",
) -> Tuple[List[Dict[str, Any]], Dict[str, int], List[Dict[str, Any]]]:
    output = []
    fallback_rows = []
    counts = Counter()
    for index, original in enumerate(rows, start=1):
        row = dict(original)
        scopus_id = text(row.get("scopus_id"))
        if not scopus_id:
            row["scopus_enrichment_status"] = "missing_scopus_id"
            output.append(row)
            counts["missing_id"] += 1
            continue
        fetched_live = False
        try:
            safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", scopus_id)[:160]
            cache_path = CACHE_DIR / "scopus_abstract" / (safe_id + ".json")
            if cache_path.exists():
                payload = json.loads(cache_path.read_text(encoding="utf-8"))
                counts["cache_reused"] += 1
            elif retrieved_at:
                fallback_rows.append(row)
                counts["deferred_to_openalex"] += 1
                continue
            else:
                payload = fetch_scopus_abstract(api_key, scopus_id)
                cache_payload("scopus_abstract", scopus_id, payload)
                fetched_live = True
                counts["fetched_live"] += 1
            enrichment = parse_scopus_abstract(payload)
            for field in ("abstract", "keywords", "affiliations", "countries"):
                if text(enrichment.get(field)):
                    if field == "keywords":
                        row[field] = unique_join(split_semicolon(row.get(field)) + split_semicolon(enrichment[field]))
                    else:
                        row[field] = enrichment[field]
            if enrichment["authors"]:
                row["authors_json"] = json.dumps(enrichment["authors"], ensure_ascii=False)
                row["authors"] = unique_join(author.get("display_name") for author in enrichment["authors"])
                counts["full_authorship"] += 1
            row["scopus_enrichment_status"] = "ok"
            counts["ok"] += 1
        except Exception as exc:
            row["scopus_enrichment_status"] = "error"
            row["scopus_enrichment_error"] = text(exc)[:500]
            counts["error"] += 1
        output.append(row)
        if index % 25 == 0 or index == len(rows):
            print("scopus enrichment=%d/%d errors=%d" % (index, len(rows), counts["error"]), flush=True)
        if fetched_live and index < len(rows):
            time.sleep(sleep_seconds)
    openalex_rows: List[Dict[str, Any]] = []
    if fallback_rows:
        fallback_output, openalex_rows, fallback_counts = enrich_scopus_from_openalex(
            openalex_api_key, fallback_rows, retrieved_at,
        )
        output.extend(fallback_output)
        for key, value in fallback_counts.items():
            counts["openalex_" + key] += value
    return output, dict(counts), openalex_rows


def command_search_scopus(args: argparse.Namespace) -> None:
    ensure_directories()
    config = load_config()
    api_key = load_env_value("SCOPUS_API_KEY")
    openalex_api_key = load_env_value("OPENALEX_API_KEY", required=False)
    retrieved_at = utc_now()
    accumulated_raw: List[Dict[str, Any]] = []
    enriched: List[Dict[str, Any]] = []
    fallback_openalex_rows: List[Dict[str, Any]] = []
    enrichment_counts: Dict[str, int] = {}
    tier_log = []
    extension_target = int(config["scopus_controlled_extension_records"])
    target_reached = False
    included = 0
    for tier in config["scopus_query_tiers"]:
        cached = load_scopus_tier_cache(tier["name"], tier["query"], retrieved_at)
        if cached is not None:
            rows, details = cached
            accumulated_raw = dedupe_records(accumulated_raw + rows, "scopus")
            enriched, enrichment_counts, openalex_rows = enrich_scopus_records(
                api_key, accumulated_raw, args.sleep, openalex_api_key, retrieved_at,
            )
            fallback_openalex_rows.extend(openalex_rows)
            for row in enriched:
                row.update(screen_record(row, config["eligible_document_types"]))
            included = sum(row["screening_auto"] == "include" for row in enriched)
            details["cumulative_unique"] = len(accumulated_raw)
            details["cumulative_screened_core_after_enrichment"] = included
            details["enrichment"] = enrichment_counts
            tier_log.append(details)
            if tier["name"] == "controlled_domain_extension" and details["retrieved_results"] >= extension_target:
                target_reached = True
                break
            continue

        details = {
            "tier": tier["name"], "query": tier["query"],
            "reported_results": 0, "retrieved_results": 0,
            "cache_pages_reused": 0, "pages_fetched_live": 0,
            "retrieval_order": "Scopus API default order, frozen in cached page sequence",
            "stopping_rule": "retrieve 600 controlled-extension results in complete 25-record pages",
        }
        start = 0
        while True:
            cache_path = CACHE_DIR / "scopus_search" / tier["name"] / ("%06d.json" % start)
            if cache_path.exists():
                payload = json.loads(cache_path.read_text(encoding="utf-8"))
                details["cache_pages_reused"] += 1
            else:
                payload = scopus_page(api_key, tier["query"], start=start, count=25)
                cache_payload("scopus_search/%s" % tier["name"], "%06d" % start, payload)
                details["pages_fetched_live"] += 1
                time.sleep(0.15)
            search_results = payload.get("search-results", {})
            details["reported_results"] = int(search_results.get("opensearch:totalResults", 0))
            entries = [
                entry for entry in as_list(search_results.get("entry"))
                if isinstance(entry, dict) and "error" not in entry
            ]
            if not entries:
                break
            page_rows = [parse_scopus_search_entry(entry, tier["name"], retrieved_at) for entry in entries]
            accumulated_raw = dedupe_records(accumulated_raw + page_rows, "scopus")
            page_enriched, page_counts, openalex_rows = enrich_scopus_records(
                api_key, page_rows, args.sleep, openalex_api_key, retrieved_at,
            )
            fallback_openalex_rows.extend(openalex_rows)
            enriched = dedupe_records(enriched + page_enriched, "scopus")
            for row in enriched:
                row.update(screen_record(row, config["eligible_document_types"]))
            included = sum(row["screening_auto"] == "include" for row in enriched)
            details["retrieved_results"] += len(entries)
            details["pages_used"] = details["retrieved_results"] // 25
            details["cumulative_unique"] = len(accumulated_raw)
            details["cumulative_screened_core_after_enrichment"] = included
            details["last_page_enrichment"] = page_counts
            if tier["name"] == "controlled_domain_extension" and details["retrieved_results"] >= extension_target:
                target_reached = True
                break
            start += len(entries)
            if start >= details["reported_results"]:
                break
        tier_log.append(details)
        if target_reached:
            break
    if not target_reached:
        raise RuntimeError(
            "Scopus controlled extension retrieved fewer than %d records" % extension_target
        )
    write_csv(V2_DATA_DIR / "scopus_search_raw.csv", accumulated_raw)
    write_csv(V2_DATA_DIR / "scopus_search_enriched.csv", enriched)
    if fallback_openalex_rows:
        existing_openalex = read_csv(V2_DATA_DIR / "openalex_search_raw.csv")
        combined_openalex = dedupe_records(existing_openalex + fallback_openalex_rows, "openalex")
        write_csv(V2_DATA_DIR / "openalex_search_raw.csv", combined_openalex)
    write_json(V2_DATA_DIR / "scopus_search_log.json", {
        "mode": "live", "retrieved_at": retrieved_at, "target_reached": target_reached,
        "controlled_extension_target": extension_target, "tiers": tier_log,
        "enrichment": enrichment_counts,
        "openalex_doi_fallback_records": len(dedupe_records(fallback_openalex_rows, "openalex")),
    })
    print("wrote %d unique Scopus records" % len(enriched))


def openalex_page(api_key: str, query: str, cursor: str, config: Dict[str, Any]) -> Dict[str, Any]:
    search_field = text(config.get("openalex_search_field")) or "title_and_abstract.search"
    per_page = int(config.get("openalex_per_page", 200))
    filters = "%s:%s,from_publication_date:%s,to_publication_date:%s" % (
        search_field,
        query,
        config["publication_from"],
        config["publication_to"],
    )
    params = {"filter": filters, "per_page": str(per_page), "cursor": cursor}
    if api_key:
        params["api_key"] = api_key
    else:
        params["mailto"] = config["openalex_mailto"]
    url = "%s?%s" % (OPENALEX_WORKS_URL, urllib.parse.urlencode(params))
    return http_json(url, headers={"Accept": "application/json"})


def normalize_openalex_search_unit(unit: Any, index: int) -> Dict[str, str]:
    """Return a named OpenAlex search unit while accepting legacy string configs."""
    if isinstance(unit, str):
        return {
            "name": "q%02d" % index,
            "scopus_tier": "",
            "query": unit,
        }
    if not isinstance(unit, dict) or not text(unit.get("query")):
        raise RuntimeError("OpenAlex search unit %d has no query" % index)
    return {
        "name": text(unit.get("name")) or "q%02d" % index,
        "scopus_tier": text(unit.get("scopus_tier")),
        "query": text(unit.get("query")),
    }


def openalex_query_signature(query: str, config: Dict[str, Any]) -> str:
    material = json.dumps(
        {
            "query": query,
            "publication_from": config["publication_from"],
            "publication_to": config["publication_to"],
            "search_field": text(config.get("openalex_search_field")) or "title_and_abstract.search",
            "per_page": int(config.get("openalex_per_page", 200)),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def openalex_query_cache_directory(
    query_index: int,
    query: str | None = None,
    config: Dict[str, Any] | None = None,
    cache_root: Path | None = None,
) -> Path:
    root = cache_root or CACHE_DIR
    suffix = ""
    if query is not None and config is not None:
        suffix = "_" + openalex_query_signature(query, config)
    return root / "openalex_search" / ("q%02d%s" % (query_index, suffix))


def openalex_doi_batch(api_key: str, dois: Sequence[str], config: Dict[str, Any]) -> Dict[str, Any]:
    params = {"filter": "doi:%s" % "|".join(dois), "per_page": "100"}
    if api_key:
        params["api_key"] = api_key
    else:
        params["mailto"] = config["openalex_mailto"]
    url = "%s?%s" % (OPENALEX_WORKS_URL, urllib.parse.urlencode(params))
    return http_json(url, headers={"Accept": "application/json"})


def load_openalex_query_cache(
    query_index: int,
    retrieved_at: str,
    cache_root: Path | None = None,
    query: str | None = None,
    config: Dict[str, Any] | None = None,
    query_name: str = "",
) -> Dict[str, Any]:
    """Load a contiguous OpenAlex cursor cache and expose its resume state."""
    directory = openalex_query_cache_directory(
        query_index, query=query, config=config, cache_root=cache_root,
    )
    if query is not None and config is not None:
        manifest_path = directory / "manifest.json"
        expected_manifest = {
            "query_index": query_index,
            "query_name": query_name or "q%02d" % query_index,
            "query": query,
            "publication_from": config["publication_from"],
            "publication_to": config["publication_to"],
            "search_field": text(config.get("openalex_search_field")) or "title_and_abstract.search",
            "per_page": int(config.get("openalex_per_page", 200)),
            "query_signature": openalex_query_signature(query, config),
        }
        if manifest_path.exists():
            actual_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for key, expected in expected_manifest.items():
                if actual_manifest.get(key) != expected:
                    raise RuntimeError(
                        "OpenAlex cache manifest mismatch for query %d field %s"
                        % (query_index, key)
                    )
        elif directory.exists() and any(directory.glob("*.json")):
            raise RuntimeError(
                "OpenAlex cache pages exist without a provenance manifest for query %d"
                % query_index
            )
    files = sorted(path for path in directory.glob("*.json") if path.stem.isdigit())
    expected_names = ["%06d" % index for index in range(len(files))]
    if [path.stem for path in files] != expected_names:
        raise RuntimeError("OpenAlex query %d cache pages are not contiguous" % query_index)

    rows: List[Dict[str, Any]] = []
    reported_counts = []
    next_cursor = "*"
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        meta = payload.get("meta") or {}
        if meta.get("count") is not None:
            reported_counts.append(int(meta["count"]))
        results = [item for item in as_list(payload.get("results")) if isinstance(item, dict)]
        query_tier = "oa_%s" % (query_name or "q%02d" % query_index)
        rows.extend(parse_openalex_work(item, query_tier, retrieved_at) for item in results)
        next_cursor = text(meta.get("next_cursor"))

    return {
        "rows": rows,
        "pages": len(files),
        "next_cursor": next_cursor,
        "complete": bool(files) and not next_cursor,
        "reported_results": reported_counts[0] if reported_counts else 0,
        "reported_results_latest": reported_counts[-1] if reported_counts else 0,
        "reported_count_drift": len(set(reported_counts)) > 1,
        "cache_directory": str(directory),
    }


def fetch_openalex_query(
    api_key: str,
    unit: Dict[str, str],
    query_index: int,
    retrieved_at: str,
    config: Dict[str, Any],
    max_results: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    query = unit["query"]
    query_name = unit["name"]
    signature = openalex_query_signature(query, config)
    directory = openalex_query_cache_directory(query_index, query=query, config=config)
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "manifest.json"
    expected_manifest = {
        "query_index": query_index,
        "query_name": query_name,
        "query": query,
        "publication_from": config["publication_from"],
        "publication_to": config["publication_to"],
        "search_field": text(config.get("openalex_search_field")) or "title_and_abstract.search",
        "per_page": int(config.get("openalex_per_page", 200)),
        "query_signature": signature,
    }
    if manifest_path.exists():
        actual_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if actual_manifest != expected_manifest:
            raise RuntimeError("OpenAlex cache manifest does not match query %d" % query_index)
    else:
        write_json(manifest_path, expected_manifest)
    cached = load_openalex_query_cache(
        query_index, retrieved_at, query=query, config=config, query_name=query_name,
    )
    cursor = cached["next_cursor"]
    rows = list(cached["rows"])
    page = int(cached["pages"])
    reported = int(cached["reported_results"])
    while cursor and (max_results <= 0 or len(rows) < max_results):
        payload = openalex_page(api_key, query, cursor, config)
        cache_payload(
            str(directory.relative_to(CACHE_DIR)), "%06d" % page, payload,
        )
        if not reported:
            reported = int((payload.get("meta") or {}).get("count", 0))
        results = [item for item in as_list(payload.get("results")) if isinstance(item, dict)]
        rows.extend(
            parse_openalex_work(item, "oa_%s" % query_name, retrieved_at)
            for item in results
        )
        cursor = text((payload.get("meta") or {}).get("next_cursor"))
        page += 1
        print(
            "openalex query=%d name=%s fetched=%d reported=%d"
            % (query_index, query_name, len(rows), reported or 0),
            flush=True,
        )
        if not results:
            break
        time.sleep(0.12)
    refreshed = load_openalex_query_cache(
        query_index, retrieved_at, query=query, config=config, query_name=query_name,
    )
    complete = bool(refreshed["complete"])
    return rows, {
        "query_index": query_index, "query_name": query_name,
        "scopus_tier": unit.get("scopus_tier", ""), "query": query,
        "query_signature": signature,
        "search_field": text(config.get("openalex_search_field")) or "title_and_abstract.search",
        "per_page": int(config.get("openalex_per_page", 200)),
        "publication_from": config["publication_from"],
        "publication_to": config["publication_to"],
        "reported_results": reported or 0,
        "reported_results_latest": refreshed["reported_results_latest"],
        "reported_count_drift": refreshed["reported_count_drift"],
        "retrieved_results": len(rows), "cache_pages": refreshed["pages"],
        "cache_complete": complete, "truncated": not complete,
    }


def write_openalex_checkpoint(
    rows: Sequence[Dict[str, Any]],
    retrieved_at: str,
    api_key: str,
    doi_log: Sequence[Dict[str, Any]],
    query_log: Sequence[Dict[str, Any]],
    partial_query: Dict[str, Any] | None = None,
) -> None:
    """Publish DOI data and completed Boolean queries, never partial query rows."""
    deduped = dedupe_records(rows, "openalex")
    write_csv(V2_DATA_DIR / "openalex_search_raw.csv", deduped)
    write_json(V2_DATA_DIR / "openalex_search_log.json", {
        "mode": "live_resumable", "retrieved_at": retrieved_at,
        "api_key_used": bool(api_key), "doi_batches": list(doi_log),
        "completed_queries": list(query_log),
        "partial_query_excluded": partial_query,
        "retrieved_before_deduplication": len(rows),
        "unique_after_deduplication": len(deduped),
    })
    print("checkpointed %d unique OpenAlex records from completed retrieval units" % len(deduped), flush=True)


def command_search_openalex(args: argparse.Namespace) -> None:
    ensure_directories()
    config = load_config()
    api_key = load_env_value("OPENALEX_API_KEY", required=False)
    retrieved_at = utc_now()
    all_rows: List[Dict[str, Any]] = []
    query_log = []
    scopus_rows = read_csv(V2_DATA_DIR / "scopus_search_enriched.csv")
    scopus_dois = sorted({normalize_doi(row.get("doi")) for row in scopus_rows if normalize_doi(row.get("doi"))})
    doi_log = []
    for batch_index, start in enumerate(range(0, len(scopus_dois), 50), start=1):
        batch = scopus_dois[start:start + 50]
        signature = hashlib.sha1("|".join(batch).encode("utf-8")).hexdigest()[:20]
        cache_path = CACHE_DIR / "openalex_doi" / "by_signature" / (signature + ".json")
        if cache_path.exists():
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            cache_status = "reused"
        else:
            payload = openalex_doi_batch(api_key, batch, config)
            cache_payload("openalex_doi/by_signature", signature, payload)
            cache_status = "fetched"
        results = [item for item in as_list(payload.get("results")) if isinstance(item, dict)]
        all_rows.extend(parse_openalex_work(item, "scopus_doi_batch", retrieved_at) for item in results)
        doi_log.append({"batch": batch_index, "requested": len(batch), "retrieved": len(results), "cache": cache_status})
        print("openalex doi batch=%d/%d retrieved=%d cache=%s" % (
            batch_index, math.ceil(len(scopus_dois) / 50.0), len(results), cache_status,
        ), flush=True)
        if cache_status == "fetched":
            time.sleep(0.12)
    for index, raw_unit in enumerate(config["openalex_searches"], start=1):
        unit = normalize_openalex_search_unit(raw_unit, index)
        try:
            rows, details = fetch_openalex_query(
                api_key, unit, index, retrieved_at, config, args.max_openalex_per_query,
            )
        except Exception as exc:
            cached = load_openalex_query_cache(
                index,
                retrieved_at,
                query=unit["query"],
                config=config,
                query_name=unit["name"],
            )
            partial = {
                "query_index": index,
                "query_name": unit["name"],
                "scopus_tier": unit.get("scopus_tier", ""),
                "query": unit["query"],
                "query_signature": openalex_query_signature(unit["query"], config),
                "publication_from": config["publication_from"],
                "publication_to": config["publication_to"],
                "retrieved_results": len(cached["rows"]),
                "reported_results": cached["reported_results"],
                "cache_pages": cached["pages"], "error": text(exc)[:500],
            }
            write_openalex_checkpoint(all_rows, retrieved_at, api_key, doi_log, query_log, partial)
            raise
        if not details["cache_complete"]:
            write_openalex_checkpoint(all_rows, retrieved_at, api_key, doi_log, query_log, details)
            raise RuntimeError(
                "OpenAlex query %d remains incomplete at %d/%d; partial rows were excluded"
                % (index, details["retrieved_results"], details["reported_results"])
            )
        all_rows.extend(rows)
        query_log.append(details)
        write_openalex_checkpoint(all_rows, retrieved_at, api_key, doi_log, query_log)


def command_recover_openalex(args: argparse.Namespace) -> None:
    """Rebuild OpenAlex records from completed cached retrieval units only."""
    ensure_directories()
    retrieved_at = utc_now()
    rows: List[Dict[str, Any]] = []
    doi_files = sorted((CACHE_DIR / "openalex_doi").rglob("*.json"))
    doi_files.extend(sorted((CACHE_DIR / "scopus_fallback_openalex_doi").glob("*.json")))
    for path in doi_files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows.extend(parse_openalex_work(item, "scopus_doi_batch", retrieved_at) for item in as_list(payload.get("results")) if isinstance(item, dict))
    query_logs = []
    config = load_config()
    for query_index in range(1, args.completed_queries + 1):
        unit = normalize_openalex_search_unit(config["openalex_searches"][query_index - 1], query_index)
        state = load_openalex_query_cache(
            query_index,
            retrieved_at,
            query=unit["query"],
            config=config,
            query_name=unit["name"],
        )
        query_rows = state["rows"]
        reported = state["reported_results_latest"] or state["reported_results"]
        if not state["complete"] or len(query_rows) != reported:
            raise RuntimeError(
                "Cached OpenAlex query %d is incomplete: %d/%d"
                % (query_index, len(query_rows), reported)
            )
        rows.extend(query_rows)
        query_logs.append({
            "query_index": query_index,
            "query_name": unit["name"],
            "scopus_tier": unit.get("scopus_tier", ""),
            "query": unit["query"],
            "query_signature": openalex_query_signature(unit["query"], config),
            "publication_from": config["publication_from"],
            "publication_to": config["publication_to"],
            "reported_results": reported,
            "retrieved_results": len(query_rows),
            "cache_complete": True,
        })
    deduped = dedupe_records(rows, "openalex")
    write_csv(V2_DATA_DIR / "openalex_search_raw.csv", deduped)
    write_json(V2_DATA_DIR / "openalex_search_log.json", {
        "mode": "live_cache_recovered", "retrieved_at": retrieved_at,
        "doi_cache_files": len(doi_files), "completed_queries": query_logs,
        "partial_queries_excluded": True, "retrieved_before_deduplication": len(rows),
        "unique_after_deduplication": len(deduped),
    })
    print("recovered %d unique OpenAlex records from completed cache units" % len(deduped))


def v1_to_scopus(row: Dict[str, Any]) -> Dict[str, Any]:
    author = text(row.get("authors"))
    authors = []
    if author:
        authors.append({
            "position": 1, "display_name": author, "scopus_author_id": "",
            "openalex_author_id": "", "orcid": "", "institutions": [],
            "countries": split_semicolon(row.get("countries")), "source": "version1_dc_creator",
        })
    converted = {
        "source_database": "scopus", "query_tier": "version1_balanced", "retrieved_at": "2026-05-11",
        "title": row.get("title", ""), "year": row.get("year", ""), "publication_date": row.get("year", ""),
        "source": row.get("source", ""), "doi": normalize_doi(row.get("doi")),
        "abstract": row.get("abstract", ""), "keywords": row.get("keywords", ""),
        "affiliations": row.get("affiliations", ""), "countries": row.get("countries", ""),
        "citations_scopus": row.get("citations", "0"), "citations_openalex": "",
        "document_type": row.get("document_type", ""), "language": row.get("language", ""),
        "eid": row.get("eid", ""), "scopus_id": row.get("scopus_id", ""), "openalex_id": "",
        "openalex_scopus_id": "", "authors_json": json.dumps(authors, ensure_ascii=False),
        "authors": author, "raw_source": "version1", "scopus_enrichment_status": "version1_partial",
    }
    converted["source_record_id"] = stable_record_id("scopus", converted)
    return converted


def v1_to_openalex(row: Dict[str, Any]) -> Dict[str, Any]:
    converted = v1_to_scopus(row)
    converted.update({
        "source_database": "openalex", "query_tier": "version1_doi_enrichment",
        "citations_openalex": "", "citations_scopus": "", "scopus_id": "", "eid": "",
        "openalex_id": "V1_%s" % hashlib_short(normalize_doi(row.get("doi")) or row.get("title", "")),
        "openalex_scopus_id": row.get("scopus_id", ""), "raw_source": "version1_openalex_proxy",
    })
    converted["source_record_id"] = stable_record_id("openalex", converted)
    return converted


def hashlib_short(value: Any) -> str:
    import hashlib
    return hashlib.sha1(text(value).encode("utf-8")).hexdigest()[:14]


def command_bootstrap(args: argparse.Namespace) -> None:
    ensure_directories()
    source = ROOT / "data" / "raw" / "scopus_balanced_forensic_ai_enriched_abstracts.csv"
    rows = read_csv(source)
    scopus = [v1_to_scopus(row) for row in rows]
    openalex = [v1_to_openalex(row) for row in rows if normalize_doi(row.get("doi")) and text(row.get("openalex_abstract_retrieved")).lower() == "true"]
    write_csv(V2_DATA_DIR / "scopus_search_enriched.csv", scopus)
    write_csv(V2_DATA_DIR / "openalex_search_raw.csv", openalex)
    write_json(V2_DATA_DIR / "scopus_search_log.json", {
        "mode": "bootstrap", "source": str(source.relative_to(ROOT)), "retrieved_at": "2026-05-11",
        "unique_records": len(scopus),
    })
    write_json(V2_DATA_DIR / "openalex_search_log.json", {
        "mode": "bootstrap", "source": str(source.relative_to(ROOT)), "retrieved_at": "2026-05-11",
        "unique_records": len(openalex),
    })
    print("bootstrapped scopus=%d openalex_proxy=%d" % (len(scopus), len(openalex)))


def merge_record(scopus: Dict[str, Any], openalex: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(scopus)
    merged["record_id"] = scopus["source_record_id"]
    merged["cohort"] = "scopus_openalex"
    merged["openalex_id"] = openalex.get("openalex_id", "")
    merged["citations_openalex"] = openalex.get("citations_openalex", "")
    merged["openalex_query_tier"] = openalex.get("query_tier", "")
    for field in ("abstract", "keywords", "language"):
        if not text(merged.get(field)) and text(openalex.get(field)):
            merged[field] = openalex[field]
            merged[field + "_source"] = "openalex"
        elif text(merged.get(field)):
            merged[field + "_source"] = "scopus"
    scopus_authors = parse_authors_json(scopus)
    openalex_authors = parse_authors_json(openalex)
    if len(openalex_authors) > len(scopus_authors):
        merged["authors_json"] = openalex.get("authors_json", "[]")
        merged["authors"] = openalex.get("authors", "")
        merged["authorship_source"] = "openalex"
    else:
        merged["authorship_source"] = "scopus"
    merged["affiliations"] = unique_join(split_semicolon(scopus.get("affiliations")) + split_semicolon(openalex.get("affiliations")))
    merged["countries"] = unique_join(split_semicolon(scopus.get("countries")) + split_semicolon(openalex.get("countries")))
    return merged


def add_derived_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    row = dict(row)
    codes = structured_country_codes(row)
    row["country_codes"] = "; ".join(codes)
    row["is_latin_affiliation"] = any(code in LATIN_AMERICA for code in codes)
    row["is_oecd_affiliation"] = any(code in OECD_CODES for code in codes)
    row["is_g7_affiliation"] = any(code in G7_CODES for code in codes)
    row["is_latin_context"] = latin_context(row)
    row["is_international"] = len(codes) > 1
    row["missing_affiliation_geography"] = not bool(codes)
    row["has_abstract"] = bool(text(row.get("abstract")))
    row["has_keywords"] = bool(text(row.get("keywords")))
    authors = parse_authors_json(row)
    row["authors_count"] = len(authors)
    incomplete_sources = {"", "scopus_dc_creator", "version1_dc_creator"}
    row["full_authorship_available"] = bool(authors) and all(
        text(author.get("source")) not in incomplete_sources for author in authors
    )
    return row


def flatten_authorships(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for record in records:
        for author in parse_authors_json(record):
            institutions = as_list(author.get("institutions")) or [{}]
            author_countries = [country_code(value) for value in as_list(author.get("countries")) if country_code(value)]
            for institution in institutions:
                institution = institution if isinstance(institution, dict) else {}
                code = country_code(institution.get("country")) or (author_countries[0] if author_countries else "")
                rows.append({
                    "record_id": record["record_id"], "cohort": record["cohort"],
                    "author_position": author.get("position", ""), "author_name": author.get("display_name", ""),
                    "scopus_author_id": author.get("scopus_author_id", ""),
                    "openalex_author_id": author.get("openalex_author_id", ""), "orcid": author.get("orcid", ""),
                    "institution_id": institution.get("id", ""), "institution_name": institution.get("name", ""),
                    "country_code": code, "authorship_source": author.get("source", record.get("authorship_source", "")),
                })
    return rows


def selection_priority(row: Dict[str, Any], match_status: str) -> Tuple[int, int, str]:
    score = 0
    if row.get("is_latin_affiliation") or row.get("is_latin_context"):
        score += 100
    if match_status.startswith("review"):
        score += 80
    if row.get("screening_auto") == "uncertain":
        score += 60
    rare = {"public_procurement", "corruption", "money_laundering"}
    if rare.intersection(split_semicolon(row.get("applications"))):
        score += 35
    if row.get("cohort") in ("scopus_only", "openalex_only"):
        score += 20
    if row.get("screening_auto") == "exclude":
        score += 10
    return (-score, int(text(row.get("year")) or 0) * -1, text(row.get("record_id")))


def build_validation_records(
    records: Sequence[Dict[str, Any]],
    source_rows: Sequence[Dict[str, Any]],
    matches: Sequence[Dict[str, Any]],
    cap: int,
    random_seed: int,
    exclude_record_ids: Sequence[str] = (),
    review_id_prefix: str = "VR",
) -> List[Dict[str, Any]]:
    """Build a reproducible mixed validation sample.

    Random strata support screening-error estimates. A separate targeted stratum
    audits regional, rare-category, and ambiguous-linkage cases but is excluded
    from aggregate classifier metrics.
    """
    match_by_scopus = {row["scopus_record_id"]: row for row in matches}
    source_by_id = {text(row.get("source_record_id")): row for row in source_rows}
    represented_source_ids = {text(row.get("record_id")) for row in records}
    represented_source_ids.update(
        text(row.get("openalex_record_id"))
        for row in matches
        if text(row.get("match_status")) == "accepted"
    )

    def with_match_fields(row: Dict[str, Any]) -> Dict[str, Any]:
        item = dict(row)
        match = match_by_scopus.get(row["record_id"], {})
        item["match_status"] = match.get("match_status", "not_applicable")
        item["match_method"] = match.get("match_method", "")
        item["title_similarity"] = match.get("title_similarity", "")
        candidate = source_by_id.get(text(match.get("openalex_record_id")), {})
        for field in ("title", "authors", "year", "doi"):
            item["match_candidate_" + field] = candidate.get(field, "")
        return item

    excluded_ids = set(exclude_record_ids)
    included_pool = [with_match_fields(row) for row in records if text(row.get("record_id")) not in excluded_ids]
    negative_pool = []
    for source_row in source_rows:
        source_id = text(source_row.get("source_record_id"))
        status = text(source_row.get("screening_auto"))
        if source_id in excluded_ids or source_id in represented_source_ids or status not in ("uncertain", "exclude"):
            continue
        item = add_derived_fields(source_row)
        item["record_id"] = source_id
        item["cohort"] = "%s_%s" % (text(item.get("source_database")), status)
        item["match_status"] = "not_applicable"
        item["match_method"] = ""
        item["title_similarity"] = ""
        for field in ("title", "authors", "year", "doi"):
            item["match_candidate_" + field] = ""
        negative_pool.append(item)

    uncertain_pool = [row for row in negative_pool if row.get("screening_auto") == "uncertain"]
    excluded_pool = [row for row in negative_pool if row.get("screening_auto") == "exclude"]
    targeted_n = min(10, max(1, round(cap * 0.20)))
    random_n = cap - targeted_n
    included_n = round(random_n * 0.375)
    uncertain_n = round(random_n * 0.375)
    excluded_n = random_n - included_n - uncertain_n
    allocations = [
        ("random_include", included_pool, included_n, "random_from_automated_includes"),
        ("random_uncertain", uncertain_pool, uncertain_n, "random_from_automated_uncertain"),
        ("random_exclude", excluded_pool, excluded_n, "random_from_automated_excludes"),
    ]
    rng = random.Random(random_seed)
    selected = []
    selected_ids = set()
    for stratum, pool, sample_n, reason in allocations:
        stable_pool = sorted(pool, key=lambda row: text(row.get("record_id")))
        take = min(sample_n, len(stable_pool))
        for row in rng.sample(stable_pool, take):
            item = dict(row)
            item["validation_stratum"] = stratum
            item["include_in_metrics"] = True
            item["sampling_frame_n"] = len(stable_pool)
            item["stratum_sample_n"] = take
            item["sample_weight"] = round(len(stable_pool) / take, 6) if take else ""
            item["selection_reason"] = reason
            selected.append(item)
            selected_ids.add(text(item.get("record_id")))

    rare = {"public_procurement", "corruption", "money_laundering"}
    targeted_pool = []
    for row in included_pool:
        if text(row.get("record_id")) in selected_ids:
            continue
        reasons = []
        if row.get("is_latin_affiliation"):
            reasons.append("latin_affiliation")
        if row.get("is_latin_context"):
            reasons.append("latin_context")
        if rare.intersection(split_semicolon(row.get("applications"))):
            reasons.append("rare_application")
        if text(row.get("match_status")).startswith("review"):
            reasons.append("ambiguous_match")
        if row.get("cohort") in ("scopus_only", "openalex_only"):
            reasons.append("source_only")
        if reasons:
            item = dict(row)
            item["selection_reason"] = "; ".join(reasons)
            targeted_pool.append(item)
    targeted_pool = sorted(
        targeted_pool,
        key=lambda row: selection_priority(row, text(row.get("match_status"))),
    )
    for row in targeted_pool[: min(targeted_n, cap - len(selected))]:
        item = dict(row)
        item["validation_stratum"] = "targeted_risk_audit"
        item["include_in_metrics"] = False
        item["sampling_frame_n"] = ""
        item["stratum_sample_n"] = ""
        item["sample_weight"] = ""
        selected.append(item)

    review_order = list(range(len(selected)))
    random.Random(random_seed + 104729).shuffle(review_order)
    for position, selected_index in enumerate(review_order, start=1):
        selected[selected_index]["review_id"] = "%s%03d" % (review_id_prefix, position)

    fields = [
        "review_id", "record_id", "validation_stratum", "include_in_metrics", "sampling_frame_n",
        "stratum_sample_n", "sample_weight", "selection_reason", "source_database", "cohort",
        "title", "authors", "affiliations", "countries", "year", "source", "doi", "document_type",
        "abstract", "keywords", "country_codes", "is_latin_affiliation", "is_latin_context",
        "screening_auto", "screening_reason_primary", "methods", "applications", "match_status",
        "match_method", "title_similarity", "match_candidate_title", "match_candidate_authors",
        "match_candidate_year", "match_candidate_doi",
    ]
    editable = [
        "reviewer_id", "review_date", "manual_eligibility", "manual_exclusion_reason", "manual_latin_affiliation",
        "manual_latin_context", "manual_methods", "manual_applications", "manual_match_decision",
        "review_confidence", "evidence_checked", "adjudication_notes",
    ]
    return [{field: row.get(field, "") for field in fields + editable} for row in selected]


def build_blinded_reviewer_records(validation: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove model outputs and sampling metadata from the reviewer-facing file."""
    evidence_fields = [
        "review_id", "title", "authors", "affiliations", "countries", "country_codes",
        "year", "source", "doi", "document_type", "abstract", "keywords",
    ]
    manual_classification_fields = [
        "reviewer_id", "review_date", "manual_eligibility", "manual_exclusion_reason",
        "manual_latin_affiliation", "manual_latin_context", "manual_methods",
        "manual_applications",
    ]
    matching_fields = [
        "match_candidate_title", "match_candidate_authors", "match_candidate_year",
        "match_candidate_doi", "manual_match_decision",
    ]
    audit_fields = ["review_confidence", "evidence_checked", "adjudication_notes"]
    fields = evidence_fields + manual_classification_fields + matching_fields + audit_fields
    rows = [{field: row.get(field, "") for field in fields} for row in validation]
    return sorted(rows, key=lambda row: text(row.get("review_id")))


def parse_known_dois() -> List[str]:
    dois = []
    for path in (ROOT / "manuscript" / "corpus_references.bib", ROOT / "manuscript" / "references.bib"):
        if not path.exists():
            continue
        content = path.read_text(encoding="utf-8")
        for match in re.finditer(r"\bdoi\s*=\s*[\{\"]([^\}\"]+)", content, flags=re.I):
            doi = normalize_doi(match.group(1))
            if doi:
                dois.append(doi)
    return sorted(set(dois))


def build_coverage_snapshot(
    scopus_rows: Sequence[Dict[str, Any]],
    openalex_rows: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    """Build disjoint cohorts in memory without writing primary artifacts."""
    scopus = [dict(row) for row in scopus_rows]
    openalex = [dict(row) for row in openalex_rows]
    screening_rows = []
    for row in scopus + openalex:
        result = screen_record(row, config["eligible_document_types"])
        row.update(result)
        screening_rows.append({
            "source_record_id": row["source_record_id"], "source_database": row["source_database"],
            "query_tier": row.get("query_tier", ""), "title": row.get("title", ""),
            "document_type": row.get("document_type", ""), **result,
        })
    scopus_included = [row for row in scopus if row["screening_auto"] == "include"]
    # OpenAlex full-text search can match terms that are absent from exported
    # title/abstract/keywords. Only explicit metadata positives enter coverage.
    openalex_included = [row for row in openalex if row["screening_auto"] == "include"]
    matches, accepted = match_databases(scopus_included, openalex, config)
    oa_by_id = {row["source_record_id"]: row for row in openalex}
    used_oa = set(accepted.values())
    records = []
    for row in scopus_included:
        sid = row["source_record_id"]
        if sid in accepted:
            merged = merge_record(row, oa_by_id[accepted[sid]])
        else:
            merged = dict(row)
            merged["record_id"] = sid
            merged["cohort"] = "scopus_only"
            merged["authorship_source"] = "scopus"
        records.append(add_derived_fields(merged))
    for row in openalex_included:
        if row["source_record_id"] in used_oa:
            continue
        item = dict(row)
        item["record_id"] = row["source_record_id"]
        item["cohort"] = "openalex_only"
        item["authorship_source"] = "openalex"
        records.append(add_derived_fields(item))
    return {
        "scopus": scopus, "openalex": openalex,
        "scopus_included": scopus_included, "openalex_included": openalex_included,
        "records": records, "matches": matches, "screening_rows": screening_rows,
    }


def command_build(args: argparse.Namespace) -> None:
    ensure_directories()
    config = load_config()
    openalex_log_path = V2_DATA_DIR / "openalex_search_log.json"
    openalex_log = (
        json.loads(openalex_log_path.read_text(encoding="utf-8"))
        if openalex_log_path.exists() else {}
    )
    completed_units = {
        text(row.get("query_name")): row
        for row in openalex_log.get("completed_queries", [])
        if isinstance(row, dict)
    }
    incomplete_units = []
    for index, raw_unit in enumerate(config["openalex_searches"], start=1):
        unit = normalize_openalex_search_unit(raw_unit, index)
        logged = completed_units.get(unit["name"], {})
        expected = {
            "query_signature": openalex_query_signature(unit["query"], config),
            "search_field": text(config.get("openalex_search_field")) or "title_and_abstract.search",
            "per_page": int(config.get("openalex_per_page", 200)),
            "publication_from": config["publication_from"],
            "publication_to": config["publication_to"],
        }
        valid = bool(logged.get("cache_complete"))
        valid = valid and not bool(logged.get("truncated"))
        valid = valid and all(logged.get(key) == value for key, value in expected.items())
        if not valid:
            incomplete_units.append(unit["name"])
    if incomplete_units:
        raise RuntimeError(
            "OpenAlex Boolean retrieval is incomplete or has incompatible provenance: %s. "
            "Run search-openalex to terminal cursors before build."
            % ", ".join(incomplete_units)
        )
    scopus = dedupe_records(read_csv(V2_DATA_DIR / "scopus_search_enriched.csv"), "scopus")
    openalex = dedupe_records(read_csv(V2_DATA_DIR / "openalex_search_raw.csv"), "openalex")
    if not scopus or not openalex:
        raise RuntimeError("Run search-scopus/search-openalex or bootstrap before build")
    snapshot = build_coverage_snapshot(scopus, openalex, config)
    scopus = snapshot["scopus"]
    openalex = snapshot["openalex"]
    scopus_included = snapshot["scopus_included"]
    openalex_included = snapshot["openalex_included"]
    matches = snapshot["matches"]
    screening_rows = snapshot["screening_rows"]
    records = snapshot["records"]
    authorships = flatten_authorships(records)
    round1_path = V2_DATA_DIR / "validation_archive" / "round1" / "validation_records_adjudicated.csv"
    round1_rows = read_csv(round1_path)
    prior_validation_ids = [text(row.get("record_id")) for row in round1_rows if text(row.get("record_id"))]
    validation_round = 2 if prior_validation_ids else 1
    validation_cap = int(
        config.get("validation_holdout_cap", config["validation_cap"])
        if validation_round == 2 else config["validation_cap"]
    )
    completed_validation_path = V2_DATA_DIR / "validation_records_adjudicated.csv"
    validation_locked = completed_validation_path.exists()
    if validation_locked:
        validation = read_csv(V2_DATA_DIR / "validation_round2_records.csv")
        if not validation:
            raise RuntimeError("Completed validation exists but its frozen round 2 source is missing")
    else:
        validation = build_validation_records(
            records,
            scopus + openalex,
            matches,
            validation_cap,
            int(config["random_seed"]),
            exclude_record_ids=prior_validation_ids,
            review_id_prefix="R2V" if validation_round == 2 else "VR",
        )
    known_dois = parse_known_dois()
    scopus_dois = {normalize_doi(row.get("doi")) for row in scopus_included}
    openalex_dois = {normalize_doi(row.get("doi")) for row in openalex_included}
    recall_rows = [{
        "doi": doi, "found_scopus": doi in scopus_dois, "found_openalex": doi in openalex_dois,
        "found_union": doi in scopus_dois or doi in openalex_dois,
    } for doi in known_dois]

    openalex_by_id = {row["source_record_id"]: row for row in openalex}
    openalex_included_ids = {row["source_record_id"] for row in openalex_included}
    query_flow_rows = []
    cumulative_raw_ids = set()
    cumulative_eligible_ids = set()
    query_tiers = []
    for index, raw_unit in enumerate(config["openalex_searches"], start=1):
        unit = normalize_openalex_search_unit(raw_unit, index)
        tier = "oa_%s" % unit["name"]
        query_tiers.append(tier)
        raw_ids = {
            row["source_record_id"]
            for row in openalex
            if tier in split_semicolon(row.get("query_tier"))
        }
        eligible_ids = raw_ids & openalex_included_ids
        eligible_rows = [openalex_by_id[record_id] for record_id in eligible_ids]
        latin = sum(
            any(code in LATIN_AMERICA for code in structured_country_codes(row))
            for row in eligible_rows
        )
        query_flow_rows.append({
            "query_index": index,
            "query_name": unit["name"],
            "scopus_tier": unit.get("scopus_tier", ""),
            "raw_records": len(raw_ids),
            "incremental_raw_records": len(raw_ids - cumulative_raw_ids),
            "eligible_records": len(eligible_ids),
            "incremental_eligible_records": len(eligible_ids - cumulative_eligible_ids),
            "latin_affiliation_records": latin,
            "latin_affiliation_pct": round(latin / len(eligible_ids) * 100, 2) if eligible_ids else 0.0,
        })
        cumulative_raw_ids.update(raw_ids)
        cumulative_eligible_ids.update(eligible_ids)

    accepted_pairs = [
        row for row in matches
        if row.get("match_status") == "accepted"
        and row.get("openalex_record_id") in openalex_by_id
    ]
    known_present_ids = {row["openalex_record_id"] for row in accepted_pairs}
    retrieval_recall_rows = []
    cumulative_tiers = set()
    for index, tier in enumerate(query_tiers, start=1):
        cumulative_tiers.add(tier)
        retrieved_ids = {
            record_id
            for record_id in known_present_ids
            if cumulative_tiers.intersection(
                split_semicolon(openalex_by_id[record_id].get("query_tier"))
            )
        }
        retrieval_recall_rows.append({
            "through_query_index": index,
            "through_query_name": normalize_openalex_search_unit(
                config["openalex_searches"][index - 1], index,
            )["name"],
            "scopus_records_confirmed_present_in_openalex": len(known_present_ids),
            "independently_retrieved_records": len(retrieved_ids),
            "retrieval_recall_pct": round(
                len(retrieved_ids) / len(known_present_ids) * 100, 2
            ) if known_present_ids else 0.0,
        })
    write_csv(V2_DATA_DIR / "records_union.csv", records)
    write_csv(V2_DATA_DIR / "authorships.csv", authorships)
    write_csv(V2_DATA_DIR / "database_matches.csv", matches)
    write_csv(V2_DATA_DIR / "screening_decisions.csv", screening_rows)
    if not validation_locked:
        write_csv(V2_DATA_DIR / "validation_records.csv", validation)
        write_csv(V2_DATA_DIR / "validation_records_for_reviewer.csv", build_blinded_reviewer_records(validation))
        write_json(V2_DATA_DIR / "validation_records.json", validation)
        if validation_round == 2:
            write_csv(V2_DATA_DIR / "validation_round2_records.csv", validation)
            write_csv(V2_DATA_DIR / "validation_round2_for_reviewer.csv", build_blinded_reviewer_records(validation))
    write_csv(V2_TABLES_DIR / "known_study_recall.csv", recall_rows)
    write_csv(V2_TABLES_DIR / "openalex_query_flow.csv", query_flow_rows)
    write_csv(
        V2_TABLES_DIR / "openalex_retrieval_recall_against_scopus.csv",
        retrieval_recall_rows,
    )
    summary = {
        "scopus_retrieved_unique": len(scopus), "scopus_screened_core": len(scopus_included),
        "openalex_retrieved_unique": len(openalex), "openalex_screened_core": len(openalex_included),
        "scopus_openalex": sum(row["cohort"] == "scopus_openalex" for row in records),
        "scopus_only": sum(row["cohort"] == "scopus_only" for row in records),
        "openalex_only": sum(row["cohort"] == "openalex_only" for row in records),
        "union": len(records), "validation_records": len(validation),
        "validation_round": validation_round,
        "validation_locked": validation_locked,
        "validation_excluded_prior_records": len(prior_validation_ids),
        "validation_strata": dict(Counter(row["validation_stratum"] for row in validation)),
        "known_study_recall_scopus": sum(row["found_scopus"] for row in recall_rows),
        "known_study_recall_openalex": sum(row["found_openalex"] for row in recall_rows),
        "known_study_benchmark": len(recall_rows),
        "openalex_boolean_queries_completed": len(completed_units),
        "openalex_boolean_raw_union": len(cumulative_raw_ids),
        "openalex_boolean_eligible_union": len(cumulative_eligible_ids),
        "openalex_boolean_retrieval_recall_n": (
            retrieval_recall_rows[-1]["independently_retrieved_records"]
            if retrieval_recall_rows else 0
        ),
        "openalex_boolean_retrieval_recall_denominator": len(known_present_ids),
        "openalex_boolean_retrieval_recall_pct": (
            retrieval_recall_rows[-1]["retrieval_recall_pct"]
            if retrieval_recall_rows else 0.0
        ),
    }
    write_json(V2_DATA_DIR / "build_summary.json", summary)
    print(json.dumps(summary, indent=2))


def bool_series(series: pd.Series) -> pd.Series:
    return series.astype(str).str.lower().isin(("true", "1", "yes"))


def split_values(value: Any) -> List[str]:
    return [item for item in split_semicolon(value) if item]


def explode_counter(df: pd.DataFrame, column: str) -> Counter:
    counter: Counter = Counter()
    for value in df[column].fillna(""):
        counter.update(split_values(value))
    return counter


def write_latex_table(path: Path, columns: Sequence[str], rows: Sequence[Sequence[Any]], align: str) -> None:
    lines = ["\\begin{tabular}{%s}" % align, "\\toprule", " & ".join(columns) + " \\\\", "\\midrule"]
    for row in rows:
        values = [str(value).replace("_", "\\_").replace("&", "\\&") for value in row]
        lines.append(" & ".join(values) + " \\\\")
    lines.extend(["\\bottomrule", "\\end{tabular}", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def build_figures(df: pd.DataFrame) -> None:
    os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".cache" / "matplotlib"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"scopus_openalex": "#2563EB", "scopus_only": "#D97706", "openalex_only": "#15803D"}
    cohort_counts = df["cohort"].value_counts().reindex(colors).fillna(0)
    plt.figure(figsize=(8, 5))
    plt.bar(["Scopus ∩ OpenAlex", "Solo Scopus", "Solo OpenAlex"], cohort_counts.values, color=list(colors.values()))
    plt.ylabel("Registros elegibles")
    plt.title("Cobertura por base de datos")
    plt.tight_layout()
    plt.savefig(V2_FIGURES_DIR / "database_cohorts.png", dpi=220)
    plt.close()

    yearly = df.groupby(["year", "cohort"]).size().unstack(fill_value=0).sort_index()
    plt.figure(figsize=(9, 5))
    for cohort, color in colors.items():
        if cohort in yearly:
            plt.plot(yearly.index, yearly[cohort], marker="o", linewidth=2, label=cohort.replace("_", " "), color=color)
    plt.xlabel("Año")
    plt.ylabel("Registros")
    plt.title("Producción anual por cohorte")
    plt.legend(frameon=False)
    plt.tight_layout()
    plt.savefig(V2_FIGURES_DIR / "publications_by_year_cohort.png", dpi=220)
    plt.close()

    scopus = df[df["cohort"].isin(["scopus_openalex", "scopus_only"])]
    scopus_yearly = scopus.groupby("year").size().sort_index()
    plt.figure(figsize=(9, 5))
    plt.plot(scopus_yearly.index, scopus_yearly.values, marker="o", linewidth=2, color="#1D4ED8")
    plt.xlabel("Año")
    plt.ylabel("Publicaciones Scopus")
    plt.title("Producción anual del corpus Scopus")
    plt.tight_layout()
    plt.savefig(V2_FIGURES_DIR / "publications_by_year_scopus.png", dpi=220)
    plt.close()

    regional = df.groupby("cohort")[["is_latin_affiliation", "is_latin_context"]].mean().fillna(0) * 100
    ax = regional.rename(columns={"is_latin_affiliation": "Afiliación LA", "is_latin_context": "Contexto LA"}).plot(
        kind="bar", figsize=(8, 5), color=["#B91C1C", "#0F766E"]
    )
    ax.set_ylabel("Porcentaje de la cohorte")
    ax.set_xlabel("")
    ax.set_title("Representación latinoamericana por cohorte")
    ax.tick_params(axis="x", rotation=0)
    plt.tight_layout()
    plt.savefig(V2_FIGURES_DIR / "latin_america_by_cohort.png", dpi=220)
    plt.close()


def command_analyze(args: argparse.Namespace) -> None:
    ensure_directories()
    records = read_csv(V2_DATA_DIR / "records_union.csv")
    authorships = read_csv(V2_DATA_DIR / "authorships.csv")
    if not records:
        raise RuntimeError("Run build before analyze")
    df = pd.DataFrame(records)
    for column in ("is_latin_affiliation", "is_oecd_affiliation", "is_g7_affiliation", "is_latin_context", "is_international", "has_abstract", "has_keywords"):
        df[column] = bool_series(df[column])
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    df["authors_count"] = pd.to_numeric(df["authors_count"], errors="coerce").fillna(0).astype(int)
    df["citations_scopus"] = pd.to_numeric(df["citations_scopus"], errors="coerce")
    df["citations_openalex"] = pd.to_numeric(df["citations_openalex"], errors="coerce")
    reclassified_rows = []
    evidence_rows = []
    for row in df.to_dict("records"):
        revised = dict(row)
        revised["methods_pre_recalibration"] = text(row.get("methods"))
        revised["applications_pre_recalibration"] = text(row.get("applications"))
        revised["methods"], method_evidence = classify_codebook(
            revised, METHOD_CODEBOOK, "other_ai_method", True,
        )
        revised["applications"], application_evidence = classify_codebook(
            revised, APPLICATION_CODEBOOK, "other_application", True,
        )
        for dimension, entries in (
            ("method", method_evidence),
            ("application", application_evidence),
        ):
            for entry in entries:
                evidence_rows.append({
                    "record_id": revised["record_id"],
                    "cohort": revised["cohort"],
                    "dimension": dimension,
                    **entry,
                })
        reclassified_rows.append(revised)
    df = pd.DataFrame(reclassified_rows)
    write_csv(V2_DATA_DIR / "records_union_thematic_classified.csv", reclassified_rows)
    write_csv(
        V2_TABLES_DIR / "thematic_classification_evidence_scopus.csv",
        [
            row for row in evidence_rows
            if row["cohort"] in ("scopus_openalex", "scopus_only")
        ],
    )
    codebook_rows = []
    for dimension, codebook in (
        ("method", METHOD_CODEBOOK),
        ("application", APPLICATION_CODEBOOK),
    ):
        for label, rule in codebook.items():
            contextual = []
            contextual_exclusions = []
            for context_rule in rule.get("context_rules", ()):
                contextual.append(
                    " AND ".join(
                        "(" + " OR ".join(group) + ")"
                        for group in context_rule.get("all", ())
                    )
                )
                contextual_exclusions.extend(context_rule.get("exclude_terms", ()))
            codebook_rows.append({
                "dimension": dimension,
                "label": label,
                "display_label": rule["display_label"],
                "direct_terms": "; ".join(rule.get("direct_terms", ())),
                "context_rules": " | ".join(contextual),
                "excluded_terms": "; ".join(
                    list(rule.get("exclude_terms", ())) + contextual_exclusions
                ),
                "counting_note": rule["counting_note"],
            })
    write_csv(V2_TABLES_DIR / "thematic_codebook.csv", codebook_rows)
    write_csv(
        V2_TABLES_DIR / "thematic_codebook_methods.csv",
        [row for row in codebook_rows if row["dimension"] == "method"],
    )
    write_csv(
        V2_TABLES_DIR / "thematic_codebook_applications.csv",
        [row for row in codebook_rows if row["dimension"] == "application"],
    )
    scopus_df = df[df["cohort"].isin(["scopus_openalex", "scopus_only"])].copy()
    recalibration_rows = []
    for dimension, labels, previous_column, revised_column in (
        (
            "method", list(METHOD_CODEBOOK) + ["other_ai_method"],
            "methods_pre_recalibration", "methods",
        ),
        (
            "application", list(APPLICATION_CODEBOOK) + ["other_application"],
            "applications_pre_recalibration", "applications",
        ),
    ):
        for label in labels:
            previous = scopus_df[previous_column].fillna("").map(
                lambda value: label in set(split_semicolon(value))
            )
            revised = scopus_df[revised_column].fillna("").map(
                lambda value: label in set(split_semicolon(value))
            )
            recalibration_rows.append({
                "dimension": dimension,
                "label": label,
                "records_before": int(previous.sum()),
                "records_after": int(revised.sum()),
                "records_added": int((revised & ~previous).sum()),
                "records_removed": int((previous & ~revised).sum()),
                "net_change": int(revised.sum() - previous.sum()),
            })
    write_csv(
        V2_TABLES_DIR / "thematic_recalibration_changes_scopus.csv",
        recalibration_rows,
    )
    cohort_summary = []
    for cohort, group in list(df.groupby("cohort")) + [("union", df)]:
        cohort_summary.append({
            "cohort": cohort, "records": len(group),
            "latin_affiliation_n": int(group["is_latin_affiliation"].sum()),
            "latin_affiliation_pct": round(group["is_latin_affiliation"].mean() * 100, 2),
            "latin_context_n": int(group["is_latin_context"].sum()),
            "oecd_affiliation_n": int(group["is_oecd_affiliation"].sum()),
            "g7_affiliation_n": int(group["is_g7_affiliation"].sum()),
            "abstract_coverage_pct": round(group["has_abstract"].mean() * 100, 2),
            "keyword_coverage_pct": round(group["has_keywords"].mean() * 100, 2),
            "authorship_coverage_pct": round(bool_series(group["full_authorship_available"]).mean() * 100, 2),
            "multi_author_pct": round((group["authors_count"] > 1).mean() * 100, 2),
            "scopus_citations_total": int(group["citations_scopus"].fillna(0).sum()),
            "openalex_citations_total": int(group["citations_openalex"].fillna(0).sum()),
        })
    write_csv(V2_TABLES_DIR / "cohort_summary.csv", cohort_summary)
    write_csv(V2_TABLES_DIR / "scopus_corpus_summary.csv", [{
        "records": len(scopus_df),
        "latin_affiliation_n": int(scopus_df["is_latin_affiliation"].sum()),
        "latin_affiliation_pct": round(scopus_df["is_latin_affiliation"].mean() * 100, 2),
        "latin_context_n": int(scopus_df["is_latin_context"].sum()),
        "oecd_affiliation_n": int(scopus_df["is_oecd_affiliation"].sum()),
        "g7_affiliation_n": int(scopus_df["is_g7_affiliation"].sum()),
        "abstract_coverage_pct": round(scopus_df["has_abstract"].mean() * 100, 2),
        "keyword_coverage_pct": round(scopus_df["has_keywords"].mean() * 100, 2),
        "authorship_coverage_pct": round(
            bool_series(scopus_df["full_authorship_available"]).mean() * 100, 2
        ),
        "multi_author_pct": round((scopus_df["authors_count"] > 1).mean() * 100, 2),
        "scopus_citations_total": int(scopus_df["citations_scopus"].fillna(0).sum()),
    }])
    yearly = df.groupby(["year", "cohort"], dropna=False).size().reset_index(name="records")
    yearly.to_csv(V2_TABLES_DIR / "publications_by_year_cohort.csv", index=False)
    scopus_yearly = scopus_df.groupby("year", dropna=False).size().reset_index(name="records")
    scopus_yearly.to_csv(V2_TABLES_DIR / "publications_by_year_scopus.csv", index=False)
    doc_types = df.groupby(["document_type", "cohort"]).size().reset_index(name="records")
    doc_types.to_csv(V2_TABLES_DIR / "document_types_by_cohort.csv", index=False)
    scopus_doc_types = scopus_df.groupby("document_type").size().reset_index(name="records")
    scopus_doc_types.to_csv(V2_TABLES_DIR / "document_types_scopus.csv", index=False)
    metadata_rows = []
    for (cohort, doc_type), group in df.groupby(["cohort", "document_type"]):
        metadata_rows.append({
            "cohort": cohort, "document_type": doc_type, "records": len(group),
            "abstract_coverage_pct": round(group["has_abstract"].mean() * 100, 2),
            "keyword_coverage_pct": round(group["has_keywords"].mean() * 100, 2),
            "authorship_coverage_pct": round(bool_series(group["full_authorship_available"]).mean() * 100, 2),
            "geography_coverage_pct": round((~bool_series(group["missing_affiliation_geography"])).mean() * 100, 2),
        })
    write_csv(V2_TABLES_DIR / "metadata_coverage.csv", metadata_rows)

    method_rows, app_rows = [], []
    for cohort, group in df.groupby("cohort"):
        for label, count in explode_counter(group, "methods").most_common():
            method_rows.append({"cohort": cohort, "method": label, "records": count, "within_cohort_pct": round(count / len(group) * 100, 2)})
        for label, count in explode_counter(group, "applications").most_common():
            app_rows.append({"cohort": cohort, "application": label, "records": count, "within_cohort_pct": round(count / len(group) * 100, 2)})
    write_csv(V2_TABLES_DIR / "methods_by_cohort.csv", method_rows)
    write_csv(V2_TABLES_DIR / "applications_by_cohort.csv", app_rows)
    scopus_method_rows = [
        {
            "method": label,
            "records": count,
            "within_scopus_pct": round(count / len(scopus_df) * 100, 2),
        }
        for label, count in explode_counter(scopus_df, "methods").most_common()
    ]
    scopus_application_rows = [
        {
            "application": label,
            "records": count,
            "within_scopus_pct": round(count / len(scopus_df) * 100, 2),
        }
        for label, count in explode_counter(scopus_df, "applications").most_common()
    ]
    write_csv(V2_TABLES_DIR / "methods_scopus.csv", scopus_method_rows)
    write_csv(V2_TABLES_DIR / "applications_scopus.csv", scopus_application_rows)

    author_df = pd.DataFrame(authorships)
    if not author_df.empty:
        unique_authors = author_df.drop_duplicates(["record_id", "author_position", "author_name"])
        union_author_counts = (
            unique_authors.groupby("author_name")["record_id"].nunique().sort_values(ascending=False).head(50)
        )
        union_author_counts.rename("records").reset_index().to_csv(
            V2_TABLES_DIR / "top_authors_union.csv", index=False
        )
        scopus_ids = set(scopus_df["record_id"])
        scopus_authors = unique_authors[unique_authors["record_id"].isin(scopus_ids)]
        author_counts = (
            scopus_authors.groupby("author_name")["record_id"].nunique().sort_values(ascending=False).head(50)
        )
        author_counts.rename("records").reset_index().to_csv(V2_TABLES_DIR / "top_authors.csv", index=False)
        record_authors = scopus_authors.groupby("record_id")["author_name"].apply(
            lambda values: sorted(set(v for v in values if v))
        )
        edges = Counter()
        for values in record_authors:
            edges.update(itertools.combinations(values, 2))
        write_csv(V2_TABLES_DIR / "coauthor_edges.csv", [
            {"author_1": left, "author_2": right, "records": count}
            for (left, right), count in edges.most_common()
        ], ["author_1", "author_2", "records"])

    scopus_results = generate_scopus_results(df)
    build_figures(df)

    summary = {
        "primary_corpus": "scopus",
        "primary_records": len(scopus_df),
        "union": len(df),
        "scopus_openalex": int((df["cohort"] == "scopus_openalex").sum()),
        "scopus_only": int((df["cohort"] == "scopus_only").sum()),
        "openalex_only": int((df["cohort"] == "openalex_only").sum()),
        "scopus_total": int(df["cohort"].isin(["scopus_openalex", "scopus_only"]).sum()),
        "scopus_latin_affiliation": int(scopus_df["is_latin_affiliation"].sum()),
        "scopus_latin_context": int(scopus_df["is_latin_context"].sum()),
        "scopus_oecd_affiliation": int(scopus_df["is_oecd_affiliation"].sum()),
        "scopus_g7_affiliation": int(scopus_df["is_g7_affiliation"].sum()),
        "scopus_abstract_coverage_pct": round(scopus_df["has_abstract"].mean() * 100, 1),
        "scopus_keyword_coverage_pct": round(scopus_df["has_keywords"].mean() * 100, 1),
        "scopus_authorship_coverage_pct": round(
            bool_series(scopus_df["full_authorship_available"]).mean() * 100, 1
        ),
        "scopus_multi_author_pct": round((scopus_df["authors_count"] > 1).mean() * 100, 1),
        "latin_affiliation": int(df["is_latin_affiliation"].sum()),
        "latin_context": int(df["is_latin_context"].sum()),
        "oecd_affiliation": int(df["is_oecd_affiliation"].sum()),
        "abstract_coverage_pct": round(df["has_abstract"].mean() * 100, 1),
        "keyword_coverage_pct": round(df["has_keywords"].mean() * 100, 1),
        "authorship_coverage_pct": round(bool_series(df["full_authorship_available"]).mean() * 100, 1),
        "multi_author_pct": round((df["authors_count"] > 1).mean() * 100, 1),
        "coauthorship_publishable": bool(bool_series(df["full_authorship_available"]).mean() >= 0.95),
    }
    summary.update(scopus_results)
    write_json(V2_OUTPUT_DIR / "analysis_summary.json", summary)
    write_latex_table(
        V2_TABLES_DIR / "table_cohort_summary.tex",
        ["Cohorte", "Registros", "Afiliación LA", "Contexto LA", "Resúmenes (\\%)", "Autores (\\%)"],
        [[r["cohort"], r["records"], r["latin_affiliation_n"], r["latin_context_n"], r["abstract_coverage_pct"], r["authorship_coverage_pct"]] for r in cohort_summary],
        "lrrrrr",
    )
    print(json.dumps(summary, indent=2))


def command_analyze_openalex_partial(args: argparse.Namespace) -> None:
    """Audit an incomplete relevance-ranked OpenAlex prefix without publishing it."""
    ensure_directories()
    config = load_config()
    retrieved_at = utc_now()
    baseline_openalex = dedupe_records(read_csv(V2_DATA_DIR / "openalex_search_raw.csv"), "openalex")
    scopus = dedupe_records(read_csv(V2_DATA_DIR / "scopus_search_enriched.csv"), "scopus")
    if not baseline_openalex or not scopus:
        raise RuntimeError("Run the synchronized searches before the partial sensitivity audit")
    unit = normalize_openalex_search_unit(
        config["openalex_searches"][args.query_index - 1], args.query_index,
    )
    state = load_openalex_query_cache(
        args.query_index,
        retrieved_at,
        query=unit["query"],
        config=config,
        query_name=unit["name"],
    )
    query_rows = state["rows"]
    if not query_rows:
        raise RuntimeError("No cached records for OpenAlex query %d" % args.query_index)

    reported = int(state["reported_results"])
    retrieved = len(query_rows)
    cutoffs = list(range(0, retrieved + 1, args.step))
    if not cutoffs or cutoffs[-1] != retrieved:
        cutoffs.append(retrieved)

    sensitivity_rows = []
    for cutoff in cutoffs:
        openalex = dedupe_records(baseline_openalex + query_rows[:cutoff], "openalex")
        openalex_included = []
        for source_row in openalex:
            row = dict(source_row)
            row.update(screen_record(row, config["eligible_document_types"]))
            if row["screening_auto"] != "include":
                continue
            row["record_id"] = row["source_record_id"]
            row["cohort"] = "openalex_diagnostic"
            openalex_included.append(add_derived_fields(row))
        oa_latin = sum(bool(row["is_latin_affiliation"]) for row in openalex_included)
        oa_context = sum(bool(row["is_latin_context"]) for row in openalex_included)
        sensitivity_rows.append({
            "q2_prefix_records": cutoff,
            "q2_completion_pct": round(cutoff / reported * 100, 2) if reported else 0,
            "openalex_unique_retrieved": len(openalex),
            "openalex_screened_core": len(openalex_included),
            "openalex_latin_affiliation_n": oa_latin,
            "openalex_latin_affiliation_pct": round(oa_latin / len(openalex_included) * 100, 2) if openalex_included else 0,
            "openalex_latin_context_n": oa_context,
        })

    final_openalex = dedupe_records(baseline_openalex + query_rows, "openalex")
    final_snapshot = build_coverage_snapshot(scopus, final_openalex, config)
    final_records = final_snapshot["records"]
    primary_analysis = json.loads((V2_OUTPUT_DIR / "analysis_summary.json").read_text(encoding="utf-8"))
    primary_build = json.loads((V2_DATA_DIR / "build_summary.json").read_text(encoding="utf-8"))
    primary = dict(sensitivity_rows[0])
    primary.update({
        "scopus_openalex": primary_analysis["scopus_openalex"],
        "scopus_only": primary_analysis["scopus_only"],
        "openalex_only": primary_analysis["openalex_only"],
        "union": primary_analysis["union"],
        "latin_affiliation_n": primary_analysis["latin_affiliation"],
        "latin_context_n": primary_analysis["latin_context"],
    })
    provisional = dict(sensitivity_rows[-1])
    provisional.update({
        "scopus_openalex": sum(row["cohort"] == "scopus_openalex" for row in final_records),
        "scopus_only": sum(row["cohort"] == "scopus_only" for row in final_records),
        "openalex_only": sum(row["cohort"] == "openalex_only" for row in final_records),
        "union": len(final_records),
        "latin_affiliation_n": sum(bool(row["is_latin_affiliation"]) for row in final_records),
        "latin_context_n": sum(bool(row["is_latin_context"]) for row in final_records),
    })
    summary = {
        "status": "interim_relevance_ranked_prefix",
        "included_in_primary_analysis": False,
        "reason_excluded": (
            "OpenAlex search results are relevance-ranked; a prefix is not an unbiased sample "
            "of the complete Boolean query."
        ),
        "query_index": args.query_index,
        "query_reported_results": reported,
        "query_cached_results": retrieved,
        "query_completion_pct": round(retrieved / reported * 100, 2) if reported else 0,
        "query_cache_complete": bool(state["complete"]),
        "primary_completed_units": primary,
        "provisional_with_partial_prefix": provisional,
        "provisional_delta": {
            key: provisional[key] - primary[key]
            for key in (
                "openalex_unique_retrieved", "openalex_screened_core", "scopus_openalex",
                "scopus_only", "openalex_only", "union", "latin_affiliation_n", "latin_context_n",
            )
        },
    }
    write_csv(V2_TABLES_DIR / "openalex_partial_sensitivity.csv", sensitivity_rows)
    write_json(V2_OUTPUT_DIR / "openalex_partial_analysis_summary.json", summary)

    table_rows = []
    for row in sensitivity_rows:
        table_rows.append([
            row["q2_prefix_records"], row["q2_completion_pct"],
            row["openalex_unique_retrieved"], row["openalex_screened_core"],
            row["openalex_latin_affiliation_n"], row["openalex_latin_affiliation_pct"],
            row["openalex_latin_context_n"],
        ])
    write_latex_table(
        V2_TABLES_DIR / "table_openalex_partial_sensitivity.tex",
        ["Prefijo Q2", "Completitud (\\%)", "Únicos OA", "Elegibles OA", "Afiliación LA", "LA (\\%)", "Contexto LA"],
        table_rows, "rrrrrrr",
    )

    os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".cache" / "matplotlib"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    frame = pd.DataFrame(sensitivity_rows)
    fig, left = plt.subplots(figsize=(9, 5))
    left.plot(frame["q2_completion_pct"], frame["openalex_screened_core"], marker="o", color="#2563EB", label="Elegibles OpenAlex")
    left.set_xlabel("Consulta 2 recuperada (%)")
    left.set_ylabel("Registros elegibles provisionales")
    right = left.twinx()
    right.plot(frame["q2_completion_pct"], frame["openalex_latin_affiliation_pct"], marker="^", color="#B91C1C", label="Afiliación LA")
    right.set_ylabel("Afiliación latinoamericana en elegibles OA (%)")
    handles_left, labels_left = left.get_legend_handles_labels()
    handles_right, labels_right = right.get_legend_handles_labels()
    left.legend(handles_left + handles_right, labels_left + labels_right, frameon=False, loc="best")
    left.set_title("Auditoría interina del prefijo de OpenAlex (no incorporado al corpus)")
    fig.tight_layout()
    fig.savefig(V2_FIGURES_DIR / "openalex_partial_sensitivity.png", dpi=220)
    plt.close(fig)

    # Persist only the final in-memory diagnostic cohort, separate from primary data.
    write_csv(V2_DATA_DIR / "records_union_partial_diagnostic.csv", final_snapshot["records"])
    print(json.dumps(summary, indent=2))


def binary_metrics(tp: float, fp: float, fn: float, tn: float) -> Dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else None
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
        "n": tp + fp + fn + tn,
    }


def command_audit_validation_calibration(args: argparse.Namespace) -> None:
    """Reapply current rules to round 1 without calling it independent validation."""
    config = load_config()
    input_path = Path(args.input)
    rows = read_csv(input_path)
    if not rows:
        raise RuntimeError("Round 1 adjudicated validation is missing: %s" % input_path)
    recalibrated = []
    for original in rows:
        row = dict(original)
        result = screen_record(row, config["eligible_document_types"])
        for field in ("screening_auto", "screening_reason_primary", "methods", "applications"):
            row["precalibration_" + field] = row.get(field, "")
            row["recalibrated_" + field] = result[field]
        recalibrated.append(row)

    probability_rows = [
        row for row in recalibrated
        if text(row.get("include_in_metrics")).lower() in ("true", "1", "yes")
    ]
    targeted_rows = [row for row in recalibrated if row not in probability_rows]

    def confusion(items: Sequence[Dict[str, Any]], weighted: bool = False) -> Dict[str, Any]:
        tp = fp = fn = tn = 0.0
        for row in items:
            predicted = text(row.get("recalibrated_screening_auto")).lower() == "include"
            observed = text(row.get("manual_eligibility")).lower() == "include"
            weight = float(text(row.get("sample_weight")) or 1) if weighted else 1.0
            if predicted and observed:
                tp += weight
            elif predicted:
                fp += weight
            elif observed:
                fn += weight
            else:
                tn += weight
        return binary_metrics(tp, fp, fn, tn)

    manually_included = [
        row for row in recalibrated if text(row.get("manual_eligibility")).lower() == "include"
    ]

    def label_summary(auto_field: str, manual_field: str, labels: Sequence[str]) -> Dict[str, Any]:
        exact = 0
        jaccards = []
        per_label = {}
        for row in manually_included:
            predicted = set(split_semicolon(row.get(auto_field)))
            observed = set(split_semicolon(row.get(manual_field)))
            exact += predicted == observed
            union = predicted | observed
            jaccards.append(len(predicted & observed) / len(union) if union else 1.0)
        for label in labels:
            tp = fp = fn = 0
            for row in manually_included:
                predicted = label in set(split_semicolon(row.get(auto_field)))
                observed = label in set(split_semicolon(row.get(manual_field)))
                tp += predicted and observed
                fp += predicted and not observed
                fn += observed and not predicted
            per_label[label] = {
                "tp": tp, "fp": fp, "fn": fn,
                "precision": round(tp / (tp + fp), 4) if tp + fp else None,
                "recall": round(tp / (tp + fn), 4) if tp + fn else None,
            }
        return {
            "n_manual_includes": len(manually_included),
            "exact_match_n": exact,
            "exact_match_pct": round(exact / len(manually_included) * 100, 1) if manually_included else None,
            "mean_jaccard": round(sum(jaccards) / len(jaccards), 4) if jaccards else None,
            "per_label": per_label,
        }

    metrics = {
        "status": "calibration_resubstitution_only",
        "independent_holdout": False,
        "valid_for_final_performance_claims": False,
        "eligibility_weighted_probability_sample": confusion(probability_rows, weighted=True),
        "eligibility_unweighted_probability_sample": confusion(probability_rows),
        "targeted_risk_audit": confusion(targeted_rows),
        "methods": label_summary(
            "recalibrated_methods", "manual_methods", list(METHOD_PATTERNS) + ["other_ai_method"],
        ),
        "applications": label_summary(
            "recalibrated_applications", "manual_applications", list(APPLICATION_PATTERNS) + ["other_application"],
        ),
        "note": (
            "The same 50 decisions informed rule revision. These values describe calibration fit, "
            "not independent post-calibration performance; use the disjoint round 2 holdout for that claim."
        ),
    }
    output_rows = Path(args.output_records)
    write_csv(output_rows, recalibrated)
    write_json(Path(args.output_metrics), metrics)
    write_csv(V2_TABLES_DIR / "validation_round1_recalibration_metrics.csv", [
        {"metric": "weighted_probability_sample", **metrics["eligibility_weighted_probability_sample"]},
        {"metric": "unweighted_probability_sample", **metrics["eligibility_unweighted_probability_sample"]},
        {"metric": "targeted_risk_audit", **metrics["targeted_risk_audit"]},
    ])
    print(json.dumps(metrics, indent=2))


def command_apply_validation(args: argparse.Namespace) -> None:
    input_path = Path(args.input)
    validation = read_validation_input(input_path)
    if not validation:
        raise RuntimeError("Validation input is empty: %s" % input_path)
    if "screening_auto" not in validation[0]:
        canonical = read_csv(V2_DATA_DIR / "validation_records.csv")
        if not canonical:
            raise RuntimeError("Canonical validation file is missing")
        reviewer_by_id = {text(row.get("review_id")): row for row in validation}
        canonical_ids = {text(row.get("review_id")) for row in canonical}
        if set(reviewer_by_id) != canonical_ids:
            raise RuntimeError("Reviewer file review_id values do not match the canonical sample")
        editable = [
            "reviewer_id", "review_date", "manual_eligibility", "manual_exclusion_reason",
            "manual_latin_affiliation", "manual_latin_context", "manual_methods",
            "manual_applications", "manual_match_decision", "review_confidence",
            "evidence_checked", "adjudication_notes",
        ]
        merged_validation = []
        for row in canonical:
            merged = dict(row)
            reviewer_row = reviewer_by_id[text(row.get("review_id"))]
            for field in editable:
                merged[field] = reviewer_row.get(field, "")
            merged_validation.append(merged)
        validation = merged_validation
    completed = [row for row in validation if text(row.get("manual_eligibility")).lower() in ("include", "exclude")]
    if len(completed) != len(validation) and not args.allow_partial:
        raise RuntimeError("Validation is incomplete: %d/%d decisions. Use --allow-partial only for an interim audit." % (len(completed), len(validation)))
    exclusion_reasons = {
        "ineligible_type", "pure_cyber", "no_accounting_anchor", "no_ai_anchor",
        "duplicate", "insufficient_metadata",
    }
    geography_values = {"true", "false", "uncertain"}
    match_values = {"accept", "reject", "not_applicable"}
    confidence_values = {"high", "medium", "low"}
    method_values = set(METHOD_PATTERNS) | {"other_ai_method"}
    application_values = set(APPLICATION_PATTERNS) | {"other_application"}
    errors = []
    for row in completed:
        record_id = text(row.get("record_id"))
        eligibility = text(row.get("manual_eligibility")).lower()
        reason = text(row.get("manual_exclusion_reason")).lower()
        if not text(row.get("reviewer_id")):
            errors.append("%s: missing reviewer_id" % record_id)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text(row.get("review_date"))):
            errors.append("%s: review_date must be YYYY-MM-DD" % record_id)
        for field in ("manual_latin_affiliation", "manual_latin_context"):
            if text(row.get(field)).lower() not in geography_values:
                errors.append("%s: invalid %s" % (record_id, field))
        if text(row.get("manual_match_decision")).lower() not in match_values:
            errors.append("%s: invalid manual_match_decision" % record_id)
        if text(row.get("review_confidence")).lower() not in confidence_values:
            errors.append("%s: invalid review_confidence" % record_id)
        if not text(row.get("evidence_checked")):
            errors.append("%s: missing evidence_checked" % record_id)
        manual_methods = set(split_semicolon(row.get("manual_methods")))
        manual_applications = set(split_semicolon(row.get("manual_applications")))
        if not manual_methods.issubset(method_values):
            errors.append("%s: invalid manual_methods %s" % (record_id, sorted(manual_methods - method_values)))
        if not manual_applications.issubset(application_values):
            errors.append("%s: invalid manual_applications %s" % (record_id, sorted(manual_applications - application_values)))
        if eligibility == "include":
            if reason:
                errors.append("%s: exclusion reason must be blank when included" % record_id)
            if not manual_methods or not manual_applications:
                errors.append("%s: included records require method and application labels" % record_id)
        else:
            if reason not in exclusion_reasons:
                errors.append("%s: invalid or missing exclusion reason" % record_id)
            if manual_methods or manual_applications:
                errors.append("%s: excluded records must leave method/application labels blank" % record_id)
        has_match_candidate = bool(text(row.get("match_candidate_title")) or text(row.get("match_candidate_doi")))
        match_decision = text(row.get("manual_match_decision")).lower()
        if has_match_candidate and match_decision == "not_applicable":
            errors.append("%s: match candidate requires accept or reject" % record_id)
        if not has_match_candidate and match_decision != "not_applicable":
            errors.append("%s: no match candidate; use not_applicable" % record_id)
        note_required = (
            text(row.get("review_confidence")).lower() == "low"
            or "uncertain" in {
                text(row.get("manual_latin_affiliation")).lower(),
                text(row.get("manual_latin_context")).lower(),
            }
            or "other_ai_method" in manual_methods
            or "other_application" in manual_applications
            or text(row.get("manual_match_decision")).lower() == "reject"
            or eligibility != ("include" if text(row.get("screening_auto")).lower() == "include" else "exclude")
        )
        if note_required and not text(row.get("adjudication_notes")):
            errors.append("%s: adjudication_notes required for this decision" % record_id)
    if errors and not args.allow_partial:
        raise RuntimeError("Validation fields failed checks:\n- " + "\n- ".join(errors[:25]))
    probability_rows = [
        row for row in completed
        if text(row.get("include_in_metrics")).lower() in ("true", "1", "yes")
    ]
    targeted_rows = [row for row in completed if row not in probability_rows]

    def confusion(rows: Sequence[Dict[str, Any]], weighted: bool = False) -> Dict[str, Any]:
        tp = fp = fn = tn = 0.0
        for row in rows:
            predicted = text(row.get("screening_auto")).lower() == "include"
            observed = text(row.get("manual_eligibility")).lower() == "include"
            weight = float(text(row.get("sample_weight")) or 1) if weighted else 1.0
            if predicted and observed:
                tp += weight
            elif predicted and not observed:
                fp += weight
            elif not predicted and observed:
                fn += weight
            else:
                tn += weight
        return binary_metrics(tp, fp, fn, tn)

    unweighted = confusion(probability_rows)
    weighted = confusion(probability_rows, weighted=True)
    targeted = confusion(targeted_rows)

    manually_included = [
        row for row in completed if text(row.get("manual_eligibility")).lower() == "include"
    ]

    def classification_summary(auto_field: str, manual_field: str, labels: Sequence[str]) -> Dict[str, Any]:
        exact = 0
        jaccards = []
        per_label = {}
        for row in manually_included:
            predicted = set(split_semicolon(row.get(auto_field)))
            observed = set(split_semicolon(row.get(manual_field)))
            exact += predicted == observed
            union = predicted | observed
            jaccards.append(len(predicted & observed) / len(union) if union else 1.0)
        for label in labels:
            tp = fp = fn = 0
            for row in manually_included:
                predicted = label in set(split_semicolon(row.get(auto_field)))
                observed = label in set(split_semicolon(row.get(manual_field)))
                tp += predicted and observed
                fp += predicted and not observed
                fn += observed and not predicted
            per_label[label] = {
                "tp": tp, "fp": fp, "fn": fn,
                "precision": round(tp / (tp + fp), 4) if tp + fp else None,
                "recall": round(tp / (tp + fn), 4) if tp + fn else None,
            }
        return {
            "n_manual_includes": len(manually_included),
            "exact_match_n": exact,
            "exact_match_pct": round(exact / len(manually_included) * 100, 1) if manually_included else None,
            "mean_jaccard": round(sum(jaccards) / len(jaccards), 4) if jaccards else None,
            "per_label": per_label,
        }

    def geography_summary(auto_field: str, manual_field: str) -> Dict[str, Any]:
        decided = [row for row in completed if text(row.get(manual_field)).lower() in ("true", "false")]
        disagreements = [
            text(row.get("review_id")) for row in decided
            if text(row.get(auto_field)).lower() != text(row.get(manual_field)).lower()
        ]
        return {
            "n": len(decided), "agreements": len(decided) - len(disagreements),
            "agreement_pct": round((len(decided) - len(disagreements)) / len(decided) * 100, 1) if decided else None,
            "disagreement_review_ids": disagreements,
        }

    eligibility_disagreements = [
        text(row.get("review_id")) for row in completed
        if (text(row.get("screening_auto")).lower() == "include")
        != (text(row.get("manual_eligibility")).lower() == "include")
    ]
    match_agreements = 0
    for row in completed:
        predicted = "accept" if text(row.get("match_status")).lower() == "accepted" else "not_applicable"
        match_agreements += predicted == text(row.get("manual_match_decision")).lower()
    metrics = {
        "validation_round": 2 if all(text(row.get("review_id")).startswith("R2V") for row in completed) else 1,
        "independent_holdout": all(text(row.get("review_id")).startswith("R2V") for row in completed),
        "eligibility": weighted,
        "eligibility_weighted_probability_sample": weighted,
        "eligibility_unweighted_probability_sample": unweighted,
        "targeted_risk_audit": targeted,
        "completed": len(completed),
        "total": len(validation),
        "manual_eligibility_counts": dict(Counter(
            text(row.get("manual_eligibility")).lower() for row in completed
        )),
        "manual_exclusion_reason_counts": dict(Counter(
            text(row.get("manual_exclusion_reason")).lower()
            for row in completed if text(row.get("manual_eligibility")).lower() == "exclude"
        )),
        "probability_sample_completed": len(probability_rows),
        "targeted_audit_completed": len(targeted_rows),
        "single_reviewer": True,
        "eligibility_disagreement_review_ids": eligibility_disagreements,
        "methods": classification_summary("methods", "manual_methods", list(METHOD_PATTERNS) + ["other_ai_method"]),
        "applications": classification_summary(
            "applications", "manual_applications", list(APPLICATION_PATTERNS) + ["other_application"],
        ),
        "latin_affiliation": geography_summary("is_latin_affiliation", "manual_latin_affiliation"),
        "latin_context": geography_summary("is_latin_context", "manual_latin_context"),
        "matching": {
            "n": len(completed), "agreements": match_agreements,
            "agreement_pct": round(match_agreements / len(completed) * 100, 1) if completed else None,
        },
        "note": (
            "Targeted-risk rows are excluded from aggregate screening metrics. "
            "Weighted recall is prevalence-sensitive because random strata have unequal sampling weights; "
            "weighted and unweighted estimates are reported together."
        ),
    }
    records = read_csv(V2_DATA_DIR / "records_union.csv")
    manual_by_id = {row["record_id"]: row for row in completed}
    adjudicated = []
    for row in records:
        manual = manual_by_id.get(row["record_id"])
        row = dict(row)
        # Final fields must remain complete for records outside the validation
        # sample; manual decisions only override the corresponding auto value.
        for source, target in (
            ("is_latin_affiliation", "is_latin_affiliation_final"),
            ("is_latin_context", "is_latin_context_final"),
            ("methods", "methods_final"),
            ("applications", "applications_final"),
        ):
            row[target] = row.get(source, "")
        row["screening_final"] = text(manual.get("manual_eligibility")) if manual else row.get("screening_auto", "")
        row["analysis_included_final"] = row["screening_final"] != "exclude"
        if manual:
            for source, target in (
                ("manual_latin_affiliation", "is_latin_affiliation_final"),
                ("manual_latin_context", "is_latin_context_final"),
                ("manual_methods", "methods_final"),
                ("manual_applications", "applications_final"),
            ):
                row[target] = text(manual.get(source)) or row.get(target.replace("_final", ""), "")
            row["adjudication_notes"] = manual.get("adjudication_notes", "")
        adjudicated.append(row)
    write_csv(V2_DATA_DIR / "records_union_adjudicated.csv", adjudicated)
    write_csv(V2_DATA_DIR / "validation_records_adjudicated.csv", validation)
    write_json(V2_OUTPUT_DIR / "validation_metrics.json", metrics)
    write_csv(V2_TABLES_DIR / "validation_metrics.csv", [
        {"metric": "eligibility_weighted_probability_sample", **weighted},
        {"metric": "eligibility_unweighted_probability_sample", **unweighted},
        {"metric": "targeted_risk_audit", **targeted},
    ])
    print(json.dumps(metrics, indent=2))


def command_verify(args: argparse.Namespace) -> None:
    config = load_config()
    records = read_csv(V2_DATA_DIR / "records_union.csv")
    validation = read_csv(V2_DATA_DIR / "validation_records.csv")
    matches = read_csv(V2_DATA_DIR / "database_matches.csv")
    if not records:
        raise RuntimeError("No Version 2 union records")
    ids = [row["record_id"] for row in records]
    if len(ids) != len(set(ids)):
        raise AssertionError("record_id is not unique")
    allowed = {"scopus_openalex", "scopus_only", "openalex_only"}
    cohorts = {row["cohort"] for row in records}
    if not cohorts.issubset(allowed):
        raise AssertionError("Unexpected cohorts: %s" % sorted(cohorts - allowed))
    scopus_total = sum(row["cohort"] in ("scopus_openalex", "scopus_only") for row in records)
    search_log = json.loads((V2_DATA_DIR / "scopus_search_log.json").read_text(encoding="utf-8"))
    if search_log.get("mode") == "live":
        extension = next(
            (tier for tier in search_log.get("tiers", []) if tier.get("tier") == "controlled_domain_extension"),
            None,
        )
        if extension is None or int(extension.get("retrieved_results", 0)) < int(config["scopus_controlled_extension_records"]):
            raise AssertionError("Controlled Scopus extension is incomplete")
    if len(validation) > int(config["validation_cap"]):
        raise AssertionError("Validation cap exceeded")
    accepted_oa = [row["openalex_record_id"] for row in matches if row["match_status"] == "accepted"]
    if len(accepted_oa) != len(set(accepted_oa)):
        raise AssertionError("An OpenAlex record was accepted for multiple Scopus records")
    for row in records:
        if not row.get("title") or not row.get("year") or not row.get("document_type"):
            raise AssertionError("Core metadata missing for %s" % row["record_id"])
    generated_files = sorted(
        path
        for base in (V2_DATA_DIR, V2_OUTPUT_DIR, V2_MANUSCRIPT_DIR)
        for path in base.rglob("*")
        if path.is_file() and path.suffix.lower() in (".csv", ".json", ".tex", ".bib", ".pdf", ".png")
    )
    manifest = {
        "verified_at": utc_now(), "config_sha256": sha256_file(CONFIG_PATH),
        "records_union": len(records), "scopus_total": scopus_total,
        "validation_records": len(validation),
        "cohort_counts": dict(Counter(row["cohort"] for row in records)),
        "files": [{"path": str(path.relative_to(ROOT)), "sha256": sha256_file(path), "bytes": path.stat().st_size} for path in generated_files],
    }
    write_json(V2_DIR / "execution_manifest.json", manifest)
    print(json.dumps({key: value for key, value in manifest.items() if key != "files"}, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    scopus = subparsers.add_parser("search-scopus")
    scopus.add_argument("--sleep", type=float, default=0.15)
    scopus.set_defaults(func=command_search_scopus)
    openalex = subparsers.add_parser("search-openalex")
    openalex.add_argument(
        "--max-openalex-per-query", type=int, default=0,
        help="Safety cap per Boolean query; 0 retrieves until the cursor is exhausted",
    )
    openalex.set_defaults(func=command_search_openalex)
    recover = subparsers.add_parser("recover-openalex-cache")
    recover.add_argument("--completed-queries", type=int, default=1)
    recover.set_defaults(func=command_recover_openalex)
    bootstrap = subparsers.add_parser("bootstrap")
    bootstrap.set_defaults(func=command_bootstrap)
    build = subparsers.add_parser("build")
    build.set_defaults(func=command_build)
    analyze = subparsers.add_parser("analyze")
    analyze.set_defaults(func=command_analyze)
    partial = subparsers.add_parser("analyze-openalex-partial")
    partial.add_argument("--query-index", type=int, default=2)
    partial.add_argument("--step", type=int, default=5000)
    partial.set_defaults(func=command_analyze_openalex_partial)
    validation = subparsers.add_parser("apply-validation")
    validation.add_argument("--input", default=str(V2_DATA_DIR / "validation_records_for_reviewer.csv"))
    validation.add_argument("--allow-partial", action="store_true")
    validation.set_defaults(func=command_apply_validation)
    calibration = subparsers.add_parser("audit-validation-calibration")
    calibration.add_argument(
        "--input",
        default=str(V2_DATA_DIR / "validation_archive" / "round1" / "validation_records_adjudicated.csv"),
    )
    calibration.add_argument(
        "--output-records",
        default=str(V2_DATA_DIR / "validation_archive" / "round1" / "validation_records_recalibrated.csv"),
    )
    calibration.add_argument(
        "--output-metrics",
        default=str(V2_OUTPUT_DIR / "validation_round1_recalibration.json"),
    )
    calibration.set_defaults(func=command_audit_validation_calibration)
    verify = subparsers.add_parser("verify")
    verify.set_defaults(func=command_verify)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
