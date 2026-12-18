"use client";
// 투자 질문 채팅. 오늘 대화를 불러오고, 보내면 서버가 AI 답을 만들어 돌려줍니다.
import { useEffect, useRef, useState } from "react";
import FeedbackButtons from "@/components/FeedbackButtons";
import { ApiError, api, errorText } from "@/lib/api";
import type { ChatMessage } from "@/lib/types";

const PROVIDER_LABEL: Record<string, string> = {
  openai: "OpenAI",
  "claude-cli": "Claude",
  "codex-cli": "ChatGPT",
};

export default function ChatPanel({ date }: { date: string }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    api<{ messages: ChatMessage[] }>(`/api/chat?date=${date}`)
      .then((r) => alive && setMessages(r.messages))
      .catch((e) => alive && setError(errorText(e)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [date]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, sending]);

  async function send() {
    const message = text.trim();
    if (!message || sending) return;
    setSending(true);
    setError(null);
    try {
      const r = await api<{ user_message: ChatMessage; assistant_message: ChatMessage }>("/api/chat", {
        method: "POST",
        body: { date, message },
      });
      setMessages((prev) => [...prev, r.user_message, r.assistant_message]);
      setText("");
    } catch (e) {
      // 503 = 예비 모델까지 전부 실패
      setError(e instanceof ApiError && e.status === 503 ? "AI가 지금 답하지 못했어요. 잠시 뒤에 다시 보내 주세요." : errorText(e));
    } finally {
      setSending(false);
    }
  }

  return (
    <section aria-label="투자 질문 채팅" className="flex h-[70vh] min-h-[28rem] flex-col rounded-xl border border-line bg-card lg:h-[calc(100vh-9rem)]">
      <div className="border-b border-line px-4 py-3">
        <h2 className="text-base font-semibold">오늘의 투자 질문</h2>
        <p className="text-xs text-muted">궁금한 걸 물어보세요. 오늘 대화가 일기의 재료가 돼요.</p>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-4 py-4" aria-live="polite">
        {loading && <p className="text-sm text-muted">대화를 불러오는 중…</p>}
        {!loading && messages.length === 0 && <p className="text-sm text-muted">아직 대화가 없어요. 첫 질문을 남겨 보세요.</p>}
        {messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} className="flex justify-end">
              <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-accent px-3.5 py-2 text-sm text-white">{m.content}</p>
            </div>
          ) : (
            <div key={m.id} className="max-w-[92%]">
              <p className="whitespace-pre-wrap rounded-2xl rounded-bl-sm border border-line bg-white px-3.5 py-2 text-sm leading-relaxed">{m.content}</p>
              <div className="mt-1 flex items-center gap-2 px-1">
                {m.provider && <span className="rounded bg-accent-soft px-1.5 py-0.5 text-[11px] text-accent">{PROVIDER_LABEL[m.provider] ?? m.provider}</span>}
              </div>
              <div className="px-1">
                <FeedbackButtons target="chat" targetId={m.id} initial={m.feedback} />
              </div>
            </div>
          ),
        )}
        {sending && (
          <p className="text-sm text-muted" role="status">
            답을 쓰는 중이에요<span className="animate-pulse">…</span>
          </p>
        )}
        <div ref={bottom} />
      </div>

      {error && (
        <p role="alert" className="mx-4 mb-2 rounded-md bg-red-50 px-3 py-2 text-sm text-up">
          {error}
        </p>
      )}
      <form
        className="flex items-end gap-2 border-t border-line p-3"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // 한글 조합 중 Enter는 글자 확정이므로 전송하지 않습니다.
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          rows={2}
          placeholder="질문을 입력하세요 (Enter 전송, Shift+Enter 줄바꿈)"
          aria-label="질문 입력"
          className="min-h-[2.75rem] flex-1 resize-none rounded-lg border border-line bg-white px-3 py-2 text-sm"
        />
        <button type="submit" disabled={sending || !text.trim()} className="h-11 rounded-lg bg-accent px-4 text-sm font-medium text-white disabled:opacity-40">
          보내기
        </button>
      </form>
    </section>
  );
}
