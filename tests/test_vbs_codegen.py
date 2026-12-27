"""Tests verifying CATIA V5 R20 VBScript code generation patterns."""

from __future__ import annotations

from pathlib import Path

import pytest

from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    PartSpec,
    load_spec,
)
from catia_automation.vbs_codegen import (
    generate_assembly_macro,
    generate_batch_export_macro,
    generate_part_macro,
)

pytestmark = pytest.mark.offline


def test_part_macro_embeds_r20_verified_patterns(sample_part_spec: PartSpec) -> None:
    macro = generate_part_macro(sample_part_spec, "outputs/test_plate.CATPart")
    assert "Function Run(app)" in macro
    assert "End Function" in macro
    # Shared closed sketch endpoints
    assert ".StartPoint = pt_0_0" in macro
    assert ".EndPoint = pt_0_0" in macro
    # SPAWorkbench m^3 -> mm^3 conversion
    assert 'doc.GetWorkbench("SPAWorkbench")' in macro
    assert "* 1000000000.0" in macro
    # Named parameter creation + formula + perturbation restore
    assert 'params.CreateDimension("plate_w", "LENGTH", 100)' in macro
    assert 'rels.CreateFormula' in macro
    assert "orig_plate_w = p_plate_w.Value" in macro
    assert "p_plate_w.Value = orig_plate_w" in macro
    # Native save
    assert 'doc.SaveAs "outputs/test_plate.CATPart"' in macro


def test_shaft_macro_assigns_revolute_axis_without_set(examples_dir: Path) -> None:
    spec = load_spec(examples_dir / "03_flanged_shaft_hub.yaml")
    assert isinstance(spec, PartSpec)
    macro = generate_part_macro(spec, "outputs/flanged_shaft_hub.CATPart")
    assert "hsf.AddNewLinePtDir" in macro
    # CRITICAL CATIA V5 R20 verified rule: RevoluteAxis MUST be assigned WITHOUT Set
    assert "feat_0.RevoluteAxis = part.CreateReferenceFromObject(axis3D_0)" in macro
    assert "Set feat_0.RevoluteAxis" not in macro


def test_assembly_macro_embeds_clashes_cleanup(sample_assembly_spec: AssemblySpec) -> None:
    macro = generate_assembly_macro(sample_assembly_spec, "outputs/test_assy.CATProduct")
    assert "Function Run(app)" in macro
    assert 'rootProd.Connections("CATIAConstraints")' in macro
    assert "clashObj.ComputationType = 0" in macro
    assert "clashObj.InterferenceType = 0" in macro
    assert "clashes.Remove clashObj.Name" in macro
    assert 'doc.SaveAs "outputs/test_assy.CATProduct"' in macro


def test_batch_export_macro_pdf_printer_restore_and_ownership(examples_dir: Path) -> None:
    spec = load_spec(examples_dir / "05_batch_export_job.yaml")
    assert isinstance(spec, BatchExportSpec)
    macro = generate_batch_export_macro(spec, spec.source_files, "out_exports")
    assert "Function Run(app)" in macro
    assert 'doc.ExportData' in macro
    assert '"stp"' in macro
    assert '"stl"' in macro
    # PDF PrintToFile with ActivePrinter restore
    assert "origPrinter = app.ActivePrinter" in macro
    assert 'app.ActivePrinter = "Microsoft Print to PDF"' in macro
    assert "app.ActivePrinter = origPrinter" in macro
    # Ownership isolation: only close documents not previously open
    assert "If Not wasOpen Then" in macro
    assert "doc.Close" in macro
