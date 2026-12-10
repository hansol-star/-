#!/usr/bin/env python3
"""장부 관리인 — 이미 있는 도구의 결과로 신호등을 만든다. 주문·룰을 바꾸지 않는다.

  python desk_v2.py light            # 종목별 신호등 (AI 호출 없음)
  python desk_v2.py cards            # 보유 카드: 산 이유 + 깨지는 조건
  python desk_v2.py mirror           # 내 매수 거울: 내려가는 중에 산 것 vs 아닌 것
  python desk_v2.py weekly [--save]  # 주간 한 쪽 (--save = docs/weekly/에 저장)
  python desk_v2.py push [--dry-run] # 상태가 바뀐 것만 카톡 (close_reconcile이 16:10·20:10에 부른다)
  python desk_v2.py --selftest

설계 = docs/research/system_redesign_2026-12-11.md · 장치 = docs/research/idea_catalog_2026-12-11.md
"""
import argparse
import csv
import datetime as dt
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
APP = os.path.join(ROOT, "data", "app")

RED, YELLOW, GREEN = "🔴", "🟡", "🟢"
WORD = {RED: "행동", YELLOW: "지켜봄", GREEN: "이상 없음"}
STALE_DAYS = 3
STATE = os.path.join(ROOT, "data", "logs", "desk_light_state.json")


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _app(name):
    return _load(os.path.join(APP, name + ".json"))


def _today():
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()


def _date(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def _holdings():
    p = _load(os.path.join(HERE, "..", "portfolio.json"), {})
    h = p.get("holdings", {})
    return [x for region in ("kr", "us") for x in h.get(region, [])]


def _events(within=14):
    """event_calendar.py 결과. 실패하면 None (= '일정 없음'과 구분)."""
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "event_calendar.py"), "--within", str(within), "--json"],
                           capture_output=True, text=True, encoding="utf-8", timeout=180,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _performance():
    """지금 시점 성과(performance.py --json · 파일은 안 바꾼다). 실패하면 저장된 값 — 기간이 같이 찍힌다."""
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "performance.py"), "--from", "2026-06-15", "--json"],
                           capture_output=True, text=True, encoding="utf-8", timeout=180,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return json.loads(r.stdout[r.stdout.index("{"):])
    except (OSError, ValueError, subprocess.SubprocessError):
        return _app("performance")


def _run_json(script, *args):
    """다른 도구를 조회 모드로 부른다. 실패하면 None."""
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, text=True,
                           encoding="utf-8", timeout=60, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        return json.loads(r.stdout[r.stdout.index("{"):])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _quote(ticker):
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        from market_data import fetch_quote
        return (fetch_quote(ticker) or {}).get("price")
    except Exception:  # 시세 실패는 캐시 판정을 그대로 둔다
        return None


def _live_exits():
    """정리 기준을 지금 계산한다. -20% 재점검은 실시세로 다시 본다(일봉 캐시는 낡을 수 있다)."""
    d = _run_json("exit_rules.py", "--json") or _app("exit_rules")
    for r in (d or {}).get("rows", []):
        if r.get("cost") and r.get("count") is not None:
            price = _quote(r["ticker"])
            if price:
                r["review"] = price / r["cost"] - 1 <= -0.2
    return d or {}


def _live_filings():
    return _run_json("edgar_search.py", "--events", "--days", "30", "--json") or _app("edgar_events") or {}


def account_rows(us, today, dca_done):
    """계좌 차원 신호: 하드플로어 · 미국 매수 회차 · 룰9 VOO 월 적립. us = tranche_rules.us_track() 결과."""
    rows = []
    if us is None or us.get("floor_unknown"):
        rows.append(("하드플로어", YELLOW, ["판정 못 함"]))
    elif us.get("halted"):
        rows.append(("하드플로어", YELLOW, ["켜짐 — 미국 시장이 거칠어 이번 회차 매수 연기"]))
    else:
        rows.append(("하드플로어", GREEN, []))
    status = (us or {}).get("status")
    if status in ("due", "zone_open", "partial"):
        rows.append(("미국 매수 회차", RED, [f"지금 살 차례 — 한도 ${us.get('allowed_usd') or 0:,.0f} (자동 매수 아님)"]))
    elif status == "deferred":
        rows.append(("미국 매수 회차", YELLOW, [f"차례가 왔지만 연기 중 — ${us.get('per_tranche_usd') or 0:,.0f}"]))
    elif status in (None, "error"):
        rows.append(("미국 매수 회차", RED, ["판정 실패 — 원장 확인 필요"]))
    else:
        rows.append(("미국 매수 회차", GREEN, []))
    if today.day >= 20 and not dca_done:
        rows.append(("VOO 월 적립", YELLOW, ["이번 달 매수 기록 없음"]))
    else:
        rows.append(("VOO 월 적립", GREEN, []))
    return rows


def _us_track():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import tranche_rules
        return tranche_rules.us_track()
    except Exception:  # 실패는 account_rows가 '판정 실패'로 보인다
        return None


def _dca_done(today):
    """이번 달 VOO를 샀거나, 건너뛴 사유를 오더북에 남겼는가."""
    month = today.strftime("%Y-%m")
    if any(str(o.get("id", "")).startswith(f"ord-voo-dca-{month}") for o in (_app("tasks") or {}).get("orders", [])):
        return True
    try:
        with open(os.path.join(APP, "trades.jsonl"), encoding="utf-8") as f:
            for line in f:
                if line.startswith("{"):
                    t = json.loads(line)
                    if t.get("ticker") == "VOO" and t.get("side") == "buy" and str(t.get("date", "")).startswith(month):
                        return True
    except (OSError, ValueError):
        return False
    return False


def watchdog(now=None, send=None):
    """신호등이 4일 넘게 성공하지 못했으면 하루 한 번 알린다(price_watch가 부른다)."""
    now = now or dt.datetime.now().timestamp()
    try:
        age = now - os.path.getmtime(STATE)
    except OSError:
        return False
    if age < 96 * 3600:
        return False
    mark = STATE + ".warned"
    if os.path.exists(mark) and now - os.path.getmtime(mark) < 23 * 3600:
        return False
    if send is None:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import notify
        send = notify.send
    if send(f"⚠️ 신호등 점검이 {int(age // 86400)}일째 안 돌았습니다. 조용한 게 정상이라는 뜻이 아닙니다 — Claude에게 확인시켜 주세요.") != 0:
        return False
    with open(mark, "w", encoding="utf-8") as f:
        f.write("sent")
    return True


def hold_extensions(history):
    """[(ticker, expires), ...] (오래된 것부터) → {ticker: 홀드 기한을 새로 잡은 횟수}."""
    seen = {}
    for ticker, expires in history:
        lst = seen.setdefault(ticker, [])
        if expires and (not lst or expires > lst[-1]):
            lst.append(expires)
    return {t: len(v) - 1 for t, v in seen.items() if v}


def _hold_history():
    """git에 남은 tasks.json 이력에서 홀드 기한을 읽는다."""
    try:
        revs = subprocess.run(["git", "log", "--reverse", "--format=%H", "--", "data/app/tasks.json"],
                              cwd=ROOT, capture_output=True, text=True, timeout=60).stdout.split()
        query = "".join(f"{r}:data/app/tasks.json\n" for r in revs)
        out = subprocess.run(["git", "cat-file", "--batch"], cwd=ROOT, input=query.encode(),
                             capture_output=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    hist, i = [], 0
    while i < len(out):
        j = out.find(b"\n", i)
        if j < 0:
            break
        head = out[i:j].split()
        if len(head) != 3:          # "<rev> missing"
            i = j + 1
            continue
        size = int(head[2])
        blob = out[j + 1:j + 1 + size]
        i = j + 2 + size
        try:
            orders = json.loads(blob.decode("utf-8")).get("orders", [])
        except (ValueError, AttributeError):
            continue
        for o in orders:
            if "홀드" in str(o.get("action", "")) and o.get("ticker") and o.get("expires"):
                hist.append((o["ticker"], str(o["expires"])[:10]))
    return hist


def judge(ticker, today, card, exit_row, filings, orders, events, extensions):
    """한 종목의 (색, 이유 목록). 순수 함수 — 파일을 읽지 않는다."""
    red, yellow = [], []
    checks = [b["check"] for b in card.get("breaks", [])]
    if "rule8" in checks:
        if exit_row is None or exit_row.get("count") is None:
            yellow.append("정리 기준 판정 없음")
        elif exit_row["count"] >= 2:
            red.append(f"정리 기준 {exit_row['count']}/3 — 매도 검토 대상")
        elif exit_row["count"] == 1:
            yellow.append("정리 기준 1/3")
    ack = card.get("ack") or {}
    acked_on = _date(ack.get("date"))
    if exit_row and exit_row.get("review") and not (acked_on and ack.get("rule8") == exit_row.get("count")):
        yellow.append("매수가 대비 -20% 넘음 (자동 매도 아님)")

    watched = set()
    for c in checks:
        if c.startswith("8k:"):
            watched.update(c[3:].split(","))
    for ev in filings:
        d = _date(ev.get("date"))
        if not d or (today - d).days > 7:
            continue
        codes = {i.get("code") for i in ev.get("items", [])}
        if codes & watched:
            red.append(f"{d:%m/%d} 깨지는 조건 공시 ({', '.join(sorted(codes & watched))})")
        elif ev.get("severity") == "critical" and not (acked_on and d <= acked_on):
            yellow.append(f"{d:%m/%d} 중요 공시 — 읽어볼 것")

    for o in orders:
        if o.get("ticker") != ticker or "홀드" not in str(o.get("action", "")):
            continue
        if str(o.get("status", "")).startswith("⚪"):
            continue
        d = _date(o.get("expires"))
        if not d:
            continue
        left = (d - today).days
        if left < 0:
            red.append(f"홀드 기한 {d:%m/%d} 지남 — 결정 필요")
        elif left <= 7:
            yellow.append(f"홀드 기한 {left}일 남음")

    for e in events or []:
        if e.get("ticker") == ticker and e.get("type") == "earnings" and 0 <= e.get("days_until", 99) <= 7:
            yellow.append(f"실적 발표 {e['days_until']}일 뒤")

    if extensions >= 2 and (red or yellow):
        yellow.append(f"홀드를 {extensions}번 미뤘음")

    color = RED if red else YELLOW if yellow else GREEN
    return color, red + yellow


def holes(today, events, history, exits, edgar):
    """지금 못 보고 있는 것."""
    out = []
    for value, limit, label in [
            (exits.get("date"), STALE_DAYS, "정리 기준 판정"),
            ((_app("order_check") or {}).get("checked_at"), STALE_DAYS, "토스 주문 점검"),
            ((_app("eps_revisions") or {}).get("updated"), STALE_DAYS + 1, "이익전망"),
            ((_app("financials") or {}).get("updated"), 10, "재무제표"),
            (edgar.get("as_of") or edgar.get("updated"), STALE_DAYS, "미국 공시")]:
        d = _date(value)
        if not d:
            out.append(f"{label}: 자료 없음")
        elif (today - d).days > limit:
            out.append(f"{label}: {d:%m/%d} 이후 갱신 안 됨")
    held = {h["ticker"] for h in _holdings()}
    for x in edgar.get("events", []):
        if x.get("error") and x.get("ticker") in held:
            out.append(f"{x.get('ticker')} 공시 수집 실패")
    for r in exits.get("rows", []):
        if r.get("ticker") in held and any(v is None for v in (r.get("conds") or {}).values()):
            out.append(f"{r['ticker']}: 정리 기준 일부를 계산할 자료가 없음")
    carded = set((_app("cards") or {}).get("cards", {}))
    for t in sorted(held - carded):
        out.append(f"{t}: 카드가 없음")
    if events is None:
        out.append("일정표를 못 불러옴")
    if history is None:
        out.append("홀드 연기 이력을 못 읽음")
    return out


def lights(today=None):
    today = today or _today()
    cards = (_app("cards") or {}).get("cards", {})
    exit_data, edgar = _live_exits(), _live_filings()
    exits = {r["ticker"]: r for r in exit_data.get("rows", [])}
    filings = {x.get("ticker"): x.get("events") or [] for x in edgar.get("events", [])}
    orders = (_app("tasks") or {}).get("orders", [])
    events = _events()
    history = _hold_history()
    ext = hold_extensions(history or [])
    rows = []
    for h in _holdings():
        t = h["ticker"]
        color, why = judge(t, today, cards.get(t, {}), exits.get(t), filings.get(t, []), orders, events, ext.get(t, 0))
        rows.append((t, color, why))
    rows += account_rows(_us_track(), today, _dca_done(today))
    rows.sort(key=lambda r: [RED, YELLOW, GREEN].index(r[1]))
    account = []
    oc = _app("order_check") or {}
    if (oc.get("counts") or {}).get("red"):
        account += [f"{RED} 토스 주문: {f['msg']}" for f in oc.get("findings", []) if f.get("level") == "red"]
    return rows, account, holes(today, events, history, exit_data, edgar), events


def render_light(rows, account, gaps):
    out = list(account)
    for t, color, why in rows:
        out.append(f"{color} {t} {WORD[color]}" + (f" — {' · '.join(why)}" if why else ""))
    out.append("")
    out.append("못 보고 있는 것: " + ("없음" if not gaps else " / ".join(gaps)))
    return "\n".join(out)


def render_cards():
    cards = (_app("cards") or {}).get("cards", {})
    out = []
    for h in _holdings():
        c = cards.get(h["ticker"])
        if not c:
            out.append(f"## {h['ticker']}\n(카드 없음)")
            continue
        out.append(f"## {h['ticker']}" + ("" if c.get("confirmed") else "  (초안 — 확인 필요)"))
        out.append(f"산 이유: {c['why']}")
        if c.get("breaks"):
            out.append("이러면 다시 본다:")
            out += [f"- {b['text']}" + (" (사람이 판단)" if b["check"] == "human" else " (자동 확인)") for b in c["breaks"]]
        else:
            out.append("깨지는 조건 없음 (지수)")
        out.append("")
    return "\n".join(out)


def _closes(ticker):
    path = os.path.join(ROOT, "data", "history", ticker + ".csv")
    try:
        with open(path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return []
    out = []
    for r in rows:
        low = {k.lower(): v for k, v in r.items() if k}
        try:
            out.append((low["date"][:10], float(low["close"])))
        except (KeyError, ValueError):
            continue
    return out


def classify_buy(closes, date, price, now):
    """매수 직전 20거래일 흐름과 지금까지 성적. closes = [(date, close)] 오름차순. 자료가 부족하면 None."""
    before = [c for d, c in closes if d < date]
    if len(before) < 21 or not price or not now:
        return None
    trend = before[-1] / before[-21] - 1
    return ("falling" if trend <= -0.05 else "other"), now / price - 1


def group_stats(items):
    """items = [(수익률, 매수금액 원)] → 건수·중간값·금액 손익."""
    rets = sorted(r for r, _ in items)
    invested = sum(k for _, k in items)
    krw = sum(r * k for r, k in items)
    return {"n": len(items), "wins": sum(r > 0 for r in rets), "median": rets[len(rets) // 2] if rets else None,
            "invested": invested, "krw": krw}


def _now_price(ticker, closes, today):
    """(가격, 기준일). 캐시가 4일 넘게 낡았으면(판 종목은 수집이 멈춘다) 실시세를 받는다."""
    if closes and (today - _date(closes[-1][0])).days <= 4:
        return closes[-1][1], closes[-1][0]
    sys.path.insert(0, HERE)
    try:
        from market_data import fetch_quote
        q = fetch_quote(ticker) or {}
    except Exception:  # 시세 실패는 '제외'로 보고한다
        q = {}
    price = q.get("price")
    return (price, "실시세") if price else (None, None)


def mirror(start="2026-06-15", today=None):
    today = today or _today()
    fx = ((_load(os.path.join(HERE, "..", "portfolio.json"), {}) or {}).get("us_avg_fx_cost"))
    fx = fx if isinstance(fx, (int, float)) else 1400.0
    groups = {"falling": [], "other": []}
    skipped, cache, now = [], {}, {}
    with open(os.path.join(APP, "trades.jsonl"), encoding="utf-8") as f:
        for line in f:
            if not line.startswith("{"):
                continue
            t = json.loads(line)
            if t.get("side") != "buy" or str(t.get("date", "")) < start:
                continue
            tk = t.get("ticker")
            if tk not in cache:
                cache[tk] = _closes(tk)
                now[tk] = _now_price(tk, cache[tk], today)
            r = classify_buy(cache[tk], t["date"], t.get("price"), now[tk][0])
            if r is None:
                skipped.append(tk)
                continue
            amount = float(t.get("amount") or t["price"] * t.get("shares", 0))
            if t.get("currency") == "USD":
                amount *= float(t.get("fx_rate") or fx)
            groups[r[0]].append((r[1], amount))
    out = [f"{start} 이후 산 것 · 지금 가격 기준 · 팔았어도 계속 들고 있었다고 가정", "",
           "| 살 때 상황 | 건수 | 산 금액 | 지금 손익 | 비율 | 이익 난 건 |", "|---|---|---|---|---|---|"]
    for key, label in [("falling", "20거래일에 5% 넘게 빠지던 중"), ("other", "그 밖")]:
        g = group_stats(groups[key])
        if g["n"]:
            out.append(f"| {label} | {g['n']} | {g['invested']:,.0f}원 | {g['krw']:+,.0f}원 | {g['krw'] / g['invested'] * 100:+.1f}% | {g['wins']} |")
        else:
            out.append(f"| {label} | 0 | - | - | - | - |")
    if skipped:
        out.append(f"\n가격 자료가 없어 뺀 것: {len(skipped)}건 ({', '.join(sorted(set(skipped)))})")
    live = sorted(k for k, v in now.items() if v[1] == "실시세")
    if live:
        out.append(f"\n캐시가 낡아 실시세를 쓴 종목: {', '.join(live)}")
    out.append("\n표본이 작고 한 번의 하락장이라 참고용. 환율 변동은 뺐다.")
    return "\n".join(out)


def weekly(today=None):
    today = today or _today()
    rows, account, gaps, events = lights(today)
    y, w, _ = today.isocalendar()
    out = [f"# 주간 점검 {y}-W{w:02d} ({today})", ""]
    p = _performance()
    if p:
        a, hold = p.get("actual", {}), p.get("hold", {})
        sp = (p.get("benchmarks", {}).get("S&P500(원화)") or {}).get("twr_pct")
        out += [f"## 성과 ({p.get('from')} ~ {p.get('to')})", "",
                "| 내 주식 | 가만히 뒀다면 | S&P500(원화) |", "|---|---|---|",
                f"| {a.get('stocks_twr_pct')}% | {hold.get('stocks_twr_pct')}% | {sp}% |", ""]
    else:
        out += ["## 성과", "자료 없음", ""]
    out += ["## 신호등", "```", render_light(rows, account, gaps), "```", "", "## 다음 7일"]
    held = {t for t, _, _ in rows}
    near = [e for e in events or [] if e.get("days_until", 99) <= 7 and (e.get("type") != "earnings" or e.get("ticker") in held)]
    out += [f"- {e['date'][5:]} {e['label']}" for e in near] or ["- 없음" if events is not None else "- 일정표를 못 불러옴"]
    todo = [f"{t}: {why[0]}" for t, color, why in rows if color == RED]
    out += ["", "## 결정할 것 (최대 3개)"]
    out += [f"{i}. {x}" for i, x in enumerate(todo[:3], 1)] or ["없음. 아무것도 안 해도 됩니다."]
    out += ["", "## 내 매수 거울", "", mirror(), ""]
    return "\n".join(out), f"{y}-W{w:02d}"


def _key(text):
    """날짜·남은 일수처럼 매일 바뀌는 숫자를 지운 이유 식별자."""
    return "".join(ch for ch in text if not ch.isdigit())


def snapshot_state(rows, gaps):
    return {"lights": {t: {"color": c, "red": sorted(_key(w) for w in why) if c == RED else []} for t, c, why in rows},
            "gaps": sorted(_key(g) for g in gaps)}


def changes(prev, rows, gaps):
    """직전 상태와 달라진 것만 문장으로. prev가 없으면(첫 실행) 보내지 않는다."""
    if not prev:
        return []
    out = []
    before = prev.get("lights", {})
    for t, color, why in rows:
        old = before.get(t)
        new_red = color == RED and old and set(_key(w) for w in why) - set(old.get("red", []))
        if (old and old["color"] != color) or new_red or (not old and color != GREEN):
            arrow = f"{old['color']}→{color}" if old and old["color"] != color else color
            out.append(f"{arrow} {t}" + (f" — {' · '.join(why)}" if why else " — 해제"))
    known = set(prev.get("gaps", []))
    out += [f"⚠️ 못 보게 된 것 — {g}" for g in gaps if _key(g) not in known]
    return out


def push(dry=False):
    """토스 주문 점검·정리 기준 갱신 → 바뀐 것만 카톡. 발송에 실패하면 상태를 안 바꿔 다음에 다시 보낸다."""
    if not dry:
        for script, args in [("order_check.py", []), ("exit_rules.py", ["--save"])]:
            try:
                subprocess.run([sys.executable, os.path.join(HERE, script), *args], capture_output=True, timeout=60,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            except (OSError, subprocess.SubprocessError) as e:
                print(f"⚠️ {script} 실패: {type(e).__name__}")
    rows, _, gaps, _ = lights()
    prev = _load(STATE)
    diff = changes(prev, rows, gaps)
    if not prev:
        print("첫 실행 — 지금 상태를 기준으로 저장(발송 없음)")
    elif not diff:
        print("신호등 변화 없음 — 발송 없음")
    text = "🚦 신호등이 바뀌었습니다\n" + "\n".join(diff)
    if dry:
        if diff:
            print(text)
        return 0
    if diff:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import notify
        if notify.send(text) != 0:
            print("⚠️ 카톡 발송 실패 — 다음 실행에서 다시 보냄")
            return 1
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(snapshot_state(rows, gaps), f, ensure_ascii=False, indent=1)
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import git_sync
        out = git_sync.publish(ROOT, ["data/app/exit_rules.json", "data/app/order_check.json"],
                               "신호등 자동 점검 — 정리 기준·토스 주문")
        print("git:", git_sync.describe(out))
    except Exception as e:  # 기록 푸시 실패가 알림을 되돌리지는 않는다
        print(f"⚠️ git 실패: {type(e).__name__}: {e}")
    return 0


def selftest():
    today = dt.date(2026, 12, 11)
    card = {"breaks": [{"check": "rule8"}, {"check": "8k:4.01,4.02"}]}
    ok_row = {"count": 0, "review": False}
    hold = lambda exp, status="🟢": [{"ticker": "X", "action": "홀드(기한부)", "expires": exp, "status": status}]
    f402 = [{"date": "2026-12-09", "severity": "critical", "items": [{"code": "4.02"}]}]
    f202 = [{"date": "2026-12-09", "severity": "critical", "items": [{"code": "2.02"}]}]
    acked = dict(card, ack={"date": "2026-12-10", "rule8": 0})
    f_new = [{"date": "2026-12-11", "severity": "critical", "items": [{"code": "1.01"}]}]
    cases = [
        ("확인한 공시·-20%는 초록", judge("X", today, acked, {"count": 0, "review": True}, f202, [], [], 0)[0], GREEN),
        ("확인 뒤 새 공시는 다시 켜짐", judge("X", today, acked, ok_row, f_new, [], [], 0)[0], YELLOW),
        ("확인해도 깨지는 공시는 빨강", judge("X", today, acked, ok_row, f402, [], [], 0)[0], RED),
        ("금액 합계", round(group_stats([(-0.5, 100000), (0.1, 10000)])["krw"]), -49000),
        ("정상", judge("X", today, card, ok_row, [], [], [], 0)[0], GREEN),
        ("정리 2/3", judge("X", today, card, {"count": 2}, [], [], [], 0)[0], RED),
        ("정리 1/3", judge("X", today, card, {"count": 1}, [], [], [], 0)[0], YELLOW),
        ("판정 없음은 초록이 아니다", judge("X", today, card, None, [], [], [], 0)[0], YELLOW),
        ("-20% 재점검", judge("X", today, card, {"count": 0, "review": True}, [], [], [], 0)[0], YELLOW),
        ("깨지는 공시", judge("X", today, card, ok_row, f402, [], [], 0)[0], RED),
        ("그 밖의 중요 공시", judge("X", today, card, ok_row, f202, [], [], 0)[0], YELLOW),
        ("홀드 만기 지남", judge("X", today, card, ok_row, [], hold("2026-12-01"), [], 0)[0], RED),
        ("종결된 홀드는 무시", judge("X", today, card, ok_row, [], hold("2026-12-01", "⚪ 종결"), [], 0)[0], GREEN),
        ("홀드 곧 만기", judge("X", today, card, ok_row, [], hold("2026-12-14"), [], 0)[0], YELLOW),
        ("실적 임박", judge("X", today, card, ok_row, [], [], [{"ticker": "X", "type": "earnings", "days_until": 3}], 0)[0], YELLOW),
        ("연기 횟수", hold_extensions([("X", "2026-09-30"), ("X", "2026-09-30"), ("X", "2026-12-31"), ("X", "2027-03-15")]), {"X": 2}),
        ("하락 중 매수", classify_buy([(f"2026-01-{i:02d}", 130 - i) for i in range(1, 29)], "2026-01-25", 106.0, 100.0)[0], "falling"),
        ("자료 부족", classify_buy([("2026-01-01", 1.0)], "2026-01-02", 1.0, 1.0), None),
    ]
    rows0 = [("X", GREEN, []), ("Y", YELLOW, ["실적 발표 3일 뒤"])]
    st = snapshot_state(rows0, ["Z: 자료 없음"])
    red = [("X", RED, ["홀드 기한 12/01 지남 — 결정 필요"]), rows0[1]]
    red2 = [("X", RED, red[0][2] + ["12/11 깨지는 조건 공시 (4.02)"]), rows0[1]]
    cases += [
        ("첫 실행은 안 보냄", changes(None, red, []), []),
        ("그대로면 안 보냄", changes(st, rows0, ["Z: 자료 없음"]), []),
        ("날짜 숫자만 바뀌면 안 보냄", changes(st, [rows0[0], ("Y", YELLOW, ["실적 발표 2일 뒤"])], ["Z: 자료 없음"]), []),
        ("색이 바뀌면 보냄", len(changes(st, red, ["Z: 자료 없음"])), 1),
        ("빨강에 새 이유", len(changes(snapshot_state(red, []), red2, [])), 1),
        ("같은 빨강은 반복 안 함", changes(snapshot_state(red, []), red, []), []),
        ("새로 못 보게 된 것", len(changes(st, rows0, ["Z: 자료 없음", "이익전망: 자료 없음"])), 1),
    ]
    on = account_rows({"halted": True, "status": "deferred", "per_tranche_usd": 242.0}, today, True)
    off = account_rows({"halted": False, "status": "due", "allowed_usd": 242.0}, today, True)
    cases += [
        ("하드플로어 해제되면 보냄", len(changes(snapshot_state(on, []), off, [])), 2),
        ("회차 도래는 빨강", dict((n, c) for n, c, _ in off)["미국 매수 회차"], RED),
        ("판정 실패는 초록이 아니다", [c for _, c, _ in account_rows(None, today, True)][:2], [YELLOW, RED]),
        ("월 적립 누락", account_rows({"status": "waiting"}, dt.date(2026, 12, 21), False)[2][1], YELLOW),
    ]
    bad = [(n, got, want) for n, got, want in cases if got != want]
    for n, got, want in bad:
        print(f"FAIL {n}: {got!r} != {want!r}")
    print(f"desk_v2 selftest {len(cases) - len(bad)}/{len(cases)}")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description="장부 관리인 — 신호등·카드·주간 한 쪽")
    ap.add_argument("cmd", nargs="?", choices=["light", "cards", "mirror", "weekly", "push"], default="light")
    ap.add_argument("--save", action="store_true", help="weekly 결과를 docs/weekly/에 저장")
    ap.add_argument("--selftest", action="store_true", help="판정 로직 자가검증")
    ap.add_argument("--dry-run", action="store_true", help="push: 발송·저장 없이 보낼 내용만")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if a.selftest:
        return selftest()
    if a.cmd == "push":
        return push(a.dry_run)
    if a.cmd == "cards":
        print(render_cards())
    elif a.cmd == "mirror":
        print(mirror())
    elif a.cmd == "weekly":
        text, tag = weekly()
        print(text)
        if a.save:
            d = os.path.join(ROOT, "docs", "weekly")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, tag + ".md"), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            print(f"저장: docs/weekly/{tag}.md")
    else:
        rows, account, gaps, _ = lights()
        print(render_light(rows, account, gaps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
