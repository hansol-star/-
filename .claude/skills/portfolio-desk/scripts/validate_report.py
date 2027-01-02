#!/usr/bin/env python3
"""
validate_report.py — 보고서 '완료의 정의' 게이트 (하네스 엔지니어링: 검증을 명령어로)

커밋·main 머지 전에 한 줄로 돌려 산출물이 '진짜 완성'인지 기계로 검사한다.
빌더(PM)가 눈으로 자가채점하던 완성도 점검을 독립 검사기로 분리한 것 —
풀표 누락·컬럼 빠짐·별점↔스코어 어긋남·정본 stale을 사람 대신 기계가 잡는다.
(만든 역할 ≠ 검사 역할. AI가 '다 됐다' 선언하기 전의 답안지.)

  python3 .claude/skills/portfolio-desk/scripts/validate_report.py
  python3 .claude/skills/portfolio-desk/scripts/validate_report.py --report docs/reports/report_v26_2026-06-22.md

FAIL(❌, exit 1) = 반드시 고치고 커밋.  WARN(⚠️, exit 0) = 눈으로 확인.
의존성 없음(stdlib). 정본 = data/app/{stocks,flows,tasks}.json · CLAUDE.md · docs/reports/.
"""
import argparse, ast, datetime as dt, json, os, re, subprocess, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))


def _kst_now() -> "dt.datetime":
    """KST 현재 시각(naive). ★[2026-11-25] 舊 `datetime.utcnow()`는 3.12에서 DeprecationWarning을 매 실행 5줄씩 찍었다
    (경고가 validate 출력 맨 위를 덮는다) — 시간대 인지형으로 같은 값을 만든다."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) + dt.timedelta(hours=9)

# 보유 12종목 정본 (티커 → 보고서 본문에서 찾을 별칭들). 변동 시 여기 + master.md 동시 갱신. [7/7 TSLA 전량 매도 → 제외]
# [9/23] AAPL(d210)·META(d211) 잔량 전량 매도 체결(토스 API 01:40·01:43) → 보유 14 → 12종목. watch_retired로 사후 추적.
HOLDINGS = {
    # [12/6 v150] 삼성전자 4주·LG전자 1주 = 11/23~24 정훈 직접 매도(토스 API 대사 · v149까지 원장 누락) → 제외 · 국내 0종목.
    # [11/20] d280 룰8 정리 체결(토스 15:18) — 두산로보 47,400 · 현대차 254,500 · NAVER 161,500 각 1주 전량 → 제외 · 보유 10종목.
    "NVDA": ["NVDA", "엔비디아"],
    "VOO": ["VOO"],
    "GOOGL": ["GOOGL", "구글", "알파벳"],
    "ORCL": ["ORCL", "오라클"],
    # [8/11] ANET 전량 매도 체결(8/10 잔여 0.141767주 $27.29 · 8/5 절반 $30.17)로 보유에서 제외.
    #        보유 15 → 14종목. 워치리스트로 이관(재진입 조건부).
    "MU": ["MU", "마이크론"],
    "AVGO": ["AVGO", "브로드컴"],
    # [10/29] ANET 재편입 — 10/22 미국 트랙 2회차 1주 $177 체결(토스 대조로 장부 누락 보강) → 보유 13종목.
    # [11/18] 정훈 직접 매매(토스 대조): MSFT 11/10 전량·ANET 11/13 전량 매도 → 제외 · SPCX 11/13 $100 재편입 → 보유 12종목.
    "SPCX": ["SPCX", "스페이스X", "SpaceX"],
    # [11/19] TSLA 재편입 — 11/18 정훈 직접 $50 시장가 0.129662주 @$385.23 체결(토스 대조) → 보유 13종목.
    # [11/20] TSLA 전량 정리 체결(d281 · 23:30 시장가 @$370) → 보유 9종목.
    # [12/6 v150] AAPL 12/4 $49.95 정훈 직접 재편입(9/23 d210 전량 매도 종목 · 토스 대조) → 보유 8종목(전부 미국).
    "AAPL": ["AAPL", "애플"],
}
ETF_NO_SCORE = {"VOO"}                 # ETF = 0~100 스코어 제외(null 허용)
REQUIRED_COLS = ["stars", "target", "buy_zone", "trim", "comment"]  # +score(ETF 외)

FAILS, WARNS = [], []
def fail(m): FAILS.append(m)
def warn(m): WARNS.append(m)

def load(rel):
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        fail(f"{rel} 없음 (정본 파일 누락)"); return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception as e:
        fail(f"{rel} JSON 파싱 실패: {e}"); return None

def band_star(score):
    return 5 if score >= 85 else 4 if score >= 70 else 3 if score >= 55 else 2 if score >= 40 else 1

def ver(name):
    m = re.search(r"report_v(\d+)", name or "")
    return int(m.group(1)) if m else None

# ── A. stocks.json: 보유 전종목(len(HOLDINGS)) 완전성 + 컬럼 + 별점↔스코어 ──────────
def check_stocks():
    d = load("data/app/stocks.json")
    if not d: return
    s = d.get("stocks", {})
    keys = set(s.keys())
    miss, extra = set(HOLDINGS) - keys, keys - set(HOLDINGS)
    if miss:  fail(f"stocks.json 보유종목 누락: {sorted(miss)}")
    if extra: fail(f"stocks.json 미지정 종목: {sorted(extra)}")
    if len(s) != len(HOLDINGS):
        fail(f"stocks.json 보유 {len(s)}종목 ({len(HOLDINGS)} 아님)")
    for t, v in s.items():
        for c in REQUIRED_COLS:
            val = v.get(c)
            if val in (None, "", []):
                fail(f"{t}: '{c}' 컬럼 비어있음 (풀표 컬럼 누락)")
        st = v.get("stars")
        if not (isinstance(st, int) and 1 <= st <= 5):
            fail(f"{t}: stars={st!r} (1~5 정수 아님)")
        sc = v.get("score")
        if t in ETF_NO_SCORE:
            continue
        if not (isinstance(sc, int) and 0 <= sc <= 100):
            fail(f"{t}: score={sc!r} (0~100 정수 아님 · ETF만 null 허용)"); continue
        if isinstance(st, int):
            exp = band_star(sc)
            # 정성가중: 별점은 score밴드 ±1 이내 허용(코어 확신·리스크 보수·모멘텀 가점).
            # ±2 이상 벌어지면 재점검 필요 → WARN. 모멘텀주(454910)는 score가 낮아 자동 ±1 수렴.
            if abs(st - exp) >= 2:
                warn(f"{t}: ⭐{st} vs score {sc}→밴드 ⭐{exp} ±2 이상 어긋남 — 근거 재점검")
    if not d.get("as_of"):        warn("stocks.json: as_of 비어있음")
    if not d.get("source_report"): warn("stocks.json: source_report 비어있음")

# ── B. flows.json: 추측 수치 금지(미확인=null) ────────────────────────────
def check_flows():
    d = load("data/app/flows.json")
    if not d: return
    ser = d.get("series")
    if not isinstance(ser, list) or not ser:
        fail("flows.json: series 비어있음"); return
    for e in ser:
        if not e.get("date"):
            fail("flows.json: date 없는 항목")
        for k in ("foreign", "inst", "indiv"):
            x = e.get(k, None)
            if x is not None and not isinstance(x, (int, float)):
                fail(f"flows.json {e.get('date')}: {k}={x!r} (숫자/ null 만 — 추측 문자열 금지)")
    if not d.get("updated"): warn("flows.json: updated 비어있음")


def check_flow_basis():
    """외인 수급 행의 기준(정규장/통합) — 게이트②가 **KRX 정규장 기준 값**으로 판정되고 있는가.

    ★[10/19 신설] 9/14 애프터마켓(16:00~20:00) 뒤 네이버 시장 수급은 마감 뒤에도 바뀐다 — 10/19 16:10 -323억 →
      20:10 +947억(부호 반전). 마감 대사가 20:10 값으로 대표값을 덮었고, flow_trend·앱은 그 값으로 게이트② '충족'을
      띄웠다(정규장 기준으론 순매도). 캐시·통계 정본(KRX 정규장 · 10/13)과 게이트의 기준이 갈려 있었다.
    잡는 것(9/14 이후 값 있는 행):
      ① basis 없음·허용 밖 값(regular · integrated · unverified)
      ② 정규장 캡처(regular 필드)가 있는데 대표값의 기준이 regular가 아님 / 자동 행인데 대표값 ≠ 정규장 캡처
      ③ 최신 행이 게이트② '판정 보류'(정규장 기준 값이 없고 |외인| < 3,000억) — 운영 정보
    ⚠️ WARN — 측정 기준의 정합이지 보고서 결함이 아니다. 룰(게이트 정의)은 안 바꾼다.
    """
    d = load("data/app/flows.json")
    if not d:
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import flow_trend as FT
    ser = [e for e in (d.get("series") or []) if isinstance(e, dict)]
    for e in ser[-60:]:
        dt_, v = str(e.get("date", "")), e.get("foreign")
        if dt_ < FT.REFORM or v is None:
            continue
        b = e.get("basis")
        if b not in FT.BASES:
            warn(f"flows.json {dt_}: 외인 {v:+,}억의 기준 표기 없음(basis={b!r}) — regular(정규장·매체 마감시황) · "
                 "integrated(16:40 뒤 네이버) · unverified(시각 미상) 중 하나. 없으면 게이트②가 이 날을 '판정 보류'로 읽는다")
            continue
        reg = e.get("regular") if isinstance(e.get("regular"), dict) else {}
        if reg.get("foreign") is None:
            continue
        if b != "regular":
            warn(f"flows.json {dt_}: 정규장 캡처({reg.get('at')} {reg['foreign']:+,}억)가 있는데 대표값 기준이 {b} "
                 f"({v:+,}억) — 대표값은 정규장 값이어야 한다(게이트②·앱이 대표값을 읽는다)")
        elif str(e.get("note", "")).startswith("[자동 대사") and v != reg["foreign"]:
            warn(f"flows.json {dt_}: 자동 대사 행의 대표값 {v:+,}억 ≠ 정규장 캡처 {reg['foreign']:+,}억({reg.get('at')}) — "
                 "통합값이 대표값을 덮었다")
    t = FT.compute_trend(ser)
    if not t.get("error") and t.get("direction") == "판정 보류":
        warn(f"게이트② 판정 보류 — {t['gate2']['reason']} · 매체 마감시황(정규장)으로 보충하면 basis=\"regular\"로 적는다")

# ── C. tasks.json: source_report 실존 ────────────────────────────────────
def check_tasks():
    d = load("data/app/tasks.json")
    if not d: return
    sr = d.get("source_report")
    if not sr:
        warn("tasks.json: source_report 비어있음")
    elif not (os.path.exists(os.path.join(ROOT, sr))
              or os.path.exists(os.path.join(ROOT, "docs", "reports", os.path.basename(sr)))):
        # ★[8/29] 정본 형식은 **레포 루트 기준 경로**(docs/reports/report_vNN_날짜.md)다.
        # 파일명만 넣어도 통과시키되(check_stocks는 파일명 비교라 두 체크가 서로 다른 형식을
        # 기대하고 있었다 — 실제로 8/29에 파일명만 넣어 FAIL이 났다), 메시지에 기대 형식을 밝힌다.
        fail(f"tasks.json: source_report 파일 없음 → {sr} "
             f"(기대 형식 = 'docs/reports/report_vNN_YYYY-MM-DD.md')")
    if not d.get("as_of"): warn("tasks.json: as_of 비어있음")
    # ★[9/21 신설 — C3 1회차 실사고] 할 일 목록의 정본 위치는 `tasks.today|week|month`다.
    #   클라우드 C3가 "tasks.today를 다시 쓴다"를 최상위 `today` 키로 읽어 새 목록을 거기에 썼고,
    #   `notify.py`·앱은 `tasks.today`만 읽으므로 **17:40 카톡엔 전날 목록이 나갔다**(에러 0·exit 0).
    #   아무도 안 읽는 키에 쓴 할 일은 안 쓴 것과 같다 → FAIL.
    stray = [k for k in ("today", "week", "month") if k in d]
    if stray:
        fail(f"tasks.json: 최상위 {stray} 키 존재 — 할 일 정본은 tasks.{stray[0]} "
             f"(notify.py·앱은 최상위 키를 안 읽는다 → 카톡·앱에 옛 목록이 나간다)")

# ── C2. 오더 실행가능성: 토스 주문 제약과 모순되는 계획 주문 적발 ────────────────
#   [8/1 신설 — v66 실사고] §7 오더북이 "AAPL 25% 트림을 $318 **지정가**로"라 적었는데
#   25% = 0.2556주 = **분수주**라 지정가가 애초에 안 걸린다(토스: 美 정수주=지정가 / 분수주=시장가 전용).
#   같은 보고서 §5·§9는 "25% 분할", §7은 "정수 1주(=97.8%)"로 서로 다른 걸 가리키고 있었다.
#   사람이 읽어선 안 걸리는 종류라 기계로 잡는다. 국내는 분수주 자체가 미지원(정수 1주 이상).
_FRACTION_OK_STATUS = ("체결", "취소")            # 이미 끝난 주문
_BLOCKED_STATUS = ("결정대기", "불가", "재검토",
                   # ★[8/13 추가] 휴면 주문 — 접수 예정 자체가 없으니 가격밴드 경고를 내지 않는다.
                   # 밴드는 **하루짜리 제약**이라 되살아나는 날 다시 계산되므로 미리 경고할 실익이 없고,
                   # 상시 WARN은 살아있는 주문의 경고를 묻는다(같은 세션 부채태그·429 경보 피로와 동일 교훈).
                   "보류", "동결", "폐기", "무효", "홀드 결정", "결정 완료",
                   # ★[12/26 R3] 종결 오더 — 상태 문구가 "⚪ 종결(12/6 v150) — 보유 0주"인데
                   # 밴드 검사가 살아 있는 주문으로 보고 매주 WARN을 냈다(o-samsung-t1 · 삼성전자 0주).
                   # 종결·종료는 폐기·무효와 같은 종단 상태다.
                   "종결", "종료",
                   # ★[8/24 추가] 방식ⓑ(트리거 기반 등록, d135) 도입으로 생긴 새 휴면 상태.
                   # 트림 오더는 **등록선(트림가 -5%)에 점등될 때까지 접수하지 않는다** —
                   # 접수 예정이 없는 날의 밴드 경고는 위 휴면 주문과 같은 이유로 소음이다.
                   # 점등되어 실제로 등록하는 날엔 status가 바뀌므로 밴드 검사가 다시 살아난다.
                   "트리거 대기")

def _is_kr(ticker: str) -> bool:
    return bool(re.search(r"\.(KS|KQ)$", ticker or "")) or bool(re.fullmatch(r"\d{6}", ticker or ""))

import pathlib  # noqa: E402  (가격밴드 검사용)


def _kr_tick(price: float) -> int:
    """KRX 호가단위(2023.1.25 개편 기준, 주식).

    ★[9/21 정정] 20만~50만원 구간은 **500원**이다(舊 1,000원 — 개편 전 값이 남아 있었다).
    9/21 현대차: 종가 359,000×1.3=466,700 → 상한가 **466,500원**인데 이 함수는 466,000원을 줬다.
    보수 방향 오차(상한을 낮게 봄)라 접수 판정이 뒤집힌 적은 없지만, 앱 실시간 밴드와 숫자가 갈렸다.
    출처 = 한국거래소 호가가격단위 개편(대한경제 2023-01-11 등)."""
    if price >= 500_000: return 1000
    if price >= 200_000: return 500
    if price >= 50_000:  return 100
    if price >= 20_000:  return 50
    if price >= 5_000:   return 10
    if price >= 2_000:   return 5
    return 1


def _kr_band(base: float) -> tuple[int, int]:
    """(상한가, 하한가) — 기준가 ±30%를 각 가격대 호가로 상한은 절사·하한은 절상."""
    up, lo = base * 1.3, base * 0.7
    tu, tl = _kr_tick(up), _kr_tick(lo)
    return int(up // tu * tu), int(-(-lo // tl) * tl)


def _kr_min_base(price: float) -> int:
    """다음 날 상한가가 price 이상이 되는 **실제로 찍힐 수 있는**(호가단위 위의) 최소 종가.

    ★[9/21] 舊 문구는 price/1.3(=361,538원)을 줬는데 그 가격대 호가가 500원이라 그런 종가는 없다 —
    361,500원이면 상한 469,500원으로 여전히 거부, 실제 문턱은 362,000원이다."""
    t = _kr_tick(price / 1.3)
    b = int(-(-(price / 1.3) // t) * t)
    while _kr_band(b)[0] < price:
        b += _kr_tick(b)
    return b


_KST = dt.timezone(dt.timedelta(hours=9))
_KR_CLOSE_MIN = 15 * 60 + 30   # 정규장 마감 — 애프터마켓(16:00~20:00) 체결은 종가를 바꾸지 않는다


def _kr_holidays() -> set:
    """KRX 휴장일(주말 외) — macro_events.json의 kind '휴장'(app.js krHolidays와 같은 출처). 없으면 빈 집합."""
    try:
        evs = json.load(open(os.path.join(ROOT, "data", "app", "macro_events.json"), encoding="utf-8"))
    except Exception:                                              # noqa: BLE001
        return set()
    out = set()
    for e in evs.get("events", []) if isinstance(evs, dict) else []:
        if e.get("kind") != "휴장" or not e.get("date"):
            continue
        try:
            d = dt.date.fromisoformat(str(e["date"])[:10])
            end = dt.date.fromisoformat(str(e.get("end") or e["date"])[:10])
        except ValueError:
            continue
        for _ in range(20):
            if d > end:
                break
            out.add(d.isoformat())
            d += dt.timedelta(days=1)
    return out


def kr_band_base(tk: str, now: dt.datetime | None = None) -> dict | None:
    """다음(또는 진행 중인) 국내 세션의 가격제한폭 기준가 = 그 세션 직전 거래일의 **정규장 종가**.

    ★[9/22 실사고] order_check가 22:01(마감 후)에 현대차 470,000원 미등록을 '상한 466,500 < 주문가,
    기준 2026-09-21 종가'로 판정했다. 9/22 종가 360,500원이 이미 quotes.jsonl에 있었는데
    기준가를 data/history 캐시(9/21에서 멈춤)와 live.json(로컬 전용·9/21 21:29 이후 미갱신)에서만
    찾았다 — 오늘 밤 거는 오더는 9/23 세션용이니 상한은 468,500원이었다. 결론은 같았지만
    하루 낡은 기준가는 접수 가능한 주문을 막거나 거부될 주문을 통과시킨다.
    반대 방향 결함도 같이 있었다: 장중엔 live.json rc(오늘 장중가)를 기준가로 집었다.

    판정(app.js bandBase와 같은 규칙):
      · 거래일 15:30 전(프리마켓·정규장 포함) → 오늘 세션. 기준 = 직전 거래일 종가(오늘 장중가 제외)
      · 15:30 이후·휴장일 → 다음 거래일 세션. 기준 = 오늘(마지막 거래일) 정규장 종가
        ⚠️ 16:00~20:00 애프터마켓에 **지금 체결되는** 주문은 오늘 밴드(전일 종가 기준)를 쓴다 —
        이 함수는 다음 세션 등록을 보는 쪽이다(app.js와 같다).
    출처(같은 날짜면 앞쪽 우선) — 전부 '확정 종가'만 받는다:
      ① app/live.json rc — rt(거래소 체결시각)가 15:30 이후일 때만 (로컬 실시간층)
      ② data/timeseries/quotes.jsonl — ts가 그날 15:30 이후인 행만 (장중 적재분 제외, 커밋됨)
      ③ data/history/<tk>.csv — 시각이 없어 오늘 날짜 행은 15:30 이후에만 인정(8/13 장중 오염)
    못 구하면 가장 최근 확정 종가로 폴백하고 stale=True — 호출부가 기준일을 반드시 병기한다.
    반환 {base, date, src, session, want, stale} 또는 None(종가 전무).
    """
    now = now or dt.datetime.now(_KST)
    now = now.replace(tzinfo=_KST) if now.tzinfo is None else now.astimezone(_KST)
    today, m = now.date(), now.hour * 60 + now.minute
    hol = _kr_holidays()

    def is_sess(d):
        return d.weekday() < 5 and d.isoformat() not in hol

    def step(d, k):
        d += dt.timedelta(days=k)
        for _ in range(30):
            if is_sess(d):
                break
            d += dt.timedelta(days=k)
        return d

    session = today if (is_sess(today) and m < _KR_CLOSE_MIN) else step(today, 1)
    want = step(session, -1)
    cands = {}                                     # date → (rank, close, src)

    def put(d, close, rank, src):
        try:
            close = float(close)
        except (TypeError, ValueError):
            return
        if close <= 0 or d >= session or not is_sess(d):
            return
        if d not in cands or rank > cands[d][0]:
            cands[d] = (rank, close, src)

    def final_ts(t):                               # 그 날짜의 정규장 마감 후 시각인가 (now 이후 적재분은 안 보인다 — --now 재현)
        return t.hour * 60 + t.minute >= _KR_CLOSE_MIN and t <= now

    try:
        rows = [r for r in pathlib.Path(ROOT, "data", "history", f"{tk}.csv")
                .read_text(encoding="utf-8").splitlines()[1:] if r.strip()]
        for r in rows[-5:]:                        # 오늘 행은 put()이 세션 경계로 거른다(15:30 전 = 제외)
            d0, c0 = r.split(",")[:2]
            put(dt.date.fromisoformat(d0[:10]), c0, 1, "history")
    except (OSError, ValueError, IndexError):
        pass
    try:
        with open(os.path.join(ROOT, "data", "timeseries", "quotes.jsonl"), encoding="utf-8") as f:
            for line in f:
                if f'"{tk}"' not in line:
                    continue
                try:
                    q = json.loads(line)
                    t = dt.datetime.fromisoformat(q["ts"])
                except (ValueError, KeyError, TypeError):
                    continue
                if q.get("symbol") != tk or len(str(q["ts"])) < 16:
                    continue
                t = t.replace(tzinfo=_KST) if t.tzinfo is None else t.astimezone(_KST)
                if final_ts(t):
                    put(t.date(), q.get("price"), 2, "quotes")
    except OSError:
        pass
    try:
        q = ((json.load(open(os.path.join(ROOT, "app", "live.json"), encoding="utf-8"))
              .get("quotes") or {}).get(tk) or {})
        if q.get("rc") and q.get("rt"):
            t = dt.datetime.fromtimestamp(q["rt"], _KST)
            if final_ts(t):
                put(t.date(), q["rc"], 3, "live")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if not cands:
        return None
    d = max(cands)
    _, close, src = cands[d]
    return {"base": close, "date": d.isoformat(), "src": src, "session": session.isoformat(),
            "want": want.isoformat(), "stale": d < want}


def _verify_market_files() -> set:
    """history_backfill.VERIFY_MARKETS의 캐시 파일명 집합(`^`·`=` → `_`). import 대신 AST로 읽는다."""
    try:
        src = pathlib.Path(ROOT, ".claude", "skills", "portfolio-desk", "scripts",
                           "history_backfill.py").read_text(encoding="utf-8")
        for node in ast.parse(src).body:
            if (isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "VERIFY_MARKETS"
                                                     for t in node.targets)):
                return {re.sub(r"[\^=]", "_", s) for _, s in ast.literal_eval(node.value)}
    except Exception:
        pass
    return set()


def _traded_tickers() -> list:
    """★[2026-11-22 감사 A1] 거래 이력 유니버스 — market_data.traded_tickers(ROOT의 체결 원장).
    측정 시작 보유 ∪ 그 뒤 체결(원장 접미사 그대로 · 만료 없음). 모듈·원장이 없으면 빈 목록(조용히 건너뜀)."""
    p = os.path.join(ROOT, "data", "app", "trades.jsonl")
    if not os.path.exists(p):
        return []
    try:
        import market_data as _md
        fn = getattr(_md, "traded_tickers", None)
        return [str(t) for t in (fn(ledger=p) if fn else [])]
    except Exception:                            # noqa: BLE001 — 상대편 미배포·원장 손상이면 건너뜀
        return []


def check_history_cache():
    """data/history 일봉 캐시의 정지 여부 검사 [8/12 신설].

    vol_gauge·garch·tranche_rules(하드플로어)·drawdown·chart_read·가격밴드 검사가
    전부 이 캐시를 읽는다. 낡으면 **룰 판정이 낡은 값으로 나온다** — 8/12에 실제로
    67/70 종목이 최대 8일 정지 상태였고, 그 캐시로 계산한 상한가가 4,000원 틀려
    LG전자 오더 경고가 어긋났다. 거래일 기준이 아니라 달력일 기준의 느슨한 임계를 쓴다.
    """
    import glob as _glob
    import csv as _csv
    files = _glob.glob(os.path.join(ROOT, "data", "history", "*.csv"))
    if not files:
        return
    # ⚠️ 추적 대상만 본다 — 과거에 담았다가 빠진 종목(IBM 등)의 잔존 파일까지 FAIL로 잡으면
    # 게이트가 소음이 되고, 소음이 되면 사람이 무시한다. 유니버스 = 보유 + 워치 + 지수/매크로.
    pf = load(".claude/skills/portfolio-desk/portfolio.json") or {}
    tracked = set()
    for it in (list((pf.get("holdings") or {}).get("kr") or [])
               + list((pf.get("holdings") or {}).get("us") or [])
               + list(pf.get("watchlist") or [])):
        if (it or {}).get("ticker"):
            tracked.add(it["ticker"])
    today = dt.date.today()
    # [9/17 d193] 제외 워치는 track_until까지 추적 대상(채점 꼬리). 지나면 고아 → 정리 대상으로 알린다.
    for it in pf.get("watch_retired") or []:
        if (it or {}).get("ticker") and str(it.get("track_until") or "") >= today.isoformat():
            tracked.add(it["ticker"])
    # ★[2026-11-22 감사 A1] 거래 이력 유니버스(측정 시작 보유 ∪ 그 뒤 체결 · 만료 없음)도 추적 대상이다.
    #   舊 = 11/20 매도한 NAVER·현대차·두산로보·TSLA 캐시를 '추적목록 밖 잔존 파일 — 정리 대상'으로 분류해
    #   **삭제를 권하고 정지 검사에서 뺐다.** 그 캐시는 룰7 '가만히' 다리·매도 기여·별점 채점이 읽는다(동결가 전진채움).
    #   ⇒ 고아에서 빼고 **정지 검사에 넣는다**(빼기만 하면 정지돼도 아무도 모른다 — 검증자 지적).
    held_now = set(tracked)
    traded = set(_traded_tickers()) - held_now
    tracked |= traded
    stale, orphan = [], []
    for fp in files:
        sym = os.path.basename(fp)[:-4]
        # 지수·환율·원자재는 유니버스 목록엔 없지만 룰 판정(매크로 오버레이)에 쓰이므로 추적 대상.
        # ⚠️ 파일명에서 Yahoo 심볼의 `=`·`^`가 `_`로 치환된다(BZ=F→BZ_F, KRW=X→KRW_X, ^GSPC→_GSPC)
        #    → 접두만 보면 매크로를 '고아'로 오분류한다(8/12 실측).
        _macro = (sym.startswith(("^", "_"))
                  or sym.endswith(("_F", "_X", ".SS", ".IS", ".TA", ".NYB"))
                  or "-" in sym)
        if sym not in tracked and not _macro:
            orphan.append(sym)
            continue
        try:
            rows = pathlib.Path(fp).read_text(encoding="utf-8").splitlines()
            last = rows[-1].split(",")[0]
            age = (today - dt.date.fromisoformat(last)).days
        except Exception:
            continue
        if age > HISTORY_MAX_STALE_DAYS:
            stale.append((sym, last, age))
    if orphan:
        info = ", ".join(sorted(orphan)[:6])
        warn(f"history 캐시에 추적목록 밖 잔존 파일 {len(orphan)}개 — {info}"
             f"{' 외' if len(orphan) > 6 else ''} (워치 편입이면 portfolio.json에 등록, "
             f"아니면 정리 대상 — 8/12 ANET '워치 전환' 미배선이 이렇게 발각됐다 · "
             f"매도 종목(체결 원장 거래 이력)은 여기 안 나온다 = 정리 금지)")
    if not stale:
        return
    # ★[2026-11-22 감사 A1] 매도 종목(거래 이력만 남은 티커)은 룰 판정 경로(vol_gauge·하드플로어·가격밴드)가
    #   안 읽는다 — 읽는 건 측정 경로(performance '가만히' 다리·매도 기여·별점 채점)다. 그래서 WARN으로 따로 낸다
    #   (FAIL이면 고칠 수 없는 날 보고서 커밋이 막힌다 · 고치는 길 = history_backfill이 거래 이력 유니버스를 수집).
    tstale = [x for x in stale if x[0] in traded]
    stale = [x for x in stale if x[0] not in traded]
    if tstale:
        warn("history 캐시 정지 — 매도 종목(거래 이력 · 측정 경로) "
             + ", ".join(f"{n}({a}d · 끝 {d})" for n, d, a in sorted(tstale, key=lambda x: -x[2]))
             + f" — 룰7 '가만히' 다리·매도 기여·채점이 동결가로 계산된다. `{HISTORY_CMD}`(거래 이력 유니버스 포함) 확인")
    if not stale:
        return
    # [10/29] 룰 검증 표본(VERIFY_MARKETS)은 판정 경로에 안 들어간다 — vol_gauge·하드플로어·
    #   가격밴드 어느 것도 안 읽는다. ^MERV는 Yahoo가 10/16 뒤 종가를 null로 주는데(원천 중단)
    #   이게 FAIL이면 고칠 수 없는 걸로 게이트가 막힌다 → 그 몫만 WARN으로 따로 낸다.
    verify = _verify_market_files()
    vstale = [x for x in stale if x[0] in verify]
    stale = [x for x in stale if x[0] not in verify]
    if vstale:
        warn("history 캐시 정지(룰 검증 표본 전용 — 판정 경로 밖) "
             + ", ".join(f"{n}({a}d)" for n, _, a in vstale)
             + " — Yahoo 원천 결측이면 고칠 수 없다. 횡단면 검정에 쓸 땐 끝 날짜를 확인할 것")
    if not stale:
        return
    stale.sort(key=lambda x: -x[2])
    worst = ", ".join(f"{n}({a}d)" for n, _, a in stale[:5])
    msg = (f"history 캐시 정지 {len(stale)}/{len(files)}종목 (최대 {stale[0][2]}일) — {worst}"
           f"{' 외' if len(stale) > 5 else ''}. `{HISTORY_CMD}` 실행 필요 — "
           f"vol_gauge·하드플로어·가격밴드 판정이 낡은 값으로 나온다")
    (fail if stale[0][2] > HISTORY_MAX_STALE_DAYS * 2 else warn)(msg)


def check_high_low_claims():
    """'신고가·신저가' 주장을 일봉 캐시로 검증한다.

    ★[2026-08-12 실사고] v73이 **LG전자 "52주 신고가"**를 3곳에 실었는데 오류였다.
    실제 52주 고가는 종가 **392,500원(6/2)**·장중 438,000원이고 당일 205,000원은
    고가 대비 **-47.8%**였다. 오늘 212,500원은 '당일 고가'일 뿐인데
    토스 1일 차트의 '최고/최저' 표기를 52주 값으로 오독하기 쉽고,
    데스크가 매체 헤드라인("52주 신고가 경신")을 검증 없이 받아썼다.

    ⇒ 신고가 주장은 **매체가 아니라 우리 캐시**로 판정한다. 종가 기준이라
    장중 신고가는 못 잡지만, '52주 고가 대비 -47.8%'처럼 **명백히 어긋나는 주장**은 잡는다.
    """
    import glob as _glob
    import csv as _csv
    latest = newest_report_file()
    if not latest:
        return
    # ★[10/12] 舊엔 cwd 상대경로("docs/reports")였다 — 레포 밖에서 돌리면 조용히 return해
    #   '검사한 척'이 됐고(8/24 check_kr_price_band와 같은 클래스), 주입 테스트도 불가능했다.
    try:
        body = pathlib.Path(ROOT, "docs", "reports", latest).read_text(encoding="utf-8")
    except Exception:
        try:
            body = pathlib.Path(latest).read_text(encoding="utf-8")
        except Exception:
            return
    # "<종목명> ... 52주 신고가" 패턴 — 같은 줄에 있을 때만(문맥 밖 오탐 방지)
    # 종목명 → 티커. stocks.json에는 이름 필드가 없다(8/12 음성테스트에서 확인) →
    # portfolio.json의 label을 정본으로 쓴다(보유 kr/us + 워치리스트).
    names = {}
    pf = load(".claude/skills/portfolio-desk/portfolio.json") or {}
    buckets = list((pf.get("holdings") or {}).get("kr") or []) \
        + list((pf.get("holdings") or {}).get("us") or []) \
        + list(pf.get("watchlist") or [])
    for it in buckets:
        lb, tk = (it or {}).get("label"), (it or {}).get("ticker")
        if lb and tk:
            names[lb] = tk
    for line in body.splitlines():
        if "신고가" not in line and "신저가" not in line:
            continue
        # 자기 정정문("…신고가는 오류다")이 스스로를 FAIL시키는 위양성 차단.
        if any(k in line for k in ("오류", "아님", "정정", "🔧", "재발방지")):
            continue
        for nm, tk in names.items():
            # ★[2026-09-20] 부분문자열 매칭 버그 수정 — 라벨 "MU"가 **"TMUS" 안에서** 걸렸다.
            #   v96의 TMUS 줄("52주 신저가 근접", 실제 9/17 종가 = 52주 저가 = 정확한 서술)이
            #   MU의 신저가 주장으로 둔갑해 FAIL(현재 978 vs 저가 157 = +523%)이 났다.
            #   티커형 라벨(MU·META·TSM…)은 서로의 부분문자열이라 `in`으로는 못 가른다.
            #   → 영숫자 경계를 강제한다(한글 라벨은 경계 밖이라 영향 없음).
            if not re.search(r"(?<![A-Za-z0-9])" + re.escape(nm) + r"(?![A-Za-z0-9])", line):
                continue
            fp = os.path.join(ROOT, "data", "history", f"{tk}.csv")
            if not _glob.glob(fp):
                continue
            try:
                rows = list(_csv.reader(pathlib.Path(fp).read_text(encoding="utf-8").splitlines()))[1:]
                ser = [(r[0], float(r[1])) for r in rows if len(r) > 1 and r[1]]
            except Exception:
                continue
            if len(ser) < 30:
                continue
            cur = ser[-1][1]
            win = ser[-252:] if "52주" in line or "신고가" in line else ser[-252:]
            hi = max(win, key=lambda x: x[1])
            lo = min(win, key=lambda x: x[1])
            oid = f"{nm}"
            if "신고가" in line and cur < hi[1] * 0.98:
                fail(f"신고가 주장 오류 [{oid}]: 현재 종가 {cur:,.0f} vs 52주 고가 "
                     f"{hi[1]:,.0f}(@{hi[0]}) = {cur/hi[1]-1:+.1%} — 신고가 아님. "
                     f"매체 헤드라인이 아니라 data/history 캐시로 확인할 것")
            if "신저가" in line and cur > lo[1] * 1.02:
                fail(f"신저가 주장 오류 [{oid}]: 현재 종가 {cur:,.0f} vs 52주 저가 "
                     f"{lo[1]:,.0f}(@{lo[0]}) = {cur/lo[1]-1:+.1%} — 신저가 아님")


def check_kr_price_band(now: dt.datetime | None = None):
    """국내 지정가 오더가 당일 가격제한폭(±30%) 안인지 검사.

    ★[2026-08-12 실사고] LG전자 익절 지정가 **240,000원**이 당일 상한가 **236,000원**
    (8/11 종가 181,700 × 1.3, 호가단위 1,000원 반영)을 4,000원 초과해 **주문 자체가
    접수 거부**됐다. 판단(무엇을 얼마에 팔까)은 맞았는데 **그 주문이 물리적으로 접수
    가능한지**를 아무도 확인하지 않았다 — 8/1 '분수주는 지정가가 안 걸린다'(AAPL)와
    같은 클래스다. 8/2 '오더북에 들어간 것만 집행된다'의 숨은 전제 =
    **애초에 오더북에 들어갈 수 있는 가격일 것**.

    밴드는 매일 전일 종가로 재계산되므로 **하루짜리 제약**이다 → FAIL이 아니라 WARN으로
    내고, "며칠 뒤면 들어간다"는 판단은 사람이 한다. 기준가는 캐시된 일봉(data/history)의
    직전 종가를 쓰며, 캐시가 없으면 조용히 건너뛴다(네트워크 호출 안 함).
    ⚠️[8/24] 캐시 경로를 **상대경로 → ROOT 기준**으로 고쳤다 — cwd가 레포 밖이면 조용히 건너뛰어 *검사한 척*이 된다(주입 테스트를 짜다 발견). 같은 결함이 `check_history_cache`·`check_high_low_claims`에도 있어 함께 수정.
    ★[9/22] 기준가 선택을 `kr_band_base()`로 일원화(order_check와 같은 함수) — 마감 후엔 오늘 종가,
    장중엔 전일 종가. 舊는 history 캐시 마지막 행만 봐서 캐시가 하루 늦으면 밴드도 하루 늦었다.
    `now`는 주입 테스트용(시각 고정).
    """
    d = load("data/app/tasks.json")
    if not d:
        return
    for o in d.get("orders", []) or []:
        st = str(o.get("status", ""))
        if any(k in st for k in _BLOCKED_STATUS) or "체결" in st or "취소" in st:
            continue
        tk = str(o.get("ticker") or "")
        price = o.get("price")
        if not _is_kr(tk) or not isinstance(price, (int, float)) or price <= 0:
            continue
        act = str(o.get("action", "")) + " " + str(o.get("label", ""))
        if "시장가" in act:
            continue
        # ★[11/1] ⓑ 등록선 오더는 선 점등 전엔 접수하지 않는다 — 미점등 상태의 밴드 초과는 '접수불가'가 아니다.
        line = o.get("register_line") or {}
        if o.get("register_policy") == "b_line" and line.get("cond") == "above" and isinstance(line.get("level"), (int, float)):
            bb0 = kr_band_base(tk, now)
            if bb0 and bb0["base"] < line["level"]:
                continue
        # 기준가 = 적용 세션 직전 거래일의 정규장 종가(kr_band_base). 못 구하면 조용히 건너뛴다.
        # ⚠️ 최신 종가를 못 구해 폴백했으면(stale) 밴드도 낡는다 → 경고에 기준일과 미확보 사실을 병기한다.
        bb = kr_band_base(tk, now)
        if not bb:
            continue
        base, base_date = bb["base"], bb["date"]
        stale = f" ⚠️{bb['want']} 종가 미확보" if bb["stale"] else ""
        # 상·하한은 **각자의 가격대 호가**로 절사/절상한다(9/21 정정 — 舊는 하한에도 상한 쪽 호가를 써서
        # LG전자 기준 202,500원의 하한가를 141,800이 아니라 142,000으로 냈다).
        cap, floor = _kr_band(base)
        oid = o.get("id") or o.get("label") or tk
        if price > cap:
            warn(f"오더 접수불가 우려 [{oid}]: 지정가 {price:,.0f}원 > 상한가 "
                 f"{cap:,}원({bb['session']} 세션 · 기준가 {base:,.0f}원 @{base_date}×1.3{stale}) — 밴드는 매일 재계산되니 "
                 f"기준가(종가)가 {_kr_min_base(price):,}원 이상이면 등록 가능")
        elif price < floor:
            warn(f"오더 접수불가 우려 [{oid}]: 지정가 {price:,.0f}원 < 하한가 "
                 f"{floor:,}원({bb['session']} 세션 · 기준가 {base:,.0f}원 @{base_date}×0.7{stale})")

        # ★[8/13 신설] 시간외단일가(16:00~18:00)는 **당일 종가 ±10%**라는 별도의 더 좁은
        # 밴드를 쓴다(당일 상·하한가 이내라는 조건이 추가로 붙는다).
        # 왜 필요한가: 평일 정훈 폰창은 17:30~20:50이라 국내 주문의 실제 접수 창이
        # **시간외 30분(17:30~18:00)뿐**인 날이 대부분이다. 정규장 ±30%만 검사하면
        # "밴드 안"이라고 통과시켜 놓고 정작 그 30분엔 못 넣는다.
        # 실사고: 8/13 LG전자 240,000원 — 정규장 상한(268,450원)엔 들어가는데
        # 시간외 상한은 종가 206,500×1.1 = 227,150원이라 접수 불가였다.
        # 이건 8/12 d93에 "③시간외단일가 등록 — 기각(별도 가격범위 제약)"으로 이미
        # 적어둔 사실인데 다음날 오더북이 되살렸다 = 산문 기록만으론 재발을 못 막는다.
        #
        # ★[8/19 실측 교정] 최초 문구는 "평일 폰창으론 못 넣는다"고 단정했으나 **틀렸다** —
        # 정훈이 18:49(시간외 종료 후)에 현대차 470,000원·두산로보 90,000원을 걸었고
        # 둘 다 정상 접수돼 '대기 중인 주문'에 남았다(시간외 밴드는 455,000·78,600원).
        # 8/13 정정("토스 국내주식도 예약주문 된다")이 이 함수 문구에 반영되지 않은 것이었다.
        # ⇒ 이 검사는 **접수 불가 경고가 아니라 주문 경로 안내**다: 시간외 즉시체결은 못 노리니
        # 정규장 예약(±30%)으로 걸라는 뜻. WARN 등급 유지(경로를 헷갈리면 실제로 못 넣으므로).
        # ★[9/3 신설 — 시행일 조건부] 2026-09-14부터 **시간외단일가 제도가 폐지**된다.
        #   舊: 시간외단일가 16:00~18:00 · 10분 단위 일괄체결 · **당일 종가 ±10%**
        #   新: 시간외접속매매(애프터마켓) 16:00~20:00 · **정규장과 동일 실시간 체결**
        #       + 프리마켓 07:00~07:50 신설 → 전체 거래시간 07:00~20:00
        #       가격제한폭 = **전일 종가 ±30%로 정규장과 동일** · **지정가 주문만**
        #       제외: ETF·ETN, 당일 정규장 미거래, 투자경고/위험, 이상급등, 관리종목, 초저유동
        #   출처: 한국거래소 — 서울신문·다음(3/21 확정)·이투데이·베타뉴스(9/1) 다출처 [검증]
        #
        # ⚠️ **오늘부터 바꾸면 안 된다.** 9/13까지는 舊 ±10%가 실제 제약이고,
        #   그때 이 검사를 ±30%로 열면 접수 거부될 오더를 통과시킨다(8/12 LG전자 사고의 재발).
        #   반대로 9/14 이후에도 ±10%를 유지하면 **멀쩡한 오더를 막는다**.
        #   ⇒ 시행일로 갈라 자동 전환한다. 날짜가 지나면 이 분기는 죽은 코드가 되지만
        #     **언제 무엇이 바뀌었는지의 기록**으로 남긴다(폐기룰 잔존과 다르다 — 이건 이력이다).
        AFTER_MKT_REFORM = dt.date(2026, 9, 14)
        _today_kst = _kst_now().date()
        if _today_kst >= AFTER_MKT_REFORM:
            # 애프터마켓이 정규장과 같은 밴드를 쓰므로 별도 경고가 불필요하다.
            # 남는 제약은 '지정가만 가능'과 제외종목인데, 우리 국내 오더는 전부 지정가이고
            # 보유 5종목은 제외 대상이 아니다(ETF·관리종목 없음).
            pass
        else:
            aft_cap = int(base * 1.1 // tick * tick)
            aft_floor = int(-(-(base * 0.9) // tick) * tick)
            if floor <= price <= cap and not (aft_floor <= price <= aft_cap):
                warn(f"시간외 즉시주문 불가 [{oid}]: 지정가 {price:,.0f}원이 시간외단일가 밴드 "
                     f"{aft_floor:,}~{aft_cap:,}원(종가 {base:,.0f}원 @{base_date}±10%) 밖 — "
                     f"**정규장 예약주문으로 걸 것**(±30% 밴드 적용). 시간외(16:00~18:00) 즉시 체결을 "
                     f"노리려면 종가 {price/1.1:,.0f}원 이상이어야 한다. "
                     f"※ 9/14부터 이 제약은 사라진다(시간외접속매매 = 정규장과 동일 ±30%)")


def check_target_multiple():
    """목표가가 함의하는 **후행 배수**가 역사 정당구간 상단을 넘으면 선행 EPS 가정을 요구한다.

    ★[2026-08-14 신설·정훈 승인] 9회차 캘리브레이션에서 확인된 유일한 '콜 품질' 결함의 기계화.
    `target_score`가 낸 낙관 편향이 **내재여력과 단조 비례**했고(+17.4 → +22.7 → +39.9 → +58.7%p),
    `multiple_backtest`(16년 EPS×가격)도 같은 방향으로 **상단초과 5종**을 지목했다.

    ⚠️ **그런데 '역사 정당배수 상단으로 캡'을 기계적으로 적용하면 안 된다** — 실측해보니
    5종 전부 캡 적용 목표가가 **현재가 아래**로 떨어져(AAPL -23.1%·MU -31.5%·AVGO -26.3%·
    ORCL -17.1%·ANET -5.3%) 동시 매도 신호가 된다. TTM(후행) 배수는 **이익이 급성장하는
    국면에서 구조적으로 높게** 나오기 때문이다(MU = 메모리 사이클, AVGO·ANET = AI).
    `multiple_backtest` 자신도 *"배수의 타당 범위이지 우리 목표가의 정오 판정이 아니다"*라고 경고한다.
    ⇒ **캡이 아니라 거증책임으로 구현한다**: 상단을 넘는 목표가는 금지가 아니라
      **선행 EPS 가정을 명시**해야 통과한다. 낙관을 막는 게 아니라 **말 없는 낙관**을 막는 것.

    밴드 원장 = `data/app/multiple_bands.json`(`multiple_backtest.py --save`, 주간 R3 갱신).
    원장이 없거나 낡아도 조용히 건너뛴다(네트워크 호출 안 함).
    """
    b = load("data/app/multiple_bands.json")
    d = load("data/app/stocks.json")
    if not b or not d:
        return
    # ★[10/14] 낡은 원장도 말한다 — 8월 이후 두 달간 갱신이 멈춘 채 조용히 소비됐다
    #   (그동안 목표가는 9/9 재산정으로 전부 바뀌었다). 주간 갱신 + 한 번 놓침 = 14일.
    try:
        _age = ((dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()
                - dt.date.fromisoformat(str(b.get("updated"))[:10])).days
    except ValueError:
        _age = None
    if _age is None or _age > 14:
        warn(f"multiple_bands.json 갱신일 {b.get('updated')!r}"
             + (f" — {_age}일 낡음" if _age is not None else " — 날짜 없음")
             + " → `multiple_backtest.py --save`(주간 R3) · 낡은 밴드로 판정 중")
    # ⚠️ [8/14 음성테스트로 즉시 교정] 1차 구현은 토큰 매칭("컨센" 등)이었는데
    #    "컨센 목표 $428" 같은 문구가 거의 모든 코멘트에 있어 **9/9 전부 통과 = 절대 발동 불가**였다.
    #    오늘 정리한 (B)계열('죽은 배선')을 새로 만드는 짓이므로 그 자리에서 조인다.
    #    ⇒ 요구조건 = `target_basis`에 **숫자를 가진 EPS 가정**이 있을 것(EPS $9.55 / EPS 155.56 형태).
    #      코멘트는 보지 않는다 — 근거는 target_basis에 있어야 한다.
    import re as _re
    eps_num = _re.compile(r"EPS[^0-9$]{0,12}\$?\s*\*{0,2}\s*[0-9][0-9,\.]*", _re.I)
    for tk, meta in (b.get("stocks") or {}).items():
        band, imp = meta.get("band"), meta.get("implied")
        if not band or not imp:
            continue
        if imp[0] <= band[1]:          # 하단이 밴드 상단 이내면 '상단초과'가 아니다
            continue
        ent = (d.get("stocks") or {}).get(tk) or (d.get("watchlist") or {}).get(tk)
        if not isinstance(ent, dict):
            continue
        basis = str(ent.get("target_basis") or "")
        if eps_num.search(basis):
            continue
        warn(f"{tk}: 목표가 내재배수 {imp[0]:.0f}~{imp[1]:.0f}x > 역사 정당구간 상단 {band[1]:.1f}x "
             f"(TTM EPS {meta.get('ttm_eps')}) — **선행 EPS 가정을 target_basis에 명시할 것** "
             f"(캡 아님·거증책임. 8/14 캘리브레이션 9회차)")


def check_order_feasibility():
    """tasks.json orders가 토스 주문 제약을 위반하는지 검사.
    지정가 주문인데 수량이 분수(미국) / 1주 미만(국내)이면 그 주문은 낼 수 없다."""
    d = load("data/app/tasks.json")
    if not d:
        return
    pf = load(".claude/skills/portfolio-desk/portfolio.json") or {}
    held = {}
    for reg in ("kr", "us"):
        for h in (pf.get("holdings", {}) or {}).get(reg, []) or []:
            held[h.get("ticker") or h.get("label")] = h.get("shares")

    for o in d.get("orders", []) or []:
        st = str(o.get("status", ""))
        if any(k in st for k in _FRACTION_OK_STATUS):
            continue
        if any(k in st for k in _BLOCKED_STATUS):
            continue                       # 이미 '실행 불가'로 표기됨 — 재경고는 소음
        tk = str(o.get("ticker") or "")
        # ⚠️ 의도 판정은 action·label(선언문)만 본다. note는 산문이라 정정 설명("25%는 분수라
        #    지정가 불가")이 그대로 주문 의도로 오독된다(8/1 위양성 실측).
        act = str(o.get("action", "")) + " " + str(o.get("label", ""))
        sh = o.get("shares")
        oid = o.get("id") or o.get("label") or tk
        wants_limit = ("지정가" in act) or (o.get("price") is not None and "시장가" not in act)

        if _is_kr(tk):
            if isinstance(sh, (int, float)) and 0 < sh < 1:
                fail(f"오더 실행불가 [{oid}]: 국내는 분수주 미지원인데 수량 {sh}주 — 정수 1주 이상으로")
            continue

        # 미국: 지정가는 정수주만
        if wants_limit and isinstance(sh, (int, float)) and sh > 0 and abs(sh - round(sh)) > 1e-9:
            fail(f"오더 실행불가 [{oid}]: 미국 지정가는 정수주 전용인데 수량 {sh}주(분수) — "
                 f"시장가로 바꾸거나 정수주로 조정")

        # 트림인데 '보유의 N%'를 지정가로 팔려는 경우: 그 비율이 분수면 지정가 불가
        m = re.search(r"(\d{1,3})\s*%", act)
        if wants_limit and m and tk in held and isinstance(held[tk], (int, float)):
            pct = int(m.group(1))
            if 0 < pct < 100:
                q = held[tk] * pct / 100.0
                if q < 1:
                    warn(f"오더 설계 모순 [{oid}]: 보유 {held[tk]}주의 {pct}% = {q:.4f}주(분수)라 "
                         f"지정가 불가 — 지정가로 낼 수 있는 최소 단위는 정수 1주"
                         f"(= 보유의 {100/held[tk]:.1f}%). 비율과 주문방식 중 하나를 고쳐야 함")

# ── C-2. 집행 배선 가드 [8/2 신설 — '신호는 났는데 집행이 안 따라간' 7주 진단] ──
#  근거(실측): 보고서 산문에 현대차·두산로보 트림이 8~9회 등장했으나 tasks.json orders에는
#  단 한 번도 등록된 적이 없다(git log -S 0건). 반대로 실제 체결된 7건(AAPL·MU·TSLA·삼성·
#  VOO·GOOGL)은 전부 orders에 등록돼 있었다. ⇒ **오더북에 들어간 것만 집행된다.
#  산문에 남은 판단은 증발한다.** 손실의 68.7%가 이 경로로 방치된 ⭐2 두 종목에서 나왔다.
_NO_DECISION = {"관망", "—", "-", "", "보류", "대기", "홀딩", "홀드", "유지"}
# 결정으로 인정하는 최소 요건: 가격·수량 / 재검토 트리거 / 기한 중 하나라도 박혀 있을 것
_DECISION_MARK = re.compile(
    r"\d|트리거|조건|재검토|기한|까지|이하|이상|청산|트림|실적|게이트|D\+|월|일"
)

def check_low_star_action():
    """⭐2 이하 보유 종목은 '관망'으로 넘어갈 수 없다 — 명시적 결정을 강제.

    ⭐2는 우리 채점기가 낸 경고 신호다. 그 신호에 대해 매 보고서가 내놓아야 하는 건
    '관망' 두 글자가 아니라 ①트림 오더(가격·수량) 또는 ②홀드 + 재검토 트리거·기한이다.
    둘 다 없으면 그 종목은 채점만 되고 관리되지 않는 상태 = 49일 방치의 재생산.

    ★[8/29 정훈 승인 — 방향 권장을 철회하고 중립화] 舊 문구는 8/22 실측을 근거로
      *"⭐1은 트림이 맞다(알파 -8.75%) / ⭐2는 팔면 손해였다(+3.31%)"*고 **방향을 권장**했다.
      8/29 재검정에서 그 두 숫자가 **단일 종목의 산물**임이 확인됐다:
        · ⭐1 n=12 = **두산로보 한 종목의 12일치**. 종목 1개는 통계가 아니다.
        · ⭐2 n=130 = 5종목이지만 **NAVER(+22.2%·n33)가 버킷을 지배**한다.
          `star_validate` LOO에서 NAVER를 빼면 ⭐5-⭐2 격차가 -7.60→-0.99%p로 소멸한다.
      같은 날 같은 오염 표본이 `STAR_PROB` 재보정에도 박혀 ⭐2>⭐3 **비단조**를 만들었다
      (8/29 단조 복원 + check_star_prob_monotonic 가드 신설).
    ⇒ **결정 강제(이 FAIL)는 유지하되 방향 권장은 제거한다.** ⭐2 이하가 '관망'으로
      넘어가지 못하게 막는 근거는 알파 통계가 아니라 **8/2 실측**이다
      (7주 손실의 68.7%가 ⭐2 두 종목 · 산문 트림 8~9회 vs orders 0회) — 그건 그대로 유효하다.
    ⚠️ "무엇을 할지"는 표본이 답하지 못한다. **트림이냐 홀드냐는 PM이 종목별로 판단**하고,
      이 가드는 **판단을 했는지만** 본다."""
    st = load("data/app/stocks.json")
    tk = load("data/app/tasks.json")
    if not st or not tk:
        return
    ordered = {str(o.get("ticker") or "") for o in (tk.get("orders") or [])}
    for t, v in (st.get("stocks") or {}).items():
        stars = v.get("stars")
        if not isinstance(stars, int) or stars > 2:
            continue
        trim = str(v.get("trim") or "").strip()
        core = re.sub(r"[()（）\s]|모멘텀|코어", "", trim)
        has_order = t in ordered
        decided = bool(_DECISION_MARK.search(trim)) and core not in _NO_DECISION
        if not has_order and not decided:
            # [8/29] 방향 권장 철회 — 근거였던 두 알파가 단일 종목의 산물이었다.
            rec = ("트림 오더 또는 '홀드 + 재검토 트리거·기한' 중 하나를 명시 "
                   "(⚠️ 어느 쪽이 유리한지는 표본이 답하지 못한다 — ⭐1 n=12는 두산로보 1종목, "
                   "⭐2 알파는 NAVER 1종목이 지배. 방향은 종목별 PM 판단)")
            fail(f"{t}: ⭐{stars}인데 trim='{trim}' = 무결정 방치 — "
                 f"트림 오더(tasks.json orders)를 걸든 '홀드 + 재검토 트리거·기한'을 명시하든 "
                 f"결정을 내려야 한다('관망'은 결정이 아님). 권장 = {rec}")
        elif not has_order:
            warn(f"{t}: ⭐{stars} 종목이 orders에 없음 — 산문 결정('{trim[:30]}')이 "
                 f"오더로 배선되지 않으면 집행되지 않는다(7주 실측)")

def check_prose_order_link(rel):
    """보고서 산문이 보유 종목의 트림/매도/청산을 말하는데 orders에 없으면 경고.

    산문↔오더북 단절이 집행 실패의 실제 경로였다. 말한 것과 등록한 것을 기계가 대조한다."""
    tk = load("data/app/tasks.json")
    if not tk or not rel:
        return
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return
    ordered = {str(o.get("ticker") or "") for o in (tk.get("orders") or [])}
    txt = open(p, encoding="utf-8").read()
    act = re.compile(r"(트림|매도|청산)")
    for t, aliases in HOLDINGS.items():
        if t in ordered:
            continue
        hits = 0
        for ln in txt.splitlines():
            if act.search(ln) and any(a in ln for a in aliases):
                hits += 1
        if hits >= 3:                       # 스치듯 1~2회는 서술, 3회+는 의도로 본다
            warn(f"{t}: 보고서에서 트림/매도를 {hits}회 논하면서 orders 미등록 — "
                 f"오더로 옮기지 않으면 다음 세션에 사라진다(현대차 8회·두산로보 9회 전례)")

def check_pending_decisions(today=None):
    """'정훈 결정 대기'가 며칠째 방치 중인지 — 결정 큐에 SLA를 건다.

    d21(GOOGL 재배치 지정가 상향)이 7/7부터 26일째 미결이었다. 대기 항목은 아무도
    재촉하지 않으면 영원히 대기한다 → 7일 초과 WARN, 14일 초과 FAIL로 끌어올린다."""
    p = os.path.join(ROOT, "data/app/decisions.jsonl")
    if not os.path.exists(p):
        return
    today = today or dt.date.today()
    pend = re.compile(r"결정\s*대기|결정대기|택1|승인\s*대기|정훈\s*확인\s*요망")
    for ln in open(p, encoding="utf-8"):
        ln = ln.strip()
        if not ln:
            continue
        try:
            r = json.loads(ln)
        except Exception:
            continue
        if str(r.get("status")) == "closed":
            continue
        blob = f"{r.get('topic','')} {r.get('decision','')} {r.get('status','')}"
        if not pend.search(blob):
            continue
        try:
            d0 = dt.date.fromisoformat(str(r.get("date"))[:10])
        except Exception:
            continue
        age = (today - d0).days
        if age > 14:
            fail(f"결정 대기 {age}일 방치 [{r.get('id')}] {str(r.get('topic'))[:60]} — "
                 f"정훈에게 다시 올리거나 PM 디폴트로 종결할 것")
        elif age > 7:
            warn(f"결정 대기 {age}일 [{r.get('id')}] {str(r.get('topic'))[:60]} — 재촉 필요")

# ── D. 버전 정합: CLAUDE.md/stocks/tasks 가 최신 보고서를 가리키는가(stale 방지) ─
def latest_version():
    rdir = os.path.join(ROOT, "docs/reports")
    vs = [ver(f) for f in os.listdir(rdir) if re.match(r"report_v\d+", f)]
    vs = [v for v in vs if v is not None]
    return (max(vs) if vs else None)

def _report_file_times():
    """docs/reports 내 report_v* 파일별 '유효 시각'(epoch).
    [7/13 교정] fresh clone은 모든 파일 mtime이 클론 시각으로 뭉개져 mtime 비교가
    비결정적(v47 본편·시나리오 부록이 같은 커밋인데 가짜 FAIL 난 실사고) → 정본 시각 = git
    최종 커밋시각. 단 워킹트리에서 수정/미추적인 파일(방금 쓴 새 보고서 — validate는 커밋 전
    실행이 정상 플로우)은 mtime이 진실. git 불가 환경이면 전부 mtime 폴백(구 동작)."""
    rdir = os.path.join(ROOT, "docs/reports")
    files = [f for f in os.listdir(rdir) if re.match(r"report_v\d+_", f)]
    commit_t, dirty = {}, None
    try:
        log = subprocess.run(["git", "-C", ROOT, "log", "--pretty=%ct", "--name-only",
                              "--", "docs/reports"], capture_output=True, text=True, timeout=30)
        if log.returncode == 0:
            cur = None
            for line in log.stdout.splitlines():
                s = line.strip()
                if not s:
                    continue
                if s.isdigit():
                    cur = int(s)
                elif cur is not None:
                    commit_t.setdefault(os.path.basename(s), cur)  # log는 최신순 → 첫 값 = 최종 커밋
        st = subprocess.run(["git", "-C", ROOT, "status", "--porcelain", "--", "docs/reports"],
                            capture_output=True, text=True, timeout=30)
        if st.returncode == 0:
            dirty = {os.path.basename(l[3:].split(" -> ")[-1].strip().strip('"'))
                     for l in st.stdout.splitlines() if len(l) > 3}
    except Exception:
        commit_t, dirty = {}, None
    eff = {}
    for f in files:
        if f in commit_t and (dirty is not None and f not in dirty):
            eff[f] = commit_t[f]
        else:
            try:
                eff[f] = os.path.getmtime(os.path.join(rdir, f))
            except OSError:
                eff[f] = 0
    return eff

def newest_report_files():
    """최신 보고서 '파일 집합'(버전+유효시각 최댓값) — intra-version stale 감지용.
    같은 커밋으로 함께 들어온 파일들(본편+부록 등 동시각 tie)은 같은 세션 산출물이므로
    집합으로 취급: source_report가 집합의 어느 멤버를 가리켜도 stale 아님."""
    eff = _report_file_times()
    if not eff:
        return []
    key = lambda f: (ver(f) or 0, eff[f])
    top = max(key(f) for f in eff)
    return sorted(f for f in eff if key(f) == top)

def newest_report_file():
    """최신 보고서 파일 1개(집합 대표 — 날짜 추출 등 단일값 용도)."""
    fs = newest_report_files()
    return fs[-1] if fs else None

def check_versions(latest):
    if latest is None:
        warn("docs/reports/ 에 report_v*.md 없음"); return
    newest_set = newest_report_files()
    st = load("data/app/stocks.json")
    if st and ver(st.get("source_report")) and ver(st.get("source_report")) < latest:
        fail(f"stocks.json source_report=v{ver(st.get('source_report'))} < 최신 v{latest} (정본 stale)")
    # [7/2 신설·7/13 git시각 교정] intra-version stale: v번호는 같아도 같은 날 아침→EXEC 등
    # 최신 '파일 집합'에 없으면 FAIL. (v37 아침 서사가 EXEC 폭락 뒤에도 앱에 남았던 사고 재발 방지)
    elif st and newest_set:
        sr_base = os.path.basename(st.get("source_report") or "")
        if ver(sr_base) == latest and sr_base not in newest_set:
            fail(f"stocks.json source_report={sr_base} ≠ 최신 파일 {'/'.join(newest_set)} "
                 f"(같은 v{latest} 내 stale — EXEC/밤 대화 등 부록 세션도 stocks.json 동기화 의무)")
    tk = load("data/app/tasks.json")
    if tk and ver(tk.get("source_report")) and ver(tk.get("source_report")) < latest:
        warn(f"tasks.json source_report=v{ver(tk.get('source_report'))} < 최신 v{latest}")
    elif tk and newest_set:
        tk_base = os.path.basename(tk.get("source_report") or "")
        if ver(tk_base) == latest and tk_base not in newest_set:
            warn(f"tasks.json source_report={tk_base} ≠ 최신 파일 {'/'.join(newest_set)} (intra-version stale)")
    # CLAUDE.md (자동로드 지도). 한/영 하이브리드 토큰 모두 인식.
    cp = os.path.join(ROOT, "CLAUDE.md")
    if os.path.exists(cp):
        txt = open(cp, encoding="utf-8").read()
        m = (re.search(r"최신[^\n]*?v(\d+)", txt) or re.search(r"현재[^\n]*?\bv(\d+)\b", txt)
             or re.search(r"(?:latest|current)[^\n]*?\bv(\d+)\b", txt, re.I))
        if m and int(m.group(1)) < latest:
            fail(f"CLAUDE.md 현재상태 = v{m.group(1)} < 최신 v{latest} (지도가 stale — 새 세션이 옛 상태로 출발)")
        elif not m:
            warn("CLAUDE.md 에서 현재 버전 토큰을 못 찾음 (검증 생략)")
    # config_overview.md (인덱스/지도). v28→v31 stale 재발 방지 [2026-06-25].
    op = os.path.join(ROOT, "docs/config_overview.md")
    if os.path.exists(op):
        otxt = open(op, encoding="utf-8").read()
        om = re.search(r"현재[^\n]*?\bv(\d+)\b", otxt) or re.search(r"정본[^\n]*?\bv(\d+)\b", otxt)
        if om and int(om.group(1)) < latest:
            fail(f"config_overview.md 정본 = v{om.group(1)} < 최신 v{latest} (인덱스 stale)")

def check_claude_map():
    """CLAUDE.md의 '보유 N종목' 지도가 HOLDINGS 정본과 어긋나는지.

    [11/21 R3 신설] check_versions는 **보고서 번호**만 봤다. 그래서 11/10 MSFT·11/13 ANET·
    11/20 국내 3종·TSLA 정리가 HOLDINGS에는 다 반영됐는데 CLAUDE.md는 '보유 13종목
    (…MSFT·ANET·두산로보·현대차·NAVER)'로 굳어 있었고, **새 세션이 없는 종목을 보유로 읽고
    출발했다.** 숫자와 이름을 둘 다 본다 — 숫자만 보면 '13'을 '9'로 고치고 이름을 안 고치는
    절반 수정이 통과한다.
    """
    cp = os.path.join(ROOT, "CLAUDE.md")
    if not os.path.exists(cp):
        _check_agent_holdings()              # ★[감사 C3] 데스크 보유 줄은 CLAUDE.md 유무와 무관하게 본다
        return
    txt = open(cp, encoding="utf-8").read()
    # 굵게 표시된 지도 줄(**보유 N종목**)만 본다 — 가드 표·이력 서술의 '보유 15종목 판독 불변'
    # 같은 과거 언급까지 잡으면 위양성이 난다(11/21 신설 당일 실측).
    m = re.search(r"\*\*보유\s*(\d+)\s*종목\*\*", txt)
    n = len(HOLDINGS)
    if m and int(m.group(1)) != n:
        fail(f"CLAUDE.md '보유 {m.group(1)}종목' ≠ HOLDINGS 정본 {n}종목 "
             f"(지도가 stale — 새 세션이 없는 종목을 보유로 읽고 출발한다)")
    # 이름 축: 보유가 끝난 종목이 아직 '보유'로 적혀 있나. 보유 줄만 본다(이력 서술은 제외).
    line = next((l for l in txt.splitlines() if re.search(r"\*\*보유\s*\d+\s*종목\*\*", l)), None)
    if line:
        head = line.split("—")[0]            # 정정·이력 주석 앞까지만
        cur = set()
        for t, al in HOLDINGS.items():
            cur.update([t, t.split(".")[0]] + list(al))
        # 과거 보유였다가 빠진 이름이 현재 명단처럼 괄호 안에 남아 있으면 잡는다
        for gone in ("MSFT", "ANET", "META", "AAPL", "TSLA", "두산로보", "현대차", "NAVER"):
            if gone in cur:
                continue
            if re.search(r"[(·/]\s*" + re.escape(gone), head):
                fail(f"CLAUDE.md 보유 줄에 이미 정리된 '{gone}'이 현재 보유로 남아 있다 "
                     f"(HOLDINGS에 없다 — 숫자만 고치고 이름을 안 고친 절반 수정)")
                break
    _check_agent_holdings()


# ★[2026-11-22 감사 C3] 데스크 에이전트의 보유 줄 — 계약(11/22): `- **Holdings**:` 줄엔 **현재 보유만**
#   (국내 = 한글명(티커) · 미국 = 티커), 정리한 이름은 따로 `- **정리(추적만)**:` 줄에.
_AGENT_HOLD_LINE = re.compile(r"^\s*-\s*\*\*Holdings\*\*\s*[:：]\s*(.*)$")
_SECTOR_DESKS = ("semi-ai-desk.md", "power-physical-desk.md", "bigtech-platform-desk.md")
_TICKER_TOKEN = re.compile(r"^(?:\d{6}(?:\.K[SQ])?|[A-Z][A-Z0-9]{0,5}(?:[.\-][A-Z])?)$")


def _agent_holding_tokens(rest: str) -> list:
    """`- **Holdings**:` 뒤 본문 → 정규화된 토큰 목록. ※·' — ' 뒤 주석은 버린다(이력 서술 위양성 방지 —
    check_claude_map의 '—' 앞 자르기와 같은 규칙). 토큰 = 괄호 안 티커가 있으면 그것, 없으면 맨 이름/티커."""
    head = re.split(r"※|\s[—–]\s|\(정본|\s\*\(", rest)[0]
    out = []
    for tok in re.split(r"[,，、/]|\s·\s|·", head):
        tok = tok.strip().strip("*`").strip()
        if not tok or re.fullmatch(r"(?:없음|none|n/?a|-)", tok, re.I):
            continue
        m = re.search(r"\(([0-9A-Za-z.\-]+)\)", tok)
        if m and _TICKER_TOKEN.match(m.group(1).upper()):
            out.append(m.group(1).upper())
            continue
        out.append(re.sub(r"\(.*?\)", "", tok).strip())
    return [t for t in out if t]


def _check_agent_holdings():
    """★[2026-11-22 감사 C3] .claude/agents/*.md의 `- **Holdings**:` 줄을 HOLDINGS 정본과 대조한다.

    舊 check_claude_map은 CLAUDE.md 굵은 줄 하나만 봤다 — 11/22 실측 bigtech-platform-desk.md
    'META, MSFT, AAPL, GOOGL, ORCL, NAVER' · power-physical 두산로보·현대차 · 보유 중인 SPCX는 담당 데스크가
    없었다. 데스크는 그 줄을 지시로 읽고 판 종목을 보유로 분석한다(11/21 R3 사고의 서브에이전트 층 재현).
      ① 줄에 HOLDINGS에 없는 이름·티커 = FAIL(낡은 데스크 지시)
      ② ETF 외 보유 종목이 섹터 데스크 3개 어느 줄에도 없음 = WARN(담당 없음 · 배정은 PM)
    `- **정리(추적만)**:` 줄은 보지 않는다(계약)."""
    adir = os.path.join(ROOT, ".claude", "agents")
    if not os.path.isdir(adir):
        return
    names = {}
    for t, al in HOLDINGS.items():
        for k in [t, t.split(".")[0]] + list(al):
            names[k.upper()] = t
    covered, seen_sector = set(), False
    for fn in sorted(os.listdir(adir)):
        if not fn.endswith(".md"):
            continue
        try:
            lines = open(os.path.join(adir, fn), encoding="utf-8").read().splitlines()
        except OSError:
            continue
        for i, ln in enumerate(lines, 1):
            m = _AGENT_HOLD_LINE.match(ln)
            if not m:
                continue
            if fn in _SECTOR_DESKS:
                seen_sector = True
            gone = []
            for tok in _agent_holding_tokens(m.group(1)):
                key = tok.upper()
                tk = names.get(key) or names.get(key.split(".")[0])
                if tk is None:
                    gone.append(tok)
                elif fn in _SECTOR_DESKS:
                    covered.add(tk)
            if gone:
                fail(f".claude/agents/{fn}:{i} Holdings 줄에 보유 아닌 이름 {', '.join(gone[:6])} — "
                     f"HOLDINGS 정본에 없다(낡은 데스크 지시 · 판 종목은 '- **정리(추적만)**:' 줄로 옮길 것)")
    if not seen_sector:
        return
    lost = [t for t in HOLDINGS if t not in ETF_NO_SCORE and t not in covered]
    if lost:
        warn(f"보유 종목 담당 섹터 데스크 없음 — {', '.join(lost)} "
             f"(semi-ai·power-physical·bigtech-platform 어느 Holdings 줄에도 없다 · 배정은 PM — portfolio.json desk 필드)")


# ★[2026-11-22 감사 C4·C8·AX-F-07 · K1] 체크아웃 동기화 — 이 워킹트리가 origin/main보다 뒤처졌거나
#   정본이 로컬에만 있는지(오프라인 · fetch 없음 · 마지막 fetch/publish 기준).
#   K1 실사고: 11/20 17:01 뒤 로컬 HEAD가 이틀 멈춘 동안 refs/remotes/origin/main은 git_sync 덕에 신선했다(v141 수신).
#   그런데 세션 훅·validate는 로컬 glob만 봐서 v140을 최신으로 안내했다 — `rev-list HEAD..origin/main` 하나로 보였다.
CANON_PATHS = ("data/app/trades.jsonl", ".claude/skills/portfolio-desk/portfolio.json", "data/app/decisions.jsonl",
               "data/app/tasks.json", "data/app/stocks.json", "CLAUDE.md", "docs/master.md")
CANON_DIRTY_WARN_H = 3.0


def _canon_dirty_hours(now_ts=None) -> dict:
    """정본 중 워킹트리에서 수정 중인 파일 → 마지막 수정 후 경과 시간(h). git 불가면 빈 dict."""
    import time as _time
    try:
        r = subprocess.run(["git", "-C", ROOT, "status", "--porcelain", "--"] + list(CANON_PATHS),
                           capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
    except Exception:                            # noqa: BLE001
        return {}
    if r.returncode != 0:
        return {}
    now_ts = now_ts or _time.time()
    out = {}
    for ln in r.stdout.splitlines():
        if len(ln) < 4:
            continue
        rel = ln[3:].split(" -> ")[-1].strip().strip('"')
        try:
            out[rel] = (now_ts - os.path.getmtime(os.path.join(ROOT, rel))) / 3600.0
        except OSError:
            continue
    return out


def check_checkout_sync(state=None, dirty=None):
    """★[2026-11-22 감사 C4·C8·AX-F-07 · K1] 체크아웃이 origin/main과 맞는가 — 오프라인 판정.

      ① origin 최신 보고서 > 로컬 최신 = FAIL — 지금 쓰는 보고서는 번호가 겹치거나 옛 판 위에서 되돌린다
      ② 사람이 쓴 커밋(봇 제외)에 뒤처짐 = WARN → `git_sync.py --ff-only`
      ③ git_sync가 옛 판 위 수정으로 보존한 파일(kept) = WARN — 그대로 커밋하면 업스트림 변경을 되돌린다
      ④ 정본 경로를 건드린 로컬 커밋이 origin에 없음(ahead_canon) = WARN — 다음 세션·클라우드가 못 본다
      ⑤ 정본 파일이 3시간 넘게 미커밋 = WARN(**FAIL 아님** — 공유 워킹트리에서 다른 세션이 작업 중일 수 있다)
    state = git_sync.status() 형식(주입 테스트용) · dirty = {경로: 경과h}(주입 테스트용).
    ⚠️ origin ref는 마지막 fetch/publish 시각까지만 신선하다 — 메시지에 ref 나이를 적는다.
    git·모듈이 없는 환경(클라우드 CI·임시 픽스처)이면 조용히 건너뛴다."""
    import time as _time
    if state is None:
        if not os.path.exists(os.path.join(ROOT, ".git")):
            return
        try:
            import git_sync as _gs
            state = _gs.status(ROOT)
        except Exception:                        # noqa: BLE001 — 모듈 미배포·git 오류 = 건너뜀
            return
    st = state or {}
    age = ""
    lf = st.get("last_fetch_ok")
    if isinstance(lf, (int, float)) and lf > 0:
        age = f" · origin ref = 마지막 fetch {(_time.time() - lf) / 3600:.1f}h 전 기준"
    br = st.get("branch") or "detached"
    ol, ll = st.get("origin_latest"), st.get("local_latest")
    if isinstance(ol, int) and isinstance(ll, int) and ol > ll:
        fail(f"origin/main에 보고서 v{ol}가 있는데 이 체크아웃의 최신은 v{ll} — 지금 쓰면 번호가 겹치거나 옛 판 위에서 "
             f"되돌린다(K1). 먼저 `python3 .claude/skills/portfolio-desk/scripts/git_sync.py --ff-only` "
             f"(브랜치 {br}{age})")
    nb = st.get("behind_nonbot")
    if isinstance(nb, int) and nb > 0:
        warn(f"체크아웃이 origin/main보다 {st.get('behind')}커밋 뒤(사람 커밋 {nb}) — 브랜치 {br}. "
             f"`git_sync.py --ff-only`로 따라갈 것{age}")
    kept = st.get("kept") or {}
    if kept:
        ks = sorted(kept)
        warn(f"옛 판 위 수정으로 보존된 파일 {len(ks)}개 — {', '.join(ks[:5])}{' 외' if len(ks) > 5 else ''} "
             f"(git_sync kept · 그대로 커밋하면 업스트림 변경을 되돌린다 → 최신 판 위에 다시 적용)")
    if st.get("kept_corrupt"):
        warn("git_sync kept 기록이 깨졌다 — 옛 판 위 수정 여부를 판정할 수 없다(.git/ 안 git_sync 상태 파일 확인)")
    ac = st.get("ahead_canon") or []
    if ac:
        warn(f"정본 경로를 건드린 로컬 커밋이 origin/main에 없다 — {', '.join(ac[:5])}{' 외' if len(ac) > 5 else ''} "
             f"(정본 미푸시 · 다음 세션·클라우드가 못 본다 · 브랜치 {br}{age})")
    if dirty is None:
        dirty = _canon_dirty_hours()
    old = sorted(((p, h) for p, h in (dirty or {}).items() if h > CANON_DIRTY_WARN_H), key=lambda x: -x[1])
    if old:
        warn("정본 미커밋 " + ", ".join(f"{p}({h:.0f}h)" for p, h in old[:5])
             + f" — {CANON_DIRTY_WARN_H:.0f}시간 넘게 워킹트리에만 있다(다른 세션 작업 중이 아니면 커밋·푸시)")


# ── E. 보고서 파일(선택): 디스클레이머 1회·STATE SNAPSHOT·보유 전종목 등장 ──────
def latest_report_path(latest):
    rdir = os.path.join(ROOT, "docs/reports")
    cands = [f for f in os.listdir(rdir) if re.match(rf"report_v{latest}_", f)]
    return os.path.join("docs/reports", sorted(cands)[0]) if cands else None

def check_report(rel):
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        fail(f"보고서 파일 없음: {rel}"); return
    txt = open(p, encoding="utf-8").read()
    dc = len(re.findall(r"투자\s*자문\s*아님", txt))
    if dc > 1:
        warn(f"{rel}: 디스클레이머 '투자 자문 아님' {dc}회 (파일 끝 1회만 — 정훈 지적)")
    if "STATE SNAPSHOT" not in txt:
        fail(f"{rel}: STATE SNAPSHOT 블록 없음 (연속성 백본 누락)")
    absent = [t for t, al in HOLDINGS.items()
              if not any(a in txt for a in al) and t not in txt]
    if absent:
        warn(f"{rel}: 본문에 안 보이는 보유종목 {absent} (풀표 누락 가능 — 확인)")

# ── F. 정본 일관성: portfolio.json(원가·trigger 기계정본) ↔ stocks.json(앱 정본) ─
def check_consistency():
    pf = load(".claude/skills/portfolio-desk/portfolio.json")
    sj = load("data/app/stocks.json")
    if not pf or not sj:
        return
    flat = pf.get("holdings", {}).get("kr", []) + pf.get("holdings", {}).get("us", [])
    pf_tk = {x.get("ticker") for x in flat}
    sj_tk = set(sj.get("stocks", {}).keys())
    if pf_tk - sj_tk:
        fail(f"portfolio.json holdings에만(stocks 누락): {sorted(pf_tk - sj_tk)}")
    if sj_tk - pf_tk:
        fail(f"stocks.json에만(portfolio holdings 누락): {sorted(sj_tk - pf_tk)} — pnl·trigger가 못 봄")
    for x in flat:
        if not x.get("cost"):
            fail(f"portfolio.json {x.get('ticker')}: cost(원가) 없음 — 수익률 정본 누락")
    pf_w = {x.get("ticker") for x in pf.get("watchlist", [])}
    sjw = sj.get("watchlist", {})
    sj_w = set(sjw.keys()) if isinstance(sjw, dict) else {x.get("ticker") for x in sjw}
    if pf_w != sj_w:
        warn(f"워치 불일치 portfolio↔stocks: portfolio만 {sorted(pf_w - sj_w)} / stocks만 {sorted(sj_w - pf_w)}")

def check_hunter():
    """경제사냥꾼 앱 데이터 동기화 게이트.
    ① latest_videos 요약 필드(summary) 누락 = 앱 상세 '—' 빈칸 → FAIL/WARN.
    ② hunter_log.md 날짜 vs hunter_archive.json 날짜 비교 → 로그에만 있는 날짜=아카이브 정체 FAIL.
       [7/4 격상] latest_videos는 커버로 치지 않는다 — 앱 '전체 영상 아카이브' 화면은
       archive만 읽으므로 latest에만 있으면 화면에서 통째로 빠진다(7/3 정체 재발 원인).
       build_app_data.py가 latest→archive 자동 롤오버하므로 빌드만 돌리면 해소."""
    hu = load("data/app/hunter.json")
    arch = load("data/app/hunter_archive.json")
    if not hu:
        return
    lv = hu.get("latest_videos", [])
    for i, v in enumerate(lv):
        has_sum = bool((v.get("summary") or "").strip())
        has_note = bool((v.get("note") or "").strip())
        title = v.get("title", f"#{i}")
        if not has_sum and not has_note:
            fail(f"hunter latest_videos '{title}': 요약(summary) 없음 — 앱 상세가 '—' 빈칸")
        elif not has_sum and has_note:
            warn(f"hunter latest_videos '{title}': 정본 키는 'summary'인데 'note'로 들어옴 — summary로 교정 권고")

    # 커버리지 갭: 로그 날짜가 hunter_archive.json에 실제 반영됐는지 (latest는 커버 아님)
    log_path = os.path.join(ROOT, "docs/research/hunter_log.md")
    if os.path.exists(log_path):
        txt = open(log_path, encoding="utf-8").read()
        log_dates = set(re.findall(r"^#{2,3}\s+(\d{4}-\d{2}-\d{2})", txt, re.M))
        latest_dates = {v.get("date") for v in lv if v.get("date")}
        arch_dates = set()
        if isinstance(arch, dict):
            arch_dates = {v.get("date") for v in arch.get("videos", []) if v.get("date")}
        # 내부 구멍(=앱 최신일보다 오래됐는데 빠진 날짜)만 대상.
        # 로그 헤더가 브리핑 날짜(영상 업로드일보다 하루 뒤)인 경우가 있어
        # (archive ∪ latest) 최신일보다 '새로운' 로그 날짜는 오탐이므로 제외.
        #
        # [2026-08-24 정정] 위 주석의 '하루 뒤' 톨러런스가 "지금 이 순간 최신"에만
        # 적용돼 있었다 — frontier가 하루 더 전진하면(다음날 새 영상이 archive에 들어오면)
        # 예전엔 봐줬던 브리핑 헤더가 그대로 FAIL로 뒤집힌다(실측: 2026-08-23 헤더가
        # 8/24 신규 영상 반영 직후 FAIL 전환 — 콘텐츠는 그대로인데 frontier만 움직였다).
        # ⇒ '가장 최신 헤더만 봐준다'가 아니라 **frontier 기준 1일 이내 헤더는 상시 톨러런스**로
        # 바꾼다(브리핑 헤더는 원래 구조상 항상 다음날 표기될 수 있으므로).
        all_dates = arch_dates | latest_dates
        if all_dates:
            newest = max(all_dates)
            try:
                newest_d = dt.date.fromisoformat(newest)
            except ValueError:
                newest_d = None
            # [2026-09-03 재정정] 위 8/24 수정도 **여전히 frontier 상대**였다 —
            # 톨러런스를 1일→2일로 넓혔을 뿐 기준점이 움직이는 값이라, 영상이 없는 날짜의
            # 브리핑 헤더는 frontier가 3일만 더 가면 **반드시** FAIL로 뒤집힌다.
            # 실측: `## 2026-08-30 — 대화형 최신화 5편 (8/28 23:00~8/29 21:56)` 헤더가
            # frontier 9/2가 되자 FAIL(콘텐츠는 그대로, 다룬 영상 8/28·8/29는 아카이브에 있다).
            # ⇒ 기준을 **헤더 자신**으로 옮긴다: "이 로그 세션이 다룬 영상이 아카이브에 있나".
            #   로그 세션은 직전 며칠치 영상을 묶어 쓰므로 [d-3, d] 구간에 영상이 있으면 커버된 것이다.
            #   frontier와 무관해져 시간이 지나도 판정이 뒤집히지 않는다.
            arch_ds = set()
            for s in arch_dates:
                try:
                    arch_ds.add(dt.date.fromisoformat(s))
                except (ValueError, TypeError):
                    pass

            def _covered_by_session(d):
                """헤더 날짜 d의 로그 세션이 다룬 영상이 아카이브에 있나 (d-3 ~ d)."""
                try:
                    dd = dt.date.fromisoformat(d)
                except ValueError:
                    return False
                return any((dd - a).days in (0, 1, 2, 3) for a in arch_ds)

            missing = sorted(d for d in log_dates
                              if d not in arch_dates and d <= newest and not _covered_by_session(d))
            if missing:
                fail(f"hunter 아카이브 정체(로그엔 있으나 hunter_archive.json 미반영): {missing}"
                     " — build_app_data.py 실행 시 latest→archive 자동 롤오버로 해소")

    # 스키마 게이트 [7/4 실사고]: tickers가 문자열이면 앱 renderArchive가 forEach에서
    # 크래시 → 화면 전체 "데이터 로딩 중" 멈춤. 빌드가 자동 교정하므로 FAIL=빌드 미실행 신호.
    if isinstance(arch, dict):
        bad = [str(v.get("title", "?"))[:28] for v in arch.get("videos", [])
               if not isinstance(v.get("tickers"), list)]
        if bad:
            fail(f"hunter_archive tickers 비리스트 {len(bad)}건(앱 아카이브 화면 크래시): {bad[:3]}"
                 " — build_app_data.py 실행하면 자동 교정")

def check_feeds():
    """[7/7 신설] 외부 채널(수페TV·지식인사이드) feeds.json 게이트 — 신규라 WARN 수준.
    안정화(2~3주) 후 check_hunter처럼 FAIL 승격 검토."""
    fd = load("data/app/feeds.json")
    if not fd:
        return
    for slug, ch in (fd.get("channels") or {}).items():
        name = ch.get("name", slug)
        for i, v in enumerate(ch.get("latest_videos", [])):
            if not (v.get("summary") or "").strip() and not (v.get("note") or "").strip():
                warn(f"feeds[{name}] latest_videos '{v.get('title', f'#{i}')}': summary 없음 — 앱 빈칸")
            if not isinstance(v.get("tickers", []), list):
                warn(f"feeds[{name}] '{v.get('title', '?')[:28]}': tickers 비리스트 — 리스트로 교정할 것")


def check_guru():
    """[7/23 신설] 대가 13F 흐름 guru_flows.json 게이트 — 분기 cadence라 WARN 수준
    (13F는 분기말 후 ~45일 지연 → 일일 보고서를 FAIL로 막지 않는다). 파일 없으면 스킵(옵션 피드).
    구조·필수필드·액션값·과도 staleness만 점검."""
    import datetime as _dt
    p = os.path.join(ROOT, "data/app/guru_flows.json")
    if not os.path.exists(p):
        return
    try:
        gf = json.load(open(p, encoding="utf-8"))
    except Exception as e:
        warn(f"guru_flows.json JSON 파싱 실패: {e}"); return
    gurus = gf.get("gurus") or {}
    if not isinstance(gurus, dict) or not gurus:
        warn("guru_flows.json: gurus 비어있음 — guru_flows.py --emit 실행 필요"); return
    valid = {"NEW", "ADD", "TRIM", "EXIT", "HOLD"}
    for slug, g in gurus.items():
        if g.get("error"):
            warn(f"guru_flows[{slug}]: 수집 오류 — {g['error']}"); continue
        for fld in ("name", "quarter"):
            if not str(g.get(fld) or "").strip():
                warn(f"guru_flows[{slug}]: {fld} 없음")
        if not isinstance(g.get("moves", []), list):
            warn(f"guru_flows[{slug}]: moves 비리스트")
        if not isinstance(g.get("overlap_with_holdings", []), list):
            warn(f"guru_flows[{slug}]: overlap_with_holdings 비리스트")
        for m in (g.get("moves") or []):
            if m.get("action") not in valid:
                warn(f"guru_flows[{slug}] move '{str(m.get('issuer', '?'))[:20]}': 액션값 이상 ({m.get('action')})")
                break
    upd = gf.get("updated")
    if upd:
        try:
            gap = (_dt.date.today() - _dt.date.fromisoformat(upd)).days
            if gap > 120:
                warn(f"guru_flows.json {gap}일 경과 — 새 13F 공시창 지났을 수 있음(guru_flows.py --emit + 데스크 갱신)")
        except Exception:
            pass


# ── G. [7/2 신설] 신선도·정합 sanity: forecast 레인지 vs 실시세 · pm_view/decisions 날짜 ──
def check_freshness(latest):
    import datetime as _dt
    # 최신 보고서 날짜(파일명 YYYY-MM-DD)
    nf = newest_report_file() or ""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", nf)
    rep_date = m.group(1) if m else None

    # pm_view.json 오래됨 [7/13 강화: 3일→1일 — PM 사견은 매 보고서 필수(6/28 규약)인데
    # 앱 4파일 동기화 의무에 pm_view가 빠져 v47서 하루 stale 방치된 구멍]
    pv = load("data/app/pm_view.json")
    if pv and rep_date and pv.get("updated"):
        try:
            gap = (_dt.date.fromisoformat(rep_date) - _dt.date.fromisoformat(pv["updated"])).days
            if gap >= 1:
                warn(f"pm_view.json updated={pv['updated']} < 최신 보고서 {rep_date} "
                     f"({gap}일 stale — PM 사견은 매 보고서 필수, 앱 #pmview 동기화 누락)")
        except ValueError:
            pass

    # [7/12 신설] tasks.json 신선도 — R2가 outlook·index_forecast·할일 갱신을 빠뜨리는 사고 재발방지.
    # (v46서 as_of/source_report만 바꾸고 내용은 v45 7/9 상태로 남았는데 통과된 구멍. §3b 매 보고서 동기화 의무 = updated는 보고서 날짜와 같아야.)
    tk_fr = load("data/app/tasks.json")
    if tk_fr and rep_date and tk_fr.get("updated"):
        try:
            gap = (_dt.date.fromisoformat(rep_date) - _dt.date.fromisoformat(tk_fr["updated"])).days
            if gap >= 1:
                fail(f"tasks.json updated={tk_fr['updated']} < 최신 보고서 {rep_date} "
                     f"({gap}일 stale — outlook·index_forecast·할일 갱신 누락 의심. §3b 매 보고서 동기화 의무)")
        except ValueError:
            pass
    # index_forecast 코스피 ref vs flows 최신 종가 (updated는 갱신했지만 forecast 숫자를 안 고친 내용-stale 감지)
    fl_fr = load("data/app/flows.json")
    if tk_fr and fl_fr:
        ser = fl_fr.get("series") or []
        kospi_close = None
        if ser:
            mm = re.search(r"코스피\s*([\d,]+(?:\.\d+)?)", ser[-1].get("note") or "")
            if mm:
                try: kospi_close = float(mm.group(1).replace(",", ""))
                except ValueError: pass
        if kospi_close:
            for fc in (tk_fr.get("index_forecast") or []):
                if "코스피" in (fc.get("name") or ""):
                    ref = fc.get("ref")
                    if isinstance(ref, (int, float)) and abs(ref - kospi_close) / kospi_close > 0.03:
                        warn(f"tasks.json index_forecast 코스피 ref={ref:,} ≠ flows 최신 종가 {kospi_close:,.0f} "
                             f"(>3% 이격 — forecast 갱신 누락 의심)")
                    break

    # decisions.jsonl 최근성 (최신 보고서 날짜 엔트리 부재 = WARN)
    dp = os.path.join(ROOT, "data/app/decisions.jsonl")
    if os.path.exists(dp) and rep_date:
        dates = re.findall(r'"date":\s*"(\d{4}-\d{2}-\d{2})"', open(dp, encoding="utf-8").read())
        if dates and max(dates) < rep_date:
            warn(f"decisions.jsonl 최신 엔트리={max(dates)} < 보고서 {rep_date} — 당일 결정 기록 없음")

    # forecast.week 레인지 vs 실시세 (app/data.js 빌드 결과 기준 — 없으면 생략)
    dj = os.path.join(ROOT, "app/data.js")
    sj = load("data/app/stocks.json")
    if os.path.exists(dj) and sj:
        try:
            raw = open(dj, encoding="utf-8").read()
            payload = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
            # [7/13 신설] 빌드 stale: stocks.json을 고치고 build_app_data.py 재실행을 빠뜨리면
            # 앱(data.js)이 옛 서사를 노출 — source_report 대조로 감지.
            sr_app = os.path.basename(payload.get("source_report") or "")
            sr_st = os.path.basename(sj.get("source_report") or "")
            if sr_app and sr_st and sr_app != sr_st:
                warn(f"app/data.js source_report={sr_app} ≠ stocks.json {sr_st} "
                     "— build_app_data.py 재실행 누락(빌드 stale)")
            prices = {h.get("ticker"): h.get("price") for h in payload.get("holdings", [])}
            for t, v in sj.get("stocks", {}).items():
                wk = ((v.get("forecast") or {}).get("week") or {})
                lo, hi, px = wk.get("low"), wk.get("high"), prices.get(t)
                if all(isinstance(x, (int, float)) for x in (lo, hi, px)) and not (lo * 0.97 <= px <= hi * 1.03):
                    warn(f"{t}: 현재가 {px:,.0f}이 forecast.week {lo:,.0f}~{hi:,.0f} 밖 — 전망 재산정 필요")
        except Exception:
            pass

def check_split_scale():
    """분할 스케일 혼재 검사 — eps_yoy가 별점 근거로 들어가므로 왜곡되면 스코어가 틀린다.

    ★[8/24 신설·roadmap 2-1b] EDGAR는 분할 후 과거 EPS를 소급 재보고하되 약 1년 뒤에 온다.
    그 사이엔 최신 분기(조정본)와 4분기 전(원본)이 섞여 **yoy가 분할 비율만큼(최대 10배) 왜곡**되고,
    `shares_yoy`가 망가지면 **가짜 희석 경보**까지 뜬다. 판정은 크기 추측이 아니라
    항등식 `(1+eps_yoy) == (1+ni_yoy)/(1+shares_yoy)` 검산 + 실제 분할 이벤트 대조로 한다.
    **WARN**: `financials`가 이미 해당 축을 채점에서 빼도록 배선돼 있어 스코어는 보호된다 —
    여기서는 사람이 알아채도록 표면화만 한다."""
    try:
        import split_guard as SG
    except Exception:
        return
    try:
        # ★[10/12] 경로를 ROOT 기준으로 명시 — 舊엔 split_guard 모듈 상수(FIN)라 주입 테스트가 불가능했다.
        r = SG.audit_all(path=os.path.join(ROOT, "data", "app", "financials.json"),
                         use_network=False)   # 게이트는 오프라인(빠르게·결정적)
    except Exception:
        return
    # ⚠️ 오프라인이면 분할 **이벤트** 조회가 없어 `high`가 구조적으로 뜰 수 없다
    #   (high = 이격이 분할비율에 근접 **AND** 구간에 실제 분할). 그래서 여기서는 조건을 낮춰
    #   **이격이 분할비율에 근접하기만 해도** WARN을 낸다 — 게이트는 '사람에게 알림'이 역할이고,
    #   실제 채점 제외는 네트워크를 쓰는 `financials` 배선이 판정한다(층위 분리).
    #   이 구분을 안 두면 게이트가 조용히 아무것도 안 잡는다(8/22 "가드 없는 폴백은 침묵보다 나쁘다").
    for tk, fl in r["flagged"].items():
        for x in fl:
            if x["level"] == "high":
                warn(f"분할 스케일 혼재 {tk} [{x['period'][:4]}] {x['end']} "
                     f"이격 {x['gap']}배 — eps_yoy·shares_yoy 채점 제외됨 (split_guard)")
            elif x["kind"] == "yoy_identity_gap" and SG.near_split_ratio(x["gap"]):
                warn(f"분할 스케일 혼재 **의심** {tk} [{x['period'][:4]}] {x['end']} "
                     f"이격 {x['gap']}배가 분할비율에 근접 — "
                     f"`split_guard.py --ticker {tk}`로 분할 이벤트까지 확인할 것")


def check_financials(latest=None):
    """재무제표 **데이터 레이어**의 결손 검사 — [7/30 신설, docs/data_coverage.md §0]

    ⚠️ 이 검사가 없어서 사고가 났다. 기존 게이트는 '보고서'의 완결성(풀표·컬럼·별점 밴드)만
    봤고 '데이터 레이어'의 결손은 안 봤다 → 보유 15종목 재무제표가 **0건**인 채로 두 달간
    매일 FAIL 0으로 통과했다. 게이트가 있다는 사실이 오히려 다 갖췄다는 착각을 줬다.
    앞으로 재무제표가 비면 보고서를 못 낸다.
    """
    p = os.path.join(ROOT, "data", "app", "financials.json")
    if not os.path.exists(p):
        fail("financials.json 없음 — `python3 financials.py --all --save` 실행 필요"
             " (보유 종목 재무제표 = 스코어의 하드넘버 근거)")
        return
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        fail(f"financials.json 파싱 실패: {str(e)[:60]}")
        return

    stocks = d.get("stocks") or {}
    # ⚠️ 접미사를 흡수해 6자리 코드로만 대조하면 **시장이 틀린 티커를 놓친다**.
    #    실제 사고(7/30): financials가 454910.**KQ**(코스닥의 남의 종목)를 담고 있었는데
    #    코드 454910만 대조해 통과 → "커버리지 14/14"가 빈 껍데기를 세고 있었다.
    #    (6/14 원익IPS·테스 .KQ 사고의 반대방향 재발.) 따라서 **접미사까지 정확히** 본다.
    need = {t for t in HOLDINGS if t not in ETF_NO_SCORE}
    missing = sorted(need - set(stocks))
    if missing:
        fail(f"재무제표 미커버 {len(missing)}종목: {', '.join(missing)}"
             f" — financials.py 재실행 또는 소스 폴백 점검")
    for t in sorted(set(stocks) - need):
        if t.split(".")[0] in {x.split(".")[0] for x in need}:
            fail(f"{t}: 보유 티커와 접미사 불일치 — market_data.py 기준({', '.join(sorted(x for x in need if x.split('.')[0]==t.split('.')[0]))})으로 정정 필요"
                 f" (접미사가 다르면 다른 회사다)")

    # 3표가 실제로 들어왔는지(껍데기만 있는 레코드 적발)
    # 결측을 WARN으로 두면 '0건인데 통과'가 반복된다 → 보유 종목은 FAIL.
    for t, r in stocks.items():
        a = (r.get("annual") or [{}])[0] if r.get("annual") else {}
        hard = t in need
        say = fail if hard else warn
        if not a:
            # ★[11/18] 상장 첫해(10-K 신고 전)는 연간이 구조적으로 없다 — SPCX(2026-06 IPO)는
            # 분기 4개가 들어와 있는데 FAIL로 막혔다. 분기가 있으면 '결측'이 아니라 '아직 없음' → WARN.
            if hard and r.get("quarterly"):
                warn(f"{t} 연간 재무제표 없음 — 분기 {len(r['quarterly'])}개만(상장 첫해·10-K 신고 전으로 보임)."
                     f" 첫 10-K 신고 후에도 비어 있으면 소스 점검")
                continue
            say(f"{t} 연간 재무제표 비어 있음 — 소스 3단 폴백(EDGAR/Yahoo/DART) 점검")
            continue
        if a.get("assets") is None and a.get("revenue") is None:
            say(f"{t} 손익·재무상태 둘 다 결측 — 소스 확인")

    check_debt_integrity(stocks)

    # 신선도: 최신 보고서 날짜보다 오래되면 그날 상태가 아님(7/12 tasks.json stale과 같은 유형)
    if latest:
        rel = latest_report_path(latest)
        m = re.search(r"(\d{4}-\d{2}-\d{2})", rel or "")
        if m and (d.get("updated") or "") < m.group(1):
            warn(f"financials.json updated={d.get('updated')} < 보고서 {m.group(1)}"
                 f" — 재무 갱신 없이 보고서만 새로 남")

    # 스코어 근거: PM이 손으로 쓴 score와 데이터 서브스코어의 이격
    sp = os.path.join(ROOT, "data", "app", "stocks.json")
    if os.path.exists(sp):
        try:
            with open(sp, encoding="utf-8") as f:
                sj = json.load(f)
        except Exception:
            sj = {}
        src = sj.get("stocks") if isinstance(sj.get("stocks"), dict) else sj
        for t, r in stocks.items():
            sub = r.get("fund_subscore")
            if sub is None:
                continue
            ent = (src or {}).get(t) or (src or {}).get(t.split(".")[0]) or {}
            sc = ent.get("score") if isinstance(ent, dict) else None
            if isinstance(sc, (int, float)) and abs(sc - sub) >= 25:
                warn(f"{t} 스코어 {sc} vs 펀더 서브스코어 {sub} (이격 {abs(sc-sub):.0f})"
                     f" — N·L·M 가감분으로 설명되는지 근거 명시 필요")


# 무차입이 **검증된** 기업 — 결측이 정상인 곳. 근거를 남겨야 화이트리스트가 썩지 않는다.
#   ANET: EDGAR 부채 태그 최신 신고가 2013-12-31(IPO 전 $98.8M). 2014 상장 이후 신고 없음
#         = 실제 무차입 (2026-08-01 확인).
DEBT_FREE_VERIFIED = {
    "ANET": "EDGAR 부채 태그 2013년 이후 없음 — 실제 무차입(8/1 확인)",
    # ★[10/10 R3] 1차 출처 확인: companyfacts us-gaap에 LongTermDebt*/NotesPayable*/DebtCurrent*/
    #   ConvertibleDebt*/LineOfCredit*/TermLoan*/SeniorNotes* 계열 태그가 **단 하나도 없다**(0건).
    #   총부채 2.5B은 리스·이연수익·충당부채 등 비차입 항목 ⇒ 태그 미스가 아니라 실제 무차입.
    "ISRG": "EDGAR 부채 태그 0건 — 실제 무차입(10/10 R3 companyfacts 전수 확인)",
}

# 총차입금이 총부채 대비 작은 게 **검증된** 저차입 기업 — 비율 분기(td/li < 5%)의 화이트리스트.
# ★[8/13 신설] 결측 분기에만 화이트리스트가 있고 **비율 분기엔 없어서** 검증 끝난 3종이 매 세션
#   WARN을 냈다. 안 꺼지는 경보는 읽히지 않는다 — 이 검사가 막으려던 ORCL형 사고를 오히려
#   경보 피로로 통과시키는 구조였다. ⇒ 두 분기 모두 '검증 후 등재'로 통일한다.
#   ⚠️ 등재 조건은 **1차/준1차 출처 확인**이다. 근거 문자열 없이 넣지 말 것(화이트리스트가 썩는다).
DEBT_LIGHT_VERIFIED = {
    "GEV": "SEC EDGAR 전 태그 스윕 — 부채 계열 태그가 ShortTermBorrowings($63M)뿐, "
           "장기차입·combined 태그 자체가 존재하지 않음. 2024 스핀오프 후 순현금 $8.5B "
           "(2026-08-13 companyfacts 직접 확인)",
    "329180.KS": "KIS신용평가 2026-03-23 리포트 차입금의존도 2.6% — 총자산 26.16조 × 2.6% "
                 "= 약 6,802억으로 우리 값 6,821억과 정합. 순현금 2.9조(KIS 기준) "
                 "(2026-08-13 확인). 조선업 특성상 총부채는 계약부채(선수금) 비중이 크다",
    "240810.KQ": "순차입금비율 -24.2%(음수=순현금)·부채비율 20.1% — 후자는 우리 값 "
                 "(부채 1,946억/자본 9,700억=20.06%)과 정확히 일치. 반도체 장비사 특성상 "
                 "총부채는 매입채무·선수금 비중이 크다 (2026-08-13 확인)",
}


def check_debt_integrity(stocks: dict):
    """총차입금 태그가 제대로 잡혔는지 감사 — [8/1 신설]

    ★사고: ORCL은 `LongTermDebtNoncurrent`를 안 쓰고 `DebtLongtermAndShorttermCombinedAmount`로
    신고하는데 우리 태그 목록에 그게 없어서 `DebtCurrent`(단기 $7.2B)만 잡혔다. 실제 총차입금은
    **$129.5B** — 1/18로 과소집계됐고, net_cash가 **-98B(순차입) → +24B(순현금)** 로 **부호까지
    뒤집혔다.** 그 결과 룰2 조건③(순부채 증가)이 구조적으로 발동 불가였고 재무건전성
    서브스코어가 거꾸로 매겨졌다. **에러 없이 조용히** 굴러갔다.

    ⇒ 총차입금이 총부채 대비 비현실적으로 작거나 결측이면 **태그 미스를 의심**한다.
      (data_coverage.md §4b — 0은 결론이 아니라 가설이다.)
    """
    for t, r in sorted(stocks.items()):
        a = (r.get("annual") or [{}])[0] if r.get("annual") else {}
        if not a:
            continue
        td, li = a.get("total_debt"), a.get("liabilities")
        if not isinstance(li, (int, float)) or li <= 0:
            continue
        if td is None:
            if t not in DEBT_FREE_VERIFIED:
                warn(f"[부채태그 의심] {t}: total_debt 결측인데 총부채 {li/1e9:,.1f}B 존재 — "
                     f"실제 무차입인지 태그 미스인지 EDGAR 원문 확인 후 "
                     f"DEBT_FREE_VERIFIED 등재 (ORCL 사고 유형)")
            continue
        if td / li < 0.05 and t not in DEBT_LIGHT_VERIFIED:
            warn(f"[부채태그 의심] {t}: total_debt {td/1e9:,.1f}B 가 총부채 {li/1e9:,.1f}B의 "
                 f"{td/li*100:.1f}% — combined 태그 누락 의심(edgar_facts.DEBT_* 점검). "
                 f"1차 출처로 실제 저차입임이 확인되면 DEBT_LIGHT_VERIFIED에 근거와 함께 등재")


# ─────────────────────────────────────────── 데이터 레이어 감사 (--coverage)

# 레이어별 산출물 · 허용 지연(일) · 생성 스크립트 · 왜 필요한가
# ⚠️ 이 표가 곧 "리서치센터라면 당연히 있어야 하는 것" 목록이다. 정본 = docs/data_coverage.md §1~§2.
COVERAGE_LAYERS = [
    ("financials.json", 7,  "financials.py --all --save", "재무제표 3표 — 스코어의 하드넘버 근거 (2개월 0건 사고 재발방지)"),
    ("stocks.json",     1,  "보고서 파이프라인",            "종목별 콜(별점·스코어·매수존)"),
    # ⚠️ [9/12] 舊 힌트는 `naver_flows.py`였는데 **그 스크립트는 flows.json을 쓰지 않는다**
    #    (writer 없음 · build_app_data.py도 632행에서 읽기만 한다). stale일 때 힌트를 그대로
    #    따라도 층이 안 갱신되는, 조용히 헛도는 안내였다 → 실제 경로(보고서 파이프라인)로 교정.
    #    기계 수집분은 `naver_flows.py --flows-line`이 series 항목 형식으로 찍어주고, 그걸
    #    파이프라인이 flows.json에 적는다.
    ("flows.json",      1,  "보고서 파이프라인 (값 = naver_flows.py --flows-line)", "외인·기관 수급"),
    ("tasks.json",      1,  "보고서 파이프라인",            "계획·할일·매수추적 (앱 #plan)"),
    ("hunter.json",     3,  "hunter_latest.py (R1)",       "경제사냥꾼 영상 논지·setups"),
    ("feeds.json",      3,  "hunter_latest.py (R1)",       "수페TV·지식인사이드"),
    ("sentiment.json",  7,  "naver_sentiment.py --save",   "리테일 심리 %ile (한국판 GSVI)"),
    ("guru_flows.json", 100, "guru_flows.py",              "대가 13F (분기 cadence — Feb/May/Aug/Nov)"),
    # [8/1 신설] data_coverage.md §3 #3·#2 해소분. 등록 안 하면 또 조용히 stale해진다 —
    # 재무제표 2개월 0건 사고의 구멍이 정확히 "게이트에 없어서"였다.
    ("eps_revisions.json", 7,  "eps_revisions.py --save",  "EPS 추정치 리비전 (측정 전용·CANSLIM 선행축)"),
    ("guidance.json",     30,  "guidance.py --save",       "실적 가이던스 (8-K Item 2.02 · 분기 cadence)"),
    ("transcripts.json",  30,  "transcripts.py --save",    "어닝콜 전문 Q&A (수요·공급 코멘트 · 분기 cadence)"),
]

# ★[8/12 신설] data/history 일봉 캐시 — 위 표는 data/app/*.json만 봐서
# **정작 가장 널리 쓰이는 레이어를 감시하지 않고 있었다.** 8/12 실측: 70종목 중 67종목이
# 최대 8일 정지(대부분 8/4~8/5). 이 캐시는 vol_gauge·garch·tranche_rules(하드플로어)·
# drawdown·chart_read·가격밴드 검사가 전부 읽는다 → 낡으면 **룰 판정 자체가 낡는다**.
# 8/10 교훈("루틴에 배선된 것만 갱신된다")의 정확한 재발 — 게이트에 없으면 조용히 상한다.
HISTORY_MAX_STALE_DAYS = 3
HISTORY_CMD = "history_backfill.py"


# ─────────────────── 폐기 룰 잔존 감지 [8/5 신설] ───────────────────
# 왜: 8/5에 desk_playbook.md risk-desk 고정 룰에서 **7/30에 폐기된 룰 두 개**가 발견됐다
#     (7,500 매수 안전핀 · 폭풍 %ile 금액 감산 스케일). 리스크 데스크는 매 보고서 Task 0에서
#     그 파일을 읽으므로 **폐기된 룰을 계속 적용할 뻔했다.**
#     원인은 단순하다 — 룰 개정이 CLAUDE.md·crash_tf엔 반영됐는데 playbook까지 안 내려왔다.
#     정본이 여러 개(CLAUDE.md·crash_tf·playbook·agent 파일·SKILL)인데 **개정 전파를 검증하는
#     기계가 없었다.** 이 검사가 그 기계다.
#
# 설계에서 제일 중요한 건 **오탐을 안 내는 것**이다. 정정 노트는 폐기 문구를 일부러 인용하고
# ("❌ 舊 '안전핀 7,500'은 폐기"), 7,500은 §5 해제 게이트로는 **아직 살아 있다**.
# 그래서 단순 grep은 소음이 되고, 소음이 되면 사람이 이 검사를 꺼버린다 → 없느니만 못하다.
#   ⇒ 같은 줄에 **폐기 표식**(폐기·舊·❌·정정·승계·대체·오독)이나 **허용 맥락**이 있으면 통과.
#   ⇒ 현재 유효한 용법이 전혀 없는 패턴만 FAIL, 문맥에 따라 갈리는 건 WARN.
_REPEAL_MARK = re.compile(r"폐기|舊|❌|정정|승계|대체|오독|stale|아니다|였다|금지")
# 과거 사실을 적어둔 **기록**은 고치면 안 된다 — 그날의 판단 기록을 위조하는 셈이다.
# (예: master §검증로그 "2026-06-16 … 안전핀(7,500) 미발동" = 그때는 실제로 유효했던 룰)
_HISTORICAL = re.compile(
    r"\[(검증|정정|미확인)[,\s]|미발동|당시|그때|\bv\d+\]"
    # 날짜로 시작하는 표 행 = 결정로그·이력 항목(master §9 등). 그날의 판단 기록이므로 불가침.
    r"|^\s*\|\s*20\d\d-\d\d-\d\d\s*\|")

# (이름, 탐지 패턴, 허용 맥락 패턴|None, 심각도, 무엇으로 대체됐나)
REPEALED_RULES = [
    ("룰1 매수 안전핀 7,500 (7/30 폐기)",
     # ★[8/23] 창을 20→60자로 넓힘 — risk-desk.md의 영문 서술
     #   ("매수 안전핀: when 코스피 falls **below 7,500**")이 20자 창을 넘겨 **7주간 통과**했다.
     #   같은 파일 아래쪽엔 "舊 안전핀은 폐기"라고 적혀 있었는데 절대룰 블록만 옛 문구였다(손으로 발견).
     re.compile(r"안전핀[^\n]{0,60}7[,.]?500|7[,.]?500[^\n]{0,40}안전핀"),
     # 7,500은 §5 **해제 게이트 조건①**로만 유효하다.
     # ⚠️ 초판은 허용어에 '해제'를 단독으로 넣어 crash_tf §6("…하드 플로어 그대로 … 해제 후 각 트랜치")을
     #    통째로 면제해버렸다(8/5 실측 false negative). 게이트 맥락을 **구체적으로** 요구한다.
     re.compile(r"해제\s*게이트|게이트\s*조건|조건\s*①|해제\s*3중|L0\b|above|종가\s*회복|게이트①"),
     "warn",
     "룰1 분할 매수(tranche_rules.py · 10/1 d223) + 하드플로어 = S&P500 폭풍 ≥70%ile"),

    ("룰1 낙폭 사다리 D0~D4·예비 7%·RESET·항복 가산 (10/1 d223 폐기)",
     # ★[10/1] 사다리는 '같은 원화 6개월 균등 분할'에 ①②③ 전패해 폐기됐다(ladder_dca_test.py). 정본 문서가
     #   여전히 "사다리 해금 상한"·"D1 -25% 15%"를 현행처럼 적으면 데스크는 폐기 룰로 판정문을 쓴다 —
     #   7/30 안전핀 폐기 때 앱·quick-check·risk-desk가 7주간 옛 룰을 들고 있던 것과 같은 사고다.
     #   이력 서술은 <details> 아카이브 블록이나 '폐기·舊' 표식이 있는 줄로 남긴다(둘 다 이 검사에서 면제).
     re.compile(r"낙폭\s*사다리|사다리\s*(해금|상한|잔여|집행|판정|전면\s*정지|자체\s*판정)|D[0-4]\s*\(?-\d\d%"
                r"|D[0-4]\s*(해금|잠김|문턱)|예비\s*(7|15)\s*%|항복\s*가산|RESET\(재잠금\)"),
     None, "warn",
     "국내 트랙 = 코스피 낙폭 ≤-20%에서 **원화 6개월 균등 분할**(tranche_rules.kr_track · 하드플로어·룰6 우선 유지)"),

    ("폭풍 %ile 트랜치 '금액' 감산 스케일 (7/30 2차 개정으로 전면 폐기)",
     # 이 숫자 조합은 현재 유효한 용법이 전혀 없다 → 발견 즉시 FAIL.
     # 산문형("75~90=75%")과 **마크다운 표형**(| 90~97 | 폭풍 | **50%** |) 둘 다 잡는다.
     # 표형을 빠뜨려 crash_tf §6 감산표가 통과했다(8/5 실측 false negative).
     re.compile(r"(75%\s*=\s*100%|90~97\s*=\s*50%|>?\s*97\s*=\s*25%|극단\s*>\s*97"
                r"|\|\s*90~97\s*\||\|\s*>\s*97\s*\||\|\s*75~90\s*\|)"),
     None, "fail",
     "폭풍은 이제 **분할 횟수만** 바꾼다(≥97 4분할/90~97 3분할/<90 2분할, 총액 불변)"),

    ("§5b '숨구멍'(폭풍<90 시 25% 1회) — 룰1 개정과 함께 폐기 (7/30)",
     re.compile(r"§?\s*5b[^\n]{0,20}(숨구멍|폭풍)|숨구멍"),
     None, "warn",
     "낙폭 사다리가 단계별 해금을 대신한다 — 별도 '1회 예외' 조항 없음"),

    ("사다리 '첫 도달 시 해금' 래칫 오독 (7/31 RESET 정책으로 정정)",
     re.compile(r"첫\s*도달\s*시\s*해금"),
     None, "fail",
     "해금은 **현재 낙폭 기준 매일 재계산**(되돌리면 다시 잠긴다) — ratchet_test.py"),

    ("국내 펀더 = WebSearch 폴백 (7/30 폐기)",
     re.compile(r"국내(주)?[^\n]{0,24}(FMP\s*미지원|WebSearch\s*폴백)"),
     None, "fail",
     "국내도 Yahoo·DART 하드넘버가 1차(financials.py)"),

    ("한국은행 점도표 미발표 (7/7 정정)",
     re.compile(r"한(국)?은[^\n]{0,16}점도표[^\n]{0,16}(미발표|없|안\s*함)"),
     None, "fail",
     "한은은 2026-02부터 자체 점도표 발표(경제전망월 2·5·8·11월)"),

    ("CXMT = 저가 공세/반값 (7/29 정정)",
     re.compile(r"CXMT[^\n]{0,40}(반값|저가\s*공세|싸게|저가로)"),
     None, "fail",
     "CXMT는 삼성보다 **비싸게** 판다 — 우위는 가격이 아니라 물량"),
]

# ★[2026-11-22 감사 AX-F-01·B8·B7] **절(clause) 단위** 폐기 표식 판정 규칙 — 같은 줄의 다른 구절에 붙은 '舊'가
#   현행형 서술을 면제하지 않게 한다(desk_playbook:526 '… → 사다리 전면 정지.** 舊 7,500 안전핀의 역할을 여기가 승계'는
#   舊가 7,500에 붙은 말인데 줄 단위 판정이 '사다리 전면 정지'까지 면제했다). 절 = 문장부호(. 。 ;)·' · '·'→' 경계.
#   _HISTORICAL(날짜 표 행 등)·<details> 이력 블록 면제는 줄 단위 그대로.
_CLAUSE_SPLIT = re.compile(r"[.。;](?=\s|\*|$)|\s·\s|→|⇒")
# 줄 머리의 이력 표지 — '- **(舊 — …)**'·'(舊 ~9/13: …)'·'~~취소선~~' = 그 줄 전체가 이력 항목(master.md 이력 정리 형식)
_LINE_HEAD_HIST = re.compile(r"^\s*(?:[-*>|·]\s*)*(?:\*\*)?\s*(?:~~|\(\s*舊|\[\s*舊|舊)")
# ★[2026-11-25] 절 단위 면제 표식은 _REPEAL_MARK보다 좁다 — 거기 든 '아니다·였다·금지·대체'는 흔한 서술어라
#   절 하나에도 우연히 든다(routines.md '…편의가 아니다 — 정훈 폰창(평일 17:30~20:50)은 … 유일한 실시간 거래창인데'가
#   '아니다' 하나로 면제됐다). 여기선 **폐기 사실을 말하는 단어**만 면제한다.
_LOCAL_REPEAL_MARK = re.compile(r"폐기|폐지|舊|❌|정정|승계|삭제|이력|종료")
REPEALED_RULES_LOCAL = [
    ("폰창 17:30~20:50 (9/3 정훈 갱신 — 평일 상시·주말 제외)",
     re.compile(r"17:30\s*[~～\-–]\s*20:50|(?:폰|phone)[^\n]{0,24}17:30\s*[~～\-–]\s*18:00"
                r"|겹침\s*17:30\s*[~～\-–]\s*18:00", re.I),
     # 그 주의 임시 창 기록(7/6~7/17 휴가·낮창)은 그때의 사실이다
     re.compile(r"임시|이번주만|원복|폐지"),
     "warn",
     "폰 가용 = 평일 상시·주말 제외(9/3) — 즉시성이 필요한 액션만 실시간 · 국내 애프터마켓 16:00~20:00(9/14)"),

    ("미국 트랙 'GOOGL 18% → VOO' 단계 (11/20 d284 안 C로 삭제)",
     re.compile(r"GOOGL\s*(?:비중\s*)?18\s*%\s*(?:까지|상한까지)?\s*(?:→|->|⇒)\s*(?:나머지\s*)?VOO"),
     re.compile(r"삭제"),
     "warn",
     "VOO 45% 전엔 회차의 절반 이상 VOO · 나머지 절반 = 존 안 최상위 1종목(없으면 전액 VOO · 룰6 ⓸ · d284)"),

    ("'사다리 전면 정지' (10/1 d223 사다리 폐지 — 하드플로어 = 그 회차 연기)",
     re.compile(r"사다리\s*전면\s*정지"),
     None,
     "warn",
     "하드플로어(S&P500 폭풍 ≥70%ile) = 국내·미국 트랙 **그 회차 연기**(룰1)"),
]


def _clause_at(ln: str, start: int, end: int) -> str:
    """ln에서 [start, end) 매치가 든 절을 돌려준다(_CLAUSE_SPLIT 경계)."""
    a = 0
    for m in _CLAUSE_SPLIT.finditer(ln):
        if m.end() <= start:
            a = m.end()
        elif m.start() >= end:
            return ln[a:m.start()]
    return ln[a:]


# 데스크·PM이 실제로 읽는 정본만 스캔한다(보고서 본문은 그날의 기록이므로 제외 —
# 과거 보고서를 고치면 그날의 판단 기록을 위조하는 셈이다).
REPEAL_SCAN = [
    "CLAUDE.md", "docs/desk_playbook.md", "docs/crash_tf.md", "docs/master.md",
    "docs/routines.md", "docs/data_coverage.md",
]
# ★[8/23] 舊 목록은 portfolio-desk 하나만 봤다 → quick-check/SKILL.md가 "안전핀 7,500 하회 시 전면 동결"을
#   현행처럼 적고 있었는데 스캔 밖이라 안 걸렸다. 스킬은 계속 늘어나므로 **하드코딩 대신 열거**한다.
_SKILLS_DIR = os.path.join(ROOT, ".claude", "skills")
if os.path.isdir(_SKILLS_DIR):
    REPEAL_SCAN += [os.path.join(".claude", "skills", d, "SKILL.md")
                    for d in sorted(os.listdir(_SKILLS_DIR))
                    if os.path.exists(os.path.join(_SKILLS_DIR, d, "SKILL.md"))]

def check_score_basis():
    """[8/7 신설] score ↔ fund_subscore 괴리 게이트.

    규약은 *"스코어 = 별점의 정량 근거, 펀더 서브스코어가 1차"*인데, 실제로는
    **별점을 먼저 올리고 스코어를 밴드에 맞춰 사후 정당화한** 사례가 확인됐다
    (NAVER 7/30 ⭐4 승격 시 score 68 = ⭐3 밴드 위반 → 7/31 score를 70(⭐4 하한)으로 조정).
    8/7 실측: 보유 14종 중 **6종이 괴리 ≥10p**, 최대 현대차 +24.2p.

    N·L·M(신제품·주도주·시장방향)은 PM 판단이라 괴리 자체는 정상이다. 다만
    **밴드를 바꿀 만큼 큰 괴리는 근거가 문서화돼야** 한다 → score_rationale 요구.
    """
    d = load("data/app/stocks.json")
    if not d:
        return

    def band(s):
        return 5 if s >= 85 else 4 if s >= 70 else 3 if s >= 55 else 2 if s >= 40 else 1

    # ── 0단계: fund_subscore가 financials.json 최신값과 같은가 ──────────────
    # [8/7 실사고] stocks.json의 fund_subscore는 **손으로 복사한 사본**이라
    # financials.py 재실행 뒤 동기화를 빼먹으면 조용히 낡는다. 실측: ORCL 68.8→54.3,
    # ANET 72.1→86.9로 **둘 다 14.5p 어긋난 채** 괴리 검사를 통과하고 있었다
    # (ORCL은 없는 괴리가 보이고, ANET은 있는 괴리가 숨었다 = 양방향 오판).
    fin = load("data/app/financials.json") or {}
    fstocks = fin.get("stocks") or {}
    for tk, v in (d.get("stocks") or {}).items():
        rec, cur = v.get("fund_subscore"), (fstocks.get(tk) or {}).get("fund_subscore")
        if not isinstance(rec, (int, float)) or not isinstance(cur, (int, float)):
            continue
        if abs(rec - cur) >= 1.0:
            fail(f"{tk}: fund_subscore {rec} ≠ financials.json {cur:.1f} "
                 f"({cur - rec:+.1f}p stale) — financials.py 실행 후 stocks.json 동기화 누락. "
                 "이 값이 틀리면 아래 괴리 검사 전체가 오판한다")

    # ★[12/5 신설·R3 23회차] 위 루프는 **보유(stocks)만** 돈다 — 워치 사본은 구조적으로 안 봤다.
    # 실측: 주간 `financials --with-peers --save` 뒤 워치 4종이 조용히 낡아 있었다
    # (KT&G 46.7→69.6 = **22.9p** · SK하이닉스 93.0→86.0 · 한국조선해양 81.1→78.7 · TSM 90.2→89.8).
    # 9/14 `check_watch_calls`(워치 별점이 채점에서 새던 것)와 **같은 클래스**다 — 워치는 매 보고서
    # 풀표에 별점이 나가는데 그 근거값만 갱신 경로 밖에 있었다.
    # ⚠️ 보유는 FAIL, 워치는 **WARN**이다 — 워치 사본 하나로 보고서를 막는 건 과하고(포지션이 아니다),
    #    묻는 것은 *"워치 근거값이 최신 재무와 같은가"*까지다.
    wl = d.get("watchlist")
    if isinstance(wl, dict):
        for tk, v in wl.items():
            if not isinstance(v, dict):
                continue
            rec, cur = v.get("fund_subscore"), (fstocks.get(tk) or {}).get("fund_subscore")
            if not isinstance(rec, (int, float)) or not isinstance(cur, (int, float)):
                continue
            if abs(rec - cur) >= 1.0:
                warn(f"[워치] {tk}: fund_subscore {rec} ≠ financials.json {cur:.1f} "
                     f"({cur - rec:+.1f}p stale) — 주간 financials 갱신 후 stocks.json watchlist 동기화 누락. "
                     "워치 별점·스코어의 근거값이 낡았다(밴드 재판정 후보)")

        # ★[1/2 신설·R3 27회차] 12/5 수정이 반만 갔다 — 워치엔 **사본 신선도**만 붙이고
        # **괴리(score ↔ fund_subscore)** 검사는 아래 루프가 여전히 보유만 돈다.
        # 실측(1/2): 셀트리온 score 60 vs 펀더 97.1 = **-37.1p**(밴드 ⭐5→⭐3 = 두 칸) ·
        # BRK-B 66 vs 84.0 = -18.0p — 둘 다 사본은 최신이라 신선도 검사를 통과했고
        # 괴리 검사는 워치를 보지 않아 **한 건도 안 떴다.**
        # 워치 별점은 매 보고서 풀표에 나가므로 근거 괴리는 보유와 같은 층위의 결함이다.
        # ⚠️ 보유는 근거 없으면 FAIL이지만 워치는 **WARN만** 한다(포지션이 아니다 · 12/5 규약 승계).
        for tk, v in wl.items():
            if not isinstance(v, dict):
                continue
            s, f = v.get("score"), v.get("fund_subscore")
            if not isinstance(s, (int, float)) or not isinstance(f, (int, float)):
                continue
            gap = s - f
            if abs(gap) < 15:
                continue
            moved = band(s) != band(f)
            why = (v.get("score_rationale") or "").strip()
            warn(f"[워치] {tk}: score {s} vs 펀더 서브스코어 {f:.1f} = {gap:+.1f}p 괴리"
                 + (f" (밴드 ⭐{band(f)}→⭐{band(s)} 이동)" if moved else "")
                 + (" — 근거 있음, 타당성 재확인" if why
                    else " — 워치 밴드 재판정 후보(근거 미기재 · score_rationale 권장)"))

    for tk, v in (d.get("stocks") or {}).items():
        s, f = v.get("score"), v.get("fund_subscore")
        if s is None or f is None:
            continue
        gap = s - f
        if abs(gap) < 15:
            continue
        moved = band(s) != band(f)
        why = (v.get("score_rationale") or "").strip()
        msg = (f"{tk}: score {s} vs 펀더 서브스코어 {f:.1f} = {gap:+.1f}p 괴리"
               + (f" (밴드 ⭐{band(f)}→⭐{band(s)} 이동)" if moved else ""))
        if not why:
            fail(msg + " — 밴드를 바꿀 괴리엔 score_rationale 필수"
                       "(펀더가 1차 근거·N/L/M 가산은 근거를 적을 것)")
        else:
            warn(msg + " — 근거 있음, 타당성 재확인")


# 목표가 근거(target_basis) 의무화 유예 기한 — 이 날부터 미기재는 FAIL.
# 기한을 코드에 박는 이유: "나중에 채우자"가 정확히 ORCL을 한 달 방치한 방식이다.
TARGET_BASIS_DEADLINE = "2026-08-22"
TARGET_BASIS_WARN_AGE = 30      # 근거가 이만큼 낡으면 재산정 검토
TARGET_BASIS_FAIL_AGE = 60      # 이만큼 낡으면 목표가를 못 믿는다


def check_target_basis():
    """[8/8 신설·정훈 지시] 목표가 산정 근거 의무화 게이트.

    ORCL 실패 재발방지: 목표가 $225~268이 7/14부터 **한 달간 'stale 의심' 딱지만 달린 채
    한 번도 재산정되지 않았다.** 그 사이 실제 컨센은 ~$155로 내려와 -31~-42% 괴리가 났다.
    원인은 **목표가가 숫자만 있고 근거가 보고서 산문에 흩어져 있어** 무엇이 낡았는지
    기계가 볼 수 없었던 것.

    ⇒ `target_basis`(산정식·앵커·배수·날짜)를 종목 데이터에 붙이고 나이를 잰다.

    판정 3단:
      ① 목표가에 **stale/의심/극단/실적전** 딱지가 있는데 근거가 없다 → **즉시 FAIL**
         (딱지는 경고이지 수정이 아니다 — 유예 대상 아님)
      ② 근거 없음 → 유예기한 전 WARN(D-n 표시) / 기한 후 FAIL
      ③ 근거 있음 → 날짜 파싱해 30일+ WARN · 60일+ FAIL
    면제: 목표가에 숫자가 없는 것(ETF·"분산 큼" 등 정량 목표가 아닌 경우).
    """
    d = load("data/app/stocks.json")
    if not d:
        return
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()
    deadline = dt.date.fromisoformat(TARGET_BASIS_DEADLINE)

    for tk, v in (d.get("stocks") or {}).items():
        tgt = str(v.get("target") or "")
        if not re.search(r"\d", tgt):        # 정량 목표가가 아니면 면제
            continue
        basis = (v.get("target_basis") or "").strip()
        tag = re.search(r"stale|의심|극단|실적전", tgt)

        if not basis:
            if tag:
                fail(f"{tk}: 목표가에 '{tag.group(0)}' 경고가 붙었는데 target_basis 없음 — "
                     f"딱지는 경고이지 수정이 아니다(ORCL 8/8 교훈). 재산정하고 근거를 남길 것")
            elif today >= deadline:
                fail(f"{tk}: target_basis 없음 — 목표가 근거 의무화 기한"
                     f"({TARGET_BASIS_DEADLINE}) 경과")
            else:
                warn(f"{tk}: target_basis 없음 — 의무화 D-{(deadline - today).days}"
                     f"({TARGET_BASIS_DEADLINE}부터 FAIL). 산정식·앵커·배수·날짜를 적을 것")
            continue

        m = re.search(r"(\d{4}-\d{2}-\d{2})", basis)
        if not m:
            warn(f"{tk}: target_basis에 산정일(YYYY-MM-DD) 없음 — 나이를 잴 수 없다")
            continue
        try:
            age = (today - dt.date.fromisoformat(m.group(1))).days
        except ValueError:
            warn(f"{tk}: target_basis 산정일 '{m.group(1)}' 파싱 불가")
            continue
        if age >= TARGET_BASIS_FAIL_AGE:
            fail(f"{tk}: 목표가 근거가 {age}일 경과({m.group(1)}) — 재산정 필수")
        elif age >= TARGET_BASIS_WARN_AGE:
            warn(f"{tk}: 목표가 근거 {age}일 경과({m.group(1)}) — 재산정 검토")


def check_setups():
    """[8/7 신설] 경제사냥꾼 조건 트래커(setups) 게이트 — setup_schema.py 감사 재사용.

    정훈 6/28 지시 = *"조건 ~75%+ 충족 & 가격존 진입 시 지정가 발동"* 인데,
    8/6 감사에서 **그 75%를 아무도 계산하지 않고 있었다**(updated 0/19·met_pct 필드
    없음·orders 26건 전부 setup_id 없음). 8/2 "산문 8~9회 vs 오더 0회"와 같은 구조 =
    판단은 있는데 기계에 안 실린다. 여기서 매 보고서마다 기계가 센다.

    FAIL = 스키마 결손(필수 필드·met_pct 불일치·비표준 status) → --migrate로 해소.
    WARN = 운영 신호(stale·기한경과 미채점·발동권 도달인데 오더 미배선) → 사람이 판단.
    """
    try:
        sys.path.insert(0, os.path.join(ROOT, ".claude/skills/portfolio-desk/scripts"))
        import setup_schema
    except Exception as e:
        warn(f"setup_schema 로드 실패 — 셋업 게이트 생략 ({e})")
        return
    # ★[10/12] 감사 대상 경로를 ROOT 기준으로 고정 — 舊엔 setup_schema 모듈 상수라 주입 테스트가 불가능했다.
    _old = (setup_schema.HUNTER, setup_schema.TASKS)
    setup_schema.HUNTER = os.path.join(ROOT, "data/app/hunter.json")
    setup_schema.TASKS = os.path.join(ROOT, "data/app/tasks.json")
    try:
        fails, warns = setup_schema.check(quiet=True)
    except Exception as e:
        warn(f"셋업 감사 실패 ({e})")
        return
    finally:
        setup_schema.HUNTER, setup_schema.TASKS = _old
    for m in fails:
        fail(m)
    for m in warns:
        warn(m)


def check_rule_ledger(latest=None):
    """[8/6 신설] 룰1 낙폭 사다리 원장(rule_log.jsonl) 신선도 게이트.

    룰1은 7/31 RESET 정책으로 **매일 재계산**이 전제다(되돌리면 다시 잠긴다).
    그런데 원장은 7/30 1건에서 멈춰 있었다 — 그 1건이 말하는 상태
    (해금 35%·상한 282,438원·halted=false)와 8/6 실제
    (해금 15%·상한 0원·하드플로어 halted=true)가 정반대였다.
    원장을 읽는 쪽(self-review §8 룰 추적·rule_tracker --score)이 통째로 옛 상태를
    보게 되므로, 보고서 날짜와 원장 최신일이 어긋나면 경고한다.
    """
    p = os.path.join(ROOT, "data/app/rule_log.jsonl")
    if not os.path.exists(p):
        warn("rule_log.jsonl 없음 — 룰1 사다리 원장 미기록(rule_tracker.py --snapshot)")
        return
    dates = []
    for ln in open(p, encoding="utf-8"):
        if not ln.strip():
            continue
        try:
            dates.append(json.loads(ln).get("date"))
        except Exception:
            continue
    dates = sorted(d for d in dates if d)
    if not dates:
        warn("rule_log.jsonl 비어 있음 — 룰1 사다리 원장 미기록")
        return
    last = dates[-1]
    # 최신 보고서 날짜와 비교 (보고서가 있으면 그날, 없으면 오늘 KST)
    ref = None
    if latest:
        rel = latest_report_path(latest)
        if rel:
            m = re.search(r"(\d{4}-\d{2}-\d{2})", rel)
            if m:
                ref = m.group(1)
    if not ref:
        ref = (dt.datetime.now(dt.timezone.utc)
               + dt.timedelta(hours=9)).date().isoformat()
    if last < ref:
        gap = (dt.date.fromisoformat(ref) - dt.date.fromisoformat(last)).days
        msg = (f"rule_log 최신 {last} < 보고서 {ref} ({gap}일 정지) — "
               "룰1 회차·하드플로어 판정은 매일 다시 계산하는 게 전제다. "
               "rule_tracker.py --snapshot 미실행 = 국내 트랙 상태가 옛날 값으로 읽힌다")
        (fail if gap >= 3 else warn)(msg)


# 정정·부정 문맥 — 이 근처의 숫자는 "틀렸다고 적어둔 옛 값"이므로 대조 대상에서 뺀다.
# ★ 이 목록이 없으면 가드가 **정정문 자체를 위반으로 오인**한다(8/27 check_verdict_grounding에서
#   ±320자 윈도우가 옆 섹션을 주웠던 것과 같은 함정).
_FACT_NEG = re.compile(
    r"(舊|구\s*표기|이전\s*표기|폐기|오류|틀렸|틀린|아니라|잘못|정정|오기|오독|→|이었|였다|였던)")


def check_data_archive():
    """[8/30 신설 · 정훈 지시 "기업들 자료 n개년치 다 저장"] 데이터 자산 영속성 감시.

    같은 날 결손 3건이 **전부 같은 클래스**로 드러났다 — *받아오는데 남기지 않는다*:
      ① 자막 → `/tmp`에 저장돼 세션마다 소멸(648편 중 원문 0편)
      ② 재무 원본 → EDGAR가 상장 이래 전 시계열을 주는데 app 요약이 **5기/8기로 자르고
         나머지를 버렸다**. 코드 주석은 *"원본은 data/financials/"* 라고 적혀 있었으나
         **실제로는 저장하지 않았다** — 주석이 사실과 달라 아무도 눈치채지 못했다.
      ③ 주가 → `date,close` 2컬럼뿐이라 거래량·고저가 없고, `signal_score`가 스스로
         *"거래량·고저 필요한 지표는 제외"* 라고 적은 채 반쪽으로 돌았다.

    ⇒ 세 축의 **보유량이 줄면 즉시 잡는다**(WARN). 수집 실패·경로 회귀·실수 삭제가
       조용히 진행되는 것을 막는 것이 목적이라 임계는 느슨하게 둔다.
    """
    checks = [
        ("재무 원본", os.path.join(ROOT, "data", "financials"), ".json", 15,
         "financials.py --all --save"),
        ("주가 OHLCV", os.path.join(ROOT, "data", "history_ohlcv"), ".csv", 35,
         "ohlcv_backfill.py"),
        ("주가 종가", os.path.join(ROOT, "data", "history"), ".csv", 35,
         "history_backfill.py --refresh"),
    ]
    for label, d, ext, floor, cmd in checks:
        if not os.path.isdir(d):
            warn(f"데이터 자산 없음 — {label} 디렉터리 부재({os.path.relpath(d, ROOT)}). "
                 f"`{cmd}`로 수집할 것")
            continue
        n = len([f for f in os.listdir(d)
                 if f.endswith(ext) and not f.startswith("_")])
        if n < floor:
            warn(f"데이터 자산 감소 — {label} {n}개 (기대 {floor}+). "
                 f"수집 실패·경로 회귀·삭제 여부 확인 후 `{cmd}` 재실행")


def check_transcript_persistence():
    """[8/30 신설 · 정훈 지적 "데이터는 다 저장해두라고 했잖아"] 자막 영구 저장 회귀 방지.

    실사고: `hunter_latest.OUTDIR` 기본값이 `tempfile.gettempdir()`이라 **세션이 끝나면
    자막이 통째로 사라졌다.** 게다가 `.gitignore`에 `**/hunter_yt/`가 있어 **두 겹으로** 막혀
    있었다. 그 결과 아카이브 648편 중 원문 자막은 **0편**이 남았고, 8/30 전수 재분석이
    메타데이터로 제한됐다. 8/13(d101)에 이미 "94건 재추출 = 1시간+" 비용을 치렀고
    8/14(d113)에 *"저장은 조회의 부산물이어야 한다"* 는 교훈까지 세웠는데 **같은 도구군에
    적용하지 않았다** — 산문 교훈이 배선을 바꾸지 못한 전형.

    검사 2종:
      ① **경로 회귀** — 자막 기본 저장 경로가 임시 디렉터리로 되돌아가면 **FAIL**.
         (누군가 편의로 되돌리면 다음 세션부터 조용히 다시 사라진다.)
      ② **누적 커버리지** — 아카이브에 id가 있는 영상 중 자막 파일이 없는 비율을 **WARN**으로
         보고한다. 과거분은 재추출(429 페이싱)이 필요하므로 FAIL이 아니라 진척 표시다.
    """
    hp = os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "scripts", "hunter_latest.py")
    try:
        src = open(hp, encoding="utf-8").read()
    except Exception:
        return
    m = re.search(r"^OUTDIR\s*=\s*os\.environ\.get\([^)]*\)", src, re.M)
    if m and "gettempdir" in m.group(0):
        fail("자막 저장 경로 회귀 — hunter_latest.OUTDIR 기본값이 임시 디렉터리다. "
             "세션 종료 시 자막이 사라진다(8/30 실사고: 아카이브 648편 중 원문 0편). "
             "기본값은 레포 내 data/transcripts/ 여야 한다")

    tdir = os.path.join(ROOT, "data", "transcripts", "hunter")
    have = set()
    if os.path.isdir(tdir):
        have = {f[:-3] for f in os.listdir(tdir) if f.endswith(".md")}
    try:
        with open(os.path.join(ROOT, "data", "app", "hunter_archive.json"), encoding="utf-8") as f:
            vids = (json.load(f) or {}).get("videos") or []
    except Exception:
        return
    # 내부 라벨(YouTube ID 아님)은 회수 대상이 아니다 — 분모에서 빼지 않으면
    # 커버리지가 영원히 100%에 못 닿는다(8/12 "분모를 의심하라").
    _YT = re.compile(r"^[A-Za-z0-9_-]{11}$")
    # `transcript_unavailable`은 회수가 원천 불가하다고 확정된 항목(내부 라벨 등) —
    # 분모에 남기면 커버리지가 100%에 못 닿아 WARN이 상시 켜진 채 무뎌진다.
    ids = {v.get("id") for v in vids
           if v.get("id") and _YT.match(v["id"]) and not v.get("transcript_unavailable")}
    if not ids:
        return
    miss = len(ids - have)
    if miss:
        warn(f"자막 원문 미보유 {miss}/{len(ids)}편 "
             f"(보유 {len(ids & have)}편). 과거분은 innertube 429 페이싱 탓에 "
             f"`hunter_latest.py --archive-backfill N`으로 **점진 회수**한다 "
             f"(로컬 이전 후 일괄 배치 권장). 신규분은 이제 자동 영구 저장된다")


def check_canonical_facts():
    """[8/30 신설 · 정훈 지시 "없으면 만들고"] 핵심 수치 정본 대조 — 문서의 숫자가 원장과 어긋나면 잡는다.

    왜 있나: 7/29 CXMT 점유율 오류(문서 '~11%' vs 실제 7%)가 **5주간 CLAUDE.md·master.md·
    crash_tf.md 세 곳에 살아 있었고**, 잡은 것은 우리 가드가 아니라 **유튜브 채널**이었다.
    기존 가드는 *폐기된 룰*·*단위 누락*·*1차 출처 표지*를 보지만
    **"숫자 자체가 틀렸는지"를 보는 장치는 0개**였다.

    설계: `data/app/facts.json`에 수치 + **그 수치를 문서에서 식별하는 정규식(pattern)**을 등록한다.
      · 캡처그룹 1의 값이 원장과 tolerance 밖 → **FAIL**
      · verified_on + recheck_days 경과 → **WARN**(원장 자체가 낡는 것을 막는다)

    ⚠️ **pattern 필수**: 초판은 alias+context 근접 윈도우의 *모든 숫자*를 대조해
       **위양성 38건**을 냈다(SK하이닉스 26%·연도·금액까지 CXMT 점유율로 오인).
       8/27 `check_verdict_grounding`이 ±320자 윈도우로 옆 섹션을 주웠던 것과 같은 함정 —
       **넓은 윈도우는 가드를 못 쓰게 만든다.** 패턴 없는 fact는 조용히 건너뛴다.
    ⚠️ **정정문 오인 방지**: 우리 문서는 틀린 값을 지우지 않고 "舊 11%는 오류"로 남긴다 →
       부정·정정 문맥(`_FACT_NEG`) 근처 매치는 제외한다. 없으면 **고칠수록 빨개진다.**
    ⚠️ 원장은 **작게 유지**한다 — 유지 못 하는 원장은 그 자체가 stale 소스가 된다.
    """
    fp = os.path.join(ROOT, "data", "app", "facts.json")
    try:
        with open(fp, encoding="utf-8") as f:
            facts = (json.load(f) or {}).get("facts") or []
    except FileNotFoundError:
        return
    except Exception as e:
        warn(f"facts.json 파싱 실패({type(e).__name__}) — 수치 정본 가드가 무력화됐다")
        return

    docs = {}
    for rel in ("CLAUDE.md", "docs/master.md", "docs/crash_tf.md", "docs/holdings_outlook.md"):
        try:
            docs[rel] = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        except Exception:
            continue

    today = dt.date.today()
    for fact in facts:
        val, pat = fact.get("value"), fact.get("pattern")
        if val is None:
            continue
        label = fact.get("label") or fact.get("key")
        tol = float(fact.get("tolerance") or 0.5)

        try:
            vd = dt.date.fromisoformat(str(fact.get("verified_on")))
            rd = int(fact.get("recheck_days") or 120)
            if (today - vd).days > rd:
                warn(f"수치 정본 stale — {label} 마지막 확인 {vd}"
                     f"({(today - vd).days}일 경과 > {rd}일). 1차 출처({fact.get('source')}) "
                     f"재확인 후 facts.json 갱신할 것")
        except Exception:
            pass

        if not pat:
            continue
        try:
            rx = re.compile(pat)
        except re.error:
            warn(f"facts.json pattern 정규식 오류 — {label}: {pat!r}")
            continue

        for rel, text in docs.items():
            for m in rx.finditer(text):
                # 패턴이 여러 표기형(정순·역순)을 |로 묶을 수 있으므로 첫 non-None 그룹을 쓴다.
                raw = next((g for g in m.groups() if g), None)
                if raw is None:
                    continue
                try:
                    got = float(raw.replace(",", ""))
                except ValueError:
                    continue
                if abs(got - float(val)) <= tol:
                    continue
                near = text[max(0, m.start() - 90): m.end() + 90]
                if _FACT_NEG.search(near):
                    continue            # "舊 11%는 오류" 같은 정정 서술
                fail(f"수치 정본 불일치 — {rel}: {label} = **{val}{fact.get('unit', '')}**"
                     f"({fact.get('basis', '')} · {fact.get('source', '')}) 인데 문서엔 "
                     f"**{got}**이 정정 표시 없이 적혀 있다 (…{m.group(0)[:40]}…). "
                     f"원장 = data/app/facts.json — 문서를 고치거나, 값이 낡았으면 "
                     f"1차 출처 재확인 후 원장을 갱신할 것")



def check_close_recon(today=None):
    """마감 대사(close_reconcile)가 실제로 돌고 있나 — 스케줄러 JD-close-reconcile의 감시자.

    ★[10/12 신설] 장중 보고서의 '잠정' 수급·낙폭을 확정치로 바꾸는 일은 "마감 후 대사" 할 일로만 남았고
    사람이 시켜야 돌았다(flows.json에 '잠정 — 대사 필요'가 7거래일 누적). 자동화했으니 **안 돌면 알린다.**
    잡는 것: ① 기록 없음 ② 마지막 대사일이 직전 거래일보다 오래됨(PC 꺼짐·작업 삭제)
             ③ 그날 2차 대사(20:10)가 안 돌아 등급이 '잠정'에 멈춤 ④ 대사 메모 전부(수기값 불일치 · 감사 결과 ·
               ★[10/19] 정규장 캡처 없음 · 애프터마켓 부호 반전 · Yahoo 감사 결과)
             ※ [10/19] '확정' = 정규장 캡처 + 애프터 종료 뒤 통합 캡처. '통합만(정규장 캡처 없음)'은 ③이 아니라 메모로 뜬다
    ⚠️ WARN — 운영 상태이지 보고서 결함이 아니다.
    """
    import csv as _csv
    import datetime as _dt
    path = os.path.join(ROOT, "data", "app", "close_recon.json")
    if not os.path.exists(path):
        warn("마감 대사 기록 없음(data/app/close_recon.json) — close_reconcile.py 미실행 · 스케줄러 JD-close-reconcile 확인")
        return
    try:
        o = json.load(open(path, encoding="utf-8"))
        with open(os.path.join(ROOT, "data", "history", "_KS11.csv"), encoding="utf-8") as f:
            days = [r["date"] for r in _csv.DictReader(f)]
    except Exception as e:
        warn(f"마감 대사 기록을 못 읽음 ({e})")
        return
    now = today or _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9)))
    tstr = now.strftime("%Y-%m-%d")
    done = [d for d in days if d < tstr or (d == tstr and now.hour >= 17)]
    last_due = done[-1] if done else None
    if last_due and (o.get("date") or "") < last_due:
        warn(f"마감 대사가 밀렸다 — 마지막 {o.get('date')} < 직전 마감 {last_due}. "
             "`close_reconcile.py --commit` 실행 · 스케줄러 JD-close-reconcile(16:10·20:10)·PC 전원 확인")
        return
    # 일봉 캐시도 같은 PC에서 갱신되므로 PC가 꺼지면 위 검사도 같이 눈이 먼다 → 달력으로 한 번 더 본다.
    #   평일 2일 이상 비면 경고(공휴일 하루는 오탐이라 1일은 봐준다).
    try:
        d0 = _dt.date.fromisoformat(o.get("date"))
        end = now.date() if now.hour >= 17 else now.date() - _dt.timedelta(days=1)
        gap = sum(1 for i in range(1, (end - d0).days + 1)
                  if (d0 + _dt.timedelta(days=i)).weekday() < 5)
        if gap >= 2:
            warn(f"마감 대사가 평일 {gap}일째 안 돌았다(마지막 {o.get('date')}) — PC 전원·스케줄러 JD-close-reconcile 확인. "
                 "네이버는 당일 수급만 주므로 빠진 날은 매체 마감시황으로 수기 보충해야 한다")
            return
    except Exception:
        pass
    if o.get("date", "") < tstr and str(o.get("grade") or "").startswith("잠정"):
        warn(f"마감 대사 {o.get('date')}가 '{o.get('grade')}'에서 멈췄다 — 20:10 2차가 안 돌았다(수급 값은 1차 조회치)")
    for n in o.get("notes") or []:
        warn(f"마감 대사 {o.get('date')} 메모: {n}")


# ★[2026-11-22 감사 C6·D3] 구독 결제 연체 사인 — Claude CLI 고유 문구만(일반어 'subscription|billing'은 모델 응답의
#   '구독비 33,000원' 서술에 걸린다 · 검증자 지적). 런처(run_routine.ps1)와 같은 두 문구.
_BILLING_SIG = re.compile(r"can['’]t use your Claude subscription|payment is past due", re.I)


LOCAL_ROUTINES_RETIRED_ON = "2026-12-11"


def _local_routines_retired(status_date):
    """routines.md 상태표에서 R1·R2가 둘 다 dormant이고, 상태 기록이 폐지일 전의 것인가."""
    try:
        with open(os.path.join(ROOT, "docs", "routines.md"), encoding="utf-8") as f:
            m = re.search(r"<!--\s*routine-status\s*(.*?)-->", f.read(), re.S)
    except OSError:
        return False
    if not m or "R1=dormant" not in m.group(1) or "R2=dormant" not in m.group(1):
        return False
    return bool(status_date) and status_date < LOCAL_ROUTINES_RETIRED_ON


def check_routine_health(today=None):
    """무인 루틴이 실제로 돌고 있나 — 경로 B(로컬 스케줄러)의 유일한 감시자.

    ★[9/1] 무인 루틴을 웹 Routines → 윈도우 작업 스케줄러로 옮기면서 신설.
    웹은 **실패가 기록에 남았다**(대시보드에 빨간 줄). 로컬은 아무 데도 안 남는다 —
    `docs/local_migration.md` §3이 경로 B의 단점으로 콕 집어 적어둔 "실패가 조용하다"가 이것이다.
    런처(`run_routine.ps1`)가 매 실행 끝에 `last_status.json`을 남기므로 **여기서 그걸 읽는다.**

    잡는 것 3가지:
      ① 상태 파일 자체가 없다        = 루틴이 한 번도 안 돌았다(등록·로그인 누락)
      ② verdict != OK                = 마지막 실행이 실패했다(토큰·권한·미로그인)
      ③ 마지막 실행이 오래됐다        = 스케줄러가 조용히 멈췄다(절전·작업 삭제·머신 종료)
      ④ verdict=UNCOMMITTED          = **일은 했는데 커밋을 못 했다**(9/1 R1 실측 — 가장 조용한 실패)
      ⑤ late_min >= 45               = 절전이 예약을 먹었다(9/1 R1 10:00 예약 → 12:00 실행)
    ⚠️ WARN이다 — 보고서 자체의 결함이 아니라 **운영 상태**이므로 커밋을 막지 않는다.
    """
    import datetime as _dt
    path = os.path.join(ROOT, "data", "logs", "routines", "last_status.json")
    if not os.path.exists(path):
        warn("무인 루틴 상태파일 없음 — 아직 한 번도 안 돌았거나 런처 미배선 "
             "(.claude/routines/run_routine.ps1 · docs/routines.md §스케줄)")
        return
    try:
        st = json.load(open(path, encoding="utf-8"))
    except Exception as e:
        warn(f"무인 루틴 상태파일을 못 읽음 ({e}) — {path}")
        return
    # [12/11 새 틀 전환] 폐지한 로컬 루틴의 옛 상태를 '며칠째 안 돌았다'로 올리지 않는다.
    #   전환 이후 날짜의 기록(다시 켰거나 손으로 돌린 것)은 그대로 검사한다.
    if _local_routines_retired((st.get("kst") or "")[:10]):
        return
    verdict = st.get("verdict")
    kind = st.get("kind", "?")
    when = (st.get("kst") or "")[:16]
    if verdict == "UNCOMMITTED":
        # ★[9/1] 가장 조용한 실패 — 루틴이 **일은 다 하고 커밋만 못 한 상태**.
        # 프로세스는 0으로 끝나고 로그도 정상이라 exit code로는 절대 안 보인다.
        # ★[9/17] 舊 힌트는 원인을 '권한 누락'으로 고정해 적었다. 9/14·9/15의 실제 원인은 백그라운드 강제 종료였고
        #   git add/commit은 9/2부터 허용목록에 있었다 — **틀린 원인을 가리키는 경보는 조사를 엉뚱한 데로 보낸다.**
        n = st.get("uncommitted") or "?"
        warn(f"무인 루틴이 커밋을 못 했다 — {kind} @ {when} · 미커밋 {n}건. "
             f"작업물은 워킹트리에 살아 있지만 **다음 세션은 못 본다**(연속성 규약 파손). "
             f"로그 판독 원인: {_routine_log_cause(st.get('log'))}")
    elif verdict == "BG_KILLED":
        warn(f"무인 루틴이 백그라운드 에이전트에 일을 넘기고 강제 종료됐다 — {kind} @ {when}. "
             f"반영 0건(9/14·9/15 R1과 같은 사인). 런처 머리말의 run_in_background:false 규칙이 먹혔는지 로그 확인")
    elif verdict == "UNPUSHED":
        warn(f"무인 루틴 커밋이 origin/main에 없다 — {kind} @ {when} · 푸시 {st.get('pushed')}. "
             f"클라우드 C2·다음 세션이 못 본다. 대화형 세션에서 `git fetch` → rebase → `git push origin HEAD:main`")
    elif verdict == "NO_OUTPUT":
        # ★[9/10] 워킹트리 깨끗 + HEAD 불변 = 돌긴 돌았는데 아무것도 안 남겼다.
        # 9/10 R1: 프롬프트 정상 수신 후 도구 0회로 "대기 중입니다"만 답하고 OK로 기록됐다.
        warn(f"무인 루틴이 아무것도 안 남겼다 — {kind} @ {when} (HEAD 불변·워킹트리 깨끗). "
             f"로그의 모델 응답을 볼 것 — 프롬프트를 작업이 아니라 인사로 받았을 가능성 (로그 {st.get('log')})")
    elif verdict == "BILLING" or (verdict not in ("OK", "REPORT_EXISTS")
                                  and _BILLING_SIG.search(str(st.get("cause") or ""))):
        # ★[2026-11-22 감사 C6·D3] 구독 결제 연체 — 11/10~11/18 R1·R2 9건이 '원인 없는 FAILED 0분'으로만 보였고
        #   원인 확정은 8일 뒤 사람이 했다(클라우드 C2·C3도 같은 날 같이 멈췄다). 런처가 BILLING verdict + cause를 남긴다.
        warn(f"구독 결제 문제(payment past due) — claude.ai/settings/billing 확인 · {kind} @ {when} "
             f"(클라우드 C2·C3도 같이 멈췄을 가능성 · 원인: {st.get('cause') or _routine_log_cause(st.get('log'))})")
    elif verdict not in ("OK", "REPORT_EXISTS"):
        # ★[9/30] REPORT_EXISTS = 클라우드 C3가 먼저 보고서를 내서 R2가 작성을 생략하고 할 일 알림만 보낸 **정상 종료**(exit 0).
        #   이걸 '실패'로 올리면 매 평일 거짓 경보가 한 줄씩 쌓인다 — 경보 피로가 진짜 실패를 묻는다.
        warn(f"무인 루틴 마지막 실행 실패 — {kind} verdict={verdict} @ {when} "
             f"(로그 {st.get('log')}). NOT_LOGGED_IN이면 `claude` 대화형 1회 로그인 필요")
    # ★[9/1] 지각 — 절전이 예약을 먹은 경우. 성공(OK)이어도 늦었으면 말한다.
    late = st.get("late_min")
    if isinstance(late, (int, float)) and 45 <= late <= 600:
        # ★[9/17 원인 확정] 9/11·9/15·9/16·9/17 네 번 다 Kernel-Power 42 TargetState=6(종료)→EffectiveState=5(하이버네이트)
        #   = **빠른 시작 켜진 '종료'**였고 복귀 WakeSourceType=0(사람). wake timer는 종료 상태를 못 깨운다 — 9/1의 '미확정'이 이것.
        warn(f"무인 루틴 지각 실행 — {kind}이 예정({st.get('scheduled')})보다 {int(late)}분 늦게 돌았다 "
             f"@ {when}. 밤에 PC를 '종료'하면(빠른 시작 = 하이버네이트) 예약이 못 깨운다 — "
             f"'절전'으로 두면 WakeToRun이 동작한다(9/17 이벤트로그 확정)")
    try:
        last = _dt.datetime.strptime(st.get("kst", "")[:10], "%Y-%m-%d").date()
        base = today or _kst_now().date()
        gap = (base - last).days
        if gap > 3:
            warn(f"무인 루틴이 {gap}일째 안 돌았다 (마지막 {kind} @ {when}) — "
                 f"작업 스케줄러 상태 확인: Get-ScheduledTask -TaskPath JeonghunDesk")
    except Exception:
        pass
    _check_r1_streak(today)
    _check_r2_streak(today)


def _routine_log_cause(log_path):
    """루틴 로그 본문에서 실패 원인 사인을 읽는다 — 원인을 고정 문구로 추측하지 않는다."""
    try:
        text = open(log_path, encoding="utf-8", errors="replace").read()
    except (OSError, TypeError):
        return "로그를 못 읽음"
    # ★[2026-11-22 감사 C6·D3] 결제 연체 사인을 맨 먼저 — CLI 고유 문구로만 좁힌다(모델 응답의 '구독비' 서술 오탐 방지)
    if _BILLING_SIG.search(text):
        return "구독 결제 연체(payment past due) — claude.ai/settings/billing에서 결제 후 재시도(11/10~18 사인)"
    if "Background tasks still running" in text:
        return "백그라운드 에이전트 강제 종료(600초) — 9/14·9/15 R1 사인"
    if re.search(r"requires approval|승인 대기|허용목록", text):
        return "권한 게이트(승인 대기) — settings.json 허용목록 매칭 확인"
    return "로그 본문에 사인 없음 — 모델 응답을 직접 볼 것"


def _check_r1_streak(today=None, window=5):
    """★[9/17 신설] R1을 **하루 단위로** 본다 — last_status.json 한 장으로는 연속 실패가 안 보인다.

    9/9~9/16 R1은 날마다 **다른 이유로** 실패했다(푸시 차단→도구 0회 2일→백그라운드 강제종료 2일→지각 건너뜀).
    매번 그날의 증상 하나만 고쳤고, 마지막 한 장만 보는 이 검사는 '9/15 UNCOMMITTED'만 말했다.
    **5평일 동안 영상 블록이 하나도 안 쌓였다**는 사실은 어디에도 안 떴다 → 9/17 감사 커버리지 45.9%로 뒤늦게 발견.
    ⇒ 두 축으로 본다: ①일별 R1 로그의 최종 판정(없음·건너뜀 포함) ②**산출물** = hunter_log.md 최신 블록 날짜
      (8/22 '메타 성공 ≠ 생존' — 런처 판정이 OK여도 main에 블록이 없으면 실패다. 9/9·9/10이 OK였다).
    """
    import datetime as _dt
    now = _kst_now()
    base = today or now.date()
    logdir = os.path.join(ROOT, "data", "logs", "routines")
    try:
        have = sorted(fn[3:13] for fn in os.listdir(logdir) if re.match(r"r1_\d{4}-\d{2}-\d{2}\.log$", fn))
    except OSError:
        have = []
    if not have:
        return
    first = _dt.date.fromisoformat(have[0])
    days, d = [], base
    # R1 창(10:00~15:30)이 안 끝난 오늘은 판정하지 않는다.
    if not (today is None and now.hour * 60 + now.minute >= 930):
        d -= _dt.timedelta(days=1)
    while len(days) < window and d >= first:
        if d.weekday() < 5:
            days.append(d)
        d -= _dt.timedelta(days=1)
    outcomes = []
    for day in reversed(days):
        path = os.path.join(logdir, f"r1_{day.isoformat()}.log")
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            outcomes.append((day, "미실행"))
            continue
        verdicts = re.findall(r"=== 종료 verdict=(\w+)", text)
        if verdicts:
            outcomes.append((day, verdicts[-1]))
        elif "지각 한도 초과" in text:
            outcomes.append((day, "SKIPPED_LATE"))
        else:
            outcomes.append((day, "중단(종료줄 없음)"))
    bad = [o for o in outcomes if o[1] != "OK"]
    streak = 0
    for _, v in reversed(outcomes):
        if v == "OK":
            break
        streak += 1
    if len(bad) >= 3 or streak >= 2:
        seq = " · ".join(f"{day.month}/{day.day} {v}" for day, v in outcomes)
        warn(f"R1 영상 프리페치가 최근 {len(outcomes)}평일 중 {len(bad)}일 실패(연속 {streak}) — {seq}. "
             f"날마다 원인이 달라도 결과는 같다: 영상 블록이 안 쌓인다. "
             f"`hunter_audit.py --days 14`로 커버리지 확인 후 `hunter_latest.py --catchup --fetch`로 회수")
    # ② 산출물 — 누가 썼든 hunter_log.md에 최근 블록이 있는가
    try:
        text = open(os.path.join(ROOT, "docs", "research", "hunter_log.md"), encoding="utf-8").read()
        dates = re.findall(r"^## (\d{4}-\d{2}-\d{2})", text, re.M)
        last = max(_dt.date.fromisoformat(x) for x in dates) if dates else None
    except (OSError, ValueError):
        last = None
    if last and days:
        gap = [x for x in days if x > last]
        if len(gap) >= 2:
            warn(f"hunter_log.md 최신 블록이 {last} — 그 뒤 {len(gap)}평일 동안 영상 기록이 없다"
                 f"({', '.join(f'{x.month}/{x.day}' for x in sorted(gap))}). 루틴 판정과 무관하게 산출물이 비었다")

R2_OK_VERDICTS = ("OK", "REPORT_EXISTS", "C3대체")   # C3대체 = 로그 없음(PC 꺼짐)이지만 그날 보고서 있음
R2_JUDGE_AFTER_MIN = 22 * 60     # R2(17:40 · prep 최대 60분 대기 + 작성)가 끝났다고 볼 시각 — 그 전엔 오늘을 판정하지 않는다


def _check_r2_streak(today=None, window=5):
    """★[2026-11-22 감사 C6] R2도 **하루 단위로** 본다 — _check_r1_streak의 R2판.

    11/10·11·12·13·17·18 R2 6회가 전부 'verdict=FAILED 소요=0분'(구독 결제 연체)이었는데 연속 검사는 R1에만 있었다.
    last_status.json 한 장은 R1·R2가 번갈아 덮어써 연속 실패가 안 보인다. 평일·KRX 휴장일 제외(R2는 거래일 루틴).
    판정: 종료줄 verdict(OK·REPORT_EXISTS = 정상) · '오늘 보고서 이미 있음'(舊 로그 = 정상 생략) · 지각 건너뜀 ·
    결제 사인 · 종료줄 없음 · 로그 없음(미실행)."""
    import datetime as _dt
    now = _kst_now()
    base = today or now.date()
    logdir = os.path.join(ROOT, "data", "logs", "routines")
    try:
        have = sorted(fn[3:13] for fn in os.listdir(logdir) if re.match(r"r2_\d{4}-\d{2}-\d{2}\.log$", fn))
    except OSError:
        have = []
    if not have:
        return
    first = _dt.date.fromisoformat(have[0])
    hol = _kr_holidays()
    days, d = [], base
    if not (today is None and now.hour * 60 + now.minute >= R2_JUDGE_AFTER_MIN):
        d -= _dt.timedelta(days=1)
    while len(days) < window and d >= first:
        if d.weekday() < 5 and d.isoformat() not in hol:
            days.append(d)
        d -= _dt.timedelta(days=1)
    # ★[2026-11-25] PC가 꺼져 R2가 안 돈 날(로그 없음)이라도 그날 마감 보고서가 있으면(클라우드 C3 등) 산출물은
    #   났다 — '미실행'을 실패로 세면 PC를 매일 끄는 운영(정상)에서 매주 거짓 경보가 쌓인다. 보고서까지 없으면
    #   그대로 '미실행' 실패다(산출물 공백 자체는 check_cloud_output이 따로 센다).
    try:
        rep_days = {m.group(1) for n in os.listdir(os.path.join(ROOT, "docs", "reports"))
                    if (m := _RPT_DATE_RE.match(n))}
    except OSError:
        rep_days = set()
    outcomes = []
    for day in reversed(days):
        try:
            text = open(os.path.join(logdir, f"r2_{day.isoformat()}.log"), encoding="utf-8", errors="replace").read()
        except OSError:
            outcomes.append((day, "C3대체" if day.isoformat() in rep_days else "미실행"))
            continue
        vs = re.findall(r"=== 종료 verdict=(\w+)", text)
        bill = bool(_BILLING_SIG.search(text))
        if vs:
            v = vs[-1]
            outcomes.append((day, "BILLING" if (bill and v not in R2_OK_VERDICTS) else v))
        elif "오늘 보고서 이미 있음" in text:
            outcomes.append((day, "REPORT_EXISTS"))
        elif "지각 한도 초과" in text:
            outcomes.append((day, "SKIPPED_LATE"))
        elif bill:
            outcomes.append((day, "BILLING"))
        else:
            outcomes.append((day, "중단(종료줄 없음)"))
    bad = [o for o in outcomes if o[1] not in R2_OK_VERDICTS]
    streak = 0
    for _, v in reversed(outcomes):
        if v in R2_OK_VERDICTS:
            break
        streak += 1
    if len(bad) >= 3 or streak >= 2:
        seq = " · ".join(f"{day.month}/{day.day} {v}" for day, v in outcomes)
        bill = [f"{day.month}/{day.day}" for day, v in outcomes if v == "BILLING"]
        warn(f"R2 무인 보고서가 최근 {len(outcomes)}거래일 중 {len(bad)}일 실패(연속 {streak}) — {seq}. "
             f"할 일 카톡·보고서가 낡는다"
             + (f" · 결제 사인({'·'.join(bill)}) → claude.ai/settings/billing 확인" if bill else
                " · 로그(data/logs/routines/r2_*.log)로 원인 확인 후 대화형 '보고서 작성'으로 보강"))


CLOUD_JUDGE_AFTER_MIN = 22 * 60     # C2(16:00 prep)·C3(~17:30 보고서)가 끝났다고 볼 시각 — 그 전엔 오늘을 판정하지 않는다
_PREP_RE = re.compile(r"^prep_(\d{4}-\d{2}-\d{2})\.md$")
_RPT_DATE_RE = re.compile(r"^report_v\d+_(\d{4}-\d{2}-\d{2})(?:[-_][^/]*)?\.md$")


def _cloud_listing():
    """(prep 날짜 집합, {보고서 파일명: 최초 추가 epoch|None}, 출처) — origin/main 우선, 안 되면 워킹트리.

    origin/main을 보는 이유 = K1(로컬 체크아웃이 뒤처진 동안 클라우드 산출물이 '없는' 것처럼 보였다)에 속지 않으려고.
    워킹트리 폴백에선 커밋 시각을 모른다(None = 시각 판정 생략)."""
    names_p, names_r, rtimes, src = None, None, {}, "워킹트리"
    if os.path.exists(os.path.join(ROOT, ".git")):
        try:
            ref = "refs/remotes/origin/main"
            a = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", ref, "docs/prep/"],
                               capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            b = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", ref, "docs/reports/"],
                               capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            if a.returncode == 0 and b.returncode == 0 and b.stdout.strip():
                names_p = [os.path.basename(x) for x in a.stdout.split("\n") if x.strip()]
                names_r = [os.path.basename(x) for x in b.stdout.split("\n") if x.strip()]
                lg = subprocess.run(["git", "-C", ROOT, "log", ref, "--format=@%ct", "--diff-filter=A",
                                     "--name-only", "--since=40 days ago", "--", "docs/reports"],
                                    capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
                cur = None
                for ln in (lg.stdout or "").splitlines():
                    ln = ln.strip()
                    if ln.startswith("@") and ln[1:].isdigit():
                        cur = int(ln[1:])
                    elif ln and cur is not None:
                        bn = os.path.basename(ln)
                        rtimes[bn] = min(cur, rtimes.get(bn, cur))
                src = "origin/main"
        except Exception:                        # noqa: BLE001
            names_p = names_r = None
    if names_r is None:
        try:
            names_p = os.listdir(os.path.join(ROOT, "docs", "prep"))
        except OSError:
            names_p = []
        try:
            names_r = os.listdir(os.path.join(ROOT, "docs", "reports"))
        except OSError:
            names_r = []
    preps = {m.group(1) for n in names_p if (m := _PREP_RE.match(n))}
    reps = {n: (rtimes.get(n) if src == "origin/main" else None) for n in names_r if _RPT_DATE_RE.match(n)}
    return preps, reps, src


def check_cloud_output(today=None, window=5, listing=None):
    """★[2026-11-22 감사 D4] 클라우드 C2(prep)·C3(보고서) **산출물** 공백을 거래일 단위로 센다 — R1 streak·R3
    calibration_debt와 대칭.

    10/15~10/26 prep 7거래일 공백, 11/10~11/18 prep·보고서 동시 공백(구독 결제 연체)이 경보 없이 지나갔다 —
    런처가 그날그날 'C2 prep 없음'을 카톡에 실었지만 **연속 일수**를 세는 장치가 없었다.
    최근 `window` 거래일(주말·KRX 휴장 제외 · 22:00 전엔 오늘 제외) 중
      · docs/prep/prep_{날짜}.md 결측 ≥2 → WARN
      · 그날 15:30 KST 이후 처음 커밋된 report_v*_{날짜}.md 결측 ≥2 → WARN(장중 보고서는 그날 마감 보고서가 아니다)
    listing = (prep 날짜 집합, {보고서 파일명: epoch|None}, 출처) — 주입 테스트용."""
    import datetime as _dt
    now = _kst_now()
    base = today or now.date()
    preps, reps, src = listing if listing is not None else _cloud_listing()
    if not preps and not reps:
        return
    first = min([_dt.date.fromisoformat(x) for x in preps] or [base])
    hol = _kr_holidays()
    days, d = [], base
    if not (today is None and now.hour * 60 + now.minute >= CLOUD_JUDGE_AFTER_MIN):
        d -= _dt.timedelta(days=1)
    while len(days) < window and d >= first:
        if d.weekday() < 5 and d.isoformat() not in hol:
            days.append(d)
        d -= _dt.timedelta(days=1)
    if not days:
        return
    rep_days = set()
    for n, ts in reps.items():
        m = _RPT_DATE_RE.match(n)
        if not m:
            continue
        day = _dt.date.fromisoformat(m.group(1))
        if ts is None:
            rep_days.add(day)
            continue
        t = _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).replace(tzinfo=None) + _dt.timedelta(hours=9)
        if t.date() > day or (t.date() == day and t.hour * 60 + t.minute >= 15 * 60 + 30):
            rep_days.add(day)

    def _run(missing):
        best = cur = 0
        for x in days:                           # days = 최근 먼저 → 이웃한 거래일 연속 결측
            cur = cur + 1 if x in missing else 0
            best = max(best, cur)
        return best

    for what, have, hint in (("C2 prep(docs/prep/prep_{날짜}.md)", {_dt.date.fromisoformat(x) for x in preps},
                              "클라우드 C2 트리거 상태(RemoteTrigger) 확인"),
                             ("15:30 이후 마감 보고서(report_v*_{날짜}.md)", rep_days,
                              "C3·R2 상태 확인 · 대화형 '보고서 작성'으로 보강")):
        miss = [x for x in days if x not in have]
        if len(miss) >= 2 or _run(set(miss)) >= 2:
            warn(f"클라우드 산출물 공백 — {what}가 최근 {len(days)}거래일 중 {len(miss)}일 없음"
                 f"(연속 {_run(set(miss))} · {', '.join(f'{x.month}/{x.day}' for x in sorted(miss))} · 기준 {src}). {hint}")


def check_watch_calls(latest=None):
    """[9/14 신설] 워치 콜 원장이 최신 보고서를 담고 있는지 — 채점 표본이 조용히 새는 것을 막는다.

    ★ 왜 필요한가 — **우리는 이미 한 번 이걸 통째로 잃었다.**
      매 보고서 워치 22종목에 ⭐별점을 매기면서(풀표 규약) `score_calls.py`의 백필 소스는
      `stocks.json`(보유만)이었다 → 워치 콜은 **구조적으로 원장에 못 들어갔다.**
      3개월간 매일 22건씩 만들어 매일 버렸고, 9/14 소급에서 **887콜·종목 23개**가 회수됐다.
      그 사이 `star_validate`는 종목 16개로만 돌아 버킷당 3~4개 → CI가 전부 겹쳤고,
      5회 연속 '판정 불가'가 나왔다. **표본이 부족했던 게 아니라 버리고 있었다.**

      병합 후 실측: 독립 단위 16→37, LOO 부호 유지가 2/3→3/3(단일종목 취약성 해소),
      최종 판정이 🟡'역전 견고'→🟢'역전이 보정에서 무너졌다'로 **뒤집혔다.**
      즉 이 누락은 통계를 흐린 정도가 아니라 **결론을 반대로 만들고 있었다.**

    ⚠️ WARN이다 — 워치 원장은 측정 축이고 어떤 룰도 바꾸지 않으므로 커밋을 막지 않는다.
       단 조용히 낡으면 안 된다: 낡은 채로 `--with-watch`를 돌리면 **표본이 는 줄 알고 옛 표본**을 본다.
    """
    led = os.path.join(ROOT, "data", "app", "watch_calls.jsonl")
    rel = "watch_calls.py --save"
    if not os.path.exists(led):
        warn(f"워치 콜 원장 없음 — 매 보고서 워치 별점이 채점에 안 들어간다. `{rel}`")
        return
    days = set()
    try:
        with open(led, encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    d = json.loads(ln).get("date")
                    if d:
                        days.add(d)
    except (OSError, json.JSONDecodeError) as e:
        warn(f"워치 콜 원장을 못 읽음 ({e}) — `{rel}`")
        return
    if not days:
        warn(f"워치 콜 원장이 비었다 — `{rel}`")
        return
    # 최신 보고서 날짜가 원장에 있는가. 없으면 그 보고서의 워치 별점이 통째로 빠진 것이다.
    rp = latest_report_path(latest) if latest else None
    m = re.search(r"_(\d{4}-\d{2}-\d{2})\.md$", rp or "")
    if not m:
        return
    rday = m.group(1)
    if rday not in days:
        warn(f"워치 콜 원장에 최신 보고서 날짜({rday})가 없다 — 그날 워치 별점이 채점에서 빠진다. `{rel}`")


def check_hunter_tickers():
    """[9/19 R3 신설] 영상 아카이브의 `tickers` 필드가 채워지고 있는지 — 채널 검정의 굶주림 감시.

    ★ 실사고(9/19 R3에서 적발): `hunter_archive.json` 9월분 **67편 전부** `tickers: []`였다.
      마지막으로 채워진 날이 **8/26**. 그 사이 `hunter_replay.py`(채널 언급 → forward 알파)는
      매주 R3에서 돌면서 **615건·62종목·'~2026-08-26'이라는 같은 숫자를 3주간 반복 출력**했고,
      아무도 그게 멈춘 줄 몰랐다 — 숫자가 나오니까 돌아가는 것처럼 보였다.
      상류는 `latest_videos`(보고서 파이프라인이 기입) → `build_app_data`가
      `lv.get("tickers") or []`로 그대로 복사하는 경로라, **상류가 빈 값을 쓰면 하류는 조용히 굶는다.**
      8/30 자막(/tmp)·9/4 뉴스(경로 없음)·9/4 아카이브(덮어쓰기)와 **같은 클래스의 다섯 번째**다.

    ⚠️ WARN이다 — 채널 검정은 **측정 전용 축**이고 어떤 룰도 바꾸지 않으므로 커밋을 막지 않는다.
       단 조용히 멈추면 안 된다: 멈춘 채로 hunter_replay를 읽으면 **옛 표본을 새 결과로 오인**한다
       (실제로 8/30 '스파이크 뒤 되돌림 -2.91%p'가 9/19 파생 복구 후 +0.85%p로 약해졌다).
    """
    p = os.path.join(ROOT, "data", "app", "hunter_archive.json")
    rel = "보고서 파이프라인이 latest_videos에 tickers 기입 → build_app_data.py"
    if not os.path.exists(p):
        return
    try:
        vids = (json.load(open(p, encoding="utf-8")) or {}).get("videos") or []
    except (OSError, json.JSONDecodeError) as e:
        warn(f"영상 아카이브를 못 읽음 ({e}) — {p}")
        return
    dated = [v for v in vids if v.get("date")]
    if not dated:
        return
    last_any = max(v["date"] for v in dated)
    filled = [v["date"] for v in dated if v.get("tickers")]
    if not filled:
        warn("영상 아카이브에 `tickers`가 **한 건도** 없다 — 채널 언급 검정(hunter_replay)이 "
             f"통째로 굶는다. {rel}")
        return
    last_filled = max(filled)
    try:
        gap = (dt.date.fromisoformat(last_any) - dt.date.fromisoformat(last_filled)).days
    except ValueError:
        return
    if gap >= 7:
        n_empty = sum(1 for v in dated if v["date"] > last_filled and not v.get("tickers"))
        warn(f"영상 아카이브 `tickers`가 {gap}일째 비어 있다 (마지막 기입 {last_filled} · "
             f"이후 {n_empty}편 전부 공백) — hunter_replay가 옛 표본을 새 결과처럼 출력한다. {rel}")


def check_memory_index():
    """[9/1 신설] 의미검색 인덱스가 원장보다 낡았는지 — 조용히 낡는 회수를 막는다.

    ★ 왜 필요한가: `memory_embed.py`(bge-m3)는 **파생 인덱스**라 원장이 늘어도 자동으로
      안 따라온다. 그런데 회수는 **성공한 것처럼** 보인다 — 옛 인덱스에서 그럴듯한 결과가
      나오기 때문이다. 8/12 *"쓰는 쪽과 읽는 쪽이 갈리면 데이터는 조용히 사라진다"*의
      인덱스판이고, 여기선 사라지는 게 **최근 기억**이라 더 나쁘다(오늘 내린 결정이 회수 안 됨).

    판정 3단:
      · 라이브러리 미설치        → 침묵 (기능 미도입 상태 = 정상. 강요하지 않는다)
      · 설치됐는데 인덱스 없음   → WARN (쓸 수 있는데 안 만든 상태)
      · 인덱스가 원장보다 낡음   → WARN (가장 위험 — 회수가 성공한 척한다)
    ⚠️ WARN이다. 의미검색은 **랭킹 보조**이지 판정 근거가 아니므로 커밋을 막지 않는다.
    """
    import importlib.util as _u
    if _u.find_spec("sentence_transformers") is None:
        return                                   # 기능 미도입 — 정상
    try:
        sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "scripts"))
        import memory_embed as ME
    except Exception:                            # noqa: BLE001
        return
    try:
        # ⚠️ ROOT 상대로 읽는다 — 모듈 상수(절대경로)를 쓰면 주입 테스트가 임시 ROOT를
        #    못 쓰고, 그러면 이 가드는 **음성 테스트가 불가능한 가드**가 된다(9/1 실측).
        mp = ME.meta_path(ROOT)
        meta = json.load(open(mp, encoding="utf-8")) if os.path.exists(mp) else None
        cur = ME._fingerprint(ROOT)
    except Exception as e:                       # noqa: BLE001
        warn(f"의미검색 인덱스 상태를 못 읽음 ({e}) — memory_embed.py --status")
        return
    if meta is None:
        warn("의미검색 인덱스 미생성 — sentence-transformers는 깔려 있는데 인덱스가 없다. "
             "`memory_embed.py --build` (없으면 memory_recall이 어휘 일치로만 회수한다)")
        return
    old = meta.get("fingerprint") or {}
    if old.get("hash") != cur.get("hash"):
        dn = (cur.get("reports_n") or 0) - (old.get("reports_n") or 0)
        warn(f"의미검색 인덱스가 원장보다 낡았다 — 보고서 {old.get('reports_n')}→{cur.get('reports_n')}편"
             + (f"(+{dn})" if dn else "") + ". `memory_embed.py --build`로 갱신할 것 — "
             "낡은 인덱스는 **최근 기억을 회수에서 통째로 누락시키면서 성공한 것처럼 보인다**")


_ORDER_DEAD = re.compile(r"폐기|취소|체결|완료|종결|미접수 확정")   # 폴백 전용 — 정본 = order_check.plan_state


def _order_live(o: dict) -> bool:
    """계획 오더가 살아 있나 — ★[10/22 리뷰 반영] order_check.plan_state와 **같은 판정**을 쓴다.
    舊 _ORDER_DEAD는 '등록 완료 — 체결 대기'를 종결로 읽어 '매일 등록' 오더를 생존 감시에서 뺐다(두 정규식이 따로 놀았다)."""
    try:
        import order_check as _OC
        return _OC.plan_state(o) == "active"
    except Exception:
        return not _ORDER_DEAD.search(str(o.get("status") or ""))


def _json_opt(rel):
    """있으면 읽고 없으면 None — load()와 달리 부재를 FAIL로 올리지 않는다(선택 산출물용)."""
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def check_us_ledger():
    """미국 트랙 원장(us_track.json)이 깨졌으면 WARN [10/22 신설 · d251 리뷰 반영].

    舊 tranche_rules._us_read는 모든 예외를 {}로 삼켜 깨진 원장(머지 충돌 표식·잘린 쓰기·형식 틀린 행)이
    **'사이클 없음'**으로 읽혔다 — 미국 매수 알림이 조용히 꺼지고 --us-start가 그 위에 새 사이클을 쓸 수 있었다.
    지금은 tranche_rules가 status=error로 매수 판단을 보류한다(fail-closed). 보류도 조용하므로 게이트에서 올린다.
    판정은 tranche_rules._check_cycle과 **같은 검사**를 쓴다(따로 놀면 한쪽만 통과한다)."""
    p = os.path.join(ROOT, "data", "app", "us_track.json")
    if not os.path.exists(p):
        return
    tail = " — 고치기 전까지 미국 매수 판단 보류(us_track = error · 재등록 알림·오더 점검은 막히고 매수존 알림엔 보류 사유가 붙는다)"
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        warn(f"미국 트랙 원장 깨짐: us_track.json 읽기 실패({type(e).__name__}){tail}")
        return
    if d is None:
        return
    if not isinstance(d, dict):
        warn(f"미국 트랙 원장 깨짐: 최상위가 객체가 아니다{tail}")
        return
    cur = d.get("cycle")
    if not cur:
        return
    try:
        import tranche_rules as _TR
    except Exception:  # noqa: BLE001
        return
    try:
        _TR._check_cycle(cur)
    except ValueError as e:
        warn(f"미국 트랙 원장 깨짐: {e}{tail}")


def check_tranche_fill_ledger(today=None):
    """트랜치 원장(us_track·kr_track)의 체결이 **체결 원장(trades.jsonl)에도 있나** [10/31 신설].

    ★[10/31 R3 실사고] 10/22 22:33 ANET 1주 $177이 체결됐고, 10/23 00:20 세션이
    `tranche_rules.py --us-execute`로 **정식 기록**했다. 그런데 그 도구는 `us_track.json`에만 쓴다 —
    `trades.jsonl`·`portfolio.json`에는 **한 줄도 안 들어갔다**. 7일 뒤 10/29 대화형 토스 대조가
    *"us_track에만 있던 체결"*로 발견해 보강했다(v123). 그동안 체결 원장은 보유 12종목이었고,
    `performance`·`shadow_bench`·`trades --realized`·별점 풀표가 **없는 주식으로 돌았다.**

    기존 가드가 왜 못 봤나 — `check_trade_ledger`(trades --reconcile)는 **원장 안의 불일치**를 보고,
    토스 대조는 **로컬 전용**이다. 행이 아예 없으면 어긋날 것도 없다 ⇒ *"없는 것"을 묻는 축이 없었다.*
    (8/22 '메타 성공 ≠ 생존'과 같은 형태 — 트랜치 원장은 성공적으로 기록됐다.)

    판정: 체결일 **+1일**이 지난 트랜치 체결마다 trades.jsonl에 같은 티커 매수가 ±4일 안에 있어야 한다.
    ⚠️ 금액은 비교하지 않는다(나눠 산 회차·수수료·분수주 때문에 오탐이 난다) — **행의 존재**만 본다.
    """
    import datetime as _dt
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    rows, seen = [], set()
    tpath = os.path.join(ROOT, "data", "app", "trades.jsonl")
    if not os.path.exists(tpath):
        return
    for ln in open(tpath, encoding="utf-8"):
        ln = ln.strip()
        if not ln:
            continue
        try:
            r = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        if r.get("side") == "buy" and r.get("ticker") and r.get("date"):
            rows.append((str(r["date"])[:10], str(r["ticker"])))
    for fn, track in (("us_track.json", "미국"), ("kr_track.json", "국내")):
        d = _json_opt(os.path.join("data", "app", fn))
        if not isinstance(d, dict):
            continue
        for f in (d.get("cycle") or {}).get("fills") or []:
            tk, fd = f.get("ticker"), str(f.get("date") or "")[:10]
            if not tk or len(fd) != 10:
                continue
            try:
                fdate = _dt.date.fromisoformat(fd)
            except ValueError:
                continue
            if (today - fdate).days < 1:        # 당일 기록분은 유예
                continue
            hit = any(t == tk and abs((_dt.date.fromisoformat(rd) - fdate).days) <= 4
                      for rd, t in rows)
            key = (fn, fd, tk)
            if not hit and key not in seen:
                seen.add(key)
                warn(f"트랜치 원장에만 있는 체결 — {track} 트랙 {fd} {tk} "
                     f"{f.get('usd') or f.get('krw') or ''}: trades.jsonl에 매수 행이 없다 "
                     "(--us-execute/--execute는 트랜치 원장만 쓴다 → `trades.py --add`로 체결 원장·"
                     "portfolio.json까지 같이 기록할 것 · 10/22 ANET 7일 누락과 같은 형태)")


def check_calibration_debt(today=None):
    """주말 캘리브레이션(R3)이 밀렸으면 WARN [10/31 신설].

    ★[10/31 실사고] **10/24 R3(18회차)가 통째로 안 돌았다.** 알게 된 경로는 가드가 아니라
    `call_scorecard.md`의 최신 블록 날짜를 사람이 눈으로 본 것이다(10/17 다음이 10/31).
    같은 주에 보고서도 10/22·10/23·10/26 **3거래일 공백**이었다 — 머신이 꺼져 있던 주다.
    `check_routine_health`가 이 역할을 해야 하지만 그 입력(`data/logs/routines/last_status.json`)은
    **로컬 머신에만 있고 .gitignore에 걸려** 클라우드에서는 항상 '상태파일 없음'만 낸다
    (data_coverage §3 #11 — 2주 연속 판정 불능으로 적어 둔 그 구멍이 5주 더 돌았다).

    ⇒ 루틴의 **산출물**로 판정한다(8/22 '메타 성공 ≠ 생존' — 실행 로그가 아니라 결과물을 본다).
    R3는 주 1회이므로 최신 스코어카드 블록이 **8일**을 넘기면 캘리브레이션 부채가 생긴 것이다.
    ⚠️ WARN이다 — R3를 못 돈 것 자체가 보고서를 막을 이유는 아니다. 다만 조용히 밀리지는 않게 한다.
    """
    import datetime as _dt
    import re as _re
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    p = os.path.join(ROOT, "docs", "research", "call_scorecard.md")
    if not os.path.exists(p):
        return
    m = _re.search(r"^## 콜 검증 (\d{4}-\d{2}-\d{2})", open(p, encoding="utf-8").read(), _re.M)
    if not m:
        warn("콜 스코어카드에서 최신 회차 날짜를 못 읽었다 — 헤딩 형식('## 콜 검증 YYYY-MM-DD') 확인")
        return
    try:
        last = _dt.date.fromisoformat(m.group(1))
    except ValueError:
        return
    age = (today - last).days
    if age > 8:
        warn(f"주말 캘리브레이션(R3) 부채 {age}일 — 최신 스코어카드가 {last.isoformat()}이다 "
             "(주 1회 기준 8일 초과). self-review 스킬로 돌릴 것 · R3가 안 돌면 별점·목표가·"
             "오미션 채점이 통째로 멈추고 그 사실을 아무도 안 본다(10/24 18회차 실제 누락)")


def check_playbook_fresh(today=None):
    """R3가 돌았는데 `desk_playbook.md` §2 갱신 단계를 빼먹었으면 WARN [11/7 신설].

    ★[11/7 실사고] §2 헤딩의 `최신: 2026-10-17`이 **3주 묵어 있었다.** 10/24 R3는 아예 안 돌았고
    (`check_calibration_debt`가 그걸 잡으러 10/31에 생겼다), **10/31 R3는 돌았는데 §2를 안 고쳤다.**
    self-review §4는 *"최신 Brier·별점 갭·매수존 진입률·사냥꾼 정확도를 §2에 반영"*을 필수로 적어 뒀지만
    그 문장을 지키는지 보는 장치가 없었다 — CLAUDE.md의 그 교훈 그대로다(*"교훈을 산문으로 적는 것은
    재발을 막지 못한다"*).

    §2는 **전 데스크·PM이 매 작업 전에 읽는 교정값**이다. 스코어카드만 갱신되고 §2가 멈추면
    데스크는 3주 묵은 Brier·별점 갭으로 과신을 반론한다(§2가 리스크 데스크의 공식 브레이크 입력이다).

    ⇒ 판정축 = **두 산출물의 날짜 차이**(8/22 '메타 성공 ≠ 생존' — 실행 로그가 아니라 결과물을 본다).
    스코어카드가 신선한데(= R3가 돌았는데) §2가 그보다 8일 넘게 뒤처져 있으면 그 단계를 뺀 것이다.
    R3 자체가 밀린 경우는 `check_calibration_debt`가 따로 잡으므로 여기서 중복 경고하지 않는다.
    """
    import datetime as _dt
    import re as _re
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    sc = os.path.join(ROOT, "docs", "research", "call_scorecard.md")
    pb = os.path.join(ROOT, "docs", "desk_playbook.md")
    if not (os.path.exists(sc) and os.path.exists(pb)):
        return
    m = _re.search(r"^## 콜 검증 (\d{4}-\d{2}-\d{2})", open(sc, encoding="utf-8").read(), _re.M)
    if not m:
        return
    try:
        sc_date = _dt.date.fromisoformat(m.group(1))
    except ValueError:
        return
    # R3 자체가 밀린 건 check_calibration_debt의 몫
    if (today - sc_date).days > 8:
        return
    mp = _re.search(r"^## §2 캘리브레이션 교훈[^\n]*?최신: (\d{4}-\d{2}-\d{2})",
                    open(pb, encoding="utf-8").read(), _re.M)
    if not mp:
        warn("desk_playbook §2 헤딩에서 '최신: YYYY-MM-DD'를 못 읽었다 — 형식 확인"
             "(이 날짜가 R3가 §2를 갱신했는지 보는 유일한 축이다)")
        return
    try:
        pb_date = _dt.date.fromisoformat(mp.group(1))
    except ValueError:
        return
    lag = (sc_date - pb_date).days
    if lag > 8:
        warn(f"desk_playbook §2가 스코어카드보다 {lag}일 뒤처졌다 "
             f"(§2 최신 {pb_date.isoformat()} · 스코어카드 {sc_date.isoformat()}) — "
             "R3는 돌았는데 self-review §4의 '§2 수치 갱신' 단계를 뺀 것이다. "
             "§2는 전 데스크가 과신을 반론할 때 쓰는 교정값이라 멈추면 묵은 Brier·별점 갭으로 판단한다"
             "(11/7 실사고 = 3주 정지)")


IDEA_INBOX_SINCE = "2026-11-05"   # 정훈 승인(11/4 "둘 다 해") 다음 보고서부터


def check_idea_inbox(rel=None, today=None):
    """유니버스 밖 신규 아이디어가 판정 없이 쌓이거나, 보고서에서 그 칸이 빠지면 WARN [11/4 신설].

    ★[11/4 정훈 지적] *"왜 쿠팡·앤트로픽 상장·양자주가 우리 판단에 필요 없어?"* — 분석이 보유·워치 26종목에
    고정돼 밖에서 들어온 이름이 적히지도 판정되지도 않았다(hunter.json 383편 중 밖의 개별 종목은 극소수).
    `idea_inbox.py`가 통로다. 산문 약속은 안 지켜지므로(8/27) ①new 7일 초과 ②보고서 섹션 누락을 잡는다.
    WARN — 측정 축이라 커밋을 막지 않는다.
    """
    import datetime as _dt
    import re as _re
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    p = os.path.join(ROOT, "data", "app", "idea_inbox.json")
    if os.path.exists(p):
        try:
            ideas = json.load(open(p, encoding="utf-8")).get("ideas", [])
        except (OSError, ValueError):
            warn("신규 아이디어 수신함(idea_inbox.json)을 못 읽었다 — 형식 확인")
            ideas = []
        old = [x.get("ticker") for x in ideas if x.get("status") == "new" and x.get("first_seen")
               and (today - _dt.date.fromisoformat(x["first_seen"])).days > 7]
        if old:
            warn(f"신규 아이디어 미판정 {len(old)}건 7일 초과 — {', '.join(old[:8])} · "
                 "`idea_inbox.py --triage <티커> --status ... --note ...`로 판정할 것(기각도 판정이다)")
    if rel is None:
        return
    m = _re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(rel))
    if not m or m.group(1) < IDEA_INBOX_SINCE:
        return
    rp = os.path.join(ROOT, rel)
    if os.path.exists(rp) and "유니버스 밖" not in open(rp, encoding="utf-8").read():
        warn(f"보고서에 「🔭 유니버스 밖」 섹션 누락 ({os.path.basename(rel)}) — "
             "`idea_inbox.py --report` 출력을 붙일 것(11/4 정훈 지적: 보유 밖 정보를 버리지 말 것)")


MARKET_SCAN_SINCE = "2026-11-06"   # 11/5 신설 — 다음 거래일 보고서부터
MARKET_SCAN_MAX_DAYS = 8           # 주간 주기 + 하루 여유


def check_market_scan(rel=None, today=None):
    """시장 전체 스캔(market_scan.py)이 주간 주기를 놓치거나, 보고서에서 그 표가 빠지면 WARN [11/5 신설].

    ★[11/5 정훈] *"시장 전체를 훑는 방법을 고안해서 해보자"* — 11/4 수신함은 **누가 말해 준 이름**만 받았다
    (경제사냥꾼·데스크 특징주). 스캐너가 미국 $10B+ 968·코스피200+코스닥100을 같은 규칙으로 훑는다.
    도구가 안 불리면 다시 좁아진다(9/29 DORMANT 교훈) → ①스캔 8일 초과 ②보고서 「시장 전체 스캔」 누락을 잡는다.
    WARN — 측정·발견 축이라 커밋을 막지 않는다.
    """
    import datetime as _dt
    import re as _re
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    if today.isoformat() < MARKET_SCAN_SINCE:
        return
    p = os.path.join(ROOT, "data", "app", "market_scan.json")
    try:
        at = _dt.date.fromisoformat(json.load(open(p, encoding="utf-8"))["run_at"][:10])
        age = (today - at).days
    except (OSError, ValueError, KeyError):
        at, age = None, None
    if age is None:
        warn("시장 전체 스캔 결과 없음(data/app/market_scan.json) — `market_scan.py --to-inbox`로 돌릴 것")
    elif age > MARKET_SCAN_MAX_DAYS:
        warn(f"시장 전체 스캔 {age}일 전({at}) — 주간 주기 초과 · `market_scan.py --if-stale 6 --to-inbox`")
    if rel is None:
        return
    m = _re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(rel))
    if not m or m.group(1) < MARKET_SCAN_SINCE:
        return
    rp = os.path.join(ROOT, rel)
    if os.path.exists(rp) and "시장 전체 스캔" not in open(rp, encoding="utf-8").read():
        warn(f"보고서에 「🛰️ 시장 전체 스캔」 표 누락 ({os.path.basename(rel)}) — "
             "`market_scan.py --report --top 8`을 🔭 섹션에 붙일 것(누가 말해 주지 않은 종목도 보이게)")


def check_order_check(today=None):
    """토스 미체결 ↔ 계획 대조(order_check.py)의 마지막 결과를 읽는다 [9/21 신설].

    ★[9/21 실사고] 앱 결함 카드(6/26 '보류' NAVER 매수)를 보고 토스에 **NAVER 196,400원 매수**가
    접수됐다 — ⭐2 기한부 홀드·룰6 국내 초과·사다리 0원 세 곳과 충돌. 같은 날 두산로보 '매일 등록'
    오더는 전날분이 **미등록**이었다. 알림(notify)은 "걸어라"까지만 했고 **걸린 것이 계획과 같은가**를
    보는 장치가 없었다(v81 '4건 접수 완료' 3일 오보도 같은 구멍).
    토스 키는 로컬 대화형 세션에만 있으므로 여기서는 **결과 파일**을 읽는다:
      ① 🔴(계획 밖 매수·보류/폐기 오더와 같은 주문·⭐2 추가매수·룰6 중 국내 매수) = WARN
      ② 🟡(매일 등록 오더 미등록·밴드 밖) — 당일·전일 결과만 WARN
      ③ '매일 등록' 오더가 있는데 대조가 3일 넘게 없다 = WARN(생존 미확인)
    """
    import datetime as _dt
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    tasks = _json_opt("data/app/tasks.json") or {}
    always = [o for o in tasks.get("orders", [])
              if o.get("register_policy") == "always" and _order_live(o)]
    r = _json_opt("data/app/order_check.json")
    if not r:
        if always:
            warn(f"토스 미체결 대조 기록 없음 — '매일 등록' 오더 {len(always)}건이 실제로 걸렸는지 확인한 적이 없다 "
                 "(order_check.py · 로컬 대화형 세션)")
        return
    try:
        age = (today - _dt.date.fromisoformat(str(r.get("checked_at", ""))[:10])).days
    except ValueError:
        age = 99
    when = str(r.get("checked_at", ""))[:16]
    if r.get("source") == "unavailable" and age <= 3:
        warn(f"토스 미체결 대조 미실행({when} · 키 없음/인증 실패) — '주문 없음'이 아니다")
    red = [f for f in r.get("findings", []) if f.get("level") == "red"]
    yel = [f for f in r.get("findings", []) if f.get("level") == "yellow"]
    if red and age <= 3:
        warn(f"토스 미체결에 계획과 충돌하는 주문 🔴{len(red)}건({when}) — "
             + " / ".join(f["msg"][:90] for f in red[:3])
             + " → 정훈이 토스에서 직접 취소 후 order_check.py 재실행")
    if yel and age <= 1:
        warn(f"토스 미체결 대조 🟡{len(yel)}건({when}) — " + " / ".join(f["msg"][:90] for f in yel[:3]))
    if always and age > 3:
        warn(f"토스 미체결 대조가 {age}일째 없다(마지막 {when}) — '매일 등록' 오더 {len(always)}건 생존 미확인")


def check_monthly_dca(today=None):
    """룰9 VOO 정액 적립(월 10만원)이 이달 집행 또는 기록됐는가 [9/21 신설].

    ★[9/21 발견] 7월(7/17)·8월(8/14)은 집행됐는데 **9월분은 원장에도 오더북에도 흔적이 없었다.**
    룰9 원문은 *"매 보고서가 당월 집행 여부 체크"*였지만 그걸 하는 코드는 0줄이었다 — 산문 절차.
    룰9는 '타이밍 판단 없이 기계적으로 돈을 넣는' 유일한 경로다. 이게 조용히 멈추면 현금은
    사다리(0원)와 룰6에만 걸려 계속 논다 — 9/21 현금 14.3%가 정확히 그 상태였다.
    ⚠️ 입금이 없어 건너뛴 달도 정상일 수 있다 — 그 경우 `ord-voo-dca-YYYY-MM`에 **사유를 남기면** 통과한다.
    판정은 월급일(7/17·8/14 실측) 여유를 두고 **20일 이후**부터 한다.
    """
    import datetime as _dt
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    tasks = _json_opt("data/app/tasks.json") or {}
    orders = tasks.get("orders", [])
    rule = [o for o in orders if o.get("id") == "ord-voo-dca-rule"
            and not re.search(r"폐기|종결|중단", str(o.get("status") or ""))]
    if not rule or today.day < 20:
        return
    ym = today.strftime("%Y-%m")
    p = os.path.join(ROOT, "data", "app", "trades.jsonl")
    if os.path.exists(p):
        for ln in open(p, encoding="utf-8"):
            ln = ln.strip()
            if not ln or ln.startswith("//"):
                continue
            try:
                t = json.loads(ln)
            except ValueError:
                continue
            if t.get("ticker") == "VOO" and t.get("side") == "buy" and str(t.get("date", "")).startswith(ym):
                return
    if any(str(o.get("id", "")).startswith(f"ord-voo-dca-{ym}") for o in orders):
        return
    warn(f"룰9 VOO 정액 적립 {ym}분이 체결 원장에도 오더북에도 없다 — 집행했으면 원장 기입, "
         f"입금이 없어 건너뛰었으면 tasks.json에 'ord-voo-dca-{ym}'로 사유를 남길 것 "
         "(룰9는 타이밍 판단 없이 돈을 넣는 유일한 경로다)")


def check_desk_value_gate(today=None):
    """데스크 매매 가치 게이트 [9/30 d222 정훈 승인 — 시스템 평가 제안 A].

    9/30 실측: 76일간 데스크 매매가 '가만히 있었다면' 대비 **-2.83%p**(매도 -235,631원, META 한 건 -193,890원).
    외부 문헌(LLM 트레이딩 에이전트·개인투자자)도 같은 결론이다. → 시스템이 스스로 쓸모를 증명하게 한다.
    ① 월간 원장(desk_value_log.json)이 35일 넘게 안 쌓이면 WARN(측정이 멈추면 게이트도 멈춘다)
    ② 게이트일(2027-03-31) 이후 누적 기여 < 0 이면 WARN — **코어-위성 전환 안건 상정**(자동 전환 아님)
    ★[10/1 정훈 승인 — 판정값 = 구독비 차감 순가치] 정훈 *"한 달 3만원 넘게 내고 굴리는 거야 — 그만한 성과가
      나올 시스템"*. 매매 기여(gross)가 0을 넘어도 구독비(연 36만원 ≈ 계좌의 4.4%)를 못 넘으면 시스템은 제 값을
      못 한 것이다 → 원장에 `desk_value_net_pct`가 있으면 **그 값**으로 판정한다(없으면 舊 gross로 폴백).
    """
    import datetime as _dt
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    log = _json_opt("data/app/desk_value_log.json")
    if not log or not log.get("months"):
        warn("데스크 매매 가치 월간 원장이 비었다 — `performance.py --emit`으로 기록할 것 (d222 게이트의 입력)")
        return
    last_m = max(log["months"])
    last = log["months"][last_m]
    try:
        age = (today - _dt.date.fromisoformat(str(last.get("to")))).days
    except ValueError:
        age = 999
    if age > 35:
        warn(f"데스크 매매 가치 월간 원장이 {age}일째 멈췄다(마지막 {last.get('to')}) — "
             "`performance.py --emit` 실행 (d222 게이트는 월간 측정이 쌓여야 판정할 수 있다)")
    gate = _dt.date.fromisoformat(log.get("gate_date") or "2027-03-31")
    gross, net = last.get("desk_value_pct"), last.get("desk_value_net_pct")
    v = net if isinstance(net, (int, float)) else gross
    basis = (f"구독비 차감 순가치 {v:+.2f}%p (매매 기여 {gross:+.2f} − 구독비 {last.get('system_cost_pct')})"
             if isinstance(net, (int, float)) and isinstance(gross, (int, float))
             else f"매매 누적 기여 {v:+.2f}%p(구독비 미차감 — performance.py --emit으로 순가치 기록할 것)"
             if isinstance(v, (int, float)) else "")
    if today >= gate and isinstance(v, (int, float)) and v < 0:
        warn(f"d222 게이트 도달 — 데스크 {basis} < 0 → **코어-위성 전환 안건 상정** "
             "(지수 코어 + 확신 종목 위성). 자동 전환 아님 — PM이 월별 추이와 함께 정훈에게 올린다")


def check_pre_report(latest=None):
    """보고서 전 선행 작업(tasks.json pre_report)이 보고서가 나온 뒤에도 미완이면 잡는다 [9/22 신설].

    ★[9/22 정훈 지시] *"나머지는 내일 보고서 작성하라고 하면 너가 자동으로 이거 먼저 해야 된다고 말해줘"* —
    세션 끝에 남긴 "다음에 할 것"은 지금까지 채팅 산문으로만 남아 다음 세션이 못 봤다.
    r2_brief.py가 맨 위에 띄우고, 이 검사는 **그 뒤에 나온 보고서가 그걸 건너뛰었는지**를 본다
    (추가일 < 최신 보고서 날짜인데 done=false = 알리지도 처리하지도 않고 보고서를 냈다).
    """
    tasks = _json_opt("data/app/tasks.json") or {}
    pre = [x for x in (tasks.get("pre_report") or []) if isinstance(x, dict) and not x.get("done")]
    if not pre:
        return
    latest = latest if latest is not None else latest_version()
    rel = latest_report_path(latest) if latest is not None else None
    m = re.search(r"_(\d{4}-\d{2}-\d{2})", rel or "")
    if not m:
        return
    skipped = [x for x in pre if str(x.get("added") or "9999")[:10] < m.group(1)]
    if skipped:
        warn(f"보고서 전 선행 작업 {len(skipped)}건이 v{latest}({m.group(1)}) 이후에도 미완 — "
             + " / ".join(f"{x.get('id')}: {str(x.get('text'))[:60]}" for x in skipped[:3])
             + " → 처리 후 tasks.json pre_report done=true(+done_note), 못 하면 사유를 done_note에")


# 라벨·action 어느 쪽이든 이 표현이면 기한이 달린 홀드다.
_HOLD_DATED = re.compile(r"기한부|조건부\s*트리거|양방향\s*트리거")
# ★[2026-11-22 감사 C2 · 배치1 요청(1)] 닫힘 표지는 **상태 머리**에서만 읽는다.
#   舊 r"^\s*⚪|종결|폐기|체결|취소"는 '^'가 ⚪에만 걸리고 나머지 단어는 문장 어디서나 맞았다 —
#   o-kr-proceeds-voo '계획 — 국내 매도 3건(d280) 체결 + 결제(T+2) 후 …'가 닫힌 오더로 읽혀 감시에서 빠졌다
#   (11/19 check_exit_rules '미체결이면 재주문' 거짓 경보와 같은 계열). 머리 = 앞 공백·굵게(**) 뒤 첫 표지.
#   '체결 대기'·'체결되면'처럼 미래형은 닫힘이 아니다. ⚠️ 체결됨(취소 실패)은 닫힘이다(이미 체결).
_CLOSED_HEAD = (r"^\s*(?:\*\*)?\s*(?:[⚪⛔✅⌛❌]|⚠️?\s*체결됨|종결|폐기|철회|취소"
                r"|체결(?!\s*(?:대기|전|되면|시\b|예정|확인\s*전)))")
_ORDER_CLOSED = re.compile(_CLOSED_HEAD)


def check_lapsed_holds(today=None):
    """기한부·조건부 홀드의 만기가 지났는데 판정 기록이 없으면 잡는다 [11/1 신설].

    ★두산로보 8/4 확정 — *"3Q 매출 200억 미달이면 조건 없이 트림"*. 10/29 매출이 161.75억이었는데
    v125~v127이 '79,000 대기 유지'로 넘겼다(79,000 = 현재가 +45%, 20거래일 도달 6~20%).
    조건은 `note` 산문 안에만 있었고 만기가 왔는지 보는 장치가 없었다. 8/2의 재현이다 —
    *오더북에 들어간 것만 집행된다.* ⇒ 살아 있는 기한부 홀드엔 `expires`를 두고, 지나면
    `resolved_note`(판정 결과)가 있어야 한다.
    """
    tasks = _json_opt("data/app/tasks.json") or {}
    today = today or dt.date.today()
    for o in tasks.get("orders") or []:
        if not isinstance(o, dict):
            continue
        if not _HOLD_DATED.search(f"{o.get('label', '')} {o.get('action', '')}"):
            continue
        if _ORDER_CLOSED.search(str(o.get("status", ""))):
            continue
        exp = o.get("expires")
        if not exp:
            warn(f"기한부 홀드에 만기 없음 [{o.get('id')}] — orders `expires`(YYYY-MM-DD)를 적을 것")
            continue
        try:
            d0 = dt.date.fromisoformat(str(exp)[:10])
        except ValueError:
            warn(f"기한부 홀드 만기 형식 오류 [{o.get('id')}] {exp}")
            continue
        if d0 < today and not o.get("resolved_note"):
            warn(f"기한부 홀드 만기 {(today - d0).days}일 경과 [{o.get('id')}] "
                 f"{str(o.get('label'))[:50]} — 조건 판정을 `resolved_note`에 남길 것(미충족도 판정이다)")


# ★[2026-11-22 감사 C2] 같은 머리 판정(舊 = '(?<!미)체결'을 문장 어디서나 — '계획 — … 체결 + 결제 후'를 닫힘으로 읽었다).
_EXIT_ORDER_CLOSED = _ORDER_CLOSED


def check_exit_rules(today=None):
    """룰8 정리 기준(d282 · 11/19 정훈 승인) — 2/3 충족 종목에 매도 오더가 없으면 잡는다.

    ★계기: 11/19 정훈 *"+몇% 하락 몇% 되면 팔고 정리하는 기준을 정해두자"* → 가격 % 룰은 검정 기각
    (`pct_exit_test.py` 24개 전부 Holm 1.000) → 이익전망·분기마진·룰2 3조건 중 2개 = 정리로 승인.
    정리 판정은 `exit_rules.py --save`가 data/app/exit_rules.json에 쓴다. 판정이 나왔는데 오더북에
    매도가 없으면 8/2·11/1과 같은 실패다 — *오더북에 들어간 것만 집행된다.*
    """
    res = _json_opt("data/app/exit_rules.json")
    today = today or dt.date.today()
    if not res:
        warn("정리 기준 판정 없음 — `exit_rules.py --save`를 돌릴 것(룰8 d282)")
        return
    try:
        age = (today - dt.date.fromisoformat(str(res.get("date"))[:10])).days
    except ValueError:
        age = 99
    if age > 3:
        warn(f"정리 기준 판정 {age}일 지남 — `exit_rules.py --save` 재실행(룰8 d282)")
    tasks = _json_opt("data/app/tasks.json") or {}
    open_sells = set()
    for o in tasks.get("orders") or []:
        if not isinstance(o, dict):
            continue
        # ⚠️ '미체결이면 재주문'의 '체결'을 닫힌 오더로 읽으면 안 된다(11/19 첫 실행 거짓 경보 3건)
        if _EXIT_ORDER_CLOSED.search(str(o.get("status", ""))):
            continue
        if re.search(r"매도|트림|정리", str(o.get("action", ""))):
            open_sells.add(str(o.get("ticker")))
    for r in res.get("rows") or []:
        if r.get("verdict") == "정리" and str(r.get("ticker")) not in open_sells:
            warn(f"정리 기준 {r.get('count')}/3 충족 — 매도 오더 없음 [{r.get('ticker')} {r.get('name')}] "
                 f"→ tasks.json orders에 매도(사유 논지무효)를 올리거나 판정을 반박할 것(룰8)")


_ORDER_CARD_FROM = dt.date(2026, 11, 2)
# ★[2026-11-22 감사 C2] 머리 판정으로 통일 — 舊는 '체결·미접수'를 문장 중간에서도 읽어 살아 있는 오더
#   (o-anet-p3-0917 '10/21 밤 미접수 → 2회차 미집행 · 오더 유지')를 카드 검사에서 뺐다.
_ORDER_DONE = re.compile(_CLOSED_HEAD[:-1] + r"|대체됨|미접수|건너뜀)")
_ORDER_BUY = re.compile(r"매수|적립")
_ORDER_SELL = re.compile(r"매도|트림|익절")
_EXIT_REASONS = {"룰2훼손", "논지무효", "목표초과_이익전망하향", "룰6", "세금", "집중도상한"}
_CARD_EXEMPT = {"VOO"}  # 지수 적립은 종목 논지가 없다


def check_order_cards():
    """매수는 논지 카드, 매도는 정해진 사유 없이는 오더가 못 들어온다 [11/2 정훈 승인].

    8/2·11/1이 같은 구멍이다 — 조건이 산문에만 있으면 지나가도 아무도 안 본다.
    11/2 이후 오더 = FAIL · 그 전에 등록돼 아직 살아 있는 오더 = WARN.
    """
    tasks = _json_opt("data/app/tasks.json") or {}
    for o in tasks.get("orders") or []:
        if not isinstance(o, dict) or _ORDER_DONE.search(str(o.get("status", ""))):
            continue
        act = str(o.get("action", ""))
        try:
            new = dt.date.fromisoformat(str(o.get("date"))[:10]) >= _ORDER_CARD_FROM
        except ValueError:
            new = True
        say = fail if new else warn
        # ★[2026-11-25 감사 C2 후속] 방향 = action에서 **먼저 나오는** 동사. 舊는 '매수' 분기가 카드 면제(VOO 등)로
        #   빠지면 elif로 내려가 '매수(VOO … · 국내 매도 대금 …)'의 '매도'를 매도 오더로 읽었다(o-kr-proceeds-voo 거짓 FAIL —
        #   닫힘 머리 판정을 고치자 드러났다).
        mb, ms = _ORDER_BUY.search(act), _ORDER_SELL.search(act)
        is_buy = bool(mb) and (not ms or mb.start() <= ms.start())
        if is_buy:
            if o.get("ticker") not in _CARD_EXEMPT:
                miss = [k for k in ("thesis", "target", "invalidation", "expires") if not o.get(k)]
                if miss:
                    say(f"논지 카드 누락 [{o.get('id')}] 매수 — {'·'.join(miss)}")
        elif ms and o.get("exit_reason") not in _EXIT_REASONS:
            say(f"매도 사유 누락 [{o.get('id')}] — exit_reason은 {'·'.join(sorted(_EXIT_REASONS))} 중 하나")


def check_forecast_mech():
    """단기 범위는 ATR 기계값만 — 사람 판단의 방향이 다시 들어오면 잡는다 [11/2 정훈 승인].

    첫 채점(forecast_score) 주간 방향 25.0% vs 항상 상승 39.6%. 고칠 땐 forecast_band.py --write.
    """
    st = _json_opt("data/app/stocks.json") or {}
    for t, v in (st.get("stocks") or {}).items():
        for hz, f in ((v or {}).get("forecast") or {}).items():
            if isinstance(f, dict) and (f.get("dir") != "→" or "ATR" not in str(f.get("note"))):
                fail(f"사람 판단 단기 전망 [{t}.{hz}] dir={f.get('dir')} — forecast_band.py --write")
    tk = _json_opt("data/app/tasks.json") or {}
    for f in tk.get("index_forecast") or []:
        if f.get("confidence") != "기계" or f.get("dir", "→") != "→":
            fail(f"사람 판단 지수 범위 [{f.get('id')}] — forecast_band.py --write")


def check_forecast_ledger(today=None):
    """예측 원장 — 만기 지난 미해소 · 원장 방치 · 시장 미분류를 잡는다 [11/2 정훈 승인]."""
    p = os.path.join(ROOT, "data", "research", "forecast_ledger.jsonl")
    today = today or dt.date.today()
    if not os.path.exists(p):
        warn("예측 원장 없음 — data/research/forecast_ledger.jsonl")
        return
    with open(p, encoding="utf-8") as f:
        rows = [json.loads(x) for x in f if x.strip()]
    last = None
    for r in rows:
        d0 = dt.date.fromisoformat(str(r.get("date"))[:10])
        last = max(last, d0) if last else d0
        if not str(r.get("category", "")).startswith(("국장", "미장", "매크로")):
            warn(f"예측 시장 미분류 [{r.get('id')}] — category는 국장·미장·매크로로 시작")
        if r.get("outcome") is None and (today - dt.date.fromisoformat(str(r.get("by"))[:10])).days > 3:
            warn(f"예측 만기 지나 미해소 [{r.get('id')}] — forecast_ledger.py --auto 또는 --resolve")
    if not last or (today - last).days > 14:
        warn("예측 원장 14일 방치 — 판단을 확률로 남기지 않고 있다")


_PROSE_STALE_DAYS = 14
# 폐기된 룰·개념을 **현행 조건처럼** 적은 산문. check_repealed_rules는 docs만 보고 7,500 숫자를
# 요구해서 stocks.json의 "②안전핀 해제" 같은 조건문은 두 겹으로 빠져나갔다.
_PROSE_REPEALED = re.compile(r"안전핀\s*(해제|발동|하회)|봉인\s*현금|숨구멍|사다리\s*해금분")
# 허용 표식은 좁게 — _REPEAL_MARK의 '금지'는 "추격금지"에 걸려 舊 AMD 문구를 통과시킨다(9/22 실측).
_PROSE_REPEAL_OK = re.compile(r"舊|폐기|삭제|오독|대체됨")


def check_watch_prose(today=None):
    """종목 산문(코멘트·목표·매수존)이 낡았거나 폐기 룰을 현행처럼 적고 있으면 잡는다 [9/22 신설].

    ★[9/22 실측] 워치 15종 중 **11종의 코멘트·목표·매수존이 8/19~21 그대로 한 달 방치**됐다.
    보고서는 매일 v97 표에 새 숫자를 썼지만 stocks.json으로 되쓰지 않았고, 가격·as_of는
    자동 갱신돼 **겉보기엔 신선했다**(as_of 9/20). 그 사이 앱에는 ①폐기된 룰(안전핀 해제·봉인현금)이
    매수 조건으로 ②한화오션에 다른 종목 가격(122.4만)이 ③PLTR에 +42~53%(실제 +7.5%)가 떠 있었다.
    ⇒ 날짜 기준은 as_of가 아니라 **산문 날짜 = max(prose_as_of, issues[].date)**.
    """
    import datetime as _dt
    today = today or _dt.date.today()
    if isinstance(today, str):
        today = _dt.date.fromisoformat(today)
    d = _json_opt("data/app/stocks.json") or {}
    stale, repealed = [], []
    for sec in ("stocks", "watchlist"):
        for tk, v in (d.get(sec) or {}).items():
            if not isinstance(v, dict):
                continue
            name = v.get("label") or tk
            dates = [str(v.get("prose_as_of") or "")[:10]]
            dates += [str(i.get("date") or "")[:10] for i in (v.get("issues") or []) if isinstance(i, dict)]
            dates = [x for x in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)]
            age = (today - _dt.date.fromisoformat(max(dates))).days if dates else 999
            if age > _PROSE_STALE_DAYS:
                stale.append(f"{name}({age}일)" if age < 999 else f"{name}(날짜 없음)")
            for f in ("comment", "buy_zone", "trim", "target"):
                t = str(v.get(f) or "")
                m = _PROSE_REPEALED.search(t)
                if m and not _PROSE_REPEAL_OK.search(t):
                    repealed.append(f"{name}.{f} '{m.group(0)}'")
    if stale:
        warn(f"종목 산문 {len(stale)}건이 {_PROSE_STALE_DAYS}일 넘게 안 바뀌었다(코멘트·목표·매수존) — "
             + ", ".join(stale[:8]) + (" …" if len(stale) > 8 else "")
             + " → 보고서 표의 새 숫자를 stocks.json에 되쓰고 prose_as_of 갱신")
    if repealed:
        warn(f"stocks.json 산문이 폐기된 룰을 현행 조건처럼 적고 있다 {len(repealed)}건 — "
             + " / ".join(repealed[:5]) + " → 현행 룰(d205 국내·미국 트랙) 기준으로 다시 쓸 것")


_DEAD_ALERT = re.compile(r"^\s*(⚪|✅)|\[(무효|폐기)\]|체결\s*완료|체결완료")


def check_dead_alerts():
    """활성 알림 목록에 무효·폐기·체결완료 항목이 남아 있으면 잡는다 [9/29 신설].

    ★[9/29 실측] alerts 32건 중 13건이 무효·체결완료·종결 이벤트였고, 그중 2건(🚩7,500 below 중복·
    舊 8,000 트랜치)은 **매일 🔴발동으로 떠** 트리거 목록을 오염시키고 있었다. 전부 사람이 치워야만
    사라지는 구조였다 — 표식(⚪·[무효]·[폐기]·✅·cond=done)을 붙이는 순간 archive로 옮기게 만든다.
    """
    pf = _json_opt(".claude/skills/portfolio-desk/portfolio.json") or {}
    dead = []
    for a in pf.get("alerts") or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "")
        if a.get("cond") == "done" or _DEAD_ALERT.search(aid):
            dead.append(aid[:40])
    if dead:
        warn(f"활성 알림에 무효·폐기·체결완료 항목 {len(dead)}건이 남아 있다 — "
             + " / ".join(dead[:4]) + (" …" if len(dead) > 4 else "")
             + " → portfolio.json alerts_archive로 이관(사유·날짜 기록). 남겨두면 오탐 발동·목록 오염")


# ★[2026-11-22 감사 C2·A6] 보유 0주 종목의 살아 있는 매도 오더·알림 ──────────────────────────
_ORPHAN_SELL = re.compile(r"매도|트림|익절|청산|처분|정리|\bsell\b|\btrim\b", re.I)
_ORPHAN_NOT_STOCK = re.compile(r"^(?:\^|KRW$|USD$|MULTI$|CASH$)|/")
# 이력 서술(이미 끝난 일)을 오더로 읽지 않는다 — '①현대차 = 11/20 매도 완료 · 대상 재결정 대기'
_ORPHAN_DONE_NEAR = re.compile(r"완료|체결|종결|보유\s*0\s*주|재결정|정리됨|매도됨|청산됨|이미|舊|폐기|전량\s*정리")


def _tk_norm(t) -> str:
    """티커 정규화 — 대문자 · 국내 6자리는 접미사(.KS/.KQ)를 떼고 코드로 비교한다."""
    t = str(t or "").strip().upper()
    m = re.match(r"^(\d{6})(?:\.K[SQ])?$", t)
    return m.group(1) if m else t


def _held_and_labels():
    """(보유 정규화 집합, {이름·티커 → 정규화 티커}, 체결 원장 정규화 티커 집합) — portfolio.json 보유(shares>0)·
    워치·퇴역 워치 + 체결 원장 label. MU 0.02주 같은 잔여도 보유다(shares > 0)."""
    pf = _json_opt(".claude/skills/portfolio-desk/portfolio.json") or {}
    held, names, ledger = set(), {}, set()
    for reg in ("kr", "us"):
        for h in ((pf.get("holdings") or {}).get(reg) or []):
            try:
                sh = float(h.get("shares") or 0)
            except (TypeError, ValueError):
                sh = 0.0
            if h.get("ticker") and sh > 1e-9:
                held.add(_tk_norm(h["ticker"]))
    rows = []
    for sec in ("watchlist", "watch_retired"):
        rows += [x for x in (pf.get(sec) or []) if isinstance(x, dict)]
    for reg in ("kr", "us"):
        rows += [x for x in ((pf.get("holdings") or {}).get(reg) or []) if isinstance(x, dict)]
    try:
        with open(os.path.join(ROOT, "data", "app", "trades.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("ticker"):
                    rows.append(r)
                    ledger.add(_tk_norm(r["ticker"]))
    except OSError:
        pass
    for r in rows:
        tk, lb = r.get("ticker"), str(r.get("label") or "").strip()
        if not tk:
            continue
        n = _tk_norm(tk)
        names.setdefault(n, n)
        if lb:
            names.setdefault(lb.upper(), n)
            if re.search(r"[가-힣]", lb) and len(lb) > 4:
                names.setdefault(lb[:4].upper(), n)        # 두산로보틱스 → 두산로보
    return held, names, ledger


def check_orphan_orders():
    """★[2026-11-22 감사 C2·A6] 보유 0주 종목의 **살아 있는 매도·트림 오더**(FAIL)와 **알림 문구의 매도 대상**(WARN).

    C2 실사고: 11/20 두산로보 1주를 47,400원에 다 팔았는데 o-drb-trim-78k(register_policy always)가 '계획'으로
    되살아나 09:05 브리핑 재등록 목록에 올랐다. check_order_feasibility는 held를 만들고도 이 경우를 안 봤다.
    A6: 코스피 7,747 트림 알림의 1순위가 이미 판 현대차였다(대상 재결정은 정훈 — 이 검사는 표지만 한다).
    닫힘 = 상태 머리 판정(_ORDER_CLOSED — '미체결이면 재주문'의 '체결'을 닫힘으로 읽은 11/19 위양성 선례).
    MU 0.02주 같은 잔여 보유는 보유다. 지수(^KS11)·통화·MULTI는 대상 밖."""
    held, names, ledger = _held_and_labels()
    if not held:
        return
    tasks = _json_opt("data/app/tasks.json") or {}
    bad = []
    for o in tasks.get("orders") or []:
        if not isinstance(o, dict):
            continue
        tk = str(o.get("ticker") or "").strip()
        if not tk or _ORPHAN_NOT_STOCK.search(tk.upper()):
            continue
        if _ORDER_CLOSED.search(str(o.get("status", ""))):
            continue
        if not _ORPHAN_SELL.search(str(o.get("action", ""))):
            continue
        n = names.get(tk.upper(), _tk_norm(tk))
        if n not in held:
            bad.append(f"{o.get('id')}({tk})")
    if bad:
        fail(f"보유 0주 종목에 살아 있는 매도·트림 오더 {len(bad)}건 — {', '.join(bad[:5])} "
             f"→ 체결 원장대로 '✅ 체결'/'⚪ 종결' 처리(브리핑 재등록 목록에 오른다 · C2)")
    pf = _json_opt(".claude/skills/portfolio-desk/portfolio.json") or {}
    # 판 종목 = 체결 원장에 있고 지금 0주(한 번도 안 산 워치 이름은 대상 밖 — '익절 후보' 같은 문구 위양성 방지)
    sold = {k: v for k, v in names.items() if v in ledger and v not in held and len(k) >= 2}
    hits = []
    for a in pf.get("alerts") or []:
        if not isinstance(a, dict) or a.get("cond") == "done":
            continue
        txt = str(a.get("action") or "")
        for key, n in sold.items():
            pat = (re.escape(key) if re.search(r"[가-힣]", key)
                   else r"(?<![A-Z0-9])" + re.escape(key) + r"(?![A-Z0-9])")
            occ = [(txt[max(0, m.start() - 40):m.start()], txt[m.end():m.end() + 30])
                   for m in re.finditer(pat, txt.upper() if not re.search(r"[가-힣]", key) else txt)]
            # ★[2026-11-25 감사 A6 후속] 같은 알림 어딘가에 '①현대차 = 11/20 매도 완료 · 대상 재결정 대기' 사실 표기가
            #   있으면 그 알림은 표기 완료다 — 舊는 첫 등장('①현대차 1주 → …')만 봐서 표기를 덧붙인 뒤에도 계속 경보했다.
            #   (대상·순서를 바꾸는 건 정훈 몫 · 도구가 요구하는 건 사실 표기까지다.)
            if any(_ORPHAN_DONE_NEAR.search(af) for _, af in occ):
                continue
            for before, after in occ:
                if not _ORPHAN_SELL.search(before + " " + after[:20]):
                    continue
                if "舊" in before[-12:]:
                    continue
                hits.append(f"[{str(a.get('id'))[:30]}] {key}")
                break
    if hits:
        uniq = list(dict.fromkeys(hits))
        warn(f"알림 문구가 보유 0주 종목을 매도 대상으로 적고 있다 {len(uniq)}건 — {' / '.join(uniq[:4])} "
             f"(대상·순서 재결정은 정훈 · 그 전엔 '①X = 매도 완료 · 대상 재결정 대기' 사실 표기 — A6)")


def check_zone_alerts():
    """★[2026-11-22 감사 A9] 미국 트랙 존 종목(US_ZONE_TICKERS)마다 비접근 below 알림은 **정확히 1건**.

    11/22 실측 LLY·BRK-B가 '🎯 … (d278)'와 '… (d276)' 두 건씩 같은 레벨로 등록돼 있었다 — 같은 실행에서
    같은 줄이 두 번 나가고, 한쪽 레벨만 고치면 존 판정(min)과 알림 문구가 갈린다. 0건 = 존 미배선.
    '👀 … 접근' 알림은 예약 점검용이라 세지 않는다(tranche_rules.APPROACH_MARK)."""
    try:
        import tranche_rules as _T
        zone = tuple(getattr(_T, "US_ZONE_TICKERS"))
        mark = getattr(_T, "APPROACH_MARK", "접근")
    except Exception:                            # noqa: BLE001
        zone, mark = ("GEV", "ANET", "CDNS", "LLY", "BRK-B"), "접근"
    pf = _json_opt(".claude/skills/portfolio-desk/portfolio.json")
    if not pf:
        return
    cnt = {t: [] for t in zone}
    for a in pf.get("alerts") or []:
        if not isinstance(a, dict) or a.get("cond") != "below":
            continue
        t = str(a.get("ticker") or "").upper()
        aid = str(a.get("id") or "")
        if t in cnt and "👀" not in aid and mark not in aid:
            cnt[t].append(a.get("level"))
    for t, lv in cnt.items():
        if not lv:
            warn(f"존 종목 {t}에 매수존 알림(below)이 없다 — 존 미배선(tranche_rules._us_zone_levels가 존을 못 읽는다 · A9)")
        elif len(lv) > 1:
            warn(f"존 종목 {t} 매수존 알림 {len(lv)}건 중복(레벨 {lv}) — 한 건만 남기고 alerts_archive로(같은 줄이 두 번 나가고 "
                 f"한쪽만 고치면 존 판정과 문구가 갈린다 · A9)")


_GURU_VERB = [(r"청산|매도", "EXIT"), (r"트림|축소|감축", "TRIM"), (r"재진입|신규", "NEW"),
              (r"증액|증량|확대|순증|매수|편입", "ADD"), (r"홀드|불변", "HOLD")]
_GURU_OK = {"NEW": {"NEW", "ADD"}, "ADD": {"ADD"}, "TRIM": {"TRIM"}, "EXIT": {"EXIT"}, "HOLD": {"HOLD"}}


def check_guru_consistency():
    """대가 보유교차 서술(our_takeaway)의 첫 판정이 13F 팩트(action)와 맞는가 [9/21 신설].

    ★[9/21 실사고] 애크먼 행 3건이 틀려 있었다 — MSFT(ADD +9.8%)에 '신규 대규모', META(ADD +20.1%)에
    '트림', GOOGL에 '드러켄밀러·테퍼와 함께 매도 측'(Q2엔 둘 다 매수). 9/17 도구 수정으로 13F를
    재수집하면서 **숫자는 새로 들어왔는데 사람이 쓴 문장은 Q1 것이 그대로 남았다.**
    검사 = 서술의 머리(태그 뒤 첫 '—' 전, 또는 '실제는 …' 구절)에서 동사/부호를 뽑아
    action과 호환되지 않으면 WARN. ⚠️ 다른 대가에 대한 서술(GOOGL 건)까지는 못 본다 — 머리 판정만.
    """
    g = _json_opt("data/app/guru_flows.json") or {}
    bad = []
    for slug, v in (g.get("gurus") or {}).items():
        for o in v.get("overlap_with_holdings") or []:
            t, a = str(o.get("our_takeaway") or ""), o.get("action")
            if not t or a not in _GURU_OK:
                continue
            m = re.search(r"실제는\s*([^,;()—]{1,40})", t)
            if m:
                seg = m.group(1)
            else:
                seg = re.sub(r"^\s*(\[[^\]]*\]\s*)+", "", t)
                seg = re.sub(r"^정정\s*[—-]\s*", "", seg)
                seg = re.split(r"\s[—-]\s|—", seg, 1)[0][:120]
            claims = {k for pat, k in _GURU_VERB if re.search(pat, seg)}
            if not claims:
                s = re.search(r"([+-])\s?\d", seg)
                claims = ({"ADD"} if s.group(1) == "+" else {"TRIM"}) if s else set()
            if claims and not (claims & _GURU_OK[a]):
                bad.append(f"{slug} {o.get('ticker')}: 13F={a}인데 서술은 '{seg[:24]}'")
    if bad:
        warn(f"대가 서술이 13F 팩트와 어긋난다 {len(bad)}건 — " + " / ".join(bad[:4])
             + " (재수집 후 문장이 이전 분기 것으로 남았을 수 있다)")


# ★[2026-11-22 감사 A8] 룰6 상한·명단의 폴백 — tranche_rules import가 실패할 때만 쓴다(정본은 tranche_rules).
_SEMI_FALLBACK = ("005930.KS", "000660.KS", "NVDA", "AVGO", "MU", "AMD", "TSM", "AMAT", "ASML", "LRCX",
                  "KLAC", "INTC", "QCOM", "ARM", "MRVL", "TXN", "ADI", "NXPI", "ON", "MCHP")


def _rule_caps():
    """(반도체 명단, 반도체 상한 %, 국내 상한 %, 재량 칸 명단, 재량 칸 상한 %, 오류문|None) — tranche_rules 정본.

    ★[2026-11-22 감사 A8] 舊 check_allocation_band는 같은 튜플·22·35를 리터럴로 들고 있었다."""
    try:
        import tranche_rules as _T
        return (tuple(_T.SEMI_TICKERS), float(_T.SEMI_CAP) * 100, float(_T.RULE6_KR_HI),
                tuple(getattr(_T, "US_DISC_TICKERS", ("ORCL", "SPCX"))),
                float(getattr(_T, "US_DISC_CAP", 0.05)) * 100, None)
    except Exception as e:                       # noqa: BLE001 — validate는 죽지 않는다
        return _SEMI_FALLBACK, 35.0, 22.0, ("ORCL", "SPCX"), 5.0, f"{type(e).__name__}: {str(e)[:80]}"


def _check_disc_bucket(weights, disc, cap_pct):
    """★[2026-11-22 감사 B4] 룰6 ⓸ⓔ(d284) 소액·재량 칸(ORCL·SPCX) 합계 > 5% → WARN.

    CLAUDE.md가 '⚠️ ⓔ 5% 칸은 기계 검사가 없다(사람이 본다)'고 적어 둔 공백이었다 — 11/22 실측 ORCL 3.1+SPCX 2.3 = 5.4%.
    비중 = tranche_rules.us_weights(False)(캐시 종가 · 시세 조회 없음). 주입 테스트는 weights를 직접 넘긴다.
    validate가 다른 ROOT(임시 픽스처)에서 돌면 tranche_rules는 진짜 portfolio.json을 읽으므로 그때는 건너뛴다.
    ⚠️ WARN이다 — 초과의 효과는 '추가 없음'뿐이다(팔지 않는다 · d284)."""
    if weights is None:
        try:
            import tranche_rules as _T
            if os.path.normcase(os.path.abspath(getattr(_T, "ROOT", ""))) != os.path.normcase(os.path.abspath(ROOT)):
                return
            weights = _T.us_weights(False)
        except Exception:                        # noqa: BLE001
            return
    pct = (weights or {}).get("pct") or {}
    if not pct or (weights or {}).get("hold"):
        return
    got = {t: float(pct.get(t) or 0.0) for t in disc if pct.get(t)}
    tot = sum(got.values())
    if tot > cap_pct:
        warn(f"재량 칸 상한 초과 — {'+'.join(f'{t} {v:.1f}%' for t, v in got.items())} = {tot:.1f}% > {cap_pct:.0f}% "
             f"(d284 ⓔ) · 추가 없음·팔지 않음(룰6 ⓸ⓔ) · 정훈 계획 밖 매수도 이 칸 안에서")


def check_allocation_band(weights=None):
    """[8/30 신설 · 정훈 승인] 리스크룰 6 — 지역 배분 상한(국내주 22%) 초과 감지.
    ★[2026-11-22 감사 B4] + 재량 칸(ORCL·SPCX) 5% 상한 WARN · weights = us_weights 형식(주입 테스트용).
    ★[11/20 d284 안 C 정훈 승인 "안 C로 확정"] **하한(舊 18%) 폐지** — 국내가 22% 아래면 몇 %든 경고하지 않는다
       (원화는 달러로 · 국내 매도 대금 → VOO · 정본 = docs/research/core_satellite_2026-11-19.md §7).

    왜 있나: 이 룰이 생기기 전까지 국내 28.7%·달러 73.1%는 **누가 정한 값이 아니라
    우연히 그렇게 된 값**이었다. 그런데 데스크 기간 손실의 실체가 거기였다 —
    국내 23.6%×코스피 -20.56% = **-4.85%p** vs 미국 58.6%×S&P +1.63% = +0.96%p.
    위험 기준으로 보면 더 크다: 국내 5종목이 **비중 28.7%인데 포트 위험의 60.2%**를 만든다.

    ⚠️ **WARN이지 FAIL이 아니다.** 밴드 이탈은 '지금 팔라'는 뜻이 아니다 — 룰 6 ⓷가
       **저점 매도를 금지**하고 조정을 *신규 자금·반등(코스피 고점대비 -15% 이내) 시*로 묶었다.
       그래서 이 검사는 **이탈 사실과 조정 경로를 상기시키는 역할**만 한다.
    ⚠️ 비중은 **주식 기준**(현금 제외)이다 — 현금 비중이 흔들려도 배분 판정이 안 흔들리게.
    """
    # ★[2026-11-22 감사 A8] 상한·명단을 tranche_rules에서 import — 舊 = 같은 튜플·22·35를 리터럴로 복사해
    #   두었다(주석만 '= tranche_rules.SEMI_TICKERS'). 한쪽만 고치면 집행 판정(_zone_ok)과 이 WARN이 다른 숫자를 낸다.
    #   import가 실패해도 validate는 죽지 않는다(폴백 리터럴 + WARN).
    semis, semi_cap, hi, disc, disc_cap, _src_err = _rule_caps()
    if _src_err:
        warn(f"룰6 상한 상수를 tranche_rules에서 못 읽어 폴백 값으로 판정 — {_src_err} (A8 · 두 파일 drift 위험)")
    _check_disc_bucket(weights, disc, disc_cap)
    js = os.path.join(ROOT, "app", "data.js")
    try:
        raw = open(js, encoding="utf-8").read()
        d = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
    except Exception:
        return
    hs = [h for h in (d.get("holdings") or []) if h.get("value_krw")]
    if not hs:
        return
    tot = sum(h["value_krw"] for h in hs)
    if tot <= 0:
        return
    kr = sum(h["value_krw"] for h in hs
             if (h.get("region") == "kr" or str(h.get("ticker", "")).endswith((".KS", ".KQ"))))
    pct = kr / tot * 100
    # 하한 없음(11/20 d284 안 C) — 국내 비중을 채우려고 사지 않는다
    # ★[11/21 d285 정훈 승인] 반도체 섹터 상한 35%(주식 기준) — WARN · 팔라는 뜻 아님(d210·룰6 ⓑ)
    sp = sum(h["value_krw"] for h in hs if str(h.get("ticker", "")) in semis) / tot * 100
    if sp > semi_cap:
        warn(f"반도체 섹터 상한 초과 — {sp:.1f}% > {semi_cap:.0f}% (d285). 반도체 추가 매수 없음 · "
             f"초과분은 **새 돈으로 희석**(국내 매도 대금·룰9 → VOO) · 가격 트림은 12M 밴드 하단 이상에서만(d210). "
             f"**밴드 하단 아래에서 팔지 말 것.**")
    # ★[11/28 R3 신설] 단일종목 상한 18%(d284 ⓓ · VOO 뺀 전 종목) — 집행 시점에만 보던 축을 상시로.
    #   왜: 11/28 실측에서 **NVDA가 한 주 +19.9%로 17.9% → 19.2%**가 돼 상한을 넘었는데 아무도 안 알렸다.
    #   `tranche_rules.us_standing`의 US_NAME_CAP은 **살 때만** 본다 — 가격이 올려서 넘는 경로엔 눈이 없었다.
    #   (GOOGL 25.5%는 d284 승인 때부터 초과였고 11/21 scorecard §7-3이 "상시 WARN이 없다"를 제안으로 적었다.)
    #   ⚠️ WARN이지 FAIL이 아니다 — 룰은 "넘으면 **추가만** 안 한다, 팔지 않는다"다.
    over = sorted(((h.get("label") or h.get("ticker"), h["value_krw"] / tot * 100) for h in hs
                   if str(h.get("ticker", "")) not in ("VOO",) and h["value_krw"] / tot * 100 > 18.0),
                  key=lambda x: -x[1])
    if over:
        warn("단일종목 상한 초과 — " + " · ".join(f"{n} {v:.1f}%" for n, v in over)
             + " > 18% (d284 ⓓ · VOO 제외). **추가 매수만 없음 · 팔지 않는다** — "
               "희석은 새 돈으로(룰9·국내 매도 대금 → VOO), 가격 트림은 12M 밴드 하단 이상에서만(d210).")
    if pct > hi:
        warn(f"배분 상한 초과 — 국내주 {pct:.1f}% > 상한 {hi:.0f}% (룰6). "
             f"조정은 **신규 자금·반등 시만**: ⓐ룰9 다음 입금은 전액 달러(d284 안 C) "
             f"ⓑ국내 트림은 코스피 고점대비 -15% 이내 회복 시 착수. **지금 팔지 말 것.**")


def check_star_prob_monotonic():
    """[8/29 신설] 별점→내재확률 매핑(STAR_PROB)의 **단조성** 가드.

    별점은 순서 척도(⭐1<…<⭐5 = 확신 증가)다. 그 위에 얹는 확률 매핑이 비단조면
    Brier(proper scoring rule) 계산 자체가 의미를 잃는다 — 낮은 등급이 높은 등급보다
    강한 확신을 표현하게 되기 때문.

    실사고: 8/22 재보정이 *"⭐2 실측 상승 62% = 과소확신"*을 근거로 ⭐2를 0.32→**0.50**
    으로 올려 **⭐2(0.50) > ⭐3(0.45)** 이 됐다. 8/29 star_validate ③횡단면에서 그 62%의
    정체가 **NAVER 단일 종목(+22.2%·n33)의 낙폭과대 반등**임이 드러났다 = 재보정 근거가
    오염 표본이었다. 그리고 그 비단조 매핑 위에서 나온 Brier 0.249를 PM이
    "별점은 동전던지기"로 인용했다(8/29). 산문 교훈으로는 이걸 못 막는다 → 기계가 본다.

    ⚠️ 이 가드는 **단조성만** 본다. 값의 옳음(캘리브레이션)은 표본 문제라 여기서 못 판정한다.
    """
    # ROOT 아래 **소스 텍스트**에서 읽는다 — import로 가져오면 실제 모듈이 캐시돼
    # 임시 ROOT 주입 테스트가 무력해진다(8/24 split_guard 오프라인 무력화와 같은 형태).
    src = os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "scripts", "score_calls.py")
    try:
        with open(src, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^STAR_PROB\s*=\s*(\{[^}]*\})", text, re.M)
        if not m:
            warn("STAR_PROB 리터럴을 score_calls.py에서 찾지 못함 — 단조성 가드가 무력화됐다")
            return
        STAR_PROB = ast.literal_eval(m.group(1))
    except FileNotFoundError:
        return
    except Exception as e:
        warn(f"STAR_PROB 파싱 실패({type(e).__name__}) — 단조성 가드가 무력화됐다")
        return
    order = sorted(STAR_PROB)                      # ⭐1 → ⭐5
    probs = [STAR_PROB[k] for k in order]
    bad = [(order[i], probs[i], order[i + 1], probs[i + 1])
           for i in range(len(probs) - 1) if probs[i] >= probs[i + 1]]
    if bad:
        detail = " · ".join(f"⭐{a}({pa:.2f}) ≥ ⭐{b}({pb:.2f})" for a, pa, b, pb in bad)
        fail(f"STAR_PROB 비단조 — {detail}. 별점은 순서 척도라 확신확률이 등급과 함께 "
             f"올라가야 한다. 비단조 매핑 위의 Brier는 무의미(8/22 오염표본 재보정 사고). "
             f"score_calls.py STAR_PROB 수정 필요.")


def check_git_depth():
    """[8/6 신설] 얕은 클론 감지 — git 히스토리를 소급 재구성하는 도구의 안전장치.

    원격/웹 세션은 레포를 얕게 클론한다(실측 8/6: 50커밋·최古 8/3 = 3일치).
    그런데 `score_calls.py --backfill`(R3 주말루틴)은 git 히스토리에서 콜 원장을
    복원하므로, 얕은 상태로 돌리면 원장이 그 며칠치로 잘린다
    (실측: 135콜 중 75콜 = 7/28~8/1 소실 예정이었다).
    self-review §1의 '2~3주 전 커밋 복원'도 같은 이유로 불가능해진다.
    ⇒ 얕으면 경고하고 `git fetch --unshallow origin`을 안내한다.
    """
    try:
        out = subprocess.run(["git", "-C", ROOT, "rev-parse", "--is-shallow-repository"],
                             capture_output=True, text=True, timeout=20)
    except Exception:
        return
    if out.stdout.strip() != "true":
        return
    warn("git 얕은 클론(shallow) — 히스토리 소급 도구가 잘린 범위만 본다. "
         "`git fetch --unshallow origin` 후 작업할 것 "
         "(score_calls --backfill·self-review §1 콜 스냅샷 복원이 영향)")


def check_trade_ledger():
    """[8/23 신설] 체결 원장 ↔ portfolio.json 대사 게이트.

    master.md §2가 **같은 결함을 두 번** 기록했다 — 8/6 GOOGL 매수가 1주일, 8/19 ANET 전량매도·VOO
    적립체결이 8일간 산문 표에 반영 안 됨. 그때 결론이 *"산문 표는 기계가 안 보므로 validate_report도
    못 잡는다 ⇒ 다짐이 아니라 절차로 막는다"*였는데, **절차(한 커밋에 세 곳 동시수정)는 사람이 지키는
    것**이라 같은 다짐을 적어둔 뒤에 재발했다.

    이제 원장(trades.jsonl)이 정본이고 수량·평단은 재생된 파생물이다 → 기입을 빠뜨리면 **수량이 안 맞는다.**
    그 불일치를 여기서 FAIL로 잡는다(허용오차: 수량 1e-6주·평단 0.5%).

    ⚠️ FAIL이 떴을 때 고칠 곳은 **둘 중 하나**다 — 원장에 체결을 안 넣었거나(대부분), 장부가 틀렸거나.
       `python3 trades.py --reconcile`로 어느 종목인지 보고, 체결이면 `trades.py --add`로 먼저 원장에 넣는다.
    """
    import subprocess
    script = os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "scripts", "trades.py")
    if not os.path.exists(script) or not os.path.exists(os.path.join(ROOT, "data", "app", "trades.jsonl")):
        return  # 원장 미도입 상태면 조용히 통과(하위호환)
    try:
        r = subprocess.run([sys.executable, script, "--json"], capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout) if r.stdout.strip() else {}
    except Exception as e:  # noqa: BLE001
        WARNS.append(f"체결 원장 대사를 실행하지 못했다 ({e}) — trades.py --reconcile 수동 확인")
        return
    bad = [x for x in (data.get("reconcile") or []) if x.get("status") == "diff"]
    if bad:
        for x in bad:
            FAILS.append(f"체결 원장 불일치 — {x['label']}: {x['detail']} "
                         f"(원장 기입 누락이거나 portfolio.json이 틀렸다. trades.py --reconcile 참조)")
    else:
        n = (data.get("summary") or {}).get("fills")
        print(f"  ✅ 체결 원장 대사 일치 (체결 {n}건 재생 = portfolio.json)")


def check_desk_output_items(rel=None):
    """리스크 데스크 **Return format의 항목이 실제 보고서에 나타났는지** 검사 [8/25 신설].

    ★[8/25 실사고] 8/24 23:30에 `risk-desk.md` Task5·Return format에 **손익비**를 배선했는데,
    17시간 뒤 돌아간 R2(v84)의 리스크 섹션에 **손익비가 없었다**. 같은 Task5의 `--reconcile`
    (원장 대사)은 보고했으니 데스크는 스폰됐고 Task를 봤는데 **뒤에 추가된 부분만 빠뜨린** 것이다.
    ⇒ `wiring_audit`은 "지시층에 텍스트가 있다"까지만 본다. **배선 → 실행 → 산출**의
      마지막 단계를 보는 장치가 없었다. 이 검사가 그 자리다.

    판정: `risk-desk.md`의 Return format 블록에서 `- 이모지 라벨:` 항목을 **자동 추출**해
    최신 보고서 본문과 대조한다(항목을 추가하면 검사 대상도 자동으로 늘어난다).
    **WARN** — 데스크가 스폰되지 않는 날(quick-check·경량 세션)이 정상적으로 있기 때문이다.
    """
    import re as _re
    rd = os.path.join(ROOT, ".claude", "agents", "risk-desk.md")
    if rel is None or not os.path.exists(rd):
        return
    rp = os.path.join(ROOT, rel)
    if not os.path.exists(rp):
        return
    try:
        spec = open(rd, encoding="utf-8").read()
        body = open(rp, encoding="utf-8").read()
    except OSError:
        return
    # Return format 블록만
    m = _re.search(r"## Return format.*?```(.*?)```", spec, _re.S)
    if not m:
        return
    # "- 🚦 트리거 상태: {...}" → ("🚦", "트리거 상태")
    items = _re.findall(r"^-\s*([^\w\s#-])\s*([^:{\n]{2,20}):", m.group(1), _re.M)
    if not items:
        return
    # 보고서에 리스크 섹션이 없으면(경량 세션) 건너뛴다
    if "리스크 데스크" not in body:
        return
    # 라벨 전체가 그대로 쓰이는 일은 드물다(데스크가 문장으로 푼다) → **핵심어 부분매칭**.
    #   "💱 통화 익스포저" 는 본문 소제목 "동조·실효분산·통화"로 나타난다(8/25 위양성 실측).
    #   이모지 · 라벨 전체 · 라벨의 각 토큰(2자 이상) 중 **하나라도** 있으면 산출된 것으로 본다.
    missing = []
    for ico, name in items:
        nm = name.strip()
        toks = [w for w in _re.split(r"[·\s/]+", nm) if len(w) >= 2]
        if ico in body or nm in body or any(w in body for w in toks):
            continue
        missing.append(f"{ico} {nm}")
    if missing:
        warn(f"리스크 데스크 산출 누락 {len(missing)}건 — {' · '.join(missing[:4])}"
             + (" 외" if len(missing) > 4 else "")
             + f" (risk-desk.md Return format에 있는데 {os.path.basename(rel)} 본문에 없다. "
               "8/25 실사고: 손익비를 배선하고 17시간 뒤 R2가 그 항목만 빠뜨렸다 — "
               "**배선했다고 산출되지 않는다**)")


RATE_GAUGE_SINCE = "2026-09-29"   # d217 승인(9/28) 다음 보고서부터
RATE_GAUGE_ITEMS = (
    ("실질금리(TIPS 10Y)", r"실질\s*금리|TIPS"),
    ("미 10Y", r"10Y|10년물"),
    ("FOMC 인상/인하 확률", r"FOMC[^\n]{0,40}확률|확률[^\n]{0,20}FOMC|FedWatch"),
)


def check_rate_gauge(rel=None):
    """금리 축 계기판 고정 항목이 보고서에 있는지 [9/29 신설 · d217].

    9/28 코스피 -2.70%의 1차 원인이 美 10Y 5.2%대였는데 우리 게이트(코스피 낙폭·외인·유가)와
    하드플로어(S&P 폭풍)는 금리를 안 본다. d217 = 매 보고서 매크로 표에 실질금리·10Y·FOMC
    확률을 **고정 항목**으로 둔다(측정 전용 — 룰·사이징 불변). 산문 약속은 지켜지지 않으므로
    (8/27 오류감사) 항목 누락을 WARN으로 올린다. WARN — 측정 축이라 커밋을 막지 않는다.
    """
    import re as _re
    if rel is None:
        return
    m = _re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(rel))
    if not m or m.group(1) < RATE_GAUGE_SINCE:
        return
    rp = os.path.join(ROOT, rel)
    if not os.path.exists(rp):
        return
    try:
        body = open(rp, encoding="utf-8").read()
    except OSError:
        return
    missing = [name for name, pat in RATE_GAUGE_ITEMS if not _re.search(pat, body)]
    if missing:
        warn(f"금리 계기판 항목 누락 {len(missing)}건 — {' · '.join(missing)} "
             f"({os.path.basename(rel)}). d217: 매크로 표 고정 항목(측정 전용) — "
             "`macro_data.py`의 DFII10·DGS10 + CME FedWatch")


TECH_COLUMN_SINCE = "2026-10-06"   # 정훈 승인(10/6 "기술 컬럼 넣어줘") 보고서부터


def check_tech_column(rel=None):
    """풀표에 기술 컬럼(MA50/MA200·스테이지)이 있는지 [10/6 신설 · 정훈 승인].

    chart_read.py는 7/21부터 있었고 데스크 Tasks·SKILL §0-7에 배선돼 있었는데, 보고서 풀표에
    자리가 없어서 **한 번도 본문에 실리지 않았다**(10/6 정훈 지적 "이동평균선 만들었잖아 사용 안 하더라").
    자리가 없는 산출물은 안 읽힌다 → 컬럼을 고정하고 누락을 WARN으로 올린다. 측정 전용(룰 불변).
    부록(_addendum 등)은 모보고서가 싣고 있으면 통과."""
    import re as _re
    if rel is None:
        return
    m = _re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(rel))
    if not m or m.group(1) < TECH_COLUMN_SINCE:
        return
    base = _re.sub(r"_(addendum|exec|night)[^.]*", "", os.path.basename(rel))
    bodies = ""
    for name in {os.path.basename(rel), base}:
        rp = os.path.join(ROOT, os.path.dirname(rel), name)
        if os.path.exists(rp):
            try:
                bodies += open(rp, encoding="utf-8").read()
            except OSError:
                pass
    if not _re.search(r"\|[^|\n]*기술[^|\n]*\|", bodies) or "MA50" not in bodies:
        warn(f"풀표 기술 컬럼 누락 ({os.path.basename(rel)}) — `chart_read.py --holdings`를 PM 단계에서 "
             "돌려 보유·워치 표에 '기술(MA50/MA200·스테이지)' 컬럼을 채울 것(측정 전용)")


def check_repealed_rules():
    """정본 문서에 **폐기된 룰**이 살아 있는지 감지 [8/5 신설].

    데스크는 매 보고서 Task 0에서 playbook·agent 파일을 읽는다 → 거기 남은 폐기 룰은
    조용히 계속 적용된다. 개정이 한 정본에만 반영되고 나머지에 안 내려오는 게 실제 사고였다."""
    targets = list(REPEAL_SCAN)
    agents = os.path.join(ROOT, ".claude", "agents")
    if os.path.isdir(agents):
        targets += [os.path.join(".claude", "agents", f)
                    for f in sorted(os.listdir(agents)) if f.endswith(".md")]

    for rel in targets:
        p = os.path.join(ROOT, rel)
        if not os.path.exists(p):
            continue
        try:
            lines = open(p, encoding="utf-8").read().splitlines()
        except OSError:
            continue
        # 舊 원문을 일부러 보존한 아카이브 블록은 통째로 제외.
        #   <details><summary>舊 §5b 원문 (… 이력 보존)</summary> … </details>
        # 줄 단위 판정만으론 블록 **안쪽** 줄에 폐기 표식이 없어 전부 걸린다(8/5 실측 2건).
        # 이력 보존은 의도된 것이므로 지우면 안 된다 — 왜 폐기했는지의 근거가 사라진다.
        archived = set()
        depth, opened_as_archive = 0, False
        for i, ln in enumerate(lines, 1):
            low = ln.lower()
            if "<details" in low:
                depth += 1
                if depth == 1:
                    opened_as_archive = bool(_REPEAL_MARK.search(ln) or "이력" in ln)
            if depth >= 1 and opened_as_archive:
                archived.add(i)
            if "</details>" in low:
                depth = max(0, depth - 1)
                if depth == 0:
                    opened_as_archive = False

        for name, pat, allow, sev, replaced_by in REPEALED_RULES:
            for i, ln in enumerate(lines, 1):
                if i in archived:
                    continue
                if not pat.search(ln):
                    continue
                # 폐기 표식이 같은 줄에 있으면 '정정 기록'이므로 정상
                if _REPEAL_MARK.search(ln):
                    continue
                # 과거 사실 기록(날짜 태그·미발동 등)은 고치는 게 오히려 위조
                if _HISTORICAL.search(ln):
                    continue
                # 허용 맥락(예: 7,500 = §5 해제 게이트)이면 정상
                if allow and allow.search(ln):
                    continue
                msg = (f"{rel}:{i} 폐기된 룰이 살아 있다 — {name}. "
                       f"현행 = {replaced_by}. "
                       f"(데스크가 Task 0에서 이 파일을 읽으므로 폐기 룰이 계속 적용된다)")
                (fail if sev == "fail" else warn)(msg)

        # ★[2026-11-22 감사 AX-F-01·B8·B7] 절 단위 판정 규칙 — 표식이 그 구절에 붙어 있어야 면제
        for name, pat, allow, sev, replaced_by in REPEALED_RULES_LOCAL:
            for i, ln in enumerate(lines, 1):
                if i in archived or _HISTORICAL.search(ln) or _LINE_HEAD_HIST.search(ln):
                    continue
                for m in pat.finditer(ln):
                    cl = _clause_at(ln, m.start(), m.end())
                    if _LOCAL_REPEAL_MARK.search(cl) or (allow and allow.search(cl)):
                        continue
                    (fail if sev == "fail" else warn)(
                        f"{rel}:{i} 폐기된 룰이 현행처럼 적혀 있다 — {name}. 현행 = {replaced_by}. "
                        f"(그 구절에 舊·폐기 표식이 없다)")
                    break

COVERAGE_TRADING_DAY_MAX = 3   # 허용이 이 이하인 레이어는 거래일로 잰다(D9)


def _trading_days_between(d0, d1) -> int:
    """★[2026-11-22 감사 D9] d0 다음날 ~ d1(포함) 사이의 KRX 거래일 수(주말·macro_events 휴장 제외). d1 ≤ d0이면 0."""
    if d1 <= d0:
        return 0
    hol = _kr_holidays()
    n, d = 0, d0 + dt.timedelta(days=1)
    while d <= d1:
        if d.weekday() < 5 and d.isoformat() not in hol:
            n += 1
        d += dt.timedelta(days=1)
    return n


def check_coverage(today=None):
    """데이터 **레이어**의 결손·신선도 감사 — 보고서와 무관하게 단독 실행.

    [7/30 신설] 기존 게이트는 '보고서'만 봤다. 재무제표가 두 달간 0건이었는데도 매일 PASS가
    난 이유다. 이 감사는 **산출물이 존재하는가 · 오늘 것인가**를 레이어별로 본다.
    주간 R3(토 09:00)에서 콜 채점과 **함께** 돌린다 — 콜 채점은 '우리가 낸 답'만 검사하므로
    '애초에 못 낸 답'은 이 감사가 아니면 영원히 안 보인다.
    """
    today = today or dt.date.today()
    print("\n" + "=" * 66)
    print("  데이터 레이어 감사 (--coverage) — docs/data_coverage.md §1~§3")
    print("=" * 66)
    print(f"  기준일 {today} · 형식: 레이어 | 갱신일 | 지연 | 상태\n")

    for fn, max_age, how, why in COVERAGE_LAYERS:
        p = os.path.join(ROOT, "data", "app", fn)
        if not os.path.exists(p):
            fail(f"[레이어 결손] {fn} 없음 — `{how}` 실행 필요 ({why})")
            print(f"  ❌ {fn:<18} 없음                    → {how}")
            continue
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception as e:
            fail(f"[레이어 손상] {fn} 파싱 실패: {str(e)[:60]}")
            print(f"  ❌ {fn:<18} 파싱실패")
            continue
        # ★[9/26 R3] 舊 `updated or as_of or date` 우선순위는 **아무도 책임지지 않는 필드를
        #   먼저 읽고 있었다.** 필드마다 writer가 달라 한쪽만 갱신되기 때문이다 — 9/26 실측:
        #     · stocks.json  as_of 2026-09-25(보고서마다 갱신) / updated 2026-09-23(정지)
        #       → 신선한 층에 **3일째 거짓 FAIL**
        #     · feeds.json   updated 2026-09-20 / as_of 2026-08-25
        #       → **32일 묵은 as_of가 6일로 가려졌다**
        #   우선순위로는 둘 중 어느 방향도 못 잡는다(한쪽은 거짓 경보, 한쪽은 은폐).
        #   ⇒ 나이는 **가장 최근 필드**(= 마지막 쓰기의 증거)로 재고,
        #     **필드 간 불일치는 그 자체를 별도 WARN**으로 올린다 —
        #     불일치 = 두 writer 중 하나가 죽었다는 신호이고, 그게 실제 결함이다.
        dates = {}
        for k in ("updated", "as_of", "date"):
            mm = re.match(r"\d{4}-\d{2}-\d{2}", str(d.get(k, "") or "")[:10])
            if mm:
                dates[k] = dt.date.fromisoformat(mm.group(0))
        if not dates:
            warn(f"[레이어 신선도] {fn}에 날짜 필드 없음 — stale 감지 불가")
            print(f"  ⚠️  {fn:<18} 날짜필드 없음")
            continue
        newest_k = max(dates, key=lambda k: dates[k])
        newest = dates[newest_k]
        oldest_k = min(dates, key=lambda k: dates[k])
        # ★[2026-11-22 감사 D9] 허용 3일 이하 레이어(거래일마다 쓰는 층)는 **KRX 거래일**로 잰다 —
        #   舊 달력일 계산은 금요일 값을 일요일에 '2일 경과 FAIL'로 올려 주말·월요일마다 거짓 FAIL 4건을 냈다
        #   (11/22 일요일 실측: stocks·tasks·flows·feeds). 7일 이상 층(재무·EPS·분기 cadence)은 달력일 그대로.
        _td = max_age <= COVERAGE_TRADING_DAY_MAX
        unit = "거래일" if _td else "일"
        gap = (_trading_days_between(dates[oldest_k], newest) if _td else (newest - dates[oldest_k]).days)
        if gap > max_age:
            warn(f"[레이어 필드불일치] {fn} {newest_k}={newest} vs {oldest_k}={dates[oldest_k]} "
                 f"({gap}{unit} 차 · 허용 {max_age}{unit}) — 한쪽 writer가 갱신을 멈췄다(나이는 {newest_k} 기준)")
        m = re.match(r"\d{4}-\d{2}-\d{2}", newest.isoformat())
        age = _trading_days_between(newest, today) if _td else (today - newest).days
        if age > max_age:
            fail(f"[레이어 stale] {fn} {age}{unit} 경과(허용 {max_age}{unit}) — `{how}` 재실행 ({why})")
            mark = "❌"
        elif age > max_age // 2 and max_age > 2:
            warn(f"[레이어 노후] {fn} {age}{unit} 경과(허용 {max_age}{unit})")
            mark = "⚠️ "
        else:
            mark = "✅"
        tag = f"  ({newest_k}" + (f" · {oldest_k}={dates[oldest_k]} 불일치)" if gap > max_age else ")")
        print(f"  {mark} {fn:<18} {m.group(0)}  {age:>3}{unit} 경과 (허용 {max_age}){tag}")

    # 재무제표 커버리지(종목 단위)는 기존 검사 재사용
    check_financials(None)

    print("\n  🚨 미보유 레이어(아직 없는 것) — docs/data_coverage.md §3에서 우선순위 재평가할 것.")
    print("     '있는 것 목록'이 아니라 '없는 것 목록'이 이 감사의 핵심이다.\n")



# ── R. 무가드 3클래스 (2026-08-27 신설) ─────────────────────────────────
# 배경: 영구교정 150건을 오류 클래스로 분류해보니 **가드가 붙은 클래스는 재발이 멈췄고
# (D stale·H 지표설계 = 가드 후 0건, G 물리제약 = 5건→1건), 가드가 없는 클래스만
# 4개월째 그대로 재발**했다 — A 확인 전 단정(6건)·B 1차출처 미도달(2건)·C 단위/범위(16건).
# 8/27 금통위 [정정] 사고가 A의 최신 재발이다. 교훈을 산문으로 적는 것은 재발을 막지 못한다.
# ⚠️ 셋 다 WARN — 문장 판독은 오탐이 나므로 사람이 최종 판단한다(게이트를 막지 않는다).

def _claim_scope(txt, pos, span=320):
    """[정정] 한 건의 근거 문맥을 **그 절 안으로** 자른다.

    ★[2026-08-27 주입테스트에서 발견] ±320자 고정 윈도우가 다음 섹션까지 넘어가
    거기 있던 '체결·나왔'을 결과어로 주워왔고, 그래서 금통위 실사고(전망만으로 [정정])가
    통과했다. 가드가 claim 경계를 안 지키면 옆 문단이 알리바이가 된다 —
    8/24 룩어헤드 픽스처 버그와 같은 클래스.
    """
    a, b = max(0, pos - span), min(len(txt), pos + span)
    for sep in ("\n\n", "\n#"):
        j = txt.rfind(sep, a, pos)
        if j > a:
            a = j + len(sep)
        j = txt.find(sep, pos, b)
        if 0 < j < b:
            b = j
    seg = txt[a:b]
    # 헤딩 줄은 제목이지 근거가 아니다 — 제목의 낱말이 결과어 알리바이가 되면 안 된다
    # (2026-08-27 주입테스트: 제목 "확인 전 단정"의 '확인'이 금통위 사례를 통과시켰다)
    lines, off = [], 0
    for ln in seg.split("\n"):
        keep = not ln.lstrip().startswith("#")
        if not keep and off + len(ln) < pos - a:
            pos -= len(ln) + 1
            a_shift = True
        lines.append(ln if keep else "")
        off += len(ln) + 1
    return "\n".join(lines), max(0, pos - a)


def _para_of(txt, sent):
    """문장이 속한 문단을 돌려준다 — 단위 병기는 문장이 아니라 문단에서 판정한다."""
    i = txt.find(sent.strip()[:40])
    if i < 0:
        return sent
    a = txt.rfind("\n\n", 0, i) + 2
    b = txt.find("\n\n", i)
    para = txt[a: b if b > 0 else len(txt)]
    # 헤딩 줄("## …")은 서술이 아니다 — 제목의 번호가 수치로 오독된다("## C1." → "1. bp")
    return "\n".join(l for l in para.split("\n") if not l.lstrip().startswith("#"))


_FORECAST_MK = ("전망", "예상", "설문", "컨센서스", "기대", "가능성", "관측", "예측", "추정")
_OUTCOME_MK = ("확정됐", "확정된", "확정 —", "확정.", "발표했", "발표됐", "실제로", "실제 ",
               "마감", "집계됐", "의결", "확인됐", "확인된", "체결됐", "체결 확인", "공시했",
               "나왔다", "결정됐", "결과 ")

PROVENANCE_FROM = 104
PROVENANCE_FIELDS = ("모드", "모델", "시세", "토스", "데스크", "prep")


def check_report_provenance(rel):
    """보고서 머리의 '생성 조건' 1줄 [9/30 시스템 평가 F].

    보고서를 사후 채점할 때(별점·목표가·콜) 그 판단이 **대화형이었나 무인이었나, 토스 대조를 했나,
    데스크를 몇 개 띄웠나, 시세가 몇 시 기준이었나**를 알아야 원인을 가를 수 있다. 지금까지는
    '> 작성:' 산문에 일부만 섞여 있었고 형식이 매번 달라 기계로 못 읽었다.
    외부 참조 = TradingAgents v0.5.2 "Reports record what produced them".
    판정: v104 이상에서 '생성 조건:' 줄이 없거나 6개 필드 중 빠진 게 있으면 WARN.
    """
    m = re.search(r"report_v(\d+)_", rel or "")
    if not m or int(m.group(1)) < PROVENANCE_FROM:
        return
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return
    head = open(p, encoding="utf-8").read()[:3000]
    line = next((ln for ln in head.splitlines() if "생성 조건:" in ln), None)
    if not line:
        warn(f"{rel}: 보고서 머리에 '생성 조건:' 줄이 없다 — 모드·모델·시세 시각·토스 대조·데스크 수·prep "
             "(사후 채점 때 판단의 출처를 가르는 입력, SKILL §3 템플릿)")
        return
    miss = [f for f in PROVENANCE_FIELDS if f not in line]
    if miss:
        warn(f"{rel}: '생성 조건' 필드 누락 — {', '.join(miss)} (모르면 '미확인'이라고 적는다)")


PRICE_GROUND_TOL = 0.03       # 장중·애프터마켓·미국 전일종가 차이를 흡수하는 폭


def _price_refs(tk, d):
    """tk의 [d-6, d+1] 관측 가격 목록 — history 일봉 + quotes.jsonl(시각 무관)."""
    lo, hi = d - dt.timedelta(days=6), d + dt.timedelta(days=1)
    refs = []
    try:
        for r in pathlib.Path(ROOT, "data", "history", f"{tk}.csv").read_text(encoding="utf-8").splitlines()[-15:]:
            try:
                d0, c0 = r.split(",")[:2]
                if lo <= dt.date.fromisoformat(d0[:10]) <= hi:
                    refs.append(float(c0))
            except (ValueError, IndexError):
                continue
    except OSError:
        pass
    try:
        with open(os.path.join(ROOT, "data", "timeseries", "quotes.jsonl"), encoding="utf-8") as f:
            for line in f:
                if f'"{tk}"' not in line:
                    continue
                try:
                    q = json.loads(line)
                    if q.get("symbol") == tk and lo <= dt.date.fromisoformat(str(q["date"])[:10]) <= hi:
                        refs.append(float(q["price"]))
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return [x for x in refs if x > 0]


def check_price_grounding(rel):
    """풀표 '현재가'가 실제 관측 시세에 붙어 있는가 [9/30 외부 리서치 G].

    왜: LLM이 쓴 보고서의 숫자는 도구 출력에서 온 것인지 모델이 만든 것인지 겉으로 구분이 안 된다.
    외부 실측 — 유튜브 실험(이영배, 조회 80만)에서 AI가 '수익 41만원'을 보고했는데 실제는 7.7만원이었다.
    Vibe-Trading v0.1.16(★34k)은 모든 시장 수치를 도구 출력과 대조하는 grounding gate를 붙였고,
    FinGround(arXiv 2604.23588)는 범용 환각 탐지기가 계산 오류의 43%를 놓친다고 보고했다.
    우리 가드는 폐기 룰·단위·1차 출처·정본 수치(facts.json)는 보지만 **표의 현재가 자체**는 안 봤다.
    판정: '현재가' 헤더 표의 각 행에서 종목 코드/티커와 첫 가격을 읽어 [보고일-6일, +1일] 관측가
    (history 일봉 + quotes.jsonl) 어느 것과도 ±3% 안에 없으면 WARN. 관측가가 없으면 건너뛴다(판정 불가 ≠ 통과 표기 안 함).
    """
    p = os.path.join(ROOT, rel)
    m = re.search(r"_(\d{4}-\d{2}-\d{2})", rel or "")
    if not m or not os.path.exists(p):
        return
    d = dt.date.fromisoformat(m.group(1))
    in_tbl, bad, checked = False, [], 0
    for ln in open(p, encoding="utf-8").read().splitlines():
        if not ln.startswith("|"):
            in_tbl = False
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if "현재가" in cells[0] + (cells[1] if len(cells) > 1 else ""):
            in_tbl = True
            continue
        if not in_tbl or len(cells) < 2 or set(cells[0]) <= set("-: "):
            continue
        km = re.search(r"\b(\d{6}\.K[SQ])\b", cells[0])
        um = re.findall(r"\b([A-Z]{2,5})\b", cells[0].replace("**", " "))
        tk = km.group(1) if km else (um[-1] if um else None)
        pm = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)", cells[1])
        if not tk or not pm:
            continue
        try:
            px = float(pm.group(1).replace(",", ""))
        except ValueError:
            continue
        refs = _price_refs(tk, d)
        if not refs or px <= 0:
            continue
        checked += 1
        if not any(abs(px / r - 1) <= PRICE_GROUND_TOL for r in refs):
            bad.append(f"{tk} 표기 {px:,.2f} vs 관측 {min(refs):,.2f}~{max(refs):,.2f}")
    for b in bad:
        warn(f"{rel}: 현재가가 관측 시세와 ±{PRICE_GROUND_TOL:.0%} 밖 — {b} (숫자의 출처 확인: market_data·토스)")


def check_verdict_grounding(rel):
    """[정정] 태그가 '확정된 사실'이 아니라 '경쟁 전망'에 기대고 있는지 검사 (오류 클래스 A).

    ★[2026-08-27 실사고] 경제사냥꾼의 금통위 인상 전망을 **채권전문가 설문(80% 동결)**을
    근거로 [정정] 처리했는데, 그날 오후 한은이 실제로 2.75→3.00% 인상했다. 컨센서스는
    사실이 아니다 — 두 예측이 대립할 때 올바른 태깅은 [정정]이 아니라 **[대립·미결]**이고,
    [정정]은 사실이 확정된 뒤에만 붙는다(master §7).
    같은 오류가 6/22·6/24·7/2·7/3·7/6·8/1에도 있었고 **가드가 없어 8/27에 또 났다.**

    판정: [정정] 주변 문맥에 전망어(전망·설문·컨센서스…)만 있고 결과어(확정·발표·실제…)가
    없으면 WARN. 미래 날짜를 참조하는 [정정]은 결과가 아직 없다는 뜻이므로 별도 WARN.
    """
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return
    txt = open(p, encoding="utf-8").read()
    # 보고서 날짜 = 파일명 report_v{N}_{YYYY-MM-DD}.md
    m = re.search(r"_(\d{4}-\d{2}-\d{2})\.md$", rel)
    rdate = dt.date.fromisoformat(m.group(1)) if m else None

    hits = [mm.start() for mm in re.finditer(r"\[정정", txt)]
    ungrounded, future = [], []
    for pos in hits:
        win, rel_pos = _claim_scope(txt, pos)
        if "철회" in win or "대립" in win:      # 이미 교정된 자리는 통과
            continue
        has_fc = any(k in win for k in _FORECAST_MK)
        has_oc = any(k in win for k in _OUTCOME_MK)
        line = re.sub(r"\s+", " ", win[max(0, rel_pos - 90): rel_pos + 90]).strip()
        if has_fc and not has_oc:
            ungrounded.append(line)
        if rdate:
            # ★[8/28] 표 행은 셀 단위로 좁힌다 — 舊엔 표 전체가 한 문단이라
            # 옆 셀의 무관한 날짜(예: 신주배정기준일)를 [정정]의 근거로 오인했다.
            scan = win
            if "|" in win:
                cells = win.split("|")
                scan = next((c for c in cells if "[정정" in c), "")
            for ds in re.findall(r"(\d{1,2})/(\d{1,2})", scan):
                try:
                    d = dt.date(rdate.year, int(ds[0]), int(ds[1]))
                except ValueError:
                    continue
                if d > rdate:
                    # ⚠️ `%-m/%-d`는 glibc 전용 — 윈도우 MSVC에선 ValueError로 가드가 통째로 죽는다
                    # (2026-09-09 실사고: 이 한 줄 때문에 validate 전체가 traceback으로 중단).
                    # 포터블하게 정수 포맷으로 만든다.
                    future.append(f"{d.month}/{d.day} · {line}")
                    break
    for l in ungrounded[:3]:
        warn(f"{rel}: [정정]이 전망·설문에만 기대고 결과어가 없다 — **[대립·미결]이 맞는 태그**"
             f"(8/27 금통위 재발): …{l}…")
    for l in future[:3]:
        warn(f"{rel}: [정정]이 **아직 오지 않은 날짜**를 참조 — 결과 없이 단정한 것 아닌지: {l}")


_DEAL_AMT = re.compile(r"(\$\s?[\d,]+(?:\.\d+)?\s?(?:억|조|B\b|billion)|[\d,]+\s?조\s?원?|[\d,]{4,}\s?억\s?원?)")
_DEAL_CTX = ("계약", "수주", "약정", "MOU", "LOI", "공급계약", "인수합병", "피인수")
_DEAL_FORM = ("LOI", "MOU", "의향서", "확정계약", "본계약", "구속력", "잠정", "공시", "체결",
              "공급약정", "공급/캐파", "캐파 약정", "구매약정", "purchase obligation",
              "취소·조정 가능", "cancelable", "확정 발주")

def check_magnitude_sanity(rel):
    """단위·자릿수·범위 표기 규율 (오류 클래스 C — 영구교정 최다 16건, 5/7~8/23 상시 재발).

    세 규칙을 기계화한다:
    ① **bp/%p 병기**(7/28 CDS 사고 — '4~5%p 상승'이 실제 +14bp→82bp, 30배 과장):
       변동폭을 쓰면 **절대수준을 같이** 적는다. 같은 문장에 수치가 하나뿐이면 WARN.
    ② **계약금액 3종 병기**(7/26 SK-엔비디아 사고 — 그룹/계열사·단독/합계·LOI/확정계약이 섞였다):
       큰 금액이 계약 문맥에 나오면 **형식**(LOI·MOU·확정계약…)이 같은 문장에 있어야 한다.
    ③ **자릿수 sanity**: |변화율| > 1000%는 대개 단위 착오다(NVDA '170억' 자막오류 계열).
    """
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return
    txt = open(p, encoding="utf-8").read()
    sents = [s for s in re.split(r"(?<=[.!?。])\s+|\n", txt) if s.strip()]

    bad_bp, bad_deal, bad_mag = [], [], []
    _seen_deal = set()
    for s in sents:
        if s.lstrip().startswith(("|", ">", "#")) or "```" in s:
            continue          # 표·인용·헤딩은 문장 규율 대상이 아니다
                              # (★8/28: 제목에 든 금액이 '빈 문단'과 대조돼 항상 미표기로 잡혔다)
        short = re.sub(r"\s+", " ", s.strip())[:110]

        # ① bp/%p — 변동폭만 있고 절대수준이 없나
        if re.search(r"\d+(?:\.\d+)?\s?(?:bp|%p)", s):
            para = _para_of(txt, s)
            nums = re.findall(r"\d+(?:\.\d+)?\s?(?:bp|%p|%)", para)
            if len(nums) < 2 and "→" not in para:
                bad_bp.append(short)

        # ② 계약금액 — 형식 표기 누락
        _m = _DEAL_AMT.search(s)
        if any(k in s for k in _DEAL_CTX) and _m:
            if not any(f in _para_of(txt, s) for f in _DEAL_FORM):
                _k = _m.group(1).replace(" ", "")
                if _k not in _seen_deal:
                    _seen_deal.add(_k)
                    bad_deal.append(short)

        # ③ 자릿수 sanity
        for v in re.findall(r"([+\-]?[\d,]+(?:\.\d+)?)\s?%", s):
            try:
                x = abs(float(v.replace(",", "")))
            except ValueError:
                continue
            if x > 1000 and "배" not in s and "자릿수" not in s:
                bad_mag.append(f"{v}% · {short}")
                break

    for l in bad_bp[:3]:
        warn(f"{rel}: bp/%p 변동폭에 **절대수준 병기 없음**(7/28 CDS 30배 과장 재발 방지): {l}")
    for l in bad_deal[:2]:
        warn(f"{rel}: 계약 금액에 **형식(LOI/MOU/확정계약) 미표기**(7/26 주체·범위·형식 병기 룰){f' (외 {len(bad_deal)-2}건)' if len(bad_deal) > 2 else ''}: {l}")
    for l in bad_mag[:2]:
        warn(f"{rel}: 변화율 |1000%| 초과 — **단위 착오 가능**, 자릿수 sanity check 요망: {l}")


_PRIMARY_MK = ("sec.gov", "dart.fss", "EDGAR", "8-K", "10-Q", "10-K", "20-F", "6-K", "뉴스룸", "IR ", "IR자료", "공시원문",
               "사업보고서", "반기보고서", "분기보고서", "보도자료", "1차 출처", "원문 확인")

def check_primary_source(rel):
    """큰 계약·공시 금액이 1차 출처에 닿았는지 (오류 클래스 B — 7/29 CXMT·7/26 SK 사고의 구조).

    2차 매체는 **합계와 단독, 그룹과 계열사를 섞는다**. 큰 숫자일수록 회사 공식 뉴스룸·
    공시 원문까지 내려가야 한다(master §7). 문단 안에 계약성 금액이 있는데 그 문단에
    1차 출처 표지가 하나도 없으면 WARN — '2차 매체 받아쓰기'의 기계 감지다.
    ⚠️ 문단 단위 근사라 오탐이 난다. 게이트가 아니라 **거증책임을 되돌리는 장치**다.
    """
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return
    txt = open(p, encoding="utf-8").read()
    paras = [x for x in txt.split("\n\n") if x.strip()]
    naked, seen = [], set()
    for para in paras:
        # 표(|...|)는 서술이 아니라 데이터 — 1차출처 거증책임의 대상이 아니다
        body = "\n".join(l for l in para.split("\n")
                         if not l.lstrip().startswith(("|", "#")))
        if any(k in body for k in _PRIMARY_MK):
            continue
        # 계약어와 금액이 **같은 문장**에 있어야 계약 금액이다.
        # (문단 단위로 보면 옆 문장의 매출 가이던스 $108B가 계약 금액으로 오탐된다)
        _m = None
        for _sent in re.split(r"(?<=[.!?。])\s+|\n", body):
            if any(k in _sent for k in _DEAL_CTX):
                _m = _DEAL_AMT.search(_sent)
                if _m:
                    body = _sent
                    break
        if not _m:
            continue
        _k = _m.group(1).replace(" ", "")
        if _k in seen:
            continue
        seen.add(_k)
        naked.append(re.sub(r"\s+", " ", body.strip())[:110])
    for l in naked[:2]:
        warn(f"{rel}: 계약성 금액에 **1차 출처 표지 없음**(뉴스룸·공시원문·8-K) — "
             f"2차 매체 합계/단독 혼동 위험(7/29 CXMT 계열)"
             f"{f' (외 {len(naked)-2}건)' if len(naked) > 2 else ''}: {l}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", help="검사할 보고서 .md (생략 시 최신 자동)")
    ap.add_argument("--no-report", action="store_true", help="보고서 파일 검사 생략")
    ap.add_argument("--coverage", action="store_true",
                    help="데이터 레이어 감사만 수행(보고서 검사 생략) — 주간 R3 역량 감사용")
    a = ap.parse_args()

    if a.coverage:
        check_coverage()
        print("=" * 66)
        if FAILS:
            print(f"❌ 레이어 FAIL {len(FAILS)}:")
            for m in FAILS: print(f"   ❌ {m}")
        if WARNS:
            print(f"⚠️  레이어 WARN {len(WARNS)}:")
            for m in WARNS: print(f"   ⚠️  {m}")
        if not FAILS:
            print("✅ 데이터 레이어 결손 없음.")
        print()
        sys.exit(1 if FAILS else 0)

    check_stocks(); check_flows(); check_flow_basis(); check_tasks(); check_order_feasibility(); check_kr_price_band(); check_target_multiple(); check_high_low_claims(); check_history_cache()
    check_low_star_action(); check_pending_decisions(); check_repealed_rules(); check_trade_ledger()
    check_consistency(); check_hunter(); check_setups(); check_score_basis(); check_target_basis()
    check_feeds(); check_guru(); check_guru_consistency()
    latest = latest_version(); check_versions(latest); check_checkout_sync(); check_claude_map(); check_freshness(latest)
    check_financials(latest); check_rule_ledger(latest); check_git_depth()
    check_star_prob_monotonic(); check_allocation_band(); check_canonical_facts()
    check_order_check(); check_us_ledger(); check_tranche_fill_ledger(); check_calibration_debt()
    check_playbook_fresh()
    check_monthly_dca(); check_desk_value_gate()
    check_routine_health(); check_cloud_output(); check_close_recon(); check_memory_index(); check_watch_calls(latest); check_watch_prose(); check_pre_report(latest); check_lapsed_holds(); check_exit_rules(); check_order_cards(); check_forecast_mech(); check_forecast_ledger(); check_dead_alerts(); check_orphan_orders(); check_zone_alerts()
    check_transcript_persistence(); check_data_archive()
    check_hunter_tickers()
    check_split_scale()
    if not a.no_report:
        rel = a.report or (latest_report_path(latest) if latest else None)
        if rel:
            check_report(rel); check_prose_order_link(rel); check_desk_output_items(rel); check_rate_gauge(rel); check_tech_column(rel)
            check_idea_inbox(rel)
            check_market_scan(rel)
            check_verdict_grounding(rel); check_magnitude_sanity(rel); check_primary_source(rel)
            check_report_provenance(rel); check_price_grounding(rel)
    else:
        check_idea_inbox()
        check_market_scan()

    print("\n" + "=" * 56)
    print("  보고서 완료-검증 (validate_report.py)")
    print("=" * 56)
    if FAILS:
        print(f"\n❌ FAIL {len(FAILS)} — 고치고 커밋:")
        for m in FAILS: print(f"   ❌ {m}")
    if WARNS:
        print(f"\n⚠️  WARN {len(WARNS)} — 눈으로 확인:")
        for m in WARNS: print(f"   ⚠️  {m}")
    if not FAILS and not WARNS:
        print("\n✅ 완벽 — 보유 전종목·컬럼·별점/스코어·정본 버전 전부 정합. 커밋 OK.")
    elif not FAILS:
        print(f"\n✅ FAIL 없음 — 커밋 OK (WARN {len(WARNS)}건은 판단).")
    print()
    sys.exit(1 if FAILS else 0)

if __name__ == "__main__":
    main()
