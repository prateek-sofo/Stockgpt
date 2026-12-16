export interface Headline { time: string; headline: string; source: string; sentiment: number; event: string }
export interface Why { factor: string; key: string; value: number; contribution: number }
export interface TraitModel { trait: number; market_beta: number; gamma: number; effective: number; evidence: number }

export interface Ticket {
  ticker: string; name: string; sector: string; kind: "option" | "stock"; direction: "UP" | "DOWN"; side: string;
  prob: number; mu_z: number; exp_move_pct: number; premarket_gap: number; ref_price: number; iv: number;
  earnings_today: boolean; days_to_earn: number; why: Why[]; headlines: Headline[];
  ticker_model: Record<string, TraitModel>; liquidity: { adv: number; opt_vol: number; spread: number };
  qualifies: boolean; plan: string;
  contract?: string; strike?: number; expiry?: string; premium?: number; contracts?: number; max_loss?: number;
  ev?: number; ev_raw?: number; p_profit?: number; risk_frac?: number; shares?: number; notional?: number; exp_ret?: number;
  outcome?: { stock_move: number; option_ret?: number; stock_ret?: number; correct: boolean };
}

export interface Straddle {
  ticker: string; name: string; sector: string; implied_move: number; hist_move: number | null;
  edge_ratio: number | null; signal: string; iv: number; premium: number; headlines: Headline[];
}

export interface World {
  politics_risk: number | null; policy_uncertainty_z: number | null; geopolitical_risk_z: number | null;
  geopolitical_threats_z: number | null; vix: number | null; vix_chg: number | null; curve_10_2: number | null;
  hy_spread: number | null; hy_spread_chg5: number | null; dgs10_chg5: number | null; spx_ret1: number | null;
  dxy_ret1: number | null; oil_ret1: number | null; gold_ret1: number | null;
}
export interface AblationRow { target?: string; step: string; ic?: number; ic_t?: number; spread_bps?: number; hit_top?: number; added?: number; note?: string; top_new?: string[] }
export interface Ablation { split: string; results: AblationRow[]; market_model?: { features: number; gbm: { hit: number; base_up_rate: number; sharpe: number; days: number }; ridge: { hit: number; sharpe: number } } }
export interface Idea {
  ticker: string; name: string; sector: string; action: "BUY" | "SHORT"; strength: "Strong" | "Solid" | "Moderate";
  score: number; score_pct: number; exp_move_pct: number; premarket_gap: number | null; ref_price: number;
  earnings_today: boolean; days_to_earn: number; shares: number; notional: number; plan: string;
  why: { label: string; key: string; helps: boolean; share: number }[]; headlines: Headline[];
  option?: { contract: string; premium: number; ev: number; p_profit: number; worth_it: boolean; contracts: number };
  outcome?: { stock_move: number; rel_move: number; correct: boolean; trade_ret: number }; beta?: number | null;
}
export interface DataUsed { source: string; what: string; through: string | null; status: "ok" | "missing" | "stale" | "estimated" | "partial" | "context"; note: string }
export interface Brief {
  revised_after_open?: { longs: string[]; shorts: string[]; beta_long: number | null; beta_short: number | null; reason: string;
    live_check?: { time: string; on_track: number; scored: number; long_move: number; short_move: number; spy: number | null } };
  data_used?: DataUsed[];
  week?: WeekAhead | null;
  world?: World; longs?: Idea[]; shorts?: Idea[]; book?: { per_position: number; positions: number; beta_long?: number | null; beta_short?: number | null; beta_neutral?: boolean };
  scan_date: string; generated_for: string; made_at?: string; option_expiry?: string; equity: number; universe_size: number; scanned: number;
  market: { premarket_gap: number; news_items: number; regime_vol: number; cal_slope: number };
  options: Ticket[]; stocks: Ticket[]; straddles: Straddle[];
  thresholds: { min_prob: number; min_ev: number }; qualified: { options: number; stocks: number };
  sectors: { sector: string; score: number; news: number; n: number }[];
  movers: { ticker: string; name: string; gap: number; gap_z: number; news: number; sentiment: number; prob_up: number }[];
}

export interface Stats {
  start: number; end: number; total_return: number; cagr: number; sharpe: number; sortino: number; max_drawdown: number;
  vol_annual: number; best_day: number; worst_day: number; days: number; trades?: number; win_rate?: number;
  avg_win?: number; avg_loss?: number; profit_factor?: number; monthly: { year: number; month: number; ret: number }[];
  robustness?: Robustness;
}

export interface Scenario {
  scale: number; p_target: number; p_double: number; p_loss: number; p_ruin: number; p_dd50: number;
  median_end: number; p5_end: number; p95_end: number;
  fan: { day: number; p5: number; p25: number; p50: number; p75: number; p95: number }[];
}
export interface MonteCarlo {
  start: number; target: number; days: number; required_daily: number; hist_mean_daily: number;
  hist_median_daily: number; scenarios: Scenario[];
}

export interface Trade {
  date: string; ticker: string; side: string; strategy: string; conf: number | null; ev: number; strike: number | null;
  entry: number; ret: number; risk_frac: number; pnl: number; stock_move: number | null; hit: number; earnings: number;
  implied_move?: number; hist_move?: number;
}

export interface LongtermBT {
  curve: { date: string; top: number; universe: number; ret_top: number; ret_univ: number; n: number }[];
  stats: { periods: number; cagr_top: number; cagr_universe: number; excess_annual: number; info_ratio: number; hit_rate: number };
}

export interface Backtest {
  period: { start: string; end: string; days: number };
  strategies: Record<string, Stats>;
  curve: { date: string; options: number; stock: number; straddle: number; swing?: number; n: number }[];
  signal: {
    ic: { ic_mean: number; ic_ir: number; hit_rate_all: number; hit_rate_conf60: number | null; auc: number };
    calibration: { pred: number; actual: number; n: number; ret: number }[];
    deciles: { decile: number; ret_bps: number; up_rate: number; n: number }[];
  };
  montecarlo: Record<string, MonteCarlo>;
  longterm: LongtermBT;
  model: { cal_slope: number; importances: { feature: string; importance: number }[]; coefficients: Record<string, number>; features: number };
  ticker_ic: { best: { ticker: string; ic: number }[]; worst: { ticker: string; ic: number }[]; dist: number[]; edges: number[] };
  trades: Trade[]; costs: Record<string, number>; risk: Record<string, number>;
  data_notes?: { level: "warn" | "info"; text: string }[];
  holds?: { version: string; trained_through: string; holds: { days: number; ic: number; t: number; top_beat: number; bottom_beat: number; any_beat: number;
    top_excess: number; top_excess_net: number; start: string; end: string; years: { year: number; ic: number; top_excess: number }[] }[] } | null;
}

export interface UniverseRow {
  ticker: string; name: string; sector: string; liquid: boolean; price: number; chg: number; rv20: number; iv30: number;
  adv: number; opt_vol: number; spread: number; days_to_earn: number; news_drift: number | null;
  gap_follow: number | null; ic: number | null; hit: number | null; spark: number[];
}

export interface TickerProfile {
  ticker: string; name: string; sector: string; market_cap: number; liquid: boolean;
  prices: { d: string; o: number; h: number; l: number; c: number; s: number; n: number; e: number }[];
  news: { t: string; h: string; s: number; m: number; e: string; src: string; d: string; on: boolean }[];
  traits: Record<string, number | string>[];
  earnings: { d: string; implied: number; actual: number; signed: number; surprise: number | null }[];
  performance: {
    days?: number; ic?: number; hit_all?: number; hit_conf?: number | null; n_conf?: number; signal_ret_bps?: number;
    trades?: Record<string, { n: number; win: number; pnl: number }>; recent_trades?: Trade[];
  };
  model: Record<string, TraitModel>;
  accuracy?: AccuracyDetail | null;
  stats: {
    rv20: number; iv30: number | null; iv_rank: number | null; adv: number; opt_vol: number; spread: number | null;
    days_to_earn: number; hist_earn_move: number | null;
  };
}

export interface Meta {
  source: string; generated_at: string; data_start: string; data_end: string; tickers: number; news: number;
  universe: number; features: number; runtime_sec: number; config: Record<string, Record<string, number>>;
}

export interface Longterm {
  ranking: { ticker: string; name: string; sector: string; score: number; drivers: { label: string; z: number }[] }[];
  backtest: LongtermBT;
}

export interface AccuracyRow {
  ticker: string; name?: string; sector?: string; kind: string; days: number; liquid_share: number; rel_accuracy: number; z: number;
  up_accuracy: number; up_rate: number; strong_n: number; strong_accuracy: number | null; strong_bps: number | null;
  signal_bps: number; ic: number; acc_5d?: number; z_5d?: number; signal_5d_bps?: number; n_5d?: number;
}
export interface AccuracyDetail extends Omit<AccuracyRow, "ticker" | "kind"> {
  by_year: { year: number; accuracy: number; n: number; bps: number }[];
  curve: { d: string; signal: number; stock: number }[];
  rolling: { d: string; acc: number }[];
}
export interface FundHorizon {
  n: number; accuracy: number; up_rate: number; best_naive: number; edge_vs_naive: number; z_vs_naive: number;
  conf_n: number; conf_accuracy: number | null; signal_ann: number; buyhold_ann: number; signal_sharpe: number;
  buyhold_sharpe: number; by_year: Record<string, number>; curve: { d: string; signal: number; buyhold: number }[];
}
export interface IndexFund { ticker: string; name: string; kind: string; h1: FundHorizon; h5: FundHorizon; latest: { date: string; p_up_1d: number; p_up_5d: number } }
export interface AccuracyData {
  summary: { stocks: number; median_accuracy: number; mean_accuracy: number; liquid_median_accuracy: number; strong_median_accuracy: number;
    above_55: number; below_45: number; significant_good: number; significant_bad: number; expected_by_chance: number; hist: number[]; hist_edges: number[] };
  stocks: AccuracyRow[]; index: { period: { start: string; end: string }; funds: IndexFund[]; method: string } | null;
  period: { start: string; end: string };
}
export interface ResearchVariant { variant: string; hold_days: number; note: string; ic: number; ic_t: number; spread_bps: number; gross_bps_day: number; net_bps_day: number; net_ann: number; sharpe: number; hit_long: number; hit_short: number; by_year: Record<string, number>; days: number }
export interface Research { split: string; purge_sessions: number; train_rows: number; test_rows: number; cost_bps_round_trip: number; book: string; variants: ResearchVariant[]; top_features_5d: { feature: string; importance: number; research: boolean }[] }
export interface Robustness { sharpe: number; psr: number | null; dsr: number | null; sharpe_needed?: number; trials: number }

export type Tone = "good" | "bad" | "watch" | "info" | "";
export interface MacroPoint { text: string; value: string; as_of: string }
export interface Market {
  as_of: string; news_through: string | null; filings_through: string | null;
  macro: { verdict: string; line: string; note: string; as_of: string; bull: MacroPoint[]; risks: MacroPoint[]; neutral: MacroPoint[];
    headlines: { topic: string; headline: string; source: string; url: string; time: string; tone: Tone }[] };
  filings: { date: string; total: number; companies: number; by_tone: Record<string, number>;
    important: { ticker: string; name: string; title: string; why: string; tone: Tone; form: string; url: string }[] } | null;
  movers: { up: Mover[]; down: Mover[] };
  counts: { listed: number; priced: number; modelled: number; with_filings: number; with_news: number; by_exchange: Record<string, number> };
}
export interface Mover { ticker: string; name: string; chg: number; price: number; line: string }
export interface AllData { cols: string[]; rows: (string | number | null)[][]; as_of: string }
export interface Light {
  ticker: string; name: string; exchange: string; sector: string; price: number | null; as_of: string | null;
  chg: { d1: number | null; w1: number | null; m1: number | null; m3: number | null; y1: number | null };
  hi52: number | null; lo52: number | null; closes: (number | null)[];
  summary: { line: string; points: { tone: Tone; text: string }[] }; modelled: boolean;
  model: { action?: "BUY" | "SHORT"; strength?: string; accuracy?: number; days?: number; pct?: number; lean?: "up" | "down" | "neutral"; tested?: boolean; of?: number } | null;
  filings: { d: string; title: string; why: string; tone: Tone; form: string; url: string; imp: number }[];
  news: { t: string; h: string; src: string; url: string; tone: Tone }[];
}

export interface LiveQuote { ticker: string; price: number | null; prev_close: number | null; open: number | null; high: number | null; low: number | null;
  volume: number | null; state: "pre" | "open" | "closed"; time: string | null; opens_at?: string | null; closes_at?: string | null;
  chg_day: number | null; chg_open: number | null }
export interface LiveOption { contract: string; strike: number; expiry: string; right: "C" | "P"; bid: number | null; ask: number | null; mid: number | null;
  last: number | null; iv: number | null; volume: number; open_interest: number; spread_pct: number | null; last_trade: string | null; spot: number | null;
  time: string; suggested: boolean; cost: number | null }
export interface LiveBoard { as_of: string; scan_date: string; state: "pre" | "open" | "closed" | null; market: Partial<LiveQuote>;
  rows: { ticker: string; action: "BUY" | "SHORT"; quote: LiveQuote | null; rel_open: number | null; on_track: boolean | null; option: LiveOption | null }[];
  on_track: number; scored: number; book: number | null; source: string }
export interface ChainRow { contract: string; strike: number; bid: number | null; ask: number | null; mid: number | null; last: number | null; iv: number | null;
  volume: number; open_interest: number; spread_pct: number | null; in_the_money: boolean }
export interface OptionChain { ticker: string; expiry: string; expiries: string[]; spot: number | null; time: string; calls: ChainRow[]; puts: ChainRow[] }
export interface DayResult { ideas: number; right: number; hit_rate: number | null; long_move: number | null; short_move: number | null; spread: number | null;
  market_move: number; spy_move: number | null; pnl: number; ret_on_equity: number | null; settled_at: string }
export interface JournalIdea { ticker: string; name: string; sector: string; action: "BUY" | "SHORT"; strength: string; exp_move_pct: number; ref_price: number;
  shares: number; notional: number; why: { label: string; helps: boolean }[];
  outcome?: { open: number; close: number; stock_move: number; rel_move: number; correct: boolean; trade_ret: number; pnl: number } | null;
  option_outcome?: { contract: string; bought_at: number; sold_at: number; ret: number; from_time: string; to_time: string } }
export interface JournalDay { date: string; issued_at: string; status: "open" | "settled"; frozen: boolean; revised: string[]; ideas: JournalIdea[];
  result: DayResult | null; equity: number; captures: { time: string; state: string; spy: number | null;
    quotes: Record<string, { price: number | null; chg_open: number | null; option: Partial<LiveOption> | null }> }[] }
export interface JournalIndex { days: { date: string; issued_at: string; status: "open" | "settled"; ideas: number; result: DayResult | null; captures: number }[];
  tally: { days: number; ideas: number; right: number; hit_rate: number | null; pnl: number; total_return: number; since: string | null };
  curve: { date: string; equity: number; hit_rate: number | null }[]; generated_at: string }

export interface GapArm { label: string; days: number; trades: number; right: number; gross: number | null; net: number | null; from_open: number | null; t: number | null; up_days: number; pnl: number }
export interface GapTrade { ticker: string; action: "BUY" | "SHORT"; gap: number; entry: number; exit: number; gross: number; net: number; right: boolean }
export interface GapResult { n: number; right: number; gross: number; net: number; pnl: number; trades: GapTrade[] }
export interface GapTest { version: string; rules: { side: number; entry: string; cost: number; position: number }; early: number; enough: number;
  state: "early" | "open" | "passed" | "failed"; verdict: string; arms: Record<"gap" | "score", GapArm>; waiting: string[];
  days: { date: string; market: number; frozen_at: string; arms: Record<"gap" | "score", GapResult> }[];
  replay: { start: string; end: string; arms: Record<"gap" | "score", GapArm> } | null; generated_at: string }

export interface Alert { id: string; ticker: string; name: string; headline: string; why: string; tone: Tone; source: string; url: string;
  published_at: string; seen_at: string; lag_s: number; state: string; price: number; chg_day: number | null; chg_open: number | null;
  rules: Partial<Record<"first_move" | "tone" | "model", 1 | -1>>; marks: Partial<Record<"m30" | "m60" | "close", { time: string; price: number; ret: number; rel: number }>>;
  entry?: { kind: "live" | "open"; time: string; price: number; spy: number | null } | null;
  left_out?: "stale" | "mismatch" | "no_entry" | "no_market" | null }
export interface StudyTest { name: string; n: number; mean_bp: number; net_bp: number; t: number; win: number }
export interface Intraday { generated_at: string; started: string; connected: { sofo: boolean; sec: boolean }; interval_s: number;
  max_age_min?: number; skipped?: { stale: number; mismatch: number; repeat?: number };
  scorecard: { alerts: number; median_lag_s: number | null; since?: string | null; left_out?: { stale: number; mismatch: number }; no_entry?: number; no_market?: number; rows: { rule: string; horizon: string; n: number; mean_bp: number; net_bp: number; win: number; t: number | null }[] };
  alerts: Alert[]; study: Record<string, { events: number; period: string[]; tests: StudyTest[] }> | null }

export interface WeekIdea { ticker: string; name: string; sector: string; action: "BUY" | "SHORT"; score: number; score_pct: number;
  exp_rel_move: number; ref_price: number; headlines: { time: string; headline: string; source: string; sentiment: number }[];
  outcome?: { rel_move: number; correct: boolean } }
export interface WeekAhead { buy_on: string; sell_on: string; sessions: number; scored: number; longs: WeekIdea[]; shorts: WeekIdea[]; plan: string }
export interface RunStatus { running: boolean; allowed?: boolean; log: string; mode: string | null; started_at?: string; finished_at?: string | null; ok?: boolean | null }

// ---- high-confidence picks (stockgpt/picks.py) and the stock page (stockgpt/stockview.py) ----
export interface Reason { key: string; label: string; text: string; helps: boolean; weight: number }
export interface Risk { level: "high" | "medium" | "low"; text: string; horizon?: string }
export interface Measured { gained: number | null; beat?: number | null; n: number; worst_year?: number | null; worst_gained?: number | null;
  p10?: number | null; median?: number | null; p90?: number | null }
export interface PickCard { ticker: string; name: string; sector: string; price: number | null; horizon: string; days: number; group: number;
  measured: Measured; typical_move: number | null; reasons: Reason[]; risks: Risk[] }
export interface PickCall { date: string; ticker: string; ret: number; market: number; gained: boolean }
export interface PickWeek { week_of: string; picks: number; right: number; avg_return: number; market: number; calls: PickCall[] }
export interface PickRecord { picks: number; since?: string; through?: string; gained?: number; beat?: number; avg_return?: number; market?: number;
  worst?: number; days_with_picks?: number; by_year?: { year: number; picks: number; gained: number; beat: number; avg_return: number; market: number }[]; recent?: PickWeek[] }
export interface GroupRow extends Measured { group: number; name: string; passes: boolean }
export interface HorizonPicks { label: string; days: number; buy_on?: string; sell_on?: string; passes: boolean; base_rate?: number;
  none_reason: string | null; test?: { gained: number | null; worst_year: number | null; worst_gained: number | null; years: number; n: number };
  groups?: GroupRow[]; picks: PickCard[]; watch: PickCard[]; avoid: PickCard[]; record: PickRecord }
export interface OldTally { calls: number; made_money: number; beat_market: number; buys_up: number | null; buy_avg: number | null; shorts_down?: number | null; short_avg: number | null; market: number }
export interface OldMethod { from_date: string; to_date: string; week: OldTally; year: OldTally; year_sessions: number;
  days: ({ date: string } & OldTally)[]; down_days: (OldTally & { sessions: number }) | null;
  calls: { date: string; ticker: string; side: "BUY" | "SHORT"; move: number; market: number; made_money: boolean }[] }
export interface Lesson { found: string; number: string; change: string }
export type HKey = "week" | "quarter" | "year";
export interface Picks { for_date: string; made_at: string; scanned: number; target_hit: number; floor_year?: number;
  market: { state: "rising" | "falling" | "mixed" | "unknown"; line: string };
  horizons: Partial<Record<HKey, HorizonPicks>>; old_method?: OldMethod; lessons?: Lesson[] }

export interface HorizonView { label: string; horizon: string; measured: Measured; base_rate: number; pick: boolean; passes: boolean; reasons: Reason[]; risks: Risk[] }
export interface StockView { ticker: string; as_of: string; liquid: boolean; beta: number | null; daily_move: number | null; group?: number; group_name?: string;
  week?: HorizonView; quarter?: HorizonView; year?: HorizonView }
export interface Read { tone: Tone; lines: string[]; note: string }
export interface AnalystData { count: number; buy: number | null; hold: number | null; sell: number | null; buy_share: number | null; consensus: string | null;
  target_mean: number | null; target_high: number | null; target_low: number | null; price: number | null; upside: number | null;
  trend: { period: string; buy: number; hold: number; sell: number }[];
  changes: { date: string | null; firm: string; to: string; was: string; action: string; target: number | null; target_was: number | null }[] }
export interface InsiderData { months: number; buys: number; sells: number; buyers: number; sellers: number; buy_value: number; sell_value: number;
  trades: { date: string; name: string; role: string; kind: "buy" | "sell" | "award" | "exercise" | "gift" | "other"; shares: number | null; value: number | null; text: string }[] }
export interface HolderData { institutions_pct: number | null; insiders_pct: number | null;
  top: { name: string; notable: string | null; pct_held: number | null; change: number | null; value: number | null; as_of: string | null }[] }
export interface StockPage { ticker: string; verdict: { label: string; tone: Tone; line: string }; view: StockView | null; risks: Risk[];
  analysts: { data: AnalystData | null; read: Read | null }; insiders: { data: InsiderData | null; read: Read | null };
  holders: { data: HolderData | null; read: Read | null }; facts: { label: string; value: string; text: string; tone: Tone }[];
  about: string | null; street_as_of: string | null; street_source: string | null }

// ---- trade tickets (stockgpt.trades) ----
export type StrategyKey = "index_up" | "index_down" | "day" | "swing" | "puts" | "position" | "leaps" | "shares";
export type Confidence = "high" | "medium" | "failed";
export interface TradeRecord { n: number; avg: number; win: number; median: number; p10: number; p90: number; target_hit: number; stop_hit: number;
  held: number; years: number; up_years: number }
export interface TradeTally extends TradeRecord { worst: number; timed_out: number; first_half: number | null; second_half: number | null;
  first_years: number[]; second_years: number[]; worst_year: number | null; worst_year_avg: number | null;
  by_year: { year: number; n: number; avg: number; win: number }[] }
export interface TradeTicket { strategy: StrategyKey; ticker: string; name: string; sector: string; group: number | null; stock_price: number;
  buy_on: string; exit_by: string; action: "Buy call" | "Buy put" | "Buy shares"; instrument: "call" | "put" | "shares"; contract: string;
  strike?: number; expiry?: string; unit: "contract" | "share"; per: number; buy_at: number; sell_at: number; stop_at: number;
  target_pct: number; stop_pct: number; reward_to_risk: number; stock_target: number | null; stock_stop: number | null; breakeven?: number;
  implied_vol?: number; volume?: number; open_interest?: number; spread_pct?: number | null; checked_at?: string; sessions_left?: number; risk: number; reward: number; max_loss: number; source: string;
  confidence: Confidence; record: TradeRecord; signals?: Signal[] }
export interface Signal { kind: "insider" | "analyst" | "holder" | "news" | "earnings"; tone: "good" | "bad" | "watch"; text: string; date: string | null; strong: boolean }
export interface StrategyView { key: StrategyKey; label: string; hold: string; days: number; kind: "option" | "shares"; what: string; modelled: boolean;
  rule: { target: number; stop: number; unit: string }; passes: boolean; confidence: Confidence; why_not: string | null;
  condition: { active: boolean; threshold: number; now: number | null; days: number; share_of_days: number; text: string; waiting?: string } | null;
  way?: "up" | "down" | "both"; skipped?: { ticker: string; name: string; action: string; why: string }[];
  flow: { per_week: number; avg_open: number; max_open: number } | null;
  record: TradeTally; no_stop: TradeRecord; no_exit: TradeRecord; sides: { calls: TradeRecord; puts: TradeRecord } | null;
  groups: (TradeRecord & { group: number; name: string; passes: boolean; worst_year: number | null; worst_year_avg: number | null })[];
  tested: { target: number | null; stop: number | null; n: number; avg: number; win: number; p10: number; target_hit: number; stop_hit: number;
    first_half: number | null; second_half: number | null; up_years: number; years: number; chosen: boolean }[];
  since: string | null; through: string | null; ideas: TradeTicket[]; watch: TradeTicket[];
  recent: { date: string; ticker: string; result: number; how: string; sessions: number }[] }
export interface Trades { for_date: string; made_at: string; market: { state?: string; line?: string };
  assumptions: { iv_ratio: number; iv_note: string; option_cost: number; stock_cost: number; rate: number; requirement: string; contracts?: string; top_n?: number };
  strategies: StrategyView[]; income?: IncomeRow[] }
export interface IncomeRow { key: StrategyKey; label: string; hold: string; kind: string; confidence: Confidence; modelled: boolean; stake_per_dollar: number;
  capital_avg_per_dollar: number; capital_max_per_dollar: number; trades_per_week: number; avg_open: number; max_open: number; win: number; avg: number; p10: number;
  held: number; up_years: number; years: number; worst_year: number | null; worst_year_per_dollar: number | null; condition: string | null }
export interface PaperNote { role?: string; level: "info" | "warn" | "good"; text: string; ticker?: string }
export interface PaperPosition { id: number; strategy: StrategyKey; label: string; ticker: string; contract: string; instrument: string; qty: number; per: number;
  entry_date: string; entry_price: number; entry_source: string; cost: number; target: number; stop: number; exit_by: string;
  last_price: number | null; last_source: string; value: number; pnl: number; ret: number }
export interface PaperClosed extends PaperPosition { exit_time: string; exit_price: number; reason: string }
export interface PaperAccount { started: boolean; start_cash: number; started_at: string; marked_at: string | null; equity: number; cash: number; pnl: number; ret: number;
  spy_ret: number | null; realised: number; open_pnl: number; closed_n: number; wins: number; roles: Record<string, string>;
  by_strategy: Record<string, { open: number; invested: number; open_pnl: number; closed: number; realised: number; wins: number; share: number }>;
  positions: PaperPosition[]; closed: PaperClosed[]; notes: PaperNote[];
  weeks: { week_of: string; through: string; start: number; end: number; pnl: number; ret: number; spy_ret: number | null; closed: number; realised: number; wins: number }[];
  curve: { date: string; equity: number }[]; events: { time: string; kind: "buy" | "sell" | "skip" | "adjust"; role: string; text: string; ai?: boolean }[];
  desk_on: boolean; desk?: DeskMeeting | null; meetings?: { time: string; actions: number; cost_usd: number | null; summary: string | null; failed: boolean }[];
  desk_score?: { decisions: number; settled: number; effect: number; helped: number; spent_usd: number;
    rows: { kind: "close" | "stop" | "skip"; contract: string; ticker: string; when: string; reason: string; desk_price: number; rule_price: number; settled: boolean; rule_exit: string | null; effect: number }[] } }
export interface DeskAction { action: string; ticker: string; strategy: string | null; position_id: number | null; new_stop: number | null; reason: string; confidence: string; contract?: string; refused?: string }
export interface DeskMeeting { time: string; model: string | null; summary: string | null; week: string | null; cost_usd: number | null; errors: Record<string, string>;
  reports: Record<string, { view: string; points: PaperNote[]; proposals: DeskAction[] }>;
  actions: DeskAction[]; refused: DeskAction[]; rejected: { ticker: string; action: string; proposed_by: string; why_not: string }[] }
export interface PlanRow { strategy: StrategyKey; label: string; hold: string; confidence: Confidence; status: "trade" | "watch" | "none";
  action: string; ticket: TradeTicket | null; record: TradeRecord | null; reason: string }
export interface StockPlan { ticker: string; as_of: string; price: number | null; daily_move: number | null; group: number; liquid: boolean; plans: PlanRow[];
  signals?: Signal[]; signals_checked?: string | null }
export interface PlanIndex { for_date: string; strategies: { key: StrategyKey; label: string; hold: string }[];
  rows: ({ t: string; n: string; s: string; p: number | null; g: number } & Partial<Record<StrategyKey, string>>)[] }
