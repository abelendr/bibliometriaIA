#!/usr/bin/env python
"""Scopus-primary results, robust citation sensitivity, and reviewer files."""

from __future__ import annotations

import itertools
import json
import math
import os
import random
import re
import textwrap
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import networkx as nx
import pandas as pd

from v2_common import (
    APPLICATION_CODEBOOK,
    APPLICATION_PATTERNS,
    G7_CODES,
    LATIN_AMERICA,
    METHOD_CODEBOOK,
    METHOD_PATTERNS,
    OECD_CODES,
    V2_DATA_DIR,
    V2_FIGURES_DIR,
    V2_MANUSCRIPT_DIR,
    V2_OUTPUT_DIR,
    V2_TABLES_DIR,
    split_semicolon,
    write_csv,
    write_json,
)


SCOPUS_COHORTS = {"scopus_openalex", "scopus_only"}
PERIOD_ORDER = ["2014-2017", "2018-2021", "2022-2024", "2025-2026"]
REGION_ORDER = ["latin_america", "oecd_g7", "other", "not_determined"]
REGION_LABELS = {
    "latin_america": "América Latina",
    "oecd_g7": "OCDE/G7",
    "other": "Otros países",
    "not_determined": "No determinada",
}
EVOLUTION_KEYWORD_CANONICAL = {
    "fraud": "fraud detection",
    "financial fraud": "fraud detection",
    "financial statement fraud": "fraud detection",
}
LATIN_APPLICATION_COMPLETED_PATH = (
    V2_OUTPUT_DIR
    / "latin_application_validation_20260723"
    / "latin_application_validation_for_reviewer_completada.csv"
)
COUNTRY_NAMES = {
    "AE": "Emiratos Árabes Unidos", "AM": "Armenia", "AT": "Austria",
    "AU": "Australia", "AZ": "Azerbaiyán", "BA": "Bosnia y Herzegovina",
    "BD": "Bangladés", "BE": "Bélgica", "BG": "Bulgaria", "BH": "Baréin",
    "BN": "Brunéi", "BR": "Brasil", "BW": "Botsuana", "CA": "Canadá",
    "CH": "Suiza", "CL": "Chile", "CN": "China", "CO": "Colombia",
    "CR": "Costa Rica", "CY": "Chipre", "CZ": "Chequia", "DE": "Alemania",
    "DK": "Dinamarca", "EC": "Ecuador", "EE": "Estonia", "EG": "Egipto",
    "ES": "España", "ET": "Etiopía", "FI": "Finlandia", "FR": "Francia",
    "GB": "Reino Unido", "GH": "Ghana", "GR": "Grecia", "HK": "Hong Kong",
    "HR": "Croacia", "HU": "Hungría", "ID": "Indonesia", "IE": "Irlanda",
    "IL": "Israel", "IN": "India", "IQ": "Iraq", "IR": "Irán",
    "IT": "Italia", "JO": "Jordania", "JP": "Japón", "KE": "Kenia",
    "KR": "Corea del Sur", "KZ": "Kazajistán", "LB": "Líbano",
    "LT": "Lituania", "LU": "Luxemburgo", "LV": "Letonia",
    "MA": "Marruecos", "MK": "Macedonia del Norte", "MN": "Mongolia",
    "MO": "Macao", "MX": "México", "MY": "Malasia", "NG": "Nigeria",
    "NL": "Países Bajos", "NO": "Noruega", "NP": "Nepal", "OM": "Omán",
    "PE": "Perú", "PH": "Filipinas", "PK": "Pakistán", "PL": "Polonia",
    "PS": "Palestina", "PT": "Portugal", "QA": "Catar", "RO": "Rumania",
    "RU": "Rusia", "RW": "Ruanda", "SA": "Arabia Saudita", "SD": "Sudán",
    "SE": "Suecia", "SG": "Singapur", "SI": "Eslovenia",
    "SK": "Eslovaquia", "SS": "Sudán del Sur", "TH": "Tailandia",
    "TR": "Turquía", "TW": "Taiwán", "UA": "Ucrania",
    "US": "Estados Unidos", "UY": "Uruguay", "UZ": "Uzbekistán",
    "VE": "Venezuela", "VN": "Vietnam", "YE": "Yemen", "ZA": "Sudáfrica",
}
METHOD_LABELS = {
    label: rule["display_label"] for label, rule in METHOD_CODEBOOK.items()
}
METHOD_LABELS["other_ai_method"] = "Otro método de IA"
APPLICATION_LABELS = {
    label: rule["display_label"] for label, rule in APPLICATION_CODEBOOK.items()
}
APPLICATION_LABELS["other_application"] = "Otra aplicación"
KEYWORD_STOP_TERMS = {"article", "current", "human", "humans", "pressung"}
KEYWORD_NORMALIZATION = {
    "aprendizaje automatico": "machine learning",
    "aprendizaje automático": "machine learning",
    "aprendizado de maquina": "machine learning",
    "aprendizado de máquina": "machine learning",
    "aprendizaje profundo": "deep learning",
    "aprendizado profundo": "deep learning",
    "inteligencia artificial": "artificial intelligence",
    "inteligencia artificial ai": "artificial intelligence",
    "ia": "artificial intelligence",
    "mineria de datos": "data mining",
    "minería de datos": "data mining",
    "mineracao de dados": "data mining",
    "mineração de dados": "data mining",
    "procesamiento de lenguaje natural": "natural language processing",
    "processamento de linguagem natural": "natural language processing",
    "procesamiento del lenguaje natural": "natural language processing",
    "deteccion de fraude": "fraud detection",
    "detección de fraude": "fraud detection",
    "deteccao de fraude": "fraud detection",
    "detecção de fraude": "fraud detection",
    "fraude financiero": "financial fraud",
    "fraude financeiro": "financial fraud",
    "fraude en estados financieros": "financial statement fraud",
    "estados financieros": "financial statements",
    "demonstracoes financeiras": "financial statements",
    "demonstrações financeiras": "financial statements",
    "auditoria forense": "forensic auditing",
    "auditoría forense": "forensic auditing",
    "contabilidad forense": "forensic accounting",
    "contabilidade forense": "forensic accounting",
    "control interno": "internal control",
    "controle interno": "internal control",
    "corrupcion": "corruption",
    "corrupción": "corruption",
    "corrupcao": "corruption",
    "corrupção": "corruption",
    "lavado de activos": "money laundering",
    "lavado de dinero": "money laundering",
    "lavagem de dinheiro": "money laundering",
    "evasión tributaria": "tax evasion",
    "evasion tributaria": "tax evasion",
    "evasao fiscal": "tax evasion",
    "evasão fiscal": "tax evasion",
    "sector publico": "public sector",
    "sector público": "public sector",
    "setor publico": "public sector",
    "setor público": "public sector",
    "contratacion publica": "public procurement",
    "contratación pública": "public procurement",
    "contratacao publica": "public procurement",
    "contratação pública": "public procurement",
    "redes neuronales": "neural networks",
    "redes neurais": "neural networks",
    "deteccion de anomalias": "anomaly detection",
    "detección de anomalías": "anomaly detection",
    "deteccao de anomalias": "anomaly detection",
    "detecção de anomalias": "anomaly detection",
}
THEME_DEFINITIONS = [
    (
        "Fraude en estados financieros",
        ("financial_statement_fraud", "financial statement", "accounting fraud", "earnings manipulation", "beneish"),
    ),
    (
        "Auditoría y contabilidad forense",
        ("forensic_accounting", "forensic_auditing", "forensic accounting", "forensic audit"),
    ),
    (
        "Cumplimiento tributario y sector público",
        ("tax_compliance", "tax evasion", "tax fraud", "public_sector", "public sector", "public_procurement", "public procurement"),
    ),
    (
        "Corrupción y lavado de activos",
        ("corruption", "money_laundering", "money laundering", "anti-money laundering", "aml/cft"),
    ),
    (
        "Control interno y aseguramiento",
        ("internal_control", "internal control", "internal audit", "continuous audit", "audit quality", "assurance"),
    ),
    (
        "Explicabilidad y juicio profesional",
        ("explainable_ai", "explainable ai", " xai ", "auditability", "professional judgment", "professional judgement"),
    ),
    (
        "Analítica contable y trazabilidad",
        ("accounting information systems", "accounting analytics", "audit analytics", "general ledger", "process mining", "traceability", "audit trail"),
    ),
]


def _bool(series: pd.Series) -> pd.Series:
    return series.astype(str).str.lower().isin(("true", "1", "yes"))


def _split(value: Any) -> List[str]:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return []
    return [part.strip() for part in re.split(r";|\||,", str(value)) if part.strip()]


def _strip_accents(value: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(char)
    )


def _normalize_keyword(value: str) -> str:
    cleaned = re.sub(r"^\W+|\W+$", "", str(value).lower(), flags=re.UNICODE)
    cleaned = re.sub(r"[-_/]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    return KEYWORD_NORMALIZATION.get(
        cleaned,
        KEYWORD_NORMALIZATION.get(_strip_accents(cleaned), cleaned),
    )


def _period(year: Any) -> str:
    if pd.isna(year):
        return "Unknown"
    year = int(year)
    if year <= 2017:
        return "2014-2017"
    if year <= 2021:
        return "2018-2021"
    if year <= 2024:
        return "2022-2024"
    return "2025-2026"


def _region_group(row: pd.Series) -> str:
    if bool(row["is_latin_affiliation"]):
        return "latin_america"
    if bool(row["is_oecd_affiliation"]) or bool(row["is_g7_affiliation"]):
        return "oecd_g7"
    if not _split(row.get("country_codes")):
        return "not_determined"
    return "other"


def _label(value: str, labels: Dict[str, str]) -> str:
    return labels.get(value, value.replace("_", " ").title())


def _wilson(successes: int, total: int, z: float = 1.96) -> Tuple[float, float]:
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return max(0.0, centre - spread), min(1.0, centre + spread)


def _unique_terms(value: Any) -> List[str]:
    return sorted(set(_split(value)))


def _country_name_map(df: pd.DataFrame) -> Dict[str, str]:
    mapping = dict(LATIN_AMERICA)
    mapping.update(COUNTRY_NAMES)
    for row in df[["country_codes", "countries"]].fillna("").itertuples(index=False):
        codes = _split(row.country_codes)
        countries = _split(row.countries)
        if len(codes) == len(countries) == 1 and codes[0] not in mapping:
            mapping[codes[0]] = countries[0]
    return mapping


def _keyword_counts(df: pd.DataFrame) -> Counter:
    counts: Counter = Counter()
    for value in df["keywords"].dropna():
        terms = {
            _normalize_keyword(term) for term in _split(value)
            if _normalize_keyword(term) and _normalize_keyword(term) not in KEYWORD_STOP_TERMS
        }
        counts.update(terms)
    return Counter(dict(sorted(counts.items(), key=lambda item: (-item[1], item[0]))))


def _evolution_keyword_counts(df: pd.DataFrame) -> Counter:
    counts: Counter = Counter()
    for value in df["keywords"].dropna():
        terms = set()
        for term in _split(value):
            normalized = _normalize_keyword(term)
            if not normalized or normalized in KEYWORD_STOP_TERMS:
                continue
            terms.add(EVOLUTION_KEYWORD_CANONICAL.get(normalized, normalized))
        counts.update(terms)
    return Counter(dict(sorted(counts.items(), key=lambda item: (-item[1], item[0]))))


def _keyword_network(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, nx.Graph]:
    edge_counts: Counter = Counter()
    for value in df["keywords"].dropna():
        terms = sorted({
            _normalize_keyword(term) for term in _split(value)
            if _normalize_keyword(term) and _normalize_keyword(term) not in KEYWORD_STOP_TERMS
        })
        edge_counts.update(itertools.combinations(terms, 2))
    edge_rows = [
        {"source": left, "target": right, "weight": weight}
        for (left, right), weight in edge_counts.items()
    ]
    edge_rows.sort(key=lambda row: (-row["weight"], row["source"], row["target"]))
    edges = pd.DataFrame(edge_rows)
    graph = nx.Graph()
    if not edges.empty:
        retained = [
            row for row in edges.itertuples(index=False) if int(row.weight) >= 3
        ]
        graph.add_nodes_from(sorted({
            node for row in retained for node in (row.source, row.target)
        }))
        for row in sorted(retained, key=lambda item: (item.source, item.target)):
            graph.add_edge(row.source, row.target, weight=int(row.weight))
    if graph.number_of_nodes() > 65:
        degree = dict(graph.degree(weight="weight"))
        keep = {node for node, _ in sorted(degree.items(), key=lambda item: (-item[1], item[0]))[:65]}
        graph = graph.subgraph(keep).copy()
    if graph.number_of_nodes() == 0:
        return edges, pd.DataFrame(), pd.DataFrame(), graph
    communities = list(nx.algorithms.community.greedy_modularity_communities(graph, weight="weight"))
    communities.sort(key=lambda nodes: (-sum(dict(graph.degree(nodes, weight="weight")).values()), sorted(nodes)[0]))
    cluster_map = {
        node: cluster for cluster, nodes in enumerate(communities, start=1) for node in nodes
    }
    weighted_degree = dict(graph.degree(weight="weight"))
    clusters = pd.DataFrame([
        {"keyword": node, "cluster": cluster_map[node], "weighted_degree": weighted_degree[node]}
        for node in graph.nodes
    ]).sort_values(["cluster", "weighted_degree", "keyword"], ascending=[True, False, True])
    summaries = []
    for cluster, subset in clusters.groupby("cluster"):
        top = subset.sort_values(["weighted_degree", "keyword"], ascending=[False, True])
        name_terms = top["keyword"].head(3).tolist()
        joined_terms = " ".join(name_terms)
        if "imbalanced data classification" in joined_terms or "bankruptcy prediction" in joined_terms:
            display_label = "Clasificación y fraude financiero"
        elif "database transaction" in joined_terms or "money laundering" in joined_terms:
            display_label = "Transacciones, blockchain y lavado"
        elif "auditing" in joined_terms or "earnings management" in joined_terms:
            display_label = "Auditoría, gobernanza y contabilidad"
        elif "machine learning" in joined_terms or "fraud detection" in joined_terms:
            display_label = "IA y detección de fraude"
        else:
            display_label = " / ".join(name_terms[:2])
        summaries.append({
            "cluster": int(cluster),
            "cluster_label": " / ".join(name_terms),
            "display_label": display_label,
            "keywords": len(subset),
            "total_weight": int(subset["weighted_degree"].sum()),
            "top_terms": "; ".join(top["keyword"].head(10)),
        })
    summary = pd.DataFrame(summaries).sort_values(["total_weight", "cluster"], ascending=[False, True])
    return edges, clusters, summary, graph


def _theme_table(full_df: pd.DataFrame, robust_df: pd.DataFrame) -> pd.DataFrame:
    robust_ids = set(robust_df["record_id"])
    rows = []
    for theme, patterns in THEME_DEFINITIONS:
        if "accounting_themes" in full_df.columns:
            mask = full_df["accounting_themes"].fillna("").map(
                lambda value: theme in set(_split(value))
            )
        else:
            columns = [
                "title", "abstract", "keywords", "source", "methods", "applications"
            ]
            full_text = (
                full_df[columns].fillna("").astype(str).agg(" ".join, axis=1).str.lower()
            )
            mask = full_text.map(
                lambda value: any(pattern in value for pattern in patterns)
            )
        robust_mask = mask & full_df["record_id"].isin(robust_ids)
        rows.append({
            "theme": theme,
            "records_full": int(mask.sum()),
            "citations_full": int(full_df.loc[mask, "citations_scopus"].sum()),
            "records_robust": int(robust_mask.sum()),
            "citations_robust": int(full_df.loc[robust_mask, "citations_scopus"].sum()),
        })
    return pd.DataFrame(rows).sort_values(
        ["records_full", "citations_robust", "theme"],
        ascending=[False, False, True],
    )


def _write_latin_validation_files(
    scopus_df: pd.DataFrame,
) -> Dict[str, Any]:
    latin = scopus_df[scopus_df["is_latin_affiliation"]].copy().sort_values("record_id")
    master_path = V2_DATA_DIR / "validation_round2_records.csv"
    completed_path = V2_OUTPUT_DIR / "revision_manual_round2_20260722" / "validation_round2_for_reviewer_completada.csv"
    reviewed: Dict[str, Dict[str, Any]] = {}
    if master_path.exists() and completed_path.exists():
        master = pd.read_csv(master_path, low_memory=False)[["review_id", "record_id"]]
        completed = pd.read_csv(completed_path, low_memory=False)
        joined = master.merge(completed, on="review_id", how="inner")
        reviewed = {
            str(row["record_id"]): row for row in joined.to_dict("records")
            if str(row.get("manual_eligibility", "")).lower() == "include"
        }
    internal_rows = []
    reviewer_rows = []
    reviewed_latin = 0
    pending_index = 1
    pending_records = []
    for row in latin.to_dict("records"):
        prior = reviewed.get(str(row["record_id"]))
        if prior:
            reviewed_latin += 1
            review_id = str(prior["review_id"])
        else:
            review_id = "LAV%03d" % pending_index
            pending_index += 1
        internal_rows.append({
            "record_id": row["record_id"],
            "review_id": review_id,
            "title": row["title"],
            "automatic_applications": row.get("applications", ""),
            "prior_manual_applications": prior.get("manual_applications", "") if prior else "",
            "validation_status": "reviewed_round2" if prior else "pending_latin_application_review",
        })
        if prior:
            continue
        pending_records.append((row, review_id))
        reviewer_rows.append({
            "review_id": review_id,
            "title": row["title"],
            "abstract": row.get("abstract", ""),
            "keywords": row.get("keywords", ""),
            "manual_applications": "",
            "review_confidence": "",
            "evidence_checked": "",
            "adjudication_notes": "",
        })
    write_csv(V2_DATA_DIR / "latin_application_validation_for_reviewer.csv", reviewer_rows)

    allowed_applications = set(APPLICATION_PATTERNS) | {"other_application"}
    completed_by_id: Dict[str, Dict[str, Any]] = {}
    if LATIN_APPLICATION_COMPLETED_PATH.exists():
        completed = pd.read_csv(
            LATIN_APPLICATION_COMPLETED_PATH,
            keep_default_na=False,
            encoding="utf-8-sig",
        )
        required_columns = {
            "review_id", "title", "abstract", "keywords", "manual_applications",
            "review_confidence", "evidence_checked", "adjudication_notes",
        }
        missing_columns = required_columns.difference(completed.columns)
        if missing_columns:
            raise RuntimeError(
                "Latin application validation is missing columns: %s"
                % sorted(missing_columns)
            )
        completed_by_id = {
            str(row["review_id"]): row for row in completed.to_dict("records")
        }
        expected_by_id = {str(row["review_id"]): row for row in reviewer_rows}
        if len(completed_by_id) != len(completed):
            raise RuntimeError("Latin application validation contains duplicate review_id values")
        if set(completed_by_id) != set(expected_by_id):
            raise RuntimeError(
                "Latin application validation review_id values do not match the blinded sample"
            )
        errors = []
        for review_id, expected in expected_by_id.items():
            observed = completed_by_id[review_id]
            for field in ("title", "abstract", "keywords"):
                if str(observed.get(field, "")) != str(expected.get(field, "")):
                    errors.append("%s: %s changed from the blinded file" % (review_id, field))
            manual = set(_unique_terms(observed.get("manual_applications", "")))
            invalid = manual.difference(allowed_applications)
            if not manual:
                errors.append("%s: manual_applications is blank" % review_id)
            if invalid:
                errors.append(
                    "%s: invalid manual_applications %s" % (review_id, sorted(invalid))
                )
            if str(observed.get("review_confidence", "")).lower() not in {
                "high", "medium", "low",
            }:
                errors.append("%s: invalid review_confidence" % review_id)
            if not str(observed.get("evidence_checked", "")).strip():
                errors.append("%s: evidence_checked is blank" % review_id)
            if not str(observed.get("adjudication_notes", "")).strip():
                errors.append("%s: adjudication_notes is blank" % review_id)
        if errors:
            raise RuntimeError(
                "Latin application validation failed consistency checks:\n- "
                + "\n- ".join(errors)
            )

    detail_rows = []
    for internal in internal_rows:
        record_id = str(internal["record_id"])
        review_id = str(internal["review_id"])
        if internal["validation_status"] == "reviewed_round2":
            manual_row = reviewed[record_id]
            source = "round2_holdout"
        elif review_id in completed_by_id:
            manual_row = completed_by_id[review_id]
            source = "latin_application_audit"
            internal["validation_status"] = "reviewed_latin_application_audit"
        else:
            continue
        manual_applications = "; ".join(_unique_terms(manual_row.get("manual_applications", "")))
        automatic = set(_unique_terms(internal.get("automatic_applications", "")))
        manual = set(_unique_terms(manual_applications))
        union = automatic | manual
        comparable_automatic = set(automatic)
        if "audit_support" in comparable_automatic:
            comparable_automatic.remove("audit_support")
            comparable_automatic.add("forensic_auditing")
        comparable_manual = set(manual)
        if "other_application" in comparable_manual and len(comparable_manual) > 1:
            comparable_manual.remove("other_application")
        comparable_union = comparable_automatic | comparable_manual
        internal["manual_applications"] = manual_applications
        internal["review_confidence"] = str(manual_row.get("review_confidence", "")).lower()
        detail_rows.append({
            "record_id": record_id,
            "review_id": review_id,
            "title": internal["title"],
            "validation_source": source,
            "automatic_applications": "; ".join(sorted(automatic)),
            "manual_applications": manual_applications,
            "review_confidence": internal["review_confidence"],
            "evidence_checked": manual_row.get("evidence_checked", ""),
            "adjudication_notes": manual_row.get("adjudication_notes", ""),
            "exact_match": automatic == manual,
            "jaccard": round(len(automatic & manual) / len(union), 4) if union else 1.0,
            "legacy_comparable_automatic_applications": "; ".join(
                sorted(comparable_automatic)
            ),
            "legacy_comparable_manual_applications": "; ".join(
                sorted(comparable_manual)
            ),
            "legacy_comparable_exact_match": (
                comparable_automatic == comparable_manual
            ),
            "legacy_comparable_jaccard": round(
                len(comparable_automatic & comparable_manual)
                / len(comparable_union),
                4,
            ) if comparable_union else 1.0,
        })
    write_csv(V2_DATA_DIR / "latin_application_validation_records.csv", internal_rows)
    write_csv(V2_TABLES_DIR / "latin_application_audit_records_scopus.csv", detail_rows)

    summary_rows = []
    for application in list(APPLICATION_PATTERNS) + ["other_application"]:
        automatic_flags = [
            application in set(_unique_terms(row["automatic_applications"]))
            for row in detail_rows
        ]
        manual_flags = [
            application in set(_unique_terms(row["manual_applications"]))
            for row in detail_rows
        ]
        automatic_n = sum(automatic_flags)
        manual_n = sum(manual_flags)
        true_positive = sum(
            automatic and manual
            for automatic, manual in zip(automatic_flags, manual_flags)
        )
        low, high = _wilson(manual_n, len(detail_rows))
        summary_rows.append({
            "application": application,
            "application_label": _label(application, APPLICATION_LABELS),
            "automatic_records": automatic_n,
            "manual_records": manual_n,
            "manual_pct": round(manual_n / len(detail_rows) * 100, 2) if detail_rows else 0,
            "manual_wilson_95_low_pct": round(low * 100, 2),
            "manual_wilson_95_high_pct": round(high * 100, 2),
            "true_positive": true_positive,
            "false_positive": automatic_n - true_positive,
            "false_negative": manual_n - true_positive,
        })
    write_csv(V2_TABLES_DIR / "latin_application_audit_summary_scopus.csv", summary_rows)

    additional_rows = [
        row for row in detail_rows if row["validation_source"] == "latin_application_audit"
    ]
    confidence_counts = Counter(row["review_confidence"] for row in detail_rows)
    additional_confidence_counts = Counter(
        row["review_confidence"] for row in additional_rows
    )
    status = (
        "complete"
        if len(detail_rows) == len(latin) and len(additional_rows) == len(reviewer_rows)
        else "pending"
    )
    validation_summary = {
        "latin_records": len(latin),
        "previously_reviewed": reviewed_latin,
        "additional_review_sample": len(reviewer_rows),
        "additional_completed": len(additional_rows),
        "manually_adjudicated": len(detail_rows),
        "pending_review": len(latin) - len(detail_rows),
        "status": status,
        "confidence_high": confidence_counts.get("high", 0),
        "confidence_medium": confidence_counts.get("medium", 0),
        "confidence_low": confidence_counts.get("low", 0),
        "additional_confidence_high": additional_confidence_counts.get("high", 0),
        "additional_confidence_medium": additional_confidence_counts.get("medium", 0),
        "additional_confidence_low": additional_confidence_counts.get("low", 0),
        "exact_match_n": sum(bool(row["exact_match"]) for row in detail_rows),
        "exact_match_pct": round(
            sum(bool(row["exact_match"]) for row in detail_rows)
            / len(detail_rows) * 100,
            1,
        ) if detail_rows else None,
        "mean_jaccard": round(
            sum(float(row["jaccard"]) for row in detail_rows) / len(detail_rows),
            4,
        ) if detail_rows else None,
        "additional_exact_match_n": sum(
            bool(row["exact_match"]) for row in additional_rows
        ),
        "additional_exact_match_pct": round(
            sum(bool(row["exact_match"]) for row in additional_rows)
            / len(additional_rows) * 100,
            1,
        ) if additional_rows else None,
        "additional_mean_jaccard": round(
            sum(float(row["jaccard"]) for row in additional_rows)
            / len(additional_rows),
            4,
        ) if additional_rows else None,
        "legacy_comparable_exact_match_n": sum(
            bool(row["legacy_comparable_exact_match"]) for row in detail_rows
        ),
        "legacy_comparable_exact_match_pct": round(
            sum(bool(row["legacy_comparable_exact_match"]) for row in detail_rows)
            / len(detail_rows) * 100,
            1,
        ) if detail_rows else None,
        "legacy_comparable_mean_jaccard": round(
            sum(float(row["legacy_comparable_jaccard"]) for row in detail_rows)
            / len(detail_rows),
            4,
        ) if detail_rows else None,
        "legacy_ontology_mapping": (
            "audit_support mapped to forensic_auditing; residual other removed "
            "when a specific manual label coexisted"
        ),
    }
    write_json(
        V2_OUTPUT_DIR / "latin_application_validation_summary.json",
        validation_summary,
    )
    instructions = """# Validación de aplicaciones en registros latinoamericanos

Revise cada registro usando solo título, resumen y palabras clave. Asigne una o
más categorías separadas por punto y coma:

`financial_statement_fraud`, `fraud_detection`, `forensic_accounting`,
`forensic_auditing`, `corruption`, `money_laundering`, `internal_control`,
`tax_compliance`, `public_sector`, `public_procurement`,
`transaction_card_fraud`, `other_application`.

No infiera una aplicación por el país, la revista o las citas. Use
`review_confidence` = `high`, `medium` o `low`; describa evidencia ambigua en
`adjudication_notes`. Cinco registros del corpus Scopus final ya estaban
codificados en la ronda 2 y no se repiten en esta hoja. Otros dos casos
latinoamericanos de esa ronda pertenecían solo a OpenAlex y no validan este
corpus.
"""
    (V2_DATA_DIR / "LATIN_APPLICATION_VALIDATION_INSTRUCTIONS.md").write_text(
        instructions,
        encoding="utf-8",
    )
    return validation_summary


def _write_thematic_validation_sample(scopus_df: pd.DataFrame) -> Dict[str, Any]:
    """Freeze a blinded post-calibration validation sample for thematic coding."""
    seed = 20260723
    probability_per_stratum = 10
    targeted_n = 10
    excluded_ids = set(
        scopus_df.loc[scopus_df["is_latin_affiliation"], "record_id"].astype(str)
    )
    for path in (
        V2_DATA_DIR / "validation_archive" / "round1" / "validation_records.csv",
        V2_DATA_DIR / "validation_round2_records.csv",
    ):
        if not path.exists():
            continue
        prior = pd.read_csv(path, keep_default_na=False)
        if "record_id" in prior.columns:
            excluded_ids.update(prior["record_id"].astype(str))

    frame = scopus_df[
        ~scopus_df["record_id"].astype(str).isin(excluded_ids)
    ].copy().sort_values("record_id")

    common_applications = {
        "fraud_detection", "financial_statement_fraud",
        "transaction_card_fraud",
    }

    def probability_stratum(row: pd.Series) -> str:
        methods = set(_unique_terms(row.get("methods", "")))
        applications = set(_unique_terms(row.get("applications", "")))
        if "other_ai_method" in methods or "other_application" in applications:
            return "residual_low_evidence"
        if (
            len(applications) >= 3
            or bool(applications.difference(common_applications))
        ):
            return "specialized_multilabel"
        return "common_application"

    frame["thematic_validation_stratum"] = frame.apply(
        probability_stratum, axis=1
    )
    rng = random.Random(seed)
    probability_rows: List[Dict[str, Any]] = []
    frame_sizes: Dict[str, int] = {}
    for stratum in (
        "common_application",
        "specialized_multilabel",
        "residual_low_evidence",
    ):
        candidates = frame[
            frame["thematic_validation_stratum"].eq(stratum)
        ].to_dict("records")
        frame_sizes[stratum] = len(candidates)
        if len(candidates) < probability_per_stratum:
            raise RuntimeError(
                "Thematic validation stratum %s has only %d eligible records"
                % (stratum, len(candidates))
            )
        selected = rng.sample(candidates, probability_per_stratum)
        for row in selected:
            row["include_in_metrics"] = True
            row["sampling_frame_n"] = len(candidates)
            row["stratum_sample_n"] = probability_per_stratum
            row["sample_weight"] = round(
                len(candidates) / probability_per_stratum, 6
            )
            row["selection_reason"] = "probability_sample_%s" % stratum
            probability_rows.append(row)

    used_ids = {str(row["record_id"]) for row in probability_rows}
    target_definitions = [
        ("application", "forensic_auditing"),
        ("application", "audit_support"),
        ("application", "public_sector"),
        ("application", "public_procurement"),
        ("application", "corruption"),
        ("application", "money_laundering"),
        ("application", "internal_control"),
        ("application", "tax_compliance"),
        ("method", "explainable_ai"),
        ("method", "graph_methods"),
    ]
    targeted_rows: List[Dict[str, Any]] = []
    for dimension, target in target_definitions:
        column = "applications" if dimension == "application" else "methods"
        candidates = [
            row for row in frame.to_dict("records")
            if str(row["record_id"]) not in used_ids
            and target in set(_unique_terms(row.get(column, "")))
        ]
        if not candidates:
            raise RuntimeError(
                "No unused record available for thematic challenge target %s"
                % target
            )
        selected = rng.choice(sorted(candidates, key=lambda row: row["record_id"]))
        used_ids.add(str(selected["record_id"]))
        selected["include_in_metrics"] = False
        selected["sampling_frame_n"] = len(candidates)
        selected["stratum_sample_n"] = ""
        selected["sample_weight"] = ""
        selected["selection_reason"] = "targeted_%s_%s" % (dimension, target)
        selected["thematic_validation_stratum"] = "targeted_challenge"
        targeted_rows.append(selected)
    if len(targeted_rows) != targeted_n:
        raise RuntimeError("Expected %d thematic challenge records" % targeted_n)

    sampled = probability_rows + targeted_rows
    rng.shuffle(sampled)
    internal_rows = []
    reviewer_rows = []
    for index, row in enumerate(sampled, start=1):
        review_id = "TV%03d" % index
        internal_rows.append({
            "review_id": review_id,
            "record_id": row["record_id"],
            "validation_stratum": row["thematic_validation_stratum"],
            "include_in_metrics": row["include_in_metrics"],
            "sampling_frame_n": row["sampling_frame_n"],
            "stratum_sample_n": row["stratum_sample_n"],
            "sample_weight": row["sample_weight"],
            "selection_reason": row["selection_reason"],
            "title": row.get("title", ""),
            "abstract": row.get("abstract", ""),
            "keywords": row.get("keywords", ""),
            "automatic_methods": row.get("methods", ""),
            "automatic_applications": row.get("applications", ""),
            "manual_methods": "",
            "manual_applications": "",
            "review_confidence": "",
            "evidence_checked": "",
            "adjudication_notes": "",
        })
        reviewer_rows.append({
            "review_id": review_id,
            "title": row.get("title", ""),
            "abstract": row.get("abstract", ""),
            "keywords": row.get("keywords", ""),
            "manual_methods": "",
            "manual_applications": "",
            "review_confidence": "",
            "evidence_checked": "",
            "adjudication_notes": "",
        })

    write_csv(V2_DATA_DIR / "thematic_validation_records.csv", internal_rows)
    write_csv(V2_DATA_DIR / "thematic_validation_for_reviewer.csv", reviewer_rows)
    completed_path = (
        V2_OUTPUT_DIR
        / "thematic_validation_20260723"
        / "thematic_validation_for_reviewer_completada.csv"
    )
    completed_by_id: Dict[str, Dict[str, Any]] = {}
    validation_metrics: Dict[str, Any] = {}
    if completed_path.exists():
        completed = pd.read_csv(
            completed_path, keep_default_na=False, encoding="utf-8-sig"
        )
        required = set(reviewer_rows[0])
        missing = required.difference(completed.columns)
        if missing:
            raise RuntimeError(
                "Completed thematic validation is missing columns: %s"
                % sorted(missing)
            )
        completed_by_id = {
            str(row["review_id"]): row for row in completed.to_dict("records")
        }
        expected_by_id = {
            str(row["review_id"]): row for row in reviewer_rows
        }
        errors = []
        if len(completed_by_id) != len(completed):
            errors.append("duplicate review_id values")
        if set(completed_by_id) != set(expected_by_id):
            errors.append("review_id values do not match the blinded sample")
        allowed_methods = set(METHOD_CODEBOOK) | {"other_ai_method"}
        allowed_applications = set(APPLICATION_CODEBOOK) | {
            "other_application"
        }
        for review_id, expected in expected_by_id.items():
            observed = completed_by_id.get(review_id, {})
            for field in ("title", "abstract", "keywords"):
                if str(observed.get(field, "")) != str(expected.get(field, "")):
                    errors.append("%s: %s changed" % (review_id, field))
            methods = set(_unique_terms(observed.get("manual_methods", "")))
            applications = set(
                _unique_terms(observed.get("manual_applications", ""))
            )
            if not methods or methods.difference(allowed_methods):
                errors.append("%s: invalid or blank manual_methods" % review_id)
            if not applications or applications.difference(allowed_applications):
                errors.append(
                    "%s: invalid or blank manual_applications" % review_id
                )
            if "other_ai_method" in methods and len(methods) > 1:
                errors.append(
                    "%s: other_ai_method cannot coexist with a specific method"
                    % review_id
                )
            if "other_application" in applications and len(applications) > 1:
                errors.append(
                    "%s: other_application cannot coexist with a specific application"
                    % review_id
                )
            if str(observed.get("review_confidence", "")).lower() not in {
                "high", "medium", "low",
            }:
                errors.append("%s: invalid review_confidence" % review_id)
            if str(observed.get("evidence_checked", "")).lower() != "metadata":
                errors.append("%s: evidence_checked must be metadata" % review_id)
            if not str(observed.get("adjudication_notes", "")).strip():
                errors.append("%s: adjudication_notes is blank" % review_id)
        if errors:
            raise RuntimeError(
                "Completed thematic validation failed checks:\n- "
                + "\n- ".join(errors)
            )
        for row in internal_rows:
            observed = completed_by_id[str(row["review_id"])]
            for field in (
                "manual_methods", "manual_applications", "review_confidence",
                "evidence_checked", "adjudication_notes",
            ):
                row[field] = observed[field]
        write_csv(
            V2_DATA_DIR / "thematic_validation_records_adjudicated.csv",
            internal_rows,
        )

        def dimension_metrics(
            rows: List[Dict[str, Any]],
            automatic_field: str,
            manual_field: str,
            use_sampling_weights: bool = False,
        ) -> Dict[str, Any]:
            tp = fp = fn = exact = 0.0
            jaccard_total = weight_total = 0.0
            for row in rows:
                weight = (
                    float(row["sample_weight"])
                    if use_sampling_weights else 1.0
                )
                automatic = set(_unique_terms(row[automatic_field]))
                manual = set(_unique_terms(row[manual_field]))
                tp += len(automatic & manual) * weight
                fp += len(automatic - manual) * weight
                fn += len(manual - automatic) * weight
                exact += int(automatic == manual) * weight
                union = automatic | manual
                jaccard = (
                    len(automatic & manual) / len(union) if union else 1.0
                )
                jaccard_total += jaccard * weight
                weight_total += weight
            precision = tp / (tp + fp) if tp + fp else 1.0
            recall = tp / (tp + fn) if tp + fn else 1.0
            f1 = (
                2 * precision * recall / (precision + recall)
                if precision + recall else 0.0
            )
            return {
                "records": len(rows),
                "weighted": use_sampling_weights,
                "true_positive_labels": round(tp, 4),
                "false_positive_labels": round(fp, 4),
                "false_negative_labels": round(fn, 4),
                "micro_precision": round(precision, 4),
                "micro_recall": round(recall, 4),
                "micro_f1": round(f1, 4),
                "exact_match_n": round(exact, 4),
                "exact_match_pct": round(
                    exact / weight_total * 100, 1
                ),
                "mean_jaccard": round(
                    jaccard_total / weight_total, 4
                ),
            }

        probability_adjudicated = [
            row for row in internal_rows if bool(row["include_in_metrics"])
        ]
        targeted_adjudicated = [
            row for row in internal_rows if not bool(row["include_in_metrics"])
        ]
        validation_metrics = {
            "probability_sample_unweighted": {
                "methods": dimension_metrics(
                    probability_adjudicated,
                    "automatic_methods",
                    "manual_methods",
                ),
                "applications": dimension_metrics(
                    probability_adjudicated,
                    "automatic_applications",
                    "manual_applications",
                ),
            },
            "probability_sample_weighted": {
                "methods": dimension_metrics(
                    probability_adjudicated,
                    "automatic_methods",
                    "manual_methods",
                    use_sampling_weights=True,
                ),
                "applications": dimension_metrics(
                    probability_adjudicated,
                    "automatic_applications",
                    "manual_applications",
                    use_sampling_weights=True,
                ),
            },
            "targeted_challenge_sample": {
                "methods": dimension_metrics(
                    targeted_adjudicated,
                    "automatic_methods",
                    "manual_methods",
                ),
                "applications": dimension_metrics(
                    targeted_adjudicated,
                    "automatic_applications",
                    "manual_applications",
                ),
            },
        }
        validation_metrics["acceptance_met"] = all(
            dimension["micro_f1"] >= 0.80
            and dimension["mean_jaccard"] >= 0.70
            for dimension in validation_metrics[
                "probability_sample_weighted"
            ].values()
        )
        write_json(
            V2_OUTPUT_DIR / "thematic_validation_metrics.json",
            validation_metrics,
        )
    instructions = """# Validación temática posterior a la calibración

## Regla de cegamiento

Revise cada fila usando exclusivamente `title`, `abstract` y `keywords`. No
consulte los archivos internos ni resultados regionales. Las reglas automáticas
quedaron congeladas antes de crear esta muestra.

## Métodos de IA

Asigne cero o más categorías separadas por punto y coma:

`machine_learning`, `deep_learning`, `natural_language_processing`,
`data_mining`, `neural_networks`, `anomaly_detection`, `graph_methods`,
`blockchain`, `explainable_ai`, `other_ai_method`.

Use `other_ai_method` solo cuando exista IA sustantiva pero ningún método
anterior pueda identificarse. No infiera `machine_learning` desde
`deep_learning` o `neural_networks`.

## Aplicaciones

Asigne cero o más categorías separadas por punto y coma:

`financial_statement_fraud`, `fraud_detection`, `forensic_accounting`,
`forensic_auditing`, `audit_support`, `corruption`, `money_laundering`,
`internal_control`, `tax_compliance`, `public_sector`, `public_procurement`,
`transaction_card_fraud`, `other_application`.

`forensic_auditing` exige una referencia explícita a auditoría forense.
`audit_support` comprende apoyo, automatización, selección, priorización o
analítica para auditorías que no se describen como forenses. `public_sector`
requiere una institución o función estatal identificable; una mención genérica
a regulación privada no basta. Use `other_application` solo si ninguna
aplicación específica corresponde.

## Campos de revisión

- `review_confidence`: `high`, `medium` o `low`.
- `evidence_checked`: escriba `metadata`.
- `adjudication_notes`: justificación breve con la evidencia textual.

La muestra contiene 30 registros probabilísticos (10 por estrato) y 10 casos
dirigidos de desafío. El archivo ciego no identifica cuáles son; los casos
dirigidos quedarán fuera de las métricas agregadas. Se reportarán métricas
probabilísticas ponderadas por `sampling_frame_n/stratum_sample_n` y, como
sensibilidad, métricas no ponderadas.

Guarde la hoja terminada sin alterar los campos originales en
`data/validation/thematic_holdout.csv`.
"""
    (
        V2_DATA_DIR / "THEMATIC_VALIDATION_INSTRUCTIONS.md"
    ).write_text(instructions, encoding="utf-8")
    summary = {
        "status": (
            "complete" if completed_by_id else "pending_manual_review"
        ),
        "seed": seed,
        "total_records": len(sampled),
        "probability_records": len(probability_rows),
        "targeted_challenge_records": len(targeted_rows),
        "probability_records_per_stratum": probability_per_stratum,
        "excluded_prior_or_calibration_records": len(
            set(scopus_df["record_id"].astype(str)) & excluded_ids
        ),
        "sampling_frame_records": len(frame),
        "stratum_frame_sizes": frame_sizes,
        "acceptance_thresholds": {
            "micro_f1": 0.80,
            "mean_jaccard": 0.70,
            "primary_scope": "weighted_probability_sample",
        },
        "rules_frozen_before_review": True,
        "manual_overlay_on_main_counts": False,
    }
    if completed_by_id:
        confidence_counts = Counter(
            str(row["review_confidence"]).lower()
            for row in completed_by_id.values()
        )
        summary["completed_records"] = len(completed_by_id)
        summary["confidence_counts"] = {
            level: int(confidence_counts.get(level, 0))
            for level in ("high", "medium", "low")
        }
    if validation_metrics:
        summary["metrics"] = validation_metrics
    write_json(V2_OUTPUT_DIR / "thematic_validation_summary.json", summary)
    return summary


def _plot_results(
    scopus_df: pd.DataFrame,
    robust_df: pd.DataFrame,
    tables: Dict[str, pd.DataFrame],
    graph: nx.Graph,
) -> None:
    os.environ.setdefault("MPLCONFIGDIR", str(V2_OUTPUT_DIR.parent / ".cache" / "matplotlib"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.size": 9, "axes.titleweight": "bold"})
    blue, red, green, gold, gray = "#2563EB", "#B91C1C", "#15803D", "#B7791F", "#6B7280"

    full_citations = scopus_df["citations_scopus"].astype(float).tolist()
    robust_citations = robust_df["citations_scopus"].astype(float).tolist()
    citation_sets = [full_citations, robust_citations]
    citation_labels = [
        "Corpus completo\n(n=%d)" % len(full_citations),
        "Sin el máximo\n(n=%d)" % len(robust_citations),
    ]
    rng = random.Random(20260724)
    fig, axes = plt.subplots(1, 2, figsize=(10.5, 5.3))
    for axis_index, (ax, transformed, title) in enumerate([
        (axes[0], False, "Escala original"),
        (axes[1], True, "Escala logarítmica"),
    ]):
        box = ax.boxplot(
            citation_sets,
            labels=citation_labels,
            widths=0.48,
            patch_artist=True,
            showfliers=False,
            medianprops={"color": "#111827", "linewidth": 1.8},
            whiskerprops={"color": gray},
            capprops={"color": gray},
        )
        for patch, color in zip(box["boxes"], [blue, green]):
            patch.set_facecolor(color)
            patch.set_alpha(0.22)
            patch.set_edgecolor(color)
        for position, values in enumerate(citation_sets, start=1):
            jitter = [position + rng.uniform(-0.12, 0.12) for _ in values]
            ax.scatter(jitter, values, s=12, alpha=0.28, color=gray, linewidths=0)
        ax.set_title(title)
        ax.grid(axis="y", alpha=0.18)
        if transformed:
            ticks = [0, 1, 5, 10, 25, 50, 100, 200, 357]
            ax.set_yscale("symlog", linthresh=1)
            ax.set_yticks(ticks, [str(value) for value in ticks])
        ax.set_ylabel("Citas Scopus")
        if not axis_index:
            ordered = sorted(full_citations, reverse=True)
            ax.scatter([1], [ordered[0]], color=red, s=42, zorder=5)
            ax.annotate(
                "Máximo: %d" % ordered[0],
                (1, ordered[0]),
                xytext=(16, -2),
                textcoords="offset points",
                color=red,
                fontweight="bold",
            )
            ax.annotate(
                "Segundo: %d" % ordered[1],
                (1, ordered[1]),
                xytext=(16, -2),
                textcoords="offset points",
                color=gold,
            )
    fig.suptitle("Distribución de citas y sensibilidad al registro máximo", fontweight="bold")
    fig.tight_layout()
    fig.savefig(V2_FIGURES_DIR / "citation_boxplot_sensitivity_scopus.png", dpi=320)
    plt.close(fig)

    topn = tables["citation_topn"].copy()
    scenario_order = [0, 1, 2, 3, 5]
    scenario_labels = ["Completo", "Sin top 1", "Sin top 2", "Sin top 3", "Sin top 5"]
    global_topn = (
        topn[topn["scope"].eq("global")]
        .set_index("removed_top_n")
        .reindex(scenario_order)
    )
    latin_topn = (
        topn[topn["scope"].eq("latin_america")]
        .set_index("removed_top_n")
        .reindex(scenario_order)
    )
    oecd_topn = (
        topn[topn["scope"].eq("oecd_g7")]
        .set_index("removed_top_n")
        .reindex(scenario_order)
    )
    x = list(range(len(scenario_order)))
    fig, axes = plt.subplots(2, 2, figsize=(10.8, 7.4))

    ax = axes[0, 0]
    bars = ax.bar(x, global_topn["total_citations"], color=gray, alpha=0.82)
    ax.set_title("Citas restantes y fracción retirada")
    ax.set_ylabel("Citas Scopus restantes")
    ax.set_xticks(x, scenario_labels)
    ax.grid(axis="y", alpha=0.18)
    for bar, value in zip(bars, global_topn["total_citations"]):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 45,
            str(int(value)),
            ha="center",
            va="bottom",
            fontsize=8,
        )
    ax_removed = ax.twinx()
    ax_removed.plot(
        x,
        global_topn["full_citations_removed_pct"],
        color=gold,
        marker="o",
        linewidth=2,
    )
    ax_removed.set_ylabel("% de citas completas retirado", color=gold)
    ax_removed.tick_params(axis="y", colors=gold)
    ax_removed.set_ylim(0, max(30, global_topn["full_citations_removed_pct"].max() + 3))

    ax = axes[0, 1]
    ax.plot(
        x, latin_topn["citation_share_pct"],
        color=red, marker="o", linewidth=2, label="América Latina",
    )
    ax.plot(
        x, oecd_topn["citation_share_pct"],
        color=blue, marker="o", linewidth=2, label="OCDE/G7",
    )
    ax.set(title="Participación en las citas", ylabel="% de citas del escenario")
    ax.set_xticks(x, scenario_labels)
    ax.grid(axis="y", alpha=0.18)
    ax.legend(frameon=False)

    ax = axes[1, 0]
    ax.plot(
        x, latin_topn["mean_citations"],
        color=red, marker="o", linewidth=2, label="América Latina",
    )
    ax.plot(
        x, oecd_topn["mean_citations"],
        color=blue, marker="o", linewidth=2, label="OCDE/G7",
    )
    ax.set(title="Media de citas", ylabel="Citas por registro")
    ax.set_xticks(x, scenario_labels)
    ax.grid(axis="y", alpha=0.18)
    ax.legend(frameon=False)

    ax = axes[1, 1]
    ax.plot(
        x, latin_topn["mean_year_normalized_ratio"],
        color=red, marker="o", linewidth=2, label="América Latina",
    )
    ax.plot(
        x, oecd_topn["mean_year_normalized_ratio"],
        color=blue, marker="o", linewidth=2, label="OCDE/G7",
    )
    ax.axhline(1, color=gray, linestyle="--", linewidth=1)
    ax.set(
        title="Razón de citas normalizada por año",
        ylabel="Razón media (media anual = 1)",
    )
    ax.set_xticks(x, scenario_labels)
    ax.grid(axis="y", alpha=0.18)
    ax.legend(frameon=False)

    fig.suptitle(
        "Sensibilidad acumulativa al retirar los registros más citados",
        fontweight="bold",
    )
    fig.tight_layout()
    fig.savefig(
        V2_FIGURES_DIR / "citation_sensitivity_topn_scopus.png",
        dpi=320,
    )
    plt.close(fig)

    annual = tables["annual"]
    fig, ax = plt.subplots(figsize=(9, 4.8))
    ax.plot(annual["year"], annual["records"], marker="o", linewidth=2, color=blue)
    observed_2026 = int(
        annual.loc[annual["year"].eq(2026), "records"].iloc[0]
    )
    ax.scatter([2026], [observed_2026], color=red, s=42, zorder=3)
    ax.annotate(
        "2026 parcial: 212 registros",
        (2026, observed_2026),
        xytext=(-145, -28),
        textcoords="offset points",
    )
    ax.set(xlabel="Año", ylabel="Registros", title="Producción científica anual en el corpus Scopus")
    ax.set_ylim(0, 235)
    fig.tight_layout()
    fig.savefig(V2_FIGURES_DIR / "publications_by_year_scopus.png", dpi=300)
    plt.close(fig)

    gap = tables["regional_gap"]
    plot_gap = gap[gap["scope"].isin(["latin_america", "oecd_g7"])].copy()
    x = range(len(plot_gap))
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    ax.bar([i - 0.18 for i in x], plot_gap["records_pct"], width=0.36, color=blue, label="Registros")
    ax.bar([i + 0.18 for i in x], plot_gap["robust_citations_pct"], width=0.36, color=red, label="Citas robustas")
    ax.set_xticks(list(x), [REGION_LABELS[value] for value in plot_gap["scope"]])
    ax.set(ylabel="% del corpus", title="Brecha regional en registros y citas robustas")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(V2_FIGURES_DIR / "regional_gap_records_citations_scopus.png", dpi=300)
    plt.close(fig)

    regional_annual = tables["regional_annual"]
    colors = {"latin_america": red, "oecd_g7": blue, "other": green, "not_determined": gray}
    fig, ax = plt.subplots(figsize=(9, 4.8))
    for region in REGION_ORDER:
        subset = regional_annual[regional_annual["region_group"].eq(region)]
        ax.plot(subset["year"], subset["records"], marker="o", linewidth=1.8,
                color=colors[region], label=REGION_LABELS[region])
    ax.set(xlabel="Año", ylabel="Registros", title="Producción anual por grupo regional exclusivo")
    ax.legend(frameon=False, ncol=2)
    fig.tight_layout()
    fig.savefig(V2_FIGURES_DIR / "regional_publications_by_year_scopus.png", dpi=300)
    plt.close(fig)

    bar_specs = [
        ("top_countries", "country", "records", "top_countries_scopus.png", "Países con mayor producción", blue),
        ("top_sources", "source", "records", "top_sources_scopus.png", "Fuentes con mayor número de registros", green),
        ("source_impact", "source", "citations_robust", "source_impact_robust_scopus.png", "Impacto por citas sin el registro extremo", red),
        ("top_keywords", "keyword", "records", "top_keywords_scopus.png", "Palabras clave más frecuentes", blue),
        ("collaboration", "pair", "records", "country_collaboration_pairs_scopus.png", "Principales colaboraciones internacionales", gold),
        ("application_overall", "application_label", "records", "application_heterogeneity_scopus.png", "Aplicaciones forenses dominantes", green),
    ]
    for key, label_column, value_column, filename, title, color in bar_specs:
        data = tables[key].head(12).sort_values(value_column)
        fig, ax = plt.subplots(figsize=(9, 5.2))
        ax.barh(data[label_column], data[value_column], color=color)
        ax.set(xlabel="Registros" if value_column == "records" else "Citas Scopus", title=title)
        fig.tight_layout()
        fig.savefig(V2_FIGURES_DIR / filename, dpi=300)
        plt.close(fig)

    clusters = tables["keyword_clusters"]
    cluster_summary = tables["keyword_cluster_summary"]
    if graph.number_of_nodes() and not clusters.empty:
        cluster_map = dict(zip(clusters["keyword"], clusters["cluster"]))
        degree = dict(graph.degree(weight="weight"))
        cluster_ids = sorted(clusters["cluster"].unique())
        cluster_colors = {
            cluster: color for cluster, color in zip(
                cluster_ids,
                ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00", "#56B4E9"],
            )
        }
        centers = {
            cluster: (
                2.05 * math.cos(math.pi / 2 - 2 * math.pi * index / len(cluster_ids)),
                1.35 * math.sin(math.pi / 2 - 2 * math.pi * index / len(cluster_ids)),
            )
            for index, cluster in enumerate(cluster_ids)
        }
        pos: Dict[str, Tuple[float, float]] = {}
        for cluster in cluster_ids:
            nodes = clusters.loc[clusters["cluster"].eq(cluster), "keyword"].tolist()
            local_graph = nx.Graph()
            local_graph.add_nodes_from(sorted(nodes))
            local_graph.add_edges_from(sorted(
                graph.subgraph(nodes).edges(data=True),
                key=lambda edge: (edge[0], edge[1]),
            ))
            local = nx.spring_layout(
                local_graph,
                seed=20260723 + int(cluster),
                weight="weight",
                iterations=400,
                scale=1.0,
            )
            centre_x, centre_y = centers[cluster]
            for node, (x_coord, y_coord) in local.items():
                pos[node] = (centre_x + 0.82 * x_coord, centre_y + 0.62 * y_coord)

        fig, ax = plt.subplots(figsize=(12, 7.5))
        from matplotlib.patches import Ellipse

        for cluster in cluster_ids:
            nodes = clusters.loc[clusters["cluster"].eq(cluster), "keyword"].tolist()
            xs = [pos[node][0] for node in nodes]
            ys = [pos[node][1] for node in nodes]
            centre_x = (min(xs) + max(xs)) / 2
            centre_y = (min(ys) + max(ys)) / 2
            ellipse_width = max(xs) - min(xs) + 0.75
            ellipse_height = max(ys) - min(ys) + 0.55
            ellipse = Ellipse(
                (centre_x, centre_y),
                width=ellipse_width,
                height=ellipse_height,
                facecolor=cluster_colors[cluster],
                edgecolor=cluster_colors[cluster],
                alpha=0.09,
                linewidth=2.0,
                zorder=0,
            )
            ax.add_patch(ellipse)
            summary_row = cluster_summary.loc[
                cluster_summary["cluster"].eq(cluster)
            ].iloc[0]
            ax.text(
                centre_x,
                centre_y + ellipse_height / 2 - 0.05,
                f'C{cluster}  {summary_row["display_label"]}',
                ha="center",
                va="top",
                fontsize=9,
                fontweight="bold",
                color=cluster_colors[cluster],
                bbox={
                    "boxstyle": "round,pad=0.25",
                    "facecolor": "white",
                    "edgecolor": cluster_colors[cluster],
                    "linewidth": 1.0,
                    "alpha": 0.96,
                },
                zorder=5,
            )

        inter_edges = [
            edge for edge in graph.edges
            if cluster_map[edge[0]] != cluster_map[edge[1]]
        ]
        inter_edges = sorted(
            inter_edges,
            key=lambda edge: (
                -graph.edges[edge]["weight"], min(edge), max(edge)
            ),
        )[:40]
        nx.draw_networkx_edges(
            graph, pos, ax=ax, edgelist=inter_edges,
            alpha=0.12, edge_color="#6B7280", width=0.8,
        )
        for cluster in cluster_ids:
            intra_edges = [
                edge for edge in graph.edges
                if cluster_map[edge[0]] == cluster_map[edge[1]] == cluster
            ]
            intra_edges.sort(key=lambda edge: (min(edge), max(edge)))
            nx.draw_networkx_edges(
                graph, pos, ax=ax, edgelist=intra_edges,
                alpha=0.24, edge_color=cluster_colors[cluster], width=0.9,
            )
        nx.draw_networkx_nodes(
            graph, pos, ax=ax,
            node_color=[cluster_colors[cluster_map[node]] for node in graph.nodes],
            node_size=[65 + 11 * math.sqrt(degree[node]) for node in graph.nodes],
            edgecolors="white", linewidths=0.8,
        )
        for cluster in cluster_ids:
            cluster_nodes = clusters[clusters["cluster"].eq(cluster)].sort_values(
                ["weighted_degree", "keyword"], ascending=[False, True]
            )
            for label_index, node in enumerate(cluster_nodes["keyword"].head(2)):
                x_offset, y_offset = [(10, 12), (-10, -14)][label_index]
                ax.annotate(
                    "\n".join(textwrap.wrap(node, width=24)),
                    xy=pos[node],
                    xytext=(x_offset, y_offset),
                    textcoords="offset points",
                    ha="left" if x_offset > 0 else "right",
                    va="bottom" if y_offset > 0 else "top",
                    fontsize=7,
                    color="#111827",
                    arrowprops={
                        "arrowstyle": "-",
                        "color": cluster_colors[cluster],
                        "linewidth": 0.7,
                    },
                    bbox={
                        "boxstyle": "round,pad=0.18",
                        "facecolor": "white",
                        "edgecolor": cluster_colors[cluster],
                        "linewidth": 0.6,
                        "alpha": 0.94,
                    },
                    zorder=4,
                )
        ax.set_title("Clústeres temáticos por coocurrencia de palabras clave")
        ax.axis("off")
        fig.tight_layout()
        fig.savefig(V2_FIGURES_DIR / "keyword_cluster_network_scopus.png", dpi=350)
        plt.close(fig)

    heatmap_specs = [
        ("thematic_matrix", "thematic_evolution_keywords_scopus.png", "Evolución temporal de palabras clave dominantes", "Periodo", "Palabra clave"),
        ("method_application_matrix", "ai_method_by_application_scopus.png", "Principales cruces entre método de IA y aplicación", "Aplicación", "Método"),
        ("method_region_matrix", "ai_method_by_region_scopus.png", "Métodos de IA por grupo regional", "Grupo regional", "Método"),
        ("application_region_matrix", "application_by_region_scopus.png", "Aplicaciones forenses por grupo regional", "Grupo regional", "Aplicación"),
    ]
    for key, filename, title, xlabel, ylabel in heatmap_specs:
        matrix = tables[key]
        if matrix.empty:
            continue
        fig_width = max(7.5, 0.75 * len(matrix.columns) + 4)
        fig_height = max(4.5, 0.38 * len(matrix.index) + 2)
        fig, ax = plt.subplots(figsize=(fig_width, fig_height))
        image = ax.imshow(matrix.values, cmap="YlGnBu", aspect="auto")
        ax.set_xticks(range(len(matrix.columns)), matrix.columns, rotation=35, ha="right")
        ax.set_yticks(range(len(matrix.index)), matrix.index)
        for row in range(len(matrix.index)):
            for column in range(len(matrix.columns)):
                value = matrix.iloc[row, column]
                text = f"{value:.1f}" if isinstance(value, float) else str(value)
                ax.text(column, row, text, ha="center", va="center", fontsize=7)
        ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
        fig.colorbar(image, ax=ax, shrink=0.8)
        fig.tight_layout()
        fig.savefig(V2_FIGURES_DIR / filename, dpi=300)
        plt.close(fig)


def generate_scopus_results(
    records: pd.DataFrame,
    *,
    frozen_validation: bool = False,
) -> Dict[str, Any]:
    """Generate the complete Scopus result set and return manuscript metrics."""
    df = records.copy()
    for column in [
        "is_latin_affiliation", "is_oecd_affiliation", "is_g7_affiliation",
        "is_latin_context", "is_international", "has_abstract", "has_keywords",
        "missing_affiliation_geography",
    ]:
        df[column] = _bool(df[column])
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    df["citations_scopus"] = pd.to_numeric(df["citations_scopus"], errors="coerce").fillna(0)
    scopus = df[df["cohort"].isin(SCOPUS_COHORTS)].copy()
    scopus["region_group"] = scopus.apply(_region_group, axis=1)
    scopus["period"] = scopus["year"].map(_period)
    if frozen_validation:
        calibration = json.loads(
            (V2_DATA_DIR / "validation" / "latin_application_validation_summary.json")
            .read_text(encoding="utf-8")
        )
        thematic_validation = json.loads(
            (V2_DATA_DIR / "validation" / "thematic_validation_summary.json")
            .read_text(encoding="utf-8")
        )
    else:
        calibration = _write_latin_validation_files(scopus)
        thematic_validation = _write_thematic_validation_sample(scopus)

    ranked_scopus = scopus.sort_values(
        ["citations_scopus", "record_id"],
        ascending=[False, True],
        kind="mergesort",
    )
    top_five = ranked_scopus.head(5).copy()
    top_indices = list(top_five.index)
    top_index = top_indices[0]
    top_record = scopus.loc[top_index]

    def normalized_citation_scenario(frame: pd.DataFrame) -> pd.DataFrame:
        scenario = frame.copy()
        scenario["year_mean_scenario"] = scenario.groupby("year")[
            "citations_scopus"
        ].transform("mean")
        scenario["year_normalized_citation_ratio_scenario"] = (
            scenario["citations_scopus"]
            / scenario["year_mean_scenario"].replace(0, pd.NA)
        ).fillna(0)
        scenario["year_document_type_mean_scenario"] = scenario.groupby(
            ["year", "document_type"]
        )["citations_scopus"].transform("mean")
        scenario["year_document_type_normalized_ratio_scenario"] = (
            scenario["citations_scopus"]
            / scenario["year_document_type_mean_scenario"].replace(0, pd.NA)
        ).fillna(0)
        return scenario

    citation_scenarios = {
        remove_n: normalized_citation_scenario(
            scopus.drop(index=top_indices[:remove_n])
        )
        for remove_n in (0, 1, 2, 3, 5)
    }
    robust = citation_scenarios[1].copy()
    robust["year_mean_robust"] = robust["year_mean_scenario"]
    robust["year_normalized_citation_ratio"] = robust[
        "year_normalized_citation_ratio_scenario"
    ]
    robust["year_document_type_mean_robust"] = robust[
        "year_document_type_mean_scenario"
    ]
    robust["year_document_type_normalized_ratio"] = robust[
        "year_document_type_normalized_ratio_scenario"
    ]
    q1 = float(scopus["citations_scopus"].quantile(0.25))
    median = float(scopus["citations_scopus"].median())
    q3 = float(scopus["citations_scopus"].quantile(0.75))
    iqr = q3 - q1
    tukey_upper = q3 + 1.5 * iqr
    ordered_citations = scopus["citations_scopus"].sort_values(ascending=False)
    pd.DataFrame([{
        "records": len(scopus),
        "q1": q1,
        "median": median,
        "q3": q3,
        "iqr": iqr,
        "tukey_upper_fence": tukey_upper,
        "records_above_tukey_upper_fence": int(
            scopus["citations_scopus"].gt(tukey_upper).sum()
        ),
        "maximum_citations": float(ordered_citations.iloc[0]),
        "second_highest_citations": float(ordered_citations.iloc[1]),
        "third_highest_citations": float(ordered_citations.iloc[2]),
        "fourth_highest_citations": float(ordered_citations.iloc[3]),
        "fifth_highest_citations": float(ordered_citations.iloc[4]),
    }]).to_csv(
        V2_TABLES_DIR / "citation_distribution_boxplot_summary.csv",
        index=False,
    )
    pd.DataFrame([
        {
            "citation_rank": rank,
            "record_id": row.record_id,
            "title": row.title,
            "year": int(row.year),
            "source": row.source,
            "citations_scopus": int(row.citations_scopus),
            "is_latin_affiliation": bool(row.is_latin_affiliation),
            "is_oecd_g7_affiliation": bool(
                row.is_oecd_affiliation or row.is_g7_affiliation
            ),
            "country_codes": row.country_codes,
        }
        for rank, row in enumerate(top_five.itertuples(index=False), start=1)
    ]).to_csv(V2_TABLES_DIR / "citation_top5_records_scopus.csv", index=False)

    annual = scopus.groupby("year").size().reset_index(name="records")
    annual["year"] = annual["year"].astype(int)
    annual["observed_partial"] = annual["year"].eq(2026)
    annual.to_csv(V2_TABLES_DIR / "publications_by_year_scopus.csv", index=False)

    regional_annual = (
        scopus.groupby(["year", "region_group"]).size().reset_index(name="records")
    )
    regional_annual["year"] = regional_annual["year"].astype(int)
    full_index = pd.MultiIndex.from_product(
        [sorted(scopus["year"].dropna().astype(int).unique()), REGION_ORDER],
        names=["year", "region_group"],
    )
    regional_annual = (
        regional_annual.set_index(["year", "region_group"])
        .reindex(full_index, fill_value=0).reset_index()
    )
    regional_annual.to_csv(V2_TABLES_DIR / "regional_publications_by_year_scopus.csv", index=False)

    overlap = int((scopus["is_latin_affiliation"] & (scopus["is_oecd_affiliation"] | scopus["is_g7_affiliation"])).sum())
    scopes = [
        ("global", pd.Series(True, index=scopus.index)),
        ("latin_america", scopus["is_latin_affiliation"]),
        ("oecd_g7", scopus["is_oecd_affiliation"] | scopus["is_g7_affiliation"]),
    ]
    gap_rows = []
    for scope, mask in scopes:
        ids = set(scopus.loc[mask, "record_id"])
        robust_scope = robust[robust["record_id"].isin(ids)]
        gap_rows.append({
            "scope": scope,
            "records": int(mask.sum()),
            "records_pct": round(mask.mean() * 100, 2),
            "citations_full": int(scopus.loc[mask, "citations_scopus"].sum()),
            "full_citations_pct": round(scopus.loc[mask, "citations_scopus"].sum() / scopus["citations_scopus"].sum() * 100, 2),
            "robust_records": len(robust_scope),
            "citations_robust": int(robust_scope["citations_scopus"].sum()),
            "robust_citations_pct": round(robust_scope["citations_scopus"].sum() / robust["citations_scopus"].sum() * 100, 2),
            "robust_mean_citations": round(robust_scope["citations_scopus"].mean(), 2),
            "robust_median_citations": round(robust_scope["citations_scopus"].median(), 2),
            "robust_mean_year_normalized_ratio": round(robust_scope["year_normalized_citation_ratio"].mean(), 3),
            "regional_overlap_records": overlap if scope != "global" else 0,
        })
    regional_gap = pd.DataFrame(gap_rows)
    regional_gap.to_csv(V2_TABLES_DIR / "regional_gap_scopus.csv", index=False)

    region_doc = (
        scopus.groupby(["document_type", "region_group"]).size()
        .unstack(fill_value=0).reindex(columns=REGION_ORDER, fill_value=0)
    )
    region_doc["global"] = region_doc.sum(axis=1)
    region_doc.reset_index().to_csv(V2_TABLES_DIR / "document_types_by_region_scopus.csv", index=False)

    metadata_rows = []
    for scope, group in [
        ("global", scopus),
        ("latin_america", scopus[scopus["is_latin_affiliation"]]),
        ("oecd_g7", scopus[scopus["is_oecd_affiliation"] | scopus["is_g7_affiliation"]]),
    ]:
        metadata_rows.append({
            "scope": scope,
            "records": len(group),
            "abstract_n": int(group["has_abstract"].sum()),
            "abstract_pct": round(group["has_abstract"].mean() * 100, 2),
            "keywords_n": int(group["has_keywords"].sum()),
            "keywords_pct": round(group["has_keywords"].mean() * 100, 2),
            "known_geography_n": int(group["country_codes"].fillna("").astype(bool).sum()),
            "known_geography_pct": round(group["country_codes"].fillna("").astype(bool).mean() * 100, 2),
        })
    metadata = pd.DataFrame(metadata_rows)
    metadata.to_csv(V2_TABLES_DIR / "metadata_coverage_scopus.csv", index=False)

    country_names = _country_name_map(scopus)
    country_counter: Counter = Counter()
    collaboration_counter: Counter = Counter()
    for codes in scopus["country_codes"]:
        unique_codes = sorted(set(_split(codes)))
        country_counter.update(unique_codes)
        collaboration_counter.update(itertools.combinations(unique_codes, 2))
    top_countries = pd.DataFrame([
        {"country_code": code, "country": country_names.get(code, code), "records": count}
        for code, count in country_counter.most_common()
    ])
    top_countries.to_csv(V2_TABLES_DIR / "top_countries_scopus.csv", index=False)
    collaboration = pd.DataFrame([
        {
            "country_a_code": left,
            "country_b_code": right,
            "country_a": country_names.get(left, left),
            "country_b": country_names.get(right, right),
            "pair": f"{country_names.get(left, left)} / {country_names.get(right, right)}",
            "records": count,
        }
        for (left, right), count in collaboration_counter.most_common()
    ])
    collaboration.to_csv(V2_TABLES_DIR / "country_collaboration_edges_scopus.csv", index=False)

    top_sources = (
        scopus.groupby("source").size().reset_index(name="records")
        .sort_values(["records", "source"], ascending=[False, True])
    )
    top_sources.to_csv(V2_TABLES_DIR / "top_sources_scopus.csv", index=False)
    source_full = scopus.groupby("source").agg(
        records_full=("record_id", "size"),
        citations_full=("citations_scopus", "sum"),
        mean_citations_full=("citations_scopus", "mean"),
    )
    source_robust = robust.groupby("source").agg(
        records_robust=("record_id", "size"),
        citations_robust=("citations_scopus", "sum"),
        mean_citations_robust=("citations_scopus", "mean"),
        median_citations_robust=("citations_scopus", "median"),
    )
    source_impact = (
        source_full.join(source_robust, how="left").fillna(0).reset_index()
        .sort_values(["citations_robust", "records_robust", "source"], ascending=[False, False, True])
    )
    for column in ["records_full", "citations_full", "records_robust", "citations_robust"]:
        source_impact[column] = source_impact[column].astype(int)
    for column in ["mean_citations_full", "mean_citations_robust", "median_citations_robust"]:
        source_impact[column] = source_impact[column].round(2)
    source_impact.to_csv(V2_TABLES_DIR / "source_impact_scopus.csv", index=False)

    themes = _theme_table(scopus, robust)
    themes.to_csv(V2_TABLES_DIR / "accounting_forensic_themes_scopus.csv", index=False)

    top_keywords = pd.DataFrame(
        _keyword_counts(scopus).most_common(),
        columns=["keyword", "records"],
    )
    top_keywords.to_csv(V2_TABLES_DIR / "top_keywords_scopus.csv", index=False)
    edges, clusters, cluster_summary, graph = _keyword_network(scopus)
    edges.to_csv(V2_TABLES_DIR / "keyword_cooccurrence_edges_scopus.csv", index=False)
    clusters.to_csv(V2_TABLES_DIR / "keyword_clusters_scopus.csv", index=False)
    cluster_summary.to_csv(V2_TABLES_DIR / "keyword_cluster_summary_scopus.csv", index=False)

    period_keyword_counts = {}
    selected_evolution_keywords = set()
    for period in PERIOD_ORDER:
        counts = _evolution_keyword_counts(scopus[scopus["period"].eq(period)])
        period_keyword_counts[period] = counts
        selected_evolution_keywords.update(keyword for keyword, _ in counts.most_common(8))
    selected_evolution_keywords.update({
        "artificial intelligence", "fraud detection", "deep learning",
        "machine learning", "data mining",
    })
    trend_priority = [
        "fraud detection", "machine learning", "artificial intelligence",
        "deep learning", "data mining",
    ]
    other_evolution_keywords = sorted(
        selected_evolution_keywords.difference(trend_priority),
        key=lambda keyword: (
            -period_keyword_counts[PERIOD_ORDER[-1]][keyword],
            keyword,
        ),
    )
    evolution_keyword_order = trend_priority + other_evolution_keywords
    evolution_rows = [
        {
            "period": period,
            "keyword": keyword,
            "records": period_keyword_counts[period][keyword],
        }
        for keyword in evolution_keyword_order
        for period in PERIOD_ORDER
    ]
    evolution = pd.DataFrame(evolution_rows)
    evolution.to_csv(V2_TABLES_DIR / "thematic_evolution_keywords_scopus.csv", index=False)
    thematic_matrix = (
        evolution.pivot_table(index="keyword", columns="period", values="records", fill_value=0)
        .reindex(columns=PERIOD_ORDER, fill_value=0)
        .reindex(index=evolution_keyword_order)
    )
    thematic_matrix.to_csv(V2_TABLES_DIR / "thematic_evolution_matrix_scopus.csv")

    method_application_counter: Counter = Counter()
    method_region_counter: Counter = Counter()
    application_region_counter: Counter = Counter()
    application_counter: Counter = Counter()
    for row in scopus.itertuples(index=False):
        methods = _unique_terms(row.methods)
        applications = _unique_terms(row.applications)
        application_counter.update(applications)
        method_application_counter.update(itertools.product(methods, applications))
        method_region_counter.update((method, row.region_group) for method in methods)
        application_region_counter.update((application, row.region_group) for application in applications)
    method_application = pd.DataFrame([
        {
            "method": method,
            "method_label": _label(method, METHOD_LABELS),
            "application": application,
            "application_label": _label(application, APPLICATION_LABELS),
            "records": count,
        }
        for (method, application), count in method_application_counter.most_common()
    ])
    method_application.to_csv(V2_TABLES_DIR / "method_application_scopus.csv", index=False)

    group_sizes = scopus["region_group"].value_counts().to_dict()
    method_region = pd.DataFrame([
        {
            "method": method,
            "method_label": _label(method, METHOD_LABELS),
            "region_group": region,
            "region_label": REGION_LABELS[region],
            "records": count,
            "within_region_pct": round(count / group_sizes[region] * 100, 2),
        }
        for (method, region), count in method_region_counter.most_common()
    ])
    method_region.to_csv(V2_TABLES_DIR / "method_region_scopus.csv", index=False)
    application_region = pd.DataFrame([
        {
            "application": application,
            "application_label": _label(application, APPLICATION_LABELS),
            "region_group": region,
            "region_label": REGION_LABELS[region],
            "records": count,
            "within_region_pct": round(count / group_sizes[region] * 100, 2),
        }
        for (application, region), count in application_region_counter.most_common()
    ])
    application_region.to_csv(V2_TABLES_DIR / "application_region_scopus.csv", index=False)

    latin_mask = scopus["is_latin_affiliation"]
    regional_application_rows = []
    for application in APPLICATION_PATTERNS:
        detected = scopus["applications"].fillna("").map(lambda value: application in _unique_terms(value))
        for scope, scope_mask in [("latin_america", latin_mask), ("non_latin_america", ~latin_mask)]:
            successes = int((detected & scope_mask).sum())
            total = int(scope_mask.sum())
            low, high = _wilson(successes, total)
            regional_application_rows.append({
                "application": application,
                "application_label": _label(application, APPLICATION_LABELS),
                "scope": scope,
                "records": successes,
                "scope_records": total,
                "within_scope_pct": round(successes / total * 100, 2),
                "wilson_95_low_pct": round(low * 100, 2),
                "wilson_95_high_pct": round(high * 100, 2),
            })
    regional_application_comparison = pd.DataFrame(regional_application_rows)
    regional_application_comparison.to_csv(
        V2_TABLES_DIR / "latin_vs_nonlatin_applications_scopus.csv",
        index=False,
    )

    application_overall = pd.DataFrame([
        {
            "application": application,
            "application_label": _label(application, APPLICATION_LABELS),
            "records": count,
            "within_scopus_pct": round(count / len(scopus) * 100, 2),
        }
        for application, count in application_counter.most_common()
    ])

    method_application_matrix = method_application.head(40).pivot_table(
        index="method_label", columns="application_label", values="records", fill_value=0
    )
    method_application_matrix = method_application_matrix.loc[
        method_application_matrix.sum(axis=1).sort_values(ascending=False).head(10).index,
        method_application_matrix.sum(axis=0).sort_values(ascending=False).head(10).index,
    ]
    method_region_matrix = method_region.pivot_table(
        index="method_label", columns="region_label", values="within_region_pct", fill_value=0
    )
    method_region_matrix = method_region_matrix.loc[
        method_region_matrix.sum(axis=1).sort_values(ascending=False).head(10).index,
        [REGION_LABELS[region] for region in REGION_ORDER],
    ]
    application_region_matrix = application_region.pivot_table(
        index="application_label", columns="region_label", values="within_region_pct", fill_value=0
    )
    application_region_matrix = application_region_matrix.loc[
        application_region_matrix.sum(axis=1).sort_values(ascending=False).head(11).index,
        [REGION_LABELS[region] for region in REGION_ORDER],
    ]
    method_application_matrix.to_csv(V2_TABLES_DIR / "ai_method_by_application_matrix_scopus.csv")
    method_region_matrix.to_csv(V2_TABLES_DIR / "ai_method_by_region_matrix_scopus.csv")
    application_region_matrix.to_csv(V2_TABLES_DIR / "application_by_region_matrix_scopus.csv")

    scenario_names = {
        0: "all_records",
        1: "without_top_1",
        2: "without_top_2",
        3: "without_top_3",
        5: "without_top_5",
    }
    full_total_citations = float(scopus["citations_scopus"].sum())
    citation_topn_rows = []
    citation_topn_source_rows = []
    for remove_n, analysis_df in citation_scenarios.items():
        scenario_total = float(analysis_df["citations_scopus"].sum())
        remaining_max = int(analysis_df["citations_scopus"].max())
        for scope, mask in [
            ("global", pd.Series(True, index=analysis_df.index)),
            ("latin_america", analysis_df["is_latin_affiliation"]),
            ("oecd_g7", analysis_df["is_oecd_affiliation"] | analysis_df["is_g7_affiliation"]),
        ]:
            subset = analysis_df[mask]
            if scope == "global":
                full_scope = scopus
            elif scope == "latin_america":
                full_scope = scopus[scopus["is_latin_affiliation"]]
            else:
                full_scope = scopus[
                    scopus["is_oecd_affiliation"] | scopus["is_g7_affiliation"]
                ]
            citation_topn_rows.append({
                "scenario": scenario_names[remove_n],
                "removed_top_n": remove_n,
                "scope": scope,
                "records": len(subset),
                "total_citations": int(subset["citations_scopus"].sum()),
                "citations_removed_from_scope": int(
                    full_scope["citations_scopus"].sum()
                    - subset["citations_scopus"].sum()
                ),
                "full_citations_removed_pct": round(
                    (full_total_citations - scenario_total)
                    / full_total_citations
                    * 100,
                    2,
                ),
                "citation_share_pct": round(
                    subset["citations_scopus"].sum() / scenario_total * 100,
                    2,
                ),
                "mean_citations": round(subset["citations_scopus"].mean(), 2),
                "median_citations": round(subset["citations_scopus"].median(), 2),
                "mean_year_normalized_ratio": round(
                    subset["year_normalized_citation_ratio_scenario"].mean(),
                    3,
                ),
                "mean_year_document_type_normalized_ratio": round(
                    subset[
                        "year_document_type_normalized_ratio_scenario"
                    ].mean(),
                    3,
                ),
                "maximum_remaining_citations": remaining_max,
            })
        source_ranking = (
            analysis_df.groupby("source")
            .agg(
                records=("record_id", "size"),
                citations=("citations_scopus", "sum"),
                mean_citations=("citations_scopus", "mean"),
            )
            .reset_index()
            .sort_values(
                ["citations", "records", "source"],
                ascending=[False, False, True],
            )
            .head(5)
        )
        for rank, row in enumerate(
            source_ranking.to_dict("records"), start=1
        ):
            citation_topn_source_rows.append({
                "scenario": scenario_names[remove_n],
                "removed_top_n": remove_n,
                "rank": rank,
                "source": row["source"],
                "records": int(row["records"]),
                "citations": int(row["citations"]),
                "mean_citations": round(float(row["mean_citations"]), 2),
            })
    citation_topn = pd.DataFrame(citation_topn_rows)
    citation_topn.to_csv(
        V2_TABLES_DIR / "citation_sensitivity_topn_scopus.csv",
        index=False,
    )
    citation_topn_sources = pd.DataFrame(citation_topn_source_rows)
    citation_topn_sources.to_csv(
        V2_TABLES_DIR / "citation_sensitivity_topn_sources_scopus.csv",
        index=False,
    )

    citation_sensitivity = citation_topn[
        citation_topn["removed_top_n"].isin([0, 1])
    ][
        [
            "scenario", "scope", "records", "total_citations",
            "mean_citations", "median_citations",
        ]
    ].copy()
    citation_sensitivity["analysis"] = citation_sensitivity["scenario"].map({
        "all_records": "all_scopus",
        "without_top_1": "without_top_cited",
    })
    citation_sensitivity = citation_sensitivity[
        [
            "analysis", "scope", "records", "total_citations",
            "mean_citations", "median_citations",
        ]
    ]
    citation_sensitivity.to_csv(V2_TABLES_DIR / "citation_outlier_sensitivity.csv", index=False)
    citation_sensitivity.to_csv(V2_TABLES_DIR / "citation_sensitivity_full_vs_robust_scopus.csv", index=False)

    document_citations = (
        robust.groupby("document_type")["citations_scopus"]
        .agg(records="size", total_citations="sum", mean_citations="mean", median_citations="median")
        .reset_index()
    )
    document_citations[["mean_citations", "median_citations"]] = document_citations[
        ["mean_citations", "median_citations"]
    ].round(2)
    document_citations.to_csv(V2_TABLES_DIR / "citations_by_document_type_robust_scopus.csv", index=False)
    robust[[
        "record_id", "year", "document_type", "citations_scopus",
        "year_mean_robust", "year_normalized_citation_ratio",
        "year_document_type_mean_robust", "year_document_type_normalized_ratio",
    ]].to_csv(V2_TABLES_DIR / "citation_normalization_by_year_scopus.csv", index=False)
    robust[[
        "record_id", "year", "document_type", "citations_scopus",
        "year_document_type_mean_robust", "year_document_type_normalized_ratio",
        "is_latin_affiliation", "is_oecd_affiliation", "is_g7_affiliation",
    ]].to_csv(
        V2_TABLES_DIR / "citation_normalization_by_year_document_type_scopus.csv",
        index=False,
    )

    article_review_rows = []
    for analysis, analysis_df in [("all_scopus", scopus), ("without_top_cited", robust)]:
        restricted = analysis_df[analysis_df["document_type"].isin(["Article", "Review"])]
        for scope, mask in [
            ("global", pd.Series(True, index=restricted.index)),
            ("latin_america", restricted["is_latin_affiliation"]),
            ("oecd_g7", restricted["is_oecd_affiliation"] | restricted["is_g7_affiliation"]),
        ]:
            subset = restricted[mask]
            article_review_rows.append({
                "analysis": analysis,
                "scope": scope,
                "records": len(subset),
                "total_citations": int(subset["citations_scopus"].sum()),
                "mean_citations": round(subset["citations_scopus"].mean(), 2),
                "median_citations": round(subset["citations_scopus"].median(), 2),
            })
    pd.DataFrame(article_review_rows).to_csv(
        V2_TABLES_DIR / "citation_sensitivity_articles_reviews_scopus.csv",
        index=False,
    )

    tables = {
        "annual": annual,
        "regional_annual": regional_annual,
        "regional_gap": regional_gap,
        "top_countries": top_countries,
        "top_sources": top_sources,
        "source_impact": source_impact,
        "collaboration": collaboration,
        "top_keywords": top_keywords,
        "keyword_clusters": clusters,
        "keyword_cluster_summary": cluster_summary,
        "thematic_matrix": thematic_matrix,
        "method_application_matrix": method_application_matrix,
        "method_region_matrix": method_region_matrix,
        "application_region_matrix": application_region_matrix,
        "application_overall": application_overall,
        "citation_topn": citation_topn,
        "citation_topn_sources": citation_topn_sources,
    }
    _plot_results(scopus, robust, tables, graph)

    robust_gap = regional_gap.set_index("scope")
    result = {
        "citation_primary_analysis": "without_top_cited",
        "citation_primary_records": len(robust),
        "citation_full_records": len(scopus),
        "citations_full": int(scopus["citations_scopus"].sum()),
        "citations_robust": int(robust["citations_scopus"].sum()),
        "citation_outlier_record_id": str(top_record["record_id"]),
        "citation_outlier_title": str(top_record["title"]),
        "citation_outlier_source": str(top_record["source"]),
        "citation_outlier_year": int(top_record["year"]),
        "citation_outlier_citations": int(top_record["citations_scopus"]),
        "regional_overlap_records": overlap,
        "unknown_geography_records": int(scopus["region_group"].eq("not_determined").sum()),
        "latin_robust_citations": int(robust_gap.loc["latin_america", "citations_robust"]),
        "oecd_g7_robust_citations": int(robust_gap.loc["oecd_g7", "citations_robust"]),
        "latin_robust_citation_share_pct": float(robust_gap.loc["latin_america", "robust_citations_pct"]),
        "oecd_g7_robust_citation_share_pct": float(robust_gap.loc["oecd_g7", "robust_citations_pct"]),
        "latin_robust_mean_citations": float(robust_gap.loc["latin_america", "robust_mean_citations"]),
        "oecd_g7_robust_mean_citations": float(robust_gap.loc["oecd_g7", "robust_mean_citations"]),
        "latin_robust_median_citations": float(robust_gap.loc["latin_america", "robust_median_citations"]),
        "oecd_g7_robust_median_citations": float(robust_gap.loc["oecd_g7", "robust_median_citations"]),
        "latin_robust_year_normalized_ratio": float(robust_gap.loc["latin_america", "robust_mean_year_normalized_ratio"]),
        "oecd_g7_robust_year_normalized_ratio": float(robust_gap.loc["oecd_g7", "robust_mean_year_normalized_ratio"]),
        "keyword_records": int(scopus["has_keywords"].sum()),
        "abstract_records": int(scopus["has_abstract"].sum()),
        "keyword_clusters": int(cluster_summary["cluster"].nunique()) if not cluster_summary.empty else 0,
        "latin_application_calibration": calibration,
        "latin_application_validation": calibration,
        "thematic_validation": thematic_validation,
        "observed_2026_records": int(
            annual.loc[annual["year"].eq(2026), "records"].iloc[0]
        ),
        "observed_2026_cutoff": "2026-07-22",
    }
    write_json(V2_OUTPUT_DIR / "scopus_results_summary.json", result)
    return result
