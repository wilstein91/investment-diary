"use client";
// 👍/👎 버튼. 👎를 누르면 이유 한 줄(선택)을 받고, 보내면 /api/feedback 으로 보냅니다.
import { useState } from "react";
import { api, errorText } from "@/lib/api";
import type { Feedback } from "@/lib/types";

type Props = { target: "chat" | "diary"; targetId: number | string; initial: Feedback };

export default function FeedbackButtons({ target, targetId, initial }: Props) {
  const [fb, setFb] = useState<Feedback>(initial);
  const [asking, setAsking] = useState(false); // 👎 이유 입력 칸 열림
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function send(value: 1 | 0, text: string | null) {
    setBusy(true);
    setErr(null);
    try {
      await api("/api/feedback", {
        method: "POST",
        body: { target, target_id: targetId, value, ...(text ? { comment: text } : {}) },
      });
      setFb({ value, comment: text });
      setAsking(false);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const base = "rounded-md border px-2 py-0.5 text-sm disabled:opacity-50";
  return (
    <div className="mt-2 text-sm">
      <div className="flex items-center gap-2">
        <button
          type="button"
          aria-label="좋아요"
          aria-pressed={fb?.value === 1}
          disabled={busy}
          onClick={() => send(1, null)}
          className={`${base} ${fb?.value === 1 ? "border-accent bg-accent-soft" : "border-line bg-white/60 hover:bg-accent-soft"}`}
        >
          👍
        </button>
        <button
          type="button"
          aria-label="별로예요"
          aria-pressed={fb?.value === 0}
          disabled={busy}
          onClick={() => setAsking(true)}
          className={`${base} ${fb?.value === 0 ? "border-down bg-blue-50" : "border-line bg-white/60 hover:bg-blue-50"}`}
        >
          👎
        </button>
        {fb && !asking && <span className="text-xs text-muted">남겼어요{fb.comment ? ` · ${fb.comment}` : ""}</span>}
      </div>
      {asking && (
        <form
          className="mt-2 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            send(0, comment.trim() || null);
          }}
        >
          <input
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={200}
            placeholder="어떤 점이 별로였나요? (선택)"
            aria-label="별로였던 이유"
            className="min-w-0 flex-1 rounded-md border border-line bg-white px-2 py-1"
          />
          <button type="submit" disabled={busy} className="rounded-md bg-accent px-3 py-1 text-white disabled:opacity-50">
            보내기
          </button>
          <button type="button" onClick={() => setAsking(false)} className="rounded-md px-2 py-1 text-muted hover:underline">
            취소
          </button>
        </form>
      )}
      {err && <p role="alert" className="mt-1 text-xs text-up">{err}</p>}
    </div>
  );
}
