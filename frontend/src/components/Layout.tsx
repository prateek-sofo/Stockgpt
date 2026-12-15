import clsx from "clsx";
import { Activity, BarChart3, Calculator, CalendarCheck, ChevronDown, ClipboardList, Database, FlaskConical, Wallet, Globe2, Grid3x3, LineChart, List, Menu, Moon, Search, ShieldCheck, Sun, Sunrise, Telescope, GraduationCap } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { STATIC, useApi } from "../lib/api";
import type { Meta, Trades } from "../lib/types";

// The rail follows how a trader works: today's orders, every stock against every time frame, and the
// test behind the tickets. The research underneath is still here, under "Research", which starts closed.
type Item = { to: string; label: string; icon: typeof Activity };
const MAIN: Item[] = [
  { to: "/", label: "Trade desk", icon: ClipboardList },
  { to: "/ideas", label: "All ideas", icon: Grid3x3 },
  { to: "/fund", label: "Live test", icon: FlaskConical },
  { to: "/income", label: "Income plan", icon: Wallet },
  { to: "/track", label: "Track record", icon: ShieldCheck },
  { to: "/market", label: "Market mood", icon: Globe2 },
  { to: "/news", label: "News", icon: Activity },
];
const ADVANCED: Item[] = [
  { to: "/picks", label: "Long-term picks", icon: Sunrise },
  { to: "/stocks", label: "All stocks", icon: List },
  { to: "/desk", label: "Daily model", icon: LineChart },
  { to: "/record", label: "Daily model record", icon: CalendarCheck },
  { to: "/performance", label: "Backtest", icon: BarChart3 },
  { to: "/learning", label: "Learning loop", icon: GraduationCap },
  { to: "/longterm", label: "Fundamentals rank", icon: Telescope },
  { to: "/planner", label: "Planner", icon: Calculator },
  { to: "/data", label: "Data", icon: Database },
];

function useTheme() {
  const system = () => (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const [theme, setTheme] = useState<string>(() => document.documentElement.getAttribute("data-theme") ?? system());
  useEffect(() => {
    // the host page may set data-theme itself; follow it
    const obs = new MutationObserver(() => {
      const t = document.documentElement.getAttribute("data-theme");
      if (t) setTheme(t);
    });
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => obs.disconnect();
  }, []);
  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    setTheme(next);
  };
  return { theme, toggle };
}

function RailLink({ to, label, icon: Icon }: Item) {
  return (
    <NavLink to={to} end={to === "/"}
      className={({ isActive }) => clsx("flex items-center gap-2.5 rounded-[6px] px-2 py-1.5 text-[13.5px] font-medium transition-colors",
        isActive ? "bg-ink-850 font-semibold text-ink-100" : "text-ink-200 hover:bg-ink-800 hover:text-ink-100")}>
      <Icon className="h-4 w-4 text-ink-400" strokeWidth={1.75} />{label}
    </NavLink>
  );
}

export default function Layout() {
  const { data: meta } = useApi<Meta>("meta");
  const { data: trades } = useApi<Trades>("trades");
  const mood = trades?.market?.state;
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  const loc = useLocation();
  const [adv, setAdv] = useState(() => ADVANCED.some((i) => window.location.pathname.startsWith(i.to)));
  const { theme, toggle } = useTheme();
  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); document.getElementById("ticker-search")?.focus(); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  return (
    <div className="flex min-h-full">
      <aside className={clsx("fixed inset-y-0 left-0 z-40 w-[232px] shrink-0 flex-col border-r border-ink-700 bg-ink-900 px-3 py-3 md:sticky md:top-0 md:flex md:h-screen",
        open ? "flex" : "hidden")}>
        <NavLink to="/" className="mb-3 flex items-center gap-2 px-2 py-1.5">
          <span className="grid h-6 w-6 place-items-center rounded-[6px] bg-ink-100"><LineChart className="h-3.5 w-3.5 text-ink-950" strokeWidth={2.5} /></span>
          <span className="font-[family-name:var(--font-display)] text-[15px] font-semibold tracking-tight text-ink-100">StockGPT</span>
        </NavLink>
        <nav className="flex-1 overflow-y-auto">
          {MAIN.map((it) => <RailLink key={it.to} {...it} />)}
          <button onClick={() => setAdv(!adv)} className="t-rail mt-4 flex w-full items-center justify-between px-2 pb-1.5 hover:text-ink-100" aria-expanded={adv}>
            Research<ChevronDown className={clsx("h-3.5 w-3.5 transition-transform", adv && "rotate-180")} />
          </button>
          {adv && ADVANCED.map((it) => <RailLink key={it.to} {...it} />)}
        </nav>
        <div className="border-t border-ink-700 px-2 pt-3">
          {meta && (<>
            <div className="flex items-center gap-2 text-[12.5px] font-medium text-ink-100">
              <span className={clsx("h-1.5 w-1.5 rounded-full", meta.source === "synthetic" ? "bg-amber" : "bg-up")} />
              {meta.source === "synthetic" ? "Demo market" : "Real data"}
            </div>
            <div className="t-small mt-1">Prices through {new Date(meta.data_end + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" })} · {meta.tickers.toLocaleString()} stocks modelled, {meta.universe} tradable</div>
          </>)}
          {STATIC && <div className="t-small mt-1.5">This is a saved copy. It does not update on its own.</div>}
        </div>
      </aside>
      {open && <button className="fixed inset-0 z-30 bg-black/30 md:hidden" aria-label="Close menu" onClick={() => setOpen(false)} />}

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex h-[52px] items-center gap-3 border-b border-ink-700 bg-ink-900/95 px-4 backdrop-blur md:px-8">
          <button className="rounded-[6px] p-1.5 text-ink-300 hover:bg-ink-800 md:hidden" aria-label="Open menu" onClick={() => setOpen(true)}><Menu className="h-4 w-4" /></button>
          <form onSubmit={(e) => { e.preventDefault(); if (q.trim()) nav(`/t/${q.trim().toUpperCase()}`); setQ(""); }}
            className="flex h-[30px] w-full max-w-[300px] items-center gap-2 rounded-[6px] bg-ink-850 px-2.5 focus-within:outline focus-within:outline-2 focus-within:outline-accent">
            <Search className="h-3.5 w-3.5 text-ink-400" />
            <input id="ticker-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Look up a stock, e.g. AAPL" aria-label="Look up a stock by its ticker"
              className="w-full bg-transparent text-[13px] text-ink-100 outline-none placeholder:text-ink-400" />
            <kbd className="num hidden text-[11px] text-ink-400 sm:block">⌘K</kbd>
          </form>
          {mood && mood !== "unknown" && (
            <NavLink to="/market" title={trades?.market?.line} className={clsx("chip ml-auto hidden sm:inline-flex", mood === "falling" ? "bg-down/10 text-down" : mood === "rising" ? "bg-up/10 text-up" : "bg-amber/10 text-amber")}>
              <span className={clsx("h-1.5 w-1.5 rounded-full", mood === "falling" ? "bg-down" : mood === "rising" ? "bg-up" : "bg-amber")} />Market is {mood}
            </NavLink>)}
          <span className={clsx("hidden text-[12.5px] text-ink-400 lg:block", !(mood && mood !== "unknown") && "ml-auto")}>Research tool, not investment advice</span>
          <button onClick={toggle} aria-label="Switch light or dark theme" title="Switch theme"
            className={clsx("rounded-[6px] p-1.5 text-ink-300 hover:bg-ink-800 hover:text-ink-100", !(mood && mood !== "unknown") && "ml-auto lg:ml-0")}>
            {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </header>
        <main className="mx-auto max-w-[1180px] px-4 py-7 md:px-8">
          <Outlet />
          <footer className="t-small mt-12 border-t border-ink-700 pt-4">
            Research, not personal investment advice. Stocks can fall, and options can lose their full cost. Every figure on this site comes from a stored price, filing or report and carries its date.
          </footer>
        </main>
      </div>
    </div>
  );
}
