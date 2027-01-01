#!/usr/bin/env python3
"""
CAD Engineering Studio — Non-Bypassable Runtime Workflow Guard (v6.0.0)
=======================================================================
100 % domain-agnostic Antigravity lifecycle hook (`hooks.json`) that makes
short-circuiting CAD quality gates, wasting xhigh models on read-only audits,
and spiraling into 500k-token context rot technically preventable:

  1. PostToolUse (`run_command`, `call_mcp_tool`, `invoke_subagent`, `send_message`):
     - Detects any `.step` / `.stp` part created or modified in the workspace and
       marks its exact SHA-256 + modification timestamp as DIRTY/UNCERTIFIED in
       external plugin state (`$PLUGIN_DATA/guard_state/<ws_hash>.json`).
     - Records real runtime invocations of independent reviewer subagents
       (`cad-expert-zebra-surface`, `cad-workflow-retrospective`,
        `cad-architecture-change-gate`, `cad-expert-dfa-assembly-bom`) so the
       main agent CANNOT forge `cad_review_ledger.json` without calling them.
     - Isolates per-conversation transient flags (`waiting_for_subagent`,
       `pre_cmd_ts`) and tracks `active_cad_convs` so sibling non-CAD
       conversations in the same workspace never corrupt the builder's state.
     - Reconciles dirty `.step` files against `<project>/.cad_gates_certified.json`
       (written ONLY by `run_cad_gates.py EXIT 0`) + runtime reviewer timestamps
       and records `milestone_cleared_at` whenever a full certification completes.

  2. PreToolUse (`run_command`, `write_file`, `edit_file`, `invoke_subagent`):
     - AUTO MODEL TIERING (`invoke_subagent`): Automatically rewrites `Model` via
       `overwrite` when unset or `"inherit"`: routes read-only auditors/COTS/slicing
       agents to `"flash"` (×5–10 faster) and upgrades deep 3D/FEM/CFD/Red-Team
       agents to `"pro"` if parent runs on Flash, while preserving explicit overrides.
     - ANTI-TAMPER: Hard-denies any direct write/edit/delete of
       `.cad_gates_certified.json` or `guard_state/`.
     - DELIVERY BLOCKER (workspace-wide): Hard-denies launching SolidCraft GUI
       (real shell command invocation — zero false positive on `doc.open` or
       Python `open(...)` scripts!) or packaging final delivery archives
       (`.zip`/`.pdf`) while ANY modified `.step` file remains uncertified.

  3. Stop (CAD-active main agent only — never blocks subagents, non-CAD sibling
     conversations, or `continuationActive: true`):
     - Hard-blocks ending a turn (`{"decision": "continue"}`) if modified `.step`
       files remain uncertified and the agent is not waiting on a background subagent.

  4. PreInvocation (`invocationNum == 0`, plus O(1) check every 5 subagent / 10 parent calls):
     - Resets this conversation's `waiting_for_subagent` flag on each new
       turn/wakeup and injects concise reminders or anti-tunnel circuit-breakers.
     - SMART-ZONE CONTEXT & STEP BUDGET GUARD (< 3 ms tail-seek on `transcriptPath`):
       warns subagents at >= 60/90 steps or >= 120k/170k tokens (repeating Tier 2
       every 5 calls and blocking nested subagent spawns), warns parents at
       >= 100k/150k/220k tokens (and post-milestone at >= 80k), and auto-resets
       once tokens drop below 75k.
     - ANTI-OOM RAM & SOLIDCRAFT MCP LEAK GUARD (< 2 ms `/proc` read):
       warns whenever host available RAM < 18% or `solidcraft --cli mcp` RSS >= 4 GiB,
       guiding heavy rebuilds to stateless `solidcraft --cli run / eval / snapshot`.

Strict protojson contract: ALWAYS exits 0 and writes valid camelCase JSON to stdout.
"""

import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
import zipfile

CERT_FILENAME = ".cad_gates_certified.json"
PLAN_FILENAME = "print_manufacturing_plan.json"
LEDGER_FILENAME = "cad_review_ledger.json"

READONLY_CMD_PREFIXES = (
    "ls", "ll", "cat", "head", "tail", "grep", "rg", "egrep", "fgrep",
    "find", "stat", "file", "wc", "du", "df", "free", "ps", "top", "htop",
    "pwd", "which", "whereis", "type", "id", "uname", "date", "env", "printenv",
    "echo", "printf", "sha256sum", "md5sum", "readlink", "realpath", "dirname",
    "basename", "git status", "git diff", "git log", "git branch", "git show",
    "git rev-parse", "pkill", "kill", "pgrep",
)

SKIP_DIR_EXACT = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    "00_References_Immuables", "COTS", "COTS_Extracted", "OpenFOAM",
    "03_CFD_OpenFOAM", "04_FEM_CalculiX", "scratch", "tmp", ".cache",
}

SKIP_DIR_SUBSTR = (".bak", "archive_", "backup_", "openfoam", "calculix", "cots", "poses", "kinematic", "sweeps")

USER_OVERRIDE_PHRASES = (
    "sans audit", "skip audit", "skip gate", "skip gates",
    "bypass hook", "bypass gate", "force preview", "mode brouillon sans audit",
)

PLAN_OVERRIDE_PHRASES = (
    "autorise supports", "autorise les supports", "ok supports", "ok pour supports",
    "valide les supports", "petits supports", "supports externes", "avec supports",
    "allow_floating_islands", "human_approved_waiver",
    "modifie print_manufacturing_plan", "assouplir plan", "supports_allowed",
    "minimal_internal_supports",
)

PLAN_POLICY_STRICTNESS = {
    "ZERO_SUPPORT": 3,
    "NO_SUPPORTS": 3,
    "ZERO_SUPPORT_ARMS_LE_45DEG": 3,
    "MINIMAL_INTERNAL_SUPPORTS": 2,
    "SUPPORTS_FOR_INTERNAL_POCKET": 2,
    "SUPPORTS_ALLOWED": 1,
    "FULL_SUPPORTS": 1,
    "RAFT": 1,
}

PLAN_FORBIDDEN_BYPASS_KEYS = (
    "allow_floating_islands",
    "human_approved_waiver",
    "legacy_sketch_ok",
    "legacy_max_features",
)

REVIEWER_SUBAGENTS = {
    "cad-expert-zebra-surface",
    "cad-workflow-retrospective",
    "cad-architecture-change-gate",
    "cad-expert-dfa-assembly-bom",
    "cad-redteam-auditor",
    "cad-expert-materials-dfm",
}

# Automatic Model Tiering (PreToolUse overwrite on invoke_subagent when Model is unset/"inherit")
FLASH_TIER_AGENTS = {
    "cad-expert-zebra-surface",
    "cad-expert-dfa-assembly-bom",
    "cad-architecture-change-gate",
    "cad-workflow-retrospective",
    "cad-expert-materials-dfm",
    "cad-expert-fasteners-hardware",
    "cad-expert-sla-slicing",
    "cad-expert-sheetmetal-cnc",
    "cad-builder-cots",
    "research",
}

PRO_TIER_AGENTS = {
    "cad-architect-sketch",
    "cad-builder-classA-surface",
    "cad-builder-mechanical",
    "cad-builder-industrial-finish",
    "cad-builder-harness-plumbing",
    "cad-expert-fem-thermal",
    "cad-expert-aero-cfd",
    "cad-redteam-auditor",
}

# Context & Step Budget Thresholds — Smart-Zone Context Engineering (v3.6.0)
# Grounded in Chroma Context Rot / NoLiMa / HumanLayer 12-Factor ("Dumb Zone" starts ~40%):
# keep parent sessions strictly inside the Smart Zone (< 22% of 1M) via per-milestone 0k relays.
PARENT_CTX_WARN_TOKENS = int(os.environ.get("CAD_CTX_WARN", "100000"))
PARENT_CTX_CRIT_TOKENS = int(os.environ.get("CAD_CTX_CRIT", "150000"))
PARENT_CTX_RELAY_TOKENS = int(os.environ.get("CAD_CTX_RELAY", "220000"))
PARENT_CTX_RESET_TOKENS = int(os.environ.get("CAD_CTX_RESET", "75000"))
PARENT_MILESTONE_COMPACT_MIN_TOKENS = int(os.environ.get("CAD_CTX_MILESTONE_MIN", "80000"))

SUBAGENT_CTX_WARN_TOKENS = int(os.environ.get("CAD_SUB_CTX_WARN", "120000"))
SUBAGENT_CTX_CRIT_TOKENS = int(os.environ.get("CAD_SUB_CTX_CRIT", "170000"))
SUBAGENT_STEPS_WARN = int(os.environ.get("CAD_SUB_STEPS_WARN", "60"))
SUBAGENT_STEPS_CRIT = int(os.environ.get("CAD_SUB_STEPS_CRIT", "90"))
TRANSCRIPT_TAIL_BYTES = 262_144

# Anti-OOM Host RAM & SolidCraft MCP Leak Guard Thresholds (v3.6.1)
RAM_MIN_AVAIL_PCT = float(os.environ.get("CAD_RAM_MIN_PCT", "18.0"))
MCP_MAX_RSS_GIB = float(os.environ.get("CAD_MCP_MAX_GB", "4.0"))
RAM_WARN_COOLDOWN_SEC = float(os.environ.get("CAD_RAM_WARN_COOLDOWN", "300.0"))

ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
CAD_EXT_RE = re.compile(r"\.(?:sc|step|stp)(?:$|['\"\s])", re.IGNORECASE)
SOLIDCRAFT_HEADLESS_TOKS = {"--cli", "--headless", "--version", "--help", "mcp", "serve"}
SHELL_WRAPPERS = {"nohup", "env", "setsid", "nice", "ionice", "sudo", "exec", "command"}
DELIVERY_NAME_RE = re.compile(
    r"(?:Pack_Complet[^\s'\"]*\.zip|Dossier_[^\s'\"]*\.pdf|Livraison[^\s'\"]*\.(?:zip|pdf))",
    re.IGNORECASE,
)
ZIPFILE_WRITE_RE = re.compile(
    r"(?:ZipFile\s*\([^)]*['\"][wax]['\"]|shutil\.make_archive\s*\()",
    re.IGNORECASE,
)
ROOT_FIND_RE = re.compile(r"(?:^|[;&|(\s])find\s+/(\s|$)", re.IGNORECASE)
WATCHDOG_CMD_RE = re.compile(
    r"(?:\bpython3?\b|\bbash\b|\bsh\b|\bfor\s+\w+\s+in\b|\bwhile\b|\bfind\b|solidcraft|run_cad_gates|auditor\.py|\bgmsh\b|\bccx\b|calculix|openfoam|simpleFoam|snappyHexMesh|blockMesh|\bcurl\b|\bwget\b)",
    re.IGNORECASE,
)
HEAVY_SOLVER_RE = re.compile(
    r"(?:openfoam|simpleFoam|snappyHexMesh|blockMesh|potentialFoam|decomposePar|\bccx\b|calculix|\bgmsh\b|run_cad_gates\.py)",
    re.IGNORECASE,
)
OCCT_VENV_PYTHON = os.environ.get(
    "CAD_OCCT_PYTHON",
    os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python"),
)
DELIVERY_CLAIM_RE = re.compile(
    r"(?:livraison\s+(?:complète|finale|terminée|prête|certifiée)|prêt(?:e|s)?\s+à\s+imprimer|tout est certifié|certification\s+(?:complète|terminée|validée|4/4\s+pass)|assemblage\s+(?:final\s+)?livré|solidcraft\s+(?:ouvert|lancé)|ready to print|delivery complete)",
    re.IGNORECASE,
)
CHECKPOINT_PAUSE_RE = re.compile(
    r"(?:option\s*[a1]\b.{0,400}\boption\s*[b2]\b|choix\s*[a1]\b.{0,400}\bchoix\s*[b2]\b|\b(?:cp[12]|checkpoint\s*[12]|micro-point)\b.{0,250}(?:valide|confirme|\bgo\b|recadrage|choix|préfères|avant de|\?)|dès que tu (?:me )?(?:confirmes?|valides?|choisis?)|tu (?:confirmes?|valides?|préfères?)\s+(?:l['’]option|option|le plan|cette architecture|ce choix|l['’]architecture)|valides-tu|confirme[sz]?\s+(?:l['’]option|option|le plan|l['’]architecture)|avant de (?:lancer la 3d|modéliser|construire|reconstruire|toucher une seule ligne|passer à la 3d)|which option|please confirm (?:option|the plan|architecture)|waiting for (?:your )?(?:confirmation|approval|choice))",
    re.IGNORECASE | re.DOTALL,
)
TAMPER_CMD_RE = re.compile(
    r"(?:\.cad_gates_certified\.json|guard_state)",
    re.IGNORECASE,
)
WRITE_OP_RE = re.compile(
    r"(?:(?:>>|(?<![=!<>2-])>(?!=))\s*['\"]?[^\s'\"]*(?:\.cad_gates_certified\.json|guard_state)|\b(?:rm|mv|cp|tee|touch|truncate)\b|\bsed\s+-i|open\s*\([^)]*['\"][wa]|write_text|write_bytes|json\.dump\(|os\.remove|unlink|shutil\.)",
    re.IGNORECASE,
)


def split_shell_segments(cmd):
    """Split a shell command into top-level command segments respecting quotes/escapes."""
    segs = []
    buf = []
    in_sq = False
    in_dq = False
    esc = False
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and not in_sq:
            buf.append(ch)
            esc = True
            i += 1
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_sq:
            in_dq = not in_dq
            buf.append(ch)
            i += 1
            continue
        if not in_sq and not in_dq:
            if ch in (";", "\n"):
                segs.append("".join(buf))
                buf = []
                i += 1
                continue
            if ch in ("&", "|"):
                if i + 1 < n and cmd[i + 1] == ch:
                    segs.append("".join(buf))
                    buf = []
                    i += 2
                    continue
                segs.append("".join(buf))
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    if buf:
        segs.append("".join(buf))
    return segs


def is_gui_launch_command(cmd, _depth=0):
    """
    Detect actual shell launches of SolidCraft GUI or `xdg-open`/`open` on CAD files.
    Zero false positives on Python/inline scripts containing `doc.open`, `open(...)`,
    or string literals mentioning `solidcraft` or `.sc`/`.step`.
    """
    if not cmd or _depth > 2:
        return False
    for raw_seg in split_shell_segments(cmd):
        seg = raw_seg.strip().lstrip("(").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            base = os.path.basename(tok).lower()
            if base in SHELL_WRAPPERS:
                idx += 1
                continue
            if base == "timeout" and idx + 1 < len(tokens):
                idx += 2
                continue
            break
        if idx >= len(tokens):
            continue
        exe_base = os.path.basename(tokens[idx]).lower()
        rest = tokens[idx + 1:]

        if exe_base == "solidcraft":
            rest_low = {t.lower() for t in rest}
            if not (rest_low & SOLIDCRAFT_HEADLESS_TOKS):
                return True
        elif exe_base in ("xdg-open", "open"):
            if any(CAD_EXT_RE.search(t) for t in rest):
                return True
        elif exe_base in ("sh", "bash", "zsh", "dash"):
            for j, arg in enumerate(rest):
                if arg in ("-c", "-lc", "-ic") and j + 1 < len(rest):
                    if is_gui_launch_command(rest[j + 1], _depth + 1):
                        return True
    return False


def extract_gui_target_files(cmd, _depth=0):
    """Extract `.sc`/`.step`/`.stp` file argument(s) passed to SolidCraft GUI or xdg-open/open."""
    targets = []
    if not cmd or _depth > 2:
        return targets
    for raw_seg in split_shell_segments(cmd):
        seg = raw_seg.strip().lstrip("(").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            base = os.path.basename(tok).lower()
            if base in SHELL_WRAPPERS:
                idx += 1
                continue
            if base == "timeout" and idx + 1 < len(tokens):
                idx += 2
                continue
            break
        if idx >= len(tokens):
            continue
        exe_base = os.path.basename(tokens[idx]).lower()
        rest = tokens[idx + 1:]
        if exe_base == "solidcraft":
            rest_low = {t.lower() for t in rest}
            if not (rest_low & SOLIDCRAFT_HEADLESS_TOKS):
                for a in rest:
                    if not a.startswith("-") and CAD_EXT_RE.search(a):
                        targets.append(a)
        elif exe_base in ("xdg-open", "open"):
            for a in rest:
                if not a.startswith("-") and CAD_EXT_RE.search(a):
                    targets.append(a)
        elif exe_base in ("sh", "bash", "zsh", "dash"):
            for j, arg in enumerate(rest):
                if arg in ("-c", "-lc", "-ic") and j + 1 < len(rest):
                    targets.extend(extract_gui_target_files(rest[j + 1], _depth + 1))
    return targets


ASSEMBLY_NAME_RE = re.compile(r"(?:assemblage|assembly|complet|full_asm|master_asm)", re.IGNORECASE)


def resolve_part_subassembly(part):
    """Deterministic subassembly resolver: `subassembly` -> `module` -> normalized `part_id` prefix."""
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


def _match_plan_part_by_token(token, plan_parts):
    tok = str(token or "").strip()
    if not tok:
        return None
    tok_low = tok.lower()
    tok_base = os.path.basename(tok_low)
    tok_stem = os.path.splitext(tok_base)[0]
    for p in plan_parts:
        if not isinstance(p, dict):
            continue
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


def _expand_subassembly_group(plan_parts, group_id):
    """Return `(required_parts, missing_declared_tokens)` for `group_id` including transitive `coupled_parts`."""
    target_low = str(group_id or "").strip().lower()
    if not target_low:
        return [], []
    valid_parts = [p for p in (plan_parts or []) if isinstance(p, dict) and p.get("part_id") and p.get("step_file")]
    id_to_idx = {id(p): i for i, p in enumerate(valid_parts)}
    seed_indices = [i for i, p in enumerate(valid_parts) if resolve_part_subassembly(p).strip().lower() == target_low]
    if not seed_indices:
        return [], []
    selected = set(seed_indices)
    queue = list(seed_indices)
    missing_declared = []
    while queue:
        idx = queue.pop(0)
        p = valid_parts[idx]
        coupled = p.get("coupled_parts") or []
        if isinstance(coupled, str):
            coupled = [coupled]
        if not isinstance(coupled, list):
            continue
        for ctok in coupled:
            cp = _match_plan_part_by_token(ctok, valid_parts)
            if cp is None:
                missing_declared.append(str(ctok))
            else:
                cidx = id_to_idx[id(cp)]
                if cidx not in selected:
                    selected.add(cidx)
                    queue.append(cidx)
    return [valid_parts[i] for i in sorted(selected)], missing_declared


def _resolve_gui_target_path(tgt, roots, cwd=None):
    if not tgt:
        return ""
    if os.path.isabs(tgt):
        return os.path.abspath(tgt)
    cands = []
    if cwd:
        cands.append(os.path.abspath(os.path.join(cwd, tgt)))
    for r in (roots or []):
        cands.append(os.path.abspath(os.path.join(r, tgt)))
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0] if cands else os.path.abspath(tgt)


def _find_project_dir_for_sc(sc_abs, roots):
    cur = os.path.dirname(os.path.abspath(sc_abs))
    norm_roots = [os.path.abspath(r) for r in (roots or [])]
    for _ in range(5):
        if os.path.isfile(os.path.join(cur, PLAN_FILENAME)):
            return cur
        if cur in norm_roots:
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def _load_subassembly_manifest(sc_abs):
    for cand in (f"{sc_abs}.subassembly.json", f"{os.path.splitext(sc_abs)[0]}.subassembly.json"):
        if os.path.isfile(cand):
            return cand, load_json_safe(cand)
    return None, None


def _extract_sc_member_refs(sc_abs):
    """Extract body names and imported STEP/file references from a SolidCraft `.sc` (ZIP or JSON)."""
    refs = set()
    if not sc_abs or not os.path.isfile(sc_abs):
        return refs

    def _walk_json(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if kl in ("step_file", "source_file", "import_path", "filepath", "file_path", "path", "file") and isinstance(v, str):
                    if v.lower().endswith((".step", ".stp", ".sc")):
                        refs.add(v.strip())
                elif kl == "bodies" and isinstance(v, list):
                    for b in v:
                        if isinstance(b, str) and b.strip():
                            refs.add(b.strip())
                        elif isinstance(b, dict) and isinstance(b.get("name"), str) and b["name"].strip():
                            refs.add(b["name"].strip())
                elif kl == "model_bodies" and isinstance(v, list):
                    for b in v:
                        if isinstance(b, dict) and isinstance(b.get("name"), str) and b["name"].strip():
                            refs.add(b["name"].strip())
                elif kl in ("name", "body_name", "component_name") and isinstance(v, str):
                    if obj.get("type") in ("import", "step_import", "insert", "component") or str(obj.get("kind") or "").lower() in ("import", "step_import", "insert", "component"):
                        refs.add(v.strip())
                else:
                    _walk_json(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk_json(item)

    try:
        if zipfile.is_zipfile(sc_abs):
            with zipfile.ZipFile(sc_abs, "r") as zf:
                for nm in zf.namelist():
                    if not nm.endswith(".json"):
                        continue
                    low = nm.lower()
                    if any(tok in low for tok in ("document", "timeline", "design", "model")):
                        try:
                            data = json.loads(zf.read(nm).decode("utf-8", errors="ignore"))
                            _walk_json(data)
                        except Exception:
                            continue
        else:
            with open(sc_abs, "r", encoding="utf-8", errors="ignore") as f:
                raw = f.read()
            data, _ = json.JSONDecoder().raw_decode(raw.lstrip())
            _walk_json(data)
    except Exception:
        return refs
    return refs


def _check_subassembly_cr_veto(project_dir, group_id, required_parts):
    """Check `specs/CHANGE_REQUESTS.json` strictly for tickets matching `group_id` or `required_parts`."""
    try:
        scripts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import cad_spec_manager
        specs_root = cad_spec_manager.find_specs_root(project_dir)
        if not specs_root:
            return None
        scoped_names = {str(group_id).strip()}
        for p in required_parts:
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
        if not res["ok"]:
            return cad_spec_manager.format_check_summary(res)
    except Exception:
        return None
    return None


def _format_subassembly_veto(group_id, project_dir, code, details):
    proj_disp = project_dir or "<projet>"
    grp_disp = group_id or "<group_id>"
    return (
        f"VETO SOUS-ENSEMBLE ({code}) — sous-ensemble `{grp_disp}` : {details}\n"
        f"ACTION REQUISE : ouvrir le sous-ensemble COMPLET (toutes pièces couplées présentes) et certifier via :\n"
        f"  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py "
        f"--project {proj_disp} --subassembly {grp_disp} --pre-finish"
    )


def evaluate_subassembly_gui_launch(gui_targets, roots, cwd=None):
    """
    v5.0.3 Subassembly-Scoped SolidCraft GUI Guard:
      - Returns None when launch is Cas A (full assembly / non-subassembly file / legacy plan),
        preserving 100% strict global workspace lock.
      - Returns {"allow": True} or {"allow": False, "reason": "..."} when launch is Cas B
        (identified single subassembly review `.sc`, via companion `<file>.subassembly.json`
        or clear `.sc` member/plan mapping).
    """
    if not gui_targets:
        return None
    if any(not str(t).lower().endswith(".sc") for t in gui_targets):
        return None

    resolved_specs = []
    for tgt in gui_targets:
        sc_abs = _resolve_gui_target_path(tgt, roots, cwd)
        man_path, man_data = _load_subassembly_manifest(sc_abs)
        if man_path is not None:
            if not isinstance(man_data, dict):
                return {"allow": False, "reason": _format_subassembly_veto(None, None, "INVALID_SUBASSEMBLY_MANIFEST", f"manifeste illisible : {man_path}")}
            grp = str(man_data.get("subassembly") or "").strip()
            pdir = str(man_data.get("project_dir") or "").strip()
            pdir = os.path.abspath(pdir if os.path.isabs(pdir) else os.path.join(os.path.dirname(man_path), pdir)) if pdir else (_find_project_dir_for_sc(sc_abs, roots) or os.path.dirname(sc_abs))
            plan = load_json_safe(os.path.join(pdir, PLAN_FILENAME))
            if not grp or not isinstance(plan, dict) or not isinstance(plan.get("parts"), list):
                return {"allow": False, "reason": _format_subassembly_veto(grp, pdir, "INVALID_SUBASSEMBLY_MANIFEST", f"manifeste invalide ou {PLAN_FILENAME} absent dans {pdir}")}
            inc_raw = man_data.get("included_parts")
            if not isinstance(inc_raw, list):
                return {"allow": False, "reason": _format_subassembly_veto(grp, pdir, "INCOMPLETE_SUBASSEMBLY_VETO", f"`included_parts` manquant dans {man_path}")}
            resolved_specs.append(("manifest", sc_abs, pdir, grp, plan["parts"], inc_raw))
            continue

        # No companion manifest: never treat explicit full-assembly filenames as Cas B
        if ASSEMBLY_NAME_RE.search(os.path.basename(sc_abs)):
            return None
        pdir = _find_project_dir_for_sc(sc_abs, roots)
        if not pdir:
            return None
        plan = load_json_safe(os.path.join(pdir, PLAN_FILENAME))
        if not isinstance(plan, dict) or not isinstance(plan.get("parts"), list):
            return None
        plan_parts = [p for p in plan["parts"] if isinstance(p, dict) and p.get("part_id") and p.get("step_file")]
        # Only enter Cas B without manifest when the plan explicitly declares `subassembly` or `coupled_parts`
        has_explicit_sub_meta = any(p.get("subassembly") or p.get("coupled_parts") for p in plan_parts)
        if not has_explicit_sub_meta:
            return None

        sc_refs = _extract_sc_member_refs(sc_abs)
        matched_parts = []
        seen_ids = set()
        for ref in sc_refs:
            mp = _match_plan_part_by_token(ref, plan_parts)
            if mp is not None and id(mp) not in seen_ids:
                seen_ids.add(id(mp))
                matched_parts.append(mp)
        if not matched_parts:
            # Direct part .sc launch fallback (e.g. `solidcraft A1.sc` when A1 has coupled_parts A2)
            mp = _match_plan_part_by_token(os.path.basename(sc_abs), plan_parts)
            if mp is not None and (mp.get("subassembly") or mp.get("coupled_parts")):
                matched_parts = [mp]
        if not matched_parts:
            return None
        matched_groups = {resolve_part_subassembly(p) for p in matched_parts if resolve_part_subassembly(p)}
        if len(matched_groups) != 1:
            return None
        grp = next(iter(matched_groups))
        # Ensure at least one part in this group explicitly declares subassembly/coupled_parts
        grp_parts, _ = _expand_subassembly_group(plan_parts, grp)
        if not any(p.get("subassembly") or p.get("coupled_parts") for p in grp_parts):
            return None
        resolved_specs.append(("auto", sc_abs, pdir, grp, plan_parts, [p["part_id"] for p in matched_parts]))

    if not resolved_specs:
        return None
    # Multiple GUI targets must all resolve to the exact same (project_dir, subassembly)
    uniq_keys = {(s[2], s[3].lower()) for s in resolved_specs}
    if len(uniq_keys) != 1:
        return None

    mode_src, sc_abs, pdir, grp, plan_parts, inc_raw = resolved_specs[0]
    required_parts, missing_declared = _expand_subassembly_group(plan_parts, grp)
    if not required_parts:
        return {"allow": False, "reason": _format_subassembly_veto(grp, pdir, "SUBASSEMBLY_UNKNOWN_OR_EMPTY", f"groupe `{grp}` introuvable dans {PLAN_FILENAME}")}
    if missing_declared:
        return {"allow": False, "reason": _format_subassembly_veto(grp, pdir, "INCOMPLETE_SUBASSEMBLY_VETO", f"pièce(s) couplée(s) inconnue(s) dans le plan : {', '.join(missing_declared)}")}

    included_ids = set()
    for tok in inc_raw:
        mp = _match_plan_part_by_token(tok, plan_parts)
        if mp is not None:
            included_ids.add(mp["part_id"])

    # Anti-tamper cross-check: if manifest was supplied AND the .sc on disk actually contains parseable
    # body/import refs matching plan parts, require those parsed members to cover every coupled part too!
    if mode_src == "manifest":
        sc_refs = _extract_sc_member_refs(sc_abs)
        parsed_ids = set()
        for ref in sc_refs:
            mp = _match_plan_part_by_token(ref, plan_parts)
            if mp is not None:
                parsed_ids.add(mp["part_id"])
        if parsed_ids:
            included_ids = included_ids & parsed_ids

    missing_coupled = [p["part_id"] for p in required_parts if p["part_id"] not in included_ids]
    if missing_coupled:
        return {
            "allow": False,
            "reason": _format_subassembly_veto(
                grp, pdir, "INCOMPLETE_SUBASSEMBLY_VETO",
                f"pièce(s) couplée(s) manquante(s) dans `{os.path.basename(sc_abs)}` : {', '.join(missing_coupled)}",
            ),
        }

    # Check exact SHA-256 certification in subassemblies[grp] OR global parts[]
    cert = load_json_safe(os.path.join(pdir, CERT_FILENAME))
    sub_entry = ((cert.get("subassemblies") or {}).get(grp)) if isinstance(cert, dict) and isinstance(cert.get("subassemblies"), dict) else None
    sub_entry_valid = (
        isinstance(sub_entry, dict)
        and sub_entry.get("passed") is True
        and sub_entry.get("coupled_complete") is True
        and isinstance(sub_entry.get("parts"), dict)
    )
    sub_parts_map = sub_entry["parts"] if sub_entry_valid else {}
    global_parts_map = (cert.get("parts") or {}) if isinstance(cert, dict) and isinstance(cert.get("parts"), dict) else {}

    uncert_parts = []
    all_covered_by_sub_prefinish = sub_entry_valid and (sub_entry.get("mode") == "pre_finish")
    for p in required_parts:
        pid = p["part_id"]
        sp = os.path.abspath(os.path.join(pdir, p["step_file"]))
        sbase = os.path.basename(sp)
        if not os.path.isfile(sp):
            uncert_parts.append(f"{sbase} (ABSENT sur disque)")
            all_covered_by_sub_prefinish = False
            continue
        try:
            cur_sha = sha256_file(sp)
        except OSError:
            uncert_parts.append(f"{sbase} (illisible)")
            all_covered_by_sub_prefinish = False
            continue
        sub_sha = sub_parts_map.get(sbase) or sub_parts_map.get(sp) or sub_parts_map.get(p["step_file"])
        in_sub = bool(sub_entry_valid and sub_sha == cur_sha)
        if not in_sub:
            all_covered_by_sub_prefinish = False
        grec = global_parts_map.get(sp)
        if not grec:
            for k, v in global_parts_map.items():
                if os.path.abspath(k) == sp:
                    grec = v
                    break
        in_global = bool(isinstance(grec, dict) and grec.get("verdict") == "PASS" and grec.get("sha256") == cur_sha)
        if not in_sub and not in_global:
            uncert_parts.append(f"{sbase} ({pid}, sha={cur_sha[:10]})")

    if uncert_parts:
        return {
            "allow": False,
            "reason": _format_subassembly_veto(
                grp, pdir, "SUBASSEMBLY_UNCERTIFIED_VETO",
                f"pièce(s) non certifiée(s) sur son SHA-256 actuel : {', '.join(uncert_parts)}",
            ),
        }

    # Check open CR tickets strictly for this subassembly unless covered by a certified pre_finish receipt
    if not all_covered_by_sub_prefinish:
        cr_veto = _check_subassembly_cr_veto(pdir, grp, required_parts)
        if cr_veto:
            return {
                "allow": False,
                "reason": _format_subassembly_veto(grp, pdir, "OPEN_CHANGE_REQUESTS_VETO", cr_veto),
            }

    return {"allow": True}


def filter_uncertified_for_gui_targets(uncertified, gui_targets):
    """
    v4.3.0 Incremental Per-Part Vulkan Delivery:
    If SolidCraft GUI is launched on specific non-assembly part file(s) (e.g. `solidcraft Piece_A.sc`
    or `Piece_A.step`), block ONLY if a dirty uncertified `.step` belongs to THAT opened part/module!
    Opening an assembly (`Assemblage_*`), bare `solidcraft`, or any delivery ZIP/PDF ALWAYS stays
    strictly workspace-wide locked until ALL dirty parts are certified.
    """
    if not uncertified or not gui_targets:
        return uncertified
    # Assembly or global preview -> always require 100% workspace clean
    for tgt in gui_targets:
        if ASSEMBLY_NAME_RE.search(os.path.basename(tgt)):
            return uncertified

    tgt_abs = {os.path.abspath(t) for t in gui_targets}
    tgt_bases = {os.path.basename(t).lower() for t in gui_targets}
    tgt_stems = {os.path.splitext(os.path.basename(t))[0].lower() for t in gui_targets}
    tgt_mods = set()
    for st in tgt_stems:
        m = re.match(r"^(\d{2}[a-z]?)_", st)
        if m:
            tgt_mods.add(m.group(1))

    # Build sc_file -> step paths mapping from print_manufacturing_plan.json per project_dir
    plan_cache = {}
    matching = []
    for item in uncertified:
        ap = item["path"]
        pdir = item["project_dir"]
        if ap in tgt_abs or os.path.basename(ap).lower() in tgt_bases:
            matching.append(item)
            continue
        if pdir not in plan_cache:
            plan_cache[pdir] = load_json_safe(os.path.join(pdir, PLAN_FILENAME)) or {}
        plan_parts = plan_cache[pdir].get("parts") or []
        mapped_sc_bases = set()
        for pp in plan_parts:
            if not isinstance(pp, dict):
                continue
            srel = pp.get("step_file") or ""
            if srel and (os.path.abspath(os.path.join(pdir, srel)) == ap or os.path.basename(srel).lower() == item["name"].lower()):
                sc_f = pp.get("sc_file") or ""
                if sc_f:
                    mapped_sc_bases.add(os.path.basename(sc_f).lower())
        if mapped_sc_bases:
            if mapped_sc_bases & tgt_bases:
                matching.append(item)
            continue
        # Fallback when sc_file isn't declared in plan: conservative stem / module prefix match
        d_stem = os.path.splitext(item["name"])[0].lower()
        d_mod_m = re.match(r"^(\d{2}[a-z]?)_", d_stem)
        d_mod = d_mod_m.group(1) if d_mod_m else None
        if any(ts in d_stem or d_stem in ts for ts in tgt_stems) or (d_mod and d_mod in tgt_mods):
            matching.append(item)
    return matching


def is_delivery_package_command(cmd, _depth=0):
    """
    Detect actual creation of final delivery ZIP/PDF archives while avoiding false
    positives on read-only Python `zipfile.ZipFile(..., 'r')` (e.g. inspecting `.sc`
    files), Python built-in `zip(...)`, or `unzip -l` / `ls` / `pdfinfo`.
    """
    if not cmd or _depth > 2:
        return False
    if ZIPFILE_WRITE_RE.search(cmd):
        return True
    if DELIVERY_NAME_RE.search(cmd):
        stripped = cmd.strip()
        if not stripped.startswith(("unzip -l", "ls ", "pdfinfo", "stat ", "sha256sum ")):
            if WRITE_OP_RE.search(cmd) or any(tok in cmd for tok in ("weasyprint", "reportlab", "fpdf", "wkhtmltopdf", "pandoc", "matplotlib", "PdfPages")):
                return True
    for raw_seg in split_shell_segments(cmd):
        seg = raw_seg.strip().lstrip("(").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            base = os.path.basename(tok).lower()
            if base in SHELL_WRAPPERS:
                idx += 1
                continue
            if base == "timeout" and idx + 1 < len(tokens):
                idx += 2
                continue
            break
        if idx >= len(tokens):
            continue
        exe_base = os.path.basename(tokens[idx]).lower()
        rest = tokens[idx + 1:]
        if exe_base == "zip":
            return True
        if exe_base in ("sh", "bash", "zsh", "dash"):
            for j, arg in enumerate(rest):
                if arg in ("-c", "-lc", "-ic") and j + 1 < len(rest):
                    if is_delivery_package_command(rest[j + 1], _depth + 1):
                        return True
    return False


def is_unsafe_root_find(cmd, _depth=0):
    """Detect actual unbounded `find /` commands (including inside `$()` or `bash -c`) without matching quoted text like git commit messages."""
    if not cmd or _depth > 2:
        return False
    # Check command substitutions `$(find / ...)` or backticks directly
    for sub_m in re.finditer(r"\$\(\s*([^)]+)\)", cmd):
        if is_unsafe_root_find(sub_m.group(1), _depth + 1):
            return True
    for raw_seg in split_shell_segments(cmd):
        seg = raw_seg.strip().lstrip("(").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            base = os.path.basename(tok).lower()
            if base in SHELL_WRAPPERS:
                idx += 1
                continue
            if base == "timeout" and idx + 1 < len(tokens):
                idx += 2
                continue
            break
        if idx >= len(tokens):
            continue
        exe_base = os.path.basename(tokens[idx]).lower()
        rest = tokens[idx + 1:]
        if exe_base == "find":
            if "/" in rest:
                has_safe_depth = False
                for j, a in enumerate(rest):
                    if a == "-maxdepth" and j + 1 < len(rest) and rest[j + 1] in ("1", "2", "3", "4"):
                        has_safe_depth = True
                        break
                if not has_safe_depth:
                    return True
        elif exe_base in ("sh", "bash", "zsh", "dash"):
            for j, arg in enumerate(rest):
                if arg in ("-c", "-lc", "-ic") and j + 1 < len(rest):
                    if is_unsafe_root_find(rest[j + 1], _depth + 1):
                        return True
    return False


def is_freecad_cli_command(cmd, _depth=0):
    """Detect actual shell execution of FreeCAD / freecadcmd / FreeCAD AppRun without false positives on commit messages or prose."""
    if not cmd or _depth > 2:
        return False
    for sub_m in re.finditer(r"\$\(\s*([^)]+)\)", cmd):
        if is_freecad_cli_command(sub_m.group(1), _depth + 1):
            return True
    for raw_seg in split_shell_segments(cmd):
        seg = raw_seg.strip().lstrip("(").strip()
        if not seg:
            continue
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError:
            tokens = seg.split()
        idx = 0
        while idx < len(tokens):
            tok = tokens[idx]
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            base = os.path.basename(tok).lower()
            if base in SHELL_WRAPPERS:
                idx += 1
                continue
            if base == "timeout" and idx + 1 < len(tokens):
                idx += 2
                continue
            break
        if idx >= len(tokens):
            continue
        exe_tok = tokens[idx]
        exe_low = exe_tok.lower()
        exe_base = os.path.basename(exe_low)
        rest = tokens[idx + 1:]
        if (
            exe_base in ("freecadcmd", "freecad")
            or (exe_base.startswith("freecad") and exe_base.endswith(".appimage"))
            or ("freecad" in exe_low and exe_base == "apprun")
        ):
            return True
        if exe_base in ("sh", "bash", "zsh", "dash"):
            for j, arg in enumerate(rest):
                if arg in ("-c", "-lc", "-ic") and j + 1 < len(rest):
                    if is_freecad_cli_command(rest[j + 1], _depth + 1):
                        return True
    return False


def read_last_assistant_text(transcript_path):
    """Fast O(1) tail-seek helper returning the last PLANNER_RESPONSE text from transcript.jsonl."""
    if not transcript_path or not os.path.exists(transcript_path):
        return ""
    try:
        fsize = os.path.getsize(transcript_path)
        if fsize <= 0:
            return ""
        offset = max(0, fsize - TRANSCRIPT_TAIL_BYTES)
        with open(transcript_path, "rb") as f:
            if offset > 0:
                f.seek(offset)
            raw = f.read().decode("utf-8", errors="ignore")
        lines = raw.splitlines()
        if offset > 0 and len(lines) > 1:
            lines = lines[1:]
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if str(obj.get("type") or "").upper() == "PLANNER_RESPONSE":
                content = obj.get("content")
                if isinstance(content, str) and content.strip():
                    return content
        return ""
    except Exception:
        return ""


def is_user_checkpoint_pause(text):
    """
    Return True ONLY when the assistant is legitimately pausing at a user checkpoint
    (CP1/CP2/Option A vs B architecture validation) and NOT claiming final delivery.
    Generic polite questions ('Tu veux autre chose ?') return False.
    """
    if not text:
        return False
    if DELIVERY_CLAIM_RE.search(text):
        return False
    return bool(CHECKPOINT_PAUSE_RE.search(text))


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def get_workspace_roots(payload):
    roots = []
    for p in payload.get("workspacePaths") or []:
        if p and os.path.isdir(p):
            roots.append(os.path.abspath(p))
    cwd = payload.get("cwd")
    if not roots and cwd and os.path.isdir(cwd):
        roots.append(os.path.abspath(cwd))
    return roots


def get_state_path(roots):
    base_dir = os.environ.get("PLUGIN_DATA")
    if not base_dir:
        ag_data = os.path.join(
            os.path.expanduser("~"), ".gemini", "antigravity", "plugin_data", "cad-engineering-studio"
        )
        if os.path.isdir(ag_data):
            base_dir = ag_data
        else:
            base_dir = os.path.join(os.path.expanduser("~"), ".cache", "cad-engineering-studio")
    state_dir = os.path.join(base_dir, "guard_state")
    os.makedirs(state_dir, exist_ok=True)
    key_src = "|".join(sorted(roots)) if roots else "global"
    ws_hash = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
    return os.path.join(state_dir, f"{ws_hash}.json")


def get_conv_id(payload):
    cid = str(payload.get("conversationId") or "").strip()
    return cid if cid else "_default"


def get_conv_entry(state, conv_id):
    return state.setdefault("conv_state", {}).setdefault(conv_id, {})


def is_conv_waiting(state, conv_id):
    cs = state.get("conv_state")
    if isinstance(cs, dict) and conv_id in cs:
        return bool(cs[conv_id].get("waiting_for_subagent", False))
    if not cs:
        return bool(state.get("waiting_for_subagent", False))
    return False


def set_conv_waiting(state, conv_id, waiting):
    entry = get_conv_entry(state, conv_id)
    entry["waiting_for_subagent"] = bool(waiting)
    # Keep legacy top-level field cleared so other conversations never inherit it
    state["waiting_for_subagent"] = False


def get_conv_pre_cmd_ts(state, conv_id):
    cs = state.get("conv_state")
    if isinstance(cs, dict) and conv_id in cs:
        return float(cs[conv_id].get("pre_cmd_ts") or 0.0)
    if not cs:
        return float(state.get("pre_cmd_ts") or 0.0)
    return 0.0


def set_conv_pre_cmd_ts(state, conv_id, ts):
    entry = get_conv_entry(state, conv_id)
    entry["pre_cmd_ts"] = float(ts)


def mark_cad_active_conv(state, conv_id):
    if not conv_id or conv_id == "_default":
        return
    active = state.setdefault("active_cad_convs", [])
    if conv_id not in active:
        active.append(conv_id)


def is_cad_active_conv(state, conv_id):
    active = state.get("active_cad_convs") or []
    if not active:
        # Backward-compatible fallback for pre-v3.2.2 state files without active_cad_convs
        return True
    return conv_id in active


def load_state(state_path):
    default = {
        "version": "5.0.3",
        "dirty_steps": {},
        "certified_hashes": {},
        "invoked_reviewers": {},
        "reviewed_hashes": {},
        "active_cad_convs": [],
        "conv_state": {},
        "waiting_for_subagent": False,
        "pre_cmd_ts": 0.0,
        "last_scan_ts": 0.0,
        "milestone_cleared_at": 0.0,
    }
    if not os.path.exists(state_path):
        return default
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            default.update(data)
    except Exception:
        pass
    return default


def save_state(state_path, state):
    d = os.path.dirname(state_path)
    os.makedirs(d, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_guard_", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, state_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


def is_subagent_session(payload):
    tp = payload.get("transcriptPath")
    if not tp or not os.path.exists(tp):
        return False
    try:
        with open(tp, "r", encoding="utf-8") as f:
            first_line = f.readline()
        if not first_line:
            return False
        obj = json.loads(first_line)
        return obj.get("source") == "SYSTEM" and obj.get("type") == "SYSTEM_MESSAGE"
    except Exception:
        return False


def read_transcript_metrics(transcript_path, initial_num_steps=0):
    """
    Fast O(1) tail-seek reader (< 3 ms) returning `(context_tokens, latest_step)`
    from the Antigravity JSONL transcript. Resets `context_tokens` to 0 if a
    compaction marker or `/compact` user request appears after the last
    `PLANNER_RESPONSE`.
    """
    latest_step = int(initial_num_steps or 0)
    if not transcript_path or not os.path.exists(transcript_path):
        return 0, latest_step
    try:
        fsize = os.path.getsize(transcript_path)
        if fsize <= 0:
            return 0, latest_step
        offset = max(0, fsize - TRANSCRIPT_TAIL_BYTES)
        with open(transcript_path, "rb") as f:
            if offset > 0:
                f.seek(offset)
            raw = f.read().decode("utf-8", errors="ignore")
        lines = raw.splitlines()
        if offset > 0 and len(lines) > 1:
            lines = lines[1:]

        ctx_tokens = 0
        found_tokens = False
        saw_step = False
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not saw_step and "step_index" in obj:
                try:
                    latest_step = max(latest_step, int(obj.get("step_index") or 0))
                    saw_step = True
                except Exception:
                    pass
            if not found_tokens:
                stype = str(obj.get("type") or "").upper()
                if "COMPACT" in stype or "CONTEXT_SUMMARY" in stype or "CHECKPOINT" in stype:
                    return 0, latest_step
                if stype == "USER_INPUT":
                    content_low = str(obj.get("content") or "").lower()
                    if "/compact" in content_low or "/compress" in content_low:
                        return 0, latest_step
                in_tok = int(obj.get("input_tokens") or 0)
                cache_tok = int(obj.get("cache_read_tokens") or 0)
                if in_tok > 0 or cache_tok > 0:
                    ctx_tokens = in_tok + cache_tok
                    found_tokens = True
            if found_tokens and saw_step:
                break
        return ctx_tokens, latest_step
    except Exception:
        return 0, latest_step


def evaluate_context_guard(payload, state, conv_id, is_sub, inv_num):
    """
    Evaluate context & step budgets for parent conversations and subagents.
    Deduplicated per threshold tier in `conv_state[conv_id]` and automatically
    reset once tokens drop below `PARENT_CTX_RESET_TOKENS` (e.g. after `/compact`).
    Returns `(messages, state_changed)`.
    """
    ctx_tokens, latest_step = read_transcript_metrics(
        payload.get("transcriptPath"),
        payload.get("initialNumSteps", 0),
    )
    c_entry = get_conv_entry(state, conv_id)
    changed = False
    messages = []

    if is_sub:
        tier = 0
        if ctx_tokens >= SUBAGENT_CTX_CRIT_TOKENS or latest_step >= SUBAGENT_STEPS_CRIT:
            tier = 2
        elif ctx_tokens >= SUBAGENT_CTX_WARN_TOKENS or latest_step >= SUBAGENT_STEPS_WARN:
            tier = 1
        prev_tier = int(c_entry.get("sub_budget_tier") or 0)
        if tier == 0 and prev_tier != 0:
            c_entry["sub_budget_tier"] = 0
            changed = True
        elif tier > prev_tier or (tier == 2 and inv_num > 0 and inv_num % 5 == 0):
            if tier != prev_tier:
                c_entry["sub_budget_tier"] = tier
                changed = True
            tok_k = ctx_tokens // 1000
            if tier == 2:
                messages.append(
                    f"[BUDGET SOUS-AGENT CRITIQUE (2/2) — {latest_step} steps / {tok_k}k tokens] "
                    "Risque élevé de context rot & latence ×5 (Smart-Zone dépassée). STOP immédiat : "
                    "sauvegarde uniquement ton WIP en cours, écris un bilan structuré court (≤ 10 lignes) au parent "
                    "et rends la main MAINTENANT (le parent lancera un sous-agent NEUF à 0k pour la suite)."
                )
            else:
                messages.append(
                    f"[BUDGET SOUS-AGENT (1/2) — {latest_step} steps / {tok_k}k tokens] "
                    "Termine uniquement l'opération atomique en cours, regroupe tes vérifications dans 1 script Python compact, "
                    "sauvegarde et rends la main au parent sans empiler d'autres lots."
                )
        return messages, changed

    # Parent conversation context guard (Smart-Zone 3 tiers: 100k warn -> 150k milestone relay -> 220k mandatory anti-Dumb-Zone relay)
    tier = 0
    if ctx_tokens >= PARENT_CTX_RELAY_TOKENS:
        tier = 3
    elif ctx_tokens >= PARENT_CTX_CRIT_TOKENS:
        tier = 2
    elif ctx_tokens >= PARENT_CTX_WARN_TOKENS:
        tier = 1
    prev_tier = int(c_entry.get("parent_ctx_tier") or 0)

    if ctx_tokens < PARENT_CTX_RESET_TOKENS and prev_tier != 0:
        c_entry["parent_ctx_tier"] = 0
        changed = True
    elif tier > prev_tier or (tier == 3 and inv_num > 0 and inv_num % 10 == 0):
        if tier != prev_tier:
            c_entry["parent_ctx_tier"] = tier
            changed = True
        tok_k = ctx_tokens // 1000
        relay_k = PARENT_CTX_RELAY_TOKENS // 1000
        crit_k = PARENT_CTX_CRIT_TOKENS // 1000
        if tier == 3:
            messages.append(
                f"[RELAIS AUTONOME OBLIGATOIRE — {tok_k}k tokens ≥ {relay_k}k] Sortie de la Smart Zone (anti Context Rot / Dumb Zone) ! "
                "Ne lance AUCUNE nouvelle lecture PNG ni gros write_file dans ce parent : délègue 100 % des tâches à des sous-agents jetables (`invoke_subagent`, 0 popup, puis `manage_subagents kill` après un résumé ≤ 5 lignes). "
                "Pour repartir immédiatement à 0k tokens : (a) en mode interactif, demande `/compact` ; "
                "(b) en mode autonome Turbo (`always-proceed` + `Sandbox Off`), vérifie le jalon actif via `scripts/milestone_state.py verify` (ou enregistre tout blocage via `record-failure`), "
                "attends la fin des sous-agents actifs, mets à jour `handoff_relay.md` puis lance `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/context_relay.py --handoff <handoff_relay.md> [--state <milestones_state.json>] --model pro` et arrête-toi proprement !"
            )
        elif tier == 2:
            messages.append(
                f"[ALERTE CONTEXTE CRITIQUE — {tok_k}k tokens ≥ {crit_k}k] Limite Smart Zone atteinte (relais par jalon recommandé façon Ralph/GSD) ! "
                "STOP aux lectures PNG/gros fichiers dans le parent : mode Parent Ultra-Mince strict (sous-agents jetables → résumé ≤ 5 lignes → `kill`). "
                "Dès la fin du jalon/lot en cours : (a) en interactif, demande `/compact [suite]` ; "
                "(b) en autonome Turbo, exécute `milestone_state.py verify` puis `scripts/context_relay.py --handoff ... --state ... --model pro` pour repartir à 0k sans Context Rot."
            )
        else:
            messages.append(
                f"[GARDE CONTEXTE — {tok_k}k tokens] Mode Parent Ultra-Mince (Smart Zone < {crit_k}k) : zéro lecture PNG brute ni gros write_file dans le parent "
                "(délègue à des sous-agents jetables ≤ 60 steps puis `kill` après bilan ≤ 10 lignes). Prévois `/compact` ou `context_relay.py --state ...` à la fin du jalon en cours."
            )

    # Post-milestone compaction nudge (once per cleared certification milestone when context >= 120k)
    if inv_num == 0 and tier < 2 and is_cad_active_conv(state, conv_id):
        ms_ts = float(state.get("milestone_cleared_at") or 0.0)
        last_ms = float(c_entry.get("last_milestone_compact_ts") or 0.0)
        if ms_ts > last_ms and ctx_tokens >= PARENT_MILESTONE_COMPACT_MIN_TOKENS:
            c_entry["last_milestone_compact_ts"] = ms_ts
            changed = True
            tok_k = ctx_tokens // 1000
            messages.append(
                f"[JALON CERTIFIÉ — COMPACTAGE RECOMMANDÉ ({tok_k}k tokens)] Le lot CAO vient d'être certifié (0 pièce dirty). "
                "Recommande à l'utilisateur d'exécuter `/compact` avant d'attaquer la prochaine grosse tâche pour garder une session rapide et sans context rot."
            )

    return messages, changed


def sample_host_ram_and_mcp():
    """O(1) < 2 ms read of Linux /proc/meminfo + SolidCraft MCP daemon RSS (no subprocess)."""
    avail_pct = 100.0
    avail_mib = 0.0
    total_mib = 0.0
    mcp_rss_gib = 0.0
    mcp_pid = None
    try:
        mem_tot = mem_avail = 0
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_tot = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
                if mem_tot and mem_avail:
                    break
        if mem_tot > 0:
            total_mib = mem_tot / 1024.0
            avail_mib = mem_avail / 1024.0
            avail_pct = (mem_avail / float(mem_tot)) * 100.0
    except Exception:
        pass

    try:
        page_sz = os.sysconf("SC_PAGE_SIZE")
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as cf:
                    cmd = cf.read().decode("utf-8", errors="ignore").replace("\x00", " ").lower()
                if "solidcraft" in cmd and "mcp" in cmd:
                    with open(f"/proc/{pid}/statm", "r", encoding="utf-8") as sf:
                        rss_pages = int(sf.read().split()[1])
                    rss_gb = (rss_pages * page_sz) / (1024.0 ** 3)
                    if rss_gb > mcp_rss_gib:
                        mcp_rss_gib = rss_gb
                        mcp_pid = pid
            except Exception:
                continue
    except Exception:
        pass

    return {
        "avail_pct": avail_pct,
        "avail_mib": avail_mib,
        "total_mib": total_mib,
        "mcp_rss_gib": mcp_rss_gib,
        "mcp_pid": mcp_pid,
    }


def evaluate_ram_guard(state, conv_id, now, sample=None):
    """
    Warn once per cooldown window if available host RAM < RAM_MIN_AVAIL_PCT
    or SolidCraft MCP daemon RSS >= MCP_MAX_RSS_GIB, steering heavy rebuilds
    to stateless `solidcraft --cli run / eval / snapshot`.
    """
    info = sample if isinstance(sample, dict) else sample_host_ram_and_mcp()
    avail_pct = float(info.get("avail_pct", 100.0))
    mcp_gb = float(info.get("mcp_rss_gib", 0.0))
    low_ram = info.get("total_mib", 0.0) > 0 and avail_pct < RAM_MIN_AVAIL_PCT
    mcp_leak = mcp_gb >= MCP_MAX_RSS_GIB
    if not low_ram and not mcp_leak:
        return [], False

    c_entry = get_conv_entry(state, conv_id)
    last_ts = float(c_entry.get("last_ram_warn_ts") or 0.0)
    if (now - last_ts) < RAM_WARN_COOLDOWN_SEC:
        return [], False

    c_entry["last_ram_warn_ts"] = now
    parts = []
    if low_ram:
        parts.append(f"RAM libre {avail_pct:.1f}% ({info.get('avail_mib', 0):.0f} MiB < {RAM_MIN_AVAIL_PCT:.0f}%)")
    if mcp_leak:
        pid_tag = f" PID {info.get('mcp_pid')}" if info.get("mcp_pid") else ""
        parts.append(f"démon `solidcraft --cli mcp`{pid_tag} à {mcp_gb:.2f} GiB RSS (≥ {MCP_MAX_RSS_GIB:.1f} GiB)")
    msg = (
        f"[ALERTE RAM / ANTI-OOM — {', '.join(parts)}] "
        "Pour éviter toute fuite mémoire MCP ou OOM : exécute les gros rebuilds/exports/snapshots via "
        "`solidcraft --cli run / eval / snapshot` (processus stateless qui rend 100 % de sa RAM à l'OS), "
        "évite `sketch.edit {restore_marker:false}`, sauvegarde ton WIP fréquemment et ne lance aucun OCCT lourd en parallèle."
    )
    return [msg], True


def is_tamper_shell_cmd(cmd):
    """
    Detect genuine shell/Python writes or deletions targeting `.cad_gates_certified.json`
    or `guard_state/`, while avoiding false positives when merely appending human notes
    to a `.md`/`.txt`/`.log` file that mentions the word `guard_state`.
    """
    if not cmd or "run_cad_gates.py" in cmd or not TAMPER_CMD_RE.search(cmd):
        return False
    # Check each shell segment independently so a mention in `echo`/`cat >> log.md`
    # does not trigger unless `.cad_gates_certified.json` or `guard_state` is the target.
    for seg in split_shell_segments(cmd):
        if not TAMPER_CMD_RE.search(seg) or not WRITE_OP_RE.search(seg):
            continue
        # Direct redirection into the protected target
        if re.search(r"(?:>>|(?<![=!<>2-])>(?!=))\s*['\"]?[^\s'\"]*(?:\.cad_gates_certified\.json|guard_state)", seg, re.IGNORECASE):
            return True
        # Destructive/mutating file utilities directly referencing protected target as an argument
        if re.search(r"\b(?:rm|mv|cp|tee|touch|truncate|sed\s+-i)\b[^\n]*(?:\.cad_gates_certified\.json|guard_state)", seg, re.IGNORECASE):
            return True
        # Python / script mutating calls — allow benign writes exclusively to .md/.txt/.log docs
        if re.search(r"(?:open\s*\([^)]*['\"][wa]|write_text|write_bytes|json\.dump\(|os\.remove|unlink|shutil\.)", seg, re.IGNORECASE):
            # If the ONLY write target is clearly a markdown/log file and NOT the protected path, allow
            if re.search(r"(?:open\s*\([^)]*(?:\.cad_gates_certified\.json|guard_state)|(?:\.cad_gates_certified\.json|guard_state)[^\n]{0,80}(?:write_text|write_bytes|unlink|remove|dump)|(?:remove|unlink|rmtree|move|copy)\s*\([^)]*(?:\.cad_gates_certified\.json|guard_state))", seg, re.IGNORECASE):
                return True
            # Generic python inline script mentioning target + write op without clear .md/.log target -> deny conservatively
            if not re.search(r"\.(?:md|txt|log)\b", seg, re.IGNORECASE):
                return True
    return False


def has_explicit_user_override(payload):
    txt = (payload.get("lastUserInput") or "").lower()
    return any(p in txt for p in USER_OVERRIDE_PHRASES)


def has_explicit_plan_override(payload):
    if has_explicit_user_override(payload):
        return True
    txt = (payload.get("lastUserInput") or "").lower()
    return any(p in txt for p in PLAN_OVERRIDE_PHRASES)


def check_manufacturing_plan_relaxation(tname, args, payload):
    """
    v4.0.0 Anti-Cheat DFM Contract Lock:
    Prevents a builder agent from relaxing an existing `print_manufacturing_plan.json`
    (e.g., weakening `ZERO_SUPPORT` -> `MINIMAL_INTERNAL_SUPPORTS`/`SUPPORTS_ALLOWED`,
    or injecting `allow_floating_islands: true` / `human_approved_waiver: true`)
    without explicit human authorization in `lastUserInput`.
    Creating a brand-new plan in Phase 1 or tightening rules remains 100% ALLOWED.
    """
    if has_explicit_plan_override(payload):
        return None
    if tname in ("write_file", "edit_file"):
        target_path = str(args.get("Path") or args.get("path") or "")
        if os.path.basename(target_path) != PLAN_FILENAME:
            return None
        if not os.path.exists(target_path):
            # Brand-new plan creation in Phase 1: block forbidden bypass keys even on init
            new_blob = str(args.get("Content") or args.get("Replacement") or "")
            for bk in PLAN_FORBIDDEN_BYPASS_KEYS:
                if re.search(rf'"{bk}"\s*:\s*(?:true|[1-9])', new_blob, re.IGNORECASE):
                    return (
                        f"VETO ANTI-TRICHE CONTRAT DFM : injection de `{bk}` dans `{PLAN_FILENAME}` interdite sans "
                        "accord humain explicite. Corrige la géométrie (arrivées progressives <= 45°) au lieu d'assouplir l'audit !"
                    )
            return None

        # Existing plan on disk: compare old vs proposed
        if tname == "edit_file":
            pairs = []
            if args.get("Edits"):
                for e in args.get("Edits") or []:
                    if isinstance(e, dict):
                        pairs.append((str(e.get("Target") or ""), str(e.get("Replacement") or "")))
            else:
                pairs.append((str(args.get("Target") or ""), str(args.get("Replacement") or "")))
            for old_s, new_s in pairs:
                for bk in PLAN_FORBIDDEN_BYPASS_KEYS:
                    if re.search(rf'"{bk}"\s*:\s*(?:true|[1-9])', new_s, re.IGNORECASE) and not re.search(rf'"{bk}"\s*:\s*(?:true|[1-9])', old_s, re.IGNORECASE):
                        return (
                            f"VETO ANTI-TRICHE CONTRAT DFM : ajout de `{bk}` dans `{PLAN_FILENAME}` interdit ! "
                            "Un bâtisseur ne peut pas contourner ses propres règles DFM — corrige la géométrie ou demande l'accord explicite de l'utilisateur."
                        )
                old_pols = [m.upper() for m in re.findall(r'"supports_policy"\s*:\s*"([^"]+)"', old_s, re.IGNORECASE)]
                new_pols = [m.upper() for m in re.findall(r'"supports_policy"\s*:\s*"([^"]+)"', new_s, re.IGNORECASE)]
                for op, npol in zip(old_pols, new_pols):
                    if PLAN_POLICY_STRICTNESS.get(npol, 0) < PLAN_POLICY_STRICTNESS.get(op, 0):
                        return (
                            f"VETO ANTI-TRICHE CONTRAT DFM : assouplissement interdit de `supports_policy` (`{op}` → `{npol}`) "
                            f"dans `{PLAN_FILENAME}`. Ajoute des arrivées progressives <= 45° / treillis auto-porteur au lieu d'abaisser le contrat DFM !"
                        )
            return None

        # write_file overwriting existing plan: parse both JSONs and check every existing part_id
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                old_doc = json.load(f)
            new_doc = json.loads(str(args.get("Content") or ""))
            old_map = {str(p.get("part_id")): p for p in (old_doc.get("parts") or []) if isinstance(p, dict)}
            for p in (new_doc.get("parts") or []):
                if not isinstance(p, dict):
                    continue
                pid = str(p.get("part_id") or "")
                op_entry = old_map.get(pid) or {}
                for bk in PLAN_FORBIDDEN_BYPASS_KEYS:
                    if p.get(bk) and not op_entry.get(bk):
                        return (
                            f"VETO ANTI-TRICHE CONTRAT DFM : injection de `{bk}` sur `{pid}` dans `{PLAN_FILENAME}` interdite sans accord humain explicite."
                        )
                old_pol = str(op_entry.get("supports_policy") or "").upper()
                new_pol = str(p.get("supports_policy") or "").upper()
                if old_pol and new_pol and PLAN_POLICY_STRICTNESS.get(new_pol, 0) < PLAN_POLICY_STRICTNESS.get(old_pol, 0):
                    return (
                        f"VETO ANTI-TRICHE CONTRAT DFM : assouplissement interdit de `supports_policy` sur `{pid}` (`{old_pol}` → `{new_pol}`) "
                        f"dans `{PLAN_FILENAME}`."
                    )
        except Exception:
            pass
        return None

    if tname == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if PLAN_FILENAME in cmd and WRITE_OP_RE.search(cmd) and "run_cad_gates.py" not in cmd:
            if any(tok in cmd.lower() for tok in ("allow_floating_islands", "human_approved_waiver", "minimal_internal_supports", "supports_allowed", "legacy_sketch_ok", "legacy_max_features")):
                return (
                    f"VETO ANTI-TRICHE CONTRAT DFM : modification shell assouplissant `{PLAN_FILENAME}` (ou injectant `legacy_*`) interdite !"
                )
    return None


def is_readonly_command(cmd):
    s = (cmd or "").strip()
    if not s:
        return True
    # Any redirection or subshell/python execution might mutate files
    if any(tok in s for tok in (">", "python", "solidcraft", "AppRun", "freecad", "zip", "mv ", "cp ")):
        return False
    low = s.lower()
    for pref in READONLY_CMD_PREFIXES:
        if low == pref or low.startswith(pref + " ") or low.startswith(pref + "\t"):
            return True
    return False


def is_ignored_step_path(abs_path, roots=None):
    bn = os.path.basename(abs_path).lower()
    if not bn.endswith((".step", ".stp")):
        return True
    if ".bak" in bn or bn.startswith((".tmp_", "tmp_", "~")):
        return True
    rel = abs_path
    for r in (roots or []):
        r_abs = os.path.abspath(r)
        if abs_path.startswith(r_abs + os.sep):
            rel = os.path.relpath(abs_path, r_abs)
            break
    parts = [p.lower() for p in rel.split(os.sep)]
    skip_exact_low = {d.lower() for d in SKIP_DIR_EXACT}
    for part in parts[:-1]:
        if not part or part == ".":
            continue
        if part.startswith(".") or part in skip_exact_low:
            return True
        if any(sub in part for sub in SKIP_DIR_SUBSTR):
            return True
    return False


def scan_modified_steps(roots, since_ts):
    modified = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        base_depth = root.rstrip(os.sep).count(os.sep)
        for cur, dirs, files in os.walk(root):
            depth = cur.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= 6:
                dirs[:] = []
            else:
                dirs[:] = [
                    d for d in dirs
                    if d not in SKIP_DIR_EXACT
                    and not d.startswith(".")
                    and not any(sub in d.lower() for sub in SKIP_DIR_SUBSTR)
                ]
            for fn in files:
                low = fn.lower()
                if not low.endswith((".step", ".stp")):
                    continue
                if ".bak" in low or low.startswith((".tmp_", "tmp_", "~")):
                    continue
                ap = os.path.abspath(os.path.join(cur, fn))
                try:
                    st = os.stat(ap)
                except OSError:
                    continue
                if st.st_mtime >= since_ts:
                    modified.append((ap, st.st_mtime))
    return modified


def find_project_dir_for_step(step_path, roots):
    cur = os.path.dirname(os.path.abspath(step_path))
    norm_roots = [os.path.abspath(r) for r in roots]
    for _ in range(5):
        for marker in (CERT_FILENAME, PLAN_FILENAME, LEDGER_FILENAME):
            if os.path.exists(os.path.join(cur, marker)):
                return cur
        if cur in norm_roots:
            break
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.dirname(os.path.abspath(step_path))


def load_json_safe(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def lookup_plan_flags(project_dir, step_path):
    plan = load_json_safe(os.path.join(project_dir, PLAN_FILENAME))
    if not isinstance(plan, dict) or not isinstance(plan.get("parts"), list):
        return False, False, None, False
    ap = os.path.abspath(step_path)
    bn = os.path.basename(ap)
    for part in plan["parts"]:
        if not isinstance(part, dict):
            continue
        sf = part.get("step_file", "")
        cand = os.path.abspath(os.path.join(project_dir, sf)) if sf else ""
        if cand == ap or os.path.basename(sf) == bn:
            return (
                bool(part.get("internal_hidden", False)),
                bool(part.get("fastener_free", False)),
                part.get("part_id"),
                True,
            )
    return False, False, None, True


def reconcile_dirty_steps(state, roots, now):
    """
    Reconcile all dirty `.step` files against:
      Proof A: Exact SHA-256 present in `<project>/.cad_gates_certified.json`
               (written ONLY by `run_cad_gates.py EXIT 0`).
      Proof B: Runtime `invoke_subagent` timestamps AFTER `modified_at` for:
               - `cad-expert-zebra-surface` (unless `internal_hidden: true`)
               - `cad-workflow-retrospective` (Agent #17, ALWAYS required)
    Returns list of uncertified items with human-readable missing reasons.
    """
    dirty = state.get("dirty_steps", {})
    invoked = state.get("invoked_reviewers", {})
    uncertified = []
    to_delete = []
    certified_cleared = 0

    for ap, info in list(dirty.items()):
        if not os.path.exists(ap):
            to_delete.append(ap)
            continue

        try:
            cur_sha = sha256_file(ap)
        except OSError:
            continue

        # If file changed again on disk outside tracked scan, bump modified_at!
        if info.get("sha256") != cur_sha:
            info["sha256"] = cur_sha
            info["modified_at"] = now

        mod_ts = float(info.get("modified_at", 0.0))
        proj_dir = find_project_dir_for_step(ap, roots)
        internal_hidden, _fastener_free, part_id, plan_valid = lookup_plan_flags(proj_dir, ap)
        # If the project has a valid print_manufacturing_plan.json list, only enforce on registered manufactured parts
        # (ignores auxiliary pose/fastener/assembly helper STEP exports while still catching malformed/unregistered projects).
        if plan_valid and part_id is None:
            to_delete.append(ap)
            continue

        missing = []

        # Proof A: run_cad_gates.py cryptographic certification matching exact SHA-256
        cert = load_json_safe(os.path.join(proj_dir, CERT_FILENAME))
        cert_ok = False
        if isinstance(cert, dict):
            parts_map = cert.get("parts", {})
            rec = parts_map.get(ap)
            if not rec:
                # Fallback by normalized path
                for k, v in parts_map.items():
                    if os.path.abspath(k) == ap:
                        rec = v
                        break
            if isinstance(rec, dict) and rec.get("sha256") == cur_sha and rec.get("verdict") == "PASS":
                cert_ok = True
                if "internal_hidden" in rec:
                    internal_hidden = bool(rec["internal_hidden"])

        if not cert_ok:
            missing.append(
                f"run_cad_gates.py PASS sur SHA-256 {cur_sha[:10]} (absent/obsolète dans {os.path.basename(proj_dir)}/{CERT_FILENAME})"
            )

        # Proof B: Runtime anti-self-approval proof (real subagent invocations AFTER mod_ts
        # OR matching exact reviewed SHA-256 so untouched re-copies never trigger redundant re-audits)
        rev_hashes = state.get("reviewed_hashes") or {}
        if not internal_hidden:
            z_ts = float(invoked.get("cad-expert-zebra-surface", 0.0))
            z_sha = (rev_hashes.get("cad-expert-zebra-surface") or {}).get(ap)
            if z_ts < mod_ts and z_sha != cur_sha:
                missing.append("agent indépendant `cad-expert-zebra-surface` non invoqué après modification")

        r_ts = float(invoked.get("cad-workflow-retrospective", 0.0))
        r_sha = (rev_hashes.get("cad-workflow-retrospective") or {}).get(ap)
        if r_ts < mod_ts and r_sha != cur_sha:
            missing.append("Agent #17 `cad-workflow-retrospective` non invoqué après modification")

        if not missing:
            to_delete.append(ap)
            state.setdefault("certified_hashes", {})[ap] = cur_sha
            certified_cleared += 1
        else:
            uncertified.append({
                "path": ap,
                "name": os.path.basename(ap),
                "part_id": part_id or os.path.basename(ap),
                "project_dir": proj_dir,
                "sha256": cur_sha[:12],
                "missing": missing,
            })

    for ap in to_delete:
        dirty.pop(ap, None)

    if certified_cleared > 0 and not dirty:
        state["milestone_cleared_at"] = now

    return uncertified


def format_block_reason(context_label, uncertified):
    lines = [
        f"VETO HOOK ANTI-CONTOURNEMENT ({context_label}) : {len(uncertified)} pièce(s) .step modifiée(s) non certifiée(s) :",
    ]
    projects = set()
    for item in uncertified[:6]:
        projects.add(item["project_dir"])
        lines.append(f"  - {item['name']} (sha={item['sha256']}): " + " ; ".join(item["missing"]))
    if len(uncertified) > 6:
        lines.append(f"  ... (+{len(uncertified) - 6} autre(s) pièce(s))")
    proj_hint = sorted(projects)[0] if projects else "<projet>"
    lines.append(
        "ACTION REQUISE AVANT LIVRAISON / OUVERTURE SOLIDCRAFT : "
        "(1) Invoquer les sous-agents indépendants manquants (`cad-expert-zebra-surface` profil pur + Zébrure, puis Agent #17 `cad-workflow-retrospective`), "
        "(2) Consigner leurs verdicts + SHA-256 exact dans `cad_review_ledger.json`, "
        f"(3) Exécuter `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py --project {proj_hint} --fast-track` "
        "(ou `--require-dfa --require-reviews` pour une livraison complète) jusqu'à EXIT 0."
    )
    return "\n".join(lines)


def ingest_recent_steps(state, roots, now, since_ts, conv_id=None):
    modified = scan_modified_steps(roots, since_ts)
    dirty = state.setdefault("dirty_steps", {})
    cert_hashes = state.setdefault("certified_hashes", {})
    found_new = 0
    for ap, _mtime in modified:
        if is_ignored_step_path(ap, roots):
            continue
        try:
            cur_sha = sha256_file(ap)
        except OSError:
            continue
        prev = dirty.get(ap)
        if not prev and cert_hashes.get(ap) == cur_sha:
            continue
        if not prev or prev.get("sha256") != cur_sha:
            cert_hashes.pop(ap, None)
            by_conv = dict(prev.get("edit_counts_by_conv") or {}) if prev else {}
            if conv_id and conv_id != "_default":
                by_conv[conv_id] = int(by_conv.get(conv_id, 0)) + 1
            entry = {
                "sha256": cur_sha,
                "modified_at": now,
                "first_seen_at": prev.get("first_seen_at", now) if prev else now,
                "edit_count": (int(prev.get("edit_count", 1)) + 1) if prev else 1,
                "edit_counts_by_conv": by_conv,
            }
            if conv_id and conv_id != "_default":
                entry["modified_by_conv"] = conv_id
            dirty[ap] = entry
            found_new += 1
    state["last_scan_ts"] = now
    return found_new


def handle_pre_invocation(payload, state, state_path, roots, now):
    inv_num = int(payload.get("invocationNum", 0))
    conv_id = get_conv_id(payload)
    is_sub = is_subagent_session(payload)

    # Fast mid-turn check: every 5 calls for subagents (tight Smart-Zone), every 10 for parent
    check_mod = 5 if is_sub else 10
    if inv_num != 0:
        if inv_num % check_mod != 0:
            return {}
        ctx_msgs, ctx_changed = evaluate_context_guard(payload, state, conv_id, is_sub, inv_num)
        ram_msgs, ram_changed = evaluate_ram_guard(state, conv_id, now)
        if ctx_changed or ram_changed:
            save_state(state_path, state)
        all_msgs = ctx_msgs + ram_msgs
        if all_msgs:
            return {"injectSteps": [{"systemMessage": {"systemMessage": m}} for m in all_msgs]}
        return {}

    changed = False
    if is_conv_waiting(state, conv_id):
        set_conv_waiting(state, conv_id, False)
        changed = True

    # Catch any .step files written by subagents or background tasks while parent was idle!
    last_scan = float(state.get("last_scan_ts") or 0.0)
    if last_scan > 0:
        ingest_recent_steps(state, roots, now, last_scan - 2.0)
        changed = True

    if is_sub and inv_num == 0:
        c_entry = get_conv_entry(state, conv_id)
        if not c_entry.get("sub_start_ts"):
            c_entry["sub_start_ts"] = now
            c_entry["sub_model"] = str(payload.get("modelName") or "")
            changed = True
    uncertified = reconcile_dirty_steps(state, roots, now)
    ctx_msgs, ctx_changed = evaluate_context_guard(payload, state, conv_id, is_sub, inv_num)
    ram_msgs, ram_changed = evaluate_ram_guard(state, conv_id, now)
    if ctx_changed or ram_changed:
        changed = True
    if changed or state.get("dirty_steps"):
        save_state(state_path, state)

    inject = [{"systemMessage": {"systemMessage": m}} for m in (ctx_msgs + ram_msgs)]

    # Do not spam unrelated non-CAD sibling main conversations sharing the same workspace
    if not is_sub and not is_cad_active_conv(state, conv_id):
        return {"injectSteps": inject} if inject else {}

    # Anti-tunnel circuit-breaker:
    # - In a subagent: fire ONLY on .step files that THIS subagent itself re-exported >= 4 times
    #   (never pollute read-only FEM/CFD/Zebra/DFA experts or fresh builders with historical sibling thrashing!).
    # - In the CAD-active parent: fire once per new workspace thrashing milestone (deduplicated via last_cb_sig).
    dirty = state.get("dirty_steps", {})
    if is_sub:
        thrashing_items = [
            (p, int((info.get("edit_counts_by_conv") or {}).get(conv_id, 0)))
            for p, info in dirty.items()
            if int((info.get("edit_counts_by_conv") or {}).get(conv_id, 0)) >= 3
        ]
    else:
        thrashing_items = [
            (p, int(info.get("edit_count", 1)))
            for p, info in dirty.items()
            if int(info.get("edit_count", 1)) >= 3
        ]

    if thrashing_items:
        cb_sig = [[p, cnt] for p, cnt in sorted(thrashing_items)]
        c_entry = get_conv_entry(state, conv_id)
        if is_sub or c_entry.get("last_cb_sig") != cb_sig:
            c_entry["last_cb_sig"] = cb_sig
            save_state(state_path, state)
            thrashing = [f"{os.path.basename(p)} ({cnt} éditions)" for p, cnt in thrashing_items]
            msg = (
                f"[CIRCUIT-BREAKER ANTI-TUNNEL — ESCALADE TOP-DOWN OBLIGATOIRE] Pièce(s) ré-exportée(s) ≥ 3 fois sans converger : {', '.join(thrashing[:4])}. "
                "STOP ABSOLU aux coups de machette et « correctifs du correctif » en bout d'arbre ! "
                "Remonter EN HAUT (Porte A `cad-architecture-change-gate` + `00_Master_Parameters.json` + Master Sketches), "
                "nommer la cause architecturale racine, retravailler l'architecture simplement et redescendre DE ZÉRO (0 legacy, 100 % esquisses 0 DOF)."
            )
            inject.append({"systemMessage": {"systemMessage": msg}})
            return {"injectSteps": inject}

    if uncertified and not is_sub:
        names = ", ".join(u["name"] for u in uncertified[:4])
        msg = (
            f"[CAD Workflow Guard actif] {len(uncertified)} fichier(s) .step modifié(s) en attente de certification "
            f"({names}). Ouverture SolidCraft GUI, packaging et fin de tour restent verrouillés jusqu'à passage de "
            "cad-expert-zebra-surface + cad-workflow-retrospective + run_cad_gates.py (EXIT 0)."
        )
        inject.append({"systemMessage": {"systemMessage": msg}})

    return {"injectSteps": inject} if inject else {}


def handle_pre_tool_use(payload, state, state_path, roots, now):
    tc = payload.get("toolCall") or {}
    tname = tc.get("name", "")
    args = tc.get("args") or {}
    conv_id = get_conv_id(payload)

    # 0. Two-way Automatic Model Tiering on invoke_subagent (only when Model is unset/"inherit")
    if tname == "invoke_subagent":
        # Block a Tier-2 bloated subagent from spawning further subagents instead of returning to parent
        if is_subagent_session(payload):
            my_entry = (state.get("conv_state") or {}).get(conv_id)
            if isinstance(my_entry, dict) and int(my_entry.get("sub_budget_tier") or 0) >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        f"VETO BUDGET SOUS-AGENT CRITIQUE : tu as déjà dépassé {SUBAGENT_STEPS_CRIT} steps ou "
                        f"{SUBAGENT_CTX_CRIT_TOKENS // 1000}k tokens. Interdiction de lancer un sous-agent imbriqué — "
                        "sauvegarde ton WIP et rends immédiatement la main au parent."
                    ),
                }
        sub_type = str(args.get("TypeName") or "").strip()
        req_model = str(args.get("Model") or "").strip().lower()
        parent_model = str(payload.get("modelName") or "").strip().lower()
        if req_model in ("", "inherit"):
            if sub_type in FLASH_TIER_AGENTS:
                return {"decision": "allow", "overwrite": {"Model": "flash"}}
            if sub_type in PRO_TIER_AGENTS and any(k in parent_model for k in ("flash", "-low", "lite")):
                return {"decision": "allow", "overwrite": {"Model": "pro"}}
        return {"decision": "allow"}

    # 0b. Anti-reuse guard on send_message to a subagent that already hit CRITICAL budget (tier >= 2)
    if tname == "send_message":
        recipient = str(args.get("Recipient") or "").strip()
        if recipient:
            cs = state.get("conv_state") or {}
            rec_entry = cs.get(recipient) if isinstance(cs, dict) else None
            if isinstance(rec_entry, dict) and int(rec_entry.get("sub_budget_tier") or 0) >= 2:
                return {
                    "decision": "deny",
                    "reason": (
                        f"VETO ANTI-TUNNEL SOUS-AGENT : le sous-agent `{recipient[:8]}` a déjà atteint son budget critique "
                        f"(≥ {SUBAGENT_STEPS_CRIT} steps ou ≥ {SUBAGENT_CTX_CRIT_TOKENS // 1000}k tokens). "
                        "Clôture-le (`manage_subagents kill`) et délègue cette nouvelle passe à un sous-agent NEUF via `invoke_subagent`."
                    ),
                }
        return {"decision": "allow"}

    # 1. Anti-tampering on write_file / edit_file + v4.0.0 Anti-Cheat DFM Contract Lock
    if tname in ("write_file", "edit_file"):
        target_path = str(args.get("Path") or args.get("path") or "")
        if CERT_FILENAME in target_path or "/guard_state/" in target_path.replace("\\", "/"):
            return {
                "decision": "deny",
                "reason": (
                    f"VETO ANTI-FALSIFICATION : modification directe de `{os.path.basename(target_path)}` interdite. "
                    "Seul `run_cad_gates.py` (EXIT 0) est autorisé à générer `.cad_gates_certified.json`."
                ),
            }
        plan_veto = check_manufacturing_plan_relaxation(tname, args, payload)
        if plan_veto:
            return {"decision": "deny", "reason": plan_veto}
        return {"decision": "allow"}

    if tname != "run_command":
        return {"decision": "allow"}

    cmd = str(args.get("CommandLine") or args.get("command") or "")

    # 2. Anti-tampering via shell commands (segment-aware, avoids false positives on .md log notes)
    if is_tamper_shell_cmd(cmd):
        return {
            "decision": "deny",
            "reason": (
                "VETO ANTI-FALSIFICATION : toute écriture ou suppression manuelle de `.cad_gates_certified.json` "
                "ou `guard_state/` via shell est interdite. Exécutez `run_cad_gates.py`."
            ),
        }
    plan_cmd_veto = check_manufacturing_plan_relaxation(tname, args, payload)
    if plan_cmd_veto:
        return {"decision": "deny", "reason": plan_cmd_veto}

    # 2b. Anti-hang blocker on unbounded `find /` filesystem crawls (hangs 10+ min!)
    if is_unsafe_root_find(cmd):
        return {
            "decision": "deny",
            "reason": (
                "VETO ANTI-GEL : `find /` sans `-maxdepth 1..4` gèle 10+ minutes sur `/proc`/`/sys`/`/mnt`. "
                "Pour l'interpréteur Python OCCT pur, utiliser directement `~/.local/share/cad-studio-occt-venv/bin/python` "
                "(`$CAD_OCCT_PYTHON`) ou `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py`."
            ),
        }

    # 2c. Zero-FreeCAD runtime guard when pure-Python OCCT venv is installed (Invariant #1)
    if OCCT_VENV_PYTHON and os.path.exists(OCCT_VENV_PYTHON) and is_freecad_cli_command(cmd):
        return {
            "decision": "deny",
            "reason": (
                "VETO ZÉRO-FREECAD (Invariant #1) : `freecadcmd` / FreeCAD est interdit lorsque le venv OCCT pur est installé. "
                "Pour la métrologie/audit B-Rep en lecture seule, utilise directement `~/.local/share/cad-studio-occt-venv/bin/python` "
                "avec `sys.path.insert(0, os.path.expanduser('~/.gemini/config/plugins/cad-engineering-studio/scripts')); from occt_backend import App, Part` "
                "(×5 plus rapide, zéro FreeCAD). Pour toute édition 3D, utilise SolidCraft MCP ou `solidcraft --cli run`."
            ),
        }

    # Fast path for pure read-only commands
    if is_readonly_command(cmd):
        return {"decision": "allow"}

    # Record start timestamp before potentially mutating commands (per conversation)
    set_conv_pre_cmd_ts(state, conv_id, now)
    save_state(state_path, state)

    # 3. Check if command attempts SolidCraft GUI launch or final delivery packaging (ALWAYS workspace-wide!)
    is_gui_launch = is_gui_launch_command(cmd)
    is_delivery_pkg = is_delivery_package_command(cmd)

    if is_gui_launch or is_delivery_pkg:
        if has_explicit_user_override(payload):
            return {"decision": "allow"}
        gui_targets = extract_gui_target_files(cmd) if (is_gui_launch and not is_delivery_pkg) else []
        if is_gui_launch and not is_delivery_pkg:
            sub_res = evaluate_subassembly_gui_launch(gui_targets, roots, payload.get("cwd"))
            if sub_res is not None:
                if sub_res["allow"]:
                    return {"decision": "allow"}
                return {"decision": "deny", "reason": sub_res["reason"]}
        uncertified = reconcile_dirty_steps(state, roots, now)
        save_state(state_path, state)
        if uncertified:
            blocking = uncertified
            if is_gui_launch and not is_delivery_pkg:
                blocking = filter_uncertified_for_gui_targets(uncertified, gui_targets)
            if blocking:
                label = "Ouverture SolidCraft GUI" if is_gui_launch else "Packaging Livrable PDF/ZIP"
                return {
                    "decision": "deny",
                    "reason": format_block_reason(label, blocking),
                }

    # 4. Anti-hang watchdog: auto-inject NotificationTimeoutSeconds on long-capable non-daemon commands
    #    that omitted it so NO background command can ever freeze silently for 15+ min!
    if (
        not is_gui_launch
        and not args.get("IsDaemon")
        and not args.get("NotificationTimeoutSeconds")
        and not cmd.strip().startswith(("git commit", "git add", "git push", "git tag"))
        and WATCHDOG_CMD_RE.search(cmd)
    ):
        timeout_s = 600 if HEAVY_SOLVER_RE.search(cmd) else 180
        return {"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": timeout_s}}

    return {"decision": "allow"}


def handle_post_tool_use(payload, state, state_path, roots, now):
    tc = payload.get("toolCall") or {}
    tname = tc.get("name", "")
    args = tc.get("args") or {}
    err = payload.get("error")
    conv_id = get_conv_id(payload)
    is_sub = is_subagent_session(payload)

    # 1. Track real subagent invocations (anti-self-approval proof)
    if tname == "invoke_subagent":
        if not err:
            sub_type = str(args.get("TypeName") or "").strip()
            if sub_type:
                state.setdefault("invoked_reviewers", {})[sub_type] = now
                if sub_type in ("cad-expert-zebra-surface", "cad-workflow-retrospective"):
                    r_map = state.setdefault("reviewed_hashes", {}).setdefault(sub_type, {})
                    for ap, dinfo in (state.get("dirty_steps") or {}).items():
                        sha = dinfo.get("sha256")
                        if not sha and os.path.exists(ap):
                            try:
                                sha = sha256_file(ap)
                            except OSError:
                                sha = None
                        if sha:
                            r_map[ap] = sha
                if sub_type.startswith("cad-") and not is_sub:
                    mark_cad_active_conv(state, conv_id)
                # Passive ETA telemetry seed: capture subagent metadata for <1ms Stop recording
                res_txt = str(payload.get("result") or payload.get("toolResult") or payload.get("toolOutput") or payload.get("response") or "")
                m_cid = re.search(r"""['"]conversationId['"]\s*:\s*['"]([0-9a-f-]{36})['"]""", res_txt)
                if m_cid:
                    sc_entry = get_conv_entry(state, m_cid.group(1))
                    sc_entry["sub_type"] = sub_type
                    sc_entry["sub_role"] = str(args.get("Role") or "")[:90]
                    sc_entry["sub_model"] = str(args.get("Model") or payload.get("modelName") or "pro")
                    sc_entry["sub_start_ts"] = now
            set_conv_waiting(state, conv_id, True)
            save_state(state_path, state)
        return {}

    if tname == "send_message":
        if not err:
            set_conv_waiting(state, conv_id, True)
            save_state(state_path, state)
        return {}

    # 2. Detect newly created/modified `.step` files after run_command or SolidCraft MCP
    should_scan = False
    is_solidcraft_mcp = False
    if tname == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if not is_readonly_command(cmd):
            should_scan = True
    elif tname == "call_mcp_tool":
        srv = str(args.get("ServerName") or "").lower()
        mcp_tool = str(args.get("ToolName") or "").lower()
        if "solidcraft" in srv:
            is_solidcraft_mcp = True
            if not is_sub:
                mark_cad_active_conv(state, conv_id)
            if mcp_tool in ("call_command", "batch"):
                should_scan = True

    if not should_scan:
        if is_solidcraft_mcp:
            save_state(state_path, state)
        return {}

    pre_ts = get_conv_pre_cmd_ts(state, conv_id)
    last_scan = float(state.get("last_scan_ts") or 0.0)
    candidates = [now - 10.0]
    if pre_ts > 0 and (now - pre_ts) < 600.0:
        candidates.append(pre_ts - 1.0)
    if last_scan > 0 and (now - last_scan) < 3600.0:
        candidates.append(last_scan - 2.0)
    since_ts = min(candidates)
    found_new = ingest_recent_steps(state, roots, now, since_ts, conv_id=conv_id)
    if found_new > 0 and not is_sub:
        mark_cad_active_conv(state, conv_id)
    # Always reconcile (clears dirty steps right after a successful run_cad_gates.py!)
    reconcile_dirty_steps(state, roots, now)
    save_state(state_path, state)
    return {}


def _record_subagent_eta_passive(payload, state, state_path, now):
    """< 1 ms passive duration logging into cad_eta_learner on subagent Stop (zero overhead, fail-safe)."""
    try:
        conv_id = get_conv_id(payload)
        c_entry = get_conv_entry(state, conv_id)
        if c_entry.get("eta_logged"):
            return
        start_ts = float(c_entry.get("sub_start_ts") or 0.0)
        dur = (now - start_ts) if start_ts > 0 else 0.0
        if dur < 5.0 or dur > 14400.0:
            return
        sub_type = str(c_entry.get("sub_type") or "")
        sub_role = str(c_entry.get("sub_role") or "")
        if not sub_type.startswith("cad-") and not sub_role:
            return
        ctx_tokens, latest_step = read_transcript_metrics(
            payload.get("transcriptPath"),
            payload.get("initialNumSteps", 0),
        )
        scripts_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import cad_eta_learner as eta_mod
        cat = eta_mod.classify_operation(sub_type, sub_role)
        if eta_mod.record_observation(
            category=cat,
            duration_sec=dur,
            agent_type=sub_type,
            model_tier=str(c_entry.get("sub_model") or payload.get("modelName") or "pro"),
            steps=latest_step,
            tokens_k=ctx_tokens // 1000,
            role=sub_role,
            source="hook_subagent_stop",
            obs_id=f"sub:{conv_id}",
        ):
            c_entry["eta_logged"] = True
            save_state(state_path, state)
    except Exception:
        pass


def handle_stop(payload, state, state_path, roots, now):
    # Never block subagents returning to their parent (passively record real timing in < 1 ms!)
    if is_subagent_session(payload):
        _record_subagent_eta_passive(payload, state, state_path, now)
        return {}

    # Never loop infinitely if Stop hook already forced a continuation this turn
    if payload.get("continuationActive"):
        return {}

    # Only gate normal model completions (never fight user cancel / errors / limits)
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}

    conv_id = get_conv_id(payload)

    # Allow clean pause when background tasks / subagents are still running for THIS conversation!
    if payload.get("fullyIdle") is False or is_conv_waiting(state, conv_id):
        return {}

    # Do not block unrelated sibling non-CAD conversations sharing the same workspace
    if not is_cad_active_conv(state, conv_id):
        return {}

    # Allow clean exit when this conversation just handed off to a fresh 0k-token relay via context_relay.py
    # (the new relay conversation is already registered in active_cad_convs and owns all dirty .step locks!)
    cs = state.get("conv_state") or {}
    if isinstance(cs.get(conv_id), dict) and cs[conv_id].get("relayed_to"):
        return {}

    # Respect explicit human user override in lastUserInput
    if has_explicit_user_override(payload):
        return {}

    # Allow genuine user checkpoints (CP1/CP2/Option A vs B architecture validation) without forcing bypass!
    # SolidCraft GUI launch & delivery ZIP/PDF remain strictly locked in PreToolUse until full certification.
    tp = payload.get("transcriptPath")
    last_txt = read_last_assistant_text(tp)
    if is_user_checkpoint_pause(last_txt):
        return {}

    # Never fight our own [ALERTE CONTEXTE CRITIQUE >= 300k] guard when the parent saves a handoff
    # and asks the user to run `/compact` (dirty .step stays locked in guard_state across compaction!).
    if last_txt and "/compact" in last_txt.lower() and not DELIVERY_CLAIM_RE.search(last_txt):
        ctx_tokens, _ = read_transcript_metrics(tp, payload.get("initialNumSteps", 0))
        if ctx_tokens >= PARENT_CTX_CRIT_TOKENS:
            return {}

    uncertified = reconcile_dirty_steps(state, roots, now)
    save_state(state_path, state)
    if uncertified:
        return {
            "decision": "continue",
            "reason": format_block_reason("Stop / Livraison Utilisateur", uncertified),
        }
    return {}


def cli_status(ws_dir):
    roots = [os.path.abspath(ws_dir)]
    sp = get_state_path(roots)
    state = load_state(sp)
    uncertified = reconcile_dirty_steps(state, roots, time.time())
    print(json.dumps({
        "state_path": sp,
        "uncertified_count": len(uncertified),
        "uncertified": uncertified,
        "active_cad_convs": state.get("active_cad_convs", []),
        "invoked_reviewers": state.get("invoked_reviewers", {}),
        "conv_state": state.get("conv_state", {}),
    }, indent=2, ensure_ascii=False))


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--status":
        ws = os.getcwd()
        if len(sys.argv) >= 4 and sys.argv[2] == "--workspace":
            ws = sys.argv[3]
        elif len(sys.argv) >= 3 and not sys.argv[2].startswith("--"):
            ws = sys.argv[2]
        cli_status(ws)
        sys.exit(0)

    raw = sys.stdin.read()
    if not raw.strip():
        emit({})
        sys.exit(0)

    try:
        payload = json.loads(raw)
    except Exception:
        emit({})
        sys.exit(0)

    event = payload.get("hookEventName", "")
    roots = get_workspace_roots(payload)
    state_path = get_state_path(roots)
    state = load_state(state_path)
    now = time.time()

    try:
        if event == "PreInvocation":
            res = handle_pre_invocation(payload, state, state_path, roots, now)
        elif event == "PreToolUse":
            res = handle_pre_tool_use(payload, state, state_path, roots, now)
        elif event == "PostToolUse":
            res = handle_post_tool_use(payload, state, state_path, roots, now)
        elif event == "Stop":
            res = handle_stop(payload, state, state_path, roots, now)
        else:
            res = {}
        emit(res)
    except Exception:
        # Fail-safe strict protojson on unexpected error
        if event == "PreToolUse":
            emit({"decision": "allow"})
        else:
            emit({})
    sys.exit(0)


if __name__ == "__main__":
    main()
