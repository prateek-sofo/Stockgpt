import clsx from "clsx";
import { Link } from "react-router-dom";
import { ErrorBox, Loading, PageHeader, Pill, Stat } from "../components/ui";
import { useApi } from "../lib/api";
import { num, pct } from "../lib/format";

type Day = { date: string; fair: boolean; made_at: string; picks: number; right: number; book: number | null; market: number; spy: number | null;
  ic_all?: number | null; scored?: number; decile_spread?: number | null };
type Pick = { date: string; ticker: string; action: string; sector: string; move: number; rel: number; correct: boolean; beta: number;
  news_after: number; earnings: boolean; cause: string | null; headlines: string[]; why: string[] };
type Tried = { name: string; change: string | null; note: string; ic: number; ic_t: number; net_bps_day: number; hit_long: number; hit_short: number; half1_bps: number; half2_bps: number };
type Feat = { feature: string; ic_history: number; t_history: number; ic_recent: number; t_recent: number; state: string };
type Seg = { by: string; segment: string; ic: number; t: number; days: number };
type Report = {
  generated_at: string; policy: { version: number; changed_at: string | null; why: string; drop_features: string[]; train_sessions: number | null; sector_neutral: boolean; skip_events: boolean };
  days: Day[]; picks: Pick[]; causes: { cause: string; n: number; share: number }[];
  totals: { days: number; fair_days: number; picks: number; right: number; ic_all: number | null };
  weekly: null | { at: string; holdout: [string, string]; features: Feat[]; segments: Seg[]; tried: Tried[]; decision: { promoted: string | null; reason: string }; trials_total: number };
};

const fmtDay = (d: string) => new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

export default function Learning() {
  const { data, error } = useApi<Report>("learn");
  if (error) return <ErrorBox error={error.includes("not built") ? "The learning loop has not graded a session yet: it runs after each close." : error} />;
  if (!data) return <Loading />;
  const t = data.totals, w = data.weekly, p = data.policy;
  const changes = [p.drop_features.length ? `dropped ${p.drop_features.join(", ")}` : null, p.train_sessions ? `trains on the last ${p.train_sessions} sessions` : null,
    p.sector_neutral ? "ranks within sector" : null, p.skip_events ? "skips earnings / heavy-news stocks" : null].filter(Boolean);
  return (
    <div>
      <PageHeader title="Learning loop" sub="Every session is graded after the close and each miss gets a likely cause. On Sundays the model tests a fixed set of corrections on the last 60 sessions it never trained on, and changes only when one wins in both halves." />
      <div className="grid grid-cols-2 gap-x-8 gap-y-5 md:grid-cols-4">
        <Stat label="Picks graded" value={t.picks ? `${t.right} of ${t.picks} right` : "–"} valueClass={t.picks ? (t.right * 2 > t.picks ? "text-up" : "text-down") : undefined}
          sub={`${t.days} sessions, ${t.fair_days} made before the open`} />
        <Stat label="Ranking skill, all stocks" value={t.ic_all == null ? "–" : num(t.ic_all, 3)} sub="average daily rank correlation (0 = none; 0.02+ is useful)" />
        <Stat label="Model version" value={`v${p.version}`} sub={changes.length ? changes.join(" · ") : "no corrections promoted yet"} />
        <Stat label="Last self-test" value={w ? fmtDay(w.at.slice(0, 10)) : "Sunday"} sub={w ? (w.decision.promoted ? `promoted: ${w.decision.promoted}` : "nothing beat the current model") : "runs with the weekly retrain"} />
      </div>

      {data.causes.length > 0 && (
        <section className="card mt-6 p-5">
          <h2 className="text-[16px] font-semibold text-ink-100">Why the misses happened</h2>
          <div className="mt-3 space-y-2">{data.causes.map((c) => (
            <div key={c.cause} className="flex items-center gap-3 text-[14px]">
              <span className="w-64 text-ink-200">{c.cause}</span>
              <div className="h-2 flex-1 rounded bg-ink-800"><div className="h-2 rounded bg-down" style={{ width: `${c.share * 100}%` }} /></div>
              <span className="num w-20 text-right text-ink-400">{c.n} ({pct(c.share, 0, false)})</span>
            </div>))}</div>
        </section>)}

      <section className="card mt-6 p-5">
        <h2 className="text-[16px] font-semibold text-ink-100">Sessions</h2>
        <table className="mt-3 w-full text-[14px]">
          <thead><tr className="text-left text-[12.5px] text-ink-400"><th className="py-2 font-medium">Day</th><th className="font-medium">Picks right</th><th className="font-medium">Long-short book</th>
            <th className="font-medium">Average stock</th><th className="font-medium">Ranking skill (all stocks)</th><th className="font-medium">Fair test?</th></tr></thead>
          <tbody>{data.days.map((d) => (
            <tr key={d.date} className="border-t border-ink-700">
              <td className="py-2">{fmtDay(d.date)}</td>
              <td className={clsx("num", d.right * 2 > d.picks ? "text-up" : "text-down")}>{d.right} / {d.picks}</td>
              <td className={clsx("num", (d.book ?? 0) >= 0 ? "text-up" : "text-down")}>{d.book == null ? "–" : pct(d.book, 2)}</td>
              <td className="num">{pct(d.market, 2)}</td>
              <td className="num">{d.ic_all == null ? "not recorded" : num(d.ic_all, 3)}</td>
              <td>{d.fair ? <Pill color="up">made before the open</Pill> : <Pill color="amber">made after the open</Pill>}</td>
            </tr>))}</tbody>
        </table>
      </section>

      <section className="card mt-6 p-5">
        <h2 className="text-[16px] font-semibold text-ink-100">Every pick, worst first</h2>
        <table className="mt-3 w-full text-[13.5px]">
          <thead><tr className="text-left text-[12.5px] text-ink-400"><th className="py-2 font-medium">Day</th><th className="font-medium">Stock</th><th className="font-medium">Call</th>
            <th className="font-medium">vs average stock</th><th className="font-medium">Likely cause</th><th className="font-medium">What happened</th></tr></thead>
          <tbody>{data.picks.map((k) => (
            <tr key={k.date + k.ticker + k.action} className="border-t border-ink-700 align-top">
              <td className="py-2 whitespace-nowrap">{fmtDay(k.date)}</td>
              <td><Link to={`/t/${k.ticker}`} className="font-semibold text-ink-100 hover:text-accent">{k.ticker}</Link> <span className="text-ink-400">{k.sector}</span></td>
              <td className={k.action === "BUY" ? "text-up" : "text-down"}>{k.action}</td>
              <td className={clsx("num", k.correct ? "text-up" : "text-down")}>{pct(k.rel, 1)}</td>
              <td>{k.correct ? <span className="text-ink-400">right</span> : k.cause}</td>
              <td className="max-w-[48ch] text-ink-400">{k.headlines.length ? k.headlines.join(" · ") : `beta ${num(k.beta, 1)}`}</td>
            </tr>))}</tbody>
        </table>
      </section>

      {w && <>
        <section className="card mt-6 p-5">
          <h2 className="text-[16px] font-semibold text-ink-100">Corrections tested {fmtDay(w.holdout[0])} – {fmtDay(w.holdout[1])}</h2>
          <p className="mt-1 text-[13.5px] text-ink-400">{w.decision.reason}. {w.trials_total} corrections tried so far: every try raises the bar for calling a result real.</p>
          <table className="mt-3 w-full text-[14px]">
            <thead><tr className="text-left text-[12.5px] text-ink-400"><th className="py-2 font-medium">Variant</th><th className="font-medium">Ranking skill</th><th className="font-medium">Book, bp/day after costs</th>
              <th className="font-medium">1st half</th><th className="font-medium">2nd half</th><th className="font-medium">Buys right / shorts right</th></tr></thead>
            <tbody>{w.tried.map((c) => (
              <tr key={c.name} className="border-t border-ink-700">
                <td className="py-2"><b className="font-medium text-ink-100">{c.name}</b><div className="text-[12.5px] text-ink-400">{c.note}</div></td>
                <td className="num">{num(c.ic, 3)} <span className="text-ink-400">(t {num(c.ic_t, 1)})</span></td>
                <td className={clsx("num", c.net_bps_day >= 0 ? "text-up" : "text-down")}>{num(c.net_bps_day, 1)}</td>
                <td className="num">{num(c.half1_bps, 1)}</td><td className="num">{num(c.half2_bps, 1)}</td>
                <td className="num">{pct(c.hit_long, 0, false)} / {pct(c.hit_short, 0, false)}</td>
              </tr>))}</tbody>
          </table>
        </section>
        <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-2">
          <section className="card p-5">
            <h2 className="text-[16px] font-semibold text-ink-100">Signals: still working?</h2>
            <p className="mt-1 text-[13.5px] text-ink-400">Rank correlation with the next day's move, last 60 sessions vs all history.</p>
            <table className="mt-3 w-full text-[13.5px]">
              <thead><tr className="text-left text-[12.5px] text-ink-400"><th className="py-1.5 font-medium">Signal</th><th className="font-medium">History</th><th className="font-medium">Recent</th><th className="font-medium">State</th></tr></thead>
              <tbody>{w.features.filter((f) => f.state !== "no signal").slice(0, 25).map((f) => (
                <tr key={f.feature} className="border-t border-ink-700">
                  <td className="py-1.5 font-mono text-[12.5px]">{f.feature}</td><td className="num">{num(f.ic_history, 3)}</td><td className="num">{num(f.ic_recent, 3)}</td>
                  <td><Pill color={f.state === "holding" ? "up" : f.state === "flipped" ? "down" : "amber"}>{f.state}</Pill></td>
                </tr>))}</tbody>
            </table>
          </section>
          <section className="card p-5">
            <h2 className="text-[16px] font-semibold text-ink-100">Where the model is right and wrong</h2>
            <p className="mt-1 text-[13.5px] text-ink-400">Its out-of-sample ranking skill over the last 120 sessions, by group. Negative = it ranks that group backwards.</p>
            <table className="mt-3 w-full text-[13.5px]">
              <thead><tr className="text-left text-[12.5px] text-ink-400"><th className="py-1.5 font-medium">Group</th><th className="font-medium">Skill</th><th className="font-medium">t</th></tr></thead>
              <tbody>{[...w.segments].sort((a, b) => a.ic - b.ic).map((s) => (
                <tr key={s.by + s.segment} className="border-t border-ink-700">
                  <td className="py-1.5">{s.segment} <span className="text-ink-400">{s.by}</span></td>
                  <td className={clsx("num", s.ic >= 0 ? "text-up" : "text-down")}>{num(s.ic, 3)}</td><td className="num">{num(s.t, 1)}</td>
                </tr>))}</tbody>
            </table>
          </section>
        </div>
      </>}
    </div>
  );
}
