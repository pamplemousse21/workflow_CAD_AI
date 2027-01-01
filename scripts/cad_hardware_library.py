#!/usr/bin/env python3
"""
CAD Engineering Studio — Global Reusable ISO/DIN Hardware STEP Library (v1.0.0)
===============================================================================
Persistent global library of high-fidelity, color-coded STEP AP214 fasteners,
nuts, washers, seals, bearings, and inserts shared across ALL CAD projects.

Default directory: ~/.gemini/config/cad-library/fasteners/
Override via:      CAD_HARDWARE_LIBRARY_DIR env var or --lib-dir CLI flag.

Lookup-first workflow:
  1. `lookup` before creating any screw/nut/washer/o-ring.
  2. If missing, `generate` ONCE with real ISO/DIN profile + OCCT XCAF AP214
     colors (stainless A4 #cfd6de, black oxide 12.9 #2b2f36, EPDM #1b1d20,
     DIN 985 separate blue PA66 nylon ring #1e6bd6) and register in catalog.json.
  3. Reuse the certified STEP path across every project and assembly.

Commands:
  list      Compact table of catalog entries
  lookup    Find matching STEP path (EXIT 0 if found, EXIT 1 if absent)
  generate  Build HQ ISO/DIN AP214 colored STEP + register (idempotent)
  register  Register an external/supplier validated STEP in catalog.json
  validate  Check every catalog STEP exists, is non-empty, valid & closed
"""

import argparse
import contextlib
import json
import math
import os
import shutil
import sys

SCHEMA_VERSION = "cad-hardware-library/v1"
SUBDIRS = ("screws", "nuts", "washers", "seals", "bearings", "inserts")

COLOR_HEX = {
    "A4": "#cfd6de",
    "A2": "#cfd6de",
    "INOX": "#cfd6de",
    "12.9": "#2b2f36",
    "10.9": "#2b2f36",
    "STEEL": "#2b2f36",
    "EPDM": "#1b1d20",
    "NBR": "#1b1d20",
    "FKM": "#1b1d20",
    "NYLON_BLUE": "#1e6bd6",
    "ZINC": "#b8c0c8",
    "BRASS": "#c8a855",
}

STANDARD_CATEGORY = {
    "DIN985": "nuts",
    "DIN934": "nuts",
    "DIN980": "nuts",
    "DIN7991": "screws",
    "DIN912": "screws",
    "ISO7380": "screws",
    "DIN125": "washers",
    "DIN9021": "washers",
    "ORING": "seals",
}

# ISO / DIN nominal dimensions (mm)
DIN985_DIMS = {
    "M2":   {"d": 2.0, "d_core": 1.60, "s": 4.0, "h": 2.9, "m": 1.6, "collar_od": 3.6, "collar_h": 1.2},
    "M2.5": {"d": 2.5, "d_core": 2.05, "s": 5.0, "h": 3.8, "m": 2.0, "collar_od": 4.5, "collar_h": 1.4},
    "M3":   {"d": 3.0, "d_core": 2.50, "s": 5.5, "h": 4.0, "m": 2.4, "collar_od": 5.0, "collar_h": 1.6},
    "M4":   {"d": 4.0, "d_core": 3.30, "s": 7.0, "h": 5.0, "m": 2.9, "collar_od": 6.4, "collar_h": 1.9},
    "M5":   {"d": 5.0, "d_core": 4.20, "s": 8.0, "h": 5.0, "m": 3.2, "collar_od": 7.4, "collar_h": 1.8},
}

DIN934_DIMS = {
    "M2":   {"d": 2.0, "d_core": 1.60, "s": 4.0, "h": 1.6},
    "M2.5": {"d": 2.5, "d_core": 2.05, "s": 5.0, "h": 2.0},
    "M3":   {"d": 3.0, "d_core": 2.50, "s": 5.5, "h": 2.4},
    "M4":   {"d": 4.0, "d_core": 3.30, "s": 7.0, "h": 3.2},
    "M5":   {"d": 5.0, "d_core": 4.20, "s": 8.0, "h": 4.0},
}

# DIN 7991 / ISO 10642 countersunk 90 deg socket cap screw (L INCLUDES head)
DIN7991_DIMS = {
    "M2":   {"d": 2.0, "dk": 4.0,  "k": 1.2, "s": 1.3, "t": 0.8},
    "M2.5": {"d": 2.5, "dk": 5.0,  "k": 1.5, "s": 1.5, "t": 1.0},
    "M3":   {"d": 3.0, "dk": 6.0,  "k": 1.7, "s": 2.0, "t": 1.2},
    "M4":   {"d": 4.0, "dk": 8.0,  "k": 2.3, "s": 2.5, "t": 1.8},
    "M5":   {"d": 5.0, "dk": 10.0, "k": 2.8, "s": 3.0, "t": 2.3},
}

# DIN 912 / ISO 4762 cylindrical socket head cap screw (L UNDER head)
DIN912_DIMS = {
    "M2":   {"d": 2.0, "dk": 3.8, "k": 2.0, "s": 1.5, "t": 1.0},
    "M2.5": {"d": 2.5, "dk": 4.5, "k": 2.5, "s": 2.0, "t": 1.1},
    "M3":   {"d": 3.0, "dk": 5.5, "k": 3.0, "s": 2.5, "t": 1.3},
    "M4":   {"d": 4.0, "dk": 7.0, "k": 4.0, "s": 3.0, "t": 2.0},
    "M5":   {"d": 5.0, "dk": 8.5, "k": 5.0, "s": 4.0, "t": 2.5},
}

# ISO 7380-1 button head socket cap screw (L UNDER head)
ISO7380_DIMS = {
    "M2":   {"d": 2.0, "dk": 3.5, "k": 1.30, "s": 1.3, "t": 0.60},
    "M2.5": {"d": 2.5, "dk": 4.5, "k": 1.50, "s": 1.5, "t": 0.80},
    "M3":   {"d": 3.0, "dk": 5.7, "k": 1.65, "s": 2.0, "t": 1.04},
    "M4":   {"d": 4.0, "dk": 7.6, "k": 2.20, "s": 2.5, "t": 1.30},
    "M5":   {"d": 5.0, "dk": 9.5, "k": 2.75, "s": 3.0, "t": 1.56},
}

# DIN 125 flat washer
DIN125_DIMS = {
    "M2":   {"d1": 2.2, "d2": 5.0,  "t": 0.3},
    "M2.5": {"d1": 2.7, "d2": 6.0,  "t": 0.5},
    "M3":   {"d1": 3.2, "d2": 7.0,  "t": 0.5},
    "M4":   {"d1": 4.3, "d2": 9.0,  "t": 0.8},
    "M5":   {"d1": 5.3, "d2": 10.0, "t": 1.0},
}

SUPPORTED_STANDARDS = ("DIN985", "DIN934", "DIN7991", "DIN912", "ISO7380", "DIN125", "ORING")
SUPPORTED_THREADS = ("M2", "M2.5", "M3", "M4", "M5")


def default_lib_dir():
    return os.path.abspath(
        os.path.expanduser(
            os.environ.get("CAD_HARDWARE_LIBRARY_DIR", "~/.gemini/config/cad-library/fasteners")
        )
    )


def ensure_lib_structure(lib_dir):
    os.makedirs(lib_dir, exist_ok=True)
    for sd in SUBDIRS:
        os.makedirs(os.path.join(lib_dir, sd), exist_ok=True)


def catalog_path(lib_dir):
    return os.path.join(lib_dir, "catalog.json")


def load_catalog(lib_dir):
    cp = catalog_path(lib_dir)
    if not os.path.isfile(cp):
        return {"schema": SCHEMA_VERSION, "items": {}}
    with open(cp, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid catalog.json format in {cp}")
    data.setdefault("schema", SCHEMA_VERSION)
    data.setdefault("items", {})
    return data


def save_catalog(lib_dir, catalog):
    ensure_lib_structure(lib_dir)
    catalog["schema"] = SCHEMA_VERSION
    cp = catalog_path(lib_dir)
    tmp_cp = cp + ".tmp"
    with open(tmp_cp, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False, sort_keys=True)
    os.replace(tmp_cp, cp)


def _norm_standard(std):
    return str(std or "").upper().replace("-", "").replace(" ", "").strip()


def _norm_thread(thread):
    if not thread:
        return None
    t = str(thread).upper().replace(",", ".").replace(" ", "").strip()
    if t.endswith(".0"):
        t = t[:-2]
    return t


def _norm_material(mat, standard):
    if mat:
        return str(mat).upper().strip()
    if standard == "ORING":
        return "EPDM"
    return "A4"


def _fmt_num(val):
    fv = float(val)
    if abs(fv - round(fv)) < 1e-6:
        return str(int(round(fv)))
    return f"{fv:g}"


def _canonical_id(standard, thread=None, length_mm=None, od_mm=None, cs_mm=None, material="A4"):
    std = _norm_standard(standard)
    mat = _norm_material(material, std)
    if std == "ORING":
        return f"ORING_OD{_fmt_num(od_mm)}_CS{_fmt_num(cs_mm)}_{mat}"
    thr = _norm_thread(thread)
    if length_mm is not None:
        return f"{std}_{thr}x{_fmt_num(length_mm)}_{mat}"
    return f"{std}_{thr}_{mat}"


def _try_reexec_occt():
    """If OCP is missing in current interpreter, try known OCCT virtualenvs transparently."""
    try:
        import OCP  # noqa: F401
        return True
    except ImportError:
        pass
    if os.environ.get("_CAD_HW_LIB_REEXEC") == "1":
        return False
    candidates = [
        os.environ.get("CAD_OCCT_PYTHON", ""),
        os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"),
        "/home/stargate/.cache/tracker-cad-venv/bin/python3",
    ]
    cur_real = os.path.realpath(sys.executable)
    for py in candidates:
        if not py or not os.path.isfile(py):
            continue
        if os.path.realpath(py) == cur_real:
            continue
        env = dict(os.environ)
        env["_CAD_HW_LIB_REEXEC"] = "1"
        os.execve(py, [py, os.path.abspath(__file__)] + sys.argv[1:], env)
    return False


def _require_ocp():
    if not _try_reexec_occt():
        print(
            "ERROR: Python package 'OCP' (OpenCASCADE) is not available in this interpreter "
            "or in CAD_OCCT_PYTHON / ~/.local/share/cad-studio-occt-venv/bin/python / "
            "/home/stargate/.cache/tracker-cad-venv/bin/python3. "
            "Re-run with /home/stargate/.cache/tracker-cad-venv/bin/python3.",
            file=sys.stderr,
        )
        sys.exit(1)


@contextlib.contextmanager
def _suppress_native_stdout():
    """Silence noisy C++ OpenCASCADE transfer banners on fd 1 so CLI JSON stays pure."""
    sys.stdout.flush()
    saved_fd = os.dup(1)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, 1)
        yield
    finally:
        os.dup2(saved_fd, 1)
        os.close(saved_fd)
        os.close(devnull_fd)


def _hex_to_srgb_color(hex_str):
    from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
    h = hex_str.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"Invalid hex color: {hex_str}")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return Quantity_Color(r, g, b, Quantity_TOC_sRGB)


def _make_hex_prism(af_mm, height_mm, z0=0.0):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    r_circ = (af_mm / 2.0) / math.cos(math.radians(30.0))
    poly = BRepBuilderAPI_MakePolygon()
    for k in range(6):
        ang = math.radians(k * 60.0)
        poly.Add(gp_Pnt(r_circ * math.cos(ang), r_circ * math.sin(ang), z0))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, height_mm)).Shape()


def _revolve_profile_z(pts_rz):
    """Build a closed revolved solid around the Z axis from a list of (r, z) points."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt
    poly = BRepBuilderAPI_MakePolygon()
    for r, z in pts_rz:
        poly.Add(gp_Pnt(float(r), 0.0, float(z)))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    axis = gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    return BRepPrimAPI_MakeRevol(face, axis).Shape()


def _make_hex_socket_tool(s_mm, depth_t, z_top=0.0):
    """Build real hexagonal socket recess tool extending slightly above z_top + 120 deg drill cone."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    hex_tool = _make_hex_prism(s_mm, depth_t + 0.30, z0=z_top - depth_t)
    r_cone = (s_mm / 2.0) / math.cos(math.radians(30.0))
    # 120 deg included cone angle -> half angle 60 deg -> height = r / tan(60 deg)
    cone_h = max(0.10, r_cone / math.tan(math.radians(60.0)))
    ax = gp_Ax2(gp_Pnt(0.0, 0.0, z_top - depth_t), gp_Dir(0.0, 0.0, -1.0))
    cone = BRepPrimAPI_MakeCone(ax, r_cone, 0.001, cone_h).Shape()
    return BRepAlgoAPI_Fuse(hex_tool, cone).Shape()


def _make_chamfered_shank(d_mm, z_top, z_bot):
    """Cylinder from z_bot to z_top with a 45 deg DIN 78 tip chamfer at z_bot."""
    r = d_mm / 2.0
    ch = min(0.45, max(0.20, 0.12 * d_mm))
    pts = [
        (0.0, z_bot),
        (r - ch, z_bot),
        (r, z_bot + ch),
        (r, z_top),
        (0.0, z_top),
    ]
    return _revolve_profile_z(pts)


def _extract_single_solid(shape):
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopoDS import TopoDS
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    solids = []
    while exp.More():
        solids.append(TopoDS.Solid_s(exp.Current()))
        exp.Next()
    if len(solids) == 1:
        return solids[0]
    return shape


def _build_din985(dims, mat_hex):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeTorus
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    s = dims["s"]
    h = dims["h"]
    d_core = dims["d_core"]
    collar_od = dims["collar_od"]
    collar_h = dims["collar_h"]
    r_flat = s / 2.0
    r_corner = r_flat / math.cos(math.radians(30.0))

    # Hex body height up to start of crimped collar transition
    h_hex = max(dims["m"], h - 0.55 * collar_h)
    ch_len = max(0.18, (r_corner - r_flat) * math.tan(math.radians(30.0)))
    # Double-chamfered 30 deg envelope intersecting the hex prism
    hex_raw = _make_hex_prism(s, h_hex, z0=0.0)
    env_pts = [
        (0.0, 0.0),
        (r_flat * 0.99, 0.0),
        (r_corner + 0.15, ch_len),
        (r_corner + 0.15, h_hex - ch_len),
        (r_flat * 0.99, h_hex),
        (0.0, h_hex),
    ]
    hex_body = BRepAlgoAPI_Common(hex_raw, _revolve_profile_z(env_pts)).Shape()

    # Upper crimped metallic collar ring housing the PA66 nylon insert (leaves clean inner pocket)
    z_col0 = h_hex - 0.15
    z_col_top = h
    r_col_out = collar_od / 2.0
    r_bore = d_core / 2.0
    wall_t = max(0.35, min(0.55, 0.25 * (r_col_out - r_bore)))
    r_pocket_in = r_col_out - wall_t
    z_ring_bot = z_col0 + 0.22
    z_ring_top = z_col_top - 0.18
    r_lip_in = r_pocket_in - 0.10

    col_pts = [
        (r_bore, z_col0),
        (r_col_out, z_col0),
        (r_col_out, z_col_top - 0.28),
        (r_col_out - 0.28, z_col_top),
        (r_lip_in, z_col_top),
        (r_lip_in, z_ring_top),
        (r_pocket_in, z_ring_top),
        (r_pocket_in, z_ring_bot),
        (r_bore, z_ring_bot),
    ]
    collar = _revolve_profile_z(col_pts)
    body = BRepAlgoAPI_Fuse(hex_body, collar).Shape()
    # Clean through-bore inside hex section (up to z_ring_bot + 0.05)
    bore_ax = gp_Ax2(gp_Pnt(0.0, 0.0, -0.5), gp_Dir(0.0, 0.0, 1.0))
    bore = BRepPrimAPI_MakeCylinder(bore_ax, r_bore, z_ring_bot + 0.52).Shape()
    body = _extract_single_solid(BRepAlgoAPI_Cut(body, bore).Shape())

    # Separate PA66 blue nylon locking ring solid (clean clearance 0.02 mm inside collar pocket)
    ring_h = max(0.55, (z_ring_top - z_ring_bot) - 0.04)
    r_ny_out = r_pocket_in - 0.02
    r_ny_in = max(r_bore - 0.10, r_bore * 0.90)
    z_ny0 = z_ring_bot + 0.02
    # Slightly rounded top/bottom ring cross section
    rc = min(0.10, 0.20 * ring_h, 0.20 * (r_ny_out - r_ny_in))
    ny_pts = [
        (r_ny_in + rc, z_ny0),
        (r_ny_out - rc, z_ny0),
        (r_ny_out, z_ny0 + rc),
        (r_ny_out, z_ny0 + ring_h - rc),
        (r_ny_out - rc, z_ny0 + ring_h),
        (r_ny_in + rc, z_ny0 + ring_h),
        (r_ny_in, z_ny0 + ring_h - rc),
        (r_ny_in, z_ny0 + rc),
    ]
    nylon_ring = _extract_single_solid(_revolve_profile_z(ny_pts))

    parts = [
        ("DIN985_Body", body, mat_hex),
        ("DIN985_NylonRing_PA66", nylon_ring, COLOR_HEX["NYLON_BLUE"]),
    ]
    return parts, {**dims, "nylon_ring_h": round(ring_h, 3)}


def _build_din934(dims, mat_hex):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    s, h, d_core = dims["s"], dims["h"], dims["d_core"]
    r_flat = s / 2.0
    r_corner = r_flat / math.cos(math.radians(30.0))
    ch_len = max(0.15, (r_corner - r_flat) * math.tan(math.radians(30.0)))
    hex_raw = _make_hex_prism(s, h, z0=0.0)
    env_pts = [
        (0.0, 0.0),
        (r_flat * 0.99, 0.0),
        (r_corner + 0.15, ch_len),
        (r_corner + 0.15, h - ch_len),
        (r_flat * 0.99, h),
        (0.0, h),
    ]
    body = BRepAlgoAPI_Common(hex_raw, _revolve_profile_z(env_pts)).Shape()
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -0.5), gp_Dir(0, 0, 1)), d_core / 2.0, h + 1.0).Shape()
    body = _extract_single_solid(BRepAlgoAPI_Cut(body, bore).Shape())
    return [("DIN934_Body", body, mat_hex)], dict(dims)


def _build_din7991(dims, length_mm, mat_hex):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    d, dk, k, s, t = dims["d"], dims["dk"], dims["k"], dims["s"], dims["t"]
    if length_mm <= k + 1.0:
        raise ValueError(f"DIN7991 length_mm={length_mm} must exceed head height k={k} + 1.0 mm")
    r_d = d / 2.0
    r_dk = dk / 2.0
    rim = min(0.15, 0.10 * k)
    ch = min(0.45, max(0.20, 0.12 * d))
    # 90 deg countersunk cone from (r_dk, -rim) to (r_d, -k); L includes head -> tip at z = -length_mm
    pts = [
        (0.0, -length_mm),
        (r_d - ch, -length_mm),
        (r_d, -length_mm + ch),
        (r_d, -k),
        (r_dk, -rim),
        (r_dk, 0.0),
        (0.0, 0.0),
    ]
    raw = _revolve_profile_z(pts)
    sock = _make_hex_socket_tool(s, t, z_top=0.0)
    body = _extract_single_solid(BRepAlgoAPI_Cut(raw, sock).Shape())
    return [(f"DIN7991_Screw", body, mat_hex)], {**dims, "length_mm": float(length_mm), "length_convention": "includes_head"}


def _build_din912(dims, length_mm, mat_hex):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    d, dk, k, s, t = dims["d"], dims["dk"], dims["k"], dims["s"], dims["t"]
    if length_mm <= 0.5:
        raise ValueError(f"DIN912 length_mm={length_mm} must be > 0.5 mm")
    r_dk = dk / 2.0
    ch_h = min(0.30, 0.10 * k)
    head_pts = [
        (0.0, 0.0),
        (r_dk, 0.0),
        (r_dk, k - ch_h),
        (r_dk - ch_h, k),
        (0.0, k),
    ]
    head = _revolve_profile_z(head_pts)
    shank = _make_chamfered_shank(d, z_top=0.05, z_bot=-length_mm)
    raw = BRepAlgoAPI_Fuse(head, shank).Shape()
    sock = _make_hex_socket_tool(s, t, z_top=k)
    body = _extract_single_solid(BRepAlgoAPI_Cut(raw, sock).Shape())
    return [("DIN912_Screw", body, mat_hex)], {**dims, "length_mm": float(length_mm), "length_convention": "under_head"}


def _build_iso7380(dims, length_mm, mat_hex):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    d, dk, k, s, t = dims["d"], dims["dk"], dims["k"], dims["s"], dims["t"]
    if length_mm <= 0.5:
        raise ValueError(f"ISO7380 length_mm={length_mm} must be > 0.5 mm")
    r_dk = dk / 2.0
    lip_h = min(0.25, 0.16 * k)
    dome_h = k - lip_h
    # Circular dome profile spanning (r_dk, lip_h) -> (r_top_flat, k) sampled smoothly
    r_top_flat = max(0.35 * s, 0.55 * (s / math.cos(math.radians(30.0))))
    n_seg = 10
    head_pts = [(0.0, 0.0), (r_dk, 0.0), (r_dk, lip_h)]
    # Quarter-ellipse dome from (r_dk, lip_h) to (r_top_flat, k)
    rx = max(0.1, r_dk - r_top_flat)
    for i in range(1, n_seg + 1):
        ang = (math.pi / 2.0) * (i / float(n_seg))
        r = r_top_flat + rx * math.cos(ang)
        z = lip_h + dome_h * math.sin(ang)
        head_pts.append((r, z))
    head_pts.append((0.0, k))
    head = _revolve_profile_z(head_pts)
    shank = _make_chamfered_shank(d, z_top=0.05, z_bot=-length_mm)
    raw = BRepAlgoAPI_Fuse(head, shank).Shape()
    sock = _make_hex_socket_tool(s, t, z_top=k)
    body = _extract_single_solid(BRepAlgoAPI_Cut(raw, sock).Shape())
    return [("ISO7380_Screw", body, mat_hex)], {**dims, "length_mm": float(length_mm), "length_convention": "under_head"}


def _build_din125(dims, mat_hex):
    d1, d2, t = dims["d1"], dims["d2"], dims["t"]
    r1, r2 = d1 / 2.0, d2 / 2.0
    ch = min(0.08, 0.20 * t)
    pts = [
        (r1, 0.0),
        (r2, 0.0),
        (r2, t - ch),
        (r2 - ch, t),
        (r1, t),
    ]
    body = _extract_single_solid(_revolve_profile_z(pts))
    return [("DIN125_Washer", body, mat_hex)], dict(dims)


def _build_oring(od_mm, cs_mm, mat_hex):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    od = float(od_mm)
    cs = float(cs_mm)
    if cs <= 0.0 or od <= 2.0 * cs:
        raise ValueError(f"Invalid O-ring dimensions: od={od}, cs={cs} (need od > 2*cs > 0)")
    r_major = (od - cs) / 2.0
    r_minor = cs / 2.0
    ax = gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    torus = _extract_single_solid(BRepPrimAPI_MakeTorus(ax, r_major, r_minor).Shape())
    return [("ORING_Seal", torus, mat_hex)], {"od_mm": od, "id_mm": round(od - 2.0 * cs, 3), "cs_mm": cs}


def _export_ap214_colored_step(named_colored_solids, out_path):
    """Export one or more named solids with exact sRGB AP214 colors via OCCT XCAF."""
    from OCP.Interface import Interface_Static
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    for name, solid, hex_color in named_colored_solids:
        lbl = shape_tool.AddShape(solid, False)
        TDataStd_Name.Set_s(lbl, TCollection_ExtendedString(name))
        qcol = _hex_to_srgb_color(hex_color)
        color_tool.SetColor(lbl, qcol, XCAFDoc_ColorSurf)
        color_tool.SetColor(lbl, qcol, XCAFDoc_ColorGen)

    shape_tool.UpdateAssemblies()
    Interface_Static.SetCVal_s("write.step.schema", "AP214")
    Interface_Static.SetIVal_s("write.step.assembly", 1)
    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    with _suppress_native_stdout():
        ok_t = writer.Transfer(doc, STEPControl_AsIs)
        ok_w = writer.Write(out_path)
    if not ok_t or int(ok_w) != 1 or not os.path.isfile(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError(f"STEPCAFControl_Writer failed for {out_path} (transfer={ok_t}, write={ok_w})")


def _validate_step_file(step_path):
    """Validate a STEP file exists, is non-empty, has >= 1 valid closed manifold solid."""
    if not os.path.isfile(step_path):
        return False, "FILE_MISSING", {}
    sz = os.path.getsize(step_path)
    if sz < 100:
        return False, "FILE_TOO_SMALL", {"size_bytes": sz}

    from OCP.BRep import BRep_Tool
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from OCP.TopoDS import TopoDS

    reader = STEPControl_Reader()
    with _suppress_native_stdout():
        status = reader.ReadFile(step_path)
        if status != IFSelect_RetDone:
            return False, "STEP_READ_ERROR", {"size_bytes": sz}
        reader.TransferRoots()
        shape = reader.OneShape()

    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    n_solids = 0
    all_closed = True
    all_valid = True
    all_positive_vol = True
    free_edges_total = 0
    non_manifold_total = 0
    total_vol = 0.0
    while exp.More():
        sol = exp.Current()
        n_solids += 1
        if not BRepCheck_Analyzer(sol).IsValid():
            all_valid = False
        sh_exp = TopExp_Explorer(sol, TopAbs_SHELL)
        n_shells = 0
        while sh_exp.More():
            n_shells += 1
            sh_exp.Next()
        if n_shells == 0:
            all_closed = False
        # OCCT often leaves TopoDS_Solid.Closed() unset even for watertight solids
        # (including after STEPControl_Reader). Check topological edge incidence instead.
        edge_map = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(sol, TopAbs_EDGE, TopAbs_FACE, edge_map)
        for idx in range(1, edge_map.Extent() + 1):
            edge = TopoDS.Edge_s(edge_map.FindKey(idx))
            if BRep_Tool.Degenerated_s(edge):
                continue
            nf = edge_map.FindFromIndex(idx).Extent()
            if nf < 2:
                free_edges_total += 1
                all_closed = False
            elif nf > 2:
                non_manifold_total += 1
                all_valid = False
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(sol, props, 1e-4)
        vol = props.Mass()
        if vol <= 1e-6:
            all_positive_vol = False
        total_vol += vol
        exp.Next()

    if n_solids == 0:
        return False, "NO_SOLIDS", {"size_bytes": sz}
    if not all_valid:
        return False, "INVALID_BREP", {"solids": n_solids, "non_manifold_edges": non_manifold_total, "size_bytes": sz}
    if not all_closed:
        return False, "OPEN_SHELL", {"solids": n_solids, "free_edges": free_edges_total, "size_bytes": sz}
    if not all_positive_vol:
        return False, "NON_POSITIVE_VOLUME", {"solids": n_solids, "volume_mm3": round(total_vol, 3), "size_bytes": sz}
    return True, "OK", {"solids": n_solids, "volume_mm3": round(total_vol, 3), "size_bytes": sz}


def _cmd_list(args):
    lib_dir = os.path.abspath(os.path.expanduser(args.lib_dir))
    cat = load_catalog(lib_dir)
    items = list(cat["items"].values())
    if args.category:
        want = args.category.lower().strip()
        items = [it for it in items if str(it.get("category", "")).lower() == want]
    items.sort(key=lambda x: str(x.get("id", "")))
    if args.json:
        print(json.dumps({"lib_dir": lib_dir, "count": len(items), "items": items}, indent=2, ensure_ascii=False))
        return 0
    print(f"Hardware Library: {lib_dir} ({len(items)} item(s))")
    if not items:
        return 0
    print(f"{'ID':28s} {'STD':8s} {'CAT':8s} {'THR':5s} {'LEN':6s} {'MAT':6s} {'STEP'}")
    for it in items:
        ln = _fmt_num(it["length_mm"]) if it.get("length_mm") is not None else "-"
        print(
            f"{str(it.get('id',''))[:28]:28s} {str(it.get('standard',''))[:8]:8s} "
            f"{str(it.get('category',''))[:8]:8s} {str(it.get('thread') or '-')[:5]:5s} "
            f"{ln:6s} {str(it.get('material') or '-')[:6]:6s} {it.get('step_file','')}"
        )
    return 0


def _cmd_lookup(args):
    lib_dir = os.path.abspath(os.path.expanduser(args.lib_dir))
    cat = load_catalog(lib_dir)
    items = list(cat["items"].values())

    q = (args.query or "").lower().strip()
    std_q = _norm_standard(args.standard) if args.standard else None
    thr_q = _norm_thread(args.thread) if args.thread else None
    mat_q = args.material.upper().strip() if args.material else None
    len_q = float(args.length) if args.length is not None else None

    matches = []
    for it in items:
        if std_q and _norm_standard(it.get("standard")) != std_q:
            continue
        if thr_q and _norm_thread(it.get("thread")) != thr_q:
            continue
        if mat_q and str(it.get("material") or "").upper().strip() != mat_q:
            continue
        if len_q is not None:
            it_len = it.get("length_mm")
            if it_len is None or abs(float(it_len) - len_q) > 1e-3:
                continue
        if q:
            blob = " ".join(
                str(it.get(k) or "") for k in ("id", "standard", "category", "thread", "material", "supplier", "supplier_ref", "step_file")
            ).lower()
            if q not in blob:
                continue
        abs_step = os.path.abspath(os.path.join(lib_dir, it["step_file"]))
        if os.path.isfile(abs_step) and os.path.getsize(abs_step) > 0:
            matches.append((it, abs_step))

    if not matches:
        if args.json:
            print(json.dumps({"found": False, "lib_dir": lib_dir, "step_path": None}, indent=2))
        else:
            print("NOT_FOUND", file=sys.stderr)
        return 1

    best_item, best_path = sorted(matches, key=lambda pair: str(pair[0].get("id", "")))[0]
    if args.json:
        print(json.dumps({"found": True, "lib_dir": lib_dir, "step_path": best_path, "item": best_item}, indent=2, ensure_ascii=False))
    else:
        print(best_path)
    return 0


def _cmd_generate(args):
    _require_ocp()
    lib_dir = os.path.abspath(os.path.expanduser(args.lib_dir))
    ensure_lib_structure(lib_dir)

    std = _norm_standard(args.standard)
    if std not in SUPPORTED_STANDARDS:
        print(f"ERROR: Unsupported standard '{args.standard}'. Choose from: {', '.join(SUPPORTED_STANDARDS)}", file=sys.stderr)
        return 1
    cat_name = STANDARD_CATEGORY[std]
    mat = _norm_material(args.material, std)
    mat_hex = COLOR_HEX.get(mat, COLOR_HEX["A4"])

    if std == "ORING":
        if args.od is None or args.cs is None:
            print("ERROR: ORING requires --od <mm> and --cs <mm>", file=sys.stderr)
            return 1
        item_id = _canonical_id(std, od_mm=args.od, cs_mm=args.cs, material=mat)
        thread = None
        length_mm = None
    else:
        thread = _norm_thread(args.thread)
        if thread not in SUPPORTED_THREADS:
            print(f"ERROR: Standard {std} requires --thread in {SUPPORTED_THREADS}, got {args.thread}", file=sys.stderr)
            return 1
        if std in ("DIN7991", "DIN912", "ISO7380") and args.length is None:
            print(f"ERROR: Screw standard {std} requires --length <mm>", file=sys.stderr)
            return 1
        length_mm = float(args.length) if args.length is not None else None
        item_id = _canonical_id(std, thread=thread, length_mm=length_mm, material=mat)

    catalog = load_catalog(lib_dir)
    rel_step = os.path.join(cat_name, f"{item_id}.step")
    abs_step = os.path.join(lib_dir, rel_step)

    if not args.force and item_id in catalog["items"]:
        existing_rel = catalog["items"][item_id].get("step_file", rel_step)
        existing_abs = os.path.join(lib_dir, existing_rel)
        if os.path.isfile(existing_abs) and os.path.getsize(existing_abs) > 0:
            if args.json:
                print(json.dumps({"status": "REUSED", "id": item_id, "step_path": existing_abs, "item": catalog["items"][item_id]}, indent=2, ensure_ascii=False))
            else:
                print(f"[REUSED] {item_id} -> {existing_abs}")
            return 0

    if std == "DIN985":
        solids, dims = _build_din985(DIN985_DIMS[thread], mat_hex)
        colors = {"body": mat_hex, "nylon_ring": COLOR_HEX["NYLON_BLUE"]}
    elif std == "DIN934":
        solids, dims = _build_din934(DIN934_DIMS[thread], mat_hex)
        colors = {"body": mat_hex}
    elif std == "DIN7991":
        solids, dims = _build_din7991(DIN7991_DIMS[thread], length_mm, mat_hex)
        colors = {"body": mat_hex}
    elif std == "DIN912":
        solids, dims = _build_din912(DIN912_DIMS[thread], length_mm, mat_hex)
        colors = {"body": mat_hex}
    elif std == "ISO7380":
        solids, dims = _build_iso7380(ISO7380_DIMS[thread], length_mm, mat_hex)
        colors = {"body": mat_hex}
    elif std == "DIN125":
        solids, dims = _build_din125(DIN125_DIMS[thread], mat_hex)
        colors = {"body": mat_hex}
    elif std == "ORING":
        solids, dims = _build_oring(args.od, args.cs, mat_hex)
        colors = {"seal": mat_hex}
    else:
        raise ValueError(f"Unhandled standard: {std}")

    _export_ap214_colored_step(solids, abs_step)
    ok_v, v_msg, v_info = _validate_step_file(abs_step)
    if not ok_v:
        print(f"ERROR: Generated STEP failed self-validation ({v_msg}): {abs_step}", file=sys.stderr)
        return 2

    entry = {
        "id": item_id,
        "standard": std,
        "category": cat_name,
        "thread": thread,
        "length_mm": length_mm,
        "material": mat,
        "supplier": args.supplier or "",
        "supplier_ref": args.supplier_ref or "",
        "step_file": rel_step.replace("\\", "/"),
        "colors": colors,
        "dims_mm": dims,
        "source": "generated_iso_din",
        "solids": v_info.get("solids", len(solids)),
    }
    catalog["items"][item_id] = entry
    save_catalog(lib_dir, catalog)

    if args.json:
        print(json.dumps({"status": "GENERATED", "id": item_id, "step_path": abs_step, "item": entry, "validation": v_info}, indent=2, ensure_ascii=False))
    else:
        print(f"[GENERATED] {item_id} -> {abs_step} ({v_info.get('solids')} solid(s), {v_info.get('size_bytes')} B)")
    return 0


def _cmd_register(args):
    lib_dir = os.path.abspath(os.path.expanduser(args.lib_dir))
    ensure_lib_structure(lib_dir)
    src_step = os.path.abspath(os.path.expanduser(args.step))
    if not os.path.isfile(src_step) or os.path.getsize(src_step) == 0:
        print(f"ERROR: STEP file missing or empty: {src_step}", file=sys.stderr)
        return 1

    std = _norm_standard(args.standard)
    cat_name = (args.category or STANDARD_CATEGORY.get(std) or "screws").lower().strip()
    if cat_name not in SUBDIRS:
        print(f"ERROR: Invalid category '{cat_name}'. Choose from: {', '.join(SUBDIRS)}", file=sys.stderr)
        return 1

    item_id = str(args.id).strip()
    if not item_id:
        print("ERROR: --id must be non-empty", file=sys.stderr)
        return 1

    # Copy into library subdir if requested or if source is outside lib_dir
    rel_step = os.path.join(cat_name, os.path.basename(src_step))
    dst_step = os.path.join(lib_dir, rel_step)
    inside_lib = os.path.commonpath([lib_dir, src_step]) == lib_dir
    if args.copy or not inside_lib:
        os.makedirs(os.path.dirname(dst_step), exist_ok=True)
        if os.path.realpath(src_step) != os.path.realpath(dst_step):
            shutil.copy2(src_step, dst_step)
        stored_rel = rel_step.replace("\\", "/")
    else:
        stored_rel = os.path.relpath(src_step, lib_dir).replace("\\", "/")
        dst_step = src_step

    try:
        import OCP  # noqa: F401
        ok_v, v_msg, v_info = _validate_step_file(dst_step)
        if not ok_v:
            print(f"ERROR: Registered STEP failed validation ({v_msg}): {dst_step}", file=sys.stderr)
            return 2
    except ImportError:
        v_info = {"size_bytes": os.path.getsize(dst_step), "ocp_checked": False}

    mat = _norm_material(args.material, std)
    catalog = load_catalog(lib_dir)
    entry = {
        "id": item_id,
        "standard": std,
        "category": cat_name,
        "thread": _norm_thread(args.thread),
        "length_mm": float(args.length) if args.length is not None else None,
        "material": mat,
        "supplier": args.supplier or "",
        "supplier_ref": args.supplier_ref or "",
        "step_file": stored_rel,
        "colors": {"body": COLOR_HEX.get(mat, "#cfd6de")},
        "dims_mm": {},
        "source": args.source or "supplier_registered",
    }
    catalog["items"][item_id] = entry
    save_catalog(lib_dir, catalog)

    if args.json:
        print(json.dumps({"status": "REGISTERED", "id": item_id, "step_path": dst_step, "item": entry, "validation": v_info}, indent=2, ensure_ascii=False))
    else:
        print(f"[REGISTERED] {item_id} -> {dst_step}")
    return 0


def _cmd_validate(args):
    _require_ocp()
    lib_dir = os.path.abspath(os.path.expanduser(args.lib_dir))
    cat = load_catalog(lib_dir)
    items = list(cat["items"].values())
    results = []
    errors = 0
    for it in sorted(items, key=lambda x: str(x.get("id", ""))):
        sp = os.path.join(lib_dir, it.get("step_file", ""))
        ok, msg, info = _validate_step_file(sp)
        if not ok:
            errors += 1
        results.append({"id": it.get("id"), "step_file": it.get("step_file"), "ok": ok, "status": msg, **info})

    verdict = "PASS" if errors == 0 else "VETO"
    if args.json:
        print(json.dumps({"lib_dir": lib_dir, "verdict": verdict, "total": len(results), "errors": errors, "results": results}, indent=2))
    else:
        print(f"=== HARDWARE LIBRARY VALIDATION: {verdict} ({len(results) - errors}/{len(results)} OK) ===")
        for r in results:
            tag = "PASS" if r["ok"] else "VETO"
            print(f"  [{tag}] {r['id']:28s} {r['status']} ({r.get('solids', 0)} solid(s), {r.get('size_bytes', 0)} B)")
    return 0 if errors == 0 else 2


def main():
    parser = argparse.ArgumentParser(description="Global Reusable ISO/DIN Hardware STEP Library v1.0.0")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p):
        p.add_argument("--lib-dir", default=default_lib_dir(), help="Library root directory (default: ~/.gemini/config/cad-library/fasteners)")
        p.add_argument("--json", action="store_true", help="Output machine-readable JSON")

    p_list = sub.add_parser("list", help="List hardware catalog entries")
    add_common(p_list)
    p_list.add_argument("--category", default=None, help="Filter by category subdir")
    p_list.set_defaults(func=_cmd_list)

    p_look = sub.add_parser("lookup", help="Look up an existing STEP in the global library")
    add_common(p_look)
    p_look.add_argument("--query", default=None, help="Substring query against catalog metadata")
    p_look.add_argument("--standard", default=None, help="Standard name (e.g. DIN985, DIN7991)")
    p_look.add_argument("--thread", default=None, help="Thread size (e.g. M3)")
    p_look.add_argument("--length", type=float, default=None, help="Nominal length in mm")
    p_look.add_argument("--material", default=None, help="Material code (e.g. A4, 12.9, EPDM)")
    p_look.set_defaults(func=_cmd_lookup)

    p_gen = sub.add_parser("generate", help="Generate HQ ISO/DIN AP214 colored STEP and register in catalog")
    add_common(p_gen)
    p_gen.add_argument("--standard", required=True, choices=list(SUPPORTED_STANDARDS))
    p_gen.add_argument("--thread", default=None, choices=list(SUPPORTED_THREADS))
    p_gen.add_argument("--length", type=float, default=None, help="Nominal length in mm (DIN7991 includes head; DIN912/ISO7380 under head)")
    p_gen.add_argument("--od", type=float, default=None, help="O-ring outer diameter (mm)")
    p_gen.add_argument("--cs", type=float, default=None, help="O-ring cross-section diameter (mm)")
    p_gen.add_argument("--supplier", default="CergyVis")
    p_gen.add_argument("--supplier-ref", default="")
    p_gen.add_argument("--material", default=None, help="Material code (A4, 12.9, EPDM, etc.)")
    p_gen.add_argument("--force", action="store_true", help="Regenerate even if already in catalog")
    p_gen.set_defaults(func=_cmd_generate)

    p_reg = sub.add_parser("register", help="Register an external/supplier validated STEP file")
    add_common(p_reg)
    p_reg.add_argument("--id", required=True)
    p_reg.add_argument("--step", required=True)
    p_reg.add_argument("--standard", required=True)
    p_reg.add_argument("--category", default=None, choices=list(SUBDIRS))
    p_reg.add_argument("--thread", default=None)
    p_reg.add_argument("--length", type=float, default=None)
    p_reg.add_argument("--material", default=None)
    p_reg.add_argument("--supplier", default="")
    p_reg.add_argument("--supplier-ref", default="")
    p_reg.add_argument("--source", default="supplier_registered")
    p_reg.add_argument("--copy", action="store_true", help="Force copy into library subdir")
    p_reg.set_defaults(func=_cmd_register)

    p_val = sub.add_parser("validate", help="Validate all catalog STEP files exist and are closed solids")
    add_common(p_val)
    p_val.set_defaults(func=_cmd_validate)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
