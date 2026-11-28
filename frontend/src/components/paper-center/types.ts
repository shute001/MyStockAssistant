export type AccountMode = 'SHORT_TERM' | 'MID_TERM' | 'LONG_TERM' | 'ETF_DCA';
export type EquityAccountMode = 'SHORT_TERM' | 'MID_TERM' | 'LONG_TERM';

export const ACCOUNT_MODE_ORDER: AccountMode[] = [
  'SHORT_TERM',
  'MID_TERM',
  'LONG_TERM',
  'ETF_DCA',
];

export interface AccountMeta {
  mode: AccountMode;
  emoji: string;
  shortLabel: string;
  label: string;
  evoPillLabel: string;
  defaultCadence: string;
  defaultExitRule: string;
  defaultMacroGate: string;
  defaultCapital: number;
  defaultMaxPositions: number;
  defaultMinSample: number;
  badgeClass: string;
  activeCardClass: string;
  dotClass: string;
}

export const ACCOUNT_META: Record<AccountMode, AccountMeta> = {
  SHORT_TERM: {
    mode: 'SHORT_TERM',
    emoji: '⚡',
    shortLabel: '短线',
    label: '⚡ 短线账本',
    evoPillLabel: '⚡ 短线·周度',
    defaultCadence: '周度进化',
    defaultExitRule: 'SL≤5.5% · 破MA10 · 10日时间止损',
    defaultMacroGate: '熊市休眠(≤20%) / 中性60% / 进攻85%',
    defaultCapital: 100000,
    defaultMaxPositions: 3,
    defaultMinSample: 15,
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    activeCardClass: 'border-amber-500/70 bg-amber-950/25 ring-1 ring-amber-500/40',
    dotClass: 'bg-amber-400',
  },
  MID_TERM: {
    mode: 'MID_TERM',
    emoji: '📈',
    shortLabel: '中线',
    label: '📈 中线账本',
    evoPillLabel: '📈 中线·月度',
    defaultCadence: '月度进化',
    defaultExitRule: 'SL≤7.5% · 破MA20 · 45日波段',
    defaultMacroGate: '防御30% / 中性70% / 进攻85%',
    defaultCapital: 200000,
    defaultMaxPositions: 4,
    defaultMinSample: 10,
    badgeClass: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40',
    activeCardClass: 'border-indigo-500/70 bg-indigo-950/30 ring-1 ring-indigo-500/40',
    dotClass: 'bg-indigo-400',
  },
  LONG_TERM: {
    mode: 'LONG_TERM',
    emoji: '🏛️',
    shortLabel: '长线',
    label: '🏛️ 长线账本',
    evoPillLabel: '🏛️ 长线·季度',
    defaultCadence: '季度体检',
    defaultExitRule: '宽止损12% · 破MA60(-3%) · 250日复检',
    defaultMacroGate: '逆周期防御80% / 中性75% / 进攻60%',
    defaultCapital: 200000,
    defaultMaxPositions: 5,
    defaultMinSample: 6,
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/40',
    activeCardClass: 'border-sky-500/70 bg-sky-950/30 ring-1 ring-sky-500/40',
    dotClass: 'bg-sky-400',
  },
  ETF_DCA: {
    mode: 'ETF_DCA',
    emoji: '🛡️',
    shortLabel: '定投',
    label: '🛡️ 定投账本',
    evoPillLabel: '🛡️ 定投·半年PK',
    defaultCadence: '半年回测PK',
    defaultExitRule: '永久零止损 · 金字塔加码 · 三档分批止盈',
    defaultMacroGate: '3年历史百分位≤55%分批吸筹',
    defaultCapital: 120000,
    defaultMaxPositions: 4,
    defaultMinSample: 0,
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
    activeCardClass: 'border-emerald-500/70 bg-emerald-950/25 ring-1 ring-emerald-500/40',
    dotClass: 'bg-emerald-400',
  },
};

export interface DcaCandidate {
  symbol: string;
  name: string;
  sector: string;
  source: string;
  current_price: number;
  pct_chg: string;
  hist_pct_3y: number;
  weekly_inflection_up: boolean;
  weekly_inflection_note: string;
  ma250?: number | null;
  ma250_diff_pct: number;
  pyramid_multiplier: number;
  recommended_strategy_id: string;
  stage_tag: string;
  dca_score: number;
  is_in_paper_plan: boolean;
  suitable_now: boolean;
}

export interface PaperLog {
  id: number;
  action: 'BUY' | 'SELL';
  trade_date: string;
  price: number;
  shares: number;
  amount: number;
  fee: number;
  tranche_no: number;
  avg_cost_after: number;
  hist_pct?: number | null;
  multiplier?: number;
  return_pct?: number | null;
  net_profit?: number | null;
  reason?: string;
}

export interface PaperPlan {
  id: number;
  symbol: string;
  name: string;
  strategy_id: string;
  status: 'ACTIVE' | 'PAUSED' | 'COMPLETED';
  tp_stage: number;
  stage_label: string;
  total_budget: number;
  base_tranches: number;
  per_installment_amount?: number;
  dca_interval_days: number;
  max_entry_pct: number;
  tp1_pct: number;
  tp2_pct: number;
  current_price: number;
  pct_chg: string;
  current_shares: number;
  avg_cost: number;
  market_value: number;
  total_invested: number;
  unrealized_pnl: number;
  realized_pnl: number;
  total_pnl: number;
  holding_return_pct: number;
  total_return_pct: number;
  xirr_pct?: number | null;
  tranches_bought: number;
  last_buy_date?: string | null;
  tp1_target_price?: number | null;
  tp2_target_price?: number | null;
  created_at: string;
  logs: PaperLog[];
}

export interface StockPaperPositionItem {
  id: number;
  symbol: string;
  name: string;
  account_mode?: AccountMode | string;
  strategy_id?: string;
  strategy_name?: string;
  tier_code?: string;
  macro_regime?: string;
  entry_date?: string;
  entry_price: number;
  current_price?: number;
  shares: number;
  cost_basis?: number;
  market_value?: number;
  unrealized_pnl?: number;
  unrealized_return_pct?: number;
  return_pct?: number;
  stop_loss_price?: number | null;
  target_price?: number | null;
  trailing_high?: number | null;
  trailing_trigger_pct?: number | null;
  trailing_drawdown_pct?: number | null;
  exit_ma_period?: number;
  ma20?: number | null;
  ma_defense_price?: number | null;
  bars_held?: number;
  max_holding_bars?: number;
  mfe_pct?: number | null;
  mae_pct?: number | null;
  status?: string;
}

export interface StockPaperLogItem {
  id: number;
  position_id?: number;
  account_mode?: AccountMode | string;
  symbol: string;
  name: string;
  action: 'BUY' | 'SELL' | string;
  trade_date: string;
  price: number;
  shares: number;
  amount?: number;
  fee?: number;
  strategy_id?: string;
  macro_regime?: string;
  return_pct?: number | null;
  net_profit?: number | null;
  reason?: string;
}

export interface RegimeRow {
  strategy_id: string;
  strategy_name?: string;
  macro_regime: string;
  settled?: number;
  sample_count?: number;
  count?: number;
  total?: number;
  win_rate?: number;
  avg_return_pct?: number;
  expectancy_pct?: number;
  sl_sweep_rate_pct?: number | null;
  avg_mfe_capture_pct?: number | null;
}

export interface ScreenerDcaCandidate {
  id?: number;
  symbol: string;
  name: string;
  strategy_id?: string;
  strategy_name?: string;
  recommend_date?: string;
  recommend_price?: number;
  latest_price?: number;
  current_price?: number;
  current_profit_pct?: number;
  core_thesis?: string;
  is_in_paper_plan?: boolean;
}

export interface AccountDiagnostics {
  account_mode?: AccountMode | string;
  win_rate?: number;
  settled_count?: number;
  expectancy_pct?: number;
  profit_factor?: number | null;
  sl_sweep_rate_pct?: number | null;
  avg_mfe_capture_pct?: number | null;
  min_sample_required?: number;
  sample_ready?: boolean;
  by_regime?: RegimeRow[] | Record<string, any>;
}

export interface AccountBookData {
  account_mode: AccountMode;
  label?: string;
  initial_capital?: number;
  cash?: number;
  market_value?: number;
  total_equity?: number;
  total_invested?: number;
  unrealized_pnl?: number;
  realized_pnl?: number;
  total_pnl?: number;
  total_return_pct?: number;
  open_count?: number;
  max_positions?: number;
  exit_rule_summary?: string;
  macro_gate_summary?: string;
  cadence_label?: string;
  runtime_params?: Record<string, any>;
  diagnostics?: AccountDiagnostics;
  open_positions?: StockPaperPositionItem[];
  plans?: PaperPlan[];
  trade_logs?: StockPaperLogItem[];
  xirr_pct?: number | null;
}

export interface CrossSleeveDuplicate {
  symbol: string;
  name?: string;
  accounts: string[];
  warning?: string;
}

export interface CrossSleeveSectorExposure {
  sector: string;
  market_value: number;
  weight_pct: number;
  is_overweight: boolean;
}

export interface CrossSleeveRisk {
  duplicate_symbols: CrossSleeveDuplicate[];
  sector_exposures: CrossSleeveSectorExposure[];
  warnings: string[];
}

export interface MirrorSignalItem {
  id: number | string;
  account_mode: AccountMode | string;
  account_label?: string;
  action: 'BUY' | 'SELL' | string;
  symbol: string;
  name: string;
  trade_date: string;
  price: number;
  shares: number;
  amount?: number;
  reason?: string;
}

export interface ScreenerRoutingItem {
  id?: number;
  symbol: string;
  name: string;
  strategy_id?: string;
  strategy_name?: string;
  resolved_account_mode: AccountMode | string;
  recommend_date?: string;
  recommend_price?: number;
  latest_price?: number;
  stop_loss_price?: number | null;
  target_price?: number | null;
  core_thesis?: string;
  is_dca_candidate?: boolean;
  in_paper_account?: boolean;
  skip_hint?: string;
}

export interface EvolutionAuditLogItem {
  id: number;
  account_mode: AccountMode | string;
  version: number;
  status: 'PROPOSED' | 'APPLIED' | 'ROLLED_BACK' | 'REJECTED' | string;
  before_params?: Record<string, any> | null;
  after_params?: Record<string, any> | null;
  before_params_json?: string | null;
  after_params_json?: string | null;
  metrics?: Record<string, any> | null;
  metrics_json?: string | null;
  summary?: string | null;
  created_at?: string | null;
}

export interface CombinedSummary {
  total_virtual_equity?: number;
  total_equity?: number;
  total_market_value?: number;
  total_pnl?: number;
  total_return_pct?: number;
  active_positions_count?: number;
  active_dca_plans_count?: number;
}

export const normalizeAccountMode = (raw?: string | null): AccountMode => {
  const s = String(raw || '').toUpperCase();
  if (s === 'SHORT_TERM' || s === 'ACCOUNT_SHORT') return 'SHORT_TERM';
  if (s === 'LONG_TERM' || s === 'ACCOUNT_LONG') return 'LONG_TERM';
  if (s === 'ETF_DCA' || s === 'ACCOUNT_DCA') return 'ETF_DCA';
  return 'MID_TERM';
};

export const fmtMoney = (v: number | null | undefined, digits = 0): string => {
  const n = Number(v || 0);
  if (!Number.isFinite(n)) return '0';
  return n.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
};

export const fmtSignedMoney = (v: number | null | undefined, digits = 0): string => {
  const n = Number(v || 0);
  if (!Number.isFinite(n)) return '¥0';
  const sign = n >= 0 ? '+' : '-';
  return `${sign}¥${fmtMoney(Math.abs(n), digits)}`;
};

export const fmtSignedPct = (v: number | null | undefined, digits = 2): string => {
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return '-';
  const n = Number(v);
  return `${n >= 0 ? '+' : ''}${n.toFixed(digits)}%`;
};

export const regimeBadgeClass = (regime?: string): string => {
  const r = String(regime || 'NEUTRAL').toUpperCase();
  if (r.includes('BULL') || r.includes('OFFENSE') || r.includes('RISK_ON')) {
    return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
  }
  if (r.includes('BEAR') || r.includes('DEFENSE') || r.includes('RISK_OFF')) {
    return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  }
  return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
};

export const normalizeRegimeRows = (raw: any): RegimeRow[] => {
  if (Array.isArray(raw)) return raw;
  if (raw && typeof raw === 'object') {
    return Object.entries(raw).map(([k, v]: [string, any]) => {
      const parts = k.split('|');
      return {
        strategy_id: v?.strategy_id || parts[0] || k,
        strategy_name: v?.strategy_name,
        macro_regime: v?.macro_regime || parts[1] || 'NEUTRAL',
        settled: v?.settled ?? v?.sample_count ?? v?.count ?? v?.total ?? 0,
        sample_count: v?.settled ?? v?.sample_count ?? v?.count ?? v?.total ?? 0,
        win_rate: v?.win_rate ?? 0,
        avg_return_pct: v?.avg_return_pct ?? v?.avg_profit_pct ?? 0,
        expectancy_pct: v?.expectancy_pct ?? v?.expectancy ?? 0,
        sl_sweep_rate_pct: v?.sl_sweep_rate_pct ?? null,
        avg_mfe_capture_pct: v?.avg_mfe_capture_pct ?? null,
      };
    });
  }
  return [];
};

export const parseMaybeJson = (val: any): Record<string, any> | null => {
  if (!val) return null;
  if (typeof val === 'object') return val;
  if (typeof val === 'string') {
    try {
      const parsed = JSON.parse(val);
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch {
      return null;
    }
  }
  return null;
};
