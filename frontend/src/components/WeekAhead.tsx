import clsx from "clsx";
import { Link } from "react-router-dom";
import { pct, usd } from "../lib/format";
import type { WeekAhead as Week, WeekIdea } from "../lib/types";
import { Pill } from "./ui";

const day = (d: string) => new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

function Rows({ title, tone, items }: { title: string; tone: "up" | "down"; items: WeekIdea[] }) {
  return (
    <div>
      <h3 className={clsx("t-head", tone === "up" ? "text-up" : "text-down")}>{title}</h3>
      <table className="mt-2 w-full text-[14px]">
        <thead><tr className="text-left text-[12.5px] text-ink-400">
          <th className="py-1.5 font-medium">Stock</th><th className="font-medium">Rank</th><th className="font-medium">Model's 5-day estimate</th><th className="font-medium">Price</th><th className="font-medium">Result</th></tr></thead>
        <tbody>{items.map((i) => (
          <tr key={i.ticker} className="border-t border-ink-700">
            <td className="py-2"><Link to={`/t/${i.ticker}`} className="font-semibold text-ink-100 hover:text-accent">{i.ticker}</Link>{" "}
              <span className="text-[13px] text-ink-400">{i.name}</span></td>
            <td className="num">{pct(i.score_pct, 1, false)}</td>
            <td className={clsx("num", i.exp_rel_move >= 0 ? "text-up" : "text-down")}>{pct(i.exp_rel_move, 1)}</td>
            <td className="num">{usd(i.ref_price)}</td>
            <td>{i.outcome ? <Pill color={i.outcome.correct ? "up" : "down"}>{pct(i.outcome.rel_move, 1)}</Pill> : <span className="text-ink-400">pending</span>}</td>
          </tr>))}</tbody>
      </table>
    </div>
  );
}

export function WeekAheadCard({ week, cagr }: { week: Week; cagr?: number | null }) {
  return (
    <section className="card mt-8 p-5">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 className="text-[16px] font-semibold text-ink-100">Week ahead: hold 5 sessions</h2>
        <span className="t-small">buy at the open {day(week.buy_on)} · sell at the close {day(week.sell_on)}</span>
      </div>
      <p className="mt-1 max-w-[86ch] text-[13.5px] text-ink-400">
        Ranked by the swing score (holds of one week to one month, trained on prices since 2005), among {week.scored.toLocaleString()} tradable stocks.
        The estimate is relative to the market, not a price target.
        {cagr != null && ` Backtest of the swing book built on this score: ${pct(cagr, 0)} a year after costs.`}
      </p>
      <div className="mt-4 grid grid-cols-1 gap-x-10 gap-y-6 xl:grid-cols-2">
        <Rows title="Buy for the week" tone="up" items={week.longs} />
        <Rows title="Short for the week" tone="down" items={week.shorts} />
      </div>
    </section>
  );
}
