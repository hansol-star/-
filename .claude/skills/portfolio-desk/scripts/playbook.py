#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
playbook.py — 데스크가 **자기에게 필요한 부분만** 읽게 하는 플레이북 추출기 (stdlib)

[왜 만들었나 — 2026-09-09 정훈 지시 "데스크 구조도 지금 해줘"]
주간 토큰 50% 소진의 원인을 실측했더니, 데스크 서브에이전트가 평균 **13만 토큰**인데
실제 작업은 3만 안팎이고 나머지가 **문서 로드**였다(risk 155,499 · kr 136,681 · us 128,804 …).

`docs/desk_playbook.md`는 (9/9 당시) 31,994자인데 데스크가 전문을 읽는다 — 지금 크기는 `--stats`가 정본.
구성을 뜯어보면(9/9 실측):
    §1 공통 지침        4,608자   ← 전 데스크가 필요 ✅
    §2 캘리브레이션    11,660자   ← **PM·self-review용**. 시계열 누적이라 6~7월분이 대부분
    §3 데스크별        14,587자   ← **자기 블록은 평균 1,450자**. 나머지 13,000자는 남의 것
    §4 유지 규약          765자   ← 필요 ✅
즉 **데스크 하나가 실제로 쓰는 건 6,000자 남짓인데 32,000자를 읽고 있었다.**
남는 26,000자 × 데스크 7개 = 약 18만 자가 매 보고서마다 버려진다.

⇒ 이 스크립트가 `--desk <name>`으로 **§1 + §2 요약 + 자기 §3 + §4**만 조립해 준다.

⚠️ **정본은 여전히 `docs/desk_playbook.md`다.** 이건 뷰(view)일 뿐이고, 갱신은 원문에 한다
   (§4 지속 학습 루프 그대로). 두 벌로 두면 반드시 갈라진다.
⚠️ **§2를 통째로 버리지 않는다** — 캘리브레이션 교훈이 사라지면 데스크가 같은 편향을 반복한다
   (그게 §2가 생긴 이유다). 과거 항목은 헤드라인으로 남긴다.
⚠️ 구조가 깨지면 **조용히 빈 결과를 주지 않는다** — 섹션을 못 찾으면 전문으로 폴백하고
   그 사실을 stderr에 남긴다(8/22 "가드 없는 폴백은 침묵보다 나쁘다").

★[2026-11-22 감사 E9] **데스크 뷰가 9/9 대비 두 배(약 1.9만~2.2만 자)로 불었고 그 약 65%가 §2였다.**
   원인은 §2 항목 자체가 커진 것 — R3 회차 하나가 4~6천 자(shadow_bench·performance·별점 CI·
   영상 커버리지·역량 표 …)라 "최신 2건 전문"만으로 데스크마다 약 1만 자가 PM용 성과 서사였다.
   ⇒ **데스크 뷰의 §2 = 다이제스트**(PM 뷰는 그대로 최신 2건 전문):
     · 최신 `DIGEST_ITEMS`건 = 헤드라인 + **'⇒ 데스크 지침/규율' 줄**(그 앞 맥락 한 줄은 잘라서) —
       R3가 데스크에게 남기는 교훈은 이 표식으로 쓴다(self-review §4 · desk_playbook §4)
     · 최신 `TAG_ITEMS`건 = **그 데스크 키워드가 걸린 문단**(예: research-feed ← 🎬·hunter,
       guru-flow-desk ← guru_flows·13F) — 데스크가 꼭 봐야 할 교훈은 남긴다
     · 나머지 = 헤드라인(舊와 같다)
   ⚠️ 지침 표식이 하나도 안 잡히면(형식이 바뀌면) **조용히 빈 결과를 주지 않고** 최신 1건 전문으로
     폴백 + stderr 경고. `--keep-full N`을 주면 舊 동작(최신 N건 전문)으로 돌아간다.
"""
from __future__ import annotations
import argparse
import os
import re
import sys

_HERE = os.path.abspath(__file__)
ROOT = os.path.abspath(os.path.join(_HERE, *([os.pardir] * 5)))
PB = os.path.join(ROOT, "docs", "desk_playbook.md")

DESKS = ["kr-market-desk", "us-market-desk", "macro-desk", "risk-desk", "research-feed",
         "semi-ai-desk", "power-physical-desk", "bigtech-platform-desk", "guru-flow-desk", "PM"]

# ★[2026-11-22 감사 E9] 데스크 뷰 §2 다이제스트 파라미터 (PM 뷰는 舊 그대로 = 최신 2건 전문)
PM_KEEP_FULL = 2
DIGEST_ITEMS = 4      # 지침 줄을 뽑는 최신 회차 수(주간 R3 ≈ 한 달)
TAG_ITEMS = 2         # 데스크 키워드 문단을 뽑는 최신 회차 수
CTX_CHARS = 300       # 지침 앞 맥락 줄 길이 상한
# R3(self-review)가 데스크에게 남기는 교훈의 표식: '⇒ **데스크 지침**' · '데스크 규율' · '데스크 실행 규율'
GUIDE_RE = re.compile(r"데스크\s*(?:실행\s*)?(?:지침|규율)")
# 데스크별 키워드 — §2 문단 중 이 데스크가 꼭 봐야 하는 것(이름 그대로 + 고유 지표·도구명)
DESK_TAGS = {
    "kr-market-desk": ["kr-market-desk", "국장 데스크", "외인", "수급"],
    "us-market-desk": ["us-market-desk", "미장 데스크"],
    "macro-desk": ["macro-desk", "매크로", "FOMC", "금리"],
    "risk-desk": ["risk-desk", "리스크 데스크", "하드플로어", "룰 추적"],
    "research-feed": ["research-feed", "🎬", "hunter", "경제사냥꾼"],
    "semi-ai-desk": ["semi-ai-desk", "반도체", "SOX"],
    "power-physical-desk": ["power-physical-desk", "전력", "피지컬"],
    "bigtech-platform-desk": ["bigtech-platform-desk", "빅테크"],
    "guru-flow-desk": ["guru-flow-desk", "guru_flows", "13F"],
}


def _sections(text: str) -> dict:
    """`## §N ...` 단위로 자른다. 키는 '1','2','3','4'."""
    out, marks = {}, [(m.start(), m.group(0)) for m in re.finditer(r"^##\s+§?(\d)\s.*$", text, re.M)]
    for i, (pos, head) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        num = re.search(r"§?(\d)", head).group(1)
        out[num] = text[pos:end].rstrip() + "\n"
    return out


def _desk_block(sec3: str, desk: str) -> str | None:
    """§3 안에서 `### <desk>` 블록만."""
    subs = [(m.start(), m.group(0)) for m in re.finditer(r"^###\s+.+$", sec3, re.M)]
    for i, (pos, head) in enumerate(subs):
        if desk.lower() in head.lower():
            end = subs[i + 1][0] if i + 1 < len(subs) else len(sec3)
            return sec3[pos:end].rstrip() + "\n"
    return None


def _calib_digest(sec2: str, keep_full: int) -> str:
    """§2 = 최신 keep_full건은 전문, 나머지는 헤드라인만 (PM 뷰 · `--keep-full` 舊 동작).

    §2는 시계열 누적이라 6~7월 항목이 대부분인데, 오늘 쓰는 건 최신 몇 건이다.
    그렇다고 통째로 버리면 같은 편향을 반복한다 — **헤드라인은 남긴다.**
    """
    items = [(m.start(), m.group(0)) for m in re.finditer(r"^-\s+\*\*.+?\*\*", sec2, re.M)]
    if not items:
        return sec2
    head = sec2[:items[0][0]].rstrip()
    full, brief = [], []
    for i, (pos, title) in enumerate(items):
        end = items[i + 1][0] if i + 1 < len(items) else len(sec2)
        (full if i < keep_full else brief).append(
            sec2[pos:end].rstrip() if i < keep_full else "  " + title.strip())
    out = [head, ""]
    out += full
    if brief:
        out += ["", f"<details><summary>이전 캘리브레이션 교훈 {len(brief)}건 (헤드라인 — "
                    f"전문은 `docs/desk_playbook.md` §2)</summary>", ""]
        out += brief
        out += ["", "</details>"]
    return "\n".join(out) + "\n"


def _items(sec2: str) -> tuple[str, list[str]]:
    """§2 → (머리말, 항목 원문 리스트). 항목 = `- **…**`로 시작하는 블록."""
    marks = [m.start() for m in re.finditer(r"^-\s+\*\*.+?\*\*", sec2, re.M)]
    if not marks:
        return sec2, []
    body = [sec2[p:(marks[i + 1] if i + 1 < len(marks) else len(sec2))].rstrip()
            for i, p in enumerate(marks)]
    return sec2[:marks[0]].rstrip(), body


def _title(item: str) -> str:
    """항목 헤드라인 = 첫 굵은 제목(`- **…**`)까지만 — 舊 `_calib_digest`와 같은 기준.

    첫 줄 전체를 쓰면 제목 뒤 본문(최대 수백 자)까지 딸려 온다(11/24 실측: 헤드라인 30건
    4,893자 → 제목만 1,621자). 제목 표식이 없으면 첫 줄을 CTX_CHARS로 자른다.
    """
    m = re.match(r"-\s+\*\*.+?\*\*", item.lstrip())
    return m.group(0) if m else _clip(item.splitlines()[0].strip(), CTX_CHARS)


def _clip(line: str, n: int) -> str:
    line = line.rstrip()
    return line if len(line) <= n else line[:n].rstrip() + " …(원문 §2)"


def _desk_digest(sec2: str, desk: str) -> tuple[str, dict]:
    """데스크 뷰용 §2 다이제스트 [2026-11-22 감사 E9].

    최신 DIGEST_ITEMS건 = 헤드라인 + '데스크 지침/규율' 줄(+앞 맥락 한 줄, CTX_CHARS로 자름) ·
    최신 TAG_ITEMS건 = 이 데스크 키워드 문단 · 나머지 = 헤드라인.
    지침 줄을 하나도 못 찾으면 **빈 결과 대신** 최신 1건 전문 폴백 + stderr 경고.
    """
    head, items = _items(sec2)
    if not items:
        print(f"[warn] playbook §2에서 항목(`- **…**`)을 못 찾았다 — {desk} 뷰는 §2 원문 그대로.",
              file=sys.stderr)
        return sec2, {"guides": 0, "tagged": 0, "fallback": True}
    tags = DESK_TAGS.get(desk, [desk])
    out = [head, "",
           f"> §2 다이제스트(데스크 뷰) — 최신 {DIGEST_ITEMS}회차의 **데스크 지침**과 "
           f"이 데스크 키워드 문단만 담았다. 성과 수치 전문은 PM 뷰(`--desk PM`)·원문 §2.", ""]
    n_guide = n_tag = 0
    for i, it in enumerate(items[:DIGEST_ITEMS]):
        lines = it.splitlines()
        keep: list[str] = [_clip(lines[0], CTX_CHARS)]
        for j, ln in enumerate(lines[1:], start=1):
            if GUIDE_RE.search(ln):
                prev = lines[j - 1]
                ctx = _clip(prev, CTX_CHARS)
                # 맥락 줄은 지침이 '⇒'로 시작하는 독립 줄일 때만 — 문단 안에 박힌 지침은 그 줄이 곧 맥락이다
                # (안 그러면 무관한 앞 문단(역량 표 등)이 지침 맥락으로 딸려 들어온다)
                if ln.lstrip().startswith("⇒") and j - 1 >= 1 and not GUIDE_RE.search(prev) \
                        and ctx not in keep and prev.rstrip() not in keep:
                    keep.append(ctx)
                keep.append(ln.rstrip())
                n_guide += 1
            elif i < TAG_ITEMS and any(t in ln for t in tags):
                if ln.rstrip() not in keep:
                    keep.append(ln.rstrip())
                    n_tag += 1
        out.append("\n".join(keep))
    if n_guide == 0:
        print(f"[warn] playbook §2 최신 {DIGEST_ITEMS}건에서 '데스크 지침/규율' 표식을 하나도 못 찾았다 — "
              f"{desk} 뷰는 **최신 1건 전문으로 폴백**한다(R3 §2 작성 형식 확인).", file=sys.stderr)
        return _calib_digest(sec2, 1), {"guides": 0, "tagged": n_tag, "fallback": True}
    rest = items[DIGEST_ITEMS:]
    if rest:
        out += ["", f"<details><summary>이전 캘리브레이션 교훈 {len(rest)}건 (헤드라인 — "
                    f"전문은 `docs/desk_playbook.md` §2)</summary>", ""]
        out += ["  " + _title(r) for r in rest]
        out += ["", "</details>"]
    return "\n".join(out) + "\n", {"guides": n_guide, "tagged": n_tag, "fallback": False}


def build(desk: str, keep_full: int | None = None) -> tuple[str, dict]:
    try:
        raw = open(PB, encoding="utf-8").read()
    except OSError as e:
        print(f"[ERR] 플레이북 없음: {e}", file=sys.stderr)
        return "", {}
    secs = _sections(raw)
    if not {"1", "3"} <= set(secs):
        print("[warn] §1/§3을 못 찾았다 — **전문으로 폴백**한다(구조 변경 의심). "
              "`docs/desk_playbook.md` 헤딩 형식을 확인할 것.", file=sys.stderr)
        return raw, {"full": len(raw), "out": len(raw), "fallback": True}

    parts = [f"# 데스크 플레이북 — {desk} 전용 뷰",
             "",
             f"> ⚠️ **정본은 `docs/desk_playbook.md`다.** 이건 {desk}에게 필요한 부분만 뽑은 뷰이고,",
             "> 교훈 갱신은 **원문에** 한다(§4 지속 학습 루프). 두 벌로 두면 갈라진다.",
             "> 다른 데스크의 §3 블록과 §2 과거 항목은 생략됐다 — 필요하면 원문을 열 것.",
             ""]
    parts.append(secs["1"])
    calib: dict = {}
    if "2" in secs:
        # ★[2026-11-22 감사 E9] PM = 최신 2건 전문(舊) · 데스크 = 지침 다이제스트 · --keep-full N = 舊 동작 강제
        if keep_full is not None:
            parts.append(_calib_digest(secs["2"], keep_full))
        elif desk == "PM":
            parts.append(_calib_digest(secs["2"], PM_KEEP_FULL))
        else:
            txt, calib = _desk_digest(secs["2"], desk)
            parts.append(txt)
    blk = _desk_block(secs["3"], desk)
    if blk:
        parts.append("## §3 이 데스크의 누적 교훈\n")
        parts.append(blk)
    else:
        parts.append(f"## §3 이 데스크의 누적 교훈\n\n(아직 없음 — {desk} 블록 미생성)\n")
    if "4" in secs:
        parts.append(secs["4"])
    out = "\n".join(parts)
    return out, {"full": len(raw), "out": len(out), "fallback": bool(calib.get("fallback")),
                 "calib": calib}


def _selftest() -> int:
    """합성 플레이북으로 다이제스트를 검증한다 [2026-11-22 감사 E9] — 실파일은 안 건드린다.

    舊 동작(데스크 뷰에 §2 최신 2건 전문)이면 '성과 전문이 데스크 뷰에 들어갔다'로 FAIL한다.
    """
    import tempfile
    global PB
    big = "  성과수치 " + "가" * 3000
    syn = "\n".join([
        "# T", "", "## §1 공통", "공통 지침", "",
        "## §2 캘리브레이션 (최신: 2026-11-21)", "", "전 데스크 기억:", "",
        "- **★[11/21 최신] 머리기사 A**", big,
        "  **🌊 맥락 문단** 코스피 설명", "  ⇒ **데스크 지침**: 단정 말고 병기한다.",
        "  **🎬 영상**: hunter 커버리지 34%", "  🔴 guru_flows 서술 반대 11건",
        "- **★[11/7 최신] 머리기사 B**", big, "  ⇒ **데스크 규율**: 섹터·베타를 분해한다.",
        "- **[11/1] 항목 C**", "  C 본문", "- **[10/20] 항목 D**", "  D 본문",
        "- **[7/1] 옛 항목 E**", "  옛 본문 PM전용", "",
        "## §3 데스크별", "", "### macro-desk (매크로)", "- 매크로 교훈", "",
        "### research-feed (리서치 피드)", "- 영상 교훈", "",
        "## §4 유지 규약", "- 규약", ""])
    fails = []
    old = PB
    with tempfile.TemporaryDirectory() as td:
        PB = os.path.join(td, "pb.md")
        try:
            with open(PB, "w", encoding="utf-8") as f:
                f.write(syn)
            v, _ = build("macro-desk")
            if "단정 말고 병기한다" not in v or "섹터·베타를 분해한다" not in v:
                fails.append("데스크 지침 줄이 빠졌다")
            if "맥락 문단" not in v:
                fails.append("지침 앞 맥락 줄이 빠졌다")
            if "가" * 3000 in v:
                fails.append("PM용 성과 전문이 데스크 뷰에 들어갔다(舊 결함 E9)")
            if "옛 항목 E" not in v or "옛 본문 PM전용" in v:
                fails.append("옛 항목은 헤드라인만 남아야 한다")
            if "hunter 커버리지" in v:
                fails.append("남의 데스크 키워드 문단이 macro 뷰에 들어갔다")
            if "매크로 교훈" not in v or "영상 교훈" in v:
                fails.append("§3은 자기 블록만이어야 한다")
            r, _ = build("research-feed")
            if "hunter 커버리지" not in r:
                fails.append("research-feed 키워드 문단(🎬·hunter)이 빠졌다")
            g, _ = build("guru-flow-desk")
            if "guru_flows 서술 반대" not in g:
                fails.append("guru-flow-desk 키워드 문단이 빠졌다")
            pm, _ = build("PM")
            if pm.count("가" * 3000) != 2:
                fails.append("PM 뷰는 최신 2건 전문을 유지해야 한다")
            kf, _ = build("macro-desk", keep_full=1)
            if kf.count("가" * 3000) != 1:
                fails.append("--keep-full 1 = 최신 1건 전문(舊 동작)이어야 한다")
            # 지침 표식이 사라진 형식 → 조용한 빈 결과 금지(최신 1건 전문 폴백 + fallback 표시)
            with open(PB, "w", encoding="utf-8") as f:
                f.write(syn.replace("데스크 지침", "메모").replace("데스크 규율", "메모"))
            fb, st2 = build("macro-desk")
            if not st2.get("fallback") or fb.count("가" * 3000) != 1:
                fails.append("지침 표식 0건이면 최신 1건 전문 폴백 + fallback=True여야 한다")
        finally:
            PB = old
    for f in fails:
        print(f"  ❌ {f}")
    print("playbook selftest:", f"FAIL ({len(fails)})" if fails else "PASS (11 checks)")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="데스크별 플레이북 뷰 (토큰 절감)")
    ap.add_argument("--desk", help="데스크 이름 (예: kr-market-desk)")
    ap.add_argument("--keep-full", type=int, default=None,
                    help="§2 캘리브레이션 최신 N건 전문 유지(舊 동작 강제). 생략 = PM 2건 전문 · "
                         "데스크는 지침 다이제스트(2026-11-22 E9)")
    ap.add_argument("--full", action="store_true", help="전문 그대로 출력")
    ap.add_argument("--stats", action="store_true", help="전 데스크 절감량만 표로")
    ap.add_argument("--selftest", action="store_true", help="합성 플레이북으로 다이제스트 검증")
    a = ap.parse_args()

    if a.selftest:
        return _selftest()

    if a.full or (not a.desk and not a.stats):
        print(open(PB, encoding="utf-8").read())
        return 0

    if a.stats:
        raw = len(open(PB, encoding="utf-8").read())
        print(f"{'데스크':<24}{'뷰':>9}{'전문대비':>10}")
        print("─" * 45)
        tot = n = 0
        for d in DESKS:
            _, st = build(d, a.keep_full)
            if d != "PM":           # ★[2026-11-22 감사 E9] 舊 합계는 PM까지 10개를 '9개'로 셌다
                tot += st["out"]
                n += 1
            print(f"{d:<24}{st['out']:>8,}자{st['out']/raw*100:>9.0f}%"
                  + ("  ⚠️폴백" if st.get("fallback") else ""))
        print("─" * 45)
        print(f"{'전문 1회':<24}{raw:>8,}자")
        print(f"{f'데스크 {n}개 뷰 합(PM 제외)':<24}{tot:>8,}자  vs 전문 {n}회 {raw*n:,}자 "
              f"= **{(1-tot/(raw*n))*100:.0f}% 절감**")
        return 0

    out, st = build(a.desk, a.keep_full)
    if not out:
        return 1
    print(out)
    print(f"[playbook] {a.desk}: {st['full']:,}자 → {st['out']:,}자 "
          f"({st['out']/st['full']*100:.0f}%)" + ("  ⚠️폴백" if st.get("fallback") else ""),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
