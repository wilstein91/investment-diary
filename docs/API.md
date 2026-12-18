# 투자일기 API 규격 (화면 ↔ 서버 약속)

화면(Next.js, `web/`)과 서버(FastAPI, `api/`)는 이 문서대로만 주고받는다. 바꾸려면 이 문서부터 고친다.

## 실행 주소
- 서버(FastAPI): `http://127.0.0.1:8100`
- 화면(Next.js): `http://127.0.0.1:3100`
- 화면은 `next.config`의 rewrites로 `/api/*` → `http://127.0.0.1:8100/api/*` 를 넘긴다(브라우저는 같은 주소만 부르므로 CORS 불필요). 서버 주소는 환경변수 `API_BASE_URL`(기본값 위 주소).
- 날짜는 모두 한국 시간 기준 `YYYY-MM-DD` 문자열. `date`를 안 주면 서버가 오늘(Asia/Seoul)로 본다.

## 공통 모양
```ts
type Feedback = { value: 1 | 0; comment: string | null } | null;   // 1=👍, 0=👎

type ChatMessage = {
  id: number; date: string; role: "user" | "assistant"; content: string;
  provider: "openai" | "claude-cli" | "codex-cli" | null;   // assistant만
  trace_id: string | null; feedback: Feedback; created_at: string;   // ISO
};

type Trade = {
  id?: number; ticker: string; side: "buy" | "sell";
  quantity: number | null; price: number | null; reason: string | null;
};

type MarketItem = {
  id: string; name: string; symbol: string; value: number | null;
  change_pct: number | null; date: string | null; unit: string | null;
};
type Market = { as_of: string | null; items: MarketItem[]; error: string | null };

type Diary = {
  date: string; market: Market;
  learned: { point: string; why: string }[];     // 3~5개
  trades: Trade[];
  trade_note: string | null;                      // 매매 이유·느낌 정리 한두 문장
  tomorrow: string[];                             // 1~3개
  body_markdown: string;                          // 위 내용을 한 장으로 이어 쓴 본문
  provider: string; trace_id: string | null; version: string;
  feedback: Feedback; created_at: string;
};
```
오류는 `{ "detail": "한국어 메시지" }` + 알맞은 HTTP 코드.

## 엔드포인트
| 방식 | 경로 | 보내는 것 | 받는 것 |
|---|---|---|---|
| GET | `/api/health` | — | `{ ok: true, version }` |
| GET | `/api/chat?date=` | — | `{ date, messages: ChatMessage[] }` |
| POST | `/api/chat` | `{ date?, message }` | `{ user_message: ChatMessage, assistant_message: ChatMessage }` (모든 예비 모델 실패 시 503 + detail) |
| POST | `/api/feedback` | `{ target: "chat" \| "diary", target_id: number \| string, value: 1 \| 0, comment? }` | `{ ok: true }` (chat은 메시지 id, diary는 날짜) |
| GET | `/api/trades?date=` | — | `{ date, trades: Trade[] }` |
| POST | `/api/trades/parse` | `{ date?, text }` | `{ trades: Trade[], missing_question: string \| null }` — AI가 말을 표로 정리. **저장 안 함**. 빈 칸이 있으면 되물을 문장을 준다. "매매 없어요"면 `trades: []` |
| GET | `/api/trades/suggest?date=` | — | `{ trades: Trade[], missing_question: string \| null }` — 그날 채팅에서 사용자가 말한 매매로 만든 표 초안. **저장 안 함**. 매매가 없으면 `trades: []`. 말하지 않은 칸은 null(지어내지 않음), 빈 칸이 있으면 되물을 문장 |
| PUT | `/api/trades` | `{ date, trades: Trade[] }` | `{ date, trades: Trade[] }` — 그날 매매를 통째로 바꿔 저장 |
| GET | `/api/market?date=` | — | `Market` (Market Lab에 못 닿으면 `items: []`, `error: "시장 데이터를 가져오지 못했어요"`) |
| GET | `/api/diaries` | — | `{ diaries: { date: string; title: string }[] }` — 쓴 날만 최신순. title은 배운 것 첫 줄 |
| GET | `/api/diaries/{date}` | — | `Diary` 또는 404 |
| GET | `/api/calendar?month=YYYY-MM` | — | `{ month, days: string[] }` — 그 달에 일기가 있는 날짜 |
| POST | `/api/diaries/{date}/generate` | `{ mode: "new" \| "overwrite" \| "archive" }` | `Diary`. 이미 일기가 있는데 `mode:"new"`면 **409** `{ detail, exists: true }` → 화면이 "덮어쓰기 / 기존 유지 / 이전 것 보관 후 새로 쓰기"를 묻는다. `archive`는 기존 것을 보관본으로 옮긴 뒤 새로 만든다 |
| GET | `/api/diaries/{date}/archives` | — | `{ archives: Diary[] }` 최신순 |

## 일기 쓰기 흐름 (화면)
1. "오늘 일기 쓰기" → 먼저 `GET /api/trades/suggest`. 표가 있으면 "대화에서 찾은 매매예요. 맞나요?"와 함께 편집 가능한 표(빈 칸이 있으면 그 칸만 되묻기)를 보여 주고 3으로 간다. 없거나 실패하면 "오늘 매매 있었어요?"를 보여 주고 글 입력을 받는다.
2. `POST /api/trades/parse` → 표(입력 칸에서 고치기·행 추가·삭제 가능)와 `missing_question`이 있으면 그 질문을 보여 주고 답을 다시 parse에 보낸다(이전 표 + 새 답을 합쳐 보냄).
3. "저장" → `PUT /api/trades`.
4. `POST /api/diaries/{date}/generate {mode:"new"}` → 409면 세 가지 선택 창 → 고른 mode로 다시 호출.
5. 일기 화면: 맨 위 시장 머리말(상승 빨강·하락 파랑, 전일 대비 %) → 오늘 배운 것 → 매매 표와 이유 → 내일 확인할 것 → 👍/👎(👎면 이유 한 줄 입력).

## Langfuse 기록 규칙 (서버)
- 트레이스 이름: `chat-turn`, `trade-parse`, `trade-suggest`, `diary-generate`.
- 모든 트레이스에 `user_id="hyunjoon"`, `session_id=<날짜>`, `version=<APP_VERSION>`, metadata `{provider, fallback_from}`.
- 👍/👎는 해당 trace_id에 점수 `user-feedback`(1/0)와 comment로 붙인다.
- Langfuse 키가 비어 있으면 기록만 건너뛰고 앱은 정상 동작한다.
