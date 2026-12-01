param(
    [string]$Assets = (Join-Path $PSScriptRoot '..\..\oldfasterot7.4\Assets'),
    [string]$Automap = (Join-Path $PSScriptRoot '..\..\oldfasterot7.4\Automap'),
    [string]$Client = (Join-Path $PSScriptRoot '..\..\oldfasterot7.4\Tibia.exe'),
    [string]$Html = (Join-Path $PSScriptRoot '..\index.html')
)

$ErrorActionPreference = 'Stop'
$python = Get-Command python -ErrorAction Stop
& $python.Source (Join-Path $PSScriptRoot 'update_atlas.py') `
    --assets $Assets `
    --automap $Automap `
    --client $Client `
    --html $Html `
    --descriptions (Join-Path $PSScriptRoot '..\data\item_descriptions.json') `
    --quests (Join-Path $PSScriptRoot '..\data\quests.json') `
    --changes (Join-Path $PSScriptRoot '..\data\changes.json')

if ($LASTEXITCODE -ne 0) {
    throw "Falha ao atualizar o Tibia Atlas (código $LASTEXITCODE)."
}
