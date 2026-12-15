import clsx from "clsx";
import { AlertTriangle, ArrowLeft, Brain, Building2, CalendarClock, Check, ExternalLink, FileText, Newspaper, UserRound, Users, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import CandleChart from "../components/CandleChart";
import TradePlans from "../components/TradePlans";
import { Card, chartTooltip, ErrorBox, Loading, PageHeader, Pill, SentDot, Stat, Tabs, ToneDot, TonePill } from "../components/ui";
import { STATIC, useApi, useLive, safeUrl } from "../lib/api";
import { compact, num, pct, tone, TRAIT_LABEL, usd } from "../lib/format";
import type { ChainRow, HKey, HorizonView, Light, LiveQuote, OptionChain, Read, StockPage, TickerProfile } from "../lib/types";
import { TenDots } from "./Picks";

function Full({ data }: { data: TickerProfile }) {
  const [range, setRange] = useState<"60" | "120" | "260">("120");
  const [newsFilter, setNewsFilter] = useState<"all" | "material">("material");
  const px = data.prices.slice(-Number(range));
  const perf = data.performance;
  const traitRows = Object.entries(data.model);
  const news = data.news.filter((n) => newsFilter === "all" || n.m >= 0.4);
  return (
    <div>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4 xl:grid-cols-8">
        <Stat label="Realised vol" value={pct(data.stats.rv20, 0, false)} />
        <Stat label="IV30" value={pct(data.stats.iv30, 0, false)} sub={`IV rank ${pct(data.stats.iv_rank, 0, false)}`} />
        <Stat label="$ volume" value={compact(data.stats.adv, "$")} />
        <Stat label="Options / day" value={compact(data.stats.opt_vol)} sub={`spread ${pct(data.stats.spread, 1, false)}`} />
        <Stat label="Avg earnings move" value={pct(data.stats.hist_earn_move, 1, false)} />
        <Stat label="Model IC" value={num(perf.ic, 3)} valueClass={tone(perf.ic)} sub={`${perf.days ?? 0} OOS days`} />
        <Stat label="Hit rate (conf.)" value={pct(perf.hit_conf ?? null, 1, false)} sub={`${perf.n_conf ?? 0} confident calls`} />
        <Stat label="Signal return" value={`${num(perf.signal_ret_bps, 1)}`} sub="bps/day following model sign" valueClass={tone(perf.signal_ret_bps)} />
      </div>

      <Card className="mt-4" title="Price, overnight news, earnings" right={<Tabs value={range} onChange={setRange} items={[{ v: "60", label: "3M" }, { v: "120", label: "6M" }, { v: "260", label: "1Y" }]} />}>
        <CandleChart data={px} />
      </Card>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2" title={<span className="flex items-center gap-2"><Brain className="h-4 w-4 text-accent" />{data.ticker}'s own model</span>}
          right={<span className="text-[12.5px] text-ink-500">effective coefficient = market + this ticker's shrunk trait</span>}>
          <div className="grid gap-3 md:grid-cols-2">
            {traitRows.map(([k, m]) => {
              const L = TRAIT_LABEL[k];
              const mkt = m.market_beta;
              const max = Math.max(Math.abs(m.effective), Math.abs(mkt), 1e-6) * 1.3;
              const conf = Math.min(1, m.evidence / (m.evidence + (k === "news_on_wsent" ? 30 : k === "eps_surprise" ? 0.5 : 150)));
              return (
                <div key={k} className="rounded-xl border border-ink-800 bg-ink-950/40 p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[13px] font-semibold">{L?.name ?? k}</span>
                    <span className="num text-[12.5px] text-ink-500">{pct(conf, 0, false)} own data</span>
                  </div>
                  <div className="mt-1 text-[13px] text-ink-400">{data.ticker} {m.effective >= 0 ? L?.pos : L?.neg}{Math.abs(m.effective) > Math.abs(mkt) * 1.25 ? ", more than the market" : Math.abs(m.effective) < Math.abs(mkt) * 0.75 ? ", less than the market" : ", in line with the market"}.</div>
                  <div className="mt-3 space-y-2 text-[12.5px]">
                    {[{ l: "Market", v: mkt, c: "var(--color-ink-400)" }, { l: data.ticker, v: m.effective, c: m.effective >= 0 ? "var(--color-up)" : "var(--color-down)" }].map((b) => (
                      <div key={b.l} className="grid grid-cols-[56px_1fr_56px] items-center gap-2">
                        <span className="text-ink-400">{b.l}</span>
                        <div className="relative h-2 rounded-full bg-ink-800"><div className="absolute inset-y-0 w-px bg-ink-500" style={{ left: "50%" }} />
                          <div className="absolute inset-y-0 rounded-full" style={{ background: b.c, left: b.v >= 0 ? "50%" : `${50 - (Math.abs(b.v) / max) * 50}%`, width: `${(Math.abs(b.v) / max) * 50}%` }} /></div>
                        <span className="num text-right text-ink-200">{b.v >= 0 ? "+" : ""}{b.v.toFixed(3)}</span>
                      </div>))}
                  </div>
                </div>);
            })}
          </div>
          <div className="mt-4 h-[180px]">
            <div className="label mb-1">How its behaviour estimates evolved (point-in-time)</div>
            <ResponsiveContainer>
              <LineChart data={data.traits} margin={{ left: -10, right: 8 }}>
                <CartesianGrid vertical={false} />
                <XAxis dataKey="d" tickLine={false} axisLine={false} minTickGap={70} />
                <YAxis tickLine={false} axisLine={false} />
                <Tooltip {...chartTooltip} formatter={(v: number, n: string) => [v.toFixed(3), TRAIT_LABEL[n]?.name ?? n]} />
                <Legend formatter={(v) => <span className="text-[12.5px] text-ink-400">{TRAIT_LABEL[v]?.name ?? v}</span>} />
                <ReferenceLine y={0} stroke="var(--color-ink-500)" />
                <Line dataKey="news_on_wsent" stroke="var(--color-accent)" dot={false} strokeWidth={1.8} />
                <Line dataKey="gap_pre_z" stroke="var(--color-sky)" dot={false} strokeWidth={1.4} />
                <Line dataKey="ret_1d_z" stroke="var(--color-amber)" dot={false} strokeWidth={1.4} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </Card>

        <Card title={<span className="flex items-center gap-2"><CalendarClock className="h-4 w-4 text-amber" />Earnings: implied vs actual</span>}>
          {data.earnings.length === 0 ? <div className="py-8 text-center text-[13px] text-ink-500">No earnings history yet.</div> : (<>
            <div className="h-[210px]">
              <ResponsiveContainer>
                <BarChart data={data.earnings.slice(-12)} margin={{ left: -14 }}>
                  <CartesianGrid vertical={false} />
                  <XAxis dataKey="d" tickFormatter={(d) => d.slice(2, 7)} tickLine={false} axisLine={false} />
                  <YAxis tickFormatter={(v) => pct(v, 0, false)} tickLine={false} axisLine={false} />
                  <Tooltip {...chartTooltip} formatter={(v: number, n: string) => [pct(v, 1, false), n]} />
                  <Bar dataKey="implied" fill="var(--color-ink-500)" radius={[3, 3, 0, 0]} name="implied" />
                  <Bar dataKey="actual" radius={[3, 3, 0, 0]} name="actual">{data.earnings.slice(-12).map((e, i) => <Cell key={i} fill={e.signed >= 0 ? "var(--color-up)" : "var(--color-down)"} />)}</Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
            {(() => {
              const beat = data.earnings.filter((e) => e.actual > e.implied).length;
              const avgI = data.earnings.reduce((a, e) => a + e.implied, 0) / data.earnings.length;
              const avgA = data.earnings.reduce((a, e) => a + e.actual, 0) / data.earnings.length;
              return <div className="mt-3 grid grid-cols-3 gap-2 text-center text-[12.5px]">
                <div><div className="text-ink-500">Avg implied</div><div className="num text-[14px]">{pct(avgI, 1, false)}</div></div>
                <div><div className="text-ink-500">Avg actual</div><div className="num text-[14px]">{pct(avgA, 1, false)}</div></div>
                <div><div className="text-ink-500">Beat implied</div><div className={clsx("num text-[14px]", beat / data.earnings.length > 0.5 ? "text-up" : "text-ink-200")}>{beat}/{data.earnings.length}</div></div>
              </div>;
            })()}
          </>)}
        </Card>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Card className="xl:col-span-2" title={<span className="flex items-center gap-2"><Newspaper className="h-4 w-4 text-sky" />News feed, scored</span>}
          right={<Tabs value={newsFilter} onChange={setNewsFilter} items={[{ v: "material", label: "Material" }, { v: "all", label: "All" }]} />} pad={false}>
          <div className="max-h-[420px] overflow-auto px-5 pb-4">
            {news.map((n, i) => (
              <div key={i} className="flex items-start gap-3 border-t border-ink-800/70 py-2.5 first:border-0">
                <SentDot s={n.s} />
                <div className="min-w-0 flex-1">
                  <div className="text-[13px] leading-snug text-ink-100">{n.h}</div>
                  <div className="mt-0.5 flex flex-wrap gap-x-3 text-[12.5px] text-ink-500">
                    <span className="num">{n.t} ET</span><span>{n.src}</span><span>{n.e}</span>
                    <span>{n.on ? `overnight → ${n.d} open` : `intraday, priced by ${n.d}`}</span>
                  </div>
                </div>
                <span className={clsx("num shrink-0 text-[13px]", tone(n.s))}>{n.s > 0 ? "+" : ""}{n.s.toFixed(2)}</span>
              </div>))}
          </div>
        </Card>
        <Card title="Trading record on this ticker" pad={false}>
          <div className="px-5 pb-4">
            <div className="mb-3 grid grid-cols-3 gap-2 text-[12.5px]">
              {Object.entries(perf.trades ?? {}).map(([k, v]) => (
                <div key={k} className="rounded-lg border border-ink-800 p-2">
                  <div className="truncate text-ink-500">{k.replace("_", " ")}</div>
                  <div className="num text-[13px]">{v.n} · {pct(v.win, 0, false)}</div>
                  <div className={clsx("num", tone(v.pnl))}>{usd(v.pnl)}</div>
                </div>))}
            </div>
            <div className="max-h-[300px] overflow-auto">
              <table className="w-full text-[12.5px]">
                <tbody>{(perf.recent_trades ?? []).slice().reverse().map((t, i) => (
                  <tr key={i} className="border-t border-ink-800/70">
                    <td className="num py-1.5 text-ink-400">{t.date}</td>
                    <td><Pill color={["CALL", "LONG"].includes(t.side) ? "up" : t.side === "STRADDLE" ? "amber" : "down"}>{t.side}</Pill></td>
                    <td className={clsx("num text-right", tone(t.ret))}>{pct(t.ret, 1)}</td>
                  </tr>))}</tbody>
              </table>
              {!(perf.recent_trades ?? []).length && <div className="py-6 text-center text-[13px] text-ink-500">No trades taken on this name.</div>}
            </div>
          </div>
        </Card>
      </div>
    </div>
  );
}

function LiveCard({ sym }: { sym: string }) {
  const [expiry, setExpiry] = useState<string | null>(null);
  const { data: qs } = useLive<Record<string, LiveQuote>>(`live/quotes?symbols=${sym}`, 30000);
  const { data: ch, error } = useLive<OptionChain>(`live/options/${sym}${expiry ? `?expiry=${expiry}` : ""}`, 90000);
  const q = qs?.[sym];
  const rows = ch ? ch.calls.map((c) => ({ c, p: ch.puts.find((x) => x.strike === c.strike) })) : [];
  const cell = (r?: ChainRow) => (r ? <>
    <td className="num px-2 py-1.5 text-right">{r.bid == null ? "–" : r.bid.toFixed(2)}</td>
    <td className="num px-2 text-right">{r.ask == null ? "–" : r.ask.toFixed(2)}</td>
    <td className="num px-2 text-right text-ink-400">{r.iv == null ? "–" : pct(r.iv, 0, false)}</td>
    <td className="num px-2 text-right text-ink-400">{r.volume.toLocaleString()}</td></> : <td colSpan={4} />);
  return (
    <Card className="mb-4" title={<span className="flex items-center gap-2"><span className={clsx("h-2 w-2 rounded-full", q?.state === "open" ? "animate-pulse bg-up" : "bg-ink-400")} />
      Live price and options</span>}
      right={<span className="text-[12.5px] text-ink-400">Yahoo quotes, can lag up to 15 min · refreshes on its own</span>}>
      {q ? (
        <div className="flex flex-wrap items-baseline gap-x-8 gap-y-2">
          <span className="num text-[30px] font-semibold text-ink-100">{usd(q.price, 2)}</span>
          <span className="text-[14px] text-ink-300">today <b className={clsx("num", tone(q.chg_day))}>{pct(q.chg_day, 2)}</b></span>
          <span className="text-[14px] text-ink-300">since the open <b className={clsx("num", tone(q.chg_open))}>{pct(q.chg_open, 2)}</b></span>
          <span className="text-[14px] text-ink-400">range {usd(q.low, 2)} to {usd(q.high, 2)} · {compact(q.volume)} shares</span>
          <span className="text-[13px] text-ink-400">{q.state === "open" ? "market open" : q.state === "pre" ? "before the open" : "market closed"}{q.time && ` · ${new Date(q.time).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`}</span>
        </div>) : <div className="text-[14px] text-ink-400">Fetching the live price…</div>}
      {ch ? (<>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <span className="label">Options expiring</span>
          {ch.expiries.slice(0, 8).map((e) => (
            <button key={e} onClick={() => setExpiry(e)} className={clsx("rounded-lg border px-2.5 py-1 text-[12.5px]", e === ch.expiry ? "border-accent bg-accent/10 text-ink-100" : "border-ink-700 text-ink-400 hover:text-ink-100")}>{day(e)}</button>))}
        </div>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-[13px]">
            <thead><tr className="text-ink-500">
              <th colSpan={4} className="border-b border-ink-700 px-2 py-1.5 text-center font-medium text-up">Calls (profit if the stock rises)</th>
              <th className="border-b border-ink-700 px-3 font-medium">Strike</th>
              <th colSpan={4} className="border-b border-ink-700 px-2 text-center font-medium text-down">Puts (profit if the stock falls)</th></tr>
            <tr className="text-ink-500">{["Bid", "Ask", "Implied vol.", "Volume"].map((h) => <th key={h} className="px-2 py-1 text-right font-medium">{h}</th>)}<th />
              {["Bid", "Ask", "Implied vol.", "Volume"].map((h) => <th key={"p" + h} className="px-2 text-right font-medium">{h}</th>)}</tr></thead>
            <tbody>{rows.map(({ c, p }) => (
              <tr key={c.strike} className={clsx("border-t border-ink-800/70", ch.spot != null && Math.abs(c.strike - ch.spot) === Math.min(...rows.map((r) => Math.abs(r.c.strike - ch.spot!))) && "bg-accent/10")}>
                {cell(c)}<td className="num px-3 text-center font-semibold text-ink-100">{c.strike}</td>{cell(p)}</tr>))}</tbody>
          </table>
        </div>
        <p className="mt-2 text-[12.5px] text-ink-500">Prices are per share; one contract covers 100 shares. The highlighted row is the strike closest to the current price. Bid is what you can sell at, ask is what you pay.</p>
      </>) : <div className="mt-3 text-[13.5px] text-ink-400">{error ? "No listed options found for this ticker, or the quote service is busy." : "Fetching the option chain…"}</div>}
    </Card>
  );
}

const day = (s: string) => new Date(s.length > 10 ? s : s + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

function HorizonCard({ title, v }: { title: string; v?: HorizonView }) {
  if (!v) return (
    <div className="card p-5"><div className="t-label">{title}</div>
      <div className="mt-2 text-[16px] font-semibold text-ink-100">No view</div>
      <p className="t-small mt-1">Not enough price history on this stock for this period.</p></div>);
  const good = v.label === "Likely to rise" || v.label === "Leans up", bad = v.label === "Leans down" || v.label === "Below-average odds";
  const m = v.measured;
  return (
    <div className="card p-5">
      <div className="flex items-center justify-between gap-2">
        <div className="t-label">{title}</div>
        {v.pick && <span className="chip bg-up/10 text-up">High confidence</span>}
      </div>
      <div className={clsx("mt-2 font-[family-name:var(--font-display)] text-[19px] font-semibold tracking-tight", good ? "text-up" : bad ? "text-down" : "text-ink-100")}>{v.label}</div>
      <div className="mt-3"><TenDots share={m.gained} /></div>
      <p className="mt-1.5 text-[13.5px] leading-snug text-ink-100">
        {m.gained == null ? "No record yet for stocks like this." : <>In the past, <b className="font-semibold">{Math.round(m.gained * 100)} of 100</b> stocks {v.pick ? "picked by this rule" : "this steady"} were higher after {v.horizon}.</>}
      </p>
      <p className="t-small mt-1">
        For all stocks the figure is {Math.round(v.base_rate * 100)} of 100.
        {m.worst_gained != null && m.worst_year != null ? ` In the worst start year (${m.worst_year}) it was ${Math.round(m.worst_gained * 100)} of 100 for stocks like this.` : ""}
        {m.p10 != null && m.p90 != null ? ` One case in ten ended ${pct(m.p10, 0)} or worse, one in ten ${pct(m.p90, 0)} or better.` : ""}
        {m.n ? ` ${m.n.toLocaleString()} past cases.` : ""}
      </p>
    </div>
  );
}

function ReadBlock({ icon, title, read, children, asOf }: { icon: ReactNode; title: string; read: Read | null; children?: ReactNode; asOf?: string | null }) {
  return (
    <Card title={<span className="flex items-center gap-2">{icon}{title}</span>}
      right={asOf ? <span className="t-small">as of {new Date(asOf).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</span> : undefined}>
      {read ? (<>
        <ul className="space-y-1.5">{read.lines.map((l, i) => <li key={i} className={clsx("text-[14px] leading-snug", i === 0 ? "font-medium text-ink-100" : "text-ink-200")}>{l}</li>)}</ul>
        {children}
        <p className="t-small mt-3">{read.note}</p>
      </>) : <p className="t-body text-ink-400">Nothing on record for this stock.</p>}
    </Card>
  );
}

function Recommendation({ sym }: { sym: string }) {
  const { data: sp, error } = useApi<StockPage>(`stock/${sym}`);
  const [h, setH] = useState<HKey>("year");
  if (error) return null;
  if (!sp) return <div className="mb-6 h-40 rounded-lg shimmer" />;
  const v = sp.view;
  const cur = v?.[h] ?? v?.year ?? v?.quarter ?? v?.week;
  const curKey: HKey = v?.[h] ? h : v?.year ? "year" : v?.quarter ? "quarter" : "week";
  const a = sp.analysts.data, ins = sp.insiders.data, hold = sp.holders.data;
  const tot = a && a.buy != null ? (a.buy + (a.hold ?? 0) + (a.sell ?? 0)) || 1 : 1;
  return (
    <div className="mb-8">
      <div className={clsx("rounded-lg border p-5", sp.verdict.tone === "good" ? "border-up/30 bg-up/5" : sp.verdict.tone === "bad" ? "border-down/30 bg-down/5" : sp.verdict.tone === "watch" ? "border-amber/30 bg-amber/5" : "border-ink-700 bg-ink-850")}>
        <div className="t-label">Our read</div>
        <div className={clsx("mt-1 font-[family-name:var(--font-display)] text-[26px] font-semibold leading-tight tracking-tight",
          sp.verdict.tone === "good" ? "text-up" : sp.verdict.tone === "bad" ? "text-down" : sp.verdict.tone === "watch" ? "text-amber" : "text-ink-100")}>{sp.verdict.label}</div>
        <p className="mt-1.5 max-w-[80ch] text-[14.5px] leading-snug text-ink-100">{sp.verdict.line}</p>
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-3">
        <HorizonCard title="Short term: the next week" v={v?.week} />
        <HorizonCard title="Medium term: three months" v={v?.quarter} />
        <HorizonCard title="Long term: one year" v={v?.year} />
      </div>

      <div className="mt-8 grid gap-8 lg:grid-cols-2">
        <Card title="Why: the facts that mattered in the past"
          right={v?.week && v?.year ? <Tabs value={curKey} onChange={setH} items={[{ v: "week", label: "1 week" }, { v: "quarter", label: "3 months" }, { v: "year", label: "1 year" }]} /> : undefined}>
          {cur?.reasons.length ? (
            <ul className="space-y-2.5">
              {cur.reasons.map((r) => (
                <li key={r.key} className="flex gap-2.5 text-[14px] leading-snug text-ink-200">
                  {r.helps ? <Check className="mt-0.5 h-4 w-4 shrink-0 text-up" /> : <X className="mt-0.5 h-4 w-4 shrink-0 text-down" />}
                  <span>{r.text}</span>
                </li>))}
            </ul>) : <p className="t-body text-ink-400">No evidence on file for this stock.</p>}
          <p className="t-small mt-3">A tick means stocks in the same position ended higher more often than all stocks, in most years. A cross means less often. Facts that made no steady difference are left out.</p>
        </Card>
        <Card title={<span className="flex items-center gap-2"><AlertTriangle className="h-4 w-4 text-amber" />Risks</span>}>
          {sp.risks.length ? (
            <ul className="space-y-2.5">
              {sp.risks.filter((r) => !r.horizon || r.horizon === curKey).map((r, i) => (
                <li key={i} className="flex gap-2.5 text-[14px] leading-snug text-ink-200">
                  <span className={clsx("mt-[7px] h-2 w-2 shrink-0 rounded-full", r.level === "high" ? "bg-down" : r.level === "medium" ? "bg-amber" : "bg-ink-400")} />
                  <span>{r.text}</span>
                </li>))}
            </ul>) : <p className="t-body text-ink-400">No specific risk flags on file. Every stock can still fall.</p>}
          <p className="t-small mt-3">For a hold of {cur?.horizon ?? "1 week"}. Red is a large or near risk, amber is worth knowing, grey is ordinary.</p>
        </Card>
      </div>

      <div className="mt-8 grid gap-8 lg:grid-cols-2">
        <ReadBlock icon={<Users className="h-4 w-4 text-accent" />} title="What Wall Street analysts say" read={sp.analysts.read} asOf={sp.street_as_of}>
          {a && a.buy != null && (
            <div className="mt-3">
              <div className="flex h-2.5 overflow-hidden rounded-full bg-ink-700">
                <div className="bg-up" style={{ width: `${(a.buy / tot) * 100}%` }} /><div className="bg-ink-500" style={{ width: `${((a.hold ?? 0) / tot) * 100}%` }} /><div className="bg-down" style={{ width: `${((a.sell ?? 0) / tot) * 100}%` }} />
              </div>
              <div className="t-small mt-1 flex justify-between"><span className="text-up">Buy {a.buy}</span><span>Hold {a.hold}</span><span className="text-down">Sell {a.sell}</span></div>
            </div>)}
          {!!a?.changes.length && (
            <table className="mt-3 w-full text-[12.5px]">
              <tbody>{a.changes.slice(0, 6).map((c, i) => (
                <tr key={i} className="border-t border-ink-700">
                  <td className="num py-1.5 pr-2 text-ink-400">{c.date ? day(c.date) : ""}</td>
                  <td className="pr-2 text-ink-100">{c.firm}</td>
                  <td className={clsx("pr-2", c.action === "up" ? "text-up" : c.action === "down" ? "text-down" : "text-ink-400")}>
                    {c.action === "up" ? "Upgraded to " : c.action === "down" ? "Downgraded to " : c.action === "init" ? "Started at " : "Kept at "}{c.to}</td>
                  <td className="num text-right text-ink-200">{c.target ? `target ${usd(c.target, 0)}` : ""}{c.target && c.target_was && c.target !== c.target_was ? <span className="text-ink-400"> (was {usd(c.target_was, 0)})</span> : ""}</td>
                </tr>))}</tbody>
            </table>)}
        </ReadBlock>

        <ReadBlock icon={<UserRound className="h-4 w-4 text-accent" />} title="What insiders did (past 6 months)" read={sp.insiders.read} asOf={sp.street_as_of}>
          {!!ins?.trades.length && (
            <div className="mt-3 max-h-[230px] overflow-auto">
              <table className="w-full text-[12.5px]">
                <tbody>{ins.trades.filter((t) => t.kind === "buy" || t.kind === "sell").concat(ins.trades.filter((t) => t.kind !== "buy" && t.kind !== "sell")).slice(0, 14).map((t, i) => (
                  <tr key={i} className="border-t border-ink-700">
                    <td className="num py-1.5 pr-2 text-ink-400">{day(t.date)}</td>
                    <td className="pr-2"><span className="text-ink-100">{t.name}</span><span className="text-ink-400"> · {t.role}</span></td>
                    <td className={clsx("pr-2", t.kind === "buy" ? "text-up" : t.kind === "sell" ? "text-down" : "text-ink-400")}>
                      {{ buy: "Bought", sell: "Sold", award: "Share award (pay)", exercise: "Option exercise", gift: "Gift", other: "Other" }[t.kind]}</td>
                    <td className="num text-right text-ink-200">{t.value ? compact(t.value, "$") : t.shares ? `${compact(t.shares)} sh` : ""}</td>
                  </tr>))}</tbody>
              </table>
            </div>)}
        </ReadBlock>
      </div>

      <div className="mt-8 grid gap-8 lg:grid-cols-2">
        <ReadBlock icon={<Building2 className="h-4 w-4 text-accent" />} title="Big investors holding it" read={sp.holders.read} asOf={sp.street_as_of}>
          {!!hold?.top.length && (
            <table className="mt-3 w-full text-[12.5px]">
              <thead><tr className="text-left"><th className="py-1">Holder</th><th className="text-right">Owns</th><th className="text-right">Change last quarter</th></tr></thead>
              <tbody>{hold.top.slice(0, 7).map((x, i) => (
                <tr key={i} className="border-t border-ink-700">
                  <td className="py-1.5 pr-2 text-ink-100">{x.notable ?? x.name}</td>
                  <td className="num text-right">{pct(x.pct_held, 1, false)}</td>
                  <td className={clsx("num text-right", tone(x.change))}>{x.change == null ? "–" : pct(x.change, 1)}</td>
                </tr>))}</tbody>
            </table>)}
        </ReadBlock>
        <Card title="Key facts">
          {sp.facts.length ? (
            <div className="grid grid-cols-2 gap-x-6 gap-y-4">
              {sp.facts.map((f) => (
                <div key={f.label} title={f.text}>
                  <div className="t-label">{f.label}</div>
                  <div className={clsx("mt-1 text-[16px] font-semibold", f.tone === "good" ? "text-up" : f.tone === "bad" ? "text-down" : f.tone === "watch" ? "text-amber" : "text-ink-100")}>{f.value}</div>
                  <div className="t-small mt-0.5">{f.text}</div>
                </div>))}
            </div>) : <p className="t-body text-ink-400">No company figures on file.</p>}
          {sp.about && <p className="t-small mt-4 border-t border-ink-700 pt-3">{sp.about}</p>}
        </Card>
      </div>
      {sp.street_source && <p className="t-small mt-3">Analyst, insider and holder data: {sp.street_source}. Shown as reported; not used in the picks because there is no history of it on file to test.</p>}
    </div>
  );
}

export default function Ticker() {
  const { sym = "" } = useParams();
  const S = sym.toUpperCase();
  const { data: shard, error } = useApi<Record<string, Light> & { _dates: string[] }>(`light/${/^[A-Z]/.test(S) ? S[0] : "0"}`);
  const { data: full } = useApi<TickerProfile>(`ticker/${S}`);
  const fullSeries = (full?.prices ?? []).slice(-126).map((p) => ({ d: p.d, c: p.c })).filter((p) => p.c != null);
  if (!shard && !error) return <Loading />;
  const d = shard?.[S];
  if (!d) {
    // no tracker summary for this ticker (or the tracker has not run): the recommendation still stands on its own
    return (
      <div>
        <Link to="/" className="mb-3 inline-flex items-center gap-1 text-[13.5px] text-ink-400 hover:text-ink-100"><ArrowLeft className="h-3.5 w-3.5" />Trade desk</Link>
        <PageHeader title={<span className="flex flex-wrap items-center gap-3">{S}<span className="text-[15px] font-normal text-ink-400">{full?.name}</span></span>} sub={full?.sector} />
        <TradePlans sym={S} series={fullSeries} />
        <Recommendation sym={S} />
        {full && (
          <details className="mt-4">
            <summary className="cursor-pointer text-[14px] font-semibold text-ink-100">For analysts: the day-trading model's detail for {S}</summary>
            <div className="mt-4"><Full data={full} /></div>
          </details>)}
      </div>
    );
  }
  const series = d.closes.map((c, i) => ({ d: shard!._dates[i], c })).filter((x): x is { d: string; c: number } => x.c != null);
  const up = series.length > 1 && series[series.length - 1].c >= series[0].c;
  return (
    <div>
      <Link to="/" className="mb-3 inline-flex items-center gap-1 text-[13.5px] text-ink-400 hover:text-ink-100"><ArrowLeft className="h-3.5 w-3.5" />Trade desk</Link>
      <PageHeader
        title={<span className="flex flex-wrap items-center gap-3">{d.ticker}<span className="text-[15px] font-normal text-ink-400">{d.name}</span></span>}
        sub={<span>{d.exchange}{d.sector && ` · ${d.sector}`}</span>}
        right={d.price != null ? <div className="text-right"><div className="num text-[28px] font-semibold">{usd(d.price, 2)}</div>
          <div className={clsx("num text-[13px]", tone(d.chg.d1))}>{pct(d.chg.d1, 1)} on {day(d.as_of!)}</div></div> : <Pill color="amber">No current price</Pill>} />

      <TradePlans sym={S} series={series.length > 1 ? series.slice(-126) : fullSeries} />
      <Recommendation sym={S} />

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[1.25fr_1fr]">
        <Card title="What happened lately">
          <p className="text-[15px] font-medium leading-snug text-ink-100">{d.summary.line}</p>
          <ul className="mt-3 space-y-2.5">
            {d.summary.points.map((p, i) => (
              <li key={i} className="flex gap-2.5 text-[14px] leading-snug text-ink-200"><ToneDot t={p.tone} /><span>{p.text}</span></li>))}
          </ul>
          {!d.summary.points.length && <p className="mt-2 text-[14px] text-ink-400">Nothing notable on record for this ticker in the past 45 days.</p>}
          <p className="mt-4 text-[12.5px] text-ink-500">Written by fixed rules from prices, SEC filings and headlines. Green helps, red hurts, amber is worth a look, grey is routine.</p>
        </Card>
        <Card title="Price, past 6 months">
          {series.length > 1 ? (<>
            <div className="h-[200px]">
              <ResponsiveContainer>
                <LineChart data={series} margin={{ left: -8, right: 8 }}>
                  <CartesianGrid vertical={false} />
                  <XAxis dataKey="d" tickLine={false} axisLine={false} minTickGap={60} tickFormatter={(v) => day(v)} />
                  <YAxis domain={["auto", "auto"]} tickLine={false} axisLine={false} width={52} />
                  <Tooltip {...chartTooltip} formatter={(v: number) => [usd(v, 2), "close"]} />
                  <Line dataKey="c" stroke={up ? "var(--color-up)" : "var(--color-down)"} dot={false} strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
            <div className="mt-3 grid grid-cols-4 gap-2 text-center text-[12.5px]">
              {([["Week", d.chg.w1], ["Month", d.chg.m1], ["3 months", d.chg.m3], ["Year", d.chg.y1]] as const).map(([l, v]) => (
                <div key={l}><div className="text-ink-500">{l}</div><div className={clsx("num text-[14px]", tone(v))}>{pct(v, 0)}</div></div>))}
            </div>
          </>) : <div className="grid h-[200px] place-items-center text-[14px] text-ink-400">No recent trading on record.</div>}
        </Card>
      </div>

      <div className="mt-8 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title={<span className="flex items-center gap-2"><FileText className="h-4 w-4 text-accent" />Company filings, past 45 days ({d.filings.length})</span>} pad={false}>
          <ul className="max-h-[440px] divide-y divide-ink-800 overflow-auto px-5 pb-3">
            {d.filings.map((f, i) => (
              <li key={i} className="py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="num text-[12.5px] text-ink-400">{day(f.d)}</span>
                  <span className="text-[14px] font-medium text-ink-100">{f.title}</span>
                  {f.imp >= 2 && <TonePill t={f.tone} />}
                  <a href={safeUrl(f.url)} target="_blank" rel="noopener noreferrer" className="ml-auto inline-flex items-center gap-1 text-[12.5px] text-ink-400 hover:text-accent">Form {f.form}<ExternalLink className="h-3 w-3" /></a>
                </div>
                <div className="mt-1 text-[13px] text-ink-400">{f.why}</div>
              </li>))}
            {!d.filings.length && <li className="py-8 text-center text-[14px] text-ink-400">No filings in the past 45 days.</li>}
          </ul>
        </Card>
        <Card title={<span className="flex items-center gap-2"><Newspaper className="h-4 w-4 text-sky" />News, past 10 days ({d.news.length})</span>} pad={false}>
          <ul className="max-h-[440px] divide-y divide-ink-800 overflow-auto px-5 pb-3">
            {d.news.map((n, i) => (
              <li key={i} className="flex gap-2.5 py-3"><ToneDot t={n.tone} />
                <a href={safeUrl(n.url)} target="_blank" rel="noopener noreferrer" className="text-[14px] leading-snug text-ink-100 hover:text-accent">{n.h}
                  <div className="mt-0.5 text-[12.5px] text-ink-500">{n.src} · {new Date(n.t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</div></a>
              </li>))}
            {!d.news.length && <li className="py-8 text-center text-[14px] text-ink-400">{d.modelled ? "No stories tagged to this ticker in the past 10 days." : "Headlines are collected for the stocks the model follows; this one is not among them yet."}</li>}
          </ul>
        </Card>
      </div>

      {!STATIC && (
        <details className="mt-8">
          <summary className="cursor-pointer text-[14px] font-semibold text-ink-100">For traders: live price and option prices</summary>
          <div className="mt-4"><LiveCard sym={S} /></div>
        </details>)}
      {full && (
        <details className="mt-4">
          <summary className="cursor-pointer text-[14px] font-semibold text-ink-100">For analysts: the day-trading model's detail for {d.ticker}</summary>
          <div className="mt-4"><Full data={full} /></div>
        </details>)}
    </div>
  );
}
