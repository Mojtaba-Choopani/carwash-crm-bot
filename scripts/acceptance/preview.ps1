param(
    [Parameter(Mandatory)]
    [ValidateSet('Provision', 'Migrate', 'Seed', 'MobileFixture', 'Serve')]
    [string]$Action
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
$store = Join-Path $env:LOCALAPPDATA 'AppCarwash\acceptance.dpapi.xml'

function New-Secret {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    ConvertTo-SecureString ([Convert]::ToBase64String($bytes)) -AsPlainText -Force
}

function Read-Secret([Security.SecureString]$value) {
    (New-Object System.Net.NetworkCredential('', $value)).Password
}

function Invoke-Python {
    & $python -B @args
    if ($LASTEXITCODE -ne 0) { throw 'Acceptance command failed.' }
}

if (!(Test-Path -LiteralPath $store -PathType Leaf)) {
    if ($Action -ne 'Provision') { throw 'Run Provision to initialize acceptance credentials.' }
    if (!(Test-Path -LiteralPath (Split-Path $store))) {
        New-Item -ItemType Directory -Path (Split-Path $store) | Out-Null
    }
    [pscustomobject]@{
        Runtime = New-Secret
        Migrator = New-Secret
        Django = New-Secret
        Signing = New-Secret
    } | Export-Clixml -LiteralPath $store -NoClobber
}
$credentials = Import-Clixml -LiteralPath $store

$env:PATH = "$pgBin;$env:PATH"
$env:PYTHONPATH = $root
$env:DJANGO_SETTINGS_MODULE = 'config.settings'
$env:PGHOST = '127.0.0.1'
$env:PGHOSTADDR = '127.0.0.1'
$env:PGPORT = '5454'
$env:PGDATABASE = 'appcarwash_acceptance'
$env:PGCONNECT_TIMEOUT = '5'
$env:APPCARWASH_QR_BASE_URL = 'http://127.0.0.1:8001'
$env:APPCARWASH_PREVIEW_MOBILES = '09000000001,09000000002,09000000004,09000000005,09000000006,09000000010,09000000011,09000000012,09000000013'
$env:DJANGO_SECRET_KEY = Read-Secret $credentials.Django
$env:APPCARWASH_INVITATION_SIGNING_KEY = Read-Secret $credentials.Signing
$seed = Join-Path $PSScriptRoot 'seed.py'
$manage = Join-Path $root 'manage.py'

try {
    switch ($Action) {
        'Provision' {
            $env:APPCARWASH_ACCEPTANCE_MIGRATOR_PASSWORD = Read-Secret $credentials.Migrator
            $env:APPCARWASH_ACCEPTANCE_RUNTIME_PASSWORD = Read-Secret $credentials.Runtime
            Invoke-Python $seed provision
        }
        'Migrate' {
            $env:PGUSER = 'appcarwash_acceptance_migrator'
            $env:PGPASSWORD = Read-Secret $credentials.Migrator
            Invoke-Python $seed verify-migrator
            Invoke-Python $manage migrate --plan
            Invoke-Python $manage migrate --noinput
            & (Join-Path $pgBin 'psql.exe') -X -w -v ON_ERROR_STOP=1 -f (Join-Path $PSScriptRoot 'grants.sql') -q
            if ($LASTEXITCODE -ne 0) { throw 'Acceptance grants failed.' }
            $env:PGUSER = 'appcarwash_acceptance_app'
            $env:PGPASSWORD = Read-Secret $credentials.Runtime
            Invoke-Python $seed verify-runtime
        }
        'Seed' {
            $env:PGUSER = 'appcarwash_acceptance_app'
            $env:PGPASSWORD = Read-Secret $credentials.Runtime
            $id = Invoke-Python $seed bootstrap-user
            if ($id -notmatch '^[1-9][0-9]*$') { throw 'Expected a single bootstrap user ID.' }
            $env:PGUSER = 'appcarwash_acceptance_migrator'
            $env:PGPASSWORD = Read-Secret $credentials.Migrator
            Invoke-Python $manage bootstrap_superadmin --user-id $id --confirm-user-id $id
            $env:PGUSER = 'appcarwash_acceptance_app'
            $env:PGPASSWORD = Read-Secret $credentials.Runtime
            Invoke-Python $seed survey
        }
        'MobileFixture' {
            $env:PGUSER = 'appcarwash_acceptance_app'
            $env:PGPASSWORD = Read-Secret $credentials.Runtime
            Invoke-Python $seed mobile-fixture
        }
        'Serve' {
            $env:PGUSER = 'appcarwash_acceptance_app'
            $env:PGPASSWORD = Read-Secret $credentials.Runtime
            Invoke-Python $manage preview
        }
    }
} finally {
    Remove-Item Env:PGPASSWORD, Env:DJANGO_SECRET_KEY, Env:APPCARWASH_INVITATION_SIGNING_KEY,
        Env:APPCARWASH_ACCEPTANCE_MIGRATOR_PASSWORD, Env:APPCARWASH_ACCEPTANCE_RUNTIME_PASSWORD -ErrorAction SilentlyContinue
}
