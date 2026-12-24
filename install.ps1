# Installs or updates zytto on Windows:
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/webinadvance/zytto/main/install.ps1 | iex"
# It asks whether to add support for PDFs and images. -Documents or -NoDocuments answers in advance.
param([switch]$Documents, [switch]$NoDocuments)
$ErrorActionPreference = 'Stop'

function Install-Zytto {
    if ($env:PROCESSOR_ARCHITECTURE -notin 'AMD64', 'ARM64') { throw "Windows on $env:PROCESSOR_ARCHITECTURE is not supported." }
    $env:Path += ";$HOME\.local\bin"
    if (-not (Get-Command uv -ErrorAction Ignore)) {
        Write-Host 'Installing uv, which manages the program and its Python...'
        powershell -NoProfile -ExecutionPolicy Bypass -c 'irm https://astral.sh/uv/install.ps1 | iex'
        if (-not (Get-Command uv -ErrorAction Ignore)) { throw 'uv could not be installed. Check the connection and try again.' }
    }
    if (-not ((uv tool install --help) -match 'torch-backend')) { throw 'This uv is too old. Update it, for example with: uv self update' }
    $package = if ($env:ZYTTO_PACKAGE) { $env:ZYTTO_PACKAGE } else { 'zytto' }
    uv tool install --upgrade --refresh-package zytto $package --python 3.12 --torch-backend cpu
    if ($LASTEXITCODE) { throw 'The program could not be installed.' }
    if ((uv tool list) -match '^ai-cli-anonymizer ') { uv tool uninstall ai-cli-anonymizer }  # the name of this program up to 0.3.0b2
    uv tool update-shell
    $answer = @(if ($Documents) { '--documents' } elseif ($NoDocuments) { '--no-documents' })
    & (Join-Path (uv tool dir --bin) 'zytto.exe') setup @answer
    if ($LASTEXITCODE) { throw 'Setup is not complete. Run: zytto setup' }
    Write-Host 'Open a new terminal, then run: zytto claude'
}

Install-Zytto
