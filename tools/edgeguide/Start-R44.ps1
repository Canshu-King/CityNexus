param(
 [Parameter(Mandatory=$true)][string]$TtsPython,
 [Parameter(Mandatory=$true)][string]$ModelDir,
 [ValidateSet('Serena','Vivian')][string]$Voice='Serena',
 [ValidateSet('cpu','cuda:0')][string]$Device='cpu',
 [ValidateSet('float32','bfloat16')][string]$CpuDtype='float32',
 [ValidateRange(3,120)][int]$TimeoutSec=40,
 [string]$CityNexusHome='D:\moodle\CityNexus',
 [string]$SerialPort='COM6',
 [ValidateSet(115200,230400,460800,921600)][int]$UsbBaud=460800,
 [string]$IdfPython,
 [string]$SpeechModel,
 [string]$JourneyOrigin='http://127.0.0.1:5173',
 [int]$JourneyBackendPort=8000,
 [ValidateSet('global','amap')][string]$MapProvider='global',
 [string]$AmapCity,
 [string]$ReplacePreviousWallet,
 [switch]$NoBrowser
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path "$PSScriptRoot\..\..").Path
$qwen=(Resolve-Path "$PSScriptRoot\qwen_voice_server.py").Path
$wallet=(Resolve-Path "$PSScriptRoot\wallet.py").Path
$TtsPython=(Resolve-Path -LiteralPath $TtsPython).Path
$ModelDir=(Resolve-Path -LiteralPath $ModelDir).Path
$state=Join-Path $env:LOCALAPPDATA 'CityNexus-EdgeGuide-R44'
$url='http://127.0.0.1:8769/edgeguide-wallet/dialog'
$mapArgs=@{MapProvider=$MapProvider}
if($MapProvider -eq 'amap'){
 if(!$AmapCity){throw 'An explicit AMap city is required.'}
 $mapArgs.AmapCity=$AmapCity
}
if(!(Test-Path -LiteralPath "$ModelDir\config.json")){throw 'Local CustomVoice configuration missing.'}
if(!(Test-Path -LiteralPath "$CityNexusHome\.venv\Scripts\python.exe")){throw 'CityNexus host environment missing.'}
$old=$null
$link=Get-NetTCPConnection -State Listen -LocalPort 8769 -ErrorAction SilentlyContinue|Select-Object -First 1
$qwenLink=Get-NetTCPConnection -State Listen -LocalPort 8771 -ErrorAction SilentlyContinue|Select-Object -First 1
if($link){
 $p=Get-CimInstance Win32_Process -Filter "ProcessId=$($link.OwningProcess)"
 if($qwenLink -and $p.CommandLine -and $p.CommandLine.Contains($wallet)){
    $qp=Get-CimInstance Win32_Process -Filter "ProcessId=$($qwenLink.OwningProcess)"
    if($qp.CommandLine -and $qp.CommandLine.Contains($qwen) -and (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200){
        $map=Invoke-RestMethod 'http://127.0.0.1:8769/edgeguide-wallet/map-info' -TimeoutSec 3
        if($map.mode -ne $MapProvider -or ($MapProvider -eq 'amap' -and $map.city -ne $AmapCity)){
            throw 'Running wallet uses different map settings; restart the verified service.'
        }
        if(!$NoBrowser){Start-Process $url};$url;return
    }
 }
 if(!$ReplacePreviousWallet){throw 'Port 8769 is in use; pass the exact previous wallet path to change releases.'}
 $prev=(Resolve-Path -LiteralPath $ReplacePreviousWallet).Path
 if([IO.Path]::GetFileName($prev) -ne 'wallet.py' -or !$p.CommandLine -or !$p.CommandLine.Contains('"' + $prev + '"')){throw 'Existing voice service does not match the previous wallet path.'}
 $old=$p.ProcessId
}
if($qwenLink){throw 'Port 8771 is already in use; leaving the existing process untouched.'}

New-Item -ItemType Directory -Path $state -Force | Out-Null
$key=[guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N')
$env:EDGEGUIDE_QWEN_KEY=$key
$env:EDGEGUIDE_QWEN_PORT='8771'
$env:EDGEGUIDE_TTS_ENGINE='qwen'
$env:EDGEGUIDE_TTS_VOICE=$Voice
$env:EDGEGUIDE_TTS_FALLBACK='windows'
$env:EDGEGUIDE_TTS_TIMEOUT=[string]$TimeoutSec
$env:EDGEGUIDE_TTS_ALLOW_NETWORK='0'
$env:PYTHONUTF8='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:OMP_NUM_THREADS='4'
$env:MKL_NUM_THREADS='4'
$argsQ='"'+$qwen+'" --model-dir "'+$ModelDir+'" --size 0.6b --device '+$Device+' --cpu-dtype '+$CpuDtype
$worker=Start-Process -FilePath $TtsPython -ArgumentList $argsQ -WorkingDirectory $repo -WindowStyle Hidden -PassThru -RedirectStandardOutput "$state\qwen.out" -RedirectStandardError "$state\qwen.err"
$success=$false
try {
 $ready=$false
 for($i=0;$i -lt 160;$i++){
    if($worker.HasExited){break}
    try {
      $check=Invoke-RestMethod http://127.0.0.1:8771/health -Headers @{'X-EdgeGuide-TTS-Key'=$key} -TimeoutSec 2
      if($check.ready){$ready=$true;break}
    } catch {}
    Start-Sleep -Milliseconds 750
 }
 if(!$ready){throw 'Qwen failed to become ready; the previous service was not stopped.'}
 $quick='from dataclasses import replace; from tts_provider import Settings, GREETING, synthesize; cfg=replace(Settings.from_env(),fallback_windows=False); clip=synthesize(GREETING,None,cfg); assert 0<len(clip.data)<=24000, "greeting does not fit board cache"; print("Qwen greeting verified",clip.elapsed_ms,"ms")'
 Push-Location $PSScriptRoot
 try {
   & (Join-Path $CityNexusHome '.venv\Scripts\python.exe') -c $quick
   if($LASTEXITCODE){throw 'Qwen voice or greeting cache check failed; previous service intact.'}
 } finally {Pop-Location}

 if($old){
   $current=Get-NetTCPConnection -State Listen -LocalPort 8769 -ErrorAction SilentlyContinue|Select-Object -First 1
   if(!$current -or $current.OwningProcess -ne $old){throw 'The previous service changed while Qwen was starting.'}
   Stop-Process -Id $old
   Start-Sleep -Milliseconds 400
 }
 & "$PSScriptRoot\Start-R41.ps1" -CityNexusHome $CityNexusHome -SerialPort $SerialPort -UsbBaud $UsbBaud -JourneyOrigin $JourneyOrigin -JourneyBackendPort $JourneyBackendPort -IdfPython $IdfPython -SpeechModel $SpeechModel -DeviceFirmware -NewPic -NoBrowser @mapArgs
 $success=$true
 if(!$NoBrowser){Start-Process $url}
} finally {
 Remove-Item Env:EDGEGUIDE_QWEN_KEY -ErrorAction SilentlyContinue
 if(!$success -and !$worker.HasExited){Stop-Process -Id $worker.Id}
}
