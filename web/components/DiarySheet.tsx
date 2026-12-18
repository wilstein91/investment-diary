// 일기 한 장: 종이 같은 바탕에 머리말 -> 배운 것 -> 매매 -> 내일 확인할 것 순서.
import FeedbackButtons from "@/components/FeedbackButtons";
import MarketBar from "@/components/MarketBar";
import { prettyDate } from "@/lib/date";
import type { Diary } from "@/lib/types";

const won = (n: number | null) => (n === null ? "-" : n.toLocaleString("ko-KR"));

export default function DiarySheet({ diary, withFeedback = true }: { diary: Diary; withFeedback?: boolean }) {
  return (
    <article className="mx-auto max-w-2xl rounded-sm border border-paper-line bg-paper px-5 py-8 font-serif leading-8 shadow-[0_2px_0_#e6dec8,0_10px_24px_-12px_rgba(60,50,20,0.35)] sm:px-10">
      <h1 className="text-2xl font-bold">{prettyDate(diary.date)}</h1>

      <section aria-label="시장 머리말" className="mt-5 border-y border-paper-line py-4 font-sans leading-normal">
        <MarketBar market={diary.market} tone="paper" />
      </section>

      <section className="mt-7">
        <h2 className="font-sans text-sm font-bold tracking-wide text-accent">오늘 배운 것</h2>
        <ol className="mt-2 space-y-4">
          {diary.learned.map((l, i) => (
            <li key={i}>
              <p className="font-bold">{i + 1}. {l.point}</p>
              <p className="text-[0.95rem] text-ink/85">{l.why}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="mt-7">
        <h2 className="font-sans text-sm font-bold tracking-wide text-accent">오늘의 매매</h2>
        {diary.trades.length === 0 ? (
          <p className="mt-2 text-[0.95rem] text-muted">오늘은 매매가 없었다.</p>
        ) : (
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[28rem] border-collapse font-sans text-sm leading-normal">
              <thead>
                <tr className="border-b border-paper-line text-left text-xs text-muted">
                  <th className="py-1.5 pr-2 font-medium">종목</th>
                  <th className="py-1.5 pr-2 font-medium">구분</th>
                  <th className="py-1.5 pr-2 text-right font-medium">수량</th>
                  <th className="py-1.5 pr-2 text-right font-medium">가격</th>
                  <th className="py-1.5 font-medium">이유</th>
                </tr>
              </thead>
              <tbody>
                {diary.trades.map((t, i) => (
                  <tr key={i} className="border-b border-paper-line/70 align-top">
                    <td className="py-2 pr-2 font-semibold">{t.ticker}</td>
                    <td className={`py-2 pr-2 font-medium ${t.side === "buy" ? "text-up" : "text-down"}`}>{t.side === "buy" ? "매수" : "매도"}</td>
                    <td className="py-2 pr-2 text-right tabular-nums">{won(t.quantity)}</td>
                    <td className="py-2 pr-2 text-right tabular-nums">{won(t.price)}</td>
                    <td className="py-2">{t.reason ?? "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {diary.trade_note && <p className="mt-3 text-[0.95rem]">{diary.trade_note}</p>}
      </section>

      <section className="mt-7">
        <h2 className="font-sans text-sm font-bold tracking-wide text-accent">내일 확인할 것</h2>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-[0.95rem]">
          {diary.tomorrow.map((t, i) => (
            <li key={i}>{t}</li>
          ))}
        </ul>
      </section>

      <footer className="mt-8 border-t border-paper-line pt-4 font-sans text-xs leading-normal text-muted">
        <p>
          {diary.version} · {diary.provider} · {new Date(diary.created_at).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" })}
        </p>
        {withFeedback && (
          <div className="mt-2">
            <p className="mb-1 text-sm text-ink">이 일기는 어땠나요?</p>
            <FeedbackButtons target="diary" targetId={diary.date} initial={diary.feedback} />
          </div>
        )}
      </footer>
    </article>
  );
}
