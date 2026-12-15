param([string]$Source = "", [string]$Message = "Mise à jour")
$ErrorActionPreference = "Continue"
$dst = $PSScriptRoot
Set-Location $dst

if ($Source -ne "") {
  if (-not (Test-Path $Source)) { Write-Host "Dossier source introuvable : $Source" -ForegroundColor Red; exit 1 }
  robocopy $Source $dst /E /XD .git .venv __pycache__ /XF db.sqlite3 .env publier.ps1 | Out-Null
  Write-Host "Fichiers copiés depuis $Source" -ForegroundColor Green
}

git add -A
git diff --cached --quiet
if ($LASTEXITCODE -ne 0) { git commit -m $Message } else { Write-Host "Aucune modification à enregistrer." }
git pull --no-rebase --no-edit
if ($LASTEXITCODE -ne 0) { Write-Host "git pull a échoué : réglez le conflit puis relancez." -ForegroundColor Red; exit 1 }
git push
if ($LASTEXITCODE -ne 0) { Write-Host "git push a échoué." -ForegroundColor Red; exit 1 }
Write-Host "Envoyé sur GitHub : Render redéploie automatiquement." -ForegroundColor Green

if ($env:RENDER_DEPLOY_HOOK) {
  try { Invoke-RestMethod -Method Post -Uri $env:RENDER_DEPLOY_HOOK | Out-Null; Write-Host "Déploiement Render demandé." -ForegroundColor Green }
  catch { Write-Host "Le Deploy Hook Render a échoué." -ForegroundColor Yellow }
}
Write-Host "Suivez l'état sur https://dashboard.render.com (attendre « Live »)." -ForegroundColor Cyan
