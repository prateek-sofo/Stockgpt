import clsx from "clsx";
import { Search } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { dayLabel, money } from "../components/Ticket";
import { ErrorBox, Loading, Tabs } from "../components/ui";
import { useApi } from "../lib/api";
import type { PlanIndex, StrategyKey } from "../lib/types";

/** Every tradable stock against every time frame. A filled pill is one of today's orders; an outlined
 *  pill has a ticket that passed its test on stocks like it but is not among today's picks. */

const WORD: Record<string, string> = { c: "Buy call", p: "Buy put", s: "Buy shares" };

function Cell({ code }: { code: string | undefined }) {
  if (!code || code === "-") return <span className="text-[12.5px] text-ink-400">No trade</span>;
  const trade = code === code.toUpperCase();
  const put = code.toLowerCase() === "p";
  return (
    <span className={clsx("inline-flex whitespace-nowrap rounded-[5px] px-2 py-[4px] text-[12px] font-semibold leading-none",
      trade ? (put ? "bg-down text-white" : "bg-up text-white") : put ? "border border-down/40 text-down" : "border border-up/40 text-up")}>
      {WORD[code.toLowerCase()]}
    </span>
  );
}

export default function Ideas() {
  const { data, error } = useApi<PlanIndex>("plans");
  const [q, setQ] = useState("");
  const [show, setShow] = useState<"today" | "any" | "all">("any");
  const nav = useNavigate();
  const rows = useMemo(() => {
    if (!data) return [];
    const keys = data.strategies.map((s) => s.key);
    const needle = q.trim().toUpperCase();
    return data.rows.filter((r) => {
      if (needle && !r.t.startsWith(needle) && !r.n.toUpperCase().includes(needle)) return false;
      const codes = keys.map((k) => r[k] ?? "-");
      if (show === "today") return codes.some((c) => c !== "-" && c === c.toUpperCase());
      if (show === "any") return codes.some((c) => c !== "-");
      return true;
    });
  }, [data, q, show]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const firstOpen = (r: PlanIndex["rows"][number]): StrategyKey | undefined => data.strategies.find((s) => (r[s.key] ?? "-") !== "-")?.key;
  return (
    <div>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="t-display">All ideas</h1>
          <p className="t-body mt-1.5 max-w-[80ch] text-ink-400">Every stock that trades in size, and what each time frame says about it for {dayLabel(data.for_date)}. A filled label is one of today's orders. An outlined label has a tested ticket but is not one of today's picks.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex h-[30px] items-center gap-2 rounded-[6px] border border-ink-600 bg-ink-900 px-2.5">
            <Search className="h-3.5 w-3.5 text-ink-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ticker or company" aria-label="Filter by ticker or company"
              className="w-[150px] bg-transparent text-[13px] text-ink-100 outline-none placeholder:text-ink-400" />
          </label>
          <Tabs value={show} onChange={setShow} items={[{ v: "today", label: "Today's orders" }, { v: "any", label: "With a ticket" }, { v: "all", label: "All" }]} />
        </div>
      </div>
      <section className="card overflow-hidden">
        <div className="max-h-[calc(100vh-230px)] overflow-auto">
          <table className="w-full min-w-[900px] border-collapse text-left">
            <thead className="sticky top-0 z-10 bg-ink-900">
              <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
                <th>Stock</th><th className="text-right">Last close</th>
                {data.strategies.map((s) => <th key={s.key}><div className="text-ink-100">{s.label}</div><div className="font-normal">{s.hold}</div></th>)}
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 400).map((r) => (
                <tr key={r.t} onClick={() => nav(`/t/${r.t}${firstOpen(r) ? `?plan=${firstOpen(r)}` : ""}`)}
                  className="cursor-pointer border-b border-ink-700 last:border-0 hover:bg-ink-800 [&>td]:px-4 [&>td]:py-2.5">
                  <td><div className="text-[14px] font-semibold text-ink-100">{r.t}</div><div className="t-small max-w-[220px] truncate">{r.n}</div></td>
                  <td className="num text-right text-[13.5px] text-ink-100">{money(r.p)}</td>
                  {data.strategies.map((s) => <td key={s.key}><Cell code={r[s.key]} /></td>)}
                </tr>))}
            </tbody>
          </table>
          {!rows.length && <div className="px-5 py-12 text-center text-[14px] text-ink-400">Nothing matches.</div>}
        </div>
        <footer className="border-t border-ink-700 px-5 py-2.5 text-[12.5px] text-ink-400">
          {rows.length.toLocaleString()} of {data.rows.length.toLocaleString()} stocks{rows.length > 400 && ", first 400 shown; type a ticker to narrow"}. Open a row for the order: buy price, sell price, stop and exit date.
        </footer>
      </section>
    </div>
  );
}
