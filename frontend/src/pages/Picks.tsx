import clsx from "clsx";
import { AlertTriangle, ArrowRight, Check, ChevronDown, Minus, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { RefreshButton } from "../components/Refresh";
import { Card, ErrorBox, Loading, Tabs } from "../components/ui";
import { useApi } from "../lib/api";
import { pct, tone, usd } from "../lib/format";
import type { HKey, HorizonPicks, OldMethod, PickCard, Picks as PicksData } from "../lib/types";

const day = (s?: string, o: Intl.DateTimeFormatOptions = { weekday: "short", month: "short", day: "numeric" }) =>
  s ? new Date(s + "T12:00:00").toLocaleDateString(undefined, o) : "";

/** Ten dots: how many of ten past cases like this one ended higher. The one number a pick stands on. */
export function TenDots({ share, size = 10 }: { share: number | null | undefined; size?: number }) {
  const n = share == null ? 0 : Math.round(share * 10);
  return (
    <span className="inline-flex items-center gap-[3px]" role="img" aria-label={share == null ? "no record" : `${n} of 10`}>
      {Array.from({ length: 10 }, (_, i) => (
        <span key={i} className={clsx("rounded-full", i < n ? "bg-up" : "bg-ink-600")} style={{ width: size, height: size }} />))}
    </span>
  );
}

export function confidenceLine(m: PickCard["measured"], horizon: string, what = "picks like this") {
  if (m.gained == null) return "No record yet for stocks like this.";
  return `In the past, ${Math.round(m.gained * 100)} of 100 ${what} were higher after ${horizon}` +
    (m.worst_gained != null && m.worst_year != null ? `; ${Math.round(m.worst_gained * 100)} of 100 in the worst start year (${m.worst_year}).` : ".");
}

const PERIOD: Record<HKey, string> = { week: "the coming week", quarter: "the next three months", year: "the next year" };

function Pick({ p, sellOn }: { p: PickCard; sellOn?: string }) {
  const good = p.reasons.filter((r) => r.helps).slice(0, 2).map((r) => ({ ...r, text: r.text.split(". Stocks in that")[0].split(": among")[0] + "." }));
  const risk = p.risks[0];
  return (
    <Link to={`/t/${p.ticker}`} className="card card-hover block p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-baseline gap-2">
            <span className="font-[family-name:var(--font-display)] text-[20px] font-semibold tracking-tight text-ink-100">{p.ticker}</span>
            <span className="chip bg-up/10 text-up">Buy</span>
          </div>
          <div className="t-small mt-0.5 truncate">{p.name}{p.sector && ` · ${p.sector}`}</div>
        </div>
        <div className="shrink-0 text-right">
          <div className="num text-[16px] font-semibold text-ink-100">{usd(p.price, 2)}</div>
          <div className="t-small">last close</div>
        </div>
      </div>
      <div className="mt-4">
        <TenDots share={p.measured.gained} />
        <div className="mt-1.5 text-[13.5px] text-ink-100">{confidenceLine(p.measured, p.horizon)}</div>
      </div>
      <ul className="mt-3 space-y-1.5">
        {good.map((r) => (
          <li key={r.key} className="flex gap-2 text-[13px] leading-snug text-ink-200"><Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-up" />{r.text}</li>))}
        {risk && <li className="flex gap-2 text-[13px] leading-snug text-ink-200"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber" />{risk.text}</li>}
      </ul>
      <div className="mt-4 flex items-center justify-between border-t border-ink-700 pt-3 text-[12.5px]">
        <span className="text-ink-400">Hold for {p.horizon}{sellOn && `, until ${day(sellOn, { month: "short", day: "numeric", year: "numeric" })}`}</span>
        <span className="inline-flex items-center gap-1 font-medium text-accent">Why, risks, analysts, insiders<ArrowRight className="h-3.5 w-3.5" /></span>
      </div>
    </Link>
  );
}

function Row({ p, kind }: { p: PickCard; kind: "watch" | "avoid" }) {
  const r = undefined as { text: string } | undefined;
  void kind;
  return (
    <Link to={`/t/${p.ticker}`} className="row-btn grid grid-cols-[64px_1fr_auto] items-center gap-3 border-t border-ink-700 px-5 py-2.5 first:border-0 sm:grid-cols-[64px_150px_1fr_auto]">
      <span className="font-semibold text-ink-100">{p.ticker}</span>
      <span className="hidden sm:block"><TenDots share={p.measured.gained} size={7} /></span>
      <span className="min-w-0 truncate text-[13px] text-ink-400">{r?.text ?? `${p.name}${p.sector ? " · " + p.sector : ""}`}</span>
      <span className="num text-[12.5px] text-ink-400">{p.measured.gained == null ? "" : `${Math.round(p.measured.gained * 100)} of 100`}</span>
    </Link>
  );
}

function Record({ h }: { h: HorizonPicks }) {
  const r = h.record;
  const [open, setOpen] = useState<string | null>(null);
  if (!r.picks) return <p className="t-body text-ink-400">No finished picks yet. The first results appear once a holding period has ended.</p>;
  return (
    <div>
      <p className="text-[15px] leading-snug text-ink-100">
        Applied to every trading day since {day(r.since, { month: "short", year: "numeric" })}, this rule made <b className="font-semibold">{r.picks!.toLocaleString()}</b> picks that have finished.{" "}
        <b className="font-semibold">{Math.round(r.gained! * 100)} of every 100</b> were higher after {h.label}, with an average result of{" "}
        <b className={clsx("font-semibold", tone(r.avg_return))}>{pct(r.avg_return, 1)}</b> against {pct(r.market, 1)} for the average stock.
        The worst single pick lost {pct(Math.abs(r.worst ?? 0), 0, false)}.
      </p>
      <p className="t-small mt-1.5">The rule is fixed and uses only numbers known before each buy. It was chosen in December 2026 after studying these same years, so the table shows how it fits the past. Picks issued from now on are logged on the day and graded as they finish. Companies that were later delisted are missing from this history, which makes the figures look somewhat better than they were.</p>
      {!!r.by_year?.length && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[420px] text-[13px]">
            <thead><tr className="text-left"><th className="py-1.5">Bought in</th><th className="text-right">Picks</th><th className="text-right">Went up</th><th className="text-right">Average result</th><th className="text-right">Average stock</th></tr></thead>
            <tbody>{r.by_year.map((y) => (
              <tr key={y.year} className="border-t border-ink-700">
                <td className="py-1.5 text-ink-100">{y.year}</td><td className="num text-right">{y.picks}</td>
                <td className={clsx("num text-right", y.gained >= 0.6 ? "text-up" : y.gained < 0.5 ? "text-down" : "text-ink-200")}>{Math.round(y.gained * 100)}%</td>
                <td className={clsx("num text-right", tone(y.avg_return))}>{pct(y.avg_return, 1)}</td>
                <td className="num text-right text-ink-400">{pct(y.market, 1)}</td>
              </tr>))}</tbody>
          </table>
        </div>)}
      {!!r.recent?.length && (<>
        <div className="t-label mt-5 mb-1">Latest picks to finish their hold, by the week they were bought</div>
        {r.recent.map((w) => (
          <div key={w.week_of} className="border-t border-ink-700">
            <button className="row-btn flex items-center gap-3 py-2 text-[13px]" onClick={() => setOpen(open === w.week_of ? null : w.week_of)}>
              <span className="w-[150px] shrink-0 text-ink-100">Week of {day(w.week_of, { month: "short", day: "numeric", year: "numeric" })}</span>
              <span className="text-ink-400">{w.right} of {w.picks} went up</span>
              <span className={clsx("num ml-auto", tone(w.avg_return))}>{pct(w.avg_return, 1)}</span>
              <span className="num hidden w-[110px] text-right text-ink-400 sm:block">market {pct(w.market, 1)}</span>
              <ChevronDown className={clsx("h-3.5 w-3.5 text-ink-400 transition-transform", open === w.week_of && "rotate-180")} />
            </button>
            {open === w.week_of && (
              <div className="grid gap-x-6 gap-y-1 pb-3 sm:grid-cols-2">
                {w.calls.map((c) => (
                  <Link key={c.date + c.ticker} to={`/t/${c.ticker}`} className="flex items-center gap-2 text-[12.5px] hover:text-accent">
                    {c.gained ? <Check className="h-3.5 w-3.5 text-up" /> : <X className="h-3.5 w-3.5 text-down" />}
                    <span className="w-12 font-medium text-ink-100">{c.ticker}</span>
                    <span className="text-ink-400">bought {day(c.date, { month: "short", day: "numeric", year: "numeric" })}</span>
                    <span className={clsx("num ml-auto", tone(c.ret))}>{pct(c.ret, 1)}</span>
                  </Link>))}
              </div>)}
          </div>))}
      </>)}
    </div>
  );
}

function Groups({ h }: { h: HorizonPicks }) {
  if (!h.groups?.length) return null;
  return (
    <Card className="mt-10" title={`How often stocks ended higher after ${h.label}, by how steady they are`}>
      <p className="t-body max-w-[80ch]">Every tradable stock is placed in one of five groups by how much its price moves on a normal day. This is every past case since 2019, nothing left out.</p>
      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[560px] text-[13px]">
          <thead><tr className="text-left"><th className="py-1.5">Group</th><th>Out of 10</th><th className="text-right">Ended higher</th><th className="text-right">Worst start year</th><th className="text-right">1 case in 10 was below</th><th className="text-right">Typical result</th></tr></thead>
          <tbody>{h.groups.map((g) => (
            <tr key={g.group} className="border-t border-ink-700">
              <td className="py-2 text-ink-100">{g.name.replace(" of stocks", "").replace(" stocks", "").replace(/^among /, "").replace(/^\w/, (c) => c.toUpperCase())}</td>
              <td><TenDots share={g.gained} size={8} /></td>
              <td className="num text-right text-ink-100">{g.gained == null ? "" : `${Math.round(g.gained * 100)} of 100`}</td>
              <td className={clsx("num text-right", (g.worst_gained ?? 1) < 0.5 ? "text-down" : "text-ink-200")}>{g.worst_gained == null ? "" : `${Math.round(g.worst_gained * 100)} of 100 (${g.worst_year})`}</td>
              <td className="num text-right text-down">{pct(g.p10, 0)}</td>
              <td className={clsx("num text-right", tone(g.median))}>{pct(g.median, 1)}</td>
            </tr>))}</tbody>
        </table>
      </div>
      <p className="t-small mt-3">"Typical result" is the middle outcome: half of cases did better, half did worse. Dividends are included in the prices.</p>
    </Card>
  );
}

function OldCheck({ o, lessons }: { o?: OldMethod; lessons: PicksData["lessons"] }) {
  const [show, setShow] = useState(false);
  if (!o?.week) return null;
  const w = o.week;
  return (
    <Card className="mt-10" title="Last week's check of the old daily calls, and what changed">
      <p className="text-[15px] leading-snug text-ink-100">
        From {day(o.from_date)} to {day(o.to_date)} the old screen made {w.calls} buy and short calls.{" "}
        <b className="font-semibold">{Math.round(w.made_money * 100)} of every 100 made money.</b>{" "}
        {w.buys_up != null && <>The buys were up {Math.round(w.buys_up * 100)}% of the time, on average <span className={clsx("num", tone(w.buy_avg))}>{pct(w.buy_avg, 2)}</span> a day
          while the average stock did <span className="num">{pct(w.market, 2)}</span>.</>}
      </p>
      <div className="mt-4 space-y-4">
        {(lessons ?? []).map((l, i) => (
          <div key={i} className="grid gap-x-6 gap-y-1 border-t border-ink-700 pt-3 md:grid-cols-[1fr_1fr]">
            <div>
              <div className="text-[13.5px] font-semibold text-ink-100">{l.found}</div>
              <div className="t-small mt-0.5">{l.number}</div>
            </div>
            <div className="flex gap-2 text-[13.5px] text-ink-200"><ArrowRight className="mt-1 h-3.5 w-3.5 shrink-0 text-accent" />{l.change}</div>
          </div>))}
      </div>
      <button className="mt-4 inline-flex items-center gap-1 text-[12.5px] font-medium text-accent" onClick={() => setShow(!show)}>
        {show ? "Hide" : "Show"} every call from that week<ChevronDown className={clsx("h-3.5 w-3.5 transition-transform", show && "rotate-180")} />
      </button>
      {show && (
        <div className="mt-3 grid gap-x-8 gap-y-1 sm:grid-cols-2 lg:grid-cols-3">
          {o.calls.map((c) => (
            <div key={c.date + c.ticker + c.side} className="flex items-center gap-2 text-[12.5px]">
              {c.made_money ? <Check className="h-3.5 w-3.5 text-up" /> : <X className="h-3.5 w-3.5 text-down" />}
              <span className="w-[52px] text-ink-400">{day(c.date, { month: "short", day: "numeric" })}</span>
              <span className={clsx("w-10", c.side === "BUY" ? "text-up" : "text-down")}>{c.side === "BUY" ? "Buy" : "Short"}</span>
              <Link to={`/t/${c.ticker}`} className="font-medium text-ink-100 hover:text-accent">{c.ticker}</Link>
              <span className={clsx("num ml-auto", tone(c.move))}>{pct(c.move, 1)}</span>
            </div>))}
        </div>)}
    </Card>
  );
}

export default function Picks() {
  const { data, error } = useApi<PicksData>("picks");
  const [tab, setTab] = useState<HKey>("year");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const h = data.horizons[tab] ?? data.horizons.year ?? data.horizons.quarter ?? data.horizons.week;
  const key: HKey = data.horizons[tab] ? tab : data.horizons.year ? "year" : data.horizons.quarter ? "quarter" : "week";
  if (!h) return <ErrorBox error="No picks have been built yet." />;
  const n = h.picks.length;
  const mk = data.market;
  return (
    <div>
      <header className="mb-6">
        <div className="float-right ml-4"><RefreshButton onDone={() => window.location.reload()} /></div>
        <div className="t-small">For {day(data.for_date, { weekday: "long", month: "long", day: "numeric", year: "numeric" })} · buy at the open{h.sell_on && `, sell at the close on ${day(h.sell_on, { month: "short", day: "numeric", year: "numeric" })}`}</div>
        <h1 className="t-display mt-1.5">
          {n ? `${n} high-confidence pick${n > 1 ? "s" : ""} for ${PERIOD[key]}.` : `No high-confidence picks for ${PERIOD[key]}.`}
        </h1>
        <p className="t-body mt-2 max-w-[76ch]">
          Picks are shown for a holding period only if the same rule's past picks ended higher at least {Math.round(data.target_hit * 100)} times in 100 overall,
          and at least {Math.round((data.floor_year ?? 0.5) * 100)} times in 100 in every single year. {data.scanned.toLocaleString()} stocks were checked today.
        </p>
        <div className={clsx("mt-3 inline-flex items-start gap-2 rounded-[6px] px-3 py-2 text-[13px]",
          mk.state === "falling" ? "bg-down/10 text-down" : mk.state === "rising" ? "bg-up/10 text-up" : "bg-ink-850 text-ink-200")}>
          {mk.state === "falling" ? <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> : mk.state === "rising" ? <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" /> : <Minus className="mt-0.5 h-3.5 w-3.5 shrink-0" />}
          <span>{mk.line}</span>
        </div>
      </header>

      <div className="mb-4"><Tabs value={key} onChange={setTab} items={[{ v: "year", label: "Hold 1 year" }, { v: "quarter", label: "Hold 3 months" }, { v: "week", label: "Hold 1 week" }]} /></div>

      {n ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{h.picks.map((p) => <Pick key={p.ticker} p={p} sellOn={h.sell_on} />)}</div>
      ) : (
        <div className="read p-5">
          <div className="text-[15px] font-semibold text-ink-100">Nothing passes the test for a hold of {h.label}.</div>
          <p className="t-body mt-1 max-w-[72ch]">{h.none_reason}</p>
        </div>)}

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        {!!h.watch.length && (
          <Card pad={false} title={h.passes ? "Next in line by the same rule" : "What the rule would pick, if it had passed"} right={<span className="t-small">not recommendations</span>}>
            {h.watch.map((p) => <Row key={p.ticker} p={p} kind="watch" />)}
          </Card>)}
        {!!h.avoid.length && (
          <Card pad={false} title="Jumpiest stocks today" right={<span className="t-small">lowest measured odds</span>}>
            {h.avoid.map((p) => <Row key={p.ticker} p={p} kind="avoid" />)}
          </Card>)}
      </div>

      <Groups h={h} />
      <Card className="mt-10" title={`How this rule's past picks did (hold ${h.label})`}><Record h={h} /></Card>
      <OldCheck o={data.old_method} lessons={data.lessons} />
      <p className="t-small mt-8 max-w-[80ch]">
        This is research, not personal investment advice. A rule that was right about 7 times in 10 was wrong about 3 times in 10, and the past does not repeat exactly. Never put in money you cannot afford to see fall.
      </p>
    </div>
  );
}
