---
name: cad-mechanical-patterns
description: Playbook générique d'ingénierie mécanique « Atelier-First » & Loi de Refonte Globale de la Forme (Zéro Patch). Classe chaque problème matériel dans sa typologie (arrêt axial, paroi mince/peau courbe, bridage chaud, pièce sans support, étanchéité, cinématique, quincaillerie en stock, règle du fusible) dès la Phase 1 pour choisir d'emblée l'architecture la plus simple, solide, réparable et fabricable avec les moyens réels de l'atelier.
---

# Playbook Générique de Conception Mécanique — Atelier-First & Refonte Globale

À consulter systématiquement en **Phase 1 (`cad-architect-sketch`)**, **Phase 2 (`cad-builder-*`)** et **Phase 4 (boucle corrective post-VETO)** avant d'inventer une solution locale.

---

## Loi Fondamentale #0 — Assumer les Changements de Forme (*Shape-First Re-Architecture*, Zéro Patch)

> **Dès qu'une modification, un changement de cahier des charges ou un VETO (DFM, FEM, CFD, Zébrure, montage) impose de changer la forme (*shape*) d'une pièce, il faut ASSUMER le changement de forme et reprendre la conception de la pièce dans son ensemble (paramètres maîtres → esquisse maîtresse → volume global propre).**

- **INTERDICTION ABSOLUE** de vouloir « préserver » une ancienne forme inadaptée en collant des patchs locaux (verrue/bosse rajoutée sur un congé, vis penchée de travers `5°`, cale de rattrapage, découpe qui mord une peau courbe ou un plan de joint).
- **Méthode obligatoire en cas de VETO géométrique** :
  1. Identifier la **cause racine globale** (ex. base trop basse de `3 mm` pour loger une vis droite, épaisseur locale trop faible, rayon de congé mal proportionné) ;
  2. Modifier **la cote architecturale mère** (hauteur de base, section de profil, entraxe, épaisseur globale) et reconstruire une forme **continue, logique, simple et symétrique** ;
  3. Re-vérifier la cohérence globale (`BBox` imprimante, interfaces voisines, `0,0000 mm³` collision, `dfm_geometry_auditor.py`).

---

## Loi Mécanique #1 — *Load-Path & Pré-Dimensionnement RDM 1D First* (Avant la 3D)

Ne **JAMAIS** placer des nervures/cloisons « au jugé » pour découvrir un VETO FEM 4 heures plus tard :
1. **Alignement coaxial des chemins d'effort** : toute âme/nervure structurale doit être **strictement alignée** sur l'axe réel des charges (longeron, appui moteur, axe d'articulation, vis de reprise — jamais décalée à côté d'un tube/axe).
2. **Colliers fermés `360°`** autour de tout longeron, tube ou axe chargé (jamais de demi-berceau ouvert sur une peau mince).
3. **Anti-voilement de peau mince** : limiter la portée libre entre nervures à **`L_bay ≤ 20–25 × t_peau`** sur les panneaux chargés ; valider un calcul analytique RDM 1D (`M = F·L`, `σ = M·y/I`, `b/t`) en 2 minutes avant le CP1.

---

## Loi Mécanique #2 — Séquence Booléenne Universelle de Plasturgie en 4 Temps (Anti-Parois Papier)

Pour rendre géométriquement **impossibles** les parois fines `< t_min`, micro-fentes capillaires et trous en demi-lune, construire **toujours** dans cet ordre exact :
1. **Peau externe pure** (loft/extrusion propre, congés 2D intégrés dans les esquisses avant extrusion pour garder des fichiers `.sc` légers `< 20 Mo`) ;
2. **Évidement par coque / offset constant** depuis la peau avec marge de garde (`t_nominal = t_min + 0,4 mm`, jamais de cavité calculée à la main en `(X, Y)` face à une peau courbe) ;
3. **Ajout des nervures + bossages/colliers PLEINS** de rayon **`R_trou + t_min + 0,5 mm`** *AVANT* tout perçage ;
4. **Perçages, poches écrous et gorges de joint EN DERNIER** (aucune cavité ne doit plus recouper un trou ou une gorge après coup).

---

## Loi Mécanique #3 — Poches & Découpes Internes Propres (Zéro Enveloppe au Jugé, Zéro Effleurage Oblique, Coplanarité Stricte)

Pour éviter les tunnels d'itérations DFM (`parois papier`, `micro-fentes`, `collisions cinématiques`) sur les poches internes, tunnels de tringlerie et passages de connecteurs :
1. **Enveloppe balayée analytique AVANT découpe** : calculer en Python les bornes exactes de **tous les solides mobiles** (y compris têtes de vis, écrous, rotules et marge `≥ 0,8–1,0 mm`) sur 100 % des poses extrêmes *avant* le premier `cut` — **1 découpe exacte, 0 tâtonnement**.
2. **Contours convexes simples (`R_coin ≥ 1,2 mm`)** : proscrire tout micro-décroché rentrant `< 2 mm` ou congé `R < 0,8 mm` sur une poche interne (déclenche immédiatement des micro-fentes capillaires `< 0,8 mm` en SLA).
3. **Traversée franche `90°` OU distance `≥ t_min + 0,2 mm`** : ne **jamais** effleurer une cloison ou paroi existante sous un angle rasant (`< 45°`, qui crée un coin papier `< t_min`) — soit la franchir perpendiculairement (`90°`) vers la cellule voisine, soit rester à l'écart `≥ t_min + 0,2 mm`.
4. **Coplanarité exacte (`Δ = 0,000 mm`) avec les canaux/cavités voisins** : lorsqu'une poche rencontre ou jouxte un canal existant, aligner son fond/flanc exactement coplanaire (`0,000 mm`) à la face existante — jamais décalé de `0,5–2,0 mm` (crée une languette/lame résiduelle `< t_min`).

---

## Loi Mécanique #4 — « Supprimer Avant de Découper » (*Delete-the-Wall First*) & Ancrage Réel des Rampes `45°`

1. **La meilleure paroi est celle qu'on supprime** : avant de tronçonner un fond ou une cloison interne pour dégager un servo, une tringlerie, un connecteur ou un faisceau, se poser obligatoirement la question : *« Cette paroi/cavité fermée est-elle structuralement ou fonctionnellement indispensable (étanchéité, rigidité, guidage) ? »*. Si non, **supprimer le mur ou relever le fond proprement au Master Sketch** (zéro mur inutile = zéro support d'impression, zéro escalier, zéro collision, gain de masse immédiat).
2. **Ancrage réel des rampes `45°` (zéro biseau dans le vide)** : un chanfrein/biseau `45°` ne corrige un départ plat `90°` **QUE si son arête basse s'ancre directement dans une paroi verticale descendant sous lui** (`z_wall < z_ramp_min`). Coller un biseau sur le bord libre d'une face horizontale flottante laisse le démarrage dans le vide → bloqué par `dfm_geometry_auditor.py v1.9.0` (`UNANCHORED_BEVEL_IN_MIDAIR` / `FLOATING_FLAT_ISLAND`).
3. **Zéro dérive silencieuse du Master Sketch** : toute modification qui abaisse un fond, ajoute un bloc de rattrapage en fin d'arbre ou déroge au Master Sketch CP1 déclenche **STOP & DEMANDER** à l'utilisateur — jamais de bricolage silencieux.

---

## Table Standardisée — Tolérances, Retraits, Isostatisme & Anti-Entaille par Procédé

| Procédé Atelier | Retrait & Jeux réels | Isostatisme & Guidage | Anti-Entaille / Anisotropie |
| :--- | :--- | :--- | :--- |
| **SLA Résine** (`GK3 Ultra`) | Retrait UV **`0,3–0,8 %`** ; glissant **`+0,15 mm/face`** ; trappe/capot **`+0,25 mm/face`** ; passage vis `Ø + 0,30 mm`. | Sur toute interface longue **`> 80 mm`** : **`1` trou/pion rond + `1` trou oblong** dans l'axe de l'entraxe (compense le retrait, zéro hyperstatisme). | Résine très sensible à l'entaille : **congé `R_pied ≥ 0,5 × t` (`min 1,5–2,0 mm`)** obligatoire à la base de toute nervure, bossage, tenon et angle interne de fenêtre. |
| **FDM** (`ABS / PETG / PPA-CF`) | Retrait ABS **`0,6–1,0 %`** ; emmanchement **`+0,20 à +0,30 mm/face`** ; **chanfrein `0,5 mm × 45°` anti-pied d'éléphant** obligatoire sur toute arête d'emboîtement posée à `Z = 0`. | `1` rond + `1` oblong sur jonctions longues ; privilégier surfaces planes d'appui franches. | **Anisotropie inter-couches `Z`** (`σ_Z ≈ 45 %` de `σ_XY`) : interdiction d'orienter un tenon/patte chargé en traction/flexion selon `Z`. |
| **CNC 2D / Laser** (`Alu / Carbone / PMMA`) | Tolérance `±0,10 mm` ; jeu vis `Ø + 0,20 à +0,30 mm`. | Trous ronds côté fixe + oblongs côté fermeture/bridage. | **Rayon interne fraise obligatoire** (`R_int ≥ R_fraise + 0,2 mm`, ex. `R ≥ 1,2–1,7 mm` ou dégagement *dog-bone*) — **zéro angle rentrant vif `90°`**. |

---

## Matrice Générique par Typologie de Problème Technique

Avant de dessiner la moindre géométrie, identifier la **typologie** du besoin et appliquer la **hiérarchie de Niveau 1** compatible avec les capacités réelles de l'atelier (Impression 3D FDM/SLA + CNC 2D plaques planes + quincaillerie standard en stock — sauf mention explicite d'une fraiseuse 3–5 axes dans le PRD) :

| # | Typologie de problème | Solution Niveau 1 (« Atelier-First » & réparable) | Ce qu'on interdit / évite par défaut | Garde-fou bloquant |
| :--- | :--- | :--- | :--- | :--- |
| **1** | **Arrêt axial pur sur tubes/axes (`1 DOF`, `< 200 N`)** *(ex. aile, pod, empennage sur longerons)* | **Tenon/languette imprimé à plat séparément** (couches 100 % dans l'axe de traction = `3×` plus résistant, `0` support, fusible remplaçable, collé d'un côté) OU **tenon monobloc** si pas de contrainte plateau/support + **1 vis fraisée `DIN 7991` droite (`0°`) + écrou `DIN 985` en rainure T inversé** côté démontable. Si charge `> 500 N` : même géométrie découpée en **plaque plate CNC 2D (`2 mm` alu)**. | Jamais de bloc métal étagé usiné 3D si l'atelier n'a qu'une CNC 2D ; éviter de percer un longeron principal chargé en flexion. | Audit 6-DDL (`0 DOF`) + capacité machine PRD |
| **2** | **Fixation dans paroi mince (`< 18 mm`) ou sur peau courbe** | **Rainure en T inversé / Blind-Back Side-Slot** (écrou captif + fond plein `≥ 2,0 mm`). **Sur face plane / tenon** : vis fraisée `DIN 7991` strictement perpendiculaire (`0°`). **Sur peau courbe aéro (ogive, carénage, mât, dôme)** : orienter la vis fraisée `DIN 7991` ET sa poche écrou captive **suivant la normale locale de la peau (`n_skin`)** (tant que l'angle reste imprimable `≤ 42°` et accessible à l'outil) pour une finition **100 % affleurante sans aucune marche plate** ! | Jamais empiler `CHC + mortaise + Nylstop` ; jamais de trou en demi-lune ni balafre tangentielle ; jamais de vis de travers pour esquiver un défaut ; **jamais de marche/encoche plate disgracieuse creusée dans une peau courbe juste pour forcer une vis verticale**. | `dfm_geometry_auditor.py` (`exit 2` si `< 1,8/2,0 mm` ou `< 340°`) + audit visuel macro |
| **3** | **Bridage cylindre chaud ou vibrant** *(moteur, turbine, tube)* | Berceau à trous ronds + fermeture à trous oblongs (isostatisme) + **`≤ 1` pliure douce par bout** + bande silicone HT `0,5 mm` + **écrous tout-métal `DIN 980` (`> 120 °C`)**. | Jamais de double U / oméga `4–6` plis ; jamais de Nylstop `> 120 °C` ; jamais de polymère en aval d'une sortie chaude. | `cad-expert-sheetmetal-cnc` + `cad-expert-fasteners-hardware` |
| **4** | **Châssis interne / baie technique / support (*Loi Anti-Origami*)** | **Simplicité mécanique massive avant le monobloc artificiel** : privilégier **2 à 4 pièces simples, épaisses (`≥ 3–4 mm`), à géométries franches** (plateaux plats, flancs/cloisons emboîtés par tenon-mortaise ou colonnettes M3 standard) imprimées chacune dans **son sens naturel à plat (`0` support)**, en **exploitant toute la longueur disponible** de la baie et avec un accès trappe franc. | **INTERDICTION des « pièces origami » biscornues** (une seule pièce complexe truffée d'ailettes fines inclinées `32°/36°`, de tours isolées ou de fourches minces juste pour tenir à plat dans un coin serré) ; jamais de barreaux fins flasques ni de supports piégés. | Audit visuel simplicité/épaisseur + Scan `100 %` faces (`> 45°` / `> 70°`) + DFA Humain |
| **5** | **Étanchéité capot / façade optique / réservoir** | Rigole continue `360°` G1/G2 + joint comprimé `25–35 %` (`≤ 85 %` remplissage) + visserie hors-joint + **0 évent anti-succion sur réservoir**. | Jamais d'évent sur réservoir ; jamais d'insert laiton chauffé en résine SLA. | Skill `cad-seal-gasket-design` + flood-fill 3D |
| **6** | **Mécanisme / chaîne cinématique mobile** | Chaîne articulée réelle (`R-S-S-R`, rotules/chapes COTS) simulée sur `≥ 7` positions de butée à butée (`60°–120°`, `0,000 mm³` balayé). | Jamais de biellette figée ni de liaison impossible à assembler. | Solveur cinématique 3D multi-positions |
| **7** | **Visserie, écrous & semi-produits du commerce** *(tubes fibre/carbone, profilés)* | **Catalogue EN STOCK d'abord** (Cergy-Vis + Leroy Merlin / composite FR) → BOM incrémentale vivante → cotes CAO calées sur les longueurs/diamètres réellement disponibles. | Jamais inventer une longueur (`M3×26`) ou un diamètre inexistant en stock. | `cad-expert-fasteners-hardware` (SKU EN STOCK + 3D ISO/DIN HQ) |
| **8** | **Appendice exposé sur pièce maîtresse coûteuse (`> 300 g` / `> 8 h`)** | **Règle du fusible démontable** : concevoir tout patin, saumon, tenon ou charnière exposé aux chocs en petite pièce amovible/imprimable à plat en quelques minutes. | Ne jamais condamner une pièce maîtresse complète pour une languette cassée au transport. | Revue architecture R1 (`cad-architect-sketch` + Red-Team) |
| **9** | **Bridage organe interne dans cavité serrée (servo, platine, verrou — hors enceinte fluide étanche)** | **Visserie traversante peau externe (`v5.0`) = têtes fraisées affleurantes dehors (`ISO 10642` / `DIN 7991`, `0` à `-0,15 mm`), écrous dedans (ou *press-fit* côté opposé à profondeur ajustée pour `0` tige dépassante)** : vis directe depuis l'air libre traversant la peau + **surépaisseur/pad interne local (`t_locale ≥ h_tête + 1,2 mm`, ex. `≥ 2,7 mm` en `M2.5`, `≥ 3,0 mm` en `M3`)** + **empreinte hexagonale anti-rotation** pour écrou frein `DIN 985` côté interne (vissage à 1 main, maintenance 30 s, zéro cadre intermédiaire « origami »). | Ne jamais inventer de cadres intermédiaires complexes ou de vis borgnes enterrées inaccessibles quand la peau autorise des têtes fraisées affleurantes ; **jamais laisser une tête ni une tige filetée dépasser hors de la peau externe** ; jamais fraiser `90°` dans une peau mince `≤ 2 mm` sans surépaisseur interne sous le cône ; jamais traverser un réservoir étanche. | `t_sous_cône ≥ 1,2 mm` + `FASTENER_OUTSIDE_PROTRUSION` (`≤ 0,15 mm`) + accès clé Allen `100 %` air libre (`DFA v1.6.0`) |
| **10** | **Support / Platine / Armature Structurale Visible ou Refonte OEM (*Zéro Équerre de Bricolage*)** | **Chemins d'efforts directs organiques/tubulaires + CP1 Style avant 3D** : étudier d'abord la géométrie & l'esthétique OEM (`Side-by-Side`), privilégier **colonnettes tubulaires / nervures balayées / bossages circulaires concentriques / cadres ajourés / congés continus (`R ≥ 2–3 mm`)**, et soumettre un **plan d'architecture & style CP1 (Option A vs Option B)** avant toute modélisation 3D. | **INTERDICTION des « équerres de bricolage carrées »** (plaques rectangulaires épaisses + gros goussets triangulaires plats à arêtes vives `90°`) dès qu'une architecture tubulaire/organique rigide est réalisable. | Validation CP1 Style + `Side-by-Side Original vs Redesign` + `0` support / masse cible |

---

## Bibliothèque de 7 Recettes Constructives Prouvées (SolidCraft `0`-Support & 1er Coup `PASS` — `v4.5`)

Recettes génériques capitalisées sur le terrain : **réutiliser directement ces schémas constructifs** pour converger en `1` passe (`×3–5` plus vite) au lieu de réinventer et d'itérer 4 fois !

| # | Recette Générique | Méthode Exacte SolidCraft (100 % `0 DOF`, 1er coup `PASS`) | Piège Classique Éliminé |
| :--- | :--- | :--- | :--- |
| **R1** | **Plot / Bossage Plein `0`-Support sur Paroi (`Corbel ≤ 42°`)** | **Dessiner le plot dans le PLAN LATÉRAL `(build_axis, normale_paroi)`** (PAS dans le plan à plat de la peau !) : 1 trapèze `0 DOF` ancré `≥ 1,5 mm` DANS la peau solide avec une hypoténuse `≤ 42°` côté `-build_axis`, extrudé sur la largeur du plot (`1` esquisse + `1` extrusion). | Un bossage dessiné à plat `(X, Y)` et extrudé en `Z` crée mathématiquement une marche/languette horizontale `90°` dans le vide côté `-build_axis` (même avec un `V` 2D !). |
| **R2** | **Trappe Étanchée Élégante à Joint `360°` Festonné « Tour des Vis » & Rétention Écrous** | **1 contour Master Sketch compact & élégant (`cad-seal-gasket-design` Topologie 4 + LOI ABSOLUE GORGE DROITE `v5.0`)** : **entre les vis**, la rigole de joint (**parois latérales, fond et mur d'appui 100 % droits à `0°`, rampe `45°` SLA exclusivement *sous/derrière* la feuillure**, `R_gorge ≥ 4–6 mm`, `0` pic aigu) **remonte au plus près du bord extérieur de la porte** (`~2 mm`) pour **maximiser l'ouverture utile dans une porte plus petite**, et **contourne localement chaque vis vers l'intérieur par des arcs tangents `G1` en `S`** (vis `100 %` hors-joint) → ouverture utile parallèle (toit `+B ≤ 42°` à sommet arrondi `R = 6–8 mm`) → **visserie traversante peau externe = têtes fraisées affleurantes dehors, écrous dedans (ou *press-fit* côté opposé à profondeur ajustée pour `0` tige dépassante)** + légère surépaisseur intérieure (rampe `R1 ≤ 42°` côté `-B`) logeant les logements écrous **anti-chute** (*press-fit* hex profond `≥ h_écrou + 0,5 mm` ou `Blind-Back`) → `solid.split`, intérieur ouvert. | Élimine les grosses bandes mortes entre vis, les pentes SLA qui déforment la gorge, les têtes/tiges qui dépassent dehors, les murs « origami » et les écrous qui tombent au vissage ! |
| **R3** | **Enfilage Axe Long / Guidage Tube sur Pièces Imprimées** | Remplacer tout long fourreau serré (`> 60 mm`) par un **tunnel dégagé (`+0,8..1,0 mm`) + `3` courtes bagues de centrage en sablier (`8–10 mm`, début / milieu / fin)** ancrées à la peau par rampes `≤ 42°` côté `-build_axis` (enfilage fluide sans grippage SLA/FDM, auto-centrage propre, masse mini, rigidité maxi). | Élimine les longs tunnels serrés où les axes coincent au moindre retrait/bavure, les surpoids et les porte-à-faux internes. |
| **R4** | **Peau Aéro / Coque Fine (`≥ 1,85–2,0 mm`) + Treillis Auto-Porteur** | Profils maîtres en **`2` splines tendues + `1` segment de fermeture** (zéro polyligne `30+` segments → `0` `Bad CurveCusp` SMLib) + **station intermédiaire anti-Runge** + croisillons/nervures inclinés `≤ 43°` vs `+build_axis` (jamais de cloison plate `90°` sans rampe). | Élimine les creux de Runge (lames rasoir `< 0,6 mm`), les erreurs booléennes SMLib et les sauts slicer `90°`. |
| **R5** | **Visserie *Through-Bolt First* + Trou Goutte d'Eau `≤ 40°`** | Dès que l'arrière est accessible (ex. organe sous trappe ouverte), **plot plein (R1) + perçage droit traversant la peau externe + écrou Nylstop libre intérieur** (`0` poche écrou complexe). Tout trou d'axe perpendiculaire à `+build_axis` reçoit un **sommet goutte d'eau `35–40°` côté `+build_axis`** dans son esquisse `0 DOF`. | Élimine les poches d'écrous borgnes minuscules qui créent micro-fentes `< 0,8 mm` et collisions. |
| **R6** | **Budget Masse Calculé AVANT la 1re Extrusion** | Calculer `V_max = m_max / ρ` en amont et intégrer l'évidement interne + drainage dès le Bloc 1 des volets/corps pleins (jamais découvrir `+5 g` après 2 passes). | Élimine les itérations purement massiques en fin de cycle. |
| **R7** | **Coupes GPU `--section` Nettes sur `.step` (Zéro Filaires)** | Rendre systématiquement les coupes de contrôle depuis le **`.step`** (pas le `.sc` plein de cadres de plans géants !), `--no-grid --no-axes`, caméra centrée sur le centroïde exact de la zone et zoomée à `distance ≈ 2,2 × taille_zone` (`60–90 mm` pour un plot `YZ`, `130 mm` pour une baie). | Élimine les captures illisibles dézoomées à 300 mm noyées sous les cadres d'esquisses. |
| **R8** | **Articulation Gouverne Carénée « Plein Rayon » (`C-Cove` Aéro)** | Sur toute gouverne (élevon, volet, gouvernail), conserver **systématiquement** la **gorge concave demi-cylindrique (aile) enveloppant le nez semi-cylindrique plein rayon (gouverne)** centrée sur l'axe de charnière (jeu uniforme `0,7–0,8 mm`, peaux extrados/intrados continues sans marche, lèvres arrondies `≥ t_min` aux bouts pour `0` rasoir). Vérifier la parité visuelle en coupe `XZ` sur toute refonte de zéro. | Empêche la régression classique où une refonte « de zéro » remplace une vraie articulation carénée par un bord droit à marche pour esquiver des lames rasoir. |

### Savoir-Faire « Arbre de Décision Écrous & Fixations » (4 Variantes — Guide Rapide, Non Rigide)

Ces recettes accélèrent les choix courants tout en laissant la liberté créative si une autre idée est encore plus simple (à valider visuellement). **Règle physique clé (anti-chute au vissage)** : sur toute fermeture où l'arrière n'est plus accessible au doigt (ex. trappe fermée), un écrou posé dans une cuvette peu profonde à jeu libre est poussé par la vis et tombe dedans → choisir obligatoirement une variante qui le retient !

| Variante | Quand la choisir ? | Géométrie simple recommandée |
| :--- | :--- | :--- |
| **V1 — Écrou libre tenu à la main/clé** *(la plus simple)* | Face arrière librement accessible au montage (ex. servo sous trappe ouverte). | Plot plein `R1` + perçage droit traversant + écrou `DIN 985` libre sur la patte (`0` poche écrou !). |
| **V2 — Logement hex profond *Press-Fit* serré** *(simple & `0`-support)* | Trappe fermée / arrière inaccessible, quand une poche latérale compliquerait ou fragiliserait la pièce. | Murs hexagonaux profonds (`≥ h_écrou + 0,5 mm`, ex. `4,5–4,7 mm` en M3) + serrage sur plats (`s_plat + 0,05..0,10 mm`, ex. `5,55–5,60 mm` en M3) + chanfrein d'entrée `0,4 mm` : on enfonce l'écrou à force, il ne tombe plus (`0` surplomb). |
| **V3 — Poche captive `Blind-Back` (toit plein + fente)** | Effort de vissage ou d'arrachement élevé sur face fermée, avec place suffisante pour `t ≥ 2 mm`. | Toit plein `≥ 2,0 mm` derrière l'écrou bloquant la poussée/traction + fente d'enfilage latérale (`d_insert ⟂ d_pull`). |
| **V4 — Taraudage direct métal** | Pièce CNC 2D Alu/Inox (`e ≥ 2–3 mm`). | Taraudage direct + Loctite 243 (`0` écrou ; toujours `0` insert chauffé en résine SLA !). |
