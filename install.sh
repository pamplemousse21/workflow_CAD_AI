#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# CAD Engineering Studio — Installeur & Mise à jour (Antigravity + SolidCraft)
# Repo: https://github.com/pamplemousse21/workflow_CAD_AI
# ==============================================================================

REPO_URL="${CAD_STUDIO_REPO_URL:-https://github.com/pamplemousse21/workflow_CAD_AI.git}"
PLUGIN_NAME="cad-engineering-studio"
TARGET_DIR="${HOME}/.gemini/config/plugins/${PLUGIN_NAME}"
BIN_DIR="${HOME}/.local/bin"
RESTRICT_HOME=false
SOLIDCRAFT_CLI_PATH=""

usage() {
  cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Options:
  --workspace <DIR>       Installer dans un projet précis (<DIR>/.agents/plugins/cad-engineering-studio)
                          au lieu du dossier global (~/.gemini/config/plugins/cad-engineering-studio).
  --solidcraft-cli <BIN>  Chemin explicite vers le binaire solidcraft-cli.
  --restrict-home         Remplace --allow-any-path par --allow-path "$HOME" dans mcp_config.json local.
  -h, --help              Afficher cette aide.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --workspace)
      TARGET_DIR="$2/.agents/plugins/${PLUGIN_NAME}"
      shift 2
      ;;
    --solidcraft-cli)
      SOLIDCRAFT_CLI_PATH="$2"
      shift 2
      ;;
    --restrict-home)
      RESTRICT_HOME=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Option inconnue: $1" >&2
      usage
      exit 1
      ;;
  esac
done

echo "==> [1/4] Installation / mise à jour du plugin Antigravity (${PLUGIN_NAME})"
mkdir -p "$(dirname "${TARGET_DIR}")"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"

if [[ -n "${SCRIPT_DIR}" && -f "${SCRIPT_DIR}/plugin.json" && "${SCRIPT_DIR}" == "${TARGET_DIR}" ]]; then
  echo "    Dossier cible déjà actif (${TARGET_DIR})."
  if [[ -d "${TARGET_DIR}/.git" ]]; then
    echo "    Synchronisation Git (pull --ff-only)..."
    git -C "${TARGET_DIR}" pull --ff-only || echo "    [Info] Pull ignoré (modifications locales ou branche non suivie)."
  fi
elif [[ -d "${TARGET_DIR}/.git" ]]; then
  echo "    Plugin existant détecté dans ${TARGET_DIR} -> mise à jour..."
  git -C "${TARGET_DIR}" pull --ff-only
elif [[ -d "${TARGET_DIR}" ]]; then
  echo "    [Attention] ${TARGET_DIR} existe déjà mais n'est pas un dépôt Git."
  BACKUP_DIR="${TARGET_DIR}.bak.$(date +%Y%m%d_%H%M%S)"
  echo "    Sauvegarde vers ${BACKUP_DIR}..."
  mv "${TARGET_DIR}" "${BACKUP_DIR}"
  git clone "${REPO_URL}" "${TARGET_DIR}"
else
  echo "    Clonage depuis ${REPO_URL} vers ${TARGET_DIR}..."
  git clone "${REPO_URL}" "${TARGET_DIR}"
fi

echo "==> [2/4] Détection de solidcraft-cli"
detect_solidcraft_cli() {
  if [[ -n "${SOLIDCRAFT_CLI_PATH}" && -x "${SOLIDCRAFT_CLI_PATH}" ]]; then
    echo "${SOLIDCRAFT_CLI_PATH}"
    return 0
  fi
  if command -v solidcraft-cli >/dev/null 2>&1; then
    command -v solidcraft-cli
    return 0
  fi

  local candidates=(
    "${HOME}"/Applications/SolidCraft*/solidcraft-*/bin/solidcraft-cli
    "${HOME}"/Applications/SolidCraft*/bin/solidcraft-cli
    "/Applications/SolidCraft.app/Contents/MacOS/solidcraft-cli"
    "/opt/SolidCraft/bin/solidcraft-cli"
    "/usr/local/bin/solidcraft-cli"
  )
  local found=""
  for c in "${candidates[@]}"; do
    if [[ -x "$c" ]]; then
      found="$c"
    fi
  done
  if [[ -n "${found}" ]]; then
    echo "${found}"
    return 0
  fi
  return 1
}

FOUND_SC=""
if FOUND_SC="$(detect_solidcraft_cli)"; then
  echo "    SolidCraft CLI trouvé : ${FOUND_SC}"
  if ! command -v solidcraft-cli >/dev/null 2>&1; then
    mkdir -p "${BIN_DIR}"
    ln -sf "${FOUND_SC}" "${BIN_DIR}/solidcraft-cli"
    echo "    Lien symbolique créé : ${BIN_DIR}/solidcraft-cli -> ${FOUND_SC}"
    if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
      echo "    [Important] Ajoutez ${BIN_DIR} à votre PATH (~/.bashrc ou ~/.zshrc) :"
      echo "        export PATH=\"\$HOME/.local/bin:\$PATH\""
    fi
  fi
else
  echo "    [Attention] solidcraft-cli introuvable automatiquement."
  echo "    Installez SolidCraft puis créez un lien vers ~/.local/bin/solidcraft-cli"
  echo "    ou adaptez ${TARGET_DIR}/mcp_config.json (voir mcp_config.example.json)."
fi

echo "==> [3/4] Configuration MCP"
if [[ "${RESTRICT_HOME}" == "true" ]]; then
  cat > "${TARGET_DIR}/mcp_config.json" <<EOF
{
  "mcpServers": {
    "cad-studio-solidcraft": {
      "command": "solidcraft-cli",
      "args": [
        "mcp",
        "--allow-path",
        "${HOME}"
      ]
    }
  }
}
EOF
  echo "    mcp_config.json restreint à --allow-path ${HOME}"
else
  echo "    mcp_config.json configuré en mode portable (solidcraft-cli mcp --allow-any-path)."
fi

echo "==> [4/4] Diagnostic des outils complémentaires (optionnels)"
check_tool() {
  local label="$1"
  local cmd="$2"
  if command -v "${cmd}" >/dev/null 2>&1; then
    printf "    [OK]      %-24s (%s)\n" "${label}" "$(command -v "${cmd}")"
  else
    printf "    [ABSENT]  %-24s (optionnel)\n" "${label}"
  fi
}

check_tool "SolidCraft CLI" "solidcraft-cli"
check_tool "FreeCAD (OCCT backup)" "freecadcmd"
check_tool "Gmsh (maillage FEM)" "gmsh"
check_tool "CalculiX (solveur FEM)" "ccx"
check_tool "OpenFOAM (solveur CFD)" "simpleFoam"
check_tool "Python 3" "python3"

echo ""
echo "Installation terminée !"
echo "Plugin installé dans : ${TARGET_DIR}"
echo ""
echo "Prochaines étapes dans Antigravity (modèle recommandé : Gemini 4 Neon) :"
echo "  1. Ouvrez une nouvelle conversation (le plugin est découvert automatiquement)."
echo "  2. (Optionnel) Pour voir l'IA modéliser en direct : ouvrez SolidCraft Desktop"
echo "     puis activez Preferences -> Assistant -> Agents through MCP -> Let AI agents connect."
echo "  3. Pour mettre à jour plus tard : cd \"${TARGET_DIR}\" && git pull"
