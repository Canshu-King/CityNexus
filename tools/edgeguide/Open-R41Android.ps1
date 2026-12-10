param([string]$Device)
$ErrorActionPreference='Stop'
$adb=(Get-Command adb -ErrorAction Stop).Source
$devices=@((& $adb devices) | ForEach-Object {if($_ -match '^(?<name>\S+)\s+device\s*$'){$Matches.name}})
if(!$Device){if($devices.Count -ne 1){throw 'Connect exactly one authorized Android device, or specify -Device.'};$Device=$devices[0]}
if($Device -notin $devices){throw 'Requested Android device is not authorized.'}
$url='http://127.0.0.1:8769/edgeguide-wallet/dialog'
$p=Invoke-WebRequest $url -TimeoutSec 3
if($p.Content -notmatch 'id="subtitles"'){throw 'Start the R4.1 wallet before connecting Android.'}
& $adb -s $Device reverse tcp:8769 tcp:8769
if($LASTEXITCODE){throw 'ADB reverse failed.'}
& $adb -s $Device shell am start -a android.intent.action.VIEW -d $url
if($LASTEXITCODE){throw 'Opening the wallet on Android failed.'}
