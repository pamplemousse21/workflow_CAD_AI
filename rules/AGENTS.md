# Gouvernance & Routage — CAD Engineering Studio (`v4.4`, 18 Agents)

Glossaire commun. Le savoir-faire détaillé vit dans **`agents/*.md`** et **`skills/*/SKILL.md`**.

## 1. Table de Délégation (18 Agents)

| Phase / Besoin | Agent | Décision / Rôle |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Phases, RAM `≥ 18 %`, Vulkan pièce/pièce |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A** (Top-Down) + **Porte B** (`change_gate`) |
| PRD, Tests, Squelette | `cad-architect-sketch` | **Porte 0.5**, params, plan fab, Master Sketches `0 DOF` |
| COTS commerce | `cad-builder-cots` | Web + vraie photo (`read_file`) + 3D HQ + Side-by-Side |
| Surfaces Class-A | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2`, SolidCraft |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples, micro-blocs `--section`, SolidCraft |
| Finition (#18) | `cad-builder-industrial-finish` | **Post-GO Vulkan** : congés, chanfreins, élégance (0 régr.) |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | TDA, keep-outs, connecteur d'abord, `R_min`, `0 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues brillant/Zébrure (`visual_surface`) |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM parallèle sur géométrie réelle |
| FEM & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX, `SF ≥ 1,30`, `T < HDT` |
| Matériaux & DFM | `cad-expert-materials-dfm` | **VETO #4** — `DFM v2.1` Slicer+rasoir, `6-DDL`, `0` insert SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage `≤ 1` pli, `b/t`, DXF, `DIN 980` |
| Visserie & BOM | `cad-expert-fasteners-hardware` | **VETO #7** — Sourcing EN STOCK + BOM + 3D ISO/DIN |
| DFA & Assemblage | `cad-expert-dfa-assembly-bom` | **VETO #8** — `DFA v1.5.5` air-libre/Nylstop (`independent_dfa`) |
| Slicing SLA | `cad-expert-sla-slicing` | Supports `≥ 45°`, `0` îlot, réservoirs `0` évent |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global Actif** — `--section`, 0 FreeCAD, R1–R4 |
| Rétrospective (#17) | `cad-workflow-retrospective` | **Agent #17** — Regard neuf pré-livraison, simplicité, racine |

## 2. Les 4 Invariants Non-Négociables

1. **ZÉRO LEGACY, 100 % `0 DOF`, Simple & Escalade Top-Down** : **repartir de zéro (Top-Down)** sur toute modif/refonte (0 coupe dans un vieux `.sc`), **100 % esquisses contraintes (`0 cstr=0 / 0 DOF / 0 Fix`)**, **conceptions simples** par micro-blocs + coupe `--section`. **Sur tout échec DFM/DFA : 0 coup de machette / correctif du correctif → remonter EN HAUT, nommer la cause racine, refondre l'archi et redescendre de zéro !** `0` FreeCAD CAO, **1 Corps Maître → `solid.split`**, compteur **par pièce** (`fillet`/`chamfer`/`plane` exclus), **Finition #18** post-GO Vulkan.
2. **Suivi Visuel & Avancement Avant/Après Agents, Vulkan AVANT Finition** : **donner 1 point court AVANT & APRÈS chaque agent/audit (`DFM`, `DFA`, `Zébrure`, `#17`, `#18`) + livrer 1 planche simple 2×2 (`flash` jetable, `0` PNG dans le parent) à CHAQUE jalon** (Sketches → Bloc 1 → `--section` → Post-DFM/DFA, esquisses masquées) ; puis **ouvrir en Vulkan AVANT Finition #18**. Compromis : **STOP + mini-histoire (2–3 lignes, 0 jargon) + 2–3 options**.
3. **Verrou Anti-Triche & Auditeur Actif (`hooks.json` + `DFM v2.2` + `run_cad_gates v2.5`)** : `cad_workflow_guard.py` verrouille plan fab, pièces dirty, assemblage, ZIP et `Stop` jusqu'à `run_cad_gates` (`EXIT 0`, incl. `DETACHED_DEBRIS_SOLIDS` 1 solide/STEP) + `zebra` & `#17` (Vulkan pièce certifiée OK). Auditeur forensique **actif** (`--section` + escalade immédiate, `0` log passif).
4. **Hygiène RAM, ETA & Smart-Zone (`0k`/jalon)** : RAM `≥ 18 %` (`solidcraft --cli` si MCP `≥ 4 Go`), `0` `.bak*`, `flash`/`pro`, `cad_eta_learner.py`. **Parent Mince** (`0` PNG, sous-agents `≤ 60` st/`120k`) + `milestone_state.py` + relais `0k` (`150k`/`220k`, auto-archive).
