// 서버 규격(docs/API.md)과 똑같이 맞춘 타입입니다. 규격이 바뀌면 여기부터 고치세요.
export type Feedback = { value: 1 | 0; comment: string | null } | null; // 1=👍, 0=👎

export type ChatMessage = {
  id: number;
  date: string;
  role: "user" | "assistant";
  content: string;
  provider: "openai" | "claude-cli" | "codex-cli" | null;
  trace_id: string | null;
  feedback: Feedback;
  created_at: string;
};

export type Trade = {
  id?: number;
  ticker: string;
  side: "buy" | "sell";
  quantity: number | null;
  price: number | null;
  reason: string | null;
};

export type MarketItem = {
  id: string;
  name: string;
  symbol: string;
  value: number | null;
  change_pct: number | null;
  date: string | null;
  unit: string | null;
};
export type Market = { as_of: string | null; items: MarketItem[]; error: string | null };

export type Diary = {
  date: string;
  market: Market;
  learned: { point: string; why: string }[];
  trades: Trade[];
  trade_note: string | null;
  tomorrow: string[];
  body_markdown: string;
  provider: string;
  trace_id: string | null;
  version: string;
  feedback: Feedback;
  created_at: string;
};

export type GenerateMode = "new" | "overwrite" | "archive";
