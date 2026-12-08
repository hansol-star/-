#!/usr/bin/env python3
"""
fundamentals.py — 미국주 펀더멘털 하드넘버 수집기 (FMP, 0~100 스코어 근거)

별점·0~100 스코어를 "감"이 아니라 검증된 방법론(오닐 CANSLIM·미너비니)의
실제 숫자(EPS 성장·매출 성장·마진·FCF·PE) 위에서 채점하기 위한 펀더멘털 소스.
표준 라이브러리(urllib)만 사용 — pip 불필요, 로컬 이전 시에도 그대로 작동.

⚠️ FMP 무료 플랜 = **미국 상장사 전용**(250회/일·5년). 국내(.KS/.KQ)는 무료 미지원
   → 국내 종목 펀더멘털은 기존대로 WebSearch(증권사 리포트)로 보강. 이 스크립트는 미국주만.

키: 환경변수 FMP_API_KEY (조회 전용·읽기 키). 키 없으면 안내 후 종료(추측 금지).
   세션마다 정훈이 줄 수도 있음: `FMP_API_KEY=xxx python3 fundamentals.py --tickers NVDA`

엔드포인트: FMP stable API(`/stable/*`). 레거시 `/api/v3/*`는 폐기됨(403 Legacy Endpoint).
   [2026-07-19 실검증] 6종목(NVDA·AAPL·MSFT·TSLA·GOOGL·META) 전 필드 정상 수신.
   MU·VOO·ANET·AVGO·ORCL = 무료플랜 심볼 화이트리스트 밖 → quote부터 402(유료 전용) →
   이 5종목만 WebSearch(증권사 리포트) 폴백. 402/403/429는 키·플랜·한도 문제로 명시.

사용:
  FMP_API_KEY=xxx python3 fundamentals.py --tickers NVDA,MU,AAPL   # 표
  FMP_API_KEY=xxx python3 fundamentals.py --tickers NVDA --json     # 파이프라인용
  python3 fundamentals.py --selftest                                # 유니버스(오프라인) + 키·연결 점검 1콜
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import cli_common

BASE = "https://financialmodelingprep.com/stable"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# 미국주만 (국내 .KS/.KQ 는 무료 플랜 미지원 → 건너뜀)
# [7/30] TSLA 제외 — 7/7 밤 전량 매도(워치 전환). 보유 아닌 종목을 매일 호출하면
#         무료플랜 250콜/일 예산만 축낸다. 재진입 시 다시 넣을 것.
# ★[2026-11-22 감사 A3] 舊 목록(AAPL·MSFT·ANET·META = 매도 · SPCX 없음)을 손으로 들고 있었다.
#   ⇒ 기본 = portfolio.json **현재 미국 보유**(edgar_facts.us_universe · ETF 포함 — 舊 VOO 유지).
#   워치·판 종목은 넣지 않는다(위 [7/30] 예산 원칙 그대로 — 보유 밖은 --tickers로만).
#   아래 목록은 market_data를 못 읽을 때의 폴백(11/24 보유 기준).
US_HOLDINGS_FALLBACK = ["NVDA", "VOO", "GOOGL", "ORCL", "MU", "AVGO", "SPCX"]


def default_tickers() -> list[str]:
    try:
        import edgar_facts as _E
        return list(_E.us_universe(keep_etf=True)["held"])
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [fundamentals] 유니버스 로드 실패 → 폴백 목록(낡았을 수 있다): {e}", file=sys.stderr)
        return list(US_HOLDINGS_FALLBACK)


US_HOLDINGS = US_HOLDINGS_FALLBACK   # 舊 이름 호환(외부 참조 0건 · 11/22 grep) — 기본값은 default_tickers()

# [2026-07-19 실검증] 무료 stable 플랜 심볼 화이트리스트 밖 → quote부터 402.
# 이 종목들은 WebSearch(증권사 리포트) 폴백. 플랜 업그레이드 시 자동 수신되도록
# 호출 자체는 막지 않고(스킵 X), 402 응답으로 폴백 신호만 남긴다.
FMP_402_TICKERS = ["MU", "VOO", "ANET", "AVGO", "ORCL"]


def _key() -> str | None:
    k = os.environ.get("FMP_API_KEY", "").strip()
    return k or None


def _get(path: str, params: dict) -> object:
    """FMP stable 엔드포인트 GET. 실패 시 {'_error': ...} 반환."""
    key = _key()
    params = {**params, "apikey": key}
    url = f"{BASE}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        msg = {401: "키 무효", 403: "키 무효 또는 무료 플랜 미포함 엔드포인트",
               429: "일일 250회 한도 초과", 402: "유료 플랜 전용"}.get(e.code, f"HTTP {e.code}")
        return {"_error": f"{msg} ({e.code})"}
    except Exception as e:
        return {"_error": str(e)}


def _is_us(t: str) -> bool:
    return not (t.endswith(".KS") or t.endswith(".KQ"))


def _pct(new, old):
    try:
        if old in (None, 0):
            return None
        return round((float(new) - float(old)) / abs(float(old)) * 100, 1)
    except Exception:
        return None


def fetch(ticker: str) -> dict:
    """한 종목의 핵심 펀더멘털을 모아 채점용 dict로 반환."""
    out: dict = {"ticker": ticker}
    if not _is_us(ticker):
        out["_error"] = "국내주 — FMP 무료 미지원(WebSearch로 보강)"
        return out

    quote = _get("quote", {"symbol": ticker})
    if isinstance(quote, dict) and quote.get("_error"):
        out["_error"] = quote["_error"]
        return out
    q = quote[0] if isinstance(quote, list) and quote else {}
    out["price"] = q.get("price")
    out["marketCap"] = q.get("marketCap")
    # PE는 stable /quote 응답에 없음 → 아래 ratios-ttm 에서 가져온다.

    # 연간 손익 4년 → 매출·EPS YoY 추세 (CANSLIM의 A)
    inc = _get("income-statement", {"symbol": ticker, "period": "annual", "limit": 4})
    if isinstance(inc, list) and len(inc) >= 2:
        out["revenueGrowthYoY"] = _pct(inc[0].get("revenue"), inc[1].get("revenue"))
        out["epsGrowthYoY"] = _pct(inc[0].get("eps"), inc[1].get("eps"))

    # 분기 손익 5개 → 최근 분기 EPS YoY (CANSLIM의 C)
    qinc = _get("income-statement", {"symbol": ticker, "period": "quarter", "limit": 5})
    if isinstance(qinc, list) and len(qinc) >= 5:
        out["epsGrowthQoQ_YoY"] = _pct(qinc[0].get("eps"), qinc[4].get("eps"))

    # TTM 비율: 총마진·순마진·PE·FCF/주 (모두 ratios-ttm). 마진은 0~1 소수.
    ratios = _get("ratios-ttm", {"symbol": ticker})
    if isinstance(ratios, list) and ratios:
        r0 = ratios[0]
        out["grossMarginTTM"] = r0.get("grossProfitMarginTTM")
        out["netMarginTTM"] = r0.get("netProfitMarginTTM")
        out["pe"] = r0.get("priceToEarningsRatioTTM")
        out["fcfPerShareTTM"] = r0.get("freeCashFlowPerShareTTM")

    # ROE는 ratios-ttm 엔 없고 key-metrics-ttm 에 있음. 0~1 소수.
    km = _get("key-metrics-ttm", {"symbol": ticker})
    if isinstance(km, list) and km:
        out["roeTTM"] = km[0].get("returnOnEquityTTM")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", help="쉼표·공백구분. 기본=portfolio.json 현재 미국 보유")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true",
                    help="오프라인 유니버스 점검(현재 보유를 다 덮는가) + 키가 있으면 연결 점검(1콜)")
    args = ap.parse_args()

    if args.selftest:
        # ★[2026-11-22 감사 A3] 오프라인 유니버스 점검을 먼저 — 키가 없어도 돈다(舊 = 키 없으면 exit 2로 아무것도 안 봤다)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "portfolio.json"),
                  encoding="utf-8") as f:
            us_h = [h["ticker"].upper() for h in json.load(f)["holdings"]["us"]]
        dt_ = default_tickers()
        ok = set(us_h) == set(dt_)
        print(f"{'✅' if ok else '❌'} 기본 유니버스 = 현재 미국 보유 {len(us_h)}종목"
              + ("" if ok else f" — 기본 {dt_} vs 보유 {us_h}"))
        if not ok:
            sys.exit(1)
        if not _key():
            print("· FMP_API_KEY 없음 — 연결 점검 생략(유니버스 점검만 통과)")
            return

    if not _key():
        print("⚠️  FMP_API_KEY 환경변수가 없습니다.\n"
              "    무료 키 발급: https://site.financialmodelingprep.com/developer/docs\n"
              "    사용:  FMP_API_KEY=발급키 python3 fundamentals.py --tickers NVDA",
              file=sys.stderr)
        sys.exit(2)

    if args.selftest:
        r = _get("quote", {"symbol": "AAPL"})
        if isinstance(r, dict) and r.get("_error"):
            print(f"❌ 연결 실패: {r['_error']}", file=sys.stderr); sys.exit(1)
        print("✅ FMP 연결·키 정상 (AAPL quote 수신).")
        return

    tickers = [t.strip() for t in cli_common.split_tickers(args.tickers)] if args.tickers else default_tickers()
    rows = [fetch(t) for t in tickers]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2)); return

    hdr = ["티커", "현재가", "PE", "매출YoY%", "EPS YoY%", "분기EPS YoY%", "총마진%", "순마진%", "ROE%", "FCF/주"]
    print(" | ".join(hdr))
    print("-" * 96)
    for r in rows:
        if r.get("_error"):
            print(f"{r['ticker']:<6} | {r['_error']}"); continue

        def num(k, nd=1):  # 일반 수치 (성장률·PE·FCF)
            v = r.get(k)
            return "-" if v is None else f"{float(v):.{nd}f}"

        def pct(k):  # 0~1 소수 비율 → %
            v = r.get(k)
            return "-" if v is None else f"{float(v) * 100:.1f}"

        print(f"{r['ticker']:<6} | {num('price', 2)} | {num('pe')} | {num('revenueGrowthYoY')} | "
              f"{num('epsGrowthYoY')} | {num('epsGrowthQoQ_YoY')} | {pct('grossMarginTTM')} | "
              f"{pct('netMarginTTM')} | {pct('roeTTM')} | {num('fcfPerShareTTM', 2)}")
    print(f"\n※ WebSearch(증권사 리포트) 폴백 대상: 국내주(.KS/.KQ) + 무료플랜 402 미국주 {'·'.join(FMP_402_TICKERS)}.")
    print("  수치는 0~100 스코어 채점 근거로만.")


if __name__ == "__main__":
    main()
