# CAD Engineering Studio — Plugin Antigravity (`v3.1` · SolidCraft MCP + 17 Agents + Runtime Hooks)

> **Équipe industrielle autonome de 17 agents CAO / Gardien Anti-Patch Amont / Aéro / Mécanique / COTS Anti-Hallucination / DFA Assemblage Humain & Optimiseur BOM / Câblage-Plomberie / Tôlerie-CNC / Visserie EN STOCK / FEM / CFD / Impression 3D / Rétrospective Qualité #17**, conçue pour **[Antigravity](https://antigravity.google/)** (optimisée pour **Gemini 4 Neon**) et pilotant **SolidCraft** en **100 % Natif via MCP** (zéro modélisation FreeCAD), avec **verrouillage runtime non-contournable (`hooks.json` + `hooks/cad_workflow_guard.py`)**, **runner unifié `run_cad_gates.py v2.1.0`** (mode complet + `--fast-track` retouche locale), **auditeurs lecture seule COTS, DFM `v1.8.1` & DFA `v1.5.0`**, **Gmsh + CalculiX (FEM)**, **OpenFOAM (CFD)** et **Lychee Slicer (SLA)**.

---

## Pourquoi ce plugin ?

Concevoir une pièce mécanique ou aéronautique exploitable avec une IA échoue presque toujours pour les mêmes raisons : bricolage « patch sur patch », esquisses sur-verrouillées impossibles à éditer, murs trop fins, collisions cachées, simulations fictives ou pièces impossibles à imprimer/plier.

**CAD Engineering Studio** transforme Antigravity en un véritable **bureau d'études structuré avec gouvernance contradictoire (VETO)** :

1. **PRD + Paramètres Maîtres + Master Sketches pérennes** (`0 DOF`, **zéro punaise rouge `Fix`**, contraintes géométriques maximisées) avant la moindre extrusion 3D.
2. **Construction 3D paramétrique propre** dans SolidCraft (timeline éditable, nommage topologique persistant, contrôle visuel multi-angles).
3. **8 Experts VETO indépendants** qui auditent la géométrie 3D **réelle** (jamais un modèle analytique triché) et bloquent la livraison tant qu'il reste un seul défaut.
4. **Auditeur Red-Team indépendant (Jalons R1 → R4)** qui recadre l'équipe, vérifie l'absence de régression entre disciplines et garantit l'hygiène système (`≥ 15 %` de RAM libre).
5. **Boucle corrective récursive** jusqu'à `0 VETO`, suivie de la préparation fabrication (SLA/FDM/CNC-DXF) et du dossier complet (PDF + ZIP STEP).

---

## Architecture du pipeline (17 Agents + Verrou Runtime `hooks.json`)

```mermaid
flowchart TD
    U["Demande Utilisateur"] --> M["cad-master-orchestrator"]
    M --> P1["Phase 1 : cad-architect-sketch<br/>PRD + Paramètres + Master Sketches (0 Fix) + print_manufacturing_plan.json"]
    P1 --> R1{"Jalon R1<br/>cad-redteam-auditor"}
    R1 -->|VETO| P1
    R1 -->|GO| P1B["Phase 1 bis : cad-builder-cots<br/>Enquête Internet + Photos réelles + cots_passport_auditor (EXIT 0)"]
    P1B --> P0W["Porte 0 Câblage/Fluides (BLOQUANTE)<br/>Manuels PDF + Schéma TDA (1 fil = 1 signal) → GO Utilisateur"]
    P0W --> GA{"Porte A Amont<br/>cad-architecture-change-gate<br/>GO-RACINE / GO-REFONTE / STOP"}
    GA -->|STOP-REMONTER-ARCHI| P1
    GA -->|GO| P2A["Étape 2A : Co-Conception Amont<br/>Méca ↔ Plomberie/Câblage (Fluides & Keep-Outs d'abord)"]
    P2A --> P2["Étape 2B : Construction 3D SolidCraft MCP<br/>mechanical + classA-surface + harness-plumbing"]
    P2 --> GB{"Porte B Anti-Patch<br/>cad-architecture-change-gate<br/>Diff + DFM v1.8.1 --plan + DFA v1.5.0 EXIT 0"}
    GB -->|VETO ANTI-PATCH| GA
    GB -->|PASS| R2{"Jalon R2<br/>cad-redteam-auditor (COTS + DFM + 6-DDL + Cinématique)"}
    R2 -->|VETO| GA
    R2 -->|GO| P3["Phase 3 : 8 Experts VETO Contradictoires<br/>Zébrure | CFD | FEM | DFM/Imprimabilité | Tôlerie | Routage | Visserie | DFA Assemblage & BOM"]
    P3 --> R3{"Jalon R3<br/>run_cad_gates.py v2.1.0 EXIT 0 (4/4 SHA-256)"}
    R3 -->|VETO| GA
    R3 -->|GO| P4["Phase 4 : Agent #17 cad-workflow-retrospective<br/>Regard neuf pré-livraison + Déblocage hooks.json"]
    P4 -->|ALERTE QUALITÉ| GA
    P4 -->|PROPRE & PRÊT| P5["Phase 5 : Fabrication / Slicing (sur demande)<br/>cad-expert-sla-slicing"]
    P5 --> VAL["Validation visuelle par l'Utilisateur"]
    VAL --> R4{"Jalon Final R4<br/>cad-redteam-auditor"}
    R4 -->|GO| LIV["Livraison certifiée (débloquée par hooks.json)"]
```

---

## Contenu du package

| Composant | Fichier / Dossier | Rôle |
| :--- | :--- | :--- |
| **Manifeste plugin** | `plugin.json` | Déclaration Antigravity (`v3.1.0`), nom, version, logo et prompts suggérés |
| **Verrou Runtime (Hooks)** | `hooks.json` + `hooks/cad_workflow_guard.py` | Verrou non-contournable (`PreToolUse`/`PostToolUse`/`Stop`/`PreInvocation`) : suit tout `.step` modifié (`SHA-256`), bloque SolidCraft GUI, PDF/ZIP et `Stop` tant que `run_cad_gates.py v2.1.0` + `cad-expert-zebra-surface` + Agent #17 n'ont pas validé (anti-falsification & anti-auto-approbation, testé `12/12` via `hooks/test_cad_workflow_guard.py`) |
| **Serveur MCP** | `mcp_config.json` | Connexion `cad-studio-solidcraft` (`solidcraft-cli mcp`) |
| **Règles actives** | `rules/AGENTS.md` | Constitution allégée (`< 4 Ko`) injectée dès que le plugin est actif |
| **Skill #1** | `skills/cad-engineering-pipeline/SKILL.md` | Runbook / GOAL complet de conception de A à Z |
| **Skill #2** | `skills/solidcraft-fem-cfd-loop/SKILL.md` | Boucle fermée SolidCraft ↔ Gmsh/CalculiX & OpenFOAM via STEP AP242 / 3MF-tagged |
| **Skill #3** | `skills/cad-seal-gasket-design/SKILL.md` | Étanchéité, joints continus en rigole et fermetures directes compactes |
| **Skill #4** | `skills/cad-cots-reconstruction/SKILL.md` | Reconstruction CAO 3D haute fidélité de composants du commerce (enquête Internet + photo réelle + Side-by-Side + passeport) |
| **Skill #5** | `skills/cad-mechanical-patterns/SKILL.md` | Playbook générique Atelier-First & Loi Fondamentale #0 de Refonte Globale de la Forme (Zéro Patch) |
| **Runner unifié** | `scripts/run_cad_gates.py` | Porte unifiée `v2.1.0` (4 portes liées au `SHA-256` + mode `--fast-track` retouche locale + reçu `.cad_gates_certified.json`) |
| **Auditeur #1** | `scripts/dfm_geometry_auditor.py` | Détecteur B-Rep + Ray-Cast `v1.8.1` (SLA vs FDM intelligent) : parois `< t_min`, micro-fentes, coins-rasoirs, demi-lunes, surplombs (`EXIT 0 / 2`) |
| **Auditeur #2** | `scripts/dfa_fastener_access_auditor.py` | Auditeur DFA `v1.5.0` : écrous modélisés, insertion balayée, couloir outil à l'air libre, coaxialité, rétention 6-DDL (`EXIT 0 / 2`) |
| **Auditeur #3** | `scripts/cots_passport_auditor.py` | Porte exécutable Anti-Hallucination COTS : 0 STEP orphelin, URLs Internet, vraies photos, Side-by-Side distinct, BBox OCCT (`EXIT 0 / 2`) |

### Les 17 Agents spécialisés (`agents/`)

| # | Agent | Pouvoir | Mission principale |
| :-: | :--- | :--- | :--- |
| 0 | `cad-master-orchestrator` | Chef d'orchestre | Pilote les phases 0 à 6, impose Porte A/B anti-patch, lots courts, checkpoints & RAM (`≥ 15 %` libre) |
| 1 | `cad-architecture-change-gate` | **VETO Amont Anti-Patch** | Portes A/B pré- et post-modif multi-métiers : impose `GO-RACINE / GO-REFONTE / STOP-REMONTER-ARCHI` avant tout design et signe `change_gate` |
| 2 | `cad-redteam-auditor` | **VETO global** | Contrôle R1–R4, vérifie `run_cad_gates.py v2.1.0` (`EXIT 0`), zéro FreeCAD CAO, anti-régression, anti-*metric-hacking* |
| 3 | `cad-architect-sketch` | Architecte | PRD chiffré, `part_checks.json` (Test-Driven CAD), `print_manufacturing_plan.json`, Master Sketches multi-vues/coupes (`0 DOF`, `0 Fix`) |
| 4 | `cad-builder-cots` | **Spécialiste COTS** | Enquête Internet obligatoire, téléchargement & `read_file` de vraies photos, 3D HQ fidèle, Side-by-Side, passeport `cots_manifest.json` |
| 5 | `cad-builder-mechanical` | Bâtisseur 3D | Châssis, baies FDM `0` support (Loi Anti-Origami), profils à paliers sans Runge, assemblages SolidCraft Natif (zéro COTS de mémoire) |
| 6 | `cad-builder-classA-surface` | Bâtisseur Surfacique | **1 Corps Maître → `solid.split`** (raccord `0,000 mm`), peaux G1/G2, conduits étanches, entrées d'air *Surface-First*, Karman |
| 7 | `cad-builder-harness-plumbing` | **Bâtisseur & VETO #6** | **Porte 0 Manuels + TDA validé** + faisceaux/durites 3D (anti-câble moignon + volume soudures réel + coupe axiale), `R_min`, enfilage connecteurs |
| 8 | `cad-expert-zebra-surface` | **VETO #1** | 6 vues isolées brillant + Zébrure 24b + **profil orthogonal fond clair obligatoire** (même sur retouche), raccords peaux, signe `visual_surface` |
| 9 | `cad-expert-aero-cfd` | **VETO #2** | CFD 3D OpenFOAM parallèle sur solide réel (`Cd`, pertes de charge, screening → HD) |
| 10 | `cad-expert-fem-thermal` | **VETO #3** | FEM 3D CalculiX + Gmsh (`SF ≥ 1,30` / marge ≥ 30 %) & tenue thermique vs `HDT` |
| 11 | `cad-expert-materials-dfm` | **VETO #4** | Matériaux, bilan masse, `dfm_geometry_auditor.py v1.8.1` (SLA vs FDM), 6-DDL, `0` insert chauffé SLA, `0,000 mm³` |
| 12 | `cad-expert-sheetmetal-cnc` | **VETO #5** | Découpe CNC/Laser 2D, pliage atelier simple (`≤ 1` pli/bout), flambement `b/t`, isostatisme, visserie HT `DIN 980`, DXF |
| 13 | `cad-expert-fasteners-hardware` | **VETO #7** | Sourcing EN STOCK visserie ISO/DIN + joncs/profilés, BOM incrémentale vivante & 3D ISO/DIN haute fidélité |
| 14 | `cad-expert-dfa-assembly-bom` | **VETO #8** | Assemblage humain pas-à-pas DFA (`dfa_fastener_access_auditor.py v1.5.0`), accès outils air-libre, écrous captifs/Nylstop, signe `independent_dfa` |
| 15 | `cad-expert-sla-slicing` | **VETO Slicing** | Slicing SLA Zero-Overhang (`0` îlot à `0,10 mm`, supports `≥ 45°`, `0` évent réservoir) & livrables (sur demande uniquement) |
| 16 | `cad-workflow-retrospective` | **Agent #17 Pré-Livraison** | Regard neuf impitoyable sur les rendus finaux, simplicité/nb features & déroulement workflow ; signe `retrospective` pour débloquer `hooks.json` |

---

## Prérequis

### Indispensables
- **Antigravity** (recommandé avec le modèle **Gemini 4 Neon** pour l'orchestration multi-agents et la précision géométrique)
- **SolidCraft** (incluant `solidcraft-cli`) — pour la modélisation paramétrique, les assemblages, Zébrure, interférences et screenshots MCP
- **Git**

### Optionnels (selon les audits activés)
- **FreeCAD (OCCT, lecture seule uniquement)** : moteur géométrique utilisé exclusivement par les scripts d'audit lecture seule (`dfm_geometry_auditor.py`, `dfa_fastener_access_auditor.py`) — **zéro modélisation CAO FreeCAD**
- **Gmsh** + **CalculiX (`ccx`)** : calculs FEM 3D & thermique réels
- **OpenFOAM (`simpleFoam` / `rhoSimpleFoam`)** : CFD 3D réelle
- **Lychee Slicer** : export natif `.ctb` / `.lys` pour impression résine SLA

---

## Installation rapide (1 commande)

### Linux / macOS — Installation globale (recommandée)

Installe le plugin dans `~/.gemini/config/plugins/cad-engineering-studio` (disponible dans tous vos projets Antigravity) et crée automatiquement le lien `solidcraft-cli` dans `~/.local/bin` :

```bash
curl -fsSL https://raw.githubusercontent.com/pamplemousse21/workflow_CAD_AI/main/install.sh | bash
```

Ou en clonant d'abord manuellement :

```bash
git clone https://github.com/pamplemousse21/workflow_CAD_AI.git ~/.gemini/config/plugins/cad-engineering-studio
cd ~/.gemini/config/plugins/cad-engineering-studio
./install.sh
```

> **Option sécurité (`--restrict-home`)** : si vous préférez restreindre l'accès fichiers du serveur MCP SolidCraft à votre dossier personnel au lieu de `--allow-any-path`, lancez :
> ```bash
> ./install.sh --restrict-home
> ```

### Windows (PowerShell)

```powershell
git clone https://github.com/pamplemousse21/workflow_CAD_AI.git "$env:USERPROFILE\.gemini\config\plugins\cad-engineering-studio"
cd "$env:USERPROFILE\.gemini\config\plugins\cad-engineering-studio"
.\install.ps1
```

### Installation limitée à un seul projet (partage d'équipe via Git)

Antigravity découvre aussi les plugins dans `.agents/plugins/` à la racine d'un dépôt projet :

```bash
./install.sh --workspace /chemin/vers/mon_projet
```

---

## Mode pont temps réel SolidCraft (voir l'IA modéliser en direct)

Le serveur MCP `cad-studio-solidcraft` bascule automatiquement entre **mode headless** et **mode pont live** :

1. Lancez **SolidCraft Desktop**.
2. Activez **Preferences → Assistant → Agents through MCP → Let AI agents connect**.
3. Lancez votre prompt dans **Antigravity** : les esquisses, extrusions, congés et assemblages se construisent en direct sous vos yeux.

> Si `solidcraft-cli` n'est pas dans votre `PATH`, consultez [`mcp_config.example.json`](./mcp_config.example.json) pour indiquer son chemin absolu.

---

## Démarrer une conception dans Antigravity (Gemini 4 Neon)

Ouvrez une nouvelle conversation dans Antigravity (le plugin se charge automatiquement dès son installation) et essayez :

- **Nouvelle pièce complète de A à Z** :
  > *« Lance une nouvelle conception complète avec l'équipe `cad-engineering-studio` pour un boîtier de capteur optique (enveloppe 120×80×45 mm, charge 5 G, impression SLA résine Tough, fixations M3 Nylstop). »*
- **Audit contradictoire d'un STEP existant** :
  > *« Ouvre `ma_piece.step` et lance les experts VETO (`cad-expert-materials-dfm`, `cad-expert-fem-thermal`, `cad-expert-zebra-surface`) pour vérifier la fabricabilité, les épaisseurs et les collisions. »*
- **Audit tôlerie & CNC atelier maison** :
  > *« Passe mon support aluminium 2 mm en revue avec `cad-expert-sheetmetal-cnc` et génère le développé DXF à plat. »*

---

## Mettre à jour & Contribuer

### Pour les utilisateurs (récupérer les dernières améliorations)

```bash
cd ~/.gemini/config/plugins/cad-engineering-studio
git pull --ff-only
```

Antigravity prend en compte les agents, skills et règles mis à jour dès la conversation suivante.

### Pour le mainteneur (pousser une nouvelle version des agents / règles)

Si votre plugin actif `~/.gemini/config/plugins/cad-engineering-studio` est directement le clone Git de ce dépôt :

```bash
cd ~/.gemini/config/plugins/cad-engineering-studio
git status
# Mettez à jour la version dans plugin.json et CHANGELOG.md si nécessaire
git add -A
git commit -m "feat: amélioration des règles / agents CAO"
git push
```

> **Rappel hygiène** : ne commitez jamais de chemin local utilisateur dans `mcp_config.json` (utilisez `solidcraft-cli` dans le `PATH`).

---

## Licence

Distribué sous licence **MIT** — voir [`LICENSE`](./LICENSE).
