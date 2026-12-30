# Gouvernance & Routage — CAD Engineering Studio (`v3.1`)

Glossaire de gouvernance commun. Tout le savoir-faire technique détaillé vit dans les **17 agents spécialisés (`agents/*.md`)** et les **skills (`skills/*/SKILL.md`)** : ne jamais dupliquer de recettes techniques ici.

## 1. Qui Décide Quoi (Table de Délégation)

| Besoin / Phase | Agent Spécialisé | Rôle & Décision |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Pilote phases, RAM (`≥ 15 %` libre) et checkpoints |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A** (`GO-RACINE/REFONTE/STOP`) + **Porte B** (signe `change_gate`) |
| PRD, Tests & Squelette | `cad-architect-sketch` | Paramètres, `part_checks.json`, plan fab, Master Sketches multi-vues/coupes (`0 Fix/0 DOF`) |
| Composants commerce | `cad-builder-cots` | Enquête web + vraie photo (`read_file`) + 3D HQ + Side-by-Side + passeport |
| Surfaces Class-A / Aéro | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2`, budget `≤ 50` features, SolidCraft Natif |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples (*Anti-Origami*), keep-outs, budget simplicité, SolidCraft Natif |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | Porte 0 TDA, keep-outs amont, connecteur d'abord, `R_min`, `0,000 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues isolées brillant/Zébrure 24b, raccords peaux (signe `visual_surface`) |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM parallèle sur géométrie réelle (screening → HD) |
| Structures & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX `ccx`, `SF ≥ 1,30` + `T_max < HDT` |
| Matériaux, Masse & DFM | `cad-expert-materials-dfm` | **VETO #4** — `dfm_geometry_auditor v1.8.0` (SLA vs FDM), `6-DDL`, `0` insert chauffé SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage simple (`≤ 1` pli), `b/t`, DXF, visserie HT `DIN 980` |
| Visserie & BOM Stock | `cad-expert-fasteners-hardware` | **VETO #7** — Sourcing EN STOCK + BOM vivante + 3D ISO/DIN exact |
| Assemblage & BOM (DFA) | `cad-expert-dfa-assembly-bom` | **VETO #8** — `dfa_fastener_access v1.5.0` (air-libre/coaxialité/Nylstop), signe `independent_dfa` |
| Slicing SLA & Prod | `cad-expert-sla-slicing` | Supports `≥ 45°`, `0` îlot, réservoirs `0` évent (PDF/ZIP sur demande uniquement) |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global** — Anti-régression, zéro FreeCAD CAO, cohérence R1–R4 |
| Rétrospective Qualité | `cad-workflow-retrospective` | **Agent #17** — Regard neuf pré-livraison (propreté, simplicité, cause racine workflow) |

## 2. Les 4 Invariants Non-Négociables

1. **100 % SolidCraft MCP Natif (`0` FreeCAD CAO)** : esquisses `0 Fix/0 DOF`, **1 Corps Maître → `solid.split`** pour peaux jointives, budget **`≤ 50` features**, zéro *metric-hacking*. *(Seuls les auditeurs lecture seule DFM/DFA et `gmsh`/`ccx` restent externes sur les `.step`.)*
2. **Checkpoints Progressifs & Micro-Points `✅ / ❌ / ➡️`** : **CP1** (Master Sketches multi-vues/coupes + mobiles) → **CP2** (Corps Maître + Split nu brillant/Zébrure) → **Micro-points** (`1–2` images + 3 lignes) entre itérations → **CP3** (livraison certifiée).
3. **Verrou Runtime (`hooks.json` + `run_cad_gates.py v2.1.0`) + Agent #17** : `hooks/cad_workflow_guard.py` **bloque physiquement** SolidCraft GUI, PDF/ZIP et `Stop` tant que chaque `.step` modifié n'a pas `run_cad_gates.py --require-dfa --require-reviews` (ou `--fast-track` retouche) `EXIT 0` (`SHA-256`) + invocations post-modif de `cad-expert-zebra-surface` et `cad-workflow-retrospective`.
4. **Hygiène & Vitesse** : RAM libre `≥ 15 %`, ne jamais toucher `*.bak*`, web bas débit (`firecrawl_search` / `search_web`), zéro PDF/ZIP non demandé, **zéro polling `manage_task(status)` ou `schedule` en boucle** (le système réveille automatiquement à la fin d'une tâche/sous-agent).
