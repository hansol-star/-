#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selfcheck.py — 데스크 품질 게이트 (dev 작업 커밋·머지 전 스모크 테스트)

정본 스크립트(validate_report·build_app_data·market_data 등 21+개)를 수정한 뒤
"다 됐다" 선언 전에 돌리는 기계 게이트. 은근한 문법·임포트 깨짐이 정본 데이터를
망치는 걸 막는다. 표준 라이브러리만 사용(py_compile) — 포터블.

검사 단계:
  1) py_compile  — 모든 스크립트 문법 컴파일 (문법/들여쓰기 오류 적발)
  2) import      — 각 스크립트를 서브프로세스로 임포트(모듈 최상위 실행 오류 적발; 네트워크 미접속)
  3) --help      — argparse 파서 구성 검증 (1·2가 절대 안 건드리는 __main__ 안쪽)
  4) validate    — validate_report.py 실행(보고서/풀표/밴드/정본버전 게이트)
  5) lookahead   — lookahead_guard.py 실행(미래참조 회귀 가드·FAIL 단계)
  6) guard-self  — guard_selftest.py 실행(가드가 실제로 위반을 잡는지·FAIL 단계)
                   ★9/1: `--selftest`(메타 가드 자신의 검증)를 먼저 돌린다
  7) hooks-self  — .claude/hooks/hooks_selftest.py(git-write-guard 차단·통과 세트 · session-start 경계 ·
                   validate-on-stop · FAIL 단계 · ~3분) ★[2026-11-25 감사 C7]
  8) git-sync    — git_sync.py --selftest(임시 저장소 · ~6분) — **--slow일 때만**(기본은 SKIP으로 표시) ★[감사 C9]

사용:
  python3 .claude/skills/portfolio-desk/scripts/selfcheck.py
  python3 .claude/skills/portfolio-desk/scripts/selfcheck.py --no-validate   # 1~3만
  python3 .claude/skills/portfolio-desk/scripts/selfcheck.py --slow          # + git_sync --selftest(git_sync·훅 수정 시)
  python3 .claude/skills/portfolio-desk/scripts/selfcheck.py --json

종료코드: 0=전부 통과, 1=하나라도 실패. (커밋/머지 전 이게 0인지 확인.)
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import py_compile
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))  # .claude/skills/portfolio-desk/scripts → repo root


def discover_scripts() -> list[str]:
    """.claude/skills/*/scripts/ 아래 모든 .py (selfcheck 자신 제외)."""
    pat = os.path.join(REPO, ".claude", "skills", "*", "scripts", "*.py")
    found = sorted(glob.glob(pat))
    return [p for p in found if os.path.basename(p) != "selfcheck.py"]


def check_compile(path: str) -> tuple[bool, str]:
    try:
        py_compile.compile(path, doraise=True)
        return True, ""
    except py_compile.PyCompileError as e:
        return False, str(e).strip().splitlines()[-1][:200]


def check_import(path: str, timeout: float = 20.0) -> tuple[bool, str]:
    """모듈을 서브프로세스로 임포트해 최상위 실행(임포트·NameError 등) 오류를 잡는다.
    __main__ 가드 안쪽(argparse·네트워크)은 실행되지 않음 → 오프라인·부작용 없음."""
    name = os.path.splitext(os.path.basename(path))[0]
    script_dir = os.path.dirname(path)
    # 스크립트를 직접 실행하면 자기 폴더가 sys.path[0]에 들어간다(sibling import 해소).
    # 그 동작을 그대로 재현해야 `import market_data` 같은 형제 임포트를 오탐하지 않음.
    code = (
        "import importlib.util,sys;"
        f"sys.path.insert(0, {script_dir!r});"
        f"spec=importlib.util.spec_from_file_location({name!r}, {path!r});"
        "m=importlib.util.module_from_spec(spec);"
        "spec.loader.exec_module(m)"
    )
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return False, f"import timeout >{timeout:.0f}s (최상위에서 네트워크/블로킹?)"
    if r.returncode != 0:
        tail = (r.stderr.strip().splitlines() or ["(no stderr)"])[-1]
        return False, tail[:200]
    return True, ""


def has_argparse(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return "argparse" in f.read()
    except Exception:
        return False


def check_cli(path: str, timeout: float = 25.0) -> tuple[bool, str]:
    """`--help`를 실제로 실행해 argparse 정의 자체를 검증한다.

    왜 필요한가 — compile·import 단계는 `if __name__ == "__main__":` 안쪽을 절대
    실행하지 않는다. 그래서 파서를 만들 때만 터지는 결함(help 문자열의 미이스케이프
    `%`, 잘못된 type/choices/default)이 두 단계를 모두 통과해 정본에 남는다.
    실제로 2026-08-02에 dart_disclosure·history_analysis·naver_sentiment 3개가
    `--help`에서 ValueError/TypeError로 죽는 채로 게이트를 통과하고 있었다.

    --help는 파서 구성 직후 SystemExit(0)으로 끝나므로 네트워크·파일 부작용이 없다.
    argparse를 안 쓰는 스크립트는 `--help`가 무시되고 본문이 실행돼버리므로 제외한다.
    타임아웃 = parse_args() 앞에서 무거운 일을 한다는 뜻이라 그 자체가 결함이다.
    """
    if not has_argparse(path):
        return True, "(argparse 미사용 — 생략)"
    try:
        r = subprocess.run([sys.executable, path, "--help"], capture_output=True,
                           text=True, timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return False, f"--help timeout >{timeout:.0f}s (parse_args 앞에서 네트워크/블로킹?)"
    if r.returncode != 0:
        tail = (r.stderr.strip().splitlines() or ["(no stderr)"])[-1]
        return False, tail[:200]
    return True, ""


def run_validate(timeout: float = 120.0) -> tuple[str, str]:
    vp = os.path.join(HERE, "validate_report.py")
    if not os.path.exists(vp):
        return "SKIP", "validate_report.py 없음"
    try:
        r = subprocess.run([sys.executable, vp], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return "FAIL", f"validate timeout >{timeout:.0f}s"
    status = "PASS" if r.returncode == 0 else "FAIL"
    return status, (r.stdout or r.stderr or "").strip()


def run_lookahead(timeout: float = 90.0) -> tuple[str, str]:
    """룩어헤드(미래참조) 회귀 가드 — 접두사 불변성 f(x[:k]) == f(x)[:k].

    ★[8/24 신설] 룩어헤드를 **주석으로 주장**하는 파일이 5개인데 검사 장치가 0개였다
    (외부 리포 검토에서 발견). 우리 구조의 원본 TradingAgents가 같은 자리에서 넘어졌고
    (#1115 — 필터가 한 번도 실행되지 않음) 회귀 테스트로 고정했다.
    **FAIL 단계**로 건다: 룩어헤드는 백테스트 결과 전체를 무효로 만들기 때문에
    배선 감사(WARN)와 달리 게이트를 막아야 한다."""
    lp = os.path.join(HERE, "lookahead_guard.py")
    if not os.path.exists(lp):
        return "SKIP", "lookahead_guard.py 없음"
    try:
        r = subprocess.run([sys.executable, lp], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return "FAIL", f"lookahead timeout >{timeout:.0f}s"
    if r.returncode == 0:
        return "PASS", ""
    out = (r.stdout or r.stderr or "").strip()
    return "FAIL", out[-1200:]


def run_guard_selftest(timeout: float = 240.0) -> tuple[str, str]:
    """가드 자가검증 — **가드가 실제로 위반을 잡는지** 확인한다.

    ★[8/24 신설] 같은 실패가 세 번 반복됐다(8/23 check_repealed_rules 7주 초록불 ·
    8/24 lookahead_guard 픽스처 버그 · 8/24 split_guard 오프라인 무력화). 전부
    **초록불인데 아무것도 안 잡던** 형태다. 그동안 손으로(git stash) 확인하고 주석에만
    남겨 재실행이 불가능했다 — 이 단계가 그 절차를 기계로 고정한다.
    **FAIL 단계**: 가드가 무력해지면 그 뒤의 모든 초록불이 거짓이 되므로 게이트를 막는다."""
    gp = os.path.join(HERE, "guard_selftest.py")
    if not os.path.exists(gp):
        return "SKIP", "guard_selftest.py 없음"
    # ★[9/1] **--selftest를 먼저 돌린다** — 메타 가드 자신이 성한지부터.
    #   9/1 실측: `guard_selftest --selftest`의 테스트 ②가 깨진 채 방치돼 있었다.
    #   INJECTION_TESTS[0]이 check_repealed_rules → check_canonical_facts로 바뀌었는데
    #   주입 메시지가 옛 가드의 패턴에 맞춰 하드코딩돼 있어서다. 게이트가 --selftest를
    #   안 부르니 **아무도 못 봤다** — "가드를 검증하는 가드"가 스스로는 미검증이었다.
    #   ⇒ 8/23의 그 교훈("초록불은 탐지기가 그 형태를 안 본다는 뜻일 수 있다")이
    #     한 층 위에서 그대로 재현된 것이므로, 여기서 한 층 위까지 게이트에 넣는다.
    try:
        rs = subprocess.run([sys.executable, gp, "--selftest"], capture_output=True,
                            text=True, timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return "FAIL", f"guard_selftest --selftest timeout >{timeout:.0f}s"
    if rs.returncode != 0:
        return "FAIL", ("[--selftest 실패 — 메타 가드 자신이 무력하다]\n"
                        + (rs.stdout or rs.stderr or "").strip()[-800:])
    try:
        r = subprocess.run([sys.executable, gp, "--quiet"], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return "FAIL", f"guard_selftest timeout >{timeout:.0f}s"
    if r.returncode == 0:
        m = re.search(r"커버리지: .*", r.stdout or "")
        return "PASS", (m.group(0) if m else "")
    return "FAIL", (r.stdout or r.stderr or "").strip()[-1200:]


def _utf8_env() -> dict:
    """자식 파이썬의 출력 인코딩을 UTF-8로 고정 — 윈도우 파이프 기본(cp949)과 디코딩이 어긋나지 않게."""
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    return e


def run_hooks_selftest(timeout: float = 480.0) -> tuple[str, str]:
    """훅 자가검증 — .claude/hooks/hooks_selftest.py.

    ★[2026-11-25 감사 C7] git-write-guard.sh는 9/1부터 '되돌릴 수 없는 git'을 막는다고 적혀 있었지만 자기 테스트가
    없었다 — 11/22 주입 결과 `push origin +HEAD:main`·`git -C <경로> reset --hard`·`stash`·`add -A`가 전부 통과했다.
    훅은 무인 루틴에도 걸리므로 회귀하면 공유 워킹트리·origin이 같이 깨진다 → **FAIL 단계**.
    bash가 없는 환경(클라우드 CI 등)이면 SKIP으로 **표시**한다(안 돈 검사를 통과처럼 보이게 하지 않는다)."""
    hp = os.path.join(REPO, ".claude", "hooks", "hooks_selftest.py")
    if not os.path.exists(hp):
        return "SKIP", "hooks_selftest.py 없음"
    import shutil as _sh
    if not (_sh.which(os.environ.get("HOOK_BASH", "bash"))):
        return "SKIP", "bash 없음 — 훅 자가검증 미실행"
    try:
        r = subprocess.run([sys.executable, hp], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO, encoding="utf-8", errors="replace",
                           env=_utf8_env())
    except subprocess.TimeoutExpired:
        return "FAIL", f"hooks_selftest timeout >{timeout:.0f}s"
    out = (r.stdout or r.stderr or "").strip()
    if r.returncode == 0:
        m = re.search(r"hooks selftest: .*", out)
        return "PASS", (m.group(0) if m else "")
    return "FAIL", out[-1500:]


def run_git_sync_selftest(enabled: bool, timeout: float = 900.0) -> tuple[str, str]:
    """git_sync.py --selftest — **opt-in(--slow)**.

    ★[2026-11-25 감사 C9] K1·C1을 만든 바로 그 도구의 회귀가 게이트에 없었다. 다만 임시 저장소에서 git을 수백 번
    띄워 ~6분이 걸린다 — 매 커밋 게이트에 넣으면 게이트를 건너뛰는 습관이 생긴다(그게 더 위험하다).
    ⇒ 기본은 SKIP으로 **보이게** 남기고, git_sync·훅·루틴 런처를 고친 커밋은 `--slow`로 돌린다(docs/dev_workflow.md).
    켜면 FAIL 단계다."""
    gp = os.path.join(HERE, "git_sync.py")
    if not os.path.exists(gp):
        return "SKIP", "git_sync.py 없음"
    if not enabled:
        return "SKIP", "기본 생략(~6분) — git_sync·훅·런처를 고쳤으면 `selfcheck.py --slow`"
    try:
        r = subprocess.run([sys.executable, gp, "--selftest"], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO, encoding="utf-8", errors="replace",
                           env=_utf8_env())
    except subprocess.TimeoutExpired:
        return "FAIL", f"git_sync --selftest timeout >{timeout:.0f}s"
    out = (r.stdout or r.stderr or "").strip()
    if r.returncode == 0:
        m = re.search(r"git_sync selftest: .*", out)
        return "PASS", (m.group(0) if m else "")
    return "FAIL", out[-1500:]


def run_wiring(timeout: float = 90.0) -> tuple[str, str]:
    """배선 감사 — '만들었는데 아무 데스크도 안 부르는' 스크립트 검출.
    ★[8/22 신설] broker_reports가 7/30부터 멀쩡히 돌면서(60일 89건) 어떤 데스크도
    안 읽고 있었다 — 사람 기억에 맡기면 또 생긴다. **WARN 단계**(게이트를 막지는 않는다):
    신규 도구를 만든 직후엔 배선 전 상태가 정상이라 FAIL로 막으면 개발을 방해한다."""
    wp = os.path.join(HERE, "wiring_audit.py")
    if not os.path.exists(wp):
        return "SKIP", ""
    try:
        r = subprocess.run([sys.executable, wp, "--quiet"], capture_output=True, text=True,
                           timeout=timeout, cwd=REPO)
    except subprocess.TimeoutExpired:
        return "SKIP", "wiring timeout"
    out = (r.stdout or "")
    m = re.search(r"미배선\(예상밖\) (\d+)", out)
    n = int(m.group(1)) if m else 0
    if n == 0:
        return "PASS", ""
    block = out[out.find("🔴"):out.find("→ 담당")] if "🔴" in out else out[-400:]
    return "WARN", block.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="데스크 품질 게이트 (커밋·머지 전 스모크)")
    ap.add_argument("--no-validate", action="store_true", help="validate_report 단계 생략")
    ap.add_argument("--no-import", action="store_true", help="import 단계 생략(문법만)")
    ap.add_argument("--no-cli", action="store_true", help="--help(argparse) 스모크 생략")
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    ap.add_argument("--slow", action="store_true",
                    help="git_sync.py --selftest(~6분)까지 돌린다 — git_sync·훅·루틴 런처를 고친 커밋용(감사 C9)")
    ap.add_argument("--no-hooks", action="store_true",
                    help="hooks_selftest 단계 생략(~3분 · 생략하면 SKIP으로 표시된다)")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="통과한 항목은 숨기고 문제·결론만 (세션 토큰 절감 — 규약: docs/dev_workflow.md §1c)")
    args = ap.parse_args()

    scripts = discover_scripts()
    results = []
    for p in scripts:
        rel = os.path.relpath(p, REPO)
        ok_c, msg_c = check_compile(p)
        row = {"script": rel, "compile": ok_c, "compile_msg": msg_c,
               "import": None, "import_msg": "", "cli": None, "cli_msg": ""}
        if ok_c and not args.no_import:
            ok_i, msg_i = check_import(p)
            row["import"] = ok_i
            row["import_msg"] = msg_i
        if ok_c and not args.no_cli:
            ok_h, msg_h = check_cli(p)
            row["cli"] = ok_h
            row["cli_msg"] = msg_h
        results.append(row)

    val_status, val_out = ("SKIP", "") if args.no_validate else run_validate()

    def failed(r):
        return (not r["compile"]) or (r["import"] is False) or (r["cli"] is False)

    fails = [r for r in results if failed(r)]
    la_status, la_out = run_lookahead()
    gs_status, gs_out = run_guard_selftest()
    # ★[2026-11-25 감사 C7·C9] 훅 자가검증(FAIL 단계) · git_sync 자가검증(--slow 옵트인 · 켜면 FAIL 단계)
    hk_status, hk_out = ("SKIP", "--no-hooks로 생략") if args.no_hooks else run_hooks_selftest()
    sy_status, sy_out = run_git_sync_selftest(args.slow)
    gate_ok = (not fails and val_status in ("PASS", "SKIP")
               and la_status in ("PASS", "SKIP") and gs_status in ("PASS", "SKIP")
               and hk_status in ("PASS", "SKIP") and sy_status in ("PASS", "SKIP"))

    if args.json:
        print(json.dumps({"scripts": results, "validate": val_status,
                          "validate_out": val_out, "lookahead": la_status, "guard_selftest": gs_status,
                          "hooks_selftest": hk_status, "git_sync_selftest": sy_status, "ok": gate_ok},
                         ensure_ascii=False, indent=2))
        return 0 if gate_ok else 1

    # ── 출력 ────────────────────────────────────────────────────────────
    # `--quiet` 규약 [9/1 신설]: **통과한 항목만 숨긴다.**
    #   전부 초록일 때 99줄의 `compile ✅ import ✅ --help ✅`는 정보량이 0인데
    #   매 게이트 실행마다 ~7,700자(≈2,200토큰)를 세션에 밀어넣는다(9/1 실측: 전체 9,609자).
    #   ⚠️ 숨기는 것은 **통과**뿐이다. 실패·건너뜀은 quiet에서도 반드시 나온다 —
    #      "안 돈 검사"를 "통과한 검사"처럼 보이게 만들면 그게 8/22의 그 실패다.
    n_fail = sum(1 for r in results if failed(r))
    n_skip = sum(1 for r in results if r["import"] is None or r["cli"] is None)
    if args.quiet:
        print(f"=== selfcheck: 스크립트 {len(scripts)}개 — 실패 {n_fail}"
              + (f" · 단계건너뜀 {n_skip}" if n_skip else "") + " ===")
    else:
        print(f"=== selfcheck: {len(scripts)}개 스크립트 ===")
    for r in results:
        c = "✅" if r["compile"] else "❌"
        i = "·" if r["import"] is None else ("✅" if r["import"] else "❌")
        h = "·" if r["cli"] is None else ("✅" if r["cli"] else "❌")
        mark = "" if not failed(r) else "  ← FAIL"
        if args.quiet and not failed(r):
            continue
        print(f"  compile {c}  import {i}  --help {h}   {r['script']}{mark}")
        if not r["compile"]:
            print(f"        └ compile: {r['compile_msg']}")
        if r["import"] is False:
            print(f"        └ import:  {r['import_msg']}")
        if r["cli"] is False:
            print(f"        └ --help:  {r['cli_msg']}")

    if not args.no_validate:
        icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "·"}[val_status]
        print(f"\n=== validate_report: {icon} {val_status} ===")
        if val_status == "FAIL":
            print(val_out[-1500:])

    icon_la = {"PASS": "✅", "FAIL": "❌", "SKIP": "·"}[la_status]
    print(f"\n=== 룩어헤드 가드: {icon_la} {la_status} ===")
    if la_status == "FAIL":
        print(la_out)
        print("   (접두사 불변성 위반 = 미래 데이터가 과거 산출을 바꿨다. "
              "픽스처 오류일 수도 있으니 lookahead_guard.synth_dates 주석 참조)")

    icon_gs = {"PASS": "✅", "FAIL": "❌", "SKIP": "·"}[gs_status]
    print(f"\n=== 가드 자가검증: {icon_gs} {gs_status} ===")
    if gs_status == "FAIL":
        print(gs_out)
        print("   (가드가 무력해지면 그 뒤의 초록불이 전부 거짓이 된다. "
              "`guard_selftest.py --selftest`로 메타 가드 자신도 점검)")
    elif gs_out:
        print(f"   {gs_out}")

    # 훅·git_sync 자가검증 — SKIP도 quiet에서 반드시 보인다(안 돈 검사를 통과처럼 보이게 하지 않는다 · §1c)
    for title, st, out, hint in (
            ("훅 자가검증(hooks_selftest)", hk_status, hk_out,
             "git-write-guard 차단·통과 세트나 session-start 경계가 깨졌다 — `python .claude/hooks/hooks_selftest.py`"),
            ("git_sync 자가검증(--slow)", sy_status, sy_out,
             "체크아웃 동기화·발행 시나리오가 깨졌다 — `python .claude/skills/portfolio-desk/scripts/git_sync.py --selftest`")):
        icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "·"}[st]
        print(f"\n=== {title}: {icon} {st} ===")
        if st == "FAIL":
            print(out)
            print(f"   ({hint})")
        elif out:
            print(f"   {out}")

    w_status, w_out = run_wiring()
    if w_status == "WARN":
        print("\n=== 배선 감사: ⚠️ WARN — 아무 데스크도 안 부르는 스크립트가 있다 ===")
        print(w_out)
        print("   (게이트는 막지 않는다. 배선하거나 wiring_audit.EXPECTED_UNWIRED에 이유와 함께 등록)")
    elif w_status == "PASS":
        print("\n=== 배선 감사: ✅ 미배선 없음 ===")

    print("\n" + ("✅ GATE PASS — 커밋·머지 OK" if gate_ok
                  else f"❌ GATE FAIL — {len(fails)}개 스크립트 오류"
                       + ("" if val_status != "FAIL" else " + validate FAIL")
                       + ("" if la_status != "FAIL" else " + 룩어헤드 FAIL")
                       + ("" if gs_status != "FAIL" else " + 가드 자가검증 FAIL")
                       + ("" if hk_status != "FAIL" else " + 훅 자가검증 FAIL")
                       + ("" if sy_status != "FAIL" else " + git_sync 자가검증 FAIL")))
    return 0 if gate_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
