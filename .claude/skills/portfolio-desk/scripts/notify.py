#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""정훈 증권 — 알림 발송기 (폰 푸시 복구)

★[9/1 신설] 왜 필요한가
  무인 루틴을 웹 Claude Code Routines → 윈도우 작업 스케줄러로 옮기면서(경로 B),
  웹이 공짜로 주던 **폰 푸시를 잃었다**. `docs/local_migration.md`가 이걸
  "인정된 후퇴"로 적어뒀지만 후퇴를 인정한다고 문제가 사라지지 않는다 —
  R2가 16:00에 오더북을 내도 정훈은 **17:30에 앱을 직접 열어야만** 안다.
  舊 폰창(평일 17:30~20:50 · 9/3 폐기 → 평일 상시)은 국내 시간외단일가(~18:00)와 겹치는 유일한 실시간 거래창이었는데,
  그 창이 열리는 걸 알려주는 장치가 없다.

  ⇒ 런처의 윈도우 토스트는 **PC 앞에 있을 때만** 보인다. 폰에 닿는 경로가 필요하다.

경로: 텔레그램 봇 (무료·앱 설치만·서버 불요·stdlib urllib으로 충분)
  환경변수 2개:  TELEGRAM_BOT_TOKEN  ·  TELEGRAM_CHAT_ID
  ⚠️ 이 키는 **알림 전송만** 가능하다 — 토스 키와 달리 계좌 권한이 없으므로
     무인 루틴에 노출해도 매매 위험이 없다(run_routine.ps1의 §토스 스크럽 대상 아님).

⚠️ 설정이 없으면 **조용히 성공한 척하지 않는다**(8/22 "가드 없는 폴백은 침묵보다 나쁘다").
   exit 3 = 미설정/미발송. 런처가 이 코드를 로그에 남긴다.

용법:
  notify.py --routine r2 --verdict OK --status data/logs/routines/last_status.json
  notify.py --orders                 # 오늘의 오더북 요약(액션 대기분만)
  notify.py --text "임의 메시지"
  notify.py --check                  # 설정 여부만 확인(발송 안 함)
  notify.py --selftest               # 오프라인 자가검증(BILLING 문구·0주 매도 재등록 제외·as-of 머리)
"""
import argparse, json, os, sys, time, urllib.parse, urllib.request, urllib.error

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
API = "https://api.telegram.org/bot{token}/sendMessage"

# ── 카카오톡 "나에게 보내기" [9/4 신설 · 정훈 요청 "카톡으로는 못해?"] ──────────
#   왜 넣나: 텔레그램은 설정이 두 줄이지만 **정훈이 안 쓰는 앱**이다.
#   안 보는 알림은 없는 알림이라, 설정이 번거로워도 실제로 보는 채널이 낫다.
#
#   ⚠️ 토큰 수명이 짧다 — 이 채널의 유일한 함정이다:
#     · access_token  6시간   → 매번 refresh로 재발급(자동)
#     · refresh_token 2개월   → **남은 기간이 1개월 미만일 때만** 새 값이 응답에 실려 온다
#   ⇒ 응답에 refresh_token이 오면 **반드시 저장**해야 한다. 안 하면 2개월 뒤
#     조용히 죽고, 그날부터 알림이 안 가는데 아무도 모른다(이 레포가 가장 싫어하는 형태).
#     아래 _kakao_refresh()가 그걸 파일에 즉시 덮어쓰고, 저장 사실을 출력한다.
KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
KAKAO_SEND_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
KAKAO_CACHE = os.path.join(ROOT, "data", "logs", "kakao_token.json")
LIMIT = 4000                      # 텔레그램 메시지 상한 4096자 — 여유를 둔다


def _creds():
    return os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")


def _kakao_creds():
    return os.environ.get("KAKAO_REST_KEY"), os.environ.get("KAKAO_REFRESH_TOKEN")


def _kakao_cache():
    try:
        return json.load(open(KAKAO_CACHE, encoding="utf-8"))
    except Exception:                                             # noqa: BLE001
        return {}


def _kakao_save(d):
    os.makedirs(os.path.dirname(KAKAO_CACHE), exist_ok=True)
    json.dump(d, open(KAKAO_CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def _kakao_refresh(rest_key, refresh_token):
    """access_token 재발급. 응답에 refresh_token이 오면 **반드시 저장한다.**

    카카오는 refresh_token 잔여가 1개월 미만일 때만 새 값을 준다 — 그 한 번을 놓치면
    2개월 뒤 만료되고, 그때부터 알림이 조용히 끊긴다. 저장은 선택이 아니라 필수다.
    """
    body = urllib.parse.urlencode({
        "grant_type": "refresh_token", "client_id": rest_key,
        "refresh_token": refresh_token}).encode()
    req = urllib.request.Request(KAKAO_TOKEN_URL, data=body,
                                 headers={"Content-Type":
                                          "application/x-www-form-urlencoded;charset=utf-8"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.load(r)
    cache = _kakao_cache()
    cache["access_token"] = d.get("access_token")
    cache["expires_at"] = time.time() + int(d.get("expires_in", 21600)) - 300  # 5분 여유
    if d.get("refresh_token"):
        cache["refresh_token"] = d["refresh_token"]
        print("🔑 카카오 refresh_token 갱신됨 — 저장 완료. "
              "환경변수 KAKAO_REFRESH_TOKEN도 이 값으로 바꿔둘 것(캐시 유실 대비)",
              file=sys.stderr)
    _kakao_save(cache)
    return cache["access_token"]


def _kakao_token():
    rest_key, env_refresh = _kakao_creds()
    if not rest_key:
        return None
    cache = _kakao_cache()
    if cache.get("access_token") and cache.get("expires_at", 0) > time.time():
        return cache["access_token"]
    refresh = cache.get("refresh_token") or env_refresh
    if not refresh:
        return None
    return _kakao_refresh(rest_key, refresh)


def send_kakao(text: str) -> tuple[int, str]:
    """0=성공 · 3=미설정 · 4=실패. 성공을 가장하지 않는다."""
    rest_key, refresh = _kakao_creds()
    if not (rest_key and (refresh or _kakao_cache().get("refresh_token"))):
        return 3, "KAKAO_REST_KEY/KAKAO_REFRESH_TOKEN 미설정"
    try:
        tok = _kakao_token()
        if not tok:
            return 3, "카카오 토큰 발급 불가"
        tpl = {"object_type": "text", "text": text[:1900],
               "link": {"web_url": "https://github.com", "mobile_web_url": "https://github.com"}}
        body = urllib.parse.urlencode({"template_object":
                                       json.dumps(tpl, ensure_ascii=False)}).encode()
        req = urllib.request.Request(KAKAO_SEND_URL, data=body, headers={
            "Authorization": "Bearer " + tok,
            "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
        with urllib.request.urlopen(req, timeout=15) as r:
            res = json.load(r)
        if res.get("result_code") == 0:
            return 0, "카카오톡 발송"
        return 4, f"카카오 result_code={res.get('result_code')}"
    except urllib.error.HTTPError as e:
        return 4, f"카카오 HTTP {e.code} — {e.read()[:160]!r}"
    except Exception as e:                                        # noqa: BLE001
        return 4, f"카카오 {type(e).__name__}: {e}"


def send(text: str, dry: bool = False) -> int:
    """0=발송 · 3=미설정 · 4=발송실패. 성공을 가장하지 않는 것이 이 함수의 계약이다.

    채널 우선순위 = **카카오톡 → 텔레그램**. 정훈이 실제로 보는 앱이 카톡이라
    거기가 1순위이고, 텔레그램은 카톡 미설정·실패 시의 폴백이다.
    ⚠️ 하나라도 성공하면 0이지만 **어느 채널로 갔는지 반드시 출력**한다 —
       "보냈다"만 알고 어디로 갔는지 모르면 한쪽이 죽어도 눈치채지 못한다.
    """
    if dry:
        print(text); return 0

    k_code, k_msg = send_kakao(text)
    if k_code == 0:
        print(f"✅ {k_msg}"); return 0
    if k_code == 4:                       # 설정은 됐는데 실패 — 조용히 넘기지 않는다
        print(f"⚠️ {k_msg} → 텔레그램 폴백 시도", file=sys.stderr)

    token, chat = _creds()
    if not token or not chat:
        if k_code == 3:
            print("⚠️ 알림 미발송 — 카카오·텔레그램 **둘 다 미설정**.\n"
                  "   카카오(권장·정훈이 실제로 보는 채널):\n"
                  "     developers.kakao.com 앱 생성 → REST API 키 획득\n"
                  "     → 카카오 로그인 활성화 + 동의항목 'talk_message' 체크\n"
                  "     → 인가코드로 refresh_token 발급\n"
                  "     → setx KAKAO_REST_KEY <키> ; setx KAKAO_REFRESH_TOKEN <토큰>\n"
                  "   텔레그램(설정은 더 간단):\n"
                  "     @BotFather → /newbot → 토큰 →\n"
                  "     setx TELEGRAM_BOT_TOKEN <토큰> ; setx TELEGRAM_CHAT_ID <id>\n"
                  "   ⚠️ setx 후 Claude Code·작업 스케줄러 재시작 필요"
                  "(환경변수는 프로세스 시작 시각에 고정된다 — 8/31 교훈)", file=sys.stderr)
            return 3
        missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", token),
                                  ("TELEGRAM_CHAT_ID", chat)) if not v]
        print(f"⚠️ 알림 미발송 — 환경변수 없음: {', '.join(missing)}\n"
              f"   설정법: @BotFather 로 봇 생성 → 토큰 획득 → 그 봇에게 아무 말이나 보낸 뒤\n"
              f"   https://api.telegram.org/bot<토큰>/getUpdates 에서 chat id 확인 →\n"
              f"   setx TELEGRAM_BOT_TOKEN <토큰> ; setx TELEGRAM_CHAT_ID <id>\n"
              f"   ⚠️ setx 후에는 Claude Code·작업 스케줄러를 재시작해야 보인다"
              f"(환경변수는 프로세스 시작 시각에 고정된다 — 8/31 교훈)", file=sys.stderr)
        return 3
    body = urllib.parse.urlencode({
        "chat_id": chat, "text": text[:LIMIT],
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(API.format(token=token), data=body,
                                 headers={"User-Agent": "jd-desk/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            ok = json.load(r).get("ok")
        if ok:
            print("✅ 텔레그램 발송"); return 0
        print("⚠️ 텔레그램이 ok=false 반환", file=sys.stderr); return 4
    except urllib.error.HTTPError as e:
        print(f"⚠️ 발송 실패 HTTP {e.code} — {e.read()[:200]!r}", file=sys.stderr); return 4
    except Exception as e:                                        # noqa: BLE001
        print(f"⚠️ 발송 실패 {type(e).__name__}: {e}", file=sys.stderr); return 4


# ── 데이터 출처 ★[2026-11-22 감사 D5] ──────────────────────────────────────────────
#   舊: 할 일·오더·보고서를 **로컬 워킹트리에서만** 읽었다. 공유 체크아웃이 11/5부터 origin/main보다 뒤처져 있었고
#   (K1), 런처는 origin을 보는데 알림은 로컬을 봐서 11/20 v141(origin)이 있는데도 '🔴 보고서 미완 · 오늘 보고서 파일 없음'을
#   보낼 수 있었다. 할 일 머리엔 날짜·버전 표기도 없어 며칠 전 목록이 '📌 오늘 할 일'로 나갔다.
#   ⇒ ① 같은 파일을 로컬과 `git show origin/main:<path>`(마지막으로 받은 origin) 둘 다 읽어 'updated'가 새로운 쪽을 쓴다
#        (같으면 로컬 — 채팅으로 막 고친 미푸시분이 있을 수 있다). origin 쪽을 쓰면 '로컬 뒤처짐'을 머리에 박는다.
#      ② 할 일 머리에 tasks.json updated·원천 보고서 버전을 항상 박고, 최신 보고서보다 낡았으면 '⚠️ 낡은 목록'.
#      ③ 09:05 브리핑(--brief)은 런처 없이 돌므로 main()이 먼저 origin을 받는다(git_sync._fetch · 20초 · 실패해도 진행).
#   ⚠️ 이건 백스톱이다 — 1차 장치는 런처·마감 대사의 git_sync(체크아웃이 origin을 따라간다).
_SRC_NOTE: dict = {}          # 마지막 로드의 출처 메모(rel → '로컬' | 'origin/main(로컬 뒤처짐)')


def _git_show_json(rel: str):
    import subprocess
    try:
        r = subprocess.run(["git", "-C", ROOT, "show", f"origin/main:{rel}"], capture_output=True, timeout=15)
        if r.returncode != 0:
            return None
        return json.loads(r.stdout.decode("utf-8"))
    except Exception:                                             # noqa: BLE001
        return None


def _load_repo_json(rel: str):
    """로컬·origin/main 중 'updated'가 새로운 판. 반환 = dict | None. 출처는 _SRC_NOTE[rel]."""
    try:
        loc = json.load(open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8"))
    except Exception:                                             # noqa: BLE001
        loc = None
    org = _git_show_json(rel)
    lu = str((loc or {}).get("updated") or "")
    ou = str((org or {}).get("updated") or "")
    if org is not None and (loc is None or ou > lu):
        _SRC_NOTE[rel] = f"origin/main(로컬 {lu or '없음'} 뒤처짐)"
        return org
    _SRC_NOTE[rel] = "로컬" if loc is not None else "없음"
    return loc


def _rb():
    """r2_brief의 종결 표지·보유 판정(한 벌 유지). 못 불러오면 None."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import r2_brief as RB
        return RB
    except Exception:                                             # noqa: BLE001
        return None


def _held():
    RB = _rb()
    if RB is None:
        return None
    pf = _load_repo_json(".claude/skills/portfolio-desk/portfolio.json")
    return RB.held_shares(pf) if pf is not None else None


def _closed(st: str) -> bool:
    """종결 오더 — 舊 notify 조건(체결·취소·폐기·종결 · ✅⚪⛔ · '취소'/'폐기' 포함) ∪ r2_brief.CLOSED 첫머리 표지
    (⌛ 당일 만료·종결·철회·'⚠️ 체결됨' 등). ★[2026-11-22 감사 C2·A5 · 배치1 요청(2)]"""
    if st in ("체결", "취소", "폐기", "종결") or st.startswith(("✅", "⚪", "⛔", "⌛")) \
            or "취소" in st or "폐기" in st or st.lstrip().startswith("종결"):
        return True
    RB = _rb()
    return bool(RB and RB.CLOSED.match(st))


def _report_versions(day: str) -> tuple[str, str, int | None]:
    """오늘(day) 보고서 — (버전 'v142', 출처 '로컬'|'origin/main'|'', 전체 최신 버전 번호).
    로컬 glob + origin/main ls-tree 둘 다 본다(★D5 — 런처는 origin을 보는데 알림은 로컬만 봤다)."""
    import glob as _glob
    import re as _re
    import subprocess
    loc = [os.path.basename(x) for x in _glob.glob(os.path.join(ROOT, "docs", "reports", "report_v*.md"))]
    org = []
    try:
        r = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", "origin/main", "docs/reports/"],
                           capture_output=True, timeout=15)
        if r.returncode == 0:
            org = [os.path.basename(x) for x in r.stdout.decode("utf-8", "replace").split("\n") if x.strip()]
    except Exception:                                             # noqa: BLE001
        pass

    def ver(fn):
        m = _re.match(r"report_v(\d+)_(\d{4}-\d{2}-\d{2})\.md$", fn)
        return (int(m.group(1)), m.group(2)) if m else None
    lv = [v for v in map(ver, loc) if v]
    ov = [v for v in map(ver, org) if v]
    newest = max([v[0] for v in lv + ov] or [0]) or None
    lt = sorted(v[0] for v in lv if v[1] == day)
    ot = sorted(v[0] for v in ov if v[1] == day)
    if lt and (not ot or lt[-1] >= ot[-1]):
        return f"v{lt[-1]}", "로컬", newest
    if ot:
        return f"v{ot[-1]}", "origin/main", newest
    return "", "", newest


def _asof_line(d: dict, newest: int | None = None) -> str:
    """할 일·오더 머리의 as-of 한 줄 — tasks.json updated · 원천 보고서 버전 · 출처. 낡았으면 ⚠️."""
    import re as _re
    upd = str(d.get("updated") or "?")
    m = _re.search(r"v(\d+)", str(d.get("source_report") or ""))
    src = int(m.group(1)) if m else None
    s = f"(tasks {upd}" + (f" · v{src} 기준" if src else "") + ")"
    note = _SRC_NOTE.get("data/app/tasks.json", "")
    if note.startswith("origin"):
        s += f" · 출처 {note}"
    if src and newest and src < newest:
        s += f"\n⚠️ 낡은 목록 — v{src} 기준인데 최신 보고서는 v{newest}(그대로 집행하지 말 것)"
    return s


def _todos(d: dict | None = None, newest: int | None = -1) -> str:
    """오늘 할 일 — **알림 맨 위**. 정훈 9/4 지시 "내가 할 일, 그리고 했는지도 체크".

    알림을 여는 이유는 '지금 뭘 해야 하나'를 알기 위해서다. 시세·지표는 그 다음이다.
    ⚠️ 완료분도 ✅로 같이 보여준다 — 안 보이면 '내가 했던가?'를 매번 다시 확인해야 한다.
    ★[2026-11-22 감사 D5] 머리에 tasks.json as-of(updated·원천 보고서 버전·출처)를 박는다.
    """
    if d is None:
        d = _load_repo_json("data/app/tasks.json")
    if not d:
        return ""
    items = (d.get("tasks") or {}).get("today") or []
    if not items:
        return ""
    if newest == -1:
        try:
            import datetime as _dt
            newest = _report_versions((_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=9)).date().isoformat())[2]
        except Exception:                                         # noqa: BLE001
            newest = None
    undone = [x for x in items if not x.get("done")]
    done = [x for x in items if x.get("done")]
    lines = [f"📌 오늘 할 일 {len(done)}/{len(items)} " + _asof_line(d, newest)]
    # ★[9/17] 60자 → 110자. 첫 R2 할 일 카톡 미리보기에서 "현대차 종가 361,54"처럼 **가격·조건이 잘렸다** —
    #   할 일 알림의 알맹이는 뒤쪽(가격·조건)에 있다. 카톡 한도 1,900자 안에서 6건 × 110자면 충분하다.
    for x in undone:
        lines.append(f"☐ {str(x.get('text',''))[:110]}")
    for x in done:
        lines.append(f"✅ {str(x.get('text',''))[:50]}")
    return "\n".join(lines)


def _market_line() -> str:
    """상세 — 알림 **아래쪽**. 판단 배경이지 행동 지시가 아니다."""
    try:
        raw = open(os.path.join(ROOT, "app", "data.js"), encoding="utf-8").read()
        d = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
    except Exception:                                             # noqa: BLE001
        return ""
    out = []
    tot = d.get("total_krw") or d.get("total_assets")
    chg = d.get("total_change_krw") or d.get("daily_change_krw")
    if tot:
        s = f"💰 총자산 {int(tot):,}원"
        if chg:
            s += f" ({int(chg):+,})"
        out.append(s)
    idx = d.get("indices") or {}
    for k in ("코스피", "KOSPI"):
        v = idx.get(k) if isinstance(idx, dict) else None
        if isinstance(v, dict) and v.get("price"):
            out.append(f"📈 코스피 {v['price']:,} ({v.get('change_pct', 0):+.2f}%)")
            break
    return " · ".join(out)


def _reregister(d: dict | None = None, held="auto", live_checks: bool = True) -> str:
    """**국내 예약은 1거래일이면 소멸한다** — 오늘 다시 걸어야 할 오더를 띄운다.

    ★[2026-09-09 신설 — 실사고에서 나왔다]
    9/9에 ⓑ등록선을 폐지하고 국내 트림을 '상시 등록'으로 바꿨는데, **매일 누가 다시 거는지를
    정하지 않았다.** 그날 두산로보(78,000)·현대차(470,000)를 걸었고 둘 다 미체결 만료됐다.
    상시 등록 정책은 재등록 루프가 있어야 성립한다 — 없으면 정책이 이름만 있는 것이다.
    (8/2 *"오더북에 들어간 것만 집행된다"*의 국내판: **매일 다시 넣어야 들어가 있는 것이다.**)

    ⚠️ 만료 주문은 토스 API에 남지 않는다(OPEN·CLOSED 어디에도 없다 — 9/9 실측).
       그래서 "걸었는지"를 API로 확인할 수 없다 → 이 블록은 **기억이 아니라 목록**으로 대신한다.
    ★[2026-11-22 감사 C2] **보유 0주 종목의 매도·트림은 건너뛴다** — 11/20 전량 정리한 두산로보의 'always' 매도 카드가
       되살아나(C1 롤백) 09:05 브리핑이 매일 '재등록'을 푸시할 상태였다(주문은 토스가 거부하지만 행동 채널이 오염된다).
       보유 = portfolio.json holdings(MU 0.02주 같은 잔량은 보유). 판정 불가(파일 없음)면 舊 동작(건너뛰지 않음).
    """
    if d is None:
        d = _load_repo_json("data/app/tasks.json")
    if not d:
        return ""
    if held == "auto":                                            # None = 판정 불가(명시) — 舊 동작
        held = _held()
    RB = _rb()
    rows, paused = [], []
    floor = "?"                                                    # 하드플로어 판정 불가 표시 — 미국 매수 줄이 있을 때 한 번만 본다
    for o in d.get("orders") or []:
        tk = str(o.get("ticker") or "")
        kr = tk.endswith(".KS") or tk.endswith(".KQ")
        # ★[10/19 수정 — d128] 舊 `미국은 소멸 안 함(예약 유지)`은 틀렸다. 토스 미국 지정가도
        #   1거래일 뒤 소멸한다(d128). 이 한 줄 때문에 ANET $190 '상시 예약'(d235)이 재등록 알림에
        #   한 번도 안 떴고, 10/15~16 ANET이 존 안에 사흘 있는 동안 체결 0건이었다.
        #   ⇒ 미국도 register_policy="always"면 매일 다시 건다.
        # ★[9/16 수정] 舊 필터 `status != "예약"`이 7일 공백의 원인이었다 — 9/9 상시 등록 오더의 status가
        #   '재등록필요'로 바뀌는 순간 이 블록에서 빠져 **재등록하라는 알림이 한 번도 안 떴다**(9/9~9/16).
        #   상시 등록 오더는 '예약'이든 '계획'이든 매일 다시 걸어야 한다 → 종결 상태만 제외한다.
        st = str(o.get("status") or "")
        if _closed(st):
            continue
        if RB is not None and RB.zero_share_sell(o, held):
            continue                                              # 판 종목의 매도 — 걸 주식이 없다(C2)
        # ⚠️ **매일 거는 것과 등록선을 기다리는 것은 다르다.**
        #   9/9 ⓑ등록선 부분 폐지 = ⭐2 이하 + 룰2 훼손 종목만 상시 등록(register_policy="always").
        #   LG전자(⭐4·룰2 정상)는 ⓑ선 유지라 등록선(228,000) 도달 전엔 걸지 않는다 —
        #   이걸 안 가르면 매일 아침 "체결 원치 않는 가격"까지 재등록하라고 뜬다(d151 기각 사유).
        if o.get("register_policy") != "always":
            continue
        px = o.get("price")
        if isinstance(px, (int, float)):
            pxs = f"{px:,.0f}원" if kr else f"${px:,.2f}"
        else:
            pxs = "지정가 미정"
        act = str(o.get("action") or "")
        # ★[10/22 리뷰 반영 — d251] 미국 매수는 월 1회차 대기 중이면 다시 걸지 않는다 — 걸면 한 달 먼저 다음 회차를 산다.
        #   판정 = tranche_rules.us_buy_block()(원장만 읽는다 · 시세 조회 없음). 판정 실패면 舊 동작(재등록 목록)을 유지한다.
        #   ★[10/22 리뷰 2차] 종목·가격도 넘긴다 — 진행 중 회차에 ANET 1주가 이미 체결됐으면 ANET을 다시 걸라고 하지 않는다.
        if live_checks and not kr and "매수" in act and "매도" not in act:
            try:
                import tranche_rules as TR
                ublock = TR.us_buy_block(None, tk, px if isinstance(px, (int, float)) else None)
            except Exception:                                     # noqa: BLE001
                ublock = None
            if ublock:
                paused.append(f"⏸ {o.get('label') or tk} — {act} {pxs} 재등록 안 함({ublock})")
                continue
            # ★[10/22 리뷰 3차] vol_gauge 실패(판정 불가)는 현행 룰상 막지 않는다 — 대신 조용히 넘기지 않는다
            if floor == "?":
                try:
                    import tranche_rules as TR
                    h, why = TR.global_contagion_check()
                    floor = None if h is not None else why
                except Exception:                                 # noqa: BLE001
                    floor = None
            if floor:
                pxs += " ⚠️ 하드플로어 판정 불가 — 걸기 전 S&P 폭풍 확인"
        rows.append(f"↻ {o.get('label') or tk} — {act} " + pxs)
    if not rows:
        return "\n".join(paused[:3])
    return ("🔁 오늘 **재등록** 필요 (예약은 국내·미국 모두 1거래일 소멸 — d128)\n" + "\n".join(rows[:6])
            + ("\n" + "\n".join(paused[:3]) if paused else ""))


def compose(trigger_block: str = "", newest: int | None = -1) -> str:
    """알림 표준 형식 — **할 일 → 재등록 → 트리거 → 상세** 순서.

    정훈 9/4: "자세한 내용은 아래로 내리고 내가 할 일, 그리고 했는지도 체크".
    순서가 곧 우선순위다. 폰을 여는 이유는 행동이지 관찰이 아니다.
    """
    d = _load_repo_json("data/app/tasks.json")
    parts = [p for p in (_todos(d, newest), _reregister(d), trigger_block) if p]
    tail = _market_line()
    if tail:
        parts.append("─────────\n" + tail)
    return "\n\n".join(parts)


def msg_routine(kind: str, verdict: str, status_path: str) -> str:
    st = {}
    try:
        st = json.load(open(status_path, encoding="utf-8"))
    except Exception:                                             # noqa: BLE001
        pass
    # ★[9/17] 9/11 NO_OUTPUT이 사전에 없어 🔴로는 갔지만 **무엇이 실패인지 문구가 없었다** — 판정마다 한 줄 뜻을 붙인다.
    # ★[2026-11-22 감사 C6/D3] BILLING(구독 결제 연체) · FAILED(사인 미분류) 뜻 추가 — 舊엔 둘 다 사전에 없어
    #   11/10~11/18 9건이 '🔴 루틴 r1 — FAILED' 한 줄로만 나갔다(할 일 = 결제 갱신이 8일 늦어졌다).
    #   런처가 상태파일에 남긴 cause(사람이 할 일 한 줄)를 그대로 붙인다.
    icon = {"OK": "✅", "UNCOMMITTED": "🟠", "TOKEN_LIMIT": "🟡", "NOT_LOGGED_IN": "🔴", "BILLING": "🔴",
            "PERMISSION_BLOCKED": "🟠", "NO_OUTPUT": "🔴", "BG_KILLED": "🔴", "UNPUSHED": "🟠",
            "SKIPPED_LATE": "⏭️", "REPORT_EXISTS": "✅"}.get(verdict, "🔴")
    meaning = {
        "NO_OUTPUT": "아무것도 안 남겼다(도구 0회 응답 의심) — 오늘 산출물이 빈다",
        "BG_KILLED": "백그라운드 에이전트가 강제 종료돼 반영 0건",
        "UNPUSHED": "커밋은 했지만 origin/main에 못 올렸다 — 대화형 세션에서 push 필요",
        "SKIPPED_LATE": "머신이 늦게 깨어 지각 한도 초과로 건너뜀 — 다음 실행의 --catchup이 메운다",
        "REPORT_EXISTS": "오늘 보고서가 이미 있어 무인 작성은 건너뜀",
        "TOKEN_LIMIT": "토큰 한도에 막혀 중단",
        "NOT_LOGGED_IN": "PC의 claude CLI 로그인이 만료 — 터미널에서 claude 실행 후 /login 1회 필요",
        "BILLING": "구독 결제 확인 — claude.ai/settings/billing (결제 연체로 Claude Code가 구독을 못 쓴다 · "
                   "클라우드 C2·C3·R3도 같이 멈춤 추정)",
        "FAILED": "사인 미분류 실패 — 아래 원인 줄(로그 끝)을 볼 것",
    }.get(verdict)
    cause = str(st.get("cause") or "").strip()
    lines = [f"{icon} 루틴 {kind} — {verdict}",
             meaning or "",
             (f"원인: {cause}" if cause and cause not in (meaning or "") else ""),
             f"{st.get('kst', '')} · {st.get('minutes', '?')}분"]
    if st.get("late_min"):
        lines.append(f"⏰ 예정 {st.get('scheduled')}보다 {st['late_min']}분 지각")
    if st.get("uncommitted"):
        lines.append(f"⚠️ 미커밋 {st['uncommitted']}건 — 다음 세션이 못 본다")
    if st.get("pushed") and st["pushed"] not in ("NOTHING", "OK", "OK_REBASED"):
        lines.append(f"⚠️ 푸시 {st['pushed']}")
    if kind == "r2":
        return _msg_r2(verdict, st, lines)
    if verdict == "OK":
        lines.append(_orders_digest(limit=5))
    return "\n".join(x for x in lines if x)


def _msg_r2(verdict: str, st: dict, status_lines: list) -> str:
    """★[2026-09-17 정훈 지시] "16시 루틴 끝나면 자동으로 보고서 작성 후 할 일 나한테 카톡으로 보내".

    무인 R2가 끝나면 **할 일이 맨 위**다(9/4 순서 원칙 — 폰을 여는 이유는 행동이다). 루틴 판정은 맨 아래 꼬리.
    ⚠️ 보고서가 안 나온 날도 보낸다 — 단 그 할 일은 **오늘 반영 전의 목록**이라는 걸 맨 윗줄에 박는다.
       "보고서 완료"로 읽히는 실패 알림은 침묵보다 나쁘다(8/22).
    """
    import datetime as _dt
    day = str(st.get("kst") or "")[:10] or \
        (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=9)).date().isoformat()
    # ★[2026-11-22 감사 D5] 로컬만 보지 않는다 — 런처가 origin/main에서 찾은 보고서를 알림이 '파일 없음'으로 말하던 틈.
    rep, rep_src, newest = _report_versions(day)
    ok = verdict in ("OK", "REPORT_EXISTS") and bool(rep)
    if ok:
        head = f"📄 {rep} 보고서 완료 ({day[5:]}) — 오늘 밤~내일 할 일"
        if rep_src == "origin/main":
            head += "\n⚠️ 로컬 체크아웃 뒤처짐 — 보고서는 origin/main에만 있다(git_sync.py --ff-only)"
    else:
        head = (f"🔴 보고서 미완 — {verdict}"
                + ("" if rep else " · 오늘 보고서 파일 없음")
                + "\n⚠️ 아래 할 일은 오늘 반영 전 목록이다(대화형 '보고서 작성' 필요)")
    prep = str(st.get("prep") or "")
    if prep.startswith("missing"):
        status_lines.append("⚠️ C2 prep 없음 — 데스크 분석 없이 스크립트만으로 작성")
    elif prep:
        status_lines.append(f"재료 C2 prep {prep}")
    if ok:
        status_lines.append("토스 미대조(무인) — 체결·현금은 다음 대화형에서 확인")
    if st.get("sync"):
        status_lines.append(f"체크아웃 동기화 {st['sync']}")
    body = compose(newest=newest)
    tail = "\n".join(x for x in status_lines if x)
    return "\n\n".join(p for p in (head, body, "─────────\n" + tail) if p)


def _orders_digest(limit: int = 8, days: int = 14) -> str:
    """오더북에서 **아직 액션이 남은 것**만. 체결·종결은 폰에서 볼 이유가 없다.

    ⚠️ 두 겹으로 거른다. 상태만 보면 6~7월 잔재(폐기된 7,500 안전핀 오더 등)까지
       23건이 딸려와 폰 알림이 노이즈가 된다 — 최근 {days}일 안의 건으로 한정한다.
       (미래 날짜 = 예정 오더이므로 남긴다.)
    """
    import datetime as _dt
    d = _load_repo_json("data/app/tasks.json")
    if not d:
        return ""
    today = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=9)).date()
    held = _held()
    RB = _rb()
    live = []
    for o in (d.get("orders") or []):
        st = str(o.get("status") or "")
        # ★[2026-11-22 감사 A5] 종결 표지 한 벌(_closed — ⛔·⌛·철회 포함) + 보유 0주 종목의 매도 카드 제외
        if "체결 확인 완료" in st or _closed(st):
            continue
        if RB is not None and RB.zero_share_sell(o, held):
            continue
        try:
            od = _dt.date.fromisoformat(str(o.get("date"))[:10])
            if (today - od).days > days:
                continue
        except Exception:                                         # noqa: BLE001
            continue          # 날짜 없는 건 = 언제 것인지 모른다 → 폰에 안 올린다
        label = str(o.get("label") or o.get("ticker") or "")[:70]
        px = o.get("price")
        live.append(f"· {label}" + (f" @ {px}" if px else ""))
    if not live:
        return ""
    # ★[2026-11-25 감사] 舊 머리 '(폰창 17:30~20:50)'은 9/3 폐기된 폰창이었다(지금 = 평일 상시 · 국내 애프터마켓 16:00~20:00) — 뺐다.
    head = f"\n📋 대기 오더 {len(live)}건 " + _asof_line(d)
    return head + "\n" + "\n".join(live[:limit]) + (
        f"\n… 외 {len(live) - limit}건" if len(live) > limit else "")


def selftest() -> int:
    """★[2026-11-22 감사 C6/D3·C2·A5·D5] 오프라인 픽스처 — 발송·git·네트워크 없음."""
    import tempfile
    fails = []

    def chk(ok, msg):
        print(("PASS " if ok else "FAIL ") + msg)
        if not ok:
            fails.append(msg)
    # ① BILLING — 런처 상태파일의 cause가 카톡 문구에 실린다
    with tempfile.TemporaryDirectory() as td:
        sp = os.path.join(td, "s.json")
        json.dump({"kind": "r1", "verdict": "BILLING", "kst": "2026-11-12 10:00:05", "minutes": 0,
                   "cause": "구독 결제 확인 — claude.ai/settings/billing (결제 연체)"},
                  open(sp, "w", encoding="utf-8"), ensure_ascii=False)
        m = msg_routine("r1", "BILLING", sp)
        chk(m.startswith("🔴") and "구독 결제 확인" in m and "claude.ai/settings/billing" in m,
            "BILLING → 🔴 + '구독 결제 확인 — claude.ai/settings/billing'")
        json.dump({"kind": "r1", "verdict": "FAILED", "kst": "2026-11-12 10:00:05", "minutes": 0,
                   "cause": "원인 미분류(exit 1) · 로그 끝: Error: boom"},
                  open(sp, "w", encoding="utf-8"), ensure_ascii=False)
        m = msg_routine("r1", "FAILED", sp)
        chk("Error: boom" in m and "사인 미분류" in m, "FAILED → 뜻 + 로그 끝 원인 줄")
    # ② 재등록 — 보유 0주 매도 제외 · 잔량(MU 0.02주)은 보유 · 종결 표지 ⛔·종결·⌛
    held = {"005930.KS": 4, "MU": 0.020001, "GOOGL": 3.96}
    d = {"orders": [
        {"id": "o-drb", "ticker": "454910.KS", "action": "매도", "register_policy": "always", "price": 50700,
         "status": "계획 — 11/20 09:00 지정가", "label": "두산로보"},
        {"id": "o-mu", "ticker": "MU", "action": "트림", "register_policy": "always", "price": 900,
         "status": "계획", "label": "MU"},
        {"id": "o-ss", "ticker": "005930.KS", "action": "매도", "register_policy": "always", "price": 300000,
         "status": "계획", "label": "삼성전자"},
        {"id": "o-nv", "ticker": "035420.KS", "action": "매수", "register_policy": "always", "price": 196400,
         "status": "⛔ 폐기 · ✅ 토스 취소 확인", "label": "NAVER"},
        {"id": "o-hm", "ticker": "005380.KS", "action": "매도", "register_policy": "always", "price": 341500,
         "status": "종결", "label": "현대차"},
        {"id": "o-gg", "ticker": "GOOGL", "action": "매도", "register_policy": "always", "price": 290,
         "status": "⌛ 11/20 당일 주문 미체결 만료", "label": "GOOGL"},
    ]}
    r = _reregister(d, held, live_checks=False)
    chk("두산로보" not in r, "보유 0주(두산로보) 매도 = 재등록 안 함")
    chk("MU" in r, "MU 0.02주 = 보유 → 트림 재등록 유지")
    chk("삼성전자" in r, "보유 종목 매도 = 재등록 유지")
    chk("NAVER" not in r and "현대차" not in r and "GOOGL" not in r, "⛔ 폐기·'종결'·⌛ 만료 = 재등록 안 함")
    r0 = _reregister(d, None, live_checks=False)
    chk("두산로보" in r0, "보유 판정 불가(None) = 舊 동작(건너뛰지 않음)")
    # ②b 오더 요약(--orders) — 종결·0주 매도 제외 · 머리에 as-of · 폐기된 폰창 문구 없음
    import datetime as _dt
    _today = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=9)).date().isoformat()
    _keep = (globals()["_load_repo_json"], globals()["_held"])
    globals()["_load_repo_json"] = lambda rel: {**{k: v for k, v in d.items()}, "updated": "2026-11-24",
                                               "orders": [{**o, "date": _today} for o in d["orders"]]}
    globals()["_held"] = lambda: held
    try:
        od = _orders_digest()
    finally:
        globals()["_load_repo_json"], globals()["_held"] = _keep
    chk("삼성전자" in od and "두산로보" not in od and "NAVER" not in od, "오더 요약 = 보유 매도 유지 · 0주 매도·⛔ 폐기 제외")
    chk("17:30~20:50" not in od and "tasks 2026-11-24" in od, "오더 요약 머리 = as-of · 9/3 폐기 폰창 문구 없음")
    # ③ as-of 머리 — 낡은 목록 경고
    td_ = {"updated": "2026-11-19", "source_report": "docs/reports/report_v140_2026-11-19.md",
           "tasks": {"today": [{"text": "할 일 A", "done": False}]}}
    s = _todos(td_, 142)
    chk("tasks 2026-11-19" in s and "v140 기준" in s and "낡은 목록" in s, "할 일 머리 = updated·원천 버전 + 낡으면 ⚠️")
    s2 = _todos({**td_, "source_report": "docs/reports/report_v142_2026-11-23.md"}, 142)
    chk("낡은 목록" not in s2 and "v142 기준" in s2, "최신 버전 기준이면 경고 없음")
    print("SELFTEST " + ("PASS" if not fails else f"FAIL ({len(fails)})"))
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="폰 알림 발송 (텔레그램) — 웹 Routines push 대체")
    ap.add_argument("--routine", help="루틴 종류 (r1/r2/r3/r4a/r4b)")
    ap.add_argument("--verdict", default="OK", help="런처 판정")
    ap.add_argument("--status", default=os.path.join(ROOT, "data", "logs", "routines",
                                                     "last_status.json"))
    ap.add_argument("--orders", action="store_true", help="대기 오더북만 발송")
    ap.add_argument("--brief", action="store_true",
                    help="정기 브리핑 — 할 일 먼저, 상세는 아래(하루 3회: 개장·마감·미장)")
    ap.add_argument("--text", help="임의 텍스트 발송")
    ap.add_argument("--check", action="store_true", help="설정 여부만 확인")
    ap.add_argument("--dry-run", action="store_true", help="발송 없이 본문만 출력")
    ap.add_argument("--selftest", action="store_true", help="오프라인 자가검증(발송·git 없음)")
    a = ap.parse_args()
    if a.selftest:
        return selftest()

    if a.check:
        kk, kr = _kakao_creds()
        cached = _kakao_cache().get("refresh_token")
        print(f"KAKAO_REST_KEY: {'설정됨' if kk else '없음'} · "
              f"KAKAO_REFRESH_TOKEN: {'설정됨' if (kr or cached) else '없음'}"
              + ("  (캐시본 사용 중)" if cached and not kr else ""))
        tok, chat = _creds()
        print(f"TELEGRAM_BOT_TOKEN: {'설정됨' if tok else '없음'} · "
              f"TELEGRAM_CHAT_ID: {'설정됨' if chat else '없음'}")
        return 0 if (tok and chat) else 3

    if a.brief:
        # ★[2026-11-22 감사 D5] 09:05 브리핑은 런처(fetch·git_sync) 없이 돈다 — origin을 먼저 받아 둔다(원격 추적 ref만 ·
        #   워킹트리 불변). 실패해도 진행하고 _load_repo_json이 마지막으로 받은 origin과 로컬 중 새로운 쪽을 쓴다.
        if not a.dry_run:
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import git_sync as _GS
                ok, err = _GS._fetch(ROOT, "origin", "main", 20)
                if not ok:
                    print(f"⚠️ origin 확인 불가 — 로컬·마지막 origin 기준: {err}", file=sys.stderr)
            except Exception as e:                                # noqa: BLE001
                print(f"⚠️ origin fetch 생략: {e}", file=sys.stderr)
        text = compose()
        if not text.strip():
            print("보낼 내용 없음 — 할 일도 시세도 비었다"); return 0
    elif a.text:
        text = a.text
    elif a.orders:
        text = _orders_digest(limit=12).strip() or "대기 오더 없음"
    elif a.routine:
        text = msg_routine(a.routine, a.verdict, a.status)
    else:
        ap.error("--routine · --orders · --text · --check 중 하나가 필요하다")
    return send(text, dry=a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
