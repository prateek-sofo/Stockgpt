import clsx from "clsx";
import { Check, Copy } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { STATIC, useApi, useLive } from "../lib/api";
import type { LiveOption, PlanRow, StockPlan, StrategyKey, TradeTicket as Ticket } from "../lib/types";
import { ActionPill, ConfPill, dayLabel, exitLabel, Field, money, Share, signed, ticketText, whole } from "./Ticket";
import { chartTooltip } from "./ui";

/** One stock, every time frame: a row per way of trading it, and the full order for the row selected. */

type Point = { d: string; c: number };

function Levels({ series, t }: { series: Point[]; t: Ticket }) {
  const lines = [
    { y: t.stock_target, label: `Target ${money(t.stock_target)}`, color: "var(--color-up)" },
    { y: t.stock_price, label: `Buy near ${money(t.stock_price)}`, color: "var(--color-ink-100)" },
    { y: t.stock_stop, label: `Stop ${money(t.stock_stop)}`, color: "var(--color-down)" },
  ].filter((l): l is { y: number; label: string; color: string } => l.y != null);
  const ys = [...series.map((p) => p.c), ...lines.map((l) => l.y)];
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo) * 0.08 || 1;
  return (
    <div className="h-[250px]">
      <ResponsiveContainer>
        <LineChart data={series} margin={{ left: -6, right: 112, top: 8, bottom: 0 }}>
          <XAxis dataKey="d" tickLine={false} axisLine={false} minTickGap={70} tickFormatter={(v) => dayLabel(v, false)} />
          <YAxis domain={[lo - pad, hi + pad]} tickLine={false} axisLine={false} width={54} tickFormatter={(v) => `$${Math.round(v)}`} />
          <Tooltip {...chartTooltip} formatter={(v: number) => [money(v), "close"]} labelFormatter={(v) => dayLabel(String(v))} />
          {lines.map((l) => (
            <ReferenceLine key={l.label} y={l.y} stroke={l.color} strokeDasharray={l.color.includes("ink") ? undefined : "5 4"} strokeWidth={1.25}
              label={{ value: l.label, position: "right", fill: l.color, fontSize: 12, fontWeight: 600 }} />))}
          <Line dataKey="c" stroke="var(--color-ink-300)" dot={false} strokeWidth={1.75} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

function LivePrice({ t, onPrice }: { t: Ticket; onPrice: (p: number | null) => void }) {
  const q = t.instrument === "shares" || STATIC ? null
    : `live/option?symbol=${encodeURIComponent(t.ticker)}&action=${t.instrument === "put" ? "SHORT" : "BUY"}&expiry=${t.expiry}&strike=${t.strike}`;
  const { data } = useLive<LiveOption>(q, 60000);
  const px = data ? (data.bid && data.ask ? (data.bid + data.ask) / 2 : data.last) : null;
  useEffect(() => { onPrice(px ?? null); }, [px]);
  if (!q) return null;
  if (!data) return <p className="t-small mt-3">Prices on this ticket are an estimate from last night's close. Checking the live quote…</p>;
  return (
    <p className="t-small mt-3">
      Listed contract: <span className="num text-ink-100">{data.contract}</span>, strike {money(data.strike)}, expires {dayLabel(data.expiry)}.{" "}
      {data.bid && data.ask ? <>Bid <span className="num text-ink-100">{money(data.bid)}</span>, ask <span className="num text-ink-100">{money(data.ask)}</span>.</>
        : data.last ? <>Last trade <span className="num text-ink-100">{money(data.last)}</span> (market closed, no bid or ask).</> : "No quote right now."}{" "}
      {px ? "The prices above use this quote." : "The prices above are an estimate."}
    </p>
  );
}

function TicketCard({ row, series }: { row: PlanRow; series: Point[] }) {
  const base = row.ticket!;
  const [live, setLive] = useState<number | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => { setLive(null); setCopied(false); }, [base.contract]);
  // with a live quote the three prices move together: the rule is a share of what is paid
  const t: Ticket = live ? { ...base, buy_at: live, sell_at: live * (1 + base.target_pct), stop_at: live * (1 - base.stop_pct),
    risk: live * 100 * base.stop_pct, reward: live * 100 * base.target_pct, max_loss: live * 100, source: "live quote" } : base;
  const r = row.record;
  const copy = () => navigator.clipboard?.writeText(ticketText(t)).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1800); }).catch(() => {});
  return (
    <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[1.35fr_1fr]">
      <section className="card p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="t-head">Where the levels sit on the stock's price</h3>
          <span className="t-small">past 6 months of closes</span>
        </div>
        {series.length > 1 ? <div className="mt-3"><Levels series={series} t={t} /></div>
          : <div className="grid h-[200px] place-items-center text-[14px] text-ink-400">No recent prices on record.</div>}
        {t.instrument !== "shares" && (
          <p className="t-small mt-2">The target and stop lines are the stock prices at which this option would be worth its sell and stop prices about halfway through the hold. Later on, the option needs a higher stock price to be worth the same.</p>)}
      </section>

      <section className="card flex flex-col p-5">
        <div className="flex flex-wrap items-center gap-2">
          <ActionPill action={t.action} quiet={row.status !== "trade"} />
          <span className="text-[15px] font-semibold text-ink-100">{t.contract}</span>
        </div>
        <div className="mt-1 text-[12.5px] text-ink-400">{row.label}, {row.hold}{row.status !== "trade" && " · not one of today's ideas"}</div>
        <div className="mt-5 grid grid-cols-2 gap-x-6 gap-y-5">
          <Field label="Buy at (or lower)" value={money(t.buy_at)} sub={t.per > 1 ? `${whole(t.buy_at * t.per)} for one contract` : "per share"} />
          <Field label="Exit by" value={<span className="font-sans text-[16px]">{exitLabel(t)}</span>} sub={t.exit_by === t.buy_on ? "do not hold overnight" : "sell at the market if still open"} />
          <Field label="Sell at" tone="up" value={money(t.sell_at)} sub={`${signed(t.sell_at / t.buy_at - 1)} from the buy price`} />
          <Field label="Stop loss" tone="down" value={money(t.stop_at)} sub={`${signed(t.stop_at / t.buy_at - 1)} from the buy price`} />
        </div>
        <dl className="mt-5 grid grid-cols-3 gap-3 border-t border-ink-700 pt-4">
          <div><dt className="t-label">You risk</dt><dd className="num mt-1 text-[15px] font-semibold text-down">{whole(t.risk)}</dd></div>
          <div><dt className="t-label">To make</dt><dd className="num mt-1 text-[15px] font-semibold text-up">{whole(t.reward)}</dd></div>
          <div><dt className="t-label">Reward to risk</dt><dd className="num mt-1 text-[15px] font-semibold text-ink-100">{t.reward_to_risk.toFixed(1)} to 1</dd></div>
        </dl>
        <p className="t-small mt-2">{t.per > 1 ? `Per contract. If the stop is jumped overnight, the most one contract can lose is the ${whole(t.max_loss)} paid.` : "Per share. A stop can fill below its price if the stock opens lower."}</p>
        {t.instrument !== "shares" && <LivePrice t={base} onPrice={setLive} />}
        <button onClick={copy} className="btn btn-primary mt-4 self-start">
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}{copied ? "Copied" : "Copy this plan"}
        </button>
        {r && (
          <div className="mt-5 border-t border-ink-700 pt-4">
            <div className="t-head">How often this has worked</div>
            <div className="t-small mt-0.5">{r.n.toLocaleString()} past trades of this ticket{row.status === "trade" ? " on the rule's picks" : " on stocks that move like this one"}</div>
            <div className="mt-3 space-y-2">
              <Share label="Ended with a gain" v={r.win} color="var(--color-up)" />
              <Share label="Reached the sell price" v={r.target_hit} color="var(--color-up)" />
              <Share label="Hit the stop loss" v={r.stop_hit} color="var(--color-down)" />
            </div>
            <div className="t-small mt-3">Average result {signed(r.avg, 1)} a trade. 1 trade in 10 lost {r.p10 <= -0.99 ? "everything paid" : `${signed(r.p10, 0).replace("−", "")} or more`}.{t.instrument !== "shares" && " Option results are estimates."}</div>
          </div>)}
      </section>
    </div>
  );
}

export default function TradePlans({ sym, series }: { sym: string; series: Point[] }) {
  const { data, error } = useApi<StockPlan>(`plan/${sym}`);
  const [params] = useSearchParams();
  const [key, setKey] = useState<StrategyKey | null>(null);
  useEffect(() => setKey(null), [sym]);
  if (error) return null;
  if (!data) return <div className="mb-8 h-48 rounded-lg shimmer" />;
  const asked = params.get("plan");
  const withTicket = data.plans.filter((p) => p.ticket);
  const sel = data.plans.find((p) => p.strategy === (key ?? asked) && p.ticket) ?? withTicket.find((p) => p.status === "trade") ?? withTicket[0];
  return (
    <div className="mb-10">
      <section className="card overflow-hidden">
        <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-ink-700 px-5 py-3">
          <h2 className="t-title">Trade plans</h2>
          <span className="t-small">One row for each time frame, for {dayLabel(data.as_of)}</span>
        </header>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] border-collapse text-left">
            <thead>
              <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
                <th>Time frame</th><th>Trade</th><th className="text-right">Buy at</th><th className="text-right">Sell at</th><th className="text-right">Stop loss</th><th>Exit by</th><th>Confidence</th>
              </tr>
            </thead>
            <tbody>
              {data.plans.map((p) => {
                const t = p.ticket, on = sel?.strategy === p.strategy;
                return (
                  <tr key={p.strategy} onClick={t ? () => setKey(p.strategy) : undefined} aria-selected={on}
                    className={clsx("border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-3 [&>td]:align-top", t && "cursor-pointer hover:bg-ink-800", on && "bg-ink-800")}>
                    <td className={clsx("border-l-2", on ? "border-l-ink-100" : "border-l-transparent")}>
                      <div className="text-[14px] font-semibold text-ink-100">{p.label}</div><div className="t-small whitespace-nowrap">{p.hold}</div>
                    </td>
                    <td>
                      <ActionPill action={p.action} quiet={p.status !== "trade"} />
                      {t && <div className="t-small mt-1.5 whitespace-nowrap">{t.instrument === "shares" ? "the shares" : t.contract.replace(`${t.ticker} `, "")}</div>}
                    </td>
                    {t ? (<>
                      <td className="num text-right text-[14px] font-semibold text-ink-100">{money(t.buy_at)}</td>
                      <td className="text-right"><span className="num text-[14px] font-semibold text-up">{money(t.sell_at)}</span><div className="t-small">{signed(t.sell_at / t.buy_at - 1)}</div></td>
                      <td className="text-right"><span className="num text-[14px] font-semibold text-down">{money(t.stop_at)}</span><div className="t-small">{signed(t.stop_at / t.buy_at - 1)}</div></td>
                      <td className="whitespace-nowrap text-[13.5px] text-ink-100">{exitLabel(t)}</td>
                      <td>{p.status === "trade" ? <ConfPill c={p.confidence} record={p.record} />
                        : <span className="t-small block max-w-[260px]">{p.status === "watch" && p.confidence === "failed" ? "Shown for reference only. " : ""}{p.reason}</span>}</td>
                    </>) : <td colSpan={5} className="text-[13px] leading-snug text-ink-400">{p.reason}</td>}
                  </tr>);
              })}
            </tbody>
          </table>
        </div>
      </section>
      {data.signals && data.signals.length > 0 && (
        <section className="card mt-5 p-5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="t-head">Strong signals on file</h2>
            <span className="t-small">Insiders, big holders, analysts and news{data.signals_checked && `, checked ${dayLabel(data.signals_checked.slice(0, 10))}`}</span>
          </div>
          <ul className="mt-3 grid gap-x-8 gap-y-2 md:grid-cols-2">
            {data.signals.map((g, i) => (
              <li key={i} className="flex gap-2.5 text-[13.5px] leading-snug text-ink-100">
                <span className={clsx("mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full", g.tone === "good" ? "bg-up" : g.tone === "bad" ? "bg-down" : "bg-amber")} />
                <span>{g.strong && <span className="mr-1.5 rounded-[4px] bg-ink-100 px-1.5 py-px text-[11px] font-semibold text-ink-950">Strong</span>}{g.text}</span>
              </li>))}
          </ul>
          <p className="t-small mt-3">Reported as facts with their dates. They are not part of the ticket rule, because there is no history of them on file to test.</p>
        </section>)}
      {sel && <div className="mt-5"><TicketCard row={sel} series={series} /></div>}
      {!sel && <p className="t-small mt-3">No time frame has a ticket for this stock today. The reasons are in each row above.</p>}
    </div>
  );
}
