// 서버 없이 화면을 확인하기 위한 목업(NEXT_PUBLIC_USE_MOCK=1 일 때만 사용). 타입은 규격 그대로.
import { ApiError } from "@/lib/api";
import { todayKST } from "@/lib/date";
import type { ChatMessage, Diary, Market, Trade } from "@/lib/types";

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const today = () => todayKST();

const market: Market = {
  as_of: "2026-12-17",
  error: null,
  items: [
    ["kospi", "코스피", "^KS11", 2712.4, 0.82, null],
    ["kosdaq", "코스닥", "^KQ11", 861.3, -0.35, null],
    ["sp500", "S&P500", "^GSPC", 6021.5, 0.44, null],
    ["nasdaq", "나스닥", "^IXIC", 19840.2, 0.91, null],
    ["dow", "다우", "^DJI", 43310.7, -0.12, null],
    ["gold", "금", "GC=F", 2655.1, 0.3, "USD"],
    ["usdkrw", "달러/원", "KRW=X", 1432.5, -0.21, "원"],
    ["jpykrw", "엔/원", "JPYKRW=X", 9.23, 0.05, "원"],
    ["wti", "WTI", "CL=F", 70.4, -1.1, "USD"],
  ].map(([id, name, symbol, value, change_pct, unit]) => ({
    id, name, symbol, value, change_pct, unit, date: "2026-12-17",
  })) as Market["items"],
};

const chat: ChatMessage[] = [];
let nextId = 1;
let trades: Trade[] = [];
const diaries: Record<string, Diary> = {};
const archives: Record<string, Diary[]> = {};

function makeDiary(date: string, version: string): Diary {
  return {
    date, market,
    learned: [
      { point: "금리 인하 기대가 성장주에 미치는 영향", why: "할인율이 낮아지면 먼 미래 이익의 현재 가치가 커져 성장주 평가가 올라가기 쉽다." },
      { point: "환율 상승은 수출주에 유리하지만 외국인 수급엔 부담", why: "원화 약세가 이어지면 해외 자금이 빠질 수 있어 지수와 따로 움직일 수 있다." },
      { point: "분할 매수는 평균 단가를 낮추는 방법", why: "한 번에 사는 위험을 줄이고 가격 변동에 덜 흔들리게 한다." },
    ],
    trades: [{ ticker: "삼성전자", side: "buy", quantity: 10, price: 71000, reason: "반도체 업황 회복 기대" }],
    trade_note: "업황 회복 기대로 분할 매수를 시작했다. 다음엔 손절 기준도 미리 적어 두기.",
    tomorrow: ["미국 CPI 발표 결과 확인", "원/달러 환율 1,440원 돌파 여부"],
    body_markdown: "",
    provider: "openai", trace_id: "mock-trace", version, feedback: null,
    created_at: new Date().toISOString(),
  };
}

export async function mockRequest(method: string, path: string, body: unknown): Promise<unknown> {
  await wait(250);
  const url = new URL(path, "http://x");
  const p = url.pathname;
  const q = url.searchParams;
  const b = (body ?? {}) as Record<string, unknown>;

  if (p === "/api/health") return { ok: true, version: "mock" };

  if (p === "/api/chat" && method === "GET") {
    const date = q.get("date") ?? today();
    return { date, messages: chat.filter((m) => m.date === date) };
  }
  if (p === "/api/chat" && method === "POST") {
    const date = (b.date as string) ?? today();
    const now = new Date().toISOString();
    const user_message: ChatMessage = { id: nextId++, date, role: "user", content: String(b.message), provider: null, trace_id: null, feedback: null, created_at: now };
    await wait(900);
    const assistant_message: ChatMessage = {
      id: nextId++, date, role: "assistant", provider: chat.length % 4 === 3 ? "claude-cli" : "openai", trace_id: "mock-" + nextId, feedback: null,
      content: "목업 답변입니다.\n\nPER은 주가를 주당순이익으로 나눈 값으로, 이익 대비 주가가 비싼지 싼지를 가늠하는 지표예요. 특정 종목을 사거나 팔라는 뜻은 아닙니다.",
      created_at: new Date().toISOString(),
    };
    chat.push(user_message, assistant_message);
    return { user_message, assistant_message };
  }
  if (p === "/api/feedback") return { ok: true };

  if (p === "/api/trades" && method === "GET") return { date: q.get("date") ?? today(), trades };
  if (p === "/api/trades" && method === "PUT") {
    trades = (b.trades as Trade[]) ?? [];
    return { date: b.date, trades };
  }
  if (p === "/api/trades/suggest") {
    // 그날 목업 채팅에 '샀'·'팔았'이 있으면 매매 한 줄 초안, 없으면 빈 표
    const date = q.get("date") ?? today();
    const said = chat.some((m) => m.date === date && m.role === "user" && /샀|팔았/.test(m.content));
    return said
      ? { trades: [{ ticker: "삼성전자", side: "buy", quantity: 10, price: null, reason: null }], missing_question: "삼성전자를 얼마에 사셨나요?" }
      : { trades: [], missing_question: null };
  }
  if (p === "/api/trades/parse") {
    const text = String(b.text ?? "");
    if (/없/.test(text) && text.length < 12) return { trades: [], missing_question: null };
    const hasPrice = /가격|원|\d{4,}/.test(text);
    return {
      trades: [{ ticker: "삼성전자", side: "buy", quantity: 10, price: hasPrice ? 71000 : null, reason: null }],
      missing_question: hasPrice ? null : "삼성전자를 얼마에 사셨나요?",
    };
  }

  if (p === "/api/market") return market;

  if (p === "/api/diaries" && method === "GET") {
    return {
      diaries: Object.keys(diaries).sort().reverse().map((date) => ({ date, title: diaries[date].learned[0].point })),
    };
  }
  if (p === "/api/calendar") {
    const month = q.get("month") ?? today().slice(0, 7);
    return { month, days: Object.keys(diaries).filter((d) => d.startsWith(month)) };
  }
  let m = p.match(/^\/api\/diaries\/([\d-]+)\/generate$/);
  if (m) {
    const date = m[1];
    const mode = b.mode as string;
    await wait(1200);
    if (diaries[date] && mode === "new") throw new ApiError(409, "이미 이 날 일기가 있어요.", { detail: "이미 이 날 일기가 있어요.", exists: true });
    if (diaries[date] && mode === "archive") archives[date] = [diaries[date], ...(archives[date] ?? [])];
    diaries[date] = makeDiary(date, "v" + (Object.keys(archives).length + 1));
    return diaries[date];
  }
  m = p.match(/^\/api\/diaries\/([\d-]+)\/archives$/);
  if (m) return { archives: archives[m[1]] ?? [] };
  m = p.match(/^\/api\/diaries\/([\d-]+)$/);
  if (m) {
    if (!diaries[m[1]]) throw new ApiError(404, "이 날 일기가 없어요.", { detail: "이 날 일기가 없어요." });
    return diaries[m[1]];
  }
  throw new ApiError(404, "목업에 없는 경로: " + p, null);
}
