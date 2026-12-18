"use client";
// 첫 화면 "오늘": 왼쪽 투자 질문 채팅 + 오른쪽 시장 머리말과 일기 쓰기 버튼.
import Link from "next/link";
import ChatPanel from "@/components/ChatPanel";
import TodayMarket from "@/components/TodayMarket";
import { prettyDate, todayKST } from "@/lib/date";
import { useState } from "react";

export default function TodayPage() {
  const [today] = useState(todayKST);
  return (
    <div>
      <h1 className="mb-4 font-serif text-2xl font-bold" suppressHydrationWarning>
        {prettyDate(today)}
      </h1>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <ChatPanel date={today} />
        <div className="space-y-4">
          <TodayMarket date={today} />
          <section className="rounded-xl border border-line bg-card p-4">
            <h2 className="text-base font-semibold">하루 마무리</h2>
            <p className="mt-1 text-sm text-muted">오늘 매매를 정리하고, 대화 내용을 일기 한 장으로 만들어요.</p>
            <Link
              href={`/write/${today}`}
              className="mt-3 inline-block rounded-lg bg-accent px-4 py-2.5 text-sm font-medium text-white hover:opacity-90"
            >
              오늘 일기 쓰기
            </Link>
            <Link href={`/diary/${today}`} className="ml-3 text-sm text-accent hover:underline">
              이미 쓴 일기 보기
            </Link>
          </section>
        </div>
      </div>
    </div>
  );
}
