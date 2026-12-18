"use client";
// 쓴 날 목록: 일기를 쓴 날짜만 최신순. (?month= 는 달력으로 돌아갈 때 쓰도록 이어 둠)
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { prettyDate } from "@/lib/date";

export default function ListPage() {
  const [items, setItems] = useState<{ date: string; title: string }[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api<{ diaries: { date: string; title: string }[] }>("/api/diaries")
      .then((r) => alive && setItems(r.diaries))
      .catch((e) => alive && setError(errorText(e)));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="mx-auto max-w-xl">
      <h1 className="mb-4 font-serif text-xl font-bold">쓴 날 목록</h1>
      {error && <p role="alert" className="text-up">{error}</p>}
      {!items && !error && <p className="text-sm text-muted">불러오는 중…</p>}
      {items?.length === 0 && <p className="text-sm text-muted">아직 쓴 일기가 없어요. 오늘 화면에서 첫 일기를 써 보세요.</p>}
      <ul className="divide-y divide-line rounded-xl border border-line bg-card">
        {items?.map((d) => (
          <li key={d.date}>
            <Link href={`/diary/${d.date}`} className="block px-4 py-3 hover:bg-accent-soft">
              <span className="block text-xs text-muted">{prettyDate(d.date)}</span>
              <span className="block font-medium">{d.title}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
