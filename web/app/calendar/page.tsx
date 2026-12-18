"use client";
// 달력: 일기 쓴 날에 점을 찍고, 누르면 그날 일기로 이동합니다.
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { monthOf, shiftMonth, todayKST } from "@/lib/date";

function Calendar() {
  const param = useSearchParams().get("month");
  const today = todayKST();
  const month = param && /^\d{4}-\d{2}$/.test(param) ? param : monthOf(today);
  const [days, setDays] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api<{ days: string[] }>(`/api/calendar?month=${month}`)
      .then((r) => {
        if (alive) {
          setDays(r.days);
          setError(null);
        }
      })
      .catch((e) => alive && setError(errorText(e)));
    return () => {
      alive = false;
    };
  }, [month]);

  const [y, m] = month.split("-").map(Number);
  const firstWeekday = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();
  const lastDay = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const cells: (number | null)[] = [...Array(firstWeekday).fill(null), ...Array.from({ length: lastDay }, (_, i) => i + 1)];

  return (
    <div className="mx-auto max-w-md">
      <div className="mb-4 flex items-center justify-between">
        <Link href={`/calendar?month=${shiftMonth(month, -1)}`} aria-label="이전 달" className="rounded-md border border-line bg-card px-3 py-1.5 hover:bg-accent-soft">←</Link>
        <h1 className="font-serif text-xl font-bold">{y}년 {m}월</h1>
        <Link href={`/calendar?month=${shiftMonth(month, 1)}`} aria-label="다음 달" className="rounded-md border border-line bg-card px-3 py-1.5 hover:bg-accent-soft">→</Link>
      </div>
      {error && <p role="alert" className="mb-2 text-sm text-up">{error}</p>}
      <div className="rounded-xl border border-line bg-card p-3">
        <div className="grid grid-cols-7 text-center text-xs text-muted">
          {["일", "월", "화", "수", "목", "금", "토"].map((w, i) => (
            <div key={w} className={`py-1 ${i === 0 ? "text-up" : i === 6 ? "text-down" : ""}`}>{w}</div>
          ))}
        </div>
        <div className="grid grid-cols-7 gap-1">
          {cells.map((d, i) => {
            if (d === null) return <div key={i} />;
            const date = `${month}-${String(d).padStart(2, "0")}`;
            const has = days.includes(date);
            const isToday = date === today;
            const cls = `flex aspect-square flex-col items-center justify-center rounded-lg text-sm ${isToday ? "ring-2 ring-accent" : ""}`;
            return has ? (
              <Link key={i} href={`/diary/${date}`} aria-label={`${date} 일기 보기`} className={`${cls} bg-accent-soft font-semibold hover:bg-accent hover:text-white`}>
                {d}
                <span className="mt-0.5 h-1.5 w-1.5 rounded-full bg-accent" />
              </Link>
            ) : (
              <div key={i} className={`${cls} text-ink/70`}>{d}</div>
            );
          })}
        </div>
      </div>
      <p className="mt-3 text-center text-xs text-muted">점이 있는 날이 일기를 쓴 날이에요.</p>
    </div>
  );
}

export default function CalendarPage() {
  return (
    <Suspense fallback={<p className="text-center text-sm text-muted">불러오는 중…</p>}>
      <Calendar />
    </Suspense>
  );
}
