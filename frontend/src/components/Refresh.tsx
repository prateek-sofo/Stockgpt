import clsx from "clsx";
import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { clearCache, STATIC } from "../lib/api";
import type { RunStatus } from "../lib/types";

/** Pull the latest prices and Sofo World news, refit the model and rescan (infra/aws/daily.sh scan).
 *  After the 4 pm ET close the new picks are for the next session. Takes about 20-40 minutes. */
export function RefreshButton({ onDone }: { onDone: () => void }) {
  const [st, setSt] = useState<RunStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const poll = () => fetch("/api/run").then((r) => r.json()).then((s: RunStatus) => setSt(s)).catch(() => {});
  useEffect(() => { if (!STATIC) poll(); }, []);
  useEffect(() => {
    if (!st?.running) return;
    const id = setInterval(async () => {
      const s: RunStatus = await fetch("/api/run").then((r) => r.json()).catch(() => st);
      setSt(s);
      if (!s.running) { clearCache(); onDone(); }
    }, 10000);
    return () => clearInterval(id);
  }, [st?.running]);
  if (STATIC || !st?.allowed) return null;      // only people allowed to start a refresh see the button
  const start = async () => {
    setErr(null);
    const r = await fetch("/api/run?mode=scan", { method: "POST", headers: { "X-StockGPT": "refresh" } });
    if (!r.ok) { setErr(`could not start (${r.status})`); return; }
    poll();
  };
  const mins = st?.started_at ? Math.max(0, Math.round((Date.now() - new Date(st.started_at).getTime()) / 60000)) : 0;
  const lastLine = (st?.log ?? "").trim().split("\n").pop() ?? "";
  return (
    <div className="flex flex-col items-end gap-1">
      <button onClick={start} disabled={!!st?.running}
        className={clsx("inline-flex items-center gap-2 rounded-md border border-ink-600 px-3 py-1.5 text-[13px] font-medium",
          st?.running ? "cursor-wait text-ink-400" : "text-ink-100 hover:border-accent hover:text-accent")}>
        <RefreshCw className={clsx("h-3.5 w-3.5", st?.running && "animate-spin")} />
        {st?.running ? `Refreshing… ${mins} min` : "Refresh now"}
      </button>
      <span className="t-small max-w-[46ch] truncate text-right">
        {err ?? (st?.running ? lastLine || "starting" :
          st?.finished_at ? `${st.ok ? "Last refresh finished" : "Last refresh failed"} ${new Date(st.finished_at).toLocaleString("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit", month: "short", day: "numeric" })} ET`
          : "Takes 20 to 40 minutes")}
      </span>
    </div>
  );
}
