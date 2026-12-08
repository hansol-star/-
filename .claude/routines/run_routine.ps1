<#
  정훈 증권 — 무인 루틴 런처 (경로 B · 로컬 작업 스케줄러)

  ★[2026-09-01 정훈 지시 "무인 다 로컬로 빼자"] 舊 웹 Claude Code Routines를 대체한다.
  왜 옮겼나: 8/31 로컬 이전으로 yt-dlp 스트림·자막(429 우회)이 열렸는데, 정작 그 이득이
  가장 큰 R1(영상 프리페치)이 웹에서 돌아 **열린 경로에 닿지 못했다.**

  이 런처가 지는 책임 4가지 — 웹 Routines가 공짜로 주던 것들이라 직접 만들어야 한다:
    ① 프롬프트 정본화  : docs/routines.md에서 매 실행 직접 읽는다(사본 없음 = 문서=실행물).
    ② 자격증명 격리    : 토스 키를 환경에서 **지우고** 자식 프로세스를 띄운다(아래 §토스).
    ③ 실패 가시화     : 웹은 실패가 기록에 남았다. 로컬은 조용하다 → 로그 + 상태파일 + 토스트.
    ④ 시각 정합       : KST 고정(kst_now.py와 같은 UTC+9) — 로컬 시계 오독 방지.

  §토스 — 이 스크립트에서 가장 중요한 줄:
    CLAUDE.md 운영제약 = "무인 루틴(경로 B)에는 토스 키를 노출하지 않는다 —
    사람이 안 보는 세션에 매매 권한을 주지 않는다." 8/31에 키를 사용자 환경변수로
    저장했으므로 **작업 스케줄러 자식 프로세스는 기본적으로 그 키를 상속한다.**
    ⇒ 여기서 명시적으로 제거한다. 이게 빠지면 룰 위반이다.

  사용:
    powershell -ExecutionPolicy Bypass -File run_routine.ps1 -Kind r2
    powershell -ExecutionPolicy Bypass -File run_routine.ps1 -Kind r2 -DryRun
    powershell -ExecutionPolicy Bypass -File run_routine.ps1 -SelfTest   # 판정기(verdict) 픽스처 자가검증 — claude·git 호출 없음
#>
[CmdletBinding(DefaultParameterSetName='Run')]
param(
  [Parameter(Mandatory=$true, ParameterSetName='Run')]
  [ValidateSet('r1','r2','r3','r4a','r4b','r4c')]
  [string]$Kind,

  # ★[2026-11-22 감사 C6/D3] 판정기 자가검증 — 로그 샘플(구독 결제 연체·로그인 만료·한도·일반 실패·모델 산문의
  #   'subscription' 오탐)을 Get-RoutineVerdict에 넣어 기대 판정과 대조한다. 부작용 없음(로그·상태파일·알림 안 씀).
  [Parameter(Mandatory=$true, ParameterSetName='SelfTest')]
  [switch]$SelfTest,

  # 무인 기본값 = acceptEdits. 권한에 막히면 **조용히 넘어가지 말고** settings.json
  # allow 목록에 추가하는 것이 정답이다(bypassPermissions는 최후수단·정훈 판단).
  [string]$PermissionMode = 'acceptEdits',

  [switch]$DryRun,

  # 지각 한도(아래 $MaxLateMap)를 무시하고 강제 실행 — 사람이 손으로 돌릴 때만.
  [switch]$Force,

  # R2 전용: 클라우드 C2 준비본(docs/prep/prep_{날짜}.md)이 origin/main에 올라올 때까지 기다리는 최대 분.
  # 손으로 돌릴 때 기다리기 싫으면 -PrepWaitMin 0.
  [int]$PrepWaitMin = 60
)

$ErrorActionPreference = 'Stop'
$Repo = 'C:\Users\sd182\portfolio-desk'
$Scripts = Join-Path $Repo '.claude\skills\portfolio-desk\scripts'
$LogDir = Join-Path $Repo 'data\logs\routines'

# ── 판정기 — "돌았다"가 아니라 "쓸 것을 냈나"로 본다(8/22 교훈) ─────────────────
# ★[2026-11-22 감사 C6/D3] 舊 판정은 실행 끝에 인라인 정규식 4개로만 갈랐고, **구독 결제 연체**
#   ("Claude Code can't use your Claude subscription, usually because a payment is past due")를 아무 것도 못 잡아
#   11/10~11/18 R1·R2 9건이 원인 없는 'FAILED 0분'으로 카톡에 나갔다(정훈이 할 일 = 결제 갱신이 8일 늦어졌다).
#   ⇒ 판정을 함수로 떼어 -SelfTest가 로그 샘플로 검증하게 했고, 'BILLING'을 **최우선**으로 둔다
#     (결제 문구의 링크가 로그인 정규식 '/login'류와 섞여도 원인이 가려지지 않게 notLogged보다 앞).
#   ⚠️ 정규식은 일반어 'subscription|billing'이 아니라 **CLI 고유 문구**로 좁힌다 — 출력엔 모델 응답이 섞이고,
#     보고서가 '구독비 33,000원(subscription)'을 서술하면 오탐이 난다(검증자 지적).
#   cause = 사람이 할 일 한 줄. last_status.json·notify 카톡·validate가 그대로 읽는다.
$BillingRe = "can.t use your Claude subscription|payment is past due"
function Get-RoutineVerdict([string]$OutText, [int]$Code, [int]$Uncommitted = 0, [bool]$Unpushed = $false, [bool]$NoOutput = $false) {
  # ★[2026-09-17] 백그라운드 강제 종료 — 9/14·9/15 R1의 진짜 사인. 舊 판정은 이걸 UNCOMMITTED로 뭉갰고
  #   validate 힌트는 '권한 누락'을 원인으로 적었다(실제로는 권한이 아니었다).
  # ★[2026-11-25 감사 C6 마무리] BILLING은 **CLI가 실패로 끝났을 때만**(exit≠0 — 실측 r1_2026-11-12 exit=1).
  #   정상 완주(exit 0)한 세션의 출력이 그 문구를 인용(routine-fail-billing 메모·감사 서술)해도 결제 실패로 찍지 않는다.
  $billing  = ($Code -ne 0) -and ($OutText -match $BillingRe)
  $bgKilled = $OutText -match 'Background tasks still running|background (fetch|task|job)[^.\n]{0,80}still running|wait for (its|the) completion notification|ScheduleWakeup'
  # ★[2026-10-20] 'weekly limit' 추가 — 10/16 R1("You've hit your weekly limit")이 FAILED로 찍혀 원인이 가려졌다.
  # ★[2026-11-22 감사 C6 후속 · 11/24 실측] 'hit your [a-z ]{0,20}limit'은 **숫자·하이픈을 못 넘었다** —
  #   11/24 R2 "You've hit your 5-hour limit · resets 9:10pm"이 FAILED로 찍혔다(원인 없는 실패 카톡). [\w -]로 넓힌다.
  $hitLimit = $OutText -match 'session limit|weekly limit|usage limit|rate limit|hit your [\w -]{0,20}limit'
  $permBlock = $OutText -match 'permission denied|requires approval|not allowed'
  $notLogged = $OutText -match 'Not logged in|/login|Failed to authenticate|OAuth session expired|could not be refreshed'
  $v = if ($billing) { 'BILLING' }
       elseif ($notLogged) { 'NOT_LOGGED_IN' }
       elseif ($hitLimit) { 'TOKEN_LIMIT' }
       elseif ($bgKilled) { 'BG_KILLED' }
       elseif ($Code -ne 0) { 'FAILED' }
       elseif ($permBlock) { 'PERMISSION_BLOCKED' }
       elseif ($Uncommitted -gt 0) { 'UNCOMMITTED' }
       elseif ($Unpushed) { 'UNPUSHED' }
       elseif ($NoOutput) { 'NO_OUTPUT' }
       else { 'OK' }
  $lines = @(($OutText -split "`r?`n") | ForEach-Object { $_.Trim() } | Where-Object { $_ -and $_ -notmatch '^\[\d{4}-\d{2}-\d{2} ' })
  $cause = ''
  if ($v -eq 'BILLING') {
    $sig = @($lines | Where-Object { $_ -match $BillingRe } | Select-Object -First 1)
    $cause = "구독 결제 확인 — claude.ai/settings/billing (Claude Code가 구독을 못 쓴다 = 결제 연체 · 클라우드 C2·C3·R3도 같이 멈춤 추정)"
    if ($sig.Count -gt 0) { $cause += " · 로그: " + $sig[0].Substring(0, [Math]::Min(140, $sig[0].Length)) }
  } elseif ($v -eq 'NOT_LOGGED_IN') {
    $cause = "PC의 claude CLI 로그인 만료 — 터미널에서 claude 실행 후 /login 1회"
  } elseif ($v -eq 'TOKEN_LIMIT') {
    # 리셋 시각이 사람이 할 일(기다릴지·대화형으로 이어 쓸지)의 근거다 — 한도 문구 그대로 붙인다.
    $sig = @($lines | Where-Object { $_ -match 'limit' } | Select-Object -First 1)
    $cause = "토큰 한도" + $(if ($sig.Count -gt 0) { " · 로그: " + $sig[0].Substring(0, [Math]::Min(140, $sig[0].Length)) } else { '' })
  } elseif ($v -eq 'FAILED') {
    # 사인을 모르는 실패 — 로그 끝 줄을 그대로 붙인다(원인 미상을 '원인 없음'으로 보이지 않게).
    $tail = @($lines | Select-Object -Last 2) -join ' / '
    $cause = "원인 미분류(exit $Code) · 로그 끝: " + $tail.Substring(0, [Math]::Min(200, $tail.Length))
  }
  return [pscustomobject]@{ verdict = $v; cause = $cause }
}

# ── 해석된 모델 ID ★[2026-11-22 감사 AX-F-03 · AX-F-12] ─────────────────────────────
#   런처 로그의 `model=`은 **별칭**(sonnet/opus)뿐이다. 별칭은 조용히 다음 버전으로 넘어가고(로컬 transcript 실측:
#   마지막 claude-sonnet-5 = 10/31 · 첫 claude-sonnet-5-5 = 11/02), CLI 2.1.280+는 Pro 기본 모델 자체가 Opus 5.5다.
#   ⇒ 실행이 끝나면 이 실행의 세션 transcript(`~/.claude/projects/<레포>/*.jsonl` — entrypoint sdk-cli + 머리말
#     '[무인 루틴 <kind>')에서 assistant `message.model`을 읽어 로그·상태파일에 남긴다(stream-json 전환 없이 — 출력 파싱 불변).
#   불일치(별칭 계열 ≠ 해석 ID 계열 — 예: sonnet을 줬는데 opus)는 `model_mismatch=true`로 상태파일에 남긴다.
#   ⚠️ 판정 불가(transcript 없음·'<synthetic>'뿐 — 0분 실패)는 불일치가 아니다(빈 값).
function Get-TranscriptModels([string[]]$Lines) {
  $ids = @()
  foreach ($l in $Lines) {
    if ($l -notmatch '"type":"assistant"') { continue }
    $m = [regex]::Match($l, '"message":\{.*?"model":"([^"]+)"')
    if ($m.Success -and $m.Groups[1].Value -ne '<synthetic>') { $ids += $m.Groups[1].Value }
  }
  return @($ids | Select-Object -Unique)
}
function Test-ModelMismatch([string]$Alias, [string[]]$Ids) {
  $known = @($Ids | Where-Object { $_ })
  if ($known.Count -eq 0 -or $Alias -notin 'sonnet','opus','haiku') { return $false }
  return (@($known | Where-Object { $_ -notmatch $Alias }).Count -gt 0)
}
function Find-RoutineModels([datetime]$SinceUtc, [string]$KindTag) {
  $dir = Join-Path $env:USERPROFILE ('.claude\projects\' + ($Repo -replace '[:\\]', '-'))
  if (-not (Test-Path $dir)) { return @() }
  $ids = @()
  foreach ($f in @(Get-ChildItem $dir -Filter *.jsonl -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTimeUtc -ge $SinceUtc })) {
    # 대화형 세션(entrypoint claude-desktop·cli)이 이 머리말 문구를 인용해도 걸리지 않게 sdk-cli + 머리말 둘 다 본다.
    if (-not (Select-String -Path $f.FullName -SimpleMatch -Pattern '"entrypoint":"sdk-cli"' -List -Encoding UTF8 -ErrorAction SilentlyContinue)) { continue }
    if (-not (Select-String -Path $f.FullName -SimpleMatch -Pattern $KindTag -List -Encoding UTF8 -ErrorAction SilentlyContinue)) { continue }
    $lines = @(Select-String -Path $f.FullName -SimpleMatch -Pattern '"type":"assistant"' -Encoding UTF8 -ErrorAction SilentlyContinue | ForEach-Object { $_.Line })
    $ids += Get-TranscriptModels $lines
  }
  return @($ids | Select-Object -Unique)
}

if ($SelfTest) {
  # 픽스처 = 실제 로그 문구(r1_2026-11-12.log:6 · 10/16 weekly limit · 9/1 NOT_LOGGED_IN) + 오탐 함정.
  $bill = "Claude Code can't use your Claude subscription, usually because a payment is past due · Pay or renew at https://claude.ai/settings/billing (if you just paid, try again shortly), or use an Anthropic API key instead"
  $cases = @(
    @{ name='구독 결제 연체 → BILLING(최우선)'; text=$bill; code=1; want='BILLING'; cause='claude.ai/settings/billing' },
    @{ name='결제 문구 + /login 링크가 섞여도 BILLING'; text="$bill`nPlease run /login"; code=1; want='BILLING'; cause='결제' },
    @{ name='로그인 만료 → NOT_LOGGED_IN'; text='Invalid API key · Please run /login'; code=1; want='NOT_LOGGED_IN'; cause='/login' },
    @{ name='주간 한도 → TOKEN_LIMIT'; text="You've hit your weekly limit · resets Oct 19, 10pm"; code=1; want='TOKEN_LIMIT'; cause='' },
    @{ name='5시간 한도(숫자·하이픈) → TOKEN_LIMIT (11/24 R2 실측)'; text="You've hit your 5-hour limit · resets 9:10pm (Asia/Seoul)"; code=1; want='TOKEN_LIMIT'; cause='resets 9:10pm' },
    @{ name="모델 산문의 '구독비 33,000원 subscription'은 BILLING 아님"; text='보고서: 구독비 33,000원(subscription billing) 순가치 차감 완료'; code=0; want='OK'; cause='' },
    @{ name='사인 없는 실패 → FAILED + 로그 끝 줄'; text="something\nError: boom"; code=1; want='FAILED'; cause='boom' },
    @{ name='정상 완주(exit 0) 출력이 결제 문구를 인용해도 BILLING 아님'; text="메모 인용: $bill"; code=0; want='OK'; cause='' }
  )
  $fail = 0
  foreach ($c in $cases) {
    $r = Get-RoutineVerdict -OutText ($c.text -replace '\\n', "`n") -Code $c.code
    $ok = ($r.verdict -eq $c.want) -and (-not $c.cause -or $r.cause.Contains($c.cause))
    if (-not $ok) { $fail++ }
    Write-Output ("{0} {1} — got {2} · cause='{3}'" -f $(if ($ok) { 'PASS' } else { 'FAIL' }), $c.name, $r.verdict, $r.cause)
  }
  # 해석 모델 ID(AX-F-03) — transcript 줄 픽스처
  $tl = @(
    '{"parentUuid":null,"type":"user","message":{"role":"user","content":"\"model\":\"claude-opus-5-5\" 인용"}}',
    '{"parentUuid":"a","isSidechain":false,"type":"assistant","message":{"id":"x","container":null,"model":"claude-sonnet-5-5","role":"assistant"}}',
    '{"parentUuid":"b","isSidechain":false,"type":"assistant","message":{"id":"y","container":null,"model":"<synthetic>","role":"assistant"}}',
    '{"parentUuid":"c","isSidechain":false,"type":"assistant","message":{"id":"z","container":null,"model":"claude-sonnet-5-5","role":"assistant"}}'
  )
  $mids = @(Get-TranscriptModels $tl)
  $mcases = @(
    @{ name='transcript → assistant message.model만(사용자 인용·synthetic 제외 · 중복 제거)'; ok=(($mids -join ',') -eq 'claude-sonnet-5-5') },
    @{ name='sonnet 별칭 + sonnet ID = 불일치 아님'; ok=(-not (Test-ModelMismatch 'sonnet' $mids)) },
    @{ name='sonnet 별칭인데 opus로 돌았으면 불일치'; ok=(Test-ModelMismatch 'sonnet' @('claude-opus-5-5')) },
    @{ name='R3 opus 별칭 + opus ID = 불일치 아님(루틴별 별칭 대조)'; ok=(-not (Test-ModelMismatch 'opus' @('claude-opus-5-5'))) },
    @{ name='ID 없음(0분 실패 = synthetic뿐) = 판정 불가 → 불일치 아님'; ok=(-not (Test-ModelMismatch 'sonnet' @())) }
  )
  foreach ($c in $mcases) {
    if (-not $c.ok) { $fail++ }
    Write-Output ("{0} {1}" -f $(if ($c.ok) { 'PASS' } else { 'FAIL' }), $c.name)
  }
  Write-Output $(if ($fail -eq 0) { 'SELFTEST PASS' } else { "SELFTEST FAIL ($fail)" })
  exit $(if ($fail -eq 0) { 0 } else { 1 })
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# ── KST (UTC+9 고정 — 한국은 서머타임 없음. 로컬 시계 설정에 기대지 않는다) ──
function Get-Kst { (Get-Date).ToUniversalTime().AddHours(9) }
$kst = Get-Kst
$stamp = $kst.ToString('yyyy-MM-dd')
$LogFile = Join-Path $LogDir "$Kind`_$stamp.log"
$StatusFile = Join-Path $LogDir 'last_status.json'

function Write-Log([string]$msg) {
  $line = "[{0}] {1}" -f (Get-Kst).ToString('yyyy-MM-dd HH:mm:ss'), $msg
  Add-Content -Path $LogFile -Value $line -Encoding utf8
  Write-Output $line
}

# ── PATH — 스케줄러 세션은 로그인 셸의 PATH를 다 못 받는다 ────────────────
$env:Path = "$env:APPDATA\npm;$env:LOCALAPPDATA\Programs\Python\Python312;" +
            "$env:LOCALAPPDATA\Programs\Python\Python312\Scripts;$env:USERPROFILE\bin;" +
            "C:\Program Files\Git\bin;C:\Program Files\nodejs;$env:Path"
$env:PYTHONUTF8 = '1'          # 콘솔 cp949에서 한글 출력이 깨지는 것 방지
$env:PYTHONIOENCODING = 'utf-8'
# ★[9/16] print 모드는 백그라운드 서브에이전트를 600초 뒤 강제 종료한다. 9/15 R1이 마무리(로그·앱 반영·커밋)를
#   research-feed 백그라운드에 넘긴 채 잘려 verdict=UNCOMMITTED·반영 0건으로 끝났다(9/9 이후 영상 공백의 실체).
#   0 = 무제한 대기 — 루틴 전체 상한은 작업 스케줄러 실행시간 제한이 맡는다.
$env:CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS = '0'
# 자식 프로세스와 주고받는 텍스트를 UTF-8로 고정(한글 프롬프트·로그 깨짐 방지)
try {
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  [Console]::InputEncoding  = [System.Text.Encoding]::UTF8
  # BOM 없는 UTF-8 — [Text.Encoding]::UTF8은 파이프 앞에 BOM을 붙인다.
  # 9/10 세션 기록에서 프롬프트 첫머리가 '﻿﻿'(파일 BOM + 파이프 BOM)로 들어간 게 확인됐다.
  $OutputEncoding = New-Object System.Text.UTF8Encoding($false)
} catch { }

# ── §토스: 매매 가능한 자격증명을 자식에게 물려주지 않는다 ────────────────
$scrubbed = @()
foreach ($k in 'TOSS_CLIENT_ID','TOSS_CLIENT_SECRET') {
  if (Test-Path "env:$k") { Remove-Item "env:$k"; $scrubbed += $k }
}

Write-Log "=== 루틴 $Kind 시작 (KST $($kst.ToString('yyyy-MM-dd HH:mm')) · $PermissionMode) ==="
if ($scrubbed.Count -gt 0) { Write-Log "토스 키 제거: $($scrubbed -join ',') (무인 세션 매매권한 차단)" }
else { Write-Log "토스 키 없음 — 제거 불요" }

Set-Location $Repo

# ── 지각 감지 — 절전이 루틴을 먹는다 [9/1 신설] ──────────────────────────
#   9/1 실측: R1은 10:00 예약인데 **12:00에 돌았다**. 이벤트로그상 04:27 절전 → 11:57 복귀 →
#   StartWhenAvailable로 뒤늦게 기동. WakeToRun=True·wake timer도 켜져 있는데 안 깼다.
#   물리 한계라 못 막지만 **조용히 넘어가면 안 된다** — 2시간 늦은 R1은 '오늘 오전 영상'을
#   놓치고, 그 공백은 다음날 R1이 메운다는 전제가 깨진다. 기록해서 보이게 만든다.
# ★[9/17] R2 16:00 → 16:30 — 무인 R2 재가동(C2 prep 소비형). C2 커밋 실측 16:28~16:37이라 그 직후에 붙인다.
# ★[9/21] R2 16:30 → 17:40 — 보고서 본체가 클라우드 C3(17:00)로 가고 R2는 배달부가 됐다. 작업 스케줄러는
#   17:40으로 바뀌었는데 이 표만 16:30에 남아 **매일 '지각 70분 — 절전/전원 확인' 거짓 경고**를 냈다(9/21 로그 실측).
$SchedMap = @{ r1='10:00'; r2='17:40'; r3='09:00'; r4a='20:00'; r4b='21:15'; r4c='02:30' }

# ── 모델 배분 ★[2026-09-09 정훈 지시 "모델 잘 선택해서 해, opus만 쓰지 말고"] ──────
#
# 왜: 런처가 `--model`을 안 줘서 **루틴 7개가 전부 기본값(opus)으로** 돌고 있었다.
#     🔴[9/10 정정] 이 전제는 틀렸다 — 9/1~9/9 루틴 24세션·1,469턴이 전부 sonnet-5(opus 0턴).
#     `claude -p` 기본값이 이미 sonnet이었다. 명시 지정은 기본값 변동 방어로만 의미가 있다(절감 0).
#     🔴★[2026-11-22 감사 AX-F-12] **그 '절감 0'은 CLI 버전 조건부다.** Claude Code **v2.1.280부터 Pro 기본 모델 = Opus 5.5**
#     (그 전엔 Pro 기본이 Sonnet으로 해석됐다 — 9월 실측이 sonnet이었던 이유). 설치본은 11/22 현재 2.1.251이라 아직은
#     빼도 sonnet이지만, **CLI를 2.1.280 이상으로 올리는 순간 `--model sonnet`이 Opus 과금(단가 약 2배)을 막는 실질 장치가 된다.**
#     ⇒ **`--model $Model`을 지우지 말 것.** 업그레이드 점검표 = docs/routines.md 「CLI 업그레이드 점검표」.
#     데스크 9개는 이미 sonnet인데(7/15 정훈 지시) 정작 그걸 부르는 세션이 opus였다.
#
# 배분 원칙 — **판단의 무게로 가른다**:
#   R1  영상 프리페치   sonnet : 자막 태깅·교차검증. 양이 많고 판정 난이도는 낮다.
#                                (hunter_digest가 이미 3.5x 압축해 입력도 정제돼 있다)
#   R2  메인 보고서     sonnet : 매일 도는 가장 무거운 세션. 데스크가 이미 sonnet이므로
#                                종합 단계만 opus로 두는 이득이 크지 않다고 판단.
#   R4  재시도 파수꾼   sonnet : R2와 같은 일을 한다.
#   R3  주말 캘리브레이션 opus  : 주 1회뿐이고 **통계 해석·편향 판정**이라 난이도가 다르다.
#                                별점 기준·목표가 방법론을 건드리는 자리다.
#
# ⚠️ **롤백 조건부다** — 7/15에 데스크를 opus→sonnet으로 바꿀 때와 같은 조건을 건다:
#    별점·스코어·PM 종합의 **품질 저하 징후가 R3 주간 캘리브레이션에서 감지되면 R2를 opus로 즉시 복귀**한다.
#    (`target_score` 낙관편향·`star_validate`·밴드 적중률이 그 감시 지표다)
# ⚠️ 모델 이름은 별칭을 쓴다 — 버전이 올라가도 런처를 안 고쳐도 되게.
#    ★[2026-11-22 감사 AX-F-03] 별칭은 조용히 다음 버전으로 넘어간다(sonnet = 9월 Sonnet 5 → 11월 Sonnet 5.5).
#    로그의 `model=`은 별칭뿐이라 실행 뒤 세션 transcript(message.model)에서 **해석된 모델 ID**를 읽어 함께 남긴다(아래 §모델 확인).
$ModelMap = @{ r1='sonnet'; r2='sonnet'; r3='opus'; r4a='sonnet'; r4b='sonnet'; r4c='sonnet' }
$Model = $ModelMap[$Kind]
if (-not $Model) { $Model = 'sonnet' }
$Scheduled = $SchedMap[$Kind]
$LateMin = 0
try {
  $due = [datetime]::ParseExact("$($kst.ToString('yyyy-MM-dd')) $Scheduled", 'yyyy-MM-dd HH:mm', $null)
  $LateMin = [int]([math]::Round(($kst - $due).TotalMinutes))
  if ($LateMin -ge 45) { Write-Log "지각 실행 ${LateMin}분 (예정 $Scheduled) — 절전/전원 확인" }
} catch { $LateMin = 0 }

# ── 지각 한도 — 너무 늦은 실행은 안 하느니만 못하다 [2026-09-10 신설] ──────────
#   9/10 실측: 머신이 절전에서 13:20에 깨자 StartWhenAvailable이 **02:30 예약 R4c를
#   11시간 늦게(651분)** 띄웠다. 시작 직후 죽어서 피해는 없었지만, 끝까지 돌았다면
#   `report_guard --check`가 "오늘 보고서 없음 → 지금 내라"(exit 1)를 돌려줘
#   **장중 13시에 R2보다 먼저 보고서를 쓰기 시작했을 것이다.**
#   ⇒ 루틴마다 '이 시각 넘으면 의미 없음' 한도를 둔다. catchup.ps1의 포기 시각과 맞춘다
#     (R1 20:00[9/28 개정] · R2 23:00). R4a는 R4b가 넘겨받는 21:15까지, R4c는 새벽 04:00까지.
#   ⚠️ 건너뛸 땐 last_status.json을 **덮지 않는다** — 직전 실제 실행의 판정을 지우면 안 된다.
#   ★[2026-09-28] r1 330 → 600(20:00). 330은 'R1이 로컬 R2 보고서(16:30)보다 먼저 끝나야 한다'는
#     舊 전제였는데 보고서 본체는 9/21 클라우드 C3로 갔다. 그 뒤 R1은 9/16·9/23·9/28 세 번
#     'PC가 오후에 켜짐 → 지각 한도 초과 → 건너뜀'으로 영상을 통째로 놓쳤다(9/28 누적 34편).
#     영상은 늦게 받아도 가치가 남는다 — 4분짜리 --catchup이라 늦게 도는 비용이 거의 없다.
# ── 조기 발화 차단 — 예정 시각보다 한참 이른 실행은 '전날 놓친 실행'의 소급이다 [2026-10-12 신설] ──
#   10/6·10/12 실측: PC가 오전에 켜지자 StartWhenAvailable이 **전날 17:40 R2를 11:30·11:48에** 띄웠다
#   (late_min = -352). 런처는 지각만 보고 조기는 안 봐서 그대로 진행 → C2 prep(16시대 생성)이 있을 수 없는
#   시각에 60분을 기다린 뒤 prep 없는 경량 보고서를 쓰거나(10/6 v109 = 같은 날 대화형 v108과 중복),
#   대화형 세션과 토큰을 나눠 쓰다 둘 다 한도에 걸렸다(10/12 TOKEN_LIMIT · 대화형 보고서도 중단).
#   ⇒ 30분 넘게 이르면 건너뛴다. 정규 시각 실행은 스케줄러에 그대로 남아 있다.
#   ⚠️ last_status.json은 덮지 않는다(지각 건너뜀과 같은 이유) · 알림도 안 보낸다(정규 실행이 곧 온다).
if ($LateMin -lt -30 -and -not $Force) {
  Write-Log "조기 발화 — 예정 $Scheduled 보다 $([math]::Abs($LateMin))분 이르다(놓친 실행의 소급). 건너뜀 — 정규 시각에 다시 돈다 (강제 = -Force)"
  exit 0
}

$MaxLateMap = @{ r1=600; r2=420; r3=660; r4a=75; r4b=105; r4c=90 }
$MaxLate = $MaxLateMap[$Kind]
if ($MaxLate -and $LateMin -gt $MaxLate -and -not $Force) {
  Write-Log "지각 한도 초과 — ${LateMin}분 > ${MaxLate}분 (예정 $Scheduled). 건너뜀 (강제 = -Force)"
  # ★[2026-09-17] 건너뜀도 알린다 — 9/16 R1이 334분 지각으로 건너뛰었는데 last_status.json을 안 덮는 설계라
  #   health 검사는 9/15 판정만 보고, 폰에도 아무것도 안 갔다. 건너뛴 날은 '실패한 날'과 똑같이 영상이 빈다.
  #   직전 실제 실행의 판정은 지우지 않도록 **별도 파일**에 쓴다(check_routine_health는 일별 로그의 이 줄을 읽는다).
  try {
    $skipFile = Join-Path $LogDir "skip_status_$Kind.json"
    $skip = [ordered]@{ kind=$Kind; verdict='SKIPPED_LATE'; exit_code=0
                        kst=(Get-Kst).ToString('yyyy-MM-dd HH:mm:ss'); minutes=0; log=$LogFile
                        scheduled=$Scheduled; late_min=$LateMin }
    [IO.File]::WriteAllText($skipFile, ($skip | ConvertTo-Json -Depth 3), (New-Object System.Text.UTF8Encoding($false)))
    $nOut = & python3 (Join-Path $Scripts 'notify.py') --routine $Kind --verdict SKIPPED_LATE --status $skipFile 2>&1
    Write-Log "폰 알림: exit=$LASTEXITCODE $(($nOut | Out-String).Trim() -replace '\s+', ' ')"
  } catch { Write-Log "건너뜀 알림 실패(무시): $($_.Exception.Message)" }
  exit 0
}

# ── 체크아웃 동기화 — 레포 파일을 읽기 전에 origin/main을 따라간다 ★[2026-11-22 감사 K1] ──────────
#   舊: R2만, 그것도 체크아웃이 'main'일 때만 `git merge --ff-only`를 했다. 공유 체크아웃은 11/5부터
#   `claude/report-1105-sync`에 있었고 → **어느 루틴도 ff를 한 번도 안 했다**(17일·15커밋 뒤처짐).
#   그동안 R1은 낡은 docs/routines.md·hunter 캐시 위에서 돌았고, R2 배달부·카톡(notify)은 로컬 tasks.json을 읽어
#   11/20 v141(origin)이 있는데 '보고서 미완'을 보낼 수 있었다(D5).
#   ⇒ **모든 루틴**이 프롬프트 추출(= 레포 파일 읽기) 전에 `git_sync.py --ff-only --json`을 부른다:
#     지금 체크아웃된 브랜치를 옮기고, 다른 세션이 고치던 dirty 파일은 3-way 병합이 깨끗할 때만 반영·충돌이면 보존한다.
#   ⚠️ 실패해도 루틴은 멈추지 않는다(로그에만 남긴다) — 아래 R2의 origin/main 확인은 로컬 ff와 무관하게 산다.
$SyncState = ''
function Invoke-GitSync([string]$Why, [switch]$NoFetch) {
  $prevE = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    # ★[2026-11-24 K1 배치1 요청] fetch·잠금 대기를 30초로 묶는다 — 기본값(fetch 120초·잠금 대기)이면 다른 세션의
    #   publish가 잠금을 쥔 동안 루틴 시작이 수 분 멈출 수 있다. 막히면 그냥 넘어간다(루틴은 계속 · 아래 origin 확인은 산다).
    $gArgs = @((Join-Path $Scripts 'git_sync.py'), '--ff-only', '--json', '--fetch-timeout', '30', '--lock-wait', '30')
    if ($NoFetch) { $gArgs += '--no-fetch' }
    $gOut = & python3 @gArgs 2>&1
    $gCode = $LASTEXITCODE
    $ErrorActionPreference = $prevE
    $gLines = @($gOut | ForEach-Object { "$_" })
    $js = @($gLines | Where-Object { $_.TrimStart().StartsWith('{') } | Select-Object -Last 1)
    $state = "exit $gCode"
    if ($js.Count -gt 0) {
      try {
        $o = $js[0] | ConvertFrom-Json
        $state = "$($o.local)"
        if ($o.kept_dirty -and @($o.kept_dirty).Count -gt 0) { $state += " · 보존 $(@($o.kept_dirty).Count)건" }
        if ($o.fetch) { $state += " · $($o.fetch)" }
      } catch { }
    }
    # 두 번째 호출(R2 prep 확인 후)이 첫 결과를 지우지 않게 잇는다 — 상태파일 sync = '시작 결과 → prep 후 결과'.
    $script:SyncState = if ($script:SyncState) { "$($script:SyncState) → $state" } else { $state }
    Write-Log "체크아웃 동기화($Why · git_sync --ff-only): exit=$gCode · $state · $((($gLines -join ' ').Trim()) -replace '\s+', ' ')"
  } catch {
    $ErrorActionPreference = $prevE
    $script:SyncState = 'error'
    Write-Log "체크아웃 동기화 실패(무시 — 루틴은 계속): $($_.Exception.Message)"
  }
}
if ($DryRun) { Write-Log "DryRun — 체크아웃 동기화(git_sync --ff-only) 생략" }
else { Invoke-GitSync -Why '루틴 시작' }

# ── 프롬프트 = docs/routines.md 정본에서 직접 ───────────────────────────
# ⚠️ 파일 경유로 읽는다. 네이티브 stdout을 PowerShell 5.1이 콘솔 코드페이지(cp949)로
# 디코딩해 **한글 프롬프트가 통째로 깨진 채 모델에 전달**된다(첫 구현에서 실측).
$PromptFile = Join-Path $env:TEMP "routine_$Kind.prompt.txt"
& python3 (Join-Path $Scripts 'routine_prompts.py') --kind $Kind --out $PromptFile | Out-Null
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $PromptFile)) {
  Write-Log "프롬프트 추출 실패 — docs/routines.md 구조 확인 (routine_prompts.py --check)"
  exit 2
}
$prompt = (Get-Content -Path $PromptFile -Raw -Encoding UTF8).TrimStart([char]0xFEFF)
if ([string]::IsNullOrWhiteSpace($prompt)) { Write-Log "프롬프트가 비었다"; exit 2 }
Write-Log "프롬프트 $($prompt.Length)자 추출 (정본 = docs/routines.md)"

# ── R2 전용: C2 준비본 대기 [2026-09-17 신설 — 정훈 "16시 루틴 끝나면 자동으로 보고서 작성 후 할 일 카톡"] ──
#   클라우드 C2(16:00)가 docs/prep/prep_{날짜}.md를 origin/main에 올리는 시각 = 실측 16:28~16:37(9/10~9/16 커밋).
#   prep 없이 돌면 데스크를 직접 띄워야 하는데, 그게 9/1~9/10 무인 R2 자력 완주 0/8의 주범이었다(데스크 1개 ≈ 13만 토큰).
#   ⇒ 최대 $PrepWaitMin분 기다린다. 끝내 없으면 '없음'을 머리말로 알리고 경량 수집으로 쓰게 한다(멈추지 않는다).
#   ⚠️ 로컬 main은 **fast-forward만** 시도한다 — 다른 세션의 미완 파일과 겹치면 git이 거부하고 아무것도 안 바뀐다.
#      그땐 prep 본문만 data/tmp/에 사본으로 꺼낸다(스크래치 = 미커밋 판정 제외).
$PrepNote = ''
$PrepState = ''
if ($Kind -eq 'r2') {
  $prevEAPp = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  # 오늘 보고서가 이미 있으면(대화형으로 먼저 썼으면) 다시 쓰지 않는다 — 할 일 카톡만 보낸다.
  # ★[2026-09-21] origin/main도 본다 — 舊엔 로컬 워킹트리만 봐서 **클라우드가 낸 보고서를 못 봤다.**
  #   9/21부터 보고서 본체는 클라우드 C3(17:00)가 내고 로컬 R2(17:40)는 배달부다. 로컬만 보면
  #   배달부가 같은 날 보고서를 **한 편 더** 쓴다(번호 중복 + 토스 미대조본이 대화형 보강본을 덮을 위험).
  #   ⇒ fetch → ff → 로컬·origin 양쪽 확인. ff가 막혀도(미완 파일과 겹침) origin 쪽 확인은 살아 있다.
  #   ★[2026-11-22 감사 K1] 舊 'branch가 main일 때만 merge --ff-only'는 지웠다 — 체크아웃이 11/5부터 다른 브랜치라
  #   한 번도 안 돌았다. 로컬 따라가기는 위 §체크아웃 동기화(git_sync, 브랜치 무관)가 맡고, 여기선 origin만 새로 받는다.
  & git -C $Repo fetch origin main --quiet 2>$null | Out-Null
  $todayRep = @(Get-ChildItem (Join-Path $Repo 'docs\reports') -Filter "report_v*_$stamp.md" -ErrorAction SilentlyContinue)
  $originRep = @(& git -C $Repo ls-tree --name-only origin/main docs/reports/ 2>$null |
                 Where-Object { $_ -match ('report_v\d+_' + $stamp + '\.md$') })
  # ★[2026-10-16] 파일명 날짜 = 오늘이어도 **KRX 마감(15:30 KST) 전에 만든 보고서는 오늘 장을 못 담는다.**
  #   10/15 00:08에 쓴 v115(내용 = 10/14 장 + 美 10/14 밤)를 '오늘 보고서'로 읽어 무인 작성을 건너뛰었고,
  #   그날이 코스피 -7.57%·고점대비 -39.1% 사이클 신저점이었다 — 그 날짜의 보고서가 끝내 안 나왔다.
  #   ⇒ 처음 커밋된 시각(origin → 로컬 순, 미커밋이면 파일 생성 시각)이 오늘 15:30 이후인 것만 센다.
  $krxCloseKst = $kst.Date.AddHours(15).AddMinutes(30)
  function Get-RepBornKst([string]$rel) {
    foreach ($ref in @('origin/main', 'HEAD')) {
      $iso = (& git -C $Repo log $ref --diff-filter=A --format=%cI -1 -- $rel 2>$null | Out-String).Trim()
      if ($iso) { return [DateTimeOffset]::Parse($iso).ToUniversalTime().DateTime.AddHours(9) }
    }
    $p = Join-Path $Repo $rel
    if (Test-Path $p) { return (Get-Item $p).CreationTimeUtc.AddHours(9) }
    return $null
  }
  $preClose = @()
  $todayRep = @($todayRep | Where-Object {
      $b = Get-RepBornKst "docs/reports/$($_.Name)"
      if ($b -and $b -lt $krxCloseKst) { $script:preClose += "$($_.Name)@$($b.ToString('HH:mm'))"; $false } else { $true } })
  $originRep = @($originRep | Where-Object {
      $b = Get-RepBornKst $_
      if ($b -and $b -lt $krxCloseKst) { $script:preClose += "$(Split-Path $_ -Leaf)@$($b.ToString('HH:mm'))(origin)"; $false } else { $true } })
  if ($preClose.Count -gt 0) {
    Write-Log "오늘 날짜 보고서가 있지만 KRX 마감 전 작성 = 오늘 장 미포함 → 무인 작성 진행: $(($preClose | Select-Object -Unique) -join ', ')"
  }
  if (($todayRep.Count -gt 0 -or $originRep.Count -gt 0) -and -not $DryRun) {
    $repName = if ($todayRep.Count -gt 0) { $todayRep[-1].Name } else { "$($originRep[-1]) (origin/main)" }
    Write-Log "오늘 보고서 이미 있음($repName) — 무인 작성 생략, 할 일 알림만"
    $exStatus = [ordered]@{ kind=$Kind; verdict='REPORT_EXISTS'; exit_code=0
                            kst=(Get-Kst).ToString('yyyy-MM-dd HH:mm:ss'); minutes=0; log=$LogFile
                            scheduled=$Scheduled; late_min=$LateMin; sync=$SyncState; report=$repName }
    [IO.File]::WriteAllText($StatusFile, ($exStatus | ConvertTo-Json -Depth 3), (New-Object System.Text.UTF8Encoding($false)))
    $nOut = & python3 (Join-Path $Scripts 'notify.py') --routine $Kind --verdict REPORT_EXISTS --status $StatusFile 2>&1
    Write-Log "폰 알림: exit=$LASTEXITCODE $(($nOut | Out-String).Trim() -replace '\s+', ' ')"
    exit 0
  }
  $prepRel = "docs/prep/prep_$stamp.md"
  $waitStart = Get-Date
  $found = $false
  while ($true) {
    & git -C $Repo fetch origin main --quiet 2>$null | Out-Null
    & git -C $Repo cat-file -e "origin/main:$prepRel" 2>$null
    if ($LASTEXITCODE -eq 0) { $found = $true; break }
    if ($DryRun -or ((Get-Date) - $waitStart).TotalMinutes -ge $PrepWaitMin) { break }
    Start-Sleep -Seconds 120
  }
  $waited = [int]((Get-Date) - $waitStart).TotalMinutes
  if ($found) {
    $PrepState = "$((Get-Kst).ToString('HH:mm')) 확인(대기 ${waited}분)"
    # ★[2026-11-22 감사 K1] prep은 대기 중(최대 60분)에 올라온다 — 시작 때 동기화로는 못 받는다. 브랜치와 무관하게
    #   git_sync로 한 번 더 따라간다(방금 fetch했으므로 --no-fetch). 막히면(갈라짐·충돌) 아래 data/tmp 사본으로 진행.
    if (-not $DryRun) { Invoke-GitSync -Why 'C2 prep 확인 후' -NoFetch }
    $PrepPath = $prepRel
    if (-not (Test-Path (Join-Path $Repo ($prepRel -replace '/', '\')))) {
      $PrepPath = "data/tmp/prep_$stamp.md"
      # ⚠️ cmd 리다이렉트 = 바이트 그대로. PowerShell 파이프는 cp949로 디코딩해 한글이 깨진다(프롬프트 추출과 같은 함정).
      if (-not $DryRun) {
        & cmd /c "git -C `"$Repo`" show origin/main:$prepRel > `"$(Join-Path $Repo ($PrepPath -replace '/', '\'))`""
      }
    }
    Write-Log "C2 prep 확인 — $PrepPath (대기 ${waited}분)"
    $PrepNote = "- 오늘 재료 = ``$PrepPath`` (클라우드 C2 준비본). 이것이 데스크 결과다 — 데스크 서브에이전트를 스폰하지 말 것. 이 파일은 읽기만 하고 커밋하지 말 것.`n"
  } else {
    $PrepState = "missing(대기 ${waited}분)"
    Write-Log "C2 prep 없음 — ${waited}분 대기 후에도 origin/main에 $prepRel 없음. 경량 수집 모드로 진행"
    $PrepNote = "- 오늘 C2 prep 없음(${waited}분 기다렸으나 origin/main에 없다). 데스크를 스폰하지 말고 아래 문서 1번의 경량 수집으로 쓴다.`n"
  }
  $ErrorActionPreference = $prevEAPp
}

# ── 무인 실행 머리말 [2026-09-17 신설] — 문서가 아니라 런처가 매번 말한다 ────────
#   세 가지 실패가 문서 프롬프트를 지나갔다(세션 기록 실측):
#   ① 9/10·9/11 R1: 프롬프트를 정상 수신하고도 **도구 0회**로 "대기 중입니다"/"무엇을 도와드릴까요?"만 답했다.
#      성공한 날과 전달 경로·순서가 똑같았다 — 모델이 절차 문서를 '지시'가 아니라 '맥락'으로 읽은 것.
#   ② 9/14·9/15·9/17 R1: 일을 research-feed 에이전트에 **백그라운드로** 넘기고 자기 턴을 끝냈다
#      (Agent 기본값 = 백그라운드). print 모드가 600초 뒤 강제 종료 → 9/14·9/15 반영 0건.
#   ③ 무인 세션의 `git push`는 허용목록 `Bash(git push origin HEAD:*)`가 `HEAD:main`과 매칭되지 않아
#      **7/7회 승인 대기로 막혔다**. 9/9 R1은 그걸 뚫으려다 detached HEAD + 곁가지 브랜치를 만들었다.
#   ⇒ 푸시는 아래 §푸시에서 런처가 직접 한다(routine_push.py). 모델에겐 커밋까지만 시킨다.
$Preamble = @"
[무인 루틴 $Kind — 지금 실행할 작업 지시다. 사람이 보고 있지 않다]
아래는 참고 문서가 아니라 지금 수행할 절차다. 인사·대기·"무엇을 도와드릴까요"로 끝내지 말고 첫 응답을 도구 호출로 시작하라.
- 서브에이전트(Agent)는 반드시 run_in_background: false로 부르고, 결과를 받은 뒤 이 세션에서 마무리(기록·커밋)까지 한다. 백그라운드로 넘기고 턴을 끝내면 작업이 버려진다.
- Bash도 같다 — run_in_background를 쓰지 말고, 오래 걸리는 명령(자막 수집 등)은 timeout 600000으로 포그라운드 실행한다. ScheduleWakeup·Monitor·"완료 알림을 기다린다"로 턴을 끝내지 말 것 — 이 세션엔 다음 턴이 없다(10/19 R1: 수집을 백그라운드로 걸고 1분 만에 끝나 자막 28편이 분석·커밋 0건).
- git은 add·commit까지만 한다. push·rebase·checkout·switch·branch·symbolic-ref는 이 세션에 권한이 없다 — 시도하지 말 것. 푸시는 런처가 종료 후 수행한다(아래 문서의 push 지시는 이 규칙으로 대체된다).
- git add는 이번 작업에서 만들거나 고친 파일만 경로로 지정한다(-A·. 금지 — 다른 세션의 미완 작업이 섞인다).
$PrepNote---

"@
$prompt = $Preamble + $prompt

if ($DryRun) {
  Write-Log "DryRun — claude 호출 생략. 프롬프트 첫 200자:"
  Write-Log ($prompt.Substring(0, [Math]::Min(200, $prompt.Length)))
  exit 0
}

# ── 실행 ────────────────────────────────────────────────────────────────
# ⚠️ claude 실행 파일이 없으면 여기서 끝낸다. 없는 채로 아래로 내려가면
# CommandNotFoundException이 나고 $LASTEXITCODE는 **직전 python3 호출의 0이 그대로 남아**
# verdict=OK로 기록된다 — 아무것도 안 하고 성공했다고 보고하는 최악의 실패 모드다.
# (9/1 실측: npm 전역 설치가 사용자 셸에 안 보이는 상태가 실제로 있었다.)
$claudeCmd = (Get-Command claude -ErrorAction SilentlyContinue)
if (-not $claudeCmd) {
  # ★[2026-11-22 감사] 舊 문자열의 '\npm'이 어느 편집에서 실제 개행으로 바뀌어 'PATH: %APPDATA%⏎pm'으로 찍혔다 — 복원.
  Write-Log "claude 실행 파일을 찾을 수 없다 (PATH: %APPDATA%\npm 확인 · npm install -g @anthropic-ai/claude-code)"
  $status = [ordered]@{ kind=$Kind; verdict='CLAUDE_NOT_FOUND'; exit_code=127
                        kst=(Get-Kst).ToString('yyyy-MM-dd HH:mm:ss'); minutes=0
                        log=$LogFile; toss_scrubbed=$scrubbed }
  [IO.File]::WriteAllText($StatusFile, ($status | ConvertTo-Json -Depth 3),
                          (New-Object System.Text.UTF8Encoding($false)))
  exit 127
}
Write-Log "claude = $($claudeCmd.Source) · model=$Model"

# ⚠️ PowerShell 5.1은 네이티브 exe의 stderr를 ErrorRecord로 감싸고, $ErrorActionPreference='Stop'
# 이면 **거기서 스크립트를 끝낸다.** 첫 구현이 실제로 그렇게 죽어 상태파일도 못 남겼다 —
# 실패를 보이게 하려고 만든 런처가 실패를 숨긴 꼴(8/22 "가드 없는 폴백은 침묵보다 나쁘다").
# ⇒ 자식 호출 구간에서만 Continue로 낮춘다.
$prevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$headBefore = (& git -C $Repo rev-parse HEAD 2>$null | Out-String).Trim()
# ★[2026-09-17] 실행 전 워킹트리를 찍어둔다 — 대화형 세션의 미완 작업이 루틴의 '미커밋'으로 잡히지 않게.
#   9/14 R1의 '미커밋' 목록(financials·disclosures 등)은 R1이 아니라 그 전 대화형 세션의 것이었다.
$dirtyBefore = @(& git -C $Repo status --porcelain 2>$null | Where-Object { $_ -ne '' })
$sw = [Diagnostics.Stopwatch]::StartNew()
$runStartUtc = (Get-Date).ToUniversalTime().AddMinutes(-1)   # transcript 탐색 하한(§모델 확인)
# ⚠️ `--model $Model`을 지우지 말 것 — CLI 2.1.280+는 Pro 기본 모델이 Opus 5.5다(AX-F-12 · 위 §모델 배분).
# ⚠️ `--permission-prompts none`(2.1.259+)·`--bare` 기본화는 docs/routines.md 「CLI 업그레이드 점검표」를 따른다 —
#    설치본(2.1.251)에 없는 플래그를 넣으면 unknown-option으로 루틴 전체가 죽는다.
$out = $prompt | & claude -p --permission-mode $PermissionMode --model $Model --output-format text 2>&1
$code = $LASTEXITCODE
$attempts = 1

# ★[2026-09-17] 무작업 즉시 종료 → 1회 재시도. 9/10·9/11 R1은 도구 0회로 21초·9초 만에 끝났다.
#   그대로 두면 그날 영상은 다음날까지 빈다. 3분 안에 끝났고 HEAD·워킹트리가 그대로면 같은 날 한 번 더 민다.
if (($Kind -in 'r1','r2') -and $code -eq 0 -and $sw.Elapsed.TotalMinutes -lt 3) {
  $headMid = (& git -C $Repo rev-parse HEAD 2>$null | Out-String).Trim()
  $dirtyMid = @(& git -C $Repo status --porcelain 2>$null | Where-Object { $_ -ne '' })
  if ($headMid -eq $headBefore -and -not (Compare-Object $dirtyBefore $dirtyMid)) {
    $first = (($out | Out-String).Trim() -replace '\s+', ' ')
    Write-Log "무작업 종료 의심($([int]$sw.Elapsed.TotalSeconds)초·HEAD·워킹트리 불변) — 1회 재시도. 첫 응답: $($first.Substring(0, [Math]::Min(120, $first.Length)))"
    $retry = "[재시도] 직전 실행이 도구를 한 번도 호출하지 않고 끝났다. 이건 대화가 아니라 무인 작업이다 — 지금 첫 행동으로 도구를 호출해 아래 절차를 시작하라.`n`n" + $prompt
    $out2 = $retry | & claude -p --permission-mode $PermissionMode --model $Model --output-format text 2>&1
    $code = $LASTEXITCODE
    $out = @($out) + @('--- 재시도 ---') + @($out2)
    $attempts = 2
  }
}
$sw.Stop()
$ErrorActionPreference = $prevEAP

$outText = ($out | Out-String)
Add-Content -Path $LogFile -Value $outText -Encoding utf8

# ── 판정 — "돌았다"가 아니라 "쓸 것을 냈나"로 본다(8/22 교훈) ───────────
# ★[2026-11-22 감사 C6/D3] 문자열 사인(BILLING·로그인·한도·백그라운드·권한)은 맨 위 Get-RoutineVerdict 한 벌로만 판정한다.
#   舊엔 여기 인라인 정규식이 따로 있어 함수(-SelfTest 대상)를 고쳐도 실제 판정이 안 바뀌었다(11/22 중단본 상태).

# ── 모델 확인 ★[2026-11-22 감사 AX-F-03] — 별칭이 아니라 실제로 돈 모델 ID ──────────
$ModelIds = @()
try { $ModelIds = @(Find-RoutineModels -SinceUtc $runStartUtc -KindTag "[무인 루틴 $Kind") } catch { }
$ModelMismatch = Test-ModelMismatch $Model $ModelIds
Write-Log ("모델: 별칭 {0} → 해석 {1}{2}" -f $Model, $(if ($ModelIds.Count) { $ModelIds -join ',' } else { '확인 불가(transcript 없음·0분 실패)' }),
           $(if ($ModelMismatch) { " ⚠️ 별칭과 다른 모델로 돌았다 — --model 플래그·CLI 버전 확인" } else { '' }))

# ★[9/1 신설] 산출물 검사 — 문자열 매칭이 아니라 **워킹트리**로 판정한다.
#   왜: 9/1 R1이 영상 6편을 분석해놓고 git add/commit/push가 allow에 없어 커밋을 못 했는데
#   verdict=OK로 기록됐다. 위 $permBlock 정규식이 못 잡은 이유 = 모델이 그 사실을
#   **한국어 산문**("승인 대기로 실패")으로 설명해서다. 영어 패턴을 더 늘리는 건 같은 실패의 반복이다
#   ⇒ 말이 아니라 결과를 본다. 루틴의 결과물은 '커밋된 변경'이지 '설명'이 아니다.
#   (8/23 "초록불은 위반이 없다는 뜻이 아니라 탐지기가 그 형태를 안 본다는 뜻일 수 있다")
#   ⚠️ data/logs/ 는 .gitignore에 있으므로 루틴 자신의 로그는 여기 안 잡힌다(오탐 없음).
$dirty = @()
try {
  $prevEAP2 = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $dirty = @(& git -C $Repo status --porcelain 2>$null | Where-Object { $_ -ne '' })
  $ErrorActionPreference = $prevEAP2
} catch { Write-Log "git status 확인 실패(무시): $($_.Exception.Message)" }
# 루틴 전부터 있던 변경은 빼고 센다. ⚠️ 이미 수정돼 있던 파일을 루틴이 더 고치면 같은 줄이라 못 가른다(과소 계상 쪽).
$newDirty = @($dirty | Where-Object { $dirtyBefore -notcontains $_ })
$preDirty = $dirty.Count - $newDirty.Count
# data/tmp/ = 스크래치(R1 다이제스트가 여기 쓰인다). 이걸 세면 **정상 실행이 매번 UNCOMMITTED**가 된다 — 9/15 목록의 절반이 이것.
$scratch = @($newDirty | Where-Object { $_ -match '^.. "?data/tmp/' })
$newDirty = @($newDirty | Where-Object { $_ -notmatch '^.. "?data/tmp/' })
if ($scratch.Count -gt 0) { Write-Log "스크래치 data/tmp/ 변경 $($scratch.Count)건은 미커밋에서 제외" }
# ★[2026-10-20] R1 범위 밖 변경 = 같은 트리를 쓰는 다른 세션의 작업이다. 10/20 R1은 52편을 커밋·푸시했는데
#   실행 중 대화형 세션이 고친 vol_gauge.py가 '미커밋'으로 잡혀 UNCOMMITTED로 찍혔다(실패 4일 중 1일이 이 오판).
#   R1이 쓰는 경로는 data/·docs/research/·app/뿐이다 — 그 밖(.claude/ 코드·docs/reports 등)은 세지 않고 기록만 한다.
if ($Kind -eq 'r1') {
  $r1Scope = '^.. "?(data/|docs/research/|app/)'
  $foreign = @($newDirty | Where-Object { $_ -notmatch $r1Scope })
  if ($foreign.Count -gt 0) {
    Write-Log "R1 범위 밖 변경 $($foreign.Count)건은 미커밋에서 제외(실행 중 다른 세션의 작업): $(($foreign | ForEach-Object { $_.Substring(3) }) -join ', ')"
  }
  $newDirty = @($newDirty | Where-Object { $_ -match $r1Scope })
}
$uncommitted = $newDirty.Count
if ($uncommitted -gt 0) {
  # ⚠️ "${uncommitted}건" — 중괄호 필수. "$uncommitted건"은 PowerShell이 '건'까지 변수명으로 읽어
  #    빈 문자열이 된다(9/14·9/15 로그의 "미커밋  —"이 그 흔적).
  Write-Log "미커밋 ${uncommitted}건 — 연속성 규약 미이행(다음 세션이 이 작업을 못 본다):"
  foreach ($d in ($newDirty | Select-Object -First 12)) { Write-Log "    $d" }
}
if ($preDirty -gt 0) { Write-Log "실행 전부터 있던 변경 ${preDirty}건은 제외(다른 세션의 작업)" }

# ★[2026-09-10 신설] 무산출 검사 — '깨끗한 워킹트리'는 '다 커밋했다'와 '아무것도 안 했다'를 못 가른다.
#   9/10 실측: R1(sonnet)이 프롬프트를 정상 수신하고도 **도구 호출 0회**로 "대기 중입니다"만
#   답하고 21초 만에 끝났다. 워킹트리가 깨끗하니 위 검사는 통과 → verdict=OK → 카톡 ✅,
#   catchup은 로그가 있으니 '이미 돌았다'로 넘겼다. 성공 알림이 실패를 덮은 것이다(8/22 계열).
#   ⇒ 매번 산출물을 커밋해야 하는 루틴(R1 = 오늘자 블록 · R2 = 보고서)은 **HEAD가 움직였는지**로 본다.
#   ⚠️ R3·R4는 제외 — R4는 보고서가 이미 있으면 아무것도 안 하고 끝나는 게 정상이다.
$headAfter = ''
try { $headAfter = (& git -C $Repo rev-parse HEAD 2>$null | Out-String).Trim() } catch { }
$noOutput = ($Kind -in 'r1','r2') -and $headBefore -and ($headBefore -eq $headAfter) -and ($uncommitted -eq 0)
if ($noOutput) { Write-Log "무산출 — HEAD 불변($($headBefore.Substring(0,7)))·워킹트리 깨끗 = 이 루틴은 아무것도 남기지 않았다" }

# ── §푸시 [2026-09-17 신설] — 모델이 아니라 런처가 올린다 ─────────────────
#   무인 세션의 push는 권한 게이트에 7/7 막혔다(머리말 ③). 여기는 게이트 밖이다.
#   origin이 앞서 있거나 워킹트리가 다른 세션 작업으로 더러워도 임시 worktree에서 쌓아 올린다 — 사용자 트리는 안 건드린다.
#   ⚠️ '커밋했다'와 'main에 있다'는 다르다. 9/9 R1은 로컬 곁가지에만 커밋하고 verdict=OK였다 → 다음 세션·클라우드 C2가 못 봤다.
$pushed = 'NOTHING'
if ($headBefore -and $headAfter -and $headBefore -ne $headAfter) {
  try {
    $prevEAP3 = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $pOut = & python3 (Join-Path $Scripts 'routine_push.py') --since $headBefore 2>&1
    $ErrorActionPreference = $prevEAP3
    $pText = ($pOut | Out-String)
    if ($pText -match 'PUSH_RESULT=(\w+)') { $pushed = $Matches[1] } else { $pushed = 'FAILED' }
    Write-Log "푸시(런처): $pushed — $(($pText.Trim()) -replace '\s+', ' ')"
  } catch { $pushed = 'FAILED'; Write-Log "푸시 호출 실패: $($_.Exception.Message)" }
}
$unpushed = $pushed -notin 'NOTHING','OK','OK_REBASED'

# ★[2026-11-22 감사 C6/D3] 판정 = Get-RoutineVerdict 한 벌(-SelfTest가 검증하는 그 함수). BILLING이 최우선이고 cause가 같이 나온다.
$vr = Get-RoutineVerdict -OutText $outText -Code $code -Uncommitted $uncommitted -Unpushed $unpushed -NoOutput $noOutput
$verdict = $vr.verdict
$cause = $vr.cause

Write-Log "=== 종료 verdict=$verdict exit=$code 소요=$([int]$sw.Elapsed.TotalMinutes)분 시도=$attempts 푸시=$pushed ==="
if ($cause) { Write-Log "원인: $cause" }

$status = [ordered]@{
  kind = $Kind; verdict = $verdict; exit_code = $code
  kst = (Get-Kst).ToString('yyyy-MM-dd HH:mm:ss')
  minutes = [int]$sw.Elapsed.TotalMinutes
  log = $LogFile
  toss_scrubbed = $scrubbed
  uncommitted = $uncommitted
  pre_dirty = $preDirty
  pushed = $pushed
  attempts = $attempts
  scheduled = $Scheduled
  late_min = $LateMin
  prep = $PrepState
  cause = $cause                     # ★[2026-11-22 C6/D3] 사람이 할 일 한 줄(BILLING = 결제 확인 · 한도 = 리셋 시각 · FAILED = 로그 끝)
  sync = $SyncState                  # ★[2026-11-22 K1] 시작 시 git_sync --ff-only 결과(ff·already·skipped(...))
  model = $Model                     # 별칭
  model_ids = @($ModelIds)           # ★[2026-11-22 AX-F-03] transcript에서 읽은 실제 모델 ID
  model_mismatch = [bool]$ModelMismatch
}
# BOM 없는 UTF-8 — Out-File -Encoding utf8은 5.1에서 BOM을 붙여 python json.load가 깨진다.
[IO.File]::WriteAllText($StatusFile, ($status | ConvertTo-Json -Depth 3),
                        (New-Object System.Text.UTF8Encoding($false)))

# ── 알림 ①폰(텔레그램) — 웹 Routines push의 실제 대체재 [9/1 신설] ──────
#   토스트는 PC 앞에 있을 때만 보인다. 舊 정훈 폰창(평일 17:30~20:50 · 9/3 폐기 → 평일 상시)이 열리기 전에
#   R2의 오더북이 폰에 닿아야 국내 시간외단일가(~18:00)를 쓸 수 있다.
#   ⚠️ 미설정이면 notify.py가 exit 3으로 **미발송을 분명히 말한다** — 성공한 척하지 않는다.
try {
  $nOut = & python3 (Join-Path $Scripts 'notify.py') --routine $Kind --verdict $verdict --status $StatusFile 2>&1
  $nCode = $LASTEXITCODE
  Write-Log "폰 알림: exit=$nCode $(($nOut | Out-String).Trim() -replace '\s+', ' ')"
} catch { Write-Log "폰 알림 호출 실패(무시): $($_.Exception.Message)" }

# ── 알림 ②윈도우 토스트 — PC 앞에 있을 때의 즉시 경보 ────────────────────
if ($verdict -ne 'OK') {
  try {
    Add-Type -AssemblyName System.Windows.Forms
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = [System.Drawing.SystemIcons]::Warning
    $n.Visible = $true
    $n.ShowBalloonTip(10000, "루틴 $Kind 실패", "verdict=$verdict — $LogFile", 'Warning')
    Start-Sleep -Seconds 2
    $n.Dispose()
  } catch { Write-Log "알림 실패(무시): $($_.Exception.Message)" }
}

exit $code
