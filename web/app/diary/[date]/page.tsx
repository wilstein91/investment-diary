"use client";
// 일기 보기. 보관본이 있으면 "이전 버전 보기" 링크를 보여 줍니다.
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import DiarySheet from "@/components/DiarySheet";
import { ApiError, api, errorText } from "@/lib/api";
import type { Diary } from "@/lib/types";

export default function DiaryPage() {
  const { date } = useParams<{ date: string }>();
  const [diary, setDiary] = useState<Diary | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [archiveCount, setArchiveCount] = useState(0);

  useEffect(() => {
    let alive = true;
    api<Diary>(`/api/diaries/${date}`)
      .then((d) => alive && setDiary(d))
      .catch((e) => {
        if (!alive) return;
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        else setError(errorText(e));
      });
    api<{ archives: Diary[] }>(`/api/diaries/${date}/archives`)
      .then((r) => alive && setArchiveCount(r.archives.length))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [date]);

  if (missing)
    return (
      <div className="mx-auto max-w-md rounded-xl border border-line bg-card p-6 text-center">
        <p className="font-medium">{date}에는 쓴 일기가 없어요.</p>
        <Link href={`/write/${date}`} className="mt-4 inline-block rounded-lg bg-accent px-4 py-2 text-sm text-white">
          이 날 일기 쓰기
        </Link>
      </div>
    );
  if (error) return <p role="alert" className="text-center text-up">{error}</p>;
  if (!diary) return <p className="text-center text-sm text-muted">일기를 불러오는 중…</p>;

  return (
    <div>
      <div className="mx-auto mb-3 flex max-w-2xl items-center justify-between text-sm">
        <Link href="/list" className="text-accent hover:underline">← 쓴 날 목록</Link>
        {archiveCount > 0 && (
          <Link href={`/diary/${date}/archives`} className="rounded-md border border-line bg-card px-3 py-1 hover:bg-accent-soft">
            이전 버전 보기 ({archiveCount})
          </Link>
        )}
      </div>
      <DiarySheet diary={diary} />
    </div>
  );
}
