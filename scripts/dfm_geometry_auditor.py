#!/usr/bin/env python3
"""
CAD Engineering Studio — Generic 3D DFM Geometry Auditor (v2.3.2 — Physical Layer-by-Layer Slicer + Supported Island Zones + Horizontal Edge Waivers + Hardened CR & Flat-Cluster Checks)
=================================================================
100% generic, part-agnostic B-Rep + mesh geometric auditor runnable directly via
FreeCAD Python (`AppRun python dfm_geometry_auditor.py <part.step> ...`).

Automatically detects WITHOUT any prior knowledge of the part:
  1. PAPER-THIN SOLID WALLS / BRIDGES / FLOATING FINS (Edge-only adjacency B-Rep
     opposing-face distance + inward-normal ray thickness probe for self-thin or
     vertex-sharing fins/slabs):
       - Flags any solid ligament/slab t < t_min (2.0 mm FDM / 1.8 mm SLA / 1.5 mm CNC)
       - Zero false positives on chamfers/fillets or shallow <1.6 mm gasket groove walls.
  2. MICRO AIR-GAP SLITS / UN-MERGED BOOLEAN NEAR-MISSES (0.01 < gap < 0.80 mm):
       - Detects opposing outward faces inside ONE solid separated by a hairline air gap
         (< 0.80 mm) — catches floating un-fused strips/bars & SLA resin-trapping slits!
  3. ACUTE KNIFE-EDGE SOLID SLIVERS & BOOLEAN-GRAZE PINCH CREVICES (< 22° dihedral):
       - Detects razor-thin solid triangles/wedges (< 22° solid interior angle) AND
         acute grazing crevices (< 22° air wedge) along edges >= 3.0 mm!
  4. HALF-MOON / EDGE-CHEWING HOLES & OBLIQUE TANGENTIAL BORES (Exact OCCT analysis):
       - Concave bores (R in [0.8, 12.0] mm) with angular span < 340° or skew/D > 0.45.
  5. 100% INTERNAL + EXTERNAL PRINT OVERHANG SCANNER (--build-axis or --plan):
       - Scans EVERY triangle (internal cavities + external skin), flagging overhanging
         areas (> 45°) and flat floating ceilings (> 70°, VETO > 25 mm²).
  6. ABRUPT PLANAR OVERHANG LEDGE / BOSS-START DETECTOR (Exact OCCT Plane scan):
       - Catches ANY sudden horizontal/steep planar ledge starting in mid-air
         (>= 65° & area >= 6.0 mm² OR >= 52° & area >= 25.0 mm²) — ZERO abrupt boss starts!
  7. CNC 2D PLATE / SIMPLE SHEET-METAL AUDITOR (v1.8.2 — ZERO 5-Axis Sculptures!):
       - For `process == "cnc"` (unless `cnc_3d_allowed: true`), verifies exact 2D flat
         plate (`max_bends=0`) or single simple straight bend (`max_bends=1`) of uniform
         thickness `<= max_plate_thickness_mm` (default 3.5 mm), rejecting 3D steps,
         lateral Z-jogs, multi-bends and non-developable 3D faces!
  8. SINGLE SOURCE OF TRUTH (--plan print_manufacturing_plan.json):
       - Automatically resolves official process, build_axis & supports_policy per part
         and VETOes unregistered parts!
       - Supports strictly bounded, CR-traceable `supported_island_zones` ONLY when
         `supports_policy == "SUPPORTS_ALLOWED"` AND `human_approved_waiver: true`:
         each zone requires `human_approved: true`, non-empty `cr_id` (verified in
         `specs/CHANGE_REQUESTS.json` via `--specs-dir` or up to 4 parent dirs; when
         no `specs/CHANGE_REQUESTS.json` exists, non-empty `rationale` is required),
         `max_area_mm2 <= 300.0`, `tolerance_mm <= 2.0`, and explicit spatial bounds
         (`bbox_mm: [x0,y0,z0,x1,y1,z1]` and/or `axis_range_mm: [min,max]` with
         optional `xy_bbox_mm: [x0,y0,x1,y1]` / `center_mm: [x,y,z]` + `radius_mm`).
  9. DIAGNOSTIC REPORT (JSON + Exit Code 0=PASS / 2=VETO + 4-Panel Hotspot PNG).

Usage:
  PYTHONPATH=/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/usr/lib \\
    /home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/AppRun python \\
    dfm_geometry_auditor.py part.step --plan print_manufacturing_plan.json --json out.json --png out.png
"""

import argparse
import json
import math
import os
import re
import sys
from collections import defaultdict

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
try:
    from occt_backend import FreeCAD, Part  # Pure Python OpenCASCADE (OCP, zero FreeCAD)
    OCCT_BACKEND_NAME = "pure-OCP"
except ImportError:
    import FreeCAD
    import Part
    OCCT_BACKEND_NAME = "FreeCAD-OCCT"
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
    """Build vertex+edge adjacency for distToShape (since vertex-sharing pairs
    always return dist=0.0 in distToShape and waste OCCT time on BSplines — thin
    vertex-sharing fins/slits are caught in <0.4s by the mesh ray-cast probe!),
    AND return exact edge_to_faces + edge_objs for dihedral knife-sliver checks."""
    faces = solid.Faces
    n = len(faces)
    adj = [set([i]) for i in range(n)]

    edge_to_faces = defaultdict(list)
    vert_to_faces = defaultdict(list)
    edge_objs = {}
    for idx, f in enumerate(faces):
        for e in f.Edges:
            c = e.CenterOfMass
            ekey = (round(c.x, 3), round(c.y, 3), round(c.z, 3), round(e.Length, 3))
            if idx not in edge_to_faces[ekey]:
                edge_to_faces[ekey].append(idx)
            if ekey not in edge_objs:
                edge_objs[ekey] = e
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
    return adj, edge_to_faces, edge_objs


def bb_intersects_expanded(bb1, bb2, pad):
    return (
        bb1.XMin - pad <= bb2.XMax and bb1.XMax + pad >= bb2.XMin
        and bb1.YMin - pad <= bb2.YMax and bb1.YMax + pad >= bb2.YMin
        and bb1.ZMin - pad <= bb2.ZMax and bb1.ZMax + pad >= bb2.ZMin
    )


def _cluster_spatial(raw_hits, key_val, radius=4.5):
    raw_hits.sort(key=lambda h: h[key_val])
    clusters = []
    for h in raw_hits:
        mp = np.array(h["midpoint"])
        merged = False
        for c in clusters:
            if np.linalg.norm(mp - np.array(c["midpoint"])) < radius:
                c["pair_count"] += 1
                if h[key_val] < c[key_val]:
                    cnt = c["pair_count"]
                    c.update(h)
                    c["pair_count"] = cnt
                merged = True
                break
        if not merged:
            hc = dict(h)
            hc["pair_count"] = 1
            clusters.append(hc)
    return clusters


def _ray_cast_mesh(origins, dirs, V, T, max_dist):
    """
    Fast vectorized NumPy Möller-Trumbore ray-triangle hit distance (returns nearest t in (0.02, max_dist) per ray, or np.inf).
    Pre-filters triangles against each ray's segment AABB so 1000 rays x 30k tris runs in ~0.4s!
    """
    p0 = V[T[:, 0]]
    p1 = V[T[:, 1]]
    p2 = V[T[:, 2]]
    e1 = p1 - p0
    e2 = p2 - p0
    tri_min = np.minimum(np.minimum(p0, p1), p2)
    tri_max = np.maximum(np.maximum(p0, p1), p2)
    # Triangle outward unit normals (for hit normal check)
    cross_t = np.cross(e1, e2)
    area2 = np.linalg.norm(cross_t, axis=1)
    tri_n = np.divide(cross_t, np.maximum(area2[:, None], 1e-12))

    n_rays = len(origins)
    best_t = np.full(n_rays, np.inf, dtype=float)
    best_cos = np.zeros(n_rays, dtype=float)
    eps = 1e-7
    for r_idx in range(n_rays):
        o = origins[r_idx]
        d = dirs[r_idx]
        end = o + d * max_dist
        rmin = np.minimum(o, end) - 0.05
        rmax = np.maximum(o, end) + 0.05
        mask = (
            (tri_max[:, 0] >= rmin[0]) & (tri_min[:, 0] <= rmax[0])
            & (tri_max[:, 1] >= rmin[1]) & (tri_min[:, 1] <= rmax[1])
            & (tri_max[:, 2] >= rmin[2]) & (tri_min[:, 2] <= rmax[2])
        )
        cidx = np.where(mask)[0]
        if cidx.size == 0:
            continue
        ce1 = e1[cidx]
        ce2 = e2[cidx]
        cp0 = p0[cidx]
        h = np.cross(d, ce2)
        a = np.einsum("ij,ij->i", ce1, h)
        valid = np.abs(a) > eps
        if not np.any(valid):
            continue
        cidx = cidx[valid]; ce1 = ce1[valid]; ce2 = ce2[valid]; cp0 = cp0[valid]; h = h[valid]; a = a[valid]
        f = 1.0 / a
        s = o - cp0
        u = f * np.einsum("ij,ij->i", s, h)
        valid = (u >= -1e-4) & (u <= 1.0 + 1e-4)
        if not np.any(valid):
            continue
        cidx = cidx[valid]; ce1 = ce1[valid]; ce2 = ce2[valid]; s = s[valid]; f = f[valid]; u = u[valid]
        q = np.cross(s, ce1)
        v = f * (q @ d)
        valid = (v >= -1e-4) & (u + v <= 1.0 + 1e-4)
        if not np.any(valid):
            continue
        cidx = cidx[valid]; ce2 = ce2[valid]; q = q[valid]; f = f[valid]
        t = f * np.einsum("ij,ij->i", ce2, q)
        valid = (t > 0.03) & (t < max_dist)
        if not np.any(valid):
            continue
        t_v = t[valid]
        c_v = cidx[valid]
        kmin = int(np.argmin(t_v))
        best_t[r_idx] = float(t_v[kmin])
        best_cos[r_idx] = float(tri_n[c_v[kmin]] @ d)
    return best_t, best_cos


def audit_thin_walls_and_slits(solid, t_min, slit_max=0.80, t_veto_hard=None, min_face_area=0.15):
    """
    Fast & Exact OCCT B-Rep + Mesh Ray-Cast auditor (v1.6.0):
      A. PAPER-THIN SOLID WALLS / BRIDGES (Exact B-Rep non-adjacent face distance +
         fast normal prefilter BEFORE solid.isInside).
      B. MICRO AIR-GAP SLITS / FLOATING UN-MERGED STRIPS (0.01 < gap < slit_max across air
         inside ONE solid — catches un-fused floating bars & SLA capillary resin traps!).
      C. VECTORIZED MESH RAY-CAST THICKNESS & SLIT PROBE from every face interior point
         (>= 0.85 mm from face boundary edges) along -n_out (inward thickness) and +n_out
         (outward micro-slit), verified with exact OCCT solid.isInside on hits ONLY!
    """
    if t_veto_hard is None:
        t_veto_hard = t_min
    faces = solid.Faces
    n = len(faces)
    adj, edge_to_faces, edge_objs = get_face_adjacency(solid)
    bbs = [f.BoundBox for f in faces]
    areas = np.array([f.Area for f in faces], dtype=float)

    # Precompute cheap raw face normals at UV center (no isInside!) for fast rejection
    search_pad = max(t_min, slit_max)
    mins = np.array([[b.XMin, b.YMin, b.ZMin] for b in bbs], dtype=float)
    maxs = np.array([[b.XMax, b.YMax, b.ZMax] for b in bbs], dtype=float)
    valid_f = areas >= min_face_area
    ov_x = (mins[:, 0:1] - search_pad <= maxs[:, 0:1].T) & (maxs[:, 0:1] + search_pad >= mins[:, 0:1].T)
    ov_y = (mins[:, 1:2] - search_pad <= maxs[:, 1:2].T) & (maxs[:, 1:2] + search_pad >= mins[:, 1:2].T)
    ov_z = (mins[:, 2:3] - search_pad <= maxs[:, 2:3].T) & (maxs[:, 2:3] + search_pad >= mins[:, 2:3].T)
    cand_mat = np.triu(ov_x & ov_y & ov_z & (valid_f[:, None] & valid_f[None, :]), k=1)
    ii, jj = np.where(cand_mat)

    raw_thin = []
    raw_slits = []
    # Precompute surface class names & BSpline trim flags so we skip slow BSpline/NURBS-trimmed
    # OCCT distToShape pairs (audited 100x faster & densely by the 5-point mesh ray-cast below!)
    s_types = [f.Surface.__class__.__name__ for f in faces]
    has_bspline_trim = [
        (s_types[k] == "BSplineSurface")
        or any(e.Curve.__class__.__name__ == "BSplineCurve" for e in faces[k].Edges)
        for k in range(n)
    ]
    for i, j in zip(ii.tolist(), jj.tolist()):
        if j in adj[i]:
            continue
        if has_bspline_trim[i] or has_bspline_trim[j]:
            continue
        try:
            dist, pts, _ = faces[i].distToShape(faces[j])
        except Exception:
            continue
        if dist <= 0.005 or dist >= search_pad:
            continue
        p_i, p_j = pts[0]
        vec = p_j - p_i
        L = vec.Length
        if L <= 0.005 or L >= search_pad:
            continue
        vdir = FreeCAD.Vector(vec.x / L, vec.y / L, vec.z / L)
        # Fast normal prefilter BEFORE any solid.isInside() call!
        ni_raw = outward_normal(faces[i], p_i, solid=None)
        nj_raw = outward_normal(faces[j], p_j, solid=None)
        if ni_raw is None or nj_raw is None:
            continue
        d1_r = ni_raw.dot(vdir)
        d2_r = nj_raw.dot(vdir * -1.0)
        # Must either both oppose vdir (thin solid wall) OR both face vdir (air slit)
        is_thin_cand = (d1_r < -0.35 and d2_r < -0.35 and L < t_min and L > 0.01)
        is_slit_cand = (d1_r > 0.45 and d2_r > 0.45 and L < slit_max and areas[i] >= 1.0 and areas[j] >= 1.0)
        if not (is_thin_cand or is_slit_cand):
            continue

        mid = FreeCAD.Vector(
            0.5 * (p_i.x + p_j.x),
            0.5 * (p_i.y + p_j.y),
            0.5 * (p_i.z + p_j.z),
        )
        try:
            mid_in = solid.isInside(mid, 1e-4, False)
        except Exception:
            continue

        if mid_in and is_thin_cand:
            q1 = p_i + vec * 0.25
            q3 = p_i + vec * 0.75
            try:
                if not (solid.isInside(q1, 1e-4, False) and solid.isInside(q3, 1e-4, False)):
                    continue
            except Exception:
                continue
            raw_thin.append({
                "thickness_mm": round(L, 3),
                "midpoint": [round(mid.x, 2), round(mid.y, 2), round(mid.z, 2)],
                "p1": [round(p_i.x, 2), round(p_i.y, 2), round(p_i.z, 2)],
                "p2": [round(p_j.x, 2), round(p_j.y, 2), round(p_j.z, 2)],
                "face_i": i,
                "face_j": j,
                "type_i": faces[i].Surface.__class__.__name__,
                "type_j": faces[j].Surface.__class__.__name__,
                "opposing_cos": round(ni_raw.dot(nj_raw), 3),
                "source": "brep_pair",
                "severity": "VETO" if L < t_veto_hard else "WARN",
            })
        elif (not mid_in) and is_slit_cand:
            q1 = p_i + vec * 0.25
            q3 = p_i + vec * 0.75
            try:
                if solid.isInside(q1, 1e-4, False) or solid.isInside(q3, 1e-4, False):
                    continue
            except Exception:
                continue
            raw_slits.append({
                "gap_mm": round(L, 3),
                "midpoint": [round(mid.x, 2), round(mid.y, 2), round(mid.z, 2)],
                "p1": [round(p_i.x, 2), round(p_i.y, 2), round(p_i.z, 2)],
                "p2": [round(p_j.x, 2), round(p_j.y, 2), round(p_j.z, 2)],
                "face_i": i,
                "face_j": j,
                "type_i": faces[i].Surface.__class__.__name__,
                "type_j": faces[j].Surface.__class__.__name__,
                "facing_cos": round(ni_raw.dot(nj_raw), 3),
                "severity": "VETO",
                "reason": f"Micro air-gap slit ({L:.3f} mm < {slit_max} mm) between non-adjacent faces — un-merged floating patch / SLA resin trap!",
            })

    # C. Fast vectorized mesh ray-cast probe from every face interior point (v2.1.0):
    #    - Standard wall check (`t_razor <= ti < t_min`): interior margin 0.85 mm (zero false positives on chamfers/gaskets)
    #    - Parallel razor-blade / paper-thin flange check (`0.02 < ti < t_razor`, `cos_in > 0.88`):
    #      probes narrower faces down to area >= 1.5 mm² & width >= 0.70 mm with 0.25 mm edge margin
    #      so 0.10–0.50 mm boolean razor slivers/flanges can NEVER slip through!
    verts, tris = solid.tessellate(0.25)
    if tris:
        V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
        T = np.array(tris, dtype=int)
        edge_margin_min = 0.85  # Standard margin (ignores chamfers & 1.25 mm shallow EPDM gasket sidewalls)
        razor_margin_min = 0.25  # Tight margin strictly for parallel razor sheets (cos_in > 0.88, t < t_razor)
        t_razor = min(0.60, 0.65 * t_min)
        ray_meta = []
        ray_orig = []
        ray_n_out = []
        for idx, f in enumerate(faces):
            if areas[idx] < 1.5:
                continue
            bb = bbs[idx]
            dims_sorted = sorted([bb.XLength, bb.YLength, bb.ZLength])
            if dims_sorted[1] < 2.0 * razor_margin_min:
                continue
            is_narrow_face = (areas[idx] < 4.0) or (dims_sorted[1] < 2.0 * edge_margin_min)
            try:
                u0, u1, v0, v1 = f.ParameterRange
                if not all(math.isfinite(x) for x in (u0, u1, v0, v1)):
                    continue
                # 5-point interior sampling on BSplines/BSpline-trimmed/large faces, 3-point on narrow faces, 1-point center otherwise
                if has_bspline_trim[idx] or areas[idx] > 40.0:
                    uv_list = [
                        (0.5 * (u0 + u1), 0.5 * (v0 + v1)),
                        (0.25 * u0 + 0.75 * u1, 0.25 * v0 + 0.75 * v1),
                        (0.75 * u0 + 0.25 * u1, 0.25 * v0 + 0.75 * v1),
                        (0.25 * u0 + 0.75 * u1, 0.75 * v0 + 0.25 * v1),
                        (0.75 * u0 + 0.25 * u1, 0.75 * v0 + 0.25 * v1),
                    ]
                elif is_narrow_face or areas[idx] >= 6.0:
                    uv_list = [
                        (0.5 * (u0 + u1), 0.5 * (v0 + v1)),
                        (0.25 * u0 + 0.75 * u1, 0.5 * (v0 + v1)),
                        (0.75 * u0 + 0.25 * u1, 0.5 * (v0 + v1)),
                    ]
                else:
                    uv_list = [(0.5 * (u0 + u1), 0.5 * (v0 + v1))]
                for uu, vv in uv_list:
                    if not f.isPartOfDomain(uu, vv):
                        continue
                    p = f.valueAt(uu, vv)
                    n_out = outward_normal(f, p, solid=None)
                    if n_out is None:
                        continue
                    ray_meta.append((idx, f, p, n_out, is_narrow_face))
                    ray_orig.append([p.x, p.y, p.z])
                    ray_n_out.append([n_out.x, n_out.y, n_out.z])
            except Exception:
                continue

        if ray_orig:
            O = np.array(ray_orig, dtype=float)
            N = np.array(ray_n_out, dtype=float)
            # 1) Inward rays along -N (thin solid walls/fins & parallel razor blades)
            t_in, cos_in = _ray_cast_mesh(O, -N, V, T, t_min - 0.04)
            # 2) Outward rays along +N (floating micro air-gap slits)
            t_out, cos_out = _ray_cast_mesh(O, N, V, T, slit_max)

            for k_r, (idx, f, p, n_out, is_narrow_face) in enumerate(ray_meta):
                ti = float(t_in[k_r])
                to = float(t_out[k_r])
                is_parallel_razor = (0.02 < ti < t_razor) and (cos_in[k_r] > 0.88)
                is_std_thin = (not is_narrow_face) and (ti < t_min - 0.04) and (cos_in[k_r] > 0.35)
                if is_parallel_razor or is_std_thin:
                    # Verify interior margin & exact OCCT solid membership ONLY on hits!
                    try:
                        d_edge, _, _ = Part.Vertex(p).distToShape(f.OuterWire)
                        req_margin = razor_margin_min if is_parallel_razor else edge_margin_min
                        if d_edge < req_margin:
                            continue
                        n_in = n_out * -1.0
                        if (solid.isInside(p + n_in * (0.5 * ti), 1e-4, False)
                                and not solid.isInside(p + n_in * (ti + 0.12), 1e-4, False)
                                and not solid.isInside(p + n_out * 0.12, 1e-4, False)):
                            p_mid = p + n_in * (0.5 * ti)
                            p_ex = p + n_in * ti
                            raw_thin.append({
                                "thickness_mm": round(ti, 3),
                                "midpoint": [round(p_mid.x, 2), round(p_mid.y, 2), round(p_mid.z, 2)],
                                "p1": [round(p.x, 2), round(p.y, 2), round(p.z, 2)],
                                "p2": [round(p_ex.x, 2), round(p_ex.y, 2), round(p_ex.z, 2)],
                                "face_i": idx,
                                "face_j": -1,
                                "type_i": f.Surface.__class__.__name__,
                                "type_j": "mesh_ray_razor" if is_parallel_razor else "mesh_ray",
                                "opposing_cos": round(-cos_in[k_r], 3),
                                "source": "razor_blade_ray" if is_parallel_razor else "inward_ray",
                                "severity": "VETO" if (is_parallel_razor or ti < t_veto_hard) else "WARN",
                            })
                    except Exception:
                        pass
                if (not is_narrow_face) and to < slit_max and cos_out[k_r] < -0.45:
                    try:
                        if not solid.isInside(p + n_out * (0.5 * to), 1e-4, False):
                            p_mid = p + n_out * (0.5 * to)
                            p_ex = p + n_out * to
                            raw_slits.append({
                                "gap_mm": round(to, 3),
                                "midpoint": [round(p_mid.x, 2), round(p_mid.y, 2), round(p_mid.z, 2)],
                                "p1": [round(p.x, 2), round(p.y, 2), round(p.z, 2)],
                                "p2": [round(p_ex.x, 2), round(p_ex.y, 2), round(p_ex.z, 2)],
                                "face_i": idx,
                                "face_j": -1,
                                "type_i": f.Surface.__class__.__name__,
                                "type_j": "mesh_ray",
                                "facing_cos": round(cos_out[k_r], 3),
                                "severity": "VETO",
                                "reason": f"Micro air-gap slit ({to:.3f} mm < {slit_max} mm) — floating strip / SLA resin trap!",
                            })
                    except Exception:
                        pass

        # D. Vectorized Triangle-Centroid Parallel Razor-Blade Probe (v2.1.0):
        #    Sparse 5-point UV sampling misses localized 0.10–0.50 mm boolean flanges/blades
        #    sitting on large faces! Probing mesh triangle centroids (area >= 0.50 mm², strictly
        #    parallel opposing faces cos_in > 0.90, thickness < t_razor, exact OCCT isInside)
        #    catches every localized paper-thin blade with zero false positives on clean airfoils.
        try:
            tp0, tp1, tp2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
            tcr = np.cross(tp1 - tp0, tp2 - tp0)
            tlens = np.linalg.norm(tcr, axis=1)
            tareas = 0.5 * tlens
            tvalid = tareas >= 0.15
            if np.any(tvalid):
                C_tri = (tp0[tvalid] + tp1[tvalid] + tp2[tvalid]) / 3.0
                N_tri = tcr[tvalid] / tlens[tvalid][:, None]
                if len(C_tri) > 4500:
                    sub_idx = np.linspace(0, len(C_tri) - 1, 4500, dtype=int)
                    C_tri, N_tri = C_tri[sub_idx], N_tri[sub_idx]
                tr_in, tr_cos = _ray_cast_mesh(C_tri, -N_tri, V, T, t_razor)
                razor_hits = np.where((tr_in > 0.02) & (tr_in < t_razor) & (tr_cos > 0.88))[0]
                for rk in razor_hits:
                    rp = FreeCAD.Vector(float(C_tri[rk, 0]), float(C_tri[rk, 1]), float(C_tri[rk, 2]))
                    rn = FreeCAD.Vector(float(N_tri[rk, 0]), float(N_tri[rk, 1]), float(N_tri[rk, 2]))
                    rti = float(tr_in[rk])
                    if (solid.isInside(rp - rn * (0.5 * rti), 1e-4, False)
                            and not solid.isInside(rp - rn * (rti + 0.10), 1e-4, False)
                            and not solid.isInside(rp + rn * 0.10, 1e-4, False)):
                        rpm = rp - rn * (0.5 * rti)
                        rpe = rp - rn * rti
                        raw_thin.append({
                            "thickness_mm": round(rti, 3),
                            "midpoint": [round(rpm.x, 2), round(rpm.y, 2), round(rpm.z, 2)],
                            "p1": [round(rp.x, 2), round(rp.y, 2), round(rp.z, 2)],
                            "p2": [round(rpe.x, 2), round(rpe.y, 2), round(rpe.z, 2)],
                            "face_i": -1,
                            "face_j": -1,
                            "type_i": "mesh_triangle",
                            "type_j": "mesh_ray_razor",
                            "opposing_cos": round(-float(tr_cos[rk]), 3),
                            "source": "razor_blade_ray",
                            "severity": "VETO",
                        })
        except Exception:
            pass

    thin_clusters = _cluster_spatial(raw_thin, "thickness_mm", radius=4.5)
    slit_clusters = _cluster_spatial(raw_slits, "gap_mm", radius=4.5)
    return thin_clusters, slit_clusters, edge_to_faces, edge_objs


def audit_knife_edge_slivers(solid, edge_to_faces, edge_objs, max_wedge_deg=22.0, min_edge_len=3.0):
    """
    Exact OCCT B-Rep dihedral sliver detector (v1.6.0):
    Scans every shared edge (length >= min_edge_len) between 2 faces (Area >= 1.5 mm²).
    Flags:
      - CONVEX KNIFE-EDGE SOLID WEDGE (interior solid angle < max_wedge_deg):
        paper-thin protruding triangle / razor plastic edge that breaks or fails to print.
      - CONCAVE ACUTE PINCH CREVICE (air wedge < max_wedge_deg):
        boolean graze where two surfaces barely intersect at an acute sliver angle
        (resin trap / severe stress riser).
    """
    faces = solid.Faces
    cos_limit = -math.cos(math.radians(max_wedge_deg))  # e.g. -0.9272 for 22 deg
    raw_knives = []

    for ekey, flist in edge_to_faces.items():
        if len(flist) != 2:
            continue
        i, j = flist[0], flist[1]
        fi, fj = faces[i], faces[j]
        if fi.Area < 1.5 or fj.Area < 1.5:
            continue
        e = edge_objs[ekey]
        if e.Length < min_edge_len:
            continue
        try:
            t0, t1 = e.FirstParameter, e.LastParameter
            tm = 0.5 * (t0 + t1)
            p_e = e.valueAt(tm)
            tang = e.tangentAt(tm)
            if tang.Length < 1e-9:
                continue
            tang.normalize()
        except Exception:
            continue

        # FAST PREFILTER (0 isInside calls!): FreeCAD face.normalAt is already outward-oriented,
        # so smooth/tangent edges have dot ≈ +1.0 and are rejected instantly (99.5% filtered out!).
        n1_raw = outward_normal(fi, p_e, solid=None)
        n2_raw = outward_normal(fj, p_e, solid=None)
        if n1_raw is None or n2_raw is None:
            continue
        if n1_raw.dot(n2_raw) > cos_limit:
            continue

        # Only on the ~2% candidate sharp/tangent edges, verify exact outward orientation!
        def face_normal_near_edge(face, pt_edge, n_raw):
            to_c = face.CenterOfMass - pt_edge
            to_c = to_c - tang * to_c.dot(tang) - n_raw * to_c.dot(n_raw)
            if to_c.Length > 1e-4:
                to_c.normalize()
                p_in = pt_edge + to_c * min(0.25, 0.25 * math.sqrt(face.Area))
                n_check = outward_normal(face, p_in, solid=solid)
                if n_check is not None:
                    return n_check
            return outward_normal(face, pt_edge, solid=solid)

        n1 = face_normal_near_edge(fi, p_e, n1_raw)
        n2 = face_normal_near_edge(fj, p_e, n2_raw)
        if n1 is None or n2 is None:
            continue
        dot_n = max(-1.0, min(1.0, n1.dot(n2)))
        if dot_n > cos_limit:
            continue

        # Dihedral angle between face planes is small (< max_wedge_deg)!
        wedge_deg = math.degrees(math.acos(-dot_n))
        # Distinguish convex solid knife-edge vs concave air pinch-crevice:
        # In-plane direction into both faces near the edge:
        v_in1 = fi.CenterOfMass - p_e
        v_in1 = v_in1 - tang * v_in1.dot(tang)
        v_in2 = fj.CenterOfMass - p_e
        v_in2 = v_in2 - tang * v_in2.dot(tang)
        if v_in1.Length < 1e-4 or v_in2.Length < 1e-4:
            continue
        v_in1.normalize(); v_in2.normalize()
        bis = v_in1 + v_in2
        if bis.Length < 1e-4:
            continue
        bis.normalize()
        try:
            probe_in = solid.isInside(p_e + bis * 0.35, 1e-4, False)
        except Exception:
            continue
        kind = "convex_knife_wedge" if probe_in else "concave_pinch_crevice"
        raw_knives.append({
            "wedge_deg": round(wedge_deg, 1),
            "edge_length_mm": round(e.Length, 2),
            "kind": kind,
            "midpoint": [round(p_e.x, 2), round(p_e.y, 2), round(p_e.z, 2)],
            "face_i": i,
            "face_j": j,
            "type_i": fi.Surface.__class__.__name__,
            "type_j": fj.Surface.__class__.__name__,
            "severity": "VETO",
            "reason": f"Acute {kind.replace('_', ' ')} ({wedge_deg:.1f}° < {max_wedge_deg}°, L={e.Length:.1f} mm) — razor sliver / boolean graze!",
        })

    return _cluster_spatial(raw_knives, "wedge_deg", radius=5.0)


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

        # Axial height range of the face along canonical axis origin c_proj
        # (Using c_proj instead of per-face center prevents merging coaxial opposite bores!)
        hs = [(p - c_proj).dot(adir) for p in pts_sample]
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
                h_vals = [(p - c_proj).dot(adir) for p in non_axial_pts]
                # If face has 2 rims separated in h, inspect each rim independently!
                # Check edge-by-edge skew for every non-line edge (the curve of intersection with outer skin!)
                for e in w.Edges:
                    if e.Curve.__class__.__name__ == "Line":
                        continue
                    try:
                        ep = e.discretize(24)
                    except Exception:
                        continue
                    eh = [(p - c_proj).dot(adir) for p in ep]
                    if eh:
                        skew = max(eh) - min(eh)
                        if skew > max_closed_loop_skew:
                            max_closed_loop_skew = skew

        # Also check exact angular distribution at mid-height slice (handles trimmed faces where u1-u0 is still 2*pi!)
        mid_pt_axis = c_proj + adir * (0.5 * (h_min + h_max))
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
        c_proj = rep["c_proj"]
        n_bins = 36
        slice_spans = []
        for frac in (0.20, 0.50, 0.80):
            h_s = h0 + frac * h_total
            p_ax = c_proj + adir * h_s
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
        p_mid = c_proj + adir * (0.5 * (h0 + h1))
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
        return {
            "bad_triangles": 0,
            "bad_area_mm2": 0.0,
            "flat_ceiling_area_mm2": 0.0,
            "max_flat_cluster_mm2": 0.0,
            "flat_clusters_count": 0,
            "clusters": [],
        }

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

    flat_only = [c for c in clusters if c["is_flat_ceiling"]]
    max_flat_cluster_mm2 = round(max((c["area_mm2"] for c in flat_only), default=0.0), 2)
    flat_clusters_count = len(flat_only)

    top_clusters = list(clusters[:15])
    seen_ids = {id(c) for c in top_clusters}
    for c in flat_only[:5]:
        if id(c) not in seen_ids:
            top_clusters.append(c)
            seen_ids.add(id(c))

    return {
        "build_axis": [round(float(u[0]), 2), round(float(u[1]), 2), round(float(u[2]), 2)],
        "max_overhang_deg_limit": max_overhang_deg,
        "bad_triangles": int(len(bad_idx)),
        "bad_area_mm2": round(bad_area, 2),
        "flat_ceiling_area_mm2": round(flat_area, 2),
        "max_flat_cluster_mm2": max_flat_cluster_mm2,
        "flat_clusters_count": flat_clusters_count,
        "clusters": top_clusters,
    }


def audit_fdm_bed_contact(shape, build_axis, tol_z=0.25, slice_z=0.35):
    """
    Exact B-Rep + tessellated build-plate contact check along `build_axis` (v1.8.4).
    Catches tilted FDM parts balancing on a single vertex or knife-edge (0.0 mm² flat contact)
    that would detach mid-print without a full raft/support forest.
    """
    if build_axis is None:
        return None
    u = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    u /= np.linalg.norm(u)
    ref = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    e1 = np.cross(u, ref); e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1); e2 /= np.linalg.norm(e2)

    verts, _ = shape.tessellate(0.25)
    if not verts:
        return None
    V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    proj = V @ u
    z_min = float(np.min(proj))

    bed_planar_area = 0.0
    for f in shape.Faces:
        if not isinstance(f.Surface, Part.Plane):
            continue
        n = f.Surface.Axis
        if f.Orientation == "Reversed":
            n = n * (-1.0)
        dot = float(n.x * u[0] + n.y * u[1] + n.z * u[2])
        if dot < -0.985:
            c = f.CenterOfMass
            cz = float(c.x * u[0] + c.y * u[1] + c.z * u[2])
            if abs(cz - z_min) <= tol_z:
                bed_planar_area += float(f.Area)

    near = V[proj <= z_min + slice_z]
    if len(near) > 0:
        s1 = float(np.max(near @ e1) - np.min(near @ e1))
        s2 = float(np.max(near @ e2) - np.min(near @ e2))
    else:
        s1, s2 = 0.0, 0.0
    return {
        "z_min_mm": round(z_min, 3),
        "bed_planar_area_mm2": round(bed_planar_area, 2),
        "bed_slice_span_mm": [round(min(s1, s2), 2), round(max(s1, s2), 2)],
        "bed_slice_verts": int(len(near)),
    }


def audit_abrupt_planar_overhangs(
    shape,
    build_axis,
    flat_deg=65.0,
    flat_min_area=6.0,
    steep_deg=52.0,
    steep_min_area=25.0,
    plate_tol=0.8,
):
    """
    Exact B-Rep planar overhang scanner along `build_axis` (v1.8.1 SLA/FDM).
    Catches ANY abrupt flat/steep planar ledge, internal boss start, or shelf
    starting suddenly in mid-air away from the build plate (proj > z_min + plate_tol):
      - Rule 6A (Sudden Flat Ledge):  overhang >= flat_deg  (65°) AND area >= flat_min_area  (6.0 mm²)
      - Rule 6B (Steep Large Ledge):  overhang >= steep_deg (52°) AND area >= steep_min_area (25.0 mm²)
    """
    if build_axis is None:
        return []
    u = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    u /= np.linalg.norm(u)

    # Exact z_min along build_axis from tessellated vertices
    verts, _ = shape.tessellate(0.5)
    if not verts:
        return []
    V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    z_min = float(np.min(V @ u))

    cos_steep = -math.sin(math.radians(steep_deg))  # dot = -sin(overhang_deg)

    findings = []
    for f_idx, f in enumerate(shape.Faces):
        area = float(f.Area)
        if area < flat_min_area:
            continue
        if not isinstance(f.Surface, Part.Plane):
            continue
        try:
            n = f.Surface.Axis
            if f.Orientation == "Reversed":
                n = n * (-1.0)
            dot = float(n.x * u[0] + n.y * u[1] + n.z * u[2])
            if dot > cos_steep:
                continue
            c = f.CenterOfMass
            proj = float(c.x * u[0] + c.y * u[1] + c.z * u[2])
            if proj <= z_min + plate_tol:
                continue
            # Also exclude faces touching the build plate at their lowest edge
            fverts = [v.Point for v in f.Vertexes]
            if fverts:
                f_min_proj = min(float(p.x * u[0] + p.y * u[1] + p.z * u[2]) for p in fverts)
                if f_min_proj <= z_min + plate_tol:
                    continue
            oh_deg = 90.0 - math.degrees(math.acos(max(-1.0, min(1.0, -dot))))
            if oh_deg >= flat_deg and area >= flat_min_area:
                kind = "ABRUPT_FLAT_LEDGE"
            elif oh_deg >= steep_deg and area >= steep_min_area:
                kind = "STEEP_PLANAR_OVERHANG"
            else:
                continue
            findings.append({
                "face_idx": f_idx,
                "kind": kind,
                "overhang_deg": round(oh_deg, 1),
                "area_mm2": round(area, 2),
                "height_above_plate_mm": round(proj - z_min, 2),
                "center_3d": [round(float(c.x), 2), round(float(c.y), 2), round(float(c.z), 2)],
                "normal": [round(float(n.x), 3), round(float(n.y), 3), round(float(n.z), 3)],
                "severity": "VETO",
            })
        except Exception:
            continue

    findings.sort(key=lambda x: (-x["overhang_deg"], -x["area_mm2"]))
    return findings


def audit_floating_midair_starts(shape, build_axis, min_area=4.0, plate_tol=0.6):
    """
    Exact OCCT B-Rep Floating Island & Unanchored Mid-Air Bevel Detector (v1.9.0):
    Catches TWO real-world printability traps missed by angle-only overhang checks:
      1. FLOATING_FLAT_ISLAND: A downward flat face starting above the build plate whose
         lowest boundary connects to ZERO faces descending below it (true mid-air island).
      2. UNANCHORED_BEVEL_IN_MIDAIR: A fake '45 deg chamfer' placed on the free outer edge
         of a floating overhang whose bottom edge STILL starts in thin air with ZERO solid
         wall descending below its start height `h_min`!
    A genuine progressive 45 deg ramp growing out of a vertical wall below it shares vertices
    with that lower wall (`h_min(wall) < h_min(ramp) - 0.35`) -> 0 false positives!
    """
    if build_axis is None:
        return []
    u = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    u /= np.linalg.norm(u)
    u_vec = FreeCAD.Vector(float(u[0]), float(u[1]), float(u[2]))

    faces = list(shape.Faces)
    if not faces:
        return []

    # 1. Compute global build-plate height z_plate, per-face min height, and vertex adjacency
    face_hmin = []
    face_verts = []
    vkey_to_faces = {}
    z_plate = float("inf")
    for f_idx, f in enumerate(faces):
        pts = []
        hmin = float("inf")
        for v in f.Vertexes:
            p = v.Point
            h = float(p.x * u[0] + p.y * u[1] + p.z * u[2])
            if h < hmin:
                hmin = h
            if h < z_plate:
                z_plate = h
            vk = (round(float(p.x), 2), round(float(p.y), 2), round(float(p.z), 2))
            pts.append((p, h, vk))
            vkey_to_faces.setdefault(vk, set()).add(f_idx)
        face_hmin.append(hmin)
        face_verts.append(pts)

    if not math.isfinite(z_plate):
        return []

    solids = shape.Solids if shape.Solids else []
    findings = []
    for f_idx, f in enumerate(faces):
        area = float(f.Area)
        if area < min_area:
            continue
        hmin = face_hmin[f_idx]
        if not math.isfinite(hmin) or hmin <= z_plate + plate_tol:
            continue
        # Outward normal at face midpoint / plane normal
        try:
            if isinstance(f.Surface, Part.Plane):
                n = f.Surface.Axis
                if f.Orientation == "Reversed":
                    n = n * (-1.0)
            else:
                u0, u1, v0, v1 = f.ParameterRange
                n = f.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
                if f.Orientation == "Reversed":
                    n = n * (-1.0)
            dot = float(n.x * u[0] + n.y * u[1] + n.z * u[2])
        except Exception:
            continue
        # Check ALL downward-facing surfaces (> ~15 deg from vertical), INCLUDING 45 deg bevels!
        if dot > -0.25:
            continue

        # Check whether ANY vertex along the face's lowest boundary is anchored to material below hmin
        low_pts = [(p, h, vk) for (p, h, vk) in face_verts[f_idx] if h <= hmin + 0.30]
        if not low_pts:
            continue
        anchored = False
        for p, _h, vk in low_pts:
            for nb_idx in vkey_to_faces.get(vk, ()):
                if nb_idx != f_idx and face_hmin[nb_idx] < hmin - 0.35:
                    anchored = True
                    break
            if anchored:
                break
        if not anchored and solids:
            # Secondary solid-membership probe 0.6 mm below lowest vertices (handles non-shared split edges)
            for p, _h, _vk in low_pts[:6]:
                probe = FreeCAD.Vector(p.x - u_vec.x * 0.6, p.y - u_vec.y * 0.6, p.z - u_vec.z * 0.6)
                try:
                    if any(s.isInside(probe, 1e-3, True) for s in solids):
                        anchored = True
                        break
                except Exception:
                    continue
        if anchored:
            continue

        oh_deg = 90.0 - math.degrees(math.acos(max(-1.0, min(1.0, -dot))))
        c = f.CenterOfMass
        kind = "UNANCHORED_BEVEL_IN_MIDAIR" if oh_deg < 65.0 else "FLOATING_FLAT_ISLAND"
        findings.append({
            "face_idx": f_idx,
            "kind": kind,
            "overhang_deg": round(oh_deg, 1),
            "area_mm2": round(area, 2),
            "height_above_plate_mm": round(hmin - z_plate, 2),
            "center_3d": [round(float(c.x), 2), round(float(c.y), 2), round(float(c.z), 2)],
            "severity": "VETO",
        })

    findings.sort(key=lambda x: (-x["area_mm2"], -x["overhang_deg"]))
    return findings


def audit_horizontal_midair_edges(
    shape,
    build_axis,
    min_ridge_len=6.0,
    min_flat_len=8.0,
    min_face_area=4.0,
    plate_tol=0.8,
):
    """
    Fast Exact OCCT B-Rep Horizontal Mid-Air Start Edge & Bevel-Ridge Detector (v1.9.1):
    Closes the exact loophole missed by face-vertex anchoring checks:
      - Even if ONE corner of a downward bevel/ledge touches a vertical wall, a long
        horizontal bottom ridge (L >= min_ridge_len) lying in a SINGLE print slice
        (h_max - h_min <= 0.45 mm) with pure air underneath its interior STILL starts
        all at once in mid-air in SLA/FDM!
      - HORIZONTAL_BEVEL_START_RIDGE: L >= min_ridge_len, BOTH incident faces face downward
        (dot < -0.25) with area >= min_face_area, NEITHER descends below h_min - 0.35, and
        interior points (25%/50%/75%) have pure air 0.65 mm below along -build_axis.
      - HORIZONTAL_FLAT_START_EDGE: L >= min_flat_len, at least one incident face is a flat
        overhang (dot < -0.70, area >= 6.0 mm²), NEITHER descends below h_min - 0.35, and
        interior points have pure air 0.65 mm below along -build_axis.
    Zero false positives on genuine <= 45 deg progressive ramps anchored to a lower wall
    (whose shared wall face descends below h_min and whose side edges slope upward)!
    """
    if build_axis is None:
        return []
    u = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    u /= np.linalg.norm(u)

    faces = list(shape.Faces)
    solids = shape.Solids if shape.Solids else []
    if not faces or not solids:
        return []

    verts, _ = shape.tessellate(0.5)
    if not verts:
        return []
    z_plate = min(float(p.x * u[0] + p.y * u[1] + p.z * u[2]) for p in verts)

    fdots = []
    fareas = []
    fhmin = []
    for f in faces:
        fareas.append(float(f.Area))
        vs = f.Vertexes
        fhmin.append(
            min(float(v.Point.x * u[0] + v.Point.y * u[1] + v.Point.z * u[2]) for v in vs)
            if vs else float("inf")
        )
        try:
            if isinstance(f.Surface, Part.Plane):
                n = f.Surface.Axis
                if f.Orientation == "Reversed":
                    n = n * (-1.0)
            else:
                u0, u1, v0, v1 = f.ParameterRange
                n = f.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
                if f.Orientation == "Reversed":
                    n = n * (-1.0)
            fdots.append(float(n.x * u[0] + n.y * u[1] + n.z * u[2]))
        except Exception:
            fdots.append(0.0)

    e2f = {}
    eobjs = {}
    min_len = min(min_ridge_len, min_flat_len)
    for fi, f in enumerate(faces):
        for e in f.Edges:
            L = float(e.Length)
            if L < min_len:
                continue
            c = e.CenterOfMass
            ek = (round(c.x, 2), round(c.y, 2), round(c.z, 2), round(L, 2))
            flist = e2f.setdefault(ek, [])
            if fi not in flist:
                flist.append(fi)
            if ek not in eobjs:
                eobjs[ek] = e

    findings = []
    for ek, flist in e2f.items():
        if len(flist) < 2:
            continue
        dots = [fdots[fi] for fi in flist]
        areas = [fareas[fi] for fi in flist]
        if min(dots) > -0.25 or max(dots) > 0.35:
            continue

        e = eobjs[ek]
        L = float(e.Length)
        is_ridge = (
            L >= min_ridge_len
            and all(d < -0.25 for d in dots)
            and min(areas) >= min_face_area
        )
        is_flat = (
            L >= min_flat_len
            and any(d < -0.70 and a >= 6.0 for d, a in zip(dots, areas))
            and min(areas) >= min_face_area
        )
        if not (is_ridge or is_flat):
            continue

        try:
            a0, a1 = e.FirstParameter, e.LastParameter
            pts = [e.valueAt(a0 + (a1 - a0) * frac) for frac in (0.0, 0.25, 0.5, 0.75, 1.0)]
        except Exception:
            continue
        hs = [float(p.x * u[0] + p.y * u[1] + p.z * u[2]) for p in pts]
        h_min, h_max = min(hs), max(hs)
        if h_min <= z_plate + plate_tol or (h_max - h_min) > 0.45:
            continue
        if any(fhmin[fi] < h_min - 0.35 for fi in flist):
            continue

        air_hits = 0
        for p in pts[1:4]:
            q = FreeCAD.Vector(p.x - 0.65 * u[0], p.y - 0.65 * u[1], p.z - 0.65 * u[2])
            try:
                if not any(s.isInside(q, 1e-3, True) for s in solids):
                    air_hits += 1
            except Exception:
                continue
        if air_hits < 2:
            continue

        c = e.CenterOfMass
        max_oh = max(90.0 - math.degrees(math.acos(max(-1.0, min(1.0, -d)))) for d in dots if d < 0)
        kind = "HORIZONTAL_BEVEL_START_RIDGE" if is_ridge else "HORIZONTAL_FLAT_START_EDGE"
        findings.append({
            "kind": kind,
            "edge_length_mm": round(L, 2),
            "max_overhang_deg": round(max_oh, 1),
            "height_above_plate_mm": round(h_min - z_plate, 2),
            "center_3d": [round(float(c.x), 2), round(float(c.y), 2), round(float(c.z), 2)],
            "face_dots": [round(d, 2) for d in dots],
            "face_areas_mm2": [round(a, 1) for a in areas],
            "severity": "VETO",
        })

    findings.sort(key=lambda x: (-x["edge_length_mm"], -x["max_overhang_deg"]))
    return findings


def audit_cnc_sheetmetal_2d(solid, max_bends=0, max_thickness_mm=3.5):
    """
    Generic B-Rep manufacturability auditor for 2D flat-cut plates (`max_bends=0`)
    and single-straight-bend sheet metal (`max_bends=1`) of uniform thickness
    `<= max_thickness_mm`. Rejects 3D milled steps, lateral Z-jogs, twisted arches
    and 5-axis sculptures that cannot be made from simple 2-3 mm flat sheet stock!
    """
    defects = []
    # 1. Collect planar faces with outward normals
    plane_entries = []
    for idx, f in enumerate(solid.Faces):
        if isinstance(f.Surface, Part.Plane):
            n = f.Surface.Axis
            if f.Orientation == "Reversed":
                n = n * (-1.0)
            nn = np.array([n.x, n.y, n.z], dtype=float)
            norm = np.linalg.norm(nn)
            if norm < 1e-9:
                continue
            nn /= norm
            c = f.CenterOfMass
            p = np.array([c.x, c.y, c.z], dtype=float)
            plane_entries.append({
                "idx": idx,
                "n": nn,
                "p": p,
                "area": float(f.Area),
                "face": f,
            })

    # 2. Cluster planar faces by unsigned normal direction (within 3 deg)
    dir_clusters = []
    for pe in sorted(plane_entries, key=lambda x: -x["area"]):
        placed = False
        for cl in dir_clusters:
            if abs(float(np.dot(pe["n"], cl["u"]))) >= 0.9986:
                cl["faces"].append(pe)
                placed = True
                break
        if not placed:
            dir_clusters.append({"u": pe["n"].copy(), "faces": [pe]})

    # 3. For each direction cluster, group faces by signed offset along u into parallel layers
    flange_pairs = []
    for cl in dir_clusters:
        u = cl["u"]
        layers = []
        for pe in cl["faces"]:
            d = float(np.dot(pe["p"], u))
            sgn = 1 if float(np.dot(pe["n"], u)) > 0 else -1
            merged = False
            for ly in layers:
                if ly["sgn"] == sgn and abs(ly["d"] - d) <= 0.18:
                    ly["area"] += pe["area"]
                    ly["faces"].append(pe)
                    merged = True
                    break
            if not merged:
                layers.append({"d": d, "sgn": sgn, "area": pe["area"], "faces": [pe]})
        cl["layers"] = layers
        pos_big = [ly for ly in layers if ly["sgn"] > 0 and ly["area"] >= 12.0]
        neg_big = [ly for ly in layers if ly["sgn"] < 0 and ly["area"] >= 12.0]
        # Find opposite parallel pair separated by constant sheet thickness <= max_thickness_mm
        best_pair = None
        for lp in pos_big:
            for ln in neg_big:
                t = lp["d"] - ln["d"]
                if 0.6 <= t <= max_thickness_mm + 0.15:
                    score = min(lp["area"], ln["area"])
                    if best_pair is None or score > best_pair["score"]:
                        best_pair = {
                            "u": u,
                            "d_top": lp["d"],
                            "d_bot": ln["d"],
                            "t": round(t, 3),
                            "area_top": round(lp["area"], 1),
                            "area_bot": round(ln["area"], 1),
                            "score": score,
                            "cluster": cl,
                        }
        if best_pair is not None:
            flange_pairs.append(best_pair)

    flange_pairs.sort(key=lambda x: -x["score"])
    if not flange_pairs:
        defects.append({
            "kind": "NO_UNIFORM_PLATE_DETECTED",
            "severity": "VETO",
            "reason": f"No opposing parallel plate faces separated by <= {max_thickness_mm:.1f} mm found — not a 2D cut plate / simple sheet-metal part!",
        })
        return {"max_bends": max_bends, "max_thickness_mm": max_thickness_mm, "flange_pairs": 0, "defects": defects}

    # Check thickness uniformity across flange pairs
    t_ref = flange_pairs[0]["t"]
    for fp in flange_pairs[1:]:
        if abs(fp["t"] - t_ref) > 0.30:
            defects.append({
                "kind": "NON_UNIFORM_THICKNESS",
                "severity": "VETO",
                "reason": f"Non-uniform sheet thicknesses detected ({t_ref:.2f} mm vs {fp['t']:.2f} mm) — requires 3D milling, not flat sheet stock!",
            })

    # Collect all solid vertices for exact span checks
    verts = np.array([[v.Point.x, v.Point.y, v.Point.z] for v in solid.Vertexes], dtype=float)

    if max_bends == 0:
        fp0 = flange_pairs[0]
        u0 = fp0["u"]
        projs = verts @ u0
        span = float(np.max(projs) - np.min(projs))
        if span > fp0["t"] + 0.30 or span > max_thickness_mm + 0.25:
            defects.append({
                "kind": "OUT_OF_PLANE_3D_GEOMETRY",
                "severity": "VETO",
                "reason": f"Part extends {span:.2f} mm along plate normal (plate thickness = {fp0['t']:.2f} mm, max = {max_thickness_mm:.1f} mm) — bends / 3D steps forbidden for flat 2D CNC plate!",
            })
        # Check every non-top/bottom face is perpendicular to u0 (pure 2D cut edge/hole)
        bad_faces = []
        for idx, f in enumerate(solid.Faces):
            if float(f.Area) < 4.0:
                continue
            if isinstance(f.Surface, Part.Plane):
                n = f.Surface.Axis
                nn = np.array([n.x, n.y, n.z], dtype=float)
                nn /= max(np.linalg.norm(nn), 1e-9)
                dot = abs(float(np.dot(nn, u0)))
                if 0.08 < dot < 0.995:
                    bad_faces.append(f"Plane#{idx}(tilt={math.degrees(math.acos(min(1.0,dot))):.0f}°,A={f.Area:.1f})")
                elif dot >= 0.995:
                    d = float(np.dot(np.array([f.CenterOfMass.x, f.CenterOfMass.y, f.CenterOfMass.z]), u0))
                    if abs(d - fp0["d_top"]) > 0.25 and abs(d - fp0["d_bot"]) > 0.25:
                        bad_faces.append(f"StepPlane#{idx}(d={d:.2f} not on [{fp0['d_bot']:.2f},{fp0['d_top']:.2f}],A={f.Area:.1f})")
            elif isinstance(f.Surface, Part.Cylinder):
                ax = f.Surface.Axis
                aa = np.array([ax.x, ax.y, ax.z], dtype=float)
                aa /= max(np.linalg.norm(aa), 1e-9)
                if abs(float(np.dot(aa, u0))) < 0.99:
                    bad_faces.append(f"NonPerpCyl#{idx}(R={f.Surface.Radius:.2f},A={f.Area:.1f})")
            elif isinstance(f.Surface, Part.Cone):
                ax = f.Surface.Axis
                aa = np.array([ax.x, ax.y, ax.z], dtype=float)
                aa /= max(np.linalg.norm(aa), 1e-9)
                if abs(float(np.dot(aa, u0))) < 0.99:
                    bad_faces.append(f"NonPerpCone#{idx}(A={f.Area:.1f})")
            else:
                # BSpline/Torus: check normal perpendicularity at center
                try:
                    u_m, v_m = 0.5 * (f.ParameterRange[0] + f.ParameterRange[1]), 0.5 * (f.ParameterRange[2] + f.ParameterRange[3])
                    n = f.normalAt(u_m, v_m)
                    nn = np.array([n.x, n.y, n.z], dtype=float)
                    nn /= max(np.linalg.norm(nn), 1e-9)
                    if abs(float(np.dot(nn, u0))) > 0.10:
                        bad_faces.append(f"3DSurf#{idx}({type(f.Surface).__name__},A={f.Area:.1f})")
                except Exception:
                    pass
        if bad_faces:
            defects.append({
                "kind": "NON_2D_CUT_FACES",
                "severity": "VETO",
                "reason": f"{len(bad_faces)} non-2D face(s) detected on flat CNC plate: {', '.join(bad_faces[:5])}",
            })
    else:
        # max_bends >= 1 (simple single-axis straight bend sheet metal!)
        if len(flange_pairs) > max_bends + 1:
            defects.append({
                "kind": "TOO_MANY_FLANGE_PLANES",
                "severity": "VETO",
                "reason": f"{len(flange_pairs)} distinct flange normal planes detected (max allowed for {max_bends} bend(s) = {max_bends+1}) — multi-bend / 3D jog forbidden!",
            })
        # Check for stepped / offset parallel Z-jogs along ANY flange normal!
        # Ignore thin sheet cut-edges belonging to ANOTHER flange (their span along that other flange's
        # normal is <= t_ref + 0.35 mm and their bounding interval lies strictly within that other flange!).
        for k, fp in enumerate(flange_pairs[: max_bends + 1]):
            other_fps = [ofp for j, ofp in enumerate(flange_pairs[: max_bends + 1]) if j != k]
            real_step_layers = []
            for ly in fp["cluster"]["layers"]:
                if ly["area"] < 8.0:
                    continue
                if abs(ly["d"] - fp["d_top"]) <= 0.30 or abs(ly["d"] - fp["d_bot"]) <= 0.30:
                    continue
                # Check if ALL faces in this layer are simply cut-edges of another flange
                non_edge_area = 0.0
                for pe in ly["faces"]:
                    fverts = np.array([[v.Point.x, v.Point.y, v.Point.z] for v in pe["face"].Vertexes], dtype=float)
                    is_other_edge = False
                    for ofp in other_fps:
                        oproj = fverts @ ofp["u"]
                        if (float(np.min(oproj)) >= ofp["d_bot"] - 0.35
                                and float(np.max(oproj)) <= ofp["d_top"] + 0.35
                                and float(np.max(oproj) - np.min(oproj)) <= ofp["t"] + 0.35):
                            is_other_edge = True
                            break
                    if not is_other_edge:
                        non_edge_area += pe["area"]
                if non_edge_area >= 8.0:
                    real_step_layers.append({"d": ly["d"], "area": non_edge_area})
            if real_step_layers:
                defects.append({
                    "kind": "SHEET_3D_STEP_OR_JOG",
                    "severity": "VETO",
                    "reason": f"Flange #{k+1} has {len(real_step_layers)} offset parallel step/Z-jog face layer(s) (area={sum(x['area'] for x in real_step_layers):.1f} mm²) — impossible with simple flat cut + {max_bends} straight bend!",
                })
        # If 2 flanges (1 bend), verify EVERY bend/side cylinder not normal to Flange 1 or 2 shares ONE coaxial bend axis!
        if len(flange_pairs) == 2:
            u1, u2 = flange_pairs[0]["u"], flange_pairs[1]["u"]
            b_ax = np.cross(u1, u2)
            bn = np.linalg.norm(b_ax)
            if bn > 1e-4:
                b_ax /= bn
                bend_cyls = []
                bad_cyls = []
                for idx, f in enumerate(solid.Faces):
                    if float(f.Area) < 4.0 or not isinstance(f.Surface, Part.Cylinder):
                        continue
                    ax = f.Surface.Axis
                    aa = np.array([ax.x, ax.y, ax.z], dtype=float)
                    aa /= max(np.linalg.norm(aa), 1e-9)
                    if abs(float(np.dot(aa, u1))) >= 0.985 or abs(float(np.dot(aa, u2))) >= 0.985:
                        continue  # normal cut hole or corner fillet on Flange 1 or 2
                    if abs(float(np.dot(aa, b_ax))) >= 0.985:
                        c = np.array([f.Surface.Center.x, f.Surface.Center.y, f.Surface.Center.z], dtype=float)
                        c_perp = c - np.dot(c, b_ax) * b_ax
                        bend_cyls.append((idx, c_perp, f.Surface.Radius))
                    else:
                        bad_cyls.append(f"Cyl#{idx}(R={f.Surface.Radius:.2f},A={f.Area:.1f})")
                if bad_cyls:
                    defects.append({
                        "kind": "NON_COPLANAR_3D_CYLINDERS",
                        "severity": "VETO",
                        "reason": f"3D cylindrical face(s) misaligned with flanges & bend axis: {', '.join(bad_cyls[:5])}",
                    })
                if len(bend_cyls) >= 2:
                    c0 = bend_cyls[0][1]
                    max_offset = max(float(np.linalg.norm(bc[1] - c0)) for bc in bend_cyls)
                    if max_offset > 1.0:
                        defects.append({
                            "kind": "MULTIPLE_BEND_AXES",
                            "severity": "VETO",
                            "reason": f"Multiple non-coaxial bend axes detected (axis offset = {max_offset:.2f} mm > 1.0 mm) — exceeds {max_bends} straight bend limit!",
                        })
                    # Verify bend cylinder is genuinely tangent to BOTH Flange 1 and Flange 2 (catches detached arches / lateral Z-jogs!)
                    for b_idx, c_perp, b_rad in bend_cyls:
                        # Distance from bend axis to nearest face of Flange 1 and Flange 2 must equal b_rad (within 0.6 mm)
                        d1 = min(abs(float(np.dot(c_perp, u1)) - flange_pairs[0]["d_top"]),
                                 abs(float(np.dot(c_perp, u1)) - flange_pairs[0]["d_bot"]))
                        d2 = min(abs(float(np.dot(c_perp, u2)) - flange_pairs[1]["d_top"]),
                                 abs(float(np.dot(c_perp, u2)) - flange_pairs[1]["d_bot"]))
                        if abs(d1 - b_rad) > 0.65 or abs(d2 - b_rad) > 0.65:
                            defects.append({
                                "kind": "DETACHED_BEND_OR_3D_JOG",
                                "severity": "VETO",
                                "reason": f"Bend cylinder F{b_idx} (R={b_rad:.2f} mm) is NOT tangent to both flanges (dist1={d1:.2f}, dist2={d2:.2f}) — 3D bridge/Z-jog detected!",
                            })
                            break
            # Check EVERY large face (Plane >= 8 mm² or BSpline >= 8 mm²) belongs to Flange 1, Flange 2, their cut-edges, or the bend zone!
            orphan_3d = []
            for idx, f in enumerate(solid.Faces):
                area = float(f.Area)
                if area < 8.0:
                    continue
                fverts = np.array([[v.Point.x, v.Point.y, v.Point.z] for v in f.Vertexes], dtype=float)
                if isinstance(f.Surface, Part.Plane):
                    n = f.Surface.Axis
                    nn = np.array([n.x, n.y, n.z], dtype=float)
                    nn /= max(np.linalg.norm(nn), 1e-9)
                    covered = False
                    for fp in flange_pairs[:2]:
                        u = fp["u"]
                        projs = fverts @ u
                        p_min, p_max = float(np.min(projs)), float(np.max(projs))
                        dot = abs(float(np.dot(nn, u)))
                        # Either lies on top/bot of flange OR is a perpendicular cut-edge inside [d_bot, d_top]
                        if dot >= 0.985 and (abs(p_min - fp["d_top"]) <= 0.35 or abs(p_min - fp["d_bot"]) <= 0.35):
                            covered = True
                            break
                        if dot <= 0.12 and p_min >= fp["d_bot"] - 0.35 and p_max <= fp["d_top"] + 0.35:
                            covered = True
                            break
                    # Also allow end-cap side faces of the bend zone (normal // bend axis b_ax)
                    if not covered and bn > 1e-4 and abs(float(np.dot(nn, b_ax))) >= 0.985:
                        covered = True
                    if not covered:
                        orphan_3d.append(f"Plane#{idx}(A={area:.1f})")
                elif not isinstance(f.Surface, (Part.Cylinder, Part.Cone)):
                    orphan_3d.append(f"{type(f.Surface).__name__}#{idx}(A={area:.1f})")
            if orphan_3d:
                defects.append({
                    "kind": "NON_DEVELOPABLE_3D_FACES",
                    "severity": "VETO",
                    "reason": f"{len(orphan_3d)} 3D face(s) outside simple 1-bend flanges/edges: {', '.join(orphan_3d[:5])}",
                })

    return {
        "max_bends": max_bends,
        "max_thickness_mm": max_thickness_mm,
        "flange_pairs": len(flange_pairs),
        "detected_thickness_mm": t_ref,
        "defects": defects,
    }


SUPPORTED_ISLAND_MAX_AREA_CAP_MM2 = 300.0
SUPPORTED_ISLAND_MAX_TOL_MM = 2.0
SUPPORTED_ISLAND_MAX_RADIUS_MM = 50.0
HORIZONTAL_EDGE_WAIVER_MAX_LEN_CAP_MM = 80.0
HORIZONTAL_EDGE_WAIVER_MAX_TOL_MM = 2.5


def _is_finite_number(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


DISALLOWED_CR_STATUSES = frozenset({"REJECTED", "WONTFIX", "CLOSED_REJECTED", "CANCELLED"})
ISOLATED_CR_SOURCE = "ISOLATED_NO_SPECS_FILE"
_PART_STOP_TOKENS = frozenset({
    "part", "step", "stp", "cad", "rev", "ver", "main", "final", "new", "old", "tmp", "test", "copy", "asm", "sub",
})


def _get_max_flat_cluster_mm2(oh):
    """Return max flat-ceiling cluster area (mm²) preferring untruncated field with clusters fallback."""
    if not isinstance(oh, dict):
        return 0.0
    val = oh.get("max_flat_cluster_mm2")
    if _is_finite_number(val):
        return float(val)
    flat_clusters = [c["area_mm2"] for c in oh.get("clusters", []) if c.get("is_flat_ceiling")]
    return float(max(flat_clusters)) if flat_clusters else 0.0


def _significant_part_tokens(name):
    """Extract normalized alphanumeric tokens (>= 3 chars, non-numeric, non-generic) for part matching."""
    if not name:
        return set()
    toks = set()
    for t in re.split(r"[^a-z0-9]+", str(name).lower()):
        if len(t) >= 3 and not t.isdigit() and t not in _PART_STOP_TOKENS:
            toks.add(t)
    return toks


def _compact_alnum(name):
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def _extract_audited_part_names(plan_entry, step_file):
    names = []
    if isinstance(plan_entry, dict):
        pid = plan_entry.get("part_id")
        if isinstance(pid, str) and pid.strip():
            names.append(pid.strip())
    if step_file:
        stem = os.path.splitext(os.path.basename(step_file))[0].strip()
        if stem and stem not in names:
            names.append(stem)
    return names


def _ticket_matches_part(ticket, part_names):
    """Verify loose-but-real token/substring match between ticket part/coupled_parts and audited part names."""
    targets = []
    raw_part = ticket.get("part")
    if isinstance(raw_part, str) and raw_part.strip():
        targets.append(raw_part.strip())
    coupled = ticket.get("coupled_parts")
    if isinstance(coupled, str) and coupled.strip():
        targets.append(coupled.strip())
    elif isinstance(coupled, (list, tuple)):
        for cp in coupled:
            if isinstance(cp, str) and cp.strip():
                targets.append(cp.strip())
    if not targets:
        return True, None
    clean_parts = [str(p).strip() for p in (part_names or []) if isinstance(p, str) and p.strip()]
    if not clean_parts:
        return True, None

    part_toks = set()
    part_compacts = []
    for p in clean_parts:
        part_toks.update(_significant_part_tokens(p))
        c = _compact_alnum(p)
        if len(c) >= 3:
            part_compacts.append(c)

    for tgt in targets:
        t_toks = _significant_part_tokens(tgt)
        if t_toks and (t_toks & part_toks):
            return True, None
        tc = _compact_alnum(tgt)
        if len(tc) >= 3:
            for pc in part_compacts:
                if pc == tc or (len(tc) >= 4 and tc in pc) or (len(pc) >= 4 and pc in tc):
                    return True, None
    return False, (
        f"cr_part_mismatch: ticket targets {targets!r} which does not match audited part {clean_parts!r}"
    )


def _resolve_change_requests_file(step_file, plan_path=None, specs_dir=None):
    """
    Locate specs/CHANGE_REQUESTS.json via --specs-dir or up to 4 parent dirs from plan/step.
    Returns (path_or_None, mode) where mode is 'found' | 'explicit_missing' | 'specs_dir_missing' | 'none'.
    """
    if specs_dir:
        cand = os.path.join(os.path.abspath(specs_dir), "CHANGE_REQUESTS.json")
        return cand, ("found" if os.path.isfile(cand) else "explicit_missing")
    roots = []
    for p in (plan_path, step_file):
        if p:
            d = os.path.dirname(os.path.abspath(p))
            if d and d not in roots:
                roots.append(d)
    first_specs_dir_missing = None
    for start in roots:
        cur = start
        for _ in range(5):  # start dir + up to 4 parent dirs
            sdir = os.path.join(cur, "specs")
            cand = os.path.join(sdir, "CHANGE_REQUESTS.json")
            if os.path.isfile(cand):
                return cand, "found"
            if os.path.isdir(sdir) and first_specs_dir_missing is None:
                first_specs_dir_missing = cand
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                break
            cur = parent
    if first_specs_dir_missing is not None:
        return first_specs_dir_missing, "specs_dir_missing"
    return None, "none"


def _load_cr_tickets(cr_path):
    """Load full dict mapping uppercase CR ID -> ticket dict from specs/CHANGE_REQUESTS.json."""
    try:
        with open(cr_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except Exception as exc:
        return None, f"failed to parse {os.path.basename(cr_path)}: {exc}"
    if isinstance(data, dict):
        tickets = data.get("tickets")
        if not isinstance(tickets, list):
            return None, f"invalid {os.path.basename(cr_path)}: 'tickets' must be a list"
    elif isinstance(data, list):
        tickets = data
    else:
        return None, f"invalid {os.path.basename(cr_path)}: root must be object or list"
    ticket_map = {}
    for t in tickets:
        if isinstance(t, dict):
            tid = str(t.get("id") or "").strip().upper()
            if tid:
                ticket_map[tid] = t
    return ticket_map, None


def _resolve_cr_context(step_file, plan_path=None, specs_dir=None):
    """Resolve specs/CHANGE_REQUESTS.json and return (cr_path, cr_tickets_or_None, cr_err_or_None, cr_source_info)."""
    cr_path, mode = _resolve_change_requests_file(step_file, plan_path=plan_path, specs_dir=specs_dir)
    if mode == "found":
        cr_tickets, cr_err = _load_cr_tickets(cr_path)
        return cr_path, cr_tickets, cr_err, cr_path
    if mode == "explicit_missing":
        return cr_path, None, f"explicit --specs-dir missing CHANGE_REQUESTS.json: {cr_path}", cr_path
    if mode == "specs_dir_missing":
        return cr_path, None, f"specs/ directory exists without CHANGE_REQUESTS.json: {cr_path}", cr_path
    return None, None, None, ISOLATED_CR_SOURCE


def _verify_waiver_cr_id(entry, cr_path, cr_tickets, cr_err, part_names=None):
    """Verify cr_id against specs/CHANGE_REQUESTS.json ticket fields (or require rationale in isolated mode)."""
    cr_id_raw = entry.get("cr_id")
    if not isinstance(cr_id_raw, str) or not cr_id_raw.strip():
        return None, "", False, "non-empty cr_id string is required"
    cr_id = cr_id_raw.strip()
    rationale = entry.get("rationale").strip() if isinstance(entry.get("rationale"), str) else ""
    if cr_err is not None:
        return cr_id, rationale, False, cr_err
    if cr_tickets is not None:
        ticket = cr_tickets.get(cr_id.upper())
        if ticket is None:
            return cr_id, rationale, False, f"cr_id '{cr_id}' not found in {os.path.basename(cr_path)}"
        status = str(ticket.get("status") or "").strip().upper()
        if status in DISALLOWED_CR_STATUSES:
            return cr_id, rationale, False, f"cr_id '{cr_id}' has disallowed status '{status}' in {os.path.basename(cr_path)}"
        if not (ticket.get("human_approved_waiver") is True or ticket.get("human_approved") is True):
            return (
                cr_id, rationale, False,
                f"cr_missing_human_approved_waiver: cr_id '{cr_id}' in {os.path.basename(cr_path)} "
                "must set human_approved_waiver: true (or human_approved: true)",
            )
        part_ok, part_err = _ticket_matches_part(ticket, part_names)
        if not part_ok:
            return cr_id, rationale, False, part_err
        return cr_id, rationale, True, None
    if not rationale:
        return cr_id, rationale, False, "no specs/CHANGE_REQUESTS.json found and non-empty rationale is required"
    return cr_id, rationale, False, None


def _validate_bbox_mm(bb):
    """Validate [x0, y0, z0, x1, y1, z1] finite box bounds. Returns (vals_list, err_str)."""
    if not (isinstance(bb, (list, tuple)) and len(bb) == 6 and all(_is_finite_number(v) for v in bb)):
        return None, "bbox_mm must be [x0, y0, z0, x1, y1, z1]"
    vals = [float(v) for v in bb]
    if vals[0] > vals[3] or vals[1] > vals[4] or vals[2] > vals[5]:
        return None, "bbox_mm min coordinates must be <= max coordinates"
    return vals, None


def _validate_supported_island_zones(plan_entry, step_file, plan_path=None, specs_dir=None):
    """
    Validate strictly bounded, human-approved `supported_island_zones` from plan_entry.
    Returns (valid_zones, rejected_zones, cr_source_info).
    """
    raw_zones = plan_entry.get("supported_island_zones") if isinstance(plan_entry, dict) else None
    if not raw_zones:
        return [], [], None
    if not isinstance(raw_zones, list):
        return [], [{"zone": "<invalid>", "reason": "supported_island_zones must be a list"}], None

    sp_pol_eff = str(plan_entry.get("supports_policy", "")).strip().upper()
    human_waiver = plan_entry.get("human_approved_waiver") is True
    if sp_pol_eff != "SUPPORTS_ALLOWED" or not human_waiver:
        reason = (
            f"requires supports_policy == 'SUPPORTS_ALLOWED' (got {sp_pol_eff!r}) "
            f"AND human_approved_waiver is True (got {plan_entry.get('human_approved_waiver')!r})"
        )
        return [], [{"zone": "<all>", "reason": reason}], None

    cr_path, cr_tickets, cr_err, cr_source_info = _resolve_cr_context(step_file, plan_path=plan_path, specs_dir=specs_dir)
    part_names = _extract_audited_part_names(plan_entry, step_file)

    valid_zones = []
    rejected_zones = []
    for idx, z in enumerate(raw_zones):
        zname = f"zone_{idx + 1}"
        if not isinstance(z, dict):
            rejected_zones.append({"zone": zname, "reason": "zone entry must be a JSON object"})
            continue
        zname = str(z.get("name") or z.get("zone_id") or z.get("id") or zname).strip() or zname
        if z.get("human_approved") is not True:
            rejected_zones.append({"zone": zname, "reason": "human_approved must be literally true"})
            continue
        cr_id, rationale, cr_verified, cr_fail = _verify_waiver_cr_id(z, cr_path, cr_tickets, cr_err, part_names=part_names)
        if cr_fail is not None:
            rej = {"zone": zname, "reason": cr_fail}
            if cr_id:
                rej["cr_id"] = cr_id
            rejected_zones.append(rej)
            continue

        raw_max_area = z.get("max_area_mm2")
        if not _is_finite_number(raw_max_area):
            rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "max_area_mm2 must be a finite number"})
            continue
        max_area = float(raw_max_area)
        if max_area <= 0.0 or max_area > SUPPORTED_ISLAND_MAX_AREA_CAP_MM2:
            rejected_zones.append({
                "zone": zname, "cr_id": cr_id,
                "reason": f"max_area_mm2={max_area} out of allowed bounds (0, {SUPPORTED_ISLAND_MAX_AREA_CAP_MM2}]",
            })
            continue

        raw_tol = z.get("tolerance_mm", 0.0)
        if not _is_finite_number(raw_tol):
            rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "tolerance_mm must be a finite number"})
            continue
        tol_mm = float(raw_tol)
        if tol_mm < 0.0 or tol_mm > SUPPORTED_ISLAND_MAX_TOL_MM:
            rejected_zones.append({
                "zone": zname, "cr_id": cr_id,
                "reason": f"tolerance_mm={tol_mm} out of allowed bounds [0, {SUPPORTED_ISLAND_MAX_TOL_MM}]",
            })
            continue

        norm = {
            "zone": zname,
            "cr_id": cr_id,
            "rationale": rationale,
            "cr_verified_in_specs": cr_verified,
            "cr_source": cr_source_info,
            "max_area_mm2": max_area,
            "tolerance_mm": tol_mm,
        }
        has_primary_bound = False

        if "bbox_mm" in z and z["bbox_mm"] is not None:
            vals, bb_err = _validate_bbox_mm(z["bbox_mm"])
            if bb_err is not None:
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": bb_err})
                continue
            norm["bbox_mm"] = vals
            has_primary_bound = True

        if "axis_range_mm" in z and z["axis_range_mm"] is not None:
            ar = z["axis_range_mm"]
            if not (isinstance(ar, (list, tuple)) and len(ar) == 2 and all(_is_finite_number(v) for v in ar)):
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "axis_range_mm must be [min_mm, max_mm]"})
                continue
            a0, a1 = float(ar[0]), float(ar[1])
            if a0 > a1:
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "axis_range_mm min must be <= max"})
                continue
            norm["axis_range_mm"] = [a0, a1]
            has_primary_bound = True

        if "xy_bbox_mm" in z and z["xy_bbox_mm"] is not None:
            xb = z["xy_bbox_mm"]
            if not (isinstance(xb, (list, tuple)) and len(xb) == 4 and all(_is_finite_number(v) for v in xb)):
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "xy_bbox_mm must be [x0, y0, x1, y1]"})
                continue
            xvals = [float(v) for v in xb]
            if xvals[0] > xvals[2] or xvals[1] > xvals[3]:
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "xy_bbox_mm min coordinates must be <= max coordinates"})
                continue
            norm["xy_bbox_mm"] = xvals

        has_center = "center_mm" in z and z["center_mm"] is not None
        has_radius = "radius_mm" in z and z["radius_mm"] is not None
        if has_center != has_radius:
            rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "center_mm and radius_mm must be provided together"})
            continue
        if has_center and has_radius:
            cm = z["center_mm"]
            rm = z["radius_mm"]
            if not (isinstance(cm, (list, tuple)) and len(cm) == 3 and all(_is_finite_number(v) for v in cm)):
                rejected_zones.append({"zone": zname, "cr_id": cr_id, "reason": "center_mm must be [x, y, z]"})
                continue
            if not _is_finite_number(rm) or float(rm) <= 0.0 or float(rm) > SUPPORTED_ISLAND_MAX_RADIUS_MM:
                rejected_zones.append({
                    "zone": zname, "cr_id": cr_id,
                    "reason": f"radius_mm={rm} out of allowed bounds (0, {SUPPORTED_ISLAND_MAX_RADIUS_MM}]",
                })
                continue
            norm["center_mm"] = [float(v) for v in cm]
            norm["radius_mm"] = float(rm)
            has_primary_bound = True

        if not has_primary_bound:
            rejected_zones.append({
                "zone": zname, "cr_id": cr_id,
                "reason": "zone must declare at least one spatial bound: bbox_mm, axis_range_mm, or center_mm+radius_mm",
            })
            continue
        valid_zones.append(norm)

    return valid_zones, rejected_zones, cr_source_info


def _extract_item_center_3d(item):
    for key in ("center_3d", "centroid", "center_mm"):
        val = item.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 3 and all(_is_finite_number(v) for v in val):
            return [float(v) for v in val]
    return None


def _match_supported_island_zone(item, valid_zones, build_vec):
    """Return (matched_zone, axis_pos_mm) if item fits strictly inside a valid zone, else (None, None)."""
    if not valid_zones or build_vec is None:
        return None, None
    c3 = _extract_item_center_3d(item)
    raw_area = item.get("area_mm2")
    if c3 is None or not _is_finite_number(raw_area):
        return None, None
    area = float(raw_area)
    b_norm = math.sqrt(build_vec.x ** 2 + build_vec.y ** 2 + build_vec.z ** 2)
    if b_norm < 1e-9:
        return None, None
    cx, cy, cz = c3
    axis_pos = (cx * build_vec.x + cy * build_vec.y + cz * build_vec.z) / b_norm

    for z in valid_zones:
        if area > z["max_area_mm2"]:
            continue
        tol = z["tolerance_mm"]
        if "bbox_mm" in z:
            x0, y0, z0, x1, y1, z1 = z["bbox_mm"]
            if not (x0 - tol <= cx <= x1 + tol and y0 - tol <= cy <= y1 + tol and z0 - tol <= cz <= z1 + tol):
                continue
        if "axis_range_mm" in z:
            a0, a1 = z["axis_range_mm"]
            if not (a0 - tol <= axis_pos <= a1 + tol):
                continue
        if "xy_bbox_mm" in z:
            x0, y0, x1, y1 = z["xy_bbox_mm"]
            if not (x0 - tol <= cx <= x1 + tol and y0 - tol <= cy <= y1 + tol):
                continue
        if "center_mm" in z:
            zx, zy, zz = z["center_mm"]
            if math.sqrt((cx - zx) ** 2 + (cy - zy) ** 2 + (cz - zz) ** 2) > z["radius_mm"] + tol:
                continue
        return z, round(axis_pos, 2)
    return None, None


def _validate_horizontal_edge_waivers(plan_entry, step_file, plan_path=None, specs_dir=None):
    """
    Validate strictly bounded, CR-traceable `horizontal_edge_waivers` from plan_entry (v2.3.1).
    Allowed under MINIMAL_INTERNAL_SUPPORTS (preserving the 250 mm² overhang cap!) or SUPPORTS_ALLOWED,
    strictly requiring `human_approved_waiver: true` on the part entry AND per-waiver approval, CR link,
    length cap (<= 80 mm), tolerance cap (<= 2.5 mm), and explicit bbox_mm.
    Returns (valid_waivers, rejected_waivers, cr_source_info).
    """
    raw_waivers = plan_entry.get("horizontal_edge_waivers") if isinstance(plan_entry, dict) else None
    if not raw_waivers:
        return [], [], None
    if not isinstance(raw_waivers, list):
        return [], [{"name": "<invalid>", "reason": "horizontal_edge_waivers must be a list"}], None

    sp_pol_eff = str(plan_entry.get("supports_policy", "")).strip().upper()
    human_waiver = plan_entry.get("human_approved_waiver") is True
    if sp_pol_eff not in ("MINIMAL_INTERNAL_SUPPORTS", "SUPPORTS_ALLOWED") or not human_waiver:
        reason = (
            f"requires supports_policy in ('MINIMAL_INTERNAL_SUPPORTS', 'SUPPORTS_ALLOWED') (got {sp_pol_eff!r}) "
            f"AND human_approved_waiver is True (got {plan_entry.get('human_approved_waiver')!r})"
        )
        return [], [{"name": "<all>", "reason": reason}], None

    cr_path, cr_tickets, cr_err, cr_source_info = _resolve_cr_context(step_file, plan_path=plan_path, specs_dir=specs_dir)
    part_names = _extract_audited_part_names(plan_entry, step_file)

    valid_waivers = []
    rejected_waivers = []
    for idx, w in enumerate(raw_waivers):
        wname = f"waiver_{idx + 1}"
        if not isinstance(w, dict):
            rejected_waivers.append({"name": wname, "reason": "waiver entry must be a JSON object"})
            continue
        wname = str(w.get("name") or w.get("waiver_id") or w.get("id") or wname).strip() or wname
        if w.get("human_approved") is not True:
            rejected_waivers.append({"name": wname, "reason": "human_approved must be literally true"})
            continue
        cr_id, rationale, cr_verified, cr_fail = _verify_waiver_cr_id(w, cr_path, cr_tickets, cr_err, part_names=part_names)
        if cr_fail is not None:
            rej = {"name": wname, "reason": cr_fail}
            if cr_id:
                rej["cr_id"] = cr_id
            rejected_waivers.append(rej)
            continue

        raw_max_len = w.get("max_length_mm")
        if not _is_finite_number(raw_max_len):
            rejected_waivers.append({"name": wname, "cr_id": cr_id, "reason": "max_length_mm must be a finite number"})
            continue
        max_len = float(raw_max_len)
        if max_len <= 0.0 or max_len > HORIZONTAL_EDGE_WAIVER_MAX_LEN_CAP_MM:
            rejected_waivers.append({
                "name": wname, "cr_id": cr_id,
                "reason": f"max_length_mm={max_len} out of allowed bounds (0, {HORIZONTAL_EDGE_WAIVER_MAX_LEN_CAP_MM}]",
            })
            continue

        raw_tol = w.get("tolerance_mm", 0.0)
        if not _is_finite_number(raw_tol):
            rejected_waivers.append({"name": wname, "cr_id": cr_id, "reason": "tolerance_mm must be a finite number"})
            continue
        tol_mm = float(raw_tol)
        if tol_mm < 0.0 or tol_mm > HORIZONTAL_EDGE_WAIVER_MAX_TOL_MM:
            rejected_waivers.append({
                "name": wname, "cr_id": cr_id,
                "reason": f"tolerance_mm={tol_mm} out of allowed bounds [0, {HORIZONTAL_EDGE_WAIVER_MAX_TOL_MM}]",
            })
            continue

        bb_vals, bb_err = _validate_bbox_mm(w.get("bbox_mm"))
        if bb_err is not None:
            rejected_waivers.append({"name": wname, "cr_id": cr_id, "reason": bb_err})
            continue

        valid_waivers.append({
            "name": wname,
            "cr_id": cr_id,
            "rationale": rationale,
            "cr_verified_in_specs": cr_verified,
            "cr_source": cr_source_info,
            "max_length_mm": max_len,
            "tolerance_mm": tol_mm,
            "bbox_mm": bb_vals,
        })

    return valid_waivers, rejected_waivers, cr_source_info


def _match_horizontal_edge_waiver(item, valid_waivers):
    """Return matched horizontal_edge_waiver dict if item center lies in bbox_mm +/- tolerance_mm and length <= max_length_mm."""
    if not valid_waivers or item.get("kind") != "HORIZONTAL_FLAT_START_EDGE":
        return None
    c3 = _extract_item_center_3d(item)
    raw_len = item.get("edge_length_mm")
    if c3 is None or not _is_finite_number(raw_len):
        return None
    cx, cy, cz = c3
    edge_len = float(raw_len)
    for w in valid_waivers:
        if edge_len > w["max_length_mm"] + 1e-6:
            continue
        tol = w["tolerance_mm"]
        x0, y0, z0, x1, y1, z1 = w["bbox_mm"]
        if x0 - tol <= cx <= x1 + tol and y0 - tol <= cy <= y1 + tol and z0 - tol <= cz <= z1 + tol:
            return w
    return None


def lookup_manufacturing_plan(plan_path, step_file):
    """Resolve part entry from print_manufacturing_plan.json by filename, stem, or part_id."""
    with open(plan_path, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    base = os.path.basename(step_file)
    stem = os.path.splitext(base)[0]
    entries = data.get("parts", data) if isinstance(data, dict) else data
    if isinstance(entries, dict):
        for k, v in entries.items():
            if not isinstance(v, dict):
                continue
            sf = os.path.basename(str(v.get("step_file", "")))
            if k in (base, stem) or sf == base or os.path.splitext(sf)[0] == stem or v.get("part_id") == stem:
                out = dict(v)
                out.setdefault("part_id", k)
                return out
    elif isinstance(entries, list):
        for v in entries:
            if not isinstance(v, dict):
                continue
            sf = os.path.basename(str(v.get("step_file", "")))
            if sf == base or os.path.splitext(sf)[0] == stem or v.get("part_id") == stem:
                return dict(v)
    return None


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
        f"DFM GEOMETRY AUDITOR v2.3.2 — {os.path.basename(report['file'])} | "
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
        # Overlay micro air-gap slits (floating strips / un-merged near-misses)
        for k, sl in enumerate(report.get("micro_air_slits", [])):
            mp = sl["midpoint"]
            ax.scatter([mp[i0]], [mp[i1]], s=115, marker="^", c="#00d2d3", edgecolors="white", linewidths=1.0, zorder=12)
            if k < 5:
                ax.annotate(
                    f"SL{k+1}: {sl['gap_mm']:.2f}mm",
                    (mp[i0], mp[i1]), xytext=(-35, -14), textcoords="offset points",
                    color="#00d2d3", fontsize=8, fontweight="bold",
                )
        # Overlay acute knife-edge slivers / pinch crevices
        for k, kn in enumerate(report.get("knife_slivers", [])):
            mp = kn["midpoint"]
            ax.scatter([mp[i0]], [mp[i1]], s=105, marker="v", c="#ff9f43", edgecolors="white", linewidths=0.9, zorder=12)
            if k < 5:
                ax.annotate(
                    f"KN{k+1}: {kn['wedge_deg']:.0f}°",
                    (mp[i0], mp[i1]), xytext=(6, -16), textcoords="offset points",
                    color="#ff9f43", fontsize=8, fontweight="bold",
                )
        # Overlay flat floating ceilings (>70 deg)
        if report.get("overhangs"):
            for k, cl in enumerate([c for c in report["overhangs"]["clusters"] if c.get("is_flat_ceiling")][:5]):
                c = cl["center_3d"]
                ax.scatter([c[i0]], [c[i1]], s=100, marker="s", c="#ffd32a", edgecolors="black", linewidths=0.9, zorder=11)
        # Overlay floating mid-air starts & horizontal mid-air ridges (v1.9.1)
        for k, fs in enumerate(report.get("floating_midair_starts", [])[:6]):
            c = fs["center_3d"]
            ax.scatter([c[i0]], [c[i1]], s=115, marker="*", c="#ff3838", edgecolors="yellow", linewidths=0.9, zorder=13)
        for k, he in enumerate(report.get("horizontal_midair_edges", [])[:6]):
            c = he["center_3d"]
            ax.scatter([c[i0]], [c[i1]], s=95, marker="P", c="#ff6b35", edgecolors="white", linewidths=0.9, zorder=13)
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
        f"[1] THIN WALLS / FINS (< {report['t_min_mm']} mm): {len(report['thin_walls'])} cluster(s)",
    ]
    for k, tw in enumerate(report["thin_walls"][:5]):
        lines.append(f"  - W{k+1}: t={tw['thickness_mm']:.3f} mm @ {tw['midpoint']} [{tw.get('source','pair')}]")
    lines.append(f"[2] MICRO AIR-GAP SLITS (< {report.get('slit_max_mm', 0.8)} mm): {len(report.get('micro_air_slits', []))}")
    for k, sl in enumerate(report.get("micro_air_slits", [])[:4]):
        lines.append(f"  - SL{k+1}: gap={sl['gap_mm']:.3f} mm @ {sl['midpoint']}")
    lines.append(f"[3] ACUTE KNIFE / PINCH SLIVERS (< 22°): {len(report.get('knife_slivers', []))}")
    for k, kn in enumerate(report.get("knife_slivers", [])[:4]):
        lines.append(f"  - KN{k+1}: {kn['wedge_deg']:.1f}° ({kn['kind'][:6]}) L={kn['edge_length_mm']}mm @ {kn['midpoint']}")
    lines.append(f"[4] HALF-MOON BORES (< 340°): {len(report['half_moon_bores'])} | OBLIQUE: {len(report['oblique_bores'])}")
    for k, hm in enumerate(report["half_moon_bores"][:3]):
        lines.append(f"  - HM{k+1}: Ø{hm['diameter_mm']} mm, span {hm['min_angular_span_deg']:.0f}° @ {hm['center_3d']}")
    if report["overhangs"] is not None:
        oh = report["overhangs"]
        abrupt = report.get("abrupt_planar_overhangs", [])
        lines.append(
            f"[5] OVERHANGS (>{oh['max_overhang_deg_limit']}°): {oh['bad_area_mm2']} mm² "
            f"(FLAT >70°: {oh['flat_ceiling_area_mm2']} mm² | ABRUPT LEDGES: {len(abrupt)})"
        )
        for k, ab in enumerate(abrupt[:3]):
            lines.append(f"  - LEDGE{k+1}: {ab['area_mm2']} mm² ({ab['overhang_deg']}°) @ {ab['center_3d']}")
        for k, cl in enumerate([c for c in oh["clusters"] if c.get("is_flat_ceiling")][:2]):
            lines.append(f"  - FLAT{k+1}: {cl['area_mm2']} mm² ({cl['max_overhang_deg']}°) @ {cl['center_3d']}")
        fls = report.get("floating_midair_starts", [])
        hedges = report.get("horizontal_midair_edges", [])
        lines.append(f"[6] MID-AIR FLOATING STARTS: {len(fls)} face(s) | HORIZ. RIDGES/EDGES: {len(hedges)}")
        for k, he in enumerate(hedges[:3]):
            lines.append(f"  - HEDGE{k+1}: [{he['severity']}] {he['kind'][:16]} L={he['edge_length_mm']}mm @ {he['center_3d']}")
    ax4.text(
        0.03, 0.96, "\n".join(lines),
        transform=ax4.transAxes, va="top", ha="left",
        color="#f1f2f6", fontsize=9, family="monospace",
    )

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    plt.savefig(png_path, facecolor=fig.get_facecolor())
    plt.close(fig)


def _dilate_mask_px(mask_u8, radius_px):
    """Fast C-level 2D square/disk morphological dilation via Pillow MaxFilter (fallback: NumPy)."""
    r = max(1, int(radius_px))
    try:
        from PIL import Image, ImageFilter
        img = Image.fromarray(mask_u8, mode="L")
        k = 2 * r + 1
        # Pillow MaxFilter supports arbitrary odd sizes; chain smaller passes if very large
        if k <= 15:
            out = np.asarray(img.filter(ImageFilter.MaxFilter(k)), dtype=np.uint8)
        else:
            cur = img
            rem = r
            while rem > 0:
                step = min(rem, 7)
                cur = cur.filter(ImageFilter.MaxFilter(2 * step + 1))
                rem -= step
            out = np.asarray(cur, dtype=np.uint8)
        return out > 0
    except Exception:
        # Pure NumPy separable max-filter fallback
        b = mask_u8 > 0
        h, w = b.shape
        out = b.copy()
        for dy in range(-r, r + 1):
            if dy == 0:
                continue
            if dy > 0:
                out[dy:, :] |= b[:-dy, :]
            else:
                out[:dy, :] |= b[-dy:, :]
        out2 = out.copy()
        for dx in range(-r, r + 1):
            if dx == 0:
                continue
            if dx > 0:
                out2[:, dx:] |= out[:, :-dx]
            else:
                out2[:, :dx] |= out[:, -dx:]
        return out2


def _connected_components_2d(bin_mask, min_pixels=4):
    """Fast pure-Python BFS 8-connected components ONLY on sparse positive pixels."""
    ys, xs = np.nonzero(bin_mask)
    if len(ys) < min_pixels:
        return []
    h, w = bin_mask.shape
    visited = np.zeros((h, w), dtype=np.uint8)
    comps = []
    for idx in range(len(ys)):
        sy, sx = int(ys[idx]), int(xs[idx])
        if visited[sy, sx]:
            continue
        visited[sy, sx] = 1
        stack = [(sy, sx)]
        pts = []
        while stack:
            cy, cx = stack.pop()
            pts.append((cy, cx))
            y0 = max(0, cy - 1)
            y1 = min(h - 1, cy + 1)
            x0 = max(0, cx - 1)
            x1 = min(w - 1, cx + 1)
            for ny in range(y0, y1 + 1):
                for nx in range(x0, x1 + 1):
                    if bin_mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = 1
                        stack.append((ny, nx))
        if len(pts) >= min_pixels:
            comps.append(pts)
    return comps


def audit_slice_by_slice_sla(shape, build_axis, dz=0.50, max_deg=52.0, tess_tol=0.20):
    """
    Physical Layer-by-Layer 2D Slicer (v2.0.0 — uncheatable SLA/FDM printability audit).
    Slices the tessellated solid every `dz` mm along `build_axis` and compares each slice
    `M[k]` against `M[k-1]` dilated by `dz * tan(max_deg)`:
      1. `SLICE_FLOATING_ISLAND`: connected component of `M[k]` (z >= 0.8 mm, area >= 4 mm²)
         with ZERO overlap with dilated `M[k-1]` -> physically prints detached in mid-air!
      2. `SLICE_ABRUPT_HORIZONTAL_JUMP`: attached wall/rib/ceiling suddenly jutting out
         >= 2.0 mm past `M[k-1]` in a single slice (area >= 12 mm²) -> catches 90° ledges
         while passing <= 45° progressive ramps with 0.0 mm² unsupported!
      3. Classifies each defect as `internal_enclosed` (inside closed cavity / unreachable
         by clippers) vs `external`.
    """
    if build_axis is None:
        return None
    e3 = np.array([build_axis.x, build_axis.y, build_axis.z], dtype=float)
    n3 = float(np.linalg.norm(e3))
    if n3 < 1e-9:
        return None
    e3 /= n3
    ref = np.array([1.0, 0.0, 0.0]) if abs(e3[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    e1 = np.cross(ref, e3)
    e1 /= float(np.linalg.norm(e1))
    e2 = np.cross(e3, e1)

    verts, tris = shape.tessellate(tess_tol)
    if not tris:
        return {"slices": 0, "dz_mm": dz, "res_mm": 0.35, "floating_islands": [], "abrupt_jumps": [], "total_jump_area_mm2": 0.0}

    V = np.array([[p.x, p.y, p.z] for p in verts], dtype=float)
    T = np.array(tris, dtype=int)
    # Project vertices to printer frame (X, Y, Z_build)
    X_all = V @ e1
    Y_all = V @ e2
    Z_all = V @ e3
    z_min = float(np.min(Z_all))
    z_max = float(np.max(Z_all))
    span_z = z_max - z_min
    if span_z < 1.0:
        return {"slices": 0, "dz_mm": dz, "res_mm": 0.35, "floating_islands": [], "abrupt_jumps": [], "total_jump_area_mm2": 0.0}
    Z_rel = Z_all - z_min

    # Adaptive grid resolution (<= 800 px max dimension, 0.35..0.50 mm) & dz (0.50..0.80 mm)
    x_min, x_max = float(np.min(X_all)) - 2.0, float(np.max(X_all)) + 2.0
    y_min, y_max = float(np.min(Y_all)) - 2.0, float(np.max(Y_all)) + 2.0
    res = max(0.35, min(0.50, max(x_max - x_min, y_max - y_min) / 800.0))
    dz_eff = max(float(dz), min(0.80, span_z / 550.0))
    W = int(math.ceil((x_max - x_min) / res)) + 1
    H = int(math.ceil((y_max - y_min) / res)) + 1
    px_area = res * res

    # Precompute triangle Z bounds & coordinates
    P_tri = np.stack([X_all[T], Y_all[T], Z_rel[T]], axis=-1)  # (N, 3, 3)
    tz = P_tri[:, :, 2]
    tz_min = np.min(tz, axis=1)
    tz_max = np.max(tz, axis=1)

    n_slices = int(math.floor(span_z / dz_eff))
    # Dilation radii:
    # - r_isl: reach to consider two slices physically connected (dz * tan(55°) + 1px)
    # - r_ang: allowed progressive ramp growth per slice (dz * tan(max_deg) + 1px tolerance for curved skins)
    r_isl = max(2, int(math.ceil((dz_eff * 1.43) / res)))
    r_ang = max(2, int(math.ceil((dz_eff * math.tan(math.radians(max_deg))) / res)) + 1)
    min_isl_px = max(4, int(math.ceil(4.0 / px_area)))
    min_jmp_px = max(8, int(math.ceil(12.0 / px_area)))
    min_cantilever_px = max(3, int(math.ceil(2.0 / res)))

    raw_islands = []
    raw_jumps = []
    prev_mask = None
    prev_dil_isl = None
    prev_dil_ang = None

    def to_world_3d(cx_grid, cy_grid, zk):
        wx = x_min + (cx_grid + 0.5) * res
        wy = y_min + (cy_grid + 0.5) * res
        wz = z_min + zk
        pt = wx * e1 + wy * e2 + wz * e3
        return [round(float(pt[0]), 2), round(float(pt[1]), 2), round(float(pt[2]), 2)]

    def is_blob_enclosed(mask_2d, cy, cx):
        """Check if (cy, cx) is surrounded on >= 3 cardinal rays by solid walls (enclosed internal cavity)."""
        hits = 0
        if np.any(mask_2d[cy, :max(0, cx - 2)]):
            hits += 1
        if np.any(mask_2d[cy, min(W, cx + 3):]):
            hits += 1
        if np.any(mask_2d[:max(0, cy - 2), cx]):
            hits += 1
        if np.any(mask_2d[min(H, cy + 3):, cx]):
            hits += 1
        return hits >= 3

    for k in range(n_slices):
        zk = (k + 0.5) * dz_eff + 1.37e-4  # tiny irrational-like offset avoids exact vertex hits
        sel = (tz_min < zk) & (tz_max > zk)
        if not np.any(sel):
            prev_mask = None
            continue
        tris_k = P_tri[sel]  # (M, 3, 3)
        z_k = tris_k[:, :, 2]
        above = z_k > zk
        cnt_above = np.sum(above, axis=1)
        # Lone vertex index per triangle: if 1 above -> that vertex; if 2 above -> the 1 below
        lone_mask = np.where(cnt_above[:, None] == 1, above, ~above)
        # Gather lone (v0) and the two other vertices (v1, v2)
        order = np.argsort(~lone_mask, axis=1)  # col 0 is lone vertex, cols 1,2 are opposite side
        idx_m = np.arange(tris_k.shape[0])[:, None]
        tri_ord = tris_k[idx_m, order]  # (M, 3, 3)
        v0 = tri_ord[:, 0, :]
        v1 = tri_ord[:, 1, :]
        v2 = tri_ord[:, 2, :]
        t1 = (zk - v0[:, 2]) / (v1[:, 2] - v0[:, 2])
        t2 = (zk - v0[:, 2]) / (v2[:, 2] - v0[:, 2])
        x0 = v0[:, 0] + t1 * (v1[:, 0] - v0[:, 0])
        y0 = v0[:, 1] + t1 * (v1[:, 1] - v0[:, 1])
        x1 = v0[:, 0] + t2 * (v2[:, 0] - v0[:, 0])
        y1 = v0[:, 1] + t2 * (v2[:, 1] - v0[:, 1])

        # Orient segments so y_lo <= y_hi
        swap = y0 > y1
        xa = np.where(swap, x1, x0)
        ya = np.where(swap, y1, y0)
        xb = np.where(swap, x0, x1)
        yb = np.where(swap, y0, y1)
        dy = yb - ya
        keep = dy > 1e-9
        if not np.any(keep):
            prev_mask = None
            continue
        xa, ya, xb, yb, dy = xa[keep], ya[keep], xb[keep], yb[keep], dy[keep]

        # Vectorized scanline even-odd rasterization
        iy_lo = np.maximum(0, np.ceil((ya - y_min) / res - 0.5).astype(np.int32))
        iy_hi = np.minimum(H - 1, np.floor((yb - y_min) / res - 0.5).astype(np.int32))
        counts = iy_hi - iy_lo + 1
        valid_s = counts > 0
        if not np.any(valid_s):
            prev_mask = None
            continue
        xa, ya, xb, yb, dy = xa[valid_s], ya[valid_s], xb[valid_s], yb[valid_s], dy[valid_s]
        iy_lo, counts = iy_lo[valid_s], counts[valid_s]

        total_cross = int(np.sum(counts))
        if total_cross == 0:
            prev_mask = None
            continue
        seg_rep = np.repeat(np.arange(len(counts), dtype=np.int32), counts)
        offsets = np.arange(total_cross, dtype=np.int32) - np.repeat(np.cumsum(counts) - counts, counts)
        iy_all = iy_lo[seg_rep] + offsets
        y_row = y_min + (iy_all + 0.5) * res
        x_cross = xa[seg_rep] + ((y_row - ya[seg_rep]) / dy[seg_rep]) * (xb[seg_rep] - xa[seg_rep])
        ix_all = np.clip(np.ceil((x_cross - x_min) / res - 0.5).astype(np.int32), 0, W - 1)

        diff = np.zeros((H, W), dtype=np.uint8)
        np.add.at(diff, (iy_all, ix_all), 1)
        cur_mask = (np.cumsum(diff, axis=1) & 1).astype(np.uint8)

        # Skip bed contact slices (z <= 0.85 mm)
        if zk >= 0.85 and prev_mask is not None:
            # Fast pre-check before dilating (only compute dilations if cur_mask grew past prev_mask)
            grown = (cur_mask > 0) & (prev_mask == 0)
            if int(np.sum(grown)) >= min_isl_px:
                prev_dil_isl = _dilate_mask_px(prev_mask * 255, r_isl)
                prev_dil_ang = _dilate_mask_px(prev_mask * 255, r_ang) if r_ang != r_isl else prev_dil_isl

                # 1. Floating Mid-Air Islands: components of cur_mask with 0 overlap on prev_dil_isl
                unreached = (cur_mask > 0) & (~prev_dil_isl)
                island_pixels = np.zeros((H, W), dtype=np.uint8)
                if int(np.sum(unreached)) >= min_isl_px:
                    # Only inspect connected components of cur_mask seeded from unreached pixels
                    c_visited = np.zeros((H, W), dtype=np.uint8)
                    uy, ux = np.nonzero(unreached)
                    for idx_u in range(len(uy)):
                        sy, sx = int(uy[idx_u]), int(ux[idx_u])
                        if c_visited[sy, sx]:
                            continue
                        # Flood fill inside cur_mask to see if entire component touches prev_dil_isl
                        c_visited[sy, sx] = 1
                        stack = [(sy, sx)]
                        pts = []
                        touches_prev = False
                        while stack:
                            cy, cx = stack.pop()
                            pts.append((cy, cx))
                            if prev_dil_isl[cy, cx]:
                                touches_prev = True
                            y0i, y1i = max(0, cy - 1), min(H - 1, cy + 1)
                            x0i, x1i = max(0, cx - 1), min(W - 1, cx + 1)
                            for ny in range(y0i, y1i + 1):
                                for nx in range(x0i, x1i + 1):
                                    if cur_mask[ny, nx] and not c_visited[ny, nx]:
                                        c_visited[ny, nx] = 1
                                        stack.append((ny, nx))
                        if not touches_prev and len(pts) >= min_isl_px:
                            area = round(len(pts) * px_area, 2)
                            cy_m = sum(p[0] for p in pts) / len(pts)
                            cx_m = sum(p[1] for p in pts) / len(pts)
                            for py, px_i in pts:
                                island_pixels[py, px_i] = 1
                            raw_islands.append({
                                "kind": "SLICE_FLOATING_ISLAND",
                                "severity": "VETO",
                                "area_mm2": area,
                                "height_above_plate_mm": round(zk, 2),
                                "center_3d": to_world_3d(cx_m, cy_m, zk),
                                "internal_enclosed": is_blob_enclosed(prev_mask > 0, int(round(cy_m)), int(round(cx_m))),
                            })

                # 2. Abrupt Horizontal Wall / Ledge Jumps (Kevin's green sketch test: | | vs / /)
                jump_mask = (cur_mask > 0) & (~prev_dil_ang) & (island_pixels == 0)
                if int(np.sum(jump_mask)) >= min_jmp_px:
                    # Dilate prev_mask further by min_cantilever_px to confirm true >= 2.0 mm overhang jump
                    deep_reach = _dilate_mask_px(prev_mask * 255, r_ang + min_cantilever_px)
                    for pts in _connected_components_2d(jump_mask, min_pixels=min_jmp_px):
                        # Require blob to protrude genuinely past r_ang + min_cantilever_px (not thin skin curve)
                        deep_pts = [p for p in pts if not deep_reach[p[0], p[1]]]
                        if not deep_pts:
                            continue
                        area = round(len(pts) * px_area, 2)
                        ys_p = [p[0] for p in pts]
                        xs_p = [p[1] for p in pts]
                        span_mm = round(math.hypot(max(xs_p) - min(xs_p), max(ys_p) - min(ys_p)) * res, 1)
                        cy_m = sum(ys_p) / len(pts)
                        cx_m = sum(xs_p) / len(pts)
                        raw_jumps.append({
                            "kind": "SLICE_ABRUPT_HORIZONTAL_JUMP",
                            "severity": "VETO",
                            "area_mm2": area,
                            "span_mm": span_mm,
                            "height_above_plate_mm": round(zk, 2),
                            "center_3d": to_world_3d(cx_m, cy_m, zk),
                            "internal_enclosed": is_blob_enclosed((cur_mask > 0) | (prev_mask > 0), int(round(cy_m)), int(round(cx_m))),
                        })

        prev_mask = cur_mask

    # Deduplicate findings across adjacent slices within 8 mm in 3D (keep worst area per cluster)
    def dedup_3d(items, tol_mm=8.0):
        out = []
        for it in sorted(items, key=lambda x: -x["area_mm2"]):
            c = it["center_3d"]
            merged = False
            for o in out:
                oc = o["center_3d"]
                if math.sqrt((c[0] - oc[0]) ** 2 + (c[1] - oc[1]) ** 2 + (c[2] - oc[2]) ** 2) < tol_mm:
                    o["slice_hits"] = int(o.get("slice_hits", 1)) + 1
                    merged = True
                    break
            if not merged:
                it["slice_hits"] = 1
                out.append(it)
        return sorted(out, key=lambda x: -x["area_mm2"])

    islands = dedup_3d(raw_islands, tol_mm=8.0)
    jumps = dedup_3d(raw_jumps, tol_mm=8.0)
    return {
        "slices": n_slices,
        "dz_mm": round(dz_eff, 3),
        "res_mm": round(res, 3),
        "max_deg_limit": max_deg,
        "floating_islands": islands,
        "abrupt_jumps": jumps,
        "total_island_area_mm2": round(sum(x["area_mm2"] for x in islands), 2),
        "total_jump_area_mm2": round(sum(x["area_mm2"] for x in jumps), 2),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generic 3D DFM Geometry Auditor v2.3.2 (Physical Layer-by-Layer Slicer + Supported Island Zones + Horizontal Edge Waivers + Hardened CR & Flat-Cluster Checks)")
    parser.add_argument("step_file", help="Path to .step / .stp / .brep file")
    parser.add_argument("--plan", type=str, default=None, help="Path to print_manufacturing_plan.json (Single Source of Truth for process, build_axis & supports_policy)")
    parser.add_argument("--specs-dir", type=str, default=None, help="Optional path to specs/ directory containing CHANGE_REQUESTS.json for verifying supported_island_zones cr_id")
    parser.add_argument("--process", choices=["fdm", "sla", "cnc"], default=None, help="Manufacturing process (sets default t_min; auto-resolved if --plan is given)")
    parser.add_argument("--t-min", type=float, default=None, help="Override minimum local wall thickness (mm)")
    parser.add_argument("--build-axis", type=str, default=None, help="Print build direction (+X/-X/+Y/-Y/+Z/-Z; auto-resolved if --plan is given)")
    parser.add_argument("--max-overhang", type=float, default=45.0, help="Max self-supporting overhang angle (deg)")
    parser.add_argument("--json", type=str, default=None, help="Output JSON report path")
    parser.add_argument("--png", type=str, default=None, help="Output diagnostic PNG path")
    parser.add_argument("--strict-overhang-area", type=float, default=25.0, help="Flat overhang area threshold (mm²) triggering VETO")
    parser.add_argument("--abrupt-flat-deg", type=float, default=65.0, help="Abrupt planar flat-ledge overhang threshold (deg, default 65)")
    parser.add_argument("--abrupt-flat-area", type=float, default=6.0, help="Min area (mm²) for abrupt planar flat-ledge VETO (default 6.0)")
    parser.add_argument("--abrupt-steep-deg", type=float, default=52.0, help="Steep planar overhang threshold (deg, default 52)")
    parser.add_argument("--abrupt-steep-area", type=float, default=25.0, help="Min area (mm²) for steep planar overhang VETO (default 25.0)")
    parser.add_argument("--allow-abrupt-overhangs", action="store_true", help="Downgrade abrupt planar overhang ledges to WARN (only when supports_policy=SUPPORTS_ALLOWED)")
    parser.add_argument("--slit-max", type=float, default=0.80, help="Max hairline air-gap slit width (mm) triggering VETO (default 0.80)")
    parser.add_argument("--knife-deg", type=float, default=22.0, help="Acute dihedral wedge/crevice threshold (deg) triggering VETO (default 22.0)")
    parser.add_argument("--allow-knife-slivers", action="store_true", help="Report knife slivers as WARN instead of VETO (only for intentional sharp blades)")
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

    plan_entry = None
    unregistered_in_plan = False
    if args.plan:
        plan_entry = lookup_manufacturing_plan(args.plan, args.step_file)
        if plan_entry is None:
            unregistered_in_plan = True
        else:
            if args.process is None and plan_entry.get("process"):
                p_low = str(plan_entry["process"]).lower()
                if p_low in PROCESS_DEFAULTS:
                    args.process = p_low
            if args.build_axis is None and plan_entry.get("build_axis"):
                ba = str(plan_entry["build_axis"]).strip()
                if ba.upper() not in ("NONE", "N/A", "CNC"):
                    args.build_axis = ba
            sp_pol = str(plan_entry.get("supports_policy", "")).upper()
            sla_supports_mode = False
            minimal_supports_mode = False
            if sp_pol in ("SUPPORTS_ALLOWED", "FULL_SUPPORTS", "RAFT"):
                args.allow_abrupt_overhangs = True
                if args.process == "sla" and args.strict_overhang_area == 25.0:
                    sla_supports_mode = True
                    args.strict_overhang_area = 600.0
            elif sp_pol in ("MINIMAL_INTERNAL_SUPPORTS", "SUPPORTS_FOR_INTERNAL_POCKET"):
                # v2.0.0 STRICT CAP: MINIMAL_INTERNAL_SUPPORTS is NOT a blanket bypass!
                # Allows ONLY localized small supportable ledges (<= 250 mm² total, ZERO floating islands,
                # ZERO enclosed internal 90° cavity ceilings >= 25 mm²).
                minimal_supports_mode = True
                if args.process == "sla" and args.strict_overhang_area == 25.0:
                    sla_supports_mode = True
                    args.strict_overhang_area = 250.0
            if plan_entry.get("allow_knife_slivers"):
                args.allow_knife_slivers = True

    if args.process is None:
        args.process = "sla"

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
    all_slits = []
    all_knives = []
    all_hm = []
    all_ob = []
    sealed_voids = []
    cnc_sheet_reports = []
    oh_report = None
    total_vol = 0.0
    total_faces = 0

    cnc_3d_allowed = bool(plan_entry.get("cnc_3d_allowed", False)) if plan_entry else False
    cnc_max_bends = int(plan_entry.get("max_bends", 0)) if (plan_entry and plan_entry.get("max_bends") is not None) else 0
    # Also auto-detect `1 bend` only if explicitly declared in material/notes when max_bends absent
    if plan_entry and plan_entry.get("max_bends") is None:
        notes_l = (str(plan_entry.get("material", "")) + " " + str(plan_entry.get("notes", ""))).lower()
        if "1 bend" in notes_l or "1 pli" in notes_l:
            cnc_max_bends = 1
    cnc_max_thk = float(plan_entry.get("max_plate_thickness_mm", 3.5)) if plan_entry else 3.5

    for s_idx, solid in enumerate(solids):
        total_vol += solid.Volume
        total_faces += len(solid.Faces)
        if args.process == "cnc" and not cnc_3d_allowed:
            csr = audit_cnc_sheetmetal_2d(solid, max_bends=cnc_max_bends, max_thickness_mm=cnc_max_thk)
            csr["solid_idx"] = s_idx
            cnc_sheet_reports.append(csr)
        if len(solid.Shells) > 1:
            sealed_voids.append({
                "solid_idx": s_idx,
                "shell_count": len(solid.Shells),
                "void_count": len(solid.Shells) - 1,
                "reason": f"Solid #{s_idx} contains {len(solid.Shells)-1} sealed internal hollow cavity/cavities (un-drainable SLA liquid resin trap!)",
            })
        tw, sl, e2f, eobjs = audit_thin_walls_and_slits(solid, t_min=t_min, slit_max=args.slit_max)
        for item in tw:
            item["solid_idx"] = s_idx
        for item in sl:
            item["solid_idx"] = s_idx
        all_thin.extend(tw)
        all_slits.extend(sl)

        kn = audit_knife_edge_slivers(solid, e2f, eobjs, max_wedge_deg=args.knife_deg)
        for item in kn:
            item["solid_idx"] = s_idx
            if args.allow_knife_slivers:
                item["severity"] = "WARN"
        all_knives.extend(kn)

        hm, ob = audit_concave_bores(solid)
        for item in hm:
            item["solid_idx"] = s_idx
        for item in ob:
            item["solid_idx"] = s_idx
        all_hm.extend(hm)
        all_ob.extend(ob)

    oh_report = None
    bed_contact = None
    abrupt_overhangs = []
    floating_starts = []
    horiz_midair_edges = []
    slice_audit = None
    waived_supported_islands = []
    rejected_supported_zones = []
    cr_source_info = None
    waived_horizontal_edges = []
    rejected_hedge_waivers = []
    hedge_cr_source_info = None
    if build_vec is not None:
        # Run overhang, bed-contact, abrupt-ledge, floating-start, horizontal edge & v2.0.0 physical layer-by-layer slicer
        oh_report = audit_overhangs(shape, build_vec, max_overhang_deg=args.max_overhang)
        bed_contact = audit_fdm_bed_contact(shape, build_vec)
        abrupt_overhangs = audit_abrupt_planar_overhangs(
            shape,
            build_vec,
            flat_deg=args.abrupt_flat_deg,
            flat_min_area=args.abrupt_flat_area,
            steep_deg=args.abrupt_steep_deg,
            steep_min_area=args.abrupt_steep_area,
        )
        floating_starts = audit_floating_midair_starts(shape, build_vec, min_area=4.0, plate_tol=0.6)
        horiz_midair_edges = audit_horizontal_midair_edges(shape, build_vec, min_ridge_len=6.0, min_flat_len=8.0, min_face_area=4.0, plate_tol=0.8)
        slice_audit = audit_slice_by_slice_sla(shape, build_vec, dz=0.50, max_deg=52.0, tess_tol=0.20)

        # v2.3.0 Anti-Cheat Policy Enforcement:
        # Plain `allow_floating_islands: true` without `human_approved_waiver: true` is IGNORED!
        human_waiver = bool(plan_entry and plan_entry.get("human_approved_waiver") is True)
        sp_pol_eff = str(plan_entry.get("supports_policy", "")).strip().upper() if plan_entry else ""
        if plan_entry and plan_entry.get("allow_floating_islands") and not human_waiver:
            print("  [WARN-ANTI-CHEAT] Ignoring unapproved `allow_floating_islands: true` in manufacturing plan (requires explicit `human_approved_waiver: true`).")

        valid_supported_zones, rejected_supported_zones, cr_source_info = _validate_supported_island_zones(
            plan_entry, args.step_file, plan_path=args.plan, specs_dir=args.specs_dir
        )
        for rz in rejected_supported_zones:
            print(f"  [WARN-ANTI-CHEAT] Rejected supported_island_zone '{rz.get('zone')}': {rz.get('reason')}")

        def _try_waive_island(item, source_label):
            if sp_pol_eff != "SUPPORTS_ALLOWED" or not human_waiver or not valid_supported_zones:
                return False
            matched, axis_pos = _match_supported_island_zone(item, valid_supported_zones, build_vec)
            if matched is None:
                return False
            item["severity"] = "WARN"
            item["waived_by_cr"] = matched["cr_id"]
            item["waived_zone"] = matched["zone"]
            rec = {
                "source": source_label,
                "kind": item.get("kind"),
                "area_mm2": float(item.get("area_mm2", 0.0)),
                "center_3d": _extract_item_center_3d(item),
                "height_above_plate_mm": item.get("height_above_plate_mm"),
                "axis_pos_mm": axis_pos,
                "cr_id": matched["cr_id"],
                "zone": matched["zone"],
                "max_area_mm2": matched["max_area_mm2"],
                "rationale": matched["rationale"],
                "cr_verified_in_specs": matched["cr_verified_in_specs"],
                "cr_source": matched["cr_source"],
            }
            if "internal_enclosed" in item:
                rec["internal_enclosed"] = bool(item.get("internal_enclosed"))
            waived_supported_islands.append(rec)
            return True

        valid_hedge_waivers, rejected_hedge_waivers, hedge_cr_source_info = _validate_horizontal_edge_waivers(
            plan_entry, args.step_file, plan_path=args.plan, specs_dir=args.specs_dir
        )
        for rw in rejected_hedge_waivers:
            print(f"  [WARN-ANTI-CHEAT] Rejected horizontal_edge_waiver '{rw.get('name')}': {rw.get('reason')}")

        def _try_waive_hedge(item):
            if sp_pol_eff not in ("MINIMAL_INTERNAL_SUPPORTS", "SUPPORTS_ALLOWED") or not human_waiver or not valid_hedge_waivers:
                return False
            matched = _match_horizontal_edge_waiver(item, valid_hedge_waivers)
            if matched is None:
                return False
            item["severity"] = "WARN"
            item["waived_by_cr"] = matched["cr_id"]
            item["waived_horizontal_edge"] = matched["name"]
            waived_horizontal_edges.append({
                "name": matched["name"],
                "kind": item.get("kind"),
                "edge_length_mm": float(item.get("edge_length_mm", 0.0)),
                "max_length_mm": matched["max_length_mm"],
                "tolerance_mm": matched["tolerance_mm"],
                "bbox_mm": matched["bbox_mm"],
                "center_3d": _extract_item_center_3d(item),
                "height_above_plate_mm": item.get("height_above_plate_mm"),
                "cr_id": matched["cr_id"],
                "rationale": matched["rationale"],
                "cr_verified_in_specs": matched["cr_verified_in_specs"],
                "cr_source": matched["cr_source"],
            })
            return True

        min_mode = 'minimal_supports_mode' in locals() and minimal_supports_mode
        if args.allow_abrupt_overhangs:
            # SUPPORTS_ALLOWED (full external supports): downgrade external ledges; keep mid-air bevels & giant enclosed internal jumps strict
            for ab in abrupt_overhangs:
                ab["severity"] = "WARN"
            for fs in floating_starts:
                if (human_waiver and fs["area_mm2"] < 20.0) or (fs["kind"] == "FLOATING_FLAT_ISLAND" and fs["area_mm2"] < 15.0):
                    fs["severity"] = "WARN"
                else:
                    _try_waive_island(fs, "floating_midair_starts")
            for he in horiz_midair_edges:
                if not _try_waive_hedge(he) and he["kind"] == "HORIZONTAL_FLAT_START_EDGE":
                    he["severity"] = "WARN"
            if slice_audit:
                for si in slice_audit["floating_islands"]:
                    if human_waiver and si["area_mm2"] < 20.0:
                        si["severity"] = "WARN"
                    else:
                        _try_waive_island(si, "slice_floating_islands")
                for sj in slice_audit["abrupt_jumps"]:
                    if not sj.get("internal_enclosed") or sj["area_mm2"] < 600.0:
                        sj["severity"] = "WARN"
        elif min_mode:
            # MINIMAL_INTERNAL_SUPPORTS (v2.0.0 capped): ONLY small localized ledges <= 250 mm² total!
            tot_abrupt = sum(x["area_mm2"] for x in abrupt_overhangs)
            if tot_abrupt <= 250.0:
                for ab in abrupt_overhangs:
                    ab["severity"] = "WARN"
            for fs in floating_starts:
                if human_waiver and fs["area_mm2"] < 20.0:
                    fs["severity"] = "WARN"
            for he in horiz_midair_edges:
                _try_waive_hedge(he)
            if slice_audit:
                for si in slice_audit["floating_islands"]:
                    if human_waiver and si["area_mm2"] < 20.0:
                        si["severity"] = "WARN"
                tot_jmp = float(slice_audit.get("total_jump_area_mm2", 0.0))
                for sj in slice_audit["abrupt_jumps"]:
                    # Enclosed internal jumps >= 25 mm² or total > 250 mm² ALWAYS STAY HARD VETO;
                    # small localized internal jumps < 25 mm² are WARN ONLY when human_approved_waiver is explicitly set!
                    if ((not sj.get("internal_enclosed")) or (human_waiver and sj["area_mm2"] < 25.0)) and tot_jmp <= 250.0:
                        sj["severity"] = "WARN"

    veto_reasons = []
    if unregistered_in_plan:
        veto_reasons.append(f"Part '{os.path.basename(args.step_file)}' is NOT registered in {os.path.basename(args.plan)} — lock print orientation & manufacturing rules BEFORE modeling!")
    veto_thin = [x for x in all_thin if x["thickness_mm"] < t_min]
    if veto_thin:
        veto_reasons.append(f"{len(veto_thin)} paper-thin solid wall(s)/fin(s) < {t_min} mm (min = {min(x['thickness_mm'] for x in veto_thin):.3f} mm)")
    if all_slits:
        veto_reasons.append(f"{len(all_slits)} micro air-gap slit(s) < {args.slit_max} mm (min = {min(x['gap_mm'] for x in all_slits):.3f} mm — floating strip / resin trap!)")
    veto_knives = [x for x in all_knives if x["severity"] == "VETO"]
    if veto_knives:
        veto_reasons.append(f"{len(veto_knives)} acute knife-edge sliver(s) / pinch crevice(s) < {args.knife_deg}° (min = {min(x['wedge_deg'] for x in veto_knives):.1f}°)")
    if all_hm:
        veto_reasons.append(f"{len(all_hm)} half-moon / edge-chewing bore(s) (< 340° closed rim)")
    veto_ob = [x for x in all_ob if x["severity"] == "VETO"]
    if veto_ob:
        veto_reasons.append(f"{len(veto_ob)} severe oblique tangential bore crater(s)")
    if oh_report:
        tight_margin_warns = []
        if 'sla_supports_mode' in locals() and sla_supports_mode:
            max_flat = _get_max_flat_cluster_mm2(oh_report)
            if 0.88 * args.strict_overhang_area <= max_flat <= args.strict_overhang_area:
                tight_margin_warns.append(f"flat_ceiling={max_flat:.2f} mm² >= 88% of VETO cap ({args.strict_overhang_area:.1f} mm²)")
        else:
            oh_area = float(oh_report.get("total_overhang_area_mm2", 0.0))
            if 0.88 * args.strict_overhang_area <= oh_area <= args.strict_overhang_area:
                tight_margin_warns.append(f"overhang={oh_area:.2f} mm² >= 88% of VETO cap ({args.strict_overhang_area:.1f} mm²)")
        for tmw in tight_margin_warns:
            print(f"  [WARN-MARGIN-TIGHT] {tmw} — vérifier visuellement qu'il ne s'agit pas d'un seuil ras-les-mottes (threshold-hugging) !")
        if 'sla_supports_mode' in locals() and sla_supports_mode:
            max_flat_cl = _get_max_flat_cluster_mm2(oh_report)
            if max_flat_cl > args.strict_overhang_area:
                veto_reasons.append(
                    f"Single SLA flat suction-pancake overhang cluster = {max_flat_cl:.1f} mm² (> {args.strict_overhang_area} mm²)"
                )
        elif oh_report["flat_ceiling_area_mm2"] > args.strict_overhang_area:
            veto_reasons.append(f"Flat internal/external ceiling overhang = {oh_report['flat_ceiling_area_mm2']} mm² (> {args.strict_overhang_area} mm²)")
    for csr in cnc_sheet_reports:
        for d in csr.get("defects", []):
            if d.get("severity") == "VETO":
                veto_reasons.append(f"CNC 2D/Sheet-Metal VETO [{d['kind']}]: {d['reason']}")
    veto_abrupt = [x for x in abrupt_overhangs if x["severity"] == "VETO"]
    if veto_abrupt:
        veto_reasons.append(
            f"{len(veto_abrupt)} abrupt planar overhang ledge(s)/boss-start(s) "
            f"(max = {max(x['overhang_deg'] for x in veto_abrupt):.1f}°, "
            f"total = {sum(x['area_mm2'] for x in veto_abrupt):.1f} mm² — add >=45° chamfer/ramp along build axis!)"
        )
    veto_floating = [x for x in floating_starts if x["severity"] == "VETO"]
    if veto_floating:
        kinds = sorted({x["kind"] for x in veto_floating})
        veto_reasons.append(
            f"{len(veto_floating)} floating mid-air start(s) / unanchored bevel(s) [{', '.join(kinds)}] "
            f"(max = {max(x['area_mm2'] for x in veto_floating):.1f} mm² — anchor ramp directly into lower vertical wall, never start a bevel/face in thin air!)"
        )
    veto_hedges = [x for x in horiz_midair_edges if x["severity"] == "VETO"]
    if veto_hedges:
        kinds = sorted({x["kind"] for x in veto_hedges})
        veto_reasons.append(
            f"{len(veto_hedges)} horizontal mid-air start ridge(s)/edge(s) [{', '.join(kinds)}] "
            f"(max L = {max(x['edge_length_mm'] for x in veto_hedges):.1f} mm — grow ribs/bosses progressively <= 45° from printed walls, never start a horizontal ridge in one single slice!)"
        )
    if slice_audit:
        veto_si = [x for x in slice_audit.get("floating_islands", []) if x.get("severity") == "VETO"]
        if veto_si:
            veto_reasons.append(
                f"PHYSICAL SLICER VETO: {len(veto_si)} floating mid-air island(s) detected layer-by-layer "
                f"(dz={slice_audit['dz_mm']}mm, max={max(x['area_mm2'] for x in veto_si):.1f} mm², total={sum(x['area_mm2'] for x in veto_si):.1f} mm² — physically unprintable without support!)"
            )
        veto_sj = [x for x in slice_audit.get("abrupt_jumps", []) if x.get("severity") == "VETO"]
        if veto_sj:
            n_enc = sum(1 for x in veto_sj if x.get("internal_enclosed"))
            veto_reasons.append(
                f"PHYSICAL SLICER VETO: {len(veto_sj)} abrupt 90° horizontal wall/rib jump(s) detected layer-by-layer "
                f"({n_enc} enclosed internal, max={max(x['area_mm2'] for x in veto_sj):.1f} mm², total={sum(x['area_mm2'] for x in veto_sj):.1f} mm² — grow ribs/bosses progressively <= 45° from vertical walls!)"
            )
    if sealed_voids:
        veto_reasons.append(f"{len(sealed_voids)} solid(s) with sealed internal hollow void(s) (un-drainable SLA resin trap!)")
    if args.process == "fdm" and bed_contact is not None:
        sp_pol_eff = str(plan_entry.get("supports_policy", "")).upper() if plan_entry else ""
        if sp_pol_eff not in ("SUPPORTS_ALLOWED", "RAFT", "FULL_SUPPORTS"):
            span_min, span_max = bed_contact["bed_slice_span_mm"]
            if bed_contact["bed_planar_area_mm2"] < 15.0 and span_min < 2.0:
                veto_reasons.append(
                    f"FDM ZERO/POINT BED CONTACT: bed_planar_area={bed_contact['bed_planar_area_mm2']} mm² "
                    f"(Z<=0.35mm span {span_min}x{span_max} mm) — part balances on a point/edge on the FDM build plate! "
                    "Add a real flat base at Z=0 or re-orient flat on a planar face."
                )

    # Generic Mass Budget Gate (v1.8.3): catches un-hollowed solid bricks against target_mass_g_max in plan!
    mass_budget = None
    if plan_entry and plan_entry.get("target_mass_g_max") is not None:
        rho = float(plan_entry.get("density_g_cm3", 1.19))
        est_mass_g = round((total_vol / 1000.0) * rho, 2)
        max_mass_g = float(plan_entry["target_mass_g_max"])
        mass_budget = {"density_g_cm3": rho, "mass_g": est_mass_g, "target_mass_g_max": max_mass_g, "pass": est_mass_g <= max_mass_g}
        if est_mass_g > max_mass_g:
            veto_reasons.append(
                f"MASS BUDGET EXCEEDED: {est_mass_g:.1f} g > target_mass_g_max {max_mass_g:.1f} g "
                f"(vol={total_vol/1000.0:.1f} cm³ @ {rho} g/cm³ — design internal structural ribs/hollowing + drainage!)"
            )

    allow_multi = bool(plan_entry and plan_entry.get("allow_multi_solid"))
    if len(solids) > 1 and not allow_multi:
        vols_mm3 = sorted((round(abs(float(s.Volume)), 2) for s in solids), reverse=True)
        extra_str = ", ".join(f"{v} mm³" for v in vols_mm3[1:7])
        veto_reasons.append(
            f"DETACHED_DEBRIS_SOLIDS: {len(solids)} solids in single-part STEP "
            f"(main={vols_mm3[0]} mm³ + {len(solids) - 1} detached body/debris: {extra_str}) — "
            "ancrer/fusionner 100 % des bossages dans le solide principal (1 solide unique par pièce STEP) !"
        )

    verdict = "VETO" if veto_reasons else "PASS"

    report = {
        "tool": "cad-engineering-studio/dfm_geometry_auditor v2.3.2",
        "file": os.path.abspath(args.step_file),
        "process": args.process,
        "build_axis": args.build_axis,
        "manufacturing_plan_entry": plan_entry,
        "t_min_mm": t_min,
        "slit_max_mm": args.slit_max,
        "knife_deg_limit": args.knife_deg,
        "solid_count": len(solids),
        "face_count": total_faces,
        "volume_cm3": round(total_vol / 1000.0, 2),
        "bed_contact": bed_contact,
        "mass_budget": mass_budget,
        "verdict": verdict,
        "veto_reasons": veto_reasons,
        "sealed_internal_voids": sealed_voids,
        "cnc_sheetmetal_2d": cnc_sheet_reports,
        "thin_walls": all_thin,
        "micro_air_slits": all_slits,
        "knife_slivers": all_knives,
        "half_moon_bores": all_hm,
        "oblique_bores": all_ob,
        "overhangs": oh_report,
        "abrupt_planar_overhangs": abrupt_overhangs,
        "floating_midair_starts": floating_starts,
        "horizontal_midair_edges": horiz_midair_edges,
        "slice_slicer_audit": slice_audit,
        "waived_supported_islands": waived_supported_islands,
        "rejected_supported_island_zones": rejected_supported_zones,
        "supported_island_cr_source": cr_source_info,
        "waived_horizontal_edges": waived_horizontal_edges,
        "rejected_horizontal_edge_waivers": rejected_hedge_waivers,
        "horizontal_edge_cr_source": hedge_cr_source_info,
    }

    print(f"=== DFM GEOMETRY AUDITOR v2.3.2 (PHYSICAL SLICER) — {os.path.basename(args.step_file)} ===")
    print(f"Process: {args.process.upper()} (t_min = {t_min} mm) | BuildAxis: {args.build_axis or 'NONE'} | Solids: {len(solids)} | Faces: {total_faces} | Vol: {report['volume_cm3']} cm³")
    print(f"VERDICT: {verdict}")
    warn_ledges = [x for x in abrupt_overhangs if x.get("severity") == "WARN" and x.get("area_mm2", 0.0) >= 12.0]
    warn_flat_area = oh_report["flat_ceiling_area_mm2"] if oh_report else 0.0
    if verdict == "PASS" and (warn_ledges or warn_flat_area > 25.0):
        max_l = max((x["area_mm2"] for x in warn_ledges), default=0.0)
        tot_l = sum(x["area_mm2"] for x in warn_ledges)
        print(
            f"  [WARN-PRINTABILITY] {len(warn_ledges)} départ(s) plat(s) 90° sur {args.build_axis or 'axe'} "
            f"(max={max_l:.1f} mm², total={tot_l:.1f} mm², flat70={warn_flat_area:.1f} mm²) — "
            "ajouter une arrivée progressive/rampe >=45° partout où évitable, ou prévoir supports cassables & accès pince."
        )
    if waived_supported_islands:
        print(f"--- Waived Supported Island Zones ({len(waived_supported_islands)}) ---")
        for wi in waived_supported_islands:
            print(
                f"  [WARN-WAIVED-ISLAND] {wi['source']} {wi['kind']} area={wi['area_mm2']:.2f}/{wi['max_area_mm2']:.2f} mm² "
                f"@ {wi['center_3d']} -> zone='{wi['zone']}', cr_id='{wi['cr_id']}' (specs_verified={wi['cr_verified_in_specs']})"
            )
    if waived_horizontal_edges:
        print(f"--- Waived Horizontal Edge Waivers ({len(waived_horizontal_edges)}) ---")
        for wh in waived_horizontal_edges:
            print(
                f"  [WARN-WAIVED-HEDGE] {wh['kind']} L={wh['edge_length_mm']:.2f}/{wh['max_length_mm']:.2f} mm "
                f"@ {wh['center_3d']} -> name='{wh['name']}', cr_id='{wh['cr_id']}' (specs_verified={wh['cr_verified_in_specs']})"
            )
    if veto_reasons:
        for r in veto_reasons:
            print(f"  [VETO] {r}")
    if all_thin:
        print(f"--- Thin Walls / Fins ({len(all_thin)}) ---")
        for k, x in enumerate(all_thin[:10]):
            print(f"  W{k+1}: t = {x['thickness_mm']:.3f} mm @ {x['midpoint']} ({x['type_i']} <-> {x['type_j']}, src={x.get('source','pair')}, pairs={x['pair_count']})")
    if all_slits:
        print(f"--- Micro Air-Gap Slits ({len(all_slits)}) ---")
        for k, x in enumerate(all_slits[:10]):
            print(f"  SL{k+1}: gap = {x['gap_mm']:.3f} mm @ {x['midpoint']} ({x['type_i']} <-> {x['type_j']}, pairs={x['pair_count']})")
    if all_knives:
        print(f"--- Acute Knife / Pinch Slivers ({len(all_knives)}) ---")
        for k, x in enumerate(all_knives[:10]):
            print(f"  KN{k+1}: {x['wedge_deg']:.1f}° ({x['kind']}, L={x['edge_length_mm']} mm) @ {x['midpoint']}")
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
        for k, cl in enumerate(oh_report["clusters"][:8]):
            print(f"  OH{k+1}: area={cl['area_mm2']} mm², max={cl['max_overhang_deg']}° @ {cl['center_3d']} {'[FLAT!]' if cl['is_flat_ceiling'] else ''}")
    if abrupt_overhangs:
        print(f"--- Abrupt Planar Overhang Ledges ({len(abrupt_overhangs)}) ---")
        for k, ab in enumerate(abrupt_overhangs[:12]):
            print(f"  LEDGE{k+1}: [{ab['severity']}] {ab['kind']} {ab['overhang_deg']}° area={ab['area_mm2']} mm² (z+{ab['height_above_plate_mm']}mm) @ {ab['center_3d']}")
    if floating_starts:
        print(f"--- Floating Mid-Air Starts & Unanchored Bevels ({len(floating_starts)}) ---")
        for k, fs in enumerate(floating_starts[:12]):
            print(f"  FLOAT{k+1}: [{fs['severity']}] {fs['kind']} {fs['overhang_deg']}° area={fs['area_mm2']} mm² (z+{fs['height_above_plate_mm']}mm) @ {fs['center_3d']}")
    if horiz_midair_edges:
        print(f"--- Horizontal Mid-Air Start Ridges & Flat Edges ({len(horiz_midair_edges)}) ---")
        for k, he in enumerate(horiz_midair_edges[:12]):
            print(f"  HEDGE{k+1}: [{he['severity']}] {he['kind']} L={he['edge_length_mm']} mm {he['max_overhang_deg']}° (z+{he['height_above_plate_mm']}mm) @ {he['center_3d']}")
    if slice_audit:
        sis = slice_audit.get("floating_islands", [])
        sjs = slice_audit.get("abrupt_jumps", [])
        print(f"--- Physical Layer-by-Layer Slicer ({slice_audit['slices']} slices @ dz={slice_audit['dz_mm']}mm, res={slice_audit['res_mm']}mm) ---")
        print(f"  Floating mid-air islands: {len(sis)} (total={slice_audit['total_island_area_mm2']} mm²) | Abrupt 90° jumps: {len(sjs)} (total={slice_audit['total_jump_area_mm2']} mm²)")
        for k, si in enumerate(sis[:8]):
            enc = "INTERNAL" if si.get("internal_enclosed") else "EXT"
            print(f"  SLICE_ISL{k+1}: [{si['severity']}] {enc} area={si['area_mm2']} mm² (z+{si['height_above_plate_mm']}mm, hits={si.get('slice_hits',1)}) @ {si['center_3d']}")
        for k, sj in enumerate(sjs[:10]):
            enc = "INTERNAL" if sj.get("internal_enclosed") else "EXT"
            print(f"  SLICE_JMP{k+1}: [{sj['severity']}] {enc} area={sj['area_mm2']} mm² span={sj['span_mm']}mm (z+{sj['height_above_plate_mm']}mm, hits={sj.get('slice_hits',1)}) @ {sj['center_3d']}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fp:
            json.dump(report, fp, indent=2, ensure_ascii=False)
        print(f"JSON written: {args.json}")
    if args.png:
        render_diagnostic_png(shape, report, args.png)
        print(f"PNG written: {args.png}")

    if verdict != "PASS":
        print(
            "[ESCALADE ARCHITECTURALE TOP-DOWN — ZÉRO COUP DE MACHETTE] "
            "INTERDICTION de corriger ce VETO DFM par un Cut/Join/Boss local en bout d'arbre : "
            "remonter EN HAUT (Porte A / Master Sketches), nommer la cause architecturale racine, "
            "refondre l'architecture proprement et redescendre DE ZÉRO (100 % esquisses 0 DOF)."
        )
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
