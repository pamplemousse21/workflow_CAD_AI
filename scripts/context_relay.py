#!/usr/bin/env python3
"""
CAD Engineering Studio — Autonomous Zero-Context Conversation Relay (v1.2.0)
============================================================================
100 % official, documented Antigravity `ConversationService` helper (HTTP+JSON via
`$ANTIGRAVITY_LS_ADDRESS` & `$ANTIGRAVITY_CSRF_TOKEN`) implementing Smart-Zone
Context Engineering (Google ADK Bookends + Ralph/GSD fresh-context-per-milestone
+ `rbp-stack` Failure State Injection via `--state milestones_state.json`) +
automatic sidebar decluttering (archives outgoing relay by default and safely
prunes superseded `N-2` ancestor relays without ever deleting referenced files).

How it works:
  1. Reads the caller's metadata (`projectId`, `environmentId`, `title`, `tags`,
     `conversationGroupId`) via `GetConversation`.
  2. Spawns a brand-new `0k`-token conversation in the EXACT same project/environment
     via `CreateConversation`, incrementing `[Relais #N]` in the title and passing a
     focused initial prompt pointing to `--handoff <handoff.md>`.
  3. Optionally preserves the sidebar group (`UpdateConversation`) and cleanly hands
     over `cad_workflow_guard.py` workspace certification state (`active_cad_convs` +
     `relayed_to`) so dirty `.step` locks remain 100 % intact in the fresh conversation
     while allowing the old bloated conversation to stop cleanly!

Usage:
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/context_relay.py \\
    --handoff /path/to/handoff_relay.md \\
    [--model pro|flash] [--title "..."] [--workspace /path/to/ws] \\
    [--next-step "Resume milestone X"] [--archive-old] [--dry-run]
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request


RELAY_TAG_RE = re.compile(r"^\[Relais #(\d+)\]\s*", re.IGNORECASE)


def _api_call(addr, csrf, method, body, timeout=15):
    url = f"http://{addr}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _next_relay_title(cur_title):
    base = (cur_title or "Session Autonome").strip()
    m = RELAY_TAG_RE.match(base)
    if m:
        n = int(m.group(1)) + 1
        return f"[Relais #{n}] " + base[m.end():].strip()
    return f"[Relais #2] {base}"


def _guard_state_path(ws_roots):
    base_dir = os.environ.get("PLUGIN_DATA")
    if not base_dir:
        ag_data = os.path.join(
            os.path.expanduser("~"), ".gemini", "antigravity", "plugin_data", "cad-engineering-studio"
        )
        base_dir = ag_data if os.path.isdir(ag_data) else os.path.join(
            os.path.expanduser("~"), ".cache", "cad-engineering-studio"
        )
    state_dir = os.path.join(base_dir, "guard_state")
    os.makedirs(state_dir, exist_ok=True)
    key_src = "|".join(sorted(os.path.abspath(r) for r in ws_roots if r)) if ws_roots else "global"
    ws_hash = hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:16]
    return os.path.join(state_dir, f"{ws_hash}.json")


def transfer_guard_state(ws_roots, old_cid, new_cid):
    """Transfer CAD guard active lock ownership from old_cid to new_cid cleanly."""
    if not ws_roots or not new_cid:
        return None
    sp = _guard_state_path(ws_roots)
    if not os.path.exists(sp):
        return None
    try:
        with open(sp, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            return None
        active = state.setdefault("active_cad_convs", [])
        if old_cid in active and new_cid not in active:
            active.append(new_cid)
        if old_cid:
            c_entry = state.setdefault("conv_state", {}).setdefault(old_cid, {})
            c_entry["relayed_to"] = new_cid
            c_entry["relayed_at"] = time.time()
        fd, tmp = tempfile.mkstemp(prefix=".tmp_relay_", suffix=".json", dir=os.path.dirname(sp))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp, sp)
        return sp
    except Exception:
        return None


def main():
    parser = argparse.ArgumentParser(description="Autonomous Zero-Context Conversation Relay via Antigravity ConversationService")
    parser.add_argument("--handoff", required=True, help="Path to self-contained handoff Markdown/JSON file")
    parser.add_argument("--fil-directeur", default=None, help="Optional persistent North-Star file (e.g. 00_FIL_DIRECTEUR.md) read alongside handoff")
    parser.add_argument("--state", default=None, help="Optional milestones_state.json (deterministic Ralph/GSD milestone + Failure Memory Bookends injection)")
    parser.add_argument("--model", default="pro", help="Model tier alias ('pro', 'flash', 'flash_lite') or explicit model ID (default: pro)")
    parser.add_argument("--title", default=None, help="Optional explicit title for the fresh relay conversation")
    parser.add_argument("--next-step", default="", help="Optional 1-line summary of the immediate next step to execute")
    parser.add_argument("--workspace", action="append", default=[], help="Workspace root(s) for guard_state ownership handover (defaults to cwd)")
    parser.add_argument("--tag", action="append", default=[], help="Additional tags to attach (repeatable)")
    parser.add_argument("--archive-old", action="store_true", help="(Deprecated — archiving old relay is now ON by default; kept for compat)")
    parser.add_argument("--keep-old", action="store_true", help="Keep the old superseded conversation visible in the sidebar (disable default auto-archive)")
    parser.add_argument("--no-prune-ancestors", action="store_true", help="Do not delete superseded N-2 ancestor relays listed in relay_chain.jsonl")
    parser.add_argument("--dry-run", action="store_true", help="Inspect current conversation & print CreateConversation payload without spawning")
    args = parser.parse_args()

    handoff_abs = os.path.abspath(args.handoff)
    if not os.path.exists(handoff_abs) or os.path.getsize(handoff_abs) == 0:
        print(f"ERROR: Handoff file missing or empty: {handoff_abs}", file=sys.stderr)
        sys.exit(1)

    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    old_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    env_pid = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()

    if not addr or not csrf:
        print("ERROR: ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN not set in shell environment.", file=sys.stderr)
        sys.exit(2)

    cur_meta, cur_ann = {}, {}
    if old_cid:
        try:
            cur = _api_call(addr, csrf, "GetConversation", {"conversationId": old_cid})
            cur_meta = cur.get("metadata") or {}
            cur_ann = cur.get("annotations") or {}
        except Exception as exc:
            print(f"WARN: GetConversation({old_cid[:8]}) failed: {exc}", file=sys.stderr)

    project_id = env_pid or str(cur_meta.get("projectId") or "").strip()
    environment_id = str(cur_meta.get("environmentId") or "").strip()
    group_id = str(cur_ann.get("conversationGroupId") or "").strip()
    cur_title = str(cur_ann.get("title") or "").strip()
    new_title = args.title.strip() if args.title else _next_relay_title(cur_title)

    tags = sorted(set(["auto-relay"] + [t for t in (cur_ann.get("tags") or []) if isinstance(t, str)] + list(args.tag or [])))

    next_line = f"\nProchaine étape immédiate : {args.next_step.strip()}\n" if args.next_step.strip() else "\n"
    fil_line = ""
    if args.fil_directeur and os.path.exists(os.path.abspath(args.fil_directeur)):
        fil_line = f" et le fil directeur persistant `{os.path.abspath(args.fil_directeur)}`"

    state_abs = None
    state_block = ""
    state_flag_hint = ""
    if args.state and os.path.exists(os.path.abspath(args.state)):
        state_abs = os.path.abspath(args.state)
        state_flag_hint = f" --state {state_abs}"
        try:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            if script_dir not in sys.path:
                sys.path.insert(0, script_dir)
            import milestone_state as ms_mod
            brief = ms_mod.render_bookends_brief(state_abs)
            state_block = f"\n\n{brief}\n"
        except Exception as exc:
            state_block = f"\n\n(État jalons disponible dans `{state_abs}` — erreur aperçu: {exc})\n"

    # Google ADK "Bookends" prompt structure: verified state & non-negotiable goal at TOP and BOTTOM
    prompt_text = (
        f"Relais autonome Smart-Zone à contexte neuf (0k tokens) prenant la suite de la conversation `{old_cid or 'précédente'}`.\n"
        f"Lis intégralement le fichier de handoff `{handoff_abs}`{fil_line} dès ton premier outil (`read_file`), "
        f"puis reprends immédiatement le travail là où il s'est arrêté sans JAMAIS refaire un jalon déjà vérifié `DONE`."
        f"{state_block}"
        f"{next_line}"
        f"Règles Smart-Zone (anti-Context Rot / Dumb Zone) : travaille en mode Parent Ultra-Mince (0 PNG lu dans le parent, "
        f"1 sous-agent jetable ≤ 60 steps / 120k par tâche atomique puis `kill` après bilan ≤ 10 lignes). "
        f"Ne déclare jamais un jalon fini sans vérification déterministe (`milestone_state.py verify` / auditeurs OCCT). "
        f"En mode autonome Turbo, relaie à `0k` entre deux jalons dès **`150k` tokens** (obligatoirement avant **`220k`**) via "
        f"`python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/context_relay.py --handoff <handoff.md>{state_flag_hint} --model pro` "
        f"après fin des sous-agents actifs et annulation de tes crons locaux."
    )

    req_body = {
        "title": new_title,
        "model": args.model,
        "tags": tags,
        "prompt": [{"text": prompt_text}],
    }
    if project_id:
        req_body["projectId"] = project_id
        if environment_id:
            req_body["environmentId"] = environment_id

    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "old_conversation_id": old_cid,
            "handoff": handoff_abs,
            "request": req_body,
        }, indent=2, ensure_ascii=False))
        sys.exit(0)

    try:
        res = _api_call(addr, csrf, "CreateConversation", req_body)
    except urllib.error.HTTPError as exc:
        body_err = exc.read().decode("utf-8", errors="ignore")
        print(f"ERROR: CreateConversation HTTP {exc.code}: {body_err}", file=sys.stderr)
        sys.exit(3)
    except Exception as exc:
        print(f"ERROR: CreateConversation failed: {exc}", file=sys.stderr)
        sys.exit(3)

    conv = res.get("conversation") or res
    new_cid = str(conv.get("id") or "").strip()
    if not new_cid:
        print(f"ERROR: CreateConversation returned no conversation id: {res}", file=sys.stderr)
        sys.exit(3)

    # Preserve sidebar group if present
    if group_id:
        try:
            _api_call(addr, csrf, "UpdateConversation", {
                "conversationId": new_cid,
                "annotations": {"conversationGroupId": group_id},
            })
        except Exception:
            pass

    # Default sidebar hygiene (v1.2.0): archive outgoing relay immediately so the left sidebar
    # stays clean with ONLY the active conversation, while preserving its scratch/handoff files!
    archived_old = False
    if old_cid and not args.keep_old:
        try:
            _api_call(addr, csrf, "UpdateConversation", {
                "conversationId": old_cid,
                "annotations": {"archived": True},
            })
            archived_old = True
        except Exception:
            pass

    ws_roots = args.workspace if args.workspace else [os.getcwd()]
    guard_updated = transfer_guard_state(ws_roots, old_cid, new_cid)

    # Append lineage entry to relay_chain.jsonl next to handoff & safely prune superseded N-2 ancestors
    chain_path = os.path.join(os.path.dirname(handoff_abs), "relay_chain.jsonl")
    pruned_ancestors = []
    if not args.no_prune_ancestors and os.path.isfile(chain_path):
        protected_paths = " ".join(
            p for p in (handoff_abs, os.path.abspath(args.fil_directeur) if args.fil_directeur else "", state_abs or "")
            if p
        )
        # Walk prior entries in the SAME lineage chain leading into old_cid
        try:
            prior_entries = []
            with open(chain_path, "r", encoding="utf-8") as cf:
                for line in cf:
                    line = line.strip()
                    if line:
                        try:
                            prior_entries.append(json.loads(line))
                        except Exception:
                            continue
            # Follow parent links backwards from old_cid to collect strictly older ancestors (N-2, N-3...)
            prev_by_to = {str(e.get("to") or ""): str(e.get("from") or "") for e in prior_entries}
            ancestors = []
            cur_ptr = prev_by_to.get(old_cid, "")
            visited = {old_cid, new_cid}
            while cur_ptr and cur_ptr not in visited:
                visited.add(cur_ptr)
                ancestors.append(cur_ptr)
                cur_ptr = prev_by_to.get(cur_ptr, "")
            # Only delete ancestors that were themselves spawned as auto-relays (appear as a `to` target),
            # never delete the original user conversation or any conversation whose scratch/ is referenced!
            spawned_set = {str(e.get("to") or "") for e in prior_entries}
            for anc_cid in ancestors:
                if anc_cid not in spawned_set:
                    continue
                if anc_cid in protected_paths:
                    # Referenced by active handoff/fil-directeur/state -> archive only, never delete!
                    try:
                        _api_call(addr, csrf, "UpdateConversation", {"conversationId": anc_cid, "annotations": {"archived": True}})
                    except Exception:
                        pass
                    continue
                try:
                    _api_call(addr, csrf, "DeleteConversation", {"conversationId": anc_cid})
                    pruned_ancestors.append(anc_cid)
                except Exception:
                    pass
        except Exception:
            pass

    try:
        with open(chain_path, "a", encoding="utf-8") as cf:
            cf.write(json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "from": old_cid,
                "to": new_cid,
                "title": new_title,
                "model": args.model,
                "handoff": handoff_abs,
                "fil_directeur": os.path.abspath(args.fil_directeur) if args.fil_directeur else None,
                "state_file": state_abs,
            }, ensure_ascii=False) + "\n")
    except Exception:
        pass

    out = {
        "status": "RELAY_STARTED",
        "old_conversation_id": old_cid,
        "new_conversation_id": new_cid,
        "new_conversation_link": f"[{new_title}](conversation://{new_cid})",
        "title": new_title,
        "model": args.model,
        "handoff": handoff_abs,
        "guard_state_transferred": bool(guard_updated),
        "old_archived": archived_old,
        "pruned_ancestor_relays": pruned_ancestors,
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
