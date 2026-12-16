import clsx from "clsx";
import { AlertTriangle, ArrowRight, ArrowUpDown, TrendingDown, TrendingUp } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { RefreshButton } from "../components/Refresh";
import { ConfPill, dayLabel, of100, ruleLine, Share, signed, TicketTable } from "../components/Ticket";
import { ErrorBox, Loading } from "../components/ui";
import { useApi } from "../lib/api";
import type { StrategyKey, StrategyView, Trades } from "../lib/types";

/** The trade desk: pick a way of trading, read the orders. One row is one order: what to buy, the price
 *  to pay at most, the price to sell at, the price to get out at, and the last day to hold it. */

const WAY = { up: "Gains when prices rise", down: "Gains when prices fall", both: "Trades both directions" } as const;
const isFund = (s: StrategyView) => s.key === "index_up" || s.key === "index_down";

function Way({ w }: { w: StrategyView["way"] }) {
  const I = w === "down" ? TrendingDown : w === "both" ? ArrowUpDown : TrendingUp;
  return <span className={clsx("inline-flex items-center gap-1.5 text-[12.5px] font-medium", w === "down" ? "text-down" : w === "both" ? "text-ink-200" : "text-up")}><I className="h-3.5 w-3.5" />{WAY[w ?? "up"]}</span>;
}

/** What the two directions come to today, in a sentence each. */
function BothWays({ all }: { all: StrategyView[] }) {
  const offered = (w: "up" | "down") => all.filter((s) => s.passes && s.way === w).reduce((n, s) => n + s.ideas.length, 0);
  const up = offered("up"), down = offered("down");
  const tried = all.filter((s) => s.way === "down" && !s.passes);
  return (
    <section className="card mb-4 grid grid-cols-1 gap-4 p-5 md:grid-cols-2">
      <div><Way w="up" /><p className="mt-1.5 text-[13.5px] leading-snug text-ink-100">{up ? `${up} orders today from rules that passed their test.` : "No rule that passed its test has an order today."}</p></div>
      <div><Way w="down" /><p className="mt-1.5 text-[13.5px] leading-snug text-ink-100">
        {down ? `${down} orders today from rules that passed their test.` : "No order today. "}
        {!down && tried.length > 0 && `${tried.map((s) => `${s.label} averaged ${signed(s.record.avg, 1)} a trade`).join("; ")}. Open a card to see what it would pick.`}
      </p></div>
    </section>
  );
}

function StrategyCard({ s, on, pick }: { s: StrategyView; on: boolean; pick: () => void }) {
  const n = s.ideas.length;
  return (
    <button onClick={pick} aria-pressed={on}
      className={clsx("card flex flex-col p-4 text-left transition-colors", on ? "border-ink-100 ring-1 ring-ink-100" : "hover:border-ink-600")}>
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-[family-name:var(--font-display)] text-[16px] font-semibold tracking-tight text-ink-100">{s.label}</span>
        <span className="t-small whitespace-nowrap">{s.hold}</span>
      </div>
      <div className="mt-2"><Way w={s.way} /></div>
      <div className="mt-2.5"><ConfPill c={s.confidence} record={s.record} /></div>
      <div className="mt-3 text-[13px] leading-snug text-ink-200">
        Made money in <span className="num font-semibold text-ink-100">{of100(s.record.win)}</span> past trades,{" "}
        <span className={clsx("num font-semibold", s.record.avg > 0 ? "text-up" : "text-down")}>{signed(s.record.avg, 1)}</span> a trade on average.
      </div>
      <div className="mt-auto pt-3 text-[12.5px] font-medium text-ink-100">
        {s.passes ? (n ? `${n} trade${n > 1 ? "s" : ""} today` : s.condition && !s.condition.active ? `Waiting for ${s.condition.waiting ?? "a pullback"}` : "No trade today") : s.watch.length ? `${s.watch.length} to watch, not offered` : "No trades offered"}
      </div>
    </button>
  );
}

function Evidence({ s }: { s: StrategyView }) {
  const r = s.record;
  const max = Math.max(...r.by_year.map((y) => Math.abs(y.avg)), 0.01);
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_1fr]">
      <section className="card p-5">
        <h3 className="t-head">How often this exact ticket has worked</h3>
        <p className="t-small mt-1">{r.n.toLocaleString()} past trades, {s.since && dayLabel(s.since)} to {s.through && dayLabel(s.through)}. Each was replayed on the real daily prices that followed.</p>
        <div className="mt-4 space-y-2.5">
          <Share label="Ended with a gain" v={r.win} color="var(--color-up)" />
          <Share label="Reached the sell price" v={r.target_hit} color="var(--color-up)" />
          <Share label="Hit the stop loss" v={r.stop_hit} color="var(--color-down)" />
          <Share label="Sold on the exit date" v={r.timed_out} />
        </div>
        <dl className="mt-4 grid grid-cols-3 gap-4 border-t border-ink-700 pt-4 text-[13px]">
          <div><dt className="t-label">Average result</dt><dd className={clsx("num mt-1 text-[16px] font-semibold", r.avg > 0 ? "text-up" : "text-down")}>{signed(r.avg, 1)}</dd></div>
          <div><dt className="t-label">A typical trade</dt><dd className="num mt-1 text-[16px] font-semibold text-ink-100">{signed(r.median, 0)}</dd></div>
          <div><dt className="t-label">1 in 10 lost at least</dt><dd className="num mt-1 text-[16px] font-semibold text-down">{signed(r.p10, 0)}</dd></div>
        </dl>
        <p className="t-small mt-4">
          The stop has a price: with the same sell price and no stop, the average was {signed(s.no_stop.avg, 1)} a trade, and 1 trade in 10 lost {s.no_stop.p10 <= -0.99 ? "everything paid" : `${signed(s.no_stop.p10, 0).replace("−", "")} or more`}.
          {s.modelled && " Option prices in this test are worked out from the stock's price and how much it moves, because no history of option prices is on file. Treat them as estimates."}
        </p>
      </section>
      <section className="card p-5">
        <h3 className="t-head">Average result by the year the trade started</h3>
        <p className="t-small mt-1">{r.up_years} of {r.years} years made money{r.worst_year != null && r.worst_year_avg != null && `. The worst was ${r.worst_year}, at ${signed(r.worst_year_avg, 1)} a trade`}.</p>
        <div className="mt-4 space-y-2">
          {r.by_year.map((y) => (
            <div key={y.year} className="grid grid-cols-[44px_1fr_64px] items-center gap-3 text-[13px]">
              <span className="num text-ink-400">{y.year}</span>
              <div className="relative h-4">
                <div className="absolute inset-y-0 left-1/2 w-px bg-ink-600" />
                <div className="absolute inset-y-[3px] rounded-[2px]" style={{ background: y.avg >= 0 ? "var(--color-up)" : "var(--color-down)",
                  left: y.avg >= 0 ? "50%" : `${50 - (Math.abs(y.avg) / max) * 50}%`, width: `${(Math.abs(y.avg) / max) * 50}%` }} />
              </div>
              <span className={clsx("num text-right", y.avg >= 0 ? "text-up" : "text-down")}>{signed(y.avg, 1)}</span>
            </div>))}
        </div>
        <Link to="/track" className="mt-4 inline-flex items-center gap-1 text-[13px] font-medium text-accent">Every rule that was tested<ArrowRight className="h-3.5 w-3.5" /></Link>
      </section>
    </div>
  );
}

const STEPS = [
  ["Pick a time frame", "Each one is a different way to trade the same research."],
  ["Place the buy as a limit order", "Use the buy price as your limit. If the market is above it, wait or skip."],
  ["Set the two exits right away", "A sell order at the sell price and a stop at the stop price."],
  ["Close on the exit date", "If neither exit has filled by then, sell at the market."],
];

export default function Desk() {
  const { data, error } = useApi<Trades>("trades");
  const [key, setKey] = useState<StrategyKey | null>(null);
  const nav = useNavigate();
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const first = data.strategies.find((s) => s.passes && s.ideas.length) ?? data.strategies[0];
  const s = data.strategies.find((x) => x.key === key) ?? first;
  const rows = s.passes ? s.ideas : s.watch;
  return (
    <div>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="t-display">Trade desk</h1>
          <p className="t-body mt-1.5 text-ink-400">Orders for {dayLabel(data.for_date)}. Ideas come from the {data.assumptions.top_n ?? 50} most traded stocks and the main index funds. Each line says what to buy, the most to pay, where to sell, where to get out, and the last day to hold.</p>
        </div>
        <RefreshButton onDone={() => window.location.reload()} />
      </div>

      <BothWays all={data.strategies} />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {data.strategies.map((x) => <StrategyCard key={x.key} s={x} on={x.key === s.key} pick={() => setKey(x.key)} />)}
      </div>

      <section className="card mt-5 overflow-hidden">
        <header className="border-b border-ink-700 px-5 py-4">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="t-title">{s.label}: {s.hold}</h2>
            <ConfPill c={s.confidence} record={s.record} />
          </div>
          <p className="t-body mt-1.5 max-w-[92ch]">{s.what}</p>
          <p className="mt-2 max-w-[92ch] text-[13.5px] font-medium text-ink-100">{ruleLine(s)}</p>
        </header>
        {s.passes && s.condition && (
          <div className={clsx("border-b border-ink-700 px-5 py-3 text-[13.5px] leading-snug text-ink-100", s.condition.active ? "bg-up/5" : "bg-ink-850")}>
            <span className="font-semibold">{s.condition.active ? "Open today." : `Waiting for ${s.condition.waiting ?? "a pullback"}.`}</span> {s.condition.text} The past 5 sessions: {signed(s.condition.now, 1)}.
            {" "}That has been true on about {Math.round(s.condition.share_of_days * 100)} of every 100 days.
          </div>)}
        {!s.passes && (
          <div className="flex gap-3 border-b border-ink-700 bg-amber/5 px-5 py-3.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber" />
            <div className="text-[13.5px] leading-snug text-ink-100">
              <span className="font-semibold">No trades are offered for this time frame.</span> {s.why_not}
              {rows.length > 0 && " The rows below are what the rule would pick today, shown so you can see it, not as advice to place them."}
            </div>
          </div>)}
        {rows.length ? <TicketTable rows={rows} quiet={!s.passes} onOpen={isFund(s) ? undefined : (t) => nav(`/t/${t.ticker}${s.key === "puts" ? "" : `?plan=${s.key}`}`)} />
          : <div className="px-5 py-10 text-center text-[14px] text-ink-400">{s.passes ? (s.condition && !s.condition.active ? `No trades until there is ${s.condition.waiting ?? "a pullback"}.` : "The rule found nothing to buy today.") : s.condition && !s.condition.active ? `Nothing to show: the rule is waiting for ${s.condition.waiting ?? "a pullback"}.` : "Nothing to show today."}</div>}
        {rows.length > 0 && (
          <footer className="border-t border-ink-700 px-5 py-3 text-[12.5px] text-ink-400">
            {s.kind === "option"
              ? `${data.assumptions.contracts ?? ""} Prices are the middle of the bid and ask when last checked. One contract covers 100 shares.`
              : "Prices are from last night's close."}
          </footer>)}
        {!!s.skipped?.length && (
          <details className="border-t border-ink-700 px-5 py-3 text-[13px]">
            <summary className="cursor-pointer font-medium text-ink-100">{s.skipped.length} left out because no contract trades enough</summary>
            <ul className="mt-2 space-y-1.5">{s.skipped.map((x) => <li key={x.ticker + x.action} className="text-ink-200"><span className="font-semibold text-ink-100">{x.ticker}</span> {x.why}</li>)}</ul>
          </details>)}
      </section>

      <div className="mt-5"><Evidence s={s} /></div>

      <section className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map(([h, t], i) => (
          <div key={h} className="flex gap-3">
            <span className="num grid h-6 w-6 shrink-0 place-items-center rounded-full bg-ink-100 text-[12px] font-semibold text-ink-950">{i + 1}</span>
            <div><div className="text-[13.5px] font-semibold text-ink-100">{h}</div><div className="t-small mt-0.5">{t}</div></div>
          </div>))}
      </section>
    </div>
  );
}
