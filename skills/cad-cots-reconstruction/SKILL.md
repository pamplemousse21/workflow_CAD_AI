---
name: cad-cots-reconstruction
description: Méthodologie complète de reconstruction CAO 3D haute fidélité de composants du commerce (COTS : servomoteurs, moteurs, turbines, EDF, pompes, capteurs, LiDAR, caméras, batteries, connecteurs, cartes PCB) à partir d'une enquête exhaustive multi-sources (datasheets PDF, plans cotés officiels, photos multi-angles) pour des intégrations 3D zéro-collision et ultra-réalistes.
---

# Reconstruction CAO Haute Fidélité de Composants COTS (`cad-cots-reconstruction`)

Ce skill s'active dès qu'un assemblage nécessite un **composant du commerce (COTS)** introuvable en STEP officiel, ou dont le modèle 3D existant est un bloc simpliste/imprécis risquant de fausser les jeux mécaniques, les passages câbles/durites ou le réalisme visuel.

**Principe fondamental : ZÉRO pavé approximatif, ZÉRO cote inventée, ZÉRO forme hallucinée de mémoire (VETO BLOQUANT ANTI-HALLUCINATION COTS).**

> **RÈGLE D'OR BLOQUANTE** : **INTERDICTION ABSOLUE** de modéliser un composant COTS de mémoire ou à partir d'un simple texte ! Avant d'écrire une seule ligne de CAO, le bâtisseur DOIT avoir **inspecté visuellement via `read_file` au moins 1 vraie photo produit réelle** (ou plan coté illustré constructeur) ET livrer une **planche comparative Side-by-Side `Vraie Photo Produit ↔ Modèle 3D HQ`** prouvant la fidélité exacte de la silhouette, des proportions, des ports et des pattes de fixation. Tout COTS créé sans photo vérifiée reçoit un **VETO immédiat**.

---

> **RÈGLE `LOOKUP-FIRST` VISSERIE / ÉCROUS / JOINTS (`v5.0.2`)** : Avant toute modélisation d'une vis, d'un écrou, d'une rondelle ou d'un joint torique standard, exécuter **`cad_hardware_library.py lookup`** dans la bibliothèque globale **`~/.gemini/config/cad-library/fasteners/`** (`EXIT 0` → réutiliser le STEP existant). **INTERDICTION** de les recréer à la volée : si absent (`EXIT 1`), générer **UNE SEULE FOIS** via `cad_hardware_library.py generate` (vrai profil ISO/DIN + couleurs AP214 inox/12.9/EPDM + bague nylon PA66 bleue séparée pour `DIN985` + réf. fournisseur en stock).

## Phase 1 — Enquête Documentaire & Métrologique Exhaustive
1. **Recherche multi-sources obligatoire (`search_web` + `browser` si galeries/PDF dynamiques)** :
   - **Datasheet & Plan coté officiel constructeur** (`*Drawing.PDF`, `*DataSheet.PDF`, fiches techniques 2D) : dimensions hors-tout (`L × W × H` ou `Ø × L`), tolérances, entraxes et diamètres exacts de fixation, déports d'axes/arbres, normes de filetage/cannelures, masse réelle ;
   - **Photos haute résolution 6 angles** (face, dos, gauche, droite, dessus, dessous + gros plans connecteurs, oreilles, sorties de câbles, dissipateurs/ailettes, gravures, matériaux et couleurs anodisées réelles) ;
   - **Références communautaires (`GrabCAD`, `GitHub`, distributeurs)** : à utiliser uniquement comme recoupement visuel, **toujours re-vérifiées contre la datasheet constructeur**.
2. **Table de Vérité Métrologique (`COTS_<Nom>_Spec.json`)** :
   - Distinguer explicitement dans le JSON :
     - `certified_datasheet_mm` : cotes garanties par le plan officiel ;
     - `photo_calibrated_mm` : détails secondaires mesurés par proportionnalité sur photo orthographique ;
     - `keep_out_envelopes` : **toutes les zones d'encombrement cachées qui font échouer les intégrations** — rayon de courbure minimal des câbles/durites, connecteur branché (`XT60/MT60/JST/Festo`), sortie passe-fil caoutchouc, débattement complet d'un palonnier/axe/hélice, cône optique/capteur, dégagement outil de serrage, ailettes de refroidissement.

---

## Phase 2 — Repère Canonique & Paramètres Maîtres (`0 Fix / 0 DOF`)
1. **Repère fonctionnel canonique** : placer l'origine sur un repère naturel d'assemblage (centre d'alésage/axe de rotation, face d'appui des oreilles ou centre géométrique de la bride) afin que le composant se monte directement dans n'importe quel assemblage sans calcul d'offset obscur.
2. **Table de paramètres nommés complète** (`parameters.add` dans SolidCraft) : cotes enveloppe, entraxes, rayons de congés, hauteurs de capots, axe de sortie, dimensions passe-fil/connecteur.
3. **Loi Zéro-`Fix`** : 100 % des esquisses à `0` point `Fix` hors origine, `0 DOF`, contraintes géométriques maximisées (`Symmetry`, `Equal`, `Concentric`, `Tangent`) et cotes visibles minimales.

---

## Phase 3 — Modélisation Haute Fidélité (100 % SolidCraft MCP Natif)
1. **Corps multi-pièces fidèles** :
   - Séparer les sous-corps réels (boîtier central, capots haut/bas, dissipateurs/ailettes CNC, brides/oreilles, visserie apparente, rotor/pales/arbres cannelés, palonnier/accessoire livré) plutôt qu'un bloc monolithique ;
   - Modéliser les **détails fonctionnels et esthétiques majeurs** : ailettes de refroidissement, gorges de maintien/colliers, chanfreins/congés d'arêtes, bossages de roulements, vis d'assemblage constructeur.
2. **Connectique, Passe-fils & Amorces Souples (OBLIGATOIRE)** :
   - Toujours modéliser le **passe-fil anti-arrachement** et une **amorce rigide de câble/durite (`10–15 mm`)** ou le **connecteur mâle/femelle réel** sortant du boîtier : c'est la seule garantie d'éviter qu'une cloison ou un rail ne vienne cisailler le câble à l'assemblage !
3. **Zone de débattement / Keep-Out (si organe mobile ou optique)** :
   - Ajouter si pertinent un corps dédié semi-transparent ou un paramètre d'angle (`angle_palonnier`, `cone_optique`) pour tester les courses extrêmes (`±max°`) dans l'assemblage parent.
4. **Matériaux & Apparences PBR Réalistes** :
   - Assigner la masse/densité SI cohérente avec la datasheet (`m_réelle ± 5 %`) et les vrais rendus PBR constructeur (aluminium brossé/anodisé, inox, laiton, cuivre, caoutchouc noir mat, PCB, câbles multicolores).

---

## Phase 4 — Audit Métrologique & Visuel Comparatif (`Photo Réelle ↔ 3D`)
1. **Contrôle CAO strict** :
   - Reload `.sc` : **`0` erreur, `0` warning, `0 Fix ≠ origin`, `0 DOF`, `0` corps ouvert** ;
   - `inspect.interference {}` : **`0,000 mm³`** de collision interne non intentionnelle ;
   - `measure {}` : vérifier la Bounding Box à **`±0,1 mm`** de la datasheet sur chaque cote critique ;
   - Export **STEP AP242** valide (`isValid == True`, `ΔV < 0,05 %`).
2. **Vérification visuelle comparative OBLIGATOIRE (`Side-by-Side Vraie Photo ↔ 3D HQ` via `read_file`)** :
   - Générer une planche **Side-by-Side juxtaposant la vraie photo constructeur réelle à gauche et le modèle 3D HQ reconstruit sous le même angle à droite** (plus les vues cotées `L × W × H`) et l'inspecter via `read_file` — si la silhouette, les ports, les pattes ou les couleurs ne correspondent pas à la vraie photo, **VETO immédiat et reprise totale** !

---

## Phase 5 — Livrables Réutilisables & Validation Exécutable (`cots_passport_auditor.py`)
- `COTS_<Nom>_HQ.sc` (source paramétrique éditable `0 Fix / 0 DOF`)
- `COTS_<Nom>_HQ.step` (échange universel AP242 prêt à insérer dans tout assemblage)
- `COTS_Refs/<Nom>_real.{jpg,png}` (vraie photo constructeur sauvegardée localement et inspectée via `read_file`)
- `preview_COTS_<Nom>_SideBySide.png` (planche comparative obligatoire **Vraie Photo ↔ 3D HQ même angle** vérifiée via `read_file`)
- Entrée certifiée dans `cots_manifest.json` validée par le script exécutable du plugin (**`EXIT 0 = PASS` obligatoire**, **`EXIT 2 = VETO BLOQUANT`**) :
  ```bash
  python3 ~/.gemini/config/plugins/cad-engineering-studio/scripts/cots_passport_auditor.py <cots_dir> --manifest <cots_manifest.json> --check-bbox --json <audit_cots.json>
  ```
