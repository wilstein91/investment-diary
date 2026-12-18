// 시장 머리말: 지표 이름·마감값·전일 대비 %(상승 빨강 / 하락 파랑, 한국식).
import type { Market } from "@/lib/types";

function fmtValue(v: number | null): string {
  if (v === null) return "-";
  return v.toLocaleString("ko-KR", { maximumFractionDigits: v < 100 ? 2 : 1 });
}

export default function MarketBar({ market, tone = "card" }: { market: Market | null; tone?: "card" | "paper" }) {
  const border = tone === "paper" ? "border-paper-line" : "border-line";
  if (!market) return <p className="text-sm text-muted">시장 머리말을 불러오는 중…</p>;
  if (market.error || market.items.length === 0) {
    return <p className="text-sm text-muted">{market.error ?? "시장 데이터를 가져오지 못했어요"}</p>;
  }
  return (
    <div>
      <ul className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
        {market.items.map((it) => {
          const pct = it.change_pct;
          const color = pct === null || pct === 0 ? "text-muted" : pct > 0 ? "text-up" : "text-down";
          const arrow = pct === null || pct === 0 ? "" : pct > 0 ? "▲" : "▼";
          return (
            <li key={it.id} className={`border-b ${border} pb-1.5`}>
              <div className="text-xs text-muted">{it.name}</div>
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-semibold tabular-nums">{fmtValue(it.value)}</span>
                <span className={`text-xs font-medium tabular-nums ${color}`}>
                  {pct === null ? "-" : `${arrow} ${Math.abs(pct).toFixed(2)}%`}
                </span>
              </div>
            </li>
          );
        })}
      </ul>
      {market.as_of && <p className="mt-2 text-xs text-muted">{market.as_of} 마감 기준 · 전일 대비</p>}
    </div>
  );
}
