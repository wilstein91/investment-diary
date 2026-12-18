# 투자일기 화면 (web)

Next.js(App Router) + TypeScript + Tailwind CSS. 서버(FastAPI)와는 `docs/API.md` 규격으로만 주고받습니다.

## 실행 (PowerShell)

```powershell
cd C:\Aiffel_Work\261218_Project_Investment_Diary\web
npm install
npm run dev        # http://127.0.0.1:3100
```

서버(`api/`)가 `http://127.0.0.1:8100` 에서 켜져 있어야 채팅·일기가 동작합니다.
서버 주소가 다르면 환경변수로 바꿉니다.

```powershell
$env:API_BASE_URL = "http://127.0.0.1:8100"
npm run dev
```

## 서버 없이 화면만 보기 (목업)

```powershell
$env:NEXT_PUBLIC_USE_MOCK = "1"
npm run dev
```

목업은 `mocks/handler.ts` 의 고정 데이터이며 새로고침하면 초기화됩니다. 기본값(환경변수 없음)은 실제 `/api` 호출입니다.

## 확인 명령

```powershell
npm run lint
npm run build
```

## 화면
- `/` 오늘: 투자 질문 채팅 + 시장 머리말 + 오늘 일기 쓰기
- `/write/YYYY-MM-DD` 일기 쓰기 흐름(매매 정리 -> 저장 -> 생성)
- `/diary/YYYY-MM-DD` 일기 보기, `/diary/YYYY-MM-DD/archives` 이전 버전
- `/calendar?month=YYYY-MM` 달력, `/list` 쓴 날 목록

로그인은 보류(TODO)입니다. `app/layout.tsx` 참고.
