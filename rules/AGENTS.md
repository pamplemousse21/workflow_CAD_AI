# Gouvernance & Routage — CAD Engineering Studio (`v6.0.0`, 18 Agents)

Glossaire commun. Détails dans **`agents/*.md`** et **`skills/*/SKILL.md`**.

## 1. Table de Délégation (18 Agents)

| Phase / Besoin | Agent | Décision / Rôle |
| :--- | :--- | :--- |
| Orchestration 0→6 | `cad-master-orchestrator` | Phases, RAM `≥18%`, gel plugin, livraison Vulkan |
| Triage amont & diff | `cad-architecture-change-gate` | **Porte A/B** + triage `specs/CR` |
| PRD, Tests, Squelette | `cad-architect-sketch` | **CP0**, `src/assembly_params.json`, planche 2D, `0 DOF` |
| COTS commerce | `cad-builder-cots` | Web + photo (`read_file`) + 3D HQ + Side-by-Side |
| Surfaces Class-A | `cad-builder-classA-surface` | **1 Corps Maître → `solid.split`**, lofts `G2` |
| Méca & Assemblages | `cad-builder-mechanical` | Structures simples, `build_assembly.py` de zéro |
| Finition (#18) | `cad-builder-industrial-finish` | **Post-GO Vulkan** : congés, chanfreins |
| Câblage & Durites 3D | `cad-builder-harness-plumbing` | TDA, connecteur d'abord, `R_min`, `0 mm³` |
| Zébrure & Surfaces | `cad-expert-zebra-surface` | **VETO #1** — 6 vues brillant/Zébrure |
| Aéro & CFD 3D | `cad-expert-aero-cfd` | **VETO #2** — OpenFOAM géométrie réelle |
| FEM & Thermique | `cad-expert-fem-thermal` | **VETO #3** — Gmsh + CalculiX, `SF≥1,30`, `T<HDT` |
| Matériaux & DFM | `cad-expert-materials-dfm` | **VETO #4** — Slicer+rasoir, `6-DDL`, `0` insert SLA |
| Tôlerie & CNC 2D | `cad-expert-sheetmetal-cnc` | **VETO #5** — Pliage `≤1` pli, `b/t`, DXF, `DIN 980` |
| Visserie & BOM | `cad-expert-fasteners-hardware` | **VETO #7** — `LOOKUP-FIRST` AP214, stock, sens vis |
| DFA & Assemblage | `cad-expert-dfa-assembly-bom` | **VETO #8** — Sous-asm + écrous + fonctionnel |
| Slicing SLA | `cad-expert-sla-slicing` | Supports `≥45°`, `0` îlot, réservoirs `0` évent |
| Cohérence (R1–R4) | `cad-redteam-auditor` | **VETO Global** — max `1` audit ciblé/lot |
| Rétrospective (#17) | `cad-workflow-retrospective` | **Agent #17** — RCA `WORKFLOW_GAP` sur CR |

## 2. Les 5 Lois d'Acier `v6.0.0` (Anti-Cécité & Fin du Paperwork Theater)

1. **Source unique `src/assembly_params.json`** : versionnée dans le projet, importée par tous les builders et par `build_assembly.py` (`0` cote hardcodée dispersée dans `scratch/`).
2. **Zéro assemblage patché depuis une vieille version** : `build_assembly.py` reconstruit toujours le `.sc` final de zéro (`0` STEP orphelin, `0 DOF/0 Fix`, `LOOKUP-FIRST` AP214, `0` machette).
3. **Audit OCCT obligatoire DIRECTEMENT sur le `.sc` final livré** (`scripts/verify_final_sc.py` + `run_cad_gates.py v3.0.0 --final-sc <final.sc>` → `EXIT 0`) : collisions réelles 100 % des occurrences (`SC_REAL_CLASH`), `0` vis flottante (`SC_FLOATING_COMPONENT`), ouverture réelle sous chaque trappe masquée (`HATCH_NO_OPENING_SOLID_WALL`), `0` chemin `/scratch/` ou `/brain/` dans `specs/functional_checks.json` (`SCRATCH_PATH_IN_FUNCTIONAL_SPEC`), intégrité SHA-256 (`STALE_EMBEDDED_STEP`).
4. **Planche visuelle prise DANS le `.sc` final** : générer et inspecter (`flash`, `0` PNG parent) les vues **trappes masquées + coupes `XZ/XY`** du `.sc` final **avant** ouverture Vulkan (puis `#18` post-GO Vulkan). **STOP** immédiat + options si vrai compromis.
5. **Fin du Paperwork Theater & gel du plugin** : max **`1` audit indépendant ciblé en fin de lot** (jamais de chaîne de 30 auditeurs), **gel du plugin** pendant tout chantier CAO, RAM `≥18%` (`--cli` si MCP `≥4 Go`), Smart-Zone (`150k`/`220k`, `milestone_state.py`).
