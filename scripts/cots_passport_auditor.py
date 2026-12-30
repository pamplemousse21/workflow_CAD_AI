#!/usr/bin/env python3
"""
cots_passport_auditor.py — Auditeur Automatique Anti-Hallucination COTS (CAD Engineering Studio v1.8.0)

Outil 100 % générique & agnostique vérifiant que CHAQUE composant commercial (COTS)
présent en `.step` dans un dossier de bibliothèque COTS possède une preuve vérifiable
d'enquête Internet, de photo réelle constructeur, de comparaison Side-by-Side et de
conformité dimensionnelle B-Rep (via OCCT pur `occt_backend.py` / `cadquery-ocp`, zéro FreeCAD).

Modes d'exécution :
  1) Python standard (recommandé — active automatiquement `freecadcmd` en lot pour `--check-bbox` si présent) :
       python3 cots_passport_auditor.py <cots_dir> --manifest <cots_manifest.json> --check-bbox --json <audit.json>
  2) FreeCAD CLI direct (avec `--pass`) :
       freecadcmd cots_passport_auditor.py --pass <cots_dir> --manifest <cots_manifest.json> --check-bbox --json <audit.json>

Codes retour :
  0 = VERDICT: PASS (100 % des COTS certifiés Internet + Photo + Side-by-Side + Cotes)
  2 = VERDICT: VETO BLOQUANT (au moins 1 COTS orphelin, non vérifié ou hors cotes)
  1 = Erreur d'arguments / fichier manifeste illisible
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Utilitaires image sans dépendances externes (PNG / JPEG / WEBP)
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_image_file(path: Path) -> Tuple[bool, str, Optional[Tuple[int, int]], int]:
    """Vérifie magic bytes, taille et dimensions (W, H) d'une image PNG/JPEG/WEBP."""
    if not path.exists() or not path.is_file():
        return False, f"Fichier introuvable : {path}", None, 0
    size = path.stat().st_size
    if size < 100:
        return False, f"Fichier image trop petit ({size} octets)", None, size

    with path.open("rb") as f:
        head = f.read(32)
        f.seek(0)
        data = f.read()

    # PNG
    if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
        w, h = struct.unpack(">II", head[16:24])
        return True, "PNG", (w, h), size

    # JPEG
    if head.startswith(b"\xff\xd8"):
        idx = 2
        n = len(data)
        while idx < n - 1:
            if data[idx] != 0xFF:
                idx += 1
                continue
            while idx < n and data[idx] == 0xFF:
                idx += 1
            if idx >= n:
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", data[idx + 3:idx + 7])
                    return True, "JPEG", (w, h), size
                break
            idx += seg_len
        return True, "JPEG", None, size

    # WEBP (RIFF....WEBP)
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X" and len(head) >= 30:
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return True, "WEBP", (w, h), size
        if chunk == b"VP8 " and len(head) >= 30:
            w = struct.unpack("<H", head[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", head[28:30])[0] & 0x3FFF
            return True, "WEBP", (w, h), size
        if chunk == b"VP8L" and len(head) >= 25:
            b0, b1, b2, b3 = head[21:25]
            w = 1 + (((b1 & 0x3F) << 8) | b0)
            h = 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
            return True, "WEBP", (w, h), size
        return True, "WEBP", None, size

    return False, "Format image invalide (magic bytes non reconnus PNG/JPEG/WEBP)", None, size


URL_RE = re.compile(r"^https?://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(/.*)?$")
FORBIDDEN_HOSTS = ("localhost", "127.0.0.1", "example.com", "example.org", "todo", "tbd", "placeholder")


def is_valid_public_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not URL_RE.match(u):
        return False
    low = u.lower()
    for bad in FORBIDDEN_HOSTS:
        if f"://{bad}" in low or f".{bad}" in low:
            return False
    return True


def resolve_ref_path(raw: str, base_dirs: List[Path]) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    for bd in base_dirs:
        cand = (bd / p).resolve()
        if cand.exists():
            return cand
    return (base_dirs[0] / p).resolve()


# ---------------------------------------------------------------------------
# Mesure B-Rep 3D OCCT optionnelle (quand exécuté via freecadcmd)
# ---------------------------------------------------------------------------

def try_load_freecad_part():
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    try:
        from occt_backend import Part  # Pure Python OpenCASCADE (OCP, zero FreeCAD)
        return Part
    except Exception:
        pass
    try:
        import Part  # type: ignore
        return Part
    except Exception:
        return None


def measure_step_bbox_sorted(part_mod, step_path: Path) -> Tuple[Optional[List[float]], Optional[str]]:
    try:
        shape = part_mod.read(str(step_path))
        if shape.isNull():
            return None, "Shape STEP nul"
        bb = shape.BoundBox
        dims = sorted([float(bb.XLength), float(bb.YLength), float(bb.ZLength)], reverse=True)
        return [round(d, 3) for d in dims], None
    except Exception as exc:
        return None, f"Erreur lecture STEP OCCT : {exc}"


def batch_measure_bboxes_via_freecadcmd(step_paths: List[Path]) -> Dict[str, Tuple[Optional[List[float]], Optional[str]]]:
    """Mesure en 1 seul appel OCCT pur (venv OCP) les BBox de tous les .step demandés (fallback freecadcmd si absent)."""
    if not step_paths:
        return {}
    script_dir = str(Path(__file__).resolve().parent)
    occt_py = os.environ.get("CAD_OCCT_PYTHON") or os.path.expanduser("~/.local/share/cad-studio-occt-venv/bin/python")
    if os.path.exists(occt_py):
        helper = (
            f"import json, sys; sys.path.insert(0, {script_dir!r})\n"
            "from occt_backend import Part\n"
            "in_json, out_json = sys.argv[-2], sys.argv[-1]\n"
            "paths = json.loads(open(in_json, encoding='utf-8').read())\n"
            "res = {}\n"
            "for p in paths:\n"
            "    try:\n"
            "        s = Part.read(p)\n"
            "        if s.isNull():\n"
            "            res[p] = [None, 'Shape STEP nul']\n"
            "        else:\n"
            "            bb = s.BoundBox\n"
            "            res[p] = [[round(x, 3) for x in sorted([float(bb.XLength), float(bb.YLength), float(bb.ZLength)], reverse=True)], None]\n"
            "    except Exception as e:\n"
            "        res[p] = [None, str(e)]\n"
            "open(out_json, 'w', encoding='utf-8').write(json.dumps(res))\n"
        )
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            scr = td_p / "occt_bbox.py"
            in_j = td_p / "in.json"
            out_j = td_p / "out.json"
            scr.write_text(helper, encoding="utf-8")
            in_j.write_text(json.dumps([str(p) for p in step_paths]), encoding="utf-8")
            proc = subprocess.run([occt_py, str(scr), str(in_j), str(out_j)], capture_output=True, text=True)
            if proc.returncode == 0 and out_j.exists():
                raw = json.loads(out_j.read_text(encoding="utf-8"))
                return {k: (v[0], v[1]) for k, v in raw.items()}
    fc = shutil.which("freecadcmd") or shutil.which("FreeCADCmd")
    if not fc:
        return {}
    helper = (
        "import json, sys, Part\n"
        "in_json, out_json = sys.argv[-2], sys.argv[-1]\n"
        "paths = json.loads(open(in_json, encoding='utf-8').read())\n"
        "res = {}\n"
        "for p in paths:\n"
        "    try:\n"
        "        s = Part.read(p)\n"
        "        if s.isNull():\n"
        "            res[p] = [None, 'Shape STEP nul']\n"
        "        else:\n"
        "            bb = s.BoundBox\n"
        "            res[p] = [[round(x, 3) for x in sorted([float(bb.XLength), float(bb.YLength), float(bb.ZLength)], reverse=True)], None]\n"
        "    except Exception as e:\n"
        "        res[p] = [None, str(e)]\n"
        "open(out_json, 'w', encoding='utf-8').write(json.dumps(res))\n"
    )
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        scr = td_p / "fc_bbox.py"
        in_j = td_p / "in.json"
        out_j = td_p / "out.json"
        scr.write_text(helper, encoding="utf-8")
        in_j.write_text(json.dumps([str(p) for p in step_paths]), encoding="utf-8")
        proc = subprocess.run([fc, str(scr), "--pass", str(in_j), str(out_j)], capture_output=True, text=True)
        if proc.returncode != 0 or not out_j.exists():
            return {}
        raw = json.loads(out_j.read_text(encoding="utf-8"))
        return {k: (v[0], v[1]) for k, v in raw.items()}


# ---------------------------------------------------------------------------
# Audit d'un passeport COTS individuel
# ---------------------------------------------------------------------------

VALID_ORIGINS = {
    "reconstructed_hq",
    "official_manufacturer_step",
    "official_step_oem_modified",
    "standard_iso_din_fastener",
}


def audit_entry(
    rel_step: str,
    step_abs: Path,
    entry: Dict[str, Any],
    base_dirs: List[Path],
    part_mod: Any,
    bbox_cache: Dict[str, Tuple[Optional[List[float]], Optional[str]]],
    check_bbox: bool,
) -> Dict[str, Any]:
    vetos: List[str] = []
    warnings: List[str] = []
    info: Dict[str, Any] = {
        "step": rel_step,
        "origin": entry.get("origin"),
        "manufacturer": entry.get("manufacturer"),
        "part_number": entry.get("part_number"),
    }

    origin = entry.get("origin", "")
    if origin not in VALID_ORIGINS:
        vetos.append(f"origin invalide '{origin}' (attendu: {sorted(VALID_ORIGINS)})")

    # 1. Métadonnées constructeur & URLs Internet vérifiées
    for field in ("manufacturer", "part_number", "verified_date"):
        val = entry.get(field)
        if not isinstance(val, str) or len(val.strip()) < 2 or val.strip().upper() in ("TBD", "TODO", "UNKNOWN", "N/A"):
            vetos.append(f"Champ obligatoire '{field}' manquant ou générique ('{val}')")

    urls = entry.get("source_urls", [])
    if isinstance(urls, str):
        urls = [urls]
    valid_urls = [u for u in urls if is_valid_public_url(u)]
    if not valid_urls:
        vetos.append("Aucune URL Internet publique vérifiée dans 'source_urls' (constructeur/distributeur/datasheet obligatoire)")
    info["source_urls_count"] = len(valid_urls)

    # 2. Exigences spécifiques selon origine
    if origin == "reconstructed_hq":
        # Photo réelle obligatoire
        rp_raw = entry.get("real_photo_path")
        rp_sha = None
        if not rp_raw:
            vetos.append("real_photo_path manquant : toute reconstruction COTS exige une vraie photo produit sur disque")
        else:
            rp = resolve_ref_path(rp_raw, base_dirs)
            ok, fmt, dims, sz = inspect_image_file(rp)
            if not ok:
                vetos.append(f"real_photo_path invalide : {fmt}")
            else:
                if sz < 5000:
                    vetos.append(f"real_photo_path trop petit ({sz} o < 5000 o) : photo réelle haute résolution exigée")
                if dims and (dims[0] < 200 or dims[1] < 200):
                    vetos.append(f"real_photo_path résolution insuffisante ({dims[0]}×{dims[1]} < 200×200)")
                rp_sha = sha256_file(rp)
                info["real_photo"] = {"path": str(rp), "format": fmt, "dims": dims, "bytes": sz}

        # Side-by-Side obligatoire
        sbs_raw = entry.get("side_by_side_path")
        if not sbs_raw:
            vetos.append("side_by_side_path manquant : planche comparative Vraie Photo ↔ 3D HQ obligatoire")
        else:
            sbs = resolve_ref_path(sbs_raw, base_dirs)
            ok, fmt, dims, sz = inspect_image_file(sbs)
            if not ok:
                vetos.append(f"side_by_side_path invalide : {fmt}")
            else:
                if sz < 15000:
                    vetos.append(f"side_by_side_path trop petit ({sz} o < 15000 o)")
                if dims and (dims[0] < 600 or dims[1] < 300):
                    vetos.append(f"side_by_side_path résolution insuffisante ({dims[0]}×{dims[1]} < 600×300)")
                sbs_sha = sha256_file(sbs)
                if rp_sha and sbs_sha == rp_sha:
                    vetos.append("TRICHE DÉTECTÉE : side_by_side_path est identique (SHA256 égal) à real_photo_path !")
                info["side_by_side"] = {"path": str(sbs), "format": fmt, "dims": dims, "bytes": sz}

        # Confirmation visuelle + features
        if entry.get("visual_check_confirmed") is not True:
            vetos.append("visual_check_confirmed != true (inspection visuelle via read_file non attestée)")
        feats = entry.get("visual_features_matched", [])
        if not isinstance(feats, list) or len([f for f in feats if isinstance(f, str) and len(f.strip()) >= 4]) < 3:
            vetos.append("visual_features_matched doit lister au moins 3 détails observables vérifiés sur la photo")

    elif origin in ("official_manufacturer_step", "official_step_oem_modified"):
        if origin == "official_step_oem_modified":
            mods = entry.get("oem_modifications", "")
            if not isinstance(mods, str) or len(mods.strip()) < 5:
                vetos.append("oem_modifications manquant pour un STEP constructeur modifié (ex. retrait tétines OEM)")
        rp_raw = entry.get("real_photo_path")
        if rp_raw:
            rp = resolve_ref_path(rp_raw, base_dirs)
            ok, fmt, dims, sz = inspect_image_file(rp)
            if not ok:
                vetos.append(f"real_photo_path fourni mais invalide : {fmt}")
            else:
                info["real_photo"] = {"path": str(rp), "format": fmt, "dims": dims, "bytes": sz}
        else:
            warnings.append("real_photo_path absent (recommandé même pour un STEP constructeur officiel)")

    elif origin == "standard_iso_din_fastener":
        if not entry.get("iso_din_standard"):
            vetos.append("iso_din_standard manquant pour une vis/écrou/rondelle normalisée")
        if entry.get("in_stock_verified") is not True:
            vetos.append("in_stock_verified != true (vérification stock fournisseur exigée)")
        cat_img = entry.get("catalog_preview_path")
        if not cat_img:
            vetos.append("catalog_preview_path manquant pour la bibliothèque visserie ISO/DIN")
        else:
            cp = resolve_ref_path(cat_img, base_dirs)
            ok, fmt, dims, sz = inspect_image_file(cp)
            if not ok or sz < 15000:
                vetos.append(f"catalog_preview_path invalide ou trop petit : {cp}")

    # 3. Vérification dimensionnelle B-Rep STEP vs spec_bbox_mm
    spec_bb = entry.get("spec_bbox_mm")
    if origin in ("reconstructed_hq", "official_manufacturer_step", "official_step_oem_modified"):
        if not isinstance(spec_bb, list) or len(spec_bb) != 3 or any(not isinstance(x, (int, float)) or x <= 0 for x in spec_bb):
            vetos.append("spec_bbox_mm [L, W, H] (> 0) obligatoire pour le contrôle anti-hallucination dimensionnelle")
        elif check_bbox and (part_mod is not None or str(step_abs) in bbox_cache):
            if str(step_abs) in bbox_cache:
                actual_bb, err = bbox_cache[str(step_abs)]
            else:
                actual_bb, err = measure_step_bbox_sorted(part_mod, step_abs)
            if err or actual_bb is None:
                vetos.append(f"Impossible de mesurer la BBox 3D du STEP : {err}")
            else:
                spec_sorted = sorted([float(x) for x in spec_bb], reverse=True)
                tol_pct = float(entry.get("bbox_tolerance_pct", 10.0))
                tol_abs = float(entry.get("bbox_tolerance_abs_mm", 2.0))
                info["bbox_spec_sorted_mm"] = [round(x, 3) for x in spec_sorted]
                info["bbox_step_sorted_mm"] = actual_bb
                for axis_idx, (s_val, a_val) in enumerate(zip(spec_sorted, actual_bb)):
                    diff = abs(a_val - s_val)
                    allowed = max(tol_abs, s_val * (tol_pct / 100.0))
                    if diff > allowed:
                        pct = (diff / s_val) * 100.0
                        vetos.append(
                            f"DÉVIATION DIMENSIONNELLE B-Rep axe#{axis_idx+1} : "
                            f"STEP={a_val:.2f} mm vs Spec={s_val:.2f} mm "
                            f"(écart {diff:.2f} mm / {pct:.1f} % > tol {allowed:.2f} mm) — suspicion COTS erroné !"
                        )

    info["status"] = "PASS" if not vetos else "VETO"
    info["vetos"] = vetos
    info["warnings"] = warnings
    return info


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Auditeur générique Anti-Hallucination COTS (Passeport Internet + Photo + Side-by-Side + BBox STEP)"
    )
    p.add_argument("cots_dir", help="Dossier contenant les fichiers COTS .step (parcours récursif)")
    p.add_argument("--manifest", required=True, help="Fichier JSON cots_manifest.json déclarant les passeports COTS")
    p.add_argument("--json", dest="json_out", help="Chemin du rapport JSON d'audit à écrire")
    p.add_argument("--check-bbox", action="store_true", help="Vérifie la BBox 3D réelle de chaque .step via FreeCAD OCCT")
    p.add_argument(
        "--exclude-glob",
        action="append",
        default=[],
        help="Motif relatif à ignorer uniquement pour les sous-dossiers explicitement non-COTS (répétable)",
    )
    return p.parse_args(argv)


def main(argv: List[str]) -> int:
    # Filtrer les arguments propres à freecadcmd si lancé via `freecadcmd script.py ...`
    args = parse_args(argv)
    cots_dir = Path(args.cots_dir).resolve()
    manifest_path = Path(args.manifest).resolve()

    if not cots_dir.is_dir():
        print(f"[ERREUR] Dossier COTS introuvable : {cots_dir}", file=sys.stderr)
        return 1
    if not manifest_path.is_file():
        print(f"[VETO BLOQUANT] Manifeste COTS introuvable : {manifest_path}", file=sys.stderr)
        return 2

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[ERREUR] Manifeste JSON illisible : {exc}", file=sys.stderr)
        return 1

    entries_raw = manifest.get("components", {})
    if not isinstance(entries_raw, dict):
        print("[ERREUR] Le champ 'components' du manifeste doit être un dictionnaire {rel_step_path: {...}}", file=sys.stderr)
        return 1

    part_mod = try_load_freecad_part() if args.check_bbox else None

    # Découverte récursive de 100 % des .step/.stp du dossier COTS
    step_files: Dict[str, Path] = {}
    for root, _dirs, files in os.walk(cots_dir):
        for fn in sorted(files):
            if fn.lower().endswith((".step", ".stp")):
                abs_p = Path(root) / fn
                rel_p = abs_p.relative_to(cots_dir).as_posix()
                if any(Path(rel_p).match(pat) for pat in args.exclude_glob):
                    continue
                step_files[rel_p] = abs_p

    bbox_cache: Dict[str, Tuple[Optional[List[float]], Optional[str]]] = {}
    if args.check_bbox and part_mod is None:
        to_measure = [
            abs_p for rel_p, abs_p in step_files.items()
            if rel_p in entries_raw and entries_raw[rel_p].get("origin") in (
                "reconstructed_hq", "official_manufacturer_step", "official_step_oem_modified"
            )
        ]
        bbox_cache = batch_measure_bboxes_via_freecadcmd(to_measure)
        if to_measure and not bbox_cache:
            print("[AVERTISSEMENT] --check-bbox demandé mais FreeCAD/freecadcmd indisponible sur ce système.", file=sys.stderr)

    occt_active = bool(args.check_bbox and (part_mod is not None or len(bbox_cache) > 0))
    base_dirs = [manifest_path.parent, cots_dir, cots_dir.parent]

    results: List[Dict[str, Any]] = []
    orphan_steps: List[str] = []
    missing_declared: List[str] = []
    total_vetos = 0

    # 1. Vérifier chaque .step présent sur disque (ZÉRO COTS orphelin autorisé)
    for rel_p, abs_p in sorted(step_files.items()):
        if rel_p not in entries_raw:
            orphan_steps.append(rel_p)
            total_vetos += 1
            results.append({
                "step": rel_p,
                "status": "VETO",
                "vetos": [
                    "COTS ORPHELIN NON DÉCLARÉ dans cots_manifest.json — soupçon de pièce improvisée de mémoire sans enquête Internet ni photo !"
                ],
                "warnings": [],
            })
        else:
            res = audit_entry(rel_p, abs_p, entries_raw[rel_p], base_dirs, part_mod, bbox_cache, args.check_bbox)
            if res["status"] != "PASS":
                total_vetos += len(res["vetos"])
            results.append(res)

    # 2. Vérifier que chaque entrée déclarée pointe bien vers un .step existant
    for decl_rel in sorted(entries_raw.keys()):
        if decl_rel not in step_files and not any(Path(decl_rel).match(pat) for pat in args.exclude_glob):
            missing_declared.append(decl_rel)
            total_vetos += 1

    pass_count = sum(1 for r in results if r["status"] == "PASS")
    verdict = "PASS" if total_vetos == 0 and len(step_files) > 0 else "VETO BLOQUANT"

    report = {
        "auditor": "cots_passport_auditor.py v1.8.0",
        "cots_dir": str(cots_dir),
        "manifest": str(manifest_path),
        "occt_bbox_checked": occt_active,
        "total_steps_scanned": len(step_files),
        "pass_count": pass_count,
        "fail_count": len(results) - pass_count,
        "orphan_steps": orphan_steps,
        "missing_declared_steps": missing_declared,
        "total_veto_reasons": total_vetos,
        "verdict": verdict,
        "details": results,
    }

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    # Affichage clair terminal
    print("=" * 78)
    print(f"COTS PASSPORT AUDITOR v1.8.0 — VERDICT : {verdict}")
    print(f"Dossier : {cots_dir}")
    print(f"STEP scannés : {len(step_files)} | PASS : {pass_count} | VETO : {len(results) - pass_count} | Orphelins : {len(orphan_steps)}")
    if args.check_bbox:
        print(f"Contrôle BBox 3D OCCT : {'ACTIF' if occt_active else 'INACTIF (freecadcmd indisponible)'}")
    print("=" * 78)
    for r in results:
        tag = "[PASS]" if r["status"] == "PASS" else "[VETO]"
        print(f"{tag} {r['step']}  ({r.get('manufacturer', '?')} {r.get('part_number', '')})")
        for v in r.get("vetos", []):
            print(f"       -> VETO : {v}")
        for w in r.get("warnings", []):
            print(f"       -> WARN : {w}")
    for md in missing_declared:
        print(f"[VETO] Déclaré dans le manifeste mais .step introuvable sur disque : {md}")

    return 0 if verdict == "PASS" else 2


if __name__ == "__main__":
    # Supporte à la fois `python3 script.py args...` et `freecadcmd script.py args...`
    argv = sys.argv[1:]
    if argv and argv[0].endswith(".py"):
        argv = argv[1:]
    if argv and argv[0] in ("--", "--pass"):
        argv = argv[1:]
    sys.exit(main(argv))
