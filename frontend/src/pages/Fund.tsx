import clsx from "clsx";
import { Link } from "react-router-dom";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { dayLabel, money, signed, whole } from "../components/Ticket";
import { chartTooltip, ErrorBox, Loading } from "../components/ui";
import { STATIC, useLive } from "../lib/api";
import type { DeskMeeting, PaperAccount, PaperNote } from "../lib/types";

/** The forward test: pretend money that follows the tickets from the day it started, marked against live
 *  prices, with every decision of the desk written down. Nothing on this page is a backtest. */

const ROLE_NAME: Record<string, string> = { quant: "Quant", analyst: "Analyst", trader: "Trader", risk: "Risk manager", pm: "Portfolio manager" };
const ROLE_ORDER = ["pm", "risk", "trader", "analyst", "quant"];
const when = (iso: string) => new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const dollars = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}$${Math.abs(Math.round(v)).toLocaleString()}`;

function Tile({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: number }) {
  return (
    <div className="card p-4">
      <div className="t-label">{label}</div>
      <div className={clsx("num mt-1.5 text-[22px] font-semibold leading-none", tone == null ? "text-ink-100" : tone > 0 ? "text-up" : tone < 0 ? "text-down" : "text-ink-100")}>{value}</div>
      {sub && <div className="t-small mt-1.5">{sub}</div>}
    </div>
  );
}

function Note({ n }: { n: PaperNote }) {
  return (
    <li className="flex gap-2.5 text-[13px] leading-snug text-ink-200">
      <span className={clsx("mt-[6px] h-1.5 w-1.5 shrink-0 rounded-full", n.level === "warn" ? "bg-amber" : n.level === "good" ? "bg-up" : "bg-ink-600")} />
      <span>{n.text}</span>
    </li>
  );
}

const ACT: Record<string, string> = { close: "Sold early", tighten_stop: "Raised the stop on", skip_ticket: "Passed on" };
const KIND: Record<string, string> = { close: "Sold early", stop: "Raised stop was hit", skip: "Passed on" };

/** The AI team's last meeting: what the portfolio manager decided, then each specialist's view. */
function Meeting({ m }: { m: DeskMeeting }) {
  const roles = ["risk", "trader", "analyst", "quant"].filter((r) => m.reports[r]);
  const failed = Object.entries(m.errors);
  return (
    <section className="card mt-5 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="t-head">The AI desk's last meeting</h2>
        <span className="t-small">{when(m.time)}{m.model && ` · ${m.model}`}{m.cost_usd != null && ` · cost $${m.cost_usd.toFixed(2)}`}</span>
      </div>
      {m.summary ? (
        <div className="mt-3 rounded-[6px] bg-ink-850 p-4">
          <div className="text-[13px] font-semibold text-ink-100">Portfolio manager's decision</div>
          <p className="mt-1 text-[14px] leading-snug text-ink-100">{m.summary}</p>
          {m.week && <p className="mt-1.5 text-[13px] leading-snug text-ink-200">{m.week}</p>}
          {m.actions.length > 0 ? (
            <ul className="mt-3 space-y-1.5">
              {m.actions.map((x, i) => (
                <li key={i} className="flex gap-2.5 text-[13px] leading-snug text-ink-100"><span className="mt-[6px] h-1.5 w-1.5 shrink-0 rounded-full bg-amber" />
                  <span><span className="font-semibold">{ACT[x.action] ?? x.action} {x.contract ?? x.ticker}{x.action === "tighten_stop" && x.new_stop ? ` to ${money(x.new_stop)}` : ""}.</span> {x.reason}</span></li>))}
            </ul>) : <p className="mt-2 text-[13px] text-ink-400">No action taken. Every position stays on its ticket's own exits.</p>}
          {m.rejected.length > 0 && (
            <ul className="mt-3 space-y-1 border-t border-ink-700 pt-3">
              {m.rejected.map((x, i) => <li key={i} className="text-[12.5px] leading-snug text-ink-400">Turned down ({ROLE_NAME[x.proposed_by] ?? x.proposed_by}, {x.ticker}): {x.why_not}</li>)}
            </ul>)}
          {m.refused.length > 0 && <p className="mt-2 text-[12.5px] text-ink-400">{m.refused.length} requested action{m.refused.length > 1 ? "s were" : " was"} outside what the desk is allowed to do and {m.refused.length > 1 ? "were" : "was"} not carried out.</p>}
        </div>) : <p className="mt-3 text-[13px] text-ink-400">The meeting did not reach a decision, so nothing was changed.</p>}
      <div className="mt-4 grid gap-x-8 gap-y-4 md:grid-cols-2">
        {roles.map((r) => (
          <div key={r}>
            <div className="text-[13px] font-semibold text-ink-100">{ROLE_NAME[r]}</div>
            <p className="mt-1 text-[13px] leading-snug text-ink-200">{m.reports[r].view}</p>
            <ul className="mt-1.5 space-y-1.5">{m.reports[r].points.map((n, i) => <Note key={i} n={n} />)}</ul>
          </div>))}
      </div>
      {failed.length > 0 && <p className="t-small mt-3">Did not report: {failed.map(([r, e]) => `${ROLE_NAME[r] ?? r} (${e})`).join(", ")}.</p>}
      <p className="t-small mt-3">Written by AI models reading only the facts on this site. They can sell early, raise a stop or pass on a ticket. They cannot buy anything else, add to a position or lower a stop.</p>
    </section>
  );
}

export default function Fund() {
  const { data: a, error } = useLive<PaperAccount>("paper", 60000);
  if (error) return <ErrorBox error={error} />;
  if (!a) return <Loading />;
  if (!a.started) {
    return (
      <div>
        <h1 className="t-display">Live test</h1>
        <p className="t-body mt-2 max-w-[80ch]">The account has not started yet. At the next scan it takes {whole(a.start_cash)} of pretend money and buys the trade desk's tickets at the prices quoted at that moment. From then on every position is marked against live prices and sold by its ticket's own rules.</p>
      </div>
    );
  }
  const week = a.weeks[0];
  const curve = a.curve.map((r) => ({ d: r.date, v: r.equity }));
  const strategies = Object.entries(a.by_strategy);
  return (
    <div>
      <div className="mb-5">
        <h1 className="t-display">Live test</h1>
        <p className="t-body mt-1.5 max-w-[92ch] text-ink-400">
          {whole(a.start_cash)} of pretend money that has followed the trade desk since {dayLabel(a.started_at.slice(0, 10))}. This is not a backtest: every buy and sell below happened at a price quoted at that time, and the result is whatever the market does next.
          {a.marked_at && ` Prices last checked ${when(a.marked_at)}.`}{STATIC && " This saved copy does not update."}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Tile label="Account value" value={whole(a.equity)} sub={`started at ${whole(a.start_cash)}`} />
        <Tile label="Result so far" value={dollars(a.pnl)} tone={a.pnl} sub={`${signed(a.ret, 2)}${a.spy_ret != null ? ` · S&P 500 fund ${signed(a.spy_ret, 2)}` : ""}`} />
        <Tile label="This week" value={week ? dollars(week.pnl) : "–"} tone={week?.pnl} sub={week ? `${signed(week.ret, 2)}${week.spy_ret != null ? ` · S&P 500 fund ${signed(week.spy_ret, 2)}` : ""}` : undefined} />
        <Tile label="Open positions" value={String(a.positions.length)} sub={`${dollars(a.open_pnl)} not yet sold`} />
        <Tile label="Finished trades" value={String(a.closed_n)} sub={a.closed_n ? `${a.wins} made money · ${dollars(a.realised)} banked` : "none yet"} />
      </div>

      {a.desk ? <Meeting m={a.desk} /> : (
        <section className="card mt-5 p-5">
          <h2 className="t-head">The AI desk</h2>
          <p className="t-body mt-1 max-w-[92ch] text-ink-400">{a.desk_on
            ? "Five AI agents (quant, analyst, trader, risk manager, portfolio manager) meet at each scan and about once an hour while the market is open. Their first meeting has not happened yet."
            : "Five AI agents (quant, analyst, trader, risk manager, portfolio manager) are built to review this account, but this server has no AI key, so the account is running on its fixed rules alone."}</p>
        </section>)}

      {a.desk_score && a.desk_score.decisions > 0 && (
        <section className="card mt-5 overflow-hidden">
          <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-ink-700 px-5 py-3">
            <h2 className="t-head">The AI desk against the plain rules</h2>
            <span className="text-[13px] text-ink-200">{a.desk_score.decisions} decision{a.desk_score.decisions > 1 ? "s" : ""}, {a.desk_score.helped} ahead of the rule ·
              {" "}<span className={clsx("num font-semibold", a.desk_score.effect > 0 ? "text-up" : a.desk_score.effect < 0 ? "text-down" : "")}>{dollars(a.desk_score.effect)}</span> so far · AI cost ${a.desk_score.spent_usd.toFixed(2)}</span>
          </header>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[820px] border-collapse text-left">
              <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Decision</th><th className="text-right">Desk's price</th><th className="text-right">Rule's price</th><th>Rule's exit</th><th className="text-right">Difference</th></tr></thead>
              <tbody>
                {a.desk_score.rows.map((r, i) => (
                  <tr key={i} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2 [&>td]:align-top">
                    <td className="text-[13px] text-ink-100">{KIND[r.kind]}: {r.contract}<div className="t-small max-w-[520px]">{dayLabel(r.when.slice(0, 10), false)} · {r.reason}</div></td>
                    <td className="num text-right text-[13px]">{money(r.desk_price)}</td>
                    <td className="num text-right text-[13px]">{money(r.rule_price)}</td>
                    <td className="text-[13px]">{r.settled ? r.rule_exit : "still open"}</td>
                    <td className={clsx("num text-right text-[13px] font-semibold", r.effect > 0 ? "text-up" : r.effect < 0 ? "text-down" : "")}>{dollars(r.effect)}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>
          <footer className="border-t border-ink-700 px-5 py-3 text-[12.5px] leading-snug text-ink-400">Each position the AI desk sold or skipped is still followed on paper to the exit its rule would have taken. A positive difference means the desk's decision left the account better off than the rule.</footer>
        </section>)}

      <div className="mt-5 grid grid-cols-1 gap-5 xl:grid-cols-[1.2fr_1fr]">
        <section className="card p-5">
          <h2 className="t-head">Rule checks</h2>
          <p className="t-small mt-0.5">Fixed checks that run every time prices are refreshed, with no AI involved. These are the same rules that were tested.</p>
          <div className="mt-4 space-y-4">
            {ROLE_ORDER.filter((r) => a.notes.some((n) => n.role === r)).map((r) => (
              <div key={r}>
                <div className="text-[13px] font-semibold text-ink-100" title={a.roles[r]}>{ROLE_NAME[r]}'s checks</div>
                <ul className="mt-1.5 space-y-1.5">{a.notes.filter((n) => n.role === r).map((n, i) => <Note key={i} n={n} />)}</ul>
              </div>))}
          </div>
        </section>
        <section className="card p-5">
          <h2 className="t-head">Account value</h2>
          <p className="t-small mt-0.5">One point per day since the start.</p>
          {curve.length > 1 ? (
            <div className="mt-3 h-[210px]">
              <ResponsiveContainer>
                <AreaChart data={curve} margin={{ left: -4, right: 8, top: 6 }}>
                  <XAxis dataKey="d" tickLine={false} axisLine={false} minTickGap={50} tickFormatter={(v) => dayLabel(v, false)} />
                  <YAxis domain={["auto", "auto"]} tickLine={false} axisLine={false} width={62} tickFormatter={(v) => `$${Math.round(v / 1000)}k`} />
                  <Tooltip {...chartTooltip} formatter={(v: number) => [whole(v), "value"]} labelFormatter={(v) => dayLabel(String(v))} />
                  <Area dataKey="v" stroke="var(--color-ink-100)" fill="var(--color-ink-850)" strokeWidth={1.75} isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>) : <div className="mt-3 grid h-[120px] place-items-center rounded-[6px] bg-ink-850 text-[13px] text-ink-400">The chart starts once there are two days on record.</div>}
          <table className="mt-4 w-full border-collapse text-left">
            <thead><tr className="border-b border-ink-700 [&>th]:py-2"><th>How the money is split</th><th className="text-right">Plan</th><th className="text-right">In trades</th><th className="text-right">Open result</th><th className="text-right">Banked</th></tr></thead>
            <tbody>
              {strategies.map(([k, s]) => (
                <tr key={k} className="border-b border-ink-700 last:border-0 [&>td]:py-2">
                  <td className="text-[13px] text-ink-100">{k === "leaps" ? "LEAPS" : k[0].toUpperCase() + k.slice(1)} <span className="text-ink-400">· {s.open} open</span></td>
                  <td className="num text-right text-[13px]">{Math.round(s.share * 100)}%</td>
                  <td className="num text-right text-[13px]">{whole(s.invested)}</td>
                  <td className={clsx("num text-right text-[13px]", s.open_pnl > 0 ? "text-up" : s.open_pnl < 0 ? "text-down" : "")}>{dollars(s.open_pnl)}</td>
                  <td className={clsx("num text-right text-[13px]", s.realised > 0 ? "text-up" : s.realised < 0 ? "text-down" : "")}>{dollars(s.realised)}</td>
                </tr>))}
              <tr className="[&>td]:py-2"><td className="text-[13px] text-ink-100">Cash</td><td /><td className="num text-right text-[13px]">{whole(a.cash)}</td><td /><td /></tr>
            </tbody>
          </table>
        </section>
      </div>

      <section className="card mt-5 overflow-hidden">
        <header className="border-b border-ink-700 px-5 py-3"><h2 className="t-head">Open positions</h2></header>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[940px] border-collapse text-left">
            <thead>
              <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
                <th>Position</th><th className="text-right">Bought at</th><th className="text-right">Now</th><th className="text-right">Sell at</th><th className="text-right">Stop</th><th>Exit by</th><th className="text-right">Result</th>
              </tr>
            </thead>
            <tbody>
              {a.positions.map((p) => {
                const span = p.target - p.stop, at = span > 0 ? Math.max(0, Math.min(1, ((p.last_price ?? p.entry_price) - p.stop) / span)) : 0.5;
                const entry = span > 0 ? (p.entry_price - p.stop) / span : 0.5;
                return (
                  <tr key={p.id} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2.5 [&>td]:align-top">
                    <td>
                      <Link to={`/t/${p.ticker}?plan=${p.strategy}`} className="text-[13.5px] font-semibold text-ink-100 hover:text-accent">{p.qty} × {p.contract}</Link>
                      <div className="t-small">{p.label} · bought {dayLabel(p.entry_date, false)} · {whole(p.cost)}</div>
                    </td>
                    <td className="text-right"><span className="num text-[13.5px] text-ink-100">{money(p.entry_price)}</span><div className="t-small">{p.entry_source}</div></td>
                    <td className="text-right">
                      <span className="num text-[13.5px] font-semibold text-ink-100">{money(p.last_price)}</span><div className="t-small">{p.last_source}</div>
                      <div className="relative ml-auto mt-1.5 h-1 w-[110px] rounded-full bg-ink-850" title="Where the price sits between the stop (left) and the sell price (right)">
                        <span className="absolute top-[-2px] h-2 w-px bg-ink-400" style={{ left: `${entry * 100}%` }} />
                        <span className={clsx("absolute top-[-2px] h-2 w-2 -translate-x-1/2 rounded-full", p.ret >= 0 ? "bg-up" : "bg-down")} style={{ left: `${at * 100}%` }} />
                      </div>
                    </td>
                    <td className="num text-right text-[13.5px] text-up">{money(p.target)}</td>
                    <td className="num text-right text-[13.5px] text-down">{money(p.stop)}</td>
                    <td className="whitespace-nowrap text-[13px] text-ink-100">{dayLabel(p.exit_by)}</td>
                    <td className="text-right"><span className={clsx("num text-[13.5px] font-semibold", p.pnl > 0 ? "text-up" : p.pnl < 0 ? "text-down" : "text-ink-100")}>{dollars(p.pnl)}</span><div className="t-small">{signed(p.ret, 1)}</div></td>
                  </tr>);
              })}
            </tbody>
          </table>
          {!a.positions.length && <div className="px-5 py-10 text-center text-[14px] text-ink-400">Nothing is held right now.</div>}
        </div>
      </section>

      <div className="mt-5 grid grid-cols-1 gap-5 xl:grid-cols-2">
        <section className="card overflow-hidden">
          <header className="border-b border-ink-700 px-5 py-3"><h2 className="t-head">Week by week</h2></header>
          <table className="w-full border-collapse text-left">
            <thead><tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2"><th>Week of</th><th className="text-right">Result</th><th className="text-right">S&P 500 fund</th><th className="text-right">Trades finished</th><th className="text-right">Ended at</th></tr></thead>
            <tbody>
              {a.weeks.map((w) => (
                <tr key={w.week_of} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2">
                  <td className="num text-[13px] text-ink-100">{dayLabel(w.week_of)}</td>
                  <td className={clsx("num text-right text-[13px] font-semibold", w.pnl > 0 ? "text-up" : w.pnl < 0 ? "text-down" : "")}>{dollars(w.pnl)} <span className="font-normal text-ink-400">{signed(w.ret, 2)}</span></td>
                  <td className="num text-right text-[13px]">{signed(w.spy_ret, 2)}</td>
                  <td className="num text-right text-[13px]">{w.closed ? `${w.closed} (${w.wins} up)` : "0"}</td>
                  <td className="num text-right text-[13px]">{whole(w.end)}</td>
                </tr>))}
            </tbody>
          </table>
          {a.closed.length > 0 && (<>
            <header className="border-y border-ink-700 px-5 py-3"><h2 className="t-head">Finished trades</h2></header>
            <table className="w-full border-collapse text-left">
              <tbody>
                {a.closed.map((c) => (
                  <tr key={c.id} className="border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-2">
                    <td className="text-[13px] text-ink-100">{c.qty} × {c.contract}<div className="t-small">{c.reason} · {dayLabel(c.entry_date, false)} to {dayLabel(c.exit_time.slice(0, 10), false)}</div></td>
                    <td className="num text-right text-[13px]">{money(c.entry_price)} → {money(c.exit_price)}</td>
                    <td className={clsx("num text-right text-[13px] font-semibold", c.pnl > 0 ? "text-up" : "text-down")}>{dollars(c.pnl)}</td>
                  </tr>))}
              </tbody>
            </table></>)}
        </section>
        <section className="card overflow-hidden">
          <header className="border-b border-ink-700 px-5 py-3"><h2 className="t-head">The desk's log</h2><p className="t-small mt-0.5">Every buy, sell and skipped ticket, newest first.</p></header>
          <ul className="max-h-[520px] divide-y divide-ink-700 overflow-auto">
            {a.events.map((e, i) => (
              <li key={i} className="px-5 py-2.5">
                <div className="flex items-center gap-2 text-[12px] text-ink-400">
                  <span className={clsx("rounded-[4px] px-1.5 py-px font-medium", e.kind === "buy" ? "bg-up/10 text-up" : e.kind === "sell" ? "bg-ink-850 text-ink-100" : "bg-amber/10 text-amber")}>{e.kind === "skip" ? "skipped" : e.kind === "buy" ? "bought" : e.kind === "adjust" ? "adjusted" : "sold"}</span>
                  <span>{ROLE_NAME[e.role] ?? e.role}{e.ai && " (AI)"}</span><span className="num ml-auto">{when(e.time)}</span>
                </div>
                <div className="mt-1 text-[13px] leading-snug text-ink-200">{e.text}</div>
              </li>))}
          </ul>
        </section>
      </div>
      <p className="t-small mt-4 max-w-[100ch]">Buys pay the asking price and sells get the bid when both are quoted. When they are not (market closed, thin contract) the last trade or an estimate is used and labelled. Each option contract is charged ${"0.65"} each way. No real money is involved.</p>
    </div>
  );
}
