#Requires -Version 5.1
<#
.SYNOPSIS
  Installe ou met à jour le plugin Antigravity CAD Engineering Studio sur Windows.
.EXAMPLE
  .\install.ps1
  .\install.ps1 -Workspace "C:\Projets\MonDrone" -RestrictHome
#>
param(
    [string]$Workspace = "",
    [string]$SolidCraftCli = "",
    [switch]$RestrictHome
)

$ErrorActionPreference = "Stop"
$RepoUrl = if ($env:CAD_STUDIO_REPO_URL) { $env:CAD_STUDIO_REPO_URL } else { "https://github.com/pamplemousse21/workflow_CAD_AI.git" }
$PluginName = "cad-engineering-studio"

if ($Workspace -ne "") {
    $TargetDir = Join-Path $Workspace ".agents\plugins\$PluginName"
} else {
    $TargetDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\$PluginName"
}

Write-Host "==> [1/3] Installation / mise à jour du plugin Antigravity ($PluginName)"
New-Item -ItemType Directory -Force -Path (Split-Path $TargetDir -Parent) | Out-Null

if (Test-Path (Join-Path $TargetDir ".git")) {
    Write-Host "    Mise à jour Git dans $TargetDir..."
    git -C $TargetDir pull --ff-only
} elseif (Test-Path $TargetDir) {
    $Backup = "$TargetDir.bak.$(Get-Date -Format 'yyyyMMdd_HHmmss')"
    Write-Host "    Sauvegarde de l'existant vers $Backup..."
    Move-Item $TargetDir $Backup
    git clone $RepoUrl $TargetDir
} else {
    Write-Host "    Clonage depuis $RepoUrl vers $TargetDir..."
    git clone $RepoUrl $TargetDir
}

Write-Host "==> [2/3] Détection de solidcraft-cli.exe"
$FoundCli = ""
if ($SolidCraftCli -ne "" -and (Test-Path $SolidCraftCli)) {
    $FoundCli = $SolidCraftCli
} else {
    $Cmd = Get-Command solidcraft-cli -ErrorAction SilentlyContinue
    if ($Cmd) {
        $FoundCli = $Cmd.Source
    } else {
        $Candidates = @(
            "$env:LOCALAPPDATA\SolidCraft\bin\solidcraft-cli.exe",
            "$env:LOCALAPPDATA\Programs\SolidCraft\bin\solidcraft-cli.exe",
            "$env:ProgramFiles\SolidCraft\bin\solidcraft-cli.exe"
        )
        foreach ($c in $Candidates) {
            if (Test-Path $c) { $FoundCli = $c; break }
        }
    }
}

$McpPath = Join-Path $TargetDir "mcp_config.json"
if ($FoundCli -ne "") {
    Write-Host "    SolidCraft CLI trouvé : $FoundCli"
    $McpArgs = if ($RestrictHome) { @("mcp", "--allow-path", $env:USERPROFILE) } else { @("mcp", "--allow-any-path") }
    $Config = @{
        mcpServers = @{
            "cad-studio-solidcraft" = @{
                command = $FoundCli
                args    = $McpArgs
            }
        }
    } | ConvertTo-Json -Depth 5
    Set-Content -Path $McpPath -Value $Config -Encoding UTF8
    Write-Host "    mcp_config.json configuré automatiquement."
} else {
    Write-Warning "solidcraft-cli.exe introuvable. Installez SolidCraft et ajoutez-le au PATH ou éditez $McpPath (voir mcp_config.example.json)."
}

Write-Host "==> [3/3] Terminé !"
Write-Host "Plugin installé dans : $TargetDir"
Write-Host "Ouvrez Antigravity (recommandé : Gemini 4 Neon) dans une nouvelle conversation."
