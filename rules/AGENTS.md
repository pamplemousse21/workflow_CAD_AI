# Gouvernance & Routage — CAD Engineering Studio (`v4.3`, 18 Agents)

Glossaire commun. Le savoir-faire détaillé vit dans **`agents/*.md`** et **`skills/*/SKILL.md`**.

## 1. Qui Décide Quoi (Table de Délégation)

| Besoin / Phase | Agent Spécialisé | Rôle & Décision |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Pilote phases, RAM (`≥ 18 %`), livraison Vulkan pièce/pièce |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A** (`GO-RACINE/REFONTE/STOP`) + **Porte B** (`change_gate`) |
| PRD, Tests & Squelette | `cad-architect-sketch` | **Porte 0.5 Benchmark**, params, plan fab, Master Sketches (`0 Fix/0 DOF`) |
| Composants commerce | `cad-builder-cots` | Enquête web + vraie photo (`read_file`) + 3D HQ + Side-by-Side |
| Surfaces Class-A / Aéro | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2`, SolidCraft Natif |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples (*Anti-Origami*), keep-outs, SolidCraft Natif |
| Finition & Élégance (#18) | `cad-builder-industrial-finish` | **Post-GO Vulkan** : congés pied, chanfreins, élégance interne/externe (0 régr.) |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | Porte 0 TDA, keep-outs, connecteur d'abord, `R_min`, `0,000 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues brillant/Zébrure 24b, raccords (`visual_surface`) |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM parallèle sur géométrie réelle |
| Structures & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX `ccx`, `SF ≥ 1,30`, `T_max < HDT` |
| Matériaux, Masse & DFM | `cad-expert-materials-dfm` | **VETO #4** — `DFM v2.0` **Slicer couche/couche**, `6-DDL`, `0` insert SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage simple (`≤ 1` pli), `b/t`, DXF, `DIN 980` |
| Visserie & BOM Stock | `cad-expert-fasteners-hardware` | **VETO #7** — Sourcing EN STOCK + BOM vivante + 3D ISO/DIN exact |
| Assemblage & BOM (DFA) | `cad-expert-dfa-assembly-bom` | **VETO #8** — `dfa_fastener_access v1.5.4` (air-libre/Nylstop), `independent_dfa` |
| Slicing SLA & Prod | `cad-expert-sla-slicing` | Supports `≥ 45°`, `0` îlot, réservoirs `0` évent (PDF/ZIP sur demande) |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global** — Anti-régression, zéro FreeCAD CAO, cohérence R1–R4 |
| Rétrospective Qualité | `cad-workflow-retrospective` | **Agent #17** — Regard neuf pré-livraison (propreté, simplicité, cause racine) |

## 2. Les 4 Invariants Non-Négociables

1. **100 % SolidCraft Natif & Compteur Par Pièce** : `0` FreeCAD CAO, `0 Fix/0 DOF`, **1 Corps Maître → `solid.split`**, **Porte 0.5 Benchmark**. Anti-patch **par pièce** (`≤ 100`/`160` structurel/pièce ; **`fillet`/`chamfer`/`construction_plane` exclus** ; sinon dissocier). **Finition #18** après GO Vulkan.
2. **Livraison Vulkan AVANT Finition & Arbitrage Simple** : **CP1** → **CP2** → **dès chaque pièce/module fini mécaniquement, l'ouvrir dans SolidCraft GPU Vulkan pour validation immédiate AVANT la passe Finition #18** (zéro découverte tardive ni finition gaspillée !). Sur tout compromis : **STOP + mini-histoire 2–3 lignes en mots simples (0 jargon JSON) + 2–3 options (`Option A/B` + reco)**.
3. **Verrou Anti-Triche (`hooks.json` + `DFM v2.0` + `run_cad_gates v2.4`)** : `cad_workflow_guard.py` verrouille `print_manufacturing_plan.json`, les pièces dirty, l'assemblage global, PDF/ZIP et `Stop` jusqu'à `run_cad_gates` (`EXIT 0`) + `zebra` & `#17` (autorise Vulkan sur une pièce déjà certifiée).
4. **Hygiène RAM, ETA & Smart-Zone (`0k`/jalon)** : RAM `≥ 18 %` (`solidcraft --cli` si MCP `≥ 4 Go`), `0` `.bak*`, `flash`/`pro`, **`cad_eta_learner.py`**. **Parent Mince** (`0` PNG, sous-agents `≤ 60` st/`120k`) + `milestone_state.py` + relais `0k` (`150k`/`220k`, auto-archive).
