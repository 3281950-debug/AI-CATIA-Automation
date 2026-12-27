"""Tests for declarative Pydantic v2 schemas and cross-reference validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from catia_automation.schemas import (
    Axis3D,
    BatchExportSpec,
    ConstraintSpec,
    HoleFeature,
    LProfileSketch,
    PadFeature,
    ParameterSpec,
    PartSpec,
    Point2D,
    PolygonSketch,
    RectangleSketch,
    ShaftFeature,
    SlotSketch,
    load_spec,
)

pytestmark = pytest.mark.offline


def test_parameter_bounds_and_perturbation_validation() -> None:
    p = ParameterSpec(name="width", value=100.0, min_value=50.0, max_value=150.0, perturbation_delta=5.0)
    assert p.value == 100.0

    with pytest.raises(ValidationError, match="below min_value"):
        ParameterSpec(name="width", value=10.0, min_value=50.0)

    with pytest.raises(ValidationError, match="exceeds max_value"):
        ParameterSpec(name="width", value=100.0, max_value=105.0, perturbation_delta=10.0)

    with pytest.raises(ValidationError, match="non-zero"):
        ParameterSpec(name="width", value=100.0, perturbation_delta=0.0)


def test_sketch_schema_validations() -> None:
    with pytest.raises(ValidationError, match="must be closed"):
        PolygonSketch(
            name="open_poly",
            points=[Point2D(x=0, y=0), Point2D(x=10, y=0), Point2D(x=10, y=10)],
            closed=False,
        )

    with pytest.raises(ValidationError, match="thickness_x"):
        LProfileSketch(name="bad_l", leg_x=50.0, leg_y=50.0, thickness_x=50.0, thickness_y=10.0)

    with pytest.raises(ValidationError, match="exceed width"):
        SlotSketch(name="bad_slot", length=10.0, width=10.0)


def test_hole_and_shaft_schema_validations() -> None:
    with pytest.raises(ValidationError, match="bolt_circle_diameter"):
        HoleFeature(name="bad_bc", hole_type="bolt_circle", diameter=8.0, depth=10.0)

    with pytest.raises(ValidationError, match="counterbore_diameter"):
        HoleFeature(
            name="bad_cb",
            hole_type="counterbored",
            diameter=10.0,
            depth=15.0,
            counterbore_diameter=10.0,
            counterbore_depth=4.0,
            centers=[Point2D(x=0.0, y=0.0)],
        )

    with pytest.raises(ValidationError, match="non-zero length"):
        Axis3D(origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 0.0))

    with pytest.raises(ValidationError, match="total sweep angle"):
        ShaftFeature(name="bad_shaft", sketch="sk1", first_angle_deg=250.0, second_angle_deg=150.0)


def test_part_spec_cross_references() -> None:
    with pytest.raises(ValidationError, match="undefined sketch"):
        PartSpec(
            name="missing_sketch_part",
            sketches=[],
            features=[PadFeature(name="pad1", sketch="does_not_exist", length=10.0)],
        )

    with pytest.raises(ValidationError, match="unknown parameter"):
        PartSpec(
            name="missing_param_part",
            sketches=[RectangleSketch(name="sk1", width=20.0, height=20.0, param_refs={"width": "ghost"})],
            features=[PadFeature(name="pad1", sketch="sk1", length=10.0)],
        )


def test_assembly_constraint_and_batch_validations() -> None:
    with pytest.raises(ValidationError, match="must not specify component_b"):
        ConstraintSpec(name="bad_fix", constraint_type="Fix", component_a="a", component_b="b")

    with pytest.raises(ValidationError, match="requires a numeric value"):
        ConstraintSpec(name="bad_offset", constraint_type="Offset", component_a="a", component_b="b")

    with pytest.raises(ValidationError, match="source_dir or non-empty source_files"):
        BatchExportSpec(name="empty_batch", formats=["STEP"])

    dedup = BatchExportSpec(name="dedup", source_files=["a.CATPart"], formats=["STEP", "STEP", "STL"])
    assert dedup.formats == ["STEP", "STL"]


def test_load_spec_json_roundtrip(tmp_path: Path, sample_part_spec: PartSpec) -> None:
    json_file = tmp_path / "part.json"
    json_file.write_text(json.dumps(sample_part_spec.model_dump(), indent=2), encoding="utf-8")
    loaded = load_spec(json_file)
    assert isinstance(loaded, PartSpec)
    assert loaded.name == sample_part_spec.name
