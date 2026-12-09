<#
.SYNOPSIS
  Chefuniteplus - installation et lancement (Django + SQLite, Windows PowerShell 5.1 ou 7+).
  Aucun serveur de base de donnees a installer : la base est le fichier db.sqlite3.

.EXAMPLE
  .\launch.ps1                                  # installe (1re fois) puis lance http://127.0.0.1:8000
  .\launch.ps1 -DevSeed                         # + taux, documents legaux fictifs et district de demo (DEV)
  .\launch.ps1 -SetupOnly -CreateAdmin vous@exemple.cd
  .\launch.ps1 -SetupOnly -CreateAdmin vous@exemple.cd -AdminPassword 'MotDePasse2026!'   # sans question ; recree/reinitialise le compte
  .\launch.ps1 -Production -Port 8080
  .\launch.ps1 -SetupOnly -CreateDpg dpg@exemple.cd   # compte Directeur General Pedagogique
  .\launch.ps1 -DevCode adresse@exemple.cd      # DEV : code 2FA sans telephone (ou -DevCode CLEBASE32)
  .\launch.ps1 -Test                            # lance les tests
  .\launch.ps1 -Maintenance                    # relances d'inscription, expirations (a planifier chaque jour)
  .\launch.ps1 -Backup                          # copie coherente de la base dans .\backups

  Si l'execution de scripts est bloquee :
  powershell -ExecutionPolicy Bypass -File .\launch.ps1
#>
[CmdletBinding()]
param(
  [int]$Port = 8000,
  [string]$BindAddress = '127.0.0.1',
  [switch]$DevSeed,
  [switch]$SetupOnly,
  [switch]$Reset,
  [switch]$TestAccounts,
  [switch]$Auto,
  [switch]$Production,
  [switch]$Test,
  [switch]$Backup,
  [switch]$Maintenance,
  [string]$CreateAdmin,
  [string]$CreateDpg,
  [string]$AdminPassword,
  [string]$DevCode
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$Root    = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$EnvFile = Join-Path $Root '.env'
$Venv    = Join-Path $Root '.venv'
$Utf8    = New-Object System.Text.UTF8Encoding($false)   # UTF-8 sans BOM
$env:PYTHONUTF8 = '1'

function Info($m) { Write-Host "[cup] $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "[ ok] $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[att] $m" -ForegroundColor Yellow }
function Pause-End { if ($Host.Name -eq 'ConsoleHost') { Read-Host 'Appuyez sur Entree pour fermer' | Out-Null } }
function Fail($m) { Write-Host "[err] $m" -ForegroundColor Red; Pause-End; exit 1 }

if (-not (Test-Path (Join-Path $Root 'manage.py'))) { Write-Host '[err] Lancez le script depuis le dossier du projet (celui qui contient manage.py).' -ForegroundColor Red; return }

function New-RandomBytes([int]$n) {
  $b = New-Object byte[] $n
  $rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
  $rng.GetBytes($b); $rng.Dispose(); return $b
}
function New-Alnum([int]$n) {
  $chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
  $sb = New-Object System.Text.StringBuilder
  while ($sb.Length -lt $n) {
    foreach ($x in (New-RandomBytes ($n * 2))) {
      if ($sb.Length -ge $n) { break }
      if ($x -lt 232) { [void]$sb.Append($chars[$x % $chars.Length]) }   # 232 = 4*58 : pas de biais
    }
  }
  return $sb.ToString()
}
function New-Hex([int]$nBytes) { ((New-RandomBytes $nBytes) | ForEach-Object { $_.ToString('x2') }) -join '' }
function New-B64([int]$nBytes) { [Convert]::ToBase64String((New-RandomBytes $nBytes)) }

function Set-EnvValues([string]$path, [hashtable]$values) {
  $lines = New-Object System.Collections.Generic.List[string]
  $done = @{}
  foreach ($line in [IO.File]::ReadAllLines($path, $Utf8)) {
    $replaced = $false
    foreach ($k in $values.Keys) {
      if ($line -match ('^' + [regex]::Escape($k) + '=')) { $lines.Add("$k=$($values[$k])"); $done[$k] = $true; $replaced = $true; break }
    }
    if (-not $replaced) { $lines.Add($line) }
  }
  foreach ($k in $values.Keys) { if (-not $done.ContainsKey($k)) { $lines.Add("$k=$($values[$k])") } }
  [IO.File]::WriteAllLines($path, $lines.ToArray(), $Utf8)
}
function Read-EnvValue([string]$path, [string]$key) {
  foreach ($line in [IO.File]::ReadAllLines($path, $Utf8)) {
    if ($line -match ('^' + [regex]::Escape($key) + '=(.*)$')) { return $Matches[1].Trim() }
  }
  return ''
}

function Find-Python {
  foreach ($c in @(@('py', '-3'), @('python'), @('python3'))) {
    $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    try {
      $extra = @(); if ($c.Length -gt 1) { $extra = $c[1..($c.Length - 1)] }
      $v = & $cmd.Source @extra -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
      if ($LASTEXITCODE -eq 0 -and [version]$v -ge [version]'3.10') { return @{ Exe = $cmd.Source; Args = $extra; Version = $v } }
    } catch { }
  }
  return $null
}

try {
  # ------------------------------------------------------------- Python
  Info 'Verification de Python (>= 3.10)'
  $py = Find-Python
  if (-not $py -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Info 'Python introuvable : installation automatique via winget (patientez quelques minutes)'
    & winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    $py = Find-Python
  }
  if (-not $py) { Fail 'Python 3.10+ introuvable. Installez-le depuis https://www.python.org/downloads/ (cochez "Add python.exe to PATH").' }
  Ok "Python $($py.Version)"

  # --------------------------------------------------------------- .env
  if (-not (Test-Path $EnvFile)) {
    Info 'Generation de .env (secrets aleatoires)'
    Copy-Item (Join-Path $Root '.env.example') $EnvFile
    Set-EnvValues $EnvFile @{
      DJANGO_SECRET_KEY    = (New-Alnum 64)
      APP_HASH_PEPPER      = (New-Hex 32)
      FIELD_ENCRYPTION_KEY = (New-B64 32)
      DJANGO_DEBUG         = $(if ($Production) { '0' } else { '1' })
    }
    Ok '.env cree (ignore par git). Sauvegardez-le avec db.sqlite3 : perdre le pepper ou la cle invalide les codes et le 2FA.'
  }
  if ((Read-EnvValue $EnvFile 'DJANGO_SECRET_KEY') -like 'CHANGE_ME*') { Fail '.env contient encore CHANGE_ME : supprimez-le pour le regenerer.' }
  if ($Production -and (Read-EnvValue $EnvFile 'DJANGO_DEBUG') -ne '0') { Fail 'Mode -Production : mettez DJANGO_DEBUG=0 dans .env.' }
  if ($Production -and $DevSeed) { Fail '-DevSeed est interdit avec -Production.' }

  # ---------------------------------------------------------------- venv
  $venvPy = Join-Path $Venv 'Scripts\python.exe'
  if (-not (Test-Path $venvPy)) {
    Info 'Creation de l''environnement virtuel (.venv)'
    & $py.Exe @($py.Args) -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail 'Creation du venv impossible.' }
  }
  $req = Join-Path $Root 'requirements.txt'
  $stamp = Join-Path $Venv '.requirements.sha256'
  $reqSum = (Get-FileHash -Algorithm SHA256 -Path $req).Hash
  if (-not (Test-Path $stamp) -or ([IO.File]::ReadAllText($stamp).Trim() -ne $reqSum)) {
    Info 'Installation des dependances (pip)'
    $wheels = Join-Path $Root 'wheels'
    if ((Test-Path $wheels) -and (Get-ChildItem $wheels -Filter '*.whl' -ErrorAction SilentlyContinue)) {
      Info 'Installation hors ligne depuis le dossier wheels'
      & $venvPy -m pip install --disable-pip-version-check --no-index --find-links $wheels -r $req
    } else {
      & $venvPy -m pip install --disable-pip-version-check -r $req
    }
    if ($LASTEXITCODE -ne 0) {
      Fail ('pip install a echoue : pas d''acces a internet (DNS/proxy) ? Sur un PC connecte, executez : ' +
            'py -m pip download -r requirements.txt -d wheels  puis copiez le dossier wheels ici et relancez.')
    }
    [IO.File]::WriteAllText($stamp, $reqSum)
  }
  Ok 'dependances Python pretes'

  Set-Location $Root
  function Manage { & $venvPy manage.py @args; if ($LASTEXITCODE -ne 0) { Fail "manage.py $($args -join ' ') a echoue." } }

  if ($Backup) {
    $dir = Join-Path $Root 'backups'; New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $dest = Join-Path $dir ("db-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.sqlite3')
    $code = "import sqlite3,sys; s=sqlite3.connect('db.sqlite3'); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()"
    & $venvPy -c $code $dest
    if ($LASTEXITCODE -ne 0) { Fail 'Sauvegarde impossible.' }
    Ok "Sauvegarde : $dest  (copiez aussi .env et le dossier private_media)"
    Pause-End; exit 0
  }

  # ------------------------------------------------------------ base SQLite
  Info 'Verification Django'
  Manage check
  Info 'Creation / mise a jour des tables (SQLite)'
  $dbFile = Join-Path $Root 'db.sqlite3'
  if (Test-Path $dbFile) {
    try { $fs = [IO.File]::Open($dbFile, 'Open', 'ReadWrite', 'None'); $fs.Close() }
    catch { Fail 'db.sqlite3 est ouvert dans un autre programme (DB Browser for SQLite ?). Cliquez sur Ecrire les modifications (Ctrl+S) puis fermez-le, et relancez.' }
  }
  function Rebuild-Db($why) {
    Warn $why
    $bk = Join-Path $Root 'backups'; New-Item -ItemType Directory -Force -Path $bk | Out-Null
    $db = Join-Path $Root 'db.sqlite3'
    if (Test-Path $db) { Move-Item -Force $db (Join-Path $bk ("db-avant-reconstruction-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.sqlite3')) }
    Get-ChildItem (Join-Path $Root 'core\migrations') -Filter '0*.py' -ErrorAction SilentlyContinue | Remove-Item -Force
    & $venvPy manage.py makemigrations core --noinput
    if ($LASTEXITCODE -ne 0) { Fail 'makemigrations a echoue.' }
    & $venvPy manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { Fail 'migrate a echoue apres reconstruction.' }
    Ok 'base reconstruite (ancienne copie dans backups\)'
  }
  if ($Reset) {
    Rebuild-Db 'Reinitialisation demandee (-Reset) : base recreee a neuf.'
  } else {
    & $venvPy manage.py makemigrations core --noinput
    $mk = $LASTEXITCODE
    & $venvPy manage.py migrate --noinput
    if ($mk -ne 0 -or $LASTEXITCODE -ne 0) { Rebuild-Db 'Base ou migrations d une ancienne version : reconstruction automatique (aucune donnee reelle attendue en test).' }
  }
  Manage seed
  if ($DevSeed) { Manage seed --demo; Ok 'donnees de demonstration chargees (DEV)' }

  if ($TestAccounts) { Manage testaccounts; Pause-End; exit 0 }
  if ($Auto) { Info 'Comptes et formations de test (mot de passe : Chefunite2026!)'; Manage testaccounts }

  if ($DevCode) { Manage devcode $DevCode; Pause-End; Exit 0 }
  if ($Maintenance) { Manage maintenance; Exit 0 }
  if ($Test) { Manage test core; Pause-End; exit 0 }

  if ($Production) { Manage collectstatic --noinput | Out-Null }
  if ($CreateAdmin) {
    Info "Creation de l'administrateur $CreateAdmin (mot de passe demande)"
    if ($AdminPassword) { Manage createadmin --email $CreateAdmin --password $AdminPassword } else { Manage createadmin --email $CreateAdmin }
  }
  if ($CreateDpg) {
    Info "Creation du compte Directeur General Pedagogique (DPG) $CreateDpg (mot de passe demande)"
    Manage createadmin --email $CreateDpg --role dpg
  }
  if ($SetupOnly) { Ok 'Installation terminee (-SetupOnly).'; Pause-End; exit 0 }

  # ------------------------------------------------------------ demarrage
  if ($Production) {
    Info "Serveur de production (waitress) sur http://${BindAddress}:$Port - placez un proxy HTTPS (Caddy) devant."
    & $venvPy -m waitress --listen="${BindAddress}:$Port" --threads=8 chefuniteplus.wsgi:application
  } else {
    Info "Serveur de developpement sur http://${BindAddress}:$Port  (Ctrl+C pour arreter)"
    if (-not $CreateAdmin) { Write-Host '      Premier compte : .\launch.ps1 -SetupOnly -CreateAdmin vous@exemple.cd' -ForegroundColor DarkGray }
    if ($Auto) {
      Write-Host ''
      Write-Host '  ===== COMPTES DE TEST  (mot de passe pour tous : Chefunite2026!) =====' -ForegroundColor Green
      Write-Host '  admin | dpg | dp | formateur.formateur | apprenant.formateur_adjoint ...' -ForegroundColor Green
      Write-Host "  Le navigateur s'ouvre sur http://127.0.0.1:$Port" -ForegroundColor Green
      Write-Host ''
      Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile -Command Start-Sleep -Seconds 5; Start-Process http://127.0.0.1:$Port"
    }
    & $venvPy manage.py runserver "${BindAddress}:$Port"
  }
} catch {
  Write-Host ''
  Write-Host "[err] $($_.Exception.Message)" -ForegroundColor Red
  Write-Host ($_.ScriptStackTrace) -ForegroundColor DarkGray
  Pause-End
  exit 1
}
