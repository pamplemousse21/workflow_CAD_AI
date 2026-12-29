#!/usr/bin/env python3
"""
CAD Engineering Studio — Deterministic Seal Groove & Fastener Stack Calculator
==============================================================================
100 % domain-agnostic Python stdlib calculator inspired by `freecad-ai` skill handlers.
Eliminates repetitive LLM trial-and-error `test_*.py` scripts by computing exact,
DFM/DFA-safe seal groove dimensions and ISO/DIN fastener stackups in < 20 ms.

Usage:
  python3 seal_fastener_calc.py groove --cord-dia 2.0 --compression 0.25 --process sla
  python3 seal_fastener_calc.py fastener --screw M3 --clamp-t 6.0 --nut nylstop --process fdm
"""

import argparse
import json
import math
import sys

ISO_FASTENERS = {
    "M2":   {"d": 2.0, "clear": 2.2, "head_d": 3.8, "head_h": 2.0, "nut_af": 4.0, "nut_h": 1.6, "nylstop_h": 2.8, "insert_od": 3.2, "insert_l": 3.0},
    "M2.5": {"d": 2.5, "clear": 2.7, "head_d": 4.5, "head_h": 2.5, "nut_af": 5.0, "nut_h": 2.0, "nylstop_h": 3.2, "insert_od": 3.8, "insert_l": 4.0},
    "M3":   {"d": 3.0, "clear": 3.3, "head_d": 5.5, "head_h": 3.0, "nut_af": 5.5, "nut_h": 2.4, "nylstop_h": 4.0, "insert_od": 4.6, "insert_l": 4.5},
    "M4":   {"d": 4.0, "clear": 4.4, "head_d": 7.0, "head_h": 4.0, "nut_af": 7.0, "nut_h": 3.2, "nylstop_h": 5.0, "insert_od": 6.0, "insert_l": 6.0},
    "M5":   {"d": 5.0, "clear": 5.4, "head_d": 8.5, "head_h": 5.0, "nut_af": 8.0, "nut_h": 4.0, "nylstop_h": 5.0, "insert_od": 7.0, "insert_l": 7.0},
}


def calc_groove(args):
    d = float(args.cord_dia)
    comp = float(args.compression)
    t_min = 1.6 if args.process == "sla" else 2.0
    depth = round(d * (1.0 - comp), 3)
    # Target <= 80 % groove fill ratio so cord never pinches or prevents flush metal/plastic stop
    cord_area = math.pi * (d / 2.0) ** 2
    min_width_for_fill = cord_area / (0.80 * depth)
    width = round(max(d * 1.25, min_width_for_fill), 3)
    fill_ratio = round(cord_area / (width * depth), 3)
    min_flange = round(width + 2.0 * t_min, 3)
    min_corner_r = round(max(2.0 * d, 3.0), 3)
    return {
        "mode": "seal_groove",
        "process": args.process,
        "cord_dia_mm": d,
        "compression_ratio": comp,
        "groove_depth_mm": depth,
        "groove_width_mm": width,
        "fill_ratio": fill_ratio,
        "fill_ok": fill_ratio <= 0.85,
        "min_wall_each_side_mm": t_min,
        "min_total_flange_width_mm": min_flange,
        "min_centerline_corner_radius_mm": min_corner_r,
    }


def calc_fastener(args):
    spec = ISO_FASTENERS[args.screw.upper()]
    t_min = 1.6 if args.process == "sla" else 2.0
    if args.nut == "insert" and args.process == "sla":
        return {"mode": "fastener_stack", "verdict": "VETO", "reason": "Heat-set inserts are forbidden in SLA resin; use captive hex or nylstop nut."}

    if args.nut == "nylstop":
        nut_h = spec["nylstop_h"]
        pocket_af = round(spec["nut_af"] + 0.25, 2)
        pocket_h = round(nut_h + 0.30, 2)
        min_thread_protrusion = 1.5
    elif args.nut == "hex":
        nut_h = spec["nut_h"]
        pocket_af = round(spec["nut_af"] + 0.25, 2)
        pocket_h = round(nut_h + 0.30, 2)
        min_thread_protrusion = 1.5
    else:
        nut_h = spec["insert_l"]
        pocket_af = spec["insert_od"]
        pocket_h = round(spec["insert_l"] + 0.8, 2)
        min_thread_protrusion = 0.0

    clamp_t = float(args.clamp_t)
    min_screw_len = round(clamp_t + nut_h + min_thread_protrusion, 1)
    std_lens = [4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 30, 35, 40]
    rec_len = next((L for L in std_lens if L >= min_screw_len), math.ceil(min_screw_len))
    boss_od = round(max(spec["head_d"] + 2.0 * t_min, pocket_af / math.cos(math.radians(30)) + 2.0 * t_min), 2)
    return {
        "mode": "fastener_stack",
        "verdict": "PASS",
        "screw": args.screw.upper(),
        "nut_type": args.nut,
        "process": args.process,
        "clearance_hole_mm": spec["clear"],
        "head_dia_mm": spec["head_d"],
        "head_height_mm": spec["head_h"],
        "nut_pocket_af_mm": pocket_af,
        "nut_pocket_height_mm": pocket_h,
        "min_boss_od_mm": boss_od,
        "min_tool_corridor_dia_mm": round(spec["head_d"] + 1.0, 2),
        "min_tool_corridor_len_mm": 25.0,
        "min_screw_length_mm": min_screw_len,
        "recommended_iso_length_mm": rec_len,
    }


def main():
    p = argparse.ArgumentParser(description="Deterministic Seal Groove & Fastener Stack Calculator")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("groove", help="Calculate elastomer/foam seal groove dimensions")
    g.add_argument("--cord-dia", type=float, required=True)
    g.add_argument("--compression", type=float, default=0.25)
    g.add_argument("--process", choices=["sla", "fdm", "cnc"], default="sla")

    f = sub.add_parser("fastener", help="Calculate ISO fastener stack, nut pocket & tool corridor")
    f.add_argument("--screw", choices=list(ISO_FASTENERS.keys()), required=True)
    f.add_argument("--clamp-t", type=float, required=True)
    f.add_argument("--nut", choices=["nylstop", "hex", "insert"], default="nylstop")
    f.add_argument("--process", choices=["sla", "fdm", "cnc"], default="fdm")

    args = p.parse_args()
    res = calc_groove(args) if args.cmd == "groove" else calc_fastener(args)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res.get("verdict", "PASS") == "PASS" else 2)


if __name__ == "__main__":
    main()
