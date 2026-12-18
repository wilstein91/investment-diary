# Deep Interview Spec: 투자일기 앱 (Investment Diary)

## Metadata
- Interview ID: inv-diary-20261218
- Rounds: 4 (Round 0 구성 확인 + 1~4, 마감 때문에 라운드마다 최대 4문항 묶음)
- Final Ambiguity Score: 14.5%
- Type: greenfield
- Generated: 2026-12-18
- Threshold: 0.2
- Threshold Source: default
- Initial Context Summarized: no
- Status: PASSED

## Clarity Breakdown
| Dimension | Score | Weight | Weighted |
|-----------|-------|--------|----------|
| Goal Clarity | 0.90 | 0.40 | 0.36 |
| Constraint Clarity | 0.85 | 0.30 | 0.255 |
| Success Criteria | 0.80 | 0.30 | 0.24 |
| **Total Clarity** | | | **0.855** |
| **Ambiguity** | | | **0.145** |

## Topology
| Component | Status | Description | Coverage |
|-----------|--------|-------------|----------|
| 투자 질문 채팅 (study-intake) | active | 앱 안 채팅에서 그날 투자 질문을 하고 AI가 답함 | AC 1~4 |
| 매매 기록 (trades) | active | 대화로 묻고 AI가 표로 정리 + 입력 칸에서 직접 수정 | AC 5~6 |
| 시장 머리말 (market-header) | active | 코스피·코스닥·S&P500·나스닥·다우·금·달러/원·엔/원·WTI 마감값 + 전일 대비 %, Market Lab에서 받음 | AC 7~9 |
| 일기 한 장 (diary-page) | active | 머리말 → 배운 것 3~5 → 매매 표 → 내일 확인할 것, 저장·달력·목록 | AC 10~14 |
| Langfuse (langfuse) | active | 내 서버 self-host, 모든 LLM 호출 트레이스, 👍/👎 점수, version 표시 | AC 15~18 |
| 15번 개선 사이클 (improve-cycle) | active | 직접 대화 20턴+ → 후보 3 → 1개 고침 → PR → 새 대화 확인 → REPORT.md | AC 19~23 |
| 로그인 | deferred | 지금 중요하지 않음. 할 일(TODO)로만 남김 (2026-12-18 현준님 결정) | — |
| ChatGPT 구독 예비 경로 실연결 | deferred(부분) | 코드 경로는 만들되, codex CLI 설치·로그인은 현준님이 나중에 | — |

## Goal
현준님 한 사람이 쓰는 로컬 웹앱. 하루 동안 앱 안 채팅에서 투자 공부 질문을 하고, 하루 끝에 "오늘 일기 쓰기"를 누르면 앱이 당일 매매를 물어 정리한 뒤, 그날 시장 지표 머리말과 함께 일기 한 장으로 요약해 저장한다. 모든 AI 호출은 내 서버의 Langfuse에 트레이스와 피드백으로 남아, 아이펠 'AI 서비스 인 프로덕션' 15번 프로젝트(로그로 문제 찾아 고치기)의 근거가 된다.

## Constraints
- 마감: 2026-12-18 오늘. 서로 파일이 겹치지 않는 작업은 멀티에이전트로 병렬 진행.
- 스택: 화면 Next.js(App Router, TypeScript) + 백엔드 FastAPI(Python, uv) + SQLModel(지금 SQLite, 나중에 `DATABASE_URL`만 바꿔 Postgres/Supabase) + Docker(나중 배포 대비). Market Lab과 같은 구성(Next.js web + FastAPI api).
- 실행: 현준님 컴퓨터 로컬(Windows). 고친 내용은 GitHub PR(`git@github.com:wilstein91/<repo>.git`, SSH)로 올림. 전후 비교는 Langfuse의 `version`(앱 버전 문자열)으로 나눔.
- LLM: 1순위 OpenAI API(친구 에이전트 `.env`의 키를 값 노출 없이 복사) → 2순위 Claude 구독(`claude -p`, 설치됨) → 3순위 ChatGPT 구독(`codex exec`, 미설치 — 경로만 구현, 설치·로그인은 현준님). 어떤 모델이 답했는지 트레이스 metadata에 기록.
- Langfuse: marketlab-server에 Docker Compose로 self-host(무료, MIT). 서버 12코어·30GB(가용 약 21GB)·디스크 756GB 여유. 계정 가입·API 키 발급은 현준님이 Langfuse 화면에서 직접.
- 시장 데이터: Market Lab에 토큰 보호 읽기 API `GET /api/diary/market-snapshot` 추가 + 엔/원(`JPYKRW=X`) 수집 추가 후 서버 재배포. 코스피·코스닥은 `market-charts`의 closing(`^KS11`,`^KQ11`), 나머지는 `market-quotes`(`^GSPC`,`^IXIC`,`^DJI`,`GC=F`,`KRW=X`,`CL=F`). 지표 목록은 설정 한 곳에서 늘릴 수 있게.
- 개인정보: 실제 매매 내용은 내 서버 Langfuse에만 남음. 저장소에 대화 파일·키·.env 올리지 않음.
- 이 앱은 기록·요약 도구다. 매수·매도 추천을 하지 않는다(AI 답에 투자 권유 금지 규칙 포함).

## Non-Goals
- 로그인·여러 사용자 (TODO로만)
- 오늘 Cloud Run 배포 (Docker 파일만 준비)
- 자동 매매·증권사 연동·수익률 자동 계산
- 스크립트로 가짜 트레이스 생성 (현준님 직접 대화만)

## Acceptance Criteria
### 투자 질문 채팅
- [ ] 1. 채팅 화면에서 질문하면 답이 스트리밍 또는 한 번에 표시되고, 대화는 날짜별로 SQLite에 저장된다.
- [ ] 2. OpenAI 호출이 실패(키 없음·오류·시간 초과)하면 자동으로 Claude 구독, 다음 ChatGPT 구독 순서로 넘어가고, 셋 다 실패하면 화면에 실패를 알린다.
- [ ] 3. 답마다 👍/👎 버튼이 있고, 👎를 누르면 이유 한 줄(선택)을 받는다.
- [ ] 4. 답에 특정 종목 매수·매도 권유가 들어가지 않는다(시스템 지시문 규칙).
### 매매 기록
- [ ] 5. "오늘 일기 쓰기"를 누르면 앱이 "오늘 매매 있었어요?"라고 묻고, 말로 답하면 AI가 종목·매수/매도·수량·가격·이유 표로 정리하며, 빈 칸이 있으면 한 번 더 묻는다.
- [ ] 6. 정리된 매매 표를 입력 칸에서 직접 고치거나 행을 추가·삭제할 수 있다.
### 시장 머리말
- [ ] 7. Market Lab `/api/diary/market-snapshot`이 토큰 없이는 401, 토큰이 있으면 9개 지표의 이름·마감값·전일 대비 %·기준일을 JSON으로 준다.
- [ ] 8. 일기 맨 위에 9개 지표가 전일 대비 %(상승 빨강/하락 파랑)와 함께 표시된다.
- [ ] 9. Market Lab에 닿지 못하면 머리말 자리에 "시장 데이터를 가져오지 못했어요"를 표시하고 일기 작성은 계속된다.
### 일기 한 장
- [ ] 10. 일기는 ① 머리말 ② 오늘 배운 것 3~5개(핵심 한 줄 + 왜 중요한지) ③ 매매 표와 이유 ④ 내일 확인할 것 1~3개 순서이고, 본문은 한글 약 1,000~1,500자다.
- [ ] 11. 그날 채팅에 없던 내용을 지어내지 않는다(배운 것은 채팅 근거가 있어야 함).
- [ ] 12. 같은 날 일기가 이미 있으면 새로 만들기 전에 "덮어쓰기 / 기존 유지 / 이전 것 보관 후 새로 쓰기"를 묻는다.
- [ ] 13. 달력 보기: 일기가 있는 날이 표시되고 누르면 그날 일기가 열린다.
- [ ] 14. 쓴 날 목록: 일기를 쓴 날짜만 최신순으로 보이고 누르면 열린다. 완성된 일기에도 👍/👎(+이유)가 있다.
### Langfuse
- [ ] 15. marketlab-server에 Langfuse가 떠 있고 Tailscale 주소로 화면이 열린다(Market Lab 기존 서비스는 계속 정상).
- [ ] 16. 채팅 한 턴, 매매 정리, 일기 생성이 각각 트레이스로 남고, 사용자·세션(날짜)·version·사용 모델이 붙는다.
- [ ] 17. 👍/👎가 해당 트레이스에 점수(`user-feedback`, 1/0)와 코멘트로 붙는다.
- [ ] 18. 앱 버전은 환경변수 하나로 바뀌고 트레이스 version에 그대로 찍힌다.
### 15번 개선 사이클
- [ ] 19. 현준님이 직접 20턴 이상 대화하고 별로인 답에 👎를 누른다.
- [ ] 20. 문제 후보 3개 이상(현상·근거 트레이스 링크·반복 횟수·처음 어긋난 단계)을 찾는다.
- [ ] 21. 빈도·영향·고치는 비용 비교표로 1개를 고르고, 문제+정상 항목 데이터셋과 미리 정한 내보낼 기준으로 한 가지만 바꿔 전후 비교한 뒤 PR로 머지한다.
- [ ] 22. 표현을 바꾼 새 대화를 보내 version별로 같은 현상 횟수·지연·비용을 비교한다.
- [ ] 23. REPORT.md(강의 7항목 + 회고)가 든 GitHub 저장소 주소를 제출한다.

## Assumptions Exposed & Resolved
| Assumption | Challenge | Resolution |
|------------|-----------|------------|
| Langfuse·AI 친구를 써야 한다 | 강의 원문 확인 | 강의는 도구·대상 자유. 새 앱 + Langfuse는 현준님 선택 |
| "AI에게 물어본 내용"은 외부 AI 대화 | 입력 경로 질문 | 앱 안 채팅으로 확정 → 트레이스가 자연히 쌓임 |
| 마감 5일 | 사용자 정정 | 마감 오늘, 병렬 작업 |
| 클라우드 Langfuse가 빠르다 | 셀프호스트 무료 여부 확인 | 무료·사양 충분 → 지금 서버에 설치 |
| 시세는 yfinance로 직접 | Market Lab 조사 | 내 서버 데이터 사용, 전용 읽기 API 추가 |
| 같은 날 일기는 덮어쓰기 | 사용자 정정 | 덮어쓰기 전에 처리 방법을 물음 |
| 스크립트로 트레이스를 채운다 | 사용자 선택 | 직접 대화만 |
| 달력은 미뤄도 된다 | 반대 관점 점검 | 전부 오늘, 병렬로 |

## Technical Context
- 폴더: `C:\Aiffel_Work\261218_Project_Investment_Diary` (빈 폴더, git 아직 없음). 구조 제안: `api/`(FastAPI), `web/`(Next.js), `docs/PRD.md`, `REPORT.md`.
- 도구: Python 3.14, Node 24.20, gcloud 있음, `claude` CLI 2.1.339 있음, `codex` 없음.
- Market Lab: `C:\Aiffel_Work\Market_Lab-github` — 라우터 `backend/routers/home.py:42-53`, 수집 `collectors/home_markets.py:20-26`(ITEMS), 엔화는 `collectors/morning_brief/universe.py:47-50`에만 있음. 호스팅 서버는 `X-API-Gateway-Secret` 헤더와 웹 프록시 구글 로그인이 필요. 서버 컨테이너: `marketlab-local-{api,web,jobs,collectors,cloudflared,cloudflare-edge}`, api는 호스트 포트 없음, web은 127.0.0.1:3050.
- 서버: `ssh marketlab-server`, Tailscale 443 리슨, agt2-wiki(127.0.0.1:3090)·supabase도 같이 돔.
- 친구 에이전트 `C:\Aiffel_Work\261130_Cloud_Practice\app\llm.py`의 OpenAI/Claude/fake 구조를 참고할 수 있음.

## Ontology (Key Entities)
| Entity | Type | Fields | Relationships |
|--------|------|--------|---------------|
| ChatMessage | core | 날짜, 역할, 내용, 사용 모델, trace_id | 하루(DiaryDay)에 여러 개 |
| Trade | core | 날짜, 종목, 매수/매도, 수량, 가격, 이유 | 하루에 0개 이상, 일기에 포함 |
| MarketSnapshot | supporting | 기준일, 지표별 이름·값·전일 대비 % | 일기 머리말 |
| Diary | core | 날짜, 본문(4구역), 버전, 생성 모델, trace_id | 하루 1개(보관본 별도) |
| Feedback | supporting | 대상(채팅 답/일기), 👍/👎, 이유 | Langfuse 점수로 연결 |
| LLMProvider | external | OpenAI / Claude 구독 / ChatGPT 구독 | 순서대로 예비 |
| Langfuse | external | 트레이스, 점수, 데이터셋, version | 모든 AI 호출 기록 |

## Ontology Convergence
| Round | Entity Count | New | Changed | Stable | Stability Ratio |
|-------|-------------|-----|---------|--------|----------------|
| 1 | 5 | 5 | - | - | - |
| 2 | 6 | 1 (LLMProvider) | 0 | 5 | 83% |
| 3 | 7 | 1 (Diary 보관본→Diary 필드) | 0 | 6 | 86% |
| 4 | 7 | 0 | 0 | 7 | 100% |

## Interview Transcript
<details>
<summary>Q&A (Round 0~4)</summary>

- R0 구성: 5덩어리 → 시장 머리말 추가(코스피·코스닥·미장 마감, 전일 대비 %). 마감 오늘, 병렬 작업.
- R1: 앱 안 채팅 / 내 컴퓨터 웹앱 / OpenAI 재사용 + Claude·ChatGPT 구독 예비 / 미장 3지수 + 금·달러·엔·WTI, 데이터는 Market Lab, 나중에 지표 추가 가능.
- R2: 매매는 대화+입력 칸 둘 다 / 일기 4구역 구성 / 예비 순서 OpenAI→Claude→ChatGPT / 👍👎는 채팅·일기 둘 다.
- R3: 스택은 배포 가능하고 안정적인 것 추천 요청 / 서버 설치도 무료인지 질문 / 직접 대화만 / 같은 날 재생성 전 물어보기, 로그인은 TODO, 달력+쓴 날 최신순 목록.
- R4: 화면은 Next.js / Langfuse 지금 내 서버에 설치 / Market Lab 전용 읽기 API 추가 / 전부 오늘, 겹치지 않는 작업 병렬.
</details>
