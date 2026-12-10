# 가져올 장치 목록 — 외부 사례 대량 수집 (2026-12-11)

> 정훈 *"최대한 많이 가져와"* · 짝 문서 = `system_redesign_2026-12-11.md`(새 틀). **아직 아무것도 적용하지 않았다.**

## 수집량

| 대상 | 양 | 어디까지 봤나 |
|---|---|---|
| GitHub 저장소 | **6,549개** (영·한·중·일 검색) | 제목·설명 |
| 설명서(README) | **872개** (한국어 83) | 장치 키워드 자동 검색 → 해당 대목 확인 · 약 20곳은 더 읽음 |
| Hacker News 글 | 478건 | 상위 6건 댓글 |
| arXiv 논문 | 175편 | 관련 상위 초록 약 10편 |
| 블로그·후기 | 한·일·영 | 정독 3편 · Reddit은 차단 |

원자료 = `survey_2026-12-11/`.

## A. 가장 값어치 있는 10개 (우리에게 없거나 약한 것)

| # | 장치 | 어디서 | 우리 상태 | 왜 필요한가 |
|---|---|---|---|---|
| 1 | **보유 종목마다 "산 이유 + 깨지는 조건" 한 장**, 뉴스는 이 조건에 비춰서만 판정 | [Molly Nguyen](https://mollynguyen.com/blog/using-ai-to-keep-up-with-my-investment-portfolio) · [ai-berkshire](https://github.com/xbtlin/ai-berkshire) thesis-tracker | 새 오더에만 카드 · 기존 보유 8종목은 흩어져 있음 | 소음과 사건을 가른다 |
| 2 | **종목별 신호등 한 줄**(이상 없음 / 지켜봄 / 행동) | Molly Nguyen | 없음(별점·스코어·매수존 등 12칸 표) | 폰에서 3초에 읽힌다 |
| 3 | **미룬 횟수를 센다 — 세 번째엔 강제 결정** | [fadacai-portfolio](https://github.com/PatrickSUDO/fadacai-portfolio) | 만기 지난 홀드 경고만 있고 연장 횟수 제한 없음(AVGO 홀드를 12/10에 연장) | 우리 고질병("관망" 반복) |
| 4 | **AI가 스스로 늘린 규칙을 주기적으로 덜어낸다** | [AllPath](https://arxiv.org/abs/2610.26662) — 사람이 AI가 추가한 규칙 19개 중 11개를 삭제 | 추가만 함(검사 71개) | 기반이 무거워진 원인 |
| 5 | **규칙마다 성적표** — 맞은 횟수·틀린 횟수·우연일 확률. 점수로 존폐 결정 | fadacai-portfolio | 도입 전 검정만 있고 도입 후 성적은 대부분 없음 | 안 맞는 규칙을 버릴 근거 |
| 6 | **매수 전에 내 과거 실수를 먼저 보여준다** | [tradememory](https://github.com/mnemox-ai/tradememory-protocol) · [zeus-options-terminal](https://github.com/jackson-cmd/zeus-options-terminal) | 사후 회고만 있음 | 매수 전체 기여가 -56만원 (※정정 12/11 `desk_v2.py mirror`: 하락 중 매수 16건 -32만원(-9.3%) · 그 밖 14건 -26만원(-13.8%) — 금액은 하락 중 매수가 조금 크지만 비율은 그 밖이 더 나빴다. "하락 중에 산 게 문제"라고 말할 근거는 부족) |
| 7 | **직접 매매도 이유를 한 줄 남기고, 주간에 손익이 아니라 결정을 채점** | [매매일지 스킬](https://github.com/georgezouq/awesome-ai-in-finance)(목록 설명 기준) | 체결만 기록 · 11/23~12/4 직접 체결 10건이 원장에 늦게 들어옴 | 누구의 판단이 맞는지 알 수 있다 |
| 8 | **AI는 "사라"가 아니라 "사지 마라" 장치** | [Zenn 기록](https://zenn.dev/ino38/articles/ai-investment-engine-full-record) (일본 · 시뮬레이션과 AI 자기 분석 — 증거가 아니라 아이디어) | 오더북이 "살 것"을 제안 | AI는 "아무것도 안 함"을 잘 못 고른다 |
| 9 | **"지금 감시하지 못하는 것"을 화면에 띄운다** | AllPath — 큰 사고는 검사를 통과한 '조용히 감시 빠짐'이었고 사람이 손으로 찾음 | 경고 20여 개에 묻힘 | 조용한 실패 방지 |
| 10 | **AI 몫의 순가치를 미리 정한 규칙으로 판정**(AI 없는 장부와 비교, AI 비용 차감) | [RakshaQuant](https://github.com/HimanshuMohanty-Git24/RakshaQuant) | 룰7(구독비 차감 순가치) 있음 — 비슷 | 시작 전에 합격선을 못 박는다 |

## B. 더 가져올 만한 것

| 장치 | 어디서 | 우리 상태 |
|---|---|---|
| 핵심 숫자는 독립 출처 2곳, 1% 넘게 다르면 경고 | ai-berkshire `/financial-data` | 가격만 대조 |
| 보고서의 모든 숫자·주장을 원문과 대조해 ✅/⚠️/❓ 표시 | [InvestSkill](https://github.com/yennanliu/InvestSkill) fact-check | 영상 주장만 |
| 두 시점 논지를 비교해 "사실이 바뀐 것"과 "말만 바뀐 것"을 분리 | ai-berkshire `/thesis-drift` | 없음 |
| 급등락 시 10분 원인 파악 전용 절차 | ai-berkshire `/news-pulse` | 보고서에 섞임 |
| 두 번째 AI가 첫 번째 결론을 모른 채 따로 분석, 일치·불일치만 비교 | fadacai-portfolio | 같은 맥락의 강세/신중 토론 |
| 데이터가 없으면 추측하지 말고 멈춘다 | [claude-trading-skills](https://github.com/tradermonty/claude-trading-skills) · [Finance-Guru](https://github.com/AojdevStudio/Finance-Guru) | 일부("미확인" 표기) |
| 알림 종류마다 지난 180일 성적으로 가중, 쓸모없는 알림은 밀려남 | [prism-insight](https://github.com/dragon1086/prism-insight) (국내) | 없음 |
| 거절한 제안도 가상 매매로 채점 | RakshaQuant · [국내 후기](https://wanglan.tistory.com/entry/Claude-Code%EB%A1%9C-%EB%A7%8C%EB%93%A0-%EB%82%B4-%EC%A0%84%EC%9A%A9-%EC%A3%BC%EC%8B%9D-%EC%A1%B0%EC%96%B8-%EC%97%90%EC%9D%B4%EC%A0%84%ED%8A%B8-%ED%9B%84%EA%B8%B0) | 있음(`missed_moves`) |
| 제안에는 근거와 반대 논리를 한 세트로 | 국내 후기 | 있음 |
| 질문에 답한 내용을 위키로 쌓기 | 국내 후기 | 보고서에 묻힘 |
| 어려운 지표를 내 종목에 무슨 뜻인지 쉬운 말로 | Molly Nguyen | 약함 |
| 지난주 걸린 것은 다음 주에 반드시 다시 나온다 | Molly Nguyen | 있음(이월 점검) |
| 그날 판단에 쓴 데이터를 얼려 두고 나중에 다시 판단시켜 비교 | fadacai-portfolio | 시세 스냅샷만 |
| 외부 글은 지시가 아니라 자료로 취급 | [agentic-trading-desk](https://github.com/Oft3r/agentic-trading-desk) | 있음 |

## C. 안 가져올 것

| 장치 | 이유 |
|---|---|
| 자동 주문 | 토스 주문 금지 유지. 국내 [4개월 운영 사례](https://github.com/Eastar0102/ai-trading-system)도 중단 |
| 대가 흉내 에이전트 여러 명 토론 | [91회 실험](https://arxiv.org/abs/2611.19530)에서 종목 선택이 무작위 수준 |
| 단기 매매 신호·차트 패턴 봇 | 우리 주간 방향 적중 25% |
| 큰 수익률을 내건 프레임워크 | [논문 91편 감사](https://arxiv.org/abs/2611.18934): 거래 시험을 한 75편 중 51%가 매매비용을 안 뺐고, 시험 기간 중앙값 12개월 |

## D. 새 틀에 끼우면

| 층 | 들어가는 장치 |
|---|---|
| ① 매일 자동(코드) | 9 감시 빠짐 표시 · 3 미룸 횟수 · 데이터 없으면 멈춤 |
| ② 사건 분석(AI) | 1 산 이유·깨지는 조건 · 급등락 원인 · 숫자 2출처 · 8 "사지 마라" |
| ③ 주간 점검(AI) | 2 신호등 · 7 결정 채점 · 6 내 실수 거울 |
| 분기 | 4 규칙 덜어내기 · 5 규칙 성적표 · 10 순가치 판정 |

## 한계
- 872개 설명서는 단어 검색으로 훑은 것이다. 설명서에 적힌 기능이 실제로 돌아가는지는 확인하지 않았다.
- 이 장치들이 수익을 올린다는 증거는 없다. 대부분 **실수와 놓침을 줄이는** 장치다.

---
투자 자문이 아니며 최종 결정은 정훈.
