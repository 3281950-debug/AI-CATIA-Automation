"""Tests for stateful MockCatiaBackend, PartBuilder, AssemblyBuilder, and BatchProcessor."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from catia_automation.com_backend import MockCatiaBackend
from catia_automation.modeling import (
    AssemblyBuilder,
    BatchProcessor,
    PartBuilder,
    plan_workflow,
    run_workflow,
)
from catia_automation.schemas import AssemblySpec, BatchExportSpec, ExportNamingPolicy, PartSpec

pytestmark = pytest.mark.offline


def test_mock_part_builder_perturbation_restore_and_ownership(
    tmp_path: Path, sample_part_spec: PartSpec
) -> None:
    user_doc = r"C:\user_session\existing_assembly.CATProduct"
    backend = MockCatiaBackend(preexisting_documents=[user_doc])
    res = PartBuilder(backend).build(sample_part_spec, tmp_path / "part_out")

    assert res.status == "SUCCESS"
    assert res.exit_code == 0
    assert res.backend == "mock_com"
    assert res.verification["simulated"] is True
    assert res.verification["volume_within_tolerance"] is True
    # Pre-existing user document must remain untouched and NOT closed!
    assert res.verification["session_documents_before"] == 1
    assert res.verification["session_documents_after"] == 1
    assert user_doc not in res.verification["owned_documents_closed"]
    assert len(res.verification["owned_documents_closed"]) == 1
    # Parameter perturbation verified and baseline restored
    assert res.verification["parameters_restored"] == {"plate_w": 100.0, "plate_t": 12.0}
    perts = res.metrics["backend_perturbations"]
    assert len(perts) == 2
    assert all(p["delta_volume_mm3"] > 0 for p in perts)


def test_mock_assembly_builder_constraints_and_clashes(
    tmp_path: Path, sample_assembly_spec: AssemblySpec
) -> None:
    backend = MockCatiaBackend()
    res = AssemblyBuilder(backend).build(sample_assembly_spec, tmp_path / "assy_out")

    assert res.status == "SUCCESS"
    assert res.exit_code == 0
    assert res.verification["all_constraints_solved"] is True
    assert res.verification["zero_penetrations"] is True
    assert res.verification["temporary_clash_removed"] is True
    assert res.verification["session_documents_after"] == 0


def test_mock_batch_processor_sha256_manifest_and_rename_policy(tmp_path: Path) -> None:
    spec = BatchExportSpec(
        name="rename_job",
        source_files=["dir1/bracket.CATPart", "dir2/bracket.CATPart"],
        formats=["STEP", "STL"],
        naming=ExportNamingPolicy(collision_policy="rename"),
        generate_sha256_manifest=True,
    )
    user_open = "dir1/bracket.CATPart"
    backend = MockCatiaBackend(preexisting_documents=[user_open])
    res = BatchProcessor(backend).execute(spec, tmp_path / "batch_out")

    assert res.status == "SUCCESS"
    assert res.metrics["exported_file_count"] == 4
    assert res.verification["sha256_manifest_generated"] is True
    # Pre-existing open document remains open
    assert res.verification["session_documents_before"] == 1
    assert res.verification["session_documents_after"] == 1

    manifest_files = [Path(a) for a in res.artifacts if a.endswith("_sha256_manifest.json")]
    assert len(manifest_files) == 1
    manifest = json.loads(manifest_files[0].read_text(encoding="utf-8"))
    assert manifest["export_count"] == 4
    assert all(len(e["sha256"]) == 64 for e in manifest["exports"])


def test_plan_workflow_and_dry_run(tmp_path: Path, sample_part_spec: PartSpec) -> None:
    res = plan_workflow(sample_part_spec, tmp_path / "plan_out")
    assert res.status == "DRY_RUN"
    assert res.exit_code == 0
    assert any(a.endswith(".vbs") for a in res.artifacts)
    assert any(a.endswith("_plan.json") for a in res.artifacts)

    dry_res = run_workflow(sample_part_spec, tmp_path / "dry_out", dry_run=True)
    assert dry_res.status == "DRY_RUN"
    assert dry_res.exit_code == 0
