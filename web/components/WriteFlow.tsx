"use client";
// 일기 쓰기 흐름: 대화에서 매매 찾기(suggest) -> (없으면) 매매 묻기 -> 표로 정리(parse) -> 저장(PUT) -> 일기 생성(generate) -> 일기 화면.
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import TradeTable from "@/components/TradeTable";
import { ApiError, api, errorText } from "@/lib/api";
import type { Diary, GenerateMode, Trade } from "@/lib/types";

type ParseResult = { trades: Trade[]; missing_question: string | null };

export default function WriteFlow({ date }: { date: string }) {
  const router = useRouter();
  const [text, setText] = useState("");
  const [parsed, setParsed] = useState<ParseResult | null>(null);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState<null | "parse" | "generate">(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [suggesting, setSuggesting] = useState(true); // 오늘 대화에서 매매를 찾는 중인지
  const [fromChat, setFromChat] = useState(false); // 표가 대화에서 찾은 매매인지

  // 시작할 때 오늘 채팅에서 말한 매매를 먼저 찾아 봅니다.
  // 찾으면 그 표를 보여 주고, 없거나 실패하면 기존처럼 "오늘 매매 있었어요?"를 묻습니다.
  useEffect(() => {
    let alive = true; // 화면을 벗어난 뒤 늦게 온 답은 버립니다
    api<ParseResult>(`/api/trades/suggest?date=${date}`)
      .then((r) => {
        if (!alive || r.trades.length === 0) return;
        setParsed(r);
        setTrades(r.trades);
        setFromChat(true);
      })
      .catch(() => {}) // 찾기에 실패해도 직접 적는 흐름으로 넘어갑니다
      .finally(() => {
        if (alive) setSuggesting(false);
      });
    return () => {
      alive = false;
    };
  }, [date]);

  async function runParse(body: string) {
    setBusy("parse");
    setError(null);
    try {
      const r = await api<ParseResult>("/api/trades/parse", { method: "POST", body: { date, text: body } });
      setParsed(r);
      setTrades(r.trades);
      setAnswer("");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  // 되묻는 질문에 대한 답: 이전 표 + 새 답을 합쳐 다시 보냅니다.
  function sendAnswer() {
    const merged = `${text || "(오늘 채팅에서 찾은 매매)"}\n\n[지금까지 정리한 표]\n${JSON.stringify(trades)}\n\n[되물음]\n${parsed?.missing_question}\n[답]\n${answer}`;
    runParse(merged);
  }

  async function generate(list: Trade[], mode: GenerateMode) {
    setBusy("generate");
    setError(null);
    try {
      await api("/api/trades", { method: "PUT", body: { date, trades: list } });
      await api<Diary>(`/api/diaries/${date}/generate`, { method: "POST", body: { mode } });
      router.push(`/diary/${date}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setConflict(true);
      } else {
        setError(errorText(e));
      }
      setBusy(null);
    }
  }

  const clean = () => trades.filter((t) => t.ticker.trim() !== "").map((t) => ({ ...t, ticker: t.ticker.trim() }));
  const pendingList = parsed ? clean() : [];
  const working = busy !== null;

  return (
    <div className="mx-auto max-w-2xl space-y-5">
      {suggesting && (
        <p className="rounded-xl border border-line bg-card p-5 text-sm text-muted">오늘 대화에서 말한 매매를 찾는 중이에요…</p>
      )}

      {!suggesting && !fromChat && (
        <section className="rounded-xl border border-line bg-card p-5">
          <h2 className="font-serif text-xl font-bold">오늘 매매 있었어요?</h2>
          <p className="mt-1 text-sm text-muted">편하게 말하듯 적어 주세요. 예: 삼성전자 10주를 7만1천원에 샀어요. 반도체가 회복될 것 같아서요.</p>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            disabled={working}
            aria-label="오늘 매매 내용"
            className="mt-3 w-full rounded-lg border border-line bg-white px-3 py-2 text-sm"
            placeholder="오늘 한 매매를 적어 주세요"
          />
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={working || !text.trim()}
              onClick={() => runParse(text)}
              className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
            >
              {busy === "parse" ? "정리하는 중…" : "표로 정리하기"}
            </button>
            <button
              type="button"
              disabled={working}
              onClick={() => generate([], "new")}
              className="rounded-lg border border-accent px-4 py-2 text-sm text-accent hover:bg-accent-soft disabled:opacity-40"
            >
              매매 없음 · 바로 일기 만들기
            </button>
          </div>
        </section>
      )}

      {parsed && (
        <section className="rounded-xl border border-line bg-card p-5">
          <h2 className="text-base font-semibold">{fromChat ? "대화에서 찾은 매매예요. 맞나요?" : "정리된 매매 표"}</h2>
          <p className="mb-3 text-sm text-muted">
            {fromChat ? "틀린 칸은 눌러 고치고, 아닌 줄은 삭제하고, 빠진 매매는 행을 추가하세요." : "칸을 눌러 직접 고칠 수 있어요."}
          </p>
          {parsed.missing_question && (
            <div className="mb-4 rounded-lg bg-accent-soft p-3">
              <p className="text-sm font-medium text-accent">{parsed.missing_question}</p>
              <div className="mt-2 flex gap-2">
                <input
                  value={answer}
                  onChange={(e) => setAnswer(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.nativeEvent.isComposing && answer.trim() && !working) sendAnswer();
                  }}
                  aria-label="되묻는 질문에 대한 답"
                  className="min-w-0 flex-1 rounded-md border border-line bg-white px-2 py-1.5 text-sm"
                />
                <button type="button" disabled={working || !answer.trim()} onClick={sendAnswer} className="rounded-md bg-accent px-3 text-sm text-white disabled:opacity-40">
                  답하기
                </button>
              </div>
            </div>
          )}
          {trades.length === 0 && <p className="mb-2 text-sm text-muted">매매가 없는 날로 정리됐어요. 필요하면 행을 추가하세요.</p>}
          <TradeTable trades={trades} onChange={setTrades} />
          <button
            type="button"
            disabled={working}
            onClick={() => generate(pendingList, "new")}
            className="mt-5 w-full rounded-lg bg-accent px-4 py-2.5 text-sm font-medium text-white disabled:opacity-40"
          >
            {busy === "generate" ? "일기를 쓰는 중이에요… (조금 걸려요)" : "저장하고 일기 만들기"}
          </button>
        </section>
      )}

      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-up">
          {error}
        </p>
      )}

      {conflict && (
        <div role="dialog" aria-modal="true" aria-labelledby="conflict-title" className="fixed inset-0 z-10 flex items-center justify-center bg-black/40 p-4">
          <div className="w-full max-w-md rounded-xl bg-card p-5 shadow-xl">
            <h2 id="conflict-title" className="text-lg font-semibold">이 날 일기가 이미 있어요</h2>
            <p className="mt-1 text-sm text-muted">기존 일기를 어떻게 할까요?</p>
            <div className="mt-4 flex flex-col gap-2">
              <button
                type="button"
                onClick={() => {
                  setConflict(false);
                  generate(pendingList, "archive");
                }}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white"
              >
                이전 것 보관 후 새로 쓰기 (추천)
              </button>
              <button
                type="button"
                onClick={() => {
                  setConflict(false);
                  generate(pendingList, "overwrite");
                }}
                className="rounded-lg border border-up px-4 py-2 text-sm text-up hover:bg-red-50"
              >
                덮어쓰기 (이전 것은 사라져요)
              </button>
              <button
                type="button"
                onClick={() => router.push(`/diary/${date}`)}
                className="rounded-lg border border-line px-4 py-2 text-sm hover:bg-accent-soft"
              >
                기존 유지 (기존 일기 보러 가기)
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
