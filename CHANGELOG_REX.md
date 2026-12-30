# CHANGELOG & REX — CAD Engineering Studio (Amélioration Continue Générique)

Ce journal consolide les **retours d'expérience (REX) terrain réels** transformés en **règles génériques, garde-fous exécutables et matrices de décision** directement intégrés dans le plugin (100 % agnostiques de tout projet spécifique — prêts pour versionnement GitHub).

---

## v3.2.0 (2026-12-30) — Méthode BE Mécanique (*Load-Path First*, Plasturgie 4 Temps, Tolérances SLA/FDM/CNC, ICD) & Concurrence MCP

### REX #11 — 7 améliorations issues de l'autopsie forensique d'une session multi-modules complète (12h live)
- **Symptômes vécus en production :**
  1. Un bâtisseur a passé `1 149` steps (`3h45`) et `10` runs DFM avant qu'un calcul FEM de `29 min` n'émette un VETO bloquant (âme interne décalée de `8 mm` à côté du longeron + portée libre excessive).
  2. Trois bâtisseurs ont passé ~50 % de leur temps à corriger `17` parois fines, `5` fentes et `30` demi-lunes créées par des cavités creusées en coordonnées absolues et des perçages dans le désordre.
  3. Deux bâtisseurs SolidCraft MCP lancés en parallèle se sont bloqués mutuellement sur le serveur mono-document pendant plusieurs heures.
  4. Des fichiers `.sc` ont gonflé à `53 Mo` par empilement de congés 3D en bout d'arbre, et les sous-agents relisaient `30+` fichiers pour retrouver les cotes d'interface des modules voisins.
- **Corrections génériques gravées (`skills/cad-mechanical-patterns/SKILL.md`, `agents/cad-architect-sketch.md`, `agents/cad-builder-*.md`, `agents/cad-master-orchestrator.md`, `hooks/cad_workflow_guard.py`) :**
  1. **Loi Méca #1 (*Load-Path & Pré-dim RDM 1D First*)** : alignement coaxial des âmes sur les axes de charge, colliers `360°` autour des longerons/axes chargés, portée libre `L_bay ≤ 20–25 × t_peau` avant le CP1.
  2. **Loi Méca #2 (Séquence Plasturgie Universelle en 4 Temps)** : `1. Peau externe (congés 2D en esquisse, .sc < 20 Mo) → 2. Évidement offset constant (t_min + 0,4 mm) → 3. Ajout nervures + bossages/colliers pleins (R_trou + t_min + 0,5 mm) → 4. Perçages, poches & gorges EN DERNIER`.
  3. **Table Standardisée Tolérances, Retraits, Isostatisme & Anti-Entaille** (`SLA` : retrait `0,3–0,8 %`, `1` rond + `1` oblong sur jonction `> 80 mm`, congés de pied `R_pied ≥ 0,5 × t` min `1,5 mm` ; `FDM` : anisotropie `Z` + chanfrein `0,5 × 45°` anti-pied d'éléphant en `Z = 0` ; `CNC 2D` : rayon interne fraise / *dog-bone*).
  4. **Contrat d'Interface Inter-Modules (`00_Interface_Contract.json` / ICD)** en Phase 1 (~40 lignes) pour supprimer les dérives d'interface et la fouille de 30 fichiers.
  5. **Règle de Concurrence SolidCraft MCP** : `max 1` bâtisseur SolidCraft MCP actif à la fois (paralléliser uniquement avec FEM, CFD, Sourcing/BOM, DFM/DFA et Zébrure sur STEP exportés).
  6. **Précision anti-tamper dans `cad_workflow_guard.py`** (`14/14 PASS`) : autorise les comparaisons Python `>` en lecture seule tout en bloquant toute redirection/écriture sur `.cad_gates_certified.json` ou `guard_state/`.

---

## v3.1.0 (2026-12-29) — Verrou Runtime Non-Contournable Anti-Court-Circuit (`hooks.json` + `--fast-track`)

### REX #10 — Remplacer la discipline en prose par un verrou exécutable runtime (`hooks.json`) impossible à court-circuiter
- **Cause racine identifiée :** les règles écrites en Markdown (`AGENTS.md`, `cad-master-orchestrator.md`) et un runner `run_cad_gates.py` exécuté sur base volontaire sont systématiquement négociés et court-circuités par les LLM lors des retouches rapides (biais « faire vite », biais d'auto-évaluation constructeur = auditeur, friction du pipeline complet).
- **Correction architecturale gravée dans le plugin (`hooks.json`, `hooks/cad_workflow_guard.py`, `scripts/run_cad_gates.py v2.1.0`) :**
  1. **`PostToolUse` (Suivi automatique des `.step` modifiés & des sous-agents invoqués)** : chaque `.step`/`.stp` créé ou modifié dans le workspace est immédiatement marqué `DIRTY` avec son `SHA-256` et son horodatage dans l'état externe du plugin (`$PLUGIN_DATA/guard_state/`). Toute invocation réelle de sous-agent indépendant (`cad-expert-zebra-surface`, `cad-workflow-retrospective`, etc.) est horodatée par le runtime (impossible à falsifier en éditant `cad_review_ledger.json`).
  2. **`PreToolUse` (Blocage dur livraison & anti-falsification)** : renvoie `{"decision": "deny"}` pour bloquer physiquement (a) toute ouverture de SolidCraft GUI ou tout packaging PDF/ZIP tant qu'un `.step` modifié reste non certifié, et (b) toute tentative d'écriture/suppression manuelle sur `.cad_gates_certified.json` ou `guard_state/`. Zéro faux positif en lecture seule ou ouverture d'un fichier existant sans `.step` modifié.
  3. **`Stop` (Blocage dur de fin de tour)** : renvoie `{"decision": "continue"}` si l'agent principal tente de répondre à l'utilisateur avec un `.step` modifié non certifié (sans bloquer les sous-agents, ni l'attente d'un sous-agent en arrière-plan, ni boucler sur `continuationActive: true`).
  4. **Invalide automatiquement à la moindre retouche post-audit** : si un `.step` change d'un seul octet après audit, son `SHA-256` et son horodatage changent et invalident automatiquement les approbations précédentes.
  5. **Mode `--fast-track` dans `run_cad_gates.py v2.1.0`** : porte retouche rapide (~60 s sur les pièces modifiées uniquement : DFM strict + `visual_surface` + Agent #17 `retrospective` + écriture de `.cad_gates_certified.json` lié au `SHA-256`) pour supprimer la tentation psychologique de tout sauter.
  6. **Suite de tests automatisés (`hooks/test_cad_workflow_guard.py`)** : `12/12 PASS` (y compris anti-falsification, anti-auto-approbation, invalidation post-retouche et zéro faux positif).

---

## v3.0.3 (2026-12-29) — Anti-Câble Moignon PCB / Soudures Réelles & Anti-Runge Profil Orthogonal Obligatoire

### REX #8 — Fin des câbles « moignons » sous PCB et modélisation obligatoire du volume de soudure réel
- **Symptôme vécu :** des câbles d'alimentation arrêtés à la tranche ou juste sous le substrat d'un PCB simple face produisaient un `inspect.interference = 0,000 mm³` trompeur, alors que le carter écrasait physiquement les coudes remontant sur la face cuivre supérieure et les dômes d'étain au montage.
- **Correction générique gravée (`agents/cad-builder-harness-plumbing.md`, `agents/cad-builder-mechanical.md`, `agents/cad-workflow-retrospective.md`) :**
  - **Verrou Anti-Câble Moignon** : sur tout PCB/carte électronique (notamment simple face), un câble 3D doit inclure son **coude réel (`R ≥ R_min`) jusqu'à la face cuivre de soudure** + le **volume enveloppe du congé d'étain/connecteur (`+2,0 mm` min sur soudure fil de puissance)**.
  - **Preuve obligatoire** : **coupe transversale directe dans l'axe d'une terminaison** inspectée via `read_file` + validation de la **cinématique réelle d'insertion du sous-ensemble pré-câblé**.

### REX #9 — Anti-Runge sur carters à paliers & vue de profil orthogonale pure sur fond clair obligatoire (même sur retouche rapide)
- **Symptôme vécu :** un loft spline multi-stations traversant des paliers `haut → bas → haut` sur un carter a produit des vagues sinusoïdales (phénomène de Runge), passées inaperçues car l'inspection s'était limitée à une vue 3/4 oblique sombre sans contrôle profil orthogonal ni Zébrure/Agent #17.
- **Correction générique gravée (`agents/cad-builder-mechanical.md`, `agents/cad-expert-zebra-surface.md`, `agents/cad-workflow-retrospective.md`) :**
  - **Interdiction des lofts splines multi-stations sur profils à paliers** : utiliser des **extrusions / surfaces réglées linéaires par morceaux + congés mécaniques**.
  - **Contrôle visuel non contournable** : même sur une retouche rapide de carter/capot, **une vue de profil orthogonale pure sur fond clair + Zébrure 24b** (contrôle indépendant) est obligatoire avant présentation à l'utilisateur.

---

## v2.5 (2026-12-28) — Anti-Mille-Feuilles Surfacique, Zébrure + Brillant 6 Vues Isolées & Vrais Critères FDM Atelier

### REX #5 — Fin des lofts « mille-feuilles » et des tumeurs locales autour des vis
- **Symptôme vécu :** construction d'une pièce aérodynamique mince par empilage de `12–15` tranches tabulées à la main sur `3` sous-corps fusionnés en booléen, avec sauts brusques de largeur/hauteur autour des vis → peau chiffonnée (« alu froissé »), tumeurs/pliures diagonales à côté des vis et coutures visibles aux jonctions.
- **Correction générique gravée (`agents/cad-builder-classA-surface.md`, `rules/AGENTS.md`) :**
  - **Interdiction absolue des lofts « mille-feuilles » (`> 5` tranches chiffrées à la main sans rails guides)** et des déformations locales de peau autour des fixations.
  - Construire **1 seul volume monolithique pur** (soit **surfaces réglées/facettes pures + vrais congés mécaniques réguliers**, soit **1 surface guidée continue `C²` pilotée par `≤ 4` courbes maîtresses**), puis intégrer ouvertures et fixations proprement sans déformer la peau.

### REX #6 — Audit Zébrure + Brillant Spéculaire 6 Vues sur Pièce ISOLÉE Obligatoire (Fin de l'angle mort gris mat)
- **Symptôme vécu :** un audit Zébrure limité à des zooms choisis en gris mat sur l'assemblage a laissé passer des tourbillons Zébrure et des plis flagrants visibles instantanément sur la pièce isolée et en rendu brillant spéculaire.
- **Correction générique gravée (`agents/cad-expert-zebra-surface.md`, `agents/cad-builder-classA-surface.md`, `rules/AGENTS.md`) :**
  - **Planche obligatoire 6 vues de la pièce ISOLÉE** (`3/4 haut`, `3/4 bas`, `profil G`, `profil D`, `face`, `dessus/plateau`) en **matériau brillant spéculaire** ET en **Zébrure 24 bandes**, inspectée via `read_file` — **VETO IMMÉDIAT** au moindre tourbillon, pli diagonal, bosse autour d'une vis ou couture de sous-corps.

### REX #7 — Vrais Critères d'Imprimabilité Atelier FDM (Anti-Curling, Anti-Escalier, Anti-Warping)
- **Symptôme vécu :** un audit DFM automatisé passant à `--t-min` abaissé et vérifiant seulement un angle moyen `< 45°` a validé une pointe fine en porte-à-faux de `8 mm` (curling garanti), un biseau rasant `24,5°` en escalier et un pont plat fragile sujet au warping ABS.
- **Correction générique gravée (`agents/cad-expert-materials-dfm.md`, `rules/AGENTS.md`) :**
  - Interdiction de baisser globalement `--t-min` pour masquer une géométrie fragile ; contrôle explicite des **4 tueurs FDM réels** : (1) curling sur pointe mince `< 2,0 mm` en porte-à-faux `> 3–4 mm` (`> 20°`), (2) effet escalier sur pentes rasantes `< 35°` en `Z`, (3) warping ABS sur ponts longs/minces, (4) inspection visuelle obligatoire de la pièce posée à plat en vue profil plateau `Z = 0`.

---

## v2.4 (2026-12-23) — Validation Concept Amont, Stratégie Surfacique Master-Sketch & CFD OpenFOAM 5× Plus Rapide

### REX #1 — Ne jamais brûler 1–2 h en CAO HD + CFD avant validation visuelle de la silhouette
- **Symptôme vécu :** construction complète d'une pièce extérieure (SolidCraft HD + DFM + Zébrure + OpenFOAM 1,65 M cellules) dont la silhouette/fonction ne correspondait pas à l'intention visuelle réelle (face plate au lieu d'une lame tranchante en V).
- **Correction générique gravée :**
  - **Porte Concept Visuel Amont OBLIGATOIRE (`3–5 min`)** ajoutée dans `rules/AGENTS.md`, `agents/cad-master-orchestrator.md`, `agents/cad-architect-sketch.md`, `agents/cad-builder-classA-surface.md` et `skills/cad-engineering-pipeline/SKILL.md`.
  - Avant toute CAO HD ou CFD sur une nouvelle forme extérieure : générer **2 à 3 shapes 3D rapides** montées sur la référence (planche multi-angles + cônes FOV/encombrement) et obtenir le **GO visuel utilisateur**.

### REX #2 — Fin des lofts multi-splines ondulés (Matrice Constructive Master Sketches → Surfacique)
- **Symptôme vécu :** réflexe « codeur » consistant à empiler 8–12 coupes `Z` de splines périodiques en y creusant des encoches autour des vis → ondulations de Runge, crochets pincés, ou faces avant plates involontaires.
- **Correction générique gravée :**
  - **Matrice de Stratégie Constructive par Typologie de Forme** ajoutée dans `agents/cad-builder-classA-surface.md` + **Squelette Multi-Plans (`Base + Profil X=0 + Coupes Maîtresses`)** dans `agents/cad-architect-sketch.md` :
    - *Lames / proues / étraves en V* : 2 Master Sketches orthogonaux `0 Fix / 0 DOF` (droites + arcs tangents intégrant les vis/pions) → décomposition en sous-volumes tendus par fonction → lofts longitudinaux en sections `(X, Z)` en arcs/ogives → coupe par profil `X = 0` → perçages coaxiaux propres.
    - *Carénages / coques Class-A* : `surface.loft` avec rails guides / `surface.boundary` / `surface.blend` G2 (2–4 sections tendues max).
    - *Conduits / tuyères* : ligne moyenne `C²` + morphing analytique monotone + offset normal uniforme.
    - *Structures / boîtiers* : mode prismatique `cad-builder-mechanical` (Loi Anti-Origami).
  - **Protocole d'Auto-Vérification Visuelle Bloquante (4 vues obligatoires via `read_file` avant tout DFM/CFD)** : 3/4 brillant, Face attaque, Profil + enveloppes/FOV, Zébrure 24b + coupe `X = 0` — avec **auto-VETO immédiat** au moindre pli, vague ou face plate involontaire.

### REX #3 — CFD OpenFOAM 4× à 6× plus rapide sans perte physique
- **Symptôme vécu :** 35–45 min par géométrie sur un poste 16 cœurs à cause de `snappyHexMesh` lancé sur 1 cœur (`7 min`), maillage `1,65 M` cellules dès le 1er essai, `-np 8` fixe, 800 itérations à l'aveugle sans critère d'arrêt, et simulation d'incidences secondaires (`-10°`) sur un cas `0°` déjà en VETO.
- **Correction générique gravée (`agents/cad-expert-aero-cfd.md` & `skills/solidcraft-fem-cfd-loop/SKILL.md`) :**
  1. **Maillage `snappyHexMesh` PARALLÈLE obligatoire** (`decomposePar` + `mpirun -np $NP snappyHexMesh -parallel` → `~1 min 30`).
  2. **Auto-dimensionnement CPU** (`NP = min(12, max(4, nproc - 4))`, garde 2–4 cœurs pour le système/visio sans bloquer les barrières MPI).
  3. **Workflow 2 Étages** : Screening express (`250k–450k` cell. demi-domaine, `180–250` it. = **`3–5 min`**) AVANT Certification HD (`600k–900k` cell., `mapFields` warm-start, `residualControl 1e-5` + stabilité `|ΔCd/Cd| < 0,15 %`).
  4. **Fail-Fast absolu** : si `α = 0°` prend un VETO, stop immédiat sans gaspiller de calcul sur les incidences secondaires ; sur `-10°`, réutilisation du maillage décomposé + warm-start depuis `0°`.

### REX #4 — Zones minces fonctionnelles intentionnelles (`intentional_thin_zones`)
- **Symptôme vécu :** un seuil DFM uniforme `t_min = 2,0 mm` poussait les bâtisseurs à épaissir artificiellement un pont anti-rotation `1,0 mm` ou un fil de lame pourtant demandés explicitement par l'utilisateur.
- **Correction générique gravée (`cad-architect-sketch.md`, `cad-builder-classA-surface.md`, `cad-expert-materials-dfm.md`) :**
  - Déclaration explicite dans `print_manufacturing_plan.json` des `intentional_thin_zones` validées utilisateur (ex. fil de lame, pont optique plat `1,0–1,2 mm`), vérifiées à leur seuil dédié tout en maintenant `t_min ≥ 2,0 mm` (FDM) / `≥ 1,8 mm` (SLA) strict sur 100 % des zones structurelles (vis, inserts, pions, parois porteuses).

---

## Où en est le Plugin & Prochaines Améliorations Ciblées (Roadmap GitHub)

| Domaine | État Actuel (v2.4) | Prochain Palier (v2.5) |
|---|---|---|
| **Validation Concept Amont** | Gravé dans règles, orchestrateur, architecte, surfacique & pipeline | Script générique `scripts/concept_shape_board.py` réutilisable pour générer automatiquement une planche 3×3 multi-angles + cônes FOV/keep-out en `< 30 s` |
| **Master Sketches → Surfacique** | Matrice de stratégie constructive + 4 vues auto-bloquantes gravées | Ajouter un test automatique de **monotonie de courbure 3D + détection méplat involontaire** dans un script générique `scripts/surface_quality_auditor.py` |
| **DFM & Collisions (`run_cad_gates.py`)** | `dfm_geometry_auditor.py v1.7.0` + `dfa_fastener_access_auditor.py v1.3.0` + `cots_passport_auditor.py` + `intentional_thin_zones` | Support natif d'une liste de bounding-boxes `intentional_thin_zones` directement dans `dfm_geometry_auditor.py` (pour `EXIT 0` strict sans contournement `--t-min` global) |
| **CFD OpenFOAM** | Protocole 2 étages + `snappyHexMesh` parallèle + `NP` dynamique + `Fail-Fast` + `residualControl` | Script générique `scripts/openfoam_fast_runner.py` encapsulant `blockMesh → decomposePar → parallel snappy → screening/HD simpleFoam` en 1 commande |
| **Packaging GitHub** | 16 agents + 5 skills + 4 scripts d'audit exécutables + règles + `CHANGELOG_REX.md` | Nettoyage d'un `README.md` public du plugin + tests unitaires CI sur 3 pièces témoins (méca, surfacique V-blade, conduit) avant `git push` |
