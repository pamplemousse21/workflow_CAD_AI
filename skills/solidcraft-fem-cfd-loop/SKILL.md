---
name: solidcraft-fem-cfd-loop
description: Runbook technique pour coupler SolidCraft MCP avec Gmsh + CalculiX (FEM 3D / thermique) et OpenFOAM (CFD 3D) dans une boucle d'optimisation paramétrique fermée via STEP AP242 et 3MF-tagged (ft:face).
---

# Boucle d'Optimisation : SolidCraft MCP ↔ Gmsh / CalculiX & OpenFOAM

SolidCraft ne contient pas de solveur FEM/CFD intégré, mais expose nativement les exports structurés permettant de piloter **Gmsh + CalculiX (`ccx`)** et **OpenFOAM** en boucle fermée automatisée sans ouvrir FreeCAD.

## Étape 1 — Préparer et exporter depuis SolidCraft MCP
1. Assigner les fiches matériaux physiques SI (`material.create` avec `physical_card` : `E`, `nu`, `yield_strength`, `density`, `thermal_conductivity`).
2. Identifier les faces de conditions limites avec `body_topology {"body":"<Nom>"}` (ou `{"faces":"cylinders"}`) : noter leurs indices/noms persistants (`inlet`, `outlet`, `fixed_support`, `pressure_wall`, `hot_wall`).
3. Si assemblage cinématique, extraire les efforts d'interface/boulons avec `motion.load_case`.
4. Exporter les géométries :
   - **Pour FEM (Gmsh + CalculiX)** : `file.export {"path":"part.step"}` (STEP AP242 exact) ET `file.export {"path":"part_tagged.3mf","format":"3mf-tagged"}` (chaque triangle porte `ft:face="<index>"` pour relier les zones aux faces B-Rep).
   - **Pour CFD (OpenFOAM)** : `file.export {"path":"part_tagged.3mf","format":"3mf-tagged"}` ou `.stl` fin (`--quality fine` / `--chord 0.02`), puis séparer les patches STL par attribut `ft:face` pour `snappyHexMesh`.
5. **Contrôle obligatoire de l'export** : vérifier que le volume est strictement positif (`> 0`) et qu'aucune coque n'est ouverte (`open_bodies_skipped == 0`). En cas d'anomalie B-Rep à l'export STEP, vérifier/réparer via FreeCAD OCCT avant maillage.

## Étape 2 — FEM 3D & Thermique Rapide (Gmsh 4.15 + CalculiX `ccx` 2.23)
1. Vérifier `free -m` (**`>= 15 %` RAM libre** avant maillage/calcul ; `OMP_NUM_THREADS=10` en solo ou `8` en parallèle avec CFD sur 16 threads).
2. Binaires natifs rapides sur le poste :
   - Gmsh : `/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/usr/bin/gmsh` (avec `-nt 10` et maillage adaptatif `Mesh.MeshSizeFromCurvature = 12` : fin `1,5–2,5 mm` sur congés/perçages/emplantures, `6–10 mm` sur parois plates → `3×–5×` plus rapide à précision identique).
   - CalculiX : `/home/stargate/Applications/FreeCAD-1.1.4/squashfs-root/usr/bin/ccx` (`OMP_NUM_THREADS=10`).
3. Exploiter la **symétrie (`Y ≥ 0` ou secteur `120°`)** dès que pièce + chargement sont symétriques (`2×–3×` moins de DDL). Générer le `.inp` (`C3D10`, `*ELASTIC`, `*BOUNDARY`, `*DLOAD`/`*CLOAD`/`*DSLOAD`, `*HEAT TRANSFER`).
4. Extraire : contrainte Von Mises max `σ_VM_max`, localisation `(X, Y, Z)`, facteur de sécurité **`SF = σ_adm / σ_VM_max`** (exigence **`>= 1,30`** soit ≥ +30 % de marge), flèche max et `T_max` vs `HDT`.

## Étape 3 — CFD 3D Rapide Haute Précision (OpenFOAM ou FVM-NS3D Numba Accéléré)
1. Vérifier `free -m` (**`>= 15 %` RAM libre**). Construire le domaine fluide autour de la **géométrie réelle exportée** (jamais de proxy 1D).
2. Vérifier que le maillage fluide relie bien l'entrée à la sortie sans obstruction parasite (`flood-fill 3D` préalable en `< 3 s`).
3. **Accélérations obligatoires Zéro-Perte-de-Qualité (`5×–10×` plus rapide)** :
   - **Demi-domaine symétrique `Y ≥ 0`** sur les cas symétriques (`β = 0°`, BC miroir `v = 0, ∂(u,w,p)/∂y = 0`) → **`2,2×` plus rapide** sans aucune perte physique ;
   - **Séquençage Grossier → Fin (`2× Δx → Δx`) + Warm-Start** : initialiser le champ `(u, v, w, p)` sur grille `2×` grossière (`~15 s`) ou depuis le `.npz` de l'itération précédente avant de converger la grille fine finale (`3×–4×` moins de pas fins !) ;
   - **Poisson Multigrille V-cycle (Numba parallèle)** au lieu d'un SOR plat seul (`5×–8×` plus rapide, `div_rel < 1e-6`) ;
   - **Similarité de Reynolds sur cas statiques redondants** : simuler le point statique dimensionnant (haut débit / haut Mach) + les régimes vol critique (`700 km/h`), et dériver les bas débits statiques depuis `ζ_loss` exact.
   - **Protocole OpenFOAM Haute Efficacité (`4×–6×` plus rapide, obligatoire)** :
     - Calculer `NP = min(12, max(4, nproc - 4))` (laisser 2–4 cœurs libres au système/visio pour éviter les attentes de barrière MPI) ;
     - **Maillage parallèle obligatoire** : `blockMesh` → `decomposePar` (`scotch`, `NP`) → **`mpirun -np $NP snappyHexMesh -parallel -overwrite`** → lancer directement `simpleFoam`/`rhoSimpleFoam -parallel` sans reconstruire avant la fin (`~1 min 30` vs `7 min` en mono-cœur) ;
     - **2 étages** : **Screening express (`250k–450k` cell. demi-domaine, `180–250` it., `~3–5 min`)** sur toute nouvelle variante avant **Certification HD (`600k–900k` cell., warm-start `mapFields`, `residualControl 1e-5` + stabilité `|ΔCd/Cd| < 0,15 %`)** ;
     - **Fail-Fast & réutilisation** : si `α = 0°` prend un VETO, stopper sans lancer les incidences secondaires ; sur `α = -10°`, réutiliser le maillage déjà décomposé + warm-start depuis `α = 0°` (`200–250` it. max avec `residualControl 1e-5`).
4. Extraire `Cd`, `F_drag`, récupération de pression totale `η`, débit massique, `DC60`/`DPCP` et générer les coupes PNG (et **Side-by-Side** face à la baseline si comparaison demandée).

## Étape 4 — Boucle de rétroaction paramétrique vers SolidCraft MCP
1. Si `SF < 1,30`, si masse trop élevée ou si perte aéro excessive :
   - Tester les variantes sans modifier le design actif via `check_parameters` ou `inspect.parameter_variants` ;
   - Appliquer les nouveaux paramètres via `set_parameter` ou `batch` (`parameters.change`) — la timeline SolidCraft se reconstruit en `~150 ms` en gardant les congés et perçages grâce au nommage persistant ;
   - Re-vérifier `inspect.zebra` + `inspect.interference {}` + `measure {}`, ré-exporter STEP/3MF-tagged et relancer CalculiX/OpenFOAM jusqu'à convergence (`0 VETO`).
