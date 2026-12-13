# irm https://raw.githubusercontent.com/topmass/rook/main/install/get.ps1 | iex
function Install-Rook {
    $ErrorActionPreference = 'Stop'
    $repo = if ($env:ROOK_REPO) { $env:ROOK_REPO } else { 'topmass/rook' }
    $ref = if ($env:ROOK_REF) { $env:ROOK_REF } else { 'main' }
    $url = "https://raw.githubusercontent.com/$repo/$ref/install/install.ps1"
    $file = Join-Path ([IO.Path]::GetTempPath()) "rook-$([guid]::NewGuid()).ps1"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file
        & $file -Yes -Service yes
    } finally {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
}
Install-Rook
