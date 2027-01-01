# Gouvernance & Routage — CAD Engineering Studio (`v5.0.5`, 18 Agents)

Glossaire commun. Détails dans **`agents/*.md`** et **`skills/*/SKILL.md`**.

## 1. Table de Délégation (18 Agents)

| Phase / Besoin | Agent | Décision / Rôle |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Phases, RAM `≥18%`, Vulkan pièce/pièce |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A** + **Porte B** + triage `specs/CR` |
| PRD, Tests, Squelette | `cad-architect-sketch` | **CP0 SPEC/CR**, planche 2D, `0 DOF` |
| COTS commerce | `cad-builder-cots` | Web + photo (`read_file`) + 3D HQ + Side-by-Side |
| Surfaces Class-A | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2`, SolidCraft |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples, micro-blocs `--section`, SolidCraft |
| Finition (#18) | `cad-builder-industrial-finish` | **Post-GO Vulkan** : congés, chanfreins, élégance |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | TDA, keep-outs, connecteur d'abord, `R_min`, `0 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues brillant/Zébrure (`visual_surface`) |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM parallèle géométrie réelle |
| FEM & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX, `SF≥1,30`, `T<HDT` |
| Matériaux & DFM | `cad-expert-materials-dfm` | **VETO #4** — `DFM v2.2` Slicer+rasoir, `6-DDL`, `0` insert SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage `≤1` pli, `b/t`, DXF, `DIN 980` |
| Visserie & BOM | `cad-expert-fasteners-hardware` | **VETO #7** — `LOOKUP-FIRST` biblio AP214, stock, sens vis |
| DFA & Assemblage | `cad-expert-dfa-assembly-bom` | **VETO #8** — `DFA v1.8`, sous-asm + écrous + fonctionnel |
| Slicing SLA | `cad-expert-sla-slicing` | Supports `≥45°`, `0` îlot, réservoirs `0` évent |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global Actif** — `--section`, `0` orphelin, `v4.5` |
| Rétrospective (#17) | `cad-workflow-retrospective` | **Agent #17** — Pré-livraison + RCA `WORKFLOW_GAP` sur CR |

## 2. Les 4 Invariants Non-Négociables

1. **ZÉRO LEGACY, `0 DOF`, `CP0` & Planche 2D** : verrouiller `specs/` + planche 2D d'intention (liaison/bridage/extraction) avant la 3D ; repartir de zéro (**`0` STEP orphelin**, `0` recopie `# EXACT V...`), `0 DOF/0 Fix`. **0 machette → refonte.** **`LOOKUP-FIRST` AP214** ; **0 certif pièce nue** (`DFA v1.8` sous-asm + `functional_checks.json` : `0 mm³` ≠ utile !).
2. **Suivi Visuel, Vulkan AVANT `#18` & STOP Compromis** : point AVANT/APRÈS + planche 2×2 (`flash`, `0` PNG parent) ; ouvrir Vulkan AVANT `#18`. Sur `CR` humain → **`#17` `WORKFLOW_GAP`**. **0 conservatisme silencieux** (cote héritée tordue/bride inutile → STOP + options couplées).
3. **Verrou (`hooks.json` + `run_cad_gates v2.9`)** : `EXIT 0` (`DETACHED_DEBRIS_SOLIDS`, `OPEN_CHANGE_REQUESTS_VETO`, `FLOATING_OR_UNCAPTIVE_NUT_VETO`, `USELESS_CLAMP_NO_CONTACT`, `CLOSED_RING_BLOCKS_CLAMP`, `PAPER_THIN_BUSHING_WALL`, `MISSING_HOURGLASS_TAPER`, `ORPHAN_PRINTED_STEP_NO_NATIVE_SC`). Vulkan `--subassembly <g> --pre-finish`.
4. **Hygiène RAM, ETA & Smart-Zone (`0k`/jalon)** : RAM `≥18%` (`--cli` si MCP `≥4 Go`), `0` `.bak*`, `flash`/`pro`, `cad_eta_learner.py`. Parent mince + `milestone_state.py` + relais `0k` (`150k`/`220k`).
