"""End-to-end offline verification of all shipped engineering YAML examples."""

from __future__ import annotations

from pathlib import Path

import pytest

from catia_automation.geometry_validator import validate_spec
from catia_automation.modeling import plan_workflow, run_workflow
from catia_automation.schemas import load_spec

pytestmark = pytest.mark.offline

EXAMPLE_FILES = (
    "01_mounting_plate_4hole.yaml",
    "02_l_bracket_gusset.yaml",
    "03_flanged_shaft_hub.yaml",
    "04_bolted_flange_assembly.yaml",
    "05_batch_export_job.yaml",
)


@pytest.mark.parametrize("filename", EXAMPLE_FILES)
def test_example_validates_plans_and_runs_mock(
    tmp_path: Path, examples_dir: Path, filename: str
) -> None:
    spec_path = examples_dir / filename
    spec = load_spec(spec_path)

    report = validate_spec(spec)
    assert report.valid, f"Validation failed for {filename}: {report.issues}"
    errors = [i for i in report.issues if i.severity == "error"]
    assert not errors

    plan_res = plan_workflow(spec, tmp_path / "plan" / spec.name, base_dir=examples_dir)
    assert plan_res.status == "DRY_RUN"
    assert plan_res.exit_code == 0

    mock_res = run_workflow(
        spec,
        tmp_path / "mock" / spec.name,
        backend_mode="mock",
        base_dir=examples_dir,
    )
    assert mock_res.status == "SUCCESS"
    assert mock_res.exit_code == 0
    assert mock_res.verification["simulated"] is True
