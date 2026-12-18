"use client";
// 보관된 이전 버전 일기들(최신순).
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import DiarySheet from "@/components/DiarySheet";
import { api, errorText } from "@/lib/api";
import type { Diary } from "@/lib/types";

export default function ArchivesPage() {
  const { date } = useParams<{ date: string }>();
  const [items, setItems] = useState<Diary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api<{ archives: Diary[] }>(`/api/diaries/${date}/archives`)
      .then((r) => alive && setItems(r.archives))
      .catch((e) => alive && setError(errorText(e)));
    return () => {
      alive = false;
    };
  }, [date]);

  return (
    <div className="space-y-6">
      <Link href={`/diary/${date}`} className="text-sm text-accent hover:underline">← 현재 일기로</Link>
      {error && <p role="alert" className="text-up">{error}</p>}
      {!items && !error && <p className="text-sm text-muted">불러오는 중…</p>}
      {items?.length === 0 && <p className="text-sm text-muted">보관된 이전 버전이 없어요.</p>}
      {items?.map((d, i) => (
        <div key={i}>
          <p className="mx-auto mb-2 max-w-2xl text-sm text-muted">보관본 {items.length - i}</p>
          <DiarySheet diary={d} withFeedback={false} />
        </div>
      ))}
    </div>
  );
}
