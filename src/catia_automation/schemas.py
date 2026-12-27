"""Declarative Pydantic v2 schemas for CATIA V5 parts, assemblies, batch exports, and reports."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

UnitSystem = Literal["mm"]
DatumPlaneName = Literal["XY", "YZ", "ZX"]
ParameterUnit = Literal["mm", "deg", "kg/m3", "count"]
ExportFormat = Literal["STEP", "IGES", "STL", "PDF", "PNG"]
CollisionPolicy = Literal["fail", "overwrite", "rename"]
ConstraintType = Literal["Fix", "Coincidence", "Contact", "Offset", "Angle"]
HoleType = Literal["simple", "counterbored", "countersunk", "bolt_circle"]
DoctorStatus = Literal["AVAILABLE", "DEGRADED", "BLOCKED", "OFFLINE_ONLY"]
ExecutionStatus = Literal["SUCCESS", "DRY_RUN", "BLOCKED", "FAILED"]

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StrictModel(BaseModel):
    """Base model disallowing unexpected fields for strict declarative specs."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Point2D(StrictModel):
    """2D Cartesian coordinate in mm on a sketch plane."""

    x: float
    y: float


class Axis3D(StrictModel):
    """Explicit 3D line axis used for revolved Shaft features in CATIA V5."""

    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    direction: tuple[float, float, float] = (1.0, 0.0, 0.0)

    @field_validator("direction")
    @classmethod
    def _non_zero_direction(
        cls, value: tuple[float, float, float]
    ) -> tuple[float, float, float]:
        norm = math.sqrt(value[0] ** 2 + value[1] ** 2 + value[2] ** 2)
        if norm < 1e-9:
            raise ValueError("Axis3D direction vector must have non-zero length.")
        return value


class ParameterSpec(StrictModel):
    """Named parametric driver with bounds and perturbation verification delta."""

    name: str
    value: float
    unit: ParameterUnit = "mm"
    min_value: float | None = None
    max_value: float | None = None
    perturbation_delta: float | None = None
    description: str = ""

    @field_validator("name")
    @classmethod
    def _valid_identifier(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(
                f"Parameter name '{value}' must be a valid identifier (^[A-Za-z_][A-Za-z0-9_]*$)."
            )
        return value

    @model_validator(mode="after")
    def _validate_bounds(self) -> ParameterSpec:
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError(
                f"Parameter '{self.name}': min_value ({self.min_value}) exceeds max_value ({self.max_value})."
            )
        if self.min_value is not None and self.value < self.min_value:
            raise ValueError(
                f"Parameter '{self.name}': value ({self.value}) is below min_value ({self.min_value})."
            )
        if self.max_value is not None and self.value > self.max_value:
            raise ValueError(
                f"Parameter '{self.name}': value ({self.value}) exceeds max_value ({self.max_value})."
            )
        if self.perturbation_delta is not None:
            if abs(self.perturbation_delta) < 1e-9:
                raise ValueError(
                    f"Parameter '{self.name}': perturbation_delta must be non-zero when provided."
                )
            perturbed = self.value + self.perturbation_delta
            if self.min_value is not None and perturbed < self.min_value:
                raise ValueError(
                    f"Parameter '{self.name}': perturbed value ({perturbed}) falls below min_value ({self.min_value})."
                )
            if self.max_value is not None and perturbed > self.max_value:
                raise ValueError(
                    f"Parameter '{self.name}': perturbed value ({perturbed}) exceeds max_value ({self.max_value})."
                )
        return self


class MaterialSpec(StrictModel):
    """Isotropic engineering material properties for analytical mass estimation."""

    name: str = "Steel_AISI_1020"
    density_kg_m3: float = Field(default=7850.0, gt=0.0)


class DatumPlaneSpec(StrictModel):
    """Named offset datum plane referenced by sketches or features."""

    name: str
    base_plane: DatumPlaneName = "XY"
    offset_mm: float = 0.0

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Datum plane name must not be empty.")
        return value


class _BaseSketch(StrictModel):
    name: str
    plane: DatumPlaneName = "XY"
    offset_mm: float = 0.0
    param_refs: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(f"Sketch name '{value}' must be a valid identifier.")
        return value


class RectangleSketch(_BaseSketch):
    """Closed axis-aligned rectangular sketch."""

    kind: Literal["rectangle"] = "rectangle"
    width: float = Field(gt=0.0)
    height: float = Field(gt=0.0)
    center: Point2D = Field(default_factory=lambda: Point2D(x=0.0, y=0.0))


class CircleSketch(_BaseSketch):
    """Closed circular sketch."""

    kind: Literal["circle"] = "circle"
    diameter: float = Field(gt=0.0)
    center: Point2D = Field(default_factory=lambda: Point2D(x=0.0, y=0.0))


class LProfileSketch(_BaseSketch):
    """Closed L-shaped structural profile sketch."""

    kind: Literal["l_profile"] = "l_profile"
    leg_x: float = Field(gt=0.0)
    leg_y: float = Field(gt=0.0)
    thickness_x: float = Field(gt=0.0)
    thickness_y: float = Field(gt=0.0)
    origin: Point2D = Field(default_factory=lambda: Point2D(x=0.0, y=0.0))

    @model_validator(mode="after")
    def _validate_legs(self) -> LProfileSketch:
        if self.thickness_x >= self.leg_x:
            raise ValueError(
                f"L-profile '{self.name}': thickness_x ({self.thickness_x}) must be < leg_x ({self.leg_x})."
            )
        if self.thickness_y >= self.leg_y:
            raise ValueError(
                f"L-profile '{self.name}': thickness_y ({self.thickness_y}) must be < leg_y ({self.leg_y})."
            )
        return self


class PolygonSketch(_BaseSketch):
    """Closed polygonal profile defined by ordered 2D vertices."""

    kind: Literal["polygon"] = "polygon"
    points: list[Point2D]
    closed: bool = True

    @model_validator(mode="after")
    def _validate_polygon(self) -> PolygonSketch:
        if not self.closed:
            raise ValueError(
                f"Polygon sketch '{self.name}' must be closed (closed=True) for solid features."
            )
        if len(self.points) < 3:
            raise ValueError(
                f"Polygon sketch '{self.name}' requires at least 3 vertices, got {len(self.points)}."
            )
        return self


class SlotSketch(_BaseSketch):
    """Closed stadium/oblong slot sketch."""

    kind: Literal["slot"] = "slot"
    length: float = Field(gt=0.0)
    width: float = Field(gt=0.0)
    center: Point2D = Field(default_factory=lambda: Point2D(x=0.0, y=0.0))
    angle_deg: float = 0.0

    @model_validator(mode="after")
    def _validate_slot(self) -> SlotSketch:
        if self.length <= self.width:
            raise ValueError(
                f"Slot sketch '{self.name}': length ({self.length}) must exceed width ({self.width})."
            )
        return self


SketchSpec = Annotated[
    RectangleSketch | CircleSketch | LProfileSketch | PolygonSketch | SlotSketch,
    Field(discriminator="kind"),
]


class _BaseFeature(StrictModel):
    name: str
    param_refs: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(f"Feature name '{value}' must be a valid identifier.")
        return value


class PadFeature(_BaseFeature):
    """Prismatic solid extrusion (CATIA ShapeFactory.AddNewPad)."""

    kind: Literal["pad"] = "pad"
    sketch: str
    length: float = Field(gt=0.0)
    mirrored_extent: bool = False
    reverse_direction: bool = False


class PocketFeature(_BaseFeature):
    """Prismatic material removal (CATIA ShapeFactory.AddNewPocket)."""

    kind: Literal["pocket"] = "pocket"
    sketch: str
    depth: float = Field(gt=0.0)
    through_all: bool = False


class HoleFeature(_BaseFeature):
    """Drilled hole or circular bolt-hole pattern."""

    kind: Literal["hole"] = "hole"
    hole_type: HoleType = "simple"
    diameter: float = Field(gt=0.0)
    depth: float = Field(gt=0.0)
    through_all: bool = False
    plane: DatumPlaneName = "XY"
    centers: list[Point2D] = Field(default_factory=list)
    bolt_circle_diameter: float | None = Field(default=None, gt=0.0)
    bolt_count: int | None = Field(default=None, ge=2)
    start_angle_deg: float = 0.0
    counterbore_diameter: float | None = Field(default=None, gt=0.0)
    counterbore_depth: float | None = Field(default=None, gt=0.0)
    countersink_diameter: float | None = Field(default=None, gt=0.0)
    countersink_angle_deg: float = Field(default=90.0, gt=0.0, lt=180.0)

    @model_validator(mode="after")
    def _validate_hole(self) -> HoleFeature:
        if self.hole_type == "bolt_circle":
            if self.bolt_circle_diameter is None or self.bolt_count is None:
                raise ValueError(
                    f"Hole '{self.name}' with hole_type='bolt_circle' requires bolt_circle_diameter and bolt_count."
                )
        else:
            if not self.centers:
                raise ValueError(
                    f"Hole '{self.name}' with hole_type='{self.hole_type}' requires at least one center point."
                )

        if self.hole_type == "counterbored":
            if self.counterbore_diameter is None or self.counterbore_depth is None:
                raise ValueError(
                    f"Counterbored hole '{self.name}' requires counterbore_diameter and counterbore_depth."
                )
            if self.counterbore_diameter <= self.diameter:
                raise ValueError(
                    f"Counterbored hole '{self.name}': counterbore_diameter ({self.counterbore_diameter}) must exceed diameter ({self.diameter})."
                )
            if not self.through_all and self.counterbore_depth >= self.depth:
                raise ValueError(
                    f"Counterbored hole '{self.name}': counterbore_depth ({self.counterbore_depth}) must be < depth ({self.depth})."
                )

        if self.hole_type == "countersunk":
            if self.countersink_diameter is None:
                raise ValueError(
                    f"Countersunk hole '{self.name}' requires countersink_diameter."
                )
            if self.countersink_diameter <= self.diameter:
                raise ValueError(
                    f"Countersunk hole '{self.name}': countersink_diameter ({self.countersink_diameter}) must exceed diameter ({self.diameter})."
                )
        return self


class EdgeFilletFeature(_BaseFeature):
    """Constant-radius edge fillet (CATIA ShapeFactory.AddNewSolidEdgeFilletWithConstantRadius)."""

    kind: Literal["edge_fillet"] = "edge_fillet"
    radius: float = Field(gt=0.0)
    edge_selector: str = "outer_vertical_edges"
    target_feature: str | None = None


class ChamferFeature(_BaseFeature):
    """Edge chamfer (CATIA ShapeFactory.AddNewChamfer)."""

    kind: Literal["chamfer"] = "chamfer"
    length1: float = Field(gt=0.0)
    angle_deg: float = Field(default=45.0, gt=0.0, lt=90.0)
    edge_selector: str = "top_edges"
    target_feature: str | None = None


class ShaftFeature(_BaseFeature):
    """Revolved solid feature with explicit 3D revolution axis (CATIA V5 R20 verified pattern)."""

    kind: Literal["shaft"] = "shaft"
    sketch: str
    axis: Axis3D = Field(default_factory=Axis3D)
    first_angle_deg: float = Field(default=360.0, gt=0.0, le=360.0)
    second_angle_deg: float = Field(default=0.0, ge=0.0, lt=360.0)

    @model_validator(mode="after")
    def _validate_angles(self) -> ShaftFeature:
        total = self.first_angle_deg + self.second_angle_deg
        if total <= 0.0 or total > 360.0 + 1e-6:
            raise ValueError(
                f"Shaft '{self.name}': total sweep angle ({total} deg) must be in (0, 360]."
            )
        return self


FeatureSpec = Annotated[
    PadFeature
    | PocketFeature
    | HoleFeature
    | EdgeFilletFeature
    | ChamferFeature
    | ShaftFeature,
    Field(discriminator="kind"),
]


class PartSpec(StrictModel):
    """Declarative specification of a parametric CATIA V5 CATPart."""

    spec_type: Literal["part"] = "part"
    schema_version: str = "1.0"
    name: str
    description: str = ""
    units: UnitSystem = "mm"
    material: MaterialSpec = Field(default_factory=MaterialSpec)
    parameters: list[ParameterSpec] = Field(default_factory=list)
    datum_planes: list[DatumPlaneSpec] = Field(default_factory=list)
    sketches: list[SketchSpec] = Field(default_factory=list)
    features: list[FeatureSpec] = Field(default_factory=list)
    expected_volume_mm3: float | None = Field(default=None, gt=0.0)
    volume_tolerance_pct: float = Field(default=5.0, gt=0.0, le=100.0)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(f"Part name '{value}' must be a valid identifier.")
        return value

    @model_validator(mode="after")
    def _validate_cross_refs(self) -> PartSpec:
        param_names = [p.name for p in self.parameters]
        if len(param_names) != len(set(param_names)):
            raise ValueError("Duplicate parameter names found in PartSpec.")
        param_set = set(param_names)

        sketch_names = [s.name for s in self.sketches]
        if len(sketch_names) != len(set(sketch_names)):
            raise ValueError("Duplicate sketch names found in PartSpec.")
        sketch_set = set(sketch_names)

        feature_names = [f.name for f in self.features]
        if len(feature_names) != len(set(feature_names)):
            raise ValueError("Duplicate feature names found in PartSpec.")
        feature_set = set(feature_names)

        for sketch in self.sketches:
            for field_name, param_name in sketch.param_refs.items():
                if param_name not in param_set:
                    raise ValueError(
                        f"Sketch '{sketch.name}' param_refs['{field_name}'] references unknown parameter '{param_name}'."
                    )

        for feat in self.features:
            for field_name, param_name in feat.param_refs.items():
                if param_name not in param_set:
                    raise ValueError(
                        f"Feature '{feat.name}' param_refs['{field_name}'] references unknown parameter '{param_name}'."
                    )
            if isinstance(feat, (PadFeature, PocketFeature, ShaftFeature)) and feat.sketch not in sketch_set:
                raise ValueError(
                    f"Feature '{feat.name}' references undefined sketch '{feat.sketch}'."
                )
            if isinstance(feat, (EdgeFilletFeature, ChamferFeature)) and feat.target_feature is not None and feat.target_feature not in feature_set:
                raise ValueError(
                    f"Feature '{feat.name}' references undefined target_feature '{feat.target_feature}'."
                )

        if not self.features:
            raise ValueError("PartSpec must define at least one solid feature.")
        return self


class Transform3D(StrictModel):
    """Rigid 3D placement transform in millimeters and Euler XYZ degrees."""

    translation_mm: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)


class BoundingBox3D(StrictModel):
    """Axis-aligned local bounding box of a component in mm for offline clash checks."""

    min_mm: tuple[float, float, float]
    max_mm: tuple[float, float, float]

    @model_validator(mode="after")
    def _validate_extents(self) -> BoundingBox3D:
        for axis, (lo, hi) in zip(
            ("X", "Y", "Z"), zip(self.min_mm, self.max_mm, strict=True), strict=True
        ):
            if lo > hi:
                raise ValueError(f"BoundingBox3D {axis} min ({lo}) must be <= max ({hi}).")
        return self


class ComponentInstanceSpec(StrictModel):
    """Single CATPart instance placed inside a CATProduct assembly."""

    instance_name: str
    part_number: str
    part_file: str
    transform: Transform3D = Field(default_factory=Transform3D)
    fixed_position_static: bool = False
    bounding_box: BoundingBox3D | None = None

    @field_validator("instance_name")
    @classmethod
    def _valid_instance_name(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(f"Component instance_name '{value}' must be a valid identifier.")
        return value


class ConstraintSpec(StrictModel):
    """Assembly mating constraint between CATProduct component instances."""

    name: str
    constraint_type: ConstraintType
    component_a: str
    geometry_a: str = "Origin"
    component_b: str | None = None
    geometry_b: str | None = None
    value: float | None = None

    @model_validator(mode="after")
    def _validate_constraint(self) -> ConstraintSpec:
        if self.constraint_type == "Fix":
            if self.component_b is not None:
                raise ValueError(
                    f"Fix constraint '{self.name}' must not specify component_b."
                )
        else:
            if not self.component_b:
                raise ValueError(
                    f"Constraint '{self.name}' of type '{self.constraint_type}' requires component_b."
                )
            if self.component_b == self.component_a:
                raise ValueError(
                    f"Constraint '{self.name}' cannot constrain component '{self.component_a}' to itself."
                )
        if self.constraint_type in ("Offset", "Angle") and self.value is None:
            raise ValueError(
                f"Constraint '{self.name}' of type '{self.constraint_type}' requires a numeric value."
            )
        return self


class InterferencePolicy(StrictModel):
    """Policy governing CATIA SPAWorkbench.Clashes and offline bounding-box interference checks."""

    enabled: bool = True
    computation_type: int = Field(default=0, ge=0, le=3)
    interference_type: int = Field(default=0, ge=0, le=2)
    allow_contact: bool = True
    max_penetration_mm: float = Field(default=0.0, ge=0.0)


class AssemblySpec(StrictModel):
    """Declarative specification of a CATIA V5 CATProduct assembly."""

    spec_type: Literal["assembly"] = "assembly"
    schema_version: str = "1.0"
    name: str
    description: str = ""
    units: UnitSystem = "mm"
    components: list[ComponentInstanceSpec] = Field(min_length=1)
    constraints: list[ConstraintSpec] = Field(default_factory=list)
    interference_policy: InterferencePolicy = Field(default_factory=InterferencePolicy)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not _IDENT_RE.match(value):
            raise ValueError(f"Assembly name '{value}' must be a valid identifier.")
        return value


class ExportNamingPolicy(StrictModel):
    """Output filename formatting and collision handling policy."""

    prefix: str = ""
    suffix: str = ""
    lowercase: bool = False
    collision_policy: CollisionPolicy = "fail"


class BatchExportSpec(StrictModel):
    """Declarative specification for batch exporting native CATIA documents."""

    spec_type: Literal["batch_export"] = "batch_export"
    schema_version: str = "1.0"
    name: str
    description: str = ""
    source_dir: str | None = None
    source_files: list[str] = Field(default_factory=list)
    file_patterns: list[str] = Field(
        default_factory=lambda: ["*.CATPart", "*.CATProduct", "*.CATDrawing"]
    )
    formats: list[ExportFormat] = Field(min_length=1)
    naming: ExportNamingPolicy = Field(default_factory=ExportNamingPolicy)
    save_native_before_export: bool = True
    generate_sha256_manifest: bool = True
    pdf_printer_name: str = "Microsoft Print to PDF"
    png_width: int = Field(default=1920, ge=320, le=7680)
    png_height: int = Field(default=1080, ge=240, le=4320)

    @field_validator("formats")
    @classmethod
    def _deduplicate_formats(cls, value: list[ExportFormat]) -> list[ExportFormat]:
        seen: list[ExportFormat] = []
        for fmt in value:
            if fmt not in seen:
                seen.append(fmt)
        return seen

    @model_validator(mode="after")
    def _validate_sources(self) -> BatchExportSpec:
        if not self.source_dir and not self.source_files:
            raise ValueError("BatchExportSpec requires either source_dir or non-empty source_files.")
        return self


AnySpec = Annotated[
    PartSpec | AssemblySpec | BatchExportSpec,
    Field(discriminator="spec_type"),
]
_ANY_SPEC_ADAPTER: TypeAdapter[PartSpec | AssemblySpec | BatchExportSpec] = TypeAdapter(AnySpec)


def load_spec(path: str | Path) -> PartSpec | AssemblySpec | BatchExportSpec:
    """Load and validate a PartSpec, AssemblySpec, or BatchExportSpec from YAML or JSON."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Spec file not found: {file_path}")
    raw_text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() == ".json":
        payload = json.loads(raw_text)
    else:
        payload = yaml.safe_load(raw_text)
    if not isinstance(payload, dict):
        raise ValueError(f"Spec file '{file_path}' must contain a mapping at the root.")
    return _ANY_SPEC_ADAPTER.validate_python(payload)


def load_spec_from_dict(payload: dict[str, Any]) -> PartSpec | AssemblySpec | BatchExportSpec:
    """Validate an in-memory dictionary into a typed CATIA automation spec."""
    return _ANY_SPEC_ADAPTER.validate_python(payload)


class DoctorReport(BaseModel):
    """Unified SYNAPSE doctor probe report schema."""

    software: Literal["catia"] = "catia"
    available: bool
    status: DoctorStatus
    version: str | None = None
    executable: str | None = None
    capabilities: list[str]
    blocking_reason: str | None = None
    platform_info: dict[str, str]
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class ValidationIssue(BaseModel):
    """Single validation diagnostic entry."""

    severity: Literal["error", "warning", "info"]
    code: str
    message: str
    location: str = ""


class ValidationReport(BaseModel):
    """Structured offline validation report."""

    valid: bool
    spec_type: str
    spec_name: str
    issues: list[ValidationIssue] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class ExecutionResult(BaseModel):
    """Unified SYNAPSE execution result contract."""

    status: ExecutionStatus
    exit_code: int
    backend: str
    spec_type: str
    spec_name: str
    artifacts: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    verification: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
