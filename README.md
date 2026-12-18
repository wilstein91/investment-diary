# 투자일기 (Investment Diary)

그날 AI와 나눈 투자 공부 대화와 매매를 **일기 한 장**으로 정리해 주는 웹앱임.
아이펠 「AI 서비스 인 프로덕션」 15번 프로젝트 **로그와 피드백으로 에이전트 개선하기** 제출물임.

- 작성: Sung, Hyun-Joon
- **제출 보고서: [REPORT.md](REPORT.md)** — 로그 분석, 문제 후보, 측정 전 기준, 실패한 시도를 포함한 전후 비교, 배포 뒤 확인, 회고

## 무엇을 하는 앱인가
| 화면 | 하는 일 |
|---|---|
| 오늘 | 투자 공부 채팅(👍/👎 + 이유 남기기), 시장 머리말(코스피·코스닥·미국 3대 지수·금·원/달러·원/엔·WTI, 전일 대비 %) |
| 일기 쓰기 | 그날 대화에서 매매를 미리 채워 확인 → 일기 한 장 생성. 같은 날 다시 쓰면 덮어쓰기·기존 유지·보관 후 새로 쓰기 중 선택 |
| 달력 / 쓴 날 목록 | 일기 쓴 날을 달력과 최신순 목록으로 모아 보기 |

## 구성
```
web/   화면 — Next.js(App Router, TypeScript, Tailwind)
api/   서버 — FastAPI + SQLite, AI 호출과 Langfuse 기록
  app/        엔드포인트·지시문(prompts.py)·AI 예비 순서(llm.py)·Langfuse(observability.py)
  eval/       평가 도구 — 데이터셋, 채점, 3회 평균 판정
  tests/      테스트(가짜 AI 모드, 비용 없음)
docs/  API 규격, 로그 분석, 측정 전 기준(criteria.md), 실험 결과(experiments/), 화면 캡처
```
- AI 예비 순서: OpenAI(gpt-4o-mini) → Claude 구독(CLI) → ChatGPT 구독(CLI)
- 관측: 개인 서버에 직접 설치한 Langfuse. 트레이스마다 `version`(=APP_VERSION)을 붙여 고치기 전후를 나눠 봄
- 시장 지표: 개인 서버(Market Lab)의 읽기 전용 API

## 실행 방법 (PowerShell)
```powershell
# 서버 (api/.env 는 api/.env.example 을 복사해 키를 채움)
cd api
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8100
```
```powershell
# 화면 (다른 창에서)
cd web
npm install
npm run dev        # http://127.0.0.1:3100
```
```powershell
# 테스트와 평가
cd api
uv run pytest
uv run python eval/run_eval.py --version v14     # 결과는 docs/experiments
```

## 개선 이력 (요약)
| PR | 버전 | 고친 문제 |
|---|---|---|
| [#1](https://github.com/wilstein91/investment-diary/pull/1) | v9 | 대화에서 말한 매매를 일기 쓰기에서 다시 묻던 문제 |
| [#2](https://github.com/wilstein91/investment-diary/pull/2) | v10 | 투자와 무관한 질문에 길게 답하던 문제 |
| [#3](https://github.com/wilstein91/investment-diary/pull/3) | v11 | 오늘 시장을 물으면 "실시간 정보 없음"만 답하던 문제 |
| [#4](https://github.com/wilstein91/investment-diary/pull/4) | v12 | 매매 소식에 섣불리 축하·위로하던 문제 |
| [#5](https://github.com/wilstein91/investment-diary/pull/5) | v14 | 매매 이유 칸에 말투·속어가 그대로 들어가던 문제 |

자세한 근거와 실패한 시도는 [REPORT.md](REPORT.md) 참고.

## 올리지 않은 것
대화 내용이 담긴 DB(`api/data/`)와 키(`.env`)는 저장소에 올리지 않음.
