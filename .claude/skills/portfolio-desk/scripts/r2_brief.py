"""보고서 세션 컨텍스트 브리프 — 복원 단계를 호출 1번으로. (읽기 전용)

★[2026-09-10 신설] 왜 필요한가 — 9/10 R2 실측.
  어제(9/9) 데스크 쪽을 절반으로 줄였는데(서브에이전트 2.77M → 1.37M) R2 합계는 -9%에 그쳤다.
  **메인 세션이 59턴 → 94턴으로 늘어 절감분을 도로 먹었다.** 턴마다 평균 23만 토큰을 다시 읽으므로
  메인의 턴 하나가 곧 비용이다. 늘어난 턴의 정체:
    · 직전 보고서 **전문** Read(2만 자) — 필요한 건 STATE SNAPSHOT뿐
    · tasks.json **전체** Read(3만 자) — 오더 43건 중 활성은 소수, 나머지는 종결 이력
    · stocks.json 5회 · master.md 4회 **반복** Read
  ⇒ 복원에 필요한 것만 한 화면으로 뽑는다. 원본 파일은 **수정할 때만** 해당 구간을 연다.

출력:
  ① 직전 보고서 STATE SNAPSHOT (전문 아님)
  ② tasks.json — 미완 할일(today/week/month) + **활성 오더만**(종결·폐기·체결 제외)
  ③ 보유 14 + 워치 — 별점·스코어·목표·매수존·트림 한 줄씩 (코멘트·이슈 이력 제외)

사용:
  python3 .claude/skills/portfolio-desk/scripts/r2_brief.py
  python3 .claude/skills/portfolio-desk/scripts/r2_brief.py --no-watch     # 워치 생략
  python3 .claude/skills/portfolio-desk/scripts/r2_brief.py --all-orders   # 종결 오더까지
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
REPORTS = os.path.join(ROOT, "docs", "reports")
TASKS = os.path.join(ROOT, "data", "app", "tasks.json")
STOCKS = os.path.join(ROOT, "data", "app", "stocks.json")

# 오더 status는 자유 서술이다 — 첫머리 표지로 종결을 가른다. 애매하면 **활성으로 남긴다**
# (활성을 종결로 오판해 숨기는 쪽이 반대보다 위험하다 — 8/2 '산문에만 있던 오더' 교훈).
# ★[2026-11-22 감사 A5] 舊 표지엔 ⛔·종결·⌛이 없어 'o-naver-1 ⛔ 폐기'·'o-hmc-d211-1029 종결'이 활성으로 떴다.
#   ⛔(철회·폐기)·종결·⌛(당일 주문 만료)·취소·철회·건너뜀·'⚠️ 체결됨'(취소 실패로 체결)을 **첫머리에서만** 더한다.
#   ⚠️ '만료'를 아무 데서나 잡으면 '🟡 미체결 만료 → 재등록 권고'처럼 살아 있는 카드까지 숨긴다(검증자 지적) — 첫머리 한정.
#   ⚠️ notify.py(_reregister·_orders_digest)가 이 정규식을 그대로 가져다 쓴다 — 한 벌로 유지.
CLOSED = re.compile(r"^\s*(✅|⚪|🟢|❌|⛔|⌛|체결|폐기|종결|취소|철회|건너뜀|확인 완료|\*\*체결|⚠️\s*체결됨)")

# ★[2026-11-22 감사 A5·C2] 보유 0주 종목의 매도·트림 카드 — 판 종목의 매도 오더가 '활성'으로 보이면 PM이 미결로 읽고
#   (r2_brief) 09:05 브리핑이 재등록을 푸시한다(notify._reregister). 보유 = portfolio.json holdings(분수 잔량도 보유 —
#   MU 0.02주는 보유). 증권 티커가 아닌 카드(^KS11 조건부 계획·KRW 환전·MULTI 기록·'MSFT/MU')는 판정 밖.
PORTFOLIO = os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "portfolio.json")
_SEC_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]*$")
_NON_SEC = {"KRW", "USD", "MULTI"}


def held_shares(portfolio=None):
    """portfolio.json holdings → {ticker: shares}. 읽기 실패 = None(판정 불가 — 호출자는 아무것도 숨기지 않는다)."""
    try:
        p = portfolio if portfolio is not None else json.load(open(PORTFOLIO, encoding="utf-8"))
        out = {}
        for grp in (p.get("holdings") or {}).values():
            for h in grp or []:
                tk = str(h.get("ticker") or "").strip()
                if tk:
                    out[tk] = out.get(tk, 0) + float(h.get("shares") or 0)
        return out
    except Exception:  # noqa: BLE001
        return None


def is_sell_order(o):
    act = str(o.get("action") or "")
    return any(k in act for k in ("매도", "트림", "익절")) and "매수" not in act


def zero_share_sell(o, held):
    """보유 0주 종목에 걸린 매도·트림 카드인가. held=None(판정 불가)이면 False — 숨기지 않는다."""
    if held is None or not is_sell_order(o):
        return False
    tk = str(o.get("ticker") or "").strip()
    if not _SEC_TICKER.match(tk) or tk in _NON_SEC:
        return False
    return float(held.get(tk) or 0) <= 0


TRADES = os.path.join(ROOT, "data", "app", "trades.jsonl")


def ledger_sell(o, path=None):
    """★[2026-11-25 감사 A5] 보유 0주 매도 카드의 **체결 사실** — 체결 원장(trades.jsonl)에서 그 티커의 매도 행 중
    카드 날짜 이후 가장 늦은 것. 반환 = 'YYYY-MM-DD 매도 N주 @가격' | ''(없음·읽기 실패).
    舊엔 11/20 두산로보 47,400 체결(원장 :316)이 카드에선 '계획'으로 남아 PM이 미결로 읽었다 — 카드 status는
    사람이 고치지만, 브리프는 원장 사실을 옆에 붙여 '체결됨'으로 읽히게 한다(룰5 실행 후 검토 입력)."""
    tk = str(o.get("ticker") or "").strip()
    since = str(o.get("date") or "")[:10]
    best = None
    try:
        with open(path or TRADES, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln.startswith("{"):
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if r.get("ticker") != tk or r.get("side") != "sell":
                    continue
                d = str(r.get("date") or "")[:10]
                if since and d < since:
                    continue
                if best is None or d >= best[0]:
                    best = (d, r)
    except OSError:
        return ""
    if not best:
        return ""
    d, r = best
    sh, px = r.get("shares"), r.get("price")
    sh_s = f"{sh:g}" if isinstance(sh, (int, float)) else "?"
    px_s = f"{px:,.0f}" if isinstance(px, (int, float)) and px >= 1000 else f"{px}"
    return f"{d} 매도 {sh_s}주 @{px_s}"


def report_ver(s):
    """'docs/reports/report_v142_2026-11-23.md' · 'v142' → 142. 못 읽으면 None."""
    m = re.search(r"(?:report_)?v(\d+)", str(s or ""))
    return int(m.group(1)) if m else None


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    s = s.replace("**", "")
    return s if len(s) <= n else s[: n - 1] + "…"


def latest_report():
    best = None
    for p in glob.glob(os.path.join(REPORTS, "report_v*.md")):
        m = re.match(r"report_v(\d+)(?:\.(\d+))?_(\d{4}-\d{2}-\d{2})\.md$", os.path.basename(p))
        if not m:
            continue  # _night 등 부록 제외
        key = (int(m.group(1)), int(m.group(2) or 0))
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


def snapshot_block(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    start = next((i for i, l in enumerate(lines) if "STATE SNAPSHOT" in l and l.lstrip().startswith("[")), None)
    if start is None:
        start = next((i for i, l in enumerate(lines) if "STATE SNAPSHOT" in l), None)
    if start is None:
        return None
    out = []
    for l in lines[start:]:
        if l.startswith("*투자 자문 아님"):
            break
        out.append(l)
    return "\n".join(out).rstrip()


def split_orders(orders, held, all_orders=False):
    """오더 → (활성, 종결 대기(보유 0주 매도·트림), 숨김 수). ★[2026-11-22 감사 A5]"""
    act, zero = [], []
    for o in orders:
        if not all_orders and CLOSED.match(str(o.get("status", ""))):
            continue
        if not all_orders and zero_share_sell(o, held):
            zero.append(o)
            continue
        act.append(o)
    return act, zero


def freshness_line(t, rp, sync=None):
    """★[2026-11-22 감사 D5] 할 일·오더의 as-of를 머리에 박는다 — 낡은 로컬 목록이 '오늘 할 일'로 읽히지 않게.

    t = tasks.json · rp = 최신 보고서 경로(로컬) · sync = git_sync.status()(읽기 전용 · 없으면 None).
    반환 = 경고 줄 목록(빈 목록 = 신선)."""
    out = []
    src_v = report_ver((t or {}).get("source_report"))
    loc_v = report_ver(os.path.basename(rp)) if rp else None
    org_v = (sync or {}).get("origin_latest")
    newest = max([v for v in (loc_v, org_v) if isinstance(v, int)] or [0]) or None
    if src_v and newest and src_v < newest:
        out.append(f"⚠️ 낡은 목록 — tasks.json은 v{src_v} 기준인데 최신 보고서는 v{newest}다(할 일·오더를 그대로 집행하지 말 것)")
    if isinstance(org_v, int) and isinstance(loc_v, int) and org_v > loc_v:
        out.append(f"⚠️ 로컬 체크아웃 뒤처짐 — origin/main 보고서 v{org_v} > 로컬 v{loc_v} "
                   f"(python3 .claude/skills/portfolio-desk/scripts/git_sync.py --ff-only)")
    if sync and (sync.get("behind") or 0) > 0 and not out:
        out.append(f"⚠️ 로컬 체크아웃이 origin/main보다 {sync['behind']}커밋 뒤 — git_sync.py --ff-only")
    return out


def _git_status():
    try:
        import git_sync as _GS
        return _GS.status(ROOT)
    except Exception:  # noqa: BLE001
        return None


def selftest():
    """★[2026-11-22 감사 A5·D5] 오프라인 픽스처 — 종결 표지·보유 0주 매도·as-of 경고."""
    fails = []

    def chk(ok, msg):
        print(("PASS " if ok else "FAIL ") + msg)
        if not ok:
            fails.append(msg)
    pf = {"holdings": {"kr": [{"ticker": "005930.KS", "shares": 4}],
                       "us": [{"ticker": "MU", "shares": 0.020001}, {"ticker": "NVDA", "shares": 5.45}]}}
    held = held_shares(pf)
    orders = [
        {"id": "o-naver-1", "ticker": "035420.KS", "action": "매수", "status": "⛔ 폐기 · ✅ 토스 취소 확인"},
        {"id": "o-hmc-d211", "ticker": "005380.KS", "action": "매도 지정가(조건부)", "status": "종결"},
        {"id": "o-googl-trim", "ticker": "GOOGL", "action": "매도", "status": "⌛ 11/20 당일 주문 미체결 만료"},
        {"id": "o-voo-fill", "ticker": "VOO", "action": "매수", "status": "⚠️ 체결됨(취소 실패) — 원장 기록"},
        {"id": "o-drb-live", "ticker": "454910.KS", "action": "매도", "status": "계획 — 11/20 09:00 지정가"},
        {"id": "o-mu-trim", "ticker": "MU", "action": "트림(소수점)", "status": "계획"},
        {"id": "o-kr-plan", "ticker": "^KS11", "action": "매도(조건부 계획)", "status": "⏳대기 — 코스피 7,747 필요"},
        {"id": "o-renew", "ticker": "NVDA", "action": "트림", "status": "🟡 미체결 만료 → 재등록 권고"},
        {"id": "o-gev", "ticker": "GEV", "action": "매수", "status": "계획 — 미체결이면 재주문"},
    ]
    act, zero = split_orders(orders, held)
    ids = {o["id"] for o in act}
    zids = {o["id"] for o in zero}
    chk("o-naver-1" not in ids, "⛔ 폐기 = 종결(활성에서 숨김)")
    chk("o-hmc-d211" not in ids, "'종결' = 종결")
    chk("o-googl-trim" not in ids, "⌛ 당일 주문 만료 = 종결")
    chk("o-voo-fill" not in ids, "'⚠️ 체결됨' = 체결(종결)")
    chk("o-drb-live" in zids and "o-drb-live" not in ids, "보유 0주 종목(두산로보) 매도 = 종결 대기(활성 아님)")
    chk("o-mu-trim" in ids, "MU 0.02주 = 보유 → 트림 카드는 활성 유지")
    chk("o-kr-plan" in ids, "^KS11 조건부 계획 = 증권 티커 아님 → 활성 유지")
    chk("o-renew" in ids, "'🟡 미체결 만료 → 재등록 권고' = 활성 유지(만료는 첫머리 표지만)")
    chk("o-gev" in ids, "'미체결이면 재주문'의 '체결'은 종결이 아니다(11/19 위양성 선례)")
    # ★[2026-11-25 감사 A5] 보유 0주 매도 카드 = 원장 체결 사실을 붙인다(카드가 '계획'이어도 체결로 읽히게)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tp = os.path.join(td, "trades.jsonl")
        with open(tp, "w", encoding="utf-8") as f:
            rows = [{"date": "2026-05-12", "ticker": "454910.KS", "side": "buy", "shares": 1.0, "price": 100000.0},
                    {"date": "2026-08-20", "ticker": "454910.KS", "side": "sell", "shares": 1.0, "price": 78000.0},
                    {"date": "2026-11-20", "ticker": "454910.KS", "side": "sell", "shares": 1.0, "price": 47400.0}]
            f.write("\n".join(["// 주석 줄"] + [json.dumps(r) for r in rows]) + "\n")
        drb = {"ticker": "454910.KS", "date": "2026-11-19", "action": "매도"}
        chk(ledger_sell(drb, tp) == "2026-11-20 매도 1주 @47,400", "0주 매도 카드 → 원장 체결 '2026-11-20 매도 1주 @47,400'")
        chk(ledger_sell({**drb, "date": "2026-11-21"}, tp) == "", "카드 날짜 이후 매도가 없으면 빈 값(옛 체결을 붙이지 않는다)")
        chk(ledger_sell({**drb, "ticker": "005380.KS"}, tp) == "", "다른 티커 = 빈 값")
        chk(ledger_sell(drb, os.path.join(td, "없음.jsonl")) == "", "원장 읽기 실패 = 빈 값(예외 없음)")
    act2, zero2 = split_orders(orders, None)
    chk(not zero2 and "o-drb-live" in {o["id"] for o in act2}, "보유 판정 불가(None) = 아무것도 숨기지 않는다")
    w = freshness_line({"source_report": "docs/reports/report_v140_2026-11-19.md"},
                       "docs/reports/report_v141_2026-11-20.md", {"origin_latest": 142, "behind": 3})
    chk(any("v140" in x and "v142" in x for x in w), "tasks v140 < 최신 v142 = 낡은 목록 경고")
    chk(any("뒤처짐" in x for x in w), "origin v142 > 로컬 v141 = 체크아웃 뒤처짐 경고")
    w2 = freshness_line({"source_report": "docs/reports/report_v142_2026-11-23.md"},
                        "docs/reports/report_v142_2026-11-23.md", {"origin_latest": 142, "behind": 0})
    chk(not w2, "같은 버전 = 경고 없음")
    print("SELFTEST " + ("PASS" if not fails else f"FAIL ({len(fails)})"))
    return 0 if not fails else 1


def main():
    ap = argparse.ArgumentParser(description="보고서 세션 컨텍스트 브리프(읽기 전용)")
    ap.add_argument("--no-watch", action="store_true", help="워치리스트 생략")
    ap.add_argument("--all-orders", action="store_true", help="종결 오더까지 출력")
    ap.add_argument("--selftest", action="store_true", help="오프라인 자가검증(종결 표지·보유 0주 매도·as-of)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()

    # ★[9/22 정훈 지시] 보고서 전 선행 작업 — 맨 위에 둔다. 아래 ①②③에 묻히면 안 읽힌다.
    try:
        pre = [x for x in (json.load(open(TASKS, encoding="utf-8")).get("pre_report") or [])
               if not x.get("done")]
    except Exception:
        pre = []
    if pre:
        print("=" * 72)
        print(f"🔔 보고서 전 선행 작업 {len(pre)}건 — 정훈에게 **'이거 먼저 해야 됩니다'**로 먼저 알리고 처리")
        print("   (무인 루틴이면 물어볼 사람이 없다 → 처리하고 결과를 보고서에 적는다. 끝내면 tasks.json pre_report done=true)")
        print("=" * 72)
        for x in pre:
            print(f"   - {x.get('id')} ({x.get('added')}): {_clip(x.get('text'), 200)}")
            if x.get("how"):
                print(f"       방법: {_clip(x.get('how'), 160)}")
        print()

    # ★[10/12] 마감 대사(close_reconcile — 스케줄러 16:10·20:10 자동)의 확정치. 보고서는 이 값을 쓴다 —
    #   "마감 후 대사" 할 일을 새로 만들지 않는다(요청해야 도는 대사는 대사가 아니다).
    try:
        import close_reconcile as _CR
        _o = _CR._load(_CR.RECON)
        if _o:
            print("⓪ " + _CR.line(_o) + "\n")
    except Exception as _e:  # noqa: BLE001
        print(f"⓪ 마감 대사 기록 읽기 실패: {_e}\n")

    rp = latest_report()
    print("=" * 72)
    print(f"① 직전 보고서: {os.path.relpath(rp, ROOT) if rp else '없음'}")
    print("=" * 72)
    snap = snapshot_block(rp) if rp else None
    print(snap or "⚠️ STATE SNAPSHOT 블록을 못 찾음 — 보고서 끝부분을 직접 열 것")

    try:
        t = json.load(open(TASKS, encoding="utf-8"))
    except Exception as e:
        t = None
        print(f"\n⚠️ tasks.json 읽기 실패: {e}")
    if t:
        print("\n" + "=" * 72)
        print(f"② tasks.json (updated {t.get('updated')} · as_of {t.get('as_of')} · 원천 {t.get('source_report')})")
        print("=" * 72)
        for w in freshness_line(t, rp, _git_status()):
            print(w)
        if t.get("today_note"):
            print("메모:", _clip(t["today_note"], 220))
        for bucket, items in (t.get("tasks") or {}).items():
            open_items = [x for x in items if not x.get("done")]
            print(f"[{bucket}] 미완 {len(open_items)}/{len(items)}")
            for x in open_items:
                print(f"   - {x.get('id')}: {_clip(x.get('text'), 150)}")
        orders = t.get("orders") or []
        held = held_shares()
        act, zero = split_orders(orders, held, a.all_orders)
        print(f"[orders] {'전체' if a.all_orders else '활성'} {len(act)}/{len(orders)}건"
              f"{'' if a.all_orders else ' (종결·체결·폐기 숨김 — --all-orders)'}"
              f"{' · ⚠️ 보유 판정 불가(portfolio.json) — 0주 매도도 활성에 남김' if held is None else ''}")
        if zero:
            # ★[2026-11-22 감사 A5] 판 종목의 매도 카드 = 집행 대상이 아니라 **카드 정리 대상**(status를 체결·종결로 기록)
            print(f"[orders] 종결 대기(보유 0주) {len(zero)}건 — 매도할 주식이 없다. 체결 원장(trades.jsonl) 확인 후 status 정리:")
            for o in zero:
                fill = ledger_sell(o)
                print(f"   - {o.get('id')} | {o.get('ticker')} {o.get('action')} | 상태: {_clip(o.get('status'), 80)}"
                      + (f" | ✅ 원장 체결 {fill} → status '✅ 체결'로 정리" if fill else " | 원장에 매도 없음 → 종결 사유 확인"))
        for o in act:
            px = o.get("price")
            qty = o.get("shares")
            amt = o.get("amount_krw")
            spec = " · ".join(str(v) for v in (f"@{px}" if px not in (None, "") else None,
                                               (f"{qty}주" if isinstance(qty, (int, float)) else _clip(qty, 30))
                                               if qty not in (None, "") else None,
                                               f"{amt:,}원" if isinstance(amt, (int, float)) else None) if v)
            print(f"   - {o.get('id')} | {o.get('ticker')} {o.get('action')} {spec} | {o.get('date')}")
            print(f"       상태: {_clip(o.get('status'), 140)}")

    try:
        s = json.load(open(STOCKS, encoding="utf-8"))
    except Exception as e:
        s = None
        print(f"\n⚠️ stocks.json 읽기 실패: {e}")
    if s:
        print("\n" + "=" * 72)
        print(f"③ 종목 등급 (stocks.json as_of {s.get('as_of')}) — 별점·스코어·목표·매수존·트림")
        print("=" * 72)
        for tk, e in (s.get("stocks") or {}).items():
            print(f"{tk:10s} ⭐{e.get('stars')} {e.get('score')} [{e.get('outlook','')}] 목표 {_clip(e.get('target'), 48)}")
            print(f"{'':10s} 매수존 {_clip(e.get('buy_zone'), 110)}")
            print(f"{'':10s} 트림 {_clip(e.get('trim'), 110)}")
        if not a.no_watch:
            wl = s.get("watchlist") or {}
            print(f"-- 워치 {len(wl)}")
            for tk, e in wl.items():
                print(f"{tk:10s} ⭐{e.get('stars')} {e.get('score')} {_clip(e.get('label'), 14)} "
                      f"목표 {_clip(e.get('target'), 40)} · 가격 {e.get('price')}")

    print("\n※ 원본 파일은 **수정할 때만** 해당 구간을 연다(offset/limit·Grep). 같은 파일 재독 금지.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
