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

## Étape 2 — FEM 3D & Thermique (Gmsh + CalculiX `ccx`)
1. Vérifier `free -m` (**>= 30 % RAM libre** avant maillage/calcul).
2. Mailler le `.step` avec **Gmsh** (éléments `C3D10` quadratiques, raffinement local aux congés/perçages/emplantures) et mapper les `Physical Surface` par normale/centroïde ou correspondance `ft:face`.
3. Générer le fichier `.inp` CalculiX (`*ELASTIC`, `*BOUNDARY`, `*DLOAD` / `*CLOAD` / `*DSLOAD`, et `*HEAT TRANSFER` si cas thermique) et lancer `ccx`.
4. Extraire : contrainte Von Mises max `σ_VM_max`, localisation `(X, Y, Z)`, facteur de sécurité **`SF = σ_adm / σ_VM_max`** (exigence **`>= 1,30`** soit ≥ +30 % de marge), flèche max et `T_max` vs `HDT`.

## Étape 3 — CFD 3D (OpenFOAM / solveur maillé)
1. Construire le domaine fluide externe et/ou interne autour de la **géométrie réelle exportée** (jamais de modèle proxy simplifié).
2. Vérifier que le maillage fluide relie bien l'entrée à la sortie sans obstruction parasite.
3. Lancer `simpleFoam` (incompressible, `M < 0,3`) ou `rhoSimpleFoam` (compressible haute vitesse, ex. `700 km/h`, `M ≈ 0,57`).
4. Extraire `Cd`, `F_drag`, récupération de pression totale `η`, débit massique, distorsion et générer les coupes PNG (vitesse, pression, lignes de courant).

## Étape 4 — Boucle de rétroaction paramétrique vers SolidCraft MCP
1. Si `SF < 1,30`, si masse trop élevée ou si perte aéro excessive :
   - Tester les variantes sans modifier le design actif via `check_parameters` ou `inspect.parameter_variants` ;
   - Appliquer les nouveaux paramètres via `set_parameter` ou `batch` (`parameters.change`) — la timeline SolidCraft se reconstruit en `~150 ms` en gardant les congés et perçages grâce au nommage persistant ;
   - Re-vérifier `inspect.zebra` + `inspect.interference {}` + `measure {}`, ré-exporter STEP/3MF-tagged et relancer CalculiX/OpenFOAM jusqu'à convergence (`0 VETO`).
