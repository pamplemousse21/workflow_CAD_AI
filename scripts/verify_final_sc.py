#!/usr/bin/env python3
"""
CAD Engineering Studio — Final SolidCraft `.sc` Direct OCCT Verifier (v1.0.0)
=============================================================================
100 % domain-agnostic verifier that opens a delivered SolidCraft `.sc` archive
directly via OpenCASCADE (`OCP`), reconstructs every real occurrence with its
composed column-major 4x4 `transform` (`M_row = tr^T`), and enforces 4 hard
anti-blindness checks:

  [CHECK A] SC_REAL_CLASH
            Bnd_Box AABB pre-filter + exact `BRepAlgoAPI_Common` volume check
            across ALL distinct embedded occurrence pairs (excluding only pairs
            explicitly declared in `--rules` `allow_thread_pairs` / `ignore_pairs`).
  [CHECK B] SC_FLOATING_COMPONENT
            `BRepExtrema_DistShapeShape` minimum distance from every fastener
            occurrence (`screw|bolt|nut|din7991|din912|din985|iso7380` or
            configurable `--rules` patterns) to structural/target occurrences;
            blocks if min distance > `--max-float-mm` (default 0.35 mm).
  [CHECK C] HATCH_NO_OPENING_SOLID_WALL
            Ray-cast (`IntCurvesFace_ShapeIntersector` + classifier fallback)
            against real host occurrence(s) extracted from the `.sc` archive
            (reads `--hatch-checks` or auto-detects `specs/hatch_access_checks.json`);
            blocks if total solid thickness along the access ray exceeds
            `max_solid_thickness_mm` (default 0.5 mm) or host is missing.
  [CHECK D] STALE_EMBEDDED_STEP & SCRATCH_PATH_FORBIDDEN
            - Compares SHA-256 of embedded `.step` blobs against
              `--expected-steps-dir` (when provided) by filename.
            - Scans `specs/functional_checks.json` (or `--functional-checks`)
              and blocks any `/scratch/` or `/brain/` path or missing STEP file.

Exit codes:
  0 = PASS (0 vetoes)
  2 = HARD VETO (>= 1 veto)
  1 = CLI / usage error
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import zipfile

# Self-healing OCCT venv bootstrap (pure OCP, zero FreeCAD)
try:
    import OCP  # noqa: F401
except ImportError:
    _cands = [
        os.environ.get("CAD_OCCT_PYTHON", ""),
        os.path.expanduser("~/.cache/tracker-cad-venv/bin/python3"),
        os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"),
    ]
    if os.environ.get("_CAD_OCCT_REEXEC") != "1" and sys.argv and os.path.isfile(sys.argv[0]):
        for _py in _cands:
            if _py and os.path.exists(_py) and os.path.abspath(sys.executable) != os.path.abspath(_py):
                os.environ["_CAD_OCCT_REEXEC"] = "1"
                os.execv(_py, [_py, *sys.argv])
    raise

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.IntCurveSurface import IntCurveSurface_In, IntCurveSurface_Out
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

DEFAULT_FASTENER_RE = re.compile(
    r"(?:^|[_\-\s:./])(?:screw|bolt|nut|din\s*7991|din\s*912|din\s*985|iso\s*7380)(?:$|[_\-\s:.\d/])",
    re.IGNORECASE,
)

FORBIDDEN_SPEC_SUBSTRS = ("/scratch/", "/brain/")
STEP_EXTS = (".step", ".stp")
PATH_KEYS = {
    "step", "step_file", "step_path", "path", "file", "file_path", "filepath",
    "sc_file", "native_sc", "source_file", "host_step", "clamp_step",
    "bushing_step", "shaft_step", "target_step",
}


# ---------------------------------------------------------------------------
# Pure-Python 4x4 Rigid Matrix Helpers (SolidCraft stores column-major tr[col][row])
# ---------------------------------------------------------------------------

def mat_identity():
    return [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]


def mat_is_identity(m, tol=1e-9):
    for r in range(4):
        for c in range(4):
            target = 1.0 if r == c else 0.0
            if abs(m[r][c] - target) > tol:
                return False
    return True


def col_major_to_row_major(tr):
    """Convert SolidCraft column-major 4x4 matrix `tr[col][row]` to row-major `M[row][col]` (= np.array(tr).T)."""
    if tr is None:
        return mat_identity()
    if isinstance(tr, list) and len(tr) == 16 and all(isinstance(x, (int, float)) for x in tr):
        tr = [tr[0:4], tr[4:8], tr[8:12], tr[12:16]]
    if not (isinstance(tr, list) and len(tr) == 4 and all(isinstance(col, list) and len(col) == 4 for col in tr)):
        raise ValueError(f"Unsupported transform matrix format: {type(tr).__name__}")
    return [[float(tr[c][r]) for c in range(4)] for r in range(4)]


def mat_mul(a, b):
    out = [[0.0] * 4 for _ in range(4)]
    for r in range(4):
        ar0, ar1, ar2, ar3 = a[r]
        for c in range(4):
            out[r][c] = ar0 * b[0][c] + ar1 * b[1][c] + ar2 * b[2][c] + ar3 * b[3][c]
    return out


def mat_apply_point(m, pt):
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def row_major_to_gp_trsf(m):
    gt = gp_Trsf()
    gt.SetValues(
        m[0][0], m[0][1], m[0][2], m[0][3],
        m[1][0], m[1][1], m[1][2], m[1][3],
        m[2][0], m[2][1], m[2][2], m[2][3],
    )
    return gt


# ---------------------------------------------------------------------------
# OCCT Geometry & Ray-Casting Helpers
# ---------------------------------------------------------------------------

def load_step_bytes(step_bytes):
    if not step_bytes:
        return None
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".step", delete=False) as tf:
            tf.write(step_bytes)
            tmp_path = tf.name
        reader = STEPControl_Reader()
        status = reader.ReadFile(tmp_path)
        if status != IFSelect_RetDone:
            return None
        reader.TransferRoots()
        shape = reader.OneShape()
        if shape.IsNull():
            return None
        return shape
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def shape_bbox(shape):
    bb = Bnd_Box()
    try:
        BRepBndLib.AddOptimal_s(shape, bb)
    except Exception:
        BRepBndLib.Add_s(shape, bb)
    if bb.IsVoid():
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return tuple(float(v) for v in bb.Get())


def bbox_overlap(a, b, pad=0.0):
    return (
        a[0] <= b[3] + pad and a[3] >= b[0] - pad
        and a[1] <= b[4] + pad and a[4] >= b[1] - pad
        and a[2] <= b[5] + pad and a[5] >= b[2] - pad
    )


def bbox_min_dist(a, b):
    dx = max(0.0, a[0] - b[3], b[0] - a[3])
    dy = max(0.0, a[1] - b[4], b[1] - a[4])
    dz = max(0.0, a[2] - b[5], b[2] - a[5])
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def extract_solids(shape):
    solids = []
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    while exp.More():
        solids.append(exp.Current())
        exp.Next()
    return solids


def shape_volume_mm3(shape):
    solids = extract_solids(shape)
    if solids:
        total = 0.0
        for sol in solids:
            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(sol, props, 1e-4)
            total += abs(float(props.Mass()))
        return total
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-4)
    return abs(float(props.Mass()))


def common_volume_mm3(shape_a, shape_b):
    algo = BRepAlgoAPI_Common(shape_a, shape_b)
    if hasattr(algo, "SetFuzzyValue"):
        try:
            algo.SetFuzzyValue(1e-5)
        except Exception:
            pass
    algo.Build()
    if not algo.IsDone():
        return 0.0, False
    res = algo.Shape()
    if res.IsNull():
        return 0.0, True
    solids = extract_solids(res)
    if not solids:
        return 0.0, True
    vol = 0.0
    for sol in solids:
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(sol, props, 1e-4)
        vol += abs(float(props.Mass()))
    return vol, True


def _vec_norm(v):
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if ln < 1e-12:
        raise ValueError("Zero-length direction vector in hatch_access_check")
    return (v[0] / ln, v[1] / ln, v[2] / ln)


def _vec_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _ray_hits_bbox(origin, direction, t_min, t_max, bb, pad=0.05):
    lo, hi = float(t_min), float(t_max)
    for o, d, bmin, bmax in (
        (origin[0], direction[0], bb[0] - pad, bb[3] + pad),
        (origin[1], direction[1], bb[1] - pad, bb[4] + pad),
        (origin[2], direction[2], bb[2] - pad, bb[5] + pad),
    ):
        if abs(d) < 1e-12:
            if o < bmin or o > bmax:
                return False
        else:
            inv_d = 1.0 / d
            t0 = (bmin - o) * inv_d
            t1 = (bmax - o) * inv_d
            if t0 > t1:
                t0, t1 = t1, t0
            if t0 > lo:
                lo = t0
            if t1 < hi:
                hi = t1
            if lo > hi:
                return False
    return True


def _merge_intervals(intervals, merge_tol=1e-3):
    if not intervals:
        return []
    ivs = sorted(intervals, key=lambda p: (p[0], p[1]))
    merged = [[ivs[0][0], ivs[0][1]]]
    for a, b in ivs[1:]:
        if a <= merged[-1][1] + merge_tol:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def ray_solid_intervals(origin, dir_u, t_min, t_max, solid_recs, tol=1e-4, merge_tol=1e-3):
    """Exact ray-vs-solid interval intersection along `origin + t * dir_u`, `t in [t_min, t_max]`."""
    gp_lin = gp_Lin(gp_Pnt(origin[0], origin[1], origin[2]), gp_Dir(dir_u[0], dir_u[1], dir_u[2]))
    all_ivs = []
    for sol, bb in solid_recs:
        if not _ray_hits_bbox(origin, dir_u, t_min, t_max, bb, pad=max(tol, 0.05)):
            continue
        inter_ok = False
        raw_hits = []
        clf = None

        def _is_inside(t_val):
            nonlocal clf
            if clf is None:
                clf = BRepClass3d_SolidClassifier(sol)
            pt = gp_Pnt(origin[0] + dir_u[0] * t_val, origin[1] + dir_u[1] * t_val, origin[2] + dir_u[2] * t_val)
            clf.Perform(pt, tol)
            st = clf.State()
            return st == TopAbs_IN or st == TopAbs_ON

        try:
            inter = IntCurvesFace_ShapeIntersector()
            inter.Load(sol, tol)
            inter.Perform(gp_lin, float(t_min), float(t_max))
            if inter.IsDone():
                inter_ok = True
                for i in range(1, inter.NbPnt() + 1):
                    w = float(inter.WParameter(i))
                    if w < t_min - tol or w > t_max + tol:
                        continue
                    w_c = max(float(t_min), min(float(t_max), w))
                    tr = inter.Transition(i)
                    if tr == IntCurveSurface_In:
                        tag = "IN"
                    elif tr == IntCurveSurface_Out:
                        tag = "OUT"
                    else:
                        tag = "AMB"
                    raw_hits.append((w_c, tag))
        except Exception:
            inter_ok = False

        if not inter_ok:
            step = max(0.25, (t_max - t_min) / 64.0)
            t_cur = float(t_min)
            in_run = None
            prev_t = t_cur
            while t_cur <= t_max + 1e-6:
                tt = min(float(t_max), t_cur)
                ins = _is_inside(tt)
                if ins and in_run is None:
                    in_run = tt
                elif not ins and in_run is not None:
                    all_ivs.append((in_run, prev_t))
                    in_run = None
                prev_t = tt
                if tt >= t_max - 1e-9:
                    break
                t_cur += step
            if in_run is not None:
                all_ivs.append((in_run, float(t_max)))
            continue

        if not raw_hits:
            if _is_inside(0.5 * (t_min + t_max)):
                all_ivs.append((float(t_min), float(t_max)))
            continue

        raw_hits.sort(key=lambda h: h[0])
        # Build elementary spans separated by sorted hit parameters and classify midpoint of each span
        pts = [float(t_min)]
        for w, _ in raw_hits:
            if w - pts[-1] > merge_tol:
                pts.append(w)
        if t_max - pts[-1] > merge_tol:
            pts.append(float(t_max))
        merged_tags = []
        for w, tag in raw_hits:
            if merged_tags and abs(w - merged_tags[-1][0]) <= merge_tol:
                pw, pt = merged_tags[-1]
                merged_tags[-1] = (0.5 * (pw + w), pt if pt == tag else "AMB")
            else:
                merged_tags.append((w, tag))
        amb = any(tag == "AMB" for _, tag in merged_tags) or any(
            merged_tags[k][1] == merged_tags[k - 1][1] for k in range(1, len(merged_tags))
        )
        if not amb:
            idx = 0
            open_t = None
            if merged_tags[0][1] == "OUT":
                if merged_tags[0][0] > t_min + tol:
                    all_ivs.append((float(t_min), merged_tags[0][0]))
                idx = 1
            while idx < len(merged_tags):
                w, tag = merged_tags[idx]
                if tag == "IN":
                    open_t = w
                elif tag == "OUT" and open_t is not None:
                    if w > open_t + tol:
                        all_ivs.append((open_t, w))
                    open_t = None
                idx += 1
            if open_t is not None and t_max > open_t + tol:
                all_ivs.append((open_t, float(t_max)))
        else:
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                if b - a > tol and _is_inside(0.5 * (a + b)):
                    all_ivs.append((a, b))

    return _merge_intervals(all_ivs, merge_tol=merge_tol)


# ---------------------------------------------------------------------------
# Rules, Spec Auto-Detection & `.sc` Archive Loader
# ---------------------------------------------------------------------------

def _find_upward_file(start_path, rel_subpath, max_levels=4):
    cur = os.path.abspath(start_path if os.path.isdir(start_path) else os.path.dirname(start_path))
    for _ in range(max_levels + 1):
        cand = os.path.join(cur, rel_subpath)
        if os.path.isfile(cand):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def _pair_matches_rule(name_a, name_b, pair_patterns):
    a_low = name_a.lower()
    b_low = name_b.lower()
    for pat in pair_patterns or []:
        if not (isinstance(pat, (list, tuple)) and len(pat) == 2):
            continue
        p0, p1 = str(pat[0]), str(pat[1])
        try:
            r0 = re.compile(p0, re.IGNORECASE)
            r1 = re.compile(p1, re.IGNORECASE)
            if (r0.search(a_low) and r1.search(b_low)) or (r0.search(b_low) and r1.search(a_low)):
                return True
        except re.error:
            pl0, pl1 = p0.lower(), p1.lower()
            if (pl0 in a_low and pl1 in b_low) or (pl0 in b_low and pl1 in a_low):
                return True
    return False


def _matches_any_pattern(name, patterns):
    low = name.lower()
    for pat in patterns:
        ps = str(pat)
        try:
            if re.search(ps, low, re.IGNORECASE):
                return True
        except re.error:
            if ps.lower() in low:
                return True
    return False


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _records_world_aabb(raw_bytes, world_mat):
    try:
        obj = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
        xs, ys, zs = [], [], []
        for b in obj.get("bodies") or []:
            brep = b.get("brep") if isinstance(b, dict) else None
            if not isinstance(brep, dict):
                continue
            for v in brep.get("vertices") or []:
                pt = v.get("point") if isinstance(v, dict) else None
                if isinstance(pt, list) and len(pt) >= 3:
                    tx, ty, tz = mat_apply_point(world_mat, pt)
                    xs.append(tx)
                    ys.append(ty)
                    zs.append(tz)
        if xs:
            return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
    except Exception:
        pass
    return None


def load_sc_occurrences(sc_path):
    """
    Open a SolidCraft `.sc` ZIP archive and reconstruct every real occurrence
    with its composed column-major `transform` (`M_row = tr^T`).
    Returns `(occurrences, records_only, embedded_step_meta, error)`.
    """
    if not os.path.isfile(sc_path):
        return [], [], [], f"SC_FILE_MISSING: {sc_path}"
    if not zipfile.is_zipfile(sc_path):
        return [], [], [], f"INVALID_SC_ARCHIVE: not a ZIP archive ({sc_path})"

    with zipfile.ZipFile(sc_path, "r") as zf:
        names = set(zf.namelist())
        if "document.json" not in names:
            return [], [], [], f"INVALID_SC_ARCHIVE: missing document.json in {sc_path}"
        try:
            doc = json.loads(zf.read("document.json").decode("utf-8"))
        except Exception as exc:
            return [], [], [], f"INVALID_SC_ARCHIVE: unreadable document.json ({exc})"

        feats = [f for f in (doc.get("features") or []) if isinstance(f, dict) and not f.get("suppressed")]
        comps_by_id = {c["id"]: c for c in (doc.get("components") or []) if isinstance(c, dict) and "id" in c}
        occs_raw = [o for o in (doc.get("occurrences") or []) if isinstance(o, dict) and not o.get("suppressed")]
        occs_by_id = {o["id"]: o for o in occs_raw if "id" in o}

        feats_by_comp = {}
        for f in feats:
            cid = f.get("made_component") if f.get("made_component") is not None else f.get("component")
            if cid is not None:
                feats_by_comp.setdefault(cid, []).append(f)

        world_cache = {}

        def _occ_world_mat(occ, visiting=None):
            oid = occ.get("id")
            if oid is not None and oid in world_cache:
                return world_cache[oid]
            vis = set() if visiting is None else set(visiting)
            if oid is not None:
                if oid in vis:
                    raise ValueError(f"Cyclic occurrence parent chain at id={oid}")
                vis.add(oid)
            local_m = col_major_to_row_major(occ.get("transform"))
            pid = occ.get("parent", 0)
            if pid and pid in occs_by_id:
                wm = mat_mul(_occ_world_mat(occs_by_id[pid], vis), local_m)
            else:
                wm = local_m
            if oid is not None:
                world_cache[oid] = wm
            return wm

        # If a single-part .sc has no occurrences, synthesize one occurrence per import feature
        if not occs_raw:
            synthesized = []
            for idx, f in enumerate(feats):
                if f.get("step_blob") or f.get("step") or f.get("records_blob") or (
                    isinstance(f.get("file"), str) and f["file"] in names
                ):
                    synthesized.append({
                        "id": f.get("id", idx + 1),
                        "name": f.get("name") or f.get("file") or f"feature_{idx + 1}",
                        "component": f.get("made_component") if f.get("made_component") is not None else f.get("component"),
                        "parent": 0,
                        "transform": f.get("transform"),
                        "_direct_feature": f,
                    })
            occs_raw = synthesized

        shape_cache = {}
        occurrences = []
        records_only = []
        embedded_step_meta = []
        seen_meta = set()

        for occ in occs_raw:
            oid = occ.get("id", -1)
            oname = str(occ.get("name") or f"occ_{oid}")
            cid = occ.get("component")
            cname = str((comps_by_id.get(cid) or {}).get("name") or oname)
            world_m = _occ_world_mat(occ)
            direct_f = occ.get("_direct_feature")
            cand_feats = [direct_f] if direct_f is not None else feats_by_comp.get(cid, [])

            for f in cand_feats:
                step_blob = str(f.get("step_blob") or "").strip()
                step_inline = f.get("step") if isinstance(f.get("step"), str) else ""
                file_ref = str(f.get("file") or f.get("step_file") or "").strip()
                rec_blob = str(f.get("records_blob") or "").strip()

                raw_shape = None
                step_bytes = None
                blob_label = ""
                if step_blob and step_blob in names and zf.getinfo(step_blob).file_size > 0:
                    blob_label = step_blob
                    if step_blob in shape_cache:
                        raw_shape, step_bytes = shape_cache[step_blob]
                    else:
                        step_bytes = zf.read(step_blob)
                        raw_shape = load_step_bytes(step_bytes)
                        shape_cache[step_blob] = (raw_shape, step_bytes)
                elif step_inline.strip():
                    blob_label = f"inline_feature_{f.get('id', oid)}"
                    step_bytes = step_inline.encode("utf-8")
                    raw_shape = load_step_bytes(step_bytes)
                elif file_ref and file_ref in names and file_ref.lower().endswith(STEP_EXTS) and zf.getinfo(file_ref).file_size > 0:
                    blob_label = file_ref
                    if file_ref in shape_cache:
                        raw_shape, step_bytes = shape_cache[file_ref]
                    else:
                        step_bytes = zf.read(file_ref)
                        raw_shape = load_step_bytes(step_bytes)
                        shape_cache[file_ref] = (raw_shape, step_bytes)

                if raw_shape is not None:
                    if not mat_is_identity(world_m):
                        gt = row_major_to_gp_trsf(world_m)
                        shape = BRepBuilderAPI_Transform(raw_shape, gt, True).Shape()
                    else:
                        shape = raw_shape
                    bb = shape_bbox(shape)
                    sha = _sha256_bytes(step_bytes) if step_bytes else ""
                    occurrences.append({
                        "id": oid,
                        "name": oname,
                        "component_id": cid,
                        "component_name": cname,
                        "file": file_ref,
                        "blob": blob_label,
                        "sha256": sha,
                        "transform_row_major": world_m,
                        "shape": shape,
                        "bbox": bb,
                        "is_identity": mat_is_identity(world_m),
                    })
                    meta_key = (blob_label, file_ref, sha)
                    if meta_key not in seen_meta:
                        seen_meta.add(meta_key)
                        embedded_step_meta.append({
                            "file": file_ref,
                            "blob": blob_label,
                            "sha256": sha,
                            "occ_name": oname,
                            "bbox": bb,
                        })
                elif rec_blob and rec_blob in names and zf.getinfo(rec_blob).file_size > 0:
                    rb_bytes = zf.read(rec_blob)
                    records_only.append({
                        "id": oid,
                        "name": oname,
                        "file": file_ref,
                        "records_blob": rec_blob,
                        "body_count": len(f.get("body_names") or []),
                        "vertex_aabb": _records_world_aabb(rb_bytes, world_m),
                    })
                elif step_blob and step_blob in names and zf.getinfo(step_blob).file_size == 0 and not rec_blob:
                    records_only.append({
                        "id": oid,
                        "name": oname,
                        "file": file_ref,
                        "records_blob": "",
                        "reason": "EMPTY_STEP_BLOB",
                    })

    return occurrences, records_only, embedded_step_meta, None


# ---------------------------------------------------------------------------
# Spec Path Check (shared logic with run_cad_gates.py)
# ---------------------------------------------------------------------------

def _iter_spec_path_strings(obj, parent_key=""):
    if isinstance(obj, str):
        norm = obj.replace("\\", "/")
        low = norm.lower()
        is_step = low.endswith(STEP_EXTS)
        is_cad = is_step or low.endswith(".sc")
        is_path_key = parent_key.lower() in PATH_KEYS
        if is_cad or is_path_key or (norm.startswith("/") and any(s in low for s in FORBIDDEN_SPEC_SUBSTRS)):
            yield parent_key, obj, is_step
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _iter_spec_path_strings(v, str(k))
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_spec_path_strings(item, parent_key)


def check_functional_spec_integrity(func_spec_path, project_dir):
    vetoes = []
    checked = 0
    if not func_spec_path or not os.path.isfile(func_spec_path):
        return {"status": "SKIPPED", "path": func_spec_path, "checked_paths": 0, "vetoes": []}
    try:
        with open(func_spec_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        vetoes.append({
            "code": "SCRATCH_PATH_FORBIDDEN",
            "path": func_spec_path,
            "reason": f"unreadable functional_checks.json ({exc})",
        })
        return {"status": "VETO", "path": func_spec_path, "checked_paths": 0, "vetoes": vetoes}

    base_proj = os.path.abspath(project_dir) if project_dir else os.path.dirname(os.path.dirname(os.path.abspath(func_spec_path)))
    spec_dir = os.path.dirname(os.path.abspath(func_spec_path))
    for key, raw_val, is_step in _iter_spec_path_strings(data):
        norm = raw_val.replace("\\", "/")
        low = norm.lower()
        checked += 1
        if any(tok in low for tok in FORBIDDEN_SPEC_SUBSTRS):
            vetoes.append({
                "code": "SCRATCH_PATH_FORBIDDEN",
                "key": key,
                "value": raw_val,
                "spec": func_spec_path,
            })
            continue
        if is_step:
            if os.path.isabs(raw_val):
                exists = os.path.isfile(raw_val)
            else:
                exists = (
                    os.path.isfile(os.path.join(base_proj, raw_val))
                    or os.path.isfile(os.path.join(spec_dir, raw_val))
                    or os.path.isfile(os.path.join(os.path.dirname(spec_dir), raw_val))
                )
            if not exists:
                vetoes.append({
                    "code": "SCRATCH_PATH_FORBIDDEN",
                    "key": key,
                    "value": raw_val,
                    "reason": "MISSING_REFERENCED_STEP",
                    "spec": func_spec_path,
                })
    return {
        "status": "PASS" if not vetoes else "VETO",
        "path": func_spec_path,
        "checked_paths": checked,
        "vetoes": vetoes,
    }


def check_expected_steps_dir(expected_dir, embedded_step_meta):
    vetoes = []
    matched = 0
    if not expected_dir:
        return {"status": "SKIPPED", "dir": None, "matched": 0, "vetoes": []}
    if not os.path.isdir(expected_dir):
        return {
            "status": "VETO",
            "dir": expected_dir,
            "matched": 0,
            "vetoes": [{"code": "STALE_EMBEDDED_STEP", "reason": f"expected-steps-dir missing: {expected_dir}"}],
        }
    disk_index = {}
    for dp, dns, fns in os.walk(expected_dir):
        dns[:] = [d for d in dns if d not in {".git", "__pycache__", "scratch"}]
        for fn in fns:
            if fn.lower().endswith(STEP_EXTS):
                ap = os.path.join(dp, fn)
                disk_index[fn.lower()] = ap

    for meta in embedded_step_meta:
        bn = os.path.basename(meta.get("file") or "").lower()
        if not bn or bn not in disk_index:
            continue
        matched += 1
        disk_path = disk_index[bn]
        disk_sha = _sha256_file(disk_path)
        if meta.get("sha256") != disk_sha:
            vetoes.append({
                "code": "STALE_EMBEDDED_STEP",
                "file": meta.get("file"),
                "occ_name": meta.get("occ_name"),
                "embedded_sha256": meta.get("sha256"),
                "disk_sha256": disk_sha,
                "disk_path": disk_path,
            })
    return {
        "status": "PASS" if not vetoes else "VETO",
        "dir": os.path.abspath(expected_dir),
        "matched": matched,
        "vetoes": vetoes,
    }


# ---------------------------------------------------------------------------
# Checks A, B, C
# ---------------------------------------------------------------------------

def run_check_a_clashes(occurrences, tol_mm3=0.05, scope_prefixes=None, allow_thread_pairs=None, ignore_pairs=None):
    prefixes = [p.lower() for p in (scope_prefixes or []) if p]
    excluded_rules = list(allow_thread_pairs or []) + list(ignore_pairs or [])
    clashes = []
    pairs_aabb = 0
    pairs_bool = 0
    n = len(occurrences)
    for i in range(n):
        oi = occurrences[i]
        ni_low = oi["name"].lower()
        in_i = (not prefixes) or any(ni_low.startswith(p) for p in prefixes)
        for j in range(i + 1, n):
            oj = occurrences[j]
            nj_low = oj["name"].lower()
            if prefixes and not (in_i or any(nj_low.startswith(p) for p in prefixes)):
                continue
            if _pair_matches_rule(oi["name"], oj["name"], excluded_rules):
                continue
            pairs_aabb += 1
            if not bbox_overlap(oi["bbox"], oj["bbox"], pad=0.0):
                continue
            pairs_bool += 1
            try:
                vol, ok_bool = common_volume_mm3(oi["shape"], oj["shape"])
            except Exception as exc:
                clashes.append({
                    "code": "SC_REAL_CLASH",
                    "occ_a_name": oi["name"],
                    "occ_a_id": oi["id"],
                    "occ_b_name": oj["name"],
                    "occ_b_id": oj["id"],
                    "volume_mm3": None,
                    "error": str(exc),
                })
                continue
            if ok_bool and vol > tol_mm3:
                clashes.append({
                    "code": "SC_REAL_CLASH",
                    "occ_a_name": oi["name"],
                    "occ_a_id": oi["id"],
                    "occ_b_name": oj["name"],
                    "occ_b_id": oj["id"],
                    "volume_mm3": round(vol, 4),
                    "blob_a": oi["blob"],
                    "blob_b": oj["blob"],
                })
    return {
        "status": "PASS" if not clashes else "VETO",
        "tol_mm3": tol_mm3,
        "pairs_checked": pairs_aabb,
        "pairs_boolean": pairs_bool,
        "clash_count": len(clashes),
        "vetoes": clashes,
    }


def run_check_b_floating(occurrences, max_float_mm=0.35, fastener_patterns=None, target_patterns=None):
    fasteners = []
    targets = []
    for o in occurrences:
        nm = o["name"]
        if fastener_patterns:
            is_fast = _matches_any_pattern(nm, fastener_patterns) or _matches_any_pattern(o["component_name"], fastener_patterns)
        else:
            is_fast = bool(DEFAULT_FASTENER_RE.search(nm) or DEFAULT_FASTENER_RE.search(o["component_name"]))
        if is_fast:
            fasteners.append(o)
        elif target_patterns:
            if _matches_any_pattern(nm, target_patterns) or _matches_any_pattern(o["component_name"], target_patterns):
                targets.append(o)
        else:
            targets.append(o)

    if not fasteners:
        return {"status": "PASS", "fasteners_checked": 0, "targets_count": len(targets), "max_float_mm": max_float_mm, "vetoes": []}
    if not targets:
        return {"status": "SKIPPED_NO_TARGETS", "fasteners_checked": len(fasteners), "targets_count": 0, "max_float_mm": max_float_mm, "vetoes": []}

    vetoes = []
    for f in fasteners:
        # Sort targets by AABB lower-bound distance for fast exact pruning
        cands = sorted(((bbox_min_dist(f["bbox"], t["bbox"]), t) for t in targets), key=lambda x: x[0])
        best_dist = float("inf")
        nearest_name = ""
        seated = False
        for lb_dist, t in cands:
            if lb_dist > best_dist:
                break
            try:
                ext = BRepExtrema_DistShapeShape(f["shape"], t["shape"])
                if not ext.IsDone():
                    continue
                d = float(ext.Value())
            except Exception:
                continue
            if d < best_dist:
                best_dist = d
                nearest_name = t["name"]
            if best_dist <= max_float_mm:
                seated = True
                break
        if not seated:
            vetoes.append({
                "code": "SC_FLOATING_COMPONENT",
                "occ_name": f["name"],
                "occ_id": f["id"],
                "min_dist_mm": round(best_dist, 4) if math.isfinite(best_dist) else None,
                "nearest_target": nearest_name,
                "max_float_mm": max_float_mm,
            })
    return {
        "status": "PASS" if not vetoes else "VETO",
        "fasteners_checked": len(fasteners),
        "targets_count": len(targets),
        "max_float_mm": max_float_mm,
        "floating_count": len(vetoes),
        "vetoes": vetoes,
    }


def run_check_c_hatches(occurrences, hatch_spec_path):
    if not hatch_spec_path or not os.path.isfile(hatch_spec_path):
        return {"status": "SKIPPED", "path": hatch_spec_path, "checks_run": 0, "vetoes": []}
    with open(hatch_spec_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    checks = raw.get("hatch_access_checks") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    if not checks:
        return {"status": "PASS", "path": hatch_spec_path, "checks_run": 0, "vetoes": []}

    vetoes = []
    details = []
    for chk in checks:
        if not isinstance(chk, dict):
            continue
        cname = str(chk.get("name") or "hatch_check")
        host_match = str(chk.get("host_match") or "").strip().lower()
        origin = chk.get("origin") or [0.0, 0.0, 0.0]
        direction = _vec_norm(chk.get("dir") or [0.0, 0.0, 1.0])
        ray_len = float(chk.get("ray_length_mm", 25.0))
        offsets = chk.get("grid_offsets") or [[0.0, 0.0]]
        max_thick = float(chk.get("max_solid_thickness_mm", 0.5))

        hosts = [
            o for o in occurrences
            if host_match and (host_match in o["name"].lower() or host_match in o["component_name"].lower())
        ]
        if not hosts:
            vetoes.append({
                "code": "HATCH_NO_OPENING_SOLID_WALL",
                "name": cname,
                "host_match": chk.get("host_match"),
                "reason": "HOST_OCCURRENCE_NOT_FOUND",
            })
            details.append({"name": cname, "verdict": "VETO", "reason": "HOST_OCCURRENCE_NOT_FOUND"})
            continue

        solid_recs = []
        for h in hosts:
            sols = extract_solids(h["shape"])
            for s in (sols if sols else [h["shape"]]):
                solid_recs.append((s, shape_bbox(s)))

        ref = (0.0, 0.0, 1.0) if abs(direction[2]) < 0.9 else (1.0, 0.0, 0.0)
        e1 = _vec_norm(_vec_cross(ref, direction))
        e2 = _vec_norm(_vec_cross(direction, e1))

        worst_thick = 0.0
        worst_offset = [0.0, 0.0]
        worst_ivs = []
        for off in offsets:
            ou, ov = float(off[0]), float(off[1])
            ro = (
                float(origin[0]) + ou * e1[0] + ov * e2[0],
                float(origin[1]) + ou * e1[1] + ov * e2[1],
                float(origin[2]) + ou * e1[2] + ov * e2[2],
            )
            ivs = ray_solid_intervals(ro, direction, 0.0, ray_len, solid_recs)
            thick = sum(b - a for a, b in ivs)
            if thick > worst_thick:
                worst_thick = thick
                worst_offset = [ou, ov]
                worst_ivs = [(round(a, 3), round(b, 3)) for a, b in ivs]

        ok_chk = worst_thick <= max_thick
        details.append({
            "name": cname,
            "hosts": [h["name"] for h in hosts],
            "rays": len(offsets),
            "max_thickness_mm": round(worst_thick, 4),
            "limit_mm": max_thick,
            "verdict": "PASS" if ok_chk else "VETO",
        })
        if not ok_chk:
            vetoes.append({
                "code": "HATCH_NO_OPENING_SOLID_WALL",
                "name": cname,
                "hosts": [h["name"] for h in hosts],
                "solid_thickness_mm": round(worst_thick, 4),
                "max_solid_thickness_mm": max_thick,
                "worst_offset": worst_offset,
                "intervals_mm": worst_ivs,
            })

    return {
        "status": "PASS" if not vetoes else "VETO",
        "path": hatch_spec_path,
        "checks_run": len(checks),
        "details": details,
        "vetoes": vetoes,
    }


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Direct OCCT verifier for delivered SolidCraft .sc archives (v1.0.0)")
    parser.add_argument("sc_path", help="Path to final SolidCraft .sc archive")
    parser.add_argument("--rules", default=None, help="Optional JSON rules (allow_thread_pairs, ignore_pairs, fastener_patterns, target_patterns, scope_prefixes)")
    parser.add_argument("--scope-prefixes", default=None, help="Optional comma-separated occurrence name prefixes for Check A")
    parser.add_argument("--tol-mm3", type=float, default=0.05, help="Clash volume tolerance in mm^3 (default: 0.05)")
    parser.add_argument("--max-float-mm", type=float, default=0.35, help="Max allowed distance from fastener to target in mm (default: 0.35)")
    parser.add_argument("--hatch-checks", default=None, help="Optional hatch_access_checks.json (auto-detected at specs/hatch_access_checks.json)")
    parser.add_argument("--functional-checks", default=None, help="Optional functional_checks.json (auto-detected at specs/functional_checks.json)")
    parser.add_argument("--expected-steps-dir", default=None, help="Optional directory of promoted .step files to verify embedded SHA-256")
    parser.add_argument("--project-dir", default=None, help="Optional project root directory for auto-detecting specs/")
    parser.add_argument("--strict-records", action="store_true", help="VETO if any linked .sc occurrence uses opaque records_blob without embedded STEP")
    parser.add_argument("--out", default=None, help="Optional JSON report output path")
    args = parser.parse_args()

    sc_abs = os.path.abspath(args.sc_path)
    project_dir = os.path.abspath(args.project_dir) if args.project_dir else os.path.dirname(sc_abs)

    rules = {}
    if args.rules:
        if not os.path.isfile(args.rules):
            print(f"ERROR: rules file not found: {args.rules}", file=sys.stderr)
            sys.exit(1)
        with open(args.rules, "r", encoding="utf-8") as f:
            rules = json.load(f) or {}

    scope_prefixes = None
    if args.scope_prefixes:
        scope_prefixes = [s.strip() for s in args.scope_prefixes.split(",") if s.strip()]
    elif rules.get("scope_prefixes"):
        scope_prefixes = [str(s).strip() for s in rules["scope_prefixes"] if str(s).strip()]

    hatch_spec = os.path.abspath(args.hatch_checks) if args.hatch_checks else _find_upward_file(project_dir, os.path.join("specs", "hatch_access_checks.json"))
    func_spec = os.path.abspath(args.functional_checks) if args.functional_checks else _find_upward_file(project_dir, os.path.join("specs", "functional_checks.json"))

    occurrences, records_only, embedded_meta, load_err = load_sc_occurrences(sc_abs)
    all_vetoes = []
    if load_err:
        all_vetoes.append({"code": load_err.split(":", 1)[0], "reason": load_err})
        report = {
            "tool": "verify_final_sc.py",
            "version": "1.0.0",
            "sc_path": sc_abs,
            "verdict": "VETO",
            "error": load_err,
            "vetoes": all_vetoes,
            "checks": {},
        }
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
        print(f"[VETO] verify_final_sc: {load_err}")
        sys.exit(2)

    if records_only and (args.strict_records or not occurrences):
        all_vetoes.append({
            "code": "UNVERIFIED_RECORDS_OCCURRENCE",
            "count": len(records_only),
            "sample": [r["name"] for r in records_only[:5]],
        })

    res_a = run_check_a_clashes(
        occurrences,
        tol_mm3=args.tol_mm3,
        scope_prefixes=scope_prefixes,
        allow_thread_pairs=rules.get("allow_thread_pairs"),
        ignore_pairs=rules.get("ignore_pairs"),
    )
    res_b = run_check_b_floating(
        occurrences,
        max_float_mm=args.max_float_mm,
        fastener_patterns=rules.get("fastener_patterns"),
        target_patterns=rules.get("target_patterns"),
    )
    res_c = run_check_c_hatches(occurrences, hatch_spec)
    res_d_func = check_functional_spec_integrity(func_spec, project_dir)
    res_d_sha = check_expected_steps_dir(args.expected_steps_dir, embedded_meta)

    for res in (res_a, res_b, res_c, res_d_func, res_d_sha):
        all_vetoes.extend(res.get("vetoes") or [])

    verdict = "PASS" if not all_vetoes else "VETO"
    report = {
        "tool": "verify_final_sc.py",
        "version": "1.0.0",
        "sc_path": sc_abs,
        "verdict": verdict,
        "counts": {
            "occurrences_step": len(occurrences),
            "occurrences_records_only": len(records_only),
            "vetoes": len(all_vetoes),
        },
        "vetoes": all_vetoes,
        "checks": {
            "real_clash": res_a,
            "floating_components": res_b,
            "hatch_access": res_c,
            "functional_spec_integrity": res_d_func,
            "expected_steps_sha": res_d_sha,
        },
        "occurrences": [
            {
                "id": o["id"],
                "name": o["name"],
                "blob": o["blob"],
                "sha256": o["sha256"][:16],
                "is_identity": o["is_identity"],
                "bbox": [round(v, 3) for v in o["bbox"]],
            }
            for o in occurrences
        ],
        "unverified_records_occurrences": records_only,
    }

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)

    # Compact summary (<= 30 lines)
    lines = [
        f"=== verify_final_sc v1.0.0 : {os.path.basename(sc_abs)} -> {verdict} ===",
        f"  Occurrences: {len(occurrences)} STEP | {len(records_only)} records-only | Vetoes: {len(all_vetoes)}",
        f"  [A] SC_REAL_CLASH       : {res_a['status']} (pairs={res_a['pairs_checked']}, bool={res_a['pairs_boolean']}, clashes={res_a['clash_count']}, tol={args.tol_mm3} mm3)",
        f"  [B] SC_FLOATING_COMP    : {res_b['status']} (fasteners={res_b['fasteners_checked']}, targets={res_b['targets_count']}, max={args.max_float_mm} mm)",
        f"  [C] HATCH_ACCESS        : {res_c['status']} (checks={res_c['checks_run']})",
        f"  [D] SPEC_INTEGRITY      : func={res_d_func['status']} (paths={res_d_func['checked_paths']}) | sha={res_d_sha['status']} (matched={res_d_sha['matched']})",
    ]
    for v in all_vetoes[:18]:
        code = v.get("code", "VETO")
        if code == "SC_REAL_CLASH":
            lines.append(f"  [VETO] {code}: {v.get('occ_a_name')} (#{v.get('occ_a_id')}) <-> {v.get('occ_b_name')} (#{v.get('occ_b_id')}) = {v.get('volume_mm3')} mm3")
        elif code == "SC_FLOATING_COMPONENT":
            lines.append(f"  [VETO] {code}: {v.get('occ_name')} (#{v.get('occ_id')}) min_dist={v.get('min_dist_mm')} mm > {v.get('max_float_mm')} mm (nearest={v.get('nearest_target')})")
        elif code == "HATCH_NO_OPENING_SOLID_WALL":
            lines.append(f"  [VETO] {code}: {v.get('name')} solid={v.get('solid_thickness_mm')} mm > {v.get('max_solid_thickness_mm')} mm ({v.get('reason') or v.get('intervals_mm')})")
        elif code == "STALE_EMBEDDED_STEP":
            lines.append(f"  [VETO] {code}: {v.get('file')} emb={str(v.get('embedded_sha256'))[:12]} != disk={str(v.get('disk_sha256'))[:12]} {v.get('reason', '')}")
        else:
            lines.append(f"  [VETO] {code}: {v.get('value') or v.get('reason') or v.get('sample')}")
    if len(all_vetoes) > 18:
        lines.append(f"  ... (+{len(all_vetoes) - 18} autre(s) veto(s) dans {args.out or 'le rapport JSON'})")
    print("\n".join(lines[:30]))
    sys.exit(0 if not all_vetoes else 2)


if __name__ == "__main__":
    main()
