import clsx from "clsx";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ConfPill, dayLabel, of100, ruleLine, signed } from "../components/Ticket";
import { ErrorBox, Loading } from "../components/ui";
import { useApi } from "../lib/api";
import type { StrategyKey, StrategyView, Trades } from "../lib/types";

/** The test behind every ticket: the record of the rule that is shown, every other rule that was tried,
 *  and what the test assumes. */

const lvl = (v: number | null, s: StrategyView) => (v == null ? "none" : s.kind === "option" ? `${v > 0 ? "" : ""}${Math.round(v * 100)}%` : `${v.toFixed(1)}×`);

function Summary({ s, on, pick }: { s: StrategyView; on: boolean; pick: () => void }) {
  const r = s.record;
  return (
    <tr onClick={pick} aria-selected={on} className={clsx("cursor-pointer border-b border-ink-700 last:border-0 hover:bg-ink-800 [&>td]:px-4 [&>td]:py-3", on && "bg-ink-800")}>
      <td className={clsx("border-l-2", on ? "border-l-ink-100" : "border-l-transparent")}><div className="text-[14px] font-semibold text-ink-100">{s.label}</div><div className="t-small">{s.hold}</div></td>
      <td><ConfPill c={s.confidence} /></td>
      <td className="num text-right text-[13.5px] text-ink-100">{r.n.toLocaleString()}</td>
      <td className="num text-right text-[13.5px] text-ink-100">{of100(r.win)}</td>
      <td className={clsx("num text-right text-[13.5px] font-semibold", r.avg > 0 ? "text-up" : "text-down")}>{signed(r.avg, 1)}</td>
      <td className={clsx("num text-right text-[13.5px]", (r.first_half ?? 0) > 0 ? "text-up" : "text-down")}>{signed(r.first_half, 1)}</td>
      <td className={clsx("num text-right text-[13.5px]", (r.second_half ?? 0) > 0 ? "text-up" : "text-down")}>{signed(r.second_half, 1)}</td>
      <td className="num text-right text-[13.5px] text-ink-100">{r.up_years} of {r.years}</td>
      <td className="num text-right text-[13.5px] text-down">{signed(r.p10, 0)}</td>
    </tr>
  );
}

function Detail({ s }: { s: StrategyView }) {
  const r = s.record;
  const targets = [...new Set(s.tested.map((x) => x.target))];
  const stops = [...new Set(s.tested.map((x) => x.stop))];
  const cell = (t: number | null, st: number | null) => s.tested.find((x) => x.target === t && x.stop === st);
  return (
    <div className="mt-5 space-y-5">
      <section className="card p-5">
        <div className="flex flex-wrap items-center gap-3"><h2 className="t-title">{s.label}</h2><ConfPill c={s.confidence} /></div>
        <p className="t-body mt-1.5 max-w-[95ch]">{s.what}</p>
        <p className="mt-2 max-w-[95ch] text-[13.5px] font-medium text-ink-100">{ruleLine(s)}</p>
        {!s.passes && <p className="mt-2 max-w-[95ch] text-[13.5px] text-down">{s.why_not}</p>}
        <p className="t-small mt-2">Tested on {r.n.toLocaleString()} trades started {s.since && dayLabel(s.since)} to {s.through && dayLabel(s.through)}. A trade was held {r.held.toFixed(0)} sessions on average.
          {r.first_years.length > 0 && ` The rule was chosen on trades started ${r.first_years[0]} to ${r.first_years[r.first_years.length - 1]} and checked on ${r.second_years[0]} to ${r.second_years[r.second_years.length - 1]}.`}</p>
      </section>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        <section className="card overflow-hidden">
          <header className="border-b border-ink-700 px-5 py-3">
            <h3 className="t-head">Every target and stop that was tested</h3>
            <p className="t-small mt-0.5">Average result per trade. {s.kind === "option" ? "Target and stop are a share of the price paid for the option." : "Target and stop are in the stock's own normal move over the hold."} The outlined cell is the ticket shown.</p>
          </header>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left">
              <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Sell at</th>{stops.map((st) => <th key={String(st)} className="text-right">{st == null ? "No stop" : `Stop ${s.kind === "option" ? "−" : ""}${lvl(st, s)}`}</th>)}</tr></thead>
              <tbody>
                {targets.map((t) => (
                  <tr key={String(t)} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2.5">
                    <td className="text-[13px] text-ink-100">{t == null ? "No target" : `${s.kind === "option" ? "+" : ""}${lvl(t, s)}`}</td>
                    {stops.map((st) => {
                      const c = cell(t, st);
                      return (
                        <td key={String(st)} className="text-right">
                          {c && <span className={clsx("num inline-block rounded-[5px] px-1.5 py-0.5 text-[13px]", c.avg > 0 ? "text-up" : "text-down", c.chosen && "font-semibold outline outline-1 outline-ink-100")}
                            title={`Made money in ${of100(c.win)}; first half ${signed(c.first_half, 1)}, second half ${signed(c.second_half, 1)}; ${c.up_years} of ${c.years} years up`}>{signed(c.avg, 1)}</span>}
                        </td>);
                    })}
                  </tr>))}
              </tbody>
            </table>
          </div>
          <footer className="border-t border-ink-700 px-5 py-2.5 text-[12.5px] text-ink-400">
            A ticket always carries a stop, so the choice is made among the cells that have both. In this test a stop lowered the average result in return for a smaller worst case.
          </footer>
        </section>

        <section className="card overflow-hidden">
          <header className="border-b border-ink-700 px-5 py-3"><h3 className="t-head">By the year the trade started</h3></header>
          <table className="w-full border-collapse text-left">
            <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Year</th><th className="text-right">Trades</th><th className="text-right">Made money</th><th className="text-right">Average result</th></tr></thead>
            <tbody>
              {r.by_year.map((y) => (
                <tr key={y.year} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2">
                  <td className="num text-[13px] text-ink-100">{y.year}</td><td className="num text-right text-[13px]">{y.n.toLocaleString()}</td>
                  <td className="num text-right text-[13px]">{of100(y.win)}</td>
                  <td className={clsx("num text-right text-[13px] font-semibold", y.avg > 0 ? "text-up" : "text-down")}>{signed(y.avg, 1)}</td>
                </tr>))}
            </tbody>
          </table>
        </section>
      </div>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
        {s.groups.length > 0 && (
          <section className="card overflow-hidden">
            <header className="border-b border-ink-700 px-5 py-3">
              <h3 className="t-head">The same ticket on every stock, by how much the stock moves</h3>
              <p className="t-small mt-0.5">This is what decides whether a stock outside today's picks still gets a ticket.</p>
            </header>
            <table className="w-full border-collapse text-left">
              <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Stocks that are</th><th className="text-right">Made money</th><th className="text-right">Average</th><th className="text-right">Test</th></tr></thead>
              <tbody>
                {s.groups.map((g) => (
                  <tr key={g.group} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2">
                    <td className="text-[13px] text-ink-100">{g.name}</td><td className="num text-right text-[13px]">{of100(g.win)}</td>
                    <td className={clsx("num text-right text-[13px] font-semibold", g.avg > 0 ? "text-up" : "text-down")}>{signed(g.avg, 1)}</td>
                    <td className={clsx("text-right text-[12.5px] font-medium", g.passes ? "text-up" : "text-ink-400")}>{g.passes ? "Passed" : "Not passed"}</td>
                  </tr>))}
              </tbody>
            </table>
          </section>)}
        {s.sides && (
          <section className="card p-5">
            <h3 className="t-head">Calls and puts separately</h3>
            <dl className="mt-3 grid grid-cols-2 gap-4 text-[13px]">
              {(["calls", "puts"] as const).map((k) => (
                <div key={k}><dt className="t-label">{k}</dt>
                  <dd className="mt-1 text-ink-100"><span className={clsx("num text-[16px] font-semibold", s.sides![k].avg > 0 ? "text-up" : "text-down")}>{signed(s.sides![k].avg, 1)}</span> a trade, made money in {of100(s.sides![k].win)}</dd></div>))}
            </dl>
          </section>)}
        <section className="card overflow-hidden">
          <header className="border-b border-ink-700 px-5 py-3"><h3 className="t-head">Latest finished trades</h3></header>
          <table className="w-full border-collapse text-left">
            <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Started</th><th>Stock</th><th>How it ended</th><th className="text-right">Sessions</th><th className="text-right">Result</th></tr></thead>
            <tbody>
              {s.recent.map((x, i) => (
                <tr key={i} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2">
                  <td className="num text-[13px]">{dayLabel(x.date)}</td>
                  <td>{s.key === "index_up" || s.key === "index_down" ? <span className="text-[13px] font-semibold text-ink-100">{x.ticker}</span>
                    : <Link to={`/t/${x.ticker}`} className="text-[13px] font-semibold text-ink-100 hover:text-accent">{x.ticker}</Link>}</td>
                  <td className="text-[13px]">{x.how}</td><td className="num text-right text-[13px]">{x.sessions}</td>
                  <td className={clsx("num text-right text-[13px] font-semibold", x.result > 0 ? "text-up" : "text-down")}>{signed(x.result, 0)}</td>
                </tr>))}
            </tbody>
          </table>
        </section>
      </div>
    </div>
  );
}

export default function Track() {
  const { data, error } = useApi<Trades>("trades");
  const [key, setKey] = useState<StrategyKey | null>(null);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const s = data.strategies.find((x) => x.key === key) ?? data.strategies.find((x) => x.passes) ?? data.strategies[0];
  const a = data.assumptions;
  return (
    <div>
      <div className="mb-5">
        <h1 className="t-display">Track record</h1>
        <p className="t-body mt-1.5 max-w-[90ch] text-ink-400">Each ticket rule was replayed on every past day with the real daily prices that followed. {a.requirement}</p>
      </div>
      <section className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[900px] border-collapse text-left">
            <thead>
              <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
                <th>Time frame</th><th>Result of the test</th><th className="text-right">Trades</th><th className="text-right">Made money</th><th className="text-right">Average</th>
                <th className="text-right">First half</th><th className="text-right">Second half</th><th className="text-right">Years up</th><th className="text-right">1 in 10 lost</th>
              </tr>
            </thead>
            <tbody>{data.strategies.map((x) => <Summary key={x.key} s={x} on={x.key === s.key} pick={() => setKey(x.key)} />)}</tbody>
          </table>
        </div>
      </section>
      <Detail s={s} />
      <section className="card mt-5 p-5">
        <h3 className="t-head">What the test assumes</h3>
        <ul className="mt-2 max-w-[100ch] list-disc space-y-1.5 pl-5 text-[13px] leading-snug text-ink-200">
          <li>The buy is at the day's opening price. Each later session is checked with its open, high, low and close.</li>
          <li>When the stop and the sell price both fall inside one session, the stop is counted. When the price jumps past a level overnight, the fill is the opening price, not the level.</li>
          <li>Shares use recorded prices only, less {(a.stock_cost * 100).toFixed(1)}% for trading in and out.</li>
          <li>No history of option prices is on file. Past option prices are worked out with the standard option formula from the stock price, the days left, and a volatility of {a.iv_ratio} times the stock's own recent volatility. {a.iv_note} Each option trade is charged {(a.option_cost * 100).toFixed(0)}% of the price paid.</li>
          <li>Because of that, option results are estimates. Real fills on thinly traded contracts can be worse than shown.</li>
          {a.contracts && <li>{a.contracts} Past trades could not be checked this way, because no history of contract volume is on file.</li>}
          <li>Past results do not promise future ones. A year like the rule's worst year can happen again.</li>
        </ul>
      </section>
    </div>
  );
}
