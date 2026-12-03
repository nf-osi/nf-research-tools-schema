#!/usr/bin/env python3
"""
Donor IDs are keyed on the patient, not the resource (nf-research-tools-schema#398).

Patient JH-2-031 ended up with four donor rows -- one per cell line / PDX --
because the donor UUID was hashed from the full resource name, and the
suffix-stripping only knew "(pNF)"/"(MPNST)", not "(PN)" or PDX host labels.

These tests run offline with no Synapse access.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_module(name: str):
    path = REPO_ROOT / "tool_coverage" / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


cas = _load_module("compile_accepted_submissions")

# Live donorId for patient JH-2-031 in syn26486829 after the #398 consolidation.
JH_2_031_DONOR = "7ca79235-e620-5c7b-aa4a-58784c871543"


def test_donor_key_strips_sample_and_host_qualifiers():
    for name in [
        "JH-2-031 (MPNST)", "JH-2-031 (PN)", "JH-2-031 (pNF)", "JH-2-031 (cNF)",
        "JH-2-031 (PDX)", "JH-2-031 (PDX, NSG)", "JH-2-031 (PDX, nude)",
        "JH-2-031 (Xenograft)", "JH-2-031",
    ]:
        assert cas._donor_key(name) == "JH-2-031", name
        assert cas._make_donor_id(cas._donor_key(name)) == JH_2_031_DONOR, name


def test_donor_key_keeps_other_parentheticals_and_non_jhu_suffixes():
    # Not a sample/host qualifier: must not be stripped.
    assert cas._donor_key("Human Schwann cells (HSC; ScienCell, CA)") == \
        "Human Schwann cells (HSC; ScienCell, CA)"
    # Other hyphen-letter endings are not JHU tumor suffixes.
    assert cas._donor_key("Res259 MTAP-KO") == "Res259 MTAP-KO"
    assert cas._donor_key("ST88-14") == "ST88-14"


def test_jhu_tumor_letter_suffix_is_same_patient():
    # The letter marks a different tumor from the same patient.
    for name in ["JH-2-009-d", "JH-2-009", "JH-2-009 (PDX)", "jh-2-009-D"]:
        assert cas._donor_key(name).upper() == "JH-2-009", name
    assert cas._donor_key("JH-2-242-a (PDX, nude)") == "JH-2-242"
    assert cas._donor_key("JH-2-055-b (PDX)") == "JH-2-055"


def _cell_line(name, **extra):
    return {"basicInfo": {"cellLineName": name, "species": "Human", **extra}}


def _pdm(name, model_type="Xenograft", **extra):
    return {"basicInfo": {"resourceName": name, "modelType": model_type,
                          "species": "Human", **extra}}


def test_cell_lines_and_pdms_from_one_patient_share_a_donor():
    rows = [
        cas._build_cell_line(_cell_line("JH-2-031 (MPNST)")),
        cas._build_cell_line(_cell_line("JH-2-031 (PN)")),
        cas._build_patient_derived_model(_pdm("JH-2-031")),
        cas._build_patient_derived_model(_pdm("JH-2-031", model_type="PDX (Patient-Derived Xenograft)")),
    ]
    assert {r["donorId"] for r in rows} == {JH_2_031_DONOR}


def test_explicit_patient_id_and_donor_id_override_name():
    by_patient = cas._build_cell_line(_cell_line("Some Line", patientId="JH-2-009"))
    assert by_patient["donorId"] == cas._make_donor_id("JH-2-009")

    existing = "11111111-2222-5333-8444-555555555555"
    by_donor = cas._build_patient_derived_model(_pdm("Some PDX", donorId=existing))
    assert by_donor["donorId"] == existing


def test_no_species_means_no_donor():
    row = cas._build_cell_line({"basicInfo": {"cellLineName": "JH-2-031 (PN)"}})
    assert row["donorId"] == ""


def test_species_common_name_is_mapped_to_scientific_name():
    assert cas._build_cell_line(_cell_line("JH-2-379-b"))["_species"] == "Homo sapiens"
    assert cas._build_patient_derived_model(_pdm("JH-2-242-a"))["_species"] == "Homo sapiens"
