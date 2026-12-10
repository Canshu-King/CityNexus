param(
  [string]$CityNexusHome = 'D:\moodle\CityNexus',
  [string]$DatabaseSource,
  [string]$LanAddress,
  [string]$SerialPort = 'COM6',
  [switch]$Hardware,
  [switch]$NoBrowser
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$front=Join-Path $repo 'frontend'
$python=Join-Path $CityNexusHome '.venv\Scripts\python.exe'
$vite=Join-Path $front 'node_modules\vite\bin\vite.js'
$state=Join-Path $env:LOCALAPPDATA 'CityNexus-EdgeGuide-R3'
New-Item -ItemType Directory -Force -Path $state|Out-Null
if(!$DatabaseSource){$DatabaseSource=Join-Path $CityNexusHome 'citynexus.db'}
foreach($f in $python,$vite,$DatabaseSource){if(!(Test-Path -LiteralPath $f)){throw "找不到必需文件：$f"}}
$listen=if($LanAddress){$LanAddress}else{'127.0.0.1'}
if($LanAddress -and ($LanAddress -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -or !(Get-NetIPAddress -IPAddress $LanAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue))){throw '请提供本机可信局域网的 IPv4 地址。'}
if($Hardware -and !(Get-PnpDevice -PresentOnly -Class Ports | Where-Object FriendlyName -match "\($([regex]::Escape($SerialPort))\)")){throw "未检测到 $SerialPort；未改动任何进程。"}
$backendPort=8791;$usbPort=8766;$walletPort=8767;$webPort=5183
$runningUrl="http://${listen}:$webPort/edgeguide-wallet/"
if(!$Hardware){
 try {
   $running=Invoke-WebRequest $runningUrl -UseBasicParsing -TimeoutSec 2
   if($running.Content -match 'id="device-key"'){
     Write-Host $runningUrl
     if(!$NoBrowser){Start-Process $runningUrl}
     return
   }
 }catch{}
}
foreach($port in $backendPort,$usbPort,$walletPort,$webPort){
 if(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue){throw "端口 $port 已占用，没有关闭现有进程。若 R3 已运行，请继续从现有页面进入。"}
}
$db=Join-Path $state 'journeys.sqlite3'
if(!(Test-Path -LiteralPath $db)){
  # Copy with SQLite's read-only backup API, including committed WAL data.
  $snapshot=@"
import sqlite3,sys,pathlib,os
from contextlib import closing
src,dst=map(pathlib.Path,sys.argv[1:])
with closing(sqlite3.connect(src.resolve().as_uri()+'?mode=ro',uri=True)) as read:
    with closing(sqlite3.connect(str(dst)+'.copy')) as copy:
        read.backup(copy)
os.replace(str(dst)+'.copy', dst)
"@
  $snapshot | & $python - $DatabaseSource $db
  if($LASTEXITCODE -or !(Test-Path -LiteralPath $db)){throw '不能从已有 CityNexus 数据制作运行副本；原库未修改。'}
}
$env:CITYNEXUS_DATABASE_URL='sqlite:///'+$db.Replace('\','/')
$env:CITYNEXUS_BACKEND_PORT=[string]$backendPort
$env:CITYNEXUS_EDGEGUIDE_GATEWAY_PORT=[string]$usbPort
$env:CITYNEXUS_EDGEGUIDE_WALLET_PORT=[string]$walletPort
$env:PYTHONPATH=(Join-Path $repo 'backend')
$vendor=Join-Path (Split-Path $CityNexusHome) 'hrpd\edgeguide\protocol\vendor'
if(Test-Path -LiteralPath $vendor){$env:PYTHONPATH+=";$vendor"}
$env:CITYNEXUS_EDGEGUIDE_KEY=(& $python -c 'import secrets; print(secrets.token_urlsafe(24))').Trim()
if(!$env:CITYNEXUS_EDGEGUIDE_KEY){throw '无法生成设备密钥。'}
$children=[System.Collections.Generic.List[System.Diagnostics.Process]]::new()
function Run($name,$exe,$argsList,$wd){
 $j=Start-Process $exe -ArgumentList $argsList -WorkingDirectory $wd -WindowStyle Hidden -RedirectStandardOutput (Join-Path $state "$name.out") -RedirectStandardError (Join-Path $state "$name.err") -PassThru
 $children.Add($j)
}
function WaitHttp($url,$headers=@{}){
 for($k=0;$k -lt 60;$k++){
    foreach($child in $children){if($child.HasExited -and $child.ExitCode -ne 0){throw "服务启动失败，请查看 $state 日志。"}}
    try { $res=Invoke-WebRequest $url -Headers $headers -TimeoutSec 2 -UseBasicParsing; if($res.StatusCode -eq 200){return $res} }catch{}
    Start-Sleep -Milliseconds 350
 }
 throw "服务未就绪：$url"
}
try {
 $tool=Join-Path $repo 'tools\edgeguide'
 Run 'backend' $python @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$backendPort",'--no-access-log') (Join-Path $repo 'backend')
 $usbArgs=@('"' + (Join-Path $tool 'usb_gateway.py') + '"','--port',$SerialPort,'--http-port',"$usbPort")
 if(!$Hardware){$usbArgs+='--no-device'}
 Run 'usb' $python $usbArgs $repo
 Run 'wallet' $python @('"' + (Join-Path $tool 'wallet.py') + '"','--port',"$walletPort",'--gateway-port',"$usbPort") $repo
 $node=(Get-Command node -ErrorAction Stop).Source
 $viteArgs=@('"' + $vite + '"','--host',$listen,'--port',"$webPort",'--strictPort')
 if(Test-Path (Join-Path $front 'dist\index.html')){$viteArgs=@('"' + $vite + '"','preview','--host',$listen,'--port',"$webPort",'--strictPort')}
 Run 'frontend' $node $viteArgs $front
 WaitHttp "http://127.0.0.1:$backendPort/api/v1/health" | Out-Null
 $base="http://${listen}:$webPort"
 $keyHeaders=@{'X-EdgeGuide-Key'=$env:CITYNEXUS_EDGEGUIDE_KEY}
 $null=WaitHttp "$base/api/edgeguide/state" $keyHeaders
 $view=WaitHttp "$base/edgeguide-wallet/"
 if($view.Content -notmatch 'id="device-key"'){throw '票夹未走同源代理。'}
 $null=WaitHttp "$base/v8/live"
 Write-Host "临时路线票夹：$base/edgeguide-wallet/"
 Write-Host "CityNexus 行程：$base/v8/live"
 if($Hardware){Write-Host ('设备密钥（仅本窗口）：'+$env:CITYNEXUS_EDGEGUIDE_KEY)}
 else{Write-Host '软件模式：未打开 COM 串口，页面不会显示设备已连。启用真机请使用 -Hardware。'}
 if(!$NoBrowser){Start-Process "$base/edgeguide-wallet/";Read-Host '回车关闭本窗口，服务保持运行' | Out-Null}
} catch {
 foreach($child in $children){if(!$child.HasExited){Stop-Process -Id $child.Id -ErrorAction SilentlyContinue}}
 throw
}
