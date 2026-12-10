param(
    [string]$Assets = (Join-Path $PSScriptRoot '..\..\oldfasterot7.4\Assets'),
    [string]$Automap = (Join-Path $PSScriptRoot '..\..\oldfasterot7.4\Automap'),
    [string]$Html = (Join-Path $PSScriptRoot '..\index.html')
)

$ErrorActionPreference = 'Stop'
$python = Get-Command python -ErrorAction Stop
& $python.Source (Join-Path $PSScriptRoot 'update_atlas.py') `
    --assets $Assets `
    --automap $Automap `
    --html $Html `
    --descriptions (Join-Path $PSScriptRoot '..\data\item_descriptions.json') `
    --quests (Join-Path $PSScriptRoot '..\data\quests.json') `
    --manual-npcs (Join-Path $PSScriptRoot '..\data\manual_npcs.json') `
    --changes (Join-Path $PSScriptRoot '..\data\changes.json') `
    --trade-overrides (Join-Path $PSScriptRoot '..\data\trade_overrides.json')

if ($LASTEXITCODE -ne 0) {
    throw "Falha ao atualizar o Tibia Atlas (código $LASTEXITCODE)."
}
