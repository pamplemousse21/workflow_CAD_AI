---
name: cad-seal-gasket-design
description: Spécialiste Étanchéité, Joints Mousse/Élastomère en Rigole & Fermetures Optiques/Plexiglas Directes (éprouvé sur boîtiers étanches IP67, façades optiques/LED et réservoirs fluides/carburant). Utiliser systématiquement dès qu'un boîtier, une façade optique, un capot ou un réservoir nécessite un joint continu en rigole, une fermeture directe sans bague lourde ou une étanchéité IP65/IP67/carburant.
---

# Conception d'Étanchéité, Joints en Rigole & Fermetures Directes (Standard Atelier)

Ce skill codifie les règles géométriques, matériaux et méthodologiques **éprouvées en fabrication réelle** sur des **boîtiers électroniques IP67**, des **réservoirs fluides/carburant SLA** et des **façades optiques/LED haute puissance**. Son objectif : obtenir une étanchéité fiable, compacte, démontable et directement fabricable en impression SLA + découpe laser/plotter, **sans jamais sur-élargir les façades ni empiler de bagues de bridage inutiles**.

---

## 1. Philosophie Atelier — Le Joint Continu en Rigole (« Gorge »)

Ne jamais improviser un joint torique surdimensionné ni ajouter une bague de bridage périphérique quand un **joint plat ou cordon mousse 2,0 mm logé dans une rigole continue + couvercle vissé directement** résout le problème avec **−30 % à −45 % d'encombrement**.

### 1.1 Choix du Matériau de Joint (Matrice Rapide)

| Usage & Température | Matériau recommandé | Épaisseur libre `e_libre` | Largeur coupe `W_joint` | Taux de compression cible | Hauteur comprimée `h_comp` |
|---|---|---:|---:|---:|---:|
| **Boîtier électronique / Façade optique froide (`< 80 °C`)** *(balises, capteurs, capots)* | Mousse silicone ou EPDM cellules fermées (découpe laser/plotter ou cordon mousse) | **`2,00 mm`** (ou `1,50 mm`) | **`2,00 mm`** | **`30 – 45 %`** | **`1,05 – 1,35 mm`** *(ref. standard `1,05 mm`)* |
| **Façade LED forte puissance / Proximité thermique (`80 – 180 °C`)** *(projecteur/optique chaude)* | Mousse silicone HT (`−60 / +200 °C`, Shore `15–25 OO`) ou feuille silicone HT `40–50 ShA` | **`1,50 – 2,00 mm`** (mousse) / **`1,20 – 1,50 mm`** (silicone plein) | **`2,00 – 2,30 mm`** | **`25 – 35 %`** (mousse) / **`15 – 25 %`** (plein) | **`1,00 – 1,35 mm`** *(ref. HT `1,00 mm`)* |
| **Réservoir carburant / Kérosène / Essence / Zone chaude** | **Viton / FKM** (feuille découpée, `65–75 ShA`) — *jamais silicone/EPDM au carburant* | **`1,50 mm`** (ou `1,20 – 1,50 mm`) | **`2,30 – 2,50 mm`** | **`20 – 30 %`** | **`1,05 mm`** *(ref. Viton `1,05 mm`)* |

> [!IMPORTANT]
> **Compression maîtrisée par butée franche obligatoire (« Plan de fermeture ») :**
> Le couvercle (Plexiglas, Polycarbonate, Verre ou Capot SLA) doit **TOUJOURS** venir en appui mécanique franc sur une **portée rigide** (lèvre extérieure ou épaulement de boîtier), **JAMAIS** flotter uniquement sur le joint. C'est la **profondeur de la rigole (`P_gorge = h_comp`)** qui fixe mécaniquement le taux de compression exact, indépendamment du couple de serrage des vis.

---

## 2. Dimensionnement Paramétrique Exact de la Rigole

Toutes les cotes sont pilotées par les paramètres maîtres suivants (zéro chiffre magique) :

```json
{
  "joint_largeur_mm": 2.00,
  "joint_epaisseur_libre_mm": 2.00,
  "joint_hauteur_comprimee_mm": 1.05,
  "jeu_gorge_par_cote_mm": 0.15,
  "gorge_largeur_mm": "joint_largeur_mm + 2 * jeu_gorge_par_cote_mm",
  "gorge_profondeur_mm": "joint_hauteur_comprimee_mm",
  "levre_interieure_min_mm": 1.10,
  "mur_exterieur_min_mm": 1.50,
  "rayon_virage_int_min_mm": 1.50,
  "marge_trou_vis_gorge_min_mm": 0.70,
  "jeu_pcb_cavite_mm": 0.20
}
```

### Règles de Calcul & Garde-Fous Non-Négociables
> [!CAUTION]
> **LOI ABSOLUE GORGE DE JOINT DROITE (`v5.0`) :**
> Les **parois latérales**, le **fond** et le **mur d'appui** de toute gorge de joint / feuillure DOIVENT rester **100 % droits et perpendiculaires au plan du joint** (**`0°` de pente, zéro chanfrein ou biseau SLA *dans* la cavité de joint**). La rampe d'impression SLA `45°` (corbel anti-surplomb) se place **exclusivement *sous / derrière* le bloc de feuillure**, **JAMAIS** à l'intérieur de la rigole !

1. **Largeur de rigole (`W_gorge`) :**
   - `W_gorge = W_joint + 2 × jeu_gorge` avec **`jeu_gorge ∈ [0,10 ; 0,20] mm` par côté** :
     - Pour joint `2,00 mm` → rigole **`2,20 – 2,40 mm`** *(standard compact)*.
     - Pour joint `2,30 mm` → rigole **`2,50 mm`** *(standard HT / carburant)*.
   - **Taux de remplissage comprimé (Volume joint / Volume rigole) :**
     - Élastomère plein (silicone/Viton, incompressible ν ≈ 0,5) : **`<= 85 %`** obligatoire (sinon blocage hydraulique empêchant la fermeture sur la butée !).
     - Mousse cellules fermées (compressible) : **`<= 92 %`** (tolère le foisonnement minimal grâce aux micro-cellules).
     - *Exemple vérifié :* joint mousse `2,00 × 1,50 mm` dans rigole `2,30 × 1,05 mm` → section libre `3,00 mm²` vs rigole `2,42 mm²` (mousse comprimée `30 %` → foisonnement latéral `< 8 %`, remplit `~90 %` sans déborder). Pour un joint mousse **`2,00 × 2,00 mm`**, viser une rigole de **`2,30–2,50 mm × 1,25–1,35 mm`** (compression `32–38 %`) ou `2,40 × 1,20 mm` (`40 %` max).
2. **Empilement latéral minimal (Compacité Ultra-Fine) :**
   - Du bord du PCB au bord extérieur de la coque, l'empilement minimal propre et imprimable en SLA est **SEULEMENT `5,0 à 5,5 mm` par côté** :
     - `jeu_pcb` (`0,20 mm`) + `levre_interieure` (`1,00 – 1,20 mm`) + `W_gorge` (`2,20 – 2,50 mm`) + `mur_exterieur` (`1,50 – 1,60 mm`) = **`4,90 – 5,50 mm`**.
   - **Lèvre intérieure (`>= 1,00 mm`, recommandé `1,10 – 1,20 mm`) :** empêche le joint de glisser vers l'électronique et sert de barrière anti-poussière/anti-flash.
   - **Mur extérieur (`>= 1,50 mm`) :** encaisse la pression latérale du joint + sert de feuillure / plan de fermeture du couvercle.
3. **Continuité géométrique 360° & Interdiction des Pics Aigus (`v4.5.3`) :**
   - Boucle strictement fermée, **zéro pic aigu / zéro `V` pointu** : pour tout joint cordon mousse/EPDM `Ø 2 mm` (ou joint plat découpé sur trappe), imposer un **rayon de virage généreux `R_gorge ≥ 5,0 – 8,0 mm` sur 100 % des sommets** (y compris au sommet d'un toit `45°` d'impression : un arc tangent **`R 6–8 mm`** en haut d'un toit `△ 45°` s'imprime `0`-support avec `< 2 mm` de crête et permet au joint de se poser proprement sans plier ni sortir de sa gorge !). Raccords **G1 tangents** minimum (G2 sur contournements courbes).
   - **Zéro rupture de rigole** par un trou de vis, un passage de câble ou une encoche.

---

## 3. Les 3 Topologies Éprouvées d'Intégration Vis ↔ Joint

Choisir explicitement l'une de ces 3 topologies selon la géométrie de la pièce :

### Topologie 1 — Vis Alignées Hors-Joint dans l'Axe Structurel *(Compacité Maximale)*
- **Principe :** **2 vis uniquement** (Nord + Sud, parfaitement alignées dans l'axe des lames / nervures structurelles), placées **à l'extérieur** de la boucle fermée du joint. **Zéro vis sur les flancs Est/Ouest !**
- **Bénéfice majeur :** réduit la largeur totale au strict minimum (`largeur PCB + ~10–11 mm`), supprime toute bague de bridage et aligne la reprise mécanique dans les zones les plus rigides (lames).
- **Condition :** distance bord extérieur gorge → bord alésage vis **`>= 0,70 mm`** (idéal `>= 1,0 mm`), raideur suffisante du couvercle entre les 2 vis (`e >= 2,0 mm` PMMA/PC/Verre sur portée `<= 60 mm` → flèche milieu `< 0,08 mm` sous charge de compression mousse `~0,15 N/mm`).

### Topologie 2 — Contournement Lisse Rentrant G1/G2 des Vis & Gaines — **OBLIGATOIRE SUR TUBES / RÉSERVOIRS POUR OUVERTURE MAXIMALE**
- **Principe (LOI ANTI-ÉTRANGLEMENT & ZÉRO POLYGONE FACETTÉ) :** sur tout réservoir, tube ou boîtier cylindrique comportant des vis de couvercle et/ou des gaines de rails/câbles en périphérie, **INTERDICTION ABSOLUE** de rétrécir tout le diamètre interne en un col facetté/polygonal pour faire passer un joint circulaire *à l'intérieur* des vis !
- **Règle obligatoire :**
  1. **Ouverture interne maximale** : conserver la paroi circulaire lisse au rayon maximal (`R_cav`) sur tous les secteurs libres entre les gaines/vis (accès maximal mains, poches, raccords).
  2. **Rigole continue périphérique à lobes lisses G1/G2** : faire courir la rigole du joint (`W_gorge = 2,20–2,50 mm`) au plus près de la périphérie sur les grands arcs circulaires lisses, et la faire **contourner localement vers l'intérieur chaque vis et chaque gaine/tunnel par des arcs circulaires tangents G1/G2 purs (`R >= 2,0 mm`, `0` polygone facetté, `0` cassure anguleuse !)** — les vis et gaines restent **100 % hors-joint** (zéro fuite possible !) tout en préservant une **grande ouverture propre et fluide** !
  3. **Règle Sketch :** utiliser uniquement des arcs circulaires analytiques + congés tangents (`Tangent` + `Equal` + `Symmetry`, zéro `Fix`, zéro discrétisation polygonale brute), en pilotant chaque lobe de contournement par `R_bossage_vis + marge_trou_gorge (>= 0,70 mm)`.

### Topologie 3 — Rigole + Languette de Compression (« Chicane IP67 »)
- **Principe :** le capot/couvercle imprimé porte une **languette continue** (`W_languette = W_gorge - 1,0 mm`, ex. `1,50 mm` dans une rigole de `2,50 mm`) qui descend comprimer le joint au fond de la rigole tout en créant une **chicane labyrinthique + auto-centrage mécanique**.
- **Usage :** capots SLA sur coque SLA (boîtiers, ogives amovibles, coiffe optique SLA). Non applicable à un vitrage plat découpé 2D.

### Topologie 4 — Playbook Porte / Trappe Technique & Aéro Élégante (Joint Festonné Contournant les Vis « Style Réservoir / Carter » + Zéro Pointe de Flèche — `v4.5.4`)
- **Principe (OUVERTURE MAXIMALE + PORTE COMPACTE + ZÉRO BANDE MORTE + ZÉRO PIC AIGU) :** sur toute trappe de visite étanche (aile, fuselage, tube, boîtier) :
  - **INTERDICTION** des grands pentagones pointus en « pointe de flèche » (`∨`) qui cassent le joint dans un angle aigu.
  - **INTERDICTION** de la **grosse bande morte rectiligne** qui passe bêtement en retrait derrière une rangée de vis et gaspille `8–12 mm` d'ouverture utile tout en grossissant inutilement la porte !
- **Recette standard éprouvée (souple & adaptable — même élégance que Topologie 2 « Réservoir ») :**
  1. **Rigole de joint `360°` festonnée autour des vis (`G1` en `S`, `R_gorge ≥ 4–6 mm`)** : **ENTRE les vis**, la rigole court **au plus près du bord extérieur de la porte** (`mur_ext ≈ 1,8–2,2 mm`) pour offrir l'**ouverture utile maximale dans une porte la plus petite possible** ; **AU DROIT de chaque trou de vis**, la rigole **plonge localement vers l'intérieur en courbe douce `G1` (arcs tangents `R ≥ 4–6 mm`, `0` angle vif, `0` pic aigu !)** pour contourner proprement la vis (vis **`100 %` hors-joint**, marge trou-vis ↔ gorge `≥ 0,70–1,0 mm`). *(Option complémentaire si le bord extérieur est libre : contour extérieur de la porte également légèrement galbé/lobe autour des vis pour réduire encore l'encombrement.)*
  2. **Ouverture utile parallèle à la rigole** : l'ouverture découpée suit le même contour festonné (offset constant `lèvre_int ≥ 1,2–1,5 mm`), avec toit côté `+build_axis` **`≤ 42°` à sommet arrondi `R = 6–8 mm`** (zéro pointe aiguë, imprimabilité fluide).
  3. **Épaulement de feuillure uniforme & rétention écrous** : lèvre intérieure régulière sur tout le tour + logements écrous **anti-chute** derrière les vis (*press-fit* hex profond `≥ h_écrou + 0,5 mm`, `s_plat + 0,05..0,10 mm`, chanfrein `0,4 mm`, ou `Blind-Back` selon `cad-mechanical-patterns`).

---

## 4. Fermeture Directe Transparente (Plexiglas / PC / Verre) — Zéro Bague Inutile

1. **Vissage direct dans la vitre/couvercle :**
   - **PMMA (Plexiglas) ou Polycarbonate (`2,0 – 4,0 mm`) :** découpe laser/CNC 2D avec trous de passage (`Ø d_vis + 0,3 mm`, ex. `Ø 2,8 mm` pour `M2,5`) + **fraisure `90°` non-traversante** (`Ø 5,2 × prof. 1,2 mm` pour `ISO 10642 M2,5` dans `e >= 2,0 mm`, laissant `>= 0,8 mm` de fût cylindrique sous cône) pour un affleurement aérodynamique parfait (`0` marche).
   - **Verre Borosilicate AR (`2,0 mm`, obligatoire si LEDs 200 W à `< 4 mm` et flux thermique soutenu) :** **INTERDICTION** de visser une tête fraisée métal `90°` directement sur verre nu (concentration de contrainte → casse). Utiliser soit :
     - un **trou cylindrique `Ø 3,0–3,2 mm` + rondelle épaulée silicone/PEEK + vis tête plate ultra-basse (`ISO 7380` / tête cylindrique basse affleurante dans lamage lisse)**, OU
     - une **feuillure de retenue affleurante + pontet discret aux 2 extrémités N/S** dans l'axe des lames (sans jamais toucher aux flancs Est/Ouest !).
2. **Jeu périphérique en feuillure :**
   - Prévoir **`0,20 – 0,35 mm`** de jeu radiale autour de la vitre dans sa feuillure (dilatation différentielle PMMA/PC/Verre vs résine SLA + tolérance découpe laser).
   - **Couverture sur le joint :** le bord de la vitre doit recouvrir **100 % de la largeur du joint + `>= 0,70 mm` d'appui rigide** sur le plan de fermeture extérieur (ex. `marge_plexi_mm >= 0,70 mm`).
3. **Écrous prisonniers derrière le couvercle (Règle SLA absolue) :**
   - **ZÉRO insert laiton à chaud en résine SLA.** Toujours loger un **écrou Nylstop** (`M2` / `M2,5` / `M3`) dans une poche hexagonale dédiée (`AF + 0,20 mm`, ex. `M2,5` → `5,20 mm`), **accessible par une fente latérale ouverte** (vérifiée sans piège à résine ni collision de glissement).

---

## 5. Passages Câbles, Soudures & Loi Absolue Réservoirs

1. **Intégration dès le Master Sketch :** représenter sur la **même esquisse maîtresse de façade** : les **plages de soudure fils**, le **rayon de courbure des fils**, la **rigole du joint**, les **vis du couvercle**, les **vis du PCB** et l'**enveloppe extérieure**. Vérifier qu'aucun fil ne croise la rigole (les fils sortent **vers l'arrière à l'intérieur** de la boucle du joint, jamais par-dessus le joint !).
2. **LOI ABSOLUE RÉSERVOIRS (`AGENTS.md` §7) :** **INTERDICTION ABSOLUE** de percer un micro-évent anti-succion sur un réservoir étanche. La succion SLA se gère exclusivement par le profil de slicing lent (`SlowBottom`).

---

## 6. Checklist d'Audit Étanchéité (À Vérifier avant Tout Jalons R1 / R2 / R3)

- [ ] **Boucle 360° continue G1/G2 & Grande Ouverture Maximale** : rigole fermée en vrais arcs circulaires tangents (`R_int >= 1,50–2,00 mm`, zéro polygone facetté, zéro rétrécissement inutile de l'ouverture — contournement local lisse des vis et gaines hors-joint !).
- [ ] **Compression contrôlée par butée** : `h_comp = P_gorge`, taux `25–45 %` (mousse) ou `15–30 %` (élastomère plein), remplissage `<= 85 %` (plein) / `<= 92 %` (mousse).
- [ ] **Parois SLA imprimables** : lèvre intérieure `>= 1,00 mm`, mur extérieur `>= 1,50 mm`, marge trou-vis ↔ gorge `>= 0,70 mm`.
- [ ] **Zéro bague superflue & compacité maximale** : empilement latéral vérifié (`~5,0–5,5 mm` si topologie 2 vis N/S), zéro vis inutile sur les flancs critiques aéro.
- [ ] **Compatibilité thermique & chimique** : matériau joint et matériau vitre validés face à `T_max` (LED 200 W / moteur / carburant).
- [ ] **Démontabilité & SLA** : écrous Nylstop en poches accessibles (`+0,20 mm` AF), zéro piège à résine dans la rigole (orientation plateau vérifiée), **0 évent sur réservoir**.
