---
name: cad-engineering-pipeline
description: Workflow complet (GOAL réutilisable) de conception CAO/Aéro/Méca/COTS/DFA-Assemblage-BOM/Câblage/Tôlerie-CNC/Visserie/SLA orchestré par les 18 agents spécialisés du plugin cad-engineering-studio v6.0.0 (100 % SolidCraft MCP Natif — zéro modélisation FreeCAD + verrou runtime hooks.json + `src/assembly_params.json` unique + rebuild de zéro + audit OCCT direct `verify_final_sc.py` + `run_cad_gates.py v3.0.0 --final-sc` + max 1 audit ciblé/lot + gel du plugin). Utiliser pour toute nouvelle conception matérielle ou refonte complète.
---

# Pipeline Complet de Conception CAO Assistée par IA (`v6.0.0`, 18 Agents + Verrou `hooks.json`)

Ce runbook définit le **GOAL standard réutilisable** pour concevoir, simuler, auditer et livrer n'importe quelle pièce ou sous-ensemble mécanique/aéronautique imprimable en résine SLA (ou usinable) avec une qualité industrielle, **zéro cécité sur le `.sc` final** et **zéro bureaucratie inutile**.

## Les 5 Lois d'Acier `v6.0.0` (Anti-Cécité & Fin du Paperwork Theater)
1. **1 seul `src/assembly_params.json`** versionné dans le projet, importé par tous les builders et par `build_assembly.py` (`0` cote hardcodée dispersée dans `scratch/`).
2. **Zéro assemblage patché depuis une vieille version** : `build_assembly.py` reconstruit toujours le `.sc` final de zéro.
3. **Audit obligatoire DIRECTEMENT sur le `.sc` final livré (`scripts/verify_final_sc.py`)** : collisions réelles 100 % des occurrences (`SC_REAL_CLASH`), `0` vis flottante (`SC_FLOATING_COMPONENT`), ouverture réelle sous chaque trappe masquée (`HATCH_NO_OPENING_SOLID_WALL`), `0` chemin `/scratch/` ou `/brain/` dans `specs/functional_checks.json` (`SCRATCH_PATH_IN_FUNCTIONAL_SPEC`), vérification SHA-256 (`STALE_EMBEDDED_STEP`).
4. **Planche visuelle obligatoire prise DANS le `.sc` final** avec **trappes masquées + coupes `XZ/XY`** avant ouverture Vulkan.
5. **Fin du Paperwork Theater** : max `1` audit indépendant ciblé en fin de lot (pas de chaîne de 30 auditeurs), et **gel du plugin** pendant tout chantier CAO.

## Vue d'ensemble de l'orchestration

```mermaid
flowchart TD
    U["Demande Utilisateur"] --> M["cad-master-orchestrator"]
    M --> P1["Phase 1: cad-architect-sketch + DFM/SLA<br/>(PRD + Paramètres + print_manufacturing_plan.json + Master Sketches)"]
    P1 --> R1{"Jalon R1<br/>cad-redteam-auditor"}
    R1 -->|VETO| P1
    R1 -->|GO| P1B["Phase 1 bis: cad-builder-cots<br/>Enquête Internet + Photos réelles + cots_passport_auditor (EXIT 0)"]
    P1B --> P0W["Porte 0 Câblage/Fluides (BLOQUANTE)<br/>Manuels PDF + Schéma TDA (1 fil = 1 signal) → GO Utilisateur"]
    P0W --> SHAPE{"Porte Concept Visuel Amont (3-5 min)<br/>2-3 Shapes 3D rapides multi-angles → GO Utilisateur"}
    SHAPE -->|Ajuster direction| SHAPE
    SHAPE -->|Shape validée| GATEA{"Porte A Amont<br/>cad-architecture-change-gate<br/>GO-RACINE / GO-REFONTE / STOP"}
    GATEA -->|STOP-REMONTER-ARCHI| P1
    GATEA -->|GO| P2A["Étape 2A: Co-Conception Amont<br/>Méca ↔ Plomberie/Câblage (Fluides/Keep-Outs d'abord)"]
    P2A --> P2["Étape 2B: Construction 3D Propre<br/>mechanical + classA-surface + harness-plumbing"]
    P2 --> GATEB{"Porte B Anti-Patch<br/>cad-architecture-change-gate<br/>(Diff + DFM v1.8.1 --plan EXIT 0 + Coupes)"}
    GATEB -->|VETO ANTI-PATCH| GATEA
    GATEB -->|PASS| R2{"Jalon R2<br/>cad-redteam-auditor (COTS + DFM + 6-DDL + Vues Axiales)"}
    R2 -->|VETO| GATEA
    R2 -->|GO| P3["Phase 3: 8 Experts VETO Contradictoires<br/>Zébrure | CFD | FEM | DFM/Imprimabilité | Tôlerie | Routage | Visserie | DFA Assemblage & BOM"]
    P3 --> R3{"Jalon R3<br/>0 VETO & anti-régression ?"}
    R3 -->|VETO| GATEA
    R3 -->|GO 8/8 PASS| P5["Phase 5: cad-expert-sla-slicing<br/>Supports >=45°, Audit 0.10mm, 0 évent réservoir"]
    P5 --> VAL["Validation visuelle supports par l'Utilisateur"]
    VAL --> R4{"Jalon Final R4<br/>cad-redteam-auditor"}
    R4 -->|GO| LIV["Livraison: PDF complet + ZIP STEP + .ctb/.lys"]
```

## Protocole Universel « Zéro Raccourci » (Création ET Modification / Correctif Incrémental)
Pour éviter de perdre du temps en allers-retours lorsqu'on corrige une pièce existante, **AUCUNE création ni correction** ne peut sauter les **4 verrous bloquants** ci-dessous :
1. **Verrou 1 (Amont)** : `Porte A` (`cad-architecture-change-gate` → `GO-RACINE` / `GO-REFONTE` / `STOP-REMONTER-ARCHI`) + cohérence `print_manufacturing_plan.json` + inventaire des pièces voisines impactées.
2. **Verrou 2 (Exécutable Unifié `EXIT 0` + Verrou Runtime `hooks.json` — impossible à contourner !)** : `hooks/cad_workflow_guard.py` bloque physiquement toute ouverture SolidCraft GUI, tout packaging PDF/ZIP et toute fin de tour (`Stop`) tant que chaque `.step` modifié n'a pas passé :
   - **Livraison complète (`v3.0.0`)** : `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py --project <projet> --final-sc <final.sc> --require-dfa --require-reviews` (`EXIT 0` — lance automatiquement `verify_final_sc.py` sur le `.sc` final livré + vérifie `0` chemin `/scratch/`/`/brain/` dans `specs/functional_checks.json`),
   - **Audit direct autonome du `.sc` final** : `/home/stargate/.cache/tracker-cad-venv/bin/python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/verify_final_sc.py <final.sc> --project-dir <projet> [--rules <rules.json>] [--hatch-checks <specs/hatch_access_checks.json>] [--expected-steps-dir <dir>] --out <report.json>` (`EXIT 0` = PASS, `EXIT 2` = VETO),
   - **Revue Vulkan scopée pré-finition par sous-ensemble (`v5.0.3`)** : `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py --project <projet> --subassembly <group_id> --pre-finish` (`EXIT 0` — zéro blocage entre sous-ensembles indépendants, VETO strict `INCOMPLETE_SUBASSEMBLY_VETO` si une pièce couplée manque dans le `.sc` ouvert, sans exiger `#18`/`#17` avant revue Vulkan ; la certification globale `--final-sc` reste obligatoire pour l'assemblage complet final), ou
   - **Retouche rapide locale (~60 s)** : `python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/run_cad_gates.py --project <projet> --parts <ids> --fast-track` (`EXIT 0`),
   enchaînant **`DFM --plan`** + **`dfa_fastener_access_auditor.py`** + **`cots_passport_auditor.py`** + **`verify_final_sc.py`** (si `--final-sc`) + **`cad_review_ledger.json`** signé **`SHA-256`**. Max **`1` audit indépendant ciblé en fin de lot** (pas de chaîne de 30 auditeurs).
3. **Verrou 3 (VETO Contradictoire par Impact)** : toute modif touchant une vis/écrou/tenon/trappe/connecteur repasse **obligatoirement** par `dfa_fastener_access_auditor.py` / `verify_final_sc.py` (et met à jour `<projet>/dfa_joints_manifest.json` et `specs/hatch_access_checks.json`) ; toute modif de peau/conduit par Zébrure/DFM ; toute modif câble/durite par `cad-builder-harness-plumbing`.
4. **Verrou 4 (Planche Visuelle `.sc` Final — Trappes Masquées + Coupes `XZ/XY`)** : collisions `0,000 mm³` dans le `.sc` final + inspection `read_file` (sous-agent `flash`) d'une planche prise **dans le `.sc` final** avec trappes masquées et coupes `XZ/XY` avant ouverture Vulkan.

## Exécution étape par étape

### Étape 0 — Pré-vol, Routage Modèle Auto & Hygiène Contexte
1. Vérifier la RAM disponible (`free -m`) : maintenir **`>= 18 %` de RAM libre** (plancher critique `15 %`, surveillé au runtime par `cad_workflow_guard.py`). **Anti-fuite RAM SolidCraft MCP** : pour les gros rebuilds 3D / exports `.step` / snapshots (ou dès que `solidcraft --cli mcp` dépasse `4 GiB` RSS), exécuter **`solidcraft --cli run / eval / snapshot`** en mode **stateless** (rend 100 % de sa RAM à l'OS à chaque run) et ne jamais passer `restore_marker:false` à `sketch.edit`.
1 bis. **Porte 0.5 Benchmark, Loi Zéro-Legacy / 100 % Contraint (`0 DOF`), Escalade Top-Down DFM/DFA, Livraison Visuelle Progressive & Vulkan AVANT Finition (`v4.0 → v4.4.2`)** : avant le CP1 de toute sous-architecture critique, rechercher les meilleures solutions industrielles (`search_web`/`tavily_search`). **Lois de Fer `v4.4.2`** : (a) **Zéro Legacy** — sur toute refonte ou ajout structurel, repartir **proprement de zéro (Top-Down)** (jamais recouper/recoller un vieux `.sc`, `legacy_*` interdit même avec waiver), (b) **100 % des esquisses totalement contraintes (`0` `cstr=0`, `0` `est_dof > 0`, `0 Fix` hors origine sur ALL sketches)** + **`0` corps détaché/débris (`DETACHED_DEBRIS_SOLIDS` VETO dans `DFM v2.2.0` : `1` solide unique par `.step` unitaire)**, (c) **conceptions simples** par **micro-blocs** avec **suivi transparent AVANT et APRÈS chaque agent/audit (`DFM`, `DFA`, `Zébrure`, `#17`, `#18`) + livraison régulière d'1 planche simple 2×2** à chaque jalon (**Master Sketches → Bloc 1 → Coupes `--section` → Post-DFM/DFA**, esquisses masquées en 3D, vérifiée par sous-agent `flash` jetable → `kill`, **`0` PNG lu dans le parent** — zéro tunnel silencieux !), (d) **Escalade Architecturale Top-Down sur tout échec DFM/DFA** (zéro coup de machette / zéro correctif du correctif → remonter EN HAUT, nommer la cause architecturale racine, refondre l'architecture et redescendre de zéro), (e) **auditeur forensique ACTIF** (zéro log passif → alerte immédiate + `--section` réel), (f) compteur anti-patch **dissocié par pièce (`1 compteur = 1 pièce`)** excluant `fillet`/`chamfer`/`construction_plane`, et (g) **livraison SolidCraft GPU Vulkan IMMÉDIATE dès chaque pièce finie mécaniquement AVANT Agent #18 (`cad-builder-industrial-finish`)**.
2. **Routage Modèle Automatique (`hooks.json` + `model:` frontmatter)** : ne pas gaspiller un modèle lourd sur les vérifications — `cad_workflow_guard.py` route automatiquement en `flash` tous les auditeurs Gate 4 / DFM / DFA / COTS / SLA / tôlerie (`≤ 6` tours en 1 script consolidé) et réserve `pro` à la création 3D, l'esquisse maîtresse, FEM/CFD et Red-Team *(escalade ponctuelle possible en passant explicitement `Model: "pro"`)*.
3. **Smart-Zone Context Engineering (Ralph/GSD + Google ADK + ETA Auto-Apprenante `v4.2`)** : `1` tâche atomique = `1` sous-agent jetable (`≤ 60` steps / `≤ 120k` tokens, critique `90` / `170k`, surveillé au runtime) ; dans le parent, `0` PNG brut, état vérifié par `scripts/milestone_state.py`, **estimation calibrée en début de lot via `scripts/cad_eta_learner.py estimate`** (apprentissage passif `< 1 ms` sur chaque sous-agent), et `/compact` ou **auto-relais `0k` (`scripts/context_relay.py --state ...` — archive l'ancien relais et purge les `N-2` non référencés)** à chaque jalon dès **`150k`** (obligatoire avant **`220k`**).
4. Vérifier la connexion au serveur MCP **`cad-studio-solidcraft`** (appeler `inspect_design {"measure":false,"sketches":false}`).
   - Si SolidCraft Desktop est ouvert en pont live avec un document actif, demander confirmation avant `new_design`/`open`.
   - Charger la référence rapide via `skill_reference {"skill":"solidcraft-modeling"}`.
5. Déléguer le pilotage global à **`cad-master-orchestrator`** (ou suivre ce pipeline directement en invoquant les sous-agents listés ci-dessous via `invoke_subagent`).

### Étape 1 — Porte CP0 Spec Lock, PRD, Registre Fabrication/Orientation (`print_manufacturing_plan.json`), Paramètres Maîtres & Master Sketches (`cad-architect-sketch` + DFM/SLA → R1)
- **Verrou `v5.0.5` — Contrats Fonctionnels Mécaniques, Planche 2D d'Intention, Anti-Legacy, Bibliothèque Globale `LOOKUP-FIRST`, Sous-Assemblage Complet & RCA `WORKFLOW_GAP`** :
  - **Contrats Fonctionnels (`specs/functional_checks.json`)** : **`0 mm³` collision ne prouve JAMAIS qu'une pièce sert à quelque chose !** Toute pièce de serrage (`clamp_contact` → `USELESS_CLAMP_NO_CONTACT`, `CLOSED_RING_BLOCKS_CLAMP`) ou de guidage (`bushing_guide` → `PAPER_THIN_BUSHING_WALL`, `MISSING_HOURGLASS_TAPER`) est vérifiée en OCCT réel par `dfa_fastener_access_auditor.py v1.8.0` (auto-détecté par `run_cad_gates.py v2.9.0`).
  - **Planche 2D d'intention / coupes critiques AVANT la 3D & Zéro conservatisme silencieux** : valider des coupes 2D annotées avant de construire toute nouvelle architecture de liaison/bridage/extraction ; si garder une ancienne cote (ex. position d'un longeron/axe) impose un compromis tordu (sortie en biais, bride inutile), **STOP immédiat** et proposer la refonte globale couplée à l'humain.
  - **Zéro recopie de blocs legacy (`cad_forensic_audit.py v4.5.0`)** : `# EXACT V...`, `copied from legacy`, `reused old v...` interdits dans un `FULL_REBUILD` (warning **`LEGACY_COPY_PASTE_SUSPECT`**).
  - **Visserie / Écrous / Joints (`LOOKUP-FIRST`)** : consulter `~/.gemini/config/cad-library/fasteners/` via `scripts/cad_hardware_library.py lookup` avant toute création ; si absent, `generate` **une seule fois** (profil ISO/DIN réel + couleurs AP214 + bague nylon bleue `DIN985`) pour réutilisation multi-projets.
  - **Zéro certification pièce nue & `0` STEP orphelin** : toute certification exige l'audit `DFA v1.8.0` du **sous-assemblage complet** (portes, voisins, COTS, visserie + `captive_nut_checks.json` `FLOATING_OR_UNCAPTIVE_NUT_VETO` + `fastener_checks.json` + `functional_checks.json`) + `0` `ORPHAN_PRINTED_STEP_NO_NATIVE_SC` (`run_cad_gates.py v2.9.0` / `cad_forensic_audit.py v4.5.0`).
  - **Boucle RCA Workflow (`Agent #17`)** : dès qu'une revue humaine ouvre des tickets `CR` sur des défauts échappés aux audits, déclencher `cad-workflow-retrospective` en parallèle pour produire l'analyse **`WORKFLOW_GAP`** et le test déterministe à ajouter au moteur.
- **Source de Vérité `CP0 Spec Lock` (`v5.0`)** : avant tout Master Sketch ou rebuild, verrouiller `<workspace>/specs/SPEC_<Piece>.md` via `scripts/cad_spec_manager.py init-spec` (passé à chaque sous-agent `0k`) et consigner chaque changement dans `<workspace>/specs/CHANGE_REQUESTS.json` (`OPEN_CHANGE_REQUESTS_VETO` bloquant dans `run_cad_gates.py v2.7.0` et `cad_forensic_audit.py v4.4.0`).
- Si la conception comporte une étanchéité, une façade optique, un capot ou un réservoir, **charger et appliquer le skill `cad-seal-gasket-design`** dès le Master Sketch (joint continu `2,0 mm` en rigole, butée franche, compacité maximale, zéro bague superflue, passages fils/soudures intégrés).
- Invoquer **`cad-architect-sketch`** (co-signé par `cad-expert-materials-dfm` / `cad-expert-sla-slicing`) pour produire :
  - le **PRD** (exigences fonctionnelles, masses max, marges ≥ 30 %, thermique, connecteurs/durites, volume imprimante) ;
  - le **Registre Unique Fabrication & Orientation `<projet>/print_manufacturing_plan.json`** (procédé SLA/FDM/CNC, matière, `build_axis` exact, face posée sur le plateau, politique supports, règle trappes **1 plat en bas + 1 seul V 45° en haut** et **0 démarrage brutal en surplomb**) ;
  - le JSON de paramètres maîtres + les `parameters.*` SolidCraft ;
  - les **Master Sketches** 100 % contraints (`sketch.solve` = `0` DOF résiduel) + test `check_parameters` (±10 %).
- Invoquer **`cad-redteam-auditor`** (Jalon **R1**) : bloquer tant que le squelette et `print_manufacturing_plan.json` ne sont pas cohérents et pérennes.

### Étape 1 bis — Bibliothèque COTS Certifiée Internet (`cad-builder-cots` → `cots_passport_auditor.py`)
- Avant toute intégration mécanique, surfacique ou câblage/plomberie, confier **100 % des composants du commerce manquants** à **`cad-builder-cots`** (enquête Internet obligatoire, sauvegarde + `read_file` d'une vraie photo produit, reconstruction 3D HQ fidèle, planche Side-by-Side Photo↔3D, enregistrement dans `cots_manifest.json`).
- Valider obligatoirement par `cots_passport_auditor.py --check-bbox` (`EXIT 0 = PASS`) — **aucun autre bâtisseur n'est autorisé à improviser un COTS de mémoire**.

### Étape 1 ter — Porte Concept Visuel Amont (Validation Rapide de 2–3 Shapes 3D avant CAO HD & CFD)
- **OBLIGATOIRE sur toute nouvelle pièce extérieure, carénage, nez, lame ou modification de silhouette** : avant de lancer des heures de CAO HD SolidCraft, de DFM complet ou de CFD OpenFOAM, générer en **`3–5 minutes`** **2 à 3 shapes 3D conceptuelles distinctes** montées sur le produit de référence, produire une planche multi-angles claire (3/4, face, profil, coupe) et obtenir le **GO visuel de l'utilisateur sur la direction** avant de passer en Étape 2 + Screening CFD rapide (`3–5 min`) !

### Étape 2 — Construction 3D Propre (`cad-builder-mechanical` + `cad-builder-classA-surface` + `cad-builder-harness-plumbing` → R2)
- Construire la 3D proprement dans **SolidCraft MCP** (timeline éditable, `batch` atomiques, nommage topologique persistant, matériaux `physical_card`, `body.print_face`).
  - **100 % SolidCraft MCP Natif UNIQUEMENT** (esquisses maîtresses `0 Fix / 0 DOF`, `sketch.spline`, `surface.loft` / `solid.loft` avec `rails` + `continuity: ["g2", "g2"]`, `surface.sweep`) — **INTERDICTION ABSOLUE** de modéliser dans FreeCAD.
- Exiger immédiatement : fûts de maintien complets, zéro insert à chaud en résine SLA, cavités de flux 100 % fermées, `inspect.interference {}` = `0`, et `screenshot` multi-angles.
- Invoquer **`cad-redteam-auditor`** (Jalon **R2**) : traquer tout « patch sur patch », marche, paroi trop mince ou voile interne.

### Étape 3 — Audit Contradictoire des 5 Experts VETO (Boucle Récursive → R3)
- Exporter **STEP AP242** + **3MF-tagged (`format: "3mf-tagged"`)** + **STL haute finesse**.
- Invoquer les experts VETO (en gérant la RAM : séquencer CalculiX et OpenFOAM si RAM libre < 45 %) :
  1. **`cad-expert-zebra-surface`** : Zébrure `inspect.zebra`, continuité G1/G2, coupes internes conduits.
  2. **`cad-expert-aero-cfd`** : CFD 3D OpenFOAM / maillé sur le solide réel (si flux d'air / aéro).
  3. **`cad-expert-fem-thermal`** : CalculiX `ccx` + Gmsh sur le solide réel (marge ≥ 30 %, chocs/perçages, thermique).
  4. **`cad-expert-materials-dfm`** : mix résine, bilan masse strict, `0,000 mm³` collision, visserie réelle, connecteurs/durites, démontabilité.
  5. **`cad-expert-sheetmetal-cnc`** : faisabilité découpe CNC/laser 2D & pliage atelier maison (`≤ 1` pli doux par bout, résistance/flambement `b/t`, isostatisme anti-contrainte, écrous tout-métal `DIN 980` en zone chaude, DFA, développés DXF).
- **Boucle d'Escalade Architecturale Top-Down sur tout VETO (`v4.4`, ZÉRO COUP DE MACHETTE)** : **INTERDICTION ABSOLUE** de répondre à un VETO DFM/DFA par des retouches locales (« ajuster des features/coupes dans la timeline » = *correctif du correctif* !). Dès qu'un VETO apparaît : **1. STOP aux découpes locales** → **2. REMONTER EN HAUT (`Porte A` + `00_Master_Parameters.json` + Master Sketches)** → **3. NOMMER LA CAUSE ARCHITECTURALE RACINE** → **4. RETRAVAILLER L'ARCHITECTURE EN HAUT** (avec arbitrage utilisateur en 2–3 lignes simples si vrai compromis) → **5. REDESCENDRE PROPREMENT DE ZÉRO** (**`0` legacy**, **`100 %` esquisses contraintes `0 DOF`**, **micro-blocs simples + coupe GPU interne ouverte `--section` vérifiée entre chaque bloc**) jusqu'à **100 % PASS (`0 VETO`)**.
- Passer le **Jalon R3 (`cad-redteam-auditor`)** pour certifier l'absence de triche et de régression inter-domaines.

### Étape 4 — Slicing SLA & Validation Utilisateur (`cad-expert-sla-slicing`)
- Invoquer **`cad-expert-sla-slicing`** :
  - Pose à plat (`Z = 0`) pour les grosses pièces à base plane ;
  - Supports denses `<= 3 mm`, entretoises X `>= 45°`, `0` barre horizontale, `0` support dans les perçages ;
  - **LOI ABSOLUE : ZÉRO micro-évent anti-succion sur un réservoir étanche** (`SlowBottom` uniquement) ;
  - Audit couche par couche `0,10 mm` (`0` îlot) + export natif `.ctb` + `.lys` + vérification SHA256.
- **Montrer les aperçus supports à l'utilisateur** pour accord avant lancement machine.

### Étape 5 — Jalon Final R4 & Packaging Livrables
- Passer le **Jalon R4 (`cad-redteam-auditor`)** (hygiène RAM >= 15 %, `0` processus zombie, `.bak*` intouchés, conformité PRD 100 %).
- Livrer :
  1. **Dossier complet PDF illustré** (vues 3D, coupes, Zébrure, graphiques FEM/CFD, mix résine, BOM, plan d'impression).
  2. **Archive ZIP partageable** (`01_Assemblage_Complet/*.step` manipulable + `.sc`, `02_Pieces_Unitaires_STEP/*.step`, `03_Datasheets_et_Dossier/`).
  3. **Plateaux d'impression `.ctb` + `.lys`** vérifiés dans le dossier cible utilisateur.
