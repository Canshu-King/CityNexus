param(
 [string]$CityNexusHome='D:\moodle\CityNexus',
 [string]$SerialPort='COM6',
 [ValidateSet(115200,230400,460800,921600)][int]$UsbBaud,
 [string]$JourneyOrigin,
 [ValidateRange(1,65535)][int]$JourneyBackendPort,
 [string]$IdfPython,
 [string]$SpeechModel,
 [string]$MeloModelDir,
 [ValidateSet('amap','global')][string]$MapProvider,
 [string]$AmapCity,
 [switch]$DeviceFirmware,
 [switch]$NewPic,
 [switch]$Quiet,
 [switch]$BilingualDemo,
 [switch]$AutoSpeechLanguage,
 [switch]$K1Toggle,
 [switch]$NoBoard,
 [switch]$ShowScreen,
 [switch]$NoBrowser
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path "$PSScriptRoot\..\..").Path
$state=Join-Path $env:LOCALAPPDATA 'CityNexus-EdgeGuide-R41'
$py=Join-Path $CityNexusHome '.venv\Scripts\python.exe'
if(!(Test-Path -LiteralPath $py)){throw 'CityNexus Python environment not found.'}
if($SerialPort -notmatch '^COM[0-9]+$'){throw 'Invalid serial port.'}
$voiceUrl='http://127.0.0.1:8769/edgeguide-wallet/dialog'
$url=if($ShowScreen){'http://127.0.0.1:8769/edgeguide-wallet/screen'}else{$voiceUrl}
if($MapProvider){$env:EDGEGUIDE_MAP_PROVIDER=$MapProvider}
if($AmapCity){$env:EDGEGUIDE_AMAP_CITY=$AmapCity}
if($env:EDGEGUIDE_MAP_PROVIDER -eq 'amap' -and !$env:EDGEGUIDE_AMAP_CITY){throw 'Specify AmapCity for AMap mode.'}
if($env:EDGEGUIDE_MAP_PROVIDER -eq 'amap' -and !$env:CITYNEXUS_AMAP_WEB_KEY -and !$env:AMAP_WEB_KEY){
 $env:CITYNEXUS_AMAP_WEB_KEY=[Environment]::GetEnvironmentVariable('CITYNEXUS_AMAP_WEB_KEY','User')
 if(!$env:CITYNEXUS_AMAP_WEB_KEY){$env:AMAP_WEB_KEY=[Environment]::GetEnvironmentVariable('AMAP_WEB_KEY','User')}
}

if(Get-NetTCPConnection -State Listen -LocalPort 8769 -ErrorAction SilentlyContinue){
 $p=Invoke-WebRequest $voiceUrl -TimeoutSec 3
 if($p.Content -notmatch 'id="subtitles"'){throw 'Port 8769 is occupied by another app.'}
 $activeBilingual=$p.Content -match 'name="edgeguide-bilingual-demo" content="enabled"'
 if($activeBilingual -ne [bool]$BilingualDemo){throw 'Running wallet uses a different bilingual mode. Stop only the verified existing wallet and restart with the intended flag.'}
 if(($p.Content -match 'name="edgeguide-k1-toggle" content="enabled"') -ne [bool]$K1Toggle){throw 'Running wallet uses a different K1 recording mode.'}
 if(($p.Content -match 'name="edgeguide-asr-language" content="auto"') -ne [bool]$AutoSpeechLanguage){throw 'Running wallet uses a different speech recognition language.'}
 if($env:EDGEGUIDE_MAP_PROVIDER){
  try{$map=Invoke-RestMethod 'http://127.0.0.1:8769/edgeguide-wallet/map-info' -TimeoutSec 3}catch{throw 'Existing wallet does not expose map configuration; stop the verified old process before restarting.'}
  if($map.mode -ne $env:EDGEGUIDE_MAP_PROVIDER -or ($map.mode -eq 'amap' -and $map.city -ne $env:EDGEGUIDE_AMAP_CITY)){throw 'Running wallet uses different map settings; stop the verified old process and restart.'}
 }
 if($ShowScreen -and (Invoke-WebRequest $url -TimeoutSec 3).Content -notmatch 'dialog-screen-arm'){throw 'The running wallet does not expose the replacement display.'}
 if(!$NoBrowser){Start-Process $url}
 $url; return
}
New-Item -ItemType Directory -Force -Path $state|Out-Null
$env:PYTHONUTF8='1'
$env:PYTHONPATH="$repo\backend"
if($PSBoundParameters.ContainsKey('UsbBaud')){$env:EDGEGUIDE_R42_USB_BAUD=[string]$UsbBaud}
if($JourneyOrigin){
 if($JourneyOrigin -notmatch '^http://127\.0\.0\.1:[1-9][0-9]{0,4}$'){throw 'JourneyOrigin must be explicit loopback HTTP.'}
 $env:EDGEGUIDE_JOURNEY_ORIGIN=$JourneyOrigin
}
if($PSBoundParameters.ContainsKey('JourneyBackendPort')){$env:EDGEGUIDE_JOURNEY_BACKEND_PORT=[string]$JourneyBackendPort}
$env:EDGEGUIDE_R41='1'
$env:EDGEGUIDE_R41_QUIET=if($Quiet){'1'}else{'0'}
$env:EDGEGUIDE_BILINGUAL_DEMO=if($BilingualDemo){'1'}else{'0'}
if($K1Toggle -and (!$DeviceFirmware -or !$NewPic -or $NoBoard)){throw 'K1Toggle requires the physical ESP32 and PIC.'}
$env:EDGEGUIDE_K1_TOGGLE=if($K1Toggle){'1'}else{'0'}
$env:EDGEGUIDE_R41_NEW_PIC=if($NewPic){'1'}else{'0'}
$env:EDGEGUIDE_R41_DEVICE=if($DeviceFirmware -and !$NoBoard){'1'}else{'0'}
$env:EDGEGUIDE_DEPS=Join-Path $state 'deps'
if($MeloModelDir){
 $env:EDGEGUIDE_MELO_MODEL_DIR=(Resolve-Path -LiteralPath $MeloModelDir).Path
 $env:EDGEGUIDE_TTS_ENGINE='melo'
 $env:EDGEGUIDE_TTS_VOICE=''
 $env:EDGEGUIDE_TTS_FALLBACK='windows'
 if(Test-Path 'C:\ffmpeg\bin\ffmpeg.exe'){$env:EDGEGUIDE_TTS_FFMPEG='C:\ffmpeg\bin\ffmpeg.exe'}
}
if(!$SpeechModel){
 $SpeechModel=Join-Path $state 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
 if(!(Test-Path (Join-Path $SpeechModel 'model.int8.onnx'))){$SpeechModel=Join-Path $state 'vosk-model-small-cn-0.22'}
}
$env:EDGEGUIDE_STT_MODEL=if((Test-Path (Join-Path $SpeechModel 'model.int8.onnx')) -or (Test-Path (Join-Path $SpeechModel 'am\final.mdl'))){$SpeechModel}else{''}
if($AutoSpeechLanguage -and (!(Test-Path (Join-Path $SpeechModel 'model.int8.onnx')) -or (Test-Path (Join-Path $SpeechModel 'am\final.mdl')))){throw 'AutoSpeechLanguage requires the multilingual SenseVoice model.'}
$env:EDGEGUIDE_ASR_LANGUAGE=if($AutoSpeechLanguage){'auto'}else{'zh'}
$env:EDGEGUIDE_VOSK_DEPS=Join-Path $state 'vosk-deps'
if($IdfPython -and !$NoBoard){
 $serialPath=& $IdfPython -c "from pathlib import Path; import serial; print(Path(serial.__file__).resolve().parent.parent.as_posix())"
 if($LASTEXITCODE -or !(Test-Path -LiteralPath $serialPath)){throw 'IDF serial package not found.'}
 $env:EDGEGUIDE_SERIAL_PATH=$serialPath
}
$arg=('"'+(Join-Path $PSScriptRoot 'wallet.py')+'" --port 8769')
if(!$NoBoard){$arg+=' --voice-port '+$SerialPort}
$job=Start-Process $py -ArgumentList $arg -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput "$state\dialog.out" -RedirectStandardError "$state\dialog.err" -PassThru
$ready=$false
for($i=0;$i -lt 20;$i++){
 if($job.HasExited){break}
 try{
  $page=Invoke-WebRequest $url -TimeoutSec 2
  if($page.StatusCode -eq 200 -and (($page.Content -match 'name="edgeguide-bilingual-demo" content="enabled"') -eq [bool]$BilingualDemo) -and (($page.Content -match 'name="edgeguide-k1-toggle" content="enabled"') -eq [bool]$K1Toggle) -and (($page.Content -match 'name="edgeguide-asr-language" content="auto"') -eq [bool]$AutoSpeechLanguage)){$ready=$true;break}
 }catch{}
 Start-Sleep -Milliseconds 350
}
if(!$ready){throw "R4.1 not running; see $state\dialog.err."}
if(!$NoBrowser){Start-Process $url}
$url
