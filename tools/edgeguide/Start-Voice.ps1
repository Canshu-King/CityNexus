param(
 [string]$CityNexusHome='D:\moodle\CityNexus',
 [string]$SerialPort='COM6',
 [string]$IdfPython,
 [switch]$NoBrowser
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path "$PSScriptRoot\..\..").Path
$py=Join-Path $CityNexusHome '.venv\Scripts\python.exe'
if(!(Test-Path -LiteralPath $py)){throw 'CityNexus Python environment not found.'}
if($SerialPort -notmatch '^COM[0-9]+$'){throw 'Select a Windows COM port.'}
$url='http://127.0.0.1:8768/edgeguide-wallet/'
if(Get-NetTCPConnection -State Listen -LocalPort 8768 -ErrorAction SilentlyContinue){
 $page=Invoke-WebRequest $url -TimeoutSec 4
 if($page.Content -notmatch 'id="speaker"'){throw 'Port 8768 is occupied by another app.'}
 if(!$NoBrowser){Start-Process $url}
 return
}
$env:PYTHONUTF8='1'
$env:PYTHONPATH="$repo\backend"
if($IdfPython){
 $serialPath=& $IdfPython -c "from pathlib import Path; import serial; print(Path(serial.__file__).resolve().parent.parent.as_posix())"
 if($LASTEXITCODE -or !(Test-Path -LiteralPath $serialPath)){throw 'IDF Python does not provide pyserial.'}
 $env:EDGEGUIDE_SERIAL_PATH=$serialPath
}
& $py -c "import sys,os; sys.path.append(os.environ.get('EDGEGUIDE_SERIAL_PATH','')); import serial,httpx"
if($LASTEXITCODE){throw 'Install pyserial in the CityNexus venv, or specify -IdfPython.'}
$state=Join-Path $env:LOCALAPPDATA 'CityNexus-EdgeGuide-Voice'
New-Item -ItemType Directory -Force -Path $state|Out-Null
$job=Start-Process $py -ArgumentList ('"{0}" --port 8768 --voice-port {1}' -f "$PSScriptRoot\wallet.py",$SerialPort) -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput "$state\voice.out" -RedirectStandardError "$state\voice.err" -PassThru
$ready=$false
for($i=0;$i -lt 20;$i++){
 if($job.HasExited){break}
 try { if((Invoke-WebRequest $url -TimeoutSec 2).StatusCode -eq 200){$ready=$true;break} } catch {}
 Start-Sleep -Milliseconds 350
}
if(!$ready){throw "Voice service did not start; see $state\voice.err."}
if(!$NoBrowser){Start-Process $url}
$url
