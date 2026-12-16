import clsx from "clsx";
import { useState } from "react";
import { Link } from "react-router-dom";
import { ConfPill, of100, signed, whole } from "../components/Ticket";
import { ErrorBox, Loading } from "../components/ui";
import { useApi } from "../lib/api";
import type { Trades } from "../lib/types";

/** What it takes to average a weekly dollar figure by following the tickets: the stake per trade and the
 *  money that has to sit behind it, from the tested record. Averages, not a weekly paycheck. */

export default function Income() {
  const { data, error } = useApi<Trades>("trades");
  const [raw, setRaw] = useState("10000");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const target = Math.max(0, Number(raw.replace(/[^0-9.]/g, "")) || 0);
  const rows = data.income ?? [];
  return (
    <div>
      <div className="mb-5">
        <h1 className="t-display">Income plan</h1>
        <p className="t-body mt-1.5 max-w-[92ch] text-ink-400">Pick a weekly figure. For each way of trading that passed its test, this shows the stake per trade and the money needed behind it for the tested record to average that figure. It is an average over years. Single weeks, and whole years, come in well above and below it.</p>
      </div>
      <label className="card flex flex-wrap items-center gap-3 p-4">
        <span className="text-[14px] font-semibold text-ink-100">I want to average</span>
        <span className="flex h-[38px] items-center rounded-[6px] border border-ink-600 bg-ink-900 px-3 focus-within:border-accent">
          <span className="num text-[16px] text-ink-400">$</span>
          <input value={raw} onChange={(e) => setRaw(e.target.value)} inputMode="numeric" aria-label="Weekly target in dollars"
            className="num w-[110px] bg-transparent pl-1 text-[18px] font-semibold text-ink-100 outline-none" />
        </span>
        <span className="text-[14px] font-semibold text-ink-100">a week</span>
        <span className="t-small">= {whole(target * 52)} a year</span>
      </label>

      <section className="card mt-5 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] border-collapse text-left">
            <thead>
              <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
                <th>Way of trading</th><th className="text-right">Stake on each trade</th><th className="text-right">Money in trades, typical day</th><th className="text-right">Busiest day on record</th>
                <th className="text-right">Trades that made money</th><th className="text-right">Average week in its worst year</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-3 [&>td]:align-top">
                  <td>
                    <div className="flex flex-wrap items-center gap-2"><span className="text-[14px] font-semibold text-ink-100">{r.label}</span><ConfPill c={r.confidence} /></div>
                    <div className="t-small mt-1 max-w-[280px]">{r.hold}; about {r.trades_per_week.toFixed(1)} new trades a week, {Math.round(r.avg_open)} open at once on a typical day.{r.condition && ` ${r.condition}`}</div>
                  </td>
                  <td className="text-right"><span className="num text-[15px] font-semibold text-ink-100">{whole(target * r.stake_per_dollar)}</span><div className="t-small">{signed(r.avg, 1)} a trade on average</div></td>
                  <td className="text-right"><span className="num text-[15px] font-semibold text-ink-100">{whole(target * r.capital_avg_per_dollar)}</span></td>
                  <td className="text-right"><span className="num text-[15px] font-semibold text-ink-100">{whole(target * r.capital_max_per_dollar)}</span><div className="t-small">{r.max_open.toLocaleString()} trades open</div></td>
                  <td className="text-right"><span className="num text-[14px] text-ink-100">{of100(r.win)}</span><div className="t-small">1 in 10 lost {signed(r.p10, 0).replace("−", "")}+</div></td>
                  <td className="text-right">
                    <span className={clsx("num text-[15px] font-semibold", (r.worst_year_per_dollar ?? 0) >= 0 ? "text-up" : "text-down")}>{r.worst_year_per_dollar == null ? "–" : `${r.worst_year_per_dollar < 0 ? "−" : "+"}$${Math.abs(Math.round(target * r.worst_year_per_dollar)).toLocaleString()}`}</span>
                    <div className="t-small">{r.worst_year} · {r.up_years} of {r.years} years up</div>
                  </td>
                </tr>))}
            </tbody>
          </table>
        </div>
        <footer className="border-t border-ink-700 px-5 py-3 text-[12.5px] leading-snug text-ink-400">
          The stake is what you put into every ticket. The money needed is that stake times the number of trades open together. {rows.some((r) => r.modelled) && "Option rows rest on estimated option prices; the Shares row uses recorded prices only."}
        </footer>
      </section>

      <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section className="card p-5">
          <h2 className="t-head">What "safe" means in these numbers</h2>
          <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[13px] leading-snug text-ink-200">
            <li>No row is safe in the sense of a savings account. The last two columns show what one trade in ten lost and what the worst year did to the weekly average.</li>
            {rows.some((r) => r.modelled) && <li>The option rows need less money because each trade can lose most of what is paid. In the worst year on record they lost money week after week.</li>}
            <li>Income does not arrive weekly. Most of the result comes from the trades that reach their sell price, weeks or months after they are bought.</li>
            <li>The <Link to="/fund" className="text-accent">live test</Link> shows what following the tickets does week by week from now on.</li>
          </ul>
        </section>
        <section className="card p-5">
          <h2 className="t-head">Weekly income trades that were tested and did not pass</h2>
          <p className="t-small mt-0.5">On steady, profitable companies, 2019 to 2026, with estimated option prices (tested 15 Dec 2026).</p>
          <ul className="mt-2 list-disc space-y-1.5 pl-5 text-[13px] leading-snug text-ink-200">
            <li>Selling a put spread each week (sell 3% below the price, buy 8% below): won 61 of 100 weeks but averaged −2.8% of the money at risk, and lost in 8 of 8 years.</li>
            <li>Selling a cash-backed put 3% below the price each week: won 69 of 100 weeks, averaged −0.1%.</li>
            <li>Owning the shares and selling a weekly call 3% above the price: averaged 0.0% a week, against +0.1% for just holding the shares.</li>
            <li>Selling a monthly call 3% above the price: +0.5% a month, against +1.0% a month for just holding the shares.</li>
          </ul>
          <p className="t-small mt-3">In each case the small premium collected did not cover the occasional large loss, or it gave away more of the gain than it paid.</p>
        </section>
      </div>
    </div>
  );
}
