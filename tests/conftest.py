"""Shared pytest fixtures for AI-CATIA-Automation."""

from __future__ import annotations

from pathlib import Path

import pytest

from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    BoundingBox3D,
    ComponentInstanceSpec,
    ConstraintSpec,
    EdgeFilletFeature,
    HoleFeature,
    InterferencePolicy,
    PadFeature,
    ParameterSpec,
    PartSpec,
    Point2D,
    RectangleSketch,
    Transform3D,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"


@pytest.fixture()
def examples_dir() -> Path:
    return EXAMPLES_DIR


@pytest.fixture()
def sample_part_spec() -> PartSpec:
    return PartSpec(
        name="test_plate",
        parameters=[
            ParameterSpec(
                name="plate_w",
                value=100.0,
                min_value=60.0,
                max_value=200.0,
                perturbation_delta=10.0,
            ),
            ParameterSpec(
                name="plate_t",
                value=12.0,
                min_value=6.0,
                max_value=25.0,
                perturbation_delta=2.0,
            ),
        ],
        sketches=[
            RectangleSketch(
                name="sk_base",
                plane="XY",
                width=100.0,
                height=80.0,
                param_refs={"width": "plate_w"},
            )
        ],
        features=[
            PadFeature(
                name="pad_main",
                sketch="sk_base",
                length=12.0,
                param_refs={"length": "plate_t"},
            ),
            HoleFeature(
                name="hole_center",
                hole_type="simple",
                diameter=10.0,
                depth=12.0,
                through_all=True,
                centers=[Point2D(x=0.0, y=0.0)],
            ),
            EdgeFilletFeature(
                name="fillet_outer",
                radius=4.0,
                edge_selector="outer_vertical_edges",
                target_feature="pad_main",
            ),
        ],
    )


@pytest.fixture()
def sample_assembly_spec() -> AssemblySpec:
    return AssemblySpec(
        name="test_assy",
        components=[
            ComponentInstanceSpec(
                instance_name="base_plate",
                part_number="PN-001",
                part_file="base_plate.CATPart",
                transform=Transform3D(translation_mm=(0.0, 0.0, 0.0)),
                bounding_box=BoundingBox3D(min_mm=(-50.0, -40.0, 0.0), max_mm=(50.0, 40.0, 12.0)),
            ),
            ComponentInstanceSpec(
                instance_name="top_flange",
                part_number="PN-002",
                part_file="top_flange.CATPart",
                transform=Transform3D(translation_mm=(0.0, 0.0, 12.0)),
                bounding_box=BoundingBox3D(min_mm=(-30.0, -30.0, 0.0), max_mm=(30.0, 30.0, 20.0)),
            ),
        ],
        constraints=[
            ConstraintSpec(name="fix_base", constraint_type="Fix", component_a="base_plate"),
            ConstraintSpec(
                name="mate_contact",
                constraint_type="Contact",
                component_a="base_plate",
                geometry_a="TopFace",
                component_b="top_flange",
                geometry_b="BottomFace",
            ),
        ],
        interference_policy=InterferencePolicy(enabled=True, allow_contact=True),
    )


@pytest.fixture()
def sample_batch_spec() -> BatchExportSpec:
    return BatchExportSpec(
        name="test_batch",
        source_files=["part_a.CATPart", "part_b.CATPart"],
        formats=["STEP", "STL"],
    )
