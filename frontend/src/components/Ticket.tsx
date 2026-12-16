import clsx from "clsx";
import type { ReactNode } from "react";
import type { StrategyView, TradeTicket as Ticket, TradeRecord } from "../lib/types";

/** Small pieces every ticket screen shares: how an action, a price, a date and a confidence are shown. */

export const money = (v: number | null | undefined) =>
  v == null || !isFinite(v) ? "–" : `$${v.toLocaleString(undefined, { minimumFractionDigits: v >= 1000 ? 0 : 2, maximumFractionDigits: v >= 1000 ? 0 : 2 })}`;
export const whole = (v: number | null | undefined) => (v == null || !isFinite(v) ? "–" : `$${Math.round(v).toLocaleString()}`);
export const signed = (v: number | null | undefined, d = 0) =>
  v == null || !isFinite(v) ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v * 100).toFixed(d)}%`;
export const of100 = (v: number | null | undefined) => (v == null || !isFinite(v) ? "–" : `${Math.round(v * 100)} of 100`);
export const dayLabel = (iso: string, year = true) =>
  new Date(iso + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric", ...(year ? { year: "numeric" } : {}) });

export function ActionPill({ action, quiet }: { action: string; quiet?: boolean }) {
  const none = action === "No trade";
  const put = action === "Buy put";
  return (
    <span className={clsx("inline-flex items-center whitespace-nowrap rounded-[5px] px-2 py-[4px] text-[12px] font-semibold leading-none",
      none ? "bg-ink-850 text-ink-400" : quiet ? (put ? "border border-down/40 text-down" : "border border-up/40 text-up")
        : put ? "bg-down text-white" : "bg-up text-white")}>{action}</span>
  );
}

export function ConfPill({ c, record }: { c: "high" | "medium" | "failed"; record?: TradeRecord | null }) {
  const text = c === "high" ? "High confidence" : c === "medium" ? "Medium confidence" : "Did not pass its test";
  return (
    <span title={record ? `Made money in ${of100(record.win)} past trades; ${signed(record.avg, 1)} per trade on average` : undefined}
      className={clsx("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-[2px] text-[11.5px] font-medium",
        c === "high" ? "bg-up/10 text-up" : c === "medium" ? "bg-amber/10 text-amber" : "bg-down/10 text-down")}>
      <span className={clsx("h-1.5 w-1.5 rounded-full", c === "high" ? "bg-up" : c === "medium" ? "bg-amber" : "bg-down")} />{text}
    </span>
  );
}

/** The rule in one sentence, from its numbers. */
export function ruleLine(s: StrategyView): string {
  const t = s.rule.target, st = s.rule.stop;
  if (s.kind === "option") {
    return `Buy at the price shown or lower. Sell when the option is worth ${Math.round(t * 100)}% more than you paid. Get out if it loses ${Math.round(st * 100)}% of what you paid. `
      + (s.days === 1 ? "Whatever happens, sell before today's close." : "Whatever happens, sell by the exit date.");
  }
  return "Buy at the price shown or lower. Sell at the target price. Get out if it falls to the stop price. Whatever happens, sell by the exit date.";
}

export function exitLabel(t: Ticket): string {
  return t.exit_by === t.buy_on ? "Today's close" : dayLabel(t.exit_by);
}

/** The ticket as text a person can paste into notes or a message. */
export function ticketText(t: Ticket): string {
  const per = t.per > 1 ? ` (${whole(t.buy_at * t.per)} per contract)` : "";
  return [`${t.action}: ${t.contract}`, `Buy at ${money(t.buy_at)} or lower${per}`, `Sell at ${money(t.sell_at)} (${signed(t.sell_at / t.buy_at - 1)})`,
    `Stop loss at ${money(t.stop_at)} (${signed(t.stop_at / t.buy_at - 1)})`, `Exit by ${exitLabel(t)}`,
    `Stock at ${money(t.stock_price)} when written, ${dayLabel(t.buy_on)}`].join("\n");
}

export function Field({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: "up" | "down" }) {
  return (
    <div>
      <div className="t-label">{label}</div>
      <div className={clsx("num mt-1.5 text-[19px] font-semibold leading-none", tone === "up" ? "text-up" : tone === "down" ? "text-down" : "text-ink-100")}>{value}</div>
      {sub && <div className="t-small mt-1.5">{sub}</div>}
    </div>
  );
}

/** A share-of-100 bar with its number. */
export function Share({ label, v, color = "var(--color-ink-300)" }: { label: string; v: number | null | undefined; color?: string }) {
  const x = v == null ? 0 : Math.max(0, Math.min(1, v));
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_88px_70px] items-center gap-3 text-[13px]">
      <span className="text-ink-200">{label}</span>
      <div className="h-1.5 rounded-full bg-ink-850"><div className="h-1.5 rounded-full" style={{ width: `${x * 100}%`, background: color }} /></div>
      <span className="num text-right text-ink-100">{of100(v)}</span>
    </div>
  );
}

const TONE = { good: "bg-up", bad: "bg-down", watch: "bg-amber" } as const;

/** The strongest signal on file for a ticket, as one quiet line; the rest are on the stock's page. */
export function TopSignal({ t }: { t: Ticket }) {
  const g = t.signals?.[0];
  if (!g) return null;
  return (
    <div className="mt-1.5 flex max-w-[300px] items-start gap-1.5 text-[12px] leading-snug text-ink-200" title={t.signals!.map((x) => x.text).join("\n")}>
      <span className={clsx("mt-[5px] h-1.5 w-1.5 shrink-0 rounded-full", TONE[g.tone])} />
      <span className="line-clamp-2">{g.text}{t.signals!.length > 1 && <span className="text-ink-400"> +{t.signals!.length - 1} more</span>}</span>
    </div>
  );
}

/** How much the exact contract trades, when it was looked up. */
export function Traded({ t }: { t: Ticket }) {
  if (t.volume == null || t.open_interest == null) return null;
  return (
    <div className="t-small mt-1 whitespace-nowrap" title="Contracts traded in the session, contracts held open, and the gap between the buying and selling price">
      <span className="num">{t.volume.toLocaleString()}</span> traded · <span className="num">{t.open_interest.toLocaleString()}</span> open{t.spread_pct != null && <> · <span className="num">{(t.spread_pct * 100).toFixed(0)}%</span> gap</>}
    </div>
  );
}

/** The table of tickets: one order per row. */
export function TicketTable({ rows, onOpen, quiet }: { rows: Ticket[]; onOpen?: (t: Ticket) => void; quiet?: boolean }) {
  return (
    <>
    <ul className="divide-y divide-ink-700 md:hidden">
      {rows.map((t) => (
        <li key={t.ticker + t.action}>
          <button onClick={() => onOpen?.(t)} disabled={!onOpen} className="row-btn px-4 py-3.5">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0"><div className="text-[15px] font-semibold text-ink-100">{t.ticker}</div><div className="t-small truncate">{t.name}</div></div>
              <div className="shrink-0 text-right"><ActionPill action={t.action} quiet={quiet} />
                <div className="t-small mt-1">{t.instrument === "shares" ? `Stock at ${money(t.stock_price)}` : t.contract.replace(`${t.ticker} `, "")}</div><Traded t={t} /></div>
            </div>
            <div className="mt-3 grid grid-cols-3 gap-2">
              <div><div className="t-label">Buy at</div><div className="num mt-1 text-[15px] font-semibold text-ink-100">{money(t.buy_at)}</div></div>
              <div><div className="t-label">Sell at</div><div className="num mt-1 text-[15px] font-semibold text-up">{money(t.sell_at)}</div></div>
              <div><div className="t-label">Stop loss</div><div className="num mt-1 text-[15px] font-semibold text-down">{money(t.stop_at)}</div></div>
            </div>
            <div className="t-small mt-2">Exit by {exitLabel(t)} · risk {whole(t.risk)} to make {whole(t.reward)} {t.per > 1 ? "per contract" : "per share"}</div>
          </button>
        </li>))}
    </ul>
    <div className="hidden overflow-x-auto md:block">
      <table className="w-full min-w-[860px] border-collapse text-left">
        <thead>
          <tr className="border-b border-ink-700 [&>th]:px-4 [&>th]:py-2.5">
            <th>Idea</th><th>Trade</th><th className="text-right">Buy at (or lower)</th><th className="text-right">Sell at</th>
            <th className="text-right">Stop loss</th><th>Exit by</th><th className="text-right">Risk and reward</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.ticker + t.action} onClick={() => onOpen?.(t)} className={clsx(onOpen && "cursor-pointer hover:bg-ink-800", "border-b border-ink-700 last:border-0 [&>td]:px-4 [&>td]:py-3 [&>td]:align-top")}>
              <td>
                <div className="text-[14px] font-semibold text-ink-100">{t.ticker}</div>
                <div className="t-small max-w-[180px] truncate">{t.name}</div>
                <TopSignal t={t} />
              </td>
              <td>
                <ActionPill action={t.action} quiet={quiet} />
                <div className="t-small mt-1.5 whitespace-nowrap">{t.instrument === "shares" ? `${t.sector === "Index fund" ? "Fund" : "Stock"} at ${money(t.stock_price)}` : t.contract.replace(`${t.ticker} `, "")}</div>
                <Traded t={t} />
              </td>
              <td className="text-right">
                <div className="num text-[14px] font-semibold text-ink-100">{money(t.buy_at)}</div>
                <div className="t-small whitespace-nowrap">{t.per > 1 ? `${whole(t.buy_at * t.per)} a contract` : "a share"}</div>
              </td>
              <td className="text-right">
                <div className="num text-[14px] font-semibold text-up">{money(t.sell_at)}</div>
                <div className="t-small">{signed(t.sell_at / t.buy_at - 1)}</div>
              </td>
              <td className="text-right">
                <div className="num text-[14px] font-semibold text-down">{money(t.stop_at)}</div>
                <div className="t-small">{signed(t.stop_at / t.buy_at - 1)}</div>
              </td>
              <td className="whitespace-nowrap text-[13.5px] text-ink-100">{exitLabel(t)}</td>
              <td className="text-right">
                <div className="num whitespace-nowrap text-[13.5px] text-ink-100">risk {whole(t.risk)} · make {whole(t.reward)}</div>
                <div className="t-small whitespace-nowrap">{t.per > 1 ? "per contract" : "per share"} · {t.reward_to_risk.toFixed(1)} to 1</div>
              </td>
            </tr>))}
        </tbody>
      </table>
    </div>
    </>
  );
}
