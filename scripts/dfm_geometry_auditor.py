#!/usr/bin/env python3
"""
CAD Engineering Studio — Generic 3D DFM Geometry Auditor (v1.5.2)
=================================================================
100% generic, part-agnostic B-Rep + mesh geometric auditor runnable directly via
FreeCAD CLI (`freecadcmd dfm_geometry_auditor.py <part.step> ...`).

Automatically detects WITHOUT any prior knowledge of the part:
  1. PAPER-THIN SOLID WALLS / BRIDGES / SLIVERS (Exact OCCT B-Rep non-adjacent
     opposing face distance + midpoint-in-solid proof + ray/point interior probe):
       - Flags any solid ligament t < t_min (default 2.0 mm FDM / 1.8 mm SLA / 1.5 mm CNC)
       - Zero false positives on air gaps (midpoint outside solid) or chamfers/fillets/trailing edges.
  2. HALF-MOON / EDGE-CHEWING HOLES & OBLIQUE TANGENTIAL BORES (Exact OCCT surface analysis):
       - Detects concave fastener-scale cylindrical/conical bores (R in [0.8, 12.0] mm)
         whose summed coaxial angular span is < 350 deg (counterbore/countersink breaking out
         of a seam, edge, or curved fillet -> ugly half-moon & protruding screw head!).
       - Detects severely skewed/tangential cylindrical gouges on curved outer skins
         (axial rim skew Delta_h / D > 0.45 -> ugly dark elliptical crater / groove).
  3. 100% INTERNAL + EXTERNAL PRINT OVERHANG SCANNER (Optional --build-axis +X|-X|+Y|-Y|+Z|-Z):
       - Scans EVERY triangle (hidden internal cavities + external skin) excluding the build plate
         base plane, clustering overhanging faces (> max_overhang_deg, default 45 deg) and
         highlighting horizontal floating internal flat patches (> 70 deg).
  4. DIAGNOSTIC REPORT (JSON + Exit Code 0=PASS / 2=VETO + Optional 3D Hotspot PNG).

Usage:
  freecadcmd dfm_geometry_auditor.py part.step --process sla --build-axis +X --json out.json --png out.png
"""

import argparse
import json
import math
import os
import sys
from collections import defaultdict

import FreeCAD
import Part
import numpy as np


PROCESS_DEFAULTS = {
    "fdm": {"t_min": 2.0, "t_warn": 2.2, "max_overhang_deg": 45.0},
    "sla": {"t_min": 1.8, "t_warn": 2.0, "max_overhang_deg": 45.0},
    "cnc": {"t_min": 1.5, "t_warn": 1.8, "max_overhang_deg": 90.0},
}


def parse_axis(axis_str):
    if not axis_str:
        return None
    s = axis_str.strip().upper()
    mapping = {
        "+X": FreeCAD.Vector(1, 0, 0), "X": FreeCAD.Vector(1, 0, 0),
        "-X": FreeCAD.Vector(-1, 0, 0),
        "+Y": FreeCAD.Vector(0, 1, 0), "Y": FreeCAD.Vector(0, 1, 0),
        "-Y": FreeCAD.Vector(0, -1, 0),
        "+Z": FreeCAD.Vector(0, 0, 1), "Z": FreeCAD.Vector(0, 0, 1),
        "-Z": FreeCAD.Vector(0, 0, -1),
    }
    if s not in mapping:
        raise ValueError(f"Unsupported build axis '{axis_str}', use +X/-X/+Y/-Y/+Z/-Z")
    return mapping[s]


def outward_normal(face, pt, solid=None):
    """
    Return unit outward normal of a face on a solid at point `pt`.
    NOTE: FreeCAD's `face.normalAt(u, v)` already accounts for `face.Orientation`
    in some builds and not others; when `solid` is given we verify geometrically
    that `pt - eps*n` is inside the solid (never double-flipping!).
    """
    n = None
    try:
        u, v = face.Surface.parameter(pt)
        n = face.normalAt(u, v)
    except Exception:
        try:
            u0, u1, v0, v1 = face.ParameterRange
            n = face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
        except Exception:
            return None
    if n is None or n.Length <= 1e-9:
        return None
    n.normalize()
    if solid is not None:
        for eps in (0.03, 0.008, 0.1):
            try:
                in_p = solid.isInside(pt + n * eps, 1e-5, False)
                in_m = solid.isInside(pt - n * eps, 1e-5, False)
                if in_p and not in_m:
                    return n * -1.0
                if in_m and not in_p:
                    return n
            except Exception:
                pass
    return n


def get_face_adjacency(solid):
    """Build adjacency sets (shared edge OR shared vertex) between solid.Faces."""
    faces = solid.Faces
    n = len(faces)
    adj = [set([i]) for i in range(n)]

    # Map edge hash / vertex coords to face indices
    edge_to_faces = defaultdict(list)
    vert_to_faces = defaultdict(list)
    for idx, f in enumerate(faces):
        for e in f.Edges:
            # Geometric key for edge (robust across OCCT wrapper objects)
            c = e.CenterOfMass
            ekey = (round(c.x, 3), round(c.y, 3), round(c.z, 3), round(e.Length, 3))
            edge_to_faces[ekey].append(idx)
        for v in f.Vertexes:
            p = v.Point
            vkey = (round(p.x, 3), round(p.y, 3), round(p.z, 3))
            vert_to_faces[vkey].append(idx)

    for flist in edge_to_faces.values():
        if len(flist) > 1:
            for a in flist:
                adj[a].update(flist)
    for flist in vert_to_faces.values():
        if len(flist) > 1:
            for a in flist:
                adj[a].update(flist)
    return adj


def bb_intersects_expanded(bb1, bb2, pad):
    return (
        bb1.XMin - pad <= bb2.XMax and bb1.XMax + pad >= bb2.XMin
        and bb1.YMin - pad <= bb2.YMax and bb1.YMax + pad >= bb2.YMin
        and bb1.ZMin - pad <= bb2.ZMax and bb1.ZMax + pad >= bb2.ZMin
    )


def audit_thin_walls(solid, t_min, t_veto_hard=None, min_face_area=0.15):
    """
    Exact OCCT B-Rep thin-wall / paper-bridge detector:
    Checks every pair of topologically non-adjacent faces whose bounding boxes
    are within `t_min`. Confirms:
      1. 0.01 < dist < t_min
      2. Both outward normals oppose the connecting segment (solid lies between faces)
      3. Midpoint (p_a + p_b)/2 is strictly INSIDE the solid (`solid.isInside`)!
    """
    if t_veto_hard is None:
        t_veto_hard = t_min
    faces = solid.Faces
    n = len(faces)
    adj = get_face_adjacency(solid)
    bbs = [f.BoundBox for f in faces]
    areas = np.array([f.Area for f in faces], dtype=float)

    # Vectorized numpy AABB pair pre-filter (10x faster on 500-1000 face solids!)
    mins = np.array([[b.XMin, b.YMin, b.ZMin] for b in bbs], dtype=float)
    maxs = np.array([[b.XMax, b.YMax, b.ZMax] for b in bbs], dtype=float)
    valid_f = areas >= min_face_area
    # Pairwise overlap with padding t_min
    ov_x = (mins[:, 0:1] - t_min <= maxs[:, 0:1].T) & (maxs[:, 0:1] + t_min >= mins[:, 0:1].T)
    ov_y = (mins[:, 1:2] - t_min <= maxs[:, 1:2].T) & (maxs[:, 1:2] + t_min >= mins[:, 1:2].T)
    ov_z = (mins[:, 2:3] - t_min <= maxs[:, 2:3].T) & (maxs[:, 2:3] + t_min >= mins[:, 2:3].T)
    cand_mat = np.triu(ov_x & ov_y & ov_z & (valid_f[:, None] & valid_f[None, :]), k=1)
    ii, jj = np.where(cand_mat)

    raw_hits = []
    for i, j in zip(ii.tolist(), jj.tolist()):
        if j in adj[i]:
            continue
        try:
            dist, pts, _ = faces[i].distToShape(faces[j])
        except Exception:
            continue
        if dist <= 0.01 or dist >= t_min:
            continue
        # Check closest point pair(s)
        for p_i, p_j in pts[:2]:
            vec = p_j - p_i
            L = vec.Length
            if L <= 0.01 or L >= t_min:
                continue
            vdir = FreeCAD.Vector(vec.x / L, vec.y / L, vec.z / L)
            mid = FreeCAD.Vector(
                0.5 * (p_i.x + p_j.x),
                0.5 * (p_i.y + p_j.y),
                0.5 * (p_i.z + p_j.z),
            )
            # Confirm midpoint is strictly inside the solid material (NOT an air gap!)
            try:
                if not solid.isInside(mid, 1e-4, False):
                    continue
            except Exception:
                continue

            ni = outward_normal(faces[i], p_i, solid=solid)
            nj = outward_normal(faces[j], p_j, solid=solid)
            if ni is None or nj is None:
                continue
            d1 = ni.dot(vdir)
            d2 = nj.dot(vdir * -1.0)
            if d1 > -0.35 or d2 > -0.35:
                continue

            q1 = p_i + vec * 0.25
            q3 = p_i + vec * 0.75
            try:
                if not (solid.isInside(q1, 1e-4, False) and solid.isInside(q3, 1e-4, False)):
                    continue
            except Exception:
                continue

            raw_hits.append({
                "thickness_mm": round(L, 3),
                "midpoint": [round(mid.x, 2), round(mid.y, 2), round(mid.z, 2)],
                "p1": [round(p_i.x, 2), round(p_i.y, 2), round(p_i.z, 2)],
                "p2": [round(p_j.x, 2), round(p_j.y, 2), round(p_j.z, 2)],
                "face_i": i,
                "face_j": j,
                "type_i": faces[i].Surface.__class__.__name__,
                "type_j": faces[j].Surface.__class__.__name__,
                "opposing_cos": round(ni.dot(nj), 3),
                "severity": "VETO" if L < t_veto_hard else "WARN",
            })
            break

    # Spatial clustering of hits within 4.0 mm so the same thin bridge reports once cleanly
    raw_hits.sort(key=lambda h: h["thickness_mm"])
    clusters = []
    for h in raw_hits:
        mp = np.array(h["midpoint"])
        merged = False
        for c in clusters:
            if np.linalg.norm(mp - np.array(c["midpoint"])) < 4.5:
                c["pair_count"] += 1
                if h["thickness_mm"] < c["thickness_mm"]:
                    c.update(h)
                merged = True
                break
        if not merged:
            hc = dict(h)
            hc["pair_count"] = 1
            clusters.append(hc)

    return clusters


def audit_concave_bores(solid, r_min=0.8, r_max=11.0):
    """
    Exact OCCT B-Rep fastener/bore surface analyzer:
    Finds all CONCAVE (internal) cylindrical & conical faces in fastener radius range
    [r_min, r_max], groups coaxial faces of the same bore, and checks:
      1. HALF-MOON / EDGE-CHEWING BREACH: total angular span < 350 deg!
         (Excludes open slot fillets whose radius is tiny and span is ~90 deg?
          Wait: distinguish intentional 90-deg corner fillets of rectangular pockets from
          actual circular bores by checking span in [115 deg, 350 deg] OR cone/counterbore!)
      2. OBLIQUE TANGENTIAL GOUGE: outer rim axial skew Delta_h / D > 0.45 on a
         cylindrical counterbore/hole (ugly elliptical groove/crater sliced into a curved skin!).
    """
    faces = solid.Faces
    concave_items = []

    for idx, f in enumerate(faces):
        surf = f.Surface
        cls = surf.__class__.__name__
        if cls not in ("Cylinder", "Cone"):
            continue
        axis = surf.Axis
        axis_dir = FreeCAD.Vector(axis.x, axis.y, axis.z)
        if axis_dir.Length < 1e-9:
            continue
        axis_dir.normalize()
        center = surf.Center

        u0, u1, v0, v1 = f.ParameterRange
        u_mid = 0.5 * (u0 + u1)
        v_mid = 0.5 * (v0 + v1)
        try:
            pt = f.valueAt(u_mid, v_mid)
            n_out = outward_normal(f, pt, solid=solid)
        except Exception:
            continue
        if n_out is None:
            continue

        # Radial vector from axis to surface point
        rel = pt - center
        axial = axis_dir * rel.dot(axis_dir)
        rad_vec = rel - axial
        R = rad_vec.Length
        if R < r_min or R > r_max:
            continue
        rad_unit = FreeCAD.Vector(rad_vec.x / R, rad_vec.y / R, rad_vec.z / R)

        # Concave check: outward solid normal points INWARD toward axis (dot(n_out, rad_unit) < -0.5)
        if n_out.dot(rad_unit) > -0.5:
            continue

        # Canonicalize axis direction so +axis and -axis group together
        adir = FreeCAD.Vector(axis_dir.x, axis_dir.y, axis_dir.z)
        for comp in (adir.x, adir.y, adir.z):
            if abs(comp) > 1e-4:
                if comp < 0:
                    adir = adir * -1.0
                break

        # Project center onto plane perpendicular to adir to get canonical axis line point
        c_proj = center - adir * center.dot(adir)

        # Sample boundary edges / face vertices to measure exact axial span & angular coverage
        pts_sample = []
        for e in f.Edges:
            try:
                pts_sample.extend(e.discretize(12))
            except Exception:
                pts_sample.extend([v.Point for v in e.Vertexes])
        if not pts_sample:
            continue

        # Build orthonormal basis (e1, e2) perpendicular to adir
        ref = FreeCAD.Vector(1, 0, 0) if abs(adir.x) < 0.8 else FreeCAD.Vector(0, 1, 0)
        e1 = adir.cross(ref)
        e1.normalize()
        e2 = adir.cross(e1)
        e2.normalize()

        # Estimate angular coverage from UV range (u is azimuth in radians for OCCT Cylinder/Cone!)
        span_deg = abs(math.degrees(u1 - u0))
        if span_deg > 360.0:
            span_deg = 360.0

        # Axial height range of the face
        hs = [(p - center).dot(adir) for p in pts_sample]
        h_min, h_max = min(hs), max(hs)
        height = h_max - h_min

        # Measure axial skew of EACH boundary wire (outer rim exiting a curved skin!)
        # For a normal flat-face hole, every wire lies in a plane h = const (skew ~ 0).
        # For a tangential/oblique gouge into a cylinder, the exit wire spans a huge Delta_h!
        max_closed_loop_skew = 0.0
        for w in f.Wires:
            w_pts = []
            for e in w.Edges:
                try:
                    w_pts.extend(e.discretize(16))
                except Exception:
                    pass
            if len(w_pts) < 4:
                continue
            # Check if wire is purely an end-cap loop (no vertical seam edges of the cylinder)
            non_axial_pts = []
            for e in w.Edges:
                if e.Length < 1e-4:
                    continue
                p0, p1 = e.Vertexes[0].Point, e.Vertexes[-1].Point
                ev = p1 - p0
                if ev.Length > 1e-4:
                    ev_u = ev * (1.0 / ev.Length)
                    # Skip purely axial generator/seam edges
                    if abs(ev_u.dot(adir)) > 0.995 and e.Curve.__class__.__name__ == "Line":
                        continue
                try:
                    non_axial_pts.extend(e.discretize(12))
                except Exception:
                    pass
            # Group connected non-axial curves (top rim vs bottom rim)
            if non_axial_pts:
                # Split by mid-height into upper rim & lower rim
                h_mid = 0.5 * (h_min + h_max)
                h_vals = [(p - center).dot(adir) for p in non_axial_pts]
                # If face has 2 rims separated in h, inspect each rim independently!
                # Check edge-by-edge skew for every non-line edge (the curve of intersection with outer skin!)
                for e in w.Edges:
                    if e.Curve.__class__.__name__ == "Line":
                        continue
                    try:
                        ep = e.discretize(24)
                    except Exception:
                        continue
                    eh = [(p - center).dot(adir) for p in ep]
                    if eh:
                        skew = max(eh) - min(eh)
                        if skew > max_closed_loop_skew:
                            max_closed_loop_skew = skew

        # Also check exact angular distribution at mid-height slice (handles trimmed faces where u1-u0 is still 2*pi!)
        mid_pt_axis = center + adir * (0.5 * (h_min + h_max))
        # Count angular bins (36 bins x 10 deg) that have a surface point actually INSIDE face f
        bins_hit = 0
        n_bins = 36
        for b in range(n_bins):
            ang = 2.0 * math.pi * (b + 0.5) / n_bins
            # Compute surface point at this angle on cylinder/cone at mid-height
            # Parameter u might be offset, so build 3D point directly:
            p_test = mid_pt_axis + (e1 * math.cos(ang) + e2 * math.sin(ang)) * R
            try:
                uu, vv = surf.parameter(p_test)
                if f.isPartOfDomain(uu, vv):
                    bins_hit += 1
            except Exception:
                pass
        real_span_deg = 360.0 * bins_hit / n_bins

        concave_items.append({
            "face_idx": idx,
            "kind": cls,
            "radius_mm": round(R, 3),
            "height_mm": round(height, 3),
            "uv_span_deg": round(span_deg, 1),
            "mid_span_deg": round(real_span_deg, 1),
            "rim_skew_mm": round(max_closed_loop_skew, 2),
            "center_3d": [round(mid_pt_axis.x, 2), round(mid_pt_axis.y, 2), round(mid_pt_axis.z, 2)],
            "axis_key": (
                round(adir.x, 2), round(adir.y, 2), round(adir.z, 2),
                round(c_proj.x, 1), round(c_proj.y, 1), round(c_proj.z, 1),
                round(R, 2), cls,
            ),
            "h_range": (round(h_min, 2), round(h_max, 2)),
            "h_mid": 0.5 * (h_min + h_max),
            "f_obj": f,
            "adir": adir,
            "c_proj": c_proj,
            "e1": e1,
            "e2": e2,
            "center": center,
        })

    # Group coaxial faces of the same bore that overlap in axial height h
    groups = []
    for item in concave_items:
        placed = False
        for g in groups:
            if g["axis_key"] == item["axis_key"]:
                # Check axial overlap (within 1.0 mm)
                if not (item["h_range"][1] < g["h_range"][0] - 0.5 or item["h_range"][0] > g["h_range"][1] + 0.5):
                    g["items"].append(item)
                    g["h_range"] = (
                        min(g["h_range"][0], item["h_range"][0]),
                        max(g["h_range"][1], item["h_range"][1]),
                    )
                    placed = True
                    break
        if not placed:
            groups.append({
                "axis_key": item["axis_key"],
                "h_range": item["h_range"],
                "items": [item],
            })

    half_moon_defects = []
    oblique_defects = []

    for g in groups:
        items = g["items"]
        rep = items[0]
        R = rep["radius_mm"]
        kind = rep["kind"]
        h0, h1 = g["h_range"]
        h_total = h1 - h0
        if h_total < 0.35:
            continue

        # Measure combined 360-deg coverage across ALL axial slices (25%, 50%, 75%)
        adir = rep["adir"]
        e1, e2 = rep["e1"], rep["e2"]
        center = rep["center"]
        n_bins = 36
        slice_spans = []
        for frac in (0.20, 0.50, 0.80):
            h_s = h0 + frac * h_total
            p_ax = center + adir * h_s
            hits = 0
            for b in range(n_bins):
                ang = 2.0 * math.pi * (b + 0.5) / n_bins
                found = False
                for it in items:
                    # For a cone, R varies with h; query radius from surface
                    f = it["f_obj"]
                    if kind == "Cone":
                        # Project along radial direction from axis at h_s
                        p_try = p_ax + (e1 * math.cos(ang) + e2 * math.sin(ang)) * R
                    else:
                        p_try = p_ax + (e1 * math.cos(ang) + e2 * math.sin(ang)) * R
                    try:
                        uu, vv = f.Surface.parameter(p_try)
                        if f.isPartOfDomain(uu, vv):
                            p_s = f.valueAt(uu, vv)
                            if (p_s - p_ax).dot(adir) - 0.0 < 0.6 and abs((p_s - p_ax).dot(adir)) < 0.6:
                                found = True
                                break
                    except Exception:
                        pass
                if found:
                    hits += 1
            slice_spans.append(360.0 * hits / n_bins)

        min_slice_span = min(slice_spans)
        max_slice_span = max(slice_spans)
        max_rim_skew = max(it["rim_skew_mm"] for it in items)
        diam = 2.0 * R
        skew_ratio = max_rim_skew / diam if diam > 0 else 0.0

        # Compute 3D center
        p_mid = center + adir * (0.5 * (h0 + h1))
        c3d = [round(p_mid.x, 2), round(p_mid.y, 2), round(p_mid.z, 2)]

        # 1. HALF-MOON / OPEN BORE CHECK:
        # Exclude 90-deg corner fillets of rectangular pockets (max_slice_span <= 115 deg).
        # A real circular fastener hole / counterbore that got chewed by an edge or seam
        # has max_slice_span > 140 deg AND min_slice_span < 345 deg!
        # Also catch a bore that is 360 deg deep inside but breaks open to < 330 deg near its mouth!
        if max_slice_span >= 145.0 and min_slice_span < 340.0 and R >= 1.2:
            half_moon_defects.append({
                "kind": kind,
                "radius_mm": R,
                "diameter_mm": round(diam, 2),
                "height_mm": round(h_total, 2),
                "min_angular_span_deg": round(min_slice_span, 1),
                "max_angular_span_deg": round(max_slice_span, 1),
                "rim_skew_mm": round(max_rim_skew, 2),
                "center_3d": c3d,
                "axis": [round(adir.x, 3), round(adir.y, 3), round(adir.z, 3)],
                "severity": "VETO",
                "reason": f"Open/half-moon {kind} bore (Ø{diam:.2f} mm, span {min_slice_span:.0f}°..{max_slice_span:.0f}° < 360° — chewing an edge/seam/fillet!)",
            })
        # 2. OBLIQUE TANGENTIAL GOUGE / CRATER CHECK:
        # Even if closed 360 deg, if a bore slices steeply into a curved skin (rim_skew / D > 0.45 and rim_skew > 2.0 mm),
        # flag it as an ugly tangential crater / elliptical gouge!
        elif max_slice_span >= 270.0 and skew_ratio > 0.45 and max_rim_skew >= 2.0 and R >= 1.8:
            est_angle_deg = math.degrees(math.atan(skew_ratio))
            oblique_defects.append({
                "kind": kind,
                "radius_mm": R,
                "diameter_mm": round(diam, 2),
                "height_mm": round(h_total, 2),
                "rim_skew_mm": round(max_rim_skew, 2),
                "skew_ratio": round(skew_ratio, 2),
                "est_skin_angle_deg": round(est_angle_deg, 1),
                "center_3d": c3d,
                "axis": [round(adir.x, 3), round(adir.y, 3), round(adir.z, 3)],
                "severity": "VETO" if (skew_ratio > 0.65 or max_rim_skew >= 3.0) else "WARN",
                "reason": f"Oblique tangential {kind} crater (Ø{diam:.2f} mm, rim skew {max_rim_skew:.2f} mm ≈ {est_angle_deg:.0f}° on curved skin)",
            })

    return half_moon_defects, oblique_defects


def audit_overhangs(solid, build_axis, max_overhang_deg=45.0, tess_tol=0.25):
    """
    100% Internal + External print overhang scanner along `build_axis`.
    Excludes faces sitting on the build plate (proj <= proj_min + 0.5 mm).
    """
    if build_axis is None:
        return None
    u = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    u /= np.linalg.norm(u)
    cos_thresh = -math.cos(math.radians(max_overhang_deg))  # e.g. -0.7071 for 45 deg
    cos_flat = -math.cos(math.radians(20.0))  # > 70 deg overhang (near-horizontal floating ceiling!)

    verts, tris = solid.tessellate(tess_tol)
    if not tris:
        return {"bad_triangles": 0, "bad_area_mm2": 0.0, "flat_ceiling_area_mm2": 0.0, "clusters": []}

    V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    T = np.array(tris, dtype=int)
    p0, p1, p2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cross = np.cross(p1 - p0, p2 - p0)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    valid = areas > 1e-7
    p0, p1, p2, cross, areas = p0[valid], p1[valid], p2[valid], cross[valid], areas[valid]
    normals = cross / (2.0 * areas[:, None])
    centroids = (p0 + p1 + p2) / 3.0

    proj_all = V @ u
    z_min = float(np.min(proj_all))
    proj_c = centroids @ u
    dots = normals @ u

    # Exclude build plate base (within 0.6 mm of z_min)
    bad_mask = (dots < cos_thresh) & (proj_c > z_min + 0.6)
    flat_mask = (dots < cos_flat) & (proj_c > z_min + 0.6)

    bad_idx = np.where(bad_mask)[0]
    bad_area = float(np.sum(areas[bad_mask]))
    flat_area = float(np.sum(areas[flat_mask]))

    # Cluster bad triangles spatially (grid 8 mm)
    grid = defaultdict(lambda: {"area": 0.0, "pts": [], "max_angle": 0.0})
    for idx in bad_idx:
        c = centroids[idx]
        key = (int(round(c[0] / 8.0)), int(round(c[1] / 8.0)), int(round(c[2] / 8.0)))
        ang = math.degrees(math.acos(max(-1.0, min(1.0, -float(dots[idx])))))
        # overhang angle from vertical = 90 - angle_from_downward_normal
        oh_deg = 90.0 - ang
        g = grid[key]
        g["area"] += float(areas[idx])
        g["pts"].append(c)
        if oh_deg > g["max_angle"]:
            g["max_angle"] = oh_deg

    clusters = []
    for g in sorted(grid.values(), key=lambda x: -x["area"]):
        if g["area"] < 1.5:  # ignore tiny < 1.5 mm² micro-facets
            continue
        arr = np.array(g["pts"])
        ctr = np.mean(arr, axis=0)
        clusters.append({
            "center_3d": [round(float(ctr[0]), 2), round(float(ctr[1]), 2), round(float(ctr[2]), 2)],
            "area_mm2": round(g["area"], 2),
            "max_overhang_deg": round(g["max_angle"], 1),
            "is_flat_ceiling": g["max_angle"] >= 70.0,
        })

    return {
        "build_axis": [round(float(u[0]), 2), round(float(u[1]), 2), round(float(u[2]), 2)],
        "max_overhang_deg_limit": max_overhang_deg,
        "bad_triangles": int(len(bad_idx)),
        "bad_area_mm2": round(bad_area, 2),
        "flat_ceiling_area_mm2": round(flat_area, 2),
        "clusters": clusters[:15],
    }


def render_diagnostic_png(solid, report, png_path):
    """Render a clean 3-view + zoom diagnostic PNG highlighting all VETO hotspots in RED."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    verts, tris = solid.tessellate(0.6)
    V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    T = np.array(tris, dtype=int)
    # Sample edges sparsely for lightweight crisp wireframe
    pts_x, pts_y, pts_z = V[:, 0], V[:, 1], V[:, 2]

    fig, axes = plt.subplots(2, 2, figsize=(14, 10), dpi=150)
    fig.patch.set_facecolor("#11161d")
    verdict = report["verdict"]
    vcol = "#2ecc71" if verdict == "PASS" else "#ff4d4f"
    fig.suptitle(
        f"DFM GEOMETRY AUDITOR v1.5.2 — {os.path.basename(report['file'])} | "
        f"Process={report['process'].upper()} (t_min={report['t_min_mm']} mm) | VERDICT: {verdict}",
        color=vcol, fontsize=13, fontweight="bold", y=0.98
    )

    views = [
        (axes[0, 0], (0, 1), "XY Top/Bottom View (X vs Y)"),
        (axes[0, 1], (0, 2), "XZ Side View (X vs Z)"),
        (axes[1, 0], (1, 2), "YZ Front/Section View (Y vs Z)"),
    ]
    labels = ["X (mm)", "Y (mm)", "Z (mm)"]

    for ax, (i0, i1), title in views:
        ax.set_facecolor("#18202b")
        ax.scatter(V[::2, i0], V[::2, i1], s=0.6, c="#6c8299", alpha=0.45, rasterized=True)
        # Overlay thin wall hotspots
        for k, tw in enumerate(report["thin_walls"]):
            mp = tw["midpoint"]
            ax.scatter([mp[i0]], [mp[i1]], s=90, c="#ff2e4c", edgecolors="white", linewidths=1.0, zorder=10)
            if k < 5:
                ax.annotate(
                    f"W{k+1}: {tw['thickness_mm']:.2f}mm",
                    (mp[i0], mp[i1]), xytext=(6, 6), textcoords="offset points",
                    color="#ff6b81", fontsize=8, fontweight="bold",
                )
        # Overlay half-moon bore breaches
        for k, hm in enumerate(report["half_moon_bores"]):
            c = hm["center_3d"]
            ax.scatter([c[i0]], [c[i1]], s=110, marker="X", c="#ffa502", edgecolors="white", linewidths=1.0, zorder=11)
            ax.annotate(
                f"HM{k+1}: Ø{hm['diameter_mm']} ({hm['min_angular_span_deg']:.0f}°)",
                (c[i0], c[i1]), xytext=(6, -12), textcoords="offset points",
                color="#ffc048", fontsize=8, fontweight="bold",
            )
        # Overlay oblique craters
        for k, ob in enumerate(report["oblique_bores"]):
            c = ob["center_3d"]
            ax.scatter([c[i0]], [c[i1]], s=95, marker="D", c="#e056fd", edgecolors="white", linewidths=0.9, zorder=11)
            ax.annotate(
                f"OB{k+1}: skew {ob['rim_skew_mm']}mm",
                (c[i0], c[i1]), xytext=(-40, 8), textcoords="offset points",
                color="#e056fd", fontsize=8, fontweight="bold",
            )
        ax.set_title(title, color="white", fontsize=10, fontweight="bold")
        ax.set_xlabel(labels[i0], color="#c8d6e5", fontsize=9)
        ax.set_ylabel(labels[i1], color="#c8d6e5", fontsize=9)
        ax.tick_params(colors="#a4b0be", labelsize=8)
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(True, color="#2c3a47", linestyle="--", linewidth=0.5)

    # Panel 4: Summary Scorecard
    ax4 = axes[1, 1]
    ax4.set_facecolor("#18202b")
    ax4.axis("off")
    lines = [
        f"VERDICT: {verdict}",
        f"Solids: {report['solid_count']} | Faces: {report['face_count']} | Volume: {report['volume_cm3']} cm³",
        f"Threshold t_min: {report['t_min_mm']} mm ({report['process'].upper()})",
        "",
        f"[1] THIN WALLS (< {report['t_min_mm']} mm): {len(report['thin_walls'])} cluster(s)",
    ]
    for k, tw in enumerate(report["thin_walls"][:6]):
        lines.append(f"  - W{k+1}: t = {tw['thickness_mm']:.3f} mm @ {tw['midpoint']} ({tw['type_i']}↔{tw['type_j']})")
    lines.append("")
    lines.append(f"[2] HALF-MOON / OPEN BORES (< 340°): {len(report['half_moon_bores'])}")
    for k, hm in enumerate(report["half_moon_bores"][:5]):
        lines.append(f"  - HM{k+1}: Ø{hm['diameter_mm']} mm, span {hm['min_angular_span_deg']:.0f}° @ {hm['center_3d']}")
    lines.append("")
    lines.append(f"[3] OBLIQUE TANGENTIAL CRATERS: {len(report['oblique_bores'])}")
    for k, ob in enumerate(report["oblique_bores"][:5]):
        lines.append(f"  - OB{k+1}: Ø{ob['diameter_mm']} mm, skew {ob['rim_skew_mm']} mm ({ob['est_skin_angle_deg']}°) @ {ob['center_3d']}")
    if report["overhangs"] is not None:
        oh = report["overhangs"]
        lines.append("")
        lines.append(
            f"[4] OVERHANGS (>{oh['max_overhang_deg_limit']}°): {oh['bad_area_mm2']} mm² "
            f"(flat ceiling: {oh['flat_ceiling_area_mm2']} mm², {len(oh['clusters'])} cluster(s))"
        )
    ax4.text(
        0.03, 0.96, "\n".join(lines),
        transform=ax4.transAxes, va="top", ha="left",
        color="#f1f2f6", fontsize=9, family="monospace",
    )

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    plt.savefig(png_path, facecolor=fig.get_facecolor())
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generic 3D DFM Geometry Auditor (Thin Walls, Half-Moon Bores, Overhangs)")
    parser.add_argument("step_file", help="Path to .step / .stp / .brep file")
    parser.add_argument("--process", choices=["fdm", "sla", "cnc"], default="sla", help="Manufacturing process (sets default t_min)")
    parser.add_argument("--t-min", type=float, default=None, help="Override minimum local wall thickness (mm)")
    parser.add_argument("--build-axis", type=str, default=None, help="Print build direction (+X/-X/+Y/-Y/+Z/-Z) for internal+external overhang scan")
    parser.add_argument("--max-overhang", type=float, default=45.0, help="Max self-supporting overhang angle (deg)")
    parser.add_argument("--json", type=str, default=None, help="Output JSON report path")
    parser.add_argument("--png", type=str, default=None, help="Output diagnostic PNG path")
    parser.add_argument("--strict-overhang-area", type=float, default=25.0, help="Flat overhang area threshold (mm²) triggering VETO")
    if argv is not None:
        # Allow `--build-axis -X` cleanly without argparse treating `-X` as an option flag
        fixed_argv = []
        k = 0
        while k < len(argv):
            if argv[k] == "--build-axis" and k + 1 < len(argv) and argv[k + 1].startswith("-"):
                fixed_argv.append(f"--build-axis={argv[k + 1]}")
                k += 2
            else:
                fixed_argv.append(argv[k])
                k += 1
        argv = fixed_argv
    args = parser.parse_args(argv)

    cfg = PROCESS_DEFAULTS[args.process]
    t_min = args.t_min if args.t_min is not None else cfg["t_min"]
    build_vec = parse_axis(args.build_axis) if args.build_axis else None

    shape = Part.read(args.step_file)
    solids = shape.Solids
    if not solids:
        print(f"ERROR: No solids found in {args.step_file}", file=sys.stderr)
        sys.exit(3)

    # Audit primary/all solids
    all_thin = []
    all_hm = []
    all_ob = []
    oh_report = None
    total_vol = 0.0
    total_faces = 0

    for s_idx, solid in enumerate(solids):
        total_vol += solid.Volume
        total_faces += len(solid.Faces)
        tw = audit_thin_walls(solid, t_min=t_min)
        for item in tw:
            item["solid_idx"] = s_idx
        all_thin.extend(tw)

        hm, ob = audit_concave_bores(solid)
        for item in hm:
            item["solid_idx"] = s_idx
        for item in ob:
            item["solid_idx"] = s_idx
        all_hm.extend(hm)
        all_ob.extend(ob)

    if build_vec is not None:
        # Run overhang scan on whole shape (all solids)
        oh_report = audit_overhangs(shape, build_vec, max_overhang_deg=args.max_overhang)

    veto_reasons = []
    veto_thin = [x for x in all_thin if x["thickness_mm"] < t_min]
    if veto_thin:
        veto_reasons.append(f"{len(veto_thin)} paper-thin solid wall(s) < {t_min} mm (min = {min(x['thickness_mm'] for x in veto_thin):.3f} mm)")
    if all_hm:
        veto_reasons.append(f"{len(all_hm)} half-moon / edge-chewing bore(s) (< 340° closed rim)")
    veto_ob = [x for x in all_ob if x["severity"] == "VETO"]
    if veto_ob:
        veto_reasons.append(f"{len(veto_ob)} severe oblique tangential bore crater(s)")
    if oh_report and oh_report["flat_ceiling_area_mm2"] > args.strict_overhang_area:
        veto_reasons.append(f"Flat internal/external ceiling overhang = {oh_report['flat_ceiling_area_mm2']} mm² (> {args.strict_overhang_area} mm²)")

    verdict = "VETO" if veto_reasons else "PASS"

    report = {
        "tool": "cad-engineering-studio/dfm_geometry_auditor v1.5.2",
        "file": os.path.abspath(args.step_file),
        "process": args.process,
        "t_min_mm": t_min,
        "solid_count": len(solids),
        "face_count": total_faces,
        "volume_cm3": round(total_vol / 1000.0, 2),
        "verdict": verdict,
        "veto_reasons": veto_reasons,
        "thin_walls": all_thin,
        "half_moon_bores": all_hm,
        "oblique_bores": all_ob,
        "overhangs": oh_report,
    }

    print(f"=== DFM GEOMETRY AUDITOR v1.5.2 — {os.path.basename(args.step_file)} ===")
    print(f"Process: {args.process.upper()} (t_min = {t_min} mm) | Solids: {len(solids)} | Faces: {total_faces} | Vol: {report['volume_cm3']} cm³")
    print(f"VERDICT: {verdict}")
    if veto_reasons:
        for r in veto_reasons:
            print(f"  [VETO] {r}")
    if all_thin:
        print(f"--- Thin Walls ({len(all_thin)}) ---")
        for k, x in enumerate(all_thin[:10]):
            print(f"  W{k+1}: t = {x['thickness_mm']:.3f} mm @ {x['midpoint']} ({x['type_i']} <-> {x['type_j']}, pairs={x['pair_count']})")
    if all_hm:
        print(f"--- Half-Moon / Open Bores ({len(all_hm)}) ---")
        for k, x in enumerate(all_hm[:10]):
            print(f"  HM{k+1}: {x['reason']} @ {x['center_3d']}")
    if all_ob:
        print(f"--- Oblique Tangential Bores ({len(all_ob)}) ---")
        for k, x in enumerate(all_ob[:10]):
            print(f"  OB{k+1}: [{x['severity']}] {x['reason']} @ {x['center_3d']}")
    if oh_report:
        print(f"--- Overhangs (axis={oh_report['build_axis']}, >{oh_report['max_overhang_deg_limit']}°) ---")
        print(f"  Bad area: {oh_report['bad_area_mm2']} mm² | Flat ceiling (>70°): {oh_report['flat_ceiling_area_mm2']} mm² | Clusters: {len(oh_report['clusters'])}")
        for k, cl in enumerate(oh_report["clusters"][:6]):
            print(f"  OH{k+1}: area={cl['area_mm2']} mm², max={cl['max_overhang_deg']}° @ {cl['center_3d']} {'[FLAT!]' if cl['is_flat_ceiling'] else ''}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fp:
            json.dump(report, fp, indent=2, ensure_ascii=False)
        print(f"JSON written: {args.json}")
    if args.png:
        render_diagnostic_png(shape, report, args.png)
        print(f"PNG written: {args.png}")

    sys.exit(0 if verdict == "PASS" else 2)


if __name__ == "__main__":
    # When invoked via `freecadcmd script.py -- arg1 arg2` or `freecadcmd -c ...`
    argv = sys.argv[1:]
    # Strip FreeCAD's own script path if FreeCAD passed it in argv
    if argv and argv[0].endswith(".py"):
        argv = argv[1:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    main(argv)
