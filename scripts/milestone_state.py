#!/usr/bin/env python3
"""
CAD Engineering Studio — Deterministic Milestone State & Failure Memory (v1.0.0)
================================================================================
Generic, project-agnostic state engine inspired by Ralph/GSD (`prd.json` fresh
context per milestone), Anthropic long-running harnesses (`passes: true/false`
verified by executable checks), and `rbp-stack` Failure State Injection.

Why this exists:
  - LLMs in long sessions suffer from "context rot" & "context anxiety" (claiming
    a milestone is done without verifying outputs, or repeating failed attempts
    after a fresh 0k relay).
  - This tool keeps a single atomic `milestones_state.json` on disk:
      1. A milestone can ONLY flip to `done` via `verify`, which deterministically
         checks every `required_files` (exists + non-empty + SHA-256 recorded)
         and runs optional `check_cmd` (must exit 0).
      2. Every failed check or recorded pitfall is stored in `failure_memory`
         (deduplicated) and automatically injected as compact "DO NOT REPEAT"
         Bookends into the next 0k conversation by `scripts/context_relay.py`.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time


VALID_STATUSES = {"pending", "in_progress", "done", "blocked"}


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_state(state_path):
    with open(state_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid state JSON root in {state_path}")
    data.setdefault("schema_version", "1.0")
    data.setdefault("project", "Autonomous Project")
    data.setdefault("milestones", [])
    data.setdefault("failure_memory", [])
    return data


def save_state(state_path, data):
    abs_path = os.path.abspath(state_path)
    parent = os.path.dirname(abs_path) or "."
    os.makedirs(parent, exist_ok=True)
    data["updated_at"] = _now_iso()
    fd, tmp = tempfile.mkstemp(prefix=".tmp_ms_", suffix=".json", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, abs_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return abs_path


def _find_milestone(data, mid):
    for m in data.get("milestones", []):
        if str(m.get("id")) == str(mid):
            return m
    return None


def record_failure_entry(data, milestone_id, cause, avoid):
    cause_s = (cause or "").strip()
    avoid_s = (avoid or "").strip()
    if not cause_s and not avoid_s:
        return False
    fm = data.setdefault("failure_memory", [])
    key = (str(milestone_id or "").strip(), cause_s.lower(), avoid_s.lower())
    for item in fm:
        if (
            str(item.get("milestone_id") or "").strip(),
            str(item.get("cause") or "").strip().lower(),
            str(item.get("avoid") or "").strip().lower(),
        ) == key:
            item["count"] = int(item.get("count") or 1) + 1
            item["last_seen"] = _now_iso()
            return True
    fm.append({
        "milestone_id": str(milestone_id or "").strip(),
        "cause": cause_s,
        "avoid": avoid_s,
        "count": 1,
        "last_seen": _now_iso(),
    })
    # Cap failure memory to latest 30 entries so prompts stay lean
    if len(fm) > 30:
        data["failure_memory"] = fm[-30:]
    return True


def verify_milestone(data, mid, summary="", timeout=120, cwd=None):
    """
    Deterministically verify a milestone:
      - All required_files exist and meet min_bytes (default 1 byte).
      - Optional check_cmd exits 0.
    Only marks status='done' if ALL checks pass; otherwise records structured
    failure_memory and returns (False, report).
    """
    m = _find_milestone(data, mid)
    if m is None:
        return False, {"ok": False, "error": f"Unknown milestone id: {mid}"}

    min_bytes = int(m.get("min_bytes") or 1)
    req_files = [str(p) for p in (m.get("required_files") or []) if str(p).strip()]
    missing = []
    file_hashes = {}
    for raw_p in req_files:
        p = raw_p if os.path.isabs(raw_p) else os.path.abspath(os.path.join(cwd or os.getcwd(), raw_p))
        if not os.path.isfile(p):
            missing.append(f"MISSING:{raw_p}")
            continue
        sz = os.path.getsize(p)
        if sz < min_bytes:
            missing.append(f"TOO_SMALL({sz}B<{min_bytes}B):{raw_p}")
            continue
        file_hashes[raw_p] = {"bytes": sz, "sha256": _sha256_file(p)[:16]}

    cmd_ok = True
    cmd_detail = None
    check_cmd = (m.get("check_cmd") or "").strip()
    if check_cmd and not missing:
        try:
            proc = subprocess.run(
                check_cmd,
                shell=True,
                cwd=cwd or os.getcwd(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout,
            )
            if proc.returncode != 0:
                cmd_ok = False
                tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-3:]
                cmd_detail = f"exit={proc.returncode}: {' | '.join(tail)}"[:240]
        except subprocess.TimeoutExpired:
            cmd_ok = False
            cmd_detail = f"check_cmd timed out after {timeout}s"
        except Exception as exc:
            cmd_ok = False
            cmd_detail = f"check_cmd exception: {exc}"

    if missing or not cmd_ok:
        reasons = []
        if missing:
            reasons.append("Fichiers requis non valides: " + ", ".join(missing[:5]))
        if not cmd_ok:
            reasons.append(f"check_cmd échoué ({cmd_detail})")
        cause = " ; ".join(reasons)
        avoid = f"Ne pas marquer `{mid}` terminé avant génération complète des fichiers requis et validation `check_cmd` EXIT 0."
        record_failure_entry(data, mid, cause, avoid)
        if m.get("status") == "pending":
            m["status"] = "in_progress"
        return False, {"ok": False, "id": mid, "missing": missing, "cmd_error": cmd_detail}

    m["status"] = "done"
    m["verified_at"] = _now_iso()
    m["verified_files"] = file_hashes
    if summary.strip():
        m["summary"] = summary.strip()
    # Passive < 1 ms ETA observation if started_at was tracked
    try:
        started_s = m.get("started_at")
        if started_s:
            import cad_eta_learner as _eta
            t0 = _eta._parse_iso_ts(started_s)
            if t0 is not None:
                _eta.record_observation(
                    category=str(m.get("category") or ""),
                    duration_sec=time.time() - t0,
                    role=str(m.get("title") or mid),
                    source="milestone_verify",
                    obs_id=f"ms:{data.get('project', 'proj')}:{mid}",
                )
    except Exception:
        pass
    return True, {"ok": True, "id": mid, "verified_files": file_hashes, "verified_at": m["verified_at"]}


def render_bookends_brief(state_path, max_failures=6):
    """
    Build a surgical <= 25-line Smart-Zone Bookends briefing for 0k relays:
      - Progress & verified DONE milestones (never redo)
      - Exact NEXT open milestone + required deliverables
      - Active Failure Memory (DO NOT REPEAT rules)
    """
    data = load_state(state_path)
    ms_list = data.get("milestones") or []
    done = [m for m in ms_list if m.get("status") == "done"]
    open_ms = [m for m in ms_list if m.get("status") != "done"]
    nxt = open_ms[0] if open_ms else None

    lines = [
        f"### État Vérifié des Jalons ({len(done)}/{len(ms_list)} DONE) — `{data.get('project', 'Projet')}`",
    ]
    if done:
        done_ids = ", ".join(f"`{m['id']}`" for m in done)
        lines.append(f"- **Déjà vérifiés (NE PAS REFAIRE)** : {done_ids}")
    if nxt:
        lines.append(f"- **PROCHAIN JALON ACTIF** : **`{nxt['id']}` — {nxt.get('title', '')}** (status=`{nxt.get('status', 'pending')}`)")
        req = nxt.get("required_files") or []
        if req:
            shown = ", ".join(f"`{os.path.basename(str(p))}`" for p in req[:5])
            extra = f" (+{len(req) - 5})" if len(req) > 5 else ""
            lines.append(f"  - Livrables vérifiés requis : {shown}{extra}")
        if nxt.get("check_cmd"):
            lines.append(f"  - Gate de validation : `{nxt['check_cmd'][:110]}`")
        if len(open_ms) > 1:
            rem = ", ".join(f"`{m['id']}`" for m in open_ms[1:6])
            lines.append(f"- **Restants ensuite** : {rem}")
    else:
        lines.append("- **TOUS LES JALONS SONT VÉRIFIÉS `DONE` !**")

    fm = data.get("failure_memory") or []
    if fm:
        lines.append("- **MÉMOIRE D'ÉCHECS (NE PAS RÉPÉTER)** :")
        for item in fm[-max_failures:]:
            mid = item.get("milestone_id") or "*"
            cnt = int(item.get("count") or 1)
            badge = f" (×{cnt})" if cnt > 1 else ""
            cause = (item.get("cause") or "")[:120]
            avoid = (item.get("avoid") or "")[:140]
            lines.append(f"  * `[{mid}{badge}]` {cause} → **Règle** : {avoid}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Deterministic Milestone State & Failure Memory (v1.0.0)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a new milestones_state.json")
    p_init.add_argument("--state", required=True)
    p_init.add_argument("--project", default="Autonomous CAD Project")
    p_init.add_argument("--from-json", default=None, help="Optional JSON file containing milestones array")
    p_init.add_argument("--overwrite", action="store_true")

    p_add = sub.add_parser("add", help="Add or update a milestone entry")
    p_add.add_argument("--state", required=True)
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--require-file", action="append", default=[])
    p_add.add_argument("--min-bytes", type=int, default=1)
    p_add.add_argument("--check-cmd", default="")
    p_add.add_argument("--status", choices=sorted(VALID_STATUSES), default="pending")

    p_ver = sub.add_parser("verify", help="Deterministically verify required files & check_cmd before marking DONE")
    p_ver.add_argument("--state", required=True)
    p_ver.add_argument("--id", required=True)
    p_ver.add_argument("--summary", default="")
    p_ver.add_argument("--timeout", type=int, default=120)
    p_ver.add_argument("--cwd", default=None)

    p_fail = sub.add_parser("record-failure", help="Record a structured failure rule (Failure State Injection)")
    p_fail.add_argument("--state", required=True)
    p_fail.add_argument("--id", required=True)
    p_fail.add_argument("--cause", required=True)
    p_fail.add_argument("--avoid", required=True)

    p_brief = sub.add_parser("brief", help="Render compact Smart-Zone Bookends briefing")
    p_brief.add_argument("--state", required=True)
    p_brief.add_argument("--max-failures", type=int, default=6)

    args = parser.parse_args()

    if args.cmd == "init":
        if os.path.exists(args.state) and not args.overwrite:
            print(f"ERROR: State file already exists (use --overwrite): {args.state}", file=sys.stderr)
            sys.exit(1)
        milestones = []
        if args.from_json:
            with open(args.from_json, "r", encoding="utf-8") as f:
                raw = json.load(f)
            milestones = raw.get("milestones", raw) if isinstance(raw, dict) else raw
        data = {
            "schema_version": "1.0",
            "project": args.project,
            "milestones": milestones,
            "failure_memory": [],
        }
        p = save_state(args.state, data)
        print(json.dumps({"status": "INITIALIZED", "state": p, "milestones": len(milestones)}, ensure_ascii=False))
        return

    data = load_state(args.state)

    if args.cmd == "add":
        existing = _find_milestone(data, args.id)
        entry = existing if existing is not None else {"id": args.id}
        entry["title"] = args.title
        entry["status"] = args.status
        entry["required_files"] = list(args.require_file or [])
        entry["min_bytes"] = int(args.min_bytes)
        entry["check_cmd"] = args.check_cmd
        entry.setdefault("verified_at", None)
        entry.setdefault("summary", "")
        if existing is None:
            data.setdefault("milestones", []).append(entry)
        save_state(args.state, data)
        print(json.dumps({"status": "SAVED", "id": args.id, "milestones": len(data["milestones"])}, ensure_ascii=False))
        return

    if args.cmd == "verify":
        ok, report = verify_milestone(data, args.id, summary=args.summary, timeout=args.timeout, cwd=args.cwd)
        save_state(args.state, data)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        sys.exit(0 if ok else 1)

    if args.cmd == "record-failure":
        record_failure_entry(data, args.id, args.cause, args.avoid)
        save_state(args.state, data)
        print(json.dumps({"status": "FAILURE_RECORDED", "total_failures": len(data["failure_memory"])}, ensure_ascii=False))
        return

    if args.cmd == "brief":
        print(render_bookends_brief(args.state, max_failures=args.max_failures))
        return


if __name__ == "__main__":
    main()
