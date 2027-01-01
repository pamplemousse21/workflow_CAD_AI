#!/usr/bin/env python3
"""
DFA Fastener Insertion, Finger/Tool Corridor, Coaxiality, Connector-First, Functional & 6-DOF Auditor v1.8.1
======================================================================================
Generic executable OCCT B-Rep auditor (Pure Python OCP via occt_backend.py, zero FreeCAD) for CAD Engineering Studio.
Closes the 3 real-world mechanical assembly failure modes that static 0.000 mm3 checks miss:

  1. MISSING_MATING_NUT / SEATED_FIT:
     Every declared fastener joint must have BOTH screw AND mating nut/thread body present
     (or explicit direct-tap metal insert), with 0.000 mm3 seated interference against the
     host part.

  2. SHIP_IN_A_BOTTLE (Swept Insertion + Finger/Tool Access Corridor):
     Every captive nut and screw must sweep continuously (1 mm steps) from its seated pose
     all the way to open air (+25 mm beyond the host part BBox) along its declared insertion
     polyline (`insert_path` or `insert_dir`) with 0.000 mm3 collision, AND a realistic human
     finger/tweezer/driver cylinder (`access_dia_mm`, `access_len_mm`) outside the pocket
     mouth must be 100% unobstructed (no wall 1 mm in front of the pocket!).

  3. OPEN_END_SLIP_OFF (6-DOF Pull-Out / Load-Path Retention):
     For every structural joint locking a mating part against load/separation vectors
     (`pull_dirs`, e.g. motor thrust `-X`, module separation `-X`/`+X`), translating the
     locked hardware (`nut + screw_shank`) along each `pull_dir` by `1.0 mm` and `2.0 mm`
     MUST hard-stop against solid retaining material in the host part (or shear-locked
     structural rail) with blocking contact volume >= `min_stop_vol_mm3` (default 8.0 mm3).
     If `d_insert` is parallel to `d_pull` with no shear pin/rail web locking it, the nut
     slides straight out of the open slot -> IMMEDIATE EXIT 2 VETO!

Exit codes:
  0 = PASS (all joints pass seated fit, swept insertion, finger/tool corridor & pull-out lock)
  2 = VETO BLOQUANT (at least 1 mechanical DFA / 6-DOF retention defect detected)
  1 = Usage / input error

Usage:
  ~/.local/share/cad-studio-occt-venv/bin/python dfa_fastener_access_auditor.py \\
    --manifest dfa_joints_manifest.json [--filter <pattern>] [--json out.json]
    /home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/AppRun python \\
    dfa_fastener_access_auditor.py --manifest <dfa_joints.json> [--json audit_dfa.json]
"""

import argparse
import json
import math
import os
import sys

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
try:
    from occt_backend import App, Part  # Pure Python OpenCASCADE (OCP, zero FreeCAD)
    OCCT_BACKEND_NAME = "pure-OCP"
except ImportError:
    import FreeCAD as App
    import Part
    OCCT_BACKEND_NAME = "FreeCAD-OCCT"


def unit_vec(v):
    vec = App.Vector(float(v[0]), float(v[1]), float(v[2]))
    length = vec.Length
    if length < 1e-9:
        raise ValueError(f"Zero-length vector: {v}")
    return vec * (1.0 / length)


def make_ortho_basis(axis_vec):
    a = unit_vec(axis_vec)
    ref = App.Vector(1, 0, 0) if abs(a.x) < 0.85 else App.Vector(0, 1, 0)
    u = a.cross(ref)
    u.normalize()
    v = a.cross(u)
    v.normalize()
    return a, u, v


def make_nut_solid(center, screw_axis, sw_mm=5.45, h_mm=4.0, hex_flat_dir=None):
    """Build a conservative DIN 985 / DIN 934 hex prism centered at `center` along `screw_axis`."""
    a, u, v = make_ortho_basis(screw_axis)
    if hex_flat_dir is not None:
        # Align flat normal with projection of hex_flat_dir onto plane perp to screw_axis
        fd = App.Vector(*hex_flat_dir)
        fd = fd - a * fd.dot(a)
        if fd.Length > 1e-6:
            fd.normalize()
            # Flat normal at angle 30 deg from vertex 0 -> vertex 0 at +30 deg from u
            u = fd
            v = a.cross(u)
            v.normalize()
            rot_off = 30.0
        else:
            rot_off = 0.0
    else:
        rot_off = 0.0

    r_circ = (sw_mm / 2.0) / math.cos(math.radians(30.0))
    c = App.Vector(*center)
    p0 = c - a * (h_mm / 2.0)
    pts = []
    for k in range(6):
        ang = math.radians(k * 60.0 + rot_off)
        pts.append(p0 + u * (r_circ * math.cos(ang)) + v * (r_circ * math.sin(ang)))
    wire = Part.makePolygon(pts + [pts[0]])
    return Part.Face(wire).extrude(a * h_mm)


def make_screw_shank_solid(head_pos, screw_axis, dia_mm=3.0, length_mm=12.0):
    """Build a screw shank cylinder starting at `head_pos` extending `length_mm` along `screw_axis`."""
    a = unit_vec(screw_axis)
    return Part.makeCylinder(dia_mm / 2.0, length_mm, App.Vector(*head_pos), a)


def load_step_cached(path, single_cache):
    norm = os.path.normpath(os.path.abspath(path))
    if norm not in single_cache:
        if not os.path.exists(norm):
            raise FileNotFoundError(f"STEP file not found: {norm}")
        single_cache[norm] = Part.read(norm)
    return single_cache[norm]


def load_compound(paths, single_cache=None):
    if single_cache is None:
        single_cache = {}
    shapes = [load_step_cached(p, single_cache) for p in paths]
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def bbox_escape_distance(shape, pt, direction, margin=25.0):
    bb = shape.BoundBox
    corners = [
        App.Vector(x, y, z)
        for x in (bb.XMin, bb.XMax)
        for y in (bb.YMin, bb.YMax)
        for z in (bb.ZMin, bb.ZMax)
    ]
    p = App.Vector(*pt)
    d = unit_vec(direction)
    max_proj = max((c - p).dot(d) for c in corners)
    return max(25.0, max_proj + margin)


def _clip_obstacles_for_envelope(obs_solids, env_bb, min_faces=150, pad=1.5):
    """Clip large obstacle solids (>= min_faces) ONCE to the exact sweep envelope ROI box."""
    out = []
    for sol in obs_solids:
        sbb = sol.BoundBox
        if not sbb.intersect(env_bb):
            continue
        if hasattr(sol, "clip_to_bbox") and len(sol.Faces) >= min_faces:
            clipped = sol.clip_to_bbox(env_bb, pad=pad)
            if clipped.isNull():
                continue
            c_sols = clipped.Solids
            out.extend(c_sols if c_sols else [clipped])
        else:
            out.append(sol)
    return out


def check_sweep_segment(moving_solid, obstacle_shape, start_offset, delta_vec, step_mm=2.0, tol_mm3=0.15, preclipped_obs=None):
    dist = delta_vec.Length
    if dist < 1e-6:
        return None
    obs_solids = preclipped_obs if preclipped_obs is not None else (obstacle_shape.Solids if len(obstacle_shape.Solids) > 1 else [obstacle_shape])
    mov_solids = moving_solid.Solids if len(moving_solid.Solids) > 1 else [moving_solid]
    n_steps = max(1, int(math.ceil(dist / step_mm)))
    if preclipped_obs is None and n_steps >= 4:
        mbb = moving_solid.BoundBox
        p0 = start_offset
        p1 = start_offset + delta_vec
        env_bb = type(mbb)(
            mbb.XMin + min(p0.x, p1.x), mbb.YMin + min(p0.y, p1.y), mbb.ZMin + min(p0.z, p1.z),
            mbb.XMax + max(p0.x, p1.x), mbb.YMax + max(p0.y, p1.y), mbb.ZMax + max(p0.z, p1.z),
        )
        obs_solids = _clip_obstacles_for_envelope(obs_solids, env_bb)
        if not obs_solids:
            return None
    max_rub = 0.0
    max_rub_dist = 0.0
    for i in range(1, n_steps + 1):
        frac = i / float(n_steps)
        off = start_offset + delta_vec * frac
        vol = 0.0
        for msol in mov_solids:
            s = msol.copy()
            s.translate(off)
            sbb = s.BoundBox
            for sol in obs_solids:
                if sbb.intersect(sol.BoundBox):
                    vol += s.common(sol).Volume
                    if vol > tol_mm3:
                        return {"step_dist_mm": round(dist * frac, 2), "hit_vol_mm3": round(vol, 4)}
        if vol > max_rub:
            max_rub = vol
            max_rub_dist = dist * frac
    if max_rub > 0.02:
        return {"warning_only": True, "step_dist_mm": round(max_rub_dist, 2), "hit_vol_mm3": round(max_rub, 4)}
    return None


def audit_joint(joint, base_dir, shape_cache, default_hw_steps=None):
    jid = joint["id"]
    errors = []
    details = {"id": jid, "checks": {}}

    def get_shape(rel_or_abs_list):
        paths = [p if os.path.isabs(p) else os.path.normpath(os.path.join(base_dir, p)) for p in rel_or_abs_list]
        return load_compound(paths, shape_cache)

    host_shape = get_shape(joint["host_steps"])
    # Optional assembly-level context: all parts ALREADY installed when this fastener/nut is mounted at Step k!
    # Catches chicken-and-egg deadlocks (e.g. nut/screw hidden behind Alu-U rails or outer fuselage shell!).
    installed_list = list(joint["host_steps"]) + list(joint.get("already_installed_steps", []))
    context_shape = host_shape if len(installed_list) == len(joint["host_steps"]) else get_shape(installed_list)
    # Optional assembly-level extra shear retainers (e.g. drilled Alu U rail web that locks the screw shank in shear)
    shear_retainers = get_shape(joint["shear_retainer_steps"]) if joint.get("shear_retainer_steps") else None
    retainer_compound = host_shape if shear_retainers is None else Part.makeCompound([host_shape, shear_retainers])

    # Explicit hardware STEP check (proves BOTH nut AND screw are actually modeled in the master assembly!)
    hw_steps = joint.get("assembly_hardware_steps")
    if hw_steps is None and default_hw_steps:
        hw_steps = default_hw_steps
    if hw_steps:
        hw_shape = get_shape(hw_steps)
    else:
        hw_shape = None

    nut_cfg = joint.get("nut")
    screw_cfg = joint.get("screw")
    if nut_cfg is None and not joint.get("direct_tap_metal", False):
        errors.append("MISSING_NUT_SPEC: Joint has neither a captive nut spec nor direct_tap_metal=true")
        details["verdict"] = "VETO"
        details["errors"] = errors
        return details

    # 1. Build nut solid & verify seated fit + presence in hardware STEP
    nut_solid = None
    if nut_cfg is not None:
        nut_center = nut_cfg["center"]
        screw_axis = nut_cfg["screw_axis"]
        sw = float(nut_cfg.get("sw_mm", 5.45))
        h_mm = float(nut_cfg.get("height_mm", 4.0))
        flat_dir = nut_cfg.get("hex_flat_dir")
        nut_solid = make_nut_solid(nut_center, screw_axis, sw, h_mm, flat_dir)

        seated_hit = nut_solid.common(host_shape).Volume if nut_solid.BoundBox.intersect(host_shape.BoundBox) else 0.0
        details["checks"]["nut_seated_hit_mm3"] = round(seated_hit, 4)
        if seated_hit > float(nut_cfg.get("seated_tol_mm3", 0.15)):
            errors.append(f"NUT_SEATED_COLLISION: {seated_hit:.3f} mm3 overlap with host part")

        if hw_shape is not None:
            hw_overlap = 0.0
            nbb = nut_solid.BoundBox
            for sol in hw_shape.Solids:
                if nbb.intersect(sol.BoundBox):
                    hw_overlap += nut_solid.common(sol).Volume
            min_nut_vol = float(nut_cfg.get("min_hw_vol_mm3", min(25.0, max(5.0, 0.40 * nut_solid.Volume))))
            details["checks"]["nut_present_in_hw_mm3"] = round(hw_overlap, 2)
            if hw_overlap < min_nut_vol:
                errors.append(
                    f"MISSING_NUT_IN_ASSEMBLY_STEP: Expected modeled nut at {nut_center}, found only {hw_overlap:.2f} mm3 (< {min_nut_vol:.1f} mm3) in hardware STEP!"
                )

        # 2. Swept Insertion Trajectory to Open Air (Anti Ship-in-a-Bottle!)
        # Supports either a single `insert_dir` (auto-extends to BBox+25 mm) or multi-segment `insert_path`
        # (list of [dx, dy, dz] waypoint offsets, with final leg auto-extended to open air!).
        if "insert_path" in nut_cfg:
            legs = [App.Vector(*w) for w in nut_cfg["insert_path"]]
        elif "insert_dir" in nut_cfg:
            d = unit_vec(nut_cfg["insert_dir"])
            esc = bbox_escape_distance(host_shape, nut_center, d, margin=25.0)
            legs = [d * esc]
        else:
            errors.append("MISSING_INSERT_DIR: Nut must specify `insert_dir` or `insert_path`")
            legs = []

        cur_off = App.Vector(0, 0, 0)
        sweep_blocked = None
        sweep_warns = []
        for idx, leg in enumerate(legs):
            # Auto-extend the final leg so it is guaranteed to exit the host BBox + 25 mm
            if idx == len(legs) - 1 and leg.Length > 1e-6:
                cur_pt = App.Vector(*nut_center) + cur_off
                need = bbox_escape_distance(host_shape, (cur_pt.x, cur_pt.y, cur_pt.z), leg, margin=25.0)
                if leg.Length < need:
                    leg = unit_vec(leg) * need
            hit = check_sweep_segment(nut_solid, context_shape, cur_off, leg, step_mm=2.0, tol_mm3=0.15)
            if hit is not None:
                if hit.get("warning_only"):
                    sweep_warns.append({"leg_index": idx, "step_dist_mm": hit["step_dist_mm"], "hit_vol_mm3": hit["hit_vol_mm3"]})
                else:
                    sweep_blocked = {"leg_index": idx, **hit}
                    break
            cur_off = cur_off + leg

        details["checks"]["nut_swept_insertion"] = "PASS" if sweep_blocked is None else sweep_blocked
        if sweep_warns:
            details.setdefault("warnings", []).extend(
                f"TIGHT_SWEEP_GRAZE_NUT: leg #{w['leg_index']} grazes host at d={w['step_dist_mm']} mm (hit={w['hit_vol_mm3']} mm3 <= 0.15 tol — widen entry slot!)"
                for w in sweep_warns
            )
        if sweep_blocked is not None:
            errors.append(
                f"SHIP_IN_A_BOTTLE_NUT: Nut blocked during insertion leg #{sweep_blocked['leg_index']} "
                f"at d={sweep_blocked['step_dist_mm']} mm (hit={sweep_blocked['hit_vol_mm3']} mm3)!"
            )

        # 3. Human Finger / Tweezer Entry Corridor outside pocket mouth
        mouth_pt = nut_cfg.get("mouth_point")
        corridor_dir = nut_cfg.get("corridor_dir", nut_cfg.get("insert_dir"))
        if mouth_pt is not None and corridor_dir is not None:
            c_dir = unit_vec(corridor_dir)
            c_dia = float(nut_cfg.get("access_dia_mm", 10.0))
            c_len = float(nut_cfg.get("access_len_mm", 25.0))
            # Start 0.5 mm outside mouth so exact flush mouth face does not false-trigger
            c_start = App.Vector(*mouth_pt) + c_dir * 0.5
            corridor = Part.makeCylinder(c_dia / 2.0, c_len, c_start, c_dir)
            c_hit = sum(
                corridor.common(sol).Volume
                for sol in (context_shape.Solids if len(context_shape.Solids) > 1 else [context_shape])
                if corridor.BoundBox.intersect(sol.BoundBox)
            )
            details["checks"]["finger_tool_corridor_hit_mm3"] = round(c_hit, 4)
            if c_hit > 0.15:
                errors.append(
                    f"BLOCKED_FINGER_TOOL_CORRIDOR: Ø{c_dia}x{c_len} mm corridor outside pocket mouth hits context by {c_hit:.2f} mm3 (wall/neighbor blocking entry)!"
                )

    # 4. Screw solid & Real Open-Air Driver Access Corridor (required unless screw_free_pin=true)
    screw_solid = None
    if screw_cfg is None and not joint.get("screw_free_pin", False):
        # Backward-compat warning vs strict check: if nut exists without screw, flag if require_screw is not false
        if joint.get("require_screw", True):
            errors.append(
                "MISSING_SCREW_SPEC: Joint must declare `screw` (head_pos, axis, shank_dia_mm, length_mm) "
                "so screwdriver/Allen key open-air corridor is audited (or set `screw_free_pin: true` for pins/rivets)."
            )
    if screw_cfg is not None:
        s_head = screw_cfg["head_pos"]
        s_axis = screw_cfg["axis"]
        s_dia = float(screw_cfg.get("shank_dia_mm", 3.0))
        s_len = float(screw_cfg.get("length_mm", 12.0))
        screw_solid = make_screw_shank_solid(s_head, s_axis, s_dia, s_len)

        if hw_shape is not None and not screw_cfg.get("skip_hw_presence", False):
            sw_overlap = 0.0
            sbb = screw_solid.BoundBox
            for sol in hw_shape.Solids:
                if sbb.intersect(sol.BoundBox):
                    sw_overlap += screw_solid.common(sol).Volume
            min_sw_vol = float(screw_cfg.get("min_hw_vol_mm3", min(15.0, max(3.0, 0.40 * screw_solid.Volume))))
            details["checks"]["screw_present_in_hw_mm3"] = round(sw_overlap, 2)
            if sw_overlap < min_sw_vol:
                errors.append(
                    f"MISSING_SCREW_IN_ASSEMBLY_STEP: Expected modeled screw at {s_head}, found only {sw_overlap:.2f} mm3 (< {min_sw_vol:.1f} mm3) in assembly hardware STEP!"
                )

        if screw_cfg.get("check_driver_corridor", True):
            drv_dir = unit_vec(s_axis) * (-1.0)
            drv_dia = float(screw_cfg.get("driver_dia_mm", 6.0))
            min_drv_len = float(screw_cfg.get("driver_len_mm", 80.0))
            # Auto-extend corridor to real open air (+25 mm beyond context BBox) so a driver never stops inside a blind cavity!
            auto_escape = bbox_escape_distance(context_shape, s_head, drv_dir, margin=25.0)
            drv_len = max(min_drv_len, auto_escape) if screw_cfg.get("extend_driver_to_open_air", True) else min_drv_len
            drv_cyl = Part.makeCylinder(drv_dia / 2.0, drv_len, App.Vector(*s_head) + drv_dir * 0.5, drv_dir)
            drv_hit = sum(
                drv_cyl.common(sol).Volume
                for sol in (context_shape.Solids if len(context_shape.Solids) > 1 else [context_shape])
                if drv_cyl.BoundBox.intersect(sol.BoundBox)
            )
            details["checks"]["driver_corridor_len_mm"] = round(drv_len, 1)
            details["checks"]["driver_corridor_hit_mm3"] = round(drv_hit, 4)
            if drv_hit > 0.15:
                errors.append(
                    f"BLOCKED_SCREWDRIVER_ACCESS: Ø{drv_dia}x{drv_len:.1f} mm open-air driver corridor "
                    f"hits context by {drv_hit:.2f} mm3 (screw buried/walled inside cavity)!"
                )

        # 4b. Screw <-> Nut Coaxiality & Full Thread / Nylstop Engagement Check (v1.5.0)
        if nut_cfg is not None:
            sa = unit_vec(s_axis)
            na = unit_vec(nut_cfg["screw_axis"])
            ang_deg = math.degrees(math.acos(max(-1.0, min(1.0, abs(sa.dot(na))))))
            p_head = App.Vector(*s_head)
            p_nut = App.Vector(*nut_cfg["center"])
            v_hn = p_nut - p_head
            axial_dist = v_hn.dot(sa)
            radial_err = (v_hn - sa * axial_dist).Length
            nut_h = float(nut_cfg.get("height_mm", 4.0))
            need_len = axial_dist + nut_h * 0.5
            engage_margin = s_len - need_len
            details["checks"]["screw_nut_angle_deg"] = round(ang_deg, 3)
            details["checks"]["screw_nut_radial_offset_mm"] = round(radial_err, 3)
            details["checks"]["screw_engage_past_nut_top_mm"] = round(engage_margin, 3)
            if ang_deg > float(joint.get("max_coax_angle_deg", 0.5)):
                errors.append(
                    f"SCREW_NUT_MISALIGNED_ANGLE: Screw axis tilted {ang_deg:.2f}° vs nut axis (> 0.50°) — impossible to thread!"
                )
            if radial_err > float(joint.get("max_coax_radial_mm", 0.15)):
                errors.append(
                    f"SCREW_NUT_OFF_AXIS: Screw misses nut center by {radial_err:.2f} mm (> 0.15 mm) — impossible to thread!"
                )
            min_margin = float(joint.get("min_thread_past_nut_top_mm", -0.20))
            if engage_margin < min_margin:
                errors.append(
                    f"SCREW_TOO_SHORT_FOR_NUT: Screw L={s_len:.1f} mm stops {-engage_margin:.2f} mm short of nut/Nylstop top ({need_len:.2f} mm needed)!"
                )

    # 5. 6-DOF Pull-Out / Load-Path Retention Test (Anti Open-End Slip-Off!)
    # Translates the locked hardware unit (nut + optional shear-engaged screw shank) along each declared
    # pull/separation vector (`pull_dirs`) and verifies a SOLID mechanical hard-stop in `retainer_compound`!
    pull_dirs = joint.get("pull_dirs", [])
    min_stop_vol = float(joint.get("min_stop_vol_mm3", 8.0))
    if not pull_dirs:
        errors.append("MISSING_PULL_DIRS: Every structural joint must declare at least 1 `pull_dirs` vector to verify 6-DOF retention!")
    else:
        locked_parts = []
        if nut_solid is not None:
            locked_parts.append(nut_solid)
        # Include screw shank ONLY if `screw_engages_retainer_shear` is true (e.g. M3x16 passing through Alu U rail web!)
        if screw_solid is not None and joint.get("screw_engages_retainer_shear", False):
            locked_parts.append(screw_solid)
        locked_unit = locked_parts[0] if len(locked_parts) == 1 else Part.makeCompound(locked_parts)

        pull_results = []
        for pd in pull_dirs:
            d = unit_vec(pd)
            stop_vols = {}
            for disp in (1.0, 2.0):
                moved = locked_unit.copy()
                moved.translate(d * disp)
                vol = moved.common(retainer_compound).Volume if moved.BoundBox.intersect(retainer_compound.BoundBox) else 0.0
                stop_vols[f"d{disp:.1f}mm"] = round(vol, 3)
            max_stop = max(stop_vols.values())
            passed_pull = max_stop >= min_stop_vol
            pull_results.append({"pull_dir": pd, **stop_vols, "pass": passed_pull})
            if not passed_pull:
                errors.append(
                    f"OPEN_END_PULLOUT_VETO: Pull along {pd} has only {max_stop:.2f} mm3 retention (< {min_stop_vol} mm3) — "
                    f"nut/joint slides straight out of open slot under load!"
                )
        details["checks"]["pullout_retention"] = pull_results

    details["verdict"] = "PASS" if not errors else "VETO"
    details["errors"] = errors
    return details


def audit_subassembly_sweep(sw, base_dir, shape_cache):
    """Verify a whole removable part/tray/servo sweeps cleanly into/out of all already-installed neighbors."""
    sid = sw["id"]
    errors = []

    def get_shape(rel_or_abs_list):
        paths = [p if os.path.isabs(p) else os.path.normpath(os.path.join(base_dir, p)) for p in rel_or_abs_list]
        return load_compound(paths, shape_cache)

    moving = get_shape(sw["moving_steps"])
    obstacles = get_shape(sw["already_installed_steps"])
    step_mm = float(sw.get("step_mm", 5.0))
    tol_mm3 = float(sw.get("tol_mm3", sw.get("max_interf_mm3", 0.15)))

    raw_path = sw.get("extract_path") or sw.get("insert_path")
    legs = [App.Vector(*w) for w in raw_path] if raw_path else []

    # Exact ROI-Box Pre-Clip of large obstacle solids ONCE for the entire seated + sweep envelope
    obs_sols = obstacles.Solids if len(obstacles.Solids) > 1 else [obstacles]
    mov_sols = moving.Solids if len(moving.Solids) > 1 else [moving]
    mbb = moving.BoundBox
    cur_p = App.Vector(0, 0, 0)
    xs, ys, zs = [0.0], [0.0], [0.0]
    for leg in legs:
        cur_p = cur_p + leg
        xs.append(cur_p.x)
        ys.append(cur_p.y)
        zs.append(cur_p.z)
    env_bb = type(mbb)(
        mbb.XMin + min(xs), mbb.YMin + min(ys), mbb.ZMin + min(zs),
        mbb.XMax + max(xs), mbb.YMax + max(ys), mbb.ZMax + max(zs),
    )
    obs_sols = _clip_obstacles_for_envelope(obs_sols, env_bb)

    # Seated check (d = 0)
    seated = 0.0
    for ms in mov_sols:
        mbb_s = ms.BoundBox
        for os_ in obs_sols:
            if mbb_s.intersect(os_.BoundBox):
                seated += ms.common(os_).Volume
    if seated > tol_mm3:
        errors.append(f"SUBASSEMBLY_SEATED_COLLISION: {seated:.3f} mm3 overlap at d=0")

    if not raw_path:
        errors.append("MISSING_SWEEP_PATH: subassembly_sweep must declare `extract_path` or `insert_path`")
        return {"id": sid, "verdict": "VETO", "seated_hit_mm3": round(seated, 4), "sweep": "MISSING_PATH", "errors": errors}
    cur_off = App.Vector(0, 0, 0)
    blocked = None
    sw_warns = []
    for idx, leg in enumerate(legs):
        hit = check_sweep_segment(moving, obstacles, cur_off, leg, step_mm=step_mm, tol_mm3=tol_mm3, preclipped_obs=obs_sols)
        if hit is not None:
            if hit.get("warning_only"):
                sw_warns.append(f"TIGHT_SUBASSEMBLY_GRAZE: leg #{idx} grazes at d={hit['step_dist_mm']} mm (hit={hit['hit_vol_mm3']} mm3 <= {tol_mm3})")
            else:
                blocked = {"leg_index": idx, **hit}
                break
        cur_off = cur_off + leg
    if blocked is not None:
        errors.append(
            f"SUBASSEMBLY_SWEEP_BLOCKED: Extraction/insertion leg #{blocked['leg_index']} blocked at "
            f"d={blocked['step_dist_mm']} mm (hit={blocked['hit_vol_mm3']} mm3)!"
        )
    out_sw = {"id": sid, "verdict": "PASS" if not errors else "VETO", "seated_hit_mm3": round(seated, 4), "sweep": "PASS" if blocked is None else blocked, "errors": errors}
    if sw_warns:
        out_sw["warnings"] = sw_warns
    return out_sw


def audit_mechanism_chain(chain, base_dir, shape_cache):
    """Verify pairwise non-overlapping B-Rep clearances BETWEEN links of a real COTS mechanism chain
    (e.g. Horn x BallLink_Body, Horn x Pushrod, Guignol x BallLink_Body — NEVER test only a fused blob!)."""
    cid = chain["id"]
    errors = []

    def get_shape(rel_or_abs_list):
        paths = [p if os.path.isabs(p) else os.path.normpath(os.path.join(base_dir, p)) for p in rel_or_abs_list]
        return load_compound(paths, shape_cache)

    tol_mm3 = float(chain.get("tol_mm3", 0.10))
    pair_reports = []
    for pair in chain.get("check_pairs", []):
        a_name, a_steps = pair["a_name"], pair["a_steps"]
        b_name, b_steps = pair["b_name"], pair["b_steps"]
        sa = get_shape(a_steps)
        sb = get_shape(b_steps)
        sols_a = sa.Solids if len(sa.Solids) > 1 else [sa]
        sols_b = sb.Solids if len(sb.Solids) > 1 else [sb]
        vol = 0.0
        for xa in sols_a:
            abb = xa.BoundBox
            for xb in sols_b:
                if abb.intersect(xb.BoundBox):
                    vol += xa.common(xb).Volume
        ok = vol <= tol_mm3
        pair_reports.append({"pair": f"{a_name} x {b_name}", "hit_mm3": round(vol, 4), "pass": ok})
        if not ok:
            errors.append(
                f"MECHANISM_INTERNAL_CLIPPING: {a_name} x {b_name} overlap by {vol:.3f} mm3 (> {tol_mm3} mm3) — fake/clipping linkage!"
            )

    return {"id": cid, "verdict": "PASS" if not errors else "VETO", "pairs": pair_reports, "errors": errors}


def audit_assembly_all_pairs(asm, base_dir, shape_cache):
    """Universal exhaustive N*(N-1)/2 anti-collision check on ANY static or moving-pose assembly STEP
    (or list of component STEPs). Zero blind spots: checks EVERY distinct solid pair (i < j)!
    Optional `allow_thread_pairs` lets declared screw-nut nominal thread engagements pass while
    blocking ANY real structural or mechanism clipping (> tol_mm3)."""
    aid = asm["id"]
    errors = []
    warnings = []
    tol_mm3 = float(asm.get("tol_mm3", 0.05))
    known_asm_keys = {
        "id", "tol_mm3", "step", "components", "check_self_pairs",
        "allow_thread_pairs", "allow_contact_pairs", "exclude_pairs", "ignore_pairs",
        "pair_shard_index", "pair_shard_count", "notes", "description",
    }
    unknown_keys = sorted(k for k in asm.keys() if k not in known_asm_keys)
    if unknown_keys:
        warnings.append(f"UNKNOWN_MANIFEST_KEYS: {', '.join(unknown_keys)} (clé ignorée — vérifiez le schéma !)")

    allow_thread_names = []
    for key in ("allow_thread_pairs", "allow_contact_pairs", "exclude_pairs", "ignore_pairs"):
        for p in asm.get(key, []) or []:
            if isinstance(p, (list, tuple)) and len(p) == 2:
                allow_thread_names.append((str(p[0]), str(p[1])))

    def is_allowed_thread(na, nb):
        la, lb = na.lower(), nb.lower()
        for pa, pb in allow_thread_names:
            if (pa.lower() in la and pb.lower() in lb) or (pa.lower() in lb and pb.lower() in la):
                return True
        return False

    # Load labeled solids: either from `components` ([{name, step}]) or a single multi-solid `step`
    labeled_solids = []
    if "components" in asm:
        for comp in asm["components"]:
            sp = comp["step"] if os.path.isabs(comp["step"]) else os.path.normpath(os.path.join(base_dir, comp["step"]))
            sh = load_step_cached(sp, shape_cache)
            sols = sh.Solids if sh.Solids else [sh]
            for idx, sol in enumerate(sols):
                nm = comp["name"] if len(sols) == 1 else f"{comp['name']}[{idx}]"
                labeled_solids.append((nm, comp["name"], sol, sol.BoundBox))
    else:
        sp = asm["step"] if os.path.isabs(asm["step"]) else os.path.normpath(os.path.join(base_dir, asm["step"]))
        sh = load_step_cached(sp, shape_cache)
        for idx, sol in enumerate(sh.Solids):
            nm = f"Solid_{idx}"
            labeled_solids.append((nm, nm, sol, sol.BoundBox))

    n = len(labeled_solids)
    checked_pairs = 0
    hits = []
    skipped_threads = 0
    skipped_pair_labels = set()
    skip_same_comp = ("components" in asm) and not bool(asm.get("check_self_pairs", False))
    shard_idx = int(asm.get("pair_shard_index", 0) or 0)
    shard_cnt = max(1, int(asm.get("pair_shard_count", 1) or 1))
    pair_seq = 0
    for i in range(n):
        na, ga, sa, bba = labeled_solids[i]
        for j in range(i + 1, n):
            nb, gb, sb, bbb = labeled_solids[j]
            if skip_same_comp and ga == gb:
                continue
            if not bba.intersect(bbb):
                continue
            if is_allowed_thread(ga, gb) or is_allowed_thread(na, nb):
                skipped_threads += 1
                skipped_pair_labels.add(tuple(sorted((ga, gb))))
                continue
            if shard_cnt > 1:
                cur_seq = pair_seq
                pair_seq += 1
                if (cur_seq % shard_cnt) != shard_idx:
                    continue
            checked_pairs += 1
            vol = sa.common(sb).Volume
            if vol > tol_mm3:
                hits.append({"a": na, "b": nb, "hit_mm3": round(vol, 4)})
                errors.append(f"ASSEMBLY_COLLISION: {na} x {nb} = {vol:.3f} mm3 (> {tol_mm3} mm3)")

    if skipped_pair_labels and shard_idx == 0:
        lbls = ", ".join(f"{a} <-> {b}" for a, b in sorted(skipped_pair_labels)[:8])
        warnings.append(f"ALLOWED_CONTACT_OR_THREAD_PAIRS_SKIPPED ({skipped_threads} pairs): {lbls}")

    return {
        "id": aid,
        "verdict": "PASS" if not errors else "VETO",
        "solids": n,
        "bbox_overlapping_pairs_checked": checked_pairs,
        "allowed_thread_pairs_skipped": skipped_threads,
        "warnings": warnings,
        "hits": hits[:20],
        "errors": errors[:20],
    }


def audit_harness_connector_sweep(hc, base_dir, shape_cache):
    """
    Executable Harness & 'Connector-First' Bulkhead Pass-Through Auditor (v1.5.4):
      1. Verifies optional 3D `cable_steps` collide by 0.000 mm3 against `host_steps`
         (immediately catches dead-end cables stabbing straight into solid bulkhead walls!).
      2. Sweeps every declared rigid connector prism (`size_mm: [lx, wy, hz]`) along its
         3D `waypoints` polyline through `host_steps` at `step_mm` (default 2.0 mm),
         proving mathematically that XT60/XT30/JR/ESC plugs thread through every pass-through!
    """
    hid = hc["id"]
    errors = []
    warnings = []
    tol_mm3 = float(hc.get("tol_mm3", 0.15))
    step_mm = float(hc.get("step_mm", 2.0))

    def resolve_list(lst):
        return [p if os.path.isabs(p) else os.path.normpath(os.path.join(base_dir, p)) for p in (lst or [])]

    host_shape = load_compound(resolve_list(hc.get("host_steps", [])), shape_cache)
    host_solids = host_shape.Solids if len(host_shape.Solids) > 1 else [host_shape]

    # 1. Static clearance check: 3D cables must NOT stab into solid bulkheads/hosts!
    cable_hits = []
    for c_rel in (hc.get("cable_steps") or []):
        cp = c_rel if os.path.isabs(c_rel) else os.path.normpath(os.path.join(base_dir, c_rel))
        csh = load_step_cached(cp, shape_cache)
        for c_idx, csol in enumerate(csh.Solids if csh.Solids else [csh]):
            cbb = csol.BoundBox
            for h_idx, hsol in enumerate(host_solids):
                if cbb.intersect(hsol.BoundBox):
                    vol = csol.common(hsol).Volume
                    if vol > tol_mm3:
                        cable_hits.append({"cable": f"{os.path.basename(cp)}[{c_idx}]", "host_idx": h_idx, "hit_mm3": round(vol, 4)})
                        errors.append(
                            f"CABLE_STABS_BULKHEAD: {os.path.basename(cp)}[{c_idx}] collides with host[{h_idx}] by {vol:.3f} mm3 (> {tol_mm3} mm3)!"
                        )

    # 2. Swept 'Connector-First' pass-through check along 3D polyline waypoints
    conn_results = []
    for conn in (hc.get("connectors") or []):
        cname = str(conn.get("name", "Connector"))
        sx, sy, sz = [float(x) for x in conn["size_mm"]]
        wps = [App.Vector(float(p[0]), float(p[1]), float(p[2])) for p in conn["waypoints"]]
        if len(wps) < 2:
            errors.append(f"CONNECTOR_INVALID_PATH: {cname} needs >= 2 waypoints")
            continue
        # Center the connector box at wps[0]
        p0 = wps[0]
        conn_solid = Part.makeBox(sx, sy, sz, App.Vector(p0.x - sx / 2.0, p0.y - sy / 2.0, p0.z - sz / 2.0))
        # Check initial pose + sweep every leg
        init_vol = sum(conn_solid.common(h).Volume for h in host_solids if conn_solid.BoundBox.intersect(h.BoundBox))
        blocked = None
        if init_vol > tol_mm3:
            blocked = {"leg_index": -1, "step_dist_mm": 0.0, "hit_vol_mm3": round(init_vol, 4)}
        else:
            cur_off = App.Vector(0, 0, 0)
            for leg_i in range(len(wps) - 1):
                delta = wps[leg_i + 1] - wps[leg_i]
                hit = check_sweep_segment(conn_solid, host_shape, cur_off, delta, step_mm=step_mm, tol_mm3=tol_mm3)
                if hit is not None:
                    if hit.get("warning_only"):
                        warnings.append(
                            f"TIGHT_CONNECTOR_PASSAGE: {cname} leg #{leg_i} grazes bulkhead at d={hit['step_dist_mm']} mm (hit={hit['hit_vol_mm3']} mm3)"
                        )
                    else:
                        blocked = {"leg_index": leg_i, **hit}
                        break
                cur_off = cur_off + delta
        conn_results.append({"name": cname, "size_mm": [sx, sy, sz], "verdict": "PASS" if blocked is None else "VETO", "blocked": blocked})
        if blocked is not None:
            errors.append(
                f"CONNECTOR_CANNOT_PASS_BULKHEAD: {cname} ({sx}x{sy}x{sz} mm) blocked on leg #{blocked['leg_index']} "
                f"at d={blocked['step_dist_mm']} mm (hit={blocked['hit_vol_mm3']} mm3)!"
            )

    return {
        "id": hid,
        "verdict": "PASS" if not errors else "VETO",
        "cable_hits": cable_hits[:20],
        "connectors": conn_results,
        "warnings": warnings,
        "errors": errors[:20],
    }


def _resolve_spec_step_path(raw_path, cfg_dir):
    if os.path.isabs(raw_path):
        return os.path.normpath(raw_path)
    cand1 = os.path.normpath(os.path.join(cfg_dir, raw_path))
    if os.path.exists(cand1):
        return cand1
    if os.path.basename(cfg_dir) == "specs":
        cand2 = os.path.normpath(os.path.join(os.path.dirname(cfg_dir), raw_path))
        if os.path.exists(cand2):
            return cand2
    return cand1


def _load_spec_items(cfg_path):
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("checks", "items", "extraction_paths", "fasteners", "captive_nuts", "nuts", "functional_checks", "functional_contracts", "clamps", "bushings"):
            if isinstance(data.get(key), list):
                return data[key]
    raise ValueError(f"Invalid spec JSON format in {cfg_path}: expected list or dict with 'checks' list")


def _auto_find_specs_file(base_dir, filename):
    cur = os.path.abspath(base_dir)
    for cand_root in (cur, os.path.dirname(cur)):
        fp = os.path.join(cand_root, "specs", filename)
        if os.path.isfile(fp):
            return fp
    return None


def _max_projection_along_axis(shape, axis_unit, u_samples=8, v_samples=4):
    """Exact max scalar projection of a shape onto `axis_unit` using vertices + face UV samples."""
    pts = []
    for vtx in shape.Vertexes:
        pts.append(vtx.Point)
    for face in shape.Faces:
        try:
            u0, u1, v0, v1 = face.ParameterRange
        except Exception:
            continue
        if not all(math.isfinite(x) for x in (u0, u1, v0, v1)):
            continue
        for iu in range(u_samples + 1):
            u = u0 + (u1 - u0) * (iu / float(u_samples))
            for iv in range(v_samples + 1):
                v = v0 + (v1 - v0) * (iv / float(v_samples))
                try:
                    pts.append(face.valueAt(u, v))
                except Exception:
                    continue
    if pts:
        return max(p.dot(axis_unit) for p in pts)
    bb = shape.BoundBox
    corners = [
        App.Vector(x, y, z)
        for x in (bb.XMin, bb.XMax)
        for y in (bb.YMin, bb.YMax)
        for z in (bb.ZMin, bb.ZMax)
    ]
    return max(c.dot(axis_unit) for c in corners)


def audit_extraction_paths(extraction_cfg_path, shape_cache=None):
    """
    Deterministic straight-line extraction path clash auditor (v1.6.0).
    Translates each `part_step` along `axis` from t = 0 to `distance_mm` by `step_mm`
    and computes OCCT `common.Volume` against `housing_step`.
    Emits VETO `EXTRACTION_PATH_BLOCKED` whenever any position exceeds `max_clash_mm3`.
    """
    cfg_abs = os.path.abspath(extraction_cfg_path)
    cfg_dir = os.path.dirname(cfg_abs)
    if shape_cache is None:
        shape_cache = {}
    items = _load_spec_items(cfg_abs)
    accel_cache = _new_solid_accel_cache()
    results = []
    veto_count = 0

    for idx, item in enumerate(items):
        name = str(item.get("name") or f"extraction_{idx}")
        errors = []
        max_hit = 0.0
        blocked_t = None
        steps_checked = 0
        try:
            part_path = _resolve_spec_step_path(item["part_step"], cfg_dir)
            housing_path = _resolve_spec_step_path(item["housing_step"], cfg_dir)
            axis_u = unit_vec(item["axis"])
            distance_mm = float(item["distance_mm"])
            step_mm = max(0.25, float(item.get("step_mm", 2.0)))
            max_clash_mm3 = float(item.get("max_clash_mm3", 0.05))
            if distance_mm < 0:
                raise ValueError(f"distance_mm must be >= 0, got {distance_mm}")

            part_sh = load_step_cached(part_path, shape_cache)
            housing_sh = load_step_cached(housing_path, shape_cache)
            part_sols = part_sh.Solids if len(part_sh.Solids) > 1 else [part_sh]
            house_sols = housing_sh.Solids if len(housing_sh.Solids) > 1 else [housing_sh]

            # Build sweep envelope to pre-clip large housing solids once
            mbb = part_sh.BoundBox
            end_off = axis_u * distance_mm
            env_bb = type(mbb)(
                mbb.XMin + min(0.0, end_off.x), mbb.YMin + min(0.0, end_off.y), mbb.ZMin + min(0.0, end_off.z),
                mbb.XMax + max(0.0, end_off.x), mbb.YMax + max(0.0, end_off.y), mbb.ZMax + max(0.0, end_off.z),
            )
            clipped_house = _clip_obstacles_for_envelope(house_sols, env_bb)

            ts = []
            t = 0.0
            while t < distance_mm - 1e-6:
                ts.append(round(t, 4))
                t += step_mm
            ts.append(round(distance_mm, 4))

            for t_mm in ts:
                steps_checked += 1
                off = axis_u * t_mm
                vol = 0.0
                for psol in part_sols:
                    moved = psol.copy()
                    moved.translate(off)
                    mbb_s = moved.BoundBox
                    for hsol in clipped_house:
                        if mbb_s.intersect(hsol.BoundBox):
                            vol += moved.common(hsol).Volume
                if vol > max_hit:
                    max_hit = vol
                if vol > max_clash_mm3:
                    blocked_t = t_mm
                    errors.append(
                        f"EXTRACTION_PATH_BLOCKED: {name} collides with housing at t={t_mm:.2f} mm "
                        f"by {vol:.4f} mm3 (> {max_clash_mm3} mm3)"
                    )
                    break
        except FileNotFoundError as exc:
            errors.append(f"MISSING_STEP_FILE: {exc}")
        except (KeyError, ValueError) as exc:
            errors.append(f"INVALID_EXTRACTION_SPEC: {exc}")

        verdict = "PASS" if not errors else "VETO"
        if verdict != "PASS":
            veto_count += 1
        results.append({
            "name": name,
            "verdict": verdict,
            "steps_checked": steps_checked,
            "blocked_at_t_mm": blocked_t,
            "max_clash_mm3": round(max_hit, 4),
            "errors": errors,
        })

    return {
        "spec_file": cfg_abs,
        "verdict": "PASS" if veto_count == 0 else "VETO",
        "total": len(results),
        "passed": len(results) - veto_count,
        "vetos": veto_count,
        "results": results,
    }


def audit_fastener_protrusion(fasteners_cfg_path, shape_cache=None):
    """
    Deterministic fastener outer-skin protrusion auditor (v1.6.0).
    Projects both `bolt_step` and the local region of `skin_step` (probe cylinder
    radius `probe_radius_mm`, default 8.0 mm centered on bolt axis/CoM) onto
    `outward_axis`. Emits VETO `FASTENER_OUTSIDE_PROTRUSION` if any bolt head or
    threaded shank exceeds `max_protrusion_mm` beyond the outer skin.
    """
    cfg_abs = os.path.abspath(fasteners_cfg_path)
    cfg_dir = os.path.dirname(cfg_abs)
    if shape_cache is None:
        shape_cache = {}
    items = _load_spec_items(cfg_abs)
    accel_cache = _new_solid_accel_cache()
    results = []
    veto_count = 0

    for idx, item in enumerate(items):
        name = str(item.get("name") or f"fastener_{idx}")
        errors = []
        protrusion_mm = None
        bolt_max_proj = None
        skin_max_proj = None
        expected_head_side = str(item.get("expected_head_side") or "outer")
        try:
            bolt_path = _resolve_spec_step_path(item["bolt_step"], cfg_dir)
            skin_path = _resolve_spec_step_path(item["skin_step"], cfg_dir)
            n_out = unit_vec(item["outward_axis"])
            max_prot = float(item.get("max_protrusion_mm", 0.15))
            probe_r = float(item.get("probe_radius_mm", 8.0))

            bolt_sh = load_step_cached(bolt_path, shape_cache)
            skin_sh = load_step_cached(skin_path, shape_cache)
            skin_sols = skin_sh.Solids if len(skin_sh.Solids) > 1 else [skin_sh]

            bc = bolt_sh.BoundBox.Center
            # Span full skin + bolt range along n_out so the probe cylinder always slices the local skin wall
            sbb = skin_sh.BoundBox
            bbb = bolt_sh.BoundBox
            all_corners = [
                App.Vector(x, y, z)
                for bb in (sbb, bbb)
                for x in (bb.XMin, bb.XMax)
                for y in (bb.YMin, bb.YMax)
                for z in (bb.ZMin, bb.ZMax)
            ]
            proj_vals = [c.dot(n_out) for c in all_corners]
            p_min = min(proj_vals) - 2.0
            p_max = max(proj_vals) + 2.0
            bc_proj = bc.dot(n_out)
            probe_origin = bc + n_out * (p_min - bc_proj)
            probe_h = max(1.0, p_max - p_min)
            probe_cyl = Part.makeCylinder(probe_r, probe_h, probe_origin, n_out)

            local_skin_parts = []
            for hsol in skin_sols:
                if probe_cyl.BoundBox.intersect(hsol.BoundBox):
                    patch = probe_cyl.common(hsol)
                    if not patch.isNull() and patch.Volume > 1e-6:
                        local_skin_parts.append(patch)

            if not local_skin_parts:
                errors.append(
                    f"FASTENER_SKIN_NOT_FOUND: No local skin intersection within R={probe_r:.1f} mm around {name}"
                )
            else:
                local_skin = local_skin_parts[0] if len(local_skin_parts) == 1 else Part.makeCompound(local_skin_parts)
                skin_max_proj = _max_projection_along_axis(local_skin, n_out)
                bolt_max_proj = _max_projection_along_axis(bolt_sh, n_out)
                protrusion_mm = bolt_max_proj - skin_max_proj
                if protrusion_mm > max_prot + 1e-6:
                    errors.append(
                        f"FASTENER_OUTSIDE_PROTRUSION: {name} ({expected_head_side}) protrudes "
                        f"+{protrusion_mm:.3f} mm beyond outer skin (> {max_prot:.3f} mm)"
                    )
        except FileNotFoundError as exc:
            errors.append(f"MISSING_STEP_FILE: {exc}")
        except (KeyError, ValueError) as exc:
            errors.append(f"INVALID_FASTENER_SPEC: {exc}")

        verdict = "PASS" if not errors else "VETO"
        if verdict != "PASS":
            veto_count += 1
        results.append({
            "name": name,
            "verdict": verdict,
            "expected_head_side": expected_head_side,
            "bolt_outer_proj_mm": round(bolt_max_proj, 4) if bolt_max_proj is not None else None,
            "skin_outer_proj_mm": round(skin_max_proj, 4) if skin_max_proj is not None else None,
            "protrusion_mm": round(protrusion_mm, 4) if protrusion_mm is not None else None,
            "errors": errors,
        })

    return {
        "spec_file": cfg_abs,
        "verdict": "PASS" if veto_count == 0 else "VETO",
        "total": len(results),
        "passed": len(results) - veto_count,
        "vetos": veto_count,
        "results": results,
    }


def _raw_occt_shape(sh):
    """Extract raw OCP TopoDS_Shape from an occt_backend Shape wrapper or return as-is."""
    return getattr(sh, "_shape", sh)


def _ensure_wrapped_shape(sh):
    """Wrap raw OCP TopoDS_Shape in occt_backend.Shape when available."""
    if hasattr(sh, "BoundBox") and hasattr(sh, "common"):
        return sh
    try:
        from occt_backend import _Shape as _BS
        return _BS(sh)
    except Exception:
        try:
            from occt_backend import Shape as _BS
            return _BS(sh)
        except Exception:
            return sh


def _new_solid_accel_cache():
    """Create a per-audit cache holding 1 BRepClass3d_SolidClassifier and 1 IntCurvesFace_ShapeIntersector per solid."""
    return {"clf": {}, "inter": {}, "refs": {}}


def _get_cached_solid_classifier(sol_raw, accel_cache=None):
    """Build BRepClass3d_SolidClassifier(sol_raw) once per solid and reuse via Perform(pt, tol)."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier

    if accel_cache is None:
        return BRepClass3d_SolidClassifier(sol_raw)
    clf_map = accel_cache["clf"]
    key = id(sol_raw)
    clf = clf_map.get(key)
    if clf is None:
        clf = BRepClass3d_SolidClassifier(sol_raw)
        clf_map[key] = clf
        accel_cache["refs"][key] = sol_raw
    return clf


def _get_cached_solid_intersector(sol_raw, tol=1e-4, accel_cache=None):
    """Build IntCurvesFace_ShapeIntersector once per solid (cached by id(solid) -> intersector)."""
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

    if accel_cache is not None and abs(float(tol) - 1e-4) < 1e-12:
        inter_map = accel_cache["inter"]
        key = id(sol_raw)
        inter = inter_map.get(key)
        if inter is None:
            inter = IntCurvesFace_ShapeIntersector()
            inter.Load(sol_raw, tol)
            inter_map[key] = inter
            accel_cache["refs"][key] = sol_raw
        return inter
    inter = IntCurvesFace_ShapeIntersector()
    inter.Load(sol_raw, tol)
    return inter


def _ray_hits_bbox(ox, oy, oz, dx, dy, dz, t_min, t_max, bb, pad=0.05):
    """Fast slab-method ray-segment vs AABB intersection test."""
    lo, hi = float(t_min), float(t_max)
    for o, d, bmin, bmax in (
        (ox, dx, bb.XMin - pad, bb.XMax + pad),
        (oy, dy, bb.YMin - pad, bb.YMax + pad),
        (oz, dz, bb.ZMin - pad, bb.ZMax + pad),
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


def _point_in_single_solid(gp_pt, sol_raw, tol=1e-4, accel_cache=None):
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON

    clf = _get_cached_solid_classifier(sol_raw, accel_cache)
    clf.Perform(gp_pt, tol)
    st = clf.State()
    return st == TopAbs_IN or st == TopAbs_ON


def _point_in_solids(pt_vec, host_solids, tol=1e-4, accel_cache=None):
    """Classify a 3D point against OCCT host solids via cached BRepClass3d_SolidClassifier (1x/solid)."""
    from OCP.gp import gp_Pnt

    px, py, pz = float(pt_vec.x), float(pt_vec.y), float(pt_vec.z)
    gp_pt = gp_Pnt(px, py, pz)
    pad = max(tol, 0.02)
    for _sol_w, sol_raw, bb in host_solids:
        if (
            px < bb.XMin - pad or px > bb.XMax + pad
            or py < bb.YMin - pad or py > bb.YMax + pad
            or pz < bb.ZMin - pad or pz > bb.ZMax + pad
        ):
            continue
        if _point_in_single_solid(gp_pt, sol_raw, tol=tol, accel_cache=accel_cache):
            return True
    return False


def _merge_intervals(intervals, merge_tol=1e-3):
    if not intervals:
        return []
    ivs = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged = [[ivs[0][0], ivs[0][1]]]
    for a, b in ivs[1:]:
        if a <= merged[-1][1] + merge_tol:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _ray_solid_intervals(origin_v, dir_u, t_min, t_max, solids_recs, tol=1e-4, accel_cache=None, merge_tol=1e-3):
    """
    Cast segment ray origin_v + t * dir_u for t in [t_min, t_max] across solids_recs using
    cached IntCurvesFace_ShapeIntersector (1x/solid). Falls back to cached BRepClass3d_SolidClassifier
    (1x/solid) only for empty/tangent/ambiguous rays. Returns merged solid intervals [(a, b), ...].
    """
    from OCP.IntCurveSurface import IntCurveSurface_In, IntCurveSurface_Out
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    if t_max < t_min:
        return []
    ox, oy, oz = float(origin_v.x), float(origin_v.y), float(origin_v.z)
    dx, dy, dz = float(dir_u.x), float(dir_u.y), float(dir_u.z)
    gp_lin = gp_Lin(gp_Pnt(ox, oy, oz), gp_Dir(dx, dy, dz))
    pad = max(tol, 0.05)
    all_ivs = []

    for _sol_w, sol_raw, bb in solids_recs:
        if not _ray_hits_bbox(ox, oy, oz, dx, dy, dz, t_min, t_max, bb, pad=pad):
            continue
        raw_hits = []
        inter_ok = False
        try:
            inter = _get_cached_solid_intersector(sol_raw, tol=tol, accel_cache=accel_cache)
            inter.Perform(gp_lin, float(t_min), float(t_max))
            if inter.IsDone():
                inter_ok = True
                for i in range(1, inter.NbPnt() + 1):
                    w = float(inter.WParameter(i))
                    if w < t_min - tol or w > t_max + tol:
                        continue
                    w_clamped = max(float(t_min), min(float(t_max), w))
                    tr = inter.Transition(i)
                    if tr == IntCurveSurface_In:
                        tag = "IN"
                    elif tr == IntCurveSurface_Out:
                        tag = "OUT"
                    else:
                        tag = "AMB"
                    st = inter.State(i)
                    on_ok = (st == TopAbs_IN or st == TopAbs_ON)
                    raw_hits.append((w_clamped, tag, on_ok))
        except Exception:
            inter_ok = False

        if not inter_ok:
            # Rare fallback: sample along segment with cached classifier (never recreated)
            step = max(0.25, (t_max - t_min) / 32.0)
            t_cur = float(t_min)
            in_run = None
            prev_t = t_cur
            while t_cur <= t_max + 1e-6:
                tt = min(float(t_max), t_cur)
                pt = gp_Pnt(ox + dx * tt, oy + dy * tt, oz + dz * tt)
                inside = _point_in_single_solid(pt, sol_raw, tol=tol, accel_cache=accel_cache)
                if inside and in_run is None:
                    in_run = tt
                elif not inside and in_run is not None:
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
            t_mid = 0.5 * (t_min + t_max)
            p_mid = gp_Pnt(ox + dx * t_mid, oy + dy * t_mid, oz + dz * t_mid)
            if _point_in_single_solid(p_mid, sol_raw, tol=tol, accel_cache=accel_cache):
                all_ivs.append((float(t_min), float(t_max)))
            continue

        raw_hits.sort(key=lambda h: h[0])
        # Merge duplicate seam-edge hits within merge_tol
        merged_hits = []
        for w, tag, on_ok in raw_hits:
            if merged_hits and abs(w - merged_hits[-1][0]) <= merge_tol:
                pw, ptag, pon = merged_hits[-1]
                new_tag = ptag if ptag == tag else "AMB"
                merged_hits[-1] = (0.5 * (pw + w), new_tag, pon or on_ok)
            else:
                merged_hits.append((w, tag, on_ok))

        # Fast path: clean alternating IN / OUT transitions
        ambiguous = any(tag == "AMB" for _, tag, _ in merged_hits)
        if not ambiguous:
            for k in range(1, len(merged_hits)):
                if merged_hits[k][1] == merged_hits[k - 1][1]:
                    ambiguous = True
                    break

        if not ambiguous:
            idx = 0
            open_t = None
            if merged_hits[0][1] == "OUT":
                if merged_hits[0][0] <= t_min + tol:
                    all_ivs.append((float(t_min), float(t_min)))
                else:
                    all_ivs.append((float(t_min), merged_hits[0][0]))
                idx = 1
            while idx < len(merged_hits):
                w, tag, _on_ok = merged_hits[idx]
                if tag == "IN":
                    open_t = w
                elif tag == "OUT" and open_t is not None:
                    all_ivs.append((open_t, w))
                    open_t = None
                idx += 1
            if open_t is not None:
                all_ivs.append((open_t, float(t_max)))
        else:
            # Ambiguous seam/tangent fallback using cached classifier once per sub-interval midpoint
            bps = [float(t_min)] + [h[0] for h in merged_hits] + [float(t_max)]
            uniq_bps = [bps[0]]
            for b in bps[1:]:
                if b > uniq_bps[-1] + 1e-6:
                    uniq_bps.append(b)
            for j in range(len(uniq_bps) - 1):
                a, b = uniq_bps[j], uniq_bps[j + 1]
                tm = 0.5 * (a + b)
                pm = gp_Pnt(ox + dx * tm, oy + dy * tm, oz + dz * tm)
                if _point_in_single_solid(pm, sol_raw, tol=tol, accel_cache=accel_cache):
                    all_ivs.append((a, b))
            for w, _tag, on_ok in merged_hits:
                if on_ok:
                    all_ivs.append((w, w))

    return _merge_intervals(all_ivs, merge_tol=merge_tol)


def _prepare_host_solid_records(host_shape):
    """Return list of (wrapped_solid, raw_occt_solid, bound_box) for fast point classification & clash."""
    sh_w = _ensure_wrapped_shape(host_shape)
    sols = sh_w.Solids if len(sh_w.Solids) > 1 else [sh_w]
    recs = []
    for sol in sols:
        recs.append((sol, _raw_occt_shape(sol), sol.BoundBox))
    return sh_w, recs


def _resolve_host_shape_for_nut(item, idx, host_shapes, cfg_dir, shape_cache):
    """Resolve host shape(s) from caller-provided `host_shapes` mapping/list/shape or `host_step`."""
    if host_shapes is not None:
        if isinstance(host_shapes, dict):
            for key in (item.get("host_id"), item.get("host_step"), item.get("id")):
                if key is not None and key in host_shapes:
                    return host_shapes[key]
            if len(host_shapes) == 1:
                return next(iter(host_shapes.values()))
        elif isinstance(host_shapes, (list, tuple)):
            if len(host_shapes) == 1:
                return host_shapes[0]
            if idx < len(host_shapes):
                return host_shapes[idx]
        else:
            return host_shapes

    if item.get("host_steps"):
        paths = [_resolve_spec_step_path(p, cfg_dir or os.getcwd()) for p in item["host_steps"]]
        return load_compound(paths, shape_cache)
    if item.get("host_step"):
        hp = _resolve_spec_step_path(item["host_step"], cfg_dir or os.getcwd())
        return load_step_cached(hp, shape_cache)
    raise ValueError(f"No host shape or host_step provided for captive nut '{item.get('id', idx)}'")


def audit_captive_nuts(host_shapes, nut_specs, cfg_dir=None, shape_cache=None):
    """
    Deterministic OCCT captive-nut retention & bearing-seat auditor (v1.7.0).
    Detects floating, bottomless, uncaptive (spinning) or clashing nuts:
      a) Bearing seat (`seat_dir`): 6 ring points (r = 0.40*af..0.48*af, strictly inside hex flat)
         probed along `seat_dir` from 0.05..max_seat_gap_mm via BRepClass3d_SolidClassifier.
         Requires >= 4/6 points supported; otherwise VETO FLOATING_OR_UNCAPTIVE_NUT [NO_BEARING_SEAT].
      b) Anti-rotation walls (6 hex sectors): 12 radial rays (every 30 deg at mid-height) probed
         from r = af/2 + 0.02 to af/2 + max_wall_gap_mm (step 0.10 mm).
         Groups into 6 sectors of 60 deg; requires >= min_flats_supported (default 4/6).
         Otherwise VETO FLOATING_OR_UNCAPTIVE_NUT [UNCAPTIVE_NO_ANTIROTATION_WALLS].
      c) Nut/host clash: when `nut_step` is supplied, checks vol(Common(nut, host)) <= max_clash_mm3
         (default 0.05 mm3 for `captive_pocket`, 1.5 mm3 for `press_fit`).
    """
    if shape_cache is None:
        shape_cache = {}
    if cfg_dir is None:
        cfg_dir = os.getcwd()
    if isinstance(nut_specs, dict):
        for k in ("checks", "items", "captive_nuts", "nuts"):
            if isinstance(nut_specs.get(k), list):
                nut_specs = nut_specs[k]
                break

    results = []
    veto_count = 0

    for idx, item in enumerate(nut_specs or []):
        nid = str(item.get("id") or item.get("name") or f"captive_nut_{idx}")
        mode = str(item.get("mode") or "captive_pocket").strip().lower()
        errors = []
        seat_supported = 0
        seat_min_gap = None
        flats_supported = 0
        sector_gaps = [None] * 6
        clash_vol = None

        try:
            host_raw = _resolve_host_shape_for_nut(item, idx, host_shapes, cfg_dir, shape_cache)
            if isinstance(host_raw, (list, tuple)):
                host_w = Part.makeCompound([_ensure_wrapped_shape(h) for h in host_raw])
            else:
                host_w = _ensure_wrapped_shape(host_raw)
            host_w, host_recs = _prepare_host_solid_records(host_w)
            host_accel = _new_solid_accel_cache()

            axis_u, u_vec, v_vec = make_ortho_basis(item.get("axis", [0, 0, 1]))
            seat_u = unit_vec(item.get("seat_dir", [axis_u.x, axis_u.y, axis_u.z]))
            max_wall_gap = float(item.get("max_wall_gap_mm", 0.65))
            max_seat_gap = float(item.get("max_seat_gap_mm", 0.35))
            min_flats = int(item.get("min_flats_supported", 4))
            default_clash = 1.5 if mode == "press_fit" else 0.05
            max_clash = float(item.get("max_clash_mm3", default_clash))

            nut_sh = None
            if item.get("nut_step"):
                nut_path = _resolve_spec_step_path(item["nut_step"], cfg_dir)
                nut_sh = load_step_cached(nut_path, shape_cache)

            if item.get("nut_center") is not None:
                center = App.Vector(*[float(c) for c in item["nut_center"]])
            elif nut_sh is not None:
                center = nut_sh.BoundBox.Center
            else:
                raise ValueError(f"Captive nut '{nid}' requires either `nut_step` or `nut_center`")

            if item.get("af_mm") is not None:
                af_mm = float(item["af_mm"])
            elif nut_sh is not None:
                # Infer approximate across-flats from bbox extents perpendicular to axis
                nbb = nut_sh.BoundBox
                exts = [
                    (abs(axis_u.x), nbb.XLength),
                    (abs(axis_u.y), nbb.YLength),
                    (abs(axis_u.z), nbb.ZLength),
                ]
                perp = [ext for comp, ext in exts if comp < 0.7]
                af_mm = min(perp) if perp else 5.5
            else:
                raise ValueError(f"Captive nut '{nid}' requires `af_mm` when `nut_step` is absent")

            if item.get("height_mm") is not None:
                height_mm = float(item["height_mm"])
            elif nut_sh is not None:
                nbb = nut_sh.BoundBox
                corners = [
                    App.Vector(x, y, z)
                    for x in (nbb.XMin, nbb.XMax)
                    for y in (nbb.YMin, nbb.YMax)
                    for z in (nbb.ZMin, nbb.ZMax)
                ]
                projs = [c.dot(axis_u) for c in corners]
                height_mm = max(projs) - min(projs)
            else:
                raise ValueError(f"Captive nut '{nid}' requires `height_mm` when `nut_step` is absent")

            if af_mm <= 0.0 or height_mm <= 0.0:
                raise ValueError(f"Invalid nut dimensions for '{nid}': af_mm={af_mm}, height_mm={height_mm}")

            # (a) Bearing seat check: 6 ring points strictly inside hex flat (< 0.50*af) probed along seat_dir
            if nut_sh is not None and abs(seat_u.dot(axis_u)) < 0.9:
                face_proj = _max_projection_along_axis(nut_sh, seat_u)
                face_center = center + seat_u * (face_proj - center.dot(seat_u))
            else:
                face_center = center + seat_u * (height_mm * 0.5)

            seat_r_list = (0.40 * af_mm, 0.45 * af_mm, 0.48 * af_mm)
            seat_depths = []
            d_cur = 0.05
            while d_cur < max_seat_gap - 1e-6:
                seat_depths.append(round(d_cur, 4))
                d_cur += 0.05
            seat_depths.append(round(max(0.05, max_seat_gap), 4))

            # Build ring basis perpendicular to seat_u
            _, su, sv = make_ortho_basis([seat_u.x, seat_u.y, seat_u.z])
            seat_gaps = []
            for k in range(6):
                ang = math.radians(k * 60.0)
                radial_dir = su * math.cos(ang) + sv * math.sin(ang)
                found_d = None
                for d_off in seat_depths:
                    for sr in seat_r_list:
                        probe = face_center + radial_dir * sr + seat_u * d_off
                        if _point_in_solids(probe, host_recs, tol=0.015, accel_cache=host_accel):
                            found_d = d_off
                            break
                    if found_d is not None:
                        break
                if found_d is not None:
                    seat_supported += 1
                    seat_gaps.append(found_d)
            if seat_gaps:
                seat_min_gap = round(min(seat_gaps), 4)
            if seat_supported < 4:
                errors.append(
                    f"FLOATING_OR_UNCAPTIVE_NUT [NO_BEARING_SEAT]: {nid} has only {seat_supported}/6 bearing-seat "
                    f"points supported within {max_seat_gap:.2f} mm along seat_dir (need >= 4/6)!"
                )

            # (b) Anti-rotation walls check: 12 rays every 30 deg at mid-height grouped into 6 sectors
            r_start = af_mm * 0.5 + 0.02
            r_end = af_mm * 0.5 + max_wall_gap
            radii = []
            r_cur = r_start
            while r_cur < r_end - 1e-6:
                radii.append(round(r_cur, 4))
                r_cur += 0.10
            if r_end >= r_start - 1e-6:
                radii.append(round(max(r_start, r_end), 4))

            hex_u, hex_v = u_vec, v_vec
            if item.get("hex_flat_dir") is not None:
                fd = App.Vector(*[float(x) for x in item["hex_flat_dir"]])
                fd = fd - axis_u * fd.dot(axis_u)
                if fd.Length > 1e-6:
                    fd.normalize()
                    hex_u = fd
                    hex_v = axis_u.cross(hex_u)
                    hex_v.normalize()

            for sec in range(6):
                best_gap = None
                for sub_k in (0, 1):
                    ang = math.radians(sec * 60.0 + sub_k * 30.0)
                    r_dir = hex_u * math.cos(ang) + hex_v * math.sin(ang)
                    for rr in radii:
                        probe = center + r_dir * rr
                        if _point_in_solids(probe, host_recs, tol=0.015, accel_cache=host_accel):
                            gap = rr - af_mm * 0.5
                            if best_gap is None or gap < best_gap:
                                best_gap = gap
                            break
                if best_gap is not None:
                    flats_supported += 1
                    sector_gaps[sec] = round(best_gap, 4)

            if flats_supported < min_flats:
                errors.append(
                    f"FLOATING_OR_UNCAPTIVE_NUT [UNCAPTIVE_NO_ANTIROTATION_WALLS]: {nid} has only "
                    f"{flats_supported}/6 hex sectors retained within {max_wall_gap:.2f} mm (need >= {min_flats}/6)!"
                )

            # (c) Nut / host OCCT collision check (when nut_step is supplied)
            if nut_sh is not None:
                nut_sols = nut_sh.Solids if len(nut_sh.Solids) > 1 else [nut_sh]
                clash_vol = 0.0
                for nsol in nut_sols:
                    nbb = nsol.BoundBox
                    for hsol_w, _, hbb in host_recs:
                        if nbb.intersect(hbb):
                            clash_vol += nsol.common(hsol_w).Volume
                if clash_vol > max_clash:
                    errors.append(
                        f"FLOATING_OR_UNCAPTIVE_NUT [NUT_HOST_CLASH]: {nid} ({mode}) collides with host "
                        f"by {clash_vol:.4f} mm3 (> {max_clash:.4f} mm3)!"
                    )
        except FileNotFoundError as exc:
            errors.append(f"MISSING_STEP_FILE: {exc}")
        except (KeyError, ValueError) as exc:
            errors.append(f"INVALID_CAPTIVE_NUT_SPEC: {exc}")

        verdict = "PASS" if not errors else "VETO"
        if verdict != "PASS":
            veto_count += 1
        results.append({
            "id": nid,
            "mode": mode,
            "verdict": verdict,
            "seat_points_supported": seat_supported,
            "seat_points_total": 6,
            "seat_min_gap_mm": seat_min_gap,
            "flats_supported": flats_supported,
            "flats_total": 6,
            "sector_gaps_mm": sector_gaps,
            "clash_mm3": round(clash_vol, 4) if clash_vol is not None else None,
            "errors": errors,
        })

    return {
        "verdict": "PASS" if veto_count == 0 else "VETO",
        "total": len(results),
        "passed": len(results) - veto_count,
        "vetos": veto_count,
        "results": results,
    }


def audit_captive_nuts_from_spec(captive_cfg_path, shape_cache=None):
    cfg_abs = os.path.abspath(captive_cfg_path)
    cfg_dir = os.path.dirname(cfg_abs)
    items = _load_spec_items(cfg_abs)
    rep = audit_captive_nuts(None, items, cfg_dir=cfg_dir, shape_cache=shape_cache)
    rep["spec_file"] = cfg_abs
    return rep


def _resolve_functional_step_path(raw_path, cfg_dir, base_dir=None):
    if os.path.isabs(raw_path):
        return os.path.normpath(raw_path)
    cand = _resolve_spec_step_path(raw_path, cfg_dir)
    if os.path.exists(cand):
        return cand
    if base_dir:
        cand_b = os.path.normpath(os.path.join(base_dir, raw_path))
        if os.path.exists(cand_b):
            return cand_b
    return cand


def _load_functional_shape(item, single_key, multi_key, cfg_dir, base_dir, shape_cache):
    if item.get(multi_key):
        paths = [_resolve_functional_step_path(p, cfg_dir, base_dir) for p in item[multi_key]]
        return load_compound(paths, shape_cache)
    if item.get(single_key):
        p = _resolve_functional_step_path(item[single_key], cfg_dir, base_dir)
        return load_step_cached(p, shape_cache)
    return None


def _bbox_point_dist(px, py, pz, bb):
    dx = 0.0
    if px < bb.XMin:
        dx = bb.XMin - px
    elif px > bb.XMax:
        dx = px - bb.XMax
    dy = 0.0
    if py < bb.YMin:
        dy = bb.YMin - py
    elif py > bb.YMax:
        dy = py - bb.YMax
    dz = 0.0
    if pz < bb.ZMin:
        dz = bb.ZMin - pz
    elif pz > bb.ZMax:
        dz = pz - bb.ZMax
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _point_distance_to_solids(pt_vec, solids_recs, tol=1e-4, accel_cache=None):
    """Exact minimum distance from 3D point to OCCT solids (0.0 if IN or ON)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    px, py, pz = float(pt_vec.x), float(pt_vec.y), float(pt_vec.z)
    gp_pt = gp_Pnt(px, py, pz)
    pad = max(tol, 0.02)
    bbox_order = []
    for _sol_w, sol_raw, bb in solids_recs:
        bd = _bbox_point_dist(px, py, pz, bb)
        if bd <= pad and _point_in_single_solid(gp_pt, sol_raw, tol=tol, accel_cache=accel_cache):
            return 0.0
        bbox_order.append((bd, sol_raw))

    if not bbox_order:
        return float("inf")
    bbox_order.sort(key=lambda pair: pair[0])
    vtx = BRepBuilderAPI_MakeVertex(gp_pt).Vertex()
    best_d = float("inf")
    for bd, sol_raw in bbox_order:
        if bd >= best_d:
            break
        ext = BRepExtrema_DistShapeShape(vtx, sol_raw)
        if ext.IsDone() and ext.NbSolution() > 0:
            d = float(ext.Value())
            if d < best_d:
                best_d = d
    return best_d


def _find_radial_bore_hit(center_v, axis_u, rad_dir, s_mm, r_start, r_end, solids_recs, step=0.25, bisects=6, accel_cache=None):
    """Cast a radial ray in [r_start, r_end] via cached IntCurvesFace_ShapeIntersector to find first solid hit."""
    if r_end <= r_start:
        return None
    origin = center_v + axis_u * s_mm
    ivs = _ray_solid_intervals(origin, rad_dir, r_start, r_end, solids_recs, tol=1e-4, accel_cache=accel_cache)
    if not ivs:
        return None
    return float(ivs[0][0])


def _point_in_intervals(r_val, intervals, tol=1e-4):
    for a, b in intervals:
        if a - tol <= r_val <= b + tol:
            return True
    return False


def _probe_radial_wall(center_v, axis_u, rad_dir, s_mm, r_start, r_max_bore, min_wall_mm, solids_recs, check_fracs, accel_cache=None):
    """Single-ray bore entry + wall thickness check using cached IntCurvesFace_ShapeIntersector."""
    if r_max_bore <= r_start:
        return None, False, 0.0
    origin = center_v + axis_u * s_mm
    r_far = r_max_bore + min_wall_mm + 0.05
    ivs = _ray_solid_intervals(origin, rad_dir, r_start, r_far, solids_recs, tol=1e-4, accel_cache=accel_cache)
    if not ivs or ivs[0][0] > r_max_bore + 1e-6:
        return None, False, 0.0
    r_in = float(ivs[0][0])
    prev_t = 0.0
    for frac in check_fracs:
        t_mm = frac * min_wall_mm
        if not _point_in_intervals(r_in + t_mm, ivs, tol=1e-4):
            r_prev = r_in + prev_t
            est_w = prev_t
            for a, b in ivs:
                if a - 1e-4 <= r_prev <= b + 1e-4:
                    est_w = max(prev_t, min(t_mm, b - r_in))
                    break
            return r_in, False, float(est_w)
        prev_t = t_mm
    return r_in, True, float(min_wall_mm)


def _eval_clamp_contact(item, cfg_dir, base_dir, shape_cache, accel_cache=None):
    name = str(item.get("name") or item.get("id") or "clamp_contact")
    errors = []
    clamp_sh = _load_functional_shape(item, "clamp_step", "clamp_steps", cfg_dir, base_dir, shape_cache)
    host_sh = _load_functional_shape(item, "host_step", "host_steps", cfg_dir, base_dir, shape_cache)
    if clamp_sh is None:
        return {"name": name, "type": "clamp_contact", "verdict": "VETO", "targets": [], "errors": ["INVALID_FUNCTIONAL_CONTRACT: missing clamp_step"]}
    if host_sh is None:
        return {"name": name, "type": "clamp_contact", "verdict": "VETO", "targets": [], "errors": ["INVALID_FUNCTIONAL_CONTRACT: missing host_step"]}

    targets = item.get("targets") or []
    if not targets:
        return {"name": name, "type": "clamp_contact", "verdict": "VETO", "targets": [], "errors": ["INVALID_FUNCTIONAL_CONTRACT: empty targets list"]}

    clamp_dir_raw = unit_vec(item["clamp_dir"])
    max_contact_gap_mm = float(item.get("max_contact_gap_mm", 0.25))
    min_clamp_arc_deg = float(item.get("min_clamp_arc_deg", 75.0))
    min_host_open_arc_deg = float(item.get("min_host_open_arc_deg", 90.0))

    _cw, clamp_solids = _prepare_host_solid_records(clamp_sh)
    _hw, host_solids = _prepare_host_solid_records(host_sh)
    if accel_cache is None:
        accel_cache = _new_solid_accel_cache()

    # Shifted 36-angle centers: -175, -165, ..., +175 deg -> exactly 18 samples (180.0 deg) in (-90, +90)
    angles_deg = [-175.0 + k * 10.0 for k in range(36)]
    angle_step_deg = 10.0
    target_reports = []

    for tidx, tgt in enumerate(targets):
        tname = str(tgt.get("name") or f"target_{tidx}")
        center_v = App.Vector(float(tgt["center"][0]), float(tgt["center"][1]), float(tgt["center"][2]))
        axis_u = unit_vec(tgt["axis"])
        r = float(tgt["radius_mm"])
        if r <= 0.0:
            raise ValueError(f"target '{tname}' radius_mm must be > 0")
        s_min = float(tgt["span_min_mm"])
        s_max = float(tgt["span_max_mm"])
        if s_max < s_min:
            raise ValueError(f"target '{tname}' span_max_mm < span_min_mm")

        c_perp = clamp_dir_raw - axis_u * clamp_dir_raw.dot(axis_u)
        if c_perp.Length < 1e-6:
            raise ValueError(f"target '{tname}' clamp_dir is parallel to target axis")
        u_dir = c_perp * (1.0 / c_perp.Length)
        v_dir = axis_u.cross(u_dir)

        if s_max > s_min + 1e-6:
            span = s_max - s_min
            slices = [s_min + span * frac for frac in (0.2, 0.5, 0.8)]
        else:
            slices = [s_min]

        slice_clamp_arcs = []
        slice_host_open_arcs = []
        min_gap_mm = float("inf")
        probe_offsets = (0.15, 0.45, 0.90)

        for s_mm in slices:
            c_hits = 0
            open_hits = 0
            for ang_deg in angles_deg:
                ang_rad = math.radians(ang_deg)
                rad_dir = u_dir * math.cos(ang_rad) + v_dir * math.sin(ang_rad)
                surf_pt = center_v + axis_u * s_mm + rad_dir * r
                d_clamp = _point_distance_to_solids(surf_pt, clamp_solids, tol=1e-4, accel_cache=accel_cache)
                if d_clamp < min_gap_mm:
                    min_gap_mm = d_clamp
                if d_clamp <= max_contact_gap_mm + 1e-6:
                    c_hits += 1

                if abs(ang_deg) < 90.0:
                    ray_origin = center_v + axis_u * s_mm
                    h_ivs = _ray_solid_intervals(
                        ray_origin, rad_dir, r + probe_offsets[0], r + probe_offsets[-1],
                        host_solids, tol=1e-4, accel_cache=accel_cache,
                    )
                    blocked = any(_point_in_intervals(r + dr, h_ivs, tol=1e-4) for dr in probe_offsets)
                    if not blocked:
                        open_hits += 1

            slice_clamp_arcs.append(c_hits * angle_step_deg)
            slice_host_open_arcs.append(open_hits * angle_step_deg)

        clamp_arc_deg = round(sum(slice_clamp_arcs) / float(len(slice_clamp_arcs)), 2)
        host_open_arc_deg = round(min(slice_host_open_arcs), 2)
        min_gap_out = round(min_gap_mm, 4) if math.isfinite(min_gap_mm) else None
        t_errors = []
        if clamp_arc_deg + 1e-6 < min_clamp_arc_deg:
            t_errors.append(
                f"USELESS_CLAMP_NO_CONTACT: target '{tname}' clamp_arc_deg={clamp_arc_deg:.1f} < {min_clamp_arc_deg:.1f} "
                f"(max_contact_gap_mm={max_contact_gap_mm:.2f}, min_gap_mm={min_gap_out})"
            )
        if host_open_arc_deg + 1e-6 < min_host_open_arc_deg:
            t_errors.append(
                f"CLOSED_RING_BLOCKS_CLAMP: target '{tname}' host_open_arc_deg={host_open_arc_deg:.1f} < {min_host_open_arc_deg:.1f}"
            )
        errors.extend(t_errors)
        target_reports.append({
            "name": tname,
            "clamp_arc_deg": clamp_arc_deg,
            "clamp_arc_deg_per_slice": [round(x, 1) for x in slice_clamp_arcs],
            "host_open_arc_deg": host_open_arc_deg,
            "host_open_arc_deg_per_slice": [round(x, 1) for x in slice_host_open_arcs],
            "min_contact_gap_mm": min_gap_out,
            "verdict": "PASS" if not t_errors else "VETO",
            "errors": t_errors,
        })

    return {
        "name": name,
        "type": "clamp_contact",
        "verdict": "PASS" if not errors else "VETO",
        "min_clamp_arc_deg": min_clamp_arc_deg,
        "min_host_open_arc_deg": min_host_open_arc_deg,
        "max_contact_gap_mm": max_contact_gap_mm,
        "targets": target_reports,
        "errors": errors,
    }


def _eval_bushing_guide(item, cfg_dir, base_dir, shape_cache, accel_cache=None):
    name = str(item.get("name") or item.get("id") or "bushing_guide")
    errors = []
    part_sh = _load_functional_shape(item, "part_step", "part_steps", cfg_dir, base_dir, shape_cache)
    if part_sh is None:
        return {"name": name, "type": "bushing_guide", "verdict": "VETO", "errors": ["INVALID_FUNCTIONAL_CONTRACT: missing part_step"]}

    center_v = App.Vector(float(item["center"][0]), float(item["center"][1]), float(item["center"][2]))
    axis_u = unit_vec(item["axis"])
    tube_r = float(item["tube_radius_mm"])
    length_mm = float(item["length_mm"])
    if tube_r <= 0.0 or length_mm <= 0.0:
        raise ValueError("tube_radius_mm and length_mm must be > 0")
    min_wall_mm = float(item.get("min_wall_mm", 2.5))
    hourglass = bool(item.get("hourglass", False))
    throat_length_mm = item.get("throat_length_mm")
    min_flare_mm = float(item.get("min_flare_mm", 0.3))

    _a_dir, u_dir, v_dir = make_ortho_basis(axis_u)
    _pw, part_solids = _prepare_host_solid_records(part_sh)
    if accel_cache is None:
        accel_cache = _new_solid_accel_cache()

    angles_deg = [k * 10.0 for k in range(36)]
    rad_dirs = [u_dir * math.cos(math.radians(a)) + v_dir * math.sin(math.radians(a)) for a in angles_deg]
    r_start = max(0.1, tube_r - 1.0)
    r_max_bore = tube_r + max(5.0, min_flare_mm + 2.0, min_wall_mm)

    half_useful = max(0.0, length_mm * 0.5 - 1.0)
    wall_slices = [-half_useful, 0.0, half_useful] if half_useful > 1e-6 else [0.0]
    check_fracs = (0.10, 0.35, 0.60, 0.85, 0.99)

    slice_ok_pcts = []
    min_wall_est = float("inf")
    for s_mm in wall_slices:
        ok_cnt = 0
        for rdir in rad_dirs:
            r_in, wall_ok, est_w = _probe_radial_wall(
                center_v, axis_u, rdir, s_mm, r_start, r_max_bore, min_wall_mm,
                part_solids, check_fracs, accel_cache=accel_cache,
            )
            if r_in is None:
                min_wall_est = 0.0
                continue
            if not wall_ok:
                if est_w < min_wall_est:
                    min_wall_est = est_w
            else:
                ok_cnt += 1
        slice_ok_pcts.append(round((100.0 * ok_cnt) / float(len(rad_dirs)), 1))

    wall_ok_pct = min(slice_ok_pcts) if slice_ok_pcts else 0.0
    est_min_wall_out = round(min_wall_est, 3) if math.isfinite(min_wall_est) else round(min_wall_mm, 3)
    if wall_ok_pct + 1e-6 < 75.0:
        errors.append(
            f"PAPER_THIN_BUSHING_WALL: '{name}' wall_ok_pct={wall_ok_pct:.1f}% < 75.0% "
            f"(min_wall_mm={min_wall_mm:.2f}, est_min_wall_mm={est_min_wall_out:.2f})"
        )

    throat_r_mm = None
    end_neg_r_mm = None
    end_pos_r_mm = None
    if hourglass:
        end_s = max(0.0, length_mm * 0.5 - 0.5)
        slice_medians = {}
        for label, s_mm in (("neg", -end_s), ("center", 0.0), ("pos", end_s)):
            hits = []
            for rdir in rad_dirs:
                r_in = _find_radial_bore_hit(center_v, axis_u, rdir, s_mm, r_start, r_max_bore, part_solids, accel_cache=accel_cache)
                if r_in is not None:
                    hits.append(r_in)
            if len(hits) >= 18:
                hits.sort()
                mid_i = len(hits) // 2
                med = hits[mid_i] if len(hits) % 2 == 1 else 0.5 * (hits[mid_i - 1] + hits[mid_i])
                slice_medians[label] = round(med, 4)
            else:
                slice_medians[label] = None

        end_neg_r_mm = slice_medians["neg"]
        throat_r_mm = slice_medians["center"]
        end_pos_r_mm = slice_medians["pos"]
        if throat_r_mm is None or end_neg_r_mm is None or end_pos_r_mm is None:
            errors.append(
                f"MISSING_HOURGLASS_TAPER: '{name}' incomplete bore hits "
                f"(end_neg_r={end_neg_r_mm}, throat_r={throat_r_mm}, end_pos_r={end_pos_r_mm})"
            )
        else:
            flare_neg = end_neg_r_mm - throat_r_mm
            flare_pos = end_pos_r_mm - throat_r_mm
            if flare_neg + 1e-6 < min_flare_mm or flare_pos + 1e-6 < min_flare_mm:
                errors.append(
                    f"MISSING_HOURGLASS_TAPER: '{name}' flare_neg={flare_neg:+.3f} mm, flare_pos={flare_pos:+.3f} mm "
                    f"(required >= +{min_flare_mm:.3f} mm; throat_r={throat_r_mm:.3f}, ends={end_neg_r_mm:.3f}/{end_pos_r_mm:.3f})"
                )

    return {
        "name": name,
        "type": "bushing_guide",
        "verdict": "PASS" if not errors else "VETO",
        "min_wall_mm": min_wall_mm,
        "wall_ok_pct": wall_ok_pct,
        "wall_ok_pct_per_slice": slice_ok_pcts,
        "est_min_wall_mm": est_min_wall_out,
        "hourglass": hourglass,
        "throat_length_mm": throat_length_mm,
        "min_flare_mm": min_flare_mm,
        "throat_r_mm": throat_r_mm,
        "end_neg_r_mm": end_neg_r_mm,
        "end_pos_r_mm": end_pos_r_mm,
        "errors": errors,
    }


def audit_functional_contracts(spec_path, base_dir=None, shape_cache=None):
    """
    Deterministic OCCT mechanical functional contract auditor (v1.8.1).
    Evaluates:
      - `clamp_contact`  -> HARD VETO `USELESS_CLAMP_NO_CONTACT`, `CLOSED_RING_BLOCKS_CLAMP`
      - `bushing_guide`  -> HARD VETO `PAPER_THIN_BUSHING_WALL`, `MISSING_HOURGLASS_TAPER`
    """
    cfg_abs = os.path.abspath(spec_path)
    cfg_dir = os.path.dirname(cfg_abs)
    eff_base = os.path.abspath(base_dir) if base_dir else cfg_dir
    if shape_cache is None:
        shape_cache = {}
    items = _load_spec_items(cfg_abs)
    accel_cache = _new_solid_accel_cache()
    results = []
    veto_count = 0

    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            results.append({"name": f"functional_{idx}", "type": "unknown", "verdict": "VETO", "errors": ["INVALID_FUNCTIONAL_CONTRACT: item must be an object"]})
            veto_count += 1
            continue
        name = str(item.get("name") or item.get("id") or f"functional_{idx}")
        ctype = str(item.get("type") or "").strip().lower()
        if not ctype:
            if "clamp_step" in item or "clamp_steps" in item:
                ctype = "clamp_contact"
            elif "part_step" in item or "part_steps" in item:
                ctype = "bushing_guide"
        try:
            if ctype == "clamp_contact":
                res = _eval_clamp_contact(item, cfg_dir, eff_base, shape_cache, accel_cache=accel_cache)
            elif ctype == "bushing_guide":
                res = _eval_bushing_guide(item, cfg_dir, eff_base, shape_cache, accel_cache=accel_cache)
            else:
                res = {"name": name, "type": ctype or "unknown", "verdict": "VETO", "errors": [f"INVALID_FUNCTIONAL_CONTRACT_TYPE: '{ctype}' (expected 'clamp_contact' or 'bushing_guide')"]}
        except FileNotFoundError as exc:
            res = {"name": name, "type": ctype or "unknown", "verdict": "VETO", "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError, TypeError) as exc:
            res = {"name": name, "type": ctype or "unknown", "verdict": "VETO", "errors": [f"INVALID_FUNCTIONAL_CONTRACT: {exc}"]}
        if res["verdict"] != "PASS":
            veto_count += 1
        results.append(res)

    return {
        "spec_file": cfg_abs,
        "total": len(results),
        "passed": len(results) - veto_count,
        "vetos": veto_count,
        "verdict": "PASS" if veto_count == 0 else "VETO",
        "results": results,
    }


def _matches_filter(item, patterns):
    if not patterns:
        return True
    blob = (str(item.get("id", "")) + " " + json.dumps(item, ensure_ascii=False)).lower()
    return any(p in blob for p in patterns)


def main():
    parser = argparse.ArgumentParser(description="DFA Fastener Access, Subassembly Sweep, Mechanism Pairwise, All-Pairs Assembly Anti-Collision, Connector-First, Extraction-Path, Protrusion, Captive-Nut, Functional-Contract & 6-DOF Auditor v1.8.1")
    parser.add_argument("--manifest", default=None, help="Path to JSON manifest describing joints, subassembly_sweeps, mechanism_chains, and assembly_all_pairs")
    parser.add_argument("--extraction-spec", default=None, help="Optional JSON spec for straight-line extraction path checks (auto-detected if <workspace>/specs/extraction_checks.json exists)")
    parser.add_argument("--fastener-spec", default=None, help="Optional JSON spec for outer-skin fastener protrusion checks (auto-detected if <workspace>/specs/fastener_checks.json exists)")
    parser.add_argument("--captive-nut-spec", default=None, help="Optional JSON spec for captive-nut bearing-seat & anti-rotation checks (auto-detected if <workspace>/specs/captive_nut_checks.json exists)")
    parser.add_argument("--functional-spec", default=None, help="Optional JSON spec for mechanical functional contracts clamp_contact/bushing_guide (auto-detected if <workspace>/specs/functional_checks.json exists)")
    parser.add_argument("--filter", default=None, help="Optional comma-separated case-insensitive ID/path filter for fast targeted checks (not for full certification)")
    parser.add_argument("--json", dest="json_out", default=None, help="Optional JSON output report path")
    args = parser.parse_args()

    if not args.manifest and not args.extraction_spec and not args.fastener_spec and not args.captive_nut_spec and not args.functional_spec:
        parser.error("at least one of --manifest, --extraction-spec, --fastener-spec, --captive-nut-spec, or --functional-spec is required")

    manifest_path = os.path.abspath(args.manifest) if args.manifest else None
    ref_path = manifest_path or os.path.abspath(args.extraction_spec or args.fastener_spec or args.captive_nut_spec or args.functional_spec)
    base_dir = os.path.dirname(ref_path)
    manifest = {}
    if manifest_path:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    ext_spec_path = os.path.abspath(args.extraction_spec) if args.extraction_spec else _auto_find_specs_file(base_dir, "extraction_checks.json")
    fast_spec_path = os.path.abspath(args.fastener_spec) if args.fastener_spec else _auto_find_specs_file(base_dir, "fastener_checks.json")
    nut_spec_path = os.path.abspath(args.captive_nut_spec) if args.captive_nut_spec else _auto_find_specs_file(base_dir, "captive_nut_checks.json")
    func_spec_path = os.path.abspath(args.functional_spec) if args.functional_spec else _auto_find_specs_file(base_dir, "functional_checks.json")

    filter_patterns = [p.strip().lower() for p in (args.filter or "").split(",") if p.strip()]
    shape_cache = {}
    results = []
    sweep_results = []
    mech_results = []
    asm_results = []
    veto_count = 0

    joints = [j for j in manifest.get("joints", []) if _matches_filter(j, filter_patterns)]
    sweeps = [s for s in manifest.get("subassembly_sweeps", []) if _matches_filter(s, filter_patterns)]
    mechs = [m for m in manifest.get("mechanism_chains", []) if _matches_filter(m, filter_patterns)]
    asms = [a for a in manifest.get("assembly_all_pairs", []) if _matches_filter(a, filter_patterns)]
    hconns = [h for h in manifest.get("harness_connector_sweeps", []) if _matches_filter(h, filter_patterns)]
    filt_tag = f" [FILTERED: {','.join(filter_patterns)}]" if filter_patterns else ""
    print(f"=== DFA FASTENER ACCESS, SWEEP, MECHANISM, ALL-PAIRS, EXTRACTION, PROTRUSION, CAPTIVE-NUT, FUNCTIONAL & CONNECTOR-FIRST AUDITOR v1.8.1{filt_tag} ===")
    print(f"Manifest: {manifest_path or '<none>'} ({len(joints)} joint(s), {len(sweeps)} sweep(s), {len(mechs)} mech(s), {len(asms)} all-pairs asm(s), {len(hconns)} harness/connector sweep(s))")
    default_hw_steps = manifest.get("assembly_hardware_steps") or None
    for joint in joints:
        try:
            res = audit_joint(joint, base_dir, shape_cache, default_hw_steps=default_hw_steps)
        except FileNotFoundError as exc:
            res = {"id": joint.get("id", "<unknown>"), "verdict": "VETO", "checks": {}, "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError) as exc:
            res = {"id": joint.get("id", "<unknown>"), "verdict": "VETO", "checks": {}, "errors": [f"INVALID_MANIFEST_ITEM: {exc}"]}
        results.append(res)
        tag = "PASS" if res["verdict"] == "PASS" else "VETO"
        if res["verdict"] != "PASS":
            veto_count += 1
        print(f"  [{tag}] {res['id']}")
        for w in res.get("warnings", []):
            print(f"        [WARN] {w}")
        for err in res["errors"]:
            print(f"        -> {err}")

    for sw in sweeps:
        try:
            sres = audit_subassembly_sweep(sw, base_dir, shape_cache)
        except FileNotFoundError as exc:
            sres = {"id": sw.get("id", "<unknown>"), "verdict": "VETO", "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError) as exc:
            sres = {"id": sw.get("id", "<unknown>"), "verdict": "VETO", "errors": [f"INVALID_MANIFEST_ITEM: {exc}"]}
        sweep_results.append(sres)
        tag = "PASS" if sres["verdict"] == "PASS" else "VETO"
        if sres["verdict"] != "PASS":
            veto_count += 1
        print(f"  [{tag}] [SWEEP] {sres['id']}")
        for w in sres.get("warnings", []):
            print(f"        [WARN] {w}")
        for err in sres["errors"]:
            print(f"        -> {err}")

    for mc in mechs:
        try:
            mres = audit_mechanism_chain(mc, base_dir, shape_cache)
        except FileNotFoundError as exc:
            mres = {"id": mc.get("id", "<unknown>"), "verdict": "VETO", "pairs": [], "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError) as exc:
            mres = {"id": mc.get("id", "<unknown>"), "verdict": "VETO", "pairs": [], "errors": [f"INVALID_MANIFEST_ITEM: {exc}"]}
        mech_results.append(mres)
        tag = "PASS" if mres["verdict"] == "PASS" else "VETO"
        if mres["verdict"] != "PASS":
            veto_count += 1
        print(f"  [{tag}] [MECH] {mres['id']}")
        for err in mres["errors"]:
            print(f"        -> {err}")

    for asm in asms:
        try:
            ares = audit_assembly_all_pairs(asm, base_dir, shape_cache)
        except FileNotFoundError as exc:
            ares = {"id": asm.get("id", "<unknown>"), "verdict": "VETO", "solids": 0, "bbox_overlapping_pairs_checked": 0, "hits": [], "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError) as exc:
            ares = {"id": asm.get("id", "<unknown>"), "verdict": "VETO", "solids": 0, "bbox_overlapping_pairs_checked": 0, "hits": [], "errors": [f"INVALID_MANIFEST_ITEM: {exc}"]}
        asm_results.append(ares)
        tag = "PASS" if ares["verdict"] == "PASS" else "VETO"
        if ares["verdict"] != "PASS":
            veto_count += 1
        print(f"  [{tag}] [ALL-PAIRS] {ares['id']} ({ares['solids']} solids, {ares['bbox_overlapping_pairs_checked']} overlapping pairs checked)")
        for w in ares.get("warnings", []):
            print(f"        [WARN] {w}")
        for err in ares["errors"]:
            print(f"        -> {err}")

    hconn_results = []
    for hc in hconns:
        try:
            hres = audit_harness_connector_sweep(hc, base_dir, shape_cache)
        except FileNotFoundError as exc:
            hres = {"id": hc.get("id", "<unknown>"), "verdict": "VETO", "errors": [f"MISSING_STEP_FILE: {exc}"]}
        except (KeyError, ValueError) as exc:
            hres = {"id": hc.get("id", "<unknown>"), "verdict": "VETO", "errors": [f"INVALID_MANIFEST_ITEM: {exc}"]}
        hconn_results.append(hres)
        tag = "PASS" if hres["verdict"] == "PASS" else "VETO"
        if hres["verdict"] != "PASS":
            veto_count += 1
        print(f"  [{tag}] [HARNESS-CONNECTOR] {hres['id']} ({len(hres.get('connectors', []))} connector(s))")
        for w in hres.get("warnings", []):
            print(f"        [WARN] {w}")
        for err in hres["errors"]:
            print(f"        -> {err}")

    extraction_results = []
    if ext_spec_path and not filter_patterns:
        ext_report = audit_extraction_paths(ext_spec_path, shape_cache=shape_cache)
        extraction_results = ext_report["results"]
        print(f"  [SPEC] extraction_checks: {ext_spec_path} ({ext_report['total']} check(s))")
        for er in extraction_results:
            tag = "PASS" if er["verdict"] == "PASS" else "VETO"
            if er["verdict"] != "PASS":
                veto_count += 1
            print(f"  [{tag}] [EXTRACTION] {er['name']} (max_clash={er['max_clash_mm3']} mm3)")
            for err in er["errors"]:
                print(f"        -> {err}")

    protrusion_results = []
    if fast_spec_path and not filter_patterns:
        fast_report = audit_fastener_protrusion(fast_spec_path, shape_cache=shape_cache)
        protrusion_results = fast_report["results"]
        print(f"  [SPEC] fastener_checks: {fast_spec_path} ({fast_report['total']} check(s))")
        for fr in protrusion_results:
            tag = "PASS" if fr["verdict"] == "PASS" else "VETO"
            if fr["verdict"] != "PASS":
                veto_count += 1
            pm = f"{fr['protrusion_mm']:+.3f} mm" if fr["protrusion_mm"] is not None else "n/a"
            print(f"  [{tag}] [PROTRUSION] {fr['name']} (protrusion={pm})")
            for err in fr["errors"]:
                print(f"        -> {err}")

    captive_nut_results = []
    if nut_spec_path and (args.captive_nut_spec or not filter_patterns):
        nut_report = audit_captive_nuts_from_spec(nut_spec_path, shape_cache=shape_cache)
        captive_nut_results = nut_report["results"]
        print(f"  [SPEC] captive_nut_checks: {nut_spec_path} ({nut_report['total']} check(s))")
        for nr in captive_nut_results:
            tag = "PASS" if nr["verdict"] == "PASS" else "VETO"
            if nr["verdict"] != "PASS":
                veto_count += 1
            print(
                f"  [{tag}] [CAPTIVE-NUT] {nr['id']} "
                f"(seat={nr['seat_points_supported']}/6, flats={nr['flats_supported']}/6, clash={nr['clash_mm3']})"
            )
            for err in nr["errors"]:
                print(f"        -> {err}")

    functional_results = []
    if func_spec_path and (args.functional_spec or not filter_patterns):
        func_report = audit_functional_contracts(func_spec_path, base_dir=base_dir, shape_cache=shape_cache)
        functional_results = func_report["results"]
        print(f"  [SPEC] functional_checks: {func_spec_path} ({func_report['total']} check(s))")
        for fnr in functional_results:
            tag = "PASS" if fnr["verdict"] == "PASS" else "VETO"
            if fnr["verdict"] != "PASS":
                veto_count += 1
            if fnr["type"] == "clamp_contact":
                summary_bits = ", ".join(
                    f"{t['name']}(clamp={t['clamp_arc_deg']}°,open={t['host_open_arc_deg']}°)"
                    for t in fnr.get("targets", [])
                )
            elif fnr["type"] == "bushing_guide":
                summary_bits = f"wall_ok={fnr.get('wall_ok_pct')}%, hourglass={fnr.get('hourglass')}"
            else:
                summary_bits = fnr.get("type", "unknown")
            print(f"  [{tag}] [FUNCTIONAL:{fnr['type']}] {fnr['name']} ({summary_bits})")
            for err in fnr["errors"]:
                print(f"        -> {err}")

    total_checks = (
        len(results)
        + len(sweep_results)
        + len(mech_results)
        + len(asm_results)
        + len(hconn_results)
        + len(extraction_results)
        + len(protrusion_results)
        + len(captive_nut_results)
        + len(functional_results)
    )
    report = {
        "auditor": "dfa_fastener_access_auditor.py",
        "version": "1.8.1",
        "manifest": manifest_path,
        "extraction_spec": ext_spec_path if extraction_results else None,
        "fastener_spec": fast_spec_path if protrusion_results else None,
        "captive_nut_spec": nut_spec_path if captive_nut_results else None,
        "functional_spec": func_spec_path if functional_results else None,
        "filtered": bool(filter_patterns),
        "filter_patterns": filter_patterns,
        "unique_steps_loaded": len(shape_cache),
        "total_checks": total_checks,
        "total_joints": len(results),
        "total_sweeps": len(sweep_results),
        "total_mechanisms": len(mech_results),
        "total_all_pairs_assemblies": len(asm_results),
        "total_harness_connector_sweeps": len(hconn_results),
        "total_extraction_paths": len(extraction_results),
        "total_fastener_protrusions": len(protrusion_results),
        "total_captive_nuts": len(captive_nut_results),
        "total_functional_contracts": len(functional_results),
        "passed": total_checks - veto_count,
        "vetos": veto_count,
        "verdict": "PASS" if veto_count == 0 else "VETO",
        "results": results,
        "subassembly_sweeps": sweep_results,
        "mechanism_chains": mech_results,
        "assembly_all_pairs": asm_results,
        "harness_connector_sweeps": hconn_results,
        "extraction_paths": extraction_results,
        "fastener_protrusions": protrusion_results,
        "captive_nuts": captive_nut_results,
        "functional_contracts": functional_results,
    }
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

    print(f"VERDICT: {report['verdict']} ({report['passed']}/{total_checks} PASS | VETOS={veto_count})")
    if veto_count != 0:
        print(
            "[ESCALADE ARCHITECTURALE TOP-DOWN — ZÉRO COUP DE MACHETTE] "
            "INTERDICTION de corriger ce VETO DFA par une encoche/découpe locale de rattrapage : "
            "remonter EN HAUT (Porte A / implantation & Master Sketches), nommer la cause architecturale racine, "
            "refondre l'architecture simplement et redescendre DE ZÉRO (100 % esquisses 0 DOF)."
        )
    sys.exit(0 if veto_count == 0 else 2)


if __name__ == "__main__":
    main()
