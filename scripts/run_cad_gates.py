#!/usr/bin/env python3
"""
CAD Engineering Studio — Unified Non-Bypassable Gate Runner v3.0.0
==================================================================
100 % domain-agnostic executable quality gate runner for ANY mechanical/hardware CAD
project (robotics, enclosures, mechanisms, aerospace, CNC, FDM/SLA). Ensures NO gate is
ever silently skipped during clean-sheet creation OR incremental modifications:

  [GATE 1/4] DFM Geometry & Printability (dfm_geometry_auditor.py v1.8.0 --plan)
             -> Thin walls, micro-slits, acute knives, half-moon bores, abrupt planar
                overhangs (>=65°/52°), flat70 <= 25 mm², registered build_axis.
  [GATE 2/4] DFA Fastener Insertion, Open-Air Driver Corridor & 6-DOF Retention
             (dfa_fastener_access_auditor.py v1.5.0 --manifest)
             -> Modeled nut presence, swept 3D insertion to open air, open-air screwdriver
                / Allen key corridor (0 wall blocking tool), 6-DOF pull-out retention,
                AND strict non-empty coverage check for every audited part unless
                explicitly flagged `"fastener_free": true` in print_manufacturing_plan.json.
  [GATE 3/4] COTS Anti-Hallucination Passport (cots_passport_auditor.py --check-bbox)
             -> Verified URLs, real product photos, distinct side-by-side, exact B-Rep bbox.
  [GATE 4/4] Independent Review, Retrospective & Anti-Patch Ledger (--require-reviews / --fast-track)
             -> Verifies `<project>/cad_review_ledger.json` bound to the EXACT SHA-256 hash
                of every audited `.step` file (impossible to reuse stale receipts!):
                  1. `change_gate`     (cad-architecture-change-gate Porte A + B; required in full mode)
                  2. `visual_surface`  (cad-expert-zebra-surface 6-view glossy + orthogonal profile
                                        + Zebra; skipped ONLY if `"internal_hidden": true`)
                  3. `independent_dfa` (cad-expert-dfa-assembly-bom independent VETO #8,
                                        reviewer != builder; required in full mode unless `fastener_free`)
                  4. `retrospective`   (cad-workflow-retrospective Agent #17 pre-delivery fresh-eyes
                                        sign-off; ALWAYS required in full AND `--fast-track` modes!)
             -> On EXIT 0 with `--require-reviews` or `--fast-track`, writes the SHA-256-bound
                receipt `<project>/.cad_gates_certified.json` consumed by `hooks/cad_workflow_guard.py`.

Exit codes:
  0 = ALL GATES PASS
  2 = VETO BLOQUANT (at least 1 gate failed, uncovered DFA part, or missing/stale review receipt)
  1 = CLI error

Usage:
  # Full certification (delivery / major release):
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py \\
    --project <project_dir> [--parts part_id1,part_id2] --require-dfa --require-reviews [--skip-cots]
  # Fast-Track Retouche Gate (~60 s on modified part(s) only: DFM + visual_surface + Agent #17):
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py \\
    --project <project_dir> [--parts part_id1] --fast-track
  # Print current STEP SHA-256 hashes:
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py \\
    --project <project_dir> [--parts ...] --print-hashes
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import cad_spec_manager
DFM_SCRIPT = os.path.join(SCRIPT_DIR, "dfm_geometry_auditor.py")
DFA_SCRIPT = os.path.join(SCRIPT_DIR, "dfa_fastener_access_auditor.py")
COTS_SCRIPT = os.path.join(SCRIPT_DIR, "cots_passport_auditor.py")
VERIFY_SC_SCRIPT = os.path.join(SCRIPT_DIR, "verify_final_sc.py")
OCCT_BACKEND = os.path.join(SCRIPT_DIR, "occt_backend.py")

OCCT_VENV_PYTHON = os.environ.get(
    "CAD_OCCT_PYTHON",
    os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"),
)
FC_APPRUN = os.environ.get("FREECAD_APPRUN", "/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/AppRun")
FC_LIB = os.environ.get("FREECAD_LIB", "/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/usr/lib")


def _use_pure_occt():
    return bool(OCCT_VENV_PYTHON and os.path.exists(OCCT_VENV_PYTHON))


def occt_cmd(*args):
    """Run auditor script via pure-Python OCCT venv (zero FreeCAD) when installed, fallback to legacy runner."""
    if _use_pure_occt():
        return [OCCT_VENV_PYTHON, *args]
    return [FC_APPRUN, "python", *args]


def occt_env():
    env = dict(os.environ)
    if not _use_pure_occt():
        env["PYTHONPATH"] = FC_LIB + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def smart_default_jobs():
    """
    Compute intelligent parallel worker count from CPU cores + live MemAvailable:
    uses up to 75% of logical cores (max 12) while reserving >= 4 GiB RAM headroom
    (~1 GiB per OCCT worker) so heavy audits use the machine without swapping.
    """
    cpus = os.cpu_count() or 4
    cpu_cap = max(2, min(12, int(round(cpus * 0.75))))
    avail_mb = None
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    avail_mb = int(line.split()[1]) // 1024
                    break
    except Exception:
        pass
    if avail_mb is not None:
        ram_cap = max(2, (avail_mb - 4096) // 1024)
        return max(2, min(cpu_cap, ram_cap))
    return cpu_cap


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_plan_parts(project_dir, part_filter=None):
    plan_path = os.path.join(project_dir, "print_manufacturing_plan.json")
    if not os.path.exists(plan_path):
        return None, None, f"missing print_manufacturing_plan.json at {plan_path}"
    with open(plan_path, "r", encoding="utf-8") as f:
        plan = json.load(f)
    if not isinstance(plan, dict):
        return plan_path, [], "print_manufacturing_plan.json root must be a JSON object"
    parts = plan.get("parts", [])
    if not isinstance(parts, list):
        return (
            plan_path,
            [],
            f"print_manufacturing_plan.json: 'parts' must be a JSON list of {{part_id, step_file, process, build_axis}}, got {type(parts).__name__}",
        )
    for idx, p in enumerate(parts):
        if not isinstance(p, dict) or not p.get("part_id") or not p.get("step_file"):
            return (
                plan_path,
                [],
                f"print_manufacturing_plan.json: parts[{idx}] must be an object containing 'part_id' and 'step_file'",
            )
    if part_filter:
        wanted = set(part_filter)
        parts = [p for p in parts if p["part_id"] in wanted or os.path.basename(p["step_file"]) in wanted]
        if not parts:
            return plan_path, [], f"part_filter matched 0 parts in plan: {part_filter}"
    return plan_path, parts, None


def resolve_part_subassembly(part):
    """Deterministic subassembly group resolver: `subassembly` -> `module` -> normalized `part_id` prefix."""
    if not isinstance(part, dict):
        return ""
    for key in ("subassembly", "module"):
        val = part.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    pid = str(part.get("part_id") or "").strip()
    if not pid:
        return ""
    m = re.match(r"^(\d{2}[a-z]?)_", pid, re.IGNORECASE)
    if m:
        return m.group(1).lower()
    prefix = pid.split("_", 1)[0]
    return re.sub(r"[^a-z0-9-]+", "_", prefix.lower()).strip("_")


def _match_part_by_token(token, all_parts):
    tok = str(token or "").strip()
    if not tok:
        return None
    tok_low = tok.lower()
    tok_base = os.path.basename(tok_low)
    tok_stem = os.path.splitext(tok_base)[0]
    for p in all_parts:
        pid = str(p.get("part_id") or "").strip().lower()
        srel = str(p.get("step_file") or "").strip().lower()
        sbase = os.path.basename(srel)
        sstem = os.path.splitext(sbase)[0]
        screl = str(p.get("sc_file") or p.get("native_sc") or "").strip().lower()
        scbase = os.path.basename(screl)
        scstem = os.path.splitext(scbase)[0]
        if tok_low in (pid, srel, sbase, sstem, screl, scbase, scstem):
            return p
        if tok_base in (sbase, scbase) or (tok_stem and tok_stem in (pid, sstem, scstem)):
            return p
    return None


def resolve_subassembly_parts(all_parts, group_id, project_dir):
    """
    Resolve all parts belonging to `<group_id>` + transitive `coupled_parts[]`.
    Returns `(scoped_parts, group_key, error_message)`.
    """
    target = str(group_id or "").strip()
    if not target:
        return [], target, "SUBASSEMBLY_UNKNOWN_OR_EMPTY: empty --subassembly group id"
    target_low = target.lower()
    seed_indices = [
        i for i, p in enumerate(all_parts)
        if resolve_part_subassembly(p).strip().lower() == target_low
    ]
    if not seed_indices:
        avail = sorted({resolve_part_subassembly(p) for p in all_parts if resolve_part_subassembly(p)})
        return (
            [],
            target,
            f"SUBASSEMBLY_UNKNOWN_OR_EMPTY: groupe '{target}' inconnu ou vide dans print_manufacturing_plan.json (groupes connus: {', '.join(avail) or 'aucun'})",
        )

    id_to_idx = {id(p): i for i, p in enumerate(all_parts)}
    selected = set(seed_indices)
    queue = list(seed_indices)
    missing_coupled = []
    while queue:
        idx = queue.pop(0)
        p = all_parts[idx]
        coupled = p.get("coupled_parts") or []
        if isinstance(coupled, str):
            coupled = [coupled]
        if not isinstance(coupled, list):
            continue
        for ctok in coupled:
            cp = _match_part_by_token(ctok, all_parts)
            if cp is None:
                missing_coupled.append(f"{p['part_id']}->{ctok}")
            else:
                cidx = id_to_idx[id(cp)]
                if cidx not in selected:
                    selected.add(cidx)
                    queue.append(cidx)

    if missing_coupled:
        return (
            [],
            target,
            f"INCOMPLETE_SUBASSEMBLY_COUPLED_MISSING: pièce(s) couplée(s) introuvable(s) dans print_manufacturing_plan.json ({', '.join(missing_coupled)})",
        )

    scoped_parts = [all_parts[i] for i in sorted(selected)]
    missing_steps = []
    for p in scoped_parts:
        sp = os.path.join(project_dir, p["step_file"])
        if not os.path.exists(sp):
            missing_steps.append(f"{p['part_id']} ({p['step_file']})")
    if missing_steps:
        return (
            scoped_parts,
            target,
            f"INCOMPLETE_SUBASSEMBLY_STEP_MISSING: pièce(s) du sous-ensemble '{target}' absente(s) sur disque : {', '.join(missing_steps)}",
        )
    return scoped_parts, target, None


def _ref_matches_subassembly(ref_str, exact_tokens, base_tokens, stem_tokens):
    if not ref_str:
        return False
    low = str(ref_str).lower()
    bn = os.path.basename(low)
    st = os.path.splitext(bn)[0]
    if bn in base_tokens or (st and st in stem_tokens):
        return True
    for tok in exact_tokens:
        if tok and re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", low):
            return True
    return False


def _filter_spec_json_for_subassembly(spec_path, scoped_parts, all_parts, group_id, tmp_dir):
    """
    Create a scoped temporary JSON containing only spec checks relevant to `<group_id>`
    (skipping checks explicitly targeting OTHER independent subassemblies).
    Returns `(path_to_use_or_None, temp_path_to_cleanup_or_None)`.
    """
    if not spec_path or not os.path.exists(spec_path):
        return None, None
    try:
        with open(spec_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return spec_path, None

    wrapper_key = None
    items = None
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        for k in ("checks", "items", "extraction_paths", "fasteners", "captive_nuts", "nuts", "functional_checks", "functional_contracts", "clamps", "bushings"):
            if isinstance(raw.get(k), list):
                wrapper_key = k
                items = raw[k]
                break
    if items is None:
        return spec_path, None

    scoped_ids = {id(p) for p in scoped_parts}
    other_parts = [p for p in all_parts if id(p) not in scoped_ids]

    def _tokens(plist):
        ex, bs, st = set(), set(), set()
        for p in plist:
            pid = str(p.get("part_id") or "").strip().lower()
            if pid:
                ex.add(pid)
                st.add(pid)
            srel = str(p.get("step_file") or "").strip().lower()
            if srel:
                bn = os.path.basename(srel)
                bs.add(bn)
                stem = os.path.splitext(bn)[0]
                st.add(stem)
                ex.add(stem)
        return ex, bs, st

    s_ex, s_bs, s_st = _tokens(scoped_parts)
    o_ex, o_bs, o_st = _tokens(other_parts)
    grp_low = str(group_id or "").strip().lower()

    kept = []
    for item in items:
        if not isinstance(item, dict):
            kept.append(item)
            continue
        item_grp = str(item.get("subassembly") or item.get("group") or "").strip().lower()
        if item_grp:
            if item_grp == grp_low:
                kept.append(item)
            continue
        refs = set()
        _extract_step_paths(item, refs)
        for pk in ("part", "part_id"):
            pv = item.get(pk)
            if isinstance(pv, str) and pv.strip():
                refs.add(pv.strip())
        if any(_ref_matches_subassembly(r, s_ex, s_bs, s_st) for r in refs):
            kept.append(item)
            continue
        if refs and any(_ref_matches_subassembly(r, o_ex, o_bs, o_st) for r in refs):
            continue
        # Fallback: check id/name only if no part/step reference matched either side
        id_refs = [str(item.get(k) or "") for k in ("id", "name") if item.get(k)]
        if any(_ref_matches_subassembly(r, s_ex, s_bs, s_st) for r in id_refs):
            kept.append(item)
            continue
        if id_refs and any(_ref_matches_subassembly(r, o_ex, o_bs, o_st) for r in id_refs):
            continue
        kept.append(item)

    if len(kept) == len(items):
        return spec_path, None
    if not kept:
        return None, None
    fd, tp = tempfile.mkstemp(prefix=".tmp_spec_sub_", suffix=".json", dir=tmp_dir)
    out_obj = {**raw, wrapper_key: kept} if wrapper_key else kept
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, indent=2, ensure_ascii=False)
    return tp, tp


def _dfm_cache_key(step_path, part_dict, dfm_script_sha):
    h = hashlib.sha256()
    h.update(sha256_file(step_path).encode("utf-8"))
    h.update(json.dumps(part_dict, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    h.update(dfm_script_sha.encode("utf-8"))
    return h.hexdigest()


def run_dfm_gate(project_dir, plan_path, parts, err, jobs=4, use_cache=True):
    print(f"\n=== [GATE 1/4] DFM v2.0.0 Physical Slicer --plan (Parallèle x{jobs} + Cache SHA-256 + Anti-Cheat Plan Check) ===")
    if err:
        print(f"  [VETO] {err}")
        return False, {"status": "VETO", "reason": err}

    # Gate 0 Anti-Cheat: reject unapproved bypass keys in print_manufacturing_plan.json BEFORE running DFM!
    plan_bypasses = []
    for p in (parts or []):
        if not isinstance(p, dict):
            continue
        pid = p.get("part_id", "unknown")
        waiver = bool(p.get("human_approved_waiver", False))
        for bk in ("allow_floating_islands", "legacy_sketch_ok", "legacy_max_features"):
            if p.get(bk) and (bk.startswith("legacy_") or not waiver):
                plan_bypasses.append(f"{pid}:{bk}")
    if plan_bypasses:
        msg = (
            "UNAPPROVED_DFM_PLAN_BYPASS dans print_manufacturing_plan.json ("
            + ", ".join(plan_bypasses[:6])
            + ") sans `human_approved_waiver: true` — supprimer les passe-droits et corriger la géométrie !"
        )
        print(f"  [VETO] {msg}")
        return False, {"status": "VETO", "reason": msg}

    cache_path = os.path.join(project_dir, ".cad_dfm_cache.json")
    cache = {}
    if use_cache and os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cache = json.load(f)
            if not isinstance(cache, dict):
                cache = {}
        except Exception:
            cache = {}

    dfm_script_sha = sha256_file(DFM_SCRIPT) if os.path.exists(DFM_SCRIPT) else ""
    if os.path.exists(OCCT_BACKEND):
        dfm_script_sha += ":" + sha256_file(OCCT_BACKEND)

    def _audit_one(part):
        pid = part["part_id"]
        sp = os.path.join(project_dir, part["step_file"])
        if not os.path.exists(sp):
            return pid, part, False, None, f"STEP missing: {sp}", False
        ckey = _dfm_cache_key(sp, part, dfm_script_sha)
        cached_val = cache.get(pid) if use_cache else None
        cached_key = cached_val.get("key") if isinstance(cached_val, dict) else cached_val
        cached_warn = cached_val.get("warn", "") if isinstance(cached_val, dict) else ""
        if use_cache and cached_key == ckey:
            return pid, part, True, ckey, cached_warn, True
        p = subprocess.run(occt_cmd(DFM_SCRIPT, sp, "--plan", plan_path), env=occt_env(), capture_output=True, text=True)
        if p.returncode == 0:
            warns = [ln.strip() for ln in p.stdout.splitlines() if "[WARN-PRINTABILITY]" in ln]
            return pid, part, True, ckey, warns[0] if warns else "", False
        tail = " | ".join(ln.strip() for ln in p.stdout.splitlines()[-4:])
        return pid, part, False, None, tail, False

    passed, cached_hits, failed = 0, 0, []
    max_w = max(1, min(int(jobs), len(parts) or 1))
    results = []
    if max_w == 1:
        results = [_audit_one(part) for part in parts]
    else:
        with ThreadPoolExecutor(max_workers=max_w) as ex:
            futs = [ex.submit(_audit_one, part) for part in parts]
            for f in as_completed(futs):
                results.append(f.result())

    # Print in deterministic plan order
    order = {p["part_id"]: i for i, p in enumerate(parts)}
    results.sort(key=lambda r: order.get(r[0], 9999))
    cache_dirty = False
    for pid, part, ok_one, ckey, detail, from_cache in results:
        if ok_one:
            passed += 1
            warn_line = detail if detail and detail != "CACHE" else ""
            if from_cache:
                cached_hits += 1
                print(f"  [PASS] {pid:42s} ({part['process']} {part['build_axis']:>2s}) [CACHE SHA-256]")
            else:
                if ckey:
                    cache[pid] = {"key": ckey, "warn": warn_line} if warn_line else ckey
                    cache_dirty = True
                print(f"  [PASS] {pid:42s} ({part['process']} {part['build_axis']:>2s})")
            if warn_line:
                print(f"         {warn_line}")
        else:
            failed.append({"part_id": pid, "detail": detail})
            print(f"  [VETO] {pid:42s} ({part['process']} {part['build_axis']:>2s}) | {detail}")

    if use_cache and cache_dirty:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2)
        except Exception:
            pass

    ok = len(failed) == 0
    print(f"  -> GATE 1 VERDICT: {'PASS' if ok else 'VETO'} ({passed}/{len(parts)} PASS, {cached_hits} cache, {len(failed)} VETO)")
    return ok, {"status": "PASS" if ok else "VETO", "passed": passed, "cached": cached_hits, "total": len(parts), "failed": failed}


def _joint_step_refs(j):
    return (
        list(j.get("host_steps", []))
        + list(j.get("already_installed_steps", []))
        + list(j.get("assembly_hardware_steps", []))
        + list(j.get("shear_retainer_steps", []))
    )


def _part_matches_dfa(part, data, include_all_pairs=False):
    pid = part["part_id"]
    base = os.path.basename(part["step_file"])
    tokens = {pid, base, os.path.splitext(base)[0]}
    for j in data.get("joints", []):
        if any(t in j.get("id", "") or any(t in s for s in _joint_step_refs(j)) for t in tokens):
            return True
    for sw in data.get("subassembly_sweeps", []):
        if any(
            t in sw.get("id", "")
            or any(t in s for s in sw.get("moving_steps", []))
            or any(t in s for s in sw.get("already_installed_steps", []))
            for t in tokens
        ):
            return True
    for mc in data.get("mechanism_chains", []):
        if any(
            t in mc.get("id", "")
            or any(t in s for p in mc.get("check_pairs", []) for s in (p.get("a_steps", []) + p.get("b_steps", [])))
            for t in tokens
        ):
            return True
    if include_all_pairs:
        for a in data.get("assembly_all_pairs", []):
            if any(
                t in a.get("id", "")
                or t in a.get("step", "")
                or any(t in c.get("step", "") for c in a.get("components", []))
                for t in tokens
            ):
                return True
    return False


def _extract_step_paths(obj, out_set):
    if isinstance(obj, str):
        low = obj.lower()
        if low.endswith((".step", ".stp")):
            out_set.add(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _extract_step_paths(v, out_set)
    elif isinstance(obj, list):
        for v in obj:
            _extract_step_paths(v, out_set)


def _resolve_dfa_step_path(project_dir, raw_path):
    if os.path.isabs(raw_path):
        return raw_path
    return os.path.abspath(os.path.join(project_dir, raw_path))


def _dfa_item_cache_key(project_dir, kind, item, dfa_code_sha, file_sha_memo):
    refs = set()
    _extract_step_paths(item, refs)
    if not refs:
        return None
    h = hashlib.sha256()
    h.update(dfa_code_sha.encode("utf-8"))
    h.update(kind.encode("utf-8"))
    h.update(json.dumps(item, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    for raw_ref in sorted(refs):
        ap = _resolve_dfa_step_path(project_dir, raw_ref)
        if not os.path.exists(ap):
            return None
        fsha = file_sha_memo.get(ap)
        if fsha is None:
            fsha = sha256_file(ap)
            file_sha_memo[ap] = fsha
        h.update(raw_ref.encode("utf-8"))
        h.update(fsha.encode("utf-8"))
    return h.hexdigest()


def _find_specs_json(project_dir, filename):
    cur = os.path.abspath(project_dir)
    for root in (cur, os.path.dirname(cur)):
        fp = os.path.join(root, "specs", filename)
        if os.path.isfile(fp):
            return fp
    return None


def run_functional_spec_path_gate(project_dir):
    """HARD VETO SCRATCH_PATH_IN_FUNCTIONAL_SPEC if specs/functional_checks.json references /scratch/ or /brain/."""
    func_path = _find_specs_json(project_dir, "functional_checks.json")
    if not func_path:
        return True, {"status": "SKIPPED_NO_SPEC"}
    print(f"\n=== [GATE SPEC-PATH] Integrity of `specs/functional_checks.json` (Zero /scratch/ or /brain/) ===")
    bad = []
    step_exts = (".step", ".stp")
    path_keys = {
        "step", "step_file", "step_path", "path", "file", "file_path", "filepath",
        "sc_file", "native_sc", "source_file", "host_step", "clamp_step",
        "bushing_step", "shaft_step", "target_step",
    }

    def _walk(obj, pkey=""):
        if isinstance(obj, str):
            norm = obj.replace("\\", "/")
            low = norm.lower()
            is_cad = low.endswith(step_exts) or low.endswith(".sc")
            is_pk = pkey.lower() in path_keys
            if (is_cad or is_pk or (norm.startswith("/") and ("/scratch/" in low or "/brain/" in low))):
                if "/scratch/" in low or "/brain/" in low:
                    bad.append({"key": pkey, "value": obj})
        elif isinstance(obj, dict):
            for k, v in obj.items():
                _walk(v, str(k))
        elif isinstance(obj, list):
            for item in obj:
                _walk(item, pkey)

    try:
        with open(func_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        _walk(data)
    except Exception as exc:
        print(f"  [VETO] SCRATCH_PATH_IN_FUNCTIONAL_SPEC: unreadable {func_path} ({exc})")
        return False, {"status": "SCRATCH_PATH_IN_FUNCTIONAL_SPEC", "path": func_path, "error": str(exc)}

    if bad:
        sample = ", ".join(f"{b['key']}={b['value']}" for b in bad[:4])
        print(f"  [VETO] SCRATCH_PATH_IN_FUNCTIONAL_SPEC: {len(bad)} référence(s) interdite(s) `/scratch/` ou `/brain/` dans {func_path} : {sample}")
        return False, {"status": "SCRATCH_PATH_IN_FUNCTIONAL_SPEC", "path": func_path, "violations": bad}
    print(f"  [PASS] 0 chemin `/scratch/` ou `/brain/` dans {func_path}")
    return True, {"status": "PASS", "path": func_path}


def run_final_sc_gate(project_dir, final_sc_path):
    """Run direct OCCT verification (`verify_final_sc.py`) on the final delivered `.sc` archive."""
    print(f"\n=== [GATE FINAL-SC] Direct OCCT Verification on Final `.sc` ({os.path.basename(final_sc_path)}) ===")
    sc_abs = os.path.abspath(final_sc_path)
    if not os.path.isfile(sc_abs):
        print(f"  [VETO] FINAL_SC_MISSING: {sc_abs}")
        return False, {"status": "VETO", "reason": "FINAL_SC_MISSING", "sc_path": sc_abs}
    fd, rep_path = tempfile.mkstemp(prefix=".tmp_verify_final_sc_", suffix=".json", dir=project_dir if os.path.isdir(project_dir) else None)
    os.close(fd)
    try:
        cmd = occt_cmd(VERIFY_SC_SCRIPT, sc_abs, "--project-dir", project_dir, "--out", rep_path)
        hatch_spec = _find_specs_json(project_dir, "hatch_access_checks.json")
        if hatch_spec:
            cmd.extend(["--hatch-checks", hatch_spec])
        p = subprocess.run(cmd, env=occt_env(), capture_output=True, text=True)
        for ln in p.stdout.splitlines()[:30]:
            print("  " + ln)
        if p.returncode != 0 and p.stderr.strip():
            print("  STDERR:", p.stderr.strip()[:600])
        rep = {}
        if os.path.isfile(rep_path):
            try:
                with open(rep_path, "r", encoding="utf-8") as rf:
                    rep = json.load(rf)
            except Exception:
                rep = {}
        ok = p.returncode == 0
        return ok, {
            "status": "PASS" if ok else "VETO",
            "rc": p.returncode,
            "sc_path": sc_abs,
            "vetoes": rep.get("vetoes", []),
            "counts": rep.get("counts", {}),
        }
    finally:
        if os.path.exists(rep_path):
            try:
                os.remove(rep_path)
            except OSError:
                pass


def audit_orphan_printed_steps(project_dir, parts=None):
    """
    Detect printed/machined parts listed in `print_manufacturing_plan.json` that lack
    a corresponding native SolidCraft `.sc` source file (`ORPHAN_PRINTED_STEP_NO_NATIVE_SC`).
    Returns `(orphans, checked_count)`.
    """
    if parts is None:
        _, loaded_parts, err = load_plan_parts(project_dir)
        if err or not loaded_parts:
            return [], 0
        parts = loaded_parts
    if not parts:
        return [], 0

    exempt_procs = {"cots", "purchased", "commercial", "bought", "assembly", "virtual"}
    skip_dirs = {".git", "__pycache__", "node_modules", "COTS", "COTS_Extracted", "OpenFOAM", "scratch", "tmp"}
    sc_stems = {}
    for dirpath, dirnames, filenames in os.walk(project_dir):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for fn in filenames:
            if fn.lower().endswith(".sc") and ".bak" not in fn.lower():
                stem = os.path.splitext(fn)[0].lower()
                sc_stems.setdefault(stem, []).append(os.path.join(dirpath, fn))

    orphans = []
    checked = 0
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("is_cots", False) or str(part.get("origin") or "").lower() == "cots":
            continue
        proc = str(part.get("process") or "sla").lower().strip()
        if proc in exempt_procs:
            continue
        checked += 1
        pid = str(part.get("part_id") or "")
        step_file = str(part.get("step_file") or "")
        explicit_sc = part.get("native_sc") or part.get("sc_file")
        if explicit_sc:
            sc_abs = explicit_sc if os.path.isabs(explicit_sc) else os.path.abspath(os.path.join(project_dir, explicit_sc))
            if os.path.isfile(sc_abs):
                continue
            orphans.append({
                "part_id": pid,
                "step_file": step_file,
                "process": proc,
                "expected_native_sc": explicit_sc,
                "reason": "EXPLICIT_NATIVE_SC_MISSING",
            })
            continue
        step_stem = os.path.splitext(os.path.basename(step_file))[0].lower()
        pid_stem = pid.lower()
        if (step_stem and step_stem in sc_stems) or (pid_stem and pid_stem in sc_stems):
            continue
        orphans.append({
            "part_id": pid,
            "step_file": step_file,
            "process": proc,
            "expected_native_sc": f"{os.path.splitext(os.path.basename(step_file))[0] or pid}.sc",
            "reason": "NO_MATCHING_NATIVE_SC",
        })
    return orphans, checked


def run_dfa_gate(project_dir, audited_parts, require_dfa=False, joint_filter=None, dfa_jobs=4, use_cache=True, subassembly_ctx=None):
    manifest_path = os.path.join(project_dir, "dfa_joints_manifest.json")
    captive_spec_path = _find_specs_json(project_dir, "captive_nut_checks.json")
    ext_spec_path = _find_specs_json(project_dir, "extraction_checks.json")
    fast_spec_path = _find_specs_json(project_dir, "fastener_checks.json")
    func_spec_path = _find_specs_json(project_dir, "functional_checks.json")
    temp_spec_files = []
    if subassembly_ctx:
        all_plan_parts = subassembly_ctx.get("all_parts") or audited_parts
        grp_id = subassembly_ctx.get("group_id") or ""
        filtered_specs = []
        for sp_cand in (captive_spec_path, ext_spec_path, fast_spec_path, func_spec_path):
            used_p, tmp_p = _filter_spec_json_for_subassembly(sp_cand, audited_parts, all_plan_parts, grp_id, project_dir)
            if tmp_p:
                temp_spec_files.append(tmp_p)
            filtered_specs.append(used_p)
        captive_spec_path, ext_spec_path, fast_spec_path, func_spec_path = filtered_specs
    try:
        return _run_dfa_gate_inner(
            project_dir, audited_parts, manifest_path, captive_spec_path, ext_spec_path, fast_spec_path,
            func_spec_path=func_spec_path,
            require_dfa=require_dfa, joint_filter=joint_filter, dfa_jobs=dfa_jobs,
            use_cache=use_cache, subassembly_ctx=subassembly_ctx,
        )
    finally:
        for tfp in temp_spec_files:
            try:
                if os.path.exists(tfp):
                    os.remove(tfp)
            except OSError:
                pass


def _run_dfa_gate_inner(
    project_dir, audited_parts, manifest_path, captive_spec_path, ext_spec_path, fast_spec_path,
    func_spec_path=None, require_dfa=False, joint_filter=None, dfa_jobs=4, use_cache=True, subassembly_ctx=None,
):
    extra_spec_args = []
    if captive_spec_path:
        extra_spec_args.extend(["--captive-nut-spec", captive_spec_path])
    if ext_spec_path:
        extra_spec_args.extend(["--extraction-spec", ext_spec_path])
    if fast_spec_path:
        extra_spec_args.extend(["--fastener-spec", fast_spec_path])
    if func_spec_path:
        extra_spec_args.extend(["--functional-spec", func_spec_path])

    print("\n=== [GATE 2/4] DFA Fastener Insertion, Open-Air Driver Corridor, Captive-Nut, Functional Contracts & 6-DOF Retention (Cache SHA-256) ===")
    if not os.path.exists(manifest_path):
        if extra_spec_args:
            p = subprocess.run(occt_cmd(DFA_SCRIPT, *extra_spec_args), env=occt_env(), capture_output=True, text=True)
            for ln in p.stdout.splitlines():
                print("  " + ln)
            ok = p.returncode == 0
            if not ok and p.stderr.strip():
                print("  STDERR:", p.stderr.strip()[:600])
            if require_dfa:
                print(f"  [VETO] Manifeste DFA obligatoire manquant : {manifest_path}")
                return False, {"status": "VETO", "reason": "missing dfa_joints_manifest.json", "spec_rc": p.returncode, "functional_spec": func_spec_path}
            print(f"  -> GATE 2 VERDICT: {'PASS' if ok else 'VETO'} (specs-only, captive_nut={bool(captive_spec_path)}, functional={bool(func_spec_path)})")
            return ok, {"status": "PASS" if ok else "VETO", "mode": "specs_only", "captive_nut_spec": captive_spec_path, "functional_spec": func_spec_path}
        if require_dfa:
            print(f"  [VETO] Manifeste DFA obligatoire manquant : {manifest_path}")
            return False, {"status": "VETO", "reason": "missing dfa_joints_manifest.json"}
        print(f"  [WARN] Aucun {os.path.basename(manifest_path)} trouvé (utilisez --require-dfa pour rendre bloquant).")
        return True, {"status": "SKIPPED", "reason": "no dfa_joints_manifest.json"}

    with open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Anti-loophole coverage check: when --require-dfa is active, EVERY audited part (not marked fastener_free)
    # MUST have at least 1 real joint/sweep/mechanism entry in dfa_joints_manifest.json (assembly_all_pairs alone
    # only verifies static clearance, NOT fastener insertion, driver corridor, or 6-DOF retention!).
    uncovered = []
    all_pairs_only = []
    if require_dfa and audited_parts:
        for part in audited_parts:
            if part.get("fastener_free", False):
                continue
            if not _part_matches_dfa(part, data, include_all_pairs=False):
                uncovered.append(part["part_id"])
                if _part_matches_dfa(part, data, include_all_pairs=True):
                    all_pairs_only.append(part["part_id"])
    if uncovered:
        print(f"  [VETO] UNCOVERED_DFA_PART: {len(uncovered)} pièce(s) sans contrôle joint/sweep/mécanisme dans dfa_joints_manifest.json :")
        for pid in uncovered:
            extra = " (présente uniquement dans assembly_all_pairs — 0 joint/sweep !)" if pid in all_pairs_only else ""
            print(f"         - {pid}{extra} (ajoutez ses vis/écrous/balayages dans dfa_joints_manifest.json, ou `\"fastener_free\": true` dans le plan si sans fixation)")
        return False, {"status": "VETO", "reason": "uncovered_dfa_parts", "uncovered": uncovered, "all_pairs_only": all_pairs_only}

    filtered_data = data
    if joint_filter:
        if subassembly_ctx:
            s_ex = {str(p.get("part_id") or "").strip().lower() for p in audited_parts if p.get("part_id")}
            s_bs = {os.path.basename(str(p.get("step_file") or "")).lower() for p in audited_parts if p.get("step_file")}
            s_st = {os.path.splitext(b)[0] for b in s_bs if b} | s_ex
            s_ex |= {os.path.splitext(b)[0] for b in s_bs if b}
            def _tok_hit(ref_val):
                return _ref_matches_subassembly(ref_val, s_ex, s_bs, s_st)
        else:
            def _tok_hit(ref_val):
                return any(tok in ref_val for tok in joint_filter)

        sub_joints = [
            j for j in data.get("joints", [])
            if _tok_hit(j["id"]) or any(_tok_hit(s) for s in _joint_step_refs(j))
        ]
        sub_sweeps = [
            sw for sw in data.get("subassembly_sweeps", [])
            if _tok_hit(sw["id"])
            or any(_tok_hit(s) for s in sw.get("moving_steps", []))
            or any(_tok_hit(s) for s in sw.get("already_installed_steps", []))
        ]
        sub_mechs = [
            mc for mc in data.get("mechanism_chains", [])
            if _tok_hit(mc["id"])
            or any(_tok_hit(s) for p in mc.get("check_pairs", []) for s in (p.get("a_steps", []) + p.get("b_steps", [])))
        ]
        sub_asms = [
            a for a in data.get("assembly_all_pairs", [])
            if _tok_hit(a["id"])
            or _tok_hit(a.get("step", ""))
            or any(_tok_hit(c.get("step", "")) for c in a.get("components", []))
        ]
        sub_hconns = [
            h for h in data.get("harness_connector_sweeps", [])
            if _tok_hit(h["id"])
            or any(_tok_hit(s) for s in (h.get("host_steps", []) + h.get("cable_steps", [])))
        ]
        if not sub_joints and not sub_sweeps and not sub_mechs and not sub_asms and not sub_hconns:
            if extra_spec_args:
                p = subprocess.run(occt_cmd(DFA_SCRIPT, *extra_spec_args), env=occt_env(), capture_output=True, text=True)
                for ln in p.stdout.splitlines():
                    print("  " + ln)
                if p.returncode != 0:
                    if p.stderr.strip():
                        print("  STDERR:", p.stderr.strip()[:600])
                    return False, {"status": "VETO", "reason": "spec_check_veto"}
            if require_dfa:
                print(f"  [VETO] Aucun joint/sweep/mécanisme DFA ne correspond au filtre {joint_filter} avec --require-dfa !")
                return False, {"status": "VETO", "reason": "0 matching DFA entries for --parts filter"}
            print(f"  [INFO] Aucun joint/sweep/mécanisme/assemblage DFA correspondant à {joint_filter} (mode non-bloquant).")
            return True, {"status": "PASS", "note": "no matching entries for filter"}
        filtered_data = {
            "joints": sub_joints,
            "subassembly_sweeps": sub_sweeps,
            "mechanism_chains": sub_mechs,
            "assembly_all_pairs": sub_asms,
            "harness_connector_sweeps": sub_hconns,
        }

    all_items = (
        [("joints", x) for x in filtered_data.get("joints", [])]
        + [("subassembly_sweeps", x) for x in filtered_data.get("subassembly_sweeps", [])]
        + [("mechanism_chains", x) for x in filtered_data.get("mechanism_chains", [])]
        + [("assembly_all_pairs", x) for x in filtered_data.get("assembly_all_pairs", [])]
        + [("harness_connector_sweeps", x) for x in filtered_data.get("harness_connector_sweeps", [])]
    )
    # Anti-blindness multi-part assembly all-pairs check (runs BEFORE empty-manifest early return!):
    # Prevents certifying a multi-part assembly with assembly_all_pairs == [] (which lets cables stab
    # into solid bulkheads, bearings collide with plates, and added screws float/clash undetected!).
    total_manifest_joints = len(data.get("joints", []))
    is_full_asm_delivery = (not subassembly_ctx) and (
        (not joint_filter) or (
            total_manifest_joints >= 2 and len(filtered_data.get("joints", [])) >= total_manifest_joints
        )
    )
    if (
        require_dfa
        and is_full_asm_delivery
        and len(audited_parts or []) >= 2
        and not data.get("single_parts_only", False)
        and not data.get("assembly_all_pairs")
    ):
        print(
            f"  [VETO] MISSING_ASSEMBLY_ALL_PAIRS: projet multi-pièces ({len(audited_parts)} pièces) sans aucun "
            "contrôle `assembly_all_pairs` dans `dfa_joints_manifest.json` !"
        )
        print(
            "         Ajoutez `assembly_all_pairs` (incluant pièces structurelles, câbles 3D, roulements/axes et visserie) "
            "(ou `\"single_parts_only\": true` si pièces indépendantes sans assemblage)."
        )
        return False, {"status": "VETO", "reason": "missing_assembly_all_pairs"}

    if not all_items:
        if extra_spec_args:
            p = subprocess.run(occt_cmd(DFA_SCRIPT, *extra_spec_args), env=occt_env(), capture_output=True, text=True)
            for ln in p.stdout.splitlines():
                print("  " + ln)
            ok_sp = p.returncode == 0
            if not ok_sp and p.stderr.strip():
                print("  STDERR:", p.stderr.strip()[:600])
            print(f"  -> GATE 2 VERDICT: {'PASS' if ok_sp else 'VETO'} (manifest vide, specs={bool(extra_spec_args)}, functional={bool(func_spec_path)})")
            return ok_sp, {"status": "PASS" if ok_sp else "VETO", "total": 0, "cached": 0, "functional_spec": func_spec_path}
        print("  [INFO] Manifeste DFA vide (0 contrôle).")
        return True, {"status": "PASS", "total": 0, "cached": 0}

    # Per-item cryptographic SHA-256 DFA cache (hashes auditor code + item JSON + EVERY referenced .step file!)
    dfa_cache_path = os.path.join(project_dir, ".cad_dfa_cache.json")
    dfa_cache = {}
    if use_cache and os.path.exists(dfa_cache_path):
        try:
            with open(dfa_cache_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                dfa_cache = loaded
        except Exception:
            dfa_cache = {}

    dfa_code_sha = sha256_file(DFA_SCRIPT) if os.path.exists(DFA_SCRIPT) else ""
    if os.path.exists(OCCT_BACKEND):
        dfa_code_sha += ":" + sha256_file(OCCT_BACKEND)

    default_hw_steps = data.get("assembly_hardware_steps") or []

    # Anti-loophole assembly hardware presence coverage check:
    # Prevents certifying a full assembly with virtual DFA cylinders while screws/nuts are missing from the final .sc/.step!
    if require_dfa and filtered_data.get("joints"):
        missing_hw_joints = [
            j.get("id", "?")
            for j in filtered_data["joints"]
            if not j.get("hardware_presence_exempt", False)
            and not j.get("assembly_hardware_steps")
            and not default_hw_steps
        ]
        if missing_hw_joints:
            sample = ", ".join(missing_hw_joints[:5]) + (f" (+{len(missing_hw_joints) - 5})" if len(missing_hw_joints) > 5 else "")
            total_manifest_joints = len(data.get("joints", []))
            is_full_delivery = (not joint_filter) or (
                total_manifest_joints >= 2 and len(filtered_data["joints"]) >= total_manifest_joints
            )
            if is_full_delivery:
                print(
                    f"  [VETO] MISSING_ASSEMBLY_HARDWARE_COVERAGE: {len(missing_hw_joints)}/{len(filtered_data['joints'])} "
                    f"joint(s) sans vérification 3D des vis/écrous dans l'assemblage ({sample}) !"
                )
                print(
                    "         Déclarez `\"assembly_hardware_steps\": [\"<visserie_ou_assemblage>.step\"]` à la racine de "
                    "`dfa_joints_manifest.json` (ou par joint) pour prouver par OCCT que 100 % des vis et écrous existent dans "
                    "l'assemblage livré (ou `\"hardware_presence_exempt\": true` si joint hors assemblage)."
                )
                return False, {
                    "status": "VETO",
                    "reason": "missing_assembly_hardware_coverage",
                    "missing_hw_joints": missing_hw_joints,
                }
            else:
                print(
                    f"  [WARN-ASSEMBLY-HW] {len(missing_hw_joints)}/{len(filtered_data['joints'])} joint(s) filtré(s) "
                    f"sans `assembly_hardware_steps` ({sample}) — obligatoire avant certification finale complète!"
                )

    file_sha_memo = {}
    pending_items = []
    cached_hits = 0
    for kind, item in all_items:
        item_id = f"{kind}:{item.get('id', '')}"
        cache_item = item
        if kind == "joints" and default_hw_steps and item.get("assembly_hardware_steps") is None:
            cache_item = {**item, "assembly_hardware_steps": default_hw_steps}
        ckey = _dfa_item_cache_key(project_dir, kind, cache_item, dfa_code_sha, file_sha_memo) if use_cache else None
        if use_cache and ckey and dfa_cache.get(item_id) == ckey:
            cached_hits += 1
        else:
            pending_items.append((kind, item, item_id, ckey))

    if cached_hits > 0:
        print(f"  [CACHE SHA-256 DFA] {cached_hits}/{len(all_items)} contrôle(s) inchangé(s) validé(s) via cache SHA-256 ; {len(pending_items)} à auditer.")

    if not pending_items:
        if extra_spec_args:
            p = subprocess.run(occt_cmd(DFA_SCRIPT, *extra_spec_args), env=occt_env(), capture_output=True, text=True)
            for ln in p.stdout.splitlines():
                print("  " + ln)
            if p.returncode != 0:
                if p.stderr.strip():
                    print("  STDERR:", p.stderr.strip()[:600])
                print(f"  -> GATE 2 VERDICT: VETO (specs check failed, rc={p.returncode})")
                return False, {"status": "VETO", "total": len(all_items), "cached": cached_hits, "audited": 0, "reason": "spec_check_veto", "functional_spec": func_spec_path}
        print(f"  -> GATE 2 VERDICT: PASS ({len(all_items)}/{len(all_items)} PASS, {cached_hits} cache SHA-256, functional={bool(func_spec_path)})")
        return True, {"status": "PASS", "total": len(all_items), "cached": cached_hits, "audited": 0, "functional_spec": func_spec_path}

    # Expand large assembly_all_pairs items into parallel round-robin pair slices when multi-core jobs >= 2
    # so a single 500-pair full-drone all-pairs audit runs ~4-6x faster across available CPU cores!
    max_jobs = min(10, max(1, int(dfa_jobs)))
    work_units = []
    expected_sub_counts = {}
    for kind, item, item_id, ckey in pending_items:
        if (
            kind == "assembly_all_pairs"
            and max_jobs >= 2
            and len(item.get("components", [])) >= 6
            and "pair_shard_count" not in item
        ):
            k_slices = min(max_jobs, 6)
            expected_sub_counts[item_id] = k_slices
            for s_idx in range(k_slices):
                sliced = {**item, "pair_shard_index": s_idx, "pair_shard_count": k_slices}
                work_units.append((kind, sliced, item_id, ckey))
        else:
            expected_sub_counts[item_id] = 1
            work_units.append((kind, item, item_id, ckey))

    n_shards = min(max_jobs, len(work_units)) if len(work_units) >= 2 else 1
    shards = [{"joints": [], "subassembly_sweeps": [], "mechanism_chains": [], "assembly_all_pairs": [], "harness_connector_sweeps": [], **({"assembly_hardware_steps": default_hw_steps} if default_hw_steps else {})} for _ in range(n_shards)]
    shard_meta = [[] for _ in range(n_shards)]
    for idx, (kind, item, item_id, ckey) in enumerate(work_units):
        si = idx % n_shards
        shards[si][kind].append(item)
        shard_meta[si].append((item_id, ckey))

    if n_shards > 1:
        print(f"  [PARALLEL DFA] {len(pending_items)} contrôle(s) ({len(work_units)} tranches) répartis sur {n_shards} workers OCCT ({'pure-OCP' if _use_pure_occt() else 'fallback'})")

    def _run_shard(si, sdata):
        sp_path = os.path.join(project_dir, f".tmp_dfa_shard_{si}_{os.getpid()}.json")
        out_path = os.path.join(project_dir, f".tmp_dfa_out_{si}_{os.getpid()}.json")
        with open(sp_path, "w", encoding="utf-8") as f:
            json.dump(sdata, f)
        try:
            cmd = occt_cmd(DFA_SCRIPT, "--manifest", sp_path, "--json", out_path)
            if si == 0 and extra_spec_args:
                cmd.extend(extra_spec_args)
            p = subprocess.run(cmd, env=occt_env(), capture_output=True, text=True)
            passed_ids = set()
            if os.path.exists(out_path):
                try:
                    with open(out_path, "r", encoding="utf-8") as rf:
                        rep = json.load(rf)
                    for rkey, kind in (
                        ("results", "joints"),
                        ("subassembly_sweeps", "subassembly_sweeps"),
                        ("mechanism_chains", "mechanism_chains"),
                        ("assembly_all_pairs", "assembly_all_pairs"),
                        ("harness_connector_sweeps", "harness_connector_sweeps"),
                    ):
                        for entry in rep.get(rkey, []):
                            if entry.get("verdict") == "PASS":
                                passed_ids.add(f"{kind}:{entry.get('id', '')}")
                except Exception:
                    pass
            return si, p.returncode, p.stdout, p.stderr, passed_ids
        finally:
            for tp in (sp_path, out_path):
                if os.path.exists(tp):
                    os.remove(tp)

    shard_res = []
    if n_shards == 1:
        shard_res.append(_run_shard(0, shards[0]))
    else:
        with ThreadPoolExecutor(max_workers=n_shards) as ex:
            futs = [ex.submit(_run_shard, i, s) for i, s in enumerate(shards)]
            for f in as_completed(futs):
                shard_res.append(f.result())

    shard_res.sort(key=lambda x: x[0])
    ok = True
    cache_dirty = False
    pass_counts = {}
    ckey_by_id = {}
    for si, rc, out, err_s, passed_ids in shard_res:
        for ln in out.splitlines():
            print("  " + ln)
        if use_cache:
            for item_id, ckey in shard_meta[si]:
                if ckey and (rc == 0 or item_id in passed_ids):
                    pass_counts[item_id] = pass_counts.get(item_id, 0) + 1
                    ckey_by_id[item_id] = ckey
        if rc != 0:
            ok = False
            if err_s.strip():
                print(f"  STDERR[shard {si}]:", err_s.strip()[:600])

    if use_cache:
        for item_id, cnt in pass_counts.items():
            if cnt >= expected_sub_counts.get(item_id, 1):
                dfa_cache[item_id] = ckey_by_id[item_id]
                cache_dirty = True

    if use_cache and cache_dirty:
        try:
            with open(dfa_cache_path, "w", encoding="utf-8") as f:
                json.dump(dfa_cache, f, indent=2, sort_keys=True)
        except Exception:
            pass

    print(f"  -> GATE 2 VERDICT: {'PASS' if ok else 'VETO'} ({len(all_items)} contrôles, {cached_hits} cache SHA-256, {len(pending_items)} audités, functional={bool(func_spec_path)})")
    return ok, {"status": "PASS" if ok else "VETO", "shards": n_shards, "total": len(all_items), "cached": cached_hits, "audited": len(pending_items), "functional_spec": func_spec_path}


def run_cots_gate(project_dir):
    print("\n=== [GATE 3/4] COTS Anti-Hallucination Passport ===")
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

    p = subprocess.run(occt_cmd(COTS_SCRIPT, cots_dir, "--manifest", cots_manifest, "--check-bbox"), env=occt_env(), capture_output=True, text=True)
    lines = p.stdout.splitlines()
    veto_lines = [ln for ln in lines if any(tok in ln.upper() for tok in ("[VETO]", "[FAIL]", "ERROR", "MISSING", "MISMATCH"))]
    shown = set()
    for ln in veto_lines[:30]:
        print("  " + ln)
        shown.add(ln)
    if len(veto_lines) > 30:
        print(f"  ... (+{len(veto_lines) - 30} autre(s) ligne(s) VETO)")
    for ln in lines[-10:]:
        if ln not in shown:
            print("  " + ln)
    if p.returncode != 0 and p.stderr.strip():
        print("  STDERR:", p.stderr.strip()[:600])
    ok = p.returncode == 0
    print(f"  -> GATE 3 VERDICT: {'PASS' if ok else 'VETO'}")
    return ok, {"status": "PASS" if ok else "VETO", "rc": p.returncode, "veto_count": len(veto_lines)}


def inspect_sc_quality(sc_path, parts_count=None):
    """
    Inspect a native SolidCraft `.sc` file (JSON or ZIP) in < 50 ms (v2.4.0):
      - Excludes healthy finishing & reference features (`fillet`, `chamfer`, `construction_plane`,
        `construction_axis`, `construction_point`, `datum*`) from the anti-patch structural counter!
      - Evaluates budget PER PART (`structural_per_part = structural_features / parts_in_sc`) so
        multi-body Master-Body Split files (e.g. 4 parts in 1 `.sc`) have dissociated per-part counters
        instead of sharing one cramped cap!
      - Keeps strict semantic anti-patch checks (`raw_boxes`, `patch_named`, `excess_fix`, `unconstrained`).
    """
    if not sc_path or not os.path.exists(sc_path):
        return None
    try:
        data = None
        detached_split_bodies = []
        if zipfile.is_zipfile(sc_path):
            with zipfile.ZipFile(sc_path, "r") as zf:
                znames = zf.namelist()
                for nm in znames:
                    if nm.endswith(".json") and ("timeline" in nm.lower() or "design" in nm.lower() or "document" in nm.lower() or nm == "model.json"):
                        try:
                            data = json.loads(zf.read(nm).decode("utf-8", errors="ignore"))
                            if isinstance(data, dict) and any(k in data for k in ("timeline", "features", "operations")):
                                break
                        except Exception:
                            continue
                # Catch silently detached/split orphan bodies (`<BodyName> (1)`) in SolidCraft's evaluated cache/model.json
                # even when `body.export` silently drops them from the exported single-solid `.step`!
                if "cache/model.json" in znames:
                    try:
                        cm = json.loads(zf.read("cache/model.json").decode("utf-8", errors="ignore"))
                        mdl = cm.get("model") if isinstance(cm, dict) else None
                        if isinstance(mdl, dict):
                            st = mdl.get("states") or []
                            mb = mdl.get("model_bodies") or []
                            last_st = st[-1] if st and isinstance(st[-1], dict) else {}
                            dup_re = re.compile(r"\s+\(\d+\)$")
                            for b_ref in (last_st.get("bodies") or []):
                                b_idx = b_ref[0] if isinstance(b_ref, list) and b_ref else (b_ref if isinstance(b_ref, int) else None)
                                if isinstance(b_idx, int) and 0 <= b_idx < len(mb) and isinstance(mb[b_idx], dict):
                                    bn = str(mb[b_idx].get("name") or "")
                                    if dup_re.search(bn):
                                        detached_split_bodies.append(bn)
                    except Exception:
                        pass
        else:
            with open(sc_path, "r", encoding="utf-8", errors="ignore") as f:
                raw = f.read()
            data, _ = json.JSONDecoder().raw_decode(raw.lstrip())
        if not isinstance(data, dict):
            return None
        entries = None
        for k in ("timeline", "features", "operations"):
            v = data.get(k)
            if isinstance(v, list):
                entries = v
                break
            if isinstance(v, dict) and isinstance(v.get("entries"), list):
                entries = v["entries"]
                break
        if entries is None:
            return None
        active = [x for x in entries if not (isinstance(x, dict) and x.get("suppressed"))]
        sketches = 0
        master_sketches = 0
        lofts = 0
        raw_boxes = 0
        patch_named = 0
        finish_features = 0
        construction_features = 0
        split_features = 0
        excess_fix = []
        unconstrained = []
        dof_open = []
        seen_cuts = 0
        late_joins_after_cuts = []
        zone_cut_counts = {}
        patch_re = re.compile(r"(?:^|_)(?:fix|patch|tweak|hack|bandaid|shim)(?:_|\d|$)", re.IGNORECASE)
        zone_re = re.compile(r"\b(bay|servo|hatch|trappe|pocket|slot|notch|rail|baie|berceau|cavity|mount|boss|housing)\b", re.IGNORECASE)
        fastener_join_re = re.compile(r"(?:^|_)(?:vis|screw|bolt|nut|ecrou|washer|rondelle|head|headbase|headdome|tete|dome|shank|thread|filet|pin|axe|bearing|roulement)(?:_|\d|$)", re.IGNORECASE)
        two_dof_cstr = {"coincident", "concentric", "midpoint", "symmetry", "symmetric", "collinear", "fix", "fixed"}
        finish_types = {"fillet", "chamfer", "edge_blend", "blend", "draft", "variable_fillet", "face_fillet"}
        constr_types = {
            "construction_plane", "construction_axis", "construction_point",
            "datum_plane", "datum_axis", "datum_point", "plane", "axis", "point", "coordinate_system",
        }
        split_types = {"split", "solid_split", "body_split", "split_body"}
        total_active = len(active)
        for idx_f, feat in enumerate(active):
            if not isinstance(feat, dict):
                continue
            ftype = str(feat.get("type") or feat.get("kind") or feat.get("featureType") or "").lower().strip()
            if not ftype:
                # SolidCraft document.json often stores the feature kind as a dict key (`fillet`, `chamfer`, `construction_plane`, `loft`, ...)
                for fk in feat.keys():
                    if fk not in ("id", "name", "suppressed", "visible", "color", "metadata", "tags"):
                        ftype = str(fk).lower().strip()
                        break
            fname = str(feat.get("name") or feat.get("id") or "")
            fn_low = fname.lower()
            if ftype in finish_types or any(ft in ftype for ft in ("fillet", "chamfer")):
                finish_features += 1
            elif ftype in constr_types or ftype.startswith("construction_") or ftype.startswith("datum_"):
                construction_features += 1
            elif ftype in split_types:
                split_features += 1

            # Detect Cut -> Join -> Cut late rework ("machete chopping")
            op_str = str(feat.get("operation") or (feat.get("extrude") or {}).get("operation") if isinstance(feat.get("extrude"), dict) else "").lower()
            is_cut_feat = (op_str == "cut") or fn_low.startswith("cut_") or "_cut_" in fn_low or fn_low.endswith("_cut")
            is_join_feat = (op_str == "join") or fn_low.startswith("join_") or "_boss" in fn_low
            if is_cut_feat:
                seen_cuts += 1
                tokens_z = re.split(r"[^a-z0-9]+", fn_low)
                for zt in set(tokens_z):
                    if zone_re.fullmatch(zt):
                        zone_cut_counts[zt] = zone_cut_counts.get(zt, 0) + 1
            elif is_join_feat and not fastener_join_re.search(fname) and seen_cuts >= 10 and total_active >= 25 and idx_f >= int(0.70 * total_active):
                late_joins_after_cuts.append(fname)

            if ftype == "loft":
                lofts += 1
            elif ftype == "box":
                raw_boxes += 1
            if patch_re.search(fname):
                patch_named += 1
            sk = feat.get("sketch")
            if not isinstance(sk, dict):
                continue
            sketches += 1
            sname = fname or f"sketch_{sketches}"
            if sname.upper().startswith("MS"):
                master_sketches += 1
            pts = sk.get("points") or []
            crv = sk.get("curves") or []
            cstr = sk.get("constraints") or []
            fix_pts = sum(1 for pt in pts if isinstance(pt, dict) and pt.get("fixed"))
            fix_cstr = sum(1 for c in cstr if isinstance(c, dict) and str(c.get("type", "")).lower() in ("fix", "fixed"))
            if fix_pts > 1 or fix_cstr > 0:
                excess_fix.append((sname, fix_pts, fix_cstr))
            real_crv = [c for c in crv if not (isinstance(c, dict) and c.get("construction"))]
            if len(real_crv) >= 1 and len(cstr) == 0:
                unconstrained.append((sname, len(real_crv)))
            sk_dof = sk.get("dof")
            if isinstance(sk_dof, (int, float)) and sk_dof > 0:
                dof_open.append((sname, int(sk_dof)))
            elif len(cstr) > 0:
                # Exact structural 2D DOF check for native SolidCraft sketches (which omit `dof` in JSON):
                # vars = 2*nonfix_pts + circles - arcs (arc center/start/end shares 1 implicit equal-radius equation)
                nonfix_pts = sum(1 for pt in pts if isinstance(pt, dict) and not pt.get("fixed"))
                if nonfix_pts > 0:
                    n_circ = sum(1 for c in crv if isinstance(c, dict) and c.get("type") == "circle")
                    n_arc = sum(1 for c in crv if isinstance(c, dict) and c.get("type") == "arc")
                    rem_dof = sum(
                        2 if str(k.get("type", "")).lower() in two_dof_cstr else 1
                        for k in cstr if isinstance(k, dict)
                    )
                    est_dof = max(0, (2 * nonfix_pts + n_circ - n_arc) - rem_dof)
                    if est_dof > 0:
                        dof_open.append((sname, int(est_dof)))

        machete_zone_overcuts = {k: v for k, v in zone_cut_counts.items() if v >= 6}
        constrained_ratio = round(100.0 * (sketches - len(unconstrained)) / float(sketches), 1) if sketches > 0 else 100.0
        structural_features = max(0, len(active) - finish_features - construction_features)
        detected_parts = 1
        bodies = data.get("bodies")
        if isinstance(bodies, list) and len(bodies) > 1:
            detected_parts = len(bodies)
        elif split_features > 0:
            detected_parts = 1 + split_features
        effective_parts = max(1, int(parts_count) if parts_count is not None else detected_parts)
        structural_per_part = round(structural_features / float(effective_parts), 1)
        is_complex_aero = (lofts >= 2) or (master_sketches >= 4)
        max_per_part = 160 if is_complex_aero else 100
        return {
            "features": len(active),
            "structural_features": structural_features,
            "finish_features": finish_features,
            "construction_features": construction_features,
            "parts_in_sc": effective_parts,
            "structural_per_part": structural_per_part,
            "sketches": sketches,
            "master_sketches": master_sketches,
            "constrained_sketch_pct": constrained_ratio,
            "lofts": lofts,
            "raw_boxes": raw_boxes,
            "patch_named": patch_named,
            "late_joins_after_cuts": late_joins_after_cuts,
            "machete_zone_overcuts": machete_zone_overcuts,
            "complexity_tier": "complex_aero" if is_complex_aero else "standard",
            "recommended_max_per_part": max_per_part,
            "recommended_max_features": max_per_part * effective_parts,
            "excess_fix": excess_fix,
            "unconstrained": unconstrained,
            "dof_open": dof_open,
            "detached_split_bodies": detached_split_bodies,
        }
    except Exception:
        return None


def inspect_sc_feature_count(sc_path):
    """Count active timeline features in a native SolidCraft `.sc` file (JSON or ZIP) in < 50 ms."""
    q = inspect_sc_quality(sc_path)
    return q["features"] if isinstance(q, dict) else None


def _audit_part_sc_quality(project_dir, part, sc_parts_counts, rec=None, allow_stem_lookup=False):
    """Run executable `.sc` semantic anti-patch & 0-DOF sketch hygiene checks for a single part."""
    errs = []
    sc_rel = part.get("sc_file") or part.get("native_sc") or (rec.get("sc_file") if isinstance(rec, dict) else None)
    sc_abs = None
    if sc_rel:
        sc_abs = os.path.abspath(sc_rel if os.path.isabs(sc_rel) else os.path.join(project_dir, sc_rel))
    elif allow_stem_lookup:
        stem = os.path.splitext(os.path.basename(str(part.get("step_file") or "")))[0]
        if stem:
            cand = os.path.abspath(os.path.join(project_dir, f"{stem}.sc"))
            if os.path.isfile(cand):
                sc_abs = cand
    if not sc_abs:
        return errs
    shared_n = max(sc_parts_counts.get(sc_abs, 1), int(part.get("parts_in_sc") or 1))
    sc_q = inspect_sc_quality(sc_abs, parts_count=shared_n if shared_n > 1 else None)
    if not isinstance(sc_q, dict):
        return errs
    struct_cnt = sc_q.get("structural_features", sc_q["features"])
    per_part = sc_q.get("structural_per_part", float(struct_cnt))
    n_sc_parts = sc_q.get("parts_in_sc", 1)
    max_per_part = int(part.get("max_features") or sc_q.get("recommended_max_per_part", 100))
    if per_part > max_per_part:
        errs.append(
            f"TIMELINE_BLOAT_EXCEEDED ({struct_cnt} structural features / {n_sc_parts} pièce(s) = {per_part}/pièce > {max_per_part}/pièce "
            f"[{sc_q.get('complexity_tier','standard')}] ; congés/chanfreins={sc_q.get('finish_features',0)} & plans={sc_q.get('construction_features',0)} exclus — "
            "simplifier le Master Sketch ou dissocier la pièce en plusieurs pièces simples !)"
        )
    if sc_q.get("raw_boxes", 0) >= 8 or sc_q.get("patch_named", 0) >= 4:
        errs.append(f"LATE_PATCH_BOX_PILEUP (raw_boxes={sc_q.get('raw_boxes',0)}, patch_named={sc_q.get('patch_named',0)} — eliminate ad-hoc patch cuts/boxes!)")
    if sc_q.get("late_joins_after_cuts") or sc_q.get("machete_zone_overcuts"):
        errs.append(
            f"TIMELINE_MACHETE_REWORK (late_joins={sc_q.get('late_joins_after_cuts', [])[:3]}, "
            f"zone_overcuts={sc_q.get('machete_zone_overcuts', {})} — ZÉRO LEGACY : repartir proprement DE ZÉRO en Top-Down avec des features simples !)"
        )
    if sc_q["excess_fix"]:
        sample = ", ".join(f"{n}(fix={fp}+{fc})" for n, fp, fc in sc_q["excess_fix"][:3])
        errs.append(f"SKETCH_EXCESS_FIXED_ENTITIES ({len(sc_q['excess_fix'])} sketch(es) with Fix hors origine: {sample})")
    if sc_q["unconstrained"]:
        sample = ", ".join(f"{n}({k} crv, cstr=0)" for n, k in sc_q["unconstrained"][:4])
        errs.append(
            f"UNCONSTRAINED_SKETCH ({len(sc_q['unconstrained'])}/{sc_q['sketches']} esquisse(s) sans contraintes, "
            f"taux={sc_q.get('constrained_sketch_pct', 0)}% : {sample} — TOUTES les esquisses doivent être 100 % contraintes, zéro exception legacy !)"
        )
    if sc_q.get("dof_open"):
        sample = ", ".join(f"{n}(dof={d})" for n, d in sc_q["dof_open"][:4])
        errs.append(f"SKETCH_OPEN_DOF ({sample} — 0 DOF exigé sur toutes les esquisses !)")
    if sc_q.get("detached_split_bodies"):
        sample = ", ".join(sc_q["detached_split_bodies"][:4])
        errs.append(
            f"SC_DETACHED_SPLIT_BODIES ({len(sc_q['detached_split_bodies'])} corps détaché(s)/orphelin(s) dans .sc : {sample} — "
            "ancrer/fusionner dans le solide principal, 0 fragment omis à l'export STEP !)"
        )
    return errs


def run_pre_finish_sc_gate(project_dir, audited_parts):
    """Run CFA / 0-DOF / anti-patch `.sc` hygiene checks in pre-finish Vulkan review mode (no ledger / #17 / #18 required)."""
    print("\n=== [GATE 4/4] Pre-Finish `.sc` Hygiene / 0-DOF Check (Vulkan Review Scoped — no #17/#18 required) ===")
    sc_parts_counts = {}
    plan_file = os.path.join(project_dir, "print_manufacturing_plan.json")
    all_plan_parts = audited_parts or []
    if os.path.exists(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as pf:
                all_plan_parts = json.load(pf).get("parts", all_plan_parts)
        except Exception:
            pass
    for pp in all_plan_parts:
        srel = pp.get("sc_file") or pp.get("native_sc")
        if srel:
            sabs = os.path.abspath(srel if os.path.isabs(srel) else os.path.join(project_dir, srel))
            sc_parts_counts[sabs] = sc_parts_counts.get(sabs, 0) + 1
    passed, failed = 0, []
    for part in (audited_parts or []):
        pid = part["part_id"]
        errs = _audit_part_sc_quality(project_dir, part, sc_parts_counts, allow_stem_lookup=True)
        if errs:
            failed.append({"part_id": pid, "errors": errs})
            print(f"  [VETO] {pid:42s} | {', '.join(errs)}")
        else:
            passed += 1
            print(f"  [PASS] {pid:42s} | pre_finish (.sc 0-DOF / anti-patch OK)")
    ok = len(failed) == 0
    print(f"  -> GATE 4 VERDICT: {'PASS' if ok else 'VETO'} ({passed}/{len(audited_parts or [])} PASS, {len(failed)} VETO, mode=PRE_FINISH)")
    return ok, {"status": "PASS" if ok else "VETO", "mode": "PRE_FINISH", "passed": passed, "total": len(audited_parts or []), "failed": failed}


def run_review_ledger_gate(project_dir, audited_parts, require_reviews=False, fast_track=False):
    ledger_path = os.path.join(project_dir, "cad_review_ledger.json")
    mode_label = "FAST-TRACK RETOUCHE" if fast_track else "FULL"
    print(f"\n=== [GATE 4/4] Independent Review & Anti-Patch Ledger ({mode_label}, SHA-256 Bound) ===")
    if not require_reviews and not fast_track:
        print("  [SKIP] Mode sans --require-reviews ni --fast-track (OBLIGATOIRE avant toute livraison / ouverture SolidCraft !).")
        return True, {"status": "SKIPPED"}
    if not os.path.exists(ledger_path):
        print(f"  [VETO] Registre de revues obligatoire manquant : {ledger_path}")
        return False, {"status": "VETO", "reason": "missing cad_review_ledger.json"}

    with open(ledger_path, "r", encoding="utf-8") as f:
        ledger = json.load(f)
    if not isinstance(ledger, dict):
        print(f"  [VETO] Registre de revues invalide (objet JSON attendu) : {ledger_path}")
        return False, {"status": "VETO", "reason": "invalid cad_review_ledger.json (expected object)"}
    raw_parts = ledger.get("parts")
    entries = raw_parts if isinstance(raw_parts, dict) else {}
    top_retro = ledger.get("retrospective", {}) if isinstance(ledger.get("retrospective"), dict) else {}

    # Count how many distinct plan parts share the same `.sc` file (Master-Body Split -> 1 counter per part!)
    sc_parts_counts = {}
    plan_file = os.path.join(project_dir, "print_manufacturing_plan.json")
    all_plan_parts = audited_parts or []
    if os.path.exists(plan_file):
        try:
            with open(plan_file, "r", encoding="utf-8") as pf:
                loaded_plan = json.load(pf)
                if isinstance(loaded_plan, dict) and isinstance(loaded_plan.get("parts"), list):
                    all_plan_parts = loaded_plan["parts"]
        except Exception:
            pass
    for pp in all_plan_parts:
        if not isinstance(pp, dict):
            continue
        _ent = entries.get(pp.get("part_id", ""))
        srel = pp.get("sc_file") or (_ent.get("sc_file") if isinstance(_ent, dict) else None)
        if srel:
            sabs = os.path.abspath(srel if os.path.isabs(srel) else os.path.join(project_dir, srel))
            sc_parts_counts[sabs] = sc_parts_counts.get(sabs, 0) + 1

    passed, failed = 0, []
    for part in (audited_parts or []):
        pid = part["part_id"]
        sp = os.path.join(project_dir, part["step_file"])
        errs = []
        if not os.path.exists(sp):
            errs.append("STEP_MISSING")
        else:
            cur_sha = sha256_file(sp)
            rec = entries.get(pid)
            if not isinstance(rec, dict) or not rec:
                errs.append("NO_LEDGER_ENTRY")
            else:
                if rec.get("step_sha256") != cur_sha:
                    errs.append(f"STALE_RECEIPT (ledger={str(rec.get('step_sha256'))[:12]} != current={cur_sha[:12]})")

                # 1. Change Gate (Porte A + B — mandatory in full mode)
                if not fast_track:
                    raw_cg = rec.get("change_gate")
                    if not isinstance(raw_cg, dict):
                        errs.append("MISSING_REVIEW:change_gate")
                    cg = raw_cg if isinstance(raw_cg, dict) else {}
                    if cg.get("verdict") != "PASS":
                        errs.append("CHANGE_GATE_NOT_PASS")
                    if not cg.get("root_cause_not_patch", False):
                        errs.append("CHANGE_GATE_MISSING_ROOT_CAUSE_CHECK")
                    if not cg.get("rebuilt_from_base", False):
                        errs.append("CHANGE_GATE_NOT_REBUILT_FROM_BASE")
                    if cg.get("kinematic_axis_aligned") is False and not cg.get("skew_justification"):
                        errs.append("UNJUSTIFIED_KINEMATIC_SKEW")

                # 1b. Executable `.sc` Semantic Anti-Patch & Sketch Hygiene Audit (v2.4.0:
                #     1 counter = 1 part, fillets/chamfers/construction_planes EXCLUDED from structural cap!)
                errs.extend(_audit_part_sc_quality(project_dir, part, sc_parts_counts, rec=rec))

                # 2. Visual / Surface Audit (mandatory in BOTH full AND fast-track; skipped ONLY if internal_hidden=true)
                if not part.get("internal_hidden", False):
                    raw_vs = rec.get("visual_surface")
                    if not isinstance(raw_vs, dict):
                        errs.append("MISSING_REVIEW:visual_surface")
                    vs = raw_vs if isinstance(raw_vs, dict) else {}
                    if vs.get("verdict") != "PASS":
                        errs.append("VISUAL_SURFACE_NOT_PASS")
                    if not vs.get("renders_inspected"):
                        errs.append("VISUAL_SURFACE_NO_RENDERS_CITED")

                # 3. Independent DFA Review (mandatory in full mode unless fastener_free=true)
                if not fast_track and not part.get("fastener_free", False):
                    raw_idfa = rec.get("independent_dfa")
                    if not isinstance(raw_idfa, dict):
                        errs.append("MISSING_REVIEW:independent_dfa")
                    idfa = raw_idfa if isinstance(raw_idfa, dict) else {}
                    if idfa.get("verdict") != "PASS":
                        errs.append("INDEPENDENT_DFA_NOT_PASS")
                    builder = str(rec.get("builder_agent") or "").strip()
                    reviewer = str(idfa.get("reviewer_agent") or "").strip()
                    if not reviewer or (builder and reviewer == builder):
                        errs.append("INDEPENDENT_DFA_SELF_APPROVED_OR_MISSING_REVIEWER")

                # 4. Agent #17 Retrospective Sign-Off (mandatory in BOTH full AND fast-track!)
                retro = rec.get("retrospective") if isinstance(rec.get("retrospective"), dict) else None
                if not retro and top_retro.get("verdict") in ("PASS", "PROPRE & PRÊT"):
                    # Allow top-level retrospective receipt if bound to this exact part SHA-256
                    top_hashes = top_retro.get("parts_sha256", {})
                    if isinstance(top_hashes, dict) and top_hashes.get(pid) == cur_sha:
                        retro = top_retro
                if not retro or retro.get("verdict") not in ("PASS", "PROPRE & PRÊT"):
                    errs.append("RETROSPECTIVE_AGENT17_NOT_PASS")
                else:
                    r_agent = str(retro.get("reviewer_agent") or "").strip()
                    if r_agent != "cad-workflow-retrospective":
                        errs.append("RETROSPECTIVE_WRONG_OR_MISSING_AGENT")

        if errs:
            failed.append({"part_id": pid, "errors": errs})
            print(f"  [VETO] {pid:42s} | {', '.join(errs)}")
        else:
            passed += 1
            tag = "visual + retrospective (Fast-Track SHA-256)" if fast_track else "change_gate + visual + independent_dfa + retrospective (SHA-256)"
            print(f"  [PASS] {pid:42s} | {tag}")

    ok = len(failed) == 0
    print(f"  -> GATE 4 VERDICT: {'PASS' if ok else 'VETO'} ({passed}/{len(audited_parts or [])} PASS, {len(failed)} VETO)")
    return ok, {"status": "PASS" if ok else "VETO", "mode": mode_label, "passed": passed, "total": len(audited_parts or []), "failed": failed}


def run_change_requests_gate(project_dir, scoped_parts=None, group_id=None):
    specs_root = cad_spec_manager.find_specs_root(project_dir)
    if not specs_root:
        return True, {"status": "SKIPPED_NO_SPECS"}
    label = f" — subassembly={group_id}" if group_id else ""
    print(f"\n=== [GATE CR] Spec Lock & Change Requests Verification (`specs/CHANGE_REQUESTS.json`{label}) ===")
    if scoped_parts is not None:
        scoped_names = set()
        if group_id:
            scoped_names.add(str(group_id).strip())
        for p in scoped_parts:
            if p.get("part_id"):
                scoped_names.add(str(p["part_id"]).strip())
            srel = str(p.get("step_file") or "").strip()
            if srel:
                bn = os.path.basename(srel)
                scoped_names.add(bn)
                stem = os.path.splitext(bn)[0]
                if stem:
                    scoped_names.add(stem)
        res = cad_spec_manager.check_workspace(specs_root, parts=scoped_names)
    else:
        res = cad_spec_manager.check_workspace(specs_root)
    summary = cad_spec_manager.format_check_summary(res)
    if res["ok"]:
        print(f"  [PASS] {summary}")
        return True, {"status": "PASS", "specs_root": specs_root, "total_tickets": res["total_tickets"], "scoped": bool(scoped_parts is not None)}
    print(f"  [VETO] {summary}")
    return False, {
        "status": "OPEN_CHANGE_REQUESTS_VETO",
        "specs_root": specs_root,
        "missing_specs": res.get("missing_specs", []),
        "open_tickets": res.get("open_tickets", []),
        "summary": summary,
    }


def _now_iso_utc():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def write_certification_receipt(project_dir, audited_parts, mode):
    cert_path = os.path.join(project_dir, ".cad_gates_certified.json")
    existing = {}
    if os.path.exists(cert_path):
        try:
            with open(cert_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = {}
    parts_map = existing.get("parts", {}) if isinstance(existing, dict) and isinstance(existing.get("parts"), dict) else {}
    sub_map = existing.get("subassemblies", {}) if isinstance(existing, dict) and isinstance(existing.get("subassemblies"), dict) else {}
    now = time.time()
    for part in (audited_parts or []):
        sp = os.path.abspath(os.path.join(project_dir, part["step_file"]))
        if os.path.exists(sp):
            parts_map[sp] = {
                "part_id": part["part_id"],
                "sha256": sha256_file(sp),
                "verdict": "PASS",
                "mode": mode,
                "internal_hidden": bool(part.get("internal_hidden", False)),
                "fastener_free": bool(part.get("fastener_free", False)),
                "certified_at": now,
            }
    payload = {
        "runner": "run_cad_gates.py",
        "version": "3.0.0",
        "project": os.path.abspath(project_dir),
        "updated_at": now,
        "parts": parts_map,
    }
    if sub_map:
        payload["subassemblies"] = sub_map
    with open(cert_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"  [CERT] Receipt SHA-256 écrit : {cert_path} ({len(audited_parts or [])} pièce(s))")


def write_subassembly_receipt(project_dir, group_id, audited_parts, mode, coupled_complete=True):
    """
    Write scoped subassembly certification under `.cad_gates_certified.json["subassemblies"][<group_id>]`
    WITHOUT modifying or faking the global `parts` certification map.
    """
    cert_path = os.path.join(project_dir, ".cad_gates_certified.json")
    existing = {}
    if os.path.exists(cert_path):
        try:
            with open(cert_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            existing = {}
    parts_map = existing.get("parts", {}) if isinstance(existing, dict) and isinstance(existing.get("parts"), dict) else {}
    sub_map = existing.get("subassemblies", {}) if isinstance(existing, dict) and isinstance(existing.get("subassemblies"), dict) else {}
    now = time.time()
    step_hashes = {}
    for part in (audited_parts or []):
        sp = os.path.abspath(os.path.join(project_dir, part["step_file"]))
        if os.path.exists(sp):
            step_hashes[os.path.basename(sp)] = sha256_file(sp)
    sub_map[group_id] = {
        "passed": True,
        "mode": mode,
        "parts": step_hashes,
        "coupled_complete": bool(coupled_complete),
        "timestamp": _now_iso_utc(),
    }
    payload = {
        "runner": "run_cad_gates.py",
        "version": "3.0.0",
        "project": os.path.abspath(project_dir),
        "updated_at": now,
        "parts": parts_map,
        "subassemblies": sub_map,
    }
    with open(cert_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"  [CERT-SUB] Sous-ensemble '{group_id}' certifié ({mode}, {len(step_hashes)} pièce(s), global intact) : {cert_path}")


def main():
    parser = argparse.ArgumentParser(description="CAD Engineering Studio Unified Gate Runner v3.0.0 (DFM + DFA + Captive-Nut + Functional Contracts + Final .sc Direct OCCT + COTS + CR Lock + Native .sc + Reviews + Fast-Track + Subassembly)")
    parser.add_argument("--project", required=True, help="Project root directory containing print_manufacturing_plan.json & dfa_joints_manifest.json")
    parser.add_argument("--final-sc", dest="final_sc", default=None, help="Optional final delivered .sc archive to audit directly via verify_final_sc.py (OCCT clashes, floating fasteners, hatch opening, SHA/spec integrity)")
    parser.add_argument("--parts", default=None, help="Optional comma-separated part_ids to filter Gates 1, 2 & 4")
    parser.add_argument("--subassembly", default=None, help="Optional subassembly group_id: audit ONLY this group + its coupled_parts and write .cad_gates_certified.json['subassemblies'][group_id] without touching global certification")
    parser.add_argument("--pre-finish", action="store_true", help="Pre-finish Vulkan review mode (used with --subassembly): checks DFM + CFA/.sc 0-DOF + DFA/OCCT + scoped CR without requiring Agent #17/#18 or review ledger")
    parser.add_argument("--require-dfa", action="store_true", help="VETO if dfa_joints_manifest.json is absent or an audited part has 0 DFA entries")
    parser.add_argument("--require-reviews", action="store_true", help="VETO if cad_review_ledger.json is missing, stale (SHA-256 mismatch), or lacks independent receipts + Agent #17")
    parser.add_argument("--strict-native", action="store_true", help="VETO if any printed/machined part in print_manufacturing_plan.json lacks a native .sc source file")
    parser.add_argument("--fast-track", action="store_true", help="Fast-Track Retouche Gate (~60 s on modified part(s)): DFM strict + SHA-256 visual_surface + Agent #17 retrospective")
    parser.add_argument("--jobs", type=int, default=smart_default_jobs(), help="Parallel workers for Gate 1 DFM & Gate 2 DFA shards (auto-scaled to CPU & MemAvailable, up to 12)")
    parser.add_argument("--no-cache", action="store_true", help="Disable SHA-256 DFM & DFA caches and force cold re-audit of all parts/joints")
    parser.add_argument("--skip-cots", action="store_true", help="Skip Gate 3 (COTS passport) during rapid non-COTS iterations")
    parser.add_argument("--print-hashes", action="store_true", help="Print current STEP SHA-256 hashes (standalone: print & exit 0; combined with --require-dfa/--require-reviews/--fast-track/--subassembly: run gates AND print hashes)")
    parser.add_argument("--json", dest="json_out", default=None, help="Optional JSON summary output path")
    args = parser.parse_args()

    project_dir = os.path.abspath(args.project)
    sub_group = args.subassembly.strip() if args.subassembly else None
    subassembly_ctx = None
    if sub_group:
        plan_path, all_parts, plan_err = load_plan_parts(project_dir, None)
        if plan_err:
            print(f"  [VETO] {plan_err}")
            sys.exit(2)
        parts, sub_group, sub_err = resolve_subassembly_parts(all_parts, sub_group, project_dir)
        if sub_err:
            print(f"  [VETO] {sub_err}")
            if args.json_out:
                with open(args.json_out, "w", encoding="utf-8") as f:
                    json.dump({"runner": "run_cad_gates.py", "version": "3.0.0", "project": project_dir, "subassembly": sub_group, "verdict": "VETO", "error": sub_err}, f, indent=2)
            sys.exit(2)
        part_filter = [p["part_id"] for p in parts]
        subassembly_ctx = {"group_id": sub_group, "all_parts": all_parts, "scoped_parts": parts}
    else:
        part_filter = [x.strip() for x in args.parts.split(",") if x.strip()] if args.parts else None
        plan_path, parts, plan_err = load_plan_parts(project_dir, part_filter)

    hashes_only = args.print_hashes and not (args.require_dfa or args.require_reviews or args.fast_track or sub_group or args.json_out)
    if hashes_only:
        if plan_err:
            print(f"ERROR: {plan_err}", file=sys.stderr)
            sys.exit(1)
        out = {}
        for part in parts:
            sp = os.path.join(project_dir, part["step_file"])
            out[part["part_id"]] = sha256_file(sp) if os.path.exists(sp) else "MISSING"
        print(json.dumps(out, indent=2))
        sys.exit(0)

    # Run Gates 1 (DFM parallel), 2 (DFA), and 3 (COTS) concurrently for 3x-4x speedup!
    with ThreadPoolExecutor(max_workers=3) as gate_ex:
        f1 = gate_ex.submit(run_dfm_gate, project_dir, plan_path, parts, plan_err, args.jobs, not args.no_cache)
        if args.fast_track and not args.require_dfa and not sub_group:
            f2 = None
            ok2, r2 = True, {"status": "SKIPPED_FAST_TRACK"}
        else:
            f2 = gate_ex.submit(run_dfa_gate, project_dir, parts, args.require_dfa, part_filter, args.jobs, not args.no_cache, subassembly_ctx)
        if args.skip_cots or (args.fast_track and not sub_group):
            f3 = None
            ok3, r3 = True, {"status": "SKIPPED"}
        else:
            f3 = gate_ex.submit(run_cots_gate, project_dir)

        ok1, r1 = f1.result()
        if f2 is not None:
            ok2, r2 = f2.result()
        if f3 is not None:
            ok3, r3 = f3.result()

    if sub_group and args.pre_finish and not args.require_reviews:
        ok4, r4 = run_pre_finish_sc_gate(project_dir, parts)
    else:
        ok4, r4 = run_review_ledger_gate(
            project_dir,
            parts,
            require_reviews=args.require_reviews,
            fast_track=args.fast_track and not args.require_reviews,
        )

    ok_cr, r_cr = run_change_requests_gate(project_dir, scoped_parts=parts if sub_group else None, group_id=sub_group)

    ok_fspec, r_fspec = run_functional_spec_path_gate(project_dir)

    if args.final_sc:
        ok_sc, r_sc = run_final_sc_gate(project_dir, args.final_sc)
    else:
        ok_sc, r_sc = True, {"status": "SKIPPED"}

    orphans, n_checked_native = audit_orphan_printed_steps(project_dir, parts)
    specs_root_present = cad_spec_manager.find_specs_root(project_dir) is not None
    ok_native = True
    r_native = {"status": "PASS", "checked": n_checked_native, "orphans": orphans}
    if orphans:
        sample = ", ".join(f"{o['part_id']}({o['expected_native_sc']})" for o in orphans[:6])
        if args.strict_native or specs_root_present:
            ok_native = False
            r_native["status"] = "ORPHAN_PRINTED_STEP_NO_NATIVE_SC"
            print(f"\n  [VETO] ORPHAN_PRINTED_STEP_NO_NATIVE_SC: {len(orphans)}/{n_checked_native} pièce(s) imprimée(s)/usinée(s) sans source .sc native : {sample}")
        else:
            r_native["status"] = "WARN"
            print(f"\n  [WARN] ORPHAN_PRINTED_STEP_NO_NATIVE_SC: {len(orphans)}/{n_checked_native} pièce(s) sans .sc native détectée : {sample} (utilisez --strict-native ou specs/ pour bloquer)")

    all_ok = ok1 and ok2 and ok3 and ok4 and ok_cr and ok_fspec and ok_sc and ok_native
    if all_ok and sub_group and parts:
        sub_mode = "full" if (args.require_reviews and not args.pre_finish) else "pre_finish"
        write_subassembly_receipt(project_dir, sub_group, parts, sub_mode, coupled_complete=True)
    elif all_ok and (args.require_reviews or args.fast_track) and parts:
        write_certification_receipt(project_dir, parts, "full" if args.require_reviews else "fast_track")

    summary = {
        "runner": "run_cad_gates.py",
        "version": "3.0.0",
        "project": project_dir,
        "verdict": "PASS" if all_ok else "VETO",
        "gates": {
            "dfm_v18": r1,
            "dfa_access_6dof": r2,
            "cots_passport": r3,
            "review_ledger": r4,
            "change_requests": r_cr,
            "functional_spec_paths": r_fspec,
            "final_sc": r_sc,
            "native_sc": r_native,
        },
    }
    if sub_group:
        summary["subassembly"] = sub_group
        summary["mode"] = "full" if (args.require_reviews and not args.pre_finish) else "pre_finish"
    if args.print_hashes and parts:
        hashes_out = {}
        for part in parts:
            sp = os.path.join(project_dir, part["step_file"])
            hashes_out[part["part_id"]] = sha256_file(sp) if os.path.exists(sp) else "MISSING"
        summary["step_sha256"] = hashes_out
        print("\n=== STEP SHA-256 HASHES ===")
        print(json.dumps(hashes_out, indent=2))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

    print("\n============================================================")
    print(f"UNIFIED CAD GATES VERDICT: {summary['verdict']} (DFM={r1['status']} | DFA={r2['status']} | COTS={r3['status']} | REVIEWS={r4['status']} | CR={r_cr['status']} | FSPEC={r_fspec['status']} | FINAL_SC={r_sc['status']} | NATIVE={r_native['status']})")
    if not all_ok:
        print("------------------------------------------------------------")
        print("[PROTOCOLE OBLIGATOIRE SUR VETO — ZÉRO COUP DE MACHETTE / CORRECTIF DU CORRECTIF]")
        print("  1. INTERDICTION d'ajouter un Cut/Join/Boss de rattrapage en bout de timeline.")
        print("  2. REMONTER EN TOP-DOWN (Porte A + 00_Master_Parameters.json + Master Sketches).")
        print("  3. NOMMER LA CAUSE ARCHITECTURALE RACINE qui a provoqué ce défaut.")
        print("  4. RETRAVAILLER L'ARCHITECTURE EN HAUT puis REDESCENDRE PROPREMENT DE ZÉRO (0 legacy, 100 % esquisses 0 DOF).")
    print("============================================================")
    sys.exit(0 if all_ok else 2)


if __name__ == "__main__":
    main()
