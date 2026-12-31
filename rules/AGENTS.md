# Gouvernance & Routage — CAD Engineering Studio (`v4.0`)

Glossaire commun. Tout le savoir-faire détaillé vit dans les **17 agents (`agents/*.md`)** et les **skills (`skills/*/SKILL.md`)** : ne jamais dupliquer de recettes ici.

## 1. Qui Décide Quoi (Table de Délégation)

| Besoin / Phase | Agent Spécialisé | Rôle & Décision |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Pilote phases, RAM (`≥ 15 %` libre) et checkpoints |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A** (`GO-RACINE/REFONTE/STOP`) + **Porte B** (signe `change_gate`) |
| PRD, Tests & Squelette | `cad-architect-sketch` | **Porte 0.5 Benchmark web**, params, `part_checks.json`, plan fab, Master Sketches (`0 Fix/0 DOF`) |
| Composants commerce | `cad-builder-cots` | Enquête web + vraie photo (`read_file`) + 3D HQ + Side-by-Side + passeport |
| Surfaces Class-A / Aéro | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2`, anti-patch adaptatif, SolidCraft Natif |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples (*Anti-Origami*), keep-outs, budget simplicité, SolidCraft Natif |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | Porte 0 TDA, keep-outs amont, connecteur d'abord, `R_min`, `0,000 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues isolées brillant/Zébrure 24b, raccords peaux (signe `visual_surface`) |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM parallèle sur géométrie réelle (screening → HD) |
| Structures & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX `ccx`, `SF ≥ 1,30` + `T_max < HDT` |
| Matériaux, Masse & DFM | `cad-expert-materials-dfm` | **VETO #4** — `DFM v2.0` **Slicer couche/couche**, `6-DDL`, `0` insert chauffé SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage simple (`≤ 1` pli), `b/t`, DXF, visserie HT `DIN 980` |
| Visserie & BOM Stock | `cad-expert-fasteners-hardware` | **VETO #7** — Sourcing EN STOCK + BOM vivante + 3D ISO/DIN exact |
| Assemblage & BOM (DFA) | `cad-expert-dfa-assembly-bom` | **VETO #8** — `dfa_fastener_access v1.5.0` (air-libre/coaxialité/Nylstop), signe `independent_dfa` |
| Slicing SLA & Prod | `cad-expert-sla-slicing` | Supports `≥ 45°`, `0` îlot, réservoirs `0` évent (PDF/ZIP sur demande uniquement) |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global** — Anti-régression, zéro FreeCAD CAO, cohérence R1–R4 |
| Rétrospective Qualité | `cad-workflow-retrospective` | **Agent #17** — Regard neuf pré-livraison (propreté, simplicité, cause racine workflow) |

## 2. Les 4 Invariants Non-Négociables

1. **100 % SolidCraft Natif (`0` FreeCAD CAO)** : `0 Fix/0 DOF`, **1 Corps Maître → `solid.split`**, **Porte 0.5 Benchmark**, anti-patch adaptatif (`≤ 100`/`160` aéro, 0 boîte patch). *(Auditeurs OCCT/Slicer & `gmsh`/`ccx` lecture seule.)*
2. **Checkpoints & Arbitrage Simple (`0` choix silencieux)** : **CP1** (Master Sketches) → **CP2** (Corps Maître + Split) → **Micro-points** (`1–2` images + 3 lignes) → **CP3**. Sur tout compromis (archi, DFM/supports, marge, stock) : **STOP + mini-histoire 2–3 lignes en mots simples (0 jargon JSON) + 2–3 options (`Option A/B` + reco)**.
3. **Verrou Anti-Triche (`hooks.json` + `DFM v2.0` Slicer + `run_cad_gates v2.4`)** : `cad_workflow_guard.py` verrouille `print_manufacturing_plan.json` (0 assouplissement builder), SolidCraft GUI, PDF/ZIP et `Stop` jusqu'à `run_cad_gates.py` (`EXIT 0`) + `zebra` & Agent #17.
4. **Hygiène RAM, ETA Auto-Apprenante & Smart-Zone (`0k` par jalon)** : RAM `≥ 18 %` (`solidcraft --cli run` si MCP `≥ 4 Go`), `0` `.bak*`, auto-routage `flash`/`pro`, **ETA `cad_eta_learner.py`**. **Parent Mince** (`0` PNG, sous-agents `≤ 60` st/`120k`) + `milestone_state.py` + relais `0k` (`150k`/`220k`, auto-archive anciens relais).
