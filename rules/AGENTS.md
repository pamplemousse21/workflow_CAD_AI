# Règles d'Ingénierie & de Travail — CAD Engineering Studio

Ces règles sont issues de nos retours d'expérience réels en conception mécanique, aéronautique, simulation physique et impression 3D SLA. Elles s'imposent à l'orchestrateur maître, aux bâtisseurs et aux experts VETO sur **toutes les conceptions futures**.

## 1. Architecture globale & Zéro « patch sur patch »
- **PRD et Paramètres Maîtres d'abord** : ne jamais modéliser à l'aveugle. Toute conception démarre par un PRD (exigences fonctionnelles, charges, masse max, volume d'impression, interfaces) et un jeu de paramètres maîtres nommés (`parameters.*` dans SolidCraft + miroir JSON).
- **Master Sketches pérennes & ultra-lisibles (ZÉRO point `Fix`, MAX contraintes géométriques, MIN cotes fonctionnelles)** : toute géométrie critique est pilotée par des esquisses maîtresses entièrement contraintes (`0 DOF`) construites en **maximisant les contraintes géométriques** (`Horizontal`, `Vertical`, `Coincident`, `Collinear`, `Perpendicular`, `Tangent`, `Equal`, `Symmetry`, `Concentric`, lignes de construction) afin de **minimiser le nombre de cotes visibles** (`sketch.dimension`) aux seules dimensions fonctionnelles importantes (ex. 1 seul diamètre `Ø` + `Equal` pour 16 trous identiques, `Symmetry` pour ne coter qu'une moitié, arcs tangents cotés en rayon `R`). **INTERDICTION ABSOLUE** de passer des expressions dans les coordonnées de points SolidCraft (`["expr_x", "expr_y"]`), ce qui verrouille les sommets avec des punaises rouges `Fix` et rend l'esquisse illisible et impossible à modifier à la souris. Un changement de cote majeur (via `fx Paramètres` OU en double-cliquant une cote sur l'esquisse) doit reconstruire proprement sans casser les congés ni les liaisons.
- **Zéro bricolage incrémental** : si une architecture montre une incohérence (conflit flux d'air / structure, marche de surface, empilement de patchs), reprendre proprement la structure à la racine plutôt que d'empiler des blocs correctifs.

## 2. Moteur CAO, Interopérabilité & Protection des fichiers
- **SolidCraft + MCP en moteur principal** : privilégier `cad-studio-solidcraft` pour la modélisation paramétrique, les assemblages, les contrôles visuels (`screenshot`), l'analyse Zébrure (`inspect.zebra`) et les interférences (`inspect.interference`). En mode pont live, ne jamais lancer `new_design`/`open` destructif sans accord utilisateur si un document est ouvert.
- **FreeCAD 1.1.4 (OCCT) en moteur complémentaire** : utilisé uniquement si nécessaire pour des surfaces NURBS mathématiques extrêmes ou en filet de sécurité si `solidcore` échoue sur un booléen/STEP complexe.
- **Format d'échange universel** : **STEP AP242** pour la CAO et **3MF-tagged (`format: "3mf-tagged"`)** pour préserver les IDs de faces B-Rep vers Gmsh/CalculiX et OpenFOAM.
- **Intégrité des sauvegardes** : ne jamais modifier ni supprimer des dossiers d'archive ou sauvegardes verrouillées (`*.bak*`, `archive_*`).

## 3. Surfacique Class-A & Étanchéité des flux
- **Cavités de flux 100 % fermées** : tout conduit d'air/fluide doit être rigoureusement isolé de la mécanique interne, sans trou parasite, sans marche d'escalier ni voile fin interne bloquant l'écoulement.
- **Zébrure & Coupes obligatoires** : toute pièce aérodynamique ou ergonomique subit une analyse Zébrure (`inspect.zebra`), continuité (`inspect.continuity`) et des coupes internes **avant livraison**.
- **Bords d'attaque profilés** : éviter les murs épais plats face au flux ; raccorder proprement lèvres, congés et transitions.

## 4. Solidité mécanique, Visserie & Thermique
- **Fûts de maintien complets** : tout passage d'axe, tube carbone ou rail métallique traverse un véritable fût/bossage rigide intégré, jamais un trou nu dans une peau mince.
- **Structure rigide et imprimable** : bannir les barreaux fins flasques en porte-à-faux ; privilégier les caissons fermés, nervures continues et reprises directes sur les longerons porteurs.
- **Marge mécanique minimale ≥ 30 %** sur les cas de charge critiques (vol vitesse max, impacts/atterrissage, serrage autour des perçages), vérifiée par **FEM 3D réel (CalculiX + Gmsh)**.
- **INTERDICTION des inserts à chaud en résine SLA** (ex. Resione Axiom K, Tough, Rigid) : employer des **écrous prisonniers (Nylstop en poche dédiée)**, des **inserts mécaniques/collés adaptés** ou des vis traversantes.
- **Séparation zone froide / zone chaude** : identifier explicitement toute pièce exposée à la chaleur (moteur/turbine) nécessitant une résine HT (`HDT >= 200 °C`) et un écran thermique métallique. En zone chaude turbine (`> 120 °C`), remplacer les écrous Nylstop par des **écrous freinés tout-métal Inox (`DIN 980` / `Vargal`)** ou rondelles `Nord-Lock`.

## 4 bis. Tôlerie Atelier Maison, Découpe CNC 2D & Pliage Simple
- **Simplicité de pliage obligatoire** : limiter tout emboutissage atelier à **`1` arc lisse + `1` pliure douce par extrémité** (`R_int ≥ 1,5–2 × t`, retrait trou-pli `≥ 2,5 t + R_int`) ; **bannir les doubles U serrés / pontets-oméga multi-pliures (`4–6` plis)** et tout détour alambiqué autour d'une patte constructeur (exploiter les pattes existantes avec une équerre simple `1` pliure).
- **Découplage référentiel & isostatisme de serrage** : jamais une pièce pliée/emboutie ne doit dicter le référentiel géométrique d'un châssis (confier ce rôle à une pièce plate CNC 2D `0` pliure ou à un couple monobloc imprimé 3D à fentes exactes `U + goutte` avec marge `0,5 mm`). Sur tout bridage moteur, combiner **trous ronds sur le berceau porteur + trous oblongs sur le côté fermeture/serrage** pour ne jamais déformer les profilés porteurs, plus une **bande silicone HT `0,5 mm` / Kapton** sous bride (anti-springback, amortissement, barrière thermique).
- **Profilés fins du commerce (`1 mm`) & accessibilité DFA** : vérifier le flambement local d'aile libre (`b/t ≤ 10`), éviter tout écrasement transversal des U ouverts, orienter les profilés pour que **100 % des vis et écrous soient accessibles à la main/outil dans l'ordre réel d'assemblage**, et livrer le développé DXF à plat + moule Papa/Maman imprimable si embouti.

## 5. Intégration câblage, durites & démontabilité
- **Passages techniques pensés dès le début** : regrouper si possible câbles et durites dans un passage technique propre et accessible, dimensionné pour l'**encombrement réel des connecteurs** (insertion du connecteur avant passage du câble/durite).
- **Vérification 3D du routage et des collisions** : modéliser les faisceaux/durites critiques et exiger **`0,000 mm³` d'interférence** non intentionnelle (`inspect.interference`).

## 6. Simulations physiques honnêtes (Zéro triche)
- **Toujours simuler la géométrie 3D réelle** (export STEP/STL/3MF-tagged du bloc complet), jamais un modèle analytique simplifié qui masquerait une obstruction ou une concentration de contrainte.
- **Transparence totale des résultats** : fournir les grandeurs physiques exactes (Von Mises, flèche, SF, traînée, débit, perte de charge, qualité de maillage) et déclarer immédiatement tout échec ou non-convergence.

## 7. Matériaux Résines SLA, Masse & Slicing Zero-Overhang
- **Budget masse strict** : optimiser les épaisseurs au juste nécessaire (résistance ≥ +30 % de marge) sans plastique massif inutile ni face ventouse sur le plateau.
- **Mix résine justifié** : choisir la résine/le mix en fonction de la tenue aux impacts, de la non-fissuration autour des perçages et de la température d'usage.
- **LOI ABSOLUE RÉSERVOIRS — ZÉRO ÉVENT ANTI-SUCCION** : **INTERDICTION ABSOLUE** d'ajouter un micro-évent anti-succion ou un quelconque perçage sur un réservoir. Un réservoir est **100 % étanche**. La succion se gère exclusivement par le profil de slicing lent (`SlowBottom`).
- **Slicing SLA propre & audité** :
  - Poser à plat (`Z = 0`) les grosses pièces à base plane quand cela évite une forêt de supports sous la pièce, et ne supporter que les vrais porte-à-faux.
  - Supports denses (`<= 3 mm`), entretoises diagonales en X **`>= 45°`**, **zéro barre horizontale**, **zéro support dans les perçages/logements fonctionnels**.
  - Audit couche par couche à l'épaisseur réelle (`0,10 mm` ou `0,05 mm`) exigeant **`0` îlot flottant**.
  - Exports natifs slicer (`.ctb` + `.lys`) sans patch binaire externe risquant de ralentir le firmware ; **toujours présenter les aperçus supports à l'utilisateur avant lancement d'impression**.

## 8. Gouvernance Multi-Agents, Hygiène RAM & Livrables
- **Audits contradictoires VETO & Recadrage Red-Team** : aucune conception n'est livrée sans passage des experts VETO concernés (boucle corrective récursive jusqu'à `0 VETO`) ni recadrage Red-Team.
- **Surveillance RAM permanente** : conserver **>= 30 % de RAM libre** en permanence (ne pas empiler plusieurs solveurs lourds simultanément ; fermer proprement les processus GUI/slicer après usage).
- **Livrables complets** : à la clôture d'une conception, produire le **dossier complet PDF illustré** (vues, coupes, Zébrure, graphiques FEM/CFD, BOM, choix résine) et un **ZIP partageable** contenant l'assemblage STEP manipulable, chaque pièce unitaire en `.step` séparé et les datasheets.
