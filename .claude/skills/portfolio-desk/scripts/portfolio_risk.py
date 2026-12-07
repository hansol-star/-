#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
portfolio_risk.py — 포트폴리오 레벨 리스크 게이지·인사이트 (측정 전용)

왜 있나 [8/23 신설]
──────────────────
우리는 **종목마다** 별점·스코어를 매겨왔지만 **포트폴리오 전체를 한 눈으로 보는 축이 없었다.**
집중도·통화 쏠림·⭐2 방치·현금 대응력은 전부 "종목 하나"가 아니라 "조합"의 성질인데,
그 층위에 지표가 없으니 매 보고서가 15개 종목을 각각 논하고 조합은 산문으로만 다뤘다.

여기서 만드는 건 두 가지다:
  ① 리스크 점수 0~100 (높을수록 위험) — 7개 축의 가중합, 각 축의 기여를 항상 같이 낸다
  ② 인사이트 카드 — 규칙 기반 경보. **우리 룰 번호를 달고 나온다**(일반론 금지)

각 축은 이미 우리가 쓰던 임계를 그대로 쓴다(새 룰을 만드는 게 아니라 **모아서 보여주는 것**):
  · 집중도 40%/25%      — 참고소스 임계 + 우리 관행
  · 통화 쏠림           — roadmap 3-1 열린 질문(달러 71.9%)
  · ⭐2 이하 액션 의무   — 8/2 "관망은 결정이 아니다"
  · 사다리·하드플로어    — 리스크룰 1 (tranche_rules 판정 결과를 받아 쓴다)
  · 룰2 훼손 3중조건    — financials 플래그(있으면)

⚠️ **측정 전용 — 어떤 룰도 바꾸지 않고, 자동 매매도 없다.** 점수가 높다고 파는 게 아니라
   "지금 조합이 어디에 기울어 있는지"를 한 숫자로 보여줄 뿐이다. 결정은 정훈.

사용법:
  python3 portfolio_risk.py           # app/data.js 기준 요약
  python3 portfolio_risk.py --json    # 기계 출력 (build_app_data가 소비)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
DATA_JS = os.path.join(REPO, "app", "data.js")
KST = dt.timezone(dt.timedelta(hours=9))

# 축 가중치 (합 100). 손실에 직결되는 순.
WEIGHTS = {
    "concentration": 20,   # 단일 종목 집중
    "codependence": 14,    # ★[8/23] 동조 — 상관이 지운 분산 (portfolio_stats.py)
    "currency": 14,        # 통화 쏠림
    "theme": 12,           # 테마(섹터) 집중 — 라벨 기반이라 codependence보다 낮춘다
    "low_star": 16,        # ⭐2 이하 보유 비중
    "drawdown": 12,        # 하락 종목
    "cash": 8,             # 현금 대응력
    "regime": 4,           # 시장 국면(사다리·하드플로어)
}
# ★[8/23] 축 신설·가중 재배분 (정훈 지시 "골드만삭스 코드 참고"로 상관 축이 생겼다)
#   舊 7축은 집중도를 **비중과 사람이 붙인 섹터 라벨**로만 봤다. 라벨은 분산을 결정하지 않는다 —
#   '빅테크'와 '반도체'로 갈라 적어도 같이 떨어지면 분산이 아니다. 상관 축이 그 실체를 재므로
#   theme(라벨) 가중을 16→12로 낮추고 codependence(상관) 14를 신설했다.
#   **측정 축의 개선이지 룰 변경이 아니다** — 어떤 매수·매도 판정도 이 점수를 참조하지 않는다.


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tranche_rules import US_NAME_CAP  # noqa: E402


def _band(v, lo, hi):
    """lo 이하=0, hi 이상=100 사이 선형."""
    if v is None:
        return 0.0
    if v <= lo:
        return 0.0
    if v >= hi:
        return 100.0
    return (v - lo) / (hi - lo) * 100


def compute(holdings, totals, safety=None, fx=None, trades=None, orders=None, stats=None) -> dict:
    """holdings = build_app_data 종목 dict 리스트(value_krw·pnl_pct·stars·sector 필요)."""
    hs = [h for h in holdings if h.get("value_krw")]
    stock_total = sum(float(h["value_krw"]) for h in hs) or 1.0
    assets = float((totals or {}).get("assets_krw") or stock_total)
    cash = float((totals or {}).get("cash_krw") or 0) + float((totals or {}).get("cash_usd_krw") or 0)

    # ── 축별 원지표 ──
    by_w = sorted(hs, key=lambda h: -float(h["value_krw"]))
    top = by_w[0] if by_w else None
    top_w = float(top["value_krw"]) / stock_total * 100 if top else 0.0
    hhi = sum((float(h["value_krw"]) / stock_total * 100) ** 2 for h in hs)  # 0~10,000

    sec = {}
    for h in hs:
        sec[h.get("sector") or "기타"] = sec.get(h.get("sector") or "기타", 0) + float(h["value_krw"])
    top_sec, top_sec_v = max(sec.items(), key=lambda kv: kv[1]) if sec else ("—", 0)
    top_sec_w = top_sec_v / stock_total * 100

    usd_w = None   # fx 미배선 시 0으로 두면 "달러 노출 없음"이라는 거짓 안전 신호가 된다
    if fx:
        for b in fx.get("buckets", []):
            if b["currency"] == "USD":
                usd_w = float(b["weight"])
    low_star = [h for h in hs if (h.get("stars") or 5) <= 2]
    low_star_w = sum(float(h["value_krw"]) for h in low_star) / stock_total * 100
    losers = [h for h in hs if (h.get("pnl_pct") or 0) < -10]
    worst = min(hs, key=lambda h: h.get("pnl_pct") or 0) if hs else None
    cash_w = cash / assets * 100 if assets else 0.0

    axes = {
        # 25% 넘어가면 오르기 시작, 45%에서 만점
        "concentration": _band(top_w, 25, 45),
        # 60% 넘어가면 오르기 시작, 85%에서 만점 (roadmap 3-1: 71.9%가 의도된 것인지 열린 질문)
        # fx 미배선이면 None = 미측정 (0으로 채우지 않는다 — 8/22 "가드 없는 폴백은 침묵보다 나쁘다")
        "currency": _band(usd_w, 60, 85) if usd_w is not None else None,
        "theme": _band(top_sec_w, 30, 60),
        "low_star": _band(low_star_w, 0, 30),
        "drawdown": _band(len(losers) / len(hs) * 100 if hs else 0, 20, 70),
        # 현금은 적을수록 위험 — 방향을 뒤집는다 (15% 이상이면 0)
        "cash": 100 - _band(cash_w, 0, 15),
        "regime": 0.0,
        # 동조 축 — 비중으로 센 실효 종목수 대비 상관까지 본 실효 종목수가 얼마나 깎였나.
        # 30% 깎이면 0점, 80% 깎이면 만점. stats 미배선이면 None(0으로 채우지 않는다).
        "codependence": None,
    }
    enb_c = (stats or {}).get("effective_bets")
    enb_w = (stats or {}).get("effective_bets_weight_only")
    if enb_c and enb_w:
        axes["codependence"] = _band((1 - enb_c / enb_w) * 100, 30, 80)
    s = (safety or {})
    if s.get("halted") or s.get("status") == "freeze":
        axes["regime"] = 100.0   # 하드플로어 발동 = 글로벌 확산 전제
    elif (s.get("drawdown_pct") or 0) <= -25:
        axes["regime"] = 60.0
    elif (s.get("drawdown_pct") or 0) <= -15:
        axes["regime"] = 30.0

    # 미측정 축은 점수에서 빼고 **가중치 분모도 줄인다** (0점 처리하면 위험이 낮아 보인다)
    measured = [k for k in WEIGHTS if axes[k] is not None]
    wsum = sum(WEIGHTS[k] for k in measured) or 1
    score = sum(axes[k] * WEIGHTS[k] for k in measured) / wsum
    score = max(0, min(100, round(score)))
    unmeasured = [k for k in WEIGHTS if axes[k] is None]
    level = "높음" if score >= 60 else "보통" if score >= 35 else "낮음"

    # ── 인사이트 (규칙 기반 · 우리 룰 번호를 단다) ──
    ins = []
    def add(lv, cat, title, detail):
        ins.append({"level": lv, "category": cat, "title": title, "detail": detail})

    # d284 ⓓ(12/8 d201 25% 트림 대체) — 상한은 VOO 뺀 한 종목 18% · 넘으면 추가만 안 한다, 팔지 않는다
    named = next((h for h in by_w if h.get("ticker") != "VOO"), None)
    named_w = float(named["value_krw"]) / stock_total * 100 if named else 0.0
    if named and named_w > US_NAME_CAP * 100:
        add("warning", "concentration", "한 종목 상한 초과",
            f"{named['label']} {named_w:.1f}% > {US_NAME_CAP * 100:.0f}%(VOO 제외). 추가 매수 없음 — "
            f"팔지 않고 새 돈으로 희석한다(룰6 ⓸).")

    if usd_w >= 70:
        # [9/21 r2] 룰6 ⓶ — 통화 판정은 5년 %ile 밴드. 舊 문구는 1년 창만 인용했고(룰6 '1y 단독 인용 금지' 위반)
        #   8/30 룰6으로 이미 닫힌 'roadmap 3-1'을 열린 질문이라고 적고 있었다.
        win = ((fx or {}).get("percentile") or {}).get("windows", {})
        p5, p1 = (win.get("5y") or {}).get("percentile"), (win.get("1y") or {}).get("percentile")
        if p5 is not None:
            verdict = "저평가" if p5 < 30 else "고평가" if p5 > 70 else "중립"
            tail = f" · 원/달러 5년 {p5}%ile {verdict}"
            if p1 is not None and abs(p5 - p1) >= 30:
                tail += f"(1년 창 {p1}%ile은 결론이 뒤집혀 단독 인용 금지)"
            rule6 = "룰6 통화 판정 = 조정 근거 없음." if verdict == "중립" else f"룰6 통화 판정 = {verdict} — 조정 경로 검토."
        else:
            tail, rule6 = "", "룰6 통화 판정 = 5년 %ile 미측정."
        add("warning", "currency", "통화 쏠림 — 달러 편중",
            f"달러 자산 {usd_w:.1f}%{tail}. 환율 1% 변동 = 총자산 "
            f"{(fx or {}).get('sensitivity_1pct_krw', 0):+,}원. {rule6}")

    if fx and fx.get("attribution", {}).get("fx_krw", 0) < 0:
        a = fx["attribution"]
        if abs(a["fx_krw"]) > abs(a["price_krw"]) * 0.5:
            add("info", "currency", "환손익이 종목손익을 잠식 중",
                f"미국주 종목 기여 {a['price_krw']:+,}원인데 환 기여 {a['fx_krw']:+,}원 — "
                f"주가로 번 걸 환율이 되돌리고 있다(교차 {a['cross_krw']:+,}원).")

    if low_star:
        names = "·".join(h["label"] for h in low_star)
        low_tk = {h.get("ticker") for h in low_star}
        dead = ("폐기", "취소", "완료", "체결", "대체")
        n_ord = len([o for o in (orders or [])
                     if o.get("ticker") in low_tk
                     and not any(d in str(o.get("status") or "") for d in dead)])
        add("danger" if not n_ord else "warning", "low_star", "⭐2 이하 보유 — 액션 의무",
            f"{names} (비중 {low_star_w:.1f}%). 오더북 등록 {n_ord}건. "
            f"'관망'은 결정이 아니다 — 트림 오더 또는 기한부 홀드 중 하나여야 한다(8/2).")

    if enb_c and enb_w:
        lost = (1 - enb_c / enb_w) * 100
        add("warning" if lost >= 55 else "info", "codependence", "분산 착시 — 상관이 지운 종목 수",
            f"{len(hs)}종목 보유가 비중상 {enb_w}종목어치인데 **상관까지 보면 {enb_c}종목어치**"
            f"(분산의 {lost:.0f}%가 동조로 사라짐). 포트 변동성 {stats.get('portfolio_vol')}% "
            f"(상관 무시하면 {stats.get('weighted_vol')}%). 섹터 라벨이 아니라 실제 움직임 기준이다.")

    if losers:
        add("warning" if len(losers) >= 3 else "info", "drawdown", "하락 종목 점검",
            f"{len(losers)}개가 -10% 이하 (최대 {worst['label']} {worst.get('pnl_pct', 0):+.1f}%). "
            f"단기 손절선은 영구 폐기 — 룰2 3중조건(마진·FCF·순부채)으로만 트림을 판단한다.")

    if cash_w < 10:
        add("info", "cash", "현금 대응력",
            f"현금 비중 {cash_w:.1f}%. 분할 매수 회차가 와도 넣을 실탄이 얇다.")

    if trades and trades.get("sells"):
        r = trades["realized_krw"]
        add("positive" if r >= 0 else "warning", "realized", "실현손익 누계",
            f"매도 {trades['sells']}건 확정 {r:+,}원 · 승률 {trades.get('win_rate')}%. "
            f"평가손익과 별개 — 원장(trades.jsonl) 재생 기준.")

    if s.get("status") == "freeze" or s.get("halted"):
        add("danger", "regime", "하드플로어 발동 — 이번 회차 연기",
            f"{s.get('floor_note') or 'S&P500 폭풍 ≥70%ile'}. 국내·미국 트랙 모두 그 회차를 미룬다(리스크룰 1).")
    elif s.get("drawdown_pct") is not None:
        # ★[10/1 d223] 낙폭 사다리 폐기 → 원화 6개월 균등 분할. 상태 문구는 kr_track이 정본이다
        _kt = s.get("kr_track") or {}
        add("info", "regime", "룰1 국내 트랙 상태",
            f"고점대비 {s['drawdown_pct']:.1f}% (개시 문턱 {s.get('trigger_pct', -20):.0f}%) · "
            f"이번 회차 {int(s.get('allowed_krw') or 0):,}원. "
            f"{str(_kt.get('rule6_why') if s.get('rule6_block') else _kt.get('why') or '').replace('**', '')}")

    order = {"danger": 0, "warning": 1, "info": 2, "positive": 3}
    ins.sort(key=lambda x: order[x["level"]])

    return {
        "score": score, "level": level,
        "axes": [{"key": k, "label": {
            "concentration": "종목 집중", "codependence": "동조(상관)", "currency": "통화 쏠림",
            "theme": "테마 집중", "low_star": "⭐2 이하", "drawdown": "하락 종목",
            "cash": "현금 대응력", "regime": "시장 국면"}[k],
            "value": round(axes[k]) if axes[k] is not None else None, "weight": WEIGHTS[k],
            "contribution": round(axes[k] * WEIGHTS[k] / wsum, 1) if axes[k] is not None else None}
            for k in WEIGHTS],
        "facts": {
            "top": top["label"] if top else None, "top_weight": round(top_w, 1),
            "hhi": round(hhi), "top_sector": top_sec, "top_sector_weight": round(top_sec_w, 1),
            "usd_weight": round(usd_w, 1) if usd_w is not None else None, "low_star_weight": round(low_star_w, 1),
            "losers": len(losers), "holdings": len(hs), "cash_weight": round(cash_w, 1),
            "effective_bets": enb_c, "effective_bets_weight_only": enb_w,
            "portfolio_vol": (stats or {}).get("portfolio_vol"),
        },
        "insights": ins,
        "unmeasured": unmeasured,
        "disclaimer": "측정 전용 — 점수는 조합의 기울기를 보여줄 뿐, 매매 신호가 아니다.",
    }


def _load_data_js() -> dict:
    raw = open(DATA_JS, encoding="utf-8").read()
    return json.loads(raw[raw.index("{"):raw.rindex("}") + 1])


def main() -> int:
    ap = argparse.ArgumentParser(description="포트폴리오 리스크 게이지·인사이트 (측정 전용)")
    ap.add_argument("--json", action="store_true", help="기계 출력")
    args = ap.parse_args()
    try:
        d = _load_data_js()
    except Exception as e:
        print(f"❌ app/data.js를 읽지 못했습니다 ({e}) — build_app_data.py를 먼저 돌리세요.", file=sys.stderr)
        return 1

    fx = d.get("fx_exposure")
    if not fx:   # 아직 배선 전이거나 오프라인 빌드 — 여기서 직접 계산해 '0%'로 새지 않게 한다
        try:
            sys.path.insert(0, HERE)
            from fx_exposure import compute as fx_compute
            pf = json.load(open(os.path.join(HERE, "..", "portfolio.json"), encoding="utf-8"))
            t = d.get("totals") or {}
            fx = fx_compute(d.get("holdings") or [], float((d.get("fx") or {}).get("usdkrw") or 0),
                            t.get("cash_krw"), t.get("cash_usd"), pf.get("us_avg_fx_cost"))
        except Exception:
            fx = None
    stats = d.get("stats")
    if not stats or stats.get("status") != "live":
        try:
            from portfolio_stats import analyze as ps_analyze
            stats = ps_analyze(d.get("holdings") or [])
        except Exception:
            stats = None
    res = compute(d.get("holdings") or [], d.get("totals") or {}, d.get("safety") or {},
                  fx, d.get("trades"), (d.get("orders") or []), stats)
    res["as_of"] = dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0

    f = res["facts"]
    print(f"── 포트폴리오 리스크 {res['score']}/100 ({res['level']}) · {res['as_of']} ──")
    for a in sorted(res["axes"], key=lambda a: -(a["contribution"] if a["contribution"] is not None else -1)):
        if a["value"] is None:
            print(f"  {a['label']:<8} {'미측정':<12} (가중 {a['weight']}% → 분모에서 제외)")
            continue
        bar = "█" * int(a["value"] / 10) + "·" * (10 - int(a["value"] / 10))
        print(f"  {a['label']:<8} {bar} {a['value']:>3}  (가중 {a['weight']}% → 기여 {a['contribution']:>4.1f})")
    print(f"\n  최대 {f['top']} {f['top_weight']}% · 테마 {f['top_sector']} {f['top_sector_weight']}% · "
          f"달러 {f['usd_weight'] if f['usd_weight'] is not None else '미측정'}% · ⭐2이하 {f['low_star_weight']}% · 현금 {f['cash_weight']}%")
    if f.get("effective_bets"):
        print(f"  실효 분산 {f['effective_bets']}종목 (비중만 보면 {f['effective_bets_weight_only']}) · "
              f"포트 변동성 {f['portfolio_vol']}%")
    print(f"\n── 인사이트 {len(res['insights'])}건 ──")
    icon = {"danger": "🔴", "warning": "🟠", "info": "🔵", "positive": "🟢"}
    for i in res["insights"]:
        print(f"  {icon[i['level']]} {i['title']}\n     {i['detail']}")
    print(f"\n  {res['disclaimer']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
