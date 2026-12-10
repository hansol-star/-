#!/usr/bin/env python3
"""wiring_audit.py — 도구 배선 감사: '만들었는데 아무도 안 부르는' 스크립트를 잡는다

배경 [8/22 정훈 지시 "다양한 스킬이나 기능들 다 잘 사용되고 있는지"]:
  수동 감사에서 **`broker_reports.py`가 7/30부터 멀쩡히 돌고 있었는데(60일 89건 실측)
  어떤 데스크도 안 읽고 있었다**는 게 드러났다. CLAUDE.md가 *"증권사 리포트가 그 위에
  얹힌다"*고 선언까지 해둔 상태였다. `ma_board.py`(정훈 8/4 지시)도 같은 상태였다.
  = 8/12 교훈 **"쓰는 쪽과 읽는 쪽이 갈리면 데이터는 조용히 사라진다"**의 재현이고,
  8/2 **"오더북에 들어간 것만 집행된다"**의 도구 버전이다.
  ⇒ 이 감사를 사람의 기억이 아니라 **기계**가 매번 하게 만든다.

판정 ①**스크립트 단위**: 각 스크립트가 **호출처**(에이전트 md · 스킬 SKILL.md · routines.md ·
      다른 스크립트)에서 언급되는지 본다. 0이면 UNWIRED.
판정 ②**기능 단위** [8/24 신설]: 배선된 스크립트라도 **어떤 기능이 불리는지**까지 본다.
      ★[8/24 실사고] `trades.py --realized`(손익비)를 자동화했는데 지시층은 `--reconcile`(수량 대사)만
        부르고 있었다. 스크립트 단위로는 "6곳에서 불림 = 배선됨"이라 **이 감사가 못 잡았다.**
        = 8/12 *"쓰는 쪽과 읽는 쪽이 갈리면 데이터는 조용히 사라진다"* 가 도구 **내부**에서 재현된 것.
      ⇒ `store_true` 플래그(= 산출 모드)를 추출해, 스크립트명이 나온 줄 근처에서 그 플래그가
        불리는지 본다. 안 불리면 **기능 미배선**(INFO) — 게이트를 막지는 않되 목록으로 드러낸다.
      ⚠️ docs/·CLAUDE.md 언급은 호출처로 **안 친다** — 문서에 적혀 있다고 실행되지 않는다.
         (broker_reports가 정확히 그 함정이었다: 문서 8곳·CLAUDE.md 1곳, 호출처 0곳.)

EXPECTED_UNWIRED = 배선이 없는 게 **정상**인 것들(일회성 검정·백필·수동 유틸).
  여기 없는데 UNWIRED로 잡히면 둘 중 하나다 — 배선을 빠뜨렸거나, 이 목록에 등록해야 하거나.
  **아무 판단 없이 목록에 추가하지 말 것.** 등록은 "이건 상시로 안 불려도 된다"는 선언이다.

사용:
  python3 wiring_audit.py            # 표 + 요약
  python3 wiring_audit.py --strict   # UNWIRED가 있으면 exit 1 (selfcheck 게이트용)
  python3 wiring_audit.py --json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "..", "..", ".."))
SC = os.path.join(ROOT, ".claude", "skills", "portfolio-desk", "scripts")

# 배선 없는 게 정상인 것 — 이유를 반드시 적는다(적을 이유가 없으면 배선이 필요한 것이다)
EXPECTED_UNWIRED = {
    "desk_v2.py":               "close_reconcile.py가 평일 16:10·20:10에 `push`로 부른다(12/11 전환) — 문서 호출이 아니라 코드 호출",
    "zone_limit_test.py":        "일회성 검정(11/9 · 낙폭군 즉시 매수 vs 아래 지정가 · GEV 존 재정의 d271) — 사전등록 가설 기각(8검정 p≥0.91). "
                                  "결과 정본 = docs/research/gev_zone_2026-11-09.md·trials.jsonl `gev_zone_limit_result`. 데이터 = bottom_study 캐시. 재현용으로 남는다",
    "nonai_slot_test.py":       "일회성 검정(11/7 · 미국 매수 순서 비AI 칸 · Ken French 12·49산업 1926~) — 전체 Holm 0.21로 채택 요건 미달. "
                                  "결과 정본 = docs/research/nonai_slot_test_2026-11-07.md·trials.jsonl `nonai_slot_result`. 재현용으로 남는다",
    "bottom_fundamentals.py":    "일회성 검정(11/5 · 낙폭군 × 룰2 3중조건, 미국 한정) — 가설 기각. 결과 정본 = docs/research/bottom_fundamentals_2026-11-05.md·trials.jsonl. "
                                  "bottom_study의 형제인데 형제만 등록되고 이건 빠져 있었다(11/7 점검 — 8/12 '옆에 남은 형제' 교훈 재발). 재현용으로 남는다",
    "bottom_study.py":           "일회성 검정(11/5 · 낙폭주 바닥 신호 10년) — 결과 정본 = docs/research/bottom_study_2026-11-05.md·trials.jsonl. "
                                  "신호 정의는 market_scan.bottom_flags()가 import해 매 스캔 역발상 목록에 표시한다(데스크는 market_scan 산출물을 읽는다).",
    "git_sync.py":                "git 라이브러리(10/16) — close_reconcile.commit()이 import해 자기 파일을 origin/main 위 임시 인덱스 커밋으로 올린다(로컬 main 갈라짐 방지). "
                                  "산출물 파일이 없으니 데스크가 읽을 것도 없다. 수동 CLI = 대화형 세션이 공유 워킹트리에서 자기 경로만 올릴 때(-m · --ff-only)",
    "live_quotes.py":             "앱 전용 실시간 시세층(9/21) — 소비자는 데스크가 아니라 **폰 앱**(app/live.json)이다. "
                                  "호출 경로 = 클라우드 .github/workflows/deploy-app.yml(평일 5~10분 스케줄) + 로컬 price_watch.py "
                                  "--once 끝의 --kick(배포본 8분+ 낡으면 워크플로 깨움). 데스크 시세 정본은 계속 market_data.py다 — "
                                  "live.json은 커밋하지 않는 휘발성 파생물이라 보고서 근거로 인용하지 않는다",
    "ladder_dca_test.py":         "일회성 룰 검정 — 룰1 국내 사다리 vs 같은 원화 DCA3/6/12·SAME 대조군(9/30 I, AQR buy-the-dip 반증). 판정 REPLACE→DCA6(제안·정훈 승인 대기). 결론은 docs/research/ladder_dca_test_2026-09-30.md에 박히고 스크립트는 재현용으로 남는다",
    "trial_registry.py":          "수동 원장 유틸 — 룰 검정을 돌리기 전 --add로 등록, 채택 판단 때 --list로 Holm 보정 p 확인(9/30 H · 8/5 절차 ④ 제안). 룰 가설이 생길 때만 부른다. 원장 = data/research/trials.jsonl",
    "blind_rescore.py":           "분기 수동 점검 — 이름 가린 재무 패킷으로 별점 재채점해 보유 인플레이션 측정(9/30 J). --build → 격리 채점 → --compare. 분기 1회 tasks.json 할 일로 돈다",
    "tax_tracker.py":             "연말 수동 점검 — 해외주식 실현손익·잔여 공제·이익실현 재매수 계획·연금 공제표(9/30 K). 12월 R3·tasks.json 12/29 할 일이 부른다(매 세션 부를 이유 없음)",
    "risk_cap_test.py":           "일회성 룰 검정 — 단일종목 위험 기여 상한 vs 비중 상한 vs 대조군(9/30 시스템 평가 B). 결과 기각(③ KR·US 부호 갈림, Sharpe≈0). 결론은 docs/research/risk_cap_test_2026-09-30.md에 박히고 스크립트는 재현용으로 남는다",
    "flow_signal_test.py":        "일회성 검정 — 외인·기관 동반 순매수·외인보유율 변화 → 이후 20·60일 초과수익(11/20 정훈 현대차 질문 · 사전등록 flow_signal · 4변형 전부 기각). 결론은 docs/research/flow_signal_test_2026-11-20.md에 박혔고, 수급 신호를 다시 논의할 때만 재현용으로 돌린다(`--cached`)",
    "ipo_baseline.py":            "일회성 측정 — 대형 IPO 12건 첫날 시초가 진입 기저율(11/19 앤트로픽 상장 대응). `--short` = 상장 초반 단기 매매 20 변형(사전등록 ipo_flip · 11/20 전부 기각). 결론은 docs/research/anthropic_ipo_plan_2026-11-19.md에 박혔고, 다음 대형 IPO(오픈AI 등) 때 재현용으로 돌린다",
    "sector_cap_test.py":         "일회성 검정 — 반도체 섹터 상한 트림(T35·T25·T0) vs 보유(11/21 d285 안건 · 49산업 1926~ · 채택 후보지만 크기 작음). 결론 = docs/research/sector_cap_2026-11-21.md·trials `sector_cap_result`. 재현용으로 남는다",
    "pct_exit_test.py":           "일회성 검정 — 매수가 대비 +X% 익절/-Y% 손절 24개 변형 vs 보유(11/19 d282 · 전부 기각). 결론은 docs/research/pct_exit_test_2026-11-19.md와 룰8에 박혔고, 가격 기준을 다시 논의할 때만 재현용으로 돌린다. 매 보고서 판정은 exit_rules.py가 한다",
    "trim_limit_test.py":         "일회성 실측 — 트림 지정가(+k%) vs 시장가 vs 홀드를 같은 차트 국면에서 비교(9/23 d210). 결론은 docs/research/trim_limit_test_2026-09-23.md에 박히고 스크립트는 재현용으로 남는다. 트림가를 새로 정할 때만 다시 돌린다",
    "ladder_variants_test.py":    "일회성 룰 검정 — d205 후속 두 질문(국내 실탄 유보 · 미국 낙폭 사다리)을 8/5 3단 절차 + 대조군으로 판정(9/22). 결론은 docs/research/ladder_variants_2026-09-22.md와 crash_tf §2b에 박히고 스크립트는 재현용으로 남는다",
    "us_track_test.py":           "일회성 룰 검정 — 룰1 사다리(코스피 낙폭)가 미국주 매수까지 게이팅하는 게 맞는지 8/5 3단 절차로 판정(9/21). d0_test·ratchet_test와 같은 성격 — 결론은 docs/research/us_track_test_2026-09-21.md와 crash_tf §2b에 박히고 스크립트는 재현용으로 남는다. 룰 가설이 새로 생길 때만 다시 돌린다",
    "d0_test.py":                 "일회성 룰 검정 — 룰1 사다리에 D0(-20%) 단계를 신설할지 8/5 3단 절차(집계→에피소드→횡단면)로 판정(9/9). ratchet_test·storm_pct 검정과 같은 성격이며, 결론이 crash_tf §2b 정본에 박히고 스크립트는 재현용으로 남는다. 매 세션 부를 이유가 없다 — 룰 변경 가설이 새로 생길 때만 다시 돌린다",
    "ytdlp_bin.py":             "순수 라이브러리 — yt-dlp 실행 경로 해석기(8/31). 자체 산출물이 없고 hunter_latest·api_health·fetch_youtube가 import해서 쓴다. 데스크가 읽을 결과물이 없는 것이 정상이며, 생존 판정은 api_health의 'yt-dlp 스트림' 항목이 한다",
    "kst_now.py":                 "순수 시각 유틸 — 날짜 앵커링용 KST 실측(8/31). 지시층(SKILL §0·routines)이 세션 0단계에서 직접 부르는 커맨드라 데스크 산출물이 없다. 舊 `TZ=Asia/Seoul date`가 윈도우에서 UTC로 9시간 밀리는 것의 대체",
    "toss_import.py":             "체결 원장 재구성 — 토스 API 체결 이력을 trades.jsonl로 옮기는 "
                                  "**수동 임포트 유틸**(8/31). 원장을 통째로 갈아끼우므로 "
                                  "자동 호출 대상이 아니다(--write 없이는 dry-run). 데스크가 읽는 것은 "
                                  "이 도구의 산출물이 아니라 trades.py가 재생한 원장이다. "
                                  "신규 체결의 상시 반영 경로는 trades.py --add",
    "local_doctor.py":            "이전 프리플라이트 — 새 기계 첫 세션에 사람이 1회 돌리는 수동 유틸(8/31). "
                                  "네트워크를 안 쓰고 어떤 산출물도 안 만들어서 데스크가 읽을 것이 없다. "
                                  "정본 = docs/local_migration.md §2d 0단계",
    "frr_validate.py":            "일회성 검정 — 외국인 지분율 프록시 품질(7/22)",
    "guard_selftest.py":          "메타 가드 — selfcheck가 6단계로 직접 호출(8/24). "
                                  "가드를 검증하는 도구라 데스크가 읽을 산출물이 아니다",
    "split_guard.py":             "가드 라이브러리 — financials가 채점 제외에 직접 쓰고 "
                                  "validate_report가 WARN으로 표면화(8/24). 데스크가 읽을 산출물이 아니다",
    "lookahead_guard.py":         "dev 게이트 도구 — selfcheck가 5단계로 직접 호출(8/24). "
                                  "데스크가 아니라 커밋 전 게이트가 부르는 층위라 지시층 배선이 없는 게 정상",
    "trend_rules_test.py":        "일회성 검정 — 200일선·시계열 모멘텀·52주 고점 근접도 vs 같은 노출·위약·PBO(11/1 공부, 측정 전용)",
    "ma_test.py":                 "일회성 검정 — 이평 배열의 조건부 기저율(8/4)",
    "sizing_backtest.py":         "일회성 백테스트 — vol_sizing 감산 검증(7/21, 결과: 감산 폐기)",
    "snapshot_state_backfill.py": "일회성 백필 — 과거 스냅샷 소급 태깅(7/21)",
    "multiple_backtest.py":       "주기적 검증 — 목표가 배수 역사 검정(self-review 재량)",
    "star_validate.py":           "주기적 검증 — 별점 예측력 재검정(self-review 재량)",
    "export_financials_xlsx.py":  "수동 유틸 — 정훈이 엑셀로 요청할 때만",
    "read_doc.py":                "수동 유틸 — 정훈이 PDF·문서를 줄 때만",
    "short_borrow.py":            "⏸️ KRX가 데이터센터 IP 차단 — 로컬 이전 후 배선(8/22 재확인)",
    "wiring_audit.py":            "이 감사 도구 자신",
    # ── 라이브러리: 데스크가 직접 부르지 않고 다른 스크립트가 import 한다 ──
    "cli_common.py":              "라이브러리 — 22개 스크립트 공용 CLI/포맷",
    "ta_core.py":                 "라이브러리 — 기술지표 코어(chart_read·naver_chart가 import)",
    "value_core.py":              "라이브러리 — 선반영 판정 코어(us_value·naver_value가 import)",
    "edgar_facts.py":             "라이브러리 — EDGAR XBRL 취득(financials·guidance 등이 import)",
    "yahoo_facts.py":             "라이브러리 — Yahoo 재무 취득(financials가 import)",
    "flow_edge.py":               "라이브러리 — 수급 엣지 계산(naver_chart가 import)",
    "web_shot.cjs":               "라이브러리 — web_shot.py가 부르는 Playwright 헬퍼",
    "browser_captions.cjs":       "라이브러리 — hunter_latest가 부르는 자막 폴백 헬퍼",
    "ratchet_test.py":            "일회성 검정 — RESET vs 래칫(7/31, 결과: RESET 채택)",
    "selfcheck.py":               "dev 세션의 상위 게이트 — 사람이 직접 부른다(CLAUDE.md 명시)",
}

# 기능 단위 감사에서 **제외**할 유틸 플래그 — 산출 모드가 아니라 형식·편의다
UTIL_FLAGS = {
    "--json", "--save", "--help", "--dry-run", "--force", "--verbose", "--quiet",
    "--debug", "--all", "--strict", "--refresh", "--append", "--backfill", "--selftest",
    "--negative", "--no-network", "--coverage", "--features", "--full", "--pooled",
}

# ★[9/29 d216] 판정 기준 — 정본 = docs/dev_workflow.md §1d「기능 미배선 판정 기준」.
#   25→44건(4주 연속 증가)의 절반이 **형태만 보고도 결손이 아닌 플래그**였다. 이 셋은 이름 규칙으로
#   기계 분류하고, **건수는 숨기지 않고 따로 출력**한다(일괄 등록으로 숫자만 낮추는 것 = 기각안).
#     ① 반전  `--no-*`   — 기본 경로를 끄는 스위치. 기본 실행이 정본이므로 '안 쓰임'이 정상.
#     ② 부분  `--*-only` — 기본 산출의 부분집합. 기본 실행이 이미 그 산출을 포함한다.
#     ③ 진단  `--status`·`--stats`·`--list` — 운영자 점검용. 데스크가 읽을 산출물이 아니다.
#   그 밖의 플래그는 EXPECTED_UNUSED_FEATURES에 **개별 이유**로 등록하거나 지시층에 배선한다.
DIAG_FLAGS = {"--status", "--stats", "--list"}


def _auto_class(flag: str) -> str | None:
    if flag.startswith("--no-"):
        return "반전"
    if flag.endswith("-only"):
        return "부분"
    if flag in DIAG_FLAGS:
        return "진단"
    return None


# "이 기능은 상시로 안 불려도 정상" — 이유를 반드시 적는다(EXPECTED_UNWIRED와 같은 문법)
EXPECTED_UNUSED_FEATURES = {
    ("trades.py", "--add"):          "체결 기입 — 정훈이 체결을 알릴 때만 사람이 실행",
    ("decisions.py", "--add"):       "결정 등재 — 세션 중 PM이 판단해 실행",
    ("wiring_audit.py", "--strict"): "게이트용 종료코드 모드 — selfcheck가 내부적으로 판단",
    ("history_backfill.py", "--fix"): "감사 불일치 수동 교정 — 사람이 값을 확인한 뒤에만. 무인 경로(스케줄러·루틴)에 배선 금지",
    ("toss_snapshot.py", "--raw"):   "디버그 출력",
    ("toss_snapshot.py", "--insecure"): "TLS 우회 — 평시 금지",
    ("api_health.py", "--quick"):    "빠른 모드 — 기본 실행이 정본",
    ("broker_reports.py", "--keep-pdf"): "PDF 보존 — 디스크 절약상 평시 미사용",
    ("build_dashboard.py", "--no-vol"): "부분 렌더 옵션",
    ("chart_read.py", "--index-only"): "지수만 — 기본 실행이 종목 포함 정본",
    ("capitulation_validate.py", "--naver"): "검증 경로 선택 — 일회성 검정(7/30) 내부 옵션",
    ("capitulation_validate.py", "--vix"):   "검증 경로 선택 — 일회성 검정(7/30) 내부 옵션",
    ("edgar_search.py", "--routine"): "루틴 프리셋 — 데스크가 --q/--events를 직접 쓴다",
    # ── [9/29 d216 재분류] 개별 사유 ─────────────────────────────────
    ("tranche_rules.py", "--us-execute"): "미국 트랙 회차 체결 기입 — 정훈이 체결을 알릴 때만(trades --add와 같은 성격)",
    ("tranche_rules.py", "--kr-execute"): "국내 트랙 회차 체결 기입 — 정훈이 체결을 알릴 때만(--us-execute의 형제). ★[10/3 R3] 9/29 d216이 --us-execute만 등록하고 이 형제를 빠뜨려 2주간 유일한 '기능 미배선'으로 남아 있었다 — 8/12 교훈('그 도구만 고치고 옆에 남은 형제를 못 본다')의 재발. 룰6이 국내 집행을 0원으로 막는 동안 호출 자체가 생기지 않는다",
    ("target_reset.py", "--calibrated"):  "10/12 정훈 승인으로 기본 ON(d242) — 호환용 플래그라 호출처 없음이 정상",
    ("target_reset.py", "--uncalibrated"): "보정 없는 고정 계수 비교용 — 사람이 볼 때만",
    ("r2_brief.py", "--all-orders"):      "종결 오더까지 보는 사람용 조회 — 브리핑 정본은 미결 오더만",
    ("rule_tracker.py", "--history"):     "원장 요약 사람용 — R3 정본은 --score",
    ("rule_tracker.py", "--multi"):       "11지수 풀링 백테스트(7/30 일회성 검정 · crash_tf 인용) — 룰 가설이 새로 생길 때만",
    ("price_watch.py", "--baseline"):     "도입 시 1회 기준선 기록(발송 없음)",
    ("refresh_stale.py", "--check"):      "dry-run — 무엇을 갱신할지만 본다",
    ("hunter_latest.py", "--all-dates"):  "RSS 전체 수동 백필 — RSS는 8/12부터 404, 복구는 --catchup이 정본",
    ("hunter_audit.py", "--emit-ids"):    "누락 ID 파이프 출력 — 수동 복구용",
    ("watch_calls.py", "--unmapped"):     "종목명 매핑 실패 진단",
    ("yt_frames.py", "--thumbs"):         "썸네일만 받는 경량 모드 — 화면 판독이 필요할 때 사람이 고른다",
    ("toss_snapshot.py", "--orders"):     "코드층 호출(toss_import.py) — 체결 원장 채우기. 지시층에서 직접 부를 이유 없음",
    ("market_log.py", "--backfill-snapshots"): "일회성 소급 축적",
    ("live_quotes.py", "--print"):        "표 출력 디버그 — 앱 전용 층이라 보고서 인용 금지(CLAUDE.md)",
    ("notify.py", "--brief"):             "JD-brief 스케줄러가 $Notify 변수로 호출(register_tasks.ps1) — 감사 정규식이 변수 간접호출을 못 본다",
    ("drawdown_history.py", "--base-rates"): "기저율 요약만 — 기본 실행이 포함",
    ("portfolio_stats.py", "--corr"):     "상관행렬 전체 덤프 — 리스크 데스크는 기본 요약(최상위 상관쌍)을 쓴다",
    ("ma_board.py", "--indexes"):         "지수 추세는 chart_read(지수 포함 기본)가 담당",
    ("naver_sentiment.py", "--discourse"): "측정 전용 축 — 보고서 템플릿에 자리가 없다. 쓰려면 템플릿부터(룰 승격 금지)",
    # ── [11/7 시스템 점검] 등록 — 셋 다 '사람이 체결·판정 순간에만' 부르는 형제 플래그 ──
    ("tranche_rules.py", "--close"):      "--us-execute의 수식어(회차를 이 체결로 닫는다) — 체결을 기입할 때만 붙인다. 필수 여부는 CLAUDE.md 가드표·check_us_ledger가 판정(새 회차 첫 체결 = --budget 또는 --close). --us-execute와 같은 성격이라 지시층 호출처가 없는 게 정상",
    ("idea_inbox.py", "--stale"):         "사람용 조회 — 같은 판정(new 7일 초과)을 validate_report.check_idea_inbox가 원장을 직접 읽어 WARN으로 낸다. 지시층이 이 플래그를 부를 이유가 없다",
    ("market_scan.py", "--commit"):       "수동 단독 실행 때 결과만 origin/main에 올리는 유틸(git_sync) — 스킬 경로(--if-stale --to-inbox)는 보고서 커밋에 같이 실린다",
}

CALLER_GLOBS = [
    ".claude/agents/*.md",
    ".claude/skills/*/SKILL.md",
    "docs/routines.md",
    # ★[9/1] 런처 추가 — 경로 B 이후 **무인 루틴을 실제로 실행하는 주체**가 이 .ps1이다.
    #   여기서 부르는 스크립트(notify.py 등)를 '아무도 안 부른다'로 판정하면 오탐이고,
    #   반대로 여길 안 보면 런처에서만 부르던 도구가 배선 감사의 사각에 남는다.
    ".claude/routines/*.ps1",
    "docs/desk_playbook.md",   # 전 데스크가 Task 0에서 읽는 공통 지침 = 지시층
    # ★[9/29 d216] 클라우드 실행 주체 — live_quotes --kick 등이 여기서만 불린다
    ".github/workflows/*.yml",
]

# ★[9/29 d196] 실행 주체 축 — '지시층에 있다'와 '그 지시층이 실제로 돈다'는 다르다.
#   9/19 R3 실사고: 9/10 분업으로 평일 실행이 C2로 옮겨갔는데 9/4에 R1·R2 섹션에 붙인 누적 단계가
#   따라 움직이지 않아 2주간 아무도 안 불렀다. 이 감사는 routines.md에 **텍스트가 있으니 배선됨**으로 셌다.
#   ⇒ routines.md를 `### <ID>.` 루틴 섹션으로 쪼개 따로 세고, 상태표(`<!-- routine-status -->`)에서
#     정지(dormant)로 선언된 섹션**에서만** 불리는 스크립트·기능을 DORMANT로 올린다.
#   ⇒ 상태표 자체가 낡는 것은 `--live`가 작업 스케줄러 실측과 대조해 잡는다(로컬 루틴 한정).
ROUTINES_MD = os.path.join(ROOT, "docs", "routines.md")
_SEC_RE = re.compile(r"(?m)^### (R\d|C\d)\b")
_STATUS_RE = re.compile(r"<!--\s*routine-status\s*(.*?)-->", re.S)


def routine_status(text: str) -> dict:
    """routines.md 상태표 → {"R1": "active", "R4": "dormant", ...}. 없으면 빈 dict(=전부 active 취급)."""
    m = _STATUS_RE.search(text)
    if not m:
        return {}
    out = {}
    for rid, st in re.findall(r"\b([RC]\d)\s*=\s*([a-z]+)", m.group(1)):
        out[rid] = st
    return out


def routine_executor(text: str) -> dict:
    """routines.md 실행 상태표의 '실행 주체' 칸 → {"R3": "클라우드 `trig_…` (…)", ...}.

    ★[11/7] live_check가 R3(클라우드 이전·로컬 Disabled)를 매번 🟡로 올렸다 — 표에 이미 '클라우드'라고
    적혀 있는데 그 칸을 안 읽었기 때문. 경고가 상시 켜져 있으면 진짜 경고(클라우드도 로컬도 안 도는 루틴)가
    그 소음에 묻힌다."""
    out = {}
    for rid, who in re.findall(r"^\|\s*([RC]\d)\s*\|[^|\n]*\|\s*([^|\n]+?)\s*\|\s*$", text, re.M):
        out[rid] = who
    return out


def split_routines(path: str, text: str) -> list[tuple[str, str]]:
    """routines.md를 루틴 섹션별 가짜 파일로 쪼갠다: `docs/routines.md#R4` 등.

    섹션 경계 = 다음 `### R|C` 또는 `## ` 제목. 섹션 밖 본문은 `#common`(활성 취급)."""
    heads = [(m.start(), m.group(1)) for m in _SEC_RE.finditer(text)]
    if not heads:
        return [(path, text)]
    parts, cursor, common = [], 0, []
    for i, (pos, rid) in enumerate(heads):
        common.append(text[cursor:pos])
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        body = text[pos:nxt]
        m2 = re.search(r"(?m)^## ", body[4:])
        if m2:
            cut = 4 + m2.start()
            common.append(body[cut:])
            body = body[:cut]
        parts.append((f"{path}#{rid}", body))
        cursor = nxt
    common.append(text[cursor:])
    parts.append((f"{path}#common", "".join(common)))
    return parts


def dormant_ids() -> set[str]:
    try:
        return {k for k, v in routine_status(open(ROUTINES_MD, encoding="utf-8").read()).items()
                if v != "active"}
    except OSError:
        return set()


def is_dormant_hit(rel: str, dormant: set[str]) -> bool:
    return "#" in rel and rel.rsplit("#", 1)[1] in dormant


def _features_of(path: str) -> list[str]:
    """스크립트가 제공하는 **산출 모드** 플래그(store_true)를 정적 추출한다.

    `--help`를 실행하지 않고 소스에서 뽑는다 — 네트워크·부작용 없이 결정적이어야 하고,
    selfcheck가 이미 `--help`를 따로 검증하기 때문이다.
    """
    try:
        src = open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return []
    feats = []
    # add_argument("--foo", action="store_true", ...) / sub.add_argument('--foo', ..., action='store_true')
    # ★[9/29 d216] 주석 줄은 지운 뒤 찾는다 — 이 도구 자신의 예시 주석(`--foo`)이 기능으로 새어 나왔다
    src = re.sub(r"(?m)^\s*#.*$", "", src)
    for m in re.finditer(r"""add_argument\(\s*["'](--[a-z0-9][a-z0-9\-]*)["'][^)]*?action\s*=\s*["']store_true["']""",
                         src, re.S):
        f = m.group(1)
        if f not in UTIL_FLAGS and f not in feats:
            feats.append(f)
    return feats


def _feature_used(flag: str, basename: str, instr_pool) -> list[str]:
    """지시층에서 그 스크립트와 **같은 줄 또는 3줄 이내**에 플래그가 등장하는가.

    파일 전체에서 플래그만 찾으면 다른 스크립트의 동명 플래그와 섞인다 → 근접성을 본다.
    """
    hits = []
    for f, text in instr_pool:
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if basename in ln:
                window = "\n".join(lines[i:i + 4])
                if re.search(rf"{re.escape(flag)}(?:\s|$|[|`'\"\],)])", window):
                    hits.append(os.path.relpath(f, ROOT))
                    break
    return hits


def scan() -> list[dict]:
    """호출처를 **두 층으로 갈라** 센다.

    ★[8/22 음성테스트로 발견한 설계 오류] 초판은 두 층을 한 바구니에 세었다. 그랬더니
      `broker_reports.py`가 **다른 스크립트에 이름이 있다는 이유로 '배선됨'**이 되어,
      정작 오늘 발견한 진짜 구멍(어떤 데스크도 안 읽음)을 0건으로 보고했다.
      = "메타 성공 ≠ 생존"(8/22)의 이 도구 안에서의 재현.
    ⇒ **지시층(에이전트·스킬·루틴 = 에이전트가 읽고 실행하는 문서)이 0이면 UNWIRED**다.
      코드층 참조는 그 도구가 라이브러리로 쓰인다는 뜻일 뿐, 데스크가 그 산출물을
      본다는 보장이 전혀 아니다.
    """
    scripts = sorted(glob.glob(os.path.join(SC, "*.py")) + glob.glob(os.path.join(SC, "*.cjs")))

    def load(paths):
        out = []
        for f in paths:
            try:
                out.append((os.path.abspath(f), open(f, encoding="utf-8", errors="ignore").read()))
            except OSError:
                pass
        return out

    instr_files = []
    for g in CALLER_GLOBS:
        instr_files += glob.glob(os.path.join(ROOT, g))
    instr = []
    for f, t in load(instr_files):
        if os.path.normcase(f) == os.path.normcase(os.path.abspath(ROUTINES_MD)):
            instr += split_routines(f, t)
        else:
            instr.append((f, t))
    dormant = dormant_ids()
    # selfcheck는 전 스크립트를 기계적으로 도니 코드층에서 뺀다(안 빼면 전부 '배선됨'이 된다)
    code = load([p for p in scripts if os.path.basename(p) != "selfcheck.py"])

    out = []
    for path in scripts:
        b = os.path.basename(path)
        stem = b.rsplit(".", 1)[0]
        pats = [
            re.compile(rf"(?:python3?\s+\S*|/|^|['\"`\s]){re.escape(b)}\b"),
            re.compile(rf"^\s*(?:from|import)\s+{re.escape(stem)}\b", re.M),
            re.compile(rf"import\s+{re.escape(stem)}\s+as\b"),
            re.compile(rf"\bnode\s+\S*{re.escape(b)}\b"),
            re.compile(rf"{re.escape(stem.upper())}_SCRIPT\b"),
        ]

        def count(pool):
            hits = []
            for f, t in pool:
                if f == os.path.abspath(path):
                    continue
                if any(p.search(t) for p in pats):
                    base, _, sec = f.partition("#")
                    hits.append(os.path.relpath(base, ROOT) + (f"#{sec}" if sec else ""))
            return hits

        ih, ch = count(instr), count(code)
        # 기능 단위 — 지시층에 배선된 스크립트에 한해 본다
        # (미배선 스크립트는 이미 UNWIRED로 잡히므로 기능을 따질 단계가 아니다)
        feats, unused, auto, dormant_feats = _features_of(path), [], [], []
        # 스크립트 단위 DORMANT = 지시층 호출처가 **전부** 정지 루틴 섹션
        dormant_script = bool(ih) and all(is_dormant_hit(h, dormant) for h in ih)
        live_pool = [(f, t) for f, t in instr if not is_dormant_hit(f, dormant)]
        if ih and not dormant_script:
            for fl in feats:
                if (b, fl) in EXPECTED_UNUSED_FEATURES:
                    continue
                if not _feature_used(fl, b, live_pool):
                    if _feature_used(fl, b, instr):      # 정지 루틴에서만 불린다
                        dormant_feats.append(fl)
                        continue
                    c = _auto_class(fl)
                    if c:
                        auto.append((c, fl))
                    else:
                        unused.append(fl)
        out.append({"script": b, "instr": len(ih), "code": len(ch),
                    "by": ih[:4], "expected": b in EXPECTED_UNWIRED,
                    "note": EXPECTED_UNWIRED.get(b, ""),
                    "features": feats, "unused_features": unused,
                    "auto_classified": auto,
                    "dormant": dormant_script, "dormant_features": dormant_feats})
    return out


def selftest() -> int:
    """음성 테스트 — 배선을 걷어낸 상태를 **메모리에서** 만들어 잡히는지 본다.

    ⚠️ 실제 파일을 수정했다 원복하는 방식은 쓰지 않는다 — 실패하면 지시층 문서가 깨진다.
       `_feature_used`가 pool을 인자로 받으므로 **가짜 지시층**을 넘기면 부작용 없이 검증된다.

    ★[8/24] 이 테스트의 첫 시도가 **실패했는데 도구가 아니라 테스트가 틀렸다** — 손익비를
      risk-desk·desk_playbook·self-review **3곳**에 배선해 뒀는데 한 곳만 지우고 "못 잡는다"고
      판정했다. *가드가 낸 첫 위반은 가드 자신일 수 있다*(lookahead_guard 픽스처 버그)의 변형:
      **음성 테스트 실패도 도구 결함이 아니라 테스트 설계 결함일 수 있다.**
    """
    print("wiring_audit 음성 테스트 — 걷어낸 배선을 잡아내면 성공")
    print("=" * 74)
    ok = True
    W = "python3 .claude/skills/portfolio-desk/scripts/trades.py --realized | tail -8"
    WO = "python3 .claude/skills/portfolio-desk/scripts/trades.py --reconcile"

    used = _feature_used("--realized", "trades.py", [("/fake/a.md", W)])
    print(f"  {'✅' if used else '❌'} 배선된 기능을 사용중으로 인식")
    ok = ok and bool(used)

    unused = _feature_used("--realized", "trades.py", [("/fake/a.md", WO)])
    print(f"  {'✅' if not unused else '❌'} 배선 없는 기능을 미사용으로 적발"
          + ("" if not unused else " ← 감사가 무력하다"))
    ok = ok and not unused

    # 근접성 규율 — 다른 스크립트 줄에 붙은 동명 플래그를 오인하지 않는가
    other = _feature_used("--realized", "trades.py",
                          [("/fake/b.md", "python3 other_tool.py --realized\n\n\n\n\npython3 trades.py --reconcile")])
    print(f"  {'✅' if not other else '❌'} 다른 스크립트의 동명 플래그를 오인하지 않음")
    ok = ok and not other

    # 스크립트 단위 축이 여전히 살아 있는가(기능 축 추가로 깨지지 않았는지)
    rows = scan()
    real_unwired = [r for r in rows if r["instr"] == 0 and not r["expected"]]
    print(f"  {'✅' if isinstance(rows, list) and rows else '❌'} 스크립트 단위 스캔 정상"
          f" (스크립트 {len(rows)}개 · 미배선 {len(real_unwired)})")
    ok = ok and bool(rows)

    # ★[9/29 d196] 실행 주체 축 — 정지 루틴 섹션에서만 불리는 것을 DORMANT로 잡는가
    fake = ("# x\n<!-- routine-status R1=active R4=dormant -->\n"
            "### R1. a\npython3 trades.py --reconcile\n"
            "### R4. b\npython3 trades.py --realized\npython3 archive_daily.py\n"
            "## 다른 절\n본문\n")
    parts = split_routines("/fake/routines.md", fake)
    dmt = {k for k, v in routine_status(fake).items() if v != "active"}
    live = [(f, t) for f, t in parts if not is_dormant_hit(f, dmt)]
    ok_sec = ("/fake/routines.md#R4" in dict(parts)
              and "archive_daily.py" not in "".join(t for _, t in live)
              and "다른 절" in dict(parts).get("/fake/routines.md#common", ""))
    print(f"  {'✅' if ok_sec else '❌'} routines.md 루틴 섹션 분리 + 정지 섹션 제외")
    ok = ok and ok_sec
    d_feat = (not _feature_used("--realized", "trades.py", live)
              and bool(_feature_used("--realized", "trades.py", parts)))
    print(f"  {'✅' if d_feat else '❌'} 정지 루틴에서만 불리는 기능을 DORMANT로 적발")
    ok = ok and d_feat

    print("-" * 74)
    print("✅ 통과 — 기능 단위 감사가 실제로 작동한다" if ok else "❌ 실패 — wiring_audit를 고칠 것")
    return 0 if ok else 1


def live_check() -> int:
    """상태표(routines.md) ↔ 작업 스케줄러 실측 대조 [9/29 d196].

    상태표가 낡으면 DORMANT 판정 전체가 거짓말을 한다 — 그래서 표 자체를 실측으로 검증한다.
    로컬 `JD-<ID>*` 작업만 본다(클라우드 C2·C3·R3는 RemoteTrigger로만 보이므로 대상 밖).
    한 루틴에 로컬 작업이 여럿이면(R4a/b/c) 하나라도 Ready면 로컬 active로 본다."""
    import subprocess
    try:
        _rtext = open(ROUTINES_MD, encoding="utf-8").read()
        st = routine_status(_rtext)
        who = routine_executor(_rtext)
    except OSError:
        print("routines.md 없음"); return 1
    if not st:
        print("🔴 routines.md에 `<!-- routine-status ... -->` 상태표가 없다"); return 1
    ps = ("Get-ScheduledTask -TaskPath '\\JeonghunDesk\\' | "
          "ForEach-Object { $_.TaskName + '|' + $_.State }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, timeout=60).stdout
        out = out.decode("cp949", errors="replace")   # 한국어 윈도우 PowerShell 기본 출력
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"⚪ 작업 스케줄러 조회 불가({type(e).__name__}) — 윈도우 로컬에서만 동작"); return 0
    local = {}
    for ln in out.splitlines():
        if "|" not in ln:
            continue
        name, state = ln.strip().split("|", 1)
        m = re.match(r"JD-([RC]\d)", name)
        if m:
            local.setdefault(m.group(1), []).append((name, state))
    if not local:
        # 조회가 0건이면 '전부 클라우드'로 읽히며 조용히 통과한다(9/29 첫 실행에서 실제로 그랬다) → 실패로 낸다
        print("🔴 작업 스케줄러에서 JD-* 작업을 하나도 못 읽었다 — 조회 실패를 통과로 삼키지 않는다")
        return 1
    bad = 0
    print("루틴 상태표 ↔ 작업 스케줄러 대조")
    for rid, decl in sorted(st.items()):
        tasks = local.get(rid)
        if not tasks:
            print(f"   ⚪ {rid}: 선언 {decl} · 로컬 작업 없음(클라우드 — RemoteTrigger로 확인)")
            continue
        ready = any(s.strip() != "Disabled" for _, s in tasks)
        desc = ", ".join(f"{n}={s.strip()}" for n, s in tasks)
        if decl == "active" and not ready and who.get(rid, "").startswith("클라우드"):
            # 로컬이 전부 꺼졌어도 클라우드가 대신 도는 루틴(R3) — 표의 실행 주체 칸이 근거(11/7 배선)
            print(f"   ⚪ {rid}: 선언 active · 표 실행 주체 = 클라우드 · 로컬 {desc} = 정상(RemoteTrigger로 확인)")
        elif decl == "active" and not ready:
            print(f"   🟡 {rid}: 선언 active인데 로컬은 전부 Disabled ({desc}) · 표에 클라우드 주체도 없다 — 어디서도 안 돌 수 있다")
        elif decl != "active" and ready:
            print(f"   🔴 {rid}: 선언 {decl}인데 로컬이 켜져 있다 ({desc}) — 표를 고치거나 작업을 끈다")
            bad += 1
        else:
            print(f"   ✅ {rid}: 선언 {decl} · {desc}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="도구 배선 감사 (호출처 없는 스크립트 검출)")
    ap.add_argument("--selftest", action="store_true",
                    help="음성 테스트 — 배선을 걷어낸 상태를 만들어 잡히는지 확인")
    ap.add_argument("--features", action="store_true",
                    help="기능 단위 미배선 상세 (스크립트는 불리는데 그 기능은 안 불리는 것)")
    ap.add_argument("--strict", action="store_true",
                    help="예상 밖 UNWIRED가 있으면 exit 1 (selfcheck 게이트용)")
    ap.add_argument("--live", action="store_true",
                    help="routines.md 상태표를 작업 스케줄러 실측과 대조(로컬 루틴만 · 윈도우)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-q", "--quiet", action="store_true",
                    help="의도적 미배선 목록(이유 전문)을 접고 문제·합계만 (규약: docs/dev_workflow.md §1c)")
    a = ap.parse_args()

    if a.selftest:
        return selftest()
    if a.live:
        return live_check()

    rows = scan()
    unwired = [r for r in rows if r["instr"] == 0 and not r["expected"]]
    parked = [r for r in rows if r["instr"] == 0 and r["expected"]]
    thin = [r for r in rows if r["instr"] == 1 and not r["expected"]]

    if a.json:
        print(json.dumps({"unwired": unwired, "parked": parked, "thin": thin,
                          "total": len(rows)}, ensure_ascii=False, indent=1))
        return 1 if (a.strict and unwired) else 0

    print("=" * 78)
    print(f"  도구 배선 감사 — 스크립트 {len(rows)}개 (판정 = **지시층**: 에이전트·스킬·루틴)")
    print("=" * 78)
    if unwired:
        print(f"\n🔴 배선 없음 {len(unwired)}건 — 만들었는데 아무도 안 부른다")
        for r in unwired:
            lib = f" (코드층 {r['code']}곳에서 import — 라이브러리로는 쓰이나 " \
                  f"**데스크가 산출물을 안 읽는다**)" if r["code"] else ""
            print(f"   {r['script']}{lib}")
        print("   → 담당 데스크/스킬/루틴에 연결하거나, 상시 호출이 불필요하면")
        print("     wiring_audit.py의 EXPECTED_UNWIRED에 **이유와 함께** 등록할 것.")
    else:
        print("\n✅ 배선 없는 스크립트 없음")
    if thin:
        print(f"\n🟡 호출처 1곳 {len(thin)}건 — 그 한 곳이 사라지면 같이 죽는다")
        print("   " + ", ".join(r["script"] for r in thin))
    if parked:
        # `--quiet` 규약 [9/1]: 이유까지 적어 **의도적으로** 파킹해둔 목록만 접는다.
        #   숨겨도 안전한 유일한 부류다 — 이미 사람이 판단해 이유를 남긴 것들이라
        #   매번 다시 읽을 새 정보가 없다. 반대로 🔴·🟡은 quiet에서도 전부 나온다.
        if a.quiet:
            print(f"\n⏸️  의도적 미배선 {len(parked)}건 (이유는 --features 또는 EXPECTED_UNWIRED 참조)")
        else:
            print(f"\n⏸️  의도적 미배선 {len(parked)}건")
            for r in parked:
                print(f"   {r['script']:<28} {r['note']}")
    # ── 기능 단위 [8/24 신설] — 스크립트는 불리는데 그 **기능**은 안 불리는 것
    feat_rows = [r for r in rows if r["unused_features"]]
    n_feat = sum(len(r["unused_features"]) for r in feat_rows)
    if a.features and feat_rows:
        print(f"\n🟡 기능 미배선 {n_feat}건 — 스크립트는 불리는데 이 산출 모드는 아무도 안 쓴다")
        for r in sorted(feat_rows, key=lambda x: -len(x["unused_features"])):
            print(f"   {r['script']:<26} {' '.join(r['unused_features'])}")
        print("   → 지시층(데스크·스킬·루틴)에 연결하거나, 상시 호출이 불필요하면")
        print("     wiring_audit.EXPECTED_UNUSED_FEATURES에 **이유와 함께** 등록한다.")
        print("   ⚠️ 8/24 실사고: trades.py는 6곳에서 불려 '배선됨'이었는데 --realized(손익비)는")
        print("      아무도 안 읽고 있었다. 스크립트 단위 감사로는 구조적으로 못 잡는 형태다.")

    # ★[9/29 d216] 기계 분류분은 숨기지 않고 건수를 따로 낸다 — 규칙이 결손을 삼키면 여기서 보인다
    auto = {}
    for r in rows:
        for c, fl in r.get("auto_classified") or []:
            auto.setdefault(c, []).append(f"{r['script']} {fl}")
    n_auto = sum(len(v) for v in auto.values())
    if a.features and auto:
        print(f"\n⚪ 형태 분류(결손 아님) {n_auto}건 — 기준 = docs/dev_workflow.md §1d")
        for c in ("반전", "부분", "진단"):
            if auto.get(c):
                print(f"   {c} {len(auto[c])}: {' · '.join(auto[c])}")

    # ★[9/29 d196] 실행 주체 축 — 호출처가 전부 정지 루틴 섹션이면 텍스트만 있고 아무도 안 부른다
    dorm = [r for r in rows if r.get("dormant") and not r["expected"]]
    dorm_f = [(r["script"], fl) for r in rows for fl in (r.get("dormant_features") or [])]
    if dorm or dorm_f:
        print(f"\n⏸️  DORMANT {len(dorm)}+{len(dorm_f)}건 — 지시층엔 있으나 **정지된 루틴 섹션에서만** 불린다")
        for r in dorm:
            print(f"   {r['script']:<26} ← {', '.join(r['by'])}")
        for b, fl in dorm_f:
            print(f"   {b:<26} {fl} (기능)")
        print("   → 도는 루틴(routines.md 🚦 실행 상태 active)으로 옮기거나, 필요 없으면 단계를 지운다.")
    print(f"\n요약: 배선됨 {len(rows)-len(unwired)-len(parked)} · "
          f"미배선(예상밖) {len(unwired)} · 의도적 미배선 {len(parked)} · "
          f"**기능 미배선 {n_feat}** · 형태 분류 {n_auto} · DORMANT {len(dorm)}+{len(dorm_f)}"
          + ("" if a.features else " (--features로 상세)"))
    return 1 if (a.strict and (unwired or dorm)) else 0


if __name__ == "__main__":
    sys.exit(main())
