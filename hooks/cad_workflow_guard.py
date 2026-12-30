#!/usr/bin/env python3
"""
CAD Engineering Studio — Non-Bypassable Runtime Workflow Guard (v3.1.0)
=======================================================================
100 % domain-agnostic Antigravity lifecycle hook (`hooks.json`) that makes
short-circuiting CAD quality gates technically impossible:

  1. PostToolUse (`run_command`, `call_mcp_tool`, `invoke_subagent`, `send_message`):
     - Detects any `.step` / `.stp` part created or modified in the workspace and
       marks its exact SHA-256 + modification timestamp as DIRTY/UNCERTIFIED in
       external plugin state (`$PLUGIN_DATA/guard_state/<ws_hash>.json`).
     - Records real runtime invocations of independent reviewer subagents
       (`cad-expert-zebra-surface`, `cad-workflow-retrospective`,
        `cad-architecture-change-gate`, `cad-expert-dfa-assembly-bom`) so the
       main agent CANNOT forge `cad_review_ledger.json` without calling them.
     - Reconciles dirty `.step` files against `<project>/.cad_gates_certified.json`
       (written ONLY by `run_cad_gates.py EXIT 0`) + runtime reviewer timestamps.

  2. PreToolUse (`run_command`, `write_file`, `edit_file`):
     - ANTI-TAMPER: Hard-denies any direct write/edit/delete of
       `.cad_gates_certified.json` or `guard_state/`.
     - DELIVERY BLOCKER: Hard-denies launching SolidCraft GUI or packaging final
       delivery archives (`.zip`/`.pdf`) while ANY modified `.step` file in the
       workspace remains uncertified.

  3. Stop (main agent only — never blocks subagents or `continuationActive: true`):
     - Hard-blocks ending a turn (`{"decision": "continue"}`) if modified `.step`
       files remain uncertified and the agent is not waiting on a background subagent.

  4. PreInvocation (`invocationNum == 0`):
     - Resets the `waiting_for_subagent` flag on each new turn/wakeup and injects
       a single concise reminder if uncertified `.step` files are pending.

Strict protojson contract: ALWAYS exits 0 and writes valid camelCase JSON to stdout.
"""

import hashlib
import json
import os
import re
import sys
import tempfile
import time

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

REVIEWER_SUBAGENTS = {
    "cad-expert-zebra-surface",
    "cad-workflow-retrospective",
    "cad-architecture-change-gate",
    "cad-expert-dfa-assembly-bom",
    "cad-redteam-auditor",
    "cad-expert-materials-dfm",
}

DELIVERY_GUI_RE = re.compile(
    r"(?:^|[\s;|&(/])solidcraft(?:\s|$)(?!.*(?:--cli|--headless|--version|--help|\bmcp\b|\bserve\b))",
    re.IGNORECASE,
)
DELIVERY_GUI_XDG_RE = re.compile(
    r"\b(?:xdg-open|open)\b[^\n]*\.(?:sc|step|stp)\b",
    re.IGNORECASE,
)
DELIVERY_PACKAGE_RE = re.compile(
    r"(?:\bzip\b|\bzipfile\b|Pack_Complet[^\s'\"]*\.zip|Dossier_[^\s'\"]*\.pdf|Livraison[^\s'\"]*\.(?:zip|pdf))",
    re.IGNORECASE,
)
TAMPER_CMD_RE = re.compile(
    r"(?:\.cad_gates_certified\.json|guard_state)",
    re.IGNORECASE,
)
WRITE_OP_RE = re.compile(
    r"(?:(?:>>|(?<![=!<>2-])>(?!=))\s*['\"]?[^\s'\"]*(?:\.cad_gates_certified\.json|guard_state)|\b(?:rm|mv|cp|tee|touch|truncate)\b|\bsed\s+-i|open\s*\([^)]*['\"][wa]|write_text|write_bytes|json\.dump|os\.remove|unlink|shutil\.)",
    re.IGNORECASE,
)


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
        base_dir = os.path.join(os.path.expanduser("~"), ".cache", "cad-engineering-studio")
    state_dir = os.path.join(base_dir, "guard_state")
    os.makedirs(state_dir, exist_ok=True)
    key_src = "|".join(sorted(roots)) if roots else "global"
    ws_hash = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
    return os.path.join(state_dir, f"{ws_hash}.json")


def load_state(state_path):
    default = {
        "version": "3.1.0",
        "dirty_steps": {},
        "invoked_reviewers": {},
        "waiting_for_subagent": False,
        "pre_cmd_ts": 0.0,
        "last_scan_ts": 0.0,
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


def has_explicit_user_override(payload):
    txt = (payload.get("lastUserInput") or "").lower()
    return any(p in txt for p in USER_OVERRIDE_PHRASES)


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
    if not isinstance(plan, dict):
        return False, False, None
    ap = os.path.abspath(step_path)
    bn = os.path.basename(ap)
    for part in plan.get("parts", []):
        sf = part.get("step_file", "")
        cand = os.path.abspath(os.path.join(project_dir, sf)) if sf else ""
        if cand == ap or os.path.basename(sf) == bn:
            return (
                bool(part.get("internal_hidden", False)),
                bool(part.get("fastener_free", False)),
                part.get("part_id"),
            )
    return False, False, None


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
        plan_exists = os.path.exists(os.path.join(proj_dir, PLAN_FILENAME))
        internal_hidden, _fastener_free, part_id = lookup_plan_flags(proj_dir, ap)
        # If the project has a print_manufacturing_plan.json, only enforce on registered manufactured parts
        # (ignores auxiliary pose/fastener/assembly helper STEP exports while still catching unregistered projects).
        if plan_exists and part_id is None:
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

        # Proof B: Runtime anti-self-approval proof (real subagent invocations AFTER mod_ts)
        if not internal_hidden:
            z_ts = float(invoked.get("cad-expert-zebra-surface", 0.0))
            if z_ts < mod_ts:
                missing.append("agent indépendant `cad-expert-zebra-surface` non invoqué après modification")

        r_ts = float(invoked.get("cad-workflow-retrospective", 0.0))
        if r_ts < mod_ts:
            missing.append("Agent #17 `cad-workflow-retrospective` non invoqué après modification")

        if not missing:
            to_delete.append(ap)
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


def ingest_recent_steps(state, roots, now, since_ts):
    modified = scan_modified_steps(roots, since_ts)
    dirty = state.setdefault("dirty_steps", {})
    for ap, _mtime in modified:
        if is_ignored_step_path(ap, roots):
            continue
        try:
            cur_sha = sha256_file(ap)
        except OSError:
            continue
        prev = dirty.get(ap)
        if not prev or prev.get("sha256") != cur_sha:
            dirty[ap] = {
                "sha256": cur_sha,
                "modified_at": now,
                "first_seen_at": prev.get("first_seen_at", now) if prev else now,
                "edit_count": (int(prev.get("edit_count", 1)) + 1) if prev else 1,
            }
    state["last_scan_ts"] = now


def handle_pre_invocation(payload, state, state_path, roots, now):
    inv_num = int(payload.get("invocationNum", 0))
    if inv_num != 0:
        return {}

    changed = False
    if state.get("waiting_for_subagent"):
        state["waiting_for_subagent"] = False
        changed = True

    # Catch any .step files written by subagents or background tasks while parent was idle!
    last_scan = float(state.get("last_scan_ts") or 0.0)
    if last_scan > 0:
        ingest_recent_steps(state, roots, now, last_scan - 2.0)
        changed = True

    uncertified = reconcile_dirty_steps(state, roots, now)
    if changed or state.get("dirty_steps"):
        save_state(state_path, state)

    # Anti-tunnel circuit-breaker: fires in BOTH parent and subagent if any .step is re-exported >= 4 times!
    dirty = state.get("dirty_steps", {})
    thrashing = [
        f"{os.path.basename(p)} ({int(info.get('edit_count', 1))} éditions)"
        for p, info in dirty.items()
        if int(info.get("edit_count", 1)) >= 4
    ]
    if thrashing:
        msg = (
            f"[CIRCUIT-BREAKER ANTI-TUNNEL] Pièce(s) ré-exportée(s) ≥ 4 fois sans converger : {', '.join(thrashing[:4])}. "
            "STOP aux micro-ajustements essais/erreurs (±1–2 mm) en 3D ! "
            "Calculez la chaîne de cotes exacte dans `00_Master_Parameters.json` / Master Sketch ou escaladez à `cad-architecture-change-gate`."
        )
        return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}

    if uncertified and not is_subagent_session(payload):
        names = ", ".join(u["name"] for u in uncertified[:4])
        msg = (
            f"[CAD Workflow Guard actif] {len(uncertified)} fichier(s) .step modifié(s) en attente de certification "
            f"({names}). Ouverture SolidCraft GUI, packaging et fin de tour restent verrouillés jusqu'à passage de "
            "cad-expert-zebra-surface + cad-workflow-retrospective + run_cad_gates.py (EXIT 0)."
        )
        return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}
    return {}


def handle_pre_tool_use(payload, state, state_path, roots, now):
    tc = payload.get("toolCall") or {}
    tname = tc.get("name", "")
    args = tc.get("args") or {}

    # 1. Anti-tampering on write_file / edit_file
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
        return {"decision": "allow"}

    if tname != "run_command":
        return {"decision": "allow"}

    cmd = str(args.get("CommandLine") or args.get("command") or "")

    # 2. Anti-tampering via shell commands
    if TAMPER_CMD_RE.search(cmd) and WRITE_OP_RE.search(cmd) and "run_cad_gates.py" not in cmd:
        return {
            "decision": "deny",
            "reason": (
                "VETO ANTI-FALSIFICATION : toute écriture ou suppression manuelle de `.cad_gates_certified.json` "
                "ou `guard_state/` via shell est interdite. Exécutez `run_cad_gates.py`."
            ),
        }

    # Fast path for pure read-only commands
    if is_readonly_command(cmd):
        return {"decision": "allow"}

    # Record start timestamp before potentially mutating commands
    state["pre_cmd_ts"] = now
    save_state(state_path, state)

    # 3. Check if command attempts SolidCraft GUI launch or final delivery packaging
    is_gui_launch = bool(DELIVERY_GUI_RE.search(cmd) or DELIVERY_GUI_XDG_RE.search(cmd))
    is_delivery_pkg = bool(DELIVERY_PACKAGE_RE.search(cmd)) and not cmd.strip().startswith(("unzip -l", "ls ", "pdfinfo"))

    if is_gui_launch or is_delivery_pkg:
        if has_explicit_user_override(payload):
            return {"decision": "allow"}
        uncertified = reconcile_dirty_steps(state, roots, now)
        save_state(state_path, state)
        if uncertified:
            label = "Ouverture SolidCraft GUI" if is_gui_launch else "Packaging Livrable PDF/ZIP"
            return {
                "decision": "deny",
                "reason": format_block_reason(label, uncertified),
            }

    return {"decision": "allow"}


def handle_post_tool_use(payload, state, state_path, roots, now):
    tc = payload.get("toolCall") or {}
    tname = tc.get("name", "")
    args = tc.get("args") or {}
    err = payload.get("error")

    # 1. Track real subagent invocations (anti-self-approval proof)
    if tname == "invoke_subagent":
        if not err:
            sub_type = str(args.get("TypeName") or "").strip()
            if sub_type:
                state.setdefault("invoked_reviewers", {})[sub_type] = now
            state["waiting_for_subagent"] = True
            save_state(state_path, state)
        return {}

    if tname == "send_message":
        if not err:
            state["waiting_for_subagent"] = True
            save_state(state_path, state)
        return {}

    # 2. Detect newly created/modified `.step` files after run_command or SolidCraft MCP
    should_scan = False
    if tname == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if not is_readonly_command(cmd):
            should_scan = True
    elif tname == "call_mcp_tool":
        srv = str(args.get("ServerName") or "").lower()
        mcp_tool = str(args.get("ToolName") or "").lower()
        if "solidcraft" in srv and mcp_tool in ("call_command", "batch"):
            should_scan = True

    if not should_scan:
        return {}

    pre_ts = float(state.get("pre_cmd_ts") or 0.0)
    last_scan = float(state.get("last_scan_ts") or 0.0)
    candidates = [now - 10.0]
    if pre_ts > 0 and (now - pre_ts) < 600.0:
        candidates.append(pre_ts - 1.0)
    if last_scan > 0 and (now - last_scan) < 3600.0:
        candidates.append(last_scan - 2.0)
    since_ts = min(candidates)
    ingest_recent_steps(state, roots, now, since_ts)
    # Always reconcile (clears dirty steps right after a successful run_cad_gates.py!)
    reconcile_dirty_steps(state, roots, now)
    save_state(state_path, state)
    return {}


def handle_stop(payload, state, state_path, roots, now):
    # Never block subagents returning to their parent
    if is_subagent_session(payload):
        return {}

    # Never loop infinitely if Stop hook already forced a continuation this turn
    if payload.get("continuationActive"):
        return {}

    # Only gate normal model completions (never fight user cancel / errors / limits)
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}

    # Allow clean pause when background tasks / subagents are still running!
    if payload.get("fullyIdle") is False or state.get("waiting_for_subagent"):
        return {}

    # Respect explicit human user override in lastUserInput
    if has_explicit_user_override(payload):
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
        "invoked_reviewers": state.get("invoked_reviewers", {}),
        "waiting_for_subagent": state.get("waiting_for_subagent", False),
    }, indent=2, ensure_ascii=False))


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--status":
        ws = sys.argv[2] if len(sys.argv) >= 3 else os.getcwd()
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
