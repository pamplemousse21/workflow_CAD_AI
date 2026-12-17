# Changelog — CAD Engineering Studio

Toutes les évolutions notables de ce plugin Antigravity sont documentées ici.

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
