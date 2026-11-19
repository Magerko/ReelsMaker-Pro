# Downloads the ffmpeg build that ships with the installer and checks its hash.
#
#   powershell -ExecutionPolicy Bypass -File tools\fetch_ffmpeg.ps1 [-Destination vendor]
#
# The version and SHA-256 are pinned: a release must never pick up whatever
# build happens to be newest that day. To move to a new ffmpeg, take the
# digest from the GitHub release page of GyanD/codexffmpeg and update both.
# The full build is used on purpose: the essentials build has no rubberband,
# and the pitch shift filter needs it.
param(
    [string]$Destination = "vendor",
    [string]$Version = "8.1.1",
    [string]$Sha256 = "49b28c5f16addd40239a66949973458769b7056fb7752c30ac0d53389d09a552"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$name = "ffmpeg-$Version-full_build"
$url = "https://github.com/GyanD/codexffmpeg/releases/download/$Version/$name.zip"
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("reelsmaker-ffmpeg-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null

try {
    $archive = Join-Path $work "$name.zip"
    Write-Host "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing

    $actual = (Get-FileHash -Algorithm SHA256 -Path $archive).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256.ToLowerInvariant()) {
        throw "SHA-256 mismatch for $name.zip: expected $Sha256, got $actual"
    }
    Write-Host "SHA-256 OK: $actual"

    # Windows' own bsdtar reads zip quickly; Git's GNU tar earlier in PATH does not.
    & (Join-Path $env:SystemRoot "System32\tar.exe") -xf $archive -C $work
    if ($LASTEXITCODE -ne 0) { throw "tar failed with exit code $LASTEXITCODE" }

    $root = Join-Path $work $name
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    foreach ($exe in "ffmpeg.exe", "ffprobe.exe") {
        Copy-Item (Join-Path $root "bin\$exe") (Join-Path $Destination $exe) -Force
    }
    # The build is GPL; its license text must travel with the binaries.
    Copy-Item (Join-Path $root "LICENSE") (Join-Path $Destination "FFMPEG-LICENSE.txt") -Force

    & (Join-Path $Destination "ffmpeg.exe") -hide_banner -version | Select-Object -First 1
}
finally {
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
}
