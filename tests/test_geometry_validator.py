"""Tests for offline analytical geometry validation, Pappus volumes, and assembly clash detection."""

from __future__ import annotations

import math

import pytest

from catia_automation.geometry_validator import (
    validate_assembly,
    validate_batch_export,
    validate_part,
)
from catia_automation.schemas import (
    AssemblySpec,
    Axis3D,
    BatchExportSpec,
    BoundingBox3D,
    ComponentInstanceSpec,
    ConstraintSpec,
    EdgeFilletFeature,
    ExportNamingPolicy,
    HoleFeature,
    InterferencePolicy,
    PadFeature,
    PartSpec,
    PocketFeature,
    Point2D,
    PolygonSketch,
    RectangleSketch,
    ShaftFeature,
    SlotSketch,
    Transform3D,
)

pytestmark = pytest.mark.offline


def test_self_intersecting_polygon_rejected() -> None:
    # Bowtie / hourglass self-intersecting quadrilateral
    spec = PartSpec(
        name="bowtie_part",
        sketches=[
            PolygonSketch(
                name="sk_bowtie",
                points=[
                    Point2D(x=0.0, y=0.0),
                    Point2D(x=20.0, y=20.0),
                    Point2D(x=20.0, y=0.0),
                    Point2D(x=0.0, y=20.0),
                ],
            )
        ],
        features=[PadFeature(name="pad_bowtie", sketch="sk_bowtie", length=10.0)],
    )
    report = validate_part(spec)
    assert not report.valid
    codes = {i.code for i in report.issues}
    assert "SKETCH_SELF_INTERSECTION" in codes


def test_zero_length_polygon_segment_rejected() -> None:
    spec = PartSpec(
        name="dup_vertex_part",
        sketches=[
            PolygonSketch(
                name="sk_dup",
                points=[
                    Point2D(x=0.0, y=0.0),
                    Point2D(x=0.0, y=0.0),
                    Point2D(x=20.0, y=0.0),
                    Point2D(x=10.0, y=15.0),
                ],
            )
        ],
        features=[PadFeature(name="pad_dup", sketch="sk_dup", length=10.0)],
    )
    report = validate_part(spec)
    assert not report.valid
    assert any(i.code == "SKETCH_ZERO_LENGTH_SEGMENT" for i in report.issues)


def test_excessive_fillet_radius_rejected() -> None:
    spec = PartSpec(
        name="bad_fillet",
        sketches=[RectangleSketch(name="sk1", width=40.0, height=30.0)],
        features=[
            PadFeature(name="pad1", sketch="sk1", length=10.0),
            EdgeFilletFeature(name="f1", radius=5.5),  # >= 0.5 * 10.0 thickness limit
        ],
    )
    report = validate_part(spec)
    assert not report.valid
    assert any(i.code == "FILLET_RADIUS_EXCEEDS_EDGE_LIMIT" for i in report.issues)


def test_hole_out_of_bounds_and_overlap_rejected() -> None:
    spec = PartSpec(
        name="bad_holes",
        sketches=[RectangleSketch(name="sk1", width=40.0, height=40.0)],
        features=[
            PadFeature(name="pad1", sketch="sk1", length=10.0),
            HoleFeature(
                name="h_out",
                diameter=10.0,
                depth=10.0,
                through_all=True,
                centers=[Point2D(x=18.0, y=0.0)],  # 18 + 5 = 23 > 20
            ),
            HoleFeature(
                name="h_overlap",
                diameter=10.0,
                depth=10.0,
                through_all=True,
                centers=[Point2D(x=0.0, y=0.0), Point2D(x=6.0, y=0.0)],  # 6 < 5+5
            ),
        ],
    )
    report = validate_part(spec)
    assert not report.valid
    codes = {i.code for i in report.issues}
    assert "HOLE_OUTSIDE_SOLID_BOUNDS" in codes
    assert "HOLE_OVERLAP" in codes


def test_shaft_pappus_volume_exact_and_axis_crossing_rejected() -> None:
    # Hollow cylinder: R_in=10, R_out=25, H=40 => V = pi * (25^2 - 10^2) * 40
    good = PartSpec(
        name="hollow_sleeve",
        sketches=[
            PolygonSketch(
                name="sk_meridian",
                plane="ZX",
                points=[
                    Point2D(x=0.0, y=10.0),
                    Point2D(x=0.0, y=25.0),
                    Point2D(x=40.0, y=25.0),
                    Point2D(x=40.0, y=10.0),
                ],
            )
        ],
        features=[
            ShaftFeature(
                name="shaft_sleeve",
                sketch="sk_meridian",
                axis=Axis3D(origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0)),
            )
        ],
    )
    good_report = validate_part(good)
    assert good_report.valid
    expected_v = math.pi * (25.0**2 - 10.0**2) * 40.0
    assert abs(good_report.metrics["estimated_volume_mm3"] - expected_v) < 1e-2

    # Profile crossing the Z revolution axis (X from -5 to +15)
    crossing = PartSpec(
        name="crossing_shaft",
        sketches=[
            PolygonSketch(
                name="sk_cross",
                plane="ZX",
                points=[
                    Point2D(x=0.0, y=-5.0),
                    Point2D(x=0.0, y=15.0),
                    Point2D(x=20.0, y=15.0),
                    Point2D(x=20.0, y=-5.0),
                ],
            )
        ],
        features=[
            ShaftFeature(
                name="shaft_cross",
                sketch="sk_cross",
                axis=Axis3D(origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0)),
            )
        ],
    )
    bad_report = validate_part(crossing)
    assert not bad_report.valid
    assert any(i.code == "SHAFT_PROFILE_CROSSES_AXIS" for i in bad_report.issues)


def test_slot_pocket_and_countersunk_hole_volume() -> None:
    spec = PartSpec(
        name="slotted_block",
        sketches=[
            RectangleSketch(name="sk_block", width=100.0, height=60.0),
            SlotSketch(name="sk_slot", length=30.0, width=10.0, center=Point2D(x=-20.0, y=0.0)),
        ],
        features=[
            PadFeature(name="pad_block", sketch="sk_block", length=20.0),
            PocketFeature(name="pocket_slot", sketch="sk_slot", depth=5.0),
            HoleFeature(
                name="hole_csink",
                hole_type="countersunk",
                diameter=6.0,
                depth=20.0,
                through_all=True,
                countersink_diameter=12.0,
                countersink_angle_deg=90.0,
                centers=[Point2D(x=25.0, y=0.0)],
            ),
        ],
    )
    report = validate_part(spec)
    assert report.valid
    assert report.metrics["estimated_volume_mm3"] < 100.0 * 60.0 * 20.0


def test_assembly_missing_fix_and_interference_detection() -> None:
    bad_assy = AssemblySpec(
        name="clashing_assy",
        components=[
            ComponentInstanceSpec(
                instance_name="part_a",
                part_number="A",
                part_file="a.CATPart",
                bounding_box=BoundingBox3D(min_mm=(0.0, 0.0, 0.0), max_mm=(20.0, 20.0, 20.0)),
            ),
            ComponentInstanceSpec(
                instance_name="part_b",
                part_number="B",
                part_file="b.CATPart",
                transform=Transform3D(translation_mm=(15.0, 0.0, 0.0)),  # 5 mm penetration!
                bounding_box=BoundingBox3D(min_mm=(0.0, 0.0, 0.0), max_mm=(20.0, 20.0, 20.0)),
            ),
        ],
        constraints=[
            ConstraintSpec(
                name="bad_ref",
                constraint_type="Contact",
                component_a="part_a",
                component_b="nonexistent_part",
            )
        ],
        interference_policy=InterferencePolicy(enabled=True, max_penetration_mm=0.0),
    )
    report = validate_assembly(bad_assy)
    assert not report.valid
    codes = {i.code for i in report.issues}
    assert "MISSING_FIX_DATUM" in codes
    assert "DANGLING_COMPONENT_REF" in codes
    assert "ASSEMBLY_INTERFERENCE_DETECTED" in codes


def test_batch_export_collision_detection() -> None:
    spec = BatchExportSpec(
        name="colliding_batch",
        source_files=["dir1/plate.CATPart", "dir2/plate.CATPart"],
        formats=["STEP"],
        naming=ExportNamingPolicy(collision_policy="fail"),
    )
    report = validate_batch_export(spec)
    assert not report.valid
    assert any(i.code == "EXPORT_FILENAME_COLLISION" for i in report.issues)
