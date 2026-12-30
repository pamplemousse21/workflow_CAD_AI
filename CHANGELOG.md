# Changelog — CAD Engineering Studio

Toutes les évolutions notables de ce plugin Antigravity sont documentées ici.

## [3.3.6] — 2026-12-30
### Fermeture des Angles Morts Post-Certification & Précision Guard/DFA (`hooks/`, `scripts/`, `agents/`)
- **Complétude physique de l'assemblage maître `.sc` & Câblage 3D obligatoire** :
  - `scripts/dfa_fastener_access_auditor.py` + `scripts/run_cad_gates.py` : support de `"assembly_hardware_steps"` au niveau racine du manifeste (propagé aux shards et au cache SHA-256), contrôle présence physique **vis ET écrou** (`MISSING_SCREW_IN_ASSEMBLY_STEP < 15 mm³`), alerte `[WARN]` sur effleurement limite (`0,02 < hit_vol_mm3 ≤ tol_mm3`), et cache SHA-256 **par item `PASS`** même dans un shard partiellement en `VETO`.
  - `agents/cad-expert-dfa-assembly-bom.md` + `agents/cad-workflow-retrospective.md` : **VETO** si une pièce électronique (PCB, LED, servo, moteur, batterie) n'a pas ses **câbles 3D réels** dans `assembly_all_pairs`/`subassembly_sweeps`, ou si l'assemblage maître `.sc` présente des trous/puits vides (vis/écrous/inserts/roulements/axes manquants) ou un écrou borgne sans vue d'accès humain annotée.
- **Anti-Sur-Découpage, Macros Jonctions Assemblées, Non-Régression Avant/Après & Contreventement** :
  - `agents/cad-architecture-change-gate.md`, `agents/cad-expert-zebra-surface.md`, `agents/cad-builder-mechanical.md`, `agents/cad-workflow-retrospective.md` : règle **« 1 Cavité = 1 Découpe Franche »** (VETO si `≥ 3` découpes étagées de largeurs différentes dans une même poche), **macros `3×–5×` sur les jonctions assemblées multi-pièces (`A ↔ B ↔ C`)**, **comparaison côte-à-côte `Original vs Refonte`** obligatoire sur toute reprise d'une CAO de référence, règle **« Zéro Conduit/Tour Flottante (`L/t > 12`) »** (bracing/voiles `≥ 45°`), et préservation des apparences transparentes en composants séparés.
- **Précision Hook `cad_workflow_guard.py` (`T26` — `26/26` PASS)** : `reviewed_hashes` lie chaque invocation `cad-expert-zebra-surface` / Agent #17 au `SHA-256` exact (zéro re-audit redondant sur recopie `.step` identique) et protège `lookup_plan_flags()` contre un `"parts"` non-liste.

## [3.3.5] — 2026-12-30
### Accélération DFA OCCT `×140–200` (Parité B-Rep 100 % Exacte) & Verrous Anti-Contournement (`occt_backend.py`, `dfa_fastener_access_auditor.py`, `run_cad_gates.py v2.2.1`)
- **`scripts/occt_backend.py` (zéro approximation, 10/10 tests de parité exacte vérifiés y compris cavités fermées multi-shells)** :
  - `Shape.isClosed()` : vérifie `sh._shape.Closed()` sur chaque `TopAbs_SHELL` d'un `TopAbs_SOLID` (corrige le bit `Closed()=False` posé par `STEPControl_Reader` sur les solides STEP étanches, activant enfin le maillage accéléré `numpy` sur tous les `.step` SolidCraft).
  - `Shape._disjoint_solids_exact()` : court-circuit exact par théorème de séparation de Jordan-Brouwer (`± 0,60 mm` sur les AABB triangles + sonde 1 sommet/shell `isInside()`), avec translation directe du maillage caché dans `copy()`/`translate()` (`0,01 ms`, zéro remaillage en balayage) — élimine `82–94 %` des appels `BRepAlgoAPI_Common` dans le vide.
  - `Shape.clip_to_bbox()` & pré-découpe ROI exacte dans `Shape.common()` + `SetUseOBB(True)` : exploite l'identité ensembliste `A ∩ B ≡ A ∩ (B ∩ ROI)` avant les booléens sur gros hôtes (`≥ 250` faces), ramenant un appel de `19 663 ms` à `290 ms` (`×68`).
- **`scripts/dfa_fastener_access_auditor.py`** :
  - Pré-découpe ROI une seule fois par balayage (`check_sweep_segment` / `audit_subassembly_sweep`) et éclatement des composés mobiles en solides unitaires : **`> 11 min → 4,6 s` (`×142`)** et **`> 14 min → 4,4 s` (`×200`)** mesurés sur balayages complexes réels.
  - `audit_assembly_all_pairs()` : ignore par défaut les paires intra-composant (`ga == gb`) en mode `components` (sauf `"check_self_pairs": true`), divisant par `> 2` les paires redondantes sur composants multi-solides.
- **`scripts/run_cad_gates.py v2.2.1`** :
  - Validation propre du schéma `print_manufacturing_plan.json` (`"parts"` non-liste → VETO explicite au lieu d'un `TypeError` brut).
  - Anti-contournement `--require-dfa` : `assembly_all_pairs` seul (statique) ne couvre plus une pièce sans `"fastener_free": true` — au moins un vrai `joint` / `subassembly_sweep` / `mechanism_chain` est exigé.

## [3.3.4] — 2026-12-30
### Performance OCCT Pur `×55` & Parallélisme CPU/RAM Dynamique (`occt_backend.py`, `dfm_geometry_auditor.py`, `run_cad_gates.py v2.2.0`)
- **`scripts/occt_backend.py` (`×55` mesuré sur pièces complexes `800+` faces : `> 23 min → 25,6 s` !)** :
  - `distToShape()` : passage de `BRepExtrema_DistShapeShape(s1, s2)` + double `Perform()` (`MINMAX` par défaut) à **`Extrema_ExtFlag_MIN` + `Extrema_ExtAlgo_Tree`** (1 seul `Perform()`).
  - `copy()` / `translate()` / `BoundBox` : copie légère sur `TopoDS_Shape` immuable + translation directe de la `BoundBox` cachée (**`16 000 ms → 0,41 ms` = `×39 000`** sur les balayages DFA) + cache `Solids`/`Faces`/`Volume`/`Area` + court-circuit AABB dans `common()`.
  - `isInside()` : accélérateur par maillage étanche `numpy` (déflexion `0,18 mm`, test distance point-plan `0,28 mm`) avec fallback exact `BRepClass3d_SolidClassifier` près des surfaces (`40/40` parité exacte vérifiée).
- **`scripts/dfm_geometry_auditor.py`** : les faces analytiques découpées par des arêtes `BSplineCurve` sont basculées sur la passe ray-cast dense 5 points (`< 0,5 s`) au lieu de bloquer `distToShape` (`356 ms`/paire).
- **`scripts/run_cad_gates.py v2.2.0`** : cache cryptographique **`SHA-256` par joint DFA** (`.cad_dfa_cache.json`, invalidé au moindre octet modifié sur un `.step`/manifeste/script) + **`smart_default_jobs()`** auto-calibré sur les cœurs CPU (`75 %`, max `12`, jusqu'à `10` shards DFA) et `MemAvailable` (`≥ 4 Go` de marge RAM libre garantie).

## [3.3.3] — 2026-12-30
### Zéro Gel Silencieux & Auto-Bootstrap OCCT Pur (`scripts/occt_backend.py` + `hooks/cad_workflow_guard.py`)
- **Auto-re-exec OCCT transparent (`scripts/occt_backend.py`)** : tout auditeur (`dfa_fastener_access_auditor.py`, `dfm_geometry_auditor.py`, `cots_passport_auditor.py`) lancé via un `python3` standard sans `OCP` se relance automatiquement (`os.execv`) dans `~/.local/share/cad-studio-occt-venv/bin/python` (`$CAD_OCCT_PYTHON`) — plus jamais de `ModuleNotFoundError` ni de chasse à Python.
- **Watchdog anti-gel automatique (`PreToolUse` `overwrite`)** : injecte automatiquement `NotificationTimeoutSeconds` (`180 s` scripts/audits, `600 s` solveurs FEM/CFD/`run_cad_gates.py`) sur toute commande non-daemon sans timeout explicite, afin qu'aucune tâche arrière-plan bloquée ne puisse plus geler une session en silence.
- **Verrous de précision `v3.3.2`** : `is_delivery_package_command()` (zéro faux positif sur `zipfile.ZipFile(..., 'r')` lisant les `.sc` et `zip()`), `is_unsafe_root_find()` (bloque tout `find /` sans `-maxdepth 1..4` sans faux positif sur les textes), blocage `send_message` vers un sous-agent déjà en palier critique (`≥ 115` steps / `250k` tokens). Suite de tests : **25/25 PASS**.

## [3.3.1] — 2026-12-30
### Performance, Auto-Routage Modèle Bidirectionnel & Garde-Fou Contexte Anti-Timeout
- **Auto-routage modèle bidirectionnel (`hooks.json` + `hooks/cad_workflow_guard.py v3.3` + `model:` sur les 17 `agents/*.md`)** :
  - Les `9` auditeurs/vérificateurs (`zebra-surface`, `dfa-assembly-bom`, `architecture-change-gate`, `workflow-retrospective`, `materials-dfm`, `fasteners-hardware`, `sheetmetal-cnc`, `sla-slicing`, `builder-cots`) sont déclarés `model: flash` et routés automatiquement en `flash` par `PreToolUse` `overwrite` (`×5–10` plus rapide) tout en respectant une escalade explicite `Model: "pro"`.
  - Les `7` agents de réflexion/3D/physique (`architect-sketch`, `builder-classA-surface`, `builder-mechanical`, `builder-harness-plumbing`, `expert-fem-thermal`, `expert-aero-cfd`, `redteam-auditor`) restent en `model: inherit` (préserve `Extra High` sans bridage) et sont auto-upgradés en `pro` si la conversation parente tourne en `Low` ou `Flash`.
- **Garde-fou contexte & steps `< 3 ms` (`PreInvocation`, O(1) tail-seek sur `transcript.jsonl`)** :
  - Sous-agents : alerte automatique à `≥ 80` steps / `180k` tokens et `STOP` critique à `≥ 115` steps / `250k` tokens (éradique les tunnels `400+` steps / `500k` tokens).
  - Parent : alerte à `≥ 200k`, `STOP` critique à `≥ 300k` (avant le mur des *stream idle timeouts* `5 min`), rappel `/compact` post-jalon dès qu'une certification complète passe (`0` pièce dirty et `≥ 120k` tokens), et auto-reset sur `CHECKPOINT` / `< 120k`.
  - Correctif race-condition `certified_hashes` empêchant la fenêtre de scan `2 s` de re-marquer `dirty` un `.step` tout juste certifié.
- **Audits Gate 4 en `≤ 6` tours** (`1` script Python consolidé + `1` `read_file` planche contact) & piège `file.insert_step` (`matrix` vs `translate`) documenté dans `cad-builder-mechanical.md`.
- **Suite de tests** : `hooks/test_cad_workflow_guard.py` étendue à **21/21 PASS** (`T18–T21`).

## [3.0.0] — 2026-12-29
### Refonte Majeure — Workflow Lean 17 Agents, 100 % SolidCraft Natif, Master-Body Split, Test-Driven CAD & Anti-Metric-Hacking
- **`rules/AGENTS.md` réécrit en pure constitution / glossaire de gouvernance (`< 4 Ko`, `0` octet tronqué !)** : passage de `22 Ko` (dont `13,6 Ko` tronqués par l'IDE !) à une table de délégation claire + 4 invariants non-négociables. Tout le savoir-faire technique vit désormais exclusivement dans ses agents spécialisés sans doublons ni contradictions.
- **Audit & raffinement des 16 agents existants** : suppression des reliquats FreeCAD/`.FCStd`, des versions obsolètes (`v1.0/v1.6`) et des PDF non sollicités ; intégration de :
  1. **Architecture « 1 Corps Maître → `solid.split` Multi-Corps »** (`cad-builder-classA-surface`, `cad-builder-mechanical`, `cad-architecture-change-gate`) : peaux jointives (`Aile/Élevon/Trappe`, `Boîtier/Capot`) découpées d'un seul volume maître = `0,0000 mm` d'écart garanti ;
  2. **Budget de Simplicité Constructive (`~20–55` features propres) & Construction par 3 Blocs Visuels** (éradique les scripts aveugles de `274` features / `152` esquisses) ;
  3. **Test-Driven CAD natif SolidCraft (`solidcraft-checking` / PR #30076 & `cad-agent`)** : `part_checks.json` écrit AVANT la 3D + `inspect.thickness`, `inspect.holes`, `inspect.interference`, `motion.interference`, `inspect.parameter_sweep`.
- **Nouvel Agent #17 — `agents/cad-workflow-retrospective.md`** : auditeur pré-livraison regard neuf qui inspecte la pièce finale, la timeline et le déroulement juste avant livraison pour bloquer tout bricolage/sur-complexité et identifier la cause racine exacte dans le workflow.
- **`scripts/dfm_geometry_auditor.py` → `v1.8.0` (Intelligent SLA vs FDM)** : en **SLA résine** avec `supports_policy: SUPPORTS_ALLOWED`, les marches internes et plafonds modérés (`≤ 350 mm²`) passent en `WARN` informatif (met fin au *metric-hacking* qui forçait les agents à massacrer des poches rectangulaires propres avec des rampes `45°` crevant la peau !), tout en maintenant `VETO` strict en **FDM (`0` support)** et sur toutes les parois fines / fentes / couteaux / demi-lunes / cavités fermées.

## [2.6.5] — 2026-12-29
### Ajouté — `dfa_fastener_access_auditor.py v1.5.0` : Coaxialité Vis↔Écrou (`≤ 0,5°`, `≤ 0,15 mm`) & Engagement Complet Bague Nylstop
- Ajout automatique dans `scripts/dfa_fastener_access_auditor.py v1.5.0` du contrôle exécutable de coaxialité (`SCREW_NUT_MISALIGNED_ANGLE`, `SCREW_NUT_OFF_AXIS`) et de longueur minimale d'engagement dans l'écrou / bague Nylstop (`SCREW_TOO_SHORT_FOR_NUT`) : impossible désormais qu'une vis penchée (ex. normale peau) rate un écrou vertical ou soit trop courte pour mordre la bague Nylstop !

## [2.6.4] — 2026-12-29
### Ajouté — Micro-Points Visuels d'Itération (`✅ / ❌ / ➡️`)
- Ajout dans `rules/AGENTS.md` et `agents/cad-master-orchestrator.md` de l'obligation d'afficher entre deux checkpoints des **micro-points visuels simples** (1–2 images réelles + 3 lignes : ce qui va / ce qui bloque encore / ce qui justifie l'itération suivante) afin que l'utilisateur suive chaque itération en direct sans jamais subir de tunnel aveugle.

## [2.6.3] — 2026-12-28
### Ajouté — Squelette Maître 3 Vues d'Intégration Complète (*Top-Down Packaging Master Sketches*)
- Mise à jour de `rules/AGENTS.md` et `agents/cad-architect-sketch.md` : avant toute opération 3D, les 3 esquisses maîtresses orthogonales (`Dessus`, `Côté/Coupe`, `Face`) doivent intégrer en géométrie de construction **toutes les contraintes réelles dès le départ** (enveloppes composants internes, courses balayées mécaniques, décalage `t_min` peau mini, zones précises de gonflement/dégagement, axes de vis + couloirs tournevis `Ø 6` jusqu'à l'air libre, et pentes `45°` d'imprimabilité), validées visuellement au **Checkpoint 1** pour éliminer les retouches intermédiaires en 3D.

## [2.6.2] — 2026-12-28
### Ajouté — Checkpoints Visuels Progressifs Utilisateur Obligatoires (Human-in-the-Loop, Zéro Tunnel Long)
- Gravure dans `rules/AGENTS.md` et `agents/cad-master-orchestrator.md` de **3 points d'arrêt visuels obligatoires** sur toute nouvelle pièce ou refonte (100 % générique) :
  1. **Checkpoint 1 (Esquisses Maîtresses SolidCraft)** : captures des esquisses maîtresses + implantation composants montrées à l'utilisateur pour `GO / Recadrage` avant la 3D lourde ;
  2. **Checkpoint 2 (Volume Brut / Peau Principale)** : vues brillant/profil/3/4 de la forme extérieure nue avant de creuser les poches, vis et finitions ;
  3. **Checkpoint 3 (Livraison Certifiée)** : après `run_cad_gates.py v2.0.0 --require-dfa --require-reviews` = `EXIT 0`.

## [2.6.1] — 2026-12-28
### Modifié — 100 % SolidCraft MCP Natif (Suppression Totale de FreeCAD en Modélisation CAO)
- **Suppression complète du fallback FreeCAD** dans `rules/AGENTS.md`, `agents/cad-builder-classA-surface.md`, `agents/cad-builder-mechanical.md`, `agents/cad-builder-cots.md`, `agents/cad-architect-sketch.md`, `agents/cad-master-orchestrator.md`, `agents/cad-redteam-auditor.md`, `agents/cad-expert-zebra-surface.md`, `agents/cad-expert-aero-cfd.md`, `skills/cad-engineering-pipeline/SKILL.md` et `skills/cad-cots-reconstruction/SKILL.md`.
- **Modélisation 100 % SolidCraft Native obligatoire** : toutes les pièces, esquisses maîtresses (`0 Fix / 0 DOF`), assemblages et surfaces Class-A continues `G1/G2/G3` (`sketch.spline` + `surface.loft` / `solid.loft` avec `rails` et `continuity: ["g2", "g2"]`, `surface.sweep`) doivent être construits nativement dans SolidCraft (timeline paramétrique `.sc` complète) — **VETO Red-Team immédiat** sur toute pièce modélisée dans FreeCAD. *(Les scripts lecture seule `dfm_geometry_auditor.py` / `dfa_fastener_access_auditor.py` et les solveurs `gmsh`/`ccx` restent uniquement des outils externes d'audit sur les `.step` exportés par SolidCraft.)*

## [2.6.0] — 2026-12-28
### Ajouté — Verrouillage Générique Non-Contournable (`run_cad_gates.py v2.0.0` + `dfa_fastener_access_auditor.py v1.4.0` + Loi #0 ter Universelle)
- **`scripts/run_cad_gates.py` → `v2.0.0` (100 % générique, zéro flag spécifique domaine)** :
  1. **Fermeture de la faille `PASS` silencieux en Gate 2 (DFA)** : avec `--require-dfa`, toute pièce auditée (hors `"fastener_free": true` explicite dans le plan) qui possède `0` entrée dans `dfa_joints_manifest.json` déclenche immédiatement `EXIT 2 (UNCOVERED_DFA_PART)`.
  2. **Nouvelle Porte `[GATE 4/4] Independent Review & Anti-Patch Ledger (--require-reviews)`** : vérifie `<projet>/cad_review_ledger.json` lié au **hash `SHA-256` exact** de chaque `.step` courant (impossible de réutiliser un reçu périmé !) :
     - `change_gate` (`cad-architecture-change-gate` Porte A + B : cause racine non-patch, reconstruction depuis la base, alignement cinématique `0°` biais ou justification explicite) ;
     - `visual_surface` (`cad-expert-zebra-surface` 6 vues brillant/Zébrure + rendus cités ; ignoré uniquement si `"internal_hidden": true`) ;
     - `independent_dfa` (`cad-expert-dfa-assembly-bom`, **agent distinct du bâtisseur** — interdit l'auto-validation ; ignoré uniquement si `"fastener_free": true`).
- **`scripts/dfa_fastener_access_auditor.py` → `v1.4.0`** :
  - **Couloir tournevis/clé Allen étendu jusqu'à l'air libre extérieur** (`max(80 mm, bbox_escape_distance + 25 mm)`) pour bloquer définitivement toute vis enterrée dans une cavité borgne ;
  - Spécification `screw` exigée par défaut sur chaque joint (sauf `"screw_free_pin": true` explicite).
- **Loi #0 ter (3 Réflexes Universels Génériques)** gravée dans `rules/AGENTS.md`, `agents/cad-architecture-change-gate.md` et `agents/cad-master-orchestrator.md` : **Zéro Cache-Misère (cause racine avant toute bosse/cache)**, **Alignement Cinématique Universel (`0°` biais par défaut)** et **Accès Outil en Cavité (vis dans l'axe d'ouverture ou cadre amovible)**.

## [2.5.1] — 2026-12-23
### Ajouté — Loi Universelle Anti-Collision `ALL-PAIRS` (`N×(N-1)/2`) sur TOUT Assemblage Statique & Mouvant (`dfa_fastener_access_auditor.py v1.3.0`)
- Ajout du contrôle exhaustif **`assembly_all_pairs`** dans `scripts/dfa_fastener_access_auditor.py v1.3.0` + `scripts/run_cad_gates.py` + `rules/AGENTS.md` : vérifie automatiquement **TOUTES les `N×(N-1)/2` paires de solides distincts** dans n'importe quel assemblage statique ou pose cinématique mouvante (`EXIT 2 VETO` dès `> 0,05 mm³` sur 2 pièces distinctes hors filetage nominal explicitement déclaré — zéro angle mort, interdiction de fusionner avant contrôle !).

## [2.5.0] — 2026-12-23
### Ajouté — Audit Structurel Anti-Tringleries Factices : `dfa_fastener_access_auditor.py v1.2.0` (`already_installed_steps` + `subassembly_sweeps` + `mechanism_chains` Pair-à-Pair) & Loi « Zéro Mécanisme / Quincaillerie Factice »
- **Montée de version `scripts/dfa_fastener_access_auditor.py` → `v1.2.0`** :
  1. **`already_installed_steps`** : évalue les couloirs d'insertion écrous/doigts et les couloirs tournevis **avec tous les voisins déjà posés à l'étape `k`** (éradique les impasses « poule et œuf » type écrou caché derrière un profilé alu une fois la coque enfilée !).
  2. **`subassembly_sweeps`** : balaie en 3D B-Rep l'insertion/extraction complète d'un sous-ensemble entier (ex. plateau technique coulissant, servo KST) contre tous ses voisins déjà montés (`0,000 mm³`).
  3. **`mechanism_chains`** : vérifie les **collisions B-Rep pair-à-pair ENTRE chaque maillon d'un mécanisme** (`Palonnier × CorpsChape`, `Chape × Guignol`, `Bras × Tige`, `Vis × Bras`) sur l'articulation réelle — empêche définitivement un cylindre de rotule factice de traverser un palonnier !
- **Loi « Zéro Tringlerie / Quincaillerie Mécanique Factice »** gravée dans `rules/AGENTS.md`, `agents/cad-builder-cots.md`, `agents/cad-expert-fasteners-hardware.md`, `scripts/run_cad_gates.py` : palonniers 25T, chapes à rotule (`ball-links`), tiges filetées, contre-écrous et vis de rotule passent obligatoirement par `cad-builder-cots` + `cad-expert-fasteners-hardware` (références EN STOCK, vraies photos, 3D HQ avec empilement axial réel zéro-clipping, `cots_passport_auditor.py EXIT 0`).

## [2.4.0] — 2026-12-23
### Ajouté — Protocole Universel « Zéro Raccourci » (Création ET Correctif Incrémental) + Runner Unifié `scripts/run_cad_gates.py`
- **Nouveau runner unique non-contournable `scripts/run_cad_gates.py`** : une seule commande (`--project <projet> [--parts ...] --require-dfa`) enchaînant automatiquement **Gate 1 `DFM v1.7.0 --plan`** + **Gate 2 `dfa_fastener_access_auditor.py` (écrou présent + insertion balayée + couloir doigt/outil + anti-arrachement `d_insert ⟂ d_pull`)** + **Gate 3 `cots_passport_auditor.py`**, renvoyant `EXIT 0` uniquement si `100 %` des verrous passent (impossible d'oublier un auditeur sur une retouche rapide !).
- **Loi « Zéro Raccourci sur Modification / Correctif Incrémental »** gravée dans `agents/cad-master-orchestrator.md`, `skills/cad-engineering-pipeline/SKILL.md`, `agents/cad-builder-mechanical.md` et `agents/cad-builder-classA-surface.md` : même rigueur en 4 verrous bloquants (Triage Amont + `run_cad_gates.py EXIT 0` + Revue Contradictoire VETO ciblée par impact + Coupes inter-modules `read_file`) qu'on conçoive une pièce de zéro OU qu'on fasse une correction incrémentale.

## [2.3.0] — 2026-12-23
### Ajouté — Auditeur Exécutable DFA `scripts/dfa_fastener_access_auditor.py v1.0.0` (Zéro « Bateau dans la Bouteille », Loi Anti-Arrachement `d_insert ⟂ d_pull` & Zéro Écrou Oublié)
- **Nouvel auditeur exécutable générique `scripts/dfa_fastener_access_auditor.py` (`EXIT 0 = PASS` / `EXIT 2 = VETO BLOQUANT`)** câblé en verrou obligatoire dans `rules/AGENTS.md`, `cad-expert-dfa-assembly-bom`, `cad-architecture-change-gate` (Porte B — **y compris sur toute modif incrémentale !**) et `cad-redteam-auditor` :
  1. **Zéro Écrou Oublié (`MISSING_NUT_IN_ASSEMBLY_STEP`)** : vérifie dans les STEP d'assemblage qu'un véritable solide écrou existe bien au siège de chaque vis structurelle (hors taraudage métal direct).
  2. **Zéro « Bateau dans la Bouteille » (`SHIP_IN_A_BOTTLE_NUT` + `BLOCKED_FINGER_TOOL_CORRIDOR`)** : balaie continûment (pas de `1 mm`) chaque écrou prisonnier de son siège jusqu'à l'air libre extérieur (`BBox + 25 mm`) ET vérifie un couloir libre doigt/pince/tournevis (`Ø 10–14 mm × L ≥ 25 mm`) devant la bouche de la poche — **VETO immédiat si un mur bloque à `1 mm` devant l'entrée !**
  3. **Loi d'Orthogonalité Anti-Arrachement (`OPEN_END_PULLOUT_VETO`, `d_insert ⟂ d_pull`)** : translate les écrous/liaisons verrouillés de `+1 mm` et `+2 mm` selon chaque axe de traction / démontage / poussée moteur (`pull_dirs`) et exige une **butée matérielle franche (`≥ 8 mm³` de matière bloquante)** — **VETO immédiat si une poche ouverte dans l'axe de traction laisse l'écrou et la pièce s'arracher librement !**

## [2.2.0] — 2026-12-23
### Ajouté — `dfm_geometry_auditor.py v1.7.0` (Anti-Marches en Surplomb + `--plan`), Registre Amont `print_manufacturing_plan.json` (Trade-Off Macro R1), Trappes `1-Plat / 1-V`, Joint G1 Contournant Vis/Gaines & Loi Zéro Clip Mobile
- **Montée de version `scripts/dfm_geometry_auditor.py` → `v1.7.0`** :
  - **Option `--plan <print_manufacturing_plan.json>` (Single Source of Truth)** : résout automatiquement `process`, `build_axis`, `supports_policy` et `allow_knife_slivers` pour chaque pièce et pose un **`EXIT 2 (VETO)`** sur toute pièce non enregistrée dans le plan de fabrication.
  - **Nouveau Check #6 `audit_abrupt_planar_overhangs()`** : scanne les faces planes exactes OCCT hors plateau (`proj > z_min + 0,8 mm`) et pose un **`EXIT 2 (VETO)`** immédiat sur toute marche/bossage/palier démarrant brutalement dans le vide (`≥ 65°` sur `≥ 6 mm²`, ou `≥ 52°` sur `≥ 25 mm²` selon le `build_axis` officiel).
- **Trade-Off d'Orientation Macro en Phase 1 / Jalon R1 (`cad-architect-sketch`, `cad-expert-materials-dfm`, `cad-expert-sla-slicing`, `cad-redteam-auditor`, `cad-master-orchestrator`, `cad-engineering-pipeline`)** :
  - Obligation de figer `<projet>/print_manufacturing_plan.json` dès la Phase 1 / R1 **avant** toute modélisation de bossages internes, avec **comparaison obligatoire des orientations candidates** (`+X` vs `-X` vs `+Z`...) sur l'enveloppe macro seule (anti-biais circulaire).
  - **Règle Trappes Verticales `1-Plat (côté plateau) / 1-V ≥ 45° (côté haut)`** : bannit les trappes à double V (`<==>`) au profit d'une base plate posée à plat sur le plateau + 1 seul chevron V auto-porteur à l'opposé.
  - **Bossages Internes** : montée progressive `≤ 44°` depuis la peau OU support sacrificiel explicitement conçu en CAO (zéro surprise au slicer).
- **Étanchéité & Fermetures (`skills/cad-seal-gasket-design/SKILL.md`, `rules/AGENTS.md`)** :
  - Codification de l'ouverture maximale circulaire + **rigole de joint analytique continue G1/G2 contournant localement chaque vis et gaine** (interdiction formelle des cols polygonaux facettés étranglant l'ouverture).
- **DFA Assemblage Humain (`agents/cad-expert-dfa-assembly-bom.md`)** :
  - **Loi Zéro Clip / Barrette Mobile Flottante en Glissière Aveugle** : intégrer les noyaux/poches d'écrous monolithiquement dans la coque ou via tenons solidaires du tronçon adjacent pour éliminer toute pièce libre impossible à aligner.

## [2.1.0] — 2026-12-22
### Ajouté — Porte 0 Bloquante Câblage & Fluides (Manuels Constructeurs + Schéma TDA Validé Utilisateur avant toute CAO 3D)
- **Nouvelle règle `00. PORTE 0 BLOQUANTE`** gravée dans `agents/cad-builder-harness-plumbing.md` et câblée en étape bloquante **`P0W`** dans `skills/cad-engineering-pipeline/SKILL.md` et `README.md` :
  1. **Fouille & Lecture 100 % Manuels Constructeurs (Locaux + Web)** : obligation d'inspecter tous les manuels PDF présents dans le projet et les photos matérielles utilisateur avant toute CAO 3D (liste complète des boîtiers intermédiaires physiques type ECU/PCU/Hub, nombre exact de câbles/durites par organe, matrice tension/courant/niveaux logiques `3,3 V` vs `5 V`, broches `+5 V` à isoler).
  2. **Schéma d'Architecture TDA Visuel Superposé (`01 Électrique` au-dessus de `02 Hydraulique / Air`)** : esthétique industrielle sobre, règle stricte **« 1 fil = 1 signal »**, planarité topologique (`0` croisement évitable), vraies photos de composants, exportable en **PDF A3 vectoriel + HTML autonome** (`var(--token, #fallback)`).
  3. **STOP & Validation Utilisateur (`GO ARCHI TDA`)** obligatoire sur *« qui est branché à quoi, par où, avec quel connecteur et quelle tension »* avant de lancer la Co-Conception 2A et le routage 3D.

## [2.0.0] — 2026-12-20
### Refonte Gouvernance Multi-Métiers — Agent #16 `cad-architecture-change-gate` (Gardien Amont Anti-Patch) + `dfm_geometry_auditor.py v1.6.0` + Co-Conception 2A + Loi Anti-Origami
- **Nouvel Agent #16 `agents/cad-architecture-change-gate.md` (Gardien Amont Triage de Modification & Anti-Patch Multi-Métiers)** :
  - **Porte A (Pré-Modif)** : intercepte **AVANT** toute écriture de code/CAO/routage/tôlerie/slicing chaque demande de modif ou retour VETO, vérifie la dette technique et les impacts croisés, et émet un ticket contraignant **`GO-RACINE`** (édition Master Sketch / paramètres), **`GO-REFONTE`** (feuille blanche obligatoire, interdiction de patcher le vieux script) ou **`STOP-REMONTER-ARCHI`** (problème à résoudre un cran plus haut dans l'architecture !).
  - **Porte B (Post-Modif / Contrôle Diff)** : audite le diff produit par le bâtisseur et pose un **`VETO ANTI-PATCH`** immédiat s'il a greffé un `.fuse()`/`.cut()` de rattrapage ou contourné un `EXIT 2` DFM.
- **Loi Fondamentale #0 généralisée à TOUS les métiers** (`rules/AGENTS.md`, `cad-master-orchestrator`, `cad-engineering-pipeline`, `cad-builder-mechanical`, `cad-builder-classA-surface`, `cad-builder-harness-plumbing`, `cad-expert-sla-slicing`, `cad-expert-sheetmetal-cnc`, `cad-expert-dfa-assembly-bom`, `cad-expert-materials-dfm`, `cad-redteam-auditor`) :
  - **Étape 2A Co-Conception Amont Obligatoire Méca ↔ Câblage/Plomberie** (*Fluides, Air & Connecteurs d'Abord* + contrat Keep-Out 3D amont) ;
  - **Loi Anti-Origami** (pièces franches massives `≥ 3–4 mm`, imprimables à plat sans support) & **Fixations Normales à la Peau Courbe (*Skin-Normal Fasteners*)** ;
  - **Interdiction absolue de l'excuse « P1 hérité »** (`dfm_geometry_auditor.py EXIT 2` = VETO bloquant strict) et **vues axiales `+X / -X` + coupe longitudinale `Y = 0` obligatoires** sur toute pièce creuse ou conduit.
- **Montée de version `scripts/dfm_geometry_auditor.py` → `v1.6.0`** (100 % générique, hybride B-Rep + lancer de rayons maillage vectorisé NumPy) :
  - Détecte désormais automatiquement les **micro-fentes d'air flottantes (`< 0,80 mm`)**, les **coins-rasoirs solides & pincements booléens aigus (`< 22°`)**, les **ailettes/lèvres fines par sonde rayon interne**, et les **cavités internes scellées (`len(Shells) > 1`)**.

## [1.9.0] — 2026-12-18
### Ajouté — Nouvel Agent #15 `cad-expert-dfa-assembly-bom` (VETO #8 Assemblage Humain DFA & Optimisation BOM) + Règle Stricte d'Imprimabilité Verticale des Trappes
- **Nouvel agent #15 `agents/cad-expert-dfa-assembly-bom.md` (VETO #8)** :
  - **Simulation de la gamme d'assemblage humain pas-à-pas (`Étape 1 → Étape N`)** : trajectoires d'insertion réelles, accès clé Allen / doigts pour chaque vis & écrou, **zéro impasse « poule et œuf »**, mou de câbles (`15–25 mm`) vérifié avant fermeture et **ergonomie des passe-câbles pratiques** (goulottes ouvertes/clipsables).
  - **Audit de maintenabilité terrain** : temps et nombre de vis pour remplacer unitairement tout composant critique sans démontage destructif.
  - **Passe globale de simplification d'architecture & optimisation BOM** : consolidation/découpage intelligent des pièces, réduction du nombre de SKUs visserie/quincaillerie, chiffrage des gains (`g`, `€`, `SKUs`, `supports`) en priorités `P0 / P1 / P2`.
- **Durcissement Imprimabilité Globale & Trappes Verticales Auto-Porteuses** (`rules/AGENTS.md`, `cad-expert-materials-dfm`, `cad-expert-sla-slicing`, `cad-redteam-auditor`) :
  - Interdiction des grands aplats horizontaux évitables (`> 70°`) et des trappes courbes complexes difficiles à imprimer : privilégier des **extrémités de trappes/découpes en chevron/ogive `≥ 45°`** et feuillures biseautées `≥ 45°` pour une impression verticale fiable (`0` grand aplat, supports minimaux, taux de réussite `≥ 98 %`).
  - Tableau d'audit d'imprimabilité complet (`note /10`, orientation, `flat_ceiling`, risque ventouse, supports) exigé sur `100 %` des pièces imprimées.

## [1.8.0] — 2026-12-18
### Refonte Architecturale — Agent #14 `cad-builder-cots` & Auditeur Exécutable Anti-Hallucination `scripts/cots_passport_auditor.py`
- **Séparation stricte des responsabilités (ZÉRO COTS improvisé de mémoire lors de l'intégration)** :
  - **Nouvel agent #14 `agents/cad-builder-cots.md`** : seul spécialiste dédié à l'enquête Internet, au téléchargement et à l'inspection `read_file` des vraies photos constructeur, à la reconstruction CAO 3D HQ fidèle, à la planche Side-by-Side `Vraie Photo ↔ 3D HQ` et à la signature du passeport dans `cots_manifest.json` (protocole d'arrêt honnête si page bloquée ou introuvable : ne JAMAIS deviner).
  - **Nouvelle règle globale `§ 2 bis` dans `rules/AGENTS.md`** appliquée automatiquement aux 14 agents + **Porte « Passeport COTS Obligatoire Avant Intégration »** gravée dans `cad-builder-harness-plumbing`, `cad-builder-mechanical` et `cad-builder-classA-surface` (interdiction absolue pour un intégrateur d'improviser un composant commercial de mémoire).
  - **Nouvelle Phase 1 bis** dans `cad-master-orchestrator` et `cad-engineering-pipeline` (création/certification de la bibliothèque COTS AVANT toute intégration 3D).
- **Nouvel auditeur exécutable générique `scripts/cots_passport_auditor.py` (`EXIT 0 = PASS` / `EXIT 2 = VETO BLOQUANT`)** :
  - Scanne `100 %` des `.step` du dossier COTS (interdiction de tout `.step` orphelin non déclaré).
  - Vérifie sur disque les URLs Internet publiques vérifiées (`source_urls`), les magic bytes/dimensions/tailles réelles de `real_photo_path` (`≥ 5 Ko`, `≥ 200×200`) et de `side_by_side_path` (`≥ 15 Ko`, `≥ 600×300`, SHA256 strictement distinct anti-triche), ainsi que la **Bounding Box 3D B-Rep OCCT exacte (`--check-bbox` via `freecadcmd`)** face aux cotes constructeur officielles `spec_bbox_mm` !
  - Câblé en porte bloquante obligatoire aux jalons **Red-Team R2, R3 et R4** (`cad-redteam-auditor`).

## [1.7.1] — 2026-12-18
### Renforcé — Porte Bloquante Anti-Hallucination COTS (`cad-cots-reconstruction` + Red-Team)
- **VETO BLOQUANT Anti-Hallucination COTS** : interdiction absolue de modéliser un composant COTS de mémoire ou sur simple texte ; obligation d'inspecter au moins **1 vraie photo produit réelle** via `read_file` avant toute géométrie et de livrer un **Side-by-Side `Vraie Photo ↔ 3D HQ`** vérifié en revue Red-Team R2.

## [1.7.0] — 2026-12-18
### Ajouté — Nouveau Skill `cad-mechanical-patterns` & Loi Fondamentale #0 de Refonte Globale de la Forme
- **Loi Fondamentale #0 (*Shape-First Re-Architecture*, Zéro Patch Local)** gravée dans `rules/AGENTS.md`, `cad-master-orchestrator`, `cad-architect-sketch`, `cad-builder-mechanical`, `cad-builder-classA-surface` et `cad-redteam-auditor` : dès qu'une modification ou un VETO impose un changement de *shape*, **assumer le changement de forme et reprendre la conception dans son ensemble** (interdiction absolue des verrues locales, vis penchées et patchs sur une ancienne forme).
- **Nouveau skill générique `skills/cad-mechanical-patterns/SKILL.md`** : matrice complète par typologie de problème mécanique (« Atelier-First », capacité machine réelle CNC 2D / 3D print, règle du fusible remplaçable sur grosses pièces, rainures T inversé sans cloison papier, quincaillerie EN STOCK d'abord).
- **Accélération 10×** de `scripts/dfm_geometry_auditor.py` (pré-filtrage AABB numpy vectorisé + gestion native `--build-axis -X`).

## [1.6.0] — 2026-12-18
### Ajouté — Nouvel Agent #13 `cad-expert-fasteners-hardware` (VETO #7 Visserie Cergy-Vis, Joncs Fibre Leroy Merlin & CAO 3D ISO/DIN HQ)
- **Nouvel agent spécialisé `cad-expert-fasteners-hardware`** (13e agent de l'équipe) :
  - **Sourcing réel EN STOCK obligatoire** : **Cergy-Vis (`cergy-vis.fr`)** pour 100 % de la visserie/écrous/rondelles/tiges/goupilles ET **Leroy Merlin (`leroymerlin.fr`)** (ou fournisseur composite/métal FR) pour les **joncs/tubes fibre de verre ou carbone & profilés alu U** — avec SKU / code article exact, statut stock, conditionnement, prix et lien direct (zéro longueur introuvable ni référence inventée).
  - **BOM incrémentale vivante** (`BOM_Quincaillerie_Visserie_Tubes.{json,md,csv}`) maintenue au fur et à mesure du projet.
  - **Rationalisation & ingénierie visserie** : harmonisation des longueurs/diamètres, convention rigoureuse `L` incluant tête (`DIN 7991`) vs sous tête (`DIN 912`/`ISO 7380`), engagement `≥ 1,5 D` en Alu 7075, `DIN 980` tout-métal obligatoire au-delà de `120 °C`, rondelles anti-matage polymère.
  - **Reconstruction CAO 3D Haute Fidélité Normée ISO/DIN** : génère des `.step` unitaires exacts pour chaque référence achetée (vraie empreinte 6 pans creux `s × t`, chanfreins `30°/45°`, bague polyamide Nylstop distincte, alésages noyau) + planche catalogue visuelle.

## [1.5.2] — 2026-12-18
### Ajouté — Outil Générique de Détection Automatique DFM 3D (`scripts/dfm_geometry_auditor.py`)
- **Nouvel auditeur géométrique B-Rep générique & agnostique (`scripts/dfm_geometry_auditor.py`)** exécutable en 1 commande via FreeCAD CLI (`freecadcmd`) sans aucune dépendance externe :
  1. **Détection aveugle des cloisons/ponts « feuille de papier »** (`t < 2,0 mm` FDM / `< 1,8 mm` SLA / `< 1,5 mm` CNC) par distance OCCT exacte entre toutes les paires de faces non-adjacentes opposées + preuve géométrique `solid.isInside(midpoint)` (distingue à 100 % les vraies cloisons fines des jeux d'air, chanfreins et bords de fuite !).
  2. **Détection automatique des trous/lamages en demi-lune** (`span < 340°`) mordant un plan de joint, une arête ou un congé courbe (surfaces cylindriques/coniques concaves).
  3. **Détection automatique des balafres/cratères obliques tangentiels** sur peaux courbes (`rim_skew / D > 0,45`).
  4. **Scan `100 %` faces internes + externes des surplombs d'impression** (`> 45°` et plafonds plats flottants `> 70°` sur l'axe d'impression choisi).
  5. **Sorties automatiques** : rapport JSON, code retour `0 = PASS / 2 = VETO BLOQUANT`, et **carte PNG 3 vues + récapitulatif pointant en rouge les coordonnées exactes `(X, Y, Z)` de chaque défaut**.
- Intégré comme **porte bloquante obligatoire** dans `rules/AGENTS.md`, `cad-expert-materials-dfm`, `cad-builder-mechanical`, `cad-builder-classA-surface` et `cad-redteam-auditor`.

## [1.5.1] — 2026-12-18
### Ajouté / Renforcé
- **Loi « Zéro Cloison Papier & Zéro Morsure de Vis »** (`rules/AGENTS.md`, `cad-expert-materials-dfm`, `cad-builder-mechanical`, `cad-builder-classA-surface`, `cad-redteam-auditor`) :
  - Épaisseur locale minimale stricte **`t_min ≥ 2,0 mm` FDM / `≥ 1,8 mm` SLA / `≥ 1,5 mm` CNC** entre **tout** perçage, lamage, fraisage, poche d'écrou ou mortaise et toute cavité adjacente, plan de joint ou peau externe — vérifiée numériquement (`distToShape` OCCT + coupes cotées par l'axe des vis). **VETO BLOQUANT** sur toute cloison « feuille de papier » `< 1,5 mm`.
  - **Zéro trou en demi-lune / balafre tangentielle / tête saillante** : exigence d'une couronne fermée continue `360°` (`≥ 2,0 mm` du bord/plan de joint) sur peau intacte et têtes affleurantes (`DIN 7991` `90°`).
  - **Anti-empilement en zone mince (`< 18 mm`)** : remplacement de l'empilement `CHC + mortaise + Nylstop` par des **clavettes métalliques CNC taraudées directement (+ frein-filet)** + vis fraisées affleurantes `DIN 7991`.

## [1.5.0] — 2026-12-18
### Ajouté
- **Nouvel agent #12 `cad-builder-harness-plumbing`** (VETO Routage) : modélisation 3D complète des faisceaux électriques, durites fluides et gros connecteurs, inventaire factures/datasheets obligatoire, **dévissage/suppression des raccords OEM remplacés** dans les STEP COTS, raccords 3D HQ à **alésages push-in creux** (profondeur d'insertion réelle), **durites creuses coaxialement emmanchées avec évasement réaliste sur tétine + fil frein** (zéro durite flottante !), rayons de courbure `R_min` anti-kinking, enfilage « connecteur d'abord » et macros visuelles obligatoires de chaque raccordement.
- **Nouveau skill `cad-cots-reconstruction`** : reconstruction CAO 3D haute fidélité de composants du commerce (`0 Fix / 0 DOF`, datasheets + photos multi-angles + zones de sortie câbles/connecteurs).
- **Nouveau skill `cad-seal-gasket-design`** : étanchéité par joint continu en rigole 360° G1/G2, compression maîtrisée par butée mécanique franche, taux de remplissage anti-blocage hydraulique (`≤ 85 %` élastomère plein / `≤ 92 %` mousse) et fermetures optiques/Plexiglas directes sans bague inutile.
- **Audit d'Isostatisme & Rétention 6-DDL (`0 DOF` par pièce)** dans `cad-expert-materials-dfm`, `cad-redteam-auditor` et `AGENTS.md` : preuve explicite du blocage mécanique des `6` degrés de liberté sur chaque pièce non-mobile (ailes, pods, cônes/spinners, capots, trappes, ailerons, patins) — VETO immédiat sur toute pièce libre sur `≥ 1` axe.
- **Simulation Cinématique Multi-Positions Obligatoire** (`≥ 5–7` positions de butée à butée, résolution 3D exacte `R-S-S-R` / angles de transmission `60°–120°`, `0,000 mm³` collision volume balayé) — VETO sur tout mécanisme factice ou figé.
- **Scan Intégral `100 %` des Faces (Internes + Externes)** sur l'axe d'impression réel + inspection visuelle interne obligatoire dans `cad-expert-materials-dfm` et `cad-builder-classA-surface` (VETO immédiat sur tout patch plat interne flottant dans le vide ou contour facetté/Runge).
- **Conception Sans Support par Défaut (FDM & SLA)** + consolidation pièces + garde-fous anti-ligaments fragiles (`≥ 8–10 mm`, `L/e ≤ 10`), Loi Class-A #8 « Zéro-Bosse / Zéro-Runge » (`C²` Smootherstep + vue rasante isolée), Loi #9 (zéro angle droit, zéro trou carré brut, finitions coiffantes, non-régression `Vn → Vn+1`), et accélération CFD/FEM (`symétrie Y ≥ 0`, coarse-to-fine, Multigrille V-cycle, RAM libre `≥ 15 %`).

## [1.2.0] — 2026-12-17
### Ajouté
- Packaging GitHub portable prêt à installer en 1 commande (`install.sh` Linux/macOS, `install.ps1` Windows PowerShell).
- Configuration MCP portable (`mcp_config.json` via `solidcraft-cli` dans `PATH`) + exemples multi-OS (`mcp_config.example.json`).
- Logo vectoriel officiel du plugin (`assets/logo.svg`) et métadonnées complètes (`author`, `homepage`, `repository`) dans `plugin.json`.
- Documentation complète d'installation, d'orchestration multi-agents avec Antigravity / Gemini 4 Neon et de maintenance Git.

## [1.1.0] — 2026-12-16
### Ajouté
- Ajout de l'expert VETO #5 `cad-expert-sheetmetal-cnc` (découpe CNC/laser 2D, pliage atelier maison, flambement `b/t`, isostatisme de serrage, visserie HT `DIN 980`, développés DXF).
- Renforcement de la règle Master Sketches sans point `Fix` (zéro coordonnée d'expression dans les points, contraintes géométriques maximisées, cotes fonctionnelles minimales).
- Renforcement des règles surfaciques « Surface-First » pour les entrées d'air et pièges à couche limite.

## [1.0.0] — 2026-12-15
### Ajouté
- Première version complète du plugin Antigravity `cad-engineering-studio` (orchestrateur maître, Red-Team R1–R4, architecte sketch, 2 bâtisseurs 3D, experts VETO Zébrure / CFD / FEM / Matériaux-DFM / SLA Slicing, 2 skills et `rules/AGENTS.md`).
