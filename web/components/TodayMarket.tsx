"use client";
// 오늘 화면 오른쪽의 시장 머리말 카드.
import { useEffect, useState } from "react";
import MarketBar from "@/components/MarketBar";
import { api, errorText } from "@/lib/api";
import type { Market } from "@/lib/types";

export default function TodayMarket({ date }: { date: string }) {
  const [market, setMarket] = useState<Market | null>(null);
  useEffect(() => {
    let alive = true;
    api<Market>(`/api/market?date=${date}`)
      .then((m) => alive && setMarket(m))
      .catch((e) => alive && setMarket({ as_of: null, items: [], error: errorText(e) }));
    return () => {
      alive = false;
    };
  }, [date]);
  return (
    <section aria-label="시장 머리말" className="rounded-xl border border-line bg-card p-4">
      <h2 className="mb-3 text-base font-semibold">시장 머리말</h2>
      <MarketBar market={market} />
    </section>
  );
}
