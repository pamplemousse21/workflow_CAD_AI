# CHANGELOG & REX — CAD Engineering Studio (Amélioration Continue Générique)

Ce journal consolide les **retours d'expérience (REX) terrain réels** transformés en **règles génériques, garde-fous exécutables et matrices de décision** directement intégrés dans le plugin (100 % agnostiques de tout projet spécifique — prêts pour versionnement GitHub).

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
