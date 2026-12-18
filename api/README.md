# 투자일기 서버 (api)

화면(`web/`)이 부르는 서버입니다. 채팅 답을 만들고, 매매를 표로 정리하고, 하루 일기를 만들어 저장합니다.
화면과 주고받는 약속(경로·필드)은 [`docs/API.md`](../docs/API.md)에 있습니다.

## 처음 한 번 준비
`uv`(파이썬 패키지 관리 도구)가 필요한 프로그램을 설치합니다.

```powershell
cd C:\Aiffel_Work\261218_Project_Investment_Diary\api
uv sync
```

`.env` 파일이 없다면 견본을 복사해 값을 채웁니다(키 값은 GitHub에 올리지 않습니다).

```powershell
Copy-Item .env.example .env
```

## 서버 켜기

```powershell
cd C:\Aiffel_Work\261218_Project_Investment_Diary\api
uv run uvicorn app.main:app --host 127.0.0.1 --port 8100
```

제대로 켜졌는지 확인: 브라우저에서 http://127.0.0.1:8100/api/health 를 열면 `{"ok":true,"version":"v1"}` 이 보입니다.
끄기: 서버를 켠 창에서 `Ctrl + C`.

## 테스트

```powershell
uv run pytest
```

테스트는 진짜 AI 대신 가짜 응답(`LLM_FAKE=1`)을 써서 비용이 들지 않습니다.

## AI 예비 순서
1. OpenAI API (`OPENAI_API_KEY`, `OPENAI_MODEL`, 채팅 답만 `OPENAI_CHAT_MODEL` — 비우면 gpt-6-luna)
2. Claude 구독 — `claude` 프로그램을 비대화로 부릅니다(도구 사용 끔). 로그인이 만료되면 PowerShell에서 `claude auth login`.
3. ChatGPT 구독 — `codex` 프로그램이 설치돼 있으면 부르고, 없으면 건너뜁니다.

앞 단계가 실패하면 다음 단계로 넘어가고, 셋 다 실패하면 화면에 실패를 알립니다(503).
어느 모델이 답했는지는 채팅·일기의 `provider`와 Langfuse 트레이스 metadata(`provider`, `fallback_from`)에 남습니다.

## 파일 안내
| 파일 | 하는 일 |
|---|---|
| `app/main.py` | 엔드포인트(화면이 부르는 주소) |
| `app/prompts.py` | AI 지시문. 15번 프로젝트에서 이 파일만 고치고 `APP_VERSION`을 올려 전후 비교 |
| `app/llm.py` | AI 호출과 예비 순서 |
| `app/observability.py` | Langfuse 기록(키가 없으면 건너뜀) |
| `app/market.py` | Market Lab에서 시장 머리말 데이터 받기 |
| `app/diary.py` | 일기 본문 조립 |
| `app/db.py` | 저장소(SQLite, `DATABASE_URL`로 바꿀 수 있음) |

## Docker (나중 배포용)

```powershell
docker build -t investment-diary-api .
docker run --env-file .env -p 8100:8100 investment-diary-api
```

컨테이너 안에는 `claude`/`codex` 프로그램이 없어서 OpenAI만 동작합니다.
