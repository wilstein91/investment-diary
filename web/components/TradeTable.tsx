"use client";
// 편집 가능한 매매 표: 칸을 직접 고치고, 행을 추가·삭제합니다.
import type { Trade } from "@/lib/types";

const cell = "w-full rounded-md border border-line bg-white px-2 py-1.5 text-sm";

export default function TradeTable({ trades, onChange }: { trades: Trade[]; onChange: (t: Trade[]) => void }) {
  const update = (i: number, patch: Partial<Trade>) => onChange(trades.map((t, k) => (k === i ? { ...t, ...patch } : t)));
  const num = (v: string): number | null => (v.trim() === "" || Number.isNaN(Number(v)) ? null : Number(v));

  return (
    <div>
      <ul className="space-y-3">
        {trades.map((t, i) => (
          <li key={i} className="rounded-lg border border-line bg-white p-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1.5fr_1fr_1fr_1fr_auto] sm:items-end">
              <label className="col-span-2 text-xs text-muted sm:col-span-1">
                종목
                <input className={cell} value={t.ticker} onChange={(e) => update(i, { ticker: e.target.value })} placeholder="예: 삼성전자" />
              </label>
              <label className="text-xs text-muted">
                구분
                <select className={cell} value={t.side} onChange={(e) => update(i, { side: e.target.value as Trade["side"] })}>
                  <option value="buy">매수</option>
                  <option value="sell">매도</option>
                </select>
              </label>
              <label className="text-xs text-muted">
                수량
                <input className={cell} inputMode="decimal" value={t.quantity ?? ""} onChange={(e) => update(i, { quantity: num(e.target.value) })} />
              </label>
              <label className="text-xs text-muted">
                가격
                <input className={cell} inputMode="decimal" value={t.price ?? ""} onChange={(e) => update(i, { price: num(e.target.value) })} />
              </label>
              <button
                type="button"
                onClick={() => onChange(trades.filter((_, k) => k !== i))}
                className="col-span-2 rounded-md border border-line px-3 py-1.5 text-sm text-up hover:bg-red-50 sm:col-span-1"
                aria-label={`${i + 1}번째 행 삭제`}
              >
                삭제
              </button>
            </div>
            <label className="mt-2 block text-xs text-muted">
              이유
              <input className={cell} value={t.reason ?? ""} onChange={(e) => update(i, { reason: e.target.value || null })} placeholder="왜 샀나요 / 팔았나요?" />
            </label>
          </li>
        ))}
      </ul>
      <button
        type="button"
        onClick={() => onChange([...trades, { ticker: "", side: "buy", quantity: null, price: null, reason: null }])}
        className="mt-3 rounded-md border border-dashed border-accent px-3 py-1.5 text-sm text-accent hover:bg-accent-soft"
      >
        + 행 추가
      </button>
    </div>
  );
}
