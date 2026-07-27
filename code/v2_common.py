#!/usr/bin/env python
"""Shared utilities for the Version 2 multi-database bibliometric pipeline."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


ROOT = Path(__file__).resolve().parents[1]
V2_DIR = ROOT
V2_DATA_DIR = ROOT / "data"
V2_OUTPUT_DIR = Path(os.environ.get("BIBLIO_OUTPUT_DIR", ROOT / "results"))
V2_TABLES_DIR = V2_OUTPUT_DIR / "tables"
V2_FIGURES_DIR = V2_OUTPUT_DIR / "figures"
V2_MANUSCRIPT_DIR = ROOT / "supplement"
CACHE_DIR = ROOT / ".cache" / "api"
CONFIG_PATH = ROOT / "config" / "config.json"

SCOPUS_SEARCH_URL = "https://api.elsevier.com/content/search/scopus"
SCOPUS_ABSTRACT_URL = "https://api.elsevier.com/content/abstract/scopus_id"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"


LATIN_AMERICA = {
    "AR": "Argentina", "BO": "Bolivia", "BR": "Brazil", "BZ": "Belize",
    "CL": "Chile", "CO": "Colombia", "CR": "Costa Rica", "CU": "Cuba",
    "DO": "Dominican Republic", "EC": "Ecuador", "GT": "Guatemala",
    "GY": "Guyana", "HN": "Honduras", "HT": "Haiti", "MX": "Mexico",
    "NI": "Nicaragua", "PA": "Panama", "PE": "Peru", "PR": "Puerto Rico",
    "PY": "Paraguay", "SR": "Suriname", "SV": "El Salvador",
    "UY": "Uruguay", "VE": "Venezuela",
}

OECD_CODES = {
    "AU", "AT", "BE", "CA", "CL", "CO", "CR", "CZ", "DK", "EE", "FI",
    "FR", "DE", "GR", "HU", "IS", "IE", "IL", "IT", "JP", "KR", "LV",
    "LT", "LU", "MX", "NL", "NZ", "NO", "PL", "PT", "SK", "SI", "ES",
    "SE", "CH", "TR", "GB", "US",
}
G7_CODES = {"CA", "FR", "DE", "IT", "JP", "GB", "US"}

COUNTRY_ALIASES = {
    "brasil": "BR", "brazil": "BR", "méxico": "MX", "mexico": "MX",
    "perú": "PE", "peru": "PE", "panamá": "PA", "panama": "PA",
    "turkiye": "TR", "türkiye": "TR", "turkey": "TR",
    "united states": "US", "united states of america": "US", "usa": "US",
    "u.s.a.": "US", "united kingdom": "GB", "uk": "GB", "england": "GB",
    "south korea": "KR", "republic of korea": "KR", "korea": "KR",
    "czech republic": "CZ", "czechia": "CZ", "slovak republic": "SK",
}
for _code, _name in LATIN_AMERICA.items():
    COUNTRY_ALIASES.setdefault(_name.lower(), _code)

AI_TERMS = (
    "artificial intelligence", "machine learning", "deep learning", "data mining",
    "natural language processing", "neural network", "blockchain", "anomaly detection",
    "graph neural", "explainable ai", " xai ", "inteligencia artificial",
    "aprendizaje automático", "aprendizaje automatico", "aprendizado de máquina",
    "aprendizado de maquina", "minería de datos", "mineria de datos",
)

DOMAIN_TERMS = (
    "forensic audit", "forensic accounting", "forensic analytics", "fraud detection",
    "financial fraud", "financial statement fraud", "accounting fraud", "economic crime",
    "procurement fraud", "public procurement", "tax evasion", "tax fraud", "taxation",
    "money laundering", "corruption", "internal control", "regulatory compliance",
    "auditoría forense", "auditoria forense", "contabilidad forense",
    "contabilidade forense", "detección de fraude", "deteccion de fraude",
)

FINANCIAL_ANCHORS = (
    "audit", "account", "financial", "fraud", "tax", "procurement", "corruption",
    "money laundering", "internal control", "compliance", "regulator", "government",
    "contab", "auditor", "tribut", "contratación pública", "contratacion publica",
)

CYBER_ONLY_TERMS = (
    "network forensic", "digital forensic evidence", "botnet", "malware", "intrusion detection",
    "cyber forensic", "internet of things forensic", "iot forensic", "computer forensic",
)

AI_IMPLEMENTATION_TERMS = (
    "we apply", "we applied", "this study applies", "using", "used", "employ",
    "propose", "develop", "train", "dataset", "algorithm", "computational model",
    "classification", "prediction", "predictive", "experimental", "accuracy",
    "methodology", "framework", "systematic review", "literature review",
    "integration of", "application of", "use of", "review of",
)

PROSPECTIVE_ONLY_TERMS = (
    "future research", "future work", "will focus", "should use", "could use",
    "may use", "recommended", "recommendation", "is required", "are required",
    "potential application", "emerging technological interventions",
)

EXTENDED_AI_TERMS = AI_TERMS + (
    "algorithm-based analysis", "algorithmic analysis", "algorithm-driven",
    "computational model", "random forest", "support vector", "decision tree",
    "xgboost", "lstm", "bi-lstm", "deep neural", "cryptoasset",
    "cryptocurrency", "bitcoin", "smart contract", "trustworthy ai",
    "intelligent system", "topic model", "classifier", "classification",
    "feature selection", "graph-based", "complex network", "anomalies",
    "algorithmic", "algorítmic", "predictive analytics",
)

DIRECT_FINANCIAL_DOMAIN_PATTERNS = (
    r"\bforensic (?:accounting|audit|auditing)\b",
    r"\b(?:contabilidad|contabilidade) forense\b", r"\bauditor[ií]a forense\b",
    r"\bfinancial statement fraud\b", r"\baccounting fraud\b", r"\bfinancial fraud\b",
    r"\b(?:transaction|payment|credit card|bank(?:ing)?|insurance|procurement|customs) fraud\b",
    r"\bfraud(?:ulent)? (?:transaction|payment|claim|account|statement)s?\b",
    r"\bfinancial irregularit(?:y|ies)\b", r"\birregularidad(?:es)? financiera?s?\b",
    r"\beconomic crime\b", r"\bfinancial crime\b",
    r"\b(?:bitcoin|cryptoasset|cryptocurrency|blockchain) forensic(?:s| investigation)?\b",
    r"\btax (?:fraud|evasion|compliance)\b", r"\b(?:fraude|evasi[oó]n) tributari[ao]\b",
    r"\bpublic procurement\b", r"\bprocurement fraud\b", r"\bcontrataci[oó]n p[uú]blica\b",
    r"\bmoney laundering\b", r"\banti-money laundering\b", r"\baml/cft\b",
    r"\blavado de (?:activos|dinero)\b",
    r"\banti-corruption\b", r"\banticorrupci[oó]n\b",
)

ACCOUNTING_DOMAIN_PATTERNS = (
    r"\baccount(?:ing|ancy|ant|ants)\b",
    r"\bcontabilidad\b", r"\bcontabilidade\b",
    r"\baudits?\b", r"\bauditing\b", r"\bauditor(?:s|ía|ia)?\b",
    r"\binternal control\b", r"\bcontrol interno\b",
)

FINANCIAL_DOMAIN_PATTERNS = DIRECT_FINANCIAL_DOMAIN_PATTERNS + ACCOUNTING_DOMAIN_PATTERNS

FRAUD_TERMS_PATTERN = r"\b(?:fraud|fraudulent|fraude|fraudulento?s?)\b"
CORRUPTION_TERMS_PATTERN = r"\b(?:corruption|corrupci[oó]n)\b"
FINANCIAL_CONTEXT_PATTERN = (
    r"\b(?:accounting|accountant|audit|auditing|auditor|financial statement|transaction|payment|"
    r"credit card|banking|insurance|fintech|public benefit|public sector|public administration|"
    r"government|procurement|customs|tax|tributari[ao]|bitcoin|ethereum|cryptoasset|cryptocurrency|"
    r"contabilidad|contabilidade|auditor[ií]a|sector p[uú]blico)\b"
)
INSTITUTIONAL_CORRUPTION_CONTEXT_PATTERN = (
    r"\b(?:public|government|administration|procurement|official|whistleblow|bribery|integrity|"
    r"legal|regulator|prevention|contrataci[oó]n|gobierno|administraci[oó]n|funcionari[oa]|"
    r"soborno|integridad|prevenci[oó]n)\w*\b"
)

METHOD_CODEBOOK: Dict[str, Dict[str, Any]] = {
    "machine_learning": {
        "display_label": "Aprendizaje automático (general/clásico)",
        "direct_terms": (
            "machine learning", "machine-learning", "aprendizaje automatico",
            "aprendizado de maquina", "support vector machine", "support vector classifier",
            "random forest", "decision tree", "xgboost", "lightgbm", "catboost",
            "gradient boosting", "adaboost", "ensemble learning", "supervised learning",
            "unsupervised learning", "semi-supervised learning", "meta-learning",
            "meta learning", "naive bayes", "k-nearest neighbor", "knn",
            "logistic regression",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "No se infiere desde aprendizaje profundo o redes neuronales.",
    },
    "deep_learning": {
        "display_label": "Aprendizaje profundo",
        "direct_terms": (
            "deep learning", "deep neural*", "convolutional neural*", "recurrent neural*",
            "graph neural*", "lstm", "bi-lstm", "bilstm", "transformer*", "autoencoder*",
            "adversarial autoencoder*", "generative adversarial network*", "gan",
            "bert", "graphsage", "vgg", "resnet", "mobilenet", "densenet",
            "large language model*", "llm", "attention mechanism*",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Se cuenta solo con una arquitectura profunda explícita.",
    },
    "natural_language_processing": {
        "display_label": "Procesamiento de lenguaje natural",
        "direct_terms": (
            "natural language processing", "nlp", "text mining", "language model*",
            "large language model*", "llm", "sentiment analysis", "text classification",
            "information extraction", "named entity recognition", "word embedding*",
            "bag of words", "bert",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Incluye modelos de lenguaje cuando procesan evidencia textual.",
    },
    "data_mining": {
        "display_label": "Minería y analítica de datos",
        "direct_terms": (
            "data mining", "mineria de datos", "mineracao de dados", "data analytics",
            "big data analytics", "predictive analytics", "data-driven", "process mining",
            "association rule*", "pattern recognition", "clustering", "cluster analysis",
        ),
        "context_rules": (),
        "exclude_terms": (
            "keyword clustering", "bibliometric clustering", "co-word clustering",
        ),
        "counting_note": "Excluye agrupamiento usado solo para mapas bibliométricos.",
    },
    "neural_networks": {
        "display_label": "Redes neuronales",
        "direct_terms": (
            "neural network*", "artificial neural network*", "red neuronal",
            "redes neuronales", "rede neural", "redes neurais", "cnn", "rnn",
            "lstm", "bi-lstm", "bilstm", "autoencoder*", "vgg", "resnet",
            "mobilenet", "densenet", "graphsage",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Puede coexistir con aprendizaje profundo si ambos tienen evidencia.",
    },
    "anomaly_detection": {
        "display_label": "Detección de anomalías",
        "direct_terms": (
            "anomaly detection", "anomalous pattern*", "outlier detection",
            "outlier analysis", "novelty detection", "isolation forest",
            "one-class support vector machine", "one-class svm", "local outlier factor",
            "kernel density estimation", "deteccion de anomalia*", "deteccao de anomalia*",
        ),
        "context_rules": (
            {
                "all": (
                    ("anomaly", "anomalies", "outlier*"),
                    ("detect*", "identif*", "classif*", "screen*", "flag*"),
                ),
                "exclude_terms": (),
                "note": "Anomalía junto con una acción de detección o identificación.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "Una mención aislada de anomalía no activa la categoría.",
    },
    "graph_methods": {
        "display_label": "Métodos de grafos y redes",
        "direct_terms": (
            "graph neural*", "network analysis", "network analytics", "network-based",
            "knowledge graph*", "graph-based", "complex network*", "node centrality",
            "graphsage", "graph convolutional network*", "relational graph*",
        ),
        "context_rules": (),
        "exclude_terms": (
            "co-authorship network", "coauthorship network", "co-citation network",
            "cocitation network", "keyword co-occurrence network",
            "keyword cooccurrence network", "bibliometric network", "citation network",
        ),
        "counting_note": "Excluye redes construidas únicamente para el análisis bibliométrico.",
    },
    "blockchain": {
        "display_label": "Blockchain y registros distribuidos",
        "direct_terms": (
            "blockchain", "distributed ledger*", "bitcoin", "ethereum", "cryptoasset*",
            "cryptocurrency", "cryptocurrencies", "smart contract*",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Cuenta la tecnología explícita, no solo el sector FinTech.",
    },
    "explainable_ai": {
        "display_label": "IA explicable e interpretable",
        "direct_terms": (
            "explainable ai", "explainable artificial intelligence", "xai",
            "interpretable machine learning", "model interpretability",
            "model explainability", "explanation method*", "shap", "shapley value*",
            "lime", "attention heatmap*",
        ),
        "context_rules": (
            {
                "all": (
                    ("interpretable", "explainable", "transparent"),
                    ("model*", "algorithm*", "prediction*", "artificial intelligence", "ai"),
                ),
                "exclude_terms": (),
                "note": "Interpretabilidad o transparencia referida al modelo.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "No se activa por transparencia institucional genérica.",
    },
}

APPLICATION_CODEBOOK: Dict[str, Dict[str, Any]] = {
    "financial_statement_fraud": {
        "display_label": "Fraude en estados financieros",
        "direct_terms": (
            "financial statement fraud", "fraudulent financial statement*",
            "financial reporting fraud", "earnings manipulation",
            "fraude en estados financieros", "fraude em demonstracoes financeiras",
        ),
        "context_rules": (
            {
                "all": (
                    (
                        "financial statement*", "financial report*", "annual report*",
                        "earnings", "estado* financiero*", "demonstrac* financeira*",
                    ),
                    (
                        "fraud*", "manipulat*", "misstatement*", "irregularit*",
                        "anomal*", "falsif*",
                    ),
                ),
                "exclude_terms": ("accounts payable", "cuentas por pagar"),
                "note": "Reporte financiero junto con fraude, manipulación o anomalía.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "Accounting fraud sin referencia al reporte financiero no basta.",
    },
    "fraud_detection": {
        "display_label": "Detección y prevención de fraude",
        "direct_terms": (
            "fraud detection", "fraud prevention", "fraud-hunting", "fraud hunting",
            "anti-fraud", "combating fraud", "financial irregularit*",
            "fraudulent transaction*", "deteccion de fraude", "prevencion del fraude",
            "deteccao de fraude", "prevencao de fraude",
        ),
        "context_rules": (
            {
                "all": (
                    ("fraud*", "fraude", "fraudulent*"),
                    (
                        "detect*", "prevent*", "predict*", "classif*", "identif*",
                        "screen*", "flag*", "risk assessment", "risk scoring",
                        "anomal*", "early warning",
                    ),
                ),
                "exclude_terms": (),
                "note": "Fraude o irregularidad junto con una acción analítica.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "Puede coexistir con una aplicación de fraude más específica.",
    },
    "forensic_accounting": {
        "display_label": "Contabilidad forense",
        "direct_terms": (
            "forensic accounting", "forensic accountant*", "forensic capacity",
            "bitcoin forensic", "contabilidad forense", "contabilidade forense",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Requiere una referencia forense explícita.",
    },
    "forensic_auditing": {
        "display_label": "Auditoría forense explícita",
        "direct_terms": (
            "forensic audit*", "forensic analytics", "auditing and forensic accounting",
            "auditoria forense", "auditoria forensica",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "No absorbe automáticamente cualquier apoyo a auditoría.",
    },
    "audit_support": {
        "display_label": "Apoyo y automatización de auditoría",
        "direct_terms": (
            "audit process", "audit automation", "automated audit*", "audit analytic*",
            "audit application*", "audit selection", "audit planning", "audit support",
            "support auditor*", "assist auditor*", "tax audit*",
            "government audit*", "dental audit*", "algorithmic audit*",
            "auditing information", "transform audit*", "auditoria fiscal",
            "auditoria tributaria", "selecao para auditoria", "apoio a auditoria",
        ),
        "context_rules": (
            {
                "all": (
                    ("audit*", "auditor*", "fiscaliz*"),
                    (
                        "support*", "automat*", "analytic*", "select*", "priorit*",
                        "detect*", "risk*", "anomal*", "information extraction",
                        "decision support", "artificial intelligence", "machine learning",
                    ),
                ),
                "exclude_terms": (
                    "audit committee", "audited financial statement*",
                    "auditor independence", "audit fee*",
                ),
                "note": "Auditoría junto con apoyo, automatización o analítica.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "Categoría separada de auditoría forense explícita.",
    },
    "corruption": {
        "display_label": "Corrupción y colusión",
        "direct_terms": (
            "corruption", "anti-corruption", "collusion", "bid-rigging",
            "operation car wash", "bribery", "kickback*", "overpricing",
            "corrupcion", "colusion", "soborno", "superfaturamento",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Incluye formas explícitas de colusión y soborno.",
    },
    "money_laundering": {
        "display_label": "Lavado de activos",
        "direct_terms": (
            "money laundering", "aml/cft", "anti-money laundering",
            "lavado de activos", "lavado de dinero", "lavagem de dinheiro",
        ),
        "context_rules": (
            {
                "all": (
                    ("bitcoin", "ethereum", "cryptoasset*", "cryptocurrency", "blockchain"),
                    ("illicit*", "suspicious transaction*", "aml"),
                ),
                "exclude_terms": (),
                "note": "Criptoactivos junto con actividad ilícita o transacción sospechosa.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "La tecnología blockchain sola no implica lavado.",
    },
    "internal_control": {
        "display_label": "Control interno y aseguramiento",
        "direct_terms": (
            "internal control*", "control interno", "controle interno",
            "control weakness*", "control environment", "fraud risk management",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Requiere una función de control o aseguramiento explícita.",
    },
    "tax_compliance": {
        "display_label": "Tributación y fiscalización",
        "direct_terms": (
            "tax fraud", "tax evasion", "tax compliance", "tax audit*", "taxation",
            "tax administration", "tax authority", "tax authorities", "tax return*",
            "under-reporting declaration*", "revenue service",
            "evasao fiscal", "fraude fiscal", "administracao tributaria",
            "autoridade fiscal", "auditoria tributaria", "tributaria", "tributario",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Incluye detección, cumplimiento y fiscalización tributaria.",
    },
    "public_sector": {
        "display_label": "Sector público y supervisión estatal",
        "direct_terms": (
            "public sector", "public administration", "public works", "public entit*",
            "government sector", "government agenc*", "fiscal oversight",
            "public finance", "sector publico", "entidad* publica*",
            "administracion publica", "administracao publica", "setor publico",
            "unified health system", "sus audit*", "state treasury office",
            "national treasury", "tax enforcement", "public prosecutor*",
            "attorney general of the national treasury",
        ),
        "context_rules": (
            {
                "all": (
                    (
                        "government*", "public authorit*", "tax authorit*",
                        "fiscal authorit*", "law enforcement",
                        "court*", "notary office*", "municipal*", "revenue service",
                        "police", "prosecutor*",
                    ),
                    (
                        "fraud*", "audit*", "tax*", "procurement", "financial*",
                        "accountability", "oversight", "compliance",
                        "money laundering", "irregularit*",
                    ),
                ),
                "exclude_terms": (),
                "note": "Institución estatal junto con una función financiera o de control.",
            },
        ),
        "exclude_terms": (),
        "counting_note": (
            "Una mención institucional aislada o a regulación privada no es suficiente; "
            "se admiten instituciones públicas identificables."
        ),
    },
    "public_procurement": {
        "display_label": "Contratación pública",
        "direct_terms": (
            "public procurement", "procurement fraud", "public contract*",
            "government procurement", "public tender*", "contratacion publica",
            "contrato* de obra* publica*", "licitacao publica", "compras publicas",
        ),
        "context_rules": (
            {
                "all": (
                    ("procurement", "tender*", "bidding", "public contract*"),
                    ("fraud*", "collusion", "corruption", "bid-rigging", "irregularit*"),
                ),
                "exclude_terms": (),
                "note": "Contratación o licitación junto con irregularidad.",
            },
        ),
        "exclude_terms": (),
        "counting_note": "Distingue contratación pública de compras privadas genéricas.",
    },
    "transaction_card_fraud": {
        "display_label": "Fraude transaccional y de tarjetas",
        "direct_terms": (
            "credit card fraud", "payment card fraud", "card transaction fraud",
            "transaction fraud", "payment fraud", "electronic payment fraud",
            "mobile money fraud", "fraude de cartao", "fraude transaccional",
        ),
        "context_rules": (),
        "exclude_terms": (),
        "counting_note": "Incluye tarjetas, pagos electrónicos y dinero móvil.",
    },
}

# Backward-compatible label registries used by validation and reporting code.
METHOD_PATTERNS = {
    label: tuple(rule["direct_terms"]) for label, rule in METHOD_CODEBOOK.items()
}
APPLICATION_PATTERNS = {
    label: tuple(rule["direct_terms"]) for label, rule in APPLICATION_CODEBOOK.items()
}

DOC_TYPE_MAP = {
    "article": "Article", "review": "Review", "book-chapter": "Book Chapter",
    "book_chapter": "Book Chapter", "book chapter": "Book Chapter",
    "proceedings-article": "Conference Paper", "conference paper": "Conference Paper",
    "conference-paper": "Conference Paper", "book": "Book", "paratext": "Conference Review",
    "editorial": "Editorial", "letter": "Letter", "other": "Other",
}


def ensure_directories() -> None:
    for path in (V2_DATA_DIR, V2_TABLES_DIR, V2_FIGURES_DIR, V2_MANUSCRIPT_DIR, CACHE_DIR):
        path.mkdir(parents=True, exist_ok=True)


def load_config() -> Dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def load_env_value(name: str, required: bool = True) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    for path in (ROOT / ".env", ROOT.parent / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, raw = line.split("=", 1)
            if key.strip().upper() == name.upper():
                return raw.strip().strip('"').strip("'")
    if required:
        raise RuntimeError("Missing credential: %s" % name)
    return ""


def as_list(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def strip_accents(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))


def normalize_title(value: Any) -> str:
    value = strip_accents(text(value).lower())
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def normalize_doi(value: Any) -> str:
    value = text(value).lower()
    value = re.sub(r"^https?://(dx\.)?doi\.org/", "", value)
    value = re.sub(r"^doi:\s*", "", value)
    return value.strip().rstrip(".")


def stable_record_id(source: str, row: Dict[str, Any]) -> str:
    if source == "scopus" and text(row.get("scopus_id")):
        return "S:%s" % text(row.get("scopus_id"))
    doi = normalize_doi(row.get("doi"))
    if doi:
        return "D:%s" % doi
    material = "%s|%s" % (normalize_title(row.get("title")), text(row.get("year")))
    return "%s:%s" % (source[:1].upper(), hashlib.sha1(material.encode("utf-8")).hexdigest()[:16])


def unique_join(values: Iterable[Any]) -> str:
    seen: Dict[str, None] = {}
    for value in values:
        cleaned = text(value)
        if cleaned:
            seen.setdefault(cleaned, None)
    return "; ".join(seen)


def split_semicolon(value: Any) -> List[str]:
    return [text(part) for part in re.split(r"\s*;\s*", text(value)) if text(part)]


def http_json(url: str, headers: Optional[Dict[str, str]] = None, retries: int = 4) -> Dict[str, Any]:
    request = urllib.request.Request(url, headers=headers or {"Accept": "application/json"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                body = exc.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError("HTTP %s for %s: %s" % (exc.code, url, body))
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries - 1:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError("Request failed: %s" % url)


def write_csv(path: Path, rows: Sequence[Dict[str, Any]], fieldnames: Optional[Sequence[str]] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        ordered: Dict[str, None] = {}
        for row in rows:
            for key in row:
                ordered.setdefault(key, None)
        fieldnames = list(ordered)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_year(value: Any) -> str:
    match = re.search(r"(?:19|20)\d{2}", text(value))
    return match.group(0) if match else ""


def parse_scopus_search_entry(entry: Dict[str, Any], tier: str, retrieved_at: str) -> Dict[str, Any]:
    affiliations = as_list(entry.get("affiliation"))
    aff_names = []
    countries = []
    for affiliation in affiliations:
        if isinstance(affiliation, dict):
            aff_names.append(affiliation.get("affilname", ""))
            countries.append(affiliation.get("affiliation-country", ""))
    authors = []
    for position, author in enumerate(as_list(entry.get("author")), start=1):
        if not isinstance(author, dict):
            continue
        name = author.get("authname") or " ".join(filter(None, [author.get("given-name"), author.get("surname")]))
        authors.append({
            "position": position, "display_name": text(name),
            "scopus_author_id": text(author.get("authid") or author.get("auid")),
            "openalex_author_id": "", "orcid": text(author.get("orcid")),
            "institutions": [], "countries": [], "source": "scopus_search",
        })
    creator = text(entry.get("dc:creator"))
    if not authors and creator:
        authors.append({
            "position": 1, "display_name": creator, "scopus_author_id": "",
            "openalex_author_id": "", "orcid": "", "institutions": [],
            "countries": [], "source": "scopus_dc_creator",
        })
    scopus_id = text(entry.get("dc:identifier")).replace("SCOPUS_ID:", "")
    keywords = []
    for key in ("authkeywords", "idxterms"):
        for item in as_list(entry.get(key)):
            keywords.append(item.get("$", "") if isinstance(item, dict) else item)
    return {
        "source_database": "scopus", "query_tier": tier, "retrieved_at": retrieved_at,
        "title": text(entry.get("dc:title")), "year": parse_year(entry.get("prism:coverDate")),
        "publication_date": text(entry.get("prism:coverDate")),
        "source": text(entry.get("prism:publicationName")),
        "doi": normalize_doi(entry.get("prism:doi")), "abstract": text(entry.get("dc:description")),
        "keywords": unique_join(keywords), "affiliations": unique_join(aff_names),
        "countries": unique_join(countries), "citations_scopus": text(entry.get("citedby-count")) or "0",
        "citations_openalex": "", "document_type": text(entry.get("subtypeDescription")),
        "language": text(entry.get("language")), "eid": text(entry.get("eid")),
        "scopus_id": scopus_id, "openalex_id": "", "openalex_scopus_id": "",
        "authors_json": json.dumps(authors, ensure_ascii=False),
        "authors": unique_join(a.get("display_name") for a in authors),
        "raw_source": "scopus_search",
    }


def parse_scopus_abstract(payload: Dict[str, Any]) -> Dict[str, Any]:
    response = payload.get("abstracts-retrieval-response", {})
    affiliations_by_id: Dict[str, Dict[str, str]] = {}
    aff_names, country_names = [], []
    for affiliation in as_list(response.get("affiliation")):
        if not isinstance(affiliation, dict):
            continue
        aff_id = text(affiliation.get("@id") or affiliation.get("afid"))
        item = {
            "id": aff_id, "name": text(affiliation.get("affilname")),
            "country": text(affiliation.get("affiliation-country")),
        }
        if aff_id:
            affiliations_by_id[aff_id] = item
        aff_names.append(item["name"])
        country_names.append(item["country"])
    container = response.get("authors") or {}
    authors = []
    for position, author in enumerate(as_list(container.get("author") if isinstance(container, dict) else container), start=1):
        if not isinstance(author, dict):
            continue
        name = author.get("ce:indexed-name") or author.get("authname")
        if not name:
            name = " ".join(filter(None, [author.get("ce:given-name"), author.get("ce:surname")]))
        institutions = []
        countries = []
        for aff_ref in as_list(author.get("affiliation")):
            if not isinstance(aff_ref, dict):
                continue
            aff_id = text(aff_ref.get("@id") or aff_ref.get("afid"))
            institution = affiliations_by_id.get(aff_id, {"id": aff_id, "name": "", "country": ""})
            institutions.append(institution)
            if institution.get("country"):
                countries.append(institution["country"])
        authors.append({
            "position": position, "display_name": text(name),
            "scopus_author_id": text(author.get("@auid") or author.get("authid") or author.get("auid")),
            "openalex_author_id": "", "orcid": text(author.get("orcid")),
            "institutions": institutions, "countries": countries, "source": "scopus_meta_abs",
        })
    auth_keywords = []
    for item in as_list((response.get("authkeywords") or {}).get("author-keyword")):
        auth_keywords.append(item.get("$", "") if isinstance(item, dict) else item)
    index_terms = []
    for item in as_list((response.get("idxterms") or {}).get("mainterm")):
        index_terms.append(item.get("$", "") if isinstance(item, dict) else item)
    return {
        "abstract": text(response.get("dc:description")),
        "keywords": unique_join(auth_keywords + index_terms),
        "affiliations": unique_join(aff_names), "countries": unique_join(country_names),
        "authors": authors,
    }


def reconstruct_abstract(inverted: Any) -> str:
    if not isinstance(inverted, dict):
        return ""
    positioned = []
    for word, indexes in inverted.items():
        for index in as_list(indexes):
            try:
                positioned.append((int(index), word))
            except (TypeError, ValueError):
                continue
    return " ".join(word for _, word in sorted(positioned))


def parse_openalex_work(work: Dict[str, Any], query_name: str, retrieved_at: str) -> Dict[str, Any]:
    authors = []
    aff_names, countries = [], []
    for position, authorship in enumerate(as_list(work.get("authorships")), start=1):
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") or {}
        institutions = []
        for institution in as_list(authorship.get("institutions")):
            if not isinstance(institution, dict):
                continue
            item = {
                "id": text(institution.get("id")).rsplit("/", 1)[-1],
                "name": text(institution.get("display_name")),
                "country": text(institution.get("country_code")),
            }
            institutions.append(item)
            aff_names.append(item["name"])
            countries.append(item["country"])
        for country in as_list(authorship.get("countries")):
            countries.append(country)
        authors.append({
            "position": position, "display_name": text(author.get("display_name")),
            "scopus_author_id": "", "openalex_author_id": text(author.get("id")).rsplit("/", 1)[-1],
            "orcid": text(author.get("orcid")), "institutions": institutions,
            "countries": [text(c) for c in as_list(authorship.get("countries")) if text(c)],
            "source": "openalex",
        })
    ids = work.get("ids") or {}
    primary_location = work.get("primary_location") or {}
    source = primary_location.get("source") or {}
    keyword_values = []
    for item in as_list(work.get("keywords")) + as_list(work.get("topics")):
        if isinstance(item, dict):
            keyword_values.append(item.get("display_name", ""))
    return {
        "source_database": "openalex", "query_tier": query_name, "retrieved_at": retrieved_at,
        "title": text(work.get("title") or work.get("display_name")),
        "year": text(work.get("publication_year")), "publication_date": text(work.get("publication_date")),
        "source": text(source.get("display_name")), "doi": normalize_doi(work.get("doi") or ids.get("doi")),
        "abstract": reconstruct_abstract(work.get("abstract_inverted_index")),
        "keywords": unique_join(keyword_values), "affiliations": unique_join(aff_names),
        "countries": unique_join(countries), "citations_scopus": "",
        "citations_openalex": text(work.get("cited_by_count")) or "0",
        "document_type": DOC_TYPE_MAP.get(text(work.get("type")).lower(), text(work.get("type")).title()),
        "language": text(work.get("language")), "eid": "", "scopus_id": "",
        "openalex_id": text(work.get("id")).rsplit("/", 1)[-1],
        "openalex_scopus_id": text(ids.get("scopus")).rsplit("/", 1)[-1],
        "authors_json": json.dumps(authors, ensure_ascii=False),
        "authors": unique_join(a.get("display_name") for a in authors),
        "raw_source": "openalex",
    }


def combine_text(row: Dict[str, Any]) -> str:
    return " %s " % " ".join(text(row.get(col)).lower() for col in ("title", "abstract", "keywords"))


def classification_text(row: Dict[str, Any]) -> str:
    """Return all textual evidence used by the versioned thematic codebook."""
    return " %s " % " ".join(
        text(row.get(col)).lower() for col in ("title", "abstract", "keywords")
    )


def normalize_rule_text(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", text(value).lower())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    normalized = re.sub(r"[-_/]+", " ", normalized)
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def classification_segments(row: Dict[str, Any]) -> List[Tuple[str, str]]:
    segments: List[Tuple[str, str]] = []
    title = text(row.get("title"))
    if title:
        segments.append(("title", normalize_rule_text(title)))
    abstract = text(row.get("abstract"))
    for sentence in re.split(r"(?<=[.!?])\s+|[\r\n]+", abstract):
        normalized = normalize_rule_text(sentence)
        if normalized:
            segments.append(("abstract", normalized))
    keywords = text(row.get("keywords"))
    for keyword in re.split(r";|\||,", keywords):
        normalized = normalize_rule_text(keyword)
        if normalized:
            segments.append(("keywords", normalized))
    return segments


def _term_regex(term: str) -> str:
    wildcard = str(term).endswith("*")
    normalized = normalize_rule_text(str(term)[:-1] if wildcard else term)
    escaped = re.escape(normalized).replace(r"\ ", r"\s+")
    suffix = r"\w*" if wildcard else ""
    return r"(?<!\w)%s%s(?!\w)" % (escaped, suffix)


def _first_matching_term(segment: str, terms: Sequence[str]) -> str:
    for term in terms:
        if re.search(_term_regex(str(term)), segment, flags=re.I):
            return str(term)
    return ""


def classify_codebook(
    row: Dict[str, Any],
    codebook: Dict[str, Dict[str, Any]],
    fallback_label: str,
    included: bool,
) -> Tuple[str, List[Dict[str, str]]]:
    labels: List[str] = []
    evidence: List[Dict[str, str]] = []
    segments = classification_segments(row)
    for label, rule in codebook.items():
        matched = False
        for field, segment in segments:
            if _first_matching_term(segment, rule.get("exclude_terms", ())):
                continue
            direct = _first_matching_term(segment, rule.get("direct_terms", ()))
            if direct:
                labels.append(label)
                evidence.append({
                    "label": label,
                    "field": field,
                    "rule_type": "direct",
                    "matched_pattern": direct,
                })
                matched = True
                break
            for context_rule in rule.get("context_rules", ()):
                if _first_matching_term(segment, context_rule.get("exclude_terms", ())):
                    continue
                group_matches = [
                    _first_matching_term(segment, group)
                    for group in context_rule.get("all", ())
                ]
                if group_matches and all(group_matches):
                    labels.append(label)
                    evidence.append({
                        "label": label,
                        "field": field,
                        "rule_type": "context",
                        "matched_pattern": " + ".join(group_matches),
                    })
                    matched = True
                    break
            if matched:
                break
    if included and not labels:
        labels.append(fallback_label)
        evidence.append({
            "label": fallback_label,
            "field": "record",
            "rule_type": "fallback",
            "matched_pattern": "no_specific_rule_matched",
        })
    return "; ".join(labels), evidence


def has_financial_domain_anchor(row: Dict[str, Any]) -> bool:
    title = text(row.get("title"))
    abstract = text(row.get("abstract"))
    content = "%s %s" % (title, abstract)
    if any(re.search(pattern, title, flags=re.I) for pattern in FINANCIAL_DOMAIN_PATTERNS):
        return True
    direct_occurrences = [
        len(re.findall(pattern, abstract, flags=re.I))
        for pattern in DIRECT_FINANCIAL_DOMAIN_PATTERNS
    ]
    if max(direct_occurrences, default=0) >= 2 or sum(direct_occurrences) >= 3:
        return True
    if sum(direct_occurrences) and len(re.findall(FRAUD_TERMS_PATTERN, abstract, flags=re.I)) >= 3:
        return True
    accounting_occurrences = [
        len(re.findall(pattern, abstract, flags=re.I))
        for pattern in ACCOUNTING_DOMAIN_PATTERNS
    ]
    if max(accounting_occurrences, default=0) >= 2:
        return True
    sentences = [title] + [
        part.strip() for part in re.split(r"(?<=[.!?])\s+", abstract) if part.strip()
    ]
    contextual_fraud_occurrences = sum(
        len(re.findall(FRAUD_TERMS_PATTERN, sentence, flags=re.I))
        for sentence in sentences
        if re.search(FINANCIAL_CONTEXT_PATTERN, sentence, flags=re.I)
    )
    if contextual_fraud_occurrences >= 2:
        return True
    return any(
        re.search(CORRUPTION_TERMS_PATTERN, sentence, flags=re.I)
        and re.search(INSTITUTIONAL_CORRUPTION_CONTEXT_PATTERN, sentence, flags=re.I)
        for sentence in sentences
    )


def has_substantive_ai_anchor(row: Dict[str, Any]) -> bool:
    title = text(row.get("title")).lower()
    abstract = text(row.get("abstract")).lower()
    if re.search(r"\bai\b", title) or any(term.strip() in title for term in EXTENDED_AI_TERMS):
        return True
    if not abstract:
        return False
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", abstract) if part.strip()]
    for sentence in sentences:
        if not re.search(r"\bai\b", sentence) and not any(term.strip() in sentence for term in EXTENDED_AI_TERMS):
            continue
        if any(cue in sentence for cue in PROSPECTIVE_ONLY_TERMS):
            continue
        if any(cue in sentence for cue in AI_IMPLEMENTATION_TERMS):
            return True
    return False


def matched_labels(content: str, patterns: Dict[str, Sequence[str]]) -> str:
    return "; ".join(label for label, terms in patterns.items() if any(term in content for term in terms))


def classify_methods(row: Dict[str, Any], included: bool) -> str:
    labels, _ = classify_codebook(
        row,
        METHOD_CODEBOOK,
        "other_ai_method",
        included and has_substantive_ai_anchor(row),
    )
    return labels


def classify_applications(row: Dict[str, Any], included: bool) -> str:
    labels, _ = classify_codebook(
        row,
        APPLICATION_CODEBOOK,
        "other_application",
        included,
    )
    return labels


def screen_record(row: Dict[str, Any], eligible_document_types: Sequence[str]) -> Dict[str, Any]:
    doc_type = text(row.get("document_type"))
    content = combine_text(row)
    core_fields = ("title", "year", "source", "document_type")
    missing_core = [field for field in core_fields if not text(row.get(field))]
    reasons = []
    if doc_type not in eligible_document_types:
        reasons.append("ineligible_document_type")
        decision = "exclude"
    elif missing_core:
        reasons.append("missing_core_metadata")
        decision = "uncertain"
    else:
        cyber = any(term in content for term in CYBER_ONLY_TERMS)
        has_ai = has_substantive_ai_anchor(row)
        has_domain = has_financial_domain_anchor(row)
        if cyber and not has_domain:
            reasons.append("pure_cyber_or_network_forensics")
            decision = "exclude"
        else:
            if not has_ai:
                reasons.append("no_ai_anchor_in_available_metadata")
            if not has_domain:
                reasons.append("no_forensic_accounting_anchor_in_available_metadata")
            decision = "include" if has_ai and has_domain else "uncertain"
    return {
        "screening_auto": decision,
        "screening_reason_primary": reasons[0] if reasons else "meets_automated_criteria",
        "screening_reason_secondary": "; ".join(reasons[1:]),
        "analysis_included": decision == "include",
        "missing_core_fields": "; ".join(missing_core),
        "methods": classify_methods(row, decision == "include"),
        "applications": classify_applications(row, decision == "include"),
    }


def dedupe_records(rows: Sequence[Dict[str, Any]], source: str) -> List[Dict[str, Any]]:
    selected: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        row = dict(row)
        doi = normalize_doi(row.get("doi"))
        key = "doi:%s" % doi if doi else "title:%s:%s" % (normalize_title(row.get("title")), text(row.get("year")))
        row["dedupe_key"] = key
        previous = selected.get(key)
        if previous is None:
            selected[key] = row
            continue
        previous_tier = text(previous.get("query_tier"))
        row["query_tier"] = unique_join(split_semicolon(previous_tier) + split_semicolon(row.get("query_tier")))
        for field in ("abstract", "keywords", "authors", "authors_json", "affiliations", "countries", "language"):
            if len(text(row.get(field))) < len(text(previous.get(field))):
                row[field] = previous.get(field, "")
        selected[key] = row
    # A work may have multiple repository/version DOIs. Collapse exact
    # title-year manifestations after DOI deduplication and retain all DOI
    # variants for auditability.
    by_title_year: Dict[str, Dict[str, Any]] = {}
    for row in selected.values():
        title_key = normalize_title(row.get("title"))
        year = text(row.get("year"))
        key = "%s:%s" % (title_key, year) if title_key and year else row["dedupe_key"]
        previous = by_title_year.get(key)
        if previous is None:
            row["doi_variants"] = normalize_doi(row.get("doi"))
            by_title_year[key] = row
            continue
        variants = [normalize_doi(previous.get("doi")), normalize_doi(row.get("doi"))]
        variants.extend(split_semicolon(previous.get("doi_variants")))
        variants.extend(split_semicolon(row.get("doi_variants")))
        def quality(item: Dict[str, Any]) -> Tuple[int, int, int, int]:
            doi = normalize_doi(item.get("doi"))
            return (
                int(bool(text(item.get("source")))),
                int(bool(doi) and "zenodo" not in doi),
                len(text(item.get("abstract"))) + len(text(item.get("keywords"))),
                len(parse_authors_json(item)),
            )
        winner, loser = (row, previous) if quality(row) > quality(previous) else (previous, row)
        winner = dict(winner)
        winner["query_tier"] = unique_join(split_semicolon(previous.get("query_tier")) + split_semicolon(row.get("query_tier")))
        winner["doi_variants"] = unique_join(value for value in variants if value)
        for field in ("abstract", "keywords", "authors", "authors_json", "affiliations", "countries", "language"):
            if len(text(loser.get(field))) > len(text(winner.get(field))):
                winner[field] = loser.get(field, "")
        by_title_year[key] = winner
    result = list(by_title_year.values())
    for row in result:
        row["source_record_id"] = stable_record_id(source, row)
    return result


def author_surname(row: Dict[str, Any]) -> str:
    author = split_semicolon(row.get("authors"))
    if not author:
        return ""
    parts = normalize_title(author[0]).split()
    return parts[-1] if parts else ""


def title_similarity(left: Any, right: Any) -> float:
    return SequenceMatcher(None, normalize_title(left), normalize_title(right)).ratio()


def match_databases(
    scopus_rows: Sequence[Dict[str, Any]],
    openalex_rows: Sequence[Dict[str, Any]],
    config: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    doi_index: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    scopus_id_index: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    year_index: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    normalized_openalex_titles: Dict[str, str] = {}
    for row in openalex_rows:
        dois = [normalize_doi(row.get("doi"))]
        dois.extend(normalize_doi(value) for value in split_semicolon(row.get("doi_variants")))
        for doi in sorted({value for value in dois if value}):
            doi_index[doi].append(row)
        if text(row.get("openalex_scopus_id")):
            scopus_id_index[text(row.get("openalex_scopus_id"))].append(row)
        year_index[text(row.get("year"))].append(row)
        normalized_openalex_titles[text(row.get("source_record_id"))] = normalize_title(row.get("title"))
    matches = []
    accepted: Dict[str, str] = {}
    used_openalex: Dict[str, str] = {}
    threshold = float(config["matching"]["title_auto_accept"])
    review_threshold = float(config["matching"]["title_review"])
    tolerance = int(config["matching"]["year_tolerance"])
    for scopus in scopus_rows:
        sid = text(scopus.get("source_record_id"))
        candidates: List[Dict[str, Any]] = []
        candidate_scores: List[Tuple[Dict[str, Any], float]] = []
        method = ""
        doi = normalize_doi(scopus.get("doi"))
        if doi and doi_index.get(doi):
            candidates = doi_index[doi]
            method = "doi"
        elif text(scopus.get("scopus_id")) and scopus_id_index.get(text(scopus.get("scopus_id"))):
            candidates = scopus_id_index[text(scopus.get("scopus_id"))]
            method = "scopus_id"
        else:
            try:
                year = int(text(scopus.get("year")))
                candidates = [item for delta in range(-tolerance, tolerance + 1) for item in year_index.get(str(year + delta), [])]
            except ValueError:
                candidates = list(openalex_rows)
            method = "title_year"
        scopus_title = normalize_title(scopus.get("title"))
        if method in ("doi", "scopus_id"):
            candidate_scores = [
                (candidate, SequenceMatcher(
                    None, scopus_title,
                    normalized_openalex_titles.get(text(candidate.get("source_record_id")), normalize_title(candidate.get("title"))),
                ).ratio())
                for candidate in candidates
            ]
        else:
            # quick_ratio is an upper bound on ratio. Candidates below the
            # review threshold cannot become accepted/review matches, so the
            # expensive full ratio is unnecessary and no qualifying match is lost.
            for candidate in candidates:
                candidate_title = normalized_openalex_titles.get(
                    text(candidate.get("source_record_id")), normalize_title(candidate.get("title"))
                )
                matcher = SequenceMatcher(None, scopus_title, candidate_title)
                if matcher.real_quick_ratio() < review_threshold or matcher.quick_ratio() < review_threshold:
                    continue
                candidate_scores.append((candidate, matcher.ratio()))
            candidate_scores = sorted(candidate_scores, key=lambda item: item[1], reverse=True)[:5]
        best = None
        best_score = 0.0
        for candidate, score in candidate_scores:
            if score > best_score:
                best, best_score = candidate, score
        status = "unmatched"
        if best is not None:
            oid = text(best.get("source_record_id"))
            surname_ok = not author_surname(scopus) or not author_surname(best) or author_surname(scopus) == author_surname(best)
            year_ok = not text(scopus.get("year")) or not text(best.get("year")) or abs(int(scopus["year"]) - int(best["year"])) <= tolerance
            if method in ("doi", "scopus_id") and year_ok:
                status = "accepted"
            elif best_score >= threshold and year_ok and surname_ok:
                status = "accepted"
            elif best_score >= review_threshold and year_ok:
                status = "review"
            if status == "accepted" and oid not in used_openalex:
                accepted[sid] = oid
                used_openalex[oid] = sid
            elif status == "accepted":
                status = "review_duplicate_candidate"
            matches.append({
                "scopus_record_id": sid, "openalex_record_id": oid,
                "match_method": method, "title_similarity": round(best_score, 4),
                "year_agrees": year_ok, "first_author_agrees": surname_ok,
                "match_status": status,
            })
        else:
            matches.append({
                "scopus_record_id": sid, "openalex_record_id": "", "match_method": method,
                "title_similarity": 0, "year_agrees": False, "first_author_agrees": False,
                "match_status": "unmatched",
            })
    return matches, accepted


def country_code(value: Any) -> str:
    value = text(value)
    if len(value) == 2 and value.upper().isalpha():
        return value.upper()
    lowered = value.lower().strip()
    if lowered in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[lowered]
    # Minimal exact-name map for common OECD countries.
    names = {
        "argentina": "AR", "australia": "AU", "austria": "AT", "belgium": "BE",
        "canada": "CA", "chile": "CL", "colombia": "CO", "costa rica": "CR",
        "denmark": "DK", "finland": "FI", "france": "FR", "germany": "DE",
        "greece": "GR", "hungary": "HU", "iceland": "IS", "ireland": "IE",
        "israel": "IL", "italy": "IT", "japan": "JP", "netherlands": "NL",
        "new zealand": "NZ", "norway": "NO", "poland": "PL", "portugal": "PT",
        "slovakia": "SK", "slovenia": "SI", "spain": "ES", "sweden": "SE",
        "switzerland": "CH", "ecuador": "EC", "uruguay": "UY", "venezuela": "VE",
        "india": "IN", "china": "CN", "indonesia": "ID", "malaysia": "MY",
        "united arab emirates": "AE", "saudi arabia": "SA", "south africa": "ZA",
    }
    return names.get(lowered, "")


def parse_authors_json(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        value = json.loads(text(row.get("authors_json")) or "[]")
        return value if isinstance(value, list) else []
    except json.JSONDecodeError:
        return []


def structured_country_codes(row: Dict[str, Any]) -> List[str]:
    values = []
    for author in parse_authors_json(row):
        values.extend(as_list(author.get("countries")))
        for institution in as_list(author.get("institutions")):
            if isinstance(institution, dict):
                values.append(institution.get("country", ""))
    values.extend(split_semicolon(row.get("countries")))
    return sorted({country_code(value) for value in values if country_code(value)})


def latin_context(row: Dict[str, Any]) -> bool:
    content = " %s " % strip_accents(" ".join(text(row.get(c)).lower() for c in ("title", "abstract", "keywords")))
    for name in LATIN_AMERICA.values():
        normalized = strip_accents(name.lower())
        if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(normalized), content):
            return True
    return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
