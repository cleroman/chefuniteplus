# Cree (ou reinitialise) le compte administrateur et affiche l'e-mail + le mot de passe.
# Usage : powershell -ExecutionPolicy Bypass -File .\creer-admin.ps1
#         powershell -ExecutionPolicy Bypass -File .\creer-admin.ps1 -Email moi@exemple.com
param([string]$Email = 'admin@chefuniteplus.cd')

$ErrorActionPreference = 'Continue'
$Root = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
Set-Location $Root

function Pause-End { Write-Host ''; Read-Host 'Appuyez sur Entree pour fermer' | Out-Null }

try {
  $py = Join-Path $Root '.venv\Scripts\python.exe'
  if (-not (Test-Path $py) -or -not (Test-Path (Join-Path $Root '.env'))) {
    Write-Host 'Premiere installation en cours (quelques minutes)...' -ForegroundColor Cyan
    & powershell -ExecutionPolicy Bypass -File (Join-Path $Root 'launch.ps1') -SetupOnly
  }
  if (-not (Test-Path $py)) { throw "Installation incomplete : lancez d'abord .\launch.ps1 et corrigez l'erreur affichee." }

  # mot de passe aleatoire (lettres et chiffres, sans caracteres ambigus)
  $chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'.ToCharArray()
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  do {
    $bytes = New-Object byte[] 16; $rng.GetBytes($bytes)
    $pwd = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
  } while ($pwd.ToLower().Contains($Email.Split('@')[0].ToLower()))

  & $py manage.py createadmin --email $Email --password $pwd
  if ($LASTEXITCODE -ne 0) { throw "La creation du compte a echoue (voir le message ci-dessus)." }

  $txt = "Chefuniteplus - compte administrateur`r`nE-mail : $Email`r`nMot de passe : $pwd`r`n"
  Set-Content -Path (Join-Path $Root 'admin-identifiants.txt') -Value $txt -Encoding ASCII

  Write-Host ''
  Write-Host '=============================================' -ForegroundColor Green
  Write-Host " E-mail       : $Email" -ForegroundColor Green
  Write-Host " Mot de passe : $pwd" -ForegroundColor Green
  Write-Host '=============================================' -ForegroundColor Green
  Write-Host 'Copie aussi dans admin-identifiants.txt (supprimez ce fichier apres usage).'
  Write-Host 'Lancez le site : powershell -ExecutionPolicy Bypass -File .\launch.ps1'
  Write-Host 'Puis ouvrez    : http://127.0.0.1:8000/connexion/  puis  /admin/'
} catch {
  Write-Host "ERREUR : $($_.Exception.Message)" -ForegroundColor Red
}
Pause-End
