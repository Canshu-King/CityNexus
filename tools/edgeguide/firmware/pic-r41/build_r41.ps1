param([string]$Compiler='C:\Program Files\Microchip\xc8\v3.10\bin\xc8-cc.exe',
      [string]$DFP=(Join-Path $PSScriptRoot '..\pic\toolchain\PIC16Fxxx_DFP\1.9.176\xc8'),
      [switch]$MatrixRB)
$ErrorActionPreference='Stop'
$defs=@()
if($MatrixRB){$defs+= '-DEDGEGUIDE_MATRIX_RB=1';Write-Host 'Verified passive RB matrix build selected.'}
$DFP=(Resolve-Path -LiteralPath $DFP).Path
$saveTemp=$env:TEMP;$saveTmp=$env:TMP
New-Item -ItemType Directory -Force "$PSScriptRoot\build\temp" | Out-Null
$env:TEMP="$PSScriptRoot\build\temp";$env:TMP=$env:TEMP
Push-Location -LiteralPath $PSScriptRoot
try {
 & $Compiler @defs -mcpu=16F877A "-mdfp=$DFP" -O1 -fasmfile '-Wl,-Map=build/pic_r41.map' -o build/pic_r41.elf pic_r41.c 2>&1 | Tee-Object build/compile.log
 if($LASTEXITCODE -ne 0){throw "XC8 build failed: $LASTEXITCODE"}
 $hash=(Get-FileHash build/pic_r41.hex -Algorithm SHA256).Hash
 $hash | Set-Content build/hex_sha256.txt -Encoding ascii
 Write-Host "HEX SHA-256 $hash"
} finally {Pop-Location;$env:TEMP=$saveTemp;$env:TMP=$saveTmp}
