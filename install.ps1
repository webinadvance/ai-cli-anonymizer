# Installs or updates ai-cli-anonymizer on Windows:
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/webinadvance/ai-cli-anonymizer/main/install.ps1 | iex"
# It asks whether to add support for PDFs and images. -Documents or -NoDocuments answers in advance.
param([switch]$Documents, [switch]$NoDocuments)
$ErrorActionPreference = 'Stop'

function Install-Anonymizer {
    if ($env:PROCESSOR_ARCHITECTURE -notin 'AMD64', 'ARM64') { throw "Windows on $env:PROCESSOR_ARCHITECTURE is not supported." }
    $env:Path += ";$HOME\.local\bin"
    if (-not (Get-Command uv -ErrorAction Ignore)) {
        Write-Host 'Installing uv, which manages the program and its Python...'
        powershell -NoProfile -ExecutionPolicy Bypass -c 'irm https://astral.sh/uv/install.ps1 | iex'
        if (-not (Get-Command uv -ErrorAction Ignore)) { throw 'uv could not be installed. Check the connection and try again.' }
    }
    if (-not ((uv tool install --help) -match 'torch-backend')) { throw 'This uv is too old. Update it, for example with: uv self update' }
    $package = if ($env:ANON_PACKAGE) { $env:ANON_PACKAGE } else { 'ai-cli-anonymizer' }
    uv tool install --upgrade $package --python 3.12 --torch-backend cpu
    if ($LASTEXITCODE) { throw 'The program could not be installed.' }
    uv tool update-shell
    $answer = @(if ($Documents) { '--documents' } elseif ($NoDocuments) { '--no-documents' })
    & (Join-Path (uv tool dir --bin) 'anon.exe') setup @answer
    if ($LASTEXITCODE) { throw 'Setup is not complete. Run: anon setup' }
    Write-Host 'Open a new terminal, then run: anon claude'
}

Install-Anonymizer
