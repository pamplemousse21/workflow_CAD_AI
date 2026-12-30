#!/usr/bin/env python3
"""
CAD Engineering Studio — Master Assembly Visual & Structural Integrity Auditor (v1.0.1)
=======================================================================================
Fast (< 0.5 s) read-only auditor on native SolidCraft `.sc` assembly files (`document.json`).
Catches the exact assembly-level visual & completeness regressions that part-level gates miss:
  1. MISSING_ASSEMBLY_COMPONENT: Verifies every declared required harness/subassembly token
     exists among active (non-suppressed) components/bodies in the master `.sc` assembly
     (never silently drop required harnesses, connectors, or multi-body bearings!).
  2. UNIFORM_SUBASSEMBLY_COLOR_OVERRIDE: Flags multi-body technical subassemblies (bays,
     electronics kits, shaft+bearing assemblies) carrying a single `appearances.components`
     uniform `color` override that wipes out per-body realistic colors.
  3. NON_SELECTIVE_TRANSPARENCY: Flags opaque structural/tank bodies or components accidentally
     given `opacity < 0.99` (only optical/PMMA/plexi/glass/dome/pouch/tube items may be transparent!).

Exit codes: 0 = PASS, 2 = VETO, 1 = CLI error.
"""

import argparse
import json
import os
import sys
import zipfile


TRANSPARENT_ALLOWED_TOKENS = (
    "plexi", "pmma", "vitre", "glass", "dome", "optique", "window",
    "canopy", "lens", "clear", "verriere", "polycarbonate",
    "poche", "durite", "tube_pu", "fuel_tube", "bladder",
)

OPAQUE_REQUIRED_TOKENS = (
    "corps_", "reservoir", "tank_body", "housing", "chassis", "frame",
    "fuselage", "troncon", "wing", "aile", "coque", "shell", "structure",
)

MULTI_COLOR_SUBASM_TOKENS = (
    "baie", "bay", "avionics", "avionique", "electronics", "harness",
    "cablage", "subasm", "armature", "bearing", "roulement", "spar",
)


def load_sc_document(sc_path):
    if zipfile.is_zipfile(sc_path):
        with zipfile.ZipFile(sc_path, "r") as zf:
            for nm in ("document.json", "design.json", "model.json"):
                if nm in zf.namelist():
                    return json.loads(zf.read(nm).decode("utf-8", errors="ignore"))
            for nm in zf.namelist():
                if nm.endswith(".json"):
                    try:
                        d = json.loads(zf.read(nm).decode("utf-8", errors="ignore"))
                        if isinstance(d, dict) and ("components" in d or "features" in d):
                            return d
                    except Exception:
                        continue
    with open(sc_path, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read().lstrip()
    data, _ = json.JSONDecoder().raw_decode(raw)
    return data


def audit_assembly(sc_path, require_tokens=None):
    doc = load_sc_document(sc_path)
    comps = doc.get("components", [])
    feats = doc.get("features", [])
    app = doc.get("appearances", {}) if isinstance(doc.get("appearances"), dict) else {}
    app_comps = app.get("components", {}) if isinstance(app.get("components"), dict) else {}
    app_bodies = app.get("bodies", {}) if isinstance(app.get("bodies"), dict) else {}

    comp_by_id = {str(c.get("id")): str(c.get("name", "")) for c in comps if isinstance(c, dict)}

    # Active body names & body count per component from non-suppressed features + body_components
    active_body_names = set()
    active_comp_ids = set()
    comp_body_counts = {}
    for ft in feats:
        if not isinstance(ft, dict) or ft.get("suppressed"):
            continue
        bnames = ft.get("body_names") or []
        cid = ft.get("component")
        if cid is not None:
            active_comp_ids.add(str(cid))
            comp_body_counts[str(cid)] = comp_body_counts.get(str(cid), 0) + len(bnames)
        for c_extra in (ft.get("components") or []):
            if isinstance(c_extra, dict) and c_extra.get("id") is not None:
                active_comp_ids.add(str(c_extra["id"]))
            elif c_extra is not None:
                active_comp_ids.add(str(c_extra))
        for bn in bnames:
            active_body_names.add(str(bn))

    for bn, cid in (doc.get("body_components") or {}).items():
        active_body_names.add(str(bn))
        active_comp_ids.add(str(cid))
        comp_body_counts[str(cid)] = max(comp_body_counts.get(str(cid), 0), 1)

    # Also include component names from occurrences/components list
    all_active_names = set(active_body_names)
    for cid, cname in comp_by_id.items():
        if cname:
            all_active_names.add(cname)
    for occ in (doc.get("occurrences") or []):
        if isinstance(occ, dict) and occ.get("name"):
            all_active_names.add(str(occ["name"]))

    searchable = " \n ".join(nm.lower() for nm in all_active_names)

    vetos = []
    warnings = []

    # 1. Required harnesses / components presence
    missing = []
    for tok in (require_tokens or []):
        if tok.lower() not in searchable:
            missing.append(tok)
            vetos.append(f"MISSING_ASSEMBLY_COMPONENT: required token '{tok}' not found in {os.path.basename(sc_path)}!")

    # 2. Selective transparency check (bodies AND components)
    bad_transp = []
    for bname, aval in app_bodies.items():
        if not isinstance(aval, dict):
            continue
        op = float(aval.get("opacity", 1.0))
        if op < 0.99:
            low = bname.lower()
            allowed = any(t in low for t in TRANSPARENT_ALLOWED_TOKENS)
            forbidden = any(t in low for t in OPAQUE_REQUIRED_TOKENS)
            if forbidden and not allowed:
                bad_transp.append({"kind": "body", "name": bname, "opacity": op})
                vetos.append(
                    f"NON_SELECTIVE_TRANSPARENCY: opaque body '{bname}' has opacity={op:.2f} "
                    "(only optical/PMMA/plexi covers may be transparent!)"
                )
    for cid, aval in app_comps.items():
        if not isinstance(aval, dict):
            continue
        op = float(aval.get("opacity", 1.0))
        cname = comp_by_id.get(str(cid), f"comp[{cid}]")
        if op < 0.99:
            low = cname.lower()
            allowed = any(t in low for t in TRANSPARENT_ALLOWED_TOKENS)
            forbidden = any(t in low for t in OPAQUE_REQUIRED_TOKENS)
            if forbidden and not allowed:
                bad_transp.append({"kind": "component", "name": cname, "opacity": op})
                vetos.append(
                    f"NON_SELECTIVE_TRANSPARENCY: opaque component '{cname}' has opacity={op:.2f} "
                    "(only optical/PMMA/plexi covers may be transparent!)"
                )

    # 3. Uniform color override crushing multi-body technical subassemblies
    bad_color = []
    for cid, aval in app_comps.items():
        if not isinstance(aval, dict) or aval.get("color") is None:
            continue
        cname = comp_by_id.get(str(cid), f"comp[{cid}]")
        low = cname.lower()
        bcnt = comp_body_counts.get(str(cid), 0)
        if bcnt >= 4 or any(t in low for t in MULTI_COLOR_SUBASM_TOKENS):
            bad_color.append({"comp_id": cid, "name": cname, "color": aval.get("color"), "bodies": bcnt})
            vetos.append(
                f"UNIFORM_SUBASSEMBLY_COLOR_OVERRIDE: comp[{cid}] '{cname}' has uniform color={aval.get('color')} "
                "wiping out per-component realistic colors!"
            )

    return {
        "tool": "cad-engineering-studio/assembly_integrity_auditor v1.0.1",
        "file": os.path.abspath(sc_path),
        "components_count": len(comps),
        "active_bodies_count": len(active_body_names),
        "missing_required": missing,
        "non_selective_transparency": bad_transp,
        "uniform_color_overrides": bad_color,
        "verdict": "PASS" if not vetos else "VETO",
        "vetos": vetos,
        "warnings": warnings,
    }


def main():
    p = argparse.ArgumentParser(description="Master SolidCraft .sc Assembly Visual & Harness Integrity Auditor v1.0.1")
    p.add_argument("sc_file", help="Path to master .sc assembly file")
    p.add_argument("--require", action="append", default=[], help="Required component/harness substring token (repeatable)")
    p.add_argument("--json", dest="json_out", default=None, help="Optional JSON report path")
    args = p.parse_args()

    rep = audit_assembly(args.sc_file, require_tokens=args.require)
    print(f"=== ASSEMBLY INTEGRITY AUDITOR v1.0.1 — {os.path.basename(args.sc_file)} ===")
    print(f"Components: {rep['components_count']} | Active bodies: {rep['active_bodies_count']} | VERDICT: {rep['verdict']}")
    for v in rep["vetos"]:
        print(f"  [VETO] {v}")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, ensure_ascii=False)
    sys.exit(0 if rep["verdict"] == "PASS" else 2)


if __name__ == "__main__":
    main()
