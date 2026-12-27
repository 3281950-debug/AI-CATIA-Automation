"""Offline analytical and numerical geometric validity engine for CATIA V5 specs."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from catia_automation.schemas import (
    AssemblySpec,
    Axis3D,
    BatchExportSpec,
    BoundingBox3D,
    ChamferFeature,
    CircleSketch,
    DatumPlaneName,
    EdgeFilletFeature,
    HoleFeature,
    LProfileSketch,
    PadFeature,
    PartSpec,
    PocketFeature,
    PolygonSketch,
    RectangleSketch,
    ShaftFeature,
    SketchSpec,
    SlotSketch,
    Transform3D,
    ValidationIssue,
    ValidationReport,
)

EPS = 1e-6


@dataclass(frozen=True)
class SketchGeometry:
    """Analytical 2D properties of a closed sketch profile."""

    name: str
    kind: str
    plane: DatumPlaneName
    area_mm2: float
    perimeter_mm: float
    centroid_2d: tuple[float, float]
    bbox_2d: tuple[float, float, float, float]  # xmin, ymin, xmax, ymax
    min_edge_mm: float
    vertices: list[tuple[float, float]]
    issues: list[ValidationIssue]


def _dist2d(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _cross2d(
    o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _on_segment(
    p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]
) -> bool:
    return (
        min(p[0], r[0]) - EPS <= q[0] <= max(p[0], r[0]) + EPS
        and min(p[1], r[1]) - EPS <= q[1] <= max(p[1], r[1]) + EPS
    )


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    p4: tuple[float, float],
) -> bool:
    d1 = _cross2d(p3, p4, p1)
    d2 = _cross2d(p3, p4, p2)
    d3 = _cross2d(p1, p2, p3)
    d4 = _cross2d(p1, p2, p4)

    if ((d1 > EPS and d2 < -EPS) or (d1 < -EPS and d2 > EPS)) and (
        (d3 > EPS and d4 < -EPS) or (d3 < -EPS and d4 > EPS)
    ):
        return True
    if abs(d1) <= EPS and _on_segment(p3, p1, p4):
        return True
    if abs(d2) <= EPS and _on_segment(p3, p2, p4):
        return True
    if abs(d3) <= EPS and _on_segment(p1, p3, p2):
        return True
    return abs(d4) <= EPS and _on_segment(p1, p4, p2)


def _polygon_metrics(
    pts: list[tuple[float, float]],
) -> tuple[float, float, tuple[float, float], tuple[float, float, float, float], float]:
    """Compute unsigned area, perimeter, centroid, 2D bbox, and minimum edge length."""
    n = len(pts)
    signed_area2 = 0.0
    cx_acc = 0.0
    cy_acc = 0.0
    perimeter = 0.0
    min_edge = float("inf")
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        signed_area2 += cross
        cx_acc += (x0 + x1) * cross
        cy_acc += (y0 + y1) * cross
        seg_len = math.hypot(x1 - x0, y1 - y0)
        perimeter += seg_len
        if seg_len < min_edge:
            min_edge = seg_len
    area = 0.5 * abs(signed_area2)
    if abs(signed_area2) > EPS:
        cx = cx_acc / (3.0 * signed_area2)
        cy = cy_acc / (3.0 * signed_area2)
    else:
        cx = sum(p[0] for p in pts) / n
        cy = sum(p[1] for p in pts) / n
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return area, perimeter, (cx, cy), (min(xs), min(ys), max(xs), max(ys)), min_edge


def analyze_sketch(sketch: SketchSpec) -> SketchGeometry:
    """Analyze a declarative sketch for closure, self-intersection, area, and bounds."""
    issues: list[ValidationIssue] = []

    if isinstance(sketch, RectangleSketch):
        hw = sketch.width / 2.0
        hh = sketch.height / 2.0
        cx, cy = sketch.center.x, sketch.center.y
        verts = [
            (cx - hw, cy - hh),
            (cx + hw, cy - hh),
            (cx + hw, cy + hh),
            (cx - hw, cy + hh),
        ]
        return SketchGeometry(
            name=sketch.name,
            kind=sketch.kind,
            plane=sketch.plane,
            area_mm2=sketch.width * sketch.height,
            perimeter_mm=2.0 * (sketch.width + sketch.height),
            centroid_2d=(cx, cy),
            bbox_2d=(cx - hw, cy - hh, cx + hw, cy + hh),
            min_edge_mm=min(sketch.width, sketch.height),
            vertices=verts,
            issues=issues,
        )

    if isinstance(sketch, CircleSketch):
        r = sketch.diameter / 2.0
        cx, cy = sketch.center.x, sketch.center.y
        # 16-gon sampling for downstream vertex checks
        verts = [
            (cx + r * math.cos(2.0 * math.pi * k / 16), cy + r * math.sin(2.0 * math.pi * k / 16))
            for k in range(16)
        ]
        return SketchGeometry(
            name=sketch.name,
            kind=sketch.kind,
            plane=sketch.plane,
            area_mm2=math.pi * r * r,
            perimeter_mm=math.pi * sketch.diameter,
            centroid_2d=(cx, cy),
            bbox_2d=(cx - r, cy - r, cx + r, cy + r),
            min_edge_mm=sketch.diameter,
            vertices=verts,
            issues=issues,
        )

    if isinstance(sketch, LProfileSketch):
        ox, oy = sketch.origin.x, sketch.origin.y
        verts = [
            (ox, oy),
            (ox + sketch.leg_x, oy),
            (ox + sketch.leg_x, oy + sketch.thickness_y),
            (ox + sketch.thickness_x, oy + sketch.thickness_y),
            (ox + sketch.thickness_x, oy + sketch.leg_y),
            (ox, oy + sketch.leg_y),
        ]
        area, perimeter, centroid, bbox, min_edge = _polygon_metrics(verts)
        return SketchGeometry(
            name=sketch.name,
            kind=sketch.kind,
            plane=sketch.plane,
            area_mm2=area,
            perimeter_mm=perimeter,
            centroid_2d=centroid,
            bbox_2d=bbox,
            min_edge_mm=min_edge,
            vertices=verts,
            issues=issues,
        )

    if isinstance(sketch, SlotSketch):
        r = sketch.width / 2.0
        straight = sketch.length - sketch.width
        area = straight * sketch.width + math.pi * r * r
        perimeter = 2.0 * straight + math.pi * sketch.width
        theta = math.radians(sketch.angle_deg)
        dx = 0.5 * straight * math.cos(theta)
        dy = 0.5 * straight * math.sin(theta)
        cx, cy = sketch.center.x, sketch.center.y
        # Centers of the two semicircular ends
        c1 = (cx - dx, cy - dy)
        c2 = (cx + dx, cy + dy)
        xmin = min(c1[0], c2[0]) - r
        xmax = max(c1[0], c2[0]) + r
        ymin = min(c1[1], c2[1]) - r
        ymax = max(c1[1], c2[1]) + r
        verts = [
            (xmin, ymin),
            (xmax, ymin),
            (xmax, ymax),
            (xmin, ymax),
        ]
        return SketchGeometry(
            name=sketch.name,
            kind=sketch.kind,
            plane=sketch.plane,
            area_mm2=area,
            perimeter_mm=perimeter,
            centroid_2d=(cx, cy),
            bbox_2d=(xmin, ymin, xmax, ymax),
            min_edge_mm=min(sketch.width, straight),
            vertices=verts,
            issues=issues,
        )

    # PolygonSketch
    assert isinstance(sketch, PolygonSketch)
    raw_pts = [(p.x, p.y) for p in sketch.points]
    # Drop trailing closing vertex if explicitly duplicated to match first point
    pts = raw_pts[:-1] if len(raw_pts) > 3 and _dist2d(raw_pts[0], raw_pts[-1]) <= EPS else raw_pts

    n = len(pts)
    for i in range(n):
        seg_len = _dist2d(pts[i], pts[(i + 1) % n])
        if seg_len <= EPS:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SKETCH_ZERO_LENGTH_SEGMENT",
                    message=f"Polygon sketch '{sketch.name}' has a zero-length segment at vertex index {i}.",
                    location=f"sketches.{sketch.name}",
                )
            )

    # Check non-adjacent edge intersections
    for i in range(n):
        a1 = pts[i]
        a2 = pts[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # Adjacent closing edge
            b1 = pts[j]
            b2 = pts[(j + 1) % n]
            if _segments_intersect(a1, a2, b1, b2):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="SKETCH_SELF_INTERSECTION",
                        message=(
                            f"Polygon sketch '{sketch.name}' self-intersects between edge {i}->{i + 1} "
                            f"and edge {j}->{(j + 1) % n}."
                        ),
                        location=f"sketches.{sketch.name}",
                    )
                )

    area, perimeter, centroid, bbox, min_edge = _polygon_metrics(pts)
    if area <= EPS:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SKETCH_DEGENERATE_AREA",
                message=f"Polygon sketch '{sketch.name}' has near-zero enclosed area ({area:.6g} mm^2).",
                location=f"sketches.{sketch.name}",
            )
        )

    return SketchGeometry(
        name=sketch.name,
        kind=sketch.kind,
        plane=sketch.plane,
        area_mm2=area,
        perimeter_mm=perimeter,
        centroid_2d=centroid,
        bbox_2d=bbox,
        min_edge_mm=min_edge,
        vertices=pts,
        issues=issues,
    )


def _sketch_2d_to_3d(
    plane: DatumPlaneName, u: float, v: float, offset_mm: float = 0.0
) -> tuple[float, float, float]:
    if plane == "XY":
        return (u, v, offset_mm)
    if plane == "YZ":
        return (offset_mm, u, v)
    # ZX plane: u -> Z, v -> X (standard CATIA ZX right-handed convention)
    return (v, offset_mm, u)


def _point_to_axis_distance_3d(
    pt: tuple[float, float, float], axis: Axis3D
) -> float:
    ox, oy, oz = axis.origin
    dx, dy, dz = axis.direction
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    ux, uy, uz = dx / norm, dy / norm, dz / norm
    px, py, pz = pt[0] - ox, pt[1] - oy, pt[2] - oz
    # Cross product |(p - o) x u|
    cx = py * uz - pz * uy
    cy = pz * ux - px * uz
    cz = px * uy - py * ux
    return math.sqrt(cx * cx + cy * cy + cz * cz)


def _point_signed_side_in_plane(
    plane: DatumPlaneName,
    u: float,
    v: float,
    offset_mm: float,
    axis: Axis3D,
) -> float:
    """Return signed perpendicular coordinate relative to axis projected onto sketch plane."""
    p3 = _sketch_2d_to_3d(plane, u, v, offset_mm)
    ox, oy, oz = axis.origin
    dx, dy, dz = axis.direction
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    ux, uy, uz = dx / norm, dy / norm, dz / norm
    # Plane normal
    if plane == "XY":
        nx, ny, nz = 0.0, 0.0, 1.0
    elif plane == "YZ":
        nx, ny, nz = 1.0, 0.0, 0.0
    else:
        nx, ny, nz = 0.0, 1.0, 0.0
    # In-plane perpendicular to axis: s = n x u
    sx = ny * uz - nz * uy
    sy = nz * ux - nx * uz
    sz = nx * uy - ny * ux
    snorm = math.sqrt(sx * sx + sy * sy + sz * sz)
    if snorm < EPS:
        return _point_to_axis_distance_3d(p3, axis)
    return ((p3[0] - ox) * sx + (p3[1] - oy) * sy + (p3[2] - oz) * sz) / snorm


def expand_hole_centers(hole: HoleFeature) -> list[tuple[float, float]]:
    """Expand explicit hole centers or circular bolt-circle pattern coordinates."""
    if hole.hole_type == "bolt_circle":
        assert hole.bolt_circle_diameter is not None
        assert hole.bolt_count is not None
        radius = hole.bolt_circle_diameter / 2.0
        centers: list[tuple[float, float]] = []
        for idx in range(hole.bolt_count):
            angle_deg = hole.start_angle_deg + (360.0 * idx / hole.bolt_count)
            angle_rad = math.radians(angle_deg)
            centers.append((radius * math.cos(angle_rad), radius * math.sin(angle_rad)))
        return centers
    return [(c.x, c.y) for c in hole.centers]


def _apply_parameter_value(spec: PartSpec, param_name: str, new_value: float) -> PartSpec:
    """Return a deep copy of PartSpec with a single parameter and bound fields updated."""
    cloned = copy.deepcopy(spec)
    # Perturbed state should not be checked against baseline expected_volume_mm3
    cloned.expected_volume_mm3 = None
    for param in cloned.parameters:
        if param.name == param_name:
            param.value = new_value
    for sketch in cloned.sketches:
        for field_name, ref_param in sketch.param_refs.items():
            if ref_param == param_name and hasattr(sketch, field_name):
                setattr(sketch, field_name, new_value)
    for feat in cloned.features:
        for field_name, ref_param in feat.param_refs.items():
            if ref_param == param_name and hasattr(feat, field_name):
                setattr(feat, field_name, new_value)
    return cloned


def _evaluate_part_core(
    spec: PartSpec,
) -> tuple[list[ValidationIssue], dict[str, Any]]:
    """Run core analytical geometry and feature bounds evaluation without perturbation recursion."""
    issues: list[ValidationIssue] = []
    sketch_map: dict[str, SketchGeometry] = {}
    sketch_spec_map: dict[str, SketchSpec] = {}

    for sk in spec.sketches:
        sketch_spec_map[sk.name] = sk
        geom = analyze_sketch(sk)
        sketch_map[sk.name] = geom
        issues.extend(geom.issues)

    # Track 3D solid bounding box & dimensions
    solid_bbox_3d: tuple[float, float, float, float, float, float] | None = None
    solid_min_edge: float = float("inf")
    solid_thickness_mm: float = float("inf")
    volume_mm3 = 0.0
    placed_holes: list[tuple[str, DatumPlaneName, float, float, float]] = []  # name, plane, x, y, r
    feature_volumes: dict[str, float] = {}

    for feat in spec.features:
        if isinstance(feat, PadFeature):
            sk_geom = sketch_map[feat.sketch]
            sk_spec = sketch_spec_map[feat.sketch]
            eff_len = feat.length * (2.0 if feat.mirrored_extent else 1.0)
            dv = sk_geom.area_mm2 * eff_len
            volume_mm3 += dv
            feature_volumes[feat.name] = dv
            solid_min_edge = min(solid_min_edge, sk_geom.min_edge_mm, eff_len)
            solid_thickness_mm = min(solid_thickness_mm, eff_len)

            u0, v0, u1, v1 = sk_geom.bbox_2d
            if feat.mirrored_extent:
                w0, w1 = sk_spec.offset_mm - feat.length, sk_spec.offset_mm + feat.length
            elif feat.reverse_direction:
                w0, w1 = sk_spec.offset_mm - feat.length, sk_spec.offset_mm
            else:
                w0, w1 = sk_spec.offset_mm, sk_spec.offset_mm + feat.length

            corners = [
                _sketch_2d_to_3d(sk_geom.plane, u, v, w)
                for u in (u0, u1)
                for v in (v0, v1)
                for w in (w0, w1)
            ]
            xs = [c[0] for c in corners]
            ys = [c[1] for c in corners]
            zs = [c[2] for c in corners]
            feat_bbox = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
            if solid_bbox_3d is None:
                solid_bbox_3d = feat_bbox
            else:
                solid_bbox_3d = (
                    min(solid_bbox_3d[0], feat_bbox[0]),
                    min(solid_bbox_3d[1], feat_bbox[1]),
                    min(solid_bbox_3d[2], feat_bbox[2]),
                    max(solid_bbox_3d[3], feat_bbox[3]),
                    max(solid_bbox_3d[4], feat_bbox[4]),
                    max(solid_bbox_3d[5], feat_bbox[5]),
                )

        elif isinstance(feat, ShaftFeature):
            sk_geom = sketch_map[feat.sketch]
            sk_spec = sketch_spec_map[feat.sketch]
            sides = [
                _point_signed_side_in_plane(
                    sk_geom.plane, u, v, sk_spec.offset_mm, feat.axis
                )
                for u, v in sk_geom.vertices
            ]
            has_pos = any(s > EPS for s in sides)
            has_neg = any(s < -EPS for s in sides)
            if has_pos and has_neg:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="SHAFT_PROFILE_CROSSES_AXIS",
                        message=(
                            f"Shaft '{feat.name}' sketch '{feat.sketch}' crosses its revolution axis, "
                            "which causes self-intersection in CATIA V5."
                        ),
                        location=f"features.{feat.name}",
                    )
                )
            centroid_3d = _sketch_2d_to_3d(
                sk_geom.plane, sk_geom.centroid_2d[0], sk_geom.centroid_2d[1], sk_spec.offset_mm
            )
            r_centroid = _point_to_axis_distance_3d(centroid_3d, feat.axis)
            sweep_rad = math.radians(feat.first_angle_deg + feat.second_angle_deg)
            # Exact Pappus's Centroid Theorem: V = theta * A * r_c
            dv = sweep_rad * sk_geom.area_mm2 * r_centroid
            volume_mm3 += dv
            feature_volumes[feat.name] = dv

            radii = [
                _point_to_axis_distance_3d(
                    _sketch_2d_to_3d(sk_geom.plane, u, v, sk_spec.offset_mm), feat.axis
                )
                for u, v in sk_geom.vertices
            ]
            max_r = max(radii) if radii else 0.0
            # Axial span along axis direction
            dx, dy, dz = feat.axis.direction
            norm = math.sqrt(dx * dx + dy * dy + dz * dz)
            ux, uy, uz = dx / norm, dy / norm, dz / norm
            ox, oy, oz = feat.axis.origin
            axial_coords = [
                ((p3[0] - ox) * ux + (p3[1] - oy) * uy + (p3[2] - oz) * uz)
                for p3 in (
                    _sketch_2d_to_3d(sk_geom.plane, u, v, sk_spec.offset_mm)
                    for u, v in sk_geom.vertices
                )
            ]
            a_min, a_max = min(axial_coords), max(axial_coords)
            axial_len = a_max - a_min
            solid_min_edge = min(solid_min_edge, sk_geom.min_edge_mm, max(axial_len, EPS))
            solid_thickness_mm = min(solid_thickness_mm, max(axial_len, EPS))
            # Build conservative 3D bbox around revolution axis
            if abs(uz) >= max(abs(ux), abs(uy)):
                feat_bbox = (ox - max_r, oy - max_r, oz + a_min, ox + max_r, oy + max_r, oz + a_max)
            elif abs(ux) >= max(abs(uy), abs(uz)):
                feat_bbox = (ox + a_min, oy - max_r, oz - max_r, ox + a_max, oy + max_r, oz + max_r)
            else:
                feat_bbox = (ox - max_r, oy + a_min, oz - max_r, ox + max_r, oy + a_max, oz + max_r)
            if solid_bbox_3d is None:
                solid_bbox_3d = feat_bbox
            else:
                solid_bbox_3d = (
                    min(solid_bbox_3d[0], feat_bbox[0]),
                    min(solid_bbox_3d[1], feat_bbox[1]),
                    min(solid_bbox_3d[2], feat_bbox[2]),
                    max(solid_bbox_3d[3], feat_bbox[3]),
                    max(solid_bbox_3d[4], feat_bbox[4]),
                    max(solid_bbox_3d[5], feat_bbox[5]),
                )

        elif isinstance(feat, PocketFeature):
            if solid_bbox_3d is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="POCKET_WITHOUT_BASE_SOLID",
                        message=f"Pocket '{feat.name}' appears before any solid base feature (Pad/Shaft).",
                        location=f"features.{feat.name}",
                    )
                )
                continue
            sk_geom = sketch_map[feat.sketch]
            # Project solid_bbox_3d onto sketch plane
            s_u0, s_v0, s_u1, s_v1, s_thick = _project_bbox_to_plane(solid_bbox_3d, sk_geom.plane)
            p_u0, p_v0, p_u1, p_v1 = sk_geom.bbox_2d
            if p_u1 <= s_u0 + EPS or p_u0 >= s_u1 - EPS or p_v1 <= s_v0 + EPS or p_v0 >= s_v1 - EPS:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="POCKET_OUTSIDE_SOLID",
                        message=f"Pocket '{feat.name}' sketch '{feat.sketch}' does not intersect the base solid.",
                        location=f"features.{feat.name}",
                    )
                )
            eff_depth = s_thick if feat.through_all else min(feat.depth, s_thick)
            if not feat.through_all and feat.depth > s_thick + EPS:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="POCKET_DEPTH_EXCEEDS_THICKNESS",
                        message=(
                            f"Blind pocket '{feat.name}' depth ({feat.depth} mm) exceeds solid thickness "
                            f"({s_thick:.2f} mm); consider through_all=True."
                        ),
                        location=f"features.{feat.name}",
                    )
                )
            dv = -(sk_geom.area_mm2 * eff_depth)
            volume_mm3 += dv
            feature_volumes[feat.name] = dv

        elif isinstance(feat, HoleFeature):
            if solid_bbox_3d is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="HOLE_WITHOUT_BASE_SOLID",
                        message=f"Hole '{feat.name}' appears before any solid base feature.",
                        location=f"features.{feat.name}",
                    )
                )
                continue
            s_u0, s_v0, s_u1, s_v1, s_thick = _project_bbox_to_plane(solid_bbox_3d, feat.plane)
            eff_depth = s_thick if feat.through_all else min(feat.depth, s_thick)
            if not feat.through_all and feat.depth > s_thick + EPS:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="HOLE_DEPTH_EXCEEDS_THICKNESS",
                        message=(
                            f"Blind hole '{feat.name}' depth ({feat.depth} mm) exceeds part thickness "
                            f"({s_thick:.2f} mm)."
                        ),
                        location=f"features.{feat.name}",
                    )
                )

            max_dia = feat.diameter
            if feat.hole_type == "counterbored" and feat.counterbore_diameter is not None:
                max_dia = max(max_dia, feat.counterbore_diameter)
            if feat.hole_type == "countersunk" and feat.countersink_diameter is not None:
                max_dia = max(max_dia, feat.countersink_diameter)
            max_r = max_dia / 2.0

            centers = expand_hole_centers(feat)
            for idx, (hx, hy) in enumerate(centers):
                if (
                    hx - max_r < s_u0 - EPS
                    or hx + max_r > s_u1 + EPS
                    or hy - max_r < s_v0 - EPS
                    or hy + max_r > s_v1 + EPS
                ):
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="HOLE_OUTSIDE_SOLID_BOUNDS",
                            message=(
                                f"Hole '{feat.name}' instance #{idx} at ({hx:.2f}, {hy:.2f}) with "
                                f"outer diameter {max_dia:.2f} mm breaches solid bounds "
                                f"[{s_u0:.2f}, {s_u1:.2f}] x [{s_v0:.2f}, {s_v1:.2f}]."
                            ),
                            location=f"features.{feat.name}",
                        )
                    )
                for other_name, other_plane, ox, oy, other_r in placed_holes:
                    if other_plane != feat.plane:
                        continue
                    center_dist = math.hypot(hx - ox, hy - oy)
                    if center_dist < (max_r + other_r) - EPS:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="HOLE_OVERLAP",
                                message=(
                                    f"Hole '{feat.name}' at ({hx:.2f}, {hy:.2f}) overlaps hole "
                                    f"'{other_name}' at ({ox:.2f}, {oy:.2f}) (center distance {center_dist:.2f} mm < "
                                    f"combined radii {max_r + other_r:.2f} mm)."
                                ),
                                location=f"features.{feat.name}",
                            )
                        )
                placed_holes.append((feat.name, feat.plane, hx, hy, max_r))

            # Exact removed volume per hole instance
            r = feat.diameter / 2.0
            single_vol = math.pi * r * r * eff_depth
            if (
                feat.hole_type == "counterbored"
                and feat.counterbore_diameter is not None
                and feat.counterbore_depth is not None
            ):
                r_cb = feat.counterbore_diameter / 2.0
                h_cb = min(feat.counterbore_depth, eff_depth)
                single_vol += math.pi * (r_cb * r_cb - r * r) * h_cb
            elif feat.hole_type == "countersunk" and feat.countersink_diameter is not None:
                r_cs = feat.countersink_diameter / 2.0
                half_angle_rad = math.radians(feat.countersink_angle_deg / 2.0)
                h_cs = (r_cs - r) / math.tan(half_angle_rad)
                if h_cs > eff_depth + EPS:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="COUNTERSINK_DEPTH_EXCEEDS_HOLE",
                            message=(
                                f"Countersink depth ({h_cs:.2f} mm) for hole '{feat.name}' exceeds "
                                f"effective hole depth ({eff_depth:.2f} mm)."
                            ),
                            location=f"features.{feat.name}",
                        )
                    )
                else:
                    # Frustum minus inner cylinder
                    frustum_vol = (math.pi * h_cs / 3.0) * (r_cs * r_cs + r_cs * r + r * r)
                    inner_cyl = math.pi * r * r * h_cs
                    single_vol += max(0.0, frustum_vol - inner_cyl)

            dv = -(single_vol * len(centers))
            volume_mm3 += dv
            feature_volumes[feat.name] = dv

        elif isinstance(feat, EdgeFilletFeature):
            if solid_bbox_3d is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="FILLET_WITHOUT_BASE_SOLID",
                        message=f"EdgeFillet '{feat.name}' appears before any solid base feature.",
                        location=f"features.{feat.name}",
                    )
                )
                continue
            limit = 0.5 * solid_min_edge
            if feat.radius >= limit - EPS:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="FILLET_RADIUS_EXCEEDS_EDGE_LIMIT",
                        message=(
                            f"EdgeFillet '{feat.name}' radius ({feat.radius} mm) must be strictly less "
                            f"than half the minimum adjacent edge ({limit:.2f} mm)."
                        ),
                        location=f"features.{feat.name}",
                    )
                )
            else:
                # Analytical corner-trim approximation for 4 vertical corners on rectangular/prismatic parts
                corner_count = 4 if "outer" in feat.edge_selector else 2
                dv = -corner_count * (1.0 - math.pi / 4.0) * (feat.radius**2) * solid_thickness_mm
                volume_mm3 += dv
                feature_volumes[feat.name] = dv

        elif isinstance(feat, ChamferFeature):
            if solid_bbox_3d is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="CHAMFER_WITHOUT_BASE_SOLID",
                        message=f"Chamfer '{feat.name}' appears before any solid base feature.",
                        location=f"features.{feat.name}",
                    )
                )
                continue
            limit = 0.5 * solid_min_edge
            if feat.length1 >= limit - EPS:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="CHAMFER_SIZE_EXCEEDS_EDGE_LIMIT",
                        message=(
                            f"Chamfer '{feat.name}' length1 ({feat.length1} mm) must be strictly less "
                            f"than half the minimum adjacent edge ({limit:.2f} mm)."
                        ),
                        location=f"features.{feat.name}",
                    )
                )
            else:
                length2 = feat.length1 * math.tan(math.radians(feat.angle_deg))
                dv = -0.5 * feat.length1 * length2 * solid_thickness_mm * 2.0
                volume_mm3 += dv
                feature_volumes[feat.name] = dv

    if volume_mm3 <= EPS:
        issues.append(
            ValidationIssue(
                severity="error",
                code="NON_POSITIVE_VOLUME",
                message=f"Computed analytical solid volume is non-positive ({volume_mm3:.3f} mm^3).",
                location="features",
            )
        )

    mass_kg = max(0.0, volume_mm3) * 1e-9 * spec.material.density_kg_m3

    if spec.expected_volume_mm3 is not None and volume_mm3 > EPS:
        rel_err_pct = abs(volume_mm3 - spec.expected_volume_mm3) / spec.expected_volume_mm3 * 100.0
        if rel_err_pct > spec.volume_tolerance_pct:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="EXPECTED_VOLUME_MISMATCH",
                    message=(
                        f"Analytical volume ({volume_mm3:.2f} mm^3) differs from expected_volume_mm3 "
                        f"({spec.expected_volume_mm3:.2f} mm^3) by {rel_err_pct:.2f}% "
                        f"(tolerance: {spec.volume_tolerance_pct:.2f}%)."
                    ),
                    location="expected_volume_mm3",
                )
            )

    bbox_dict: dict[str, list[float]] | None = None
    if solid_bbox_3d is not None:
        bbox_dict = {
            "min_mm": [round(solid_bbox_3d[0], 4), round(solid_bbox_3d[1], 4), round(solid_bbox_3d[2], 4)],
            "max_mm": [round(solid_bbox_3d[3], 4), round(solid_bbox_3d[4], 4), round(solid_bbox_3d[5], 4)],
            "size_mm": [
                round(solid_bbox_3d[3] - solid_bbox_3d[0], 4),
                round(solid_bbox_3d[4] - solid_bbox_3d[1], 4),
                round(solid_bbox_3d[5] - solid_bbox_3d[2], 4),
            ],
        }

    metrics: dict[str, Any] = {
        "estimated_volume_mm3": round(volume_mm3, 4),
        "estimated_mass_kg": round(mass_kg, 6),
        "material": spec.material.name,
        "density_kg_m3": spec.material.density_kg_m3,
        "bounding_box_mm": bbox_dict,
        "feature_volumes_mm3": {k: round(v, 4) for k, v in feature_volumes.items()},
        "sketch_count": len(spec.sketches),
        "feature_count": len(spec.features),
        "parameter_count": len(spec.parameters),
    }
    return issues, metrics


def _project_bbox_to_plane(
    bbox: tuple[float, float, float, float, float, float],
    plane: DatumPlaneName,
) -> tuple[float, float, float, float, float]:
    """Return (u_min, v_min, u_max, v_max, normal_thickness) for a 3D bbox on a datum plane."""
    x0, y0, z0, x1, y1, z1 = bbox
    if plane == "XY":
        return (x0, y0, x1, y1, z1 - z0)
    if plane == "YZ":
        return (y0, z0, y1, z1, x1 - x0)
    # ZX: u=Z, v=X, normal=Y
    return (z0, x0, z1, x1, y1 - y0)


def validate_part(spec: PartSpec) -> ValidationReport:
    """Validate a PartSpec including sketch closure, feature bounds, volume, and perturbation sensitivity."""
    issues, metrics = _evaluate_part_core(spec)

    # Check parameter perturbation sensitivity for all bound parameters with perturbation_delta
    bound_params: set[str] = set()
    for sk in spec.sketches:
        bound_params.update(sk.param_refs.values())
    for feat in spec.features:
        bound_params.update(feat.param_refs.values())

    perturbation_results: list[dict[str, Any]] = []
    base_vol = float(metrics["estimated_volume_mm3"])
    for param in spec.parameters:
        if param.perturbation_delta is None:
            continue
        if param.name not in bound_params:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="UNBOUND_PERTURBATION_PARAMETER",
                    message=(
                        f"Parameter '{param.name}' defines perturbation_delta={param.perturbation_delta}, "
                        "but is not referenced by any sketch or feature param_refs."
                    ),
                    location=f"parameters.{param.name}",
                )
            )
            continue
        perturbed_val = param.value + param.perturbation_delta
        perturbed_spec = _apply_parameter_value(spec, param.name, perturbed_val)
        p_issues, p_metrics = _evaluate_part_core(perturbed_spec)
        p_vol = float(p_metrics["estimated_volume_mm3"])
        delta_vol = p_vol - base_vol
        p_errors = [iss for iss in p_issues if iss.severity == "error"]
        if p_errors:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="PERTURBED_STATE_GEOMETRY_WARNING",
                    message=(
                        f"Perturbing '{param.name}' by {param.perturbation_delta:+g} ({param.value} -> {perturbed_val}) "
                        f"produced {len(p_errors)} geometry error(s): {p_errors[0].code}."
                    ),
                    location=f"parameters.{param.name}",
                )
            )
        elif abs(delta_vol) <= EPS:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="ZERO_PERTURBATION_SENSITIVITY",
                    message=(
                        f"Perturbing '{param.name}' by {param.perturbation_delta:+g} caused zero volume change."
                    ),
                    location=f"parameters.{param.name}",
                )
            )
        perturbation_results.append(
            {
                "parameter": param.name,
                "baseline_value": param.value,
                "perturbed_value": perturbed_val,
                "delta_value": param.perturbation_delta,
                "baseline_volume_mm3": round(base_vol, 4),
                "perturbed_volume_mm3": round(p_vol, 4),
                "delta_volume_mm3": round(delta_vol, 4),
                "responsive": abs(delta_vol) > EPS,
                "perturbed_valid": len(p_errors) == 0,
            }
        )

    metrics["perturbation_checks"] = perturbation_results
    has_errors = any(i.severity == "error" for i in issues)
    return ValidationReport(
        valid=not has_errors,
        spec_type=spec.spec_type,
        spec_name=spec.name,
        issues=issues,
        metrics=metrics,
    )


def _transform_bbox_3d(
    bbox: BoundingBox3D, transform: Transform3D
) -> tuple[float, float, float, float, float, float]:
    """Compute world-space AABB by applying Euler XYZ rotation and translation to all 8 corners."""
    rx, ry, rz = (math.radians(a) for a in transform.rotation_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    tx, ty, tz = transform.translation_mm

    x0, y0, z0 = bbox.min_mm
    x1, y1, z1 = bbox.max_mm
    world_pts: list[tuple[float, float, float]] = []
    for x in (x0, x1):
        for y in (y0, y1):
            for z in (z0, z1):
                # Rotate X
                y_rx = y * cx - z * sx
                z_rx = y * sx + z * cx
                # Rotate Y
                x_ry = x * cy + z_rx * sy
                z_ry = -x * sy + z_rx * cy
                # Rotate Z
                x_rz = x_ry * cz - y_rx * sz
                y_rz = x_ry * sz + y_rx * cz
                world_pts.append((x_rz + tx, y_rz + ty, z_ry + tz))

    xs = [p[0] for p in world_pts]
    ys = [p[1] for p in world_pts]
    zs = [p[2] for p in world_pts]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def validate_assembly(spec: AssemblySpec) -> ValidationReport:
    """Validate assembly constraint graph completeness, Fix datum, and AABB clearance/clash."""
    issues: list[ValidationIssue] = []

    instance_names = [c.instance_name for c in spec.components]
    if len(instance_names) != len(set(instance_names)):
        issues.append(
            ValidationIssue(
                severity="error",
                code="DUPLICATE_COMPONENT_INSTANCE",
                message="AssemblySpec contains duplicate component instance_name entries.",
                location="components",
            )
        )
    comp_set = set(instance_names)

    fix_constraints = [c for c in spec.constraints if c.constraint_type == "Fix"]
    if not fix_constraints:
        issues.append(
            ValidationIssue(
                severity="error",
                code="MISSING_FIX_DATUM",
                message=(
                    "Assembly must define at least one 'Fix' datum constraint to ground the assembly "
                    "in CATIA V5."
                ),
                location="constraints",
            )
        )

    constrained_components: set[str] = set()
    for cst in spec.constraints:
        if cst.component_a not in comp_set:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DANGLING_COMPONENT_REF",
                    message=f"Constraint '{cst.name}' references unknown component_a '{cst.component_a}'.",
                    location=f"constraints.{cst.name}",
                )
            )
        else:
            constrained_components.add(cst.component_a)
        if cst.component_b is not None:
            if cst.component_b not in comp_set:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="DANGLING_COMPONENT_REF",
                        message=f"Constraint '{cst.name}' references unknown component_b '{cst.component_b}'.",
                        location=f"constraints.{cst.name}",
                    )
                )
            else:
                constrained_components.add(cst.component_b)

    if len(spec.components) > 1:
        for comp in spec.components:
            if comp.instance_name not in constrained_components and not comp.fixed_position_static:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        code="UNCONSTRAINED_COMPONENT",
                        message=(
                            f"Component '{comp.instance_name}' has no mating constraints and is not "
                            "labeled fixed_position_static=True."
                        ),
                        location=f"components.{comp.instance_name}",
                    )
                )

    # Pairwise 3D AABB interference / clearance check
    world_boxes: dict[str, tuple[float, float, float, float, float, float]] = {}
    for comp in spec.components:
        if comp.bounding_box is not None:
            world_boxes[comp.instance_name] = _transform_bbox_3d(comp.bounding_box, comp.transform)

    pair_checks: list[dict[str, Any]] = []
    penetration_count = 0
    contact_count = 0
    if spec.interference_policy.enabled:
        comp_names_with_bb = list(world_boxes.keys())
        for i in range(len(comp_names_with_bb)):
            for j in range(i + 1, len(comp_names_with_bb)):
                name_a = comp_names_with_bb[i]
                name_b = comp_names_with_bb[j]
                ax0, ay0, az0, ax1, ay1, az1 = world_boxes[name_a]
                bx0, by0, bz0, bx1, by1, bz1 = world_boxes[name_b]

                ox = min(ax1, bx1) - max(ax0, bx0)
                oy = min(ay1, by1) - max(ay0, by0)
                oz = min(az1, bz1) - max(az0, bz0)

                if ox > EPS and oy > EPS and oz > EPS:
                    pen_depth = min(ox, oy, oz)
                    overlap_vol = ox * oy * oz
                    status = "penetration"
                    if pen_depth > spec.interference_policy.max_penetration_mm + EPS:
                        penetration_count += 1
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ASSEMBLY_INTERFERENCE_DETECTED",
                                message=(
                                    f"Static bounding-box interference between '{name_a}' and '{name_b}': "
                                    f"min penetration {pen_depth:.3f} mm (overlap volume {overlap_vol:.2f} mm^3)."
                                ),
                                location="interference_policy",
                            )
                        )
                    pair_checks.append(
                        {
                            "component_a": name_a,
                            "component_b": name_b,
                            "status": status,
                            "conflict_type": 0,  # CATIA R20 Conflict.Type=0 -> penetration
                            "penetration_mm": round(pen_depth, 4),
                            "overlap_volume_mm3": round(overlap_vol, 4),
                            "clearance_mm": 0.0,
                        }
                    )
                elif ox >= -EPS and oy >= -EPS and oz >= -EPS:
                    contact_count += 1
                    if not spec.interference_policy.allow_contact:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                code="ASSEMBLY_CONTACT_DISALLOWED",
                                message=f"Contact between '{name_a}' and '{name_b}' is disallowed by interference_policy.",
                                location="interference_policy",
                            )
                        )
                    pair_checks.append(
                        {
                            "component_a": name_a,
                            "component_b": name_b,
                            "status": "contact",
                            "conflict_type": 1,  # CATIA R20 Conflict.Type=1 -> contact
                            "penetration_mm": 0.0,
                            "overlap_volume_mm3": 0.0,
                            "clearance_mm": 0.0,
                        }
                    )
                else:
                    gx = max(0.0, -ox)
                    gy = max(0.0, -oy)
                    gz = max(0.0, -oz)
                    clearance = math.sqrt(gx * gx + gy * gy + gz * gz)
                    pair_checks.append(
                        {
                            "component_a": name_a,
                            "component_b": name_b,
                            "status": "clearance",
                            "conflict_type": None,
                            "penetration_mm": 0.0,
                            "overlap_volume_mm3": 0.0,
                            "clearance_mm": round(clearance, 4),
                        }
                    )

    has_errors = any(i.severity == "error" for i in issues)
    return ValidationReport(
        valid=not has_errors,
        spec_type=spec.spec_type,
        spec_name=spec.name,
        issues=issues,
        metrics={
            "component_count": len(spec.components),
            "constraint_count": len(spec.constraints),
            "fix_datum_count": len(fix_constraints),
            "penetration_count": penetration_count,
            "contact_count": contact_count,
            "pairwise_checks": pair_checks,
        },
    )


FORMAT_EXTENSIONS: dict[str, str] = {
    "STEP": ".stp",
    "IGES": ".igs",
    "STL": ".stl",
    "PDF": ".pdf",
    "PNG": ".png",
}


def compute_export_filename(source_path: str, fmt: str, spec: BatchExportSpec) -> str:
    """Apply naming policy to produce target export filename."""
    stem = Path(source_path).stem
    out_stem = f"{spec.naming.prefix}{stem}{spec.naming.suffix}"
    if spec.naming.lowercase:
        out_stem = out_stem.lower()
    return f"{out_stem}{FORMAT_EXTENSIONS[fmt]}"


def validate_batch_export(spec: BatchExportSpec) -> ValidationReport:
    """Validate a BatchExportSpec for collision risks and CATIA V5 export caveats."""
    issues: list[ValidationIssue] = []
    planned_outputs: list[str] = []
    seen: set[str] = set()

    for src in spec.source_files:
        for fmt in spec.formats:
            fname = compute_export_filename(src, fmt, spec)
            if fname in seen:
                if spec.naming.collision_policy == "fail":
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="EXPORT_FILENAME_COLLISION",
                            message=(
                                f"Multiple source files map to identical export target '{fname}' "
                                "under collision_policy='fail'."
                            ),
                            location="naming.collision_policy",
                        )
                    )
                else:
                    issues.append(
                        ValidationIssue(
                            severity="warning",
                            code="EXPORT_FILENAME_COLLISION_HANDLED",
                            message=(
                                f"Duplicate export target '{fname}' will be resolved via "
                                f"collision_policy='{spec.naming.collision_policy}'."
                            ),
                            location="naming.collision_policy",
                        )
                    )
            seen.add(fname)
            planned_outputs.append(fname)

    if "PDF" in spec.formats:
        issues.append(
            ValidationIssue(
                severity="info",
                code="CATIA_PDF_PRINT_TO_FILE_NOTE",
                message=(
                    f"CATIA V5 R20 ExportData for PDF can silently produce empty output; generated macro uses "
                    f"PrintToFile with '{spec.pdf_printer_name}' and restores ActivePrinter afterward."
                ),
                location="formats",
            )
        )
    if "PNG" in spec.formats:
        issues.append(
            ValidationIssue(
                severity="info",
                code="CATIA_PNG_VIEWPORT_NOTE",
                message=(
                    f"CATIA V5 CaptureToFile requires a visible viewport ({spec.png_width}x{spec.png_height}); "
                    "verify actual pixel dimensions after live capture."
                ),
                location="formats",
            )
        )

    has_errors = any(i.severity == "error" for i in issues)
    return ValidationReport(
        valid=not has_errors,
        spec_type=spec.spec_type,
        spec_name=spec.name,
        issues=issues,
        metrics={
            "explicit_source_files": len(spec.source_files),
            "formats": list(spec.formats),
            "planned_output_count": len(planned_outputs),
            "save_native_before_export": spec.save_native_before_export,
            "generate_sha256_manifest": spec.generate_sha256_manifest,
        },
    )


def validate_spec(spec: PartSpec | AssemblySpec | BatchExportSpec) -> ValidationReport:
    """Dispatch offline domain + analytical geometry validation for any spec type."""
    if isinstance(spec, PartSpec):
        return validate_part(spec)
    if isinstance(spec, AssemblySpec):
        return validate_assembly(spec)
    return validate_batch_export(spec)
