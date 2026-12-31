#!/usr/bin/env python3
"""
CAD Engineering Studio — Self-Learning Task Duration & ETA Estimator (v4.2.0)
=============================================================================
100 % generic, project-agnostic, zero-daemon, stdlib-only statistical estimator
that passively learns real execution times for each CAD engineering operation
typology from:
  1. Historical Antigravity transcripts (`bootstrap` — filters out human-wait
     idle gaps > 10 min so only active engineering execution time is learned!).
  2. Live passive `< 1 ms` append-only telemetry written automatically by
     `hooks/cad_workflow_guard.py` (when subagents finish) and
     `scripts/milestone_state.py` (when milestones verify DONE).

How predictions work (no wild guesses):
  - Classifies every task into 12 universal CAD typologies (`master_sketch`,
    `build_3d_simple`, `build_3d_complex`, `build_3d_aero`, `cots_reconstruction`,
    `harness_plumbing_3d`, `master_assembly`, `audit_dfm_dfa_gates`,
    `audit_visual_gate4`, `fem_cfd_sim`, `sla_slicing_pack`, `benchmark_prd_spec`).
  - Blends conservative engineering priors with recency-weighted empirical
    observations (EWMA + empirical P25/P50/P80 quantiles, Bayesian weight
    `w = n / (n + 2)` so real host measurements dominate as `n` grows).
  - Aggregates multi-step plans (`estimate --tasks ...` or `--state milestones.json`)
    using sum of medians + root-sum-square spread for realistic `[P25 – P80]`
    intervals and wall-clock completion ETA.

Usage:
  cad_eta_learner.py bootstrap [--brain-dir ~/.gemini/antigravity/brain] [--days 30]
  cad_eta_learner.py stats
  cad_eta_learner.py estimate --tasks build_3d_aero,master_assembly,audit_visual_gate4
  cad_eta_learner.py estimate --state /path/to/milestones_state.json
  cad_eta_learner.py record --category build_3d_aero --duration-sec 720 [--steps 65] [--model pro]
"""

import argparse
import datetime
import json
import math
import os
import pathlib
import re
import sys
import time


# Conservative cold-start engineering priors (seconds: p25, p50, p80) used only
# until real measurements accumulate (Bayesian blend w = n / (n + 2)).
CATEGORY_PRIORS_SEC = {
    "benchmark_prd_spec":  (180.0,  360.0,  600.0),
    "master_sketch":       (300.0,  600.0, 1080.0),
    "build_3d_simple":     (240.0,  480.0,  840.0),
    "build_3d_complex":    (480.0,  960.0, 1680.0),
    "build_3d_aero":       (720.0, 1500.0, 2700.0),
    "cots_reconstruction": (240.0,  480.0,  900.0),
    "harness_plumbing_3d": (480.0, 1020.0, 1800.0),
    "master_assembly":     (360.0,  780.0, 1440.0),
    "audit_dfm_dfa_gates": (120.0,  240.0,  480.0),
    "audit_visual_gate4":  (120.0,  240.0,  420.0),
    "fem_cfd_sim":         (480.0, 1080.0, 2100.0),
    "sla_slicing_pack":    (180.0,  360.0,  720.0),
}

CATEGORY_LABELS = {
    "benchmark_prd_spec":  "Benchmark / PRD / Contrats Phase 1",
    "master_sketch":       "Master Sketches SolidCraft (0 Fix / 0 DOF)",
    "build_3d_simple":     "Modélisation 3D Simple (trappe / pont / plaque CNC)",
    "build_3d_complex":    "Modélisation 3D Complexe (boîtier / réservoir / châssis)",
    "build_3d_aero":       "Modélisation 3D Surfacique / Aéro (lofts / treillis)",
    "cots_reconstruction": "Enquête Web + Reconstruction 3D COTS",
    "harness_plumbing_3d": "Faisceaux Câbles / Torsades / Durites 3D",
    "master_assembly":     "Assemblage Maître .sc + Visserie + Couleurs",
    "audit_dfm_dfa_gates": "Audits OCCT (DFM Slicer / DFA / run_cad_gates)",
    "audit_visual_gate4":  "Revues Indépendantes Gate 4 (Zébrure / Change-Gate / #17)",
    "fem_cfd_sim":         "Simulation Physique (FEM CalculiX / CFD OpenFOAM)",
    "sla_slicing_pack":    "Slicing SLA / Export Production",
}

# Max single-step idle gap counted as active work when parsing transcripts (filters human waits!)
MAX_ACTIVE_STEP_GAP_SEC = 600.0


def telemetry_path(custom_path=None):
    if custom_path:
        p = os.path.abspath(custom_path)
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        return p
    base = os.environ.get("PLUGIN_DATA")
    if not base:
        ag = os.path.expanduser("~/.gemini/antigravity/plugin_data/cad-engineering-studio")
        base = ag if os.path.isdir(os.path.dirname(ag)) else os.path.expanduser("~/.cache/cad-engineering-studio")
    tdir = os.path.join(base, "telemetry")
    os.makedirs(tdir, exist_ok=True)
    return os.path.join(tdir, "task_timings.jsonl")


def classify_operation(agent_type="", role_or_title="", complexity=""):
    """Deterministically map any CAD agent/role/milestone title to one of 12 generic typologies."""
    a = (agent_type or "").lower().strip().strip('"').strip("'")
    t = (role_or_title or "").lower().strip().strip('"').strip("'")
    c = (complexity or "").lower().strip().strip('"').strip("'")

    # 1. Exact CAD subagent TypeName routing (highest signal — never override with prompt noise)
    if "cad-architect-sketch" in a:
        return "master_sketch"
    if "cad-builder-cots" in a:
        return "cots_reconstruction"
    if "cad-builder-harness-plumbing" in a:
        return "harness_plumbing_3d"
    if "cad-expert-fem-thermal" in a or "cad-expert-aero-cfd" in a:
        return "fem_cfd_sim"
    if "cad-expert-sla-slicing" in a:
        return "sla_slicing_pack"
    if any(x in a for x in ("cad-expert-zebra-surface", "cad-architecture-change-gate", "cad-workflow-retrospective")):
        return "audit_visual_gate4"
    if any(x in a for x in ("cad-expert-materials-dfm", "cad-expert-dfa-assembly-bom", "cad-expert-fasteners-hardware", "cad-redteam-auditor")):
        return "audit_dfm_dfa_gates"
    if "cad-builder-industrial-finish" in a:
        return "build_3d_simple"
    if "cad-builder-classa-surface" in a:
        return "build_3d_aero"
    if "cad-builder-mechanical" in a:
        if any(k in t for k in ("assemblage", "assembly", "re-swap", "swap final", "j4.2")):
            return "master_assembly"
        if any(k in t for k in ("trappe", "pont", "bride", "plaque", "equerre", "équerre", "spacer", "bague", "capot", "corne", "cnc", "bracket", "clamp", "hatch")):
            return "build_3d_simple"
        if any(k in t for k in ("aile", "wing", "loft", "fuselage", "nacelle", "treillis", "lattice", "gouverne", "carénage", "carenage", "aero", "aéro")):
            return "build_3d_aero"
        return "build_3d_complex"

    # 2. Title / Role / Milestone-based classification (build/assembly intent BEFORE acceptance-criteria keywords)
    if any(k in t for k in ("master sketch", "mastersketch", "esquisse ma", "cp1")):
        return "master_sketch"
    if any(k in t for k in ("cots", "passeport", "roulement", "bearing", "servo cots")):
        return "cots_reconstruction"
    if any(k in t for k in ("faisceau", "cablage", "câblage", "harness", "durite", "ombilical", "torsad", "twist", "wiring", "plumbing")):
        return "harness_plumbing_3d"
    if any(k in t for k in ("openfoam", "calculix", "gmsh", "cfd", "fem", "thermique")):
        return "fem_cfd_sim"
    if any(k in t for k in ("slicing", "lychee", "ctb", "export prod")):
        return "sla_slicing_pack"
    if any(k in t for k in ("assemblage", "assembly", "re-swap", "swap final", "maître", "maitre", "j4.2")):
        return "master_assembly"

    # Explicit 3D build/refactor tasks must NEVER be misrouted to `audit_dfm_dfa_gates`
    # just because their title lists an acceptance criterion like "(DFM v2.0 RC=0)"!
    is_build_task = (
        c == "complex_aero"
        or any(k in t for k in ("refonte", "rebuild", "modélis", "modelis", "build", "natif solidcraft", "conception 3d", "j3."))
    )
    if not is_build_task:
        if any(k in t for k in ("zebra", "zébrure", "change-gate", "change_gate", "retrospective", "rétrospective", "agent #17", "gate 4", "visuel", "visual", "zoom", "audit png", "j5")):
            return "audit_visual_gate4"
        if any(k in t for k in ("dfm", "dfa", "run_cad_gates", "certification", "slicer", "sweep", "occt", "clash", "interference", "audit", "forensic", "forensique")):
            return "audit_dfm_dfa_gates"

    if c == "complex_aero" or any(
        k in t for k in ("aile", "wing", "loft", "fuselage", "nacelle", "treillis", "lattice", "gouverne", "carénage", "carenage", "class-a", "classa", "aero", "aéro")
    ):
        return "build_3d_aero"
    if any(k in t for k in ("trappe", "pont", "bride", "plaque", "equerre", "équerre", "spacer", "bague", "capot", "corne", "cnc", "2d", "bracket", "clamp", "hatch")):
        return "build_3d_simple"
    if any(k in t for k in ("prd", "spec", "benchmark", "contrat", "contract", "tda", "jalon 1", "j1")):
        return "benchmark_prd_spec"
    return "build_3d_complex"


def normalize_model_tier(model_name=""):
    m = (model_name or "").lower()
    if "lite" in m:
        return "flash_lite"
    if "flash" in m or "low" in m:
        return "flash"
    return "pro"


def record_observation(
    category,
    duration_sec,
    agent_type="",
    model_tier="pro",
    steps=0,
    tokens_k=0,
    role="",
    source="hook_auto",
    obs_id=None,
    store_path=None,
):
    """Append one compact timing observation (O(1), < 1 ms, safe on all errors)."""
    dur = float(duration_sec)
    # Ignore noise (< 5 s) or runaway unclosed sessions (> 4 h)
    if dur < 5.0 or dur > 14400.0:
        return False
    cat = category if category in CATEGORY_PRIORS_SEC else classify_operation(agent_type, role)
    p = telemetry_path(store_path)
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "id": obs_id or f"{source}:{int(time.time() * 1000)}",
        "category": cat,
        "agent_type": agent_type,
        "model_tier": normalize_model_tier(model_tier),
        "duration_sec": round(dur, 1),
        "steps": int(steps or 0),
        "tokens_k": int(tokens_k or 0),
        "role": (role or "")[:90],
        "source": source,
    }
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def load_observations(store_path=None):
    p = telemetry_path(store_path)
    if not os.path.isfile(p):
        return []
    seen_ids = set()
    rows = []
    try:
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                oid = d.get("id")
                if oid and oid in seen_ids:
                    continue
                if oid:
                    seen_ids.add(oid)
                if d.get("category") in CATEGORY_PRIORS_SEC and isinstance(d.get("duration_sec"), (int, float)):
                    rows.append(d)
    except Exception:
        return []
    return rows


def _parse_iso_ts(s):
    if not s or not isinstance(s, str):
        return None
    try:
        s2 = s.replace("Z", "+00:00")
        return datetime.datetime.fromisoformat(s2).timestamp()
    except Exception:
        return None


def bootstrap_from_brain_history(brain_dir=None, days=30, store_path=None):
    """
    Mine real completed CAD subagent transcripts from `~/.gemini/antigravity/brain/`
    to immediately seed the learner with real host-calibrated timings!
    Automatically subtracts any human-wait idle gap > MAX_ACTIVE_STEP_GAP_SEC.
    Deduplicates by conversationId so re-running bootstrap is 100 % idempotent.
    """
    bdir = pathlib.Path(os.path.expanduser(brain_dir or "~/.gemini/antigravity/brain"))
    if not bdir.is_dir():
        return {"scanned": 0, "added": 0, "skipped_existing": 0}

    existing = {r.get("id") for r in load_observations(store_path) if r.get("id")}
    cutoff = time.time() - days * 86400.0

    # First pass: index subagent (TypeName, Role) metadata from parent `invoke_subagent` calls
    sub_meta = {}
    for d in bdir.iterdir():
        tr = d / ".system_generated/logs/transcript.jsonl"
        if not tr.is_file() or tr.stat().st_mtime < cutoff:
            continue
        try:
            txt = tr.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if "invoke_subagent" not in txt:
            continue
        lines = txt.splitlines()
        pending_invokes = []
        for l in lines:
            if "invoke_subagent" in l:
                try:
                    rec = json.loads(l)
                except Exception:
                    continue
                for tc in (rec.get("tool_calls") or []):
                    if tc.get("name") == "invoke_subagent":
                        a = tc.get("args") or {}
                        def _unq(v):
                            s = str(v or "").strip()
                            if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
                                try:
                                    return str(json.loads(s))
                                except Exception:
                                    return s.strip('"')
                            return s
                        pending_invokes.append({
                            "type": _unq(a.get("TypeName")),
                            "role": _unq(a.get("Role")),
                            "model": _unq(a.get("Model")),
                            "prompt_head": _unq(a.get("Prompt"))[:240],
                        })
            elif "conversationId" in l and pending_invokes:
                try:
                    rec = json.loads(l)
                    blob = str(rec.get("content") or l)
                except Exception:
                    blob = l
                m = re.search(r'"conversationId"\s*:\s*"([0-9a-f-]{36})"', blob)
                if m:
                    cid = m.group(1)
                    sub_meta[cid] = pending_invokes.pop(0)

    scanned = 0
    added = 0
    skipped = 0
    for d in sorted(bdir.iterdir()):
        cid = d.name
        tr = d / ".system_generated/logs/transcript.jsonl"
        if not tr.is_file() or tr.stat().st_mtime < cutoff:
            continue
        oid = f"brain:{cid}"
        if oid in existing:
            skipped += 1
            continue
        try:
            lines = tr.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue
        if len(lines) < 4:
            continue
        try:
            first = json.loads(lines[0])
        except Exception:
            continue
        # Only learn from subagents (well-scoped atomic engineering tasks, not multi-hour parent chats)
        if first.get("source") != "SYSTEM":
            continue
        scanned += 1
        meta = sub_meta.get(cid) or {}
        first_content = str(first.get("content") or "")[:600]
        agent_type = meta.get("type") or ""
        role = meta.get("role") or ""
        prompt_head = meta.get("prompt_head") or ""
        # Require CAD-related agent or keywords so unrelated chats don't pollute CAD timings
        if not (agent_type.startswith("cad-") or any(
            k in (role + " " + prompt_head + " " + first_content).lower()
            for k in ("solidcraft", ".step", ".sc", "dfm", "dfa", "sketch", "loft", "occt", "faisceau", "assembl", "zebra", "cots", "treillis", "lattice", "fuselage", "gouverne")
        )):
            continue

        # Compute active execution duration (sum of consecutive step deltas capped at MAX_ACTIVE_STEP_GAP_SEC)
        timestamps = []
        max_toks = 0
        model_used = meta.get("model") or ""
        for l in lines:
            try:
                rec = json.loads(l)
            except Exception:
                continue
            ts = _parse_iso_ts(rec.get("created_at"))
            if ts is not None:
                timestamps.append(ts)
            t = int(rec.get("input_tokens") or 0) + int(rec.get("cache_read_tokens") or 0)
            if t > max_toks:
                max_toks = t
            if not model_used and rec.get("model"):
                model_used = str(rec.get("model"))
        if len(timestamps) < 2:
            continue
        active_sec = 0.0
        for i in range(1, len(timestamps)):
            dt = timestamps[i] - timestamps[i - 1]
            if 0.0 < dt <= MAX_ACTIVE_STEP_GAP_SEC:
                active_sec += dt
        if active_sec < 10.0 or active_sec > 7200.0:
            continue

        cat = classify_operation(agent_type, role or prompt_head or first_content[:200])
        if record_observation(
            category=cat,
            duration_sec=active_sec,
            agent_type=agent_type,
            model_tier=normalize_model_tier(model_used),
            steps=len(lines),
            tokens_k=max_toks // 1000,
            role=role,
            source="bootstrap_brain",
            obs_id=oid,
            store_path=store_path,
        ):
            added += 1

    return {"scanned": scanned, "added": added, "skipped_existing": skipped, "store": telemetry_path(store_path)}


def _weighted_quantile(values, weights, q):
    if not values:
        return 0.0
    pairs = sorted(zip(values, weights), key=lambda x: x[0])
    tot = sum(w for _, w in pairs)
    if tot <= 0:
        return pairs[len(pairs) // 2][0]
    acc = 0.0
    target = q * tot
    for val, w in pairs:
        acc += w
        if acc >= target:
            return val
    return pairs[-1][0]


def compute_category_stats(observations):
    """
    Compute recency-weighted empirical stats + Bayesian blend with priors per category.
    Exponential decay factor `0.90` gives recent workflow speed (e.g. SolidCraft CLI) higher weight!
    """
    by_cat = {k: [] for k in CATEGORY_PRIORS_SEC}
    for row in observations:
        cat = row.get("category")
        if cat in by_cat:
            by_cat[cat].append(row)

    stats = {}
    for cat, prior in CATEGORY_PRIORS_SEC.items():
        rows = by_cat[cat]
        n = len(rows)
        if n == 0:
            stats[cat] = {
                "n": 0,
                "p25_min": round(prior[0] / 60.0, 1),
                "p50_min": round(prior[1] / 60.0, 1),
                "p80_min": round(prior[2] / 60.0, 1),
                "avg_steps": 0,
                "confidence": "LOW (prior)",
            }
            continue
        # Recency weights (most recent sample has weight 1.0, older decay by 0.92^age_rank)
        durs = [float(r["duration_sec"]) for r in rows]
        weights = [0.92 ** (n - 1 - i) for i in range(n)]
        emp_p25 = _weighted_quantile(durs, weights, 0.25)
        emp_p50 = _weighted_quantile(durs, weights, 0.50)
        emp_p80 = _weighted_quantile(durs, weights, 0.80)
        # Bayesian blend: w = n / (n + 2) so n=1 -> 33% data, n=4 -> 67%, n=10 -> 83%
        w = n / float(n + 2)
        p25 = w * emp_p25 + (1.0 - w) * prior[0]
        p50 = w * emp_p50 + (1.0 - w) * prior[1]
        p80 = w * emp_p80 + (1.0 - w) * prior[2]
        # Ensure monotonicity p25 <= p50 <= p80
        p25 = min(p25, p50)
        p80 = max(p80, p50)
        avg_st = int(round(sum(int(r.get("steps") or 0) for r in rows) / float(n)))
        conf = "HIGH" if n >= 5 else ("MEDIUM" if n >= 2 else "LOW")
        stats[cat] = {
            "n": n,
            "p25_min": round(p25 / 60.0, 1),
            "p50_min": round(p50 / 60.0, 1),
            "p80_min": round(p80 / 60.0, 1),
            "avg_steps": avg_st,
            "confidence": conf,
        }
    return stats


def estimate_plan(task_specs, store_path=None):
    """
    Estimate total duration for a list of tasks `[(label, category), ...]` using
    sum of medians + root-sum-square (RSS) spread (realistic statistical aggregation,
    never naive worst-case sum!).
    """
    obs = load_observations(store_path)
    stats = compute_category_stats(obs)
    breakdown = []
    sum_p50 = 0.0
    var_lo = 0.0
    var_hi = 0.0
    min_conf_rank = 3
    conf_ranks = {"LOW (prior)": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}

    for label, raw_cat in task_specs:
        cat = raw_cat if raw_cat in CATEGORY_PRIORS_SEC else classify_operation("", raw_cat or label)
        st = stats[cat]
        p25, p50, p80 = st["p25_min"], st["p50_min"], st["p80_min"]
        sum_p50 += p50
        var_lo += (p50 - p25) ** 2
        var_hi += (p80 - p50) ** 2
        min_conf_rank = min(min_conf_rank, conf_ranks.get(st["confidence"], 1))
        breakdown.append({
            "task": label,
            "category": cat,
            "n_samples": st["n"],
            "p50_min": p50,
            "range_min": [p25, p80],
            "confidence": st["confidence"],
        })

    tot_p25 = round(max(1.0, sum_p50 - math.sqrt(var_lo)), 1)
    tot_p50 = round(sum_p50, 1)
    tot_p80 = round(sum_p50 + math.sqrt(var_hi), 1)
    now = time.time()
    eta_p50 = time.strftime("%H:%M", time.localtime(now + tot_p50 * 60.0))
    eta_p80 = time.strftime("%H:%M", time.localtime(now + tot_p80 * 60.0))
    inv_conf = {0: "LOW (prior)", 1: "LOW", 2: "MEDIUM", 3: "HIGH"}
    return {
        "total_observations_db": len(obs),
        "tasks_count": len(breakdown),
        "total_p50_min": tot_p50,
        "total_range_min": [tot_p25, tot_p80],
        "eta_wallclock": {"p50": eta_p50, "p80": eta_p80},
        "overall_confidence": inv_conf[min_conf_rank] if breakdown else "HIGH",
        "breakdown": breakdown,
    }


def _fmt_min(m):
    if m < 60:
        return f"{m:.0f} min"
    h = int(m // 60)
    rem = int(round(m % 60))
    return f"{h}h{rem:02d}"


def main():
    parser = argparse.ArgumentParser(description="Self-Learning CAD Task Duration & ETA Estimator (v4.2.0)")
    parser.add_argument("--store", default=None, help="Optional custom task_timings.jsonl path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_boot = sub.add_parser("bootstrap", help="Learn from historical Antigravity subagent transcripts")
    p_boot.add_argument("--brain-dir", default="~/.gemini/antigravity/brain")
    p_boot.add_argument("--days", type=int, default=30)

    p_rec = sub.add_parser("record", help="Record one completed operation observation")
    p_rec.add_argument("--category", default="")
    p_rec.add_argument("--agent-type", default="")
    p_rec.add_argument("--role", default="")
    p_rec.add_argument("--model", default="pro")
    p_rec.add_argument("--duration-sec", type=float, required=True)
    p_rec.add_argument("--steps", type=int, default=0)
    p_rec.add_argument("--tokens-k", type=int, default=0)
    p_rec.add_argument("--source", default="cli_manual")

    p_stats = sub.add_parser("stats", help="Show learned timing model per operation typology")
    p_stats.add_argument("--json", action="store_true")

    p_est = sub.add_parser("estimate", help="Estimate duration & wall-clock ETA for tasks or milestones_state.json")
    p_est.add_argument("--tasks", default="", help="Comma-separated list of categories or task titles")
    p_est.add_argument("--state", default=None, help="Path to milestones_state.json (estimates all non-done milestones)")
    p_est.add_argument("--json", action="store_true")

    args = parser.parse_args()

    if args.cmd == "bootstrap":
        res = bootstrap_from_brain_history(brain_dir=args.brain_dir, days=args.days, store_path=args.store)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.cmd == "record":
        ok = record_observation(
            category=args.category,
            duration_sec=args.duration_sec,
            agent_type=args.agent_type,
            model_tier=args.model,
            steps=args.steps,
            tokens_k=args.tokens_k,
            role=args.role,
            source=args.source,
            store_path=args.store,
        )
        print(json.dumps({"recorded": ok, "store": telemetry_path(args.store)}))
        return

    if args.cmd == "stats":
        obs = load_observations(args.store)
        st = compute_category_stats(obs)
        if args.json:
            print(json.dumps({"total_observations": len(obs), "categories": st}, indent=2, ensure_ascii=False))
            return
        print(f"=== CAD ETA LEARNER v4.2.0 — Modèle Calibré ({len(obs)} observations réelles) ===")
        print(f"{'Typologie':22s} | {'n':>3s} | {'P25':>6s} | {'P50':>6s} | {'P80':>6s} | {'Steps':>5s} | Confiance")
        print("-" * 78)
        for cat, info in st.items():
            print(
                f"{cat:22s} | {info['n']:3d} | {info['p25_min']:5.1f}m | {info['p50_min']:5.1f}m | "
                f"{info['p80_min']:5.1f}m | {info['avg_steps']:5d} | {info['confidence']}"
            )
        return

    if args.cmd == "estimate":
        specs = []
        if args.state:
            with open(args.state, "r", encoding="utf-8") as f:
                ms = json.load(f)
            for m in (ms.get("milestones") or []):
                if m.get("status") != "done":
                    lbl = f"{m.get('id')}: {m.get('title', '')}"
                    specs.append((lbl, m.get("category") or m.get("title") or m.get("id")))
        if args.tasks:
            for item in [x.strip() for x in args.tasks.split(",") if x.strip()]:
                specs.append((item, item))
        if not specs:
            print("No open tasks or milestones to estimate.")
            return
        res = estimate_plan(specs, store_path=args.store)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return
        print(f"=== ESTIMATION CALIBRÉE (basée sur {res['total_observations_db']} tâches réelles) ===")
        for b in res["breakdown"]:
            print(
                f"  - {b['task'][:52]:52s} [{b['category']:20s}, n={b['n_samples']:2d}] "
                f"-> P50 {b['p50_min']:4.1f} min  [{b['range_min'][0]:.0f}–{b['range_min'][1]:.0f} min]"
            )
        print("-" * 78)
        print(
            f"TOTAL ({res['tasks_count']} étapes) : P50 = {_fmt_min(res['total_p50_min'])} "
            f"(intervalle P25–P80 : {_fmt_min(res['total_range_min'][0])} – {_fmt_min(res['total_range_min'][1])}) "
            f"| Fin estimée : {res['eta_wallclock']['p50']} (P80 : {res['eta_wallclock']['p80']}) | Confiance : {res['overall_confidence']}"
        )


if __name__ == "__main__":
    main()
