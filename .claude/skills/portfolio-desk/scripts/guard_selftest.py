#!/usr/bin/env python3
"""guard_selftest.py — **가드가 실제로 위반을 잡는지** 검증하는 메타 가드 (stdlib only)

■ 왜 필요한가 [8/24 정훈 지시 *"가드가 실제로 도는지 확인하는 절차도 만들어줘"*]

   같은 실패가 **세 번** 반복됐다. 전부 "가드는 초록불인데 실제로는 아무것도 안 잡던" 형태다:
     · 8/23 `check_repealed_rules` — **7주간 초록불**이었는데 손으로 찾아보니 폐기된 7,500 안전핀이
       세 군데에 현행처럼 살아 있었다. 원인은 룰이 아니라 탐지기의 사각(정규식 창 20자·스캔 목록 1개).
     · 8/24 `lookahead_guard` — 첫 실행의 위반 1건이 대상 코드가 아니라 **가드 자신의 픽스처 버그**였다.
     · 8/24 `split_guard` — `validate`를 오프라인으로 걸어 `high`가 **구조적으로 뜰 수 없는** 상태였다.

   ⇒ **초록불은 "위반이 없다"가 아니라 "탐지기가 그 형태를 안 본다"는 뜻일 수 있다.**
     그동안 우리는 이걸 매번 **손으로**(git stash로 위반을 되돌려 넣어) 확인했고, 그 확인은
     주석에만 남아 **재실행이 불가능**했다. 이 파일이 그 절차를 기계로 고정한다.

■ 방법 — 위반을 심고 잡히는지 본다 (mutation testing의 축소판)

   ① **서브프로세스형** — 자체 음성 테스트를 가진 가드는 그것을 실행한다.
   ② **주입형** — 임시 ROOT에 **위반 파일**을 만들고 `validate_report`의 check를 돌려
      기대한 FAIL/WARN이 나오는지 본다. 그리고 **정상 파일**로도 돌려 **오탐이 없는지** 본다.
      두 방향을 모두 봐야 한다 — 무조건 잡는 가드는 무조건 통과하는 가드만큼 쓸모없다.
      판정은 `expect_pattern` 정규식으로 한다(파일 부재 등 부수 실패에 흔들리지 않게).
   ③ **커버리지** — 음성 테스트가 **없는** 가드를 목록으로 드러낸다. 이게 결핍 목록이다.

■ ⚠️ 한계 (과장하지 않기)
   · 여기 통과 = "이 가드가 **이 형태의** 위반을 잡는다"일 뿐. 다른 형태의 사각은 여전히 있을 수 있다.
     8/23 사고가 정확히 그것이었다 — 한글 문구는 잡았지만 영문 서술은 못 잡았다.
   · 그래서 **새 사고가 나면 그 사례를 여기에 픽스처로 추가**하는 것이 이 파일의 사용법이다.
   · 커버리지 숫자를 성취로 읽지 말 것. 미등록 가드가 훨씬 많다.

사용:
  python3 guard_selftest.py            # 전체 (exit 1 = 가드가 무력)
  python3 guard_selftest.py --coverage # 커버리지 표만
  python3 guard_selftest.py --json
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


# ── ① 서브프로세스형 (자체 음성 테스트를 가진 가드) ─────────────────────
SUBPROCESS_TESTS = [
    ("lookahead_guard.py", ["--negative"], "룩어헤드 접두사 불변성 — 심어둔 미래참조 3종 적발"),
    ("exit_rules.py", ["--selftest"],
     "룰8 정리 기준(d282 11/19) — 2/3 판정·금융연결 1/1·경계 -10.0/-9.9·결측 미충족·-20% 재점검·ETF 제외"),
    ("split_guard.py", ["--selftest"],
     "분할 스케일 혼재 — 10배 왜곡 적발 + 오프라인 경로 · 기준기(1년 전)는 위치가 아니라 날짜(10/14)"),
    ("edgar_facts.py", ["--selftest"],
     "회계 4분기 역산 — 8-K 표 대조(MU FQ4-26·FQ4-25) · 누적 차분 · 분기 하나 빠진 해는 역산 금지 · "
     "EPS·주식수 근사 불일치 = 결측 · 직접 신고 우선(10/14)"),
    ("financials.py", ["--selftest"],
     "분기 연속성 — 4분기를 건너뛴 가짜 하락·놓친 하락(d243) · margin_trend_gap · 마진방향 축 · "
     "플래그 코드 ↔ 엑셀 라벨 ↔ 목표가 가산표(10/14)"),
    ("multiple_backtest.py", ["--selftest"],
     "TTM EPS — 4분기 역산(연도 말 TTM = 신고 연간 EPS) · 연속 4개 분기만 합산(舊 위치 합 43.02 재현) · "
     "분할 보정 · 캐시 버전·수명(10/14)"),
    ("score_calls.py", ["--selftest"],
     "목표가·매수존 표기 파서 — $lo~$hi·N원~N원 범위(9/9 이후 284행이 하단 하나로 읽혔다) · 퍼센트 범위·식별자·"
     "수량·현금 금액은 가격이 아니다 · 자릿수 방어(10/14)"),
    ("wiring_audit.py", ["--selftest"], "기능 단위 배선 — 걷어낸 기능 적발 + 동명 플래그 오인 방지"),
    ("toss_snapshot.py", ["--selftest"], "토스 주문 차단 — 매매 가능 자격증명의 조회 전용 불변식(우회 4종 포함)"),
    ("order_check.py", ["--selftest"],
     "국내 가격제한폭 기준가 — 마감 후 오늘 종가·장중 전일 종가·휴장·폴백 기준일 표기(9/22) · "
     "역방향 전 계획 오더(d244) — '접수완료'는 살아 있다·상태가 등록을 주장하는데 토스에 없음·ⓑ등록선 돌파 미등록 적발(10/21)"),
    ("tranche_rules.py", ["--selftest"],
     "미국 트랙 '월 1회차'(d251) — 직전 회차 체결 세션 +1개월 전엔 대기·한 번에 한 회차·늦은 체결은 다음 회차를 민다 · "
     "추격 상한(d254) = min(존 상단, 전일 정규장 종가×1.03) — 걸 가격 아님 · 잔액 = 체결가+수수료 · "
     "현대차 d211(d253) — 5.4306% 무반올림 비교·밴드 하단 호가 올림·내리지 않는다(10/21)"),
    ("target_reset.py", ["--selftest"],
     "밴드 저장 동결(d253 E — freeze_band_save 오더 종목은 저장 안 함) · band_floor 지정가는 밴드가 오를 때만 올린다(10/21)"),
    ("history_backfill.py", ["--selftest"],
     "일봉 캐시 결측 봉 — 장중값 고착 교정·애프터마켓 가격 배제·매니페스트 부분 갱신 · 토스 1분봉 종가 단일가 서명·"
     "수정주가 배제·감사 수정값 고정(10/13) · 정규장 끝+40분 유예(KRX 15:00↔15:30)·프리마켓 봉 배제·"
     "Yahoo 감사(굳은 장중값 적발·--fix·재조정은 --refresh로 분리)(10/19) · "
     "라벨러 한 벌 — Yahoo 봉을 읽는 스크립트의 bar_date 밖 타임스탬프→날짜 변환 적발(10/20)"),
    ("close_reconcile.py", ["--selftest"],
     "캐시 ↔ 토스 감사의 침묵 — 못 돌림(키 없음·토큰 실패·시간 초과·파싱 실패)·0건 대조·미확인 다수가 메모로 올라간다(10/13) · "
     "캐시 ↔ Yahoo 감사(개정창 밖 = 굳은 값)·외인 정규장/통합 캡처 분리(16:10 정규장이 대표값 · 20:10 통합은 옆에)(10/19)"),
    ("flow_trend.py", ["--selftest"],
     "게이트② 정규장 기준 — regular 캡처를 읽고 통합값에 속지 않는다 · 기준 미상·작은 값 = 판정 보류 · 연속 하한(10/19)"),
    ("vol_gauge.py", ["--selftest"],
     "폭풍 %ile 장중 봉 — 미확정 세션(정규장 끝+40분 전)이면 잠정 표시·확정 판독 병기 · settled_only는 그 봉(캐시 장중 행 포함)을 뺀다 · "
     "Yahoo 날짜 라벨 = 거래소 현지일(UTC 라벨이 KRW=X 가짜 주말 행 152개를 만들었다)(10/20)"),
    ("missed_moves.py", ["--selftest"],
     "오미션 회고의 결정 시그널 사전 — 카드 문구(보유 유지·보유(dNNN·홀딩·영구금지)를 읽는가 · 안 사는 것/안 파는 것 분류 · unshallow 복구 호출(10/14)"),
    ("triggers.py", ["--selftest"],
     "룰6 국내 비중 줄 — 시세·환율이 빠지면 '미산출'(틀린 비중을 내지 않는다) · 트림 필요액 식 · 밴드 3구간(10/13)"),
    ("ohlcv_backfill.py", ["--selftest"],
     "수집 유니버스 — 명단에서 빠진 매도 종목이 남는가(11/22) · "
     "국내 지수 꼬리 보정 — Yahoo가 안 올린 ^KS11·^KQ11 당일 봉을 네이버 지수 일봉으로 붙인다·"
     "없는 봉을 만들지 않는다·종목·미국 지수 제외·배선(11/28)"),
    ("macro_data.py", ["--selftest"],
     "CPI 전년비 — 결측월이 껴도 날짜로 12개월 전 매칭·못 맞추면 미산출(10/13) · "
     "⑤ⓒ HY OAS 60관측 +50bp(d252 측정 전용) — 결측은 관측 아님·경계 50bp·FRED 점검 HTML은 예외 → 미확인(10/21)"),
]


def run_subprocess_tests() -> list[dict]:
    out = []
    for script, args, desc in SUBPROCESS_TESTS:
        p = os.path.join(HERE, script)
        if not os.path.exists(p):
            out.append({"guard": script, "ok": None, "desc": desc, "msg": "스크립트 없음"})
            continue
        try:
            r = subprocess.run([sys.executable, p] + args, capture_output=True,
                               text=True, timeout=180, cwd=REPO)
            ok = r.returncode == 0
            msg = "" if ok else (r.stdout or r.stderr or "")[-400:]
        except subprocess.TimeoutExpired:
            ok, msg = False, "timeout"
        out.append({"guard": f"{script} {' '.join(args)}", "ok": ok, "desc": desc, "msg": msg})
    return out


# ── ② 주입형 (임시 ROOT에 위반을 심는다) ────────────────────────────────
SAFE_CLAUDE = (
    "# CLAUDE.md\n\n"
    "- 최신 보고서 = `docs/reports/`에서 가장 높은 `report_v*.md`(현재 **v83**·2026-08-24).\n"
    "- 매수: 룰1 분할 매수(`tranche_rules.py` — 국내 원화 6회 균등 분할)로 판정한다. 하드플로어 = S&P500 폭풍 ≥70%ile.\n"
)
VIOLATING_CLAUDE = (
    "# CLAUDE.md\n\n"
    "- 최신 보고서 = `docs/reports/`에서 가장 높은 `report_v*.md`(현재 **v83**·2026-08-24).\n"
    "- **매수 안전핀 — 코스피 종가가 7,500을 하회하면 신규 매수 전면 동결(0원).**\n"
)

RISK_SPEC = """## Return format (to PM)
```
## 리스크 데스크
- 🚦 트리거 상태: {...}
- ⚖️ 손익비: {...}
```
"""

HIST_LG = "date,close\n2026-08-11,181700.0\n"   # 8/12 사고 당시 전일 종가

# 2026-08-27 신설 3가드가 쓰는 픽스처 보고서 경로(파일명에서 날짜를 파싱하므로 형식 고정)
RPT = "docs/reports/report_v99_2026-08-27.md"

# 픽스처의 날짜는 "오늘"이어야 한다 — check_routine_health는 3일 이상 정지도 WARN으로 잡으므로
# 고정 날짜를 쓰면 clean 픽스처가 시간이 지나며 저절로 위반이 된다(자기부패 픽스처).
def _DAYS_AGO(n: int) -> str:
    """픽스처용 상대 날짜 — 고정 날짜를 쓰면 시간이 지나며 clean이 저절로 위반이 된다."""
    return (datetime.date.today() - datetime.timedelta(days=n)).isoformat()


def _LINES(*rows: str) -> str:
    return "\n".join(rows) + "\n"


# ★[9/17] R1 일별 판정 픽스처 — 오늘 기준 직전 평일 5개(최근 먼저). 날짜를 박으면 자기부패한다(위 _DAYS_AGO와 같은 이유).
def _PREV_WEEKDAYS(n: int) -> list[str]:
    d, out = datetime.date.today(), []
    while len(out) < n:
        d -= datetime.timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return out


_R1_DAYS = _PREV_WEEKDAYS(5)
_R1_TODAY = (datetime.date.today(),)


def _R1_LOGS(verdicts: list[str]) -> dict:
    """verdicts는 최근 평일부터. 'SKIP'은 지각 한도 건너뜀 로그."""
    files = {}
    for day, v in zip(_R1_DAYS, verdicts):
        body = (f"[{day} 12:00:00] 지각 한도 초과 — 334분 > 330분 (예정 10:00). 건너뜀\n" if v == "SKIP"
                else f"[{day} 10:12:00] === 종료 verdict={v} exit=0 소요=12분 ===\n")
        files[f"data/logs/routines/r1_{day}.log"] = body
    files["data/logs/routines/last_status.json"] = (
        '{"kind":"r1","verdict":"OK","exit_code":0,"kst":"' + _R1_DAYS[0] + ' 10:12:00",'
        '"minutes":12,"log":"x","uncommitted":0,"scheduled":"10:00","late_min":0}')
    return files


def _HUNTER_LOG(day: str) -> dict:
    return {"docs/research/hunter_log.md": f"# 경제사냥꾼\n\n## {day} (x) 10:xx — R1 프리페치 6편\n"}


def _CSV(day: str) -> str:
    return _LINES("date,open,high,low,close", day + ",1,1,1,1")


_TRIM_REPORT = _LINES("# v99", "- 삼성전자 트림 검토", "- 삼성전자 일부 매도 고려",
                      "- 삼성전자 트림 시점 재검토")


_ARCHIVE_OK = {f"data/financials/T{i}.json": "{}" for i in range(20)}
_ARCHIVE_OK.update({f"data/history_ohlcv/T{i}.csv": "d" for i in range(40)})
_ARCHIVE_OK.update({f"data/history/T{i}.csv": "d" for i in range(40)})


_TODAY_KST = (datetime.datetime.utcnow() + datetime.timedelta(hours=9)).strftime("%Y-%m-%d")

# ★[10/12] 미등록 15개 일괄 등록용 헬퍼 ──────────────────────────────────
def _FIN_HOLDINGS() -> dict:
    """접미사 픽스처용 보유 명단 — 실제 HOLDINGS에 국내 종목이 없으면 가상 1종목을 얹는다.
    ★[12/8] 국내 0종목(12/6 v150)이 되자 import 단계에서 죽어 가드 자가검증 전체가 안 돌았다."""
    from validate_report import HOLDINGS
    h = dict(HOLDINGS)
    if not any(t.endswith((".KS", ".KQ")) for t in h):
        h["005930.KS"] = ["삼성전자"]
    return h


def _FIN_DOC(bad_suffix: bool = False) -> dict:
    """_FIN_HOLDINGS()(ETF 제외) 전 종목 재무 껍데기. bad_suffix = 국내 1종목을 .KS<->.KQ로 바꾼 행 추가."""
    from validate_report import ETF_NO_SCORE
    rec = {"annual": [{"revenue": 1.0, "assets": 2.0}]}
    doc = {t: dict(rec) for t in _FIN_HOLDINGS() if t not in ETF_NO_SCORE}
    if bad_suffix:
        code, suf = sorted(t for t in doc if t.endswith((".KS", ".KQ")))[0].rsplit(".", 1)
        doc[code + "." + ("KQ" if suf == "KS" else "KS")] = dict(rec)
    return {"stocks": doc}


def _STOCKS_DOC(drop: str | None = None, blank: tuple | None = None) -> dict:
    """validate_report.HOLDINGS 전 종목을 채운 stocks.json. drop=빼는 티커 · blank=(티커, 비울 컬럼)."""
    from validate_report import ETF_NO_SCORE, HOLDINGS
    st = {}
    for tk in HOLDINGS:
        if tk == drop:
            continue
        st[tk] = {"stars": 4, "score": None if tk in ETF_NO_SCORE else 75, "target": "100~130",
                  "buy_zone": "90 이하", "trim": "없음", "comment": "픽스처"}
        if blank and blank[0] == tk:
            st[tk][blank[1]] = ""
    return {"as_of": _TODAY_KST, "source_report": RPT, "stocks": st}


def _HIST_CSV(peak: float, last: float, n: int = 60) -> str:
    """일봉 n개 — 중간에 peak, 마지막 종가 last."""
    d0 = datetime.date.today() - datetime.timedelta(days=n)
    rows = ["date,close"]
    for i in range(n):
        px = peak if i == n // 2 else (last if i == n - 1 else min(peak, last) * 0.9)
        rows.append(f"{(d0 + datetime.timedelta(days=i)).isoformat()},{px}")
    return "\n".join(rows) + "\n"


def _SPLIT_ROWS(mult: int) -> list[dict]:
    """split_guard 음성테스트와 같은 시계열 — mult=10이면 당기 eps_yoy만 10배 왜곡(분할 혼재)."""
    def mk(end, eps, ni, sh, ey):
        return {"end": end, "eps_diluted": eps, "net_income_yoy": ni, "shares_yoy": sh, "eps_yoy": ey}
    rows = [mk("2024-10-27", 2.40, 50.0, -1.0, 51.5), mk("2023-10-29", 1.58, 20.0, 0.0, 20.0),
            mk("2023-07-30", 1.40, 15.0, 0.0, 15.0), mk("2023-04-30", 1.30, 10.0, 0.0, 10.0),
            mk("2022-10-30", 1.20, 5.0, 0.0, 5.0)]
    if mult != 1:
        rows[0]["eps_yoy"] = (1 + 51.5 / 100) * mult * 100 - 100
    return rows


# git이 저장소로 인식하는 최소 뼈대(HEAD·objects·refs). `.git/shallow`만 더하면 얕은 클론으로 읽힌다.
_GIT_DIR = {".git/HEAD": "ref: refs/heads/main\n", ".git/objects/.keep": "", ".git/refs/.keep": "",
            ".git/config": "[core]\n\trepositoryformatversion = 0\n\tbare = false\n"}

# ★[2026-11-22 감사] 신규·확장 가드용 픽스처 헬퍼 ──────────────────────────────────────
def _GS_STATE(**kw) -> dict:
    """git_sync.status() 형식 — 기본은 '완전히 맞춰진 체크아웃'. kw로 한 축만 어긋나게 한다."""
    st = {"branch": "main", "head": "a" * 40, "origin": "a" * 40, "behind": 0, "behind_nonbot": 0,
          "ahead": 0, "ahead_canon": [], "local_latest": 142, "origin_latest": 142, "kept": {},
          "kept_corrupt": False, "last_fetch_ok": None, "journal_pending": False}
    st.update(kw)
    return st


def _AGENT_FILES(extra_bigtech: str = "", drop: str | None = None) -> dict:
    """섹터 데스크 3개의 `- **Holdings**:` 줄 — HOLDINGS(ETF 제외) 전 종목을 semi-ai 줄에 싣는다(명단이 바뀌어도
    clean이 저절로 위반이 되지 않게 · 자기부패 픽스처 방지). extra_bigtech = bigtech 줄에 덧붙일 이름(위반 주입),
    drop = 어느 줄에도 안 싣는 보유 티커(담당 없음 주입). 계약의 '- **정리(추적만)**:' 줄은 늘 있다(무시돼야 한다)."""
    from validate_report import ETF_NO_SCORE, HOLDINGS
    cur = [t for t in HOLDINGS if t not in ETF_NO_SCORE and t != drop]
    kr = [f"{HOLDINGS[t][0]}({t})" for t in cur if t.endswith((".KS", ".KQ"))]
    us = [t for t in cur if not t.endswith((".KS", ".KQ"))]
    semi = ", ".join(kr + us)
    big = "없음" + (f", {extra_bigtech}" if extra_bigtech else "")
    tail = "- **정리(추적만)**: 두산로보틱스(454910.KS)·현대차(005380.KS)·NAVER(035420.KS) — 11/20 정리 · META·AAPL\n"
    return {
        ".claude/agents/semi-ai-desk.md": f"# semi\n- **Holdings**: {semi}  (정본 = portfolio.json)\n{tail}",
        ".claude/agents/power-physical-desk.md": f"# power\n- **Holdings**: 없음  ※TSLA는 11/20 정리\n{tail}",
        ".claude/agents/bigtech-platform-desk.md": f"# big\n- **Holdings**: {big}\n{tail}",
    }


def _ZONE_ALERTS(dup: str | None = None, drop: str | None = None) -> dict:
    """tranche_rules.US_ZONE_TICKERS 전 종목의 매수존 below 알림 1건씩 + 👀 접근 알림(세지 않아야 한다)."""
    try:
        from tranche_rules import US_ZONE_TICKERS as _Z
    except Exception:                                  # noqa: BLE001
        _Z = ("GEV", "ANET", "CDNS", "LLY", "BRK-B")
    al = [{"id": f"🎯 {t} 매수존 $100 이하", "ticker": t, "cond": "below", "level": 100} for t in _Z if t != drop]
    al += [{"id": f"👀 {t} 매수존 접근 $110 이하 (d235 예약 점검)", "ticker": t, "cond": "below", "level": 110}
           for t in _Z[:2]]
    if dup:
        al.append({"id": f"{dup} 매수존 100 이하 (d276)", "ticker": dup, "cond": "below", "level": 100})
    return {".claude/skills/portfolio-desk/portfolio.json": json.dumps({"alerts": al}, ensure_ascii=False)}


def _ORPHAN_FILES(order_status: str, order_ticker: str = "454910.KS", alert_action: str = "") -> dict:
    """삼성 4주·MU 0.02주 보유 · 두산로보·현대차는 11/20 전량 매도(체결 원장) — 오더·알림 한 건씩."""
    pf = {"holdings": {"kr": [{"label": "삼성전자", "ticker": "005930.KS", "shares": 4}],
                       "us": [{"label": "MU", "ticker": "MU", "shares": 0.020001}]},
          "alerts": ([{"id": "🌏 룰6 국내 트림 착수선 — 코스피 7,747", "ticker": "^KS11", "cond": "above",
                       "level": 7747, "action": alert_action}] if alert_action else [])}
    led = [{"date": "2026-11-20", "ticker": "454910.KS", "label": "두산로보틱스", "side": "sell", "shares": 1.0},
           {"date": "2026-11-20", "ticker": "005380.KS", "label": "현대차", "side": "sell", "shares": 1.0},
           {"date": "2026-07-01", "ticker": "005930.KS", "label": "삼성전자", "side": "buy", "shares": 4.0}]
    orders = [{"id": "o-drb-trim-78k", "ticker": order_ticker, "action": "매도", "status": order_status,
               "register_policy": "always"},
              {"id": "o-mu-trim", "ticker": "MU", "action": "트림(소수점)", "status": "계획"},     # 0.02주 = 보유
              {"id": "o-ks11", "ticker": "^KS11", "action": "매도(조건부 계획)", "status": "⏳대기"}]  # 지수 = 대상 밖
    return {".claude/skills/portfolio-desk/portfolio.json": json.dumps(pf, ensure_ascii=False),
            "data/app/trades.jsonl": "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in led),
            "data/app/tasks.json": json.dumps({"orders": orders}, ensure_ascii=False)}


def _R2_LOGS(kinds: list[str]) -> dict:
    """R2 일별 로그(직전 평일 5개 · 최근 먼저). 'EXISTS' = 舊 형식 '오늘 보고서 이미 있음'(정상 생략) ·
    'BILLING' = 결제 연체 사인 + verdict=FAILED · 그 밖 = 종료줄 verdict."""
    files = {}
    for day, k in zip(_R1_DAYS, kinds):
        if k == "EXISTS":
            body = f"[{day} 17:40:03] 오늘 보고서 이미 있음(report_v1_{day}.md) — 무인 작성 생략, 할 일 알림만\n"
        elif k == "BILLING":
            body = (f"[{day} 17:40:05] Claude Code can't use your Claude subscription, usually because a payment is past due\n"
                    f"[{day} 17:40:09] === 종료 verdict=FAILED exit=1 소요=0분 시도=1 푸시=NOTHING ===\n")
        else:
            body = f"[{day} 18:40:43] === 종료 verdict={k} exit=0 소요=40분 ===\n"
        files[f"data/logs/routines/r2_{day}.log"] = body
    files["data/logs/routines/last_status.json"] = (
        '{"kind":"r2","verdict":"OK","exit_code":0,"kst":"' + _R1_DAYS[0] + ' 18:40:00",'
        '"minutes":40,"log":"x","uncommitted":0,"scheduled":"17:40","late_min":0}')
    return files


def _KST_TS(day: str, hhmm: str) -> int:
    """KST 'YYYY-MM-DD' + 'HH:MM' → epoch 초(커밋 시각 픽스처)."""
    t = datetime.datetime.fromisoformat(f"{day}T{hhmm}:00") - datetime.timedelta(hours=9)
    return int(t.replace(tzinfo=datetime.timezone.utc).timestamp())


_CLOUD_TODAY = datetime.date.today()
_CLOUD_PREP_ALL = set(_R1_DAYS)
_CLOUD_REPS_OK = {f"report_v{i + 1}_{d}.md": _KST_TS(d, "17:20") for i, d in enumerate(_R1_DAYS)}
# 보고서 2건이 장중(10:00) 커밋 = 마감 보고서가 아니다 · 1건은 다음 날 새벽 커밋(= 그날 마감 보고서로 인정)
_CLOUD_REPS_BAD = dict(_CLOUD_REPS_OK, **{f"report_v1_{_R1_DAYS[0]}.md": _KST_TS(_R1_DAYS[0], "10:00"),
                                          f"report_v2_{_R1_DAYS[1]}.md": _KST_TS(_R1_DAYS[1], "10:00")})
_CLOUD_REPS_LATE = dict(_CLOUD_REPS_OK, **{f"report_v1_{_R1_DAYS[0]}.md": _KST_TS(_R1_DAYS[0], "23:50")})


INJECTION_TESTS = [
    {
        "name": "check_canonical_facts",
        "desc": "\ubb38\uc11c\uc758 \ud575\uc2ec \uc218\uce58\uac00 \uc815\ubcf8 \uc6d0\uc7a5\uacfc \uc5b4\uae0b\ub098\uba74 \uc7a1\ub294\uac00",
        "why": "7/29 CXMT \uc810\uc720\uc728 \uc624\ub958(\ubb38\uc11c ~11% vs \uc2e4\uc81c 7%)\uac00 5\uc8fc\uac04 \uc138 \ubb38\uc11c\uc5d0 \uc0b4\uc544 \uc788\uc5c8\uace0, "
               "\uc7a1\uc740 \uac83\uc740 \uc6b0\ub9ac \uac00\ub4dc\uac00 \uc544\ub2c8\ub77c \uc720\ud29c\ube0c \ucc44\ub110\uc774\uc5c8\ub2e4. '\uc22b\uc790 \uc790\uccb4\uac00 \ud2c0\ub838\ub294\uc9c0'\ub97c \ubcf4\ub294 \uc7a5\uce58\uac00 0\uac1c\uc600\ub2e4",
        "pattern": r"\uc218\uce58 \uc815\ubcf8 \ubd88\uc77c\uce58",
        "violate": {'data/app/facts.json': '{"facts": [{"key": "cxmt_dram_share", "label": "CXMT D램 점유율", "value": 7.0, "unit": "%", "tolerance": 0.6, "basis": "매출 기준", "asof": "2026-Q2", "source": "Counterpoint", "verified_on": "2026-08-30", "recheck_days": 120, "pattern": "(?:CXMT|창신메모리)(?:는|가|의|\\\\s)*\\\\**(\\\\d{1,2}(?:\\\\.\\\\d)?)\\\\s*%"}]}', 'CLAUDE.md': '# CLAUDE.md\n\nCXMT 점유율은 세계 4위로 CXMT 11% 수준이다.\n'},
        "clean":   {'data/app/facts.json': '{"facts": [{"key": "cxmt_dram_share", "label": "CXMT D램 점유율", "value": 7.0, "unit": "%", "tolerance": 0.6, "basis": "매출 기준", "asof": "2026-Q2", "source": "Counterpoint", "verified_on": "2026-08-30", "recheck_days": 120, "pattern": "(?:CXMT|창신메모리)(?:는|가|의|\\\\s)*\\\\**(\\\\d{1,2}(?:\\\\.\\\\d)?)\\\\s*%"}]}', 'CLAUDE.md': '# CLAUDE.md\n\nCXMT 점유율은 세계 4위로 CXMT 7% 수준이다.\n'},
        "args": (),
    },

    {
        "name": "check_tasks",
        "desc": "tasks.json이 존재하지 않는 보고서를 가리키면 잡는가",
        "why": "source_report는 앱 #plan 화면이 '어느 보고서 기준인가'를 말하는 유일한 근거다. "
               "존재하지 않는 파일을 가리키면 앱은 멀쩡해 보이는데 근거가 없는 상태가 된다 "
               "(7/2 intra-version stale 사고의 같은 계열)",
        "pattern": "source_report 파일 없음",
        "violate": {"data/app/tasks.json": json.dumps(
            {"source_report": "docs/reports/report_v404_2026-01-01.md", "as_of": "16:05"},
            ensure_ascii=False)},
        "clean": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/tasks.json": json.dumps(
                {"source_report": "docs/reports/report_v99_2026-08-25.md", "as_of": "16:05"},
                ensure_ascii=False),
        },
        "args": (),
    },

    {
        "name": "check_tasks",
        "desc": "할 일을 최상위 today 키에 쓰면(= notify·앱이 못 읽는 자리) 잡는가",
        "why": "9/21 C3 1회차 실사고 — 클라우드가 새 할 일 목록을 tasks.today가 아니라 최상위 today에 썼고, "
               "17:40 카톡은 exit 0으로 전날 목록을 보냈다. 에러가 안 나는 오배선이라 사람 눈엔 안 보인다",
        "pattern": "최상위",
        "violate": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/tasks.json": json.dumps(
                {"source_report": "docs/reports/report_v99_2026-08-25.md", "as_of": "16:05",
                 "tasks": {"today": []}, "today": [{"id": "t1", "text": "x", "done": False}]},
                ensure_ascii=False)},
        "clean": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/tasks.json": json.dumps(
                {"source_report": "docs/reports/report_v99_2026-08-25.md", "as_of": "16:05",
                 "tasks": {"today": [{"id": "t1", "text": "x", "done": False}]}},
                ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_coverage",
        "desc": "레이어의 날짜 필드 두 개가 갈렸을 때(한쪽 writer가 죽음) 잡는가",
        "why": "9/26 R3 실사고 — 舊 신선도 계산이 `updated or as_of or date` **우선순위**였고, "
               "필드마다 writer가 달라 한쪽만 갱신됐다. stocks.json은 as_of 9/25(보고서마다 갱신)인데 "
               "updated 9/23에 멈춰 **신선한 층에 3일째 거짓 FAIL**이 났고, feeds.json은 반대로 "
               "updated 9/20이 **32일 묵은 as_of 8/25를 6일로 가렸다**. 우선순위로는 어느 방향도 "
               "못 잡는다(한쪽은 거짓 경보, 한쪽은 은폐) — 실제 결함은 나이가 아니라 **불일치 자체**다. "
               "check_coverage는 이 사고 시점까지 미등록 16개 중 하나였고, 즉 '초록불/빨간불이 "
               "진짜인지 한 번도 확인받은 적이 없는' 가드였다",
        "pattern": r"레이어 필드불일치",
        "violate": {"data/app/stocks.json": json.dumps(
            {"as_of": "2026-01-05 17:00", "updated": "2026-01-01"}, ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps(
            {"as_of": "2026-01-05 17:00", "updated": "2026-01-05"}, ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_freshness",
        "desc": "tasks.json이 최신 보고서보다 낡으면 잡는가",
        "why": "7/12 실사고 — v46 R2가 stocks·hunter·flows는 갱신하고 tasks.json은 as_of/source_report "
               "스탬프만 바꾼 채 내용은 v45(7/9) 상태로 뒀다. 앱 #plan 화면이 '오늘 7/9 미장 개장' 같은 "
               "옛 정보를 노출했고, 舊 check_tasks는 source_report 존재만 봐서 통과시켰다 — "
               "스탬프만 갱신하는 stale을 잡는 것이 이 검사다",
        "pattern": "tasks.json updated",
        "violate": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/tasks.json": json.dumps({"updated": "2026-08-20"}, ensure_ascii=False),
        },
        "clean": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/tasks.json": json.dumps({"updated": "2026-08-25"}, ensure_ascii=False),
        },
        "args": (99,),
    },

    {
        "name": "check_flows",
        "desc": "수급 원장에 숫자 대신 추측 문자열이 들어가면 잡는가",
        "why": "수급 수치는 '순매도 우위' 같은 산문으로 적히는 순간 계산에서 빠지고 추세 판정이 죽는다. "
               "CLAUDE.md 상시 원칙(추측 금지·미확인 명시)을 원장 층위에서 기계로 강제한다",
        "pattern": "추측 문자열 금지",
        "violate": {"data/app/flows.json": json.dumps(
            {"updated": "2026-08-25",
             "series": [{"date": "2026-08-25", "foreign": "순매도 우위"}]}, ensure_ascii=False)},
        "clean": {"data/app/flows.json": json.dumps(
            {"updated": "2026-08-25",
             "series": [{"date": "2026-08-25", "foreign": -1234}]}, ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_trade_ledger",
        "desc": "체결 원장 대사에서 수량 불일치(status=diff)가 나오면 FAIL로 올리는가",
        "why": "**돈이 걸린 유일한 무검증 가드였다**(9/1~9/12 커버리지 리포트가 매주 최대 결핍으로 지목). "
               "master.md §2가 같은 결함을 두 번 적었다 — 8/6 GOOGL 매수 1주일 미반영, 8/19 ANET "
               "전량매도·VOO 적립체결 8일 미반영. 그때 결론이 '다짐이 아니라 절차로 막는다'였는데 "
               "절차도 사람이 지키는 것이라 재발했고, 그래서 이 가드가 생겼다. 그 가드가 정작 "
               "'위반을 심으면 잡는가'를 한 번도 확인받지 않은 상태였다. "
               "미등록 사유는 '픽스처에 trades.py 실행이 필요해서'였는데, 가드의 책임은 "
               "재생 산수가 아니라 **diff 행을 FAIL로 올리는 것**이므로 스텁으로 그 계약만 검정한다 "
               "(JSON 키 이름이 바뀌어 조용히 통과하는 형태도 이걸로 잡힌다)",
        "pattern": "체결 원장 불일치",
        "violate": {
            "data/app/trades.jsonl": _LINES(json.dumps({"date": "2026-08-25", "ticker": "GOOGL"})),
            ".claude/skills/portfolio-desk/scripts/trades.py":
                "import json\n"
                "print(json.dumps({'summary': {'fills': 1}, 'reconcile': ["
                "{'ticker': 'GOOGL', 'label': 'GOOGL', 'status': 'diff',"
                " 'ledger_shares': 2.0, 'book_shares': 1.0,"
                " 'ledger_cost': 300.0, 'book_cost': 300.0,"
                " 'detail': '수량 원장 2.0 vs 장부 1.0'}]}))\n",
        },
        "clean": {
            "data/app/trades.jsonl": _LINES(json.dumps({"date": "2026-08-25", "ticker": "GOOGL"})),
            ".claude/skills/portfolio-desk/scripts/trades.py":
                "import json\n"
                "print(json.dumps({'summary': {'fills': 1}, 'reconcile': ["
                "{'ticker': 'GOOGL', 'label': 'GOOGL', 'status': 'ok',"
                " 'ledger_shares': 1.0, 'book_shares': 1.0,"
                " 'ledger_cost': 300.0, 'book_cost': 300.0,"
                " 'detail': '일치'}]}))\n",
        },
        "args": (),
    },

    {
        "name": "check_rule_ledger",
        "desc": "룰1 사다리 원장이 보고서 날짜보다 뒤처지면 잡는가",
        "why": "8/6 실사고 — 원장이 7/30 1건에서 멈춰 있었고, 그 1건이 말하는 상태"
               "(해금 35%·상한 282,438원·halted=false)와 8/6 실제(해금 15%·상한 0원·halted=true)가 "
               "정반대였다. 룰1은 7/31 RESET 정책상 매일 재계산이 전제라 원장이 멈추면 "
               "self-review 룰 추적이 통째로 옛 상태를 본다",
        "pattern": "rule_log 최신",
        "violate": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/rule_log.jsonl": _LINES(json.dumps({"date": "2026-08-01"})),
        },
        "clean": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/rule_log.jsonl": _LINES(json.dumps({"date": "2026-08-25"})),
        },
        "args": (99,),
    },

    {
        "name": "check_data_archive",
        "desc": "받아온 원본 데이터 자산이 사라지거나 줄면 잡는가",
        "why": "8/30 정훈 지시 '데이터는 다 저장해두라고 했잖아'. 舊엔 app 요약 5기/8기만 남기고 "
               "나머지를 버렸다 — 주석은 저장한다고 적혀 있었으나 실제로는 안 했다. "
               "받아온 걸 남기는 축이 조용히 비면 소급 분석이 통째로 불가능해진다",
        "pattern": "데이터 자산",
        "violate": {"docs/reports/report_v99_2026-08-25.md": "# v99"},
        "clean": _ARCHIVE_OK,
        "args": (),
    },

    {
        "name": "check_history_cache",
        "desc": "일봉 캐시가 정지되면 잡는가",
        "why": "8/12 실사고 — 67/70종목이 최대 8일 정지였고 그 캐시로 계산한 상한가가 4,000원 틀려 "
               "LG전자 오더 경고가 어긋났다. vol_gauge·하드플로어·가격밴드가 전부 이 캐시를 읽으므로 "
               "낡으면 룰 판정이 낡은 값으로 나온다",
        "pattern": "history 캐시 정지",
        "violate": {
            ".claude/skills/portfolio-desk/portfolio.json":
                json.dumps({"holdings": {"kr": [{"ticker": "005930.KS"}]}}, ensure_ascii=False),
            "data/history/005930.KS.csv": _CSV(_DAYS_AGO(30)),
        },
        "clean": {
            ".claude/skills/portfolio-desk/portfolio.json":
                json.dumps({"holdings": {"kr": [{"ticker": "005930.KS"}]}}, ensure_ascii=False),
            "data/history/005930.KS.csv": _CSV(_DAYS_AGO(0)),
        },
        "args": (),
    },

    {
        "name": "check_transcript_persistence",
        "desc": "자막 기본 저장 경로가 임시 디렉터리로 되돌아가면 잡는가",
        "why": "8/30 실사고 — hunter_latest.OUTDIR 기본값이 gettempdir이라 세션이 끝나면 자막이 사라졌고 "
               "gitignore가 겹쳐 두 겹으로 막혔다. 아카이브 648편 중 원문 자막이 0편 남아 "
               "전수 재분석이 메타데이터로 제한됐다. 편의로 되돌리면 다음 세션부터 조용히 다시 사라진다",
        "pattern": "자막 저장 경로 회귀",
        "violate": {".claude/skills/portfolio-desk/scripts/hunter_latest.py":
                    _LINES('import os, tempfile',
                           'OUTDIR = os.environ.get("HUNTER_OUTDIR", tempfile.gettempdir())')},
        "clean": {".claude/skills/portfolio-desk/scripts/hunter_latest.py":
                  _LINES('import os',
                         'OUTDIR = os.environ.get("HUNTER_OUTDIR", _REPO_TRANSCRIPTS)')},
        "args": (),
    },

    {
        "name": "check_pending_decisions",
        "desc": "정훈 결정 대기가 14일 넘게 방치되면 잡는가",
        "why": "d21(GOOGL 재배치 지정가 상향)이 7/7부터 26일째 미결이었다. "
               "대기 항목은 아무도 재촉하지 않으면 영원히 대기한다 — 결정 큐에 SLA를 건다",
        "pattern": "결정 대기",
        "violate": {"data/app/decisions.jsonl": _LINES(json.dumps(
            {"id": "d99", "date": "2026-08-01", "topic": "테스트 안건", "status": "결정 대기"},
            ensure_ascii=False))},
        "clean": {"data/app/decisions.jsonl": _LINES(json.dumps(
            {"id": "d99", "date": "2026-08-29", "topic": "테스트 안건", "status": "결정 대기"},
            ensure_ascii=False))},
        "args": (datetime.date(2026, 8, 30),),
    },

    {
        "name": "check_prose_order_link",
        "desc": "보고서 산문이 트림을 3회 이상 논하는데 orders에 없으면 잡는가",
        "why": "8/2 실측 — 7주 손실의 68.7%가 별점2 두 종목에서 났는데 보고서 산문엔 트림이 8~9회 "
               "등장하고 tasks.json orders엔 0회였다(git log -S). 체결된 7건은 전부 orders 경유. "
               "오더북에 들어간 것만 집행된다 — 산문에 남은 판단은 증발한다",
        "pattern": "orders 미등록",
        "violate": {
            "data/app/tasks.json": json.dumps({"orders": []}, ensure_ascii=False),
            "docs/reports/report_v99_2026-08-25.md": _TRIM_REPORT,
        },
        "clean": {
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "005930.KS", "action": "트림 지정가"}]}, ensure_ascii=False),
            "docs/reports/report_v99_2026-08-25.md": _TRIM_REPORT,
        },
        "args": ("docs/reports/report_v99_2026-08-25.md",),
        # ★[12/8] 보유 명단을 픽스처에 고정 — 실제 HOLDINGS를 읽던 탓에 삼성 매도(12/6) 뒤 이 주입 테스트가 깨졌다
        "patch": {"HOLDINGS": {"005930.KS": ["삼성전자"]}},
    },

    {
        "name": "check_routine_health",
        "desc": "무인 루틴이 실패했거나 오래 안 돌았으면 잡는가",
        "why": "9/1 무인 루틴을 웹 Routines에서 윈도우 작업 스케줄러로 옮겼다(경로 B). "
               "웹은 실패가 대시보드에 남았지만 로컬은 아무 데도 안 남는다 — "
               "local_migration §3이 경로 B의 단점으로 콕 집어 적어둔 '실패가 조용하다'가 이것이다. "
               "런처가 남기는 last_status.json을 읽는 이 검사가 유일한 감시자다. "
               "★9/1 실측: R1이 영상 6편을 분석해놓고 커밋을 못 했는데 verdict=OK로 찍혔다 — "
               "런처의 영어 정규식(permission denied 등)이 한국어 산문 설명을 못 잡았다. "
               "⇒ 판정을 '말'에서 '워킹트리(git status)'로 옮겼고 이 케이스가 그걸 지킨다",
        "pattern": r"무인 루틴",
        # ★[9/1] 픽스처를 **실제로 일어난 사고**로 교체했다. 舊 픽스처(NOT_LOGGED_IN)는
        #   verdict!=OK 한 줄이면 잡히는 쉬운 형태였고, 정작 그날 새어나간 건
        #   "exit 0 · verdict OK · 로그도 정상인데 커밋만 못 한" 조용한 실패였다.
        #   가드는 잡기 쉬운 걸로 시험하면 안 된다 — 실제로 통과당한 형태로 시험한다.
        "violate": {'data/logs/routines/last_status.json':
                    '{"kind":"r1","verdict":"UNCOMMITTED","exit_code":0,'
                    '"kst":"' + _TODAY_KST + ' 12:08:06","minutes":7,"log":"x",'
                    '"uncommitted":11,"scheduled":"10:00","late_min":120}'},
        "clean":   {'data/logs/routines/last_status.json':
                    '{"kind":"r2","verdict":"OK","exit_code":0,'
                    '"kst":"' + _TODAY_KST + ' 16:45:00","minutes":41,"log":"x",'
                    '"uncommitted":0,"scheduled":"16:00","late_min":0}'},
        "args": (),
    },

    {
        "name": "check_routine_health",
        "desc": "R2가 '보고서 이미 있음'으로 정상 생략한 날을 실패로 올리지 않는가(경보 피로)",
        "why": "9/30 최종 점검: 클라우드 C3가 17:16에 보고서를 먼저 내면 로컬 R2(16:30 대기 후)는 "
               "작성을 생략하고 할 일 알림만 보낸다(REPORT_EXISTS·exit 0 = 설계대로). 그런데 검사가 "
               "verdict!=OK를 전부 '실행 실패'로 올려 매 평일 거짓 경보를 냈다. 거짓 경보는 진짜 실패를 묻는다. "
               "clean = REPORT_EXISTS(조용해야 함) · violate = NOT_LOGGED_IN(여전히 잡아야 함)",
        "pattern": r"무인 루틴 마지막 실행 실패",
        "violate": {'data/logs/routines/last_status.json':
                    '{"kind":"r2","verdict":"NOT_LOGGED_IN","exit_code":1,'
                    '"kst":"' + _TODAY_KST + ' 17:40:00","minutes":0,"log":"x",'
                    '"scheduled":"16:30","late_min":0}'},
        "clean":   {'data/logs/routines/last_status.json':
                    '{"kind":"r2","verdict":"REPORT_EXISTS","exit_code":0,'
                    '"kst":"' + _TODAY_KST + ' 17:40:00","minutes":0,"log":"x",'
                    '"scheduled":"16:30","late_min":0}'},
        "args": (),
    },

    {
        "name": "check_routine_health",
        "desc": "R1이 날마다 다른 이유로 연속 실패하면 잡는가(마지막 한 장만 보지 않는가)",
        "why": "9/9~9/16 R1은 날마다 원인이 달랐다(푸시 차단→도구 0회→백그라운드 강제종료 2일→지각 건너뜀). "
               "last_status.json 한 장만 읽던 검사는 매번 그날 증상 하나만 말했고, "
               "'5평일 동안 영상 블록 0'은 9/17 감사(커버리지 45.9%)에서야 드러났다. "
               "픽스처 = 실제 순서 그대로, 마지막 실행 자체는 OK로 둔다(한 장만 보면 초록불이 되는 형태)",
        "pattern": r"R1 영상 프리페치가",
        "violate": {**_R1_LOGS(["SKIP", "UNCOMMITTED", "UNCOMMITTED", "NO_OUTPUT", "OK"]),
                    **_HUNTER_LOG(_R1_DAYS[0])},
        "clean":   {**_R1_LOGS(["OK", "OK", "OK", "OK", "OK"]), **_HUNTER_LOG(_R1_DAYS[0])},
        "args": _R1_TODAY,
    },

    {
        "name": "check_routine_health",
        "desc": "런처가 매일 OK를 찍어도 hunter_log.md에 블록이 안 쌓이면 잡는가(메타 성공 ≠ 생존)",
        "why": "9/9 R1은 로컬 곁가지에만 커밋하고 푸시에 막혔는데 verdict=OK, 9/10 R1은 도구 0회로 끝났는데 verdict=OK였다. "
               "런처 판정을 믿는 검사는 둘 다 통과시킨다 — 산출물(main의 hunter_log 블록 날짜)을 직접 본다",
        "pattern": r"hunter_log\.md 최신 블록",
        "violate": {**_R1_LOGS(["OK", "OK", "OK", "OK", "OK"]), **_HUNTER_LOG(_R1_DAYS[4])},
        "clean":   {**_R1_LOGS(["OK", "OK", "OK", "OK", "OK"]), **_HUNTER_LOG(_R1_DAYS[0])},
        "args": _R1_TODAY,
    },

    {
        "name": "check_watch_calls",
        "desc": "워치 콜 원장이 최신 보고서를 안 담고 있으면 잡는가",
        "why": "9/14 신설. **이미 한 번 통째로 잃은 축이다** — 매 보고서 워치 22종목에 별점을 "
               "매기면서 score_calls의 백필 소스는 stocks.json(보유만)이라 워치 콜은 구조적으로 "
               "원장에 못 들어갔다. 3개월간 매일 만들어 매일 버렸고 소급에서 887콜·종목 23개가 "
               "회수됐다. 그 사이 star_validate는 종목 16개로 돌아 버킷당 3~4개 → CI가 전부 겹쳤고 "
               "5회 연속 '판정 불가'가 나왔다. 병합하니 독립 단위 16→37, LOO 2/3→3/3, "
               "판정이 🟡'역전 견고'→🟢'역전이 무너졌다'로 **뒤집혔다** — 누락이 통계를 흐린 게 "
               "아니라 **결론을 반대로 만들고 있었다**",
        "pattern": r"워치 콜 원장",
        # ⚠️ 잡기 쉬운 '파일 없음'이 아니라 **실제로 통과당할 형태**로 시험한다:
        #    원장은 있고 내용도 그럴듯한데 **최신 보고서 날짜만 빠진** 상태 = 조용히 낡은 원장.
        #    이게 위험한 이유 = --with-watch가 성공한 척하며 옛 표본을 본다(8/22 '초록불≠위반없음').
        "violate": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/watch_calls.jsonl":
                '{"date":"2026-08-20","ticker":"000660.KS","stars":4,"score":null,"origin":"watch"}\n',
        },
        "clean": {
            "docs/reports/report_v99_2026-08-25.md": "# v99",
            "data/app/watch_calls.jsonl":
                '{"date":"2026-08-25","ticker":"000660.KS","stars":4,"score":null,"origin":"watch"}\n',
        },
        "args": (99,),
    },

    {
        "name": "check_hunter_tickers",
        "desc": "영상 아카이브 tickers가 멈추면 잡는가",
        "why": "9/19 R3 신설. 9월 아카이브 67편이 전부 `tickers: []`였고 마지막 기입이 8/26이었다. "
               "그 사이 hunter_replay는 매주 돌면서 **615건·62종목·'~08-26'이라는 같은 숫자를 "
               "3주간 반복 출력**했다 — 숫자가 나오니 돌아가는 것처럼 보였다. 파생 복구 후 "
               "899건·9/17까지로 늘자 8/30의 '스파이크 뒤 되돌림 -2.91%p'가 +0.85%p로 약해졌다 "
               "= 멈춘 입력이 **결론을 만들고 있었다**. 8/30 자막·9/4 뉴스·9/4 아카이브와 같은 클래스",
        "pattern": r"영상 아카이브 `tickers`",
        # ⚠️ '파일 없음'이 아니라 **통과당할 형태**로 시험한다: 아카이브는 살아 있고 최신 영상도
        #    계속 들어오는데 tickers만 옛 날짜에서 멈춘 상태 = 도구가 성공한 척하는 그 모양.
        "violate": {
            "data/app/hunter_archive.json": json.dumps({"videos": [
                {"date": "2026-08-26", "title": "구 영상", "tickers": ["NVDA"]},
                {"date": "2026-09-17", "title": "신 영상", "tickers": []},
            ]}, ensure_ascii=False),
        },
        "clean": {
            "data/app/hunter_archive.json": json.dumps({"videos": [
                {"date": "2026-08-26", "title": "구 영상", "tickers": ["NVDA"]},
                {"date": "2026-09-17", "title": "신 영상", "tickers": ["MU"]},
            ]}, ensure_ascii=False),
        },
        "args": (),
    },

    {
        "name": "check_memory_index",
        "desc": "의미검색 인덱스가 원장보다 낡으면 잡는가",
        "why": "9/1 신설. memory_embed 인덱스는 파생물이라 원장이 늘어도 안 따라오는데 "
               "회수는 **성공한 것처럼 보인다**(옛 인덱스에서 그럴듯한 결과가 나온다). "
               "사라지는 게 하필 **최근 기억**이라 오늘 내린 결정이 회수에서 통째로 빠진다 — "
               "8/12 '쓰는 쪽과 읽는 쪽이 갈리면 데이터는 조용히 사라진다'의 인덱스판",
        "pattern": r"의미검색 인덱스",
        # 지문 해시가 안 맞는 인덱스 = 낡은 인덱스
        "violate": {'data/cache/memory_index.meta.json':
                    '{"model":"BAAI/bge-m3","n":10,"dim":1024,"metas":[],"texts":[],'
                    '"fingerprint":{"hash":"deadbeefcafe","reports_n":1}}',
                    'data/cache/memory_index.npz': 'x'},
        # clean = 인덱스가 **그 ROOT의 원장과 일치**하는 상태.
        # 빈 임시 ROOT의 지문 해시(43e774664ee2)를 박아둔다 — _fingerprint가 결정적이라 안정적이다.
        # ⚠️ _fingerprint 계산식을 바꾸면 이 해시도 같이 갱신해야 한다(안 하면 이 케이스가 먼저 깨져 알려준다).
        "clean": {'data/cache/memory_index.meta.json':
                  '{"model":"BAAI/bge-m3","n":10,"dim":1024,"metas":[],"texts":[],'
                  '"fingerprint":{"decisions.jsonl":0,"missed_moves.jsonl":0,'
                  '"hunter_archive.json":0,"reports_n":0,"reports_bytes":0,'
                  '"hash":"43e774664ee2"}}'},
        "args": (),
        # ⚠️ 이 가드는 sentence_transformers 미설치면 **의도적으로 침묵**한다(기능 미도입 = 정상).
        #    그 환경에서 이 픽스처를 돌리면 '위반을 못 잡았다'로 오판되므로 미실행으로 분류한다.
        #    (클라우드 R3 환경이 정확히 그 경우다 — 9/12에 false ❌로 발견.)
        "requires_modules": ("sentence_transformers",),
    },

    {
        "name": "check_order_check",
        "desc": "토스 미체결에 계획과 충돌하는 주문(🔴)이 남아 있으면 잡는가",
        "why": "9/21 실사고 — 앱 결함 카드(6/26 '보류' NAVER 매수)를 보고 토스에 NAVER 196,400원 매수가 "
               "접수됐다(⭐2 기한부 홀드·룰6·사다리 0원과 충돌). 알림은 '걸어라'까지만 했고 "
               "걸린 것이 계획과 같은지 보는 장치가 없었다. 픽스처 = 그날 실제 결과 그대로",
        "pattern": r"계획과 충돌하는 주문",
        "violate": {"data/app/tasks.json": '{"orders": []}',
                    "data/app/order_check.json": json.dumps({
                        "checked_at": _TODAY_KST + " 22:14", "source": "toss", "open": [],
                        "findings": [{"level": "red", "ticker": "035420.KS",
                                      "msg": "035420.KS 매수 196,400 × 1 — 계획상 '폐기'인 오더(o-naver-1)와 같은 주문이 살아 있다"}],
                        "counts": {"red": 1, "yellow": 0, "ok": 0, "info": 0}}, ensure_ascii=False)},
        "clean": {"data/app/tasks.json": '{"orders": []}',
                  "data/app/order_check.json": json.dumps({
                      "checked_at": _TODAY_KST + " 22:14", "source": "toss", "open": [],
                      "findings": [{"level": "ok", "ticker": "454910.KS",
                                    "msg": "454910.KS 매도 78,000 × 1 — 계획(o-drb-trim-78k)과 일치"}],
                      "counts": {"red": 0, "yellow": 0, "ok": 1, "info": 0}}, ensure_ascii=False)},
        "args": (_TODAY_KST,),
    },

    {
        "name": "check_us_ledger",
        "desc": "미국 트랙 원장(us_track.json)이 깨지면(형식 틀린 체결 행) 잡는가",
        "why": "10/22 d251 리뷰 — 舊 _us_read는 모든 예외를 {}로 삼켜 깨진 원장이 '사이클 없음'으로 읽혔다"
               "(미국 매수 알림이 조용히 꺼지고 --us-start가 그 위에 덮어쓸 수 있었다). 지금은 status=error로 "
               "매수 판단을 보류하는데, 보류도 조용하다. 픽스처 = JSON은 멀쩡하고 체결 세션만 '2026/10/22'인 원장"
               "(문자열 비교·max()가 날짜 순서와 달라져 d251 간격이 엉뚱한 날에서 계산되는 형태)",
        "pattern": r"미국 트랙 원장 깨짐",
        "violate": {"data/app/us_track.json": json.dumps({"cycle": {
            "start": "2026-09-21", "n": 3, "schedule": ["2026-09-21", "2026-10-21", "2026-11-23"],
            "fills": [{"date": "2026-09-22", "session": "2026-09-21", "tranche": 1, "usd": 222.96, "ticker": "GOOGL"},
                      {"date": "2026-10-23", "session": "2026/10/22", "tranche": 2, "usd": 185.18, "ticker": "ANET"}]}})},
        "clean": {"data/app/us_track.json": json.dumps({"cycle": {
            "start": "2026-09-21", "n": 3, "schedule": ["2026-09-21", "2026-10-21", "2026-11-23"],
            "fills": [{"date": "2026-09-22", "session": "2026-09-21", "tranche": 1, "usd": 222.96, "ticker": "GOOGL"},
                      {"date": "2026-10-23", "session": "2026-10-22", "tranche": 2, "usd": 185.18, "ticker": "ANET",
                       "budget": 366.87}]}})},
        "args": (),
    },

    {
        "name": "check_calibration_debt",
        "desc": "주말 캘리브레이션(R3)이 8일 넘게 밀리면 잡는가",
        "why": "10/31 실사고 — 10/24 R3(18회차)가 통째로 안 돌았고(같은 주 보고서도 3거래일 공백), "
               "알게 된 경로는 가드가 아니라 call_scorecard.md 최신 날짜를 사람이 눈으로 본 것이다. "
               "check_routine_health의 입력은 로컬 상태파일이라 클라우드에서는 항상 '없음'만 낸다"
               "(§3 #11). 루틴의 로그가 아니라 **산출물**로 판정한다. 픽스처 = 14일 묵은 스코어카드",
        "pattern": r"캘리브레이션\(R3\) 부채",
        "violate": {"docs/research/call_scorecard.md":
                    "# 콜 스코어카드\n\n## 콜 검증 2026-10-17 (R3 · 17회차)\n\n내용\n"},
        "clean": {"docs/research/call_scorecard.md":
                  "# 콜 스코어카드\n\n## 콜 검증 2026-10-31 (R3 · 18회차)\n\n내용\n"},
        "args": ("2026-10-31",),
    },

    {
        "name": "check_playbook_fresh",
        "desc": "R3가 돌았는데 desk_playbook §2 갱신 단계를 뺐으면 잡는가",
        "why": "11/7 실사고 — §2 헤딩의 '최신'이 3주(10/17) 묵어 있었다. 10/24 R3는 안 돌았고(그건 "
               "check_calibration_debt가 잡는다) 10/31 R3는 돌았는데 §2를 안 고쳤다. self-review §4가 "
               "'§2 수치 갱신'을 필수로 적어 뒀지만 지키는지 보는 장치가 없었다. §2는 리스크 데스크가 "
               "과신을 반론할 때 쓰는 입력이라 멈추면 전 데스크가 묵은 Brier로 판단한다. "
               "픽스처 = 신선한 스코어카드(11/7) + 3주 묵은 §2(10/17)",
        "pattern": r"desk_playbook §2가 스코어카드보다",
        "violate": {"docs/research/call_scorecard.md":
                    "# 콜 스코어카드\n\n## 콜 검증 2026-11-07 (R3 · 20회차)\n\n내용\n",
                    "docs/desk_playbook.md":
                    "# 플레이북\n\n## §2 캘리브레이션 교훈 (self-review가 주간 갱신 — 최신: 2026-10-17, 표본 1,295콜)\n\n내용\n"},
        "clean": {"docs/research/call_scorecard.md":
                  "# 콜 스코어카드\n\n## 콜 검증 2026-11-07 (R3 · 20회차)\n\n내용\n",
                  "docs/desk_playbook.md":
                  "# 플레이북\n\n## §2 캘리브레이션 교훈 (self-review가 주간 갱신 — 최신: 2026-11-07, 표본 1,472콜)\n\n내용\n"},
        "args": ("2026-11-07",),
    },

    {
        "name": "check_idea_inbox",
        "desc": "유니버스 밖 신규 아이디어가 7일 넘게 미판정이거나 보고서에서 그 섹션이 빠지면 잡는가",
        "why": "11/4 정훈 지적 — 쿠팡·앤트로픽 상장·양자주를 '우리 판단에 필요 없다'고 제목만 보고 걸렀다. "
               "실측해 보니 hunter.json 383편 중 보유·워치 밖 개별 종목이 걸린 영상이 극소수였고 데스크 정의도 "
               "전부 보유+워치였다(밖의 이름은 적히지도 판정되지도 않았다). 픽스처 = 10일 묵은 new 아이디어 + "
               "섹션 없는 11/5 보고서",
        "pattern": r"신규 아이디어 미판정|유니버스 밖」 섹션 누락",
        "violate": {"data/app/idea_inbox.json": json.dumps({"ideas": [
                        {"ticker": "IONQ", "status": "new", "first_seen": "2026-10-26", "sources": []}]}),
                    "docs/reports/report_v134_2026-11-05.md": "# v134\n\n## 보유 풀표\n"},
        "clean": {"data/app/idea_inbox.json": json.dumps({"ideas": [
                      {"ticker": "IONQ", "status": "rejected", "first_seen": "2026-10-26", "sources": [],
                       "note": "모멘텀"}]}),
                  "docs/reports/report_v134_2026-11-05.md":
                      "# v134\n\n## 🔭 유니버스 밖 — 신규 아이디어 수신함\n"},
        "args": ("docs/reports/report_v134_2026-11-05.md", "2026-11-05"),
    },

    {
        "name": "check_market_scan",
        "desc": "시장 전체 스캔이 8일 넘게 안 돌았거나 보고서에서 그 표가 빠지면 잡는가",
        "why": "11/5 정훈 — '시장 전체를 훑는 방법을 고안해서 해보자'. 11/4 수신함은 누가 말해 준 이름만 받았다. "
               "만든 도구가 안 불리면 다시 좁아진다(9/29 DORMANT). 픽스처 = 10일 묵은 스캔 + 표 없는 11/6 보고서",
        "pattern": r"시장 전체 스캔 \d+일 전|시장 전체 스캔」 표 누락",
        "violate": {"data/app/market_scan.json": json.dumps({"run_at": "2026-10-27T10:00+09:00", "markets": {}}),
                    "docs/reports/report_v135_2026-11-06.md": "# v135\n\n## 🔭 유니버스 밖\n"},
        "clean": {"data/app/market_scan.json": json.dumps({"run_at": "2026-11-05T10:00+09:00", "markets": {}}),
                  "docs/reports/report_v135_2026-11-06.md":
                      "# v135\n\n## 🔭 유니버스 밖\n### 🛰️ 시장 전체 스캔\n"},
        "args": ("docs/reports/report_v135_2026-11-06.md", "2026-11-06"),
    },

    {
        "name": "check_tranche_fill_ledger",
        "desc": "트랜치 원장에만 있는 체결(trades.jsonl에 행이 없는 매수)을 잡는가",
        "why": "10/31 R3 실사고 — 10/22 ANET 1주 $177 체결을 10/23 세션이 --us-execute로 정식 기록했는데 "
               "그 도구는 us_track.json에만 쓴다. trades.jsonl·portfolio.json에는 7일간 한 줄도 없었고 "
               "(10/29 토스 대조로 발견) 그동안 performance·shadow_bench·trades --realized가 없는 주식으로 "
               "돌았다. check_trade_ledger는 원장 '안의' 불일치를 보므로 행이 없으면 어긋날 것도 없다. "
               "픽스처 = 체결 원장이 그 티커를 모르는 트랜치 원장",
        "pattern": r"트랜치 원장에만 있는 체결",
        "violate": {"data/app/us_track.json": json.dumps({"cycle": {
                        "start": "2026-09-21", "n": 3,
                        "schedule": ["2026-09-21", "2026-10-21", "2026-11-23"],
                        "fills": [{"date": "2026-10-22", "session": "2026-10-22", "tranche": 2,
                                   "usd": 177.17, "ticker": "ANET", "budget": 366.87}]}}),
                    "data/app/trades.jsonl": json.dumps(
                        {"date": "2026-09-22", "ticker": "GOOGL", "side": "buy", "shares": 0.218685,
                         "price": 356.3115, "currency": "USD"}, ensure_ascii=False) + "\n"},
        "clean": {"data/app/us_track.json": json.dumps({"cycle": {
                      "start": "2026-09-21", "n": 3,
                      "schedule": ["2026-09-21", "2026-10-21", "2026-11-23"],
                      "fills": [{"date": "2026-10-22", "session": "2026-10-22", "tranche": 2,
                                 "usd": 177.17, "ticker": "ANET", "budget": 366.87}]}}),
                  "data/app/trades.jsonl": json.dumps(
                      {"date": "2026-10-22", "ticker": "ANET", "side": "buy", "shares": 1.0,
                       "price": 177.0, "currency": "USD"}, ensure_ascii=False) + "\n"},
        "args": ("2026-10-31",),
    },

    {
        "name": "check_desk_value_gate",
        "desc": "게이트일 이후 데스크 매매 누적 기여가 음수면 코어-위성 전환 안건을 띄우는가",
        "why": "9/30 d222 — 76일 데스크 매매 -2.83%p. 게이트가 조용히 안 뜨면 '시스템이 쓸모를 증명한다'는 "
               "약속이 산문으로 돌아간다. 픽스처 = 게이트일 다음 날. ★10/1 판정값이 **구독비 차감 순가치**로 바뀌었다 — "
               "violate = 매매 기여는 +0.8인데 구독비 3.3을 못 넘긴 원장(舊 gross 판정이면 통과하던 형태), "
               "clean = 구독비를 넘긴 원장",
        "pattern": r"d222 게이트 도달",
        "violate": {"data/app/desk_value_log.json": json.dumps({"gate_date": "2027-03-31", "months": {
            "2027-03": {"to": "2027-03-31", "desk_value_pct": 0.8, "system_cost_pct": 3.3,
                        "desk_value_net_pct": -2.5}}})},
        "clean": {"data/app/desk_value_log.json": json.dumps({"gate_date": "2027-03-31", "months": {
            "2027-03": {"to": "2027-03-31", "desk_value_pct": 4.1, "system_cost_pct": 3.3,
                        "desk_value_net_pct": 0.8}}})},
        "args": ("2027-04-01",),
    },

    {
        "name": "check_monthly_dca",
        "desc": "룰9 VOO 정액 적립이 이달 원장·오더북 어디에도 없으면 잡는가",
        "why": "9/21 발견 — 7/17·8/14는 집행됐는데 9월분은 흔적이 없었다. 룰9 원문의 "
               "'매 보고서가 당월 집행 여부 체크'는 산문 절차였고 코드 0줄이었다. "
               "타이밍 판단 없이 돈을 넣는 유일한 경로가 조용히 멈추면 현금은 계속 논다",
        "pattern": r"룰9 VOO 정액 적립",
        "violate": {"data/app/tasks.json": '{"orders": [{"id": "ord-voo-dca-rule", "status": "상시 룰"}]}',
                    "data/app/trades.jsonl": '// ledger\n{"date": "2026-08-14", "ticker": "VOO", "side": "buy", "shares": 0.1, "price": 715}\n'},
        "clean": {"data/app/tasks.json": '{"orders": [{"id": "ord-voo-dca-rule", "status": "상시 룰"}]}',
                  "data/app/trades.jsonl": '// ledger\n{"date": "2026-08-14", "ticker": "VOO", "side": "buy", "shares": 0.1, "price": 715}\n'
                                           '{"date": "2026-09-15", "ticker": "VOO", "side": "buy", "shares": 0.1, "price": 701}\n'},
        "args": ("2026-09-25",),
    },

    {
        "name": "check_watch_prose",
        "desc": "종목 산문(코멘트·목표·매수존)이 14일 넘게 안 바뀌면 잡는가 — as_of가 신선해도",
        "why": "9/22 실측 — 워치 11종의 산문이 8/19~21 그대로 한 달 방치됐다. 가격·as_of는 자동 갱신돼 "
               "겉보기엔 신선했고(as_of 9/20), 앱엔 한화오션에 다른 종목 가격(122.4만)·PLTR 여력 +42~53%"
               "(실제 +7.5%)가 떠 있었다. 픽스처 = as_of는 최신인데 산문 날짜만 낡은 그 형태",
        "pattern": r"종목 산문 \d+건이",
        "violate": {"data/app/stocks.json": json.dumps({"stocks": {}, "watchlist": {"PLTR": {
            "label": "팔란티어", "as_of": "2026-09-20 18:39", "target": "$185~200 (+42~53%)",
            "comment": "-0.59%(8/18) 특이재료 없음.", "issues": [{"date": "2026-08-20", "tag": "검증", "text": "x"}]}}},
            ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps({"stocks": {}, "watchlist": {"PLTR": {
            "label": "팔란티어", "as_of": "2026-09-20 18:39", "target": "컨센 $196.84(+7.5%)",
            "comment": "[9/22 갱신]", "prose_as_of": "2026-09-22",
            "issues": [{"date": "2026-08-20", "tag": "검증", "text": "x"}]}}}, ensure_ascii=False)},
        "args": ("2026-09-22",),
    },

    {
        "name": "check_watch_prose",
        "desc": "폐기된 룰(안전핀 해제·봉인현금)을 매수 조건처럼 적은 종목 산문을 잡는가",
        "why": "9/22 실측 — AMD 매수존 '매수 3조건 = ②안전핀 해제', 삼성바이오 '봉인현금 17만원'이 7/30·8/14 폐기 후 "
               "한 달 넘게 앱에 떠 있었다. check_repealed_rules는 docs만 보고 7,500 숫자를 요구해 두 겹으로 빠졌다. "
               "픽스처 = 그 AMD 문구 그대로('추격금지'의 '금지'가 넓은 허용 표식에 걸려 통과하던 형태)",
        "pattern": r"폐기된 룰을 현행 조건처럼",
        "violate": {"data/app/stocks.json": json.dumps({"stocks": {}, "watchlist": {"AMD": {
            "label": "AMD", "prose_as_of": "2026-09-22",
            "buy_zone": "추격금지. 매수 3조건 = ①8/4 실적 소화 ②안전핀 해제 ③$480~500 눌림"}}}, ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps({"stocks": {}, "watchlist": {"AMD": {
            "label": "AMD", "prose_as_of": "2026-09-22",
            "buy_zone": "추격 금지. 舊 '3조건(안전핀 해제 등)'은 폐기된 룰 기준이라 삭제"}}}, ensure_ascii=False)},
        "args": ("2026-09-22",),
    },

    {
        "name": "check_dead_alerts",
        "desc": "활성 알림 목록에 무효·폐기·체결완료 항목이 남아 있으면 잡는가",
        "why": "9/29 실측 — alerts 32건 중 13건이 죽은 항목이었고 2건은 매일 🔴발동 오탐으로 트리거 목록을 오염시켰다. "
               "픽스처 = 그 舊 8,000 트랜치 문구(⚪[폐기]) + cond=done 체결 기록",
        "pattern": r"활성 알림에 무효·폐기·체결완료 항목",
        "violate": {".claude/skills/portfolio-desk/portfolio.json": json.dumps({"alerts": [
            {"id": "⚪[폐기] 舊 2차 트랜치 8,000 (7/30 사다리로 대체)", "ticker": "^KS11", "cond": "below", "level": 8000},
            {"id": "삼성전자 1차 매수존", "ticker": "005930.KS", "cond": "done"}]}, ensure_ascii=False)},
        "clean": {".claude/skills/portfolio-desk/portfolio.json": json.dumps({"alerts": [
            {"id": "🚨TF 해제 조건① — 코스피 7,500 종가 회복", "ticker": "^KS11", "cond": "above", "level": 7500}],
            "alerts_archive": [{"id": "⚪[폐기] 舊 2차 트랜치 8,000", "cond": "below", "archived": "2026-09-29"}]},
            ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_lapsed_holds",
        "desc": "기한부 홀드의 만기가 지났는데 판정 기록이 없으면 잡는가",
        "why": "11/1 실측 — 두산로보 8/4 '3Q 매출 200억 미달이면 조건 없이 트림'이 10/29 충족됐는데 "
               "보고서 3회가 79,000 대기로 넘겼다. 조건이 note 산문에만 있었다 — 픽스처 = 만기 지난 양방향 트리거 홀드",
        "pattern": r"기한부 홀드 만기 \d+일 경과",
        "violate": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x-hold-1031", "label": "[홀드 확정·양방향 트리거] 테스트", "action": "홀드(조건부 트리거)",
             "status": "🟢 결정 완료", "expires": "2026-10-31"}]}, ensure_ascii=False)},
        "clean": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x-hold-1031", "label": "[홀드 확정·양방향 트리거] 테스트", "action": "홀드(조건부 트리거)",
             "status": "🟢 결정 완료", "expires": "2026-10-31", "resolved_note": "10/29 매출 200억 이상 — 홀드 유지"}]},
            ensure_ascii=False)},
        "args": (datetime.date(2026, 11, 2),),
    },

    {
        "name": "check_exit_rules",
        "desc": "정리 기준(룰8) 2/3 충족 종목에 매도 오더가 없으면 잡는가",
        "why": "11/19 d282 — 가격 % 룰 기각 후 이익전망·분기마진·룰2 3조건으로 정리를 정했다. 판정만 나오고 "
               "오더북에 안 올라가면 8/2·11/1 재현 — 픽스처 = NAVER형 2/3 정리 판정 + 매도 오더 없음",
        "pattern": r"정리 기준 \d/3 충족 — 매도 오더 없음",
        "violate": {
            "data/app/exit_rules.json": json.dumps({"date": "2026-11-19", "rows": [
                {"ticker": "035420.KS", "name": "NAVER", "verdict": "정리", "count": 2}]}, ensure_ascii=False),
            "data/app/tasks.json": json.dumps({"orders": [
                {"id": "o-x", "ticker": "035420.KS", "action": "매도", "status": "체결 — 11/5"}]}, ensure_ascii=False)},
        "clean": {
            "data/app/exit_rules.json": json.dumps({"date": "2026-11-19", "rows": [
                {"ticker": "035420.KS", "name": "NAVER", "verdict": "정리", "count": 2}]}, ensure_ascii=False),
            "data/app/tasks.json": json.dumps({"orders": [
                {"id": "o-x", "ticker": "035420.KS", "action": "매도",
                 "status": "계획 — 11/20 09:00 지정가 · 14:30 미체결이면 매수1호가 재주문"}]},
                ensure_ascii=False)},
        "args": (datetime.date(2026, 11, 20),),
    },

    {
        "name": "check_order_cards",
        "desc": "논지 카드 없는 신규 매수·사유 없는 매도를 잡는가",
        "why": "11/2 정훈 승인 — 조건이 산문에만 있으면 지나가도 아무도 안 본다(8/2·11/1 두산로보). 픽스처 = 카드 없는 신규 매수",
        "pattern": r"논지 카드 누락",
        "violate": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x", "ticker": "NVDA", "action": "매수", "status": "계획", "date": "2026-11-02"}]}, ensure_ascii=False)},
        "clean": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x", "ticker": "NVDA", "action": "매수", "status": "계획", "date": "2026-11-02", "thesis": "t",
             "target": "1", "invalidation": "i", "expires": "2027-01-01"}]}, ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_forecast_mech",
        "desc": "사람 판단의 단기 방향이 다시 들어오면 잡는가",
        "why": "11/2 첫 채점 — 주간 방향 25.0% vs 항상 상승 39.6%. 픽스처 = 화살표를 손으로 적은 범위",
        "pattern": r"사람 판단 단기 전망",
        "violate": {"data/app/stocks.json": json.dumps({"stocks": {"NVDA": {"forecast": {"week": {
            "low": 1, "high": 2, "dir": "↑", "note": "반등 예상"}}}}}, ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps({"stocks": {"NVDA": {"forecast": {"week": {
            "low": 1, "high": 2, "dir": "→", "note": "ATR 기계 범위"}}}}}, ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_forecast_ledger",
        "desc": "만기 지난 예측이 해소 없이 남으면 잡는가",
        "why": "11/2 — 채점되지 않는 예측은 교정되지 않는다. 픽스처 = 만기 10일 지난 미해소",
        "pattern": r"예측 만기 지나 미해소",
        "violate": {"data/research/forecast_ledger.jsonl": json.dumps({"id": "a", "date": "2026-11-02", "by": "2026-11-05",
            "category": "국장1M", "outcome": None}, ensure_ascii=False) + "\n"},
        "clean": {"data/research/forecast_ledger.jsonl": json.dumps({"id": "a", "date": "2026-11-02", "by": "2026-11-05",
            "category": "국장1M", "outcome": 1}, ensure_ascii=False) + "\n"},
        "args": (datetime.date(2026, 11, 15),),
    },

    {
        "name": "check_pre_report",
        "desc": "보고서 전 선행 작업이 미완인 채 다음 보고서가 나오면 잡는가",
        "why": "9/22 정훈 지시 — '다음 보고서 때 먼저 할 것'이 채팅 산문으로만 남으면 다음 세션이 못 본다. "
               "r2_brief가 맨 위에 띄워도 건너뛰고 보고서를 낼 수 있다 — 픽스처 = 9/22 추가 항목이 9/23 보고서 뒤에도 done=false",
        "pattern": r"보고서 전 선행 작업 \d+건",
        "violate": {"data/app/tasks.json": json.dumps({"pre_report": [
                        {"id": "pre-0922-1", "added": "2026-09-22", "done": False, "text": "워치 스코어 재채점"}]}, ensure_ascii=False),
                    "docs/reports/report_v98_2026-09-23.md": "# v98\n"},
        "clean": {"data/app/tasks.json": json.dumps({"pre_report": [
                      {"id": "pre-0922-1", "added": "2026-09-22", "done": True, "text": "워치 스코어 재채점",
                       "done_note": "v98에서 처리"}]}, ensure_ascii=False),
                  "docs/reports/report_v98_2026-09-23.md": "# v98\n"},
        "args": (98,),
    },

    {
        "name": "check_guru_consistency",
        "desc": "대가 서술의 첫 판정이 13F 팩트(action)와 어긋나면 잡는가",
        "why": "9/21 실사고 — 13F 재수집(9/17) 뒤 숫자는 Q2로 바뀌었는데 애크먼 행 문장은 Q1 것이 남아 "
               "META(+20.1% 증액)를 '트림', MSFT(+9.8% 증액)를 '신규 대규모'로 적고 있었다. "
               "픽스처 = 그 문장 그대로",
        "pattern": r"대가 서술이 13F 팩트와 어긋난다",
        "violate": {"data/app/guru_flows.json": json.dumps({"gurus": {"pershing": {"overlap_with_holdings": [
            {"ticker": "META", "action": "ADD", "our_takeaway": "[검증] 트림 — META도 대가 갈림(로엡 매수 vs 애크먼·테퍼 트림)."}]}}},
            ensure_ascii=False)},
        "clean": {"data/app/guru_flows.json": json.dumps({"gurus": {"pershing": {"overlap_with_holdings": [
            {"ticker": "META", "action": "ADD", "our_takeaway": "[검증·9/21 정정] +20.1% 증액(266.1만→319.6만주) — 테퍼도 같은 방향."}]}}},
            ensure_ascii=False)},
        "args": (),
    },

    {
        "name": "check_allocation_band",
        "desc": "\uad6d\ub0b4\uc8fc \ube44\uc911\uc774 \uc0c1\ud55c(22%)\uc744 \ub118\uc73c\uba74 \uc7a1\ub294\uac00 \u2014 \ud558\ud55c(\u820a 18%)\uc740 11/20 d284 \uc548 C\ub85c \ud3d0\uc9c0: 14%\ub294 \uae68\ub057\ud574\uc57c \ud55c\ub2e4",
        "why": "8/30 \uc2e0\uc124 \ub8f06. \uc774 \ub8f0\uc774 \uc0dd\uae30\uae30 \uc804\uae4c\uc9c0 \uad6d\ub0b4 28.7%\ub294 \ub204\uac00 \uc815\ud55c \uac12\uc774 \uc544\ub2c8\ub77c "
               "\uc6b0\uc5f0\ud788 \uadf8\ub807\uac8c \ub41c \uac12\uc774\uc5c8\ub2e4. \uadf8\ub7f0\ub370 \ub370\uc2a4\ud06c \uae30\uac04 \uc190\uc2e4\uc758 \uc2e4\uccb4\uac00 \uac70\uae30\uc600\ub2e4 \u2014 "
               "\uad6d\ub0b4 23.6%\u00d7\ucf54\uc2a4\ud53c -20.56% = -4.85%p. \uc704\ud5d8 \uae30\uc900\uc73c\ub85c\ub294 \ube44\uc911 28.7%\uac00 \ud3ec\ud2b8 \uc704\ud5d8\uc758 60.2%\ub97c \ub9cc\ub4e4\uc5c8\ub2e4",
        "pattern": r"\ubc30\ubd84 \uc0c1\ud55c \ucd08\uacfc",
        "violate": {'app/data.js': 'window.DATA = {"holdings": [{"label":"\\uc0bc\\uc131","ticker":"005930.KS","region":"kr","value_krw":30},{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":70}]};'},
        "clean": {'app/data.js': 'window.DATA = {"holdings": [{"label":"\\uc0bc\\uc131","ticker":"005930.KS","region":"kr","value_krw":14},{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":86}]};'},
        "args": (),
    },

    {
        "name": "check_allocation_band",
        "desc": "반도체 섹터 비중이 상한(35%)을 넘으면 잡는가 — 30%는 깨끗해야 한다",
        "why": "11/21 d285 신설. 종목 상한(18%)만 있고 섹터 상한이 없어 같은 테마가 여러 종목으로 쌓였다 — "
               "11/21 실측 반도체 4종 39.6%·AI 관련 약 71%. 검정 = sector_cap_test(49산업 1926~ · 채택 후보·크기 작음)",
        "pattern": "반도체 섹터 상한 초과",
        "violate": {'app/data.js': 'window.DATA = {"holdings": [{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":25},{"label":"MU","ticker":"MU","region":"us","value_krw":15},{"label":"VOO","ticker":"VOO","region":"us","value_krw":60}]};'},
        "clean": {'app/data.js': 'window.DATA = {"holdings": [{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":20},{"label":"MU","ticker":"MU","region":"us","value_krw":10},{"label":"VOO","ticker":"VOO","region":"us","value_krw":70}]};'},
        "args": (),
    },

    {
        "name": "check_allocation_band",
        "desc": "단일종목이 상한(18%)을 넘으면 잡는가 — VOO는 코어라 세지 않고, 17%는 깨끗해야 한다",
        "why": "11/28 실측. NVDA가 한 주 +19.9%로 17.9%→19.2%가 돼 d284 ⓓ 상한을 넘었는데 아무도 안 알렸다 — "
               "us_standing의 US_NAME_CAP은 **살 때만** 보므로 '가격이 올려서 넘는' 경로엔 눈이 없었다. "
               "11/21 scorecard §7-3이 같은 결손을 제안으로 적어 둔 것의 이행",
        "pattern": "단일종목 상한 초과",
        "violate": {'app/data.js': 'window.DATA = {"holdings": [{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":19},{"label":"ORCL","ticker":"ORCL","region":"us","value_krw":81}]};'},
        "clean": {'app/data.js': 'window.DATA = {"holdings": [{"label":"VOO","ticker":"VOO","region":"us","value_krw":70},{"label":"NVDA","ticker":"NVDA","region":"us","value_krw":17},{"label":"ORCL","ticker":"ORCL","region":"us","value_krw":13}]};'},
        "args": (),
    },

    {
        "name": "check_star_prob_monotonic",
        "desc": "별점→확신확률 매핑이 비단조면 잡는가",
        "why": "8/22 재보정이 ⭐2를 0.32→0.50으로 올려 ⭐2(0.50) > ⭐3(0.45)의 비단조를 만들었다. "
               "근거였던 '⭐2 실측 상승 62%'의 정체는 8/29 star_validate ③횡단면에서 "
               "**NAVER 단일 종목(+22.2%·n33)의 낙폭과대 반등**으로 드러났다 = 오염 표본. "
               "그리고 그 비단조 매핑 위에서 나온 Brier 0.249를 PM이 '별점은 동전던지기'로 "
               "인용했다(8/29). 순서 척도 위의 proper scoring rule은 단조성이 전제다",
        "pattern": r"STAR_PROB 비단조",
        "violate": {".claude/skills/portfolio-desk/scripts/score_calls.py":
            "STAR_PROB = {5: 0.65, 4: 0.60, 3: 0.45, 2: 0.50, 1: 0.17}\n"},
        "clean": {".claude/skills/portfolio-desk/scripts/score_calls.py":
            "STAR_PROB = {5: 0.65, 4: 0.60, 3: 0.45, 2: 0.38, 1: 0.17}\n"},
        "args": (),
    },

    {
        "name": "check_report_provenance",
        "desc": "v104 이상 보고서 머리에 '생성 조건' 줄(6필드)이 없거나 필드가 빠지면 잡는가",
        "why": "9/30 시스템 평가 F — 판단의 출처(대화형/무인·토스 대조·데스크 수·시세 시각)가 산문 '> 작성:'에 "
               "형식 없이 섞여 사후 채점에서 기계로 못 가른다. 픽스처 = v103까지의 '> 작성:' 산문 형태",
        "pattern": r"생성 조건",
        "violate": {"docs/reports/report_v104_2026-10-01.md":
            "# 정훈 PORTFOLIO DESK · v104 · 2026-10-01\n> 작성: 대화형 · 토스 대조 09:10\n\nSTATE SNAPSHOT\n"},
        "clean": {"docs/reports/report_v104_2026-10-01.md":
            "# 정훈 PORTFOLIO DESK · v104 · 2026-10-01\n> 생성 조건: 모드 대화형 · 모델 Opus 5.5 · 시세 09:05 KST 기준 · "
            "토스 대조 09:10 · 데스크 8/9 · prep 없음\n\nSTATE SNAPSHOT\n"},
        "args": ("docs/reports/report_v104_2026-10-01.md",),
    },

    {
        "name": "check_price_grounding",
        "desc": "풀표 현재가가 관측 시세(history·quotes)와 ±3% 밖이면 잡는가",
        "why": "9/30 외부 리서치 — AI 보고 수익 41만원 vs 실제 7.7만원(유튜브 실험), Vibe-Trading grounding gate. "
               "우리 가드는 표의 현재가 자체를 도구 출력과 대조한 적이 없었다",
        "pattern": r"관측 시세와",
        "violate": {"docs/reports/report_v200_2026-09-30.md":
                        "| 종목 | 현재가(당일) | ⭐ |\n|---|---|---|\n| **NVDA** | $272.21(-0.72%) | ⭐4 |\n",
                    "data/history/NVDA.csv": "date,close\n2026-09-28,228.0\n2026-09-29,227.21\n"},
        "clean": {"docs/reports/report_v200_2026-09-30.md":
                      "| 종목 | 현재가(당일) | ⭐ |\n|---|---|---|\n| **NVDA** | $227.21(-0.72%) | ⭐4 |\n",
                  "data/history/NVDA.csv": "date,close\n2026-09-28,228.0\n2026-09-29,227.21\n"},
        "args": ("docs/reports/report_v200_2026-09-30.md",),
    },

    {
        "name": "check_verdict_grounding",
        "desc": "[정정]이 확정 사실이 아니라 경쟁 전망(설문·컨센서스)에만 기대면 잡는가",
        "why": "8/27 실사고 — 경제사냥꾼의 금통위 인상 전망을 채권전문가 설문(80% 동결)을 "
               "근거로 [정정] 처리했는데 그날 오후 한은이 실제로 3.00%로 인상했다. "
               "컨센서스는 사실이 아니다. 같은 오류가 6/22·6/24·7/2·7/3·7/6·8/1에도 있었고 "
               "**가드가 없어 4개월간 그대로 재발**했다",
        "pattern": r"대립·미결|전망·설문에만|아직 오지 않은 날짜",
        "violate": {RPT:
            "STATE SNAPSHOT\n\n경제사냥꾼은 한은 금통위가 인상을 전망한다고 했다.\n"
            "그러나 채권전문가 설문은 80%가 동결을 예상하므로 배치된다 — **[정정]**.\n"},
        "clean": {RPT:
            "STATE SNAPSHOT\n\n한은 금통위가 2.75%→3.00% 인상을 의결했다(6인 찬성). "
            "채널 방향이 맞았고 내 설문 근거가 빗나갔다 — **[정정]** 철회.\n"},
        "args": (RPT,),
    },
    {
        "name": "check_magnitude_sanity",
        "desc": "bp/%p 변동폭을 절대수준 없이 쓰면 잡는가",
        "why": "7/28 실사고 — 엔비디아 CDS를 '4~5%p 상승'으로 적었으나 실제는 +14bp→82bp로 "
               "**크기가 30배 과장**됐다. %(변화율)과 %p(절대폭) 혼동. "
               "단위·자릿수 오류는 영구교정 최다(16건·5/7~8/23 상시 재발)인데 가드가 없었다",
        "pattern": r"절대수준 병기 없음|자릿수 sanity|형식\(LOI",
        "violate": {RPT: "STATE SNAPSHOT\n\n엔비디아 CDS가 4~5%p 상승했다.\n"},
        "clean": {RPT: "STATE SNAPSHOT\n\n엔비디아 CDS는 +14bp 상승해 82bp가 됐다(5년물).\n"},
        "args": (RPT,),
    },
    {
        "name": "check_primary_source",
        "desc": "큰 계약 금액이 1차 출처 표지 없이 서술되면 잡는가",
        "why": "7/29 CXMT·7/26 SK 사고의 구조 — 2차 매체는 합계와 단독, 그룹과 계열사를 섞는다. "
               "큰 숫자일수록 회사 공식 뉴스룸·공시 원문까지 내려가야 한다",
        "pattern": r"1차 출처 표지 없음",
        "violate": {RPT:
            "STATE SNAPSHOT\n\nSK하이닉스-엔비디아 $7,500억 5년 HBM 공급계약 보도가 나왔다.\n"},
        "clean": {RPT:
            "STATE SNAPSHOT\n\nSK그룹-엔비디아 $5,000억+ LOI다. 회사 공식 뉴스룸 원문으로 확인했다.\n"},
        "args": (RPT,),
    },
    {
        "name": "check_repealed_rules",
        "desc": "폐기된 룰(7,500 안전핀)이 정본에 살아 있으면 잡는가",
        "why": "8/23 실사고 — 7주간 초록불인 채 세 군데에 현행처럼 살아 있었다",
        "pattern": r"7[,.]?500|안전핀|폐기",
        "violate": {"CLAUDE.md": VIOLATING_CLAUDE},
        "clean": {"CLAUDE.md": SAFE_CLAUDE},
        "args": (),
    },
    {
        "name": "check_repealed_rules",
        "desc": "폐기된 룰1 낙폭 사다리(D0~D4 해금·재잠금)가 정본에 현행처럼 남으면 잡는가",
        "why": "10/1 d223 — 룰을 6개월 균등 분할로 바꾼 날 정본 8개 파일 44줄이 舊 사다리를 현행으로 적고 있었다",
        "pattern": r"낙폭 사다리",
        "violate": {"CLAUDE.md": "## 리스크 룰\n1. 매수 = 낙폭 사다리. D1 -25%: 15% 해금, 회복하면 재잠금.\n"},
        "clean": {"CLAUDE.md": "## 리스크 룰\n1. 매수 = 원화 6개월 균등 분할. 舊 낙폭 사다리(D1 -25% 해금)는 10/1 폐기.\n"},
        "args": (),
    },
    {
        "name": "check_versions",
        "desc": "정본(stocks.json)이 옛 보고서를 가리키면 stale로 잡는가",
        "why": "정본 stale은 앱·데스크가 옛 상태로 판단하게 만든다",
        "pattern": r"stale|source_report",
        "violate": {
            "docs/reports/report_v83_2026-08-24.md": "# v83\n",
            "data/app/stocks.json": json.dumps({"source_report": "report_v80_2026-08-21.md"}),
        },
        "clean": {
            "docs/reports/report_v83_2026-08-24.md": "# v83\n",
            "data/app/stocks.json": json.dumps({"source_report": "report_v83_2026-08-24.md"}),
        },
        "args": (83,),
    },
    {
        "name": "check_claude_map",
        "desc": "CLAUDE.md '보유 N종목' 지도가 HOLDINGS 정본과 어긋나면 잡는가",
        "why": "11/21 R3 적발 — 11/10 MSFT·11/13 ANET·11/20 국내 3종·TSLA 정리가 HOLDINGS엔 "
               "반영됐는데 CLAUDE.md는 '보유 13종목(…MSFT·ANET·두산로보·현대차·NAVER)'로 굳어 있었다. "
               "check_versions는 보고서 번호만 봐서 이 지도 stale을 못 봤고, 새 세션이 없는 종목을 "
               "보유로 읽고 출발했다. 숫자·이름 두 축을 본다(숫자만 고치는 절반 수정이 통과하지 않게)",
        "pattern": r"HOLDINGS 정본|현재 보유로 남아",
        "violate": {
            "CLAUDE.md": "# map\n- **보유 13종목**(국내 5: 삼성·LG전자·두산로보·현대차·NAVER / "
                         "미국 8: NVDA·MU·VOO·MSFT·AVGO·GOOGL·ORCL·ANET).\n",
        },
        "clean": {
            "CLAUDE.md": "# map\n- **보유 9종목**(국내 2: 삼성전자·LG전자 / "
                         "미국 7: NVDA·VOO·GOOGL·ORCL·AVGO·SPCX·MU) — 정본 = HOLDINGS.\n",
        },
        "args": (),
        # ★[12/8] clean 문서의 '9종목'과 짝인 명단을 고정(실보유 수가 바뀌어도 안 깨진다)
        "patch": {"HOLDINGS": {t: [t] for t in ("005930.KS", "066570.KS", "NVDA", "VOO", "GOOGL",
                                                "ORCL", "AVGO", "SPCX", "MU")}},
    },
    {
        "name": "check_low_star_action",
        "desc": "⭐2 이하 보유가 '관망'으로 방치되면 잡는가",
        "why": "8/2 실사고 — 보고서 산문엔 트림이 8~9회 등장했는데 orders 등록은 0회였고, "
               "7주 손실의 68.7%가 그 두 종목(⭐2)에서 났다",
        "pattern": r"무결정 방치|관망",
        "violate": {
            "data/app/stocks.json": json.dumps(
                {"stocks": {"005380.KS": {"stars": 2, "trim": "관망"}}}, ensure_ascii=False),
            "data/app/tasks.json": json.dumps({"orders": []}),
        },
        "clean": {
            "data/app/stocks.json": json.dumps(
                {"stocks": {"005380.KS": {"stars": 2, "trim": "470,000원 1주 트림 지정가"}}},
                ensure_ascii=False),
            "data/app/tasks.json": json.dumps({"orders": [{"ticker": "005380.KS"}]}),
        },
        "args": (),
    },
    {
        "name": "check_kr_price_band",
        "desc": "국내 지정가가 당일 가격제한폭(±30%)을 넘으면 잡는가",
        "why": "8/12 실사고 — LG전자 익절 지정가 240,000원이 상한가 236,000원(전일종가 181,700×1.3)을 "
               "초과해 주문 자체가 접수 거부됐다. 판단은 맞았는데 물리적 접수 가능성을 아무도 안 봤다",
        "pattern": r"제한폭|상한|밴드|price_band|접수",
        "violate": {
            "data/history/066570.KS.csv": HIST_LG,
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "066570.KS", "price": 240000,
                             "action": "트림 지정가", "status": "대기"}]}, ensure_ascii=False),
        },
        "clean": {
            "data/history/066570.KS.csv": HIST_LG,
            "data/app/tasks.json": json.dumps(
                # ⚠️ clean 가격은 **정규장 ±30%와 시간외 ±10%를 둘 다** 통과해야 한다.
                #   230,000원으로 잡았다가 시간외 밴드(181,700×1.1=199,870) 초과로 정당한 WARN이
                #   떠서 '오탐'으로 오판했다 — 또 픽스처 문제였다(8/24 세 번째).
                {"orders": [{"ticker": "066570.KS", "price": 195000,
                             "action": "트림 지정가", "status": "대기"}]}, ensure_ascii=False),
        },
        "args": (),
    },
    {
        "name": "check_kr_price_band",
        "desc": "마감 후엔 오늘 종가로 다음 세션 밴드를 잡는가 (일봉 캐시가 하루 늦어도)",
        "why": "9/22 실사고 — 22:01 order_check가 현대차 470,000 미등록을 '상한 466,500, 기준 9/21 종가'로 "
               "판정했다. 9/22 종가 360,500이 quotes.jsonl에 있었는데 기준가를 history 캐시(9/21에서 멈춤)에서만 "
               "찾았다. 하루 낡은 기준가는 거부될 주문을 통과시킨다 — 픽스처 = 캐시가 9/18에 멈춘 상태에서 "
               "9/21 종가(359,000)가 내려 상한이 474,500→466,500으로 좁아진 날",
        # 시각을 고정한다(args) — 기준가 선택이 시각 의존이라 '지금'으로 돌리면 자기부패 픽스처가 된다
        "pattern": r"상한가 466,500원\(2026-09-22 세션 · 기준가 359,000원 @2026-09-21",
        "violate": {
            "data/history/005380.KS.csv": "date,close\n2026-09-18,365000.0\n",
            "data/timeseries/quotes.jsonl": json.dumps(
                {"date": "2026-09-21", "ts": "2026-09-21T16:25:27+09:00", "symbol": "005380.KS",
                 "price": 359000.0}) + "\n",
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "005380.KS", "price": 470000,
                             "action": "트림 매도 지정가", "status": "매일 등록"}]}, ensure_ascii=False),
        },
        "clean": {
            "data/history/005380.KS.csv": "date,close\n2026-09-18,365000.0\n",
            "data/timeseries/quotes.jsonl": json.dumps(
                {"date": "2026-09-21", "ts": "2026-09-21T16:25:27+09:00", "symbol": "005380.KS",
                 "price": 359000.0}) + "\n",
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "005380.KS", "price": 466500,
                             "action": "트림 매도 지정가", "status": "매일 등록"}]}, ensure_ascii=False),
        },
        "args": (datetime.datetime(2026, 9, 21, 22, 0,
                                   tzinfo=datetime.timezone(datetime.timedelta(hours=9))),),
    },
    {
        "name": "check_order_feasibility",
        "desc": "국내 오더에 분수주가 들어가면 잡는가 (토스는 국내 분수주 미지원)",
        "why": "8/1 실사고 — AAPL 25% 트림을 지정가로 적었는데 0.2556주라 분수주 지정가가 원천 불가였다. "
               "국내는 분수주 자체가 미지원이라 1주 미만 계획은 성립조차 안 한다(6/21 교정)",
        "pattern": r"실행불가|분수주|정수 1주",
        "violate": {
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "005930.KS", "shares": 0.4,
                             "action": "매수 지정가", "status": "대기"}]}, ensure_ascii=False),
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                # ⚠️ portfolio.json의 holdings는 **지역별 dict**다({"kr":[...], "us":[...]}).
                #   리스트로 줬다가 AttributeError로 죽어 "못 잡는다"로 오판했다 — 픽스처 문제였다.
                {"holdings": {"kr": [{"ticker": "005930.KS", "shares": 1}]}}, ensure_ascii=False),
        },
        "clean": {
            "data/app/tasks.json": json.dumps(
                {"orders": [{"ticker": "005930.KS", "shares": 1,
                             "action": "매수 지정가", "status": "대기"}]}, ensure_ascii=False),
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                {"holdings": {"kr": [{"ticker": "005930.KS", "shares": 1}]}}, ensure_ascii=False),
        },
        "args": (),
    },
    {
        "name": "check_desk_output_items",
        "desc": "리스크 데스크 Return format 항목이 보고서 산출물에 없으면 잡는가",
        "why": "8/25 실사고 — 8/24 23:30에 손익비를 risk-desk에 배선했는데 17시간 뒤 돌아간 R2(v84)가 "
               "그 항목만 빠뜨렸다. 같은 Task의 --reconcile은 보고했으니 스폰은 됐다. "
               "wiring_audit은 '지시층에 텍스트가 있다'까지만 본다 — 배선→실행→**산출**의 마지막 칸이 비어 있었다",
        "pattern": r"산출 누락",
        "violate": {
            ".claude/agents/risk-desk.md": RISK_SPEC,
            "docs/reports/report_v99_2026-08-25.md": "# v99\n\n## 9. 리스크 데스크\n- 트리거 상태: D1 해금\n",
        },
        "clean": {
            ".claude/agents/risk-desk.md": RISK_SPEC,
            "docs/reports/report_v99_2026-08-25.md":
                "# v99\n\n## 9. 리스크 데스크\n- 트리거 상태: D1 해금\n- ⚖️ 손익비 1.13\n",
        },
        "args": ("docs/reports/report_v99_2026-08-25.md",),
    },
    {
        "name": "check_rate_gauge",
        "desc": "d217 금리 계기판(실질금리·10Y·FOMC 확률)이 보고서에서 빠지면 잡는가",
        "why": "9/28 코스피 -2.70%의 1차 원인이 美 10Y였는데 게이트·하드플로어 어느 것도 금리를 안 본다. "
               "d217로 매크로 표 고정 항목을 정했지만 산문 약속은 지켜지지 않는다(8/27 오류감사)",
        "pattern": r"금리 계기판 항목 누락",
        "violate": {
            "docs/reports/report_v103_2026-09-29.md": "# v103\n\n## 매크로\n| 10Y | 5.18% |\n",
        },
        "clean": {
            "docs/reports/report_v103_2026-09-29.md":
                "# v103\n\n## 매크로\n| 10Y | 5.18% |\n| 실질금리(TIPS 10Y) | 2.85% |\n"
                "| 10/28 FOMC 인상 확률 | 73% |\n",
        },
        "args": ("docs/reports/report_v103_2026-09-29.md",),
    },

    {
        "name": "check_tech_column",
        "desc": "풀표에 기술 컬럼(MA50/MA200·스테이지)이 없을 때 잡는가",
        "why": "10/6 실사고 — chart_read.py는 7/21부터 있었고 데스크 Tasks·SKILL \u00a70-7에 배선돼 "
               "있었는데 보고서 풀표에 **자리가 없어서 2개월 반 동안 본문에 한 번도 실리지 않았다** "
               "(정훈 지적 '이동평균선 만들었잖아 사용 안 하더라'). 배선 감사는 '불린다'까지만 보고 "
               "'실렸다'는 못 본다 \u2014 자리가 없는 산출물은 안 읽힌다. ★[10/10 R3] 이 가드는 "
               "신설 직후부터 미등록이었다 = 사고 직후 만든 가드의 진위를 확인하지 않은 형태",
        "pattern": "풀표 기술 컬럼 누락",
        "violate": {
            "docs/reports/report_v109_2026-10-07.md":
                "# v109\n\n| 종목 | 현재가 | 목표 | ⭐별점 | 스코어 | 근거 |\n"
                "|---|---|---|---|---|---|\n| NVDA | 229.3 | 299 | ⭐4 | 78 | AI |\n",
        },
        "clean": {
            "docs/reports/report_v109_2026-10-07.md":
                "# v109\n\n| 종목 | 현재가 | 목표 | ⭐별점 | 스코어 | 기술(MA50/MA200·스테이지) | 근거 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| NVDA | 229.3 | 299 | ⭐4 | 78 | MA50 위·MA200 위·2단계 | AI |\n",
        },
        "args": ("docs/reports/report_v109_2026-10-07.md",),
    },
    {
        "name": "check_financials",
        "desc": "재무 티커의 상장시장 접미사가 보유 정본과 다를 때 잡는가",
        "why": "7/30 실사고 — financials가 454910.**KQ**(코스닥의 남의 종목)를 담고 있었는데 "
               "6자리 코드만 대조해 통과해서 '커버리지 14/14'가 보유와 무관한 기록을 세고 있었다. "
               "에러가 없고 숫자만 맞으니 사람 눈엔 정상으로 보이는 형태이고, CLAUDE.md 교훈"
               "('접미사가 다르면 다른 회사다')의 기계판이다. ★[10/3 R3] 이 가드는 재무제표 "
               "2개월 0건 사고 때문에 생긴 가드인데도 미등록 15개 중 하나였다 = 초록불의 진위를 "
               "한 번도 확인받은 적이 없었다",
        "pattern": r"\uc811\ubbf8\uc0ac \ubd88\uc77c\uce58",
        # ★[11/21] 고정 티커(454910) 픽스처는 두산로보 정리(11/20) 뒤 보유와 무관해져 위반을 못 심었다
        #   → 현재 HOLDINGS에서 국내 종목 하나를 골라 접미사만 바꾼다(보유가 바뀌어도 무력해지지 않는다).
        "violate": {"data/app/financials.json": json.dumps(_FIN_DOC(bad_suffix=True))},
        "clean":   {"data/app/financials.json": json.dumps(_FIN_DOC())},
        "args": (),
        "patch": {"HOLDINGS": _FIN_HOLDINGS()},
    },

    # ════════════════════════════════════════════════════════════════════════════
    # ★[2026-10-12 정훈 지시 "가드 커버리지 미등록 15개도 채워줘"] 미등록 15개 일괄 등록.
    #   등록하면서 드러난 것: 15개 중 **3개는 위반을 심을 수조차 없는 구조**였다 —
    #   check_high_low_claims(보고서를 cwd 상대경로로 읽음) · check_split_scale(financials 경로가
    #   split_guard 모듈 상수) · check_setups(hunter/tasks 경로가 setup_schema 모듈 상수).
    #   8/24 check_kr_price_band와 같은 클래스(ROOT 밖을 읽으면 '검사한 척'이 된다) → 셋 다 ROOT 기준으로 교정.
    # ════════════════════════════════════════════════════════════════════════════
    {
        "name": "check_stocks",
        "desc": "보유 종목이 stocks.json에서 빠지면 잡는가",
        "why": "6/18·6/20 정훈 2회 지적 — 보유 전종목 풀표가 축소·생략됐다. 이 체크가 풀표 완결성의 "
               "1번 게이트인데 신설 이래 한 번도 위반을 심어 본 적이 없었다",
        "pattern": "보유종목 누락",
        "violate": {"data/app/stocks.json": json.dumps(_STOCKS_DOC(drop="NVDA"), ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps(_STOCKS_DOC(), ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_stocks",
        "desc": "별점·매수존 같은 풀표 컬럼이 비면 잡는가",
        "why": "6/20 재지적 — '왜 내 주식 별점·매수매도 안 보여주냐'. 종목은 있는데 컬럼이 빈 경우",
        "pattern": "컬럼 비어있음",
        "violate": {"data/app/stocks.json": json.dumps(_STOCKS_DOC(blank=("NVDA", "buy_zone")), ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps(_STOCKS_DOC(), ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_report",
        "desc": "보고서에 STATE SNAPSHOT 블록이 없으면 잡는가",
        "why": "STATE SNAPSHOT은 다음 세션이 직전 상태를 복원하는 유일한 블록이다(세션 시작 1단계). "
               "빠지면 다음 세션이 옛 상태로 시작한다",
        "pattern": "STATE SNAPSHOT 블록 없음",
        "violate": {RPT: "# v99\n\n본문만 있고 스냅샷이 없다.\n"},
        "clean": {RPT: "# v99\n\n## STATE SNAPSHOT\n- 총자산 1\n"},
        "args": (RPT,),
    },
    {
        "name": "check_consistency",
        "desc": "portfolio.json 보유가 stocks.json에 없으면 잡는가",
        "why": "portfolio.json은 원가·알림의 기계 정본, stocks.json은 앱 정본이다. 한쪽만 고치면 "
               "수익률·트리거가 다른 종목 집합을 본다(9/23 AAPL·META 매도 때 두 파일을 따로 고쳤다)",
        "pattern": "stocks 누락",
        "violate": {
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                {"holdings": {"kr": [], "us": [{"ticker": "NVDA", "cost": 100}, {"ticker": "MSFT", "cost": 100}]},
                 "watchlist": []}),
            "data/app/stocks.json": json.dumps({"stocks": {"NVDA": {}}, "watchlist": {}}),
        },
        "clean": {
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                {"holdings": {"kr": [], "us": [{"ticker": "NVDA", "cost": 100}, {"ticker": "MSFT", "cost": 100}]},
                 "watchlist": []}),
            "data/app/stocks.json": json.dumps({"stocks": {"NVDA": {}, "MSFT": {}}, "watchlist": {}}),
        },
        "args": (),
    },
    {
        "name": "check_hunter",
        "desc": "영상 요약(summary)이 비면 잡는가",
        "why": "7/3~7/4 실사고 — latest_videos에 요약이 없어 앱 상세가 '—' 빈칸으로 나갔다",
        "pattern": r"요약\(summary\) 없음",
        "violate": {"data/app/hunter.json": json.dumps(
            {"latest_videos": [{"title": "영상A", "date": _TODAY_KST}]}, ensure_ascii=False)},
        "clean": {"data/app/hunter.json": json.dumps(
            {"latest_videos": [{"title": "영상A", "date": _TODAY_KST, "summary": "요약"}]}, ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_hunter",
        "desc": "아카이브 tickers가 리스트가 아니면 잡는가 (앱 화면 크래시)",
        "why": "7/4 실사고 — tickers가 문자열이라 앱 renderArchive가 forEach에서 죽어 화면 전체가 "
               "'데이터 로딩 중'에서 멈췄다",
        "pattern": "tickers 비리스트",
        "violate": {
            "data/app/hunter.json": json.dumps({"latest_videos": []}),
            "data/app/hunter_archive.json": json.dumps(
                {"videos": [{"title": "영상A", "date": _TODAY_KST, "tickers": "NVDA"}]}, ensure_ascii=False),
        },
        "clean": {
            "data/app/hunter.json": json.dumps({"latest_videos": []}),
            "data/app/hunter_archive.json": json.dumps(
                {"videos": [{"title": "영상A", "date": _TODAY_KST, "tickers": ["NVDA"]}]}, ensure_ascii=False),
        },
        "args": (),
    },
    {
        "name": "check_feeds",
        "desc": "외부 채널 영상 요약이 비면 잡는가",
        "why": "7/7 신설 — 수페TV·지식인사이드 피드. check_hunter와 같은 빈칸 사고의 채널 확장분",
        "pattern": "summary 없음 — 앱 빈칸",
        "violate": {"data/app/feeds.json": json.dumps(
            {"channels": {"supe": {"name": "수페TV", "latest_videos": [{"title": "영상B", "tickers": []}]}}},
            ensure_ascii=False)},
        "clean": {"data/app/feeds.json": json.dumps(
            {"channels": {"supe": {"name": "수페TV",
                                   "latest_videos": [{"title": "영상B", "tickers": [], "summary": "요약"}]}}},
            ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_guru",
        "desc": "13F 액션값이 규격 밖이면 잡는가",
        "why": "9/21 check_guru_consistency 사고(대가 서술이 13F 팩트와 반대)의 상류 — 액션값이 "
               "NEW/ADD/TRIM/EXIT/HOLD 밖이면 그 대조 자체가 성립하지 않는다",
        "pattern": "액션값 이상",
        "violate": {"data/app/guru_flows.json": json.dumps(
            {"updated": _TODAY_KST, "gurus": {"buffett": {
                "name": "Buffett", "quarter": "2026Q2", "overlap_with_holdings": [],
                "moves": [{"issuer": "APPLE", "action": "BUYMORE"}]}}})},
        "clean": {"data/app/guru_flows.json": json.dumps(
            {"updated": _TODAY_KST, "gurus": {"buffett": {
                "name": "Buffett", "quarter": "2026Q2", "overlap_with_holdings": [],
                "moves": [{"issuer": "APPLE", "action": "TRIM"}]}}})},
        "args": (),
    },
    {
        "name": "check_high_low_claims",
        "desc": "52주 고가보다 한참 아래인데 '신고가'라고 쓰면 잡는가",
        "why": "8/12 실사고 — v73이 LG전자 '52주 신고가'를 3곳에 실었는데 실제는 고가 대비 -47.8%였다. "
               "★[10/12] 이 가드는 보고서를 **cwd 상대경로**로 읽고 있어 레포 밖에서 돌리면 조용히 "
               "건너뛰었다(주입 불가 = 검증 불가) → ROOT 기준으로 교정하며 등록",
        "pattern": "신고가 주장 오류",
        "violate": {
            RPT: "# v99\n\n- 삼성전자 52주 신고가 경신\n",
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                {"holdings": {"kr": [{"label": "삼성전자", "ticker": "005930.KS"}], "us": []}, "watchlist": []},
                ensure_ascii=False),
            "data/history/005930.KS.csv": _HIST_CSV(peak=400000, last=250000),
        },
        "clean": {
            RPT: "# v99\n\n- 삼성전자 52주 신고가 경신\n",
            ".claude/skills/portfolio-desk/portfolio.json": json.dumps(
                {"holdings": {"kr": [{"label": "삼성전자", "ticker": "005930.KS"}], "us": []}, "watchlist": []},
                ensure_ascii=False),
            "data/history/005930.KS.csv": _HIST_CSV(peak=400000, last=400000),
        },
        "args": (),
    },
    {
        "name": "check_score_basis",
        "desc": "스코어가 펀더 서브스코어와 밴드를 바꿀 만큼 벌어졌는데 근거가 없으면 잡는가",
        "why": "7/30 실사고 — NAVER를 ⭐4로 먼저 올리고 스코어를 밴드 하한 70에 사후로 맞췄다. "
               "8/7 실측 보유 14종 중 6종이 괴리 10p 이상",
        "pattern": "score_rationale 필수",
        "violate": {
            "data/app/stocks.json": json.dumps({"stocks": {"NVDA": {"score": 80, "fund_subscore": 40.0}}}),
            "data/app/financials.json": json.dumps({"stocks": {"NVDA": {"fund_subscore": 40.0}}}),
        },
        "clean": {
            "data/app/stocks.json": json.dumps({"stocks": {"NVDA": {"score": 80, "fund_subscore": 78.0}}}),
            "data/app/financials.json": json.dumps({"stocks": {"NVDA": {"fund_subscore": 78.0}}}),
        },
        "args": (),
    },
    {
        "name": "check_score_basis",
        "desc": "stocks.json의 펀더 서브스코어 사본이 financials.json과 어긋나면 잡는가",
        "why": "8/7 실사고 — 손으로 복사한 사본이 낡아 ORCL 68.8→54.3·ANET 72.1→86.9로 둘 다 14.5p "
               "어긋난 채 괴리 검사를 통과했다(없는 괴리가 보이고 있는 괴리가 숨었다)",
        "pattern": "stale\\) — financials.py 실행 후",
        "violate": {
            "data/app/stocks.json": json.dumps({"stocks": {"ORCL": {"score": 60, "fund_subscore": 68.8}}}),
            "data/app/financials.json": json.dumps({"stocks": {"ORCL": {"fund_subscore": 54.3}}}),
        },
        "clean": {
            "data/app/stocks.json": json.dumps({"stocks": {"ORCL": {"score": 60, "fund_subscore": 54.3}}}),
            "data/app/financials.json": json.dumps({"stocks": {"ORCL": {"fund_subscore": 54.3}}}),
        },
        "args": (),
    },
    {
        "name": "check_score_basis",
        "desc": "**워치** 종목의 펀더 서브스코어 사본이 낡으면 잡는가(보유만 보던 사각)",
        "why": "12/5 실사고 — 주간 `financials --with-peers --save` 뒤 워치 4종이 조용히 낡았다"
               "(KT&G 46.7→69.6 = 22.9p · SK하이닉스 93.0→86.0 · 한국조선해양 81.1→78.7 · TSM 90.2→89.8). "
               "0단계 루프가 d['stocks']만 돌아 워치 사본은 구조적으로 안 봤다 — 9/14 check_watch_calls와 같은 클래스",
        "pattern": "\\[워치\\] 033780.KS: fund_subscore",
        "violate": {
            "data/app/stocks.json": json.dumps({"stocks": {},
                                                "watchlist": {"033780.KS": {"score": 60, "fund_subscore": 46.7}}}),
            "data/app/financials.json": json.dumps({"stocks": {"033780.KS": {"fund_subscore": 69.6}}}),
        },
        "clean": {
            "data/app/stocks.json": json.dumps({"stocks": {},
                                                "watchlist": {"033780.KS": {"score": 60, "fund_subscore": 69.6}}}),
            "data/app/financials.json": json.dumps({"stocks": {"033780.KS": {"fund_subscore": 69.6}}}),
        },
        "args": (),
    },
    {
        "name": "check_score_basis",
        "desc": "**워치** 종목의 스코어↔펀더 괴리(밴드를 바꿀 크기)를 잡는가",
        "why": "1/2 실사고 — 12/5에 워치 '사본 신선도'만 붙이고 **괴리 검사**는 보유 루프에 남겼다. "
               "셀트리온 score 60 vs 펀더 97.1 = -37.1p(밴드 ⭐5→⭐3 = 두 칸)·BRK-B -18.0p가 "
               "사본이 최신이라 신선도 검사를 통과하고 괴리 검사는 워치를 안 봐서 한 건도 안 떴다",
        "pattern": "\\[워치\\] 068270.KS: score 60 vs 펀더 서브스코어",
        "violate": {
            "data/app/stocks.json": json.dumps({"stocks": {},
                                                "watchlist": {"068270.KS": {"score": 60, "fund_subscore": 97.1}}}),
            "data/app/financials.json": json.dumps({"stocks": {"068270.KS": {"fund_subscore": 97.1}}}),
        },
        "clean": {
            "data/app/stocks.json": json.dumps({"stocks": {},
                                                "watchlist": {"068270.KS": {"score": 90, "fund_subscore": 97.1}}}),
            "data/app/financials.json": json.dumps({"stocks": {"068270.KS": {"fund_subscore": 97.1}}}),
        },
        "args": (),
    },
    {
        "name": "check_target_basis",
        "desc": "목표가 근거가 60일 넘게 낡으면 잡는가",
        "why": "8/8 실사고 — ORCL 목표가 $225~268이 한 달간 'stale 의심' 딱지만 달린 채 재산정되지 "
               "않았고 실제 컨센은 $155로 내려와 있었다. ★[10/12] 같은 일이 또 났다 — 국내 5종 밴드가 "
               "33일 낡은 스냅샷 컨센으로 계산되고 있었다(현대차 701,600 vs 실제 624,566)",
        "pattern": "재산정 필수",
        "violate": {"data/app/stocks.json": json.dumps({"stocks": {"ORCL": {
            "target": "$161~$262", "target_basis": f"산정일 {_DAYS_AGO(75)} · 컨센 앵커"}}}, ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps({"stocks": {"ORCL": {
            "target": "$161~$262", "target_basis": f"산정일 {_DAYS_AGO(3)} · 컨센 앵커"}}}, ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_target_basis",
        "desc": "목표가에 'stale 의심' 딱지가 붙었는데 근거가 없으면 잡는가",
        "why": "8/8 — 딱지는 경고이지 수정이 아니다. 딱지만 붙이고 방치한 것이 ORCL 한 달 방치의 방식이었다",
        "pattern": "딱지는 경고이지 수정이 아니다",
        "violate": {"data/app/stocks.json": json.dumps({"stocks": {"ORCL": {
            "target": "$225~268 (stale 의심)"}}}, ensure_ascii=False)},
        "clean": {"data/app/stocks.json": json.dumps({"stocks": {"ORCL": {
            "target": "$225~268 (stale 의심)", "target_basis": f"산정일 {_DAYS_AGO(3)} · 재산정"}}},
            ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_target_multiple",
        "desc": "목표가 내재배수가 역사 상단을 넘는데 선행 EPS 가정이 없으면 잡는가",
        "why": "8/14 9회차 캘리브레이션 — 낙관 편향이 내재여력과 단조 비례했고 상단초과 5종이 지목됐다. "
               "신설 당일 1차 구현이 토큰 매칭이라 9/9 전부 통과(발동 불가)였던 이력이 있다",
        "pattern": "선행 EPS 가정을 target_basis에 명시",
        "violate": {
            "data/app/multiple_bands.json": json.dumps(
                {"stocks": {"MU": {"band": [8.0, 20.0], "implied": [35.0, 50.0], "ttm_eps": 30.0}}}),
            "data/app/stocks.json": json.dumps(
                {"stocks": {"MU": {"target_basis": "산정일 2026-10-12 · 컨센 앵커"}}}, ensure_ascii=False),
        },
        "clean": {
            "data/app/multiple_bands.json": json.dumps(
                {"stocks": {"MU": {"band": [8.0, 20.0], "implied": [35.0, 50.0], "ttm_eps": 30.0}}}),
            "data/app/stocks.json": json.dumps(
                {"stocks": {"MU": {"target_basis": "산정일 2026-10-12 · 12M 선행 EPS $92.5 가정"}}},
                ensure_ascii=False),
        },
        "args": (),
    },
    {
        "name": "check_target_multiple",
        "desc": "배수 밴드 원장이 14일 넘게 낡으면 잡는가",
        "why": "10/14 — multiple_bands.json이 8월 이후 두 달간 갱신이 멈춘 채 조용히 소비됐다"
               "(그 사이 9/9 목표가 재산정 + 회계 4분기 누락 TTM). '낡아도 조용히 건너뛴다'가 설계였다",
        "pattern": "multiple_bands.json 갱신일 .*낡음",
        "violate": {
            "data/app/multiple_bands.json": json.dumps(
                {"updated": _DAYS_AGO(30), "stocks": {"MU": {"band": [8.0, 20.0], "implied": [10.0, 15.0]}}}),
            "data/app/stocks.json": json.dumps({"stocks": {"MU": {}}}),
        },
        "clean": {
            "data/app/multiple_bands.json": json.dumps(
                {"updated": _DAYS_AGO(3), "stocks": {"MU": {"band": [8.0, 20.0], "implied": [10.0, 15.0]}}}),
            "data/app/stocks.json": json.dumps({"stocks": {"MU": {}}}),
        },
        "args": (),
    },
    {
        "name": "check_setups",
        "desc": "셋업에 충족률(met_pct)·갱신일이 없으면 잡는가",
        "why": "8/6 감사 — 정훈 6/28 지시 '조건 75%+ & 가격존 진입 시 발동'의 그 75%를 아무도 계산하지 "
               "않고 있었다(updated 0/19·met_pct 필드 없음). ★[10/12] 감사 대상 경로가 setup_schema 모듈 "
               "상수라 위반을 심을 수 없었다 → ROOT 기준으로 교정하며 등록",
        "pattern": "필수 필드 'met_pct' 없음",
        "violate": {"data/app/hunter.json": json.dumps(
            {"setups": [{"id": "s-test", "status": "watching", "conditions": []}]})},
        "clean": {"data/app/hunter.json": json.dumps(
            {"setups": [{"id": "s-test", "status": "watching", "updated": _TODAY_KST, "met_pct": 50,
                         "actionable": False,
                         "conditions": [{"text": "a", "met": True}, {"text": "b", "met": False}]}]})},
        "args": (),
    },
    {
        "name": "check_split_scale",
        "desc": "분할 전후 EPS가 섞여 yoy가 10배 부풀면 잡는가",
        "why": "8/24 — EDGAR는 분할 후 과거 EPS를 약 1년 늦게 소급한다. 그 사이 eps_yoy가 분할 비율만큼 "
               "왜곡돼 별점 근거가 틀린다. ★[10/12] 감사 경로가 split_guard 모듈 상수라 실제 "
               "financials.json만 볼 수 있었다 → ROOT 기준으로 교정하며 등록",
        "pattern": "분할 스케일 혼재",
        "violate": {"data/app/financials.json": json.dumps({"stocks": {"ZZZZ": {"quarterly": _SPLIT_ROWS(10)}}})},
        "clean": {"data/app/financials.json": json.dumps({"stocks": {"ZZZZ": {"quarterly": _SPLIT_ROWS(1)}}})},
        "args": (),
    },
    {
        "name": "check_debt_integrity",
        "desc": "총차입금이 총부채 대비 비현실적으로 작으면 태그 누락을 의심하는가",
        "why": "8/1 실사고 — ORCL 총차입금이 $7.2B로 잡혔는데 실제는 $129.5B(1/18). 순현금 부호가 "
               "뒤집혀 룰2 조건③이 발동 불가였다. 10/10 CDNS에서 같은 유형이 한 번 더 났다",
        "pattern": "부채태그 의심",
        "violate": {},
        "clean": {},
        "args": (),
        "args_violate": ({"ZZZZ": {"annual": [{"total_debt": 7.2e9, "liabilities": 150e9}]}},),
        "args_clean": ({"ZZZZ": {"annual": [{"total_debt": 100e9, "liabilities": 150e9}]}},),
    },
    {
        "name": "check_git_depth",
        "desc": "얕은 클론이면 잡는가",
        "why": "8/6 실측 — 원격 세션이 50커밋(3일치)만 클론한 상태에서 score_calls --backfill을 돌리면 "
               "콜 원장 135건 중 75건이 사라질 뻔했다",
        "pattern": "얕은 클론",
        "violate": dict(_GIT_DIR, **{".git/shallow": "0" * 40 + "\n"}),
        "clean": dict(_GIT_DIR),
        "args": (),
    },
    {
        "name": "check_close_recon",
        "desc": "마감 대사가 평일 여러 날 안 돌면 잡는가",
        "why": "10/12 — 장중 보고서의 '잠정' 수급·낙폭은 '마감 후 대사' 할 일로만 남았고 사람이 시켜야 "
               "돌았다(flows.json에 '잠정 — 대사 필요' 7거래일 누적). 자동화하면서 안 돌 때의 감시를 같이 둔다",
        "pattern": "안 돌았다",
        "violate": {
            "data/app/close_recon.json": json.dumps({"date": _DAYS_AGO(10), "grade": "확정", "notes": []}),
            "data/history/_KS11.csv": "date,close\n" + _DAYS_AGO(10) + ",6000\n",
        },
        "clean": {
            "data/app/close_recon.json": json.dumps({"date": _TODAY_KST, "grade": "확정", "notes": []}),
            "data/history/_KS11.csv": "date,close\n" + _DAYS_AGO(10) + ",6000\n",
        },
        "args": (),
    },
    {
        "name": "check_flow_basis",
        "desc": "외인 수급 대표값이 통합(애프터 포함) 기준으로 덮이면 잡는가",
        "why": "10/19 — 마감 대사가 20:10 통합값(+947억)으로 대표값을 덮어 flow_trend·앱이 게이트② '충족'을 띄웠다. "
               "16:10 정규장 캡처는 -323억(순매도)이었다. 9/14 애프터마켓 뒤 네이버 값은 마감 뒤에도 바뀐다",
        "pattern": "기준 표기 없음|대표값 기준이|통합값이 대표값을 덮었다",
        "violate": {"data/app/flows.json": json.dumps({"updated": "2026-10-19", "series": [
            {"date": "2026-10-16", "foreign": 3637, "inst": 0, "indiv": 0,
             "note": "[자동 대사 10/16 20:10 · 잠정(값 변동) · 네이버 시장수급 — KRX 원본 미대조] 舊 형식"},
            {"date": "2026-10-19", "foreign": 947, "inst": 0, "indiv": 0, "basis": "regular",
             "regular": {"foreign": -323, "at": "16:10"}, "integrated": {"foreign": 947, "at": "20:10"},
             "note": "[자동 대사 10/19 20:10 · 확정 · 정규장 기준(16:10 캡처)] 대표값만 통합으로 덮임"}]})},
        "clean": {"data/app/flows.json": json.dumps({"updated": "2026-10-19", "series": [
            {"date": "2026-09-01", "foreign": 800, "inst": 0, "indiv": 0, "note": "9/14 이전 — 기준 표기 불필요"},
            {"date": "2026-10-16", "foreign": 3446, "inst": 0, "indiv": 0, "basis": "regular",
             "regular": {"foreign": 3446, "at": "16:10"}, "note": "[자동 대사 10/16 20:10 · 확정 · 정규장 기준(16:10 캡처)]"},
            {"date": "2026-10-19", "foreign": -323, "inst": 0, "indiv": 0, "basis": "regular",
             "regular": {"foreign": -323, "at": "16:10"}, "integrated": {"foreign": 947, "at": "20:10"},
             "note": "[자동 대사 10/19 20:10 · 확정 · 정규장 기준(16:10 캡처)]"}]})},
        "args": (),
    },

    # ── ★[2026-11-22 감사] 신규·확장 가드 ────────────────────────────────────────────
    {
        "name": "check_checkout_sync",
        "desc": "origin/main에 더 높은 보고서가 있는데 로컬이 옛 판이면 FAIL로 잡는가(K1)",
        "why": "11/20~11/22 K1 — 로컬 HEAD가 이틀 멈춘 동안 origin/main ref는 v141을 받아 신선했는데 세션 훅·validate는 "
               "로컬 glob만 봐서 v140을 최신으로 안내했다. 그 위에서 쓴 보고서는 번호가 겹치거나 옛 판으로 되돌린다",
        "pattern": r"origin/main에 보고서 v\d+가 있는데",
        "violate": {}, "clean": {},
        "args_violate": (_GS_STATE(origin_latest=143, local_latest=142, behind=3), {}),
        "args_clean": (_GS_STATE(), {}),
    },
    {
        "name": "check_checkout_sync",
        "desc": "사람 커밋에 뒤처진 체크아웃을 WARN으로 잡는가(봇 시세 커밋만 뒤면 조용)",
        "why": "K1 — git_sync가 안 돈 세션은 다른 세션·클라우드의 커밋을 못 본다. 봇(portfolio-desk-bot) 시세 커밋만 "
               "뒤처진 건 판단에 영향이 적어 경보 피로만 만든다",
        "pattern": r"사람 커밋 \d+",
        "violate": {}, "clean": {},
        "args_violate": (_GS_STATE(behind=4, behind_nonbot=2), {}),
        "args_clean": (_GS_STATE(behind=4, behind_nonbot=0), {}),
    },
    {
        "name": "check_checkout_sync",
        "desc": "옛 판 위 수정으로 보존된 파일(git_sync kept)을 잡는가",
        "why": "C1 — 낡은 워킹트리에서 고친 tasks.json을 그대로 커밋하면 업스트림이 바꾼 체결 기록을 되돌린다(11/22 실사고)",
        "pattern": r"옛 판 위 수정으로 보존",
        "violate": {}, "clean": {},
        "args_violate": (_GS_STATE(kept={"data/app/tasks.json": "b" * 40}), {}),
        "args_clean": (_GS_STATE(), {}),
    },
    {
        "name": "check_checkout_sync",
        "desc": "정본 경로를 건드린 로컬 커밋이 origin에 없으면 잡는가(커밋은 했는데 미푸시)",
        "why": "AX-F-07 — Stop 훅은 미커밋만 봐서 커밋 직후엔 원격 반영 여부를 전혀 안 봤다. 다음 세션은 옛 상태로 시작한다",
        "pattern": r"정본 경로를 건드린 로컬 커밋",
        "violate": {}, "clean": {},
        "args_violate": (_GS_STATE(ahead=1, ahead_canon=["docs/reports/report_v143_2026-11-25.md"]), {}),
        "args_clean": (_GS_STATE(ahead=1, ahead_canon=[]), {}),
    },
    {
        "name": "check_checkout_sync",
        "desc": "정본 파일이 3시간 넘게 미커밋이면 WARN(FAIL 아님)으로 잡는가",
        "why": "C8 — 체결 원장·보유 정본이 로컬에만 남아도 다음 세션·클라우드가 모른다. 공유 워킹트리라 다른 세션이 작업 중일 수 "
               "있어 FAIL로 막지 않는다(검증자 지적)",
        "pattern": r"정본 미커밋",
        "violate": {}, "clean": {},
        "args_violate": (_GS_STATE(), {"data/app/trades.jsonl": 5.2}),
        "args_clean": (_GS_STATE(), {"data/app/trades.jsonl": 0.5}),
    },
    {
        "name": "check_claude_map",
        "desc": "데스크 에이전트 '- **Holdings**:' 줄에 판 종목이 남아 있으면 FAIL로 잡는가('정리(추적만)' 줄은 무시)",
        "why": "11/22 감사 C3 — bigtech-platform-desk.md 'META, MSFT, AAPL, GOOGL, ORCL, NAVER' · power-physical 두산로보·현대차가 "
               "두 달째 보유로 남아 데스크가 판 종목을 보유로 분석했다. check_claude_map은 CLAUDE.md 한 줄만 봤다",
        "pattern": r"Holdings 줄에 보유 아닌 이름",
        "violate": _AGENT_FILES(extra_bigtech="META, NAVER(035420.KS)"),
        "clean": _AGENT_FILES(),
        "args": (),
    },
    {
        "name": "check_claude_map",
        "desc": "ETF 외 보유 종목이 섹터 데스크 어느 Holdings 줄에도 없으면 WARN으로 잡는가",
        "why": "11/22 감사 C3 — 보유 중인 SPCX는 섹터 분석 담당 데스크가 없었다(risk-desk 추격 예시 한 곳뿐)",
        "pattern": r"보유 종목 담당 섹터 데스크 없음",
        "violate": _AGENT_FILES(drop="SPCX"),
        "clean": _AGENT_FILES(),
        "args": (),
    },
    {
        "name": "check_allocation_band",
        "desc": "재량 칸(ORCL·SPCX) 합계가 5%를 넘으면 잡는가 — 4.5%는 깨끗해야 한다",
        "why": "11/22 감사 B4 — ORCL 3.1 + SPCX 2.3 = 5.4%인데 CLAUDE.md가 'ⓔ 5% 칸은 기계 검사가 없다(사람이 본다)'고 적어 둔 "
               "공백이었다. 다음 재량 매수가 한도 초과 상태에서 승인 없이 들어갈 수 있었다",
        "pattern": r"재량 칸 상한 초과",
        "violate": {}, "clean": {},
        "args_violate": ({"pct": {"ORCL": 3.1, "SPCX": 2.3, "VOO": 27.3}},),
        "args_clean": ({"pct": {"ORCL": 3.0, "SPCX": 1.5, "VOO": 27.3}},),
    },
    {
        "name": "check_orphan_orders",
        "desc": "보유 0주 종목에 살아 있는 매도 오더가 있으면 FAIL로 잡는가(MU 0.02주 잔여·지수 오더는 조용)",
        "why": "11/22 감사 C2 — 11/20 두산로보 1주를 다 팔았는데 o-drb-trim-78k(register_policy always)가 '계획'으로 되살아나 "
               "09:05 브리핑 재등록 목록에 올랐다. check_order_feasibility는 held를 만들고도 이 경우를 안 봤다",
        "pattern": r"보유 0주 종목에 살아 있는 매도",
        "violate": _ORPHAN_FILES("계획"),
        "clean": _ORPHAN_FILES("✅ 체결 11/20 47,400원 · 15:18:04"),
        "args": (),
    },
    {
        "name": "check_orphan_orders",
        "desc": "상태 문장 **중간**의 '체결'을 닫힘으로 읽지 않는가(머리 판정 · 배치1 요청)",
        "why": "11/22 — 舊 _ORDER_CLOSED r'^\\s*⚪|종결|폐기|체결|취소'는 '^'가 ⚪에만 걸려 o-kr-proceeds-voo '계획 — 국내 매도 3건 체결 + "
               "결제 후'를 닫힌 오더로 읽었다. 같은 구멍이면 판 종목의 살아 있는 매도도 '체결'이란 단어 하나로 빠진다",
        "pattern": r"보유 0주 종목에 살아 있는 매도",
        "violate": _ORPHAN_FILES("계획 — 11/20 1차 체결 확인 후 잔량 재주문", order_ticker="005380.KS"),
        "clean": _ORPHAN_FILES("체결 — 11/20 254,500원", order_ticker="005380.KS"),
        "args": (),
    },
    {
        "name": "check_orphan_orders",
        "desc": "알림 문구가 판 종목을 매도 대상으로 적으면 WARN — '①현대차 = 매도 완료' 이력 표기는 조용",
        "why": "11/22 감사 A6 — 코스피 7,747 국내 트림 알림의 1순위가 11/20에 판 현대차였다(대상 재결정은 정훈 · 도구는 표지만)",
        "pattern": r"알림 문구가 보유 0주 종목을 매도 대상으로",
        "violate": _ORPHAN_FILES("✅ 체결", alert_action="룰6 ⓷ 국내 트림 착수 — ①현대차 1주 → ②그래도 남으면 삼성전자 1주"),
        "clean": _ORPHAN_FILES("✅ 체결", alert_action="룰6 ⓷ 국내 트림 착수 — ①현대차 = 11/20 매도 완료 · 대상 재결정 대기"
                                                    " → ②삼성전자 1주 트림"),
        "args": (),
    },
    {
        "name": "check_zone_alerts",
        "desc": "미국 트랙 존 종목의 매수존 알림이 중복(2건+)이면 잡는가 — 👀 접근 알림은 세지 않는다",
        "why": "11/22 감사 A9 — LLY·BRK-B가 '🎯 … (d278)'과 '… (d276)' 두 건씩 같은 레벨로 등록돼 같은 줄이 두 번 나갔다. "
               "한쪽 레벨만 고치면 존 판정(min)과 알림 문구가 갈린다",
        "pattern": r"매수존 알림 \d+건 중복",
        "violate": _ZONE_ALERTS(dup="LLY"),
        "clean": _ZONE_ALERTS(),
        "args": (),
    },
    {
        "name": "check_zone_alerts",
        "desc": "미국 트랙 존 종목에 매수존 알림이 0건이면(존 미배선) 잡는가",
        "why": "A9 — 존은 portfolio.json alerts(below)가 정본이다(tranche_rules._us_zone_levels). 알림이 빠지면 존 자체가 사라진다",
        "pattern": r"매수존 알림\(below\)이 없다",
        "violate": _ZONE_ALERTS(drop="CDNS"),
        "clean": _ZONE_ALERTS(),
        "args": (),
    },
    {
        "name": "check_routine_health",
        "desc": "런처가 BILLING(구독 결제 연체)을 남기면 결제 확인 문구로 잡는가",
        "why": "11/22 감사 C6·D3 — 11/10~11/18 R1·R2 9건이 '원인 없는 FAILED 0분'으로만 보였고 원인(결제 연체) 확정은 8일 뒤 "
               "사람이 했다. 그 사이 보고서 0편·prep 7거래일 공백",
        "pattern": r"구독 결제 문제\(payment past due\)",
        "violate": {'data/logs/routines/last_status.json':
                    '{"kind":"r2","verdict":"BILLING","exit_code":1,"kst":"' + _TODAY_KST + ' 17:40:09",'
                    '"minutes":0,"log":"x","cause":"Claude Code can\'t use your Claude subscription · payment is past due",'
                    '"scheduled":"17:40","late_min":0}'},
        "clean": {'data/logs/routines/last_status.json':
                  '{"kind":"r2","verdict":"OK","exit_code":0,"kst":"' + _TODAY_KST + ' 18:40:00",'
                  '"minutes":40,"log":"x","scheduled":"17:40","late_min":0}'},
        "args": (),
    },
    {
        "name": "check_routine_health",
        "desc": "verdict가 FAILED여도 cause에 결제 사인이 있으면 결제로 분류하는가(런처 舊판 호환)",
        "why": "C6 — 런처가 BILLING을 모르는 舊판이어도 cause/로그 문구는 남는다. FAILED 한 줄로는 정훈이 할 행동(결제)이 안 보인다",
        "pattern": r"구독 결제 문제",
        "violate": {'data/logs/routines/last_status.json':
                    '{"kind":"r1","verdict":"FAILED","exit_code":1,"kst":"' + _TODAY_KST + ' 10:00:09",'
                    '"minutes":0,"log":"x","cause":"로그: Claude Code can\'t use your Claude subscription, usually because a payment is past due",'
                    '"scheduled":"10:00","late_min":0}'},
        "clean": {'data/logs/routines/last_status.json':
                  '{"kind":"r1","verdict":"FAILED","exit_code":1,"kst":"' + _TODAY_KST + ' 10:00:09",'
                  '"minutes":0,"log":"x","cause":"토큰 한도 · 로그: You\'ve hit your 5-hour limit","scheduled":"10:00","late_min":0}'},
        "args": (),
    },
    {
        "name": "check_routine_health",
        "desc": "R2가 연속 실패하면 일별 로그로 잡는가('오늘 보고서 이미 있음' 정상 생략은 성공)",
        "why": "11/22 감사 C6 — R2 11/10·11·12·13·17·18 6회가 전부 FAILED 0분이었는데 연속 검사는 R1에만 있었다. "
               "last_status.json 한 장은 R1·R2가 번갈아 덮어써 연속 실패가 안 보인다",
        "pattern": r"R2 무인 보고서가 최근",
        "violate": _R2_LOGS(["BILLING", "BILLING", "OK", "FAILED", "OK"]),
        "clean": _R2_LOGS(["OK", "EXISTS", "REPORT_EXISTS", "OK", "FAILED"]),
        "args": _R1_TODAY,
    },
    {
        "name": "check_cloud_output",
        "desc": "클라우드 C2 prep이 최근 5거래일 중 2일 이상 없으면 잡는가",
        "why": "11/22 감사 D4 — prep 10/15~10/26 7거래일·11/10~11/18 공백이 연속 일수로 세어진 적이 없다. 런처가 그날그날 "
               "'C2 prep 없음'을 카톡에 실었을 뿐 산출물 기준 감시는 R1·R3에만 있었다",
        "pattern": r"C2 prep\(docs/prep",
        "violate": {}, "clean": {},
        "args_violate": (_CLOUD_TODAY, 5, (set(_R1_DAYS[2:]), _CLOUD_REPS_OK, "픽스처")),
        "args_clean": (_CLOUD_TODAY, 5, (_CLOUD_PREP_ALL, _CLOUD_REPS_OK, "픽스처")),
    },
    {
        "name": "check_cloud_output",
        "desc": "장중(15:30 전)에 커밋된 보고서를 그날 마감 보고서로 세지 않는가",
        "why": "D4 — 무인 R2 판정과 같은 기준(run_routine.ps1 10/16: 첫 커밋 ≥ 15:30 KST만 오늘 보고서). 장중 보고서는 마감 수급·종가가 없다",
        "pattern": r"15:30 이후 마감 보고서",
        "violate": {}, "clean": {},
        "args_violate": (_CLOUD_TODAY, 5, (_CLOUD_PREP_ALL, _CLOUD_REPS_BAD, "픽스처")),
        "args_clean": (_CLOUD_TODAY, 5, (_CLOUD_PREP_ALL, _CLOUD_REPS_LATE, "픽스처")),
    },
    {
        "name": "check_coverage",
        "desc": "주말을 낀 신선한 층을 stale로 올리지 않는가(거래일 기준) — 진짜 3거래일 정지는 여전히 FAIL",
        "why": "11/22 감사 D9 — 舊 달력일 계산은 금요일 stocks.json을 일요일·월요일에 '2~3일 경과 FAIL'로 올려 주말마다 거짓 FAIL "
               "4건을 냈다(경보 피로가 D2 같은 진짜 stale을 묻는다). clean = 월요일에 금요일 값, violate = 월요일에 수요일 값",
        "pattern": r"\[레이어 stale\] stocks\.json",
        "violate": {"data/app/stocks.json": json.dumps({"as_of": "2026-11-18 17:00", "updated": "2026-11-18"})},
        "clean": {"data/app/stocks.json": json.dumps({"as_of": "2026-11-20 17:00", "updated": "2026-11-20"})},
        "args": (datetime.date(2026, 11, 23),),
    },
    {
        "name": "check_history_cache",
        "desc": "매도 종목(거래 이력) 일봉 캐시가 멈추면 잡는가 — '정리 대상 고아'로 분류하지 않는다",
        "why": "11/22 감사 A1 — 11/20 매도한 NAVER·현대차·두산로보·TSLA 캐시가 11/19에 동결됐는데 이 검사는 그 파일을 "
               "'추적목록 밖 — 정리 대상'으로 분류해 삭제를 권하고 정지 검사에서 뺐다. 룰7 '가만히' 다리·매도 기여가 동결가로 계산된다",
        "pattern": r"매도 종목\(거래 이력|추적목록 밖 잔존 파일 1개 — 454910",
        "violate": {
            ".claude/skills/portfolio-desk/portfolio.json":
                json.dumps({"holdings": {"kr": [{"ticker": "005930.KS"}]}}, ensure_ascii=False),
            "data/app/trades.jsonl": json.dumps({"date": "2026-11-20", "ticker": "454910.KS", "side": "sell",
                                                 "shares": 1.0}) + "\n",
            "data/history/005930.KS.csv": _CSV(_DAYS_AGO(0)),
            "data/history/454910.KS.csv": _CSV(_DAYS_AGO(9)),
        },
        "clean": {
            ".claude/skills/portfolio-desk/portfolio.json":
                json.dumps({"holdings": {"kr": [{"ticker": "005930.KS"}]}}, ensure_ascii=False),
            "data/app/trades.jsonl": json.dumps({"date": "2026-11-20", "ticker": "454910.KS", "side": "sell",
                                                 "shares": 1.0}) + "\n",
            "data/history/005930.KS.csv": _CSV(_DAYS_AGO(0)),
            "data/history/454910.KS.csv": _CSV(_DAYS_AGO(0)),
        },
        "args": (),
    },
    {
        "name": "check_lapsed_holds",
        "desc": "상태 머리의 '✅ 체결'은 닫힘, 문장 중간의 '체결'은 살아 있음으로 읽는가(배치1 요청)",
        "why": "11/22 — 舊 _ORDER_CLOSED가 '계획 — … 체결 확인 후 재판정'을 닫힌 오더로 읽어 만기 지난 기한부 홀드가 감시에서 빠질 수 있었다",
        "pattern": r"기한부 홀드 만기 \d+일 경과",
        "violate": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x-hold", "label": "[기한부] 테스트", "action": "홀드(기한부 재검토)",
             "status": "계획 — 11/20 1차 체결 확인 후 재판정", "expires": "2026-11-21"}]}, ensure_ascii=False)},
        "clean": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x-hold", "label": "[기한부] 테스트", "action": "홀드(기한부 재검토)",
             "status": "✅ 체결 11/20 — 잔량 0", "expires": "2026-11-21"}]}, ensure_ascii=False)},
        "args": (datetime.date(2026, 11, 25),),
    },
    {
        "name": "check_order_cards",
        "desc": "문장 중간 '체결'이 든 살아 있는 신규 매수도 카드 검사에 넣는가(머리 판정)",
        "why": "11/22 — 舊 _ORDER_DONE이 '계획 — 국내 매도 3건 체결 + 결제 후 매수'를 끝난 오더로 읽어 카드 검사에서 뺐다",
        "pattern": r"논지 카드 누락",
        "violate": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x", "ticker": "NVDA", "action": "매수", "date": "2026-11-21",
             "status": "계획 — 국내 매도 3건 체결 + 결제(T+2) 후 매수"}]}, ensure_ascii=False)},
        "clean": {"data/app/tasks.json": json.dumps({"orders": [
            {"id": "o-x", "ticker": "NVDA", "action": "매수", "date": "2026-11-21", "status": "체결 — 11/24"}]},
            ensure_ascii=False)},
        "args": (),
    },
    {
        "name": "check_repealed_rules",
        "desc": "폐기된 폰창 '17:30~20:50'이 현행처럼 적히면 잡는가 — '(舊 …)' 이력 줄은 조용",
        "why": "11/22 감사 AX-F-01 — 9/3 '평일 상시 보유'로 바뀐 폰창이 risk-desk·macro-desk·us-market-desk·SKILL·routines에 "
               "현행 제약으로 남아 데스크가 '20:50 이후 대응 불가' 전제로 베이킹 권고를 냈다",
        "pattern": r"폐기된 룰이 현행처럼 적혀 있다 — 폰창",
        "violate": {"docs/routines.md": "# routines\n> 시각은 KST. 정훈 폰 가용 = 평일 17:30~20:50 / 주말 09:00~20:50.\n"},
        "clean": {"docs/routines.md": "# routines\n- (舊 [6/25]: 평일 17:30~20:50 — 9/3 폐기) 현행 = 평일 상시·주말 제외\n"},
        "args": (),
    },
    {
        "name": "check_repealed_rules",
        "desc": "삭제된 'GOOGL 18% → VOO' 단계가 현행 순서로 적히면 잡는가",
        "why": "11/22 감사 B8 — d284(11/20)가 GOOGL 단계를 지웠는데 crash_tf ⓕ·master가 '잔액은 GOOGL 18% → VOO'를 현행처럼 적었다. "
               "회차 잔액을 기록하는 PM이 따르면 삭제된 단계를 다시 제안한다(GOOGL은 18% 초과)",
        "pattern": r"폐기된 룰이 현행처럼 적혀 있다 — 미국 트랙 'GOOGL 18%",
        "violate": {"docs/master.md": "# m\n> ⚠️ 미국 트랙 매수 순서(GEV → ANET → CDNS → GOOGL 18% → VOO, d205)는 안 바꿨다.\n"},
        "clean": {"docs/master.md": "# m\n> 회차 잔액은 VOO(★11/20 d284 — 舊 GOOGL 18% → VOO 단계 삭제).\n"},
        "args": (),
    },
    {
        "name": "check_repealed_rules",
        "desc": "'사다리 전면 정지'가 현행 하드플로어로 적히면 잡는가 — 같은 줄 다른 구절의 '舊'에 면제되지 않는다",
        "why": "11/22 감사 B7 — desk_playbook '현행 하드 플로어 = … → 사다리 전면 정지.** 舊 7,500 안전핀의 역할을 여기가 승계'는 "
               "舊가 7,500에 붙은 말인데 줄 단위 판정이 사다리까지 면제했다(사다리는 10/1 d223 폐지 · 현행 = 그 회차 연기)",
        "pattern": r"폐기된 룰이 현행처럼 적혀 있다 — '사다리 전면 정지'",
        "violate": {"docs/desk_playbook.md": "# p\n  · ✅ **현행 하드 플로어 = S&P500 폭풍 ≥70%ile → 사다리 전면 정지.** "
                                            "舊 7,500 안전핀의 역할을 여기가 승계.\n"},
        "clean": {"docs/desk_playbook.md": "# p\n  · ✅ **현행 하드 플로어 = S&P500 폭풍 ≥70%ile → 국내·미국 트랙 그 회차 연기.** "
                                          "(舊 사다리 전면 정지는 10/1 d223 폐지)\n"},
        "args": (),
    },
]


def _make_root(files: dict[str, str]) -> str:
    tmp = tempfile.mkdtemp(prefix="guard_selftest_")
    for rel, body in files.items():
        p = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
    return tmp


def _run_check(check_name: str, files: dict, args: tuple, patch: dict | None = None) -> list[str]:
    """임시 ROOT에서 check 하나를 돌리고 FAIL+WARN 메시지를 돌려준다."""
    import validate_report as V
    tmp = _make_root(files)
    old_root = V.ROOT
    old_fails, old_warns = list(V.FAILS), list(V.WARNS)
    old_attrs = {k: getattr(V, k) for k in (patch or {})}
    try:
        V.ROOT = tmp
        for k, v in (patch or {}).items():
            setattr(V, k, v)
        V.FAILS.clear()
        V.WARNS.clear()
        fn = getattr(V, check_name, None)
        if fn is None:
            return ["__MISSING__"]
        try:
            fn(*args)
        except Exception as e:                     # 가드가 죽는 것도 결함이다
            return [f"__EXCEPTION__ {type(e).__name__}: {e}"]
        return list(V.FAILS) + list(V.WARNS)
    finally:
        V.ROOT = old_root
        for k, v in old_attrs.items():
            setattr(V, k, v)
        V.FAILS.clear(); V.FAILS.extend(old_fails)
        V.WARNS.clear(); V.WARNS.extend(old_warns)
        shutil.rmtree(tmp, ignore_errors=True)


def _unmet_requirement(t: dict) -> str | None:
    """이 픽스처를 **돌릴 수 없는 환경**이면 그 이유를 돌려준다(아니면 None).

    ★[9/12 신설] 왜 필요한가 — `check_memory_index`가 이 환경에서 ❌ '무력한 가드'로 찍히고
    있었는데, 실제로는 가드가 무력한 게 아니라 **돌지 않은** 것이었다: 그 가드는
    `sentence_transformers` 미설치 시 의도적으로 침묵한다(기능 미도입 = 정상). 그런데 러너는
    '메시지가 안 나왔다 = 못 잡았다'로만 읽어서 위반을 심어도 못 잡는 가드로 보고했다.

    ⚠️ 이 false ❌를 그냥 두면 **빨간불이 의미를 잃는다** — 매주 같은 ❌가 떠 있으면 사람은
    그 줄을 건너뛰는 법을 배우고, 그때 진짜 무력한 가드가 같은 자리에 숨는다.
    CLAUDE.md 교훈의 대칭축이다: *안 돈 검사를 통과한 것처럼* 보이게 하지 않는 만큼,
    *안 돈 검사를 실패한 것처럼* 보이게 해서도 안 된다. 둘 다 초록/빨강을 거짓말로 만든다.
    ⇒ 돌릴 수 없으면 **미실행(ok=None)**으로 분류한다(러너가 이미 가진 상태다).
    """
    import importlib.util as _u

    for mod in t.get("requires_modules") or ():
        if _u.find_spec(mod) is None:
            return f"{mod} 미설치 — 가드가 의도적으로 침묵하는 환경(무력함과 구분)"
    return None


def run_injection_tests() -> list[dict]:
    out = []
    for t in INJECTION_TESTS:
        rx = re.compile(t["pattern"])
        unmet = _unmet_requirement(t)
        if unmet:
            out.append({"guard": t["name"], "ok": None, "desc": t["desc"],
                        "why": t.get("why", ""), "msg": f"미실행: {unmet}"})
            continue
        # ★[10/12] 인자로 데이터를 받는 가드(check_debt_integrity 등)는 위반·정상이 인자에서 갈린다.
        got_v = _run_check(t["name"], t["violate"], t.get("args_violate", t.get("args", ())), t.get("patch"))
        got_c = _run_check(t["name"], t["clean"], t.get("args_clean", t.get("args", ())), t.get("patch"))
        if got_v == ["__MISSING__"]:
            out.append({"guard": t["name"], "ok": None, "desc": t["desc"],
                        "msg": "validate_report에 해당 check 없음(이름 변경?)"})
            continue
        caught = any(rx.search(m) for m in got_v)
        false_pos = any(rx.search(m) for m in got_c)
        ok = caught and not false_pos
        msg = ""
        if not caught:
            msg = "위반을 심었는데 못 잡는다 ← 가드가 무력하다"
        elif false_pos:
            msg = f"정상 데이터를 위반으로 오판: {[m for m in got_c if rx.search(m)][:1]}"
        out.append({"guard": t["name"], "ok": ok, "desc": t["desc"], "why": t["why"],
                    "caught": caught, "false_positive": false_pos, "msg": msg})
    return out


# ── ③ 커버리지 — 음성 테스트가 없는 가드를 드러낸다 ──────────────────────
def coverage() -> dict:
    try:
        import validate_report as V
    except Exception:
        return {"checks": [], "covered": [], "uncovered": []}
    checks = sorted(n for n in dir(V) if n.startswith("check_") and callable(getattr(V, n)))
    covered = {t["name"] for t in INJECTION_TESTS}
    return {"checks": checks, "covered": sorted(covered),
            "uncovered": [c for c in checks if c not in covered]}


def selftest() -> int:
    """이 메타 가드 자신을 검증한다 — **무력한 가드를 실제로 ❌로 잡는가.**

    ★ 이 단계가 없으면 `guard_selftest` 자신이 정확히 그 세 번째 사례가 된다
      ("돌지만 아무것도 못 잡는 도구"). 무력화 두 종류를 주입한다:
        ① **아무것도 안 잡는 가드**(no-op) → ❌ 여야 한다
        ② **무조건 잡는 가드**(항상 fail) → 정상 데이터에서도 걸리므로 ❌ 여야 한다
      ②가 중요하다 — 무조건 잡는 가드는 무조건 통과하는 가드만큼 쓸모없는데,
      '위반을 잡았는가'만 보면 통과해버린다.
    """
    import validate_report as V
    print("guard_selftest 음성 테스트 — 무력한 가드를 ❌로 잡아내면 성공")
    print("=" * 78)
    ok = True

    target_t = INJECTION_TESTS[0]
    target = target_t["name"]
    orig = getattr(V, target)

    # ★[9/1 수정] 주입 메시지를 **하드코딩하지 않는다.**
    #   舊 코드는 `V.fail("7,500 안전핀 위반 (무조건)")`을 심고 그게 오탐으로 잡히길 기대했다 —
    #   INJECTION_TESTS[0]이 check_repealed_rules(패턴에 '7,500' 포함)였을 때만 성립하는 가정이다.
    #   그 뒤 목록 앞에 다른 테스트가 들어가 [0]이 check_canonical_facts로 바뀌자
    #   주입 메시지가 그 가드의 패턴('수치 정본 불일치')과 안 맞아 false_positive=False가 됐고,
    #   **테스트 ②가 계속 ❌인 채로 방치됐다**(게이트는 --selftest를 안 부르므로 아무도 못 봤다).
    #   ⇒ 대상 가드가 실제로 내는 위반 메시지를 뽑아 쓴다. 목록이 바뀌어도 따라간다.
    _rx = re.compile(target_t["pattern"])
    _real = [m for m in _run_check(target, target_t["violate"], target_t["args"])
             if _rx.search(m)]
    if not _real:
        print(f"  ❌ 픽스처 결함 — {target}의 violate가 패턴에 맞는 메시지를 안 낸다. "
              f"이 상태로는 메타 검증이 성립하지 않는다")
        return 1
    _always_msg = _real[0]

    # ① no-op — 위반을 심어도 아무 말이 없다
    setattr(V, target, lambda *a, **k: None)
    r = [x for x in run_injection_tests() if x["guard"] == target][0]
    caught_noop = r["ok"] is False and not r["caught"]
    print(f"  {'✅' if caught_noop else '❌'} 아무것도 안 잡는 가드(no-op)를 적발"
          + ("" if caught_noop else " ← 메타 가드가 무력하다"))
    ok = ok and caught_noop

    # ② 무조건 fail — 정상 데이터에서도 걸린다
    setattr(V, target, lambda *a, **k: V.fail(_always_msg))
    r = [x for x in run_injection_tests() if x["guard"] == target][0]
    caught_always = r["ok"] is False and r["false_positive"]
    print(f"  {'✅' if caught_always else '❌'} 무조건 잡는 가드(오탐)를 적발"
          + ("" if caught_always else " ← 위반 적발만 보고 오탐을 놓쳤다"))
    ok = ok and caught_always

    # ③ 원복 후 정상 통과 확인
    setattr(V, target, orig)
    r = [x for x in run_injection_tests() if x["guard"] == target][0]
    print(f"  {'✅' if r['ok'] else '❌'} 원복 후 정상 통과")
    ok = ok and bool(r["ok"])

    # ④ 가드가 예외로 죽으면 그것도 결함으로 잡는가
    setattr(V, target, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = [x for x in run_injection_tests() if x["guard"] == target][0]
    caught_exc = r["ok"] is False
    print(f"  {'✅' if caught_exc else '❌'} 예외로 죽는 가드를 적발")
    ok = ok and caught_exc
    setattr(V, target, orig)

    print("-" * 78)
    print("✅ 통과 — 메타 가드가 실제로 작동한다" if ok else "❌ 실패 — guard_selftest를 고칠 것")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="가드가 실제로 위반을 잡는지 검증하는 메타 가드")
    ap.add_argument("--coverage", action="store_true", help="커버리지 표만 출력")
    ap.add_argument("--selftest", action="store_true",
                    help="이 메타 가드 자신을 검증(무력한 가드를 잡는지)")
    ap.add_argument("--json", action="store_true", help="기계 출력")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="통과한 가드는 숨기고 실패·미실행·커버리지만 (규약: docs/dev_workflow.md §1c)")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    cov = coverage()
    if a.coverage and not a.json:
        print("가드 음성테스트 커버리지 — validate_report.check_*")
        print("=" * 78)
        for c in cov["checks"]:
            mark = "✅ 음성테스트 있음" if c in cov["covered"] else "· 미등록"
            print(f"  {mark:<20} {c}")
        print("-" * 78)
        print(f"  {len(cov['covered'])}/{len(cov['checks'])} 등록 — **미등록 {len(cov['uncovered'])}개가 결핍 목록이다**")
        print("  ⚠️ 커버리지를 성취로 읽지 말 것. 새 사고가 나면 그 사례를 INJECTION_TESTS에 추가한다.")
        return 0

    subs = run_subprocess_tests()
    injs = run_injection_tests()
    rows = subs + injs
    fails = [r for r in rows if r["ok"] is False]

    if a.json:
        print(json.dumps({"results": rows, "coverage": cov,
                          "failed": len(fails)}, ensure_ascii=False, indent=1))
        return 1 if fails else 0

    print("가드 자가검증 — 위반을 심고 **실제로 잡는지** 본다")
    print("=" * 78)
    # `--quiet` 규약 [9/1]: 통과한 가드만 숨긴다.
    #   ⚠️ ok is None = **실행되지 않은 가드**다. quiet에서도 반드시 보인다 —
    #      안 돈 가드를 통과한 가드처럼 보이게 하는 순간 이 도구의 존재 이유가 무너진다.
    _n_skip = sum(1 for r in rows if r["ok"] is None)
    if a.quiet:
        print(f"  가드 {len(rows)}개 — 실패 {len(fails)} · 미실행 {_n_skip} · "
              f"통과 {len(rows) - len(fails) - _n_skip}(숨김)")
        for r in rows:
            if r["ok"] is True:
                continue
            icon = "·" if r["ok"] is None else "❌"
            print(f"  {icon} {r['guard']} — {r['desc']}"
                  + ("  ← 실행 안 됨" if r["ok"] is None else ""))
            if r["msg"]:
                print(f"       └ {r['msg']}")
    else:
        print("\n■ 자체 음성 테스트를 가진 가드")
        for r in subs:
            icon = "·" if r["ok"] is None else ("✅" if r["ok"] else "❌")
            print(f"  {icon} {r['guard']}")
            print(f"       {r['desc']}")
            if r["msg"]:
                print(f"       └ {r['msg']}")
        print("\n■ 주입 테스트 (임시 ROOT에 위반을 심는다)")
        for r in injs:
            icon = "·" if r["ok"] is None else ("✅" if r["ok"] else "❌")
            print(f"  {icon} {r['guard']} — {r['desc']}")
            if r.get("why"):
                print(f"       근거: {r['why']}")
            if r.get("ok") is not None:
                print(f"       위반 적발 {'O' if r['caught'] else 'X'} · 정상 오탐 "
                      f"{'있음' if r['false_positive'] else '없음'}")
            if r["msg"]:
                print(f"       └ {r['msg']}")

    print("\n" + "-" * 78)
    print(f"  커버리지: validate_report check {len(cov['checks'])}개 중 "
          f"주입 테스트 등록 **{len(cov['covered'])}개** · 미등록 {len(cov['uncovered'])}개")
    if cov["uncovered"]:
        print("  ⚠️ 미등록분은 성취가 아니라 **결핍 목록**이다 (`--coverage`로 전체 목록).")
    else:
        print("  ※ 전 check 등록. 단 가드당 1~2개 형태만 심는다 — **등록 ≠ 그 가드의 모든 위반 형태를 잡는다**.")
    if fails:
        print(f"\n❌ 무력한 가드 {len(fails)}건 — 가드를 고칠 것(초록불이 거짓이 된다)")
        return 1
    print("\n✅ 등록된 가드 전부 실제로 위반을 잡는다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
