#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
event_calendar.py — 통합 이벤트 캘린더 (실적 + 매크로) D-day 정렬.

보고서 §4 '지켜볼 것'을 하나의 D-day 뷰로. 두 소스를 병합:
  1) 실적 발표일 — earnings.py 재사용(Yahoo calendarEvents, 보유+워치 라이브).
  2) 매크로 이벤트 — data/app/macro_events.json 큐레이션(FOMC·CPI·금통위, macro-desk 검증).

폰 가용창(평일 17:30~20:50 / 주말 09:00~20:50 KST) 밖 이벤트는 kst_note로 플래그
→ 사전 조건부 룰·예약주문으로 베이킹해야 함(당일 밤 트리거 금지, 운영제약 영구룰).

사용:
  python3 event_calendar.py                 # 45일 이내 실적+매크로 (기본)
  python3 event_calendar.py --within 30
  python3 event_calendar.py --no-earnings   # 매크로만(네트워크 없이 빠르게)
  python3 event_calendar.py --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
MACRO = os.path.join(HERE, "..", "..", "..", "..", "data", "app", "macro_events.json")
OVERRIDES = os.path.join(HERE, "..", "..", "..", "..", "data", "app", "earnings_overrides.json")
KST = dt.timezone(dt.timedelta(hours=9))


def today_kst() -> dt.date:
    return dt.datetime.now(KST).date()


def us_dst(d: dt.date) -> bool:
    """美 서머타임 여부 — 3월 둘째 일요일 ~ 11월 첫째 일요일(2007~ 규칙).

    ★[12/6 v150] tzdata 없이 계산한다(윈도우 Python엔 zoneinfo DB가 없다).
    舊 macro_events.json은 KST 시각을 손으로 적어 겨울에도 여름 환산(FOMC 03:00)이 남았다 —
    12/9 FOMC를 '익일 03:00 KST'로 표기(정답 04:00 · EST).
    """
    m1 = dt.date(d.year, 3, 1)
    start = m1 + dt.timedelta(days=(6 - m1.weekday()) % 7 + 7)
    n1 = dt.date(d.year, 11, 1)
    end = n1 + dt.timedelta(days=(6 - n1.weekday()) % 7)
    return start <= d < end


def et_to_kst(date_s: str, et_time: str) -> str:
    """美 동부 현지 시각(HH:MM) → 'KST m/d HH:MM(美 HH:MM EDT|EST)'."""
    d = dt.date.fromisoformat(date_s)
    h, m = (int(x) for x in et_time.split(":"))
    dst = us_dst(d)
    k = dt.datetime.combine(d, dt.time(h, m)) + dt.timedelta(hours=13 if dst else 14)
    return f"KST {k.month}/{k.day} {k:%H:%M}(美 {et_time} {'EDT' if dst else 'EST'})"


def _selftest() -> int:
    cases = [("2026-12-09", "14:00", "KST 12/10 04:00"),   # 겨울 FOMC
             ("2026-10-28", "14:00", "KST 10/29 03:00"),   # 여름 FOMC
             ("2026-12-10", "08:30", "KST 12/10 22:30"),   # 겨울 CPI
             ("2026-08-12", "08:30", "KST 8/12 21:30"),    # 여름 CPI
             ("2026-03-08", "08:30", "KST 3/8 21:30"),     # DST 시작일(둘째 일요일)
             ("2026-11-01", "08:30", "KST 11/1 22:30")]    # DST 종료일(첫째 일요일)
    bad = [(c, et_to_kst(c[0], c[1])) for c in cases if not et_to_kst(c[0], c[1]).startswith(c[2])]
    for c, got in bad:
        print(f"FAIL {c} -> {got}")
    print("selftest", "PASS" if not bad else f"FAIL {len(bad)}/{len(cases)}")
    return 1 if bad else 0


def load_macro(today: dt.date) -> list[dict]:
    if not os.path.exists(MACRO):
        return []
    try:
        with open(MACRO, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    for e in data.get("events", []):
        try:
            d = dt.date.fromisoformat(e["date"])
        except (ValueError, KeyError):
            continue
        out.append({
            "date": e["date"], "days_until": (d - today).days,
            "kind": e.get("kind", "매크로"), "label": e.get("name", "?"),
            # et_time이 있으면 KST는 코드가 환산한다(서머타임 자동) — kst_note에 시각을 손으로 적지 말 것
            "note": " — ".join(x for x in ((et_to_kst(e["date"], e["et_time"]) if e.get("et_time") else ""),
                                            e.get("kst_note", "")) if x),
            "confidence": e.get("confidence", "미확인"),
            "type": "macro",
        })
    return out


def load_earnings(today: dt.date) -> list[dict]:
    """earnings.py의 crumb·fetch 로직 재사용. 실패(네트워크·crumb)해도 캘린더는 계속."""
    try:
        from consensus import _opener, get_crumb
        from earnings import fetch_earnings
    except ImportError:
        return []
    cfg_path = os.path.join(HERE, "..", "portfolio.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return []
    op = _opener()
    crumb = get_crumb(op)
    if not crumb:
        return []
    out = []
    for h in cfg["holdings"]["kr"] + cfg["holdings"]["us"] + cfg.get("watchlist", []):
        r = fetch_earnings(op, crumb, h["ticker"])
        nearest, days = None, None
        for d in r.get("earnings_dates", []):
            try:
                dd = dt.date.fromisoformat(d)
            except ValueError:
                continue
            delta = (dd - today).days
            if delta >= 0 and (days is None or delta < days):
                nearest, days = d, delta
        if nearest is not None:
            out.append({"date": nearest, "days_until": days, "kind": "실적",
                        "label": h["label"], "note": "", "confidence": "추정(Yahoo)",
                        "type": "earnings", "ticker": h["ticker"]})
    return apply_earnings_overrides(out, today)


def apply_earnings_overrides(rows: list[dict], today: dt.date) -> list[dict]:
    """[2026-07-26 신설] 회사 IR로 확정된 발표일로 Yahoo 추정치를 덮어쓴다.

    Yahoo calendarEvents는 국내 종목 발표일을 하루씩 어긋나게 주는 사례가 반복된다
    (실측: SK하이닉스 Yahoo 7/28 vs 공식 7/29·삼성전자 Yahoo 7/29 vs 공식 7/30).
    발표일이 하루 밀리면 폰창(17:30~20:50) 대응 계획이 통째로 어긋나므로 확정치를 우선한다.
    """
    try:
        with open(OVERRIDES, encoding="utf-8") as f:
            ov = {o["ticker"]: o for o in json.load(f).get("overrides", [])}
    except (OSError, ValueError, KeyError):
        return rows
    for r in rows:
        o = ov.get(r.get("ticker"))
        if not o:
            continue
        try:
            dd = dt.date.fromisoformat(o["date"])
        except (ValueError, KeyError):
            continue
        if (dd - today).days < 0:  # 지난 오버라이드는 무시(스테일 방지)
            continue
        r["date"], r["days_until"] = o["date"], (dd - today).days
        r["confidence"] = o.get("confidence", "확정")
        r["note"] = o.get("note", "")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="통합 이벤트 캘린더 (실적+매크로)")
    ap.add_argument("--within", type=int, default=45, help="N일 이내 (기본 45)")
    ap.add_argument("--no-earnings", action="store_true", help="실적 생략(매크로만)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="ET→KST 서머타임 환산 자가검증")
    args = ap.parse_args()
    if args.selftest:
        return _selftest()

    today = today_kst()
    events = load_macro(today)
    if not args.no_earnings:
        events += load_earnings(today)

    upcoming = sorted([e for e in events
                       if e["days_until"] is not None and 0 <= e["days_until"] <= args.within],
                      key=lambda e: e["days_until"])

    if args.json:
        print(json.dumps(upcoming, ensure_ascii=False, indent=2))
        return 0

    print(f"## 📅 다가오는 이벤트 캘린더 ({args.within}일 이내) — 기준 {today.isoformat()} KST\n")
    if not upcoming:
        print("- 해당 기간 내 이벤트 없음")
        return 0
    for e in upcoming:
        icon = {"FOMC": "🏦", "CPI": "📈", "BOK": "🇰🇷", "실적": "💵"}.get(e["kind"], "•")
        soon = " ⚡임박" if e["days_until"] <= 7 else ""
        conf = "" if e["confidence"] == "확정" else f" [{e['confidence']}]"
        line = f"- {icon} **D-{e['days_until']:<2}** {e['date']}  {e['label']}{conf}{soon}"
        print(line)
        if e["note"]:
            print(f"      └ {e['note']}")
    # 폰창 밖 = 사전 베이킹 필요한 것 요약
    baked = [e for e in upcoming if "폰창 밖" in e.get("note", "")]
    if baked:
        print(f"\n⚠️ 폰창 밖({len(baked)}) — 사전 조건부 룰·예약주문 필요: "
              + ", ".join(f"{e['label']}(D-{e['days_until']})" for e in baked))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
