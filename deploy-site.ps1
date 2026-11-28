# Re-deploy the promo site to surge.sh.
#
# Prerequisites:
#   - surge CLI available as `surge` (npm i -g surge) or `npx surge`
#   - SURGE_TOKEN in the environment:  $env:SURGE_TOKEN = "..." 
#     (get one with `surge token` after logging in once, or from .netrc)
#
# Usage:
#   .\deploy-site.ps1
#   .\deploy-site.ps1 -Project D:\Programs\StardewModSite
param(
    [string]$Project = (Join-Path $PSScriptRoot "site"),
    [string]$Domain  = "stardew-mod-installer.surge.sh"
)

$ErrorActionPreference = "Stop"

if (-not $env:SURGE_TOKEN) {
    Write-Host "SURGE_TOKEN is not set." -ForegroundColor Red
    Write-Host '  $env:SURGE_TOKEN = "<token from surge token>"'
    exit 1
}
if (-not (Test-Path $Project)) {
    Write-Host "project directory not found: $Project" -ForegroundColor Red
    exit 1
}

if (Get-Command surge -ErrorAction SilentlyContinue) {
    & surge --project $Project --domain $Domain
} elseif (Get-Command npx -ErrorAction SilentlyContinue) {
    & npx --yes surge --project $Project --domain $Domain
} else {
    Write-Host "surge CLI not found. Install it: npm i -g surge" -ForegroundColor Red
    exit 1
}