<#
.SYNOPSIS
  매일 밤 자료 갱신(cli update)을 Windows 작업 스케줄러에 등록한다 (D-29).

.DESCRIPTION
  - 이 PC의 현재 사용자로, 로그인되어 있을 때만 실행한다
    (한글·PowerPoint 자동화와 Windows 자격 증명 관리자의 암호화 키가 로그인 세션을 필요로 함).
  - 창 없이(pythonw) 실행. 진행·결과는 관리 화면(/admin)의 '최근 갱신 기록'에서 본다.
  - 정해진 시각에 PC가 꺼져 있었으면 켜진 뒤 바로 실행한다. 이미 실행 중이면 새로 시작하지 않는다.
  - 다시 실행하면 같은 이름의 작업을 덮어쓴다. 지우려면 -Remove.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\register_update_task.ps1 -DataDir E:\satsat-data -Embedder qwen3-embedding-4b -Pack fire-investigation
  powershell -ExecutionPolicy Bypass -File scripts\register_update_task.ps1 -Remove
#>
param(
    [string]$DataDir = $env:SATSAT_DATA_DIR,
    [string]$Embedder = $env:SATSAT_EMBEDDER,
    [string]$Pack = $env:SATSAT_DOMAIN_PACK,
    [string]$Time = $(if ($env:SATSAT_UPDATE_TIME) { $env:SATSAT_UPDATE_TIME } else { "02:00" }),
    [string]$TaskName = "satsat-update",
    [switch]$Remove
)
$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "작업 '$TaskName'을(를) 지웠습니다."
    exit 0
}
if (-not $DataDir) { throw "데이터 폴더(-DataDir 또는 SATSAT_DATA_DIR)를 지정하세요." }
if (-not $Pack) { throw "도메인 팩(-Pack 또는 SATSAT_DOMAIN_PACK)을 지정하세요." }
if ($Time -notmatch '^([01]\d|2[0-3]):[0-5]\d$') { throw "시각은 HH:MM 형식이어야 합니다 (예: 02:00)." }

$repo = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $repo ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "가상환경의 pythonw.exe가 없습니다: $pythonw" }

$arguments = @("-m", "satsat.cli", "--data-dir", "`"$DataDir`"", "update", "--trigger", "schedule", "--pack", $Pack)
if ($Embedder) { $arguments += @("--embedder", $Embedder) }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument ($arguments -join " ") -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 12) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Description "샅샅 자료 갱신 (변환·추출 → OCR → 그림 설명 → 임베딩)" -Force | Out-Null
Write-Host "등록했습니다: 매일 $Time · 작업 이름 '$TaskName' · 관리 화면에서 결과 확인"
