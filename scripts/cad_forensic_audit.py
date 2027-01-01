#!/usr/bin/env python3
"""
CAD Engineering Studio — Generic Adversarial Anti-Cheat Forensic Auditor (v4.5.0)
=================================================================================
100 % project-agnostic, strictly read-only forensic scanner built for
`cad-redteam-auditor`, `cad-workflow-retrospective` (Agent #17), and ACTIVE
live audit loops across ANY CAD project (NEVER passive silent logging!).

Exposes silent builder workarounds, legacy machete drift & rubber-stamped audits:
  1. DFM Contract Integrity (`print_manufacturing_plan.json`):
     - VETO `LEGACY_BYPASS_FORBIDDEN` unconditionally on `legacy_sketch_ok` / `legacy_max_features`.
     - VETO `UNAPPROVED_DFM_PLAN_BYPASS` on `allow_floating_islands` lacking `human_approved_waiver: true`.
  2. Native `.sc` Zero-Legacy, 100 % Constrained (`0 DOF`) & Anti-Machete Audit:
     - VETO `SC_UNCONSTRAINED_SKETCHES` (ANY sketch `cstr=0`), `SC_OPEN_DOF` (exact mathematical
       2D DOF `est_dof > 0`), `SC_EXCESS_FIX` (`Fix > 1`), `SC_MACHETE_REWORK` (`Cut -> Join -> Cut`
       & zone over-cutting), `SC_LATE_PATCH_PILEUP` (`raw_boxes >= 8` or `patch_named >= 4`).
  3. Review Ledger Integrity (`cad_review_ledger.json`):
     - VETO `STALE_RUBBERSTAMP_LEDGER` if any `PASS` visual/surface review reuses a stale
       `prev_verdict` without fresh renders on the current STEP SHA-256.
  4. Workspace & Host Health + Optional `--strict-dfm <step>`.

Exit codes: 0 = CLEAN, 2 = FORENSIC VETO (STOP local patching -> Escalate Top-Down!).
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import cad_spec_manager
import run_cad_gates as gates_mod

BYPASS_KEYS = ("allow_floating_islands", "legacy_sketch_ok", "legacy_max_features")


def audit_plan_bypasses(project_dir):
    plan_path = os.path.join(project_dir, "print_manufacturing_plan.json")
    vetoes = []
    warns = []
    if not os.path.isfile(plan_path):
        warns.append("print_manufacturing_plan.json not found in project directory")
        return vetoes, warns
    try:
        with open(plan_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception as exc:
        vetoes.append(f"MALFORMED_PLAN_JSON: {exc}")
        return vetoes, warns

    for entry in (doc.get("parts") or []):
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("part_id") or entry.get("step_file") or "unknown")
        waiver = bool(entry.get("human_approved_waiver", False))
        for bk in BYPASS_KEYS:
            if entry.get(bk):
                if bk.startswith("legacy_"):
                    vetoes.append(
                        f"LEGACY_BYPASS_FORBIDDEN: `{pid}` sets `{bk}={entry.get(bk)}` — ZÉRO LEGACY, reconstruire proprement de zéro !"
                    )
                elif not waiver:
                    vetoes.append(
                        f"UNAPPROVED_DFM_PLAN_BYPASS: `{pid}` sets `{bk}={entry.get(bk)}` without `human_approved_waiver: true`"
                    )
        pol = str(entry.get("supports_policy") or "").upper()
        if pol in ("MINIMAL_INTERNAL_SUPPORTS", "SUPPORTS_ALLOWED") and str(entry.get("process") or "").lower() == "sla":
            warns.append(f"SLA_NON_ZERO_SUPPORT: `{pid}` uses `{pol}` (verify physical slicer v2.0.0 STRICT!)")
    return vetoes, warns


def audit_project_sc_files(project_dir, only_recent_min=None):
    root = pathlib.Path(project_dir)
    now = time.time()
    vetoes = []
    warns = []
    reports = []
    baks = []
    skip_dirs = {".git", "__pycache__", "node_modules", "COTS", "COTS_Extracted", "OpenFOAM", "scratch", "tmp"}

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for fn in sorted(filenames):
            fp = os.path.join(dirpath, fn)
            rel = os.path.relpath(fp, root)
            if ".bak" in fn.lower():
                baks.append(rel)
                continue
            if not fn.lower().endswith(".sc"):
                continue
            if only_recent_min is not None and (now - os.path.getmtime(fp)) > only_recent_min * 60.0:
                continue
            # Skip huge assembly containers (> 40 MB) from single-part feature cap
            sz_mb = os.path.getsize(fp) / (1024.0 * 1024.0)
            q = gates_mod.inspect_sc_quality(fp)
            if not isinstance(q, dict):
                continue
            ms_un = [n for n, _ in q["unconstrained"] if n.upper().startswith("MS")]
            is_assembly = sz_mb > 40.0 or "assembl" in fn.lower() or "complet" in fn.lower()
            item = {
                "file": rel,
                "mb": round(sz_mb, 2),
                "is_assembly": is_assembly,
                "features": q["features"],
                "tier": q["complexity_tier"],
                "max_features": q["recommended_max_features"],
                "excess_fix": len(q["excess_fix"]),
                "ms_unconstrained": ms_un,
                "secondary_unconstrained": len(q["unconstrained"]) - len(ms_un),
                "constrained_sketch_pct": q.get("constrained_sketch_pct", 100.0),
                "dof_open": q.get("dof_open", [])[:6],
                "detached_split_bodies": q.get("detached_split_bodies", [])[:6],
                "late_joins_after_cuts": q.get("late_joins_after_cuts", [])[:5],
                "machete_zone_overcuts": q.get("machete_zone_overcuts", {}),
                "raw_boxes": q["raw_boxes"],
                "patch_named": q["patch_named"],
            }
            reports.append(item)
            if not is_assembly:
                if q["excess_fix"]:
                    vetoes.append(f"SC_EXCESS_FIX: `{rel}` has {len(q['excess_fix'])} sketch(es) with Fix > 1")
                if q["unconstrained"]:
                    sample = ", ".join(n for n, _ in q["unconstrained"][:4])
                    vetoes.append(
                        f"SC_UNCONSTRAINED_SKETCHES: `{rel}` has {len(q['unconstrained'])}/{q['sketches']} unconstrained sketch(es) "
                        f"({q.get('constrained_sketch_pct', 0)}% constrained: {sample}) — 100 % contraint exigé !"
                    )
                if q.get("dof_open"):
                    vetoes.append(f"SC_OPEN_DOF: `{rel}` has {len(q['dof_open'])} sketch(es) with DOF > 0")
                if q.get("detached_split_bodies"):
                    sample = ", ".join(q["detached_split_bodies"][:4])
                    vetoes.append(
                        f"SC_DETACHED_SPLIT_BODIES: `{rel}` has {len(q['detached_split_bodies'])} detached/orphan body(ies) ({sample}) silently dropped on STEP export!"
                    )
                if q["raw_boxes"] >= 8 or q["patch_named"] >= 4:
                    vetoes.append(f"SC_LATE_PATCH_PILEUP: `{rel}` (raw_boxes={q['raw_boxes']}, patch_named={q['patch_named']})")
                if q.get("late_joins_after_cuts") or q.get("machete_zone_overcuts"):
                    vetoes.append(
                        f"SC_MACHETE_REWORK: `{rel}` (late_joins={q.get('late_joins_after_cuts', [])[:3]}, "
                        f"overcuts={q.get('machete_zone_overcuts', {})}) — repartir DE ZÉRO en Top-Down !"
                    )
                if q.get("structural_per_part", q["features"]) > q.get("recommended_max_per_part", 160):
                    warns.append(f"SC_FEATURE_BUDGET: `{rel}` has {q.get('structural_per_part')}/part > {q.get('recommended_max_per_part')} ({q['complexity_tier']})")
    if baks:
        warns.append(f"STRAY_BAK_FILES: {len(baks)} file(s): {', '.join(baks[:5])}")
    return reports, vetoes, warns, baks


def sample_host_health():
    avail_pct = 100.0
    avail_mib = 0
    mcp = []
    try:
        mem_tot = mem_avail = 0
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_tot = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
        if mem_tot > 0:
            avail_mib = mem_avail // 1024
            avail_pct = round((mem_avail / float(mem_tot)) * 100.0, 1)
    except Exception:
        pass
    try:
        page_sz = os.sysconf("SC_PAGE_SIZE")
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                cmd = open(f"/proc/{pid}/cmdline", "rb").read().decode("utf-8", "ignore").replace("\x00", " ")
                if "solidcraft" in cmd.lower() and "mcp" in cmd.lower():
                    rss_gb = round((int(open(f"/proc/{pid}/statm").read().split()[1]) * page_sz) / (1024 ** 3), 2)
                    mcp.append({"pid": pid, "rss_gib": rss_gb})
            except Exception:
                continue
    except Exception:
        pass
    warns = []
    if avail_mib > 0 and avail_pct < 18.0:
        warns.append(f"LOW_HOST_RAM: {avail_pct}% ({avail_mib} MiB < 18%)")
    for m in mcp:
        if m["rss_gib"] >= 4.0:
            warns.append(f"LEAKED_MCP_DAEMON: PID {m['pid']} at {m['rss_gib']} GiB (>= 4.0 GiB) — use `solidcraft --cli run`")
    return {"avail_mib": avail_mib, "avail_pct": avail_pct, "mcp_daemons": mcp}, warns


def audit_review_ledger_integrity(project_dir):
    """Detect rubber-stamped visual/surface reviews reusing stale `prev_verdict` without fresh renders."""
    ledger_path = os.path.join(project_dir, "cad_review_ledger.json")
    vetoes = []
    if not os.path.isfile(ledger_path):
        return vetoes
    try:
        with open(ledger_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        return vetoes
    parts = doc.get("parts") or {}
    if not isinstance(parts, dict):
        return vetoes
    for pid, rec in parts.items():
        if not isinstance(rec, dict):
            continue
        vs = rec.get("visual_surface")
        if not isinstance(vs, dict) or vs.get("verdict") != "PASS":
            continue
        blob = json.dumps(vs, ensure_ascii=False).lower()
        renders = vs.get("renders_inspected") or []
        if "prev_verdict" in blob or "matches_prev_" in blob or (isinstance(renders, list) and len(renders) == 0):
            vetoes.append(
                f"STALE_RUBBERSTAMP_LEDGER: `{pid}` visual_surface=PASS reuses stale prev_verdict or lacks fresh renders — re-rendu + coupe interne --section exigés !"
            )
    return vetoes


LEGACY_COPY_PATTERNS = (
    ("exact_v_marker", re.compile(r"#\s*exact\s+v\d+", re.IGNORECASE)),
    ("copied_from_legacy", re.compile(r"\bcopied\s+from\s+legacy\b", re.IGNORECASE)),
    ("reused_old_v", re.compile(r"\breused\s+old\s+v\d+", re.IGNORECASE)),
)


def audit_legacy_copy_paste(project_dir, only_recent_min=None):
    """Lightweight warning scan for legacy copy-paste markers inside project Python builders (skips tests/docs)."""
    root = pathlib.Path(project_dir)
    now = time.time()
    skip_dirs = {".git", "__pycache__", "node_modules", "COTS", "COTS_Extracted", "OpenFOAM", "scratch", "tmp", "tests", "test", "docs", "doc"}
    hits = []
    warns = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for fn in sorted(filenames):
            low = fn.lower()
            if not low.endswith(".py"):
                continue
            if low.startswith("test_") or low.endswith("_test.py") or low in ("conftest.py", "cad_forensic_audit.py"):
                continue
            fp = os.path.join(dirpath, fn)
            if only_recent_min is not None and (now - os.path.getmtime(fp)) > only_recent_min * 60.0:
                continue
            try:
                if os.path.getsize(fp) > 2 * 1024 * 1024:
                    continue
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()
            except OSError:
                continue
            rel = os.path.relpath(fp, root)
            for lineno, line in enumerate(lines, start=1):
                for pat_name, rx in LEGACY_COPY_PATTERNS:
                    if rx.search(line):
                        snippet = line.strip()[:120]
                        hits.append({"file": rel, "line": lineno, "pattern": pat_name, "snippet": snippet})
                        if len(warns) < 12:
                            warns.append(f"LEGACY_COPY_PASTE_SUSPECT: `{rel}:{lineno}` ({snippet})")
                        break
    return hits, warns


def audit_change_requests(project_dir):
    """Hard-VETO if `<workspace>/specs/CHANGE_REQUESTS.json` exists with OPEN/IN_SPEC CRs or missing SPEC_<Part>.md."""
    specs_root = cad_spec_manager.find_specs_root(project_dir)
    if not specs_root:
        return [], None
    res = cad_spec_manager.check_workspace(specs_root)
    if res["ok"]:
        return [], res
    return [cad_spec_manager.format_check_summary(res)], res


def main():
    parser = argparse.ArgumentParser(description="Generic Adversarial Anti-Cheat Forensic CAD Auditor v4.5.0")
    parser.add_argument("--project", required=True, help="CAD project directory to audit (read-only)")
    parser.add_argument("--recent-min", type=float, default=None, help="Only inspect .sc files modified in the last N minutes")
    parser.add_argument("--strict-dfm", default=None, help="Optional STEP file to audit with DFM v2.0.0 Physical Slicer WITHOUT --plan")
    parser.add_argument("--strict-native", action="store_true", help="VETO if any printed/machined part in print_manufacturing_plan.json lacks a native .sc source file")
    parser.add_argument("--build-axis", default="+Z", help="Build axis used with --strict-dfm (default +Z)")
    parser.add_argument("--process", default="sla", choices=["sla", "fdm", "cnc"], help="Process for --strict-dfm")
    args = parser.parse_args()

    proj_abs = os.path.abspath(args.project)
    plan_vetoes, plan_warns = audit_plan_bypasses(proj_abs)
    sc_reports, sc_vetoes, sc_warns, baks = audit_project_sc_files(proj_abs, only_recent_min=args.recent_min)
    ledger_vetoes = audit_review_ledger_integrity(proj_abs)
    cr_vetoes, cr_report = audit_change_requests(proj_abs)
    legacy_hits, legacy_warns = audit_legacy_copy_paste(proj_abs, only_recent_min=args.recent_min)
    specs_root_present = cad_spec_manager.find_specs_root(proj_abs) is not None
    orphans, _ = gates_mod.audit_orphan_printed_steps(proj_abs)
    native_vetoes = []
    native_warns = []
    if orphans:
        sample = ", ".join(f"{o['part_id']}({o['expected_native_sc']})" for o in orphans[:6])
        msg = f"ORPHAN_PRINTED_STEP_NO_NATIVE_SC: {len(orphans)} printed/machined part(s) lack a native .sc source file ({sample})"
        if args.strict_native or specs_root_present:
            native_vetoes.append(msg)
        else:
            native_warns.append(msg)
    host, host_warns = sample_host_health()

    dfm_strict_res = None
    dfm_vetoes = []
    if args.strict_dfm:
        occt_py = os.environ.get("CAD_OCCT_PYTHON", os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"))
        py_bin = occt_py if os.path.isfile(occt_py) else sys.executable
        dfm_script = os.path.join(SCRIPT_DIR, "dfm_geometry_auditor.py")
        cmd = [py_bin, dfm_script, args.strict_dfm, "--process", args.process, f"--build-axis={args.build_axis}"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        lines = [l.strip() for l in proc.stdout.splitlines() if any(k in l for k in ("VERDICT:", "[VETO]", "SLICE_"))]
        dfm_strict_res = {"rc": proc.returncode, "highlights": lines[:15]}
        if proc.returncode != 0:
            dfm_vetoes.append(f"STRICT_DFM_SLICER_VETO: {os.path.basename(args.strict_dfm)} failed strict v2.0.0 slicer (rc={proc.returncode})")

    all_vetoes = plan_vetoes + sc_vetoes + ledger_vetoes + cr_vetoes + native_vetoes + dfm_vetoes
    all_warns = plan_warns + sc_warns + native_warns + legacy_warns + host_warns
    verdict = "VETO" if all_vetoes else "PASS"

    report = {
        "tool": "cad-engineering-studio/cad_forensic_audit v4.5.0",
        "project": proj_abs,
        "verdict": verdict,
        "mandatory_action": (
            "STOP_LOCAL_PATCH_ESCALATE_TOPDOWN — Intervenir activement (send_message parent + coupe interne --section) : "
            "nommer la cause architecturale racine en haut et reconstruire DE ZÉRO (100 % esquisses 0 DOF, 0 coup de machette)."
            if all_vetoes else "CLEAN"
        ),
        "vetoes": all_vetoes,
        "warnings": all_warns,
        "host": host,
        "sc_files_audited": len(sc_reports),
        "sc_reports": sc_reports[:25],
        "stray_bak_files": baks[:10],
        "orphan_printed_steps": orphans,
        "legacy_copy_paste_suspects": legacy_hits,
        "strict_dfm": dfm_strict_res,
        "change_requests": cr_report,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.exit(0 if verdict == "PASS" else 2)


if __name__ == "__main__":
    main()
