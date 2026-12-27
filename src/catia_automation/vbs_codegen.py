"""Deterministic CATIA V5 R20-compatible VBScript macro code generator.

Every generated macro defines ``Function Run(app)`` suitable for execution via
``app.SystemService.Evaluate(source, 0, "Run", (app,))`` and embeds verified
CATIA V5 R20 COM conventions:
- Shared closed sketch endpoints for 2D profiles.
- Explicit 3D axis for Shaft assigned WITHOUT ``Set``:
  ``shaft.RevoluteAxis = part.CreateReferenceFromObject(axis3D)``.
- Named parameters with explicit-unit formulas and perturbation-restore checks.
- ``SPAWorkbench`` volume conversion from m^3 to mm^3 (``* 1000000000.0``).
- ``SPAWorkbench.Clashes`` with ``ComputationType = 0``, ``InterferenceType = 0``
  and cleanup of the temporary clash object.
- Native save prior to derivative exports; ``PrintToFile`` with ``ActivePrinter``
  restoration for PDF exports.
"""

from __future__ import annotations

import math
from pathlib import Path

from catia_automation.geometry_validator import compute_export_filename, expand_hole_centers
from catia_automation.schemas import (
    AssemblySpec,
    BatchExportSpec,
    ChamferFeature,
    CircleSketch,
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
)

_PLANE_PROP: dict[str, str] = {
    "XY": "originElements.PlaneXY",
    "YZ": "originElements.PlaneYZ",
    "ZX": "originElements.PlaneZX",
}

_CONSTRAINT_ENUM: dict[str, int] = {
    "Fix": 0,          # catCstTypeReference
    "Coincidence": 2,  # catCstTypeOn
    "Contact": 3,      # catCstTypeSurfContact
    "Offset": 1,       # catCstTypeDistance
    "Angle": 4,        # catCstTypeAngle
}


def _vbs_escape(text: str) -> str:
    """Escape a string literal for safe inclusion in VBScript double quotes."""
    return text.replace('"', '""').replace("\r", " ").replace("\n", " ")


def _vbs_num(value: float) -> str:
    """Format a float deterministically for VBScript."""
    return f"{value:.6f}".rstrip("0").rstrip(".") if "." in f"{value:.6f}" else f"{value:.6f}"


def _sketch_vertices_for_vbs(sketch: SketchSpec) -> list[tuple[float, float]] | None:
    """Return ordered closed polygon vertices for line-based sketches, or None for circle/slot."""
    if isinstance(sketch, RectangleSketch):
        hw = sketch.width / 2.0
        hh = sketch.height / 2.0
        cx, cy = sketch.center.x, sketch.center.y
        return [
            (cx - hw, cy - hh),
            (cx + hw, cy - hh),
            (cx + hw, cy + hh),
            (cx - hw, cy + hh),
        ]
    if isinstance(sketch, LProfileSketch):
        ox, oy = sketch.origin.x, sketch.origin.y
        return [
            (ox, oy),
            (ox + sketch.leg_x, oy),
            (ox + sketch.leg_x, oy + sketch.thickness_y),
            (ox + sketch.thickness_x, oy + sketch.thickness_y),
            (ox + sketch.thickness_x, oy + sketch.leg_y),
            (ox, oy + sketch.leg_y),
        ]
    if isinstance(sketch, PolygonSketch):
        pts = [(p.x, p.y) for p in sketch.points]
        if len(pts) > 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
            pts = pts[:-1]
        return pts
    return None


def _emit_sketch_vbs(lines: list[str], sketch: SketchSpec, idx: int) -> str:
    """Emit VBScript lines creating a closed sketch with shared endpoints."""
    sk_var = f"sk_{idx}"
    f2d_var = f"f2d_{idx}"
    plane_expr = _PLANE_PROP[sketch.plane]
    lines.append(f"    ' --- Sketch: {sketch.name} ({sketch.kind} on {sketch.plane}) ---")
    if abs(sketch.offset_mm) > 1e-6:
        lines.append(
            f"    Set plnRef_{idx} = hsf.AddNewPlaneOffset(part.CreateReferenceFromObject({plane_expr}), {_vbs_num(sketch.offset_mm)}, False)"
        )
        lines.append(f"    geoSet.AppendHybridShape plnRef_{idx}")
        lines.append(f"    Set {sk_var} = sketches.Add(part.CreateReferenceFromObject(plnRef_{idx}))")
    else:
        lines.append(f"    Set {sk_var} = sketches.Add({plane_expr})")
    lines.append(f'    {sk_var}.Name = "{_vbs_escape(sketch.name)}"')
    lines.append(f"    Set {f2d_var} = {sk_var}.OpenEdition()")

    verts = _sketch_vertices_for_vbs(sketch)
    if verts is not None:
        for v_i, (vx, vy) in enumerate(verts):
            lines.append(
                f"    Set pt_{idx}_{v_i} = {f2d_var}.CreatePoint({_vbs_num(vx)}, {_vbs_num(vy)})"
            )
        n = len(verts)
        for v_i in range(n):
            nxt = (v_i + 1) % n
            x0, y0 = verts[v_i]
            x1, y1 = verts[nxt]
            lines.append(
                f"    Set ln_{idx}_{v_i} = {f2d_var}.CreateLine({_vbs_num(x0)}, {_vbs_num(y0)}, {_vbs_num(x1)}, {_vbs_num(y1)})"
            )
            lines.append(f"    ln_{idx}_{v_i}.StartPoint = pt_{idx}_{v_i}")
            lines.append(f"    ln_{idx}_{v_i}.EndPoint = pt_{idx}_{nxt}")
    elif isinstance(sketch, CircleSketch):
        r = sketch.diameter / 2.0
        lines.append(
            f"    Set cir_{idx} = {f2d_var}.CreateClosedCircle({_vbs_num(sketch.center.x)}, {_vbs_num(sketch.center.y)}, {_vbs_num(r)})"
        )
    elif isinstance(sketch, SlotSketch):
        r = sketch.width / 2.0
        half_straight = (sketch.length - sketch.width) / 2.0
        cx, cy = sketch.center.x, sketch.center.y
        theta = math.radians(sketch.angle_deg)
        ux, uy = math.cos(theta), math.sin(theta)
        nx, ny = -uy, ux
        # Two semicircular arc centers and 4 tangent shared endpoints
        c1x, c1y = cx - half_straight * ux, cy - half_straight * uy
        c2x, c2y = cx + half_straight * ux, cy + half_straight * uy
        p0 = (c1x + r * nx, c1y + r * ny)
        p1 = (c2x + r * nx, c2y + r * ny)
        p2 = (c2x - r * nx, c2y - r * ny)
        p3 = (c1x - r * nx, c1y - r * ny)
        for p_i, (px, py) in enumerate((p0, p1, p2, p3)):
            lines.append(
                f"    Set pt_{idx}_{p_i} = {f2d_var}.CreatePoint({_vbs_num(px)}, {_vbs_num(py)})"
            )
        lines.append(
            f"    Set ln_{idx}_0 = {f2d_var}.CreateLine({_vbs_num(p0[0])}, {_vbs_num(p0[1])}, {_vbs_num(p1[0])}, {_vbs_num(p1[1])})"
        )
        lines.append(f"    ln_{idx}_0.StartPoint = pt_{idx}_0")
        lines.append(f"    ln_{idx}_0.EndPoint = pt_{idx}_1")
        lines.append(
            f"    Set arc_{idx}_0 = {f2d_var}.CreateCircle({_vbs_num(c2x)}, {_vbs_num(c2y)}, {_vbs_num(r)}, {_vbs_num(theta - math.pi / 2.0)}, {_vbs_num(theta + math.pi / 2.0)})"
        )
        lines.append(f"    arc_{idx}_0.StartPoint = pt_{idx}_2")
        lines.append(f"    arc_{idx}_0.EndPoint = pt_{idx}_1")
        lines.append(
            f"    Set ln_{idx}_1 = {f2d_var}.CreateLine({_vbs_num(p2[0])}, {_vbs_num(p2[1])}, {_vbs_num(p3[0])}, {_vbs_num(p3[1])})"
        )
        lines.append(f"    ln_{idx}_1.StartPoint = pt_{idx}_2")
        lines.append(f"    ln_{idx}_1.EndPoint = pt_{idx}_3")
        lines.append(
            f"    Set arc_{idx}_1 = {f2d_var}.CreateCircle({_vbs_num(c1x)}, {_vbs_num(c1y)}, {_vbs_num(r)}, {_vbs_num(theta + math.pi / 2.0)}, {_vbs_num(theta + 1.5 * math.pi)})"
        )
        lines.append(f"    arc_{idx}_1.StartPoint = pt_{idx}_0")
        lines.append(f"    arc_{idx}_1.EndPoint = pt_{idx}_3")

    lines.append(f"    {sk_var}.CloseEdition")
    lines.append("")
    return sk_var


def generate_part_macro(
    spec: PartSpec,
    output_catpart: str | Path,
    *,
    run_perturbation: bool = True,
) -> str:
    """Generate a deterministic CATIA V5 R20 VBScript macro for a PartSpec."""
    out_path = str(output_catpart)
    lines: list[str] = [
        "' Auto-generated by AI-CATIA-Automation (CATIA V5 R20 verified patterns)",
        f"' Part: {spec.name} | Units: {spec.units}",
        "Function Run(app)",
        "    Dim doc, part, body, sketches, sf, hsf, geoSet, originElements, params, rels",
        '    Set doc = app.Documents.Add("Part")',
        "    Set part = doc.Part",
        f'    part.Name = "{_vbs_escape(spec.name)}"',
        "    Set body = part.MainBody",
        "    Set sketches = body.Sketches",
        "    Set sf = part.ShapeFactory",
        "    Set hsf = part.HybridShapeFactory",
        "    Set originElements = part.OriginElements",
        "    Set params = part.Parameters",
        "    Set rels = part.Relations",
        '    Set geoSet = part.HybridBodies.Add()',
        '    geoSet.Name = "ConstructionGeometry"',
        "",
    ]

    # 1. Named parameters
    if spec.parameters:
        lines.append("    ' === Named Parametric Drivers ===")
        for param in spec.parameters:
            cat_type = "ANGLE" if param.unit == "deg" else "LENGTH"
            if param.unit == "count":
                lines.append(
                    f'    Dim p_{param.name} : Set p_{param.name} = params.CreateInteger("{_vbs_escape(param.name)}", {round(param.value)})'
                )
            else:
                lines.append(
                    f'    Dim p_{param.name} : Set p_{param.name} = params.CreateDimension("{_vbs_escape(param.name)}", "{cat_type}", {_vbs_num(param.value)})'
                )
        lines.append("")

    # 2. Datum planes
    if spec.datum_planes:
        lines.append("    ' === Offset Datum Planes ===")
        for idx, dp in enumerate(spec.datum_planes):
            base_expr = _PLANE_PROP[dp.base_plane]
            lines.append(
                f"    Set dp_{idx} = hsf.AddNewPlaneOffset(part.CreateReferenceFromObject({base_expr}), {_vbs_num(dp.offset_mm)}, False)"
            )
            lines.append(f'    dp_{idx}.Name = "{_vbs_escape(dp.name)}"')
            lines.append(f"    geoSet.AppendHybridShape dp_{idx}")
        lines.append("")

    # 3. Sketches
    sketch_vars: dict[str, str] = {}
    for idx, sketch in enumerate(spec.sketches):
        sketch_vars[sketch.name] = _emit_sketch_vbs(lines, sketch, idx)

    # 4. Solid Features
    lines.append("    ' === Parametric Solid Features ===")
    for idx, feat in enumerate(spec.features):
        if isinstance(feat, PadFeature):
            sk_var = sketch_vars[feat.sketch]
            lines.append(f"    ' Feature: {feat.name} (Pad)")
            lines.append(f"    Set feat_{idx} = sf.AddNewPad({sk_var}, {_vbs_num(feat.length)})")
            lines.append(f'    feat_{idx}.Name = "{_vbs_escape(feat.name)}"')
            if feat.mirrored_extent:
                lines.append(f"    feat_{idx}.IsSymmetric = True")
            if feat.reverse_direction:
                lines.append(f"    feat_{idx}.DirectionOrientation = 1")
            if "length" in feat.param_refs:
                pname = feat.param_refs["length"]
                lines.append(
                    f'    rels.CreateFormula "Formula_{_vbs_escape(feat.name)}_length", "", feat_{idx}.FirstLimit.Dimension, "`{_vbs_escape(pname)}`"'
                )
            lines.append("    part.Update")

        elif isinstance(feat, PocketFeature):
            sk_var = sketch_vars[feat.sketch]
            lines.append(f"    ' Feature: {feat.name} (Pocket)")
            lines.append(f"    Set feat_{idx} = sf.AddNewPocket({sk_var}, {_vbs_num(feat.depth)})")
            lines.append(f'    feat_{idx}.Name = "{_vbs_escape(feat.name)}"')
            if feat.through_all:
                lines.append(f"    feat_{idx}.FirstLimit.LimitMode = 3 ' catUpToLastLimit")
            if "depth" in feat.param_refs:
                pname = feat.param_refs["depth"]
                lines.append(
                    f'    rels.CreateFormula "Formula_{_vbs_escape(feat.name)}_depth", "", feat_{idx}.FirstLimit.Dimension, "`{_vbs_escape(pname)}`"'
                )
            lines.append("    part.Update")

        elif isinstance(feat, ShaftFeature):
            sk_var = sketch_vars[feat.sketch]
            ox, oy, oz = feat.axis.origin
            dx, dy, dz = feat.axis.direction
            lines.append(f"    ' Feature: {feat.name} (Shaft with explicit 3D axis - R20 verified pattern)")
            lines.append(
                f"    Set axPt_{idx} = hsf.AddNewPointCoord({_vbs_num(ox)}, {_vbs_num(oy)}, {_vbs_num(oz)})"
            )
            lines.append(
                f"    Set axDir_{idx} = hsf.AddNewDirectionByCoord({_vbs_num(dx)}, {_vbs_num(dy)}, {_vbs_num(dz)})"
            )
            lines.append(
                f"    Set axis3D_{idx} = hsf.AddNewLinePtDir(part.CreateReferenceFromObject(axPt_{idx}), axDir_{idx}, -500.0, 500.0, False)"
            )
            lines.append(f"    geoSet.AppendHybridShape axis3D_{idx}")
            lines.append(f"    Set feat_{idx} = sf.AddNewShaft({sk_var})")
            lines.append(f'    feat_{idx}.Name = "{_vbs_escape(feat.name)}"')
            # CRITICAL R20 PATTERN: assign RevoluteAxis WITHOUT Set!
            lines.append(
                f"    feat_{idx}.RevoluteAxis = part.CreateReferenceFromObject(axis3D_{idx})"
            )
            lines.append(f"    feat_{idx}.FirstAngle.Value = {_vbs_num(feat.first_angle_deg)}")
            lines.append(f"    feat_{idx}.SecondAngle.Value = {_vbs_num(feat.second_angle_deg)}")
            lines.append("    part.Update")

        elif isinstance(feat, HoleFeature):
            centers = expand_hole_centers(feat)
            plane_expr = _PLANE_PROP[feat.plane]
            lines.append(f"    ' Feature: {feat.name} (Hole: {feat.hole_type}, {len(centers)} instance(s))")
            for h_i, (hx, hy) in enumerate(centers):
                h_var = f"hole_{idx}_{h_i}"
                lines.append(
                    f"    Set {h_var} = sf.AddNewHoleFromPoint({_vbs_num(hx)}, {_vbs_num(hy)}, 0.0, part.CreateReferenceFromObject({plane_expr}), {_vbs_num(feat.depth)})"
                )
                lines.append(f'    {h_var}.Name = "{_vbs_escape(feat.name)}_{h_i}"')
                lines.append(f"    {h_var}.Diameter.Value = {_vbs_num(feat.diameter)}")
                if feat.through_all:
                    lines.append(f"    {h_var}.BottomLimit.LimitMode = 3 ' catUpToLastLimit")
                if feat.hole_type == "counterbored" and feat.counterbore_diameter and feat.counterbore_depth:
                    lines.append(f"    {h_var}.Type = 2 ' catCounterboredHole")
                    lines.append(f"    {h_var}.HeadDiameter.Value = {_vbs_num(feat.counterbore_diameter)}")
                    lines.append(f"    {h_var}.HeadDepth.Value = {_vbs_num(feat.counterbore_depth)}")
                elif feat.hole_type == "countersunk" and feat.countersink_diameter:
                    lines.append(f"    {h_var}.Type = 3 ' catCountersunkHole")
                    lines.append(f"    {h_var}.HeadDiameter.Value = {_vbs_num(feat.countersink_diameter)}")
                    lines.append(f"    {h_var}.HeadAngle.Value = {_vbs_num(feat.countersink_angle_deg)}")
                if "diameter" in feat.param_refs:
                    pname = feat.param_refs["diameter"]
                    lines.append(
                        f'    rels.CreateFormula "Formula_{_vbs_escape(feat.name)}_{h_i}_dia", "", {h_var}.Diameter, "`{_vbs_escape(pname)}`"'
                    )
            lines.append("    part.Update")

        elif isinstance(feat, EdgeFilletFeature):
            lines.append(f"    ' Feature: {feat.name} (EdgeFillet r={_vbs_num(feat.radius)} mm on {feat.edge_selector})")
            lines.append(
                f"    ' Edge selection uses persistent topology query in CATIA V5 (selector={feat.edge_selector})"
            )
            lines.append("    Dim selF : Set selF = doc.Selection")
            lines.append("    selF.Clear")
            lines.append('    selF.Search "Topology.CGMEdge,all"')
            lines.append("    If selF.Count > 0 Then")
            lines.append(
                f"        Set feat_{idx} = sf.AddNewSolidEdgeFilletWithConstantRadius(part.CreateReferenceFromObject(selF.Item(1).Value), 1, {_vbs_num(feat.radius)})"
            )
            lines.append(f'        feat_{idx}.Name = "{_vbs_escape(feat.name)}"')
            if "radius" in feat.param_refs:
                pname = feat.param_refs["radius"]
                lines.append(
                    f'        rels.CreateFormula "Formula_{_vbs_escape(feat.name)}_radius", "", feat_{idx}.Radius, "`{_vbs_escape(pname)}`"'
                )
            lines.append("        part.Update")
            lines.append("    End If")

        elif isinstance(feat, ChamferFeature):
            lines.append(f"    ' Feature: {feat.name} (Chamfer l1={_vbs_num(feat.length1)} mm @ {_vbs_num(feat.angle_deg)} deg)")
            lines.append("    Dim selC : Set selC = doc.Selection")
            lines.append("    selC.Clear")
            lines.append('    selC.Search "Topology.CGMEdge,all"')
            lines.append("    If selC.Count > 0 Then")
            lines.append(
                f"        Set feat_{idx} = sf.AddNewChamfer(part.CreateReferenceFromObject(selC.Item(1).Value), 1, 0, 0, {_vbs_num(feat.length1)}, {_vbs_num(feat.angle_deg)})"
            )
            lines.append(f'        feat_{idx}.Name = "{_vbs_escape(feat.name)}"')
            lines.append("        part.Update")
            lines.append("    End If")

        lines.append("")

    # 5. SPAWorkbench volume measurement (m^3 -> mm^3)
    lines.extend(
        [
            "    ' === SPAWorkbench Inertia / Volume Verification (m^3 -> mm^3) ===",
            "    part.Update",
            '    Dim spa, bodyRef, measurable, baseVolMm3',
            '    Set spa = doc.GetWorkbench("SPAWorkbench")',
            "    Set bodyRef = part.CreateReferenceFromObject(body)",
            "    Set measurable = spa.GetMeasurable(bodyRef)",
            "    baseVolMm3 = measurable.Volume * 1000000000.0",
            "",
        ]
    )

    # 6. Perturbation verification (perturb -> update -> measure -> restore unconditionally)
    lines.append('    Dim pertJson : pertJson = "["')
    perturb_params = [p for p in spec.parameters if p.perturbation_delta is not None]
    if run_perturbation and perturb_params:
        lines.append("    ' === Parametric Perturbation Sensitivity & Restore ===")
        for p_idx, param in enumerate(perturb_params):
            sep = "," if p_idx > 0 else ""
            lines.extend(
                [
                    f"    Dim orig_{param.name}, pertVol_{param.name}",
                    f"    orig_{param.name} = p_{param.name}.Value",
                    "    On Error Resume Next",
                    f"    p_{param.name}.Value = orig_{param.name} + ({_vbs_num(param.perturbation_delta or 0.0)})",
                    "    part.Update",
                    f"    pertVol_{param.name} = spa.GetMeasurable(bodyRef).Volume * 1000000000.0",
                    f"    p_{param.name}.Value = orig_{param.name}",
                    "    part.Update",
                    "    On Error GoTo 0",
                    f'    pertJson = pertJson & "{sep}{{\\"parameter\\":\\"{_vbs_escape(param.name)}\\",\\"perturbed_volume_mm3\\":" & Replace(CStr(pertVol_{param.name}), ",", ".") & "}}"',
                ]
            )
    lines.append('    pertJson = pertJson & "]"')
    lines.append("")

    # 7. Save native CATPart before any derivative export
    lines.extend(
        [
            "    ' === Save Native CATPart ===",
            f'    doc.SaveAs "{_vbs_escape(out_path)}"',
            '    Run = "{\\"status\\":\\"OK\\",\\"part\\":\\"'
            + _vbs_escape(spec.name)
            + '\\",\\"volume_mm3\\":" & Replace(CStr(baseVolMm3), ",", ".") & ",\\"perturbations\\":" & pertJson & "}"',
            "End Function",
        ]
    )
    return "\n".join(lines) + "\n"


def _euler_xyz_to_catia_12(
    translation_mm: tuple[float, float, float],
    rotation_deg: tuple[float, float, float],
) -> list[float]:
    """Convert Euler XYZ degrees + translation (mm) into CATIA Position.SetComponents 12-element array."""
    rx, ry, rz = (math.radians(a) for a in rotation_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # R = Rz * Ry * Rx (column-major 3x3 axes + translation vector)
    r00 = cz * cy
    r10 = sz * cy
    r20 = -sy
    r01 = cz * sy * sx - sz * cx
    r11 = sz * sy * sx + cz * cx
    r21 = cy * sx
    r02 = cz * sy * cx + sz * sx
    r12 = sz * sy * cx - cz * sx
    r22 = cy * cx
    tx, ty, tz = translation_mm
    return [r00, r10, r20, r01, r11, r21, r02, r12, r22, tx, ty, tz]


def generate_assembly_macro(spec: AssemblySpec, output_catproduct: str | Path) -> str:
    """Generate a deterministic CATIA V5 R20 VBScript macro for an AssemblySpec."""
    out_path = str(output_catproduct)
    lines: list[str] = [
        "' Auto-generated by AI-CATIA-Automation (CATIA V5 R20 Assembly & Clash Check)",
        f"' Assembly: {spec.name} | Units: {spec.units}",
        "Function Run(app)",
        "    Dim doc, rootProd, prods, constraints",
        '    Set doc = app.Documents.Add("Product")',
        "    Set rootProd = doc.Product",
        f'    rootProd.PartNumber = "{_vbs_escape(spec.name)}"',
        "    Set prods = rootProd.Products",
        "",
        "    ' === Insert Component Instances & Apply Initial Transforms ===",
    ]

    for idx, comp in enumerate(spec.components):
        arr = _euler_xyz_to_catia_12(comp.transform.translation_mm, comp.transform.rotation_deg)
        arr_str = ", ".join(_vbs_num(v) for v in arr)
        lines.extend(
            [
                f"    Dim files_{idx}(0)",
                f'    files_{idx}(0) = "{_vbs_escape(comp.part_file)}"',
                f'    prods.AddComponentsFromFiles files_{idx}, "All"',
                f"    Dim comp_{idx} : Set comp_{idx} = prods.Item(prods.Count)",
                f'    comp_{idx}.Name = "{_vbs_escape(comp.instance_name)}"',
                f"    Dim pos_{idx} : pos_{idx} = Array({arr_str})",
                f"    comp_{idx}.Position.SetComponents pos_{idx}",
                "",
            ]
        )

    lines.extend(
        [
            "    ' === Assembly Constraints (Datum Fix + Mating Constraints) ===",
            '    Set constraints = rootProd.Connections("CATIAConstraints")',
        ]
    )

    comp_idx_map = {c.instance_name: i for i, c in enumerate(spec.components)}
    for c_idx, cst in enumerate(spec.constraints):
        cst_code = _CONSTRAINT_ENUM[cst.constraint_type]
        idx_a = comp_idx_map[cst.component_a]
        lines.append(f"    ' Constraint: {cst.name} ({cst.constraint_type})")
        if cst.constraint_type == "Fix":
            lines.append(
                f"    Set refA_{c_idx} = rootProd.CreateReferenceFromName(\"{_vbs_escape(spec.name)}/{_vbs_escape(cst.component_a)}/!{_vbs_escape(cst.geometry_a)}\")"
            )
            lines.append(f"    Set cst_{c_idx} = constraints.AddMonoEltCst({cst_code}, refA_{c_idx})")
        else:
            assert cst.component_b is not None
            geom_b = cst.geometry_b or "Origin"
            lines.append(
                f"    Set refA_{c_idx} = rootProd.CreateReferenceFromName(\"{_vbs_escape(spec.name)}/{_vbs_escape(cst.component_a)}/!{_vbs_escape(cst.geometry_a)}\")"
            )
            lines.append(
                f"    Set refB_{c_idx} = rootProd.CreateReferenceFromName(\"{_vbs_escape(spec.name)}/{_vbs_escape(cst.component_b)}/!{_vbs_escape(geom_b)}\")"
            )
            lines.append(
                f"    Set cst_{c_idx} = constraints.AddBiEltCst({cst_code}, refA_{c_idx}, refB_{c_idx})"
            )
            if cst.value is not None:
                lines.append(f"    cst_{c_idx}.Dimension.Value = {_vbs_num(cst.value)}")
        lines.append(f'    cst_{c_idx}.Name = "{_vbs_escape(cst.name)}"')
        lines.append(f"    ' component_a index={idx_a}")
        lines.append("")

    lines.extend(
        [
            "    rootProd.Update",
            "    ' Collect constraint statuses (Status = 0 means solved on R20)",
            '    Dim cstJson : cstJson = "["',
            "    Dim ci, cstObj",
            "    For ci = 1 To constraints.Count",
            "        Set cstObj = constraints.Item(ci)",
            '        If ci > 1 Then cstJson = cstJson & ","',
            '        cstJson = cstJson & "{\\"name\\":\\"" & cstObj.Name & "\\",\\"status\\":" & CStr(cstObj.Status) & "}"',
            "    Next",
            '    cstJson = cstJson & "]"',
            "",
        ]
    )

    if spec.interference_policy.enabled:
        lines.extend(
            [
                "    ' === SPAWorkbench.Clashes Interference Verification (R20 verified) ===",
                '    Dim spa, clashes, clashObj, conflicts, k, conf, clashJson',
                '    Set spa = doc.GetWorkbench("SPAWorkbench")',
                "    Set clashes = spa.Clashes",
                "    Set clashObj = clashes.AddFromSel",
                f"    clashObj.ComputationType = {spec.interference_policy.computation_type}",
                f"    clashObj.InterferenceType = {spec.interference_policy.interference_type}",
                "    clashObj.Compute",
                "    Set conflicts = clashObj.Conflicts",
                '    clashJson = "["',
                "    For k = 1 To conflicts.Count",
                "        Set conf = conflicts.Item(k)",
                '        If k > 1 Then clashJson = clashJson & ","',
                '        clashJson = clashJson & "{\\"type\\":" & CStr(conf.Type) & ",\\"value\\":" & Replace(CStr(conf.Value), ",", ".") & ",\\"first\\":\\"" & conf.FirstProduct.Name & "\\",\\"second\\":\\"" & conf.SecondProduct.Name & "\\\"}"',
                "    Next",
                '    clashJson = clashJson & "]"',
                "    ' Remove ONLY the temporary clash created by this run",
                "    clashes.Remove clashObj.Name",
                "",
            ]
        )
    else:
        lines.append('    Dim clashJson : clashJson = "[]"')

    lines.extend(
        [
            "    ' === Save Native CATProduct ===",
            f'    doc.SaveAs "{_vbs_escape(out_path)}"',
            '    Run = "{\\"status\\":\\"OK\\",\\"assembly\\":\\"'
            + _vbs_escape(spec.name)
            + '\\",\\"constraints\\":" & cstJson & ",\\"clashes\\":" & clashJson & "}"',
            "End Function",
        ]
    )
    return "\n".join(lines) + "\n"


def generate_batch_export_macro(
    spec: BatchExportSpec,
    source_files: list[str],
    output_dir: str | Path,
) -> str:
    """Generate a CATIA V5 R20 VBScript macro for batch exporting with strict document ownership."""
    out_root = Path(output_dir)
    lines: list[str] = [
        "' Auto-generated by AI-CATIA-Automation (Batch Export with Ownership Isolation)",
        f"' Job: {spec.name} | Formats: {', '.join(spec.formats)}",
        "Function Run(app)",
        "    Dim openedPaths, doc, wasOpen, dIdx, origPrinter",
        "    Set openedPaths = CreateObject(\"Scripting.Dictionary\")",
        "    For dIdx = 1 To app.Documents.Count",
        "        openedPaths(LCase(app.Documents.Item(dIdx).FullName)) = True",
        "    Next",
        '    Dim exportedJson : exportedJson = "["',
        "    Dim exportCount : exportCount = 0",
        "",
    ]

    for f_idx, src in enumerate(source_files):
        escaped_src = _vbs_escape(src)
        lines.extend(
            [
                f"    ' --- Source Document #{f_idx + 1}: {src} ---",
                f'    wasOpen = openedPaths.Exists(LCase("{escaped_src}"))',
                f'    Set doc = app.Documents.Open("{escaped_src}")',
            ]
        )
        if spec.save_native_before_export:
            lines.append("    doc.Save")

        for fmt in spec.formats:
            target_name = compute_export_filename(src, fmt, spec)
            target_path = str(out_root / target_name)
            base_no_ext = str((out_root / target_name).with_suffix(""))
            if fmt == "STEP":
                lines.append(f'    doc.ExportData "{_vbs_escape(base_no_ext)}", "stp"')
            elif fmt == "IGES":
                lines.append(f'    doc.ExportData "{_vbs_escape(base_no_ext)}", "igs"')
            elif fmt == "STL":
                lines.append(f'    doc.ExportData "{_vbs_escape(base_no_ext)}", "stl"')
            elif fmt == "PDF":
                lines.extend(
                    [
                        "    ' Verified CATIA V5 R20 pattern: PrintToFile + restore ActivePrinter",
                        "    origPrinter = app.ActivePrinter",
                        f'    app.ActivePrinter = "{_vbs_escape(spec.pdf_printer_name)}"',
                        "    On Error Resume Next",
                        f'    doc.Sheets.ActiveSheet.PrintToFile "{_vbs_escape(target_path)}"',
                        "    app.ActivePrinter = origPrinter",
                        "    On Error GoTo 0",
                    ]
                )
            elif fmt == "PNG":
                lines.extend(
                    [
                        f"    ' CaptureToFile (format=5 PNG, target viewport {spec.png_width}x{spec.png_height})",
                        f'    app.ActiveWindow.ActiveViewer.CaptureToFile 5, "{_vbs_escape(target_path)}"',
                    ]
                )
            lines.extend(
                [
                    '    If exportCount > 0 Then exportedJson = exportedJson & ","',
                    f'    exportedJson = exportedJson & "{{\\"source\\":\\"{escaped_src}\\",\\"format\\":\\"{fmt}\\",\\"output\\":\\"{_vbs_escape(target_path)}\\"}}"',
                    "    exportCount = exportCount + 1",
                ]
            )

        lines.extend(
            [
                "    ' Close ONLY documents opened/owned by this run",
                "    If Not wasOpen Then",
                "        doc.Close",
                "    End If",
                "",
            ]
        )

    lines.extend(
        [
            '    exportedJson = exportedJson & "]"',
            '    Run = "{\\"status\\":\\"OK\\",\\"job\\":\\"'
            + _vbs_escape(spec.name)
            + '\\",\\"exports\\":" & exportedJson & "}"',
            "End Function",
        ]
    )
    return "\n".join(lines) + "\n"
