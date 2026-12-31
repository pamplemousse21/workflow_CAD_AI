#!/usr/bin/env python3
"""
CAD Engineering Studio — Spec Lock & Change Request Manager (v5.0.1)
====================================================================
100 % project-agnostic Source-of-Truth manager stored inside `<workspace>/specs/`
(strictly decoupled from the plugin repository):

  - `<workspace>/specs/SPEC_<PartName>.md` : 1-page dated, versioned specification
    locked at CP0 before any Master Sketch or 3D rebuild.
  - `<workspace>/specs/CHANGE_REQUESTS.json` : auto-incremented CR ticket log
    (`CR-001`, `CR-002`, ...) tracking `OPEN | IN_SPEC | VERIFIED_3D | CLOSED`.

Backward compatibility:
  - If `<workspace>/specs/CHANGE_REQUESTS.json` does NOT exist, `check_workspace()`
    returns `PASS` (`status="NO_SPECS"`, zero false blocks on legacy workspaces).
  - As soon as `<workspace>/specs/CHANGE_REQUESTS.json` exists, `check_workspace()`
    enforces that every referenced part has `specs/SPEC_<Part>.md` AND zero tickets
    remain in `OPEN` or `IN_SPEC` (all must be `VERIFIED_3D` or `CLOSED`).

Exit codes:
  0 = OK / PASS
  2 = VETO (`OPEN` / `IN_SPEC` CR tickets or missing `SPEC_<Part>.md`)
  1 = CLI / usage error
"""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import sys

VALID_IMPACTS = ("FULL_REBUILD", "TARGETED")
VALID_STATUSES = ("OPEN", "IN_SPEC", "VERIFIED_3D", "CLOSED")
BLOCKING_STATUSES = ("OPEN", "IN_SPEC")
CR_FILENAME = "CHANGE_REQUESTS.json"


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _today_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _sanitize_part_name(part_name):
    cleaned = str(part_name or "").strip()
    if not cleaned:
        raise ValueError("Part name cannot be empty")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError(f"Invalid part name (path separator forbidden): {part_name!r}")
    return cleaned


def specs_dir(workspace):
    return os.path.join(os.path.abspath(workspace), "specs")


def cr_file_path(workspace):
    return os.path.join(specs_dir(workspace), CR_FILENAME)


def spec_file_path(workspace, part_name):
    return os.path.join(specs_dir(workspace), f"SPEC_{_sanitize_part_name(part_name)}.md")


def find_specs_root(project_dir):
    """
    Detect workspace root containing `specs/CHANGE_REQUESTS.json` in `project_dir`
    or its immediate parent directory. Returns None if neither exists.
    """
    if not project_dir:
        return None
    cur = os.path.abspath(project_dir)
    for cand in (cur, os.path.dirname(cur)):
        if cand and os.path.isfile(os.path.join(cand, "specs", CR_FILENAME)):
            return cand
    return None


def _load_cr_doc(workspace):
    path = cr_file_path(workspace)
    if not os.path.isfile(path):
        return {"schema": "cad_change_requests_v1", "updated_at": _now_iso(), "tickets": []}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return {"schema": "cad_change_requests_v1", "updated_at": _now_iso(), "tickets": data}
    if not isinstance(data, dict):
        raise ValueError(f"Invalid {CR_FILENAME}: root must be a JSON object")
    if "tickets" not in data or not isinstance(data["tickets"], list):
        data["tickets"] = []
    return data


def _save_cr_doc(workspace, doc):
    os.makedirs(specs_dir(workspace), exist_ok=True)
    doc["updated_at"] = _now_iso()
    path = cr_file_path(workspace)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path


def _next_cr_id(tickets):
    max_num = 0
    pat = re.compile(r"^CR-(\d+)$", re.IGNORECASE)
    for t in tickets:
        if not isinstance(t, dict):
            continue
        m = pat.match(str(t.get("id") or "").strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"CR-{max_num + 1:03d}"


def _build_spec_template(part_name, version, summary):
    date_str = _today_str()
    summary_line = (summary or "").strip() or "_À compléter en Porte CP0 (interview 5–10 Q avant Master Sketch)._"
    return f"""# SPEC — `{part_name}` (`{version}`)

- **Pièce** : `{part_name}`
- **Version** : `{version}`
- **Date** : `{date_str}`
- **Statut** : `CP0_LOCK`
- **Résumé fonctionnel** : {summary_line}

## 1. Exigences Verrouillées (`CR-*`)
| Ticket | Exigence Verrouillée | Pourquoi (décision) | Test Déterministe |
| :--- | :--- | :--- | :--- |
| `_CR-001_` | `_Exigence non négociable_` | `_Raison du choix / option écartée_` | `_Test OCCT / DFA chiffré_` |

## 2. Interfaces COTS
| Composant | Référence / STEP vérifié | Cotes d'interface critiques | Jeu fonctionnel | Source (`GIVEN`/`MEASURED`) |
| :--- | :--- | :--- | :--- | :--- |
| `_À renseigner_` | `_ex: component.step_` | `_entraxe, L×l×h_` | `_+0,20 mm_` | `MEASURED` |

## 3. Organes Démontables & Axe d'Extraction
| Organe | Axe d'extraction | Course libre (`mm`) | Jeu mini | Dégagement vérifié (`extraction_checks.json`) |
| :--- | :--- | :--- | :--- | :--- |
| `_À renseigner_` | `[0, 0, -1]` | `_40 mm_` | `_+0,8 mm_` | `☐` |

## 4. Sens Exact & Affleurement de Chaque Vis
| Fixation | Norme / Longueur | Côté tête (sens) | Affleurement peau externe | Rétention écrou / côté opposé | `fastener_checks.json` |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `_À renseigner_` | `_ISO 10642 M3×12_` | `outer` (tête fraisée dehors) | `≤ 0,15 mm` (`0` tige dépassante) | `DIN 985` dedans / press-fit profondeur ajustée | `☐` |

## 5. Joint & Gorge Droite (`v5.0`)
- **Matériau / section libre** : `_ex: cordon mousse Ø 2,0 mm / Viton 1,5 mm_`
- **Largeur × profondeur rigole** : `_ex: 2,30 × 1,25 mm_` (butée franche rigide)
- **Parois de gorge** : `100 %` droites et perpendiculaires au plan du joint (`0°` pente dans la rigole ; rampe `45°` SLA exclusivement sous/derrière la feuillure).

## 6. Bridages & Guidages
- **Arrêts axiaux / isostatisme** : `_ex: 1 pion rond + 1 oblong si > 80 mm_`
- **Axes longs imprimés** : `_tunnel dégagé +0,8..1,0 mm + 3 courtes bagues en sablier (8–10 mm, début/milieu/fin)_`

## 7. Tolérances & Procédé
- **Procédé / matière / `build_axis`** : `_SLA / FDM / CNC — +Z_`
- **Jeux clés** : `_glissant +0,15 mm/face | trappe +0,25 mm/face | passage vis Ø+0,30 mm_`

## 8. Masse Maximale
- **Cible (`g`)** : `_à fixer_` | **Plafond dur (`g`)** : `_à fixer_`

## 9. Waivers Signés (Dérogations Humaines)
| ID Waiver | Règle concernée | Justification & risque accepté | Date / Signataire |
| :--- | :--- | :--- | :--- |
| `_Aucun_` | — | — | — |

## 10. Checklist Tickets `CR`
- [ ] Tous les tickets `CR-*` de `{part_name}` dans `specs/{CR_FILENAME}` sont en statut `VERIFIED_3D` ou `CLOSED`.
"""


def init_spec(workspace, part_name, version="v1", summary="", force=False):
    part = _sanitize_part_name(part_name)
    os.makedirs(specs_dir(workspace), exist_ok=True)
    path = spec_file_path(workspace, part)
    if os.path.exists(path) and not force:
        return {"created": False, "updated": False, "path": path, "part": part, "message": "already exists (use --force to overwrite)"}
    content = _build_spec_template(part, version, summary)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return {"created": not force, "updated": bool(force), "path": path, "part": part}


def add_cr(workspace, part_name, title, impact, test, details="", rationale=""):
    part = _sanitize_part_name(part_name)
    imp = str(impact or "").strip().upper()
    if imp not in VALID_IMPACTS:
        raise ValueError(f"Invalid impact {impact!r}; expected one of {VALID_IMPACTS}")
    if not str(title or "").strip():
        raise ValueError("CR title cannot be empty")
    if not str(test or "").strip():
        raise ValueError("CR verification test cannot be empty")
    doc = _load_cr_doc(workspace)
    now = _now_iso()
    cr_id = _next_cr_id(doc["tickets"])
    ticket = {
        "id": cr_id,
        "part": part,
        "title": str(title).strip(),
        "impact": imp,
        "test": str(test).strip(),
        "details": str(details or "").strip(),
        "rationale": str(rationale or "").strip(),
        "status": "OPEN",
        "evidence": "",
        "created_at": now,
        "updated_at": now,
    }
    doc["tickets"].append(ticket)
    path = _save_cr_doc(workspace, doc)
    return ticket, path


def set_cr(workspace, cr_id, status, evidence=None, rationale=None):
    st = str(status or "").strip().upper()
    if st not in VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
    target_id = str(cr_id or "").strip().upper()
    path = cr_file_path(workspace)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"No {CR_FILENAME} found at {path}")
    doc = _load_cr_doc(workspace)
    found = None
    for t in doc["tickets"]:
        if isinstance(t, dict) and str(t.get("id") or "").strip().upper() == target_id:
            t["status"] = st
            if evidence is not None:
                t["evidence"] = str(evidence).strip()
            if rationale is not None:
                t["rationale"] = str(rationale).strip()
            t["updated_at"] = _now_iso()
            found = t
            break
    if found is None:
        raise KeyError(f"Change request ticket not found: {cr_id}")
    _save_cr_doc(workspace, doc)
    return found, path


def check_workspace(workspace, part=None, parts=None):
    """
    Validate SPEC_<Part>.md presence and CR ticket closure for `workspace`.
    Returns a structured dict with `ok` (bool), `verdict` ("PASS"|"VETO"),
    `status`, `missing_specs`, `open_tickets`, `checked_parts`, `cr_file`.
    When `parts` (iterable of part names/stems/group IDs) is supplied, scopes
    the check strictly to CR tickets referencing those identifiers (without
    failing on unrelated subassemblies or requiring specs for unticketed parts).
    """
    ws_abs = os.path.abspath(workspace)
    cr_path = cr_file_path(ws_abs)
    has_cr_file = os.path.isfile(cr_path)
    part_filter = _sanitize_part_name(part) if part else None

    if not has_cr_file and not part_filter:
        return {
            "ok": True,
            "verdict": "PASS",
            "status": "NO_SPECS",
            "workspace": ws_abs,
            "cr_file": cr_path,
            "checked_parts": [],
            "missing_specs": [],
            "open_tickets": [],
            "total_tickets": 0,
        }

    tickets = []
    if has_cr_file:
        try:
            doc = _load_cr_doc(ws_abs)
            tickets = [t for t in doc.get("tickets", []) if isinstance(t, dict)]
        except Exception as exc:
            return {
                "ok": False,
                "verdict": "VETO",
                "status": "INVALID_CR_JSON",
                "workspace": ws_abs,
                "cr_file": cr_path,
                "checked_parts": [],
                "missing_specs": [],
                "open_tickets": [],
                "total_tickets": 0,
                "error": str(exc),
            }

    if parts is not None:
        norm_set = {str(p).strip().lower() for p in parts if str(p).strip()}
        scoped_tickets = [t for t in tickets if str(t.get("part") or "").strip().lower() in norm_set]
        concerned_parts = sorted({str(t.get("part") or "").strip() for t in scoped_tickets if str(t.get("part") or "").strip()})
    elif part_filter:
        scoped_tickets = [t for t in tickets if str(t.get("part") or "").strip() == part_filter]
        concerned_parts = [part_filter]
    else:
        scoped_tickets = tickets
        concerned_parts = sorted({str(t.get("part") or "").strip() for t in tickets if str(t.get("part") or "").strip()})

    missing_specs = []
    for p in concerned_parts:
        sp = spec_file_path(ws_abs, p)
        if not os.path.isfile(sp):
            missing_specs.append({"part": p, "expected_spec": os.path.relpath(sp, ws_abs)})

    open_tickets = []
    for t in scoped_tickets:
        st = str(t.get("status") or "").strip().upper()
        if st in BLOCKING_STATUSES or st not in VALID_STATUSES:
            open_tickets.append({
                "id": t.get("id", "?"),
                "part": t.get("part", "?"),
                "status": st or "MISSING",
                "impact": t.get("impact", "?"),
                "title": t.get("title", ""),
            })

    ok = (not missing_specs) and (not open_tickets)
    return {
        "ok": ok,
        "verdict": "PASS" if ok else "VETO",
        "status": "PASS" if ok else "OPEN_CHANGE_REQUESTS_VETO",
        "workspace": ws_abs,
        "cr_file": cr_path if has_cr_file else None,
        "checked_parts": concerned_parts,
        "missing_specs": missing_specs,
        "open_tickets": open_tickets,
        "total_tickets": len(scoped_tickets),
    }


def format_check_summary(res):
    if res["ok"]:
        if res["status"] == "NO_SPECS":
            return "SPEC/CR CHECK: PASS (no specs/CHANGE_REQUESTS.json — backward-compatible)"
        return (
            f"SPEC/CR CHECK: PASS ({len(res['checked_parts'])} part(s), "
            f"{res['total_tickets']} ticket(s) VERIFIED_3D/CLOSED)"
        )
    if res.get("status") == "INVALID_CR_JSON":
        return f"OPEN_CHANGE_REQUESTS_VETO: malformed {CR_FILENAME}: {res.get('error')}"
    parts = []
    for m in res.get("missing_specs", []):
        parts.append(f"MISSING_SPEC:{m['part']} ({m['expected_spec']})")
    for t in res.get("open_tickets", []):
        parts.append(f"{t['id']} [{t['part']}|{t['status']}|{t['impact']}] {t['title']}")
    return "OPEN_CHANGE_REQUESTS_VETO: " + " ; ".join(parts)


def main():
    parser = argparse.ArgumentParser(description="CAD Spec Lock & Change Request Manager (v5.0.1)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-spec", help="Create or update <workspace>/specs/SPEC_<Part>.md")
    p_init.add_argument("--workspace", required=True)
    p_init.add_argument("--part", required=True)
    p_init.add_argument("--version", default="v1")
    p_init.add_argument("--summary", default="")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing SPEC_<Part>.md")

    p_add = sub.add_parser("add-cr", help="Add an auto-incremented CR ticket in specs/CHANGE_REQUESTS.json")
    p_add.add_argument("--workspace", required=True)
    p_add.add_argument("--part", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--impact", required=True, choices=list(VALID_IMPACTS))
    p_add.add_argument("--test", required=True)
    p_add.add_argument("--details", default="")
    p_add.add_argument("--rationale", default="", help="Why this decision was made / what alternative was rejected")

    p_set = sub.add_parser("set-cr", help="Update CR ticket status, rationale and verification evidence")
    p_set.add_argument("--workspace", required=True)
    p_set.add_argument("--id", required=True, dest="cr_id")
    p_set.add_argument("--status", required=True, choices=list(VALID_STATUSES))
    p_set.add_argument("--evidence", default=None)
    p_set.add_argument("--rationale", default=None, help="Optional decision rationale (Pourquoi) to store/update")

    p_chk = sub.add_parser("check", help="Check all SPEC_<Part>.md files and CR ticket statuses")
    p_chk.add_argument("--workspace", required=True)
    p_chk.add_argument("--part", default=None)
    p_chk.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args()
    try:
        if args.cmd == "init-spec":
            res = init_spec(args.workspace, args.part, version=args.version, summary=args.summary, force=args.force)
            if res["created"] or res["updated"]:
                verb = "UPDATED" if res["updated"] else "CREATED"
                print(f"[{verb}] {res['path']}")
            else:
                print(f"[SKIP] {res['path']} — {res['message']}")
            sys.exit(0)

        if args.cmd == "add-cr":
            ticket, path = add_cr(args.workspace, args.part, args.title, args.impact, args.test, details=args.details, rationale=args.rationale)
            print(f"[ADDED] {ticket['id']} ({ticket['part']} | {ticket['impact']} | {ticket['status']}) -> {path}")
            sys.exit(0)

        if args.cmd == "set-cr":
            ticket, path = set_cr(args.workspace, args.cr_id, args.status, evidence=args.evidence, rationale=args.rationale)
            print(f"[UPDATED] {ticket['id']} -> {ticket['status']} ({path})")
            sys.exit(0)

        if args.cmd == "check":
            res = check_workspace(args.workspace, part=args.part)
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(format_check_summary(res))
            sys.exit(0 if res["ok"] else 2)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
