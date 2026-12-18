## Handoff: team-plan → team-exec

- **Decided**: 4갈래 병렬. worker-langfuse(서버 self-host), worker-marketlab(Market Lab 전용 읽기 API+엔/원+배포), worker-api(`api/` FastAPI), worker-web(`web/` Next.js). 화면↔서버 규격은 `docs/API.md`. 백엔드 8100, 화면 3100, rewrites로 /api 프록시.
- **Market Lab 규격**: `GET /api/diary/market-snapshot` + 헤더 `X-Diary-Token`. 응답 `{as_of, items:[{id,name,symbol,value,previous_close,change_pct,date,unit}]}`. 9지표 id: kospi,kosdaq,sp500,nasdaq,dow,gold,usdkrw,jpykrw,wti. 투자일기 앱은 `MARKETLAB_URL`, `MARKETLAB_DIARY_TOKEN` 환경변수로 부름.
- **Rejected**: Langfuse 클라우드(현준님이 self-host 선택), 스크립트로 가짜 트레이스(직접 대화만), Funnel 공개(Langfuse·시세 API는 Tailscale 안에서만).
- **Risks**: 서버의 Tailscale Funnel(443)이 위키를 공개 중 → 건드리지 말 것. Market Lab 운영 무중단. 서버 메모리 가용 약 21GB. claude CLI 비대화 호출 옵션은 `claude --help`로 확인 필요. codex 미설치.
- **Files**: `.omc/specs/deep-interview-investment-diary.md`, `docs/API.md`, `api/.env`(OpenAI 키 복사됨, 커밋 금지)
- **Remaining**: Langfuse 계정·키(현준님), GitHub 저장소 생성, REPORT.md, 15번 개선 사이클.
