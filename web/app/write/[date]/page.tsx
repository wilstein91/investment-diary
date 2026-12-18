"use client";
import { useParams } from "next/navigation";
import WriteFlow from "@/components/WriteFlow";
import { prettyDate } from "@/lib/date";

export default function WritePage() {
  const { date } = useParams<{ date: string }>();
  return (
    <div>
      <h1 className="mb-4 text-center font-serif text-2xl font-bold">{prettyDate(date)} 일기 쓰기</h1>
      <WriteFlow date={date} />
    </div>
  );
}
