#!/usr/bin/env python3
"""
Compile submissions/{type}/*.json into ACCEPTED_*.csv files for Synapse upsert.

Run by upsert-tools.yml after JSON files have been moved from submissions/{type}/ to
submissions/{type}/. New rows are appended to existing ACCEPTED_*.csv files,
deduplicating by _resourceName so re-running is safe.

Usage:
    python compile_accepted_submissions.py [--accepted-dir submissions]
                                           [--csv-dir tool_coverage/outputs]
                                           [--dry-run]
"""

import argparse
import csv
import json
import re
import sys
import uuid
from pathlib import Path

# Re-use the same column definitions and field mappers as process_formspark_export.py
# so form submissions and mined tools produce identical CSV rows.

CSV_DIR_DEFAULT = Path("tool_coverage/outputs")
ACCEPTED_DIR_DEFAULT = Path("submissions")

_PROJECT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://nf.synapse.org/NF-research-tools")


def _normalize_name(name: str) -> str:
    """Normalize a name for stable deduplication/ID-hashing.

    Collapses internal whitespace and folds case so that incidental
    formatting differences between processing runs of the *same* submission
    (capitalization, extra spaces — e.g. two mining passes over the same
    publication) don't produce a "new" resource with a fresh ID instead of
    being recognized as a duplicate. This was the root cause of the
    duplicate-row bug tracked in #213 (and its sub-issues #220-#222): IDs
    are a deterministic hash of the raw resourceName, and dedup compared
    raw strings, so any incidental formatting drift between runs both
    dodged the dedup check *and* produced a different hash.
    """
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def _make_id(prefix: str, resource_name: str) -> str:
    """Deterministic UUID5 — same prefix+name (after normalization) always yields the same UUID."""
    return str(uuid.uuid5(_PROJECT_NAMESPACE, f"{prefix}:{_normalize_name(resource_name)}"))


# ---------------------------------------------------------------------------
# Column definitions (must match ACCEPTED_*.csv headers exactly)
# ---------------------------------------------------------------------------

# Core Tool fields every detail table carries directly since the LinkML
# migration (#236): the legacy Resource table (syn26450069) used to hold them
# and is no longer uploaded, so they must be written on the detail row itself
# or new tools land with a blank name/type (#183's MCF-7).
_CORE_RESOURCE_COLUMNS = [
    "resourceName", "resourceType", "description", "synonyms", "rrid",
]  # howToAcquire/availability are already listed per type (#298)

COLUMNS = {
    "cell_lines": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "organ", "tissue", "manifestation",
        "geneticDisorder", "cellLineCategory", "donorId", "originYear",
        "strProfile", "resistance",
        "populationDoublingTime", "cultureMedia",
        "mechanismOfActionValidation", "pediatricSuitability", "pkpdCapabilities",
        "timelineToResults", "mtaRequired", "ngnriRepositoryStatus",
        "developerName", "developerAffiliation", "developerContactEmail",
        "vendor", "catalogNumber", "catalogURL",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType", "_toolName",
        "_species", "_sex",
    ],
    "antibodies": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "targetAntigen", "hostOrganism", "clonality", "cloneId",
        "uniprotId", "reactiveSpecies", "conjugate",
        "vendor", "catalogNumber", "catalogURL",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType",
    ],
    "animal_models": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "strainNomenclature", "backgroundStrain",
        "backgroundSubstrain", "geneticDisorder",
        "manifestation", "transplantationType", "animalState",
        "generation", "donorId", "transplantationDonorId",
        "alleleType", "affectedGeneSymbol", "inducedVsDevelopmental",
        "humanizationMethod", "immuneSystemComponents",
        "bbbIntegrityStatus", "routeOfAdministration", "pkpdCapabilities",
        "mechanismOfActionValidation", "pediatricSuitability", "timelineToResults",
        "modelLimitations", "clinicalTranslationHistory", "regulatoryAcceptanceHistory",
        "mtaRequired", "ngnriRepositoryStatus",
        "itemAcquisition", "developerName", "developerAffiliation", "developerContactEmail",
        "vendor", "catalogNumber", "catalogURL",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType", "_species",
    ],
    "genetic_reagents": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "insertName", "vectorType", "vectorBackbone",
        "promoter", "insertSpecies", "insertEntrezId", "selectableMarker",
        "copyNumber", "gRNAshRNASequence", "bacterialResistance", "hazardous",
        "nTerminalTag", "cTerminalTag", "totalSize", "backboneSize", "insertSize",
        "growthStrain", "growthTemp", "cloningMethod", "5primer", "3primer",
        "5primeCloningSite", "3primeCloningSite", "5primeSiteDestroyed",
        "3primeSiteDestroyed",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType",
    ],
    "patient_derived_models": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "modelType", "patientDiagnosis",
        "hostStrain", "organ", "manifestation", "engraftmentSite", "passageNumber",
        "establishmentRate", "molecularCharacterization", "clinicalData",
        "validationMethods", "geneticDisorder",
        "bbbIntegrityStatus", "routeOfAdministration", "pkpdCapabilities",
        "mechanismOfActionValidation", "pediatricSuitability", "timelineToResults",
        "modelLimitations", "clinicalTranslationHistory", "regulatoryAcceptanceHistory",
        "mtaRequired", "ngnriRepositoryStatus",
        "donorId",
        "itemAcquisition", "developerName", "developerAffiliation",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType", "_toolName",
        "_species", "_sex", "_age", "_race",
    ],
    "vendor": [
        "vendorId", "vendorName", "vendorUrl",
    ],
    "vendorItem": [
        "vendorItemId", "vendorId", "catalogNumber", "catalogNumberURL",
        "_resourceName", "_vendorName",
    ],
    "donor": [
        "donorId", "parentDonorId", "transplantationDonorId",
        "species", "sex", "age", "race",
        "_resourceName",
    ],
    "computational_tools": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "softwareName", "softwareType", "softwareVersion",
        "programmingLanguage", "sourceRepository", "documentation", "licenseType",
        "licenseDetails", "containerized", "dependencies", "systemRequirements",
        "lastUpdate", "maintainer", "analyticalPlatformSupport", "downloadURL", "geneticDisorder", "manifestation",
        "developerName", "developerAffiliation", "itemAcquisition",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType",
    ],
    "organoid_protocols": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "modelType", "derivationSource", "cellTypes",
        "organ", "matrixType", "cultureSystem", "cultureMedia", "maturationTime",
        "characterizationMethods", "passageNumber", "cryopreservationProtocol",
        "qualityControlMetrics", "geneticDisorder", "manifestation",
        "bbbModelCapability", "routeOfAdministration", "pkpdCapabilities",
        "mechanismOfActionValidation", "pediatricSuitability", "timelineToResults",
        "modelLimitations", "regulatoryAcceptanceHistory", "suitableForRegulatoryPackage",
        "mtaRequired", "ngnriRepositoryStatus",
        "developerName", "developerAffiliation", "developerContactEmail",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType", "_toolName",
    ],
    "clinical_assessment_tools": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "assessmentName", "assessmentType",
        "targetPopulation", "diseaseSpecific", "numberOfItems", "scoringMethod",
        "validatedLanguages", "psychometricProperties", "administrationTime",
        "availabilityStatus", "licensingRequirements", "digitalVersion",
        "cognitiveAndBehavioralDomains", "regulatoryAcceptanceHistory", "toolURL",
        "geneticDisorder", "manifestation",
        "developerName", "developerAffiliation", "developerContactEmail",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType",
    ],
    "biobanks": [
        "resourceId", *_CORE_RESOURCE_COLUMNS, "biobankURL", "biobankName", "geneticDisorder",
        "specimenType", "tissue", "manifestation",
        "specimenPreparationMethod", "specimenFormat", "contact", "mtaRequired", "ngnriRepositoryStatus", "requestFormURL",
        "developerName", "developerAffiliation", "developerContactEmail",
        "howToAcquire", "availability",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict", "_usageType",
    ],
    "observations": [
        "observationId", "resourceId", "resourceType", "resourceName", "observationType",
        "observationText", "observationTypeOntologyId", "observationPhase",
        "observationTime", "observationTimeUnits", "reliabilityRating",
        "easeOfUseRating", "observationLink", "observationSubmitterName",
        "_pmid", "_doi", "_publicationTitle", "_year", "_source",
    ],
    # MutationDetails table (syn26486835) — mutation attributes
    "mutation_details": [
        "mutationDetailsId", "alleleType", "mutationType",
        "affectedGeneSymbol", "sequenceVariation", "proteinVariation",
        "_resourceName", "_pmid", "_doi", "_publicationTitle", "_year",
        "_context", "_confidence", "_verdict",
    ],
    # Mutation junction table (syn26486834) — links mutationDetailsId to resourceId
    # (unified single FK since the LinkML migration collapsed animalModelId/cellLineId)
    "mutation": [
        "mutationId", "mutationDetailsId", "resourceId",
        "_resourceName",
    ],
}

CSV_FILES = {
    "cell_lines":               "ACCEPTED_cell_lines.csv",
    "antibodies":               "ACCEPTED_antibodies.csv",
    "animal_models":            "ACCEPTED_animal_models.csv",
    "genetic_reagents":         "ACCEPTED_genetic_reagents.csv",
    "patient_derived_models":   "ACCEPTED_patient_derived_models.csv",
    "computational_tools":      "ACCEPTED_computational_tools.csv",
    "organoid_protocols":       "ACCEPTED_organoid_protocols.csv",
    "clinical_assessment_tools":"ACCEPTED_clinical_assessment_tools.csv",
    "biobanks":                 "ACCEPTED_biobanks.csv",
    "observations":             "ACCEPTED_observations.csv",
    # Derived tables (generated by _generate_vendor_and_donor_csvs)
    "vendor":                   "ACCEPTED_vendor.csv",
    "vendorItem":               "ACCEPTED_vendorItem.csv",
    "donor":                    "ACCEPTED_donor.csv",
    # Resources table feed (generated by _generate_resources_csv)
    "resources":                "ACCEPTED_resources.csv",
    "mutation_details":         "ACCEPTED_mutation_details.csv",
    "mutation":                 "ACCEPTED_mutation.csv",
}

# ---------------------------------------------------------------------------
# Value maps
# ---------------------------------------------------------------------------

_GENETIC_DISORDER_MAP = {
    # Formspark's raw values (Title Case "Type N", "No known disease"/"None") ->
    # the canonical GeneticDisorderEnum values used by the shared `geneticDisorder`
    # slot (modules/enums.yaml) since the LinkML/Synapse consolidation -- lowercase
    # "type N", "No known genetic disorder". Unmapped values (Schwannomatosis,
    # NF1 Spontaneous Mutation, Other) already match and pass through unchanged.
    "Neurofibromatosis Type 1": "Neurofibromatosis type 1",
    "Neurofibromatosis Type 2": "Neurofibromatosis type 2",
    "No known disease": "No known genetic disorder",
    "None": "No known genetic disorder",
}

def _map_genetic_disorder(raw):
    """Map a raw disease value through _GENETIC_DISORDER_MAP.

    The shared `geneticDisorder` slot (modules/mixins.yaml) is
    multivalued, and Formspark returns a list rather than a scalar
    string whenever the underlying field is a multi-select -- map each
    element individually and re-join with _fmt_list rather than doing a
    dict .get() directly on a (potentially unhashable) list.
    """
    if isinstance(raw, list):
        return _fmt_list([_GENETIC_DISORDER_MAP.get(v, v) for v in raw])
    return _GENETIC_DISORDER_MAP.get(raw, raw)


_SPECIES_MAP = {
    "Human": "Homo sapiens",
    "Mouse": "Mus musculus",
    "Rat": "Rattus norvegicus",
    "Zebrafish": "Danio rerio",
}
_INSERT_SPECIES_MAP = _SPECIES_MAP  # alias used by _build_genetic_reagent
_CONJUGATE_MAP = {
    "Yes": "Conjugated",
    "Non-conjugated": "Nonconjugated",
}

# UUID namespace shared with generate_review_csv.py so IDs are consistent.
_PROJECT_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL, "https://nf.synapse.org/NF-research-tools"
)

# Known NF funders — mirrors generate_review_csv.py _KNOWN_FUNDERS.
_KNOWN_FUNDERS = [
    {
        "funderId": "55d4b7cf-3cd9-49ba-9f9e-e44b7f917330",
        "aliases": ["Gilbert Family Foundation", "GFF"],
    },
    {
        "funderId": "e57a7c37-49e9-4466-8f38-5226f3525460",
        "aliases": ["Children's Tumor Foundation", "CTF"],
    },
    {
        "funderId": "57ded652-4826-4058-bfb6-1c61ac8bd357",
        "aliases": ["Neurofibromatosis Therapeutic Acceleration Program", "NTAP"],
    },
    {
        "funderId": "0ba0958e-36c4-41f7-af13-7ea7fde0b7c9",
        "aliases": ["National Cancer Institute", "NCI", "NIH-NCI"],
    },
    {
        "funderId": "3ceffe3e-3897-4ea8-9188-49d8056a07f6",
        "aliases": [
            "Congressionally Directed Medical Research Programs", "CDMRP",
            "Neurofibromatosis Research Program", "NFRP",
            "Department of Defense", "DoD",
        ],
    },
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get(d: dict, *keys, default=""):
    """Nested dict lookup with flat fallback."""
    for key in keys:
        if "." in key:
            parts = key.split(".", 1)
            parent = d.get(parts[0])
            if isinstance(parent, dict):
                val = parent.get(parts[1], "")
                if val not in ("", None):
                    return val
        val = d.get(key, "")
        if val not in ("", None):
            return val
    return default


def _fmt_bool_obj(obj) -> str:
    if isinstance(obj, dict):
        return ", ".join(k for k, v in obj.items() if v is True)
    return str(obj) if obj else ""


def _fmt_list(val) -> str:
    if isinstance(val, list):
        return ", ".join(str(v) for v in val if v)
    return str(val) if val else ""


def _make_pub_id(pmid_or_doi: str) -> str:
    """Deterministic UUID5 for a publication — matches generate_review_csv.py."""
    clean = pmid_or_doi.replace("PMID:", "").strip()
    return str(uuid.uuid5(_PROJECT_NAMESPACE, f"publication:{clean}"))


def _make_vendor_id(vendor_name: str) -> str:
    """Deterministic UUID5 for a vendor."""
    return str(uuid.uuid5(_PROJECT_NAMESPACE, f"vendor:{_normalize_name(vendor_name)}"))


def _make_vendor_item_id(vendor_name: str, catalog_number: str) -> str:
    """Deterministic UUID5 for a vendor–catalog pair."""
    key = f"vendorItem:{_normalize_name(vendor_name)}:{catalog_number.strip()}"
    return str(uuid.uuid5(_PROJECT_NAMESPACE, key))


# Trailing qualifiers that name a sample or model from the same patient, not
# a different person: tumor-type variants of a cell line ("(PN)", "(pNF)",
# "(MPNST)", "(cNF)") and PDX/xenograft host labels ("(PDX)", "(PDX, NSG)",
# "(Xenograft)"). Stripping them keys the donor on the patient, so e.g.
# JH-2-031 (MPNST), JH-2-031 (PN), JH-2-031 (PDX, NSG) and JH-2-031 (PDX, nude)
# all share one donor row (nf-research-tools-schema#398).
_DONOR_VARIANT_RE = re.compile(
    r"\s*\((?:pNF|PN|cNF|MPNST|PDX[^)]*|Xenograft[^)]*)\)\s*$", re.IGNORECASE
)


# JHU NF1 biospecimen repository IDs: JH-<site>-<patient>[-<tumor letter>].
# The letter marks a different tumor from the same patient (JH-2-009-d and
# JH-2-009 are one person), so it is dropped from the donor key.
_JHU_TUMOR_SUFFIX_RE = re.compile(r"^(JH-\d+-\d+)-[A-Za-z]$", re.IGNORECASE)


def _donor_key(name: str) -> str:
    """Patient-level donor key: the resource name minus sample/host qualifiers."""
    key = _DONOR_VARIANT_RE.sub("", name or "").strip()
    return _JHU_TUMOR_SUFFIX_RE.sub(r"\1", key)


def _make_donor_id(donor_key: str) -> str:
    """Deterministic UUID5 for a donor record, keyed on the patient (see _donor_key)."""
    return str(uuid.uuid5(_PROJECT_NAMESPACE, f"donor:{_normalize_name(donor_key)}"))


def _donor_id_for(d: dict, resource_name: str, species: str) -> str:
    """donorId for a human-derived resource (cell line, PDM).

    Order: an explicit existing ``donorId`` in the submission JSON (reuse a
    donor already in syn26486829), then an explicit ``patientId`` (for names
    that don't carry the patient ID, or when two differently named resources
    come from one patient), then the resource name with sample/host
    qualifiers stripped. Blank when there's no species (no donor row is made).
    """
    if not species:
        return ""
    explicit = _get(d, "basicInfo.donorId", "donorId")
    if explicit:
        return str(explicit).strip()
    patient = _get(d, "basicInfo.patientId", "patientId")
    return _make_donor_id(str(patient).strip() if patient else _donor_key(resource_name))



def _make_resource_id(resource_name: str, ttype_plural: str) -> str:
    """Deterministic UUID5 for a Resources-table row (syn26450069).

    Uses the same namespace as other IDs in this pipeline.  The generated ID
    is a stable local placeholder; generate_review_csv.py will replace it with
    the real Synapse UUID once the resource is mirrored in syn51730943.
    """
    return str(uuid.uuid5(_PROJECT_NAMESPACE, f"resource:{ttype_plural}:{_normalize_name(resource_name)}"))


# Maps ttype (singular) → (Synapse resourceType label, detail-table ID column, ttype plural key)
_TTYPE_ID_INFO: dict = {
    "cell_line":               ("Cell Line",              "cellLineId",              "cell_lines"),
    "antibody":                ("Antibody",               "antibodyId",              "antibodies"),
    "animal_model":            ("Animal Model",           "animalModelId",           "animal_models"),
    "genetic_reagent":         ("Genetic Reagent",        "geneticReagentId",        "genetic_reagents"),
    "patient_derived_model":   ("Patient-Derived Model",  "patientDerivedModelId",   "patient_derived_models"),
    "computational_tool":      ("Computational Tool",     "computationalToolId",     "computational_tools"),
    "organoid_protocol":       ("Organoid Protocol",      "organoidProtocolId",      "organoid_protocols"),
    "clinical_assessment_tool":("Clinical Assessment Tool","clinicalAssessmentToolId","clinical_assessment_tools"),
    "biobank":                 ("Biobank",                "biobankId",               "biobanks"),
}

# Reverse map: Synapse resourceType label → ttype_plural (for observations resourceId)
_RTYPE_TO_TTYPE_P = {rtype: tp for _, (rtype, _, tp) in _TTYPE_ID_INFO.items()}

# Primary key column on every tool-type detail table (syn268...*/syn737...*) since the
# LinkML migration collapsed all 9 type-specific `<type>Id` columns into one unified
# `resourceId`. This is intentionally separate from _TTYPE_ID_INFO's `id_col`, which
# is still the old type-specific name -- that one is only used below for the legacy
# Resource table's (syn26450069) own FK columns, which the migration hasn't touched.
_DETAIL_TABLE_ID_COL = "resourceId"

# All FK columns that appear in the Resources table (syn26450069)
_RESOURCE_FK_COLS = [
    "animalModelId", "antibodyId", "cellLineId", "geneticReagentId", "biobankId",
    "computationalToolId", "organoidProtocolId", "patientDerivedModelId", "clinicalAssessmentToolId",
]


def _resolve_funder_id(agency: str) -> str:
    """Resolve a funding agency text string to its known funder UUID."""
    if not agency:
        return ""
    for funder in _KNOWN_FUNDERS:
        for alias in funder["aliases"]:
            if re.search(r"\b" + re.escape(alias) + r"\b", agency, re.IGNORECASE):
                return funder["funderId"]
    return ""


# Pre-#262 patient-derived-model submissions use `modelSystemType` instead of
# `modelType`. Those resources were uploaded with the legacy name suffix
# (e.g. "JH-2-002 (PDX)", "NF0001 (Patient-Derived Organoid)"), so the suffix
# must be reproduced exactly or link resolution falls back to IDs that don't
# exist in Synapse (nf-research-tools-schema#349).
_LEGACY_MST_SUFFIX = {"PDX (Patient-Derived Xenograft)": "PDX"}
_LEGACY_MST_TO_MODEL_TYPE = {
    "PDX (Patient-Derived Xenograft)": "Xenograft",
    "Patient-Derived Organoid": "Organoid",
}


def _pdm_model_type_and_suffix(bi: dict) -> tuple[str, str]:
    """Return (modelType column value, resource-name suffix) for a PDM."""
    model_type = _get(bi, "modelType")
    if model_type:
        return model_type, model_type
    mst = _get(bi, "modelSystemType")
    if mst:
        return _LEGACY_MST_TO_MODEL_TYPE.get(mst, "Other"), _LEGACY_MST_SUFFIX.get(mst, mst)
    return "", ""


def _resource_name_from_data(data: dict, ttype: str) -> str:
    """Extract the canonical resource name for any tool type."""
    bi = data.get("basicInfo", {})
    if ttype == "cell_line":
        return _get(data, "basicInfo.cellLineName", "cellLineName")
    if ttype == "antibody":
        return _get(data, "basicInfo.antibodyName", "antibodyName")
    if ttype == "animal_model":
        return _get(data, "basicInfo.animalModelName", "animalModelName")
    if ttype == "genetic_reagent":
        return _get(data, "insertName")
    if ttype == "patient_derived_model":
        base = _get(bi, "resourceName") or _get(data, "_resourceName")
        _, name_suffix = _pdm_model_type_and_suffix(bi)
        return f"{base} ({name_suffix})" if name_suffix else base
    if ttype == "organoid_protocol":
        return _get(bi, "resourceName") or _get(data, "_resourceName")
    if ttype == "computational_tool":
        return _get(bi, "softwareName")
    if ttype == "clinical_assessment_tool":
        return _get(bi, "assessmentName")
    return ""


def _flatten_publications(d: dict) -> dict:
    """Flatten the first (or Development) publication's fields to top level.

    Mining-pipeline JSONs store publication info in a ``_publications`` list;
    Formspark submissions use flat top-level ``_pmid`` / ``_doi`` / etc. fields.
    This normalises both formats so builder functions work unchanged.
    """
    pubs = d.get("_publications")
    if not isinstance(pubs, list) or not pubs:
        return d

    # Prefer the Development publication; fall back to first entry
    pub = next(
        (p for p in pubs if p.get("_usageType", "").lower() == "development"),
        pubs[0],
    )

    out = dict(d)
    for key in ("_pmid", "_doi", "_publicationTitle", "_year", "_context", "_usageType"):
        if pub.get(key) and not out.get(key):
            out[key] = pub[key]
    return out


def _tool_type_from_json(data: dict) -> str | None:
    """Determine tool type from JSON contents."""
    ttype = data.get("toolType", "")
    if ttype:
        return ttype.replace(" ", "_").lower()

    # Fallback: detect from distinguishing fields
    checks = [
        ("cell_line",              ["basicInfo.cellLineName", "cellLineGeneticDisorder"]),
        ("antibody",               ["basicInfo.antibodyName", "targetAntigen"]),
        ("animal_model",           ["basicInfo.animalModelName", "animalModelGeneticDisorder"]),
        ("genetic_reagent",        ["insertName", "vectorType"]),
        ("patient_derived_model",  ["basicInfo.resourceName", "basicInfo.modelType"]),
        ("computational_tool",     ["basicInfo.softwareName", "softwareType"]),
        ("organoid_protocol",["basicInfo.resourceName", "basicInfo.modelType", "basicInfo.derivationSource"]),
        ("clinical_assessment_tool",["basicInfo.assessmentName", "basicInfo.assessmentType"]),
        ("biobank",                ["basicInfo.biobankName", "basicInfo.biobankURL"]),
        ("observation",            ["resourceType", "observationType"]),
    ]
    for t, fields in checks:
        if any(_get(data, f) for f in fields):
            return t
    return None


# ---------------------------------------------------------------------------
# Per-type row builders: form JSON → ACCEPTED_*.csv row dict
# ---------------------------------------------------------------------------

def _build_cell_line(d: dict) -> dict:
    bi = d.get("basicInfo", {})
    tissue = _get(d, "tissue")
    resource_name = _get(d, "basicInfo.cellLineName", "cellLineName")
    species_raw = _get(d, "basicInfo.species", "species")
    species = _SPECIES_MAP.get(species_raw, species_raw)
    disease_raw = _get(d, "cellLineGeneticDisorder")
    return {
        "resourceId": "",
        "organ": _get(d, "organ"),
        "tissue": tissue,
        "manifestation": _get(d, "cellLineManifestation"),
        "geneticDisorder": _map_genetic_disorder(disease_raw),
        "cellLineCategory": _get(d, "category", "cellLineCategory"),
        "donorId": _donor_id_for(d, resource_name, species),
        "originYear": _get(d, "originYear"),
        "strProfile": _get(d, "strProfile"),
        "resistance": _get(d, "resistance"),
        "populationDoublingTime": _get(d, "populationDoublingTime"),
        "cultureMedia": _get(d, "cultureMedia"),
        "mechanismOfActionValidation": _fmt_list(_get(d, "mechanismOfActionValidation")),
        "pediatricSuitability": _get(d, "pediatricSuitability"),
        "pkpdCapabilities": _fmt_list(_get(d, "pkpdCapabilities")),
        "timelineToResults": _get(d, "timelineToResults"),
        "mtaRequired": _get(d, "mtaRequired"),
        "ngnriRepositoryStatus": _get(d, "ngnriRepositoryStatus"),
        "developerName": _get(bi, "developerName") or _get(d, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation") or _get(d, "developerAffiliation"),
        "developerContactEmail": _get(d, "developerContactEmail"),
        "vendor": _get(d, "vendor"),
        "catalogNumber": _get(d, "catalogNumber"),
        "catalogURL": _get(d, "catalogURL"),
        "_resourceName": resource_name,
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
        "_toolName": resource_name,
        "_species": species,
        "_sex": _get(d, "basicInfo.sex", "sex"),
    }


def _build_antibody(d: dict) -> dict:
    reactive = _get(d, "basicInfo.reactiveSpecies", "reactiveSpecies")
    conj_raw = _get(d, "conjugate")
    return {
        "resourceId": "",
        "targetAntigen": _get(d, "targetAntigen"),
        "hostOrganism": _get(d, "basicInfo.hostOrganism", "hostOrganism"),
        "clonality": _get(d, "clonality"),
        "cloneId": _get(d, "cloneId"),
        "uniprotId": _get(d, "uniprotId"),
        "reactiveSpecies": _fmt_bool_obj(reactive),
        "conjugate": _CONJUGATE_MAP.get(conj_raw, conj_raw),
        "vendor": _get(d, "vendor"),
        "catalogNumber": _get(d, "catalogNumber"),
        "catalogURL": _get(d, "catalogURL"),
        "_resourceName": _get(d, "basicInfo.antibodyName", "antibodyName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _build_animal_model(d: dict) -> dict:
    disease_raw = _get(d, "animalModelGeneticDisorder")
    bi = d.get("basicInfo", {})
    resource_name = _get(d, "basicInfo.animalModelName", "animalModelName")
    species_raw = _get(bi, "species") or _get(d, "species")
    species = _SPECIES_MAP.get(species_raw, species_raw)
    return {
        # left blank -- filled centrally with _make_resource_id() to match the
        # deterministic ID every other type gets (and what _build_mutation
        # independently recomputes for its FK)
        "resourceId": "",
        "strainNomenclature": _get(d, "strainNomenclature"),
        "backgroundStrain": _get(d, "backgroundStrain"),
        "backgroundSubstrain": _get(d, "backgroundSubstrain"),
        "geneticDisorder": _map_genetic_disorder(disease_raw),
        "manifestation": _get(d, "animalModelOfManifestation"),
        "transplantationType": _get(d, "transplantationType"),
        "animalState": _get(d, "animalState"),
        "generation": _get(d, "generation"),
        "donorId": _make_donor_id(resource_name) if species else "",
        "transplantationDonorId": "",
        "_species": species,
        "alleleType": _get(d, "alleleType"),
        "affectedGeneSymbol": _get(d, "affectedGeneSymbol"),
        "inducedVsDevelopmental": _get(d, "inducedVsDevelopmental"),
        "humanizationMethod": _get(d, "humanizationMethod"),
        "immuneSystemComponents": _fmt_list(_get(d, "immuneSystemComponents")),
        "bbbIntegrityStatus": _get(d, "bbbIntegrityStatus"),
        "routeOfAdministration": _fmt_list(_get(d, "routeOfAdministration")),
        "pkpdCapabilities": _fmt_list(_get(d, "pkpdCapabilities")),
        "mechanismOfActionValidation": _fmt_list(_get(d, "mechanismOfActionValidation")),
        "pediatricSuitability": _get(d, "pediatricSuitability"),
        "timelineToResults": _get(d, "timelineToResults"),
        "modelLimitations": _get(d, "modelLimitations"),
        "clinicalTranslationHistory": _get(d, "clinicalTranslationHistory"),
        "regulatoryAcceptanceHistory": _get(d, "regulatoryAcceptanceHistory"),
        "mtaRequired": _get(d, "mtaRequired"),
        "ngnriRepositoryStatus": _get(d, "ngnriRepositoryStatus"),
        "itemAcquisition": _get(d, "itemAcquisition"),
        "developerName": _get(bi, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation"),
        "developerContactEmail": _get(d, "developerContactEmail"),
        "vendor": _get(d, "vendor"),
        "catalogNumber": _get(d, "catalogNumber"),
        "catalogURL": _get(d, "catalogURL"),
        "_resourceName": resource_name,
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _strip_mutation_type_parens(s: str) -> str:
    """Strip trailing parenthetical from a mutation type string, e.g. 'Loss-of-function (null alleles)' → 'Loss-of-function'."""
    import re as _re
    return _re.sub(r"\s*\(.*\)\s*$", "", s).strip()


def _build_mutation_details(d: dict) -> list[dict] | None:
    """Build MutationDetails rows (syn26486835), one per affected gene. Returns None if no mutation data present."""
    resource_name = _get(d, "basicInfo.animalModelName", "animalModelName")
    allele_type = _get(d, "alleleType")
    mutation_types_raw = _get(d, "mutationTypes")
    affected_gene_raw = _get(d, "affectedGeneSymbol")
    seq_var = _get(d, "sequenceVariation")
    protein_var = _get(d, "proteinVariation")

    if not any([allele_type, mutation_types_raw, affected_gene_raw, seq_var, protein_var]):
        return None

    if isinstance(mutation_types_raw, dict):
        mutation_type = _fmt_bool_obj(mutation_types_raw)
    else:
        mutation_type = _strip_mutation_type_parens(mutation_types_raw or "")

    genes = [g.strip() for g in (affected_gene_raw or "").split(";") if g.strip()] or [""]
    shared = {
        "alleleType": allele_type,
        "mutationType": mutation_type,
        "sequenceVariation": seq_var,
        "proteinVariation": protein_var,
        "_resourceName": resource_name,
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
    }
    return [
        {
            "mutationDetailsId": _make_id("mutation", f"{resource_name}_{gene}" if gene else resource_name),
            "affectedGeneSymbol": gene,
            **shared,
        }
        for gene in genes
    ]


def _build_mutation(d: dict) -> list[dict] | None:
    """Build Mutation junction rows (syn26486834), one per affected gene. Returns None if no mutation data present."""
    resource_name = _get(d, "basicInfo.animalModelName", "animalModelName")
    if not any([
        _get(d, "alleleType"), _get(d, "mutationTypes"),
        _get(d, "affectedGeneSymbol"), _get(d, "sequenceVariation"),
        _get(d, "proteinVariation"),
    ]):
        return None

    affected_gene_raw = _get(d, "affectedGeneSymbol")
    genes = [g.strip() for g in (affected_gene_raw or "").split(";") if g.strip()] or [""]
    # Must match what the central per-type loop assigns to the AnimalModel row's
    # own resourceId (_make_resource_id, not _make_id) so this FK actually resolves.
    animal_model_id = _make_resource_id(resource_name, "animal_models")
    return [
        {
            "mutationId": _make_id("mutation_link", f"{resource_name}_{gene}" if gene else resource_name),
            "mutationDetailsId": _make_id("mutation", f"{resource_name}_{gene}" if gene else resource_name),
            "resourceId": animal_model_id,
            "_resourceName": resource_name,
        }
        for gene in genes
    ]


def _build_genetic_reagent(d: dict) -> dict:
    species_raw = _get(d, "insertSpecies")
    return {
        "resourceId": "",
        "insertName": _get(d, "insertName"),
        "vectorType": _get(d, "vectorType"),
        "vectorBackbone": _get(d, "vectorBackbone"),
        "promoter": _get(d, "promoter"),
        "insertSpecies": _INSERT_SPECIES_MAP.get(species_raw, species_raw),
        "insertEntrezId": _get(d, "insertEntrezId"),
        "selectableMarker": _fmt_bool_obj(_get(d, "selectableMarker")),
        "copyNumber": _get(d, "copyNumber"),
        "gRNAshRNASequence": _get(d, "gRNAshRNASequence"),
        "bacterialResistance": _fmt_bool_obj(_get(d, "bacterialResistance")),
        "hazardous": _get(d, "hazardous"),
        "nTerminalTag": _get(d, "nTerminalTag"),
        "cTerminalTag": _get(d, "cTerminalTag"),
        "totalSize": _get(d, "totalSize"),
        "backboneSize": _get(d, "backboneSize"),
        "insertSize": _get(d, "insertSize"),
        "growthStrain": _get(d, "growthStrain"),
        "growthTemp": _get(d, "growthTemp"),
        "cloningMethod": _get(d, "cloningMethod"),
        "5primer": _get(d, "5primer"),
        "3primer": _get(d, "3primer"),
        "5primeCloningSite": _get(d, "5primeCloningSite"),
        "3primeCloningSite": _get(d, "3primeCloningSite"),
        "5primeSiteDestroyed": _get(d, "5primeSiteDestroyed"),
        "3primeSiteDestroyed": _get(d, "3primeSiteDestroyed"),
        "_resourceName": _get(d, "insertName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _build_patient_derived_model(d: dict) -> dict:
    bi = d.get("basicInfo", d)
    resource_name = _get(bi, "resourceName") or _get(d, "_resourceName")
    model_type, name_suffix = _pdm_model_type_and_suffix(bi)
    # PDX and 3D culture variants of the same base name are distinct resources;
    # append the model type so every downstream key (dedup, ID, lookup) is unique.
    unique_name = f"{resource_name} ({name_suffix})" if name_suffix else resource_name
    species_raw = _get(bi, "species")
    species = _SPECIES_MAP.get(species_raw, species_raw)
    return {
        "resourceId": "",
        "donorId": _donor_id_for(d, resource_name, species),
        "modelType": model_type,
        "patientDiagnosis": _get(bi, "patientDiagnosis"),
        "hostStrain": _get(bi, "hostStrain"),
        "organ": _get(bi, "organ"),
        # manifestation is now the shared, multivalued slot (unified with
        # Biobank's column in Synapse -- see nf-research-tools-schema#262);
        # the form itself is still single-select, so wrap in a one-item list.
        # No casing translation needed -- the form already submits Title
        # Case, matching ManifestationEnum.
        # Pre-#262 submissions carry this as tumorType (same value set).
        "manifestation": _fmt_list([v for v in [_get(bi, "manifestation") or _get(bi, "tumorType")] if v]),
        "engraftmentSite": _get(bi, "engraftmentSite"),
        "passageNumber": _get(bi, "passageNumber"),
        "establishmentRate": _get(bi, "establishmentRate"),
        "molecularCharacterization": _fmt_list(_get(bi, "molecularCharacterization")),
        "clinicalData": _get(bi, "clinicalData"),
        "validationMethods": _fmt_list(_get(bi, "validationMethods")),
        "geneticDisorder": _map_genetic_disorder(_get(bi, "nfGeneticDisorder")),
        "bbbIntegrityStatus": _get(d, "bbbIntegrityStatus"),
        "routeOfAdministration": _fmt_list(_get(d, "routeOfAdministration")),
        "pkpdCapabilities": _fmt_list(_get(d, "pkpdCapabilities")),
        "mechanismOfActionValidation": _fmt_list(_get(d, "mechanismOfActionValidation")),
        "pediatricSuitability": _get(d, "pediatricSuitability"),
        "timelineToResults": _get(d, "timelineToResults"),
        "modelLimitations": _get(d, "modelLimitations"),
        "clinicalTranslationHistory": _get(d, "clinicalTranslationHistory"),
        "regulatoryAcceptanceHistory": _get(d, "regulatoryAcceptanceHistory"),
        "mtaRequired": _get(d, "mtaRequired"),
        "ngnriRepositoryStatus": _get(d, "ngnriRepositoryStatus"),
        "itemAcquisition": _get(d, "itemAcquisition"),
        "developerName": _get(bi, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation"),
        "_resourceName": unique_name,
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
        "_toolName": unique_name,
        "_species": species,
        "_sex": _get(bi, "sex"),
        "_age": str(_get(bi, "age")) if _get(bi, "age") else "",
        "_race": _get(bi, "race"),
    }


def _build_computational_tool(d: dict) -> dict:
    bi = d.get("basicInfo", d)
    return {
        "resourceId": "",
        "softwareName": _get(bi, "softwareName"),
        "softwareType": _get(bi, "softwareType"),
        "softwareVersion": _get(bi, "softwareVersion"),
        "programmingLanguage": _fmt_list(_get(bi, "programmingLanguage")),
        "sourceRepository": _get(bi, "sourceRepository"),
        "documentation": _get(bi, "documentation"),
        "licenseType": _get(bi, "licenseType"),
        "licenseDetails": _get(bi, "licenseDetails"),
        "containerized": _get(bi, "containerized"),
        "dependencies": _fmt_list(_get(bi, "dependencies")),
        "systemRequirements": _get(bi, "systemRequirements"),
        "lastUpdate": _get(bi, "lastUpdate"),
        "maintainer": _get(bi, "maintainer"),
        "analyticalPlatformSupport": _fmt_list(_get(bi, "analyticalPlatformSupport")),
        "downloadURL": _get(d, "downloadURL"),
        "rrid": _get(bi, "rrid"),
        "geneticDisorder": _map_genetic_disorder(_get(bi, "nfGeneticDisorder")),
        "manifestation": _fmt_list(_get(bi, "manifestation")),
        "developerName": _get(bi, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation"),
        "itemAcquisition": _get(d, "itemAcquisition"),
        "_resourceName": _get(bi, "softwareName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _build_organoid_protocol(d: dict) -> dict:
    bi = d.get("basicInfo", d)
    return {
        "resourceId": "",
        "modelType": _get(bi, "modelType"),
        "derivationSource": _get(bi, "derivationSource"),
        "cellTypes": _fmt_list(_get(bi, "cellTypes")),
        "organ": _get(bi, "organ"),
        "matrixType": _get(bi, "matrixType"),
        "cultureSystem": _get(bi, "cultureSystem"),
        "cultureMedia": _get(bi, "cultureMedia"),
        "maturationTime": _get(bi, "maturationTime"),
        "characterizationMethods": _fmt_list(_get(bi, "characterizationMethods")),
        "passageNumber": _get(bi, "passageNumber"),
        "cryopreservationProtocol": _get(bi, "cryopreservationProtocol"),
        "qualityControlMetrics": _fmt_list(_get(bi, "qualityControlMetrics")),
        "geneticDisorder": _map_genetic_disorder(_get(bi, "nfGeneticDisorder")),
        "manifestation": _fmt_list(_get(bi, "manifestation")),
        "bbbModelCapability": _get(d, "bbbModelCapability"),
        "routeOfAdministration": _fmt_list(_get(d, "routeOfAdministration")),
        "pkpdCapabilities": _fmt_list(_get(d, "pkpdCapabilities")),
        "mechanismOfActionValidation": _fmt_list(_get(d, "mechanismOfActionValidation")),
        "pediatricSuitability": _get(d, "pediatricSuitability"),
        "timelineToResults": _get(d, "timelineToResults"),
        "modelLimitations": _get(d, "modelLimitations"),
        "regulatoryAcceptanceHistory": _get(d, "regulatoryAcceptanceHistory"),
        "suitableForRegulatoryPackage": _get(d, "suitableForRegulatoryPackage"),
        "mtaRequired": _get(d, "mtaRequired"),
        "ngnriRepositoryStatus": _get(d, "ngnriRepositoryStatus"),
        "developerName": _get(bi, "developerName") or _get(d, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation") or _get(d, "developerAffiliation"),
        "developerContactEmail": _get(d, "developerContactEmail"),
        "_resourceName": _get(bi, "resourceName") or _get(d, "_resourceName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
        "_toolName": _get(bi, "resourceName") or _get(d, "_resourceName"),
    }


def _build_clinical_assessment_tool(d: dict) -> dict:
    bi = d.get("basicInfo", d)
    return {
        "resourceId": "",
        "assessmentName": _get(bi, "assessmentName"),
        "assessmentType": _get(bi, "assessmentType"),
        "targetPopulation": _get(bi, "targetPopulation"),
        "diseaseSpecific": _get(bi, "diseaseSpecific"),
        "numberOfItems": _get(bi, "numberOfItems"),
        "scoringMethod": _get(bi, "scoringMethod"),
        "validatedLanguages": _fmt_list(_get(bi, "validatedLanguages")),
        "psychometricProperties": _get(bi, "psychometricProperties"),
        "administrationTime": _get(bi, "administrationTime"),
        "availabilityStatus": _get(bi, "availabilityStatus"),
        "licensingRequirements": _get(bi, "licensingRequirements"),
        "digitalVersion": _get(bi, "digitalVersion"),
        "cognitiveAndBehavioralDomains": _fmt_list(_get(bi, "cognitiveAndBehavioralDomains")),
        "regulatoryAcceptanceHistory": _get(bi, "regulatoryAcceptanceHistory"),
        "toolURL": _get(d, "toolURL"),
        "geneticDisorder": _map_genetic_disorder(_get(bi, "nfGeneticDisorder")),
        "manifestation": _fmt_list(_get(bi, "manifestation")),
        "developerName": _get(bi, "developerName") or _get(d, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation") or _get(d, "developerAffiliation"),
        "developerContactEmail": _get(d, "developerContactEmail"),
        "_resourceName": _get(bi, "assessmentName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _build_biobank(d: dict) -> dict:
    """Build a Biobank row (syn26486821). No builder existed for this type before --
    submitBiobank.json submissions had no path into the pipeline at all."""
    bi = d.get("basicInfo", d)
    return {
        "resourceId": "",
        "biobankURL": _get(bi, "biobankURL"),
        "biobankName": _get(bi, "biobankName"),
        # This form's diseaseType values are already lowercase ("Neurofibromatosis
        # type 1", etc.), matching GeneticDisorderEnum -- no translation needed,
        # unlike animalModelGeneticDisorder/cellLineGeneticDisorder/nfGeneticDisorder.
        "geneticDisorder": _fmt_list(_get(bi, "diseaseType")),
        "specimenType": _fmt_list(_get(bi, "specimenType")),
        "tissue": _fmt_list(_get(bi, "tissue")),
        "manifestation": _fmt_list(_get(bi, "manifestation")),
        "specimenPreparationMethod": _fmt_list(_get(bi, "specimenPreparationMethod")),
        "specimenFormat": _fmt_list(_get(bi, "specimenFormat")),
        "contact": _get(bi, "contact"),
        "rrid": _get(bi, "rrid"),
        "mtaRequired": _get(bi, "mtaRequired"),
        "ngnriRepositoryStatus": _get(bi, "ngnriRepositoryStatus"),
        "requestFormURL": _get(d, "requestFormURL"),
        "developerName": _get(bi, "developerName"),
        "developerAffiliation": _get(bi, "developerAffiliation"),
        "developerContactEmail": _get(d, "developerContactEmail"),
        "_resourceName": _get(bi, "biobankName"),
        "_pmid": _get(d, "_pmid"),
        "_doi": _get(d, "_doi", "publicationDOI"),
        "_publicationTitle": _get(d, "_publicationTitle"),
        "_year": _get(d, "_year"),
        "_context": _get(d, "_context"),
        "_confidence": _get(d, "_confidence"),
        "_verdict": _get(d, "_verdict", default="include"),
        "_usageType": _get(d, "_usageType", default="novel"),
    }


def _observation_submitter_name(d: dict) -> str:
    """Return the submitter name for an observation.

    Formspark submissions (SubmitObservationSchema.json) include first_name/last_name.
    AI-extracted observations have neither field, so they get the AI label.
    """
    first = (_get(d, "first_name") or "").strip()
    last  = (_get(d, "last_name")  or "").strip()
    name  = " ".join(filter(None, [first, last]))
    if name:
        return name
    if "first_name" in d or "last_name" in d:
        return "Anonymous"
    return "🤖 AI-extracted"


def _build_observation(d: dict) -> dict:
    obs = d.get("observationsSection", {}).get("observations", [d])[0] if "observationsSection" in d else d
    # Observation JSONs store publication metadata in _publications array
    pubs = d.get("_publications", [])
    first_pub = pubs[0] if pubs else {}
    pmid = (first_pub.get("_pmid") or _get(d, "_pmid") or "").strip()
    doi = (first_pub.get("_doi") or _get(d, "_doi") or "").strip()
    pub_title = first_pub.get("_publicationTitle") or _get(d, "_publicationTitle") or ""
    year = first_pub.get("_year") or _get(d, "_year") or ""

    resource_name = _get(obs, "resourceName")
    resource_type = _get(obs, "resourceType")
    obs_type = _get(obs, "observationType")
    details = _get(obs, "details")

    obs_key = f"{resource_name}|{obs_type}|{(details or '')[:200]}|{pmid or doi}"
    obs_id = str(uuid.uuid5(_PROJECT_NAMESPACE, f"observation:{obs_key}"))

    ttype_plural = _RTYPE_TO_TTYPE_P.get(resource_type, "")
    resource_id = _make_resource_id(resource_name, ttype_plural) if ttype_plural else ""

    # Only keep observationLink if it's genuinely different from the publication DOI.
    # Publication-linked observations don't need the link repeated; external/non-publication
    # submissions may have a distinct URL (e.g. a protocol page or form).
    raw_link = (_get(obs, "observationLink") or _get(d, "referencePublication") or "").strip()
    doi_bare = doi.replace("https://doi.org/", "").replace("https://www.doi.org/", "").strip()
    link_bare = raw_link.replace("https://doi.org/", "").replace("https://www.doi.org/", "").strip()
    observation_link = raw_link if (raw_link and link_bare != doi_bare) else ""

    return {
        "observationId": obs_id,
        "resourceId": resource_id,
        "resourceType": resource_type,
        "resourceName": resource_name,
        "observationType": obs_type,
        "observationText": details,
        "observationTypeOntologyId": _get(obs, "observationTypeOntologyId"),
        "observationPhase": _get(obs, "observationPhase"),
        "observationTime": _get(obs, "observationTime"),
        "observationTimeUnits": _get(obs, "observationTimeUnits"),
        "reliabilityRating": _get(obs, "reliabilityRating"),
        "easeOfUseRating": _get(obs, "easeOfUseRating"),
        "observationLink": observation_link,
        "observationSubmitterName": _observation_submitter_name(d),
        "_pmid": pmid,
        "_doi": doi,
        "_publicationTitle": pub_title,
        "_year": year,
        "_source": _get(d, "_source", default="formspark"),
    }


def _collect_pub_and_dev_rows(json_files: list) -> tuple:
    """
    Scan submission JSONs and collect publication, development-link, and usage-link rows.

    Publications are deduplicated by PMID (or ``doi:<doi>`` key when no PMID).
    Development links: one row per (tool, development-publication) pair, with
    ``funderId`` resolved from any ``_fundingAgency`` annotation in the JSON.
    Usage links: one row per (tool, non-development-publication) pair.

    Returns:
        (pub_rows, dev_rows, usage_rows) — lists of dicts for
        submission_publications.csv, submission_dev_links.csv, and
        submission_usage_links.csv.
    """
    seen_pub_keys: set = set()
    seen_usage_keys: set = set()
    pub_rows: list = []
    dev_rows: list = []
    usage_rows: list = []

    for path in sorted(json_files):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue

        ttype = _tool_type_from_json(raw)
        if ttype is None or ttype == "observation":
            continue

        resource_name = _resource_name_from_data(raw, ttype)

        # Prefer _publications array; fall back to flat top-level fields
        pubs_list = raw.get("_publications")
        if isinstance(pubs_list, list) and pubs_list:
            publications = pubs_list
        else:
            pmid = raw.get("_pmid", "")
            doi = raw.get("_doi") or raw.get("developmentPublicationDOI", "")
            if pmid or doi:
                publications = [{
                    "_pmid": pmid,
                    "_doi": doi,
                    "_publicationTitle": raw.get("_publicationTitle", ""),
                    "_year": raw.get("_year", ""),
                    "_usageType": raw.get("_usageType", "Development"),
                    "_fundingAgency": raw.get("_fundingAgency", ""),
                }]
            else:
                publications = []

        for pub in publications:
            # Strip "PMID:" prefix for consistent storage and lookup
            pmid = (pub.get("_pmid") or "").strip().replace("PMID:", "")
            doi = (pub.get("_doi") or "").strip()
            usage_type = pub.get("_usageType", "")
            funding = pub.get("_fundingAgency", "")

            if not pmid and not doi:
                continue

            pub_key = pmid if pmid else f"doi:{doi}"
            if pub_key not in seen_pub_keys:
                seen_pub_keys.add(pub_key)
                pub_rows.append({
                    "publicationId": _make_pub_id(pmid or doi),
                    "pmid": pmid,
                    "doi": doi,
                    "publicationTitle": pub.get("_publicationTitle", ""),
                    "year": pub.get("_year", ""),
                    "_fundingAgency": funding,
                    "_toolName": resource_name,
                    "_toolType": ttype,
                    "_usageType": usage_type,
                })

            if usage_type.lower() == "development" and resource_name:
                # Split on ";" to support multiple funders per publication
                funder_agencies = [a.strip() for a in funding.split(";") if a.strip()] if funding else [""]
                funder_ids = []
                for agency in funder_agencies:
                    fid = _resolve_funder_id(agency)
                    if fid and fid not in funder_ids:
                        funder_ids.append(fid)
                if not funder_ids:
                    funder_ids = [""]

                for funder_id in funder_ids:
                    dev_id = str(uuid.uuid5(
                        _PROJECT_NAMESPACE,
                        f"dev:{pmid or doi}:{resource_name}:{ttype}:{funder_id}",
                    ))
                    dev_rows.append({
                        "developmentId": dev_id,
                        "publicationId": _make_pub_id(pmid or doi),
                        "resourceId": "",  # resolved at upsert time from syn51730943
                        "funderId": funder_id,
                        "investigatorId": "",
                        "_pmid": pmid,
                        "_toolName": resource_name,
                        "_toolType": ttype,
                    })

            elif resource_name:
                # Non-development publication → usage link
                usage_key = f"{pmid or doi}:{resource_name}:{ttype}"
                if usage_key not in seen_usage_keys:
                    seen_usage_keys.add(usage_key)
                    use_id = str(uuid.uuid5(
                        _PROJECT_NAMESPACE,
                        f"usage:{pmid or doi}:{resource_name}:{ttype}",
                    ))
                    usage_rows.append({
                        "usageId":   use_id,
                        "_pmid":     pmid,
                        "_doi":      doi,
                        "_toolName": resource_name,
                        "_toolType": ttype,
                    })

    return pub_rows, dev_rows, usage_rows


_BUILDERS = {
    "cell_line":               ("cell_lines",               _build_cell_line),
    "antibody":                ("antibodies",               _build_antibody),
    "animal_model":            ("animal_models",            _build_animal_model),
    "genetic_reagent":         ("genetic_reagents",         _build_genetic_reagent),
    "patient_derived_model":   ("patient_derived_models",   _build_patient_derived_model),
    "computational_tool":      ("computational_tools",      _build_computational_tool),
    "organoid_protocol": ("organoid_protocols", _build_organoid_protocol),
    "clinical_assessment_tool":("clinical_assessment_tools",_build_clinical_assessment_tool),
    "biobank":                 ("biobanks",                 _build_biobank),
    "observation":             ("observations",             _build_observation),
}

# Secondary outputs per type: list of (csv_key, builder_fn) pairs.
# builder_fn may return None to skip a row (e.g., no mutation data present).
_SECONDARY_BUILDERS: dict[str, list[tuple]] = {
    "animal_model": [
        ("mutation_details", _build_mutation_details),
        ("mutation",         _build_mutation),
    ],
}


# ---------------------------------------------------------------------------
# CSV append helpers
# ---------------------------------------------------------------------------

def _load_existing_names(csv_path: Path, name_col: str) -> set:
    """Load existing _resourceName values to avoid duplicates.

    Values are normalized (see _normalize_name) so a lookup against this set
    must also normalize its key — this alone doesn't dedupe anything unless
    callers compare normalized values too.
    """
    if not csv_path.exists():
        return set()
    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            return {_normalize_name(r.get(name_col, "")) for r in csv.DictReader(f) if r.get(name_col)}
    except Exception:
        return set()


def _append_rows(csv_path: Path, columns: list, rows: list, dry_run: bool) -> int:
    """Append rows to CSV, adding missing columns if needed. Returns count appended."""
    if not rows:
        return 0

    # Determine column order: existing headers + any new columns
    if csv_path.exists():
        with open(csv_path, newline="", encoding="utf-8") as f:
            existing_headers = next(csv.reader(f), [])
    else:
        existing_headers = []

    new_cols = [c for c in columns if c not in existing_headers]
    final_headers = existing_headers + new_cols if existing_headers else columns

    if dry_run:
        for row in rows:
            print(f"    Would append: {row.get('_resourceName', '?')}")
        return len(rows)

    # Add new columns to existing rows if needed
    if new_cols and csv_path.exists():
        all_rows = []
        with open(csv_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for col in new_cols:
                    r[col] = ""
                all_rows.append(r)
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=final_headers)
            w.writeheader()
            w.writerows(all_rows)

    # Write header if new file
    write_header = not csv_path.exists()
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=final_headers, extrasaction="ignore")
        if write_header:
            w.writeheader()
        for row in rows:
            w.writerow({col: row.get(col, "") for col in final_headers})

    return len(rows)


# ---------------------------------------------------------------------------
# Derived CSV generation (vendor, vendorItem, donor)
# ---------------------------------------------------------------------------

def _generate_vendor_and_donor_csvs(csv_dir: Path, dry_run: bool) -> None:
    """
    Post-process compiled ACCEPTED_*.csv files to produce:
      ACCEPTED_vendor.csv    — unique vendors (deduped by vendorId)
      ACCEPTED_vendorItem.csv — vendor-catalog-resource triples (_resourceName for later resolution)
      ACCEPTED_donor.csv     — one donor record per cell line / PDM with demographic data

    Also back-fills donorId into ACCEPTED_cell_lines.csv and
    ACCEPTED_patient_derived_models.csv if a matching _species field is found.
    """
    # ── VENDOR / VENDOR ITEM ────────────────────────────────────────────────
    # Antibody was the only type wired up here originally; cell_line and
    # animal_model submissions also carry vendor/catalogNumber/catalogURL
    # (via the "Purchase from Vendor" itemAcquisition branch) but were never
    # scanned, so that data silently never reached Vendor/VendorItem. Other
    # types with the same form fields (genetic_reagent, organoid_protocol,
    # patient_derived_model) aren't wired up in their _build_* functions yet
    # either -- tracked separately, not fixed here.
    vendor_source_csvs = [
        csv_dir / CSV_FILES["antibodies"],
        csv_dir / CSV_FILES["cell_lines"],
        csv_dir / CSV_FILES["animal_models"],
    ]
    vendors: dict[str, dict] = {}       # vendorId → row
    vendor_items: list[dict] = []

    for source_csv in vendor_source_csvs:
        if not source_csv.exists():
            continue
        with open(source_csv, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                vendor_name = (row.get("vendor") or "").strip()
                catalog_num = (row.get("catalogNumber") or "").strip()
                catalog_url = (row.get("catalogURL") or "").strip()
                resource_name = (row.get("_resourceName") or "").strip()
                if not vendor_name:
                    continue
                vid = _make_vendor_id(vendor_name)
                vendors.setdefault(vid, {"vendorId": vid, "vendorName": vendor_name, "vendorUrl": ""})
                if catalog_num and resource_name:
                    vendor_items.append({
                        "vendorItemId": _make_vendor_item_id(vendor_name, catalog_num),
                        "vendorId": vid,
                        "catalogNumber": catalog_num,
                        "catalogNumberURL": catalog_url,
                        "_resourceName": resource_name,
                        # Lets upsert_publication_links point the item at an
                        # existing Vendor row whose vendorId predates the UUID5 scheme.
                        "_vendorName": vendor_name,
                    })

    # ── DONOR (from cell lines + PDMs + animal models) ───────────────────────
    donor_rows: list[dict] = []
    seen_donor_ids: set[str] = set()  # dedup across sources within this run

    donor_sources = [
        (CSV_FILES["cell_lines"],              ""),
        (CSV_FILES["patient_derived_models"],  ""),
        (CSV_FILES["animal_models"],           ""),
    ]

    for csv_filename, _ in donor_sources:
        type_csv = csv_dir / csv_filename
        if not type_csv.exists():
            continue

        updated_rows = []
        rewrite_needed = False

        with open(type_csv, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fieldnames = list(reader.fieldnames or [])
            for row in reader:
                species = (row.get("_species") or "").strip()
                resource_name = (row.get("_resourceName") or "").strip()
                if species and resource_name:
                    # Prefer a donorId already set by the builder (which knows
                    # the correct base key, e.g. PDMs use the plain patient name
                    # rather than the "(PDX)"-suffixed resource name).
                    existing = (row.get("donorId") or "").strip()
                    donor_id = existing or _make_donor_id(resource_name)
                    if not existing:
                        row["donorId"] = donor_id
                        rewrite_needed = True
                    if donor_id not in seen_donor_ids:
                        seen_donor_ids.add(donor_id)
                        donor_rows.append({
                            "donorId": donor_id,
                            "parentDonorId": "",
                            "transplantationDonorId": "",
                            "species": species,
                            "sex": (row.get("_sex") or "").strip(),
                            "age": (row.get("_age") or "").strip(),
                            "race": (row.get("_race") or "").strip(),
                            "_resourceName": resource_name,
                        })
                updated_rows.append(row)

        if rewrite_needed and not dry_run:
            with open(type_csv, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                w.writeheader()
                w.writerows(updated_rows)

    # ── Write derived CSVs ────────────────────────────────────────────────────
    vendor_list = list(vendors.values())
    if dry_run:
        print(f"\n  [dry-run] vendor: {len(vendor_list)} record(s)")
        print(f"  [dry-run] vendorItem: {len(vendor_items)} record(s)")
        print(f"  [dry-run] donor: {len(donor_rows)} record(s)")
        return

    for csv_key, rows in [
        ("vendor", vendor_list),
        ("vendorItem", vendor_items),
        ("donor", donor_rows),
    ]:
        if not rows:
            continue
        out_path = csv_dir / CSV_FILES[csv_key]
        cols = COLUMNS[csv_key]
        existing_ids = set()
        id_col = cols[0]  # first column is the primary key
        if out_path.exists():
            with open(out_path, newline="", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    existing_ids.add(r.get(id_col, ""))
        # Deduplicate within batch too (same donorId from cell line + PDM),
        # keeping whichever record has more non-empty fields (PDM has age/race).
        seen: dict[str, dict] = {}
        for r in rows:
            rid = r.get(id_col, "")
            if rid in existing_ids:
                continue
            if rid not in seen or \
               sum(bool(v) for v in r.values()) > sum(bool(v) for v in seen[rid].values()):
                seen[rid] = r
        new_rows = list(seen.values())
        if new_rows:
            write_header = not out_path.exists()
            with open(out_path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                if write_header:
                    w.writeheader()
                w.writerows({col: r.get(col, "") for col in cols} for r in new_rows)
            print(f"  {csv_key}: {len(new_rows)} new → {out_path.name}")
        else:
            print(f"  {csv_key}: 0 new (all already present)")


# ---------------------------------------------------------------------------
# Resources CSV generation
# ---------------------------------------------------------------------------

_TRIVIAL_ACQ = {"", "n/a", "unknown", "other", "na"}


def _compute_how_to_acquire(ttype: str, row: dict) -> str:
    """Generate howToAcquire string from submission fields."""
    def _acq(key: str) -> str:
        return (row.get(key) or "").strip()

    if ttype == "computational_tool":
        src = _acq("sourceRepository")
        acq = _acq("itemAcquisition")
        dev = _acq("developerName")
        if src:
            return f"Available at: {src}"
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return acq
        if dev:
            return f"Contact developer: {dev}"

    elif ttype in ("organoid_protocol", "clinical_assessment_tool"):
        avail = _acq("availabilityStatus")  # CAT only
        email = _acq("developerContactEmail")
        dev = _acq("developerName")
        if avail and avail.lower() not in _TRIVIAL_ACQ | {"contact developer"}:
            return avail
        if email:
            return f"Contact developer: {email}"
        if dev:
            return f"Contact developer: {dev}"

    elif ttype == "cell_line":
        acq = _acq("itemAcquisition")
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return acq

    elif ttype == "patient_derived_model":
        acq = _acq("itemAcquisition")
        dev = _acq("developerName")
        aff = _acq("developerAffiliation")
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            if acq.lower() == "contact developer":
                if dev:
                    return f"Contact developer: {dev}" + (f" ({aff})" if aff else "")
                if aff:
                    return f"Contact: {aff}"
            else:
                return acq

    elif ttype == "animal_model":
        ngnri = _acq("ngnriRepositoryStatus")
        acq = _acq("itemAcquisition")
        email = _acq("developerContactEmail")
        if ngnri and ngnri.lower() not in _TRIVIAL_ACQ | {"not deposited"}:
            return "Available from NGNRI repository"
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return acq
        if email:
            return f"Contact developer: {email}"

    return ""


# Wording already used by the vendor-bought rows in Synapse.
_VENDOR_HOW_TO_ACQUIRE = (
    "This tool is available from a commercial vendor or non-profit repository. "
    "Please purchase it from the vendor listed below."
)


def _split_synonyms(raw, resource_name: str = "") -> list[str]:
    """Split a submitted synonyms value into names. Genotype synonyms carry
    bare ';' (e.g. 'Nf1f/f;Cdkn2a'), so when '; ' separates entries split
    only on that; otherwise fall back to ';' or ','. Drops the resource's own
    name and duplicates (case-insensitive), keeping first-seen order."""
    if isinstance(raw, list):
        parts = [str(v) for v in raw]
    else:
        raw = raw or ""
        if re.search(r";\s+", raw):
            parts = re.split(r";\s+", raw)
        else:
            parts = raw.split(";" if ";" in raw else ",")
    seen = {resource_name.strip().lower()} if resource_name.strip() else set()
    names = []
    for v in parts:
        v = v.strip()
        if v and v.lower() not in seen:
            seen.add(v.lower())
            names.append(v)
    return names


def _apply_core_resource_fields(row: dict, item: dict, ttype: str) -> None:
    """Fill the core Tool columns (_CORE_RESOURCE_COLUMNS + howToAcquire) on a
    detail row from its submission. Values a builder already set win."""
    bi = item.get("basicInfo") or {}
    if ttype in _TTYPE_ID_INFO:
        row["resourceName"] = row.get("resourceName") or row.get("_resourceName", "")
        row["resourceType"] = _TTYPE_ID_INFO[ttype][0]
    row["description"] = row.get("description") or _get(bi, "description") or _get(item, "description")
    row["rrid"] = row.get("rrid") or _get(bi, "rrid") or _get(item, "rrid")
    if not row.get("synonyms"):
        raw = _get(bi, "synonyms") or _get(item, "synonyms")
        names = _split_synonyms(raw, row.get("resourceName") or row.get("_resourceName", ""))
        # JSON array so a comma inside one synonym isn't split on upload.
        row["synonyms"] = json.dumps(names) if names else ""
    if not row.get("howToAcquire"):
        if _get(item, "vendor") or row.get("vendor"):
            row["howToAcquire"] = _VENDOR_HOW_TO_ACQUIRE
        else:
            # Builders don't all copy itemAcquisition etc. onto the row.
            row["howToAcquire"] = _compute_how_to_acquire(ttype, {**item, **bi, **row})


_AVAILABILITY_STATUS_MAP = {
    # Fold-in from AvailabilityEnum's simplification (#295) -- "License
    # Required" is now covered by "Contact Developer".
    "vendor": "Vendor",
    "contact developer": "Contact Developer",
    "license required": "Contact Developer",
    "freely available": "Freely Available",
    "unknown": "Unknown",
}


def _compute_availability(ttype: str, row: dict) -> str:
    """Generate an AvailabilityEnum value (Vendor/Contact Developer/Freely
    Available/Unknown) from submission fields, mirroring
    _compute_how_to_acquire()'s per-type source-field logic (#298) so the
    two fields describe the same underlying acquisition method
    consistently. Unlike howToAcquire, availability is a controlled
    vocabulary and required by schema, so this always returns one of the
    4 enum values -- 'Unknown' rather than '' when nothing is known."""
    def _acq(key: str) -> str:
        return (row.get(key) or "").strip()

    if ttype == "computational_tool":
        if _acq("sourceRepository"):
            return "Freely Available"
        acq = _acq("itemAcquisition")
        if acq.lower() == "contact developer":
            return "Contact Developer"
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return "Freely Available"
        if _acq("developerName"):
            return "Contact Developer"

    elif ttype in ("organoid_protocol", "clinical_assessment_tool"):
        mapped = _AVAILABILITY_STATUS_MAP.get(_acq("availabilityStatus").lower())
        if mapped:
            return mapped
        if _acq("developerContactEmail") or _acq("developerName"):
            return "Contact Developer"

    elif ttype == "antibody":
        if _acq("vendor") or _acq("catalogNumber"):
            return "Vendor"

    elif ttype == "patient_derived_model":
        acq = _acq("itemAcquisition")
        if acq.lower() == "contact developer":
            return "Contact Developer"
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return "Vendor"
        if _acq("developerName") or _acq("developerAffiliation"):
            return "Contact Developer"

    elif ttype == "animal_model":
        ngnri = _acq("ngnriRepositoryStatus")
        acq = _acq("itemAcquisition")
        if ngnri and ngnri.lower() not in _TRIVIAL_ACQ | {"not deposited"}:
            return "Freely Available"
        if acq and acq.lower() not in _TRIVIAL_ACQ:
            return "Vendor" if "vendor" in acq.lower() else "Contact Developer"
        if _acq("developerContactEmail"):
            return "Contact Developer"

    elif ttype in ("cell_line", "genetic_reagent"):
        if _acq("vendor") or _acq("catalogNumber"):
            return "Vendor"
        if _acq("developerName") or _acq("developerAffiliation") or _acq("developerContactEmail"):
            return "Contact Developer"

    elif ttype == "biobank":
        if _acq("contact") or _acq("developerContactEmail") or _acq("developerName") or _acq("requestFormURL"):
            return "Contact Developer"

    return "Unknown"


def _generate_resources_csv(
    csv_dir: Path, dry_run: bool, json_files: list | None = None
) -> None:
    """Build ACCEPTED_resources.csv covering all known resources.

    Two passes:
    1. Type-specific ACCEPTED_*.csv files (resources compiled this run).
    2. The raw submission JSON files compiled this run (same scope as
       _collect_pub_and_dev_rows), so that dev-link targets that are not
       yet in Synapse are also resolvable.

    One row per unique resource (by resourceId).  Existing rows are preserved;
    new rows are appended.
    """
    resources_path = csv_dir / "ACCEPTED_resources.csv"

    # Load resource IDs and name+type pairs already present to avoid duplicates.
    # Both checks are needed: ID alone misses cases where Pass 1 uses the
    # detail-table ID (e.g. animalModelId) while Pass 2 uses _make_resource_id,
    # producing two different IDs for the same (name, type) pair.
    existing_ids: set = set()
    existing_name_types: set = set()  # (name.lower(), rtype_label)
    if resources_path.exists():
        with open(resources_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                rid = row.get("resourceId", "").strip()
                if rid:
                    existing_ids.add(rid)
                rname = _normalize_name(row.get("resourceName", ""))
                rtype = row.get("resourceType", "").strip()
                if rname and rtype:
                    existing_name_types.add((rname, rtype))

    new_rows: list = []

    def _add_resource(resource_name: str, ttype: str, how_to_acquire: str = "") -> None:
        if not resource_name or ttype not in _TTYPE_ID_INFO:
            return
        rtype_label, id_col, ttype_plural = _TTYPE_ID_INFO[ttype]
        name_type_key = (_normalize_name(resource_name), rtype_label)
        if name_type_key in existing_name_types:
            return
        resource_id = _make_resource_id(resource_name, ttype_plural)
        if resource_id in existing_ids:
            return
        fk_row = {col: "" for col in _RESOURCE_FK_COLS}
        fk_row[id_col] = resource_id
        new_rows.append({
            "resourceId":        resource_id,
            "resourceName":      resource_name,
            "resourceType":      rtype_label,
            **fk_row,
            "rrid":              "",
            "description":       "",
            "synonyms":          "",
            "usageRequirements": "",
            "howToAcquire":      how_to_acquire,
            "dateAdded":         "",
            "dateModified":      "",
            "aiSummary":         "",
        })
        existing_ids.add(resource_id)
        existing_name_types.add(name_type_key)

    # Pass 1: type-specific ACCEPTED_*.csv files (compiled this run, IDs already set)
    for ttype, (rtype_label, id_col, ttype_plural) in _TTYPE_ID_INFO.items():
        csv_key, _ = _BUILDERS.get(ttype, (None, None))
        if csv_key is None:
            continue
        type_csv = csv_dir / CSV_FILES.get(csv_key, "")
        if not type_csv.exists():
            continue

        with open(type_csv, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                resource_name = row.get("_resourceName", "").strip()
                if not resource_name:
                    continue
                name_type_key = (_normalize_name(resource_name), rtype_label)
                if name_type_key in existing_name_types:
                    continue
                # The detail-table CSV's own PK is now `resourceId` (see
                # _DETAIL_TABLE_ID_COL), not the old type-specific `id_col` --
                # check both so this stays correct whichever a given CSV has.
                resource_id = row.get(_DETAIL_TABLE_ID_COL, "").strip() or \
                              row.get(id_col, "").strip() or \
                              _make_resource_id(resource_name, ttype_plural)
                if resource_id in existing_ids:
                    continue
                fk_row = {col: "" for col in _RESOURCE_FK_COLS}
                fk_row[id_col] = resource_id
                how_to_acquire = _compute_how_to_acquire(ttype, row)
                new_rows.append({
                    "resourceId":        resource_id,
                    "resourceName":      resource_name,
                    "resourceType":      rtype_label,
                    **fk_row,
                    "rrid":              "",
                    "description":       "",
                    "synonyms":          "",
                    "usageRequirements": "",
                    "howToAcquire":      how_to_acquire,
                    "dateAdded":         "",
                    "dateModified":      "",
                    "aiSummary":         "",
                })
                existing_ids.add(resource_id)
                existing_name_types.add(name_type_key)

    # Pass 2: raw JSON files — catches resources whose type-specific row was
    # skipped as a duplicate this run but that still appear in dev links.
    for json_path in (json_files or []):
        try:
            with open(json_path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        ttype = _tool_type_from_json(data)
        if not ttype or ttype not in _BUILDERS:
            continue
        _, builder_fn = _BUILDERS[ttype]
        try:
            row = builder_fn(_flatten_publications(data))
        except Exception:
            continue
        _add_resource(
            row.get("_resourceName", "").strip(),
            ttype,
            how_to_acquire=_compute_how_to_acquire(ttype, row),
        )

    if dry_run:
        print(f"  [dry-run] resources: {len(new_rows)} new record(s)")
        return

    if not new_rows:
        print("  resources: 0 new records (all already present)")
        return

    res_cols = [
        "resourceId", "resourceName", "resourceType",
        *_RESOURCE_FK_COLS,
        "rrid", "description", "synonyms", "usageRequirements",
        "howToAcquire", "dateAdded", "dateModified", "aiSummary",
    ]
    write_header = not resources_path.exists()
    with open(resources_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=res_cols, extrasaction="ignore")
        if write_header:
            w.writeheader()
        w.writerows(new_rows)
    print(f"  resources: {len(new_rows)} new record(s) → {resources_path.name}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def compile_accepted(json_files: list, csv_dir: Path, dry_run: bool) -> None:
    if not json_files:
        print("No JSON files to compile.")
        return

    print(f"Compiling {len(json_files)} JSON file(s)\n")

    # Group files by tool type
    grouped: dict[str, list[dict]] = {}
    skipped = []

    for path in sorted(json_files):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"  WARNING: Could not read {path.name}: {e}", file=sys.stderr)
            skipped.append(path.name)
            continue

        data = _flatten_publications(data)
        ttype = _tool_type_from_json(data)
        if ttype is None:
            print(f"  WARNING: Could not detect tool type in {path.name} — skipping")
            skipped.append(path.name)
            continue

        grouped.setdefault(ttype, []).append(data)

    # Process each type
    total_appended = 0
    csv_dir.mkdir(parents=True, exist_ok=True)

    for ttype, items in grouped.items():
        if ttype not in _BUILDERS:
            print(f"  WARNING: No builder for type '{ttype}' — skipping {len(items)} file(s)")
            continue

        csv_key, builder_fn = _BUILDERS[ttype]
        csv_path = csv_dir / CSV_FILES[csv_key]
        columns = COLUMNS[csv_key]

        # Load existing entries to deduplicate.
        # Observations dedup by stable observationId; all other types by resource name.
        name_col = "_resourceName" if csv_key != "observations" else "observationId"
        existing = _load_existing_names(csv_path, name_col)

        rows = []
        dupes = []
        id_info = _TTYPE_ID_INFO.get(ttype)
        for item in items:
            row = builder_fn(item)
            # Every Tool subclass (all of _BUILDERS except the "observation"
            # junction table) carries howToAcquire/availability (tool_base.yaml)
            # but no _build_* sets them -- compute here, once, for all 9 types
            # rather than duplicating this in each builder (#298).
            if ttype != "observation":
                _apply_core_resource_fields(row, item, ttype)
                row.setdefault("availability", _compute_availability(
                    ttype, {**item, **(item.get("basicInfo") or {}), **row}))
            name = row.get(name_col, "")
            norm_name = _normalize_name(name)
            if norm_name in existing:
                dupes.append(name)
            else:
                # Assign a stable UUID to the detail table's own PK column if not
                # already set. This is *always* `resourceId` now (the LinkML
                # migration dropped every type-specific `<type>Id` column in favor
                # of a single unified resourceId) -- NOT the `id_col` from
                # _TTYPE_ID_INFO, which is a different, still-type-specific name
                # used only for the legacy Resource table's FK columns below.
                if id_info:
                    _, _, ttype_plural = id_info
                    if not row.get(_DETAIL_TABLE_ID_COL):
                        row[_DETAIL_TABLE_ID_COL] = _make_resource_id(name, ttype_plural)
                rows.append(row)
                existing.add(norm_name)

        if dry_run:
            print(f"  [dry-run] {ttype}: {len(rows)} new, {len(dupes)} duplicate(s)")
            _append_rows(csv_path, columns, rows, dry_run=True)
        else:
            count = _append_rows(csv_path, columns, rows, dry_run=False)
            status = f"{count} appended"
            if dupes:
                status += f", {len(dupes)} skipped (duplicate)"
            print(f"  {ttype}: {status} → {csv_path.name}")
            total_appended += count

        # Process secondary outputs (e.g., mutation_details + mutation for animal_models)
        for sec_csv_key, sec_builder_fn in _SECONDARY_BUILDERS.get(ttype, []):
            sec_csv_path = csv_dir / CSV_FILES[sec_csv_key]
            sec_columns = COLUMNS[sec_csv_key]
            # Use primary ID column as dedup key (falls back to _resourceName)
            _id_col = next((c for c in sec_columns if c.endswith("Id") and not c.startswith("_")), "_resourceName")
            sec_existing = _load_existing_names(sec_csv_path, _id_col)
            sec_rows = []
            for item in items:
                result = sec_builder_fn(item)
                if result is None:
                    continue
                row_list = result if isinstance(result, list) else [result]
                for sec_row in row_list:
                    dedup_key = _normalize_name(sec_row.get(_id_col) or sec_row.get("_resourceName", ""))
                    if dedup_key not in sec_existing:
                        sec_rows.append(sec_row)
                        sec_existing.add(dedup_key)
            if dry_run:
                print(f"  [dry-run] {sec_csv_key}: {len(sec_rows)} new row(s)")
                _append_rows(sec_csv_path, sec_columns, sec_rows, dry_run=True)
            elif sec_rows:
                sec_count = _append_rows(sec_csv_path, sec_columns, sec_rows, dry_run=False)
                print(f"    → {sec_csv_key}: {sec_count} appended → {sec_csv_path.name}")

    if not dry_run:
        print(f"\nTotal: {total_appended} new rows appended across {len(grouped)} tool type(s)")
        if skipped:
            print(f"Skipped {len(skipped)} file(s): {skipped}")

    # --- Publications & development links ---
    # Scoped to the files being compiled: with --files-list (the push trigger
    # in upsert-tools.yml) that is just the changed submissions; with
    # --accepted-dir (workflow_dispatch force=true) it is every submission.
    # Scanning everything on every push re-sent links for unchanged tools and
    # wrote orphan links when their names no longer resolved (#349).
    scan_files = json_files
    pub_rows, dev_rows, usage_rows = _collect_pub_and_dev_rows(scan_files)

    pub_cols = [
        "publicationId", "pmid", "doi", "publicationTitle", "year",
        "_fundingAgency", "_toolName", "_toolType", "_usageType",
    ]
    dev_cols = [
        "developmentId", "publicationId", "resourceId",
        "funderId", "investigatorId", "_pmid", "_toolName", "_toolType",
    ]
    usage_cols = ["usageId", "_pmid", "_doi", "_toolName", "_toolType"]
    pub_csv   = csv_dir / "submission_publications.csv"
    dev_csv   = csv_dir / "submission_dev_links.csv"
    usage_csv = csv_dir / "submission_usage_links.csv"

    if dry_run:
        print(f"\n  [dry-run] publications: {len(pub_rows)} records")
        print(f"  [dry-run] development links: {len(dev_rows)} records")
        print(f"  [dry-run] usage links: {len(usage_rows)} records")
    else:
        with open(pub_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=pub_cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(pub_rows)
        print(f"\n  publications: {len(pub_rows)} records → {pub_csv.name}")

        with open(dev_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=dev_cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(dev_rows)
        print(f"  development links: {len(dev_rows)} records → {dev_csv.name}")

        with open(usage_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=usage_cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(usage_rows)
        print(f"  usage links: {len(usage_rows)} records → {usage_csv.name}")

    # --- Vendor / VendorItem / Donor ---
    print("\n--- Generating vendor / donor records ---")
    _generate_vendor_and_donor_csvs(csv_dir, dry_run)

    # --- Resources table (syn26450069 feed) ---
    print("\n--- Generating resources records ---")
    _generate_resources_csv(csv_dir, dry_run, json_files=scan_files)


def main():
    parser = argparse.ArgumentParser(
        description="Compile submissions/{type}/*.json into ACCEPTED_*.csv files."
    )
    parser.add_argument(
        "--accepted-dir", type=Path, default=ACCEPTED_DIR_DEFAULT,
        help="Root submissions directory to scan for */*.json files, excluding observations/ "
             "(default: submissions/). Ignored when --files-list is provided.",
    )
    parser.add_argument(
        "--files-list", type=Path, default=None,
        help="Text file with one JSON path per line. When provided, only those files are "
             "compiled instead of scanning --accepted-dir. Use to process only changed files.",
    )
    parser.add_argument(
        "--csv-dir", type=Path, default=CSV_DIR_DEFAULT,
        help="Directory for ACCEPTED_*.csv output (default: tool_coverage/outputs/)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print what would be written without modifying files",
    )
    args = parser.parse_args()

    if args.files_list is not None:
        if not args.files_list.exists():
            print(f"files-list not found at {args.files_list} — nothing to compile")
            sys.exit(0)
        lines = args.files_list.read_text(encoding="utf-8").splitlines()
        json_files = [Path(p.strip()) for p in lines if p.strip()]
        missing = [p for p in json_files if not p.exists()]
        if missing:
            print(f"WARNING: {len(missing)} path(s) from --files-list not found on disk:",
                  file=sys.stderr)
            for p in missing:
                print(f"  {p}", file=sys.stderr)
            json_files = [p for p in json_files if p.exists()]
    else:
        if not args.accepted_dir.exists():
            print(f"No submissions directory found at {args.accepted_dir} — nothing to compile")
            sys.exit(0)
        json_files = sorted(
            p for p in args.accepted_dir.glob("*/*.json")
            if "observations" not in p.parts
        ) + sorted(args.accepted_dir.glob("*/observations/*.json"))

    compile_accepted(json_files, args.csv_dir, args.dry_run)


if __name__ == "__main__":
    main()
