<#
  정훈 증권 — 무인 루틴을 윈도우 작업 스케줄러에 등록 (경로 B)

  ★[2026-09-01 정훈 지시 "무인 다 로컬로 빼자"]
  정본 = docs/routines.md 「실제 스케줄 등록」 표. 시각·요일을 바꿀 땐 그 표를 먼저 고친다.

  설계 판단 3가지:
   · StartWhenAvailable = $true  — 절전·종료로 시각을 놓치면 깨어난 직후 따라잡는다.
     웹 Routines는 서버가 늘 깨어 있어 공짜였던 성질이다. 이게 없으면 조용히 건너뛴다.
   · WakeToRun = $true           — 절전 중이면 깨워서 실행. 단 전원이 꺼져 있으면 불가(물리 한계).
   · ExecutionTimeLimit = 2h     — 무한 대기(권한 프롬프트 등)로 좀비가 되는 것 차단.

  사용:  powershell -ExecutionPolicy Bypass -File register_tasks.ps1
         powershell -ExecutionPolicy Bypass -File register_tasks.ps1 -Unregister
#>
param([switch]$Unregister)

$ErrorActionPreference = 'Stop'
$Repo     = 'C:\Users\sd182\portfolio-desk'
$Launcher = Join-Path $Repo '.claude\routines\run_routine.ps1'
$Catchup  = Join-Path $Repo '.claude\routines\catchup.ps1'
$Folder   = '\JeonghunDesk'
$CatchupName = 'JD-catchup-on-wake'

$Weekdays = @('Monday','Tuesday','Wednesday','Thursday','Friday')

# 정본 표와 1:1 — docs/routines.md 「실제 스케줄 등록」
# ★[2026-09-10 정훈 지시 — 분업 전환] 로컬 스케줄은 **R1(영상)만** 남긴다.
#   R2 보고서 = 정훈 "보고서 작성" 시 로컬 대화형 / 재료 = 클라우드 C2(평일 16:00) / R3 = 클라우드(토 09:00).
#   R4a·R4b·R4c(재시도 파수꾼)는 무인 R2가 없어졌으므로 폐지.
#   근거 = docs/research/local_regression_audit_2026-09-10.md (로컬 무인 R2 자력 완주 0/8).
#   아래 $Retired는 이 스크립트를 다시 돌리면 **비활성화**한다(삭제 아님 — 되돌리기 쉽게).
# ★[2026-09-17 정훈 지시 "16시 루틴 끝나면 자동으로 보고서 작성 후 할 일 나한테 카톡으로 보내"]
#   R2를 **C2 prep 소비형**으로 되살린다 — 16:30 시작 → 런처가 prep을 최대 60분 기다림 → 보고서 → 할 일 카톡.
#   9/10에 끈 원인 셋 중 ①권한(허용목록 보강·push는 런처) ②데스크 토큰(prep이 대신 = 스폰 0)은 해소, ③PC 절전은 그대로다.
#   Hours = 실행시간 상한. R2는 대기 60분 + 작성 시간이라 2시간이면 한창 쓰다 잘린다 → 3시간.
# ★[2026-12-11 정훈 승인 '응, 전환해' — 새 틀 전환] 매일 영상(R1)·보고서 배달(R2) 폐지.
#   대신 마감 대사(16:10·20:10)가 신호등(desk_v2.py push)을 돌려 **바뀐 것만** 카톡을 보낸다.
#   되살리려면 아래 두 줄을 $Routines에 넣고 $Retired에서 두 이름을 뺀 뒤 이 스크립트를 다시 돌린다.
#     @{ Kind='r1'; Name='JD-R1-video-prefetch'; Time='10:00'; Days=$Weekdays; Desc='영상 리서치 프리페치 (3채널 자막)'; Hours=2 }
#     @{ Kind='r2'; Name='JD-R2-main-report';    Time='17:40'; Days=$Weekdays; Desc='할 일 카톡 배달부 (C3 보고서 없으면 폴백 작성)'; Hours=3 }
$Routines = @()
$Retired = @('JD-R1-video-prefetch','JD-R2-main-report','JD-brief','JD-R3-calibration','JD-R4a-retry-2000','JD-R4b-retry-2115','JD-R4c-retry-0230')

if ($Unregister) {
  if (Get-ScheduledTask -TaskName $CatchupName -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $CatchupName -TaskPath "$Folder\" -Confirm:$false
    Write-Output "removed  $CatchupName"
  }
  if (Get-ScheduledTask -TaskName 'JD-price-watch' -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName 'JD-price-watch' -TaskPath "$Folder\" -Confirm:$false
    Write-Output "removed  JD-price-watch"
  }
  foreach ($r in $Routines) {
    if (Get-ScheduledTask -TaskName $r.Name -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
      Unregister-ScheduledTask -TaskName $r.Name -TaskPath "$Folder\" -Confirm:$false
      Write-Output "removed  $($r.Name)"
    }
  }
  exit 0
}

if (-not (Test-Path $Launcher)) { throw "런처가 없다: $Launcher" }

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew

foreach ($r in $Routines) {
  $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -File `"$Launcher`" -Kind $($r.Kind)" -WorkingDirectory $Repo
  $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $r.Days -At $r.Time

  $rSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours $r.Hours) -MultipleInstances IgnoreNew

  if (Get-ScheduledTask -TaskName $r.Name -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $r.Name -TaskPath "$Folder\" -Confirm:$false
  }
  Register-ScheduledTask -TaskName $r.Name -TaskPath $Folder -Action $action -Trigger $trigger -Principal $principal -Settings $rSettings -Description "$($r.Desc) - 정본 docs/routines.md" | Out-Null
  Write-Output ("registered  {0,-22} {1}  {2}" -f $r.Name, $r.Time, ($r.Days -join ','))
}

foreach ($n in $Retired) {
  $t = Get-ScheduledTask -TaskName $n -TaskPath "$Folder\" -ErrorAction SilentlyContinue
  if ($t -and $t.State -ne 'Disabled') {
    Disable-ScheduledTask -TaskName $n -TaskPath "$Folder\" | Out-Null
    Write-Output "disabled    $n (폐지된 루틴 — 사유는 위 주석)"
  }
}

# ── 장중 트리거 감시 [9/3 신설] — 폰 상시 가용 전환에 따른 실시간 대응 ──────
#   정훈 폰창이 하루 3시간20분일 땐 실시간으로 알 이유가 없었다(그 창에서만 집행하니까).
#   9/3 평일 상시 전환으로 "가격이 닿는 순간"이 곧 행동 가능 시점이 됐다.
#   ⚠️ 알림 전용 — 자동 매매 없음. price_watch.py는 notify.py로 텔레그램만 보낸다.
#   ⚠️ 스크립트 자신이 장 시간을 판정해 밖이면 즉시 종료하므로, 트리거가 넉넉해도 무해하다.
$WatchName = 'JD-price-watch'
$Watcher = Join-Path $Repo '.claude\skills\portfolio-desk\scripts\price_watch.py'
if (Test-Path $Watcher) {
  $wAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument (
    "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -Command " +
    "`"& { `$env:Path='$env:LOCALAPPDATA\Programs\Python\Python312;' + `$env:Path; " +
    "python '$Watcher' --once --quiet }`"") -WorkingDirectory $Repo
  # KRX 프리(08:00~) + 정규 + 애프터(~20:00) → **08:00부터 12시간**.
  # ★[9/4] 토스 market-calendar 1차 출처로 확인: integrated(KRX+NXT) 기준
  #   **오늘도 이미 08:00~20:00**이다. 우리가 "9/14부터 확장"이라고 적은 건
  #   NXT(넥스트레이드)를 빼먹은 서술이었다 — 09:00 시작은 프리마켓 1시간을 통째로 놓쳤다.
  # ⚠️ [9/3 정정①] 첫 등록은 6h30m이라 15:30에 끊겼다 — 시간외가 감시 사각이었다.
  # ⚠️ [9/3 정정②] 9h(18:00)도 부족하다 — **9/14부터 애프터마켓이 20:00까지**다
  #    (시간외단일가 폐지 → 시간외접속매매 16:00~20:00, 한국거래소 확정).
  #    스크립트가 장 시간을 스스로 판정해 밖이면 즉시 종료하므로 11시간이어도 헛돌지 않는다.
  # ★[9/9 해소] 프리마켓 사각을 닫았다 — **07:00부터 13시간**(07:00~20:00).
  #    9/13까지 07:00~08:00 구간은 market_open_kst가 '장 마감'으로 판정해 아무것도 안 하고 끝나고,
  #    9/14부터 코드가 스스로 'KRX 프리마켓'을 인식한다(AFTER_MKT_REFORM 분기) — 날짜 분기를 여기 둘 필요가 없다.
  #    새 태스크를 만들지 않고 기존 창을 앞으로 늘렸다: 태스크가 둘이면 알림도 둘이 된다.
  $wt1 = New-ScheduledTaskTrigger -Daily -At '07:00'
  $wt1.Repetition = (New-ScheduledTaskTrigger -Once -At '07:00' `
      -RepetitionInterval (New-TimeSpan -Minutes 10) `
      -RepetitionDuration (New-TimeSpan -Hours 13)).Repetition
  $wt2 = New-ScheduledTaskTrigger -Daily -At '22:30'
  $wt2.Repetition = (New-ScheduledTaskTrigger -Once -At '22:30' `
      -RepetitionInterval (New-TimeSpan -Minutes 10) `
      -RepetitionDuration (New-TimeSpan -Hours 6 -Minutes 30)).Repetition
  # 감시는 가볍고 자주 돈다 — 2시간 상한(루틴용)은 과하므로 5분으로 줄인다.
  $wSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
      -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
      -MultipleInstances IgnoreNew
  if (Get-ScheduledTask -TaskName $WatchName -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $WatchName -TaskPath "$Folder\" -Confirm:$false
  }
  Register-ScheduledTask -TaskName $WatchName -TaskPath $Folder -Action $wAction `
      -Trigger @($wt1, $wt2) -Principal $principal -Settings $wSettings `
      -Description "장중 트리거 감시(10분) - 알림 전용 - 정본 docs/routines.md" | Out-Null
  Write-Output ("registered  {0,-22} {1}" -f $WatchName, '08:00(12h)·22:30(6.5h) +10분')
}

# ── 마감 대사 [10/12 신설] — 외인 수급·코스피 낙폭 확정을 요청 없이 매일 ────────
#   정훈 10/12: "이런 걸 계속 자동으로 요청하게 말고 너가 완성시켜봐".
#   장중 보고서가 '잠정'으로 적은 수급·낙폭은 "마감 후 대사" 할 일로만 남았고, 사람이 시켜야 돌았다
#   (flows.json에 '잠정 — 대사 필요'가 7거래일째 누적). 토큰 0 · 네이버·Yahoo 무키 + 종목 일봉 재수집·토스 1분봉 감사(조회 전용 · 토스 키 사용 · 키 없으면 감사 생략하고 메모).
#   16:10 = 정규장 마감 1차(잠정) / 20:10 = 애프터마켓 종료 뒤 2차(1차와 일치하면 확정).
$CloseName = 'JD-close-reconcile'
$Closer = Join-Path $Repo '.claude\skills\portfolio-desk\scripts\close_reconcile.py'
if (Test-Path $Closer) {
  # ★[2026-11-22 감사 D8] 舊 `python ... *>> close_reconcile.log`는 **판독 불가 로그**를 만들었다 — PowerShell 5.1이
  #   python의 UTF-8 출력을 콘솔 코드페이지(cp949)로 읽고 `*>>`가 UTF-16LE로 써서 한글이 이중 인코딩됐다
  #   (머리 0xFF 0xFE · '?좑툘 ?쇰큺 罹먯떆'). 그 안에 '로컬 main skipped(브랜치 ≠ main)'가 20회 찍혀 있었는데 아무도 못 읽었다.
  #   ⇒ PowerShell 리다이렉트를 없애고 python이 직접 UTF-8(BOM 없음)로 덧붙인다(`--log`). 옛 UTF-16 파일은 첫 실행이 옆으로 치운다.
  #   ⚠️ 이 파일을 고쳐도 **작업을 다시 등록해야** 적용된다(이 스크립트 재실행 — docs/routines.md 「실제 스케줄 등록」).
  $cAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument (
    "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -Command " +
    "`"& { `$env:Path='$env:LOCALAPPDATA\Programs\Python\Python312;' + `$env:Path; `$env:PYTHONIOENCODING='utf-8'; `$env:PYTHONUTF8='1'; " +
    "python '$Closer' --commit --log '$Repo\data\logs\routines\close_reconcile.log' }`"") -WorkingDirectory $Repo
  $cTriggers = @(
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At '16:10'),
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At '20:10')
  )
  $cSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
      -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
      -MultipleInstances IgnoreNew
  if (Get-ScheduledTask -TaskName $CloseName -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $CloseName -TaskPath "$Folder\" -Confirm:$false
  }
  Register-ScheduledTask -TaskName $CloseName -TaskPath $Folder -Action $cAction `
      -Trigger $cTriggers -Principal $principal -Settings $cSettings `
      -Description "마감 대사(외인 수급·코스피 낙폭 확정) 16:10·20:10 - 정본 docs/routines.md" | Out-Null
  Write-Output ("registered  {0,-22} {1}" -f $CloseName, '16:10·20:10')
}

# ── 정기 브리핑 [9/4 신설] — 할 일 중심 카톡 요약 하루 3회 ────────────────
#   정훈 9/4: "내가 할 일, 그리고 했는지도 체크해서 확인 느낌으로".
#   ⚠️ **10분마다 보내지 않는다.** 감시는 10분마다 돌지만(토큰 0) 카톡은
#     ①새 전이 ②하루 3회 정기 뿐이다. 10분 간격이면 하루 60통이고,
#     매일 같은 알림이 오면 알림 자체를 안 보게 된다 — 그러면 만든 의미가 사라진다.
#     (price_watch의 전이 기반 설계와 같은 이유)
#   시각 = 국내 개장 09:05 · 국내 마감 15:40 · 미국 개장 22:35
$BriefName = 'JD-brief'
$Notify = Join-Path $Repo '.claude\skills\portfolio-desk\scripts\notify.py'
# ★[2026-12-11 정훈 승인 '응, 꺼'] 하루 3회 할 일 카톡 폐지 — 매일 보고서가 멈춰 목록이 낡는다. 알림은 신호등(바뀐 날만).
#   되살리려면 아래 조건의 `$false -and`를 지우고 $Retired에서 'JD-brief'를 뺀다.
if ($false -and (Test-Path $Notify)) {
  $bAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument (
    "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -Command " +
    "`"& { `$env:Path='$env:LOCALAPPDATA\Programs\Python\Python312;' + `$env:Path; " +
    "python '$Notify' --brief }`"") -WorkingDirectory $Repo
  $bTriggers = @(
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At '09:05'),
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At '15:40'),
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At '22:35')
  )
  $bSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
      -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
      -MultipleInstances IgnoreNew
  if (Get-ScheduledTask -TaskName $BriefName -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $BriefName -TaskPath "$Folder\" -Confirm:$false
  }
  Register-ScheduledTask -TaskName $BriefName -TaskPath $Folder -Action $bAction `
      -Trigger $bTriggers -Principal $principal -Settings $bSettings `
      -Description "정기 브리핑(할 일 중심) 09:05·15:40·22:35 - 정본 docs/routines.md" | Out-Null
  Write-Output ("registered  {0,-22} {1}" -f $BriefName, '09:05·15:40·22:35')
}

# ── 캐치업 [9/2 신설] — 꺼져 있어 놓친 루틴을 켜지자마자 따라잡는다 ──────────
#   StartWhenAvailable은 **절전**은 따라잡지만 **전원 종료**는 못 따라잡는다.
#   9/1 14:34~9/2 15:13 머신이 꺼져 R2·R4a·R4b·R1이 통째로 증발한 것이 그 증거다
#   (경로 B 전환 이후 보고서 0건의 실제 원인). 부팅·로그온 시 한 번 점검한다.
#   ⚠️ 이 태스크 자체는 가볍다 — 놓친 게 없으면 즉시 종료한다(판정만 하고 끝).
if (Test-Path $Catchup) {
  $cAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-ExecutionPolicy Bypass -NoProfile -WindowStyle Hidden -File `"$Catchup`"" -WorkingDirectory $Repo
  # 로그온 트리거만 쓴다. 3분 지연 = 네트워크·PATH가 준비될 시간(스케줄러 세션은 늦게 붙는다).
  # ⚠️ `-AtStartup`은 **관리자 권한이 필요해 쓸 수 없다**(9/2 실측: Access is denied).
  #    실효 손실은 거의 없다 — 꺼진 머신을 켜면 정훈이 로그온하기 때문이다.
  #    (자동 로그인 없이 잠금화면에 방치되는 경우만 사각으로 남는다.)
  $cTriggers = @( (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME") )
  foreach ($t in $cTriggers) { $t.Delay = 'PT3M' }
  # ★[2026-10-20] 평일 11:20·13:20·15:20·17:20 — 로그온만으로는 '돌았지만 한도에 막힌 R1'을 리셋 뒤 다시 밀 수 없다
  #   (10/15 R1 10:00 TOKEN_LIMIT · 13:10 리셋 · 그날 재시도 0회). 판정만 하고 끝나는 가벼운 태스크다.
  foreach ($at in '11:20','13:20','15:20','17:20') { $cTriggers += (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Weekdays -At $at) }
  if (Get-ScheduledTask -TaskName $CatchupName -TaskPath "$Folder\" -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $CatchupName -TaskPath "$Folder\" -Confirm:$false
  }
  Register-ScheduledTask -TaskName $CatchupName -TaskPath $Folder -Action $cAction -Trigger $cTriggers -Principal $principal -Settings $settings -Description "부팅·로그온 시 놓친 루틴 따라잡기 - 정본 docs/routines.md" | Out-Null
  Write-Output ("registered  {0,-22} {1}" -f $CatchupName, '로그온 +3분 · 평일 11:20·13:20·15:20·17:20')
}

Write-Output ""
Write-Output "등록 완료. 확인: Get-ScheduledTask -TaskPath '\JeonghunDesk\' | Format-Table TaskName,State"
