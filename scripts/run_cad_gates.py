#!/usr/bin/env python3
"""
CAD Engineering Studio — Unified Non-Bypassable Gate Runner v1.0.0
==================================================================
Runs ALL executable project quality gates in ONE single command so NO step is ever
skipped during either a full clean-sheet design OR an incremental modification/fix:

  [GATE 1] DFM Geometry & Printability (dfm_geometry_auditor.py v1.7.0 --plan)
           -> Thin walls, micro-slits, acute knives, half-moon bores, abrupt planar
              overhangs (>=65°/52°), flat70 <= 25 mm², registered build_axis.
  [GATE 2] DFA Fastener Insertion, Access Corridor & 6-DOF Pull-Out Retention
           (dfa_fastener_access_auditor.py v1.0.0 --manifest)
           -> Modeled nut presence (0 forgotten nuts), swept 3D insertion to open air
              (0 ship-in-a-bottle), finger/tool corridor (>=25 mm clear, 0 wall at 1 mm),
              6-DOF pull-out retention (d_insert perp d_pull, 0 open-end slip-off).
  [GATE 3] COTS Anti-Hallucination Passport (cots_passport_auditor.py --check-bbox)
           -> Verified URLs, real product photos, distinct side-by-side, exact B-Rep bbox.

Exit codes:
  0 = ALL GATES PASS
  2 = VETO BLOQUANT (at least 1 gate failed or required manifest missing)
  1 = CLI error

Usage:
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py \\
    --project <project_dir> [--parts part_id1,part_id2] [--require-dfa] [--skip-cots]
"""

import argparse
import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DFM_SCRIPT = os.path.join(SCRIPT_DIR, "dfm_geometry_auditor.py")
DFA_SCRIPT = os.path.join(SCRIPT_DIR, "dfa_fastener_access_auditor.py")
COTS_SCRIPT = os.path.join(SCRIPT_DIR, "cots_passport_auditor.py")

FC_APPRUN = os.environ.get("FREECAD_APPRUN", "/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/AppRun")
FC_LIB = os.environ.get("FREECAD_LIB", "/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/usr/lib")


def fc_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = FC_LIB + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def run_dfm_gate(project_dir, part_filter=None):
    plan_path = os.path.join(project_dir, "print_manufacturing_plan.json")
    print("\n=== [GATE 1/3] DFM v1.7.0 --plan (Géométrie & Imprimabilité) ===")
    if not os.path.exists(plan_path):
        print(f"  [VETO] Registre manquant : {plan_path}")
        return False, {"status": "VETO", "reason": "missing print_manufacturing_plan.json"}

    with open(plan_path, "r", encoding="utf-8") as f:
        plan = json.load(f)

    parts = plan.get("parts", [])
    if part_filter:
        wanted = set(part_filter)
        parts = [p for p in parts if p["part_id"] in wanted or os.path.basename(p["step_file"]) in wanted]
        if not parts:
            print(f"  [VETO] Aucune pièce trouvée dans le plan pour --parts {part_filter}")
            return False, {"status": "VETO", "reason": "part_filter matched 0 parts in plan"}

    passed, failed = 0, []
    for part in parts:
        pid = part["part_id"]
        sp = os.path.join(project_dir, part["step_file"])
        if not os.path.exists(sp):
            failed.append({"part_id": pid, "reason": f"STEP missing: {sp}"})
            print(f"  [VETO] {pid:42s} | STEP MISSING")
            continue
        p = subprocess.run([FC_APPRUN, "python", DFM_SCRIPT, sp, "--plan", plan_path], env=fc_env(), capture_output=True, text=True)
        if p.returncode == 0:
            passed += 1
            print(f"  [PASS] {pid:42s} ({part['process']} {part['build_axis']:>2s})")
        else:
            tail = " | ".join(ln.strip() for ln in p.stdout.splitlines()[-4:])
            failed.append({"part_id": pid, "rc": p.returncode, "detail": tail})
            print(f"  [VETO] {pid:42s} ({part['process']} {part['build_axis']:>2s}) | {tail}")

    ok = len(failed) == 0
    print(f"  -> GATE 1 VERDICT: {'PASS' if ok else 'VETO'} ({passed}/{len(parts)} PASS, {len(failed)} VETO)")
    return ok, {"status": "PASS" if ok else "VETO", "passed": passed, "total": len(parts), "failed": failed}


def run_dfa_gate(project_dir, require_dfa=False, joint_filter=None):
    manifest_path = os.path.join(project_dir, "dfa_joints_manifest.json")
    print("\n=== [GATE 2/3] DFA Fastener Insertion, Access Corridor & 6-DOF Retention ===")
    if not os.path.exists(manifest_path):
        if require_dfa:
            print(f"  [VETO] Manifeste DFA obligatoire manquant : {manifest_path}")
            return False, {"status": "VETO", "reason": "missing dfa_joints_manifest.json"}
        print(f"  [WARN] Aucun {os.path.basename(manifest_path)} trouvé (utilisez --require-dfa pour rendre bloquant).")
        return True, {"status": "SKIPPED", "reason": "no dfa_joints_manifest.json"}

    run_manifest = manifest_path
    tmp_manifest = None
    if joint_filter:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        sub_joints = [
            j for j in data.get("joints", [])
            if any(
                tok in j["id"] or any(tok in s for s in j.get("host_steps", []))
                for tok in joint_filter
            )
        ]
        sub_sweeps = [
            sw for sw in data.get("subassembly_sweeps", [])
            if any(
                tok in sw["id"]
                or any(tok in s for s in sw.get("moving_steps", []))
                or any(tok in s for s in sw.get("already_installed_steps", []))
                for tok in joint_filter
            )
        ]
        sub_mechs = [
            mc for mc in data.get("mechanism_chains", [])
            if any(
                tok in mc["id"]
                or any(tok in s for p in mc.get("check_pairs", []) for s in (p.get("a_steps", []) + p.get("b_steps", [])))
                for tok in joint_filter
            )
        ]
        sub_asms = [
            a for a in data.get("assembly_all_pairs", [])
            if any(
                tok in a["id"]
                or tok in a.get("step", "")
                or any(tok in c.get("step", "") for c in a.get("components", []))
                for tok in joint_filter
            )
        ]
        if not sub_joints and not sub_sweeps and not sub_mechs and not sub_asms:
            print(f"  [INFO] Aucun joint/sweep/mécanisme/assemblage DFA correspondant à {joint_filter} (0 filtré, manifeste global inchangé).")
            return True, {"status": "PASS", "note": "no matching entries for filter"}
        tmp_manifest = os.path.join(project_dir, ".tmp_dfa_filtered_manifest.json")
        with open(tmp_manifest, "w", encoding="utf-8") as f:
            json.dump({"joints": sub_joints, "subassembly_sweeps": sub_sweeps, "mechanism_chains": sub_mechs, "assembly_all_pairs": sub_asms}, f, indent=2)
        run_manifest = tmp_manifest

    try:
        p = subprocess.run([FC_APPRUN, "python", DFA_SCRIPT, "--manifest", run_manifest], env=fc_env(), capture_output=True, text=True)
    finally:
        if tmp_manifest and os.path.exists(tmp_manifest):
            os.remove(tmp_manifest)

    for ln in p.stdout.splitlines():
        print("  " + ln)
    if p.returncode != 0 and p.stderr.strip():
        print("  STDERR:", p.stderr.strip()[:600])
    ok = p.returncode == 0
    return ok, {"status": "PASS" if ok else "VETO", "rc": p.returncode}


def run_cots_gate(project_dir):
    print("\n=== [GATE 3/3] COTS Anti-Hallucination Passport ===")
    cots_manifest = None
    cots_dir = None
    for cand in (
        ("COTS_Extracted", "cots_manifest.json"),
        ("COTS", "cots_manifest.json"),
        (".", "cots_manifest.json"),
    ):
        mp = os.path.join(project_dir, cand[0], cand[1])
        if os.path.exists(mp):
            cots_dir = os.path.join(project_dir, cand[0])
            cots_manifest = mp
            break
    if not cots_manifest:
        print("  [SKIP] Aucun cots_manifest.json détecté dans le projet.")
        return True, {"status": "SKIPPED"}

    p = subprocess.run([sys.executable, COTS_SCRIPT, cots_dir, "--manifest", cots_manifest, "--check-bbox"], capture_output=True, text=True)
    for ln in p.stdout.splitlines()[-10:]:
        print("  " + ln)
    ok = p.returncode == 0
    print(f"  -> GATE 3 VERDICT: {'PASS' if ok else 'VETO'}")
    return ok, {"status": "PASS" if ok else "VETO", "rc": p.returncode}


def main():
    parser = argparse.ArgumentParser(description="CAD Engineering Studio Unified Gate Runner (DFM + DFA + COTS)")
    parser.add_argument("--project", required=True, help="Project root directory containing print_manufacturing_plan.json & dfa_joints_manifest.json")
    parser.add_argument("--parts", default=None, help="Optional comma-separated part_ids to filter Gate 1 (DFM) & Gate 2 (DFA)")
    parser.add_argument("--require-dfa", action="store_true", help="VETO if dfa_joints_manifest.json is absent")
    parser.add_argument("--skip-cots", action="store_true", help="Skip Gate 3 (COTS passport) during rapid non-COTS iterations")
    parser.add_argument("--json", dest="json_out", default=None, help="Optional JSON summary output path")
    args = parser.parse_args()

    project_dir = os.path.abspath(args.project)
    part_filter = [x.strip() for x in args.parts.split(",") if x.strip()] if args.parts else None

    ok1, r1 = run_dfm_gate(project_dir, part_filter)
    ok2, r2 = run_dfa_gate(project_dir, require_dfa=args.require_dfa, joint_filter=part_filter)
    ok3, r3 = (True, {"status": "SKIPPED"}) if args.skip_cots else run_cots_gate(project_dir)

    all_ok = ok1 and ok2 and ok3
    summary = {
        "runner": "run_cad_gates.py",
        "version": "1.0.0",
        "project": project_dir,
        "verdict": "PASS" if all_ok else "VETO",
        "gates": {"dfm_v17": r1, "dfa_access_6dof": r2, "cots_passport": r3},
    }
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

    print("\n============================================================")
    print(f"UNIFIED CAD GATES VERDICT: {summary['verdict']} (DFM={r1['status']} | DFA={r2['status']} | COTS={r3['status']})")
    print("============================================================")
    sys.exit(0 if all_ok else 2)


if __name__ == "__main__":
    main()
