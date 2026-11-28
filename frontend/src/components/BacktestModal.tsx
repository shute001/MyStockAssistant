import React, { useState, useEffect, useMemo, useRef } from 'react';
import ReactECharts from 'echarts-for-react';
import { 
  X, Play, ShieldAlert, TrendingUp, TrendingDown, Award, 
  BarChart2, Zap, Layers, Activity, AlertTriangle, CheckCircle2,
  Filter, HelpCircle, DollarSign, Calendar, ChevronDown, ChevronUp,
  Percent, ArrowUpRight, ArrowDownRight, RefreshCw, Scale, Search, Eye, Brain,
  Sliders, Download, Grid, PieChart, Sparkles, Check
} from 'lucide-react';
import axios from 'axios';
import { BacktestStrategyItem, BacktestPoolItem, BacktestResult, BacktestTradeItem, KLineRecord, AIOptimizeResult, BacktestSavedRecord, BacktestDcaCompareResponse, DcaParams } from '../types';

interface BacktestModalProps {
  isOpen: boolean;
  onClose: () => void;
  initialStrategyId?: string;
}

const DEFAULT_STRATEGIES: BacktestStrategyItem[] = [
  {
    id: 'ETF_WEEKLY_INFLECTION_DCA',
    name: '长线ETF·低位周线拐头+金字塔定投分批止盈 (定投专享)',
    tier: '🛡️ 长线ETF定投',
    description: '【专享定投引擎·全程不止损】结合3年历史百分位过滤高位假反转：仅在历史分位≤55%且周MA20走平拐头向上时建仓，越低定投倍数越高(≤15%买2x, ≤30%买1.5x)；上升通道三档分批止盈(+18%卖30%、+32%再卖50%、破10周线清尾仓)。',
    default_params: {}
  },
  {
    id: 'ETF_VALUE_PYRAMID_DCA',
    name: '长线ETF·历史百分位金字塔定投+分批止盈 (定投专享)',
    tier: '🛡️ 长线ETF定投',
    description: '【专享定投引擎·全程不止损】不猜拐点，双周按3年历史百分位越跌越买(≤15%买2x、15~30%买1.5x、30~50%买1x)，进入上升通道后三档分批止盈。',
    default_params: {}
  },
  {
    id: 'ETF_MA250_VALUE_DCA',
    name: '长线ETF·年线下方定投吸筹+上升通道止盈 (定投专享)',
    tier: '🛡️ 长线ETF定投',
    description: '【专享定投引擎·全程不止损】年线(MA250)下方且历史分位≤45%双周越跌越买，站上年线进入上升通道后三档分批止盈。',
    default_params: {}
  },
  {
    id: 'SEPA_PIVOT_BREAKOUT',
    name: 'RPS相对强度+VCP波动收敛突破战法 (统一核心)',
    tier: '⚡ 中短趋势突破',
    description: 'RPS/60日强势领涨 + 前期VCP波动收敛后放量突破20日箱体上沿，次日开盘买入；ATR动态硬止损，浮盈后破MA10或破MA20离场。',
    default_params: {}
  },
  {
    id: 'MULTI_TF_TREND_PULLBACK',
    name: '多周期顺势回踩波段战法 (统一核心)',
    tier: '📈 中线波段',
    description: '周线站稳MA20生命线 + 60日趋势R²稳健向上 + 回踩MA10/MA20缩量企稳或KDJ21金叉，次日开盘建仓；破MA20或高点回撤5%止盈离场。',
    default_params: {}
  },
  {
    id: 'HIGH_DIVIDEND_DEFENSE',
    name: '红利低波PB-ROE高股息防御战法 (统一核心)',
    tier: '🛡️ 长线价值防御',
    description: '60日年化低波动 + 站稳MA60稳健趋势低吸；ATR宽幅防守，跌破MA60超3%破位止损。',
    default_params: {}
  },
  {
    id: 'WEEKLY_MA5_KDJ21',
    name: '周线MA5+KDJ(21)低位金叉波段战法 (经典)',
    tier: '📈 中线波段',
    description: 'KDJ(21,3,3)在50以下低位金叉，且连续2周站稳5周均线；跌破5周均线(敏捷波段止盈)或跌破10周生命线(底线止损)离场。',
    default_params: {}
  }
];

const DEFAULT_POOLS: BacktestPoolItem[] = [
  { id: 'WATCHLIST', name: '用户自选重点池 (精选前20只高优)' },
  { id: 'POSITIONS', name: '用户现有实盘持仓池 (当前在持标的)' },
  { id: 'CSI300_CORE', name: '沪深300核心权重白马池 (20只核心龙头)' },
  { id: 'TECH_LEADERS', name: '自主可控成长龙头池 (15只核心标的)' },
  { id: 'ETF_CORE', name: '核心宽基与行业ETF池 (10只核心ETF)' }
];

const DEFAULT_DCA_PARAMS_BY_STRATEGY: Record<string, DcaParams> = {
  ETF_WEEKLY_INFLECTION_DCA: {
    dca_interval_days: 10,
    dca_weekday: -1,
    base_tranches: 8,
    per_installment_amount: 0,
    max_entry_pct: 55,
    tp1_pct: 0.18,
    tp2_pct: 0.32,
    tail_drawdown_pct: 0.12,
    max_positions: 3,
  },
  ETF_VALUE_PYRAMID_DCA: {
    dca_interval_days: 10,
    dca_weekday: -1,
    base_tranches: 8,
    per_installment_amount: 0,
    max_entry_pct: 50,
    tp1_pct: 0.20,
    tp2_pct: 0.35,
    tail_drawdown_pct: 0.12,
    max_positions: 3,
  },
  ETF_MA250_VALUE_DCA: {
    dca_interval_days: 10,
    dca_weekday: -1,
    base_tranches: 8,
    per_installment_amount: 0,
    max_entry_pct: 45,
    tp1_pct: 0.18,
    tp2_pct: 0.32,
    tail_drawdown_pct: 0.12,
    max_positions: 3,
  },
};

const cloneDcaParamsMap = (src: Record<string, DcaParams> = DEFAULT_DCA_PARAMS_BY_STRATEGY): Record<string, DcaParams> => {
  const out: Record<string, DcaParams> = {};
  Object.keys(DEFAULT_DCA_PARAMS_BY_STRATEGY).forEach((k) => {
    out[k] = { ...(src[k] || DEFAULT_DCA_PARAMS_BY_STRATEGY[k]) };
  });
  Object.keys(src).forEach((k) => {
    if (!out[k]) out[k] = { ...src[k] };
  });
  return out;
};

export const BacktestModal: React.FC<BacktestModalProps> = ({
  isOpen,
  onClose,
  initialStrategyId = 'WEEKLY_MA5_KDJ21'
}) => {
  // Pre-seed with robust default strategies and pools so the UI is NEVER blank
  const [strategies, setStrategies] = useState<BacktestStrategyItem[]>(DEFAULT_STRATEGIES);
  const [pools, setPools] = useState<BacktestPoolItem[]>(DEFAULT_POOLS);
  
  // Selection states
  const [selectedStrategyId, setSelectedStrategyId] = useState<string>(initialStrategyId);
  const [targetType, setTargetType] = useState<'POOL' | 'SINGLE'>('SINGLE');
  const [selectedPoolId, setSelectedPoolId] = useState<string>('WATCHLIST');
  const [singleSymbol, setSingleSymbol] = useState<string>('600519');
  const [days, setDays] = useState<number>(500); // 2 years
  const [timeMode, setTimeMode] = useState<'PRESET' | 'CUSTOM_RANGE'>('PRESET');
  const [startDate, setStartDate] = useState<string>('');
  const [endDate, setEndDate] = useState<string>('');
  
  // Advanced Strategy Parameters & Friction
  const [initialCapital, setInitialCapital] = useState<number>(100000);
  const [commissionRate, setCommissionRate] = useState<number>(0.00025);
  const [stampDutyRate, setStampDutyRate] = useState<number>(0.0005);
  const [slippageRate, setSlippageRate] = useState<number>(0.0010);
  
  // Strategy specific tuning parameters
  const [hardStopLossPct, setHardStopLossPct] = useState<number>(0.07);
  const [targetProfitPct, setTargetProfitPct] = useState<number>(0.15);
  const [maxPositions, setMaxPositions] = useState<number>(3);

  // Dedicated Long-Term ETF DCA tuning parameters (isolated per DCA strategy)
  const [dcaParamsByStrategy, setDcaParamsByStrategy] = useState<Record<string, DcaParams>>(() => cloneDcaParamsMap());
  const [prevDcaParamsByStrategy, setPrevDcaParamsByStrategy] = useState<Record<string, DcaParams> | null>(null);
  const [prevSelectedStrategyId, setPrevSelectedStrategyId] = useState<string | null>(null);

  const isDcaStrategy = selectedStrategyId.endsWith('_DCA');
  const activeDcaStrategyId = isDcaStrategy ? selectedStrategyId : 'ETF_WEEKLY_INFLECTION_DCA';
  const activeDcaParams: DcaParams = dcaParamsByStrategy[activeDcaStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY[activeDcaStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA;
  const dcaIntervalDays = activeDcaParams.dca_interval_days;
  const dcaWeekday = activeDcaParams.dca_weekday;
  const baseTranches = activeDcaParams.base_tranches;
  const perInstallmentAmount = activeDcaParams.per_installment_amount ?? 0;
  const maxEntryPct = activeDcaParams.max_entry_pct;
  const tp1Pct = activeDcaParams.tp1_pct;
  const tp2Pct = activeDcaParams.tp2_pct;
  const tailDrawdownPct = activeDcaParams.tail_drawdown_pct;
  const dcaMaxPositions = activeDcaParams.max_positions;

  const updateActiveDcaParam = <K extends keyof DcaParams>(key: K, value: DcaParams[K]) => {
    setDcaParamsByStrategy((prev) => ({
      ...prev,
      [activeDcaStrategyId]: {
        ...(prev[activeDcaStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY[activeDcaStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA),
        [key]: value,
      },
    }));
  };

  const handleResetActiveDcaParams = () => {
    const def = DEFAULT_DCA_PARAMS_BY_STRATEGY[activeDcaStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA;
    setDcaParamsByStrategy((prev) => ({
      ...prev,
      [activeDcaStrategyId]: { ...def },
    }));
  };

  // 3-Way DCA Comparison & Saved Records History
  const [compareResult, setCompareResult] = useState<BacktestDcaCompareResponse | null>(null);
  const [isComparing, setIsComparing] = useState<boolean>(false);
  const [savedRecords, setSavedRecords] = useState<BacktestSavedRecord[]>([]);
  const [showSavedHistory, setShowSavedHistory] = useState<boolean>(false);
  const [isSavingRecord, setIsSavingRecord] = useState<boolean>(false);
  const [saveToast, setSaveToast] = useState<string | null>(null);

  // Execution states
  const [isRunning, setIsRunning] = useState<boolean>(false);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tradeFilter, setTradeFilter] = useState<'ALL' | 'WIN' | 'LOSS'>('ALL');
  const [tradeSearchText, setTradeSearchText] = useState<string>('');

  // AI Parameter Optimization states
  const [aiOptimizeResult, setAiOptimizeResult] = useState<AIOptimizeResult | null>(null);
  const [isOptimizing, setIsOptimizing] = useState<boolean>(false);

  // Mainstream Tab Views: 'OVERVIEW' | 'KLINE' | 'HEATMAP' | 'DISTRIBUTION' | 'TRADES' | 'PARAMS'
  const [activeTab, setActiveTab] = useState<'OVERVIEW' | 'KLINE' | 'HEATMAP' | 'DISTRIBUTION' | 'TRADES' | 'PARAMS'>('OVERVIEW');

  // Selected Symbol for K-Line visualization
  const [activeChartSymbol, setActiveChartSymbol] = useState<string>('');
  const [klineRecords, setKlineRecords] = useState<KLineRecord[]>([]);
  const [isLoadingKline, setIsLoadingKline] = useState<boolean>(false);
  const [selectedTradeId, setSelectedTradeId] = useState<number | null>(null);

  const hasAutoRunRef = useRef<boolean>(false);

  const currentStrategy = strategies.find(s => s.id === selectedStrategyId) || strategies[0];

  const executeBacktest = async (overrideParams?: any) => {
    setIsRunning(true);
    setError(null);

    const isParamObject = overrideParams && !overrideParams.nativeEvent && typeof overrideParams === 'object';
    const params = isParamObject ? overrideParams : {};
    const effStrategyId = params.strategy_id ?? selectedStrategyId;
    const effIsDca = String(effStrategyId).endsWith('_DCA');
    const sl = params.hard_stop_loss_pct ?? hardStopLossPct;
    const tp = params.target_profit_pct ?? targetProfitPct;
    const effDcaBase: DcaParams = dcaParamsByStrategy[effStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY[effStrategyId] || activeDcaParams;
    const mp = params.max_positions ?? (effIsDca ? effDcaBase.max_positions : maxPositions);

    const customParamsPayload: Record<string, any> = effIsDca
      ? {
          dca_interval_days: params.dca_interval_days ?? effDcaBase.dca_interval_days,
          dca_weekday: params.dca_weekday ?? effDcaBase.dca_weekday,
          base_tranches: params.base_tranches ?? effDcaBase.base_tranches,
          per_installment_amount: params.per_installment_amount ?? effDcaBase.per_installment_amount ?? 0,
          max_entry_pct: params.max_entry_pct ?? effDcaBase.max_entry_pct,
          tp1_pct: params.tp1_pct ?? effDcaBase.tp1_pct,
          tp2_pct: params.tp2_pct ?? effDcaBase.tp2_pct,
          tail_drawdown_pct: params.tail_drawdown_pct ?? effDcaBase.tail_drawdown_pct,
          max_positions: mp,
        }
      : {
          hard_stop_loss_pct: sl,
          target_profit_pct: tp,
          max_positions: mp,
        };

    try {
      const payload = {
        strategy_id: effStrategyId,
        target_type: params.target_type ?? targetType,
        symbol: (params.target_type ?? targetType) === 'SINGLE' ? (params.symbol ?? singleSymbol).trim() : null,
        pool_type: (params.target_type ?? targetType) === 'POOL' ? (params.pool_type ?? selectedPoolId) : null,
        days: params.days ?? days,
        start_date: timeMode === 'CUSTOM_RANGE' && startDate ? startDate : null,
        end_date: timeMode === 'CUSTOM_RANGE' && endDate ? endDate : null,
        initial_capital: initialCapital,
        commission_rate: commissionRate,
        stamp_duty_rate: stampDutyRate,
        slippage_rate: slippageRate,
        custom_params: customParamsPayload,
      };

      const res = await axios.post('/api/v1/backtest/run', payload);
      setResult(res.data);
    } catch (err: any) {
      let msg = err.response?.data?.detail || err.message || '回测执行失败，请确认后端服务已运行';
      if (msg === 'Network Error' || (typeof msg === 'string' && msg.includes('Network Error'))) {
        msg = '与后端服务通信失败 (Network Error)。请确认后端服务终端 (FastAPI http://127.0.0.1:8000) 正在运行，如已关闭请通过 py start.py 重新启动，然后点击“重试”。';
      }
      setError(msg);
    } finally {
      setIsRunning(false);
    }
  };

  const fetchSavedRecords = async () => {
    try {
      const res = await axios.get('/api/v1/backtest/records?limit=30');
      if (res.data?.status === 'success') {
        setSavedRecords(res.data.records || []);
      }
    } catch (err) {
      console.warn('Failed to fetch saved backtest records:', err);
    }
  };

  const handleSaveCurrentBacktest = async () => {
    if (!result) return;
    setIsSavingRecord(true);
    try {
      const savedDcaParams = dcaParamsByStrategy[result.strategy_id] || DEFAULT_DCA_PARAMS_BY_STRATEGY[result.strategy_id] || activeDcaParams;
      const paramsToSave = result.strategy_id.endsWith('_DCA')
        ? { ...savedDcaParams }
        : {
            hard_stop_loss_pct: hardStopLossPct,
            target_profit_pct: targetProfitPct,
            max_positions: maxPositions,
          };
      await axios.post('/api/v1/backtest/records', {
        strategy_id: result.strategy_id,
        strategy_name: result.strategy_name,
        is_dca: result.strategy_id.endsWith('_DCA'),
        target_type: targetType,
        symbol: targetType === 'SINGLE' ? singleSymbol.trim() : null,
        pool_type: targetType === 'POOL' ? selectedPoolId : null,
        target_desc: result.target_desc,
        test_days: result.test_days,
        start_date: result.start_date,
        end_date: result.end_date,
        initial_capital: result.initial_capital,
        params: paramsToSave,
        total_return_pct: result.total_return_pct,
        annualized_return_pct: result.annualized_return_pct,
        benchmark_return_pct: result.benchmark_return_pct,
        alpha_pct: result.alpha_pct,
        max_drawdown_pct: result.max_drawdown_pct,
        sharpe_ratio: result.sharpe_ratio,
        win_rate: result.win_rate,
        profit_loss_ratio: result.profit_loss_ratio,
        total_trades: result.total_trades,
        total_dca_buys: result.dca_stats?.total_dca_buys || 0,
        partial_tp_count: result.dca_stats?.partial_tp_count || 0,
      });
      setSaveToast('✅ 已保存到历史回测库');
      setTimeout(() => setSaveToast(null), 2500);
      fetchSavedRecords();
    } catch (err: any) {
      alert('保存回测失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsSavingRecord(false);
    }
  };

  const handleDeleteSavedRecord = async (recId: number) => {
    try {
      await axios.delete(`/api/v1/backtest/records/${recId}`);
      setSavedRecords(prev => prev.filter(r => r.id !== recId));
    } catch (err) {
      alert('删除记录失败');
    }
  };

  const handleReplaySavedRecord = (rec: BacktestSavedRecord) => {
    setSelectedStrategyId(rec.strategy_id);
    setTargetType((rec.target_type === 'SINGLE' ? 'SINGLE' : 'POOL'));
    if (rec.symbol) setSingleSymbol(rec.symbol);
    if (rec.pool_type) setSelectedPoolId(rec.pool_type);
    setDays(rec.test_days || 500);
    const p = rec.params || {};
    if (rec.is_dca) {
      setDcaParamsByStrategy((prev) => {
        const base = prev[rec.strategy_id] || DEFAULT_DCA_PARAMS_BY_STRATEGY[rec.strategy_id] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA;
        return {
          ...prev,
          [rec.strategy_id]: {
            dca_interval_days: p.dca_interval_days != null ? Number(p.dca_interval_days) : base.dca_interval_days,
            dca_weekday: p.dca_weekday != null ? Number(p.dca_weekday) : base.dca_weekday,
            base_tranches: p.base_tranches != null ? Number(p.base_tranches) : base.base_tranches,
            per_installment_amount: p.per_installment_amount != null ? Number(p.per_installment_amount) : (base.per_installment_amount ?? 0),
            max_entry_pct: p.max_entry_pct != null ? Number(p.max_entry_pct) : base.max_entry_pct,
            tp1_pct: p.tp1_pct != null ? Number(p.tp1_pct) : base.tp1_pct,
            tp2_pct: p.tp2_pct != null ? Number(p.tp2_pct) : base.tp2_pct,
            tail_drawdown_pct: p.tail_drawdown_pct != null ? Number(p.tail_drawdown_pct) : base.tail_drawdown_pct,
            max_positions: p.max_positions != null ? Number(p.max_positions) : base.max_positions,
          },
        };
      });
    } else {
      if (p.hard_stop_loss_pct != null) setHardStopLossPct(Number(p.hard_stop_loss_pct));
      if (p.target_profit_pct != null) setTargetProfitPct(Number(p.target_profit_pct));
      if (p.max_positions != null) setMaxPositions(Number(p.max_positions));
    }
    setShowSavedHistory(false);
    executeBacktest({
      ...p,
      strategy_id: rec.strategy_id,
      target_type: rec.target_type,
      symbol: rec.symbol,
      pool_type: rec.pool_type,
      days: rec.test_days,
    });
  };

  const handleCompareThreeDCA = async (overrideParamsMap?: Record<string, DcaParams>) => {
    setIsComparing(true);
    setError(null);
    const paramsMap = overrideParamsMap || dcaParamsByStrategy;
    try {
      const payload = {
        target_type: targetType,
        symbol: targetType === 'SINGLE' ? singleSymbol.trim() : null,
        pool_type: targetType === 'POOL' ? selectedPoolId : null,
        days: days,
        start_date: timeMode === 'CUSTOM_RANGE' && startDate ? startDate : null,
        end_date: timeMode === 'CUSTOM_RANGE' && endDate ? endDate : null,
        initial_capital: initialCapital,
        commission_rate: commissionRate,
        stamp_duty_rate: stampDutyRate,
        slippage_rate: slippageRate,
        per_strategy_params: paramsMap,
      };
      const res = await axios.post('/api/v1/backtest/compare-dca', payload);
      setCompareResult(res.data);
      if (!selectedStrategyId.endsWith('_DCA') && res.data?.winner_strategy_id) {
        setSelectedStrategyId(res.data.winner_strategy_id);
      }
    } catch (err: any) {
      setError('三种定投方案PK失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsComparing(false);
    }
  };

  const handleAIOptimize = async (useCompareData: boolean = false) => {
    let targetStrategyId: string;
    let targetStrategyName: string;
    let baseMetric: any;
    let effIsDca: boolean;
    let currentParamsPayload: Record<string, any>;
    let tradesPayload: BacktestTradeItem[];
    let dcaStatsPayload: any;
    let comparisonResultsPayload: any;

    if (useCompareData && compareResult?.comparisons?.length) {
      // Strictly use 3-way DCA PK winner data; completely ignore stale `result`
      const winnerItem =
        compareResult.comparisons.find((c) => c.strategy_id === compareResult.winner_strategy_id) ||
        compareResult.comparisons[0];
      targetStrategyId = winnerItem.strategy_id;
      targetStrategyName = winnerItem.strategy_name;
      baseMetric = winnerItem;
      effIsDca = true;
      currentParamsPayload = {
        ...(dcaParamsByStrategy[targetStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY[targetStrategyId] || activeDcaParams),
      };
      tradesPayload = [];
      dcaStatsPayload = {
        total_dca_buys: winnerItem.total_dca_buys,
        partial_tp_count: winnerItem.partial_tp_count,
      };
      comparisonResultsPayload = compareResult.comparisons;
    } else {
      if (!result) return;
      targetStrategyId = result.strategy_id || selectedStrategyId;
      targetStrategyName = result.strategy_name || currentStrategy?.name || '量化策略';
      baseMetric = result;
      effIsDca = targetStrategyId.endsWith('_DCA') || Boolean(result.dca_stats);
      currentParamsPayload = effIsDca
        ? { ...(dcaParamsByStrategy[targetStrategyId] || DEFAULT_DCA_PARAMS_BY_STRATEGY[targetStrategyId] || activeDcaParams) }
        : {
            hard_stop_loss_pct: hardStopLossPct,
            target_profit_pct: targetProfitPct,
            max_positions: maxPositions,
          };
      tradesPayload = (result.trades || []).slice(0, 10);
      dcaStatsPayload = result.dca_stats || null;
      comparisonResultsPayload = null;
    }

    setIsOptimizing(true);
    try {
      const payload = {
        strategy_id: targetStrategyId,
        strategy_name: targetStrategyName,
        test_days: useCompareData ? days : (result?.test_days || days),
        target_type: targetType,
        symbol: targetType === 'SINGLE' ? singleSymbol.trim() : null,
        pool_type: targetType === 'POOL' ? selectedPoolId : null,
        start_date: timeMode === 'CUSTOM_RANGE' && startDate ? startDate : null,
        end_date: timeMode === 'CUSTOM_RANGE' && endDate ? endDate : null,
        initial_capital: initialCapital,
        commission_rate: commissionRate,
        stamp_duty_rate: stampDutyRate,
        slippage_rate: slippageRate,
        total_return_pct: baseMetric.total_return_pct || 0,
        cagr: baseMetric.annualized_return_pct || 0,
        benchmark_return_pct: baseMetric.benchmark_return_pct || 0,
        excess_return_pct: baseMetric.alpha_pct || 0,
        win_rate: baseMetric.win_rate || 0,
        profit_loss_ratio: baseMetric.profit_loss_ratio || 0,
        profit_factor: useCompareData ? 0 : (result?.profit_factor || 0),
        max_drawdown: baseMetric.max_drawdown_pct || 0,
        sharpe_ratio: baseMetric.sharpe_ratio || 0,
        sortino_ratio: useCompareData ? 0 : (result?.sortino_ratio || 0),
        total_trades: baseMetric.total_trades || 0,
        current_params: currentParamsPayload,
        per_strategy_params: effIsDca ? dcaParamsByStrategy : null,
        trades: tradesPayload,
        dca_stats: dcaStatsPayload,
        comparison_results: comparisonResultsPayload,
      };

      const res = await axios.post('/api/v1/backtest/ai-optimize', payload);
      setAiOptimizeResult(res.data);
      if (result) {
        setActiveTab('PARAMS');
      }
    } catch (err: any) {
      console.error('AI optimize error:', err);
      alert('AI 诊断失败，请检查后端运行状态');
    } finally {
      setIsOptimizing(false);
    }
  };

  const handleApplyAIOptimization = () => {
    if (!aiOptimizeResult?.recommended_params) return;
    const rp = aiOptimizeResult.recommended_params;
    if (aiOptimizeResult.is_dca || rp.dca_interval_days != null) {
      // Snapshot current per-strategy params for one-click rollback
      setPrevDcaParamsByStrategy(cloneDcaParamsMap(dcaParamsByStrategy));
      setPrevSelectedStrategyId(selectedStrategyId);

      const nextSid =
        aiOptimizeResult.recommended_strategy_id && aiOptimizeResult.recommended_strategy_id.endsWith('_DCA')
          ? aiOptimizeResult.recommended_strategy_id
          : activeDcaStrategyId;

      const nextMap = cloneDcaParamsMap(dcaParamsByStrategy);
      const byStrat = aiOptimizeResult.recommended_params_by_strategy;
      if (byStrat && Object.keys(byStrat).length > 0) {
        Object.entries(byStrat).forEach(([sid, p]) => {
          if (!p) return;
          const base = nextMap[sid] || DEFAULT_DCA_PARAMS_BY_STRATEGY[sid] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA;
          nextMap[sid] = {
            dca_interval_days: p.dca_interval_days ?? base.dca_interval_days,
            dca_weekday: p.dca_weekday ?? base.dca_weekday,
            base_tranches: p.base_tranches ?? base.base_tranches,
            per_installment_amount: p.per_installment_amount ?? base.per_installment_amount ?? 0,
            max_entry_pct: p.max_entry_pct ?? base.max_entry_pct,
            tp1_pct: p.tp1_pct ?? base.tp1_pct,
            tp2_pct: p.tp2_pct ?? base.tp2_pct,
            tail_drawdown_pct: p.tail_drawdown_pct ?? base.tail_drawdown_pct,
            max_positions: p.max_positions ?? base.max_positions,
          };
        });
      } else {
        const base = nextMap[nextSid] || DEFAULT_DCA_PARAMS_BY_STRATEGY[nextSid] || DEFAULT_DCA_PARAMS_BY_STRATEGY.ETF_WEEKLY_INFLECTION_DCA;
        nextMap[nextSid] = {
          dca_interval_days: rp.dca_interval_days ?? base.dca_interval_days,
          dca_weekday: rp.dca_weekday ?? base.dca_weekday,
          base_tranches: rp.base_tranches ?? base.base_tranches,
          per_installment_amount: rp.per_installment_amount ?? base.per_installment_amount ?? 0,
          max_entry_pct: rp.max_entry_pct ?? base.max_entry_pct,
          tp1_pct: rp.tp1_pct ?? base.tp1_pct,
          tp2_pct: rp.tp2_pct ?? base.tp2_pct,
          tail_drawdown_pct: rp.tail_drawdown_pct ?? base.tail_drawdown_pct,
          max_positions: rp.max_positions ?? base.max_positions,
        };
      }

      setDcaParamsByStrategy(nextMap);
      setSelectedStrategyId(nextSid);
      executeBacktest({
        strategy_id: nextSid,
        ...nextMap[nextSid],
      });
      if (compareResult) {
        handleCompareThreeDCA(nextMap);
      }
    } else {
      const sl = rp.hard_stop_loss_pct ?? hardStopLossPct;
      const tp = rp.target_profit_pct ?? targetProfitPct;
      const mp = rp.max_positions ?? maxPositions;
      setHardStopLossPct(sl);
      setTargetProfitPct(tp);
      setMaxPositions(mp);
      executeBacktest({ hard_stop_loss_pct: sl, target_profit_pct: tp, max_positions: mp });
    }
  };

  const handleRollbackAIOptimization = () => {
    if (!prevDcaParamsByStrategy) return;
    const restoredMap = cloneDcaParamsMap(prevDcaParamsByStrategy);
    const restoredSid = prevSelectedStrategyId || selectedStrategyId;
    setDcaParamsByStrategy(restoredMap);
    setSelectedStrategyId(restoredSid);
    setPrevDcaParamsByStrategy(null);
    setPrevSelectedStrategyId(null);
    if (restoredSid.endsWith('_DCA')) {
      executeBacktest({
        strategy_id: restoredSid,
        ...restoredMap[restoredSid],
      });
    }
    if (compareResult) {
      handleCompareThreeDCA(restoredMap);
    }
  };

  useEffect(() => {
    if (!isOpen) {
      hasAutoRunRef.current = false;
      return;
    }

    // Fetch live strategy list and preset pools from backend if available
    const fetchData = async () => {
      try {
        const [stratRes, poolRes] = await Promise.all([
          axios.get('/api/v1/backtest/strategies'),
          axios.get('/api/v1/backtest/pools')
        ]);
        if (stratRes.data?.status === 'success' && stratRes.data.strategies?.length > 0) {
          setStrategies(stratRes.data.strategies);
        }
        if (poolRes.data?.status === 'success' && poolRes.data.pools?.length > 0) {
          setPools(poolRes.data.pools);
        }
      } catch (err: any) {
        console.warn('Backend strategies endpoint not reachable or pending restart, using default strategies:', err);
      }
    };

    fetchData();
    fetchSavedRecords();
  }, [isOpen]);

  // When backtest completes, default to first symbol with trades
  useEffect(() => {
    if (result && result.trades.length > 0) {
      const firstSym = result.symbols_with_trades?.[0]?.symbol || result.trades[0].symbol;
      setActiveChartSymbol(firstSym);
    }
  }, [result]);

  // Fetch K-line data for activeChartSymbol
  useEffect(() => {
    if (!activeChartSymbol) return;

    const fetchKline = async () => {
      setIsLoadingKline(true);
      try {
        const res = await axios.get(`/api/v1/stocks/${activeChartSymbol}/kline`, {
          params: {
            days: Math.min(Math.max(days + 40, 250), 1000),
            period: 'day'
          }
        });
        setKlineRecords(res.data || []);
      } catch (err) {
        console.error('Failed to fetch stock kline for chart:', err);
      } finally {
        setIsLoadingKline(false);
      }
    };

    fetchKline();
  }, [activeChartSymbol, days]);

  const filteredTrades = (result?.trades || []).filter(t => {
    if (tradeFilter === 'WIN' && t.net_profit <= 0) return false;
    if (tradeFilter === 'LOSS' && t.net_profit > 0) return false;
    if (tradeSearchText.trim()) {
      const q = tradeSearchText.trim().toLowerCase();
      return t.symbol.toLowerCase().includes(q) || t.name.toLowerCase().includes(q) || (t.exit_reason && t.exit_reason.toLowerCase().includes(q));
    }
    return true;
  });

  const activeStockTrades = result?.trades.filter(t => t.symbol === activeChartSymbol) || [];

  const handleFocusTrade = (trade: BacktestTradeItem) => {
    setActiveChartSymbol(trade.symbol);
    setSelectedTradeId(trade.trade_id);
    setActiveTab('KLINE');
  };

  // Export trade log to CSV
  const handleExportCSV = () => {
    if (!result || !result.trades || result.trades.length === 0) return;
    const headers = ['交易序号', '股票代码', '股票名称', '买入日期', '买入价', '买入信号', '卖出日期', '卖出价', '持股天数', '净收益率%', '净盈亏金额', '离场触发原因', '摩擦费用'];
    const rows = result.trades.map(t => [
      t.trade_id,
      t.symbol,
      `"${t.name}"`,
      t.buy_date,
      t.buy_price,
      `"${t.entry_signal || ''}"`,
      t.sell_date,
      t.sell_price,
      t.holding_days,
      t.return_pct,
      t.net_profit,
      `"${t.exit_reason || ''}"`,
      t.total_fee
    ]);

    const csvContent = '\uFEFF' + [headers.join(','), ...rows.map(r => r.join(','))].join('\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.setAttribute('download', `${result.strategy_name}_量化回测明细_${days}天.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  // Build Multi-layer Equity Chart (Upper NAV + Lower Underwater Drawdown)
  const equityChartOption = useMemo(() => {
    if (!result || !result.equity_curve || result.equity_curve.length < 2) return {};

    const benchSeriesName = result.benchmark_name || '沪深300指数基准';
    const dates = result.equity_curve.map(p => p.date);
    const stratValues = result.equity_curve.map(p => p.equity);
    const benchValues = result.equity_curve.map(p => p.benchmark);
    const drawdowns = result.equity_curve.map(p => p.drawdown_pct);

    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', lineStyle: { color: '#6366F1', width: 1, type: 'dashed' } },
        backgroundColor: '#0F172A',
        borderColor: '#334155',
        borderWidth: 1,
        textStyle: { color: '#E2E8F0', fontSize: 11 },
        formatter: (params: any[]) => {
          if (!params || params.length === 0) return '';
          const idx = params[0].dataIndex;
          const p = result.equity_curve[idx];
          if (!p) return '';
          const stratGain = ((p.equity - result.initial_capital) / result.initial_capital * 100).toFixed(2);
          const benchGain = ((p.benchmark - result.initial_capital) / result.initial_capital * 100).toFixed(2);
          return `
            <div style="font-size:11px;padding:3px">
              <div style="font-weight:bold;color:#94A3B8;border-bottom:1px solid #334155;padding-bottom:3px;margin-bottom:4px">${p.date}</div>
              <div>策略净值: <span style="font-weight:bold;color:#818CF8;font-family:monospace">¥${p.equity.toLocaleString()} (${Number(stratGain) >= 0 ? '+' : ''}${stratGain}%)</span></div>
              <div>${benchSeriesName}: <span style="font-family:monospace;color:#94A3B8">¥${p.benchmark.toLocaleString()} (${Number(benchGain) >= 0 ? '+' : ''}${benchGain}%)</span></div>
              <div>当前回撤: <span style="font-family:monospace;color:#34D399">${p.drawdown_pct.toFixed(2)}%</span></div>
              <div>可用现金: <span style="font-family:monospace;color:#CBD5E1">¥${p.cash.toLocaleString()}</span> | 持股: ${p.position_count}只</div>
            </div>
          `;
        }
      },
      legend: {
        data: ['策略净值资产', benchSeriesName, '水下动态回撤%'],
        textStyle: { color: '#94A3B8', fontSize: 11 },
        top: 0
      },
      grid: [
        { left: '5%', right: '3%', top: '8%', height: '58%' },
        { left: '5%', right: '3%', top: '74%', height: '20%' }
      ],
      xAxis: [
        { 
          type: 'category', 
          data: dates, 
          gridIndex: 0, 
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { color: '#64748B', fontSize: 10 }
        },
        { 
          type: 'category', 
          data: dates, 
          gridIndex: 1, 
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { show: false }
        }
      ],
      yAxis: [
        { 
          scale: true, 
          gridIndex: 0, 
          splitLine: { lineStyle: { color: '#1E293B' } }, 
          axisLabel: { color: '#64748B', fontSize: 10, formatter: (v: number) => `¥${Math.round(v).toLocaleString()}` } 
        },
        { 
          scale: true, 
          gridIndex: 1, 
          max: 0,
          splitNumber: 2, 
          splitLine: { lineStyle: { color: '#1E293B' } }, 
          axisLabel: { color: '#64748B', fontSize: 9, formatter: (v: number) => `${v.toFixed(0)}%` } 
        }
      ],
      dataZoom: [
        { type: 'inside', xAxisIndex: [0, 1] },
        { 
          type: 'slider', 
          xAxisIndex: [0, 1], 
          bottom: 0, 
          height: 16, 
          borderColor: '#334155', 
          fillerColor: 'rgba(99, 102, 241, 0.15)',
          textStyle: { color: '#64748B', fontSize: 9 }
        }
      ],
      series: [
        {
          name: '策略净值资产',
          type: 'line',
          data: stratValues,
          smooth: true,
          lineStyle: { width: 2.2, color: '#6366F1' },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(99, 102, 241, 0.3)' },
                { offset: 1, color: 'rgba(99, 102, 241, 0.0)' }
              ]
            }
          },
          symbol: 'none'
        },
        {
          name: benchSeriesName,
          type: 'line',
          data: benchValues,
          smooth: true,
          lineStyle: { width: 1.5, color: '#64748B', type: 'dashed' },
          symbol: 'none'
        },
        {
          name: '水下动态回撤%',
          type: 'line',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: drawdowns,
          lineStyle: { width: 1, color: '#10B981' },
          areaStyle: { color: 'rgba(16, 185, 129, 0.25)' },
          symbol: 'none'
        }
      ]
    };
  }, [result]);

  // Build Interactive K-Line Chart Option with B/S MarkPoints & DataZoom
  const klineOption = useMemo(() => {
    if (!klineRecords || klineRecords.length === 0) return {};

    const dates = klineRecords.map(r => r.date);
    const candlestickData = klineRecords.map(r => [r.open, r.close, r.low, r.high]);
    const ma5 = klineRecords.map(r => r.ma5 || null);
    const ma10 = klineRecords.map(r => r.ma10 || null);
    const ma20 = klineRecords.map(r => r.ma20 || null);
    const volumes = klineRecords.map((r, i) => [i, r.volume, r.close >= r.open ? 1 : -1]);

    const markPoints: any[] = [];
    const markAreas: any[] = [];

    const activeDcaExecs = (result?.dca_executions || []).filter(e => e.symbol === activeChartSymbol);
    if (activeDcaExecs.length > 0) {
      // Dedicated DCA Visualization: render EVERY individual pyramid buy tranche & partial take-profit sell!
      activeDcaExecs.forEach((ev) => {
        const isBuy = ev.action === 'BUY';
        const isWin = (ev.net_profit || 0) > 0;
        markPoints.push({
          name: `${isBuy ? '定投买入' : '分批止盈'} #${ev.event_id}`,
          coord: [ev.date, ev.price],
          value: `${isBuy ? `B${ev.tranche_no}` : `S${ev.tranche_no}`} ¥${ev.price.toFixed(2)}`,
          symbol: 'pin',
          symbolSize: isBuy ? 36 : 42,
          itemStyle: {
            color: isBuy ? '#10B981' : (isWin ? '#F43F5E' : '#64748B'),
            borderColor: isBuy ? '#059669' : (isWin ? '#E11D48' : '#475569'),
            borderWidth: 1.5,
            shadowBlur: 6,
            shadowColor: isBuy ? 'rgba(16, 185, 129, 0.45)' : 'rgba(244, 63, 94, 0.45)'
          },
          label: {
            color: '#FFFFFF',
            fontSize: 9,
            fontWeight: 'bold',
            offset: [0, -2]
          },
          tooltip: {
            formatter: () => {
              if (isBuy) {
                return `
                  <div style="font-size:12px;padding:4px">
                    <div style="font-weight:bold;color:#10B981;margin-bottom:4px">🟢 定投第 ${ev.tranche_no} 笔买入 (成交: ¥${ev.price.toFixed(3)})</div>
                    <div>日期: ${ev.date}</div>
                    <div>买入数量: ${ev.shares} 股 (金额 ¥${ev.amount.toFixed(0)})</div>
                    <div>摊薄后持仓均价: <span style="color:#FDE047">¥${ev.avg_cost_after.toFixed(3)}</span></div>
                    <div>触发逻辑: <span style="color:#6EE7B7">${ev.reason}</span></div>
                  </div>
                `;
              }
              const color = isWin ? '#FB7185' : '#34D399';
              return `
                <div style="font-size:12px;padding:4px">
                  <div style="font-weight:bold;color:${color};margin-bottom:4px">🔴 分批止盈/卖出 S${ev.tranche_no} (成交: ¥${ev.price.toFixed(3)})</div>
                  <div>日期: ${ev.date}</div>
                  <div>卖出数量: ${ev.shares} 股 (摊薄成本 ¥${ev.avg_cost_after.toFixed(3)})</div>
                  <div>本批净收益: <span style="font-weight:bold;color:${color}">${(ev.return_pct || 0) > 0 ? `+${ev.return_pct}%` : `${ev.return_pct}%`} (¥${ev.net_profit})</span></div>
                  <div>离场原因: <span style="color:#CBD5E1">${ev.reason}</span></div>
                </div>
              `;
            }
          }
        });
      });
    } else {
      activeStockTrades.forEach((t) => {
      const isWin = t.net_profit > 0;
      const isSelected = selectedTradeId === t.trade_id;

      // Buy Marker (🟢 B)
      markPoints.push({
        name: `买入 #${t.trade_id}`,
        coord: [t.buy_date, t.buy_price],
        value: `B ¥${t.buy_price.toFixed(2)}`,
        symbol: 'pin',
        symbolSize: isSelected ? 46 : 38,
        itemStyle: {
          color: '#10B981',
          borderColor: isSelected ? '#FFFFFF' : '#059669',
          borderWidth: isSelected ? 3 : 1.5,
          shadowBlur: 8,
          shadowColor: 'rgba(16, 185, 129, 0.5)'
        },
        label: {
          color: '#FFFFFF',
          fontSize: 10,
          fontWeight: 'bold',
          offset: [0, -2]
        },
        tooltip: {
          formatter: () => {
            return `
              <div style="font-size:12px;padding:4px">
                <div style="font-weight:bold;color:#10B981;margin-bottom:4px">🟢 买入点 #${t.trade_id} (成交: ¥${t.buy_price})</div>
                <div>日期: ${t.buy_date}</div>
                <div>买入信号: <span style="color:#6EE7B7">${t.entry_signal || '战法买点成立'}</span></div>
                <div>买入数量: ${t.shares} 股</div>
              </div>
            `;
          }
        }
      });

      // Sell Marker (🔴 S)
      markPoints.push({
        name: `卖出 #${t.trade_id}`,
        coord: [t.sell_date, t.sell_price],
        value: `S ¥${t.sell_price.toFixed(2)}`,
        symbol: 'pin',
        symbolSize: isSelected ? 46 : 38,
        itemStyle: {
          color: isWin ? '#F43F5E' : '#64748B',
          borderColor: isSelected ? '#FFFFFF' : (isWin ? '#E11D48' : '#475569'),
          borderWidth: isSelected ? 3 : 1.5,
          shadowBlur: 8,
          shadowColor: isWin ? 'rgba(244, 63, 94, 0.5)' : 'rgba(100, 116, 139, 0.3)'
        },
        label: {
          color: '#FFFFFF',
          fontSize: 10,
          fontWeight: 'bold',
          offset: [0, -2]
        },
        tooltip: {
          formatter: () => {
            const color = isWin ? '#FB7185' : '#34D399';
            return `
              <div style="font-size:12px;padding:4px">
                <div style="font-weight:bold;color:${color};margin-bottom:4px">🔴 卖出点 #${t.trade_id} (成交: ¥${t.sell_price})</div>
                <div>日期: ${t.sell_date} (持股 ${t.holding_days} 天)</div>
                <div>净收益率: <span style="font-weight:bold;color:${color}">${t.return_pct > 0 ? `+${t.return_pct}%` : `${t.return_pct}%`} (¥${t.net_profit})</span></div>
                <div>离场原因: <span style="color:#CBD5E1">${t.exit_reason}</span></div>
                <div>规费滑点: ¥${t.total_fee}</div>
              </div>
            `;
          }
        }
      });

      // Shaded Holding Period MarkArea (from buy_date to sell_date)
      markAreas.push([
        {
          name: `#${t.trade_id} ${isWin ? `+${t.return_pct}%` : `${t.return_pct}%`}`,
          xAxis: t.buy_date,
          itemStyle: {
            color: isWin ? 'rgba(16, 185, 129, 0.12)' : 'rgba(239, 68, 68, 0.12)'
          },
          label: {
            show: true,
            position: 'top',
            color: isWin ? '#34D399' : '#F87171',
            fontSize: 10,
            fontFamily: 'monospace',
            fontWeight: 'bold'
          }
        },
        {
          xAxis: t.sell_date
        }
      ]);
      });
    }

    return {
      backgroundColor: 'transparent',
      animation: false,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', lineStyle: { color: '#6366F1', width: 1, type: 'dashed' } },
        backgroundColor: '#0F172A',
        borderColor: '#334155',
        borderWidth: 1,
        textStyle: { color: '#E2E8F0', fontSize: 11 },
        formatter: (params: any[]) => {
          if (!params || params.length === 0) return '';
          const idx = params[0].dataIndex;
          const r = klineRecords[idx];
          if (!r) return '';
          const isUp = r.close >= r.open;
          const colorClass = isUp ? '#EF4444' : '#10B981';

          let html = `<div style="font-weight:bold;margin-bottom:4px;border-bottom:1px solid #334155;padding-bottom:3px;color:#94A3B8">${r.date}</div>`;
          html += `<div style="display:grid;grid-template-columns:auto auto;gap:2px 14px;font-size:11px">`;
          html += `<span>收盘:</span><span style="font-weight:bold;color:${colorClass};font-family:monospace">¥${r.close.toFixed(2)} (${r.pct_chg >= 0 ? '+' : ''}${r.pct_chg.toFixed(2)}%)</span>`;
          html += `<span>开盘:</span><span style="font-family:monospace">¥${r.open.toFixed(2)}</span>`;
          html += `<span>最高:</span><span style="font-family:monospace">¥${r.high.toFixed(2)}</span>`;
          html += `<span>最低:</span><span style="font-family:monospace">¥${r.low.toFixed(2)}</span>`;
          if (r.ma5) html += `<span>MA5:</span><span style="color:#38BDF8;font-family:monospace">¥${r.ma5.toFixed(2)}</span>`;
          if (r.ma10) html += `<span>MA10:</span><span style="color:#F59E0B;font-family:monospace">¥${r.ma10.toFixed(2)}</span>`;
          if (r.ma20) html += `<span>MA20:</span><span style="color:#EC4899;font-family:monospace">¥${r.ma20.toFixed(2)}</span>`;
          html += `</div>`;
          return html;
        }
      },
      legend: {
        data: ['日K线', 'MA5', 'MA10', 'MA20'],
        textStyle: { color: '#94A3B8', fontSize: 11 },
        top: 0
      },
      grid: [
        { left: '4%', right: '3%', top: '8%', height: '62%' },
        { left: '4%', right: '3%', top: '75%', height: '18%' }
      ],
      xAxis: [
        { 
          type: 'category', 
          data: dates, 
          gridIndex: 0, 
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { color: '#64748B', fontSize: 10 }
        },
        { 
          type: 'category', 
          data: dates, 
          gridIndex: 1, 
          axisLine: { lineStyle: { color: '#334155' } },
          axisLabel: { show: false }
        }
      ],
      yAxis: [
        { 
          scale: true, 
          gridIndex: 0, 
          splitLine: { lineStyle: { color: '#1E293B' } }, 
          axisLabel: { color: '#64748B', fontSize: 10, formatter: (v: number) => `¥${v.toFixed(1)}` } 
        },
        { 
          scale: true, 
          gridIndex: 1, 
          splitNumber: 2, 
          splitLine: { lineStyle: { color: '#1E293B' } }, 
          axisLabel: { show: false } 
        }
      ],
      dataZoom: [
        { type: 'inside', xAxisIndex: [0, 1] },
        { 
          type: 'slider', 
          xAxisIndex: [0, 1], 
          bottom: 0, 
          height: 16, 
          borderColor: '#334155', 
          fillerColor: 'rgba(99, 102, 241, 0.15)',
          textStyle: { color: '#64748B', fontSize: 9 }
        }
      ],
      series: [
        {
          name: '日K线',
          type: 'candlestick',
          data: candlestickData,
          itemStyle: {
            color: '#EF4444',
            color0: '#10B981',
            borderColor: '#EF4444',
            borderColor0: '#10B981'
          },
          markPoint: {
            data: markPoints
          },
          markArea: {
            data: markAreas
          }
        },
        { name: 'MA5', type: 'line', data: ma5, smooth: true, lineStyle: { width: 1.2, color: '#38BDF8' }, symbol: 'none' },
        { name: 'MA10', type: 'line', data: ma10, smooth: true, lineStyle: { width: 1.2, color: '#F59E0B' }, symbol: 'none' },
        { name: 'MA20', type: 'line', data: ma20, smooth: true, lineStyle: { width: 1.2, color: '#EC4899' }, symbol: 'none' },
        {
          name: '成交量',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: volumes.map((v) => ({
            value: v[1],
            itemStyle: { color: v[2] === 1 ? '#EF4444' : '#10B981' }
          }))
        }
      ]
    };
  }, [klineRecords, activeStockTrades, selectedTradeId, result, activeChartSymbol]);

  const renderAIOptimizeCard = () => {
    if (!aiOptimizeResult) return null;
    const isDcaOpt = Boolean(aiOptimizeResult.is_dca || aiOptimizeResult.recommended_params?.dca_interval_days != null);
    const targetSid =
      aiOptimizeResult.recommended_strategy_id && aiOptimizeResult.recommended_strategy_id.endsWith('_DCA')
        ? aiOptimizeResult.recommended_strategy_id
        : activeDcaStrategyId;
    const targetStratObj = strategies.find((s) => s.id === targetSid);
    const targetStratLabel = targetStratObj?.name || targetSid;
    const targetCurDca: DcaParams =
      dcaParamsByStrategy[targetSid] ||
      DEFAULT_DCA_PARAMS_BY_STRATEGY[targetSid] ||
      activeDcaParams;
    const vm = aiOptimizeResult.verified_metrics;

    return (
      <div className="p-4 rounded-xl bg-gradient-to-br from-purple-950/40 via-indigo-950/30 to-slate-950 border border-purple-500/40 shadow-xl space-y-3.5 animate-in fade-in duration-200">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-purple-500/20 pb-2.5">
          <div className="flex items-center gap-2">
            <div className="w-7 h-7 rounded-lg bg-purple-500/20 border border-purple-500/40 flex items-center justify-center text-purple-300">
              <Brain className="w-4 h-4" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h5 className="font-bold text-xs text-purple-200">AI 量化投资总监 · 策略归因与调优方案</h5>
                {isDcaOpt && (
                  <span className="px-2 py-0.5 rounded-md bg-indigo-500/20 border border-indigo-400/40 text-indigo-200 text-[10px] font-semibold">
                    目标方案: {targetStratLabel}
                  </span>
                )}
              </div>
              <span className="text-[10px] text-purple-400/80 font-mono">基于大数定律、胜率盈亏比与尾部回撤控制模型（仅作用于目标策略，不覆盖其他方案）</span>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {prevDcaParamsByStrategy && (
              <button
                type="button"
                onClick={handleRollbackAIOptimization}
                disabled={isRunning || isComparing}
                className="px-3 py-1.5 rounded-xl bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/50 text-amber-200 font-bold text-xs flex items-center gap-1 cursor-pointer transition-all disabled:opacity-50"
              >
                <span>↩️ 撤销本次调优 / 恢复上一组参数</span>
              </button>
            )}
            <button
              type="button"
              onClick={handleApplyAIOptimization}
              disabled={isRunning || isComparing}
              className="px-4 py-1.5 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white font-bold text-xs shadow-lg shadow-emerald-600/30 flex items-center gap-1.5 cursor-pointer transition-all disabled:opacity-50"
            >
              <Zap className="w-3.5 h-3.5 fill-white" />
              <span>⚡ 一键应用 AI 优化参数并再次回测</span>
            </button>
          </div>
        </div>

        {/* Closed-loop Backtest Verification Badge */}
        {vm && (
          <div
            className={`px-3 py-2 rounded-lg border text-xs flex flex-wrap items-center justify-between gap-2 ${
              vm.improved
                ? 'bg-emerald-950/40 border-emerald-500/40 text-emerald-200'
                : 'bg-amber-950/40 border-amber-500/40 text-amber-200'
            }`}
          >
            <div className="font-bold flex items-center gap-1.5">
              {vm.improved ? (
                <span>
                  ✅ 闭环回测实测对比：调优前{' '}
                  {vm.before?.total_return_pct != null ? `${vm.before.total_return_pct >= 0 ? '+' : ''}${vm.before.total_return_pct}%` : '--'}
                  {vm.before?.max_drawdown_pct != null ? ` (回撤 -${vm.before.max_drawdown_pct}%)` : ''}
                  {' → '}调优后{' '}
                  {vm.after?.total_return_pct != null ? `${vm.after.total_return_pct >= 0 ? '+' : ''}${vm.after.total_return_pct}%` : '--'}
                  {vm.after?.max_drawdown_pct != null ? ` (回撤 -${vm.after.max_drawdown_pct}%)` : ''}
                </span>
              ) : (
                <span>🛡️ 已拦截劣化方案，保留当前最优参数</span>
              )}
            </div>
            {vm.note && <span className="text-[11px] opacity-90">{vm.note}</span>}
          </div>
        )}

        {/* Diagnosis Summary */}
        <div className="p-2.5 rounded-lg bg-slate-900/80 border border-purple-900/30 text-xs text-purple-100 leading-relaxed font-sans">
          <strong className="text-purple-300">📊 诊断归因: </strong>
          {aiOptimizeResult.diagnosis_summary}
        </div>

        {/* Key Flaws */}
        {aiOptimizeResult.key_flaws?.length > 0 && (
          <div className="space-y-1">
            <span className="text-[11px] font-bold text-amber-300 flex items-center gap-1">
              <AlertTriangle className="w-3.5 h-3.5" />
              <span>当前参数的核心瓶颈:</span>
            </span>
            <ul className="text-[11px] text-slate-300 space-y-0.5 pl-4 list-disc">
              {aiOptimizeResult.key_flaws.map((f, i) => (
                <li key={i}>{f}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Parameter Comparison Table */}
        <div className="overflow-x-auto rounded-lg border border-purple-900/40">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="bg-slate-950/80 text-[10px] uppercase text-purple-300 border-b border-purple-900/40">
              <tr>
                <th className="py-1.5 px-3">参数维度</th>
                <th className="py-1.5 px-3">当前参数</th>
                <th className="py-1.5 px-3 text-emerald-400 font-bold">AI 推荐优化值</th>
                <th className="py-1.5 px-3">调整意图与量化依据</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-purple-900/20 text-[11px] font-mono">
              {isDcaOpt ? (
                <>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">定投频率 & 买入时机</td>
                    <td className="py-2 px-3 text-slate-400">
                      每 {targetCurDca.dca_interval_days} 日 ({targetCurDca.dca_weekday >= 0 ? ['周一','周二','周三','周四','周五'][targetCurDca.dca_weekday] : '不限星期'})
                    </td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">
                      每 {aiOptimizeResult.recommended_params.dca_interval_days ?? targetCurDca.dca_interval_days} 日 ({(aiOptimizeResult.recommended_params.dca_weekday ?? targetCurDca.dca_weekday) >= 0 ? ['周一','周二','周三','周四','周五'][(aiOptimizeResult.recommended_params.dca_weekday ?? targetCurDca.dca_weekday)!] : '不限星期'})
                    </td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">优化买入节奏，兼顾底部筹码收集与资金效率</td>
                  </tr>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">计划总定投份数</td>
                    <td className="py-2 px-3 text-slate-400">{targetCurDca.base_tranches} 份</td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">{aiOptimizeResult.recommended_params.base_tranches ?? targetCurDca.base_tranches} 份</td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">控制底部子弹分配密度，防止过早打光现金</td>
                  </tr>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">最高允许买入历史分位</td>
                    <td className="py-2 px-3 text-slate-400">≤ {targetCurDca.max_entry_pct}%</td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">≤ {aiOptimizeResult.recommended_params.max_entry_pct ?? targetCurDca.max_entry_pct}%</td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">过滤高位假反转，只在历史低估/合理偏低区定投</td>
                  </tr>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">三档分批止盈梯度</td>
                    <td className="py-2 px-3 text-slate-400">
                      +{(targetCurDca.tp1_pct * 100).toFixed(0)}% / +{(targetCurDca.tp2_pct * 100).toFixed(0)}% / 回撤{(targetCurDca.tail_drawdown_pct * 100).toFixed(0)}%
                    </td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">
                      +{((aiOptimizeResult.recommended_params.tp1_pct ?? targetCurDca.tp1_pct) * 100).toFixed(0)}% / +{((aiOptimizeResult.recommended_params.tp2_pct ?? targetCurDca.tp2_pct) * 100).toFixed(0)}% / 回撤{((aiOptimizeResult.recommended_params.tail_drawdown_pct ?? targetCurDca.tail_drawdown_pct) * 100).toFixed(0)}%
                    </td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">上升通道阶梯收割，避免坐过山车</td>
                  </tr>
                </>
              ) : (
                <>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">硬止损阈值</td>
                    <td className="py-2 px-3 text-slate-400">{(hardStopLossPct * 100).toFixed(1)}%</td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">
                      {((aiOptimizeResult.recommended_params.hard_stop_loss_pct ?? hardStopLossPct) * 100).toFixed(1)}%
                    </td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">
                      {(aiOptimizeResult.recommended_params.hard_stop_loss_pct ?? hardStopLossPct) > hardStopLossPct ? '放宽防线，减少日间正常震荡洗盘' : '收紧防线，压低尾部黑天鹅回撤'}
                    </td>
                  </tr>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">目标止盈阈值</td>
                    <td className="py-2 px-3 text-slate-400">{(targetProfitPct * 100).toFixed(1)}%</td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">
                      {((aiOptimizeResult.recommended_params.target_profit_pct ?? targetProfitPct) * 100).toFixed(1)}%
                    </td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">
                      {(aiOptimizeResult.recommended_params.target_profit_pct ?? targetProfitPct) > targetProfitPct ? '调高止盈线，让波段主升浪利润充分奔跑' : '适度收割，防范利润过大回吐'}
                    </td>
                  </tr>
                  <tr>
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">最大并发持仓</td>
                    <td className="py-2 px-3 text-slate-400">{maxPositions} 只</td>
                    <td className="py-2 px-3 text-emerald-300 font-bold">
                      {aiOptimizeResult.recommended_params.max_positions} 只
                    </td>
                    <td className="py-2 px-3 font-sans text-slate-400 text-[10px]">
                      {aiOptimizeResult.recommended_params.max_positions < maxPositions ? '集中优势兵力，减少弱势个股拖累' : '适当分散风险'}
                    </td>
                  </tr>
                </>
              )}
            </tbody>
          </table>
        </div>

        {/* Rationale & Market Advice */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11px]">
          <div className="p-2.5 rounded-lg bg-slate-950/60 border border-slate-800 text-slate-300 space-y-1">
            <span className="font-bold text-indigo-300 block">💡 调优理论依据:</span>
            <p className="text-slate-400 leading-normal">{aiOptimizeResult.rationale}</p>
          </div>
          <div className="p-2.5 rounded-lg bg-slate-950/60 border border-slate-800 text-slate-300 space-y-1">
            <span className="font-bold text-emerald-300 block">🛡️ 市场适用环境:</span>
            <p className="text-slate-400 leading-normal">{aiOptimizeResult.market_regime_advice}</p>
          </div>
        </div>

        <div className="pt-1 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10px] text-purple-300/80">
            🎯 预期调优效果: 胜率 {aiOptimizeResult.expected_impact?.win_rate} | 盈亏比 {aiOptimizeResult.expected_impact?.profit_loss_ratio} | 回撤 {aiOptimizeResult.expected_impact?.max_drawdown}
          </span>
          <div className="flex items-center gap-2">
            {prevDcaParamsByStrategy && (
              <button
                type="button"
                onClick={handleRollbackAIOptimization}
                disabled={isRunning || isComparing}
                className="px-3.5 py-2 rounded-xl bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/50 text-amber-200 font-bold text-xs cursor-pointer transition-all disabled:opacity-50"
              >
                ↩️ 撤销本次调优
              </button>
            )}
            <button
              type="button"
              onClick={handleApplyAIOptimization}
              disabled={isRunning || isComparing}
              className="px-5 py-2 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white font-bold text-xs shadow-lg shadow-emerald-600/30 flex items-center gap-1.5 cursor-pointer transition-all disabled:opacity-50"
            >
              <Zap className="w-3.5 h-3.5 fill-white" />
              <span>⚡ 一键应用并重新回测</span>
            </button>
          </div>
        </div>
      </div>
    );
  };

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 bg-black/80 backdrop-blur-md overflow-y-auto">
      <div className="relative w-full max-w-6xl max-h-[94vh] surface-card rounded-2xl border border-slate-800 shadow-2xl flex flex-col overflow-hidden bg-slate-950 text-slate-100">
        
        {/* Header */}
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between bg-slate-900/70 flex-shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-indigo-500/20 to-purple-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
              <Scale className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="font-bold text-base text-slate-100">专业级 A 股量化策略回测与验证工作台</h2>
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/30 font-mono">
                  防未来函数 · 真实摩擦 · 大数定律
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                信号收盘确认→次日(t+1)开盘滑点成交 · 涨跌停与科创200股硬约束 · 对标沪深300真实指数基准
              </p>
            </div>
          </div>
          <button 
            onClick={onClose}
            className="p-1.5 rounded-xl text-slate-400 hover:text-slate-200 hover:bg-slate-800 transition-colors cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-5">

          {/* Top Quick Settings Bar */}
          <div className="p-3.5 rounded-xl bg-slate-900/80 border border-slate-800 space-y-3">
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
              
              {/* 1. Strategy Selector */}
              <div>
                <label className="block text-[11px] font-semibold text-slate-300 mb-1 flex items-center gap-1">
                  <Zap className="w-3.5 h-3.5 text-amber-400" />
                  <span>核心战法</span>
                </label>
                <select
                  value={selectedStrategyId}
                  onChange={(e) => setSelectedStrategyId(e.target.value)}
                  className="w-full text-xs rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                >
                  {strategies.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.tier} | {s.name}
                    </option>
                  ))}
                </select>
              </div>

              {/* 2. Target Pool or Single Symbol */}
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-[11px] font-semibold text-slate-300 flex items-center gap-1">
                    <Layers className="w-3.5 h-3.5 text-indigo-400" />
                    <span>标的范围</span>
                  </label>
                  <div className="flex text-[10px] font-medium bg-slate-950 rounded-lg p-0.5 border border-slate-800">
                    <button
                      type="button"
                      onClick={() => setTargetType('POOL')}
                      className={`px-2 py-0.5 rounded-md transition-colors ${
                        targetType === 'POOL' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      股票池
                    </button>
                    <button
                      type="button"
                      onClick={() => setTargetType('SINGLE')}
                      className={`px-2 py-0.5 rounded-md transition-colors ${
                        targetType === 'SINGLE' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      单股
                    </button>
                  </div>
                </div>

                {targetType === 'POOL' ? (
                  <div>
                    <select
                      value={selectedPoolId}
                      onChange={(e) => setSelectedPoolId(e.target.value)}
                      className="w-full text-xs rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                    >
                      {pools.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                    <div className="flex items-center gap-1 text-[10px] text-emerald-400 mt-1">
                      <Sparkles className="w-3 h-3" />
                      <span>已启用多线程并发加速 (毫秒级测算前20只核心)</span>
                    </div>
                  </div>
                ) : (
                  <div>
                    <input
                      type="text"
                      value={singleSymbol}
                      onChange={(e) => setSingleSymbol(e.target.value)}
                      placeholder="6位代码 (如 600519)"
                      className="w-full text-xs font-mono rounded-xl bg-slate-950 border border-slate-700 px-3 py-2 text-slate-200 focus:outline-none focus:border-indigo-500"
                    />
                    <div className="flex items-center gap-2 mt-1 text-[10px] text-slate-400">
                      <span>快捷标的:</span>
                      <button type="button" onClick={() => setSingleSymbol('600519')} className="text-slate-300 hover:text-indigo-400 underline">茅台</button>
                      <button type="button" onClick={() => setSingleSymbol('300750')} className="text-slate-300 hover:text-indigo-400 underline">宁德</button>
                      <button type="button" onClick={() => setSingleSymbol('688981')} className="text-slate-300 hover:text-indigo-400 underline">中芯</button>
                      <button type="button" onClick={() => setSingleSymbol('000001')} className="text-slate-300 hover:text-indigo-400 underline">平安</button>
                    </div>
                  </div>
                )}
              </div>

              {/* 3. Time Horizon with Custom Range */}
              <div className="space-y-1">
                <div className="flex items-center justify-between mb-1">
                  <label className="text-[11px] font-semibold text-slate-300 flex items-center gap-1">
                    <Calendar className="w-3.5 h-3.5 text-emerald-400" />
                    <span>历史周期 / 区间</span>
                  </label>
                  <div className="flex text-[10px] font-medium bg-slate-950 rounded-lg p-0.5 border border-slate-800">
                    <button
                      type="button"
                      onClick={() => setTimeMode('PRESET')}
                      className={`px-2 py-0.5 rounded-md transition-colors ${
                        timeMode === 'PRESET' ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      预设
                    </button>
                    <button
                      type="button"
                      onClick={() => setTimeMode('CUSTOM_RANGE')}
                      className={`px-2 py-0.5 rounded-md transition-colors ${
                        timeMode === 'CUSTOM_RANGE' ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      自定义起止 📅
                    </button>
                  </div>
                </div>

                {timeMode === 'PRESET' ? (
                  <div className="grid grid-cols-4 gap-1">
                    {[
                      { label: '半年(120日)', val: 120 },
                      { label: '1年(250日)', val: 250 },
                      { label: '2年(500日)', val: 500 },
                      { label: '3年(750日)', val: 750 }
                    ].map((item) => (
                      <button
                        key={item.val}
                        type="button"
                        onClick={() => setDays(item.val)}
                        className={`text-[10px] py-1.5 rounded-lg border text-center transition-all ${
                          days === item.val
                            ? 'bg-indigo-600/30 border-indigo-500 text-indigo-300 font-bold'
                            : 'bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700'
                        }`}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="space-y-1">
                    <div className="grid grid-cols-2 gap-1.5">
                      <div>
                        <input
                          type="date"
                          value={startDate}
                          onChange={(e) => setStartDate(e.target.value)}
                          className="w-full text-[10px] font-mono rounded-lg bg-slate-950 border border-slate-700 px-2 py-1 text-slate-200 focus:outline-none focus:border-indigo-500"
                        />
                      </div>
                      <div>
                        <input
                          type="date"
                          value={endDate}
                          onChange={(e) => setEndDate(e.target.value)}
                          className="w-full text-[10px] font-mono rounded-lg bg-slate-950 border border-slate-700 px-2 py-1 text-slate-200 focus:outline-none focus:border-indigo-500"
                        />
                      </div>
                    </div>
                    <div className="flex items-center gap-1.5 text-[10px] text-slate-400 pt-0.5 overflow-x-auto">
                      <span className="flex-shrink-0 text-[9px] text-slate-500">快捷:</span>
                      <button 
                        type="button" 
                        onClick={() => {
                          const now = new Date();
                          const ytd = `${now.getFullYear()}-01-01`;
                          setStartDate(ytd);
                          setEndDate('');
                        }} 
                        className="text-indigo-400 hover:underline flex-shrink-0"
                      >
                        今年以来
                      </button>
                      <button 
                        type="button" 
                        onClick={() => {
                          setStartDate('2024-09-18');
                          setEndDate('');
                        }} 
                        className="text-amber-400 hover:underline flex-shrink-0"
                      >
                        2024牛市脉冲
                      </button>
                      <button 
                        type="button" 
                        onClick={() => {
                          setStartDate('2023-01-01');
                          setEndDate('2023-12-31');
                        }} 
                        className="text-slate-300 hover:underline flex-shrink-0"
                      >
                        2023全年
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {/* 4. Action Button */}
              <div className="flex items-end">
                <button
                  type="button"
                  onClick={() => executeBacktest()}
                  disabled={isRunning}
                  className="w-full py-2 rounded-xl bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white font-bold text-xs flex items-center justify-center gap-2 shadow-lg shadow-indigo-600/20 disabled:opacity-50 transition-all cursor-pointer"
                >
                  {isRunning ? (
                    <>
                      <RefreshCw className="w-4 h-4 animate-spin" />
                      <span>正在全量回测...</span>
                    </>
                  ) : (
                    <>
                      <Play className="w-4 h-4 fill-white" />
                      <span>启动量化回测</span>
                    </>
                  )}
                </button>
              </div>

            </div>

            {/* Quick Toolbar: 3-Way DCA PK + Save Backtest + Saved History */}
            <div className="pt-2 border-t border-slate-800/60 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleCompareThreeDCA()}
                  disabled={isComparing || isRunning}
                  className="px-3 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-300 font-bold text-[11px] flex items-center gap-1.5 transition-all cursor-pointer disabled:opacity-50"
                >
                  <Scale className={`w-3.5 h-3.5 ${isComparing ? 'animate-spin' : ''}`} />
                  <span>{isComparing ? '正在三方案PK...' : '⚖️ 三种定投方案一键PK'}</span>
                </button>

                {result && (
                  <button
                    type="button"
                    onClick={handleSaveCurrentBacktest}
                    disabled={isSavingRecord}
                    className="px-3 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 font-bold text-[11px] flex items-center gap-1.5 transition-all cursor-pointer disabled:opacity-50"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>{isSavingRecord ? '保存中...' : '💾 保存本次回测'}</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={() => { setShowSavedHistory(!showSavedHistory); if (!showSavedHistory) fetchSavedRecords(); }}
                  className={`px-3 py-1.5 rounded-lg border text-[11px] font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
                    showSavedHistory
                      ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                      : 'bg-slate-950 border-slate-700 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  <Layers className="w-3.5 h-3.5" />
                  <span>📚 历史保存记录 ({savedRecords.length})</span>
                </button>

                {saveToast && (
                  <span className="text-[11px] text-emerald-400 font-bold animate-pulse">{saveToast}</span>
                )}
              </div>

              {isDcaStrategy && (
                <div className="flex flex-wrap items-center gap-2 text-[10px] font-mono text-indigo-300/90">
                  <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/30">
                    频率: {dcaIntervalDays === 1 ? '每日' : dcaIntervalDays === 3 ? '每3日' : dcaIntervalDays === 5 ? '每周' : dcaIntervalDays === 10 ? '双周' : '每月'}
                    {dcaWeekday >= 0 ? `(${['周一','周二','周三','周四','周五'][dcaWeekday]})` : ''}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/30">份数: {baseTranches}份</span>
                  <span className="px-2 py-0.5 rounded bg-emerald-950/70 border border-emerald-500/30 text-emerald-300">
                    每次: {perInstallmentAmount > 0 ? `¥${perInstallmentAmount.toLocaleString('zh-CN')}` : `自动(约¥${Math.round(initialCapital / Math.max(targetType === 'SINGLE' ? 1 : dcaMaxPositions, 1) / Math.max(baseTranches, 1)).toLocaleString('zh-CN')})`}
                  </span>
                  <span className="px-2 py-0.5 rounded bg-indigo-950/70 border border-indigo-500/30">分位≤{maxEntryPct}%</span>
                  <button
                    type="button"
                    onClick={() => setActiveTab('PARAMS')}
                    className="text-amber-300 hover:underline font-sans cursor-pointer"
                  >
                    调定投参数 →
                  </button>
                </div>
              )}
            </div>

            {/* Current Strategy Logic Quick Text */}
            {currentStrategy && (
              <div className="text-[11px] text-indigo-200/90 pt-1.5 border-t border-slate-800/60 flex items-center gap-2">
                <span className="w-1.5 h-1.5 rounded-full bg-indigo-400 flex-shrink-0"></span>
                <span className="truncate">
                  <strong className="text-indigo-300 font-semibold">{currentStrategy.name}: </strong>
                  {currentStrategy.description}
                </span>
              </div>
            )}
          </div>

          {/* Saved Backtest History Drawer */}
          {showSavedHistory && (
            <div className="p-4 rounded-2xl bg-slate-900/95 border border-indigo-500/40 space-y-2.5">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold text-indigo-300">📚 已保存的历史回测记录（可对比与一键复用参数重跑）</h4>
                <button type="button" onClick={() => setShowSavedHistory(false)} className="text-slate-400 hover:text-white text-xs cursor-pointer">收起</button>
              </div>
              {savedRecords.length === 0 ? (
                <p className="text-xs text-slate-400 py-2">暂无保存记录。运行回测后点击【💾 保存本次回测】即可沉淀记录用于多轮调参对比。</p>
              ) : (
                <div className="overflow-x-auto max-h-60 overflow-y-auto rounded-xl border border-slate-800">
                  <table className="w-full text-left text-[11px] text-slate-300 font-mono">
                    <thead className="bg-slate-950 text-[10px] text-slate-400 border-b border-slate-800 sticky top-0">
                      <tr>
                        <th className="py-2 px-2.5">保存时间</th>
                        <th className="py-2 px-2.5">战法 / 标的</th>
                        <th className="py-2 px-2.5">关键参数</th>
                        <th className="py-2 px-2.5">累计收益 / Alpha</th>
                        <th className="py-2 px-2.5">最大回撤 / 夏普</th>
                        <th className="py-2 px-2.5 text-right">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {savedRecords.map(rec => (
                        <tr key={rec.id} className="hover:bg-slate-800/40">
                          <td className="py-2 px-2.5 text-slate-400">{rec.created_at}</td>
                          <td className="py-2 px-2.5 font-sans">
                            <div className="font-bold text-slate-100">{rec.strategy_name}</div>
                            <div className="text-[10px] text-slate-400">{rec.target_desc} ({rec.test_days}日)</div>
                          </td>
                          <td className="py-2 px-2.5 text-[10px] text-indigo-300">
                            {rec.is_dca
                              ? `每${rec.params?.dca_interval_days || 10}日 / ${rec.params?.base_tranches || 8}份${Number(rec.params?.per_installment_amount || 0) > 0 ? ` / 每次¥${Number(rec.params.per_installment_amount).toLocaleString('zh-CN')}` : ''} / 分位≤${rec.params?.max_entry_pct || 55}%`
                              : `止损${((rec.params?.hard_stop_loss_pct || 0.07)*100).toFixed(1)}% / 止盈${((rec.params?.target_profit_pct || 0.15)*100).toFixed(0)}%`}
                          </td>
                          <td className="py-2 px-2.5">
                            <span className={rec.total_return_pct >= 0 ? 'text-rose-400 font-bold' : 'text-emerald-400 font-bold'}>
                              {rec.total_return_pct >= 0 ? `+${rec.total_return_pct}%` : `${rec.total_return_pct}%`}
                            </span>
                            <span className="text-[10px] text-slate-400 ml-1">(α {rec.alpha_pct >= 0 ? `+${rec.alpha_pct}%` : `${rec.alpha_pct}%`})</span>
                          </td>
                          <td className="py-2 px-2.5">
                            <span className="text-amber-300">-{rec.max_drawdown_pct}%</span>
                            <span className="text-slate-400 ml-1.5">SR {rec.sharpe_ratio}</span>
                          </td>
                          <td className="py-2 px-2.5 text-right space-x-1.5">
                            <button
                              type="button"
                              onClick={() => handleReplaySavedRecord(rec)}
                              className="px-2 py-0.5 rounded bg-indigo-600/30 hover:bg-indigo-600 text-indigo-200 text-[10px] cursor-pointer"
                            >
                              复用重跑
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteSavedRecord(rec.id)}
                              className="px-2 py-0.5 rounded bg-slate-800 hover:bg-rose-600/40 text-slate-400 hover:text-rose-300 text-[10px] cursor-pointer"
                            >
                              删除
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {/* 3-Way DCA Arena Comparison Card */}
          {compareResult && compareResult.comparisons?.length > 0 && (
            <div className="p-4 rounded-2xl bg-gradient-to-br from-amber-950/30 via-slate-900 to-indigo-950/30 border border-amber-500/40 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="text-xs font-bold text-amber-300 flex items-center gap-1.5">
                    <Award className="w-4 h-4" />
                    <span>⚖️ 三种长线 ETF 定投方案同台 PK 结果 ({compareResult.target_desc} · {compareResult.date_range_desc})</span>
                  </h4>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    综合性价比冠军：<strong className="text-emerald-300">{compareResult.winner_strategy_name}</strong>（综合评分兼顾收益、夏普与最大回撤）
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  {prevDcaParamsByStrategy && (
                    <button
                      type="button"
                      onClick={handleRollbackAIOptimization}
                      disabled={isComparing || isRunning}
                      className="px-2.5 py-1.5 rounded-xl bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/50 text-amber-200 font-bold text-xs cursor-pointer disabled:opacity-50"
                    >
                      ↩️ 撤销上次调优
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleAIOptimize(true)}
                    disabled={isOptimizing}
                    className="px-3 py-1.5 rounded-xl bg-purple-600/40 hover:bg-purple-600/60 border border-purple-400/50 text-purple-100 font-bold text-xs flex items-center gap-1.5 cursor-pointer"
                  >
                    <Brain className={`w-3.5 h-3.5 ${isOptimizing ? 'animate-spin' : ''}`} />
                    <span>{isOptimizing ? 'AI 联合诊断中...' : '🤖 让AI联合比对并调优定投参数'}</span>
                  </button>
                  <button type="button" onClick={() => setCompareResult(null)} className="text-slate-400 hover:text-white text-xs cursor-pointer">关闭</button>
                </div>
              </div>

              <div className="overflow-x-auto rounded-xl border border-slate-800">
                <table className="w-full text-left text-xs text-slate-300 font-mono">
                  <thead className="bg-slate-950/90 text-[10px] text-slate-400 border-b border-slate-800">
                    <tr>
                      <th className="py-2 px-3">定投方案</th>
                      <th className="py-2 px-3">累计收益 / 年化</th>
                      <th className="py-2 px-3">超额 Alpha</th>
                      <th className="py-2 px-3">最大回撤</th>
                      <th className="py-2 px-3">夏普比率</th>
                      <th className="py-2 px-3">定投 / 分批止盈</th>
                      <th className="py-2 px-3 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {compareResult.comparisons.map((c) => {
                      const isWinner = c.strategy_id === compareResult.winner_strategy_id;
                      return (
                        <tr key={c.strategy_id} className={isWinner ? 'bg-emerald-950/25' : 'hover:bg-slate-800/40'}>
                          <td className="py-2.5 px-3 font-sans">
                            <span className="font-bold text-slate-100">{isWinner ? '🏆 ' : ''}{c.strategy_name}</span>
                          </td>
                          <td className="py-2.5 px-3">
                            <span className={c.total_return_pct >= 0 ? 'text-rose-400 font-bold' : 'text-emerald-400 font-bold'}>
                              {c.total_return_pct >= 0 ? `+${c.total_return_pct}%` : `${c.total_return_pct}%`}
                            </span>
                            <span className="text-[10px] text-slate-400 ml-1">({c.annualized_return_pct >= 0 ? `+${c.annualized_return_pct}%` : `${c.annualized_return_pct}%`}/年)</span>
                          </td>
                          <td className="py-2.5 px-3">{c.alpha_pct >= 0 ? `+${c.alpha_pct}%` : `${c.alpha_pct}%`}</td>
                          <td className="py-2.5 px-3 text-amber-300 font-bold">-{c.max_drawdown_pct}%</td>
                          <td className="py-2.5 px-3">{c.sharpe_ratio}</td>
                          <td className="py-2.5 px-3 text-[11px]">{c.total_dca_buys} 笔买 / {c.partial_tp_count} 次止盈</td>
                          <td className="py-2.5 px-3 text-right">
                            <button
                              type="button"
                              onClick={() => { setSelectedStrategyId(c.strategy_id); executeBacktest({ strategy_id: c.strategy_id }); }}
                              className="px-2.5 py-1 rounded-lg bg-indigo-600/30 hover:bg-indigo-600 text-indigo-200 text-[10px] cursor-pointer"
                            >
                              查看明细
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* AI Optimization Card when no single-strategy result exists yet (e.g. direct PK -> AI Optimize) */}
          {!result && aiOptimizeResult && renderAIOptimizeCard()}

          {/* Error Message */}
          {error && (
            <div className="p-3.5 rounded-xl bg-rose-950/40 border border-rose-800 text-rose-300 text-xs flex items-center justify-between">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                <span>{error}</span>
              </div>
              <button
                type="button"
                onClick={() => executeBacktest()}
                className="px-2.5 py-1 text-[11px] bg-rose-800/80 hover:bg-rose-700 rounded-lg text-white font-semibold transition-colors cursor-pointer"
              >
                重试
              </button>
            </div>
          )}

          {/* Loading Indicator State */}
          {isRunning && !result && (
            <div className="py-24 flex flex-col items-center justify-center space-y-4">
              <div className="w-14 h-14 rounded-2xl bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 animate-pulse">
                <RefreshCw className="w-7 h-7 animate-spin" />
              </div>
              <div className="text-center space-y-1">
                <h4 className="text-sm font-bold text-slate-100">正在执行 A 股严肃量化历史回测</h4>
                <p className="text-xs text-slate-400">
                  严防未来函数 · 逐日复盘 · 模拟 T+1 交易锁 · 扣除单边 0.05% 印花税与滑点
                </p>
              </div>
            </div>
          )}

          {/* Empty / Welcome State if not yet run */}
          {!result && !isRunning && (
            <div className="py-12 px-6 rounded-2xl bg-slate-900/50 border border-slate-800/80 text-center space-y-6">
              <div className="w-16 h-16 rounded-2xl bg-gradient-to-br from-indigo-500/20 to-purple-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 mx-auto shadow-inner">
                <Scale className="w-8 h-8" />
              </div>
              
              <div className="max-w-xl mx-auto space-y-2">
                <h3 className="text-base font-bold text-slate-100">量化策略验证准备就绪</h3>
                <p className="text-xs text-slate-400 leading-relaxed">
                  选择上方战法模型并点击【启动量化回测】，系统将使用真实历史行情，为您生成对标专业量化平台的资产净值走势、水下回撤图、K线买卖点明细与月度胜率热力矩阵。
                </p>
              </div>

              {/* 4 Strategy Quick Cards */}
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3 max-w-4xl mx-auto text-left">
                {DEFAULT_STRATEGIES.map((s) => (
                  <div
                    key={s.id}
                    onClick={() => {
                      setSelectedStrategyId(s.id);
                      executeBacktest({ strategy_id: s.id });
                    }}
                    className={`p-3 rounded-xl border transition-all cursor-pointer ${
                      selectedStrategyId === s.id
                        ? 'bg-indigo-950/40 border-indigo-500 shadow-lg shadow-indigo-600/20'
                        : 'bg-slate-900/80 border-slate-800 hover:border-slate-700'
                    }`}
                  >
                    <span className="text-[10px] font-bold text-indigo-400 block mb-1">{s.tier}</span>
                    <h5 className="font-bold text-xs text-slate-200 mb-1">{s.name}</h5>
                    <p className="text-[10px] text-slate-400 leading-normal line-clamp-3">{s.description}</p>
                    <div className="mt-2.5 pt-2 border-t border-slate-800/60 flex items-center justify-between text-[10px] text-indigo-300 font-medium">
                      <span>点击即刻测算</span>
                      <ArrowUpRight className="w-3 h-3" />
                    </div>
                  </div>
                ))}
              </div>

              {/* Primary Call to Action Button */}
              <div>
                <button
                  type="button"
                  onClick={() => executeBacktest()}
                  className="px-8 py-3 rounded-xl bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white font-bold text-xs shadow-xl shadow-indigo-600/30 cursor-pointer inline-flex items-center gap-2"
                >
                  <Play className="w-4 h-4 fill-white" />
                  <span>一键启动默认回测 (周线MA5+KDJ21战法)</span>
                </button>
              </div>
            </div>
          )}

          {/* Main Professional Quant Workspace (Results Area) */}
          {result && (
            <div className="space-y-4">

              {/* Assessment Banner with exact date range */}
              <div className="p-3.5 rounded-xl bg-gradient-to-r from-slate-900 via-indigo-950/40 to-slate-900 border border-indigo-900/50 space-y-1.5">
                <div className="flex items-center justify-between text-[11px] text-indigo-300 font-mono border-b border-indigo-900/30 pb-1">
                  <span>📅 回测实测时间区间: {result.date_range_desc || `${result.start_date || ''} 至 ${result.end_date || ''} (共 ${result.test_days} 个交易日)`}</span>
                  <span className="text-slate-400">{result.target_desc}</span>
                </div>
                <div className="text-xs leading-relaxed text-slate-200 whitespace-pre-line font-sans">
                  {result.assessment_summary}
                </div>
              </div>

              {/* Mainstream 10-Metric Comprehensive Matrix */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                
                {/* 1. 累计收益率 */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <TrendingUp className="w-3 h-3 text-indigo-400" />
                    <span>累计收益率</span>
                  </span>
                  <div className="my-1">
                    <span className={`text-lg font-mono font-bold ${
                      result.total_return_pct >= 0 ? 'text-rose-400' : 'text-emerald-400'
                    }`}>
                      {result.total_return_pct >= 0 ? `+${result.total_return_pct}%` : `${result.total_return_pct}%`}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    Alpha: {result.alpha_pct >= 0 ? `+${result.alpha_pct}%` : `${result.alpha_pct}%`}
                  </span>
                </div>

                {/* 2. 年化收益 CAGR */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <Activity className="w-3 h-3 text-purple-400" />
                    <span>年化 CAGR</span>
                  </span>
                  <div className="my-1">
                    <span className={`text-lg font-mono font-bold ${
                      result.annualized_return_pct >= 0 ? 'text-rose-400' : 'text-emerald-400'
                    }`}>
                      {result.annualized_return_pct >= 0 ? `+${result.annualized_return_pct}%` : `${result.annualized_return_pct}%`}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    沪深300同期: {result.benchmark_return_pct >= 0 ? `+${result.benchmark_return_pct}%` : `${result.benchmark_return_pct}%`}
                  </span>
                </div>

                {/* 3. 真实胜率 */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <Award className="w-3 h-3 text-amber-400" />
                    <span>真实胜率</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-amber-300">
                      {result.win_rate}%
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    {result.winning_trades_count}胜 / {result.losing_trades_count}负 (共{result.total_trades}单)
                  </span>
                </div>

                {/* 4. 🌟 核心盈亏比 */}
                <div className="p-3 rounded-xl bg-gradient-to-br from-indigo-950/50 to-slate-900 border border-indigo-700/60 flex flex-col justify-between">
                  <span className="text-[11px] text-indigo-300 font-semibold flex items-center gap-1">
                    <Scale className="w-3 h-3 text-indigo-400" />
                    <span>核心盈亏比</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-indigo-200">
                      {result.profit_loss_ratio} : 1
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-400 font-mono">
                    赢+{result.avg_win_pct}% / 亏{result.avg_loss_pct}%
                  </span>
                </div>

                {/* 5. 获利因子 (Profit Factor) */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <DollarSign className="w-3 h-3 text-emerald-400" />
                    <span>获利因子 (PF)</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-emerald-300">
                      {result.profit_factor || result.profit_loss_ratio}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    毛利润 / 毛亏损
                  </span>
                </div>

                {/* 6. 最大回撤 */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <TrendingDown className="w-3 h-3 text-emerald-400" />
                    <span>最大回撤 (MaxDD)</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-emerald-400">
                      -{result.max_drawdown_pct}%
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    卡玛比率: {result.calmar_ratio}
                  </span>
                </div>

                {/* 7. 夏普比率 Sharpe */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <BarChart2 className="w-3 h-3 text-sky-400" />
                    <span>夏普比率 (Sharpe)</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-sky-300">
                      {result.sharpe_ratio}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    无风险利率 2.0%
                  </span>
                </div>

                {/* 8. 索提诺比率 Sortino */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <ShieldAlert className="w-3 h-3 text-indigo-400" />
                    <span>索提诺 (Sortino)</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-indigo-300">
                      {result.sortino_ratio || result.sharpe_ratio}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    仅惩罚下行波动
                  </span>
                </div>

                {/* 9. 年化波动率 & Beta */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <Percent className="w-3 h-3 text-amber-400" />
                    <span>年化波动率 / Beta</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-slate-200">
                      {result.annual_volatility || 0}%
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    Beta: {result.beta || 1.0}
                  </span>
                </div>

                {/* 10. 真实摩擦规费 */}
                <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-col justify-between">
                  <span className="text-[11px] text-slate-400 flex items-center gap-1">
                    <DollarSign className="w-3 h-3 text-slate-400" />
                    <span>真实扣除规费</span>
                  </span>
                  <div className="my-1">
                    <span className="text-lg font-mono font-bold text-slate-300">
                      ¥{result.total_friction_fees.toLocaleString()}
                    </span>
                  </div>
                  <span className="text-[10px] text-slate-500 font-mono">
                    印花税+佣金+滑点
                  </span>
                </div>

              </div>

              {/* Mainstream Tab Navigation Bar */}
              <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                <div className="flex items-center gap-1.5 flex-wrap">
                  {[
                    { id: 'OVERVIEW', label: '📊 净值与水下回撤', icon: BarChart2 },
                    { id: 'KLINE', label: '📈 K线买卖轨迹复盘', icon: Eye },
                    { id: 'HEATMAP', label: '🗓️ 月度收益热力图', icon: Grid },
                    { id: 'DISTRIBUTION', label: '📊 盈亏分布直方图', icon: PieChart },
                    { id: 'TRADES', label: `📋 逐笔流水 (${result.trades.length})`, icon: Layers },
                    { id: 'PARAMS', label: '⚙️ 战法参数优化', icon: Sliders },
                  ].map((tab) => {
                    const IconComponent = tab.icon;
                    const isActive = activeTab === tab.id;
                    return (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => setActiveTab(tab.id as any)}
                        className={`px-3 py-1.5 rounded-xl text-xs font-bold transition-all flex items-center gap-1.5 cursor-pointer ${
                          isActive
                            ? 'bg-indigo-600 text-white shadow-md shadow-indigo-600/30'
                            : 'bg-slate-900/90 text-slate-400 hover:text-slate-200 border border-slate-800'
                        }`}
                      >
                        <IconComponent className="w-3.5 h-3.5" />
                        <span>{tab.label}</span>
                      </button>
                    );
                  })}
                </div>

                {activeTab === 'TRADES' && (
                  <button
                    type="button"
                    onClick={handleExportCSV}
                    className="px-2.5 py-1 text-xs rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-300 border border-slate-700 flex items-center gap-1 transition-colors cursor-pointer"
                    title="导出完整交易流水至 CSV 表格"
                  >
                    <Download className="w-3.5 h-3.5" />
                    <span>导出 CSV</span>
                  </button>
                )}
              </div>

              {/* TAB 1: OVERVIEW & UNDERWATER DRAWDOWN */}
              {activeTab === 'OVERVIEW' && (
                <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-bold text-slate-200">
                      投资组合净值走势 (上层) 与 动态水下回撤 (下层)
                    </span>
                    <span className="text-[11px] text-slate-400 font-mono">
                      初始资金: ¥{result.initial_capital.toLocaleString()} $\rightarrow$ 最终净值: ¥{Math.round(result.final_equity).toLocaleString()}
                    </span>
                  </div>
                  <div className="h-80 w-full pt-1">
                    <ReactECharts option={equityChartOption} style={{ height: '100%', width: '100%' }} />
                  </div>
                </div>
              )}

              {/* TAB 2: INTERACTIVE K-LINE WITH B / S MARKPOINTS & DATAZOOM */}
              {activeTab === 'KLINE' && (
                <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-800/80 pb-2.5">
                    <div className="flex items-center gap-3">
                      <span className="text-xs text-slate-400">选择复盘标的:</span>
                      <select
                        value={activeChartSymbol}
                        onChange={(e) => {
                          setActiveChartSymbol(e.target.value);
                          setSelectedTradeId(null);
                        }}
                        className="text-xs font-semibold rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                      >
                        {result.symbols_with_trades && result.symbols_with_trades.length > 0 ? (
                          result.symbols_with_trades.map(s => (
                            <option key={s.symbol} value={s.symbol}>
                              {s.name} ({s.symbol}) — {s.trades_count}笔交易 (盈利¥{s.total_profit})
                            </option>
                          ))
                        ) : (
                          <option value={activeChartSymbol}>{activeChartSymbol}</option>
                        )}
                      </select>
                    </div>

                    <div className="flex items-center gap-3 text-xs">
                      <div className="flex items-center gap-1">
                        <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 inline-block font-mono text-[8px] text-center text-white font-bold leading-2.5">B</span>
                        <span className="text-emerald-400">🟢 买入点</span>
                      </div>
                      <div className="flex items-center gap-1">
                        <span className="w-2.5 h-2.5 rounded-full bg-rose-500 inline-block font-mono text-[8px] text-center text-white font-bold leading-2.5">S</span>
                        <span className="text-rose-400">🔴 卖出点</span>
                      </div>
                      <span className="text-[10px] text-slate-500">底部滑块可缩放区间</span>
                    </div>
                  </div>

                  {isLoadingKline ? (
                    <div className="h-80 flex items-center justify-center text-xs text-slate-500">
                      <RefreshCw className="w-4 h-4 animate-spin mr-2" />
                      <span>K线行情与买卖点标记载入中...</span>
                    </div>
                  ) : klineRecords.length === 0 ? (
                    <div className="h-80 flex items-center justify-center text-xs text-slate-500">
                      暂无该标的K线历史数据
                    </div>
                  ) : (
                    <div className="h-[380px] w-full">
                      <ReactECharts option={klineOption} style={{ height: '100%', width: '100%' }} />
                    </div>
                  )}
                </div>
              )}

              {/* TAB 3: MONTHLY RETURNS HEATMAP MATRIX */}
              {activeTab === 'HEATMAP' && (
                <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold text-slate-200">
                      年度与月度收益率热力图矩阵 (检验不同行情周期的盈利韧性)
                    </span>
                    <span className="text-[11px] text-slate-400">
                      红色为正收益，绿色为负收益 (A股标准)
                    </span>
                  </div>

                  {result.monthly_matrix && Object.keys(result.monthly_matrix).length > 0 ? (
                    <div className="overflow-x-auto rounded-xl border border-slate-800">
                      <table className="w-full text-center text-xs font-mono">
                        <thead className="bg-slate-950 text-slate-400 text-[11px]">
                          <tr>
                            <th className="py-2.5 px-3 text-left">年份</th>
                            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map(m => (
                              <th key={m} className="py-2.5 px-2">{m}月</th>
                            ))}
                            <th className="py-2.5 px-3 font-bold text-slate-200">全年总计</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60 text-[11px]">
                          {Object.keys(result.monthly_matrix).sort().reverse().map(yr => {
                            const yrData = result.monthly_matrix![yr];
                            const yrTotal = yrData.total || 0;
                            return (
                              <tr key={yr} className="hover:bg-slate-800/40">
                                <td className="py-2.5 px-3 text-left font-bold text-slate-300">{yr}</td>
                                {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map(m => {
                                  const val = yrData[String(m)];
                                  if (val === undefined) {
                                    return <td key={m} className="py-2.5 px-2 text-slate-700">-</td>;
                                  }
                                  const isPos = val >= 0;
                                  return (
                                    <td key={m} className="py-2.5 px-2">
                                      <span className={`px-1.5 py-0.5 rounded font-bold ${
                                        isPos ? 'bg-rose-500/15 text-rose-400' : 'bg-emerald-500/15 text-emerald-400'
                                      }`}>
                                        {val > 0 ? `+${val}%` : `${val}%`}
                                      </span>
                                    </td>
                                  );
                                })}
                                <td className="py-2.5 px-3">
                                  <span className={`px-2 py-0.5 rounded font-bold ${
                                    yrTotal >= 0 ? 'bg-rose-600/30 text-rose-300 border border-rose-500/40' : 'bg-emerald-600/30 text-emerald-300 border border-emerald-500/40'
                                  }`}>
                                    {yrTotal >= 0 ? `+${yrTotal}%` : `${yrTotal}%`}
                                  </span>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="py-10 text-center text-xs text-slate-500">
                      数据跨度不足，未能生成月度收益热力矩阵
                    </div>
                  )}
                </div>
              )}

              {/* TAB 4: P&L DISTRIBUTION HISTOGRAM */}
              {activeTab === 'DISTRIBUTION' && (
                <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-bold text-slate-200">
                      单笔交易盈亏分布直方图 (检验右偏正期望与肥尾分布)
                    </span>
                    <span className="text-[11px] text-slate-400">
                      胜率: {result.win_rate}% | 盈亏比: {result.profit_loss_ratio}:1
                    </span>
                  </div>

                  {result.pnl_distribution ? (
                    <div className="h-72 w-full pt-2">
                      {(() => {
                        const bins = result.pnl_distribution;
                        const labels = bins.map(b => b.label);
                        const counts = bins.map(b => b.count);

                        const option = {
                          backgroundColor: 'transparent',
                          tooltip: {
                            trigger: 'axis',
                            formatter: (params: any[]) => {
                              const b = bins[params[0].dataIndex];
                              return `<div style="font-size:11px">收益区间: <b>${b.label}</b><br>成交单数: <b>${b.count} 笔</b></div>`;
                            }
                          },
                          xAxis: {
                            type: 'category',
                            data: labels,
                            axisLabel: { color: '#94A3B8', fontSize: 10, rotate: 20 },
                            axisLine: { lineStyle: { color: '#334155' } }
                          },
                          yAxis: {
                            type: 'value',
                            splitLine: { lineStyle: { color: '#1E293B' } },
                            axisLabel: { color: '#94A3B8', fontSize: 10 }
                          },
                          series: [
                            {
                              type: 'bar',
                              data: bins.map(b => ({
                                value: b.count,
                                itemStyle: {
                                  color: b.min >= 0 ? '#F43F5E' : '#10B981',
                                  borderRadius: [4, 4, 0, 0]
                                }
                              })),
                              label: {
                                show: true,
                                position: 'top',
                                color: '#CBD5E1',
                                fontSize: 10
                              }
                            }
                          ]
                        };

                        return <ReactECharts option={option} style={{ height: '100%', width: '100%' }} />;
                      })()}
                    </div>
                  ) : null}
                </div>
              )}

              {/* TAB 5: TRADE LOG TABLE */}
              {activeTab === 'TRADES' && (
                <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-4">
                  {/* Dedicated DCA Scaling-In & Partial Take-Profit Full Execution Ledger */}
                  {result.dca_executions && result.dca_executions.length > 0 && (
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <h4 className="text-xs font-bold text-indigo-300 flex items-center gap-1.5">
                          <Layers className="w-3.5 h-3.5" />
                          <span>定投加仓 & 分批止盈完整逐笔执行明细（共 {result.dca_executions.length} 笔：买入 {result.dca_stats?.total_dca_buys || 0} 笔 / 卖出 {result.dca_executions.filter(e => e.action === 'SELL').length} 笔）</span>
                        </h4>
                      </div>
                      <div className="overflow-x-auto rounded-xl border border-indigo-500/30 max-h-80 overflow-y-auto">
                        <table className="w-full text-left text-xs text-slate-300">
                          <thead className="bg-slate-950/95 text-[11px] font-mono text-slate-400 border-b border-slate-800 sticky top-0 z-10">
                            <tr>
                              <th className="py-2 px-3">#</th>
                              <th className="py-2 px-3">日期</th>
                              <th className="py-2 px-3">标的</th>
                              <th className="py-2 px-3">操作方向</th>
                              <th className="py-2 px-3">成交价 / 份额</th>
                              <th className="py-2 px-3">摊薄均价</th>
                              <th className="py-2 px-3">本批盈亏</th>
                              <th className="py-2 px-3">触发逻辑（历史分位/倍率/分批止盈）</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                            {result.dca_executions
                              .filter(ev => !tradeSearchText || ev.symbol.includes(tradeSearchText) || ev.name.includes(tradeSearchText) || ev.reason.includes(tradeSearchText))
                              .map((ev) => {
                                const isBuy = ev.action === 'BUY';
                                const isWin = (ev.net_profit || 0) > 0;
                                return (
                                  <tr
                                    key={`dca-${ev.event_id}`}
                                    onClick={() => { setActiveChartSymbol(ev.symbol); setActiveTab('KLINE'); }}
                                    className="hover:bg-slate-800/50 cursor-pointer transition-colors"
                                  >
                                    <td className="py-2 px-3 text-slate-500">{ev.event_id}</td>
                                    <td className="py-2 px-3 text-slate-300">{ev.date}</td>
                                    <td className="py-2 px-3 font-sans">
                                      <span className="font-bold text-slate-100">{ev.name}</span>
                                      <span className="text-[10px] text-slate-400 ml-1 font-mono">{ev.symbol}</span>
                                    </td>
                                    <td className="py-2 px-3">
                                      {isBuy ? (
                                        <span className="px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-bold text-[10px]">
                                          🟢 定投第{ev.tranche_no}笔
                                        </span>
                                      ) : (
                                        <span className="px-2 py-0.5 rounded bg-rose-500/20 text-rose-300 font-bold text-[10px]">
                                          🔴 分批止盈S{ev.tranche_no}
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-2 px-3">
                                      <span className="text-slate-100 font-bold">¥{ev.price.toFixed(3)}</span>
                                      <span className="text-slate-400 ml-1.5">{ev.shares}股</span>
                                    </td>
                                    <td className="py-2 px-3 text-amber-300">¥{ev.avg_cost_after.toFixed(3)}</td>
                                    <td className="py-2 px-3">
                                      {isBuy ? (
                                        <span className="text-slate-500">建仓/摊薄</span>
                                      ) : (
                                        <span className={isWin ? 'text-rose-400 font-bold' : 'text-emerald-400 font-bold'}>
                                          {(ev.return_pct || 0) > 0 ? `+${ev.return_pct}%` : `${ev.return_pct}%`} (¥{ev.net_profit})
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-2 px-3 font-sans text-[11px] text-slate-300 max-w-md truncate" title={ev.reason}>
                                      {ev.reason}
                                    </td>
                                  </tr>
                                );
                              })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}

                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <div className="relative">
                        <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-2.5" />
                        <input
                          type="text"
                          value={tradeSearchText}
                          onChange={(e) => setTradeSearchText(e.target.value)}
                          placeholder="搜索代码、名称或离场理由..."
                          className="bg-slate-950 border border-slate-700 rounded-lg pl-8 pr-3 py-1 text-xs text-slate-200 focus:outline-none focus:border-indigo-500 w-48 sm:w-64"
                        />
                      </div>
                    </div>

                    <div className="flex gap-1 text-[11px] bg-slate-950 p-0.5 rounded-lg border border-slate-800">
                      <button
                        type="button"
                        onClick={() => setTradeFilter('ALL')}
                        className={`px-2.5 py-0.5 rounded-md ${tradeFilter === 'ALL' ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400'}`}
                      >
                        全部 ({result.trades.length})
                      </button>
                      <button
                        type="button"
                        onClick={() => setTradeFilter('WIN')}
                        className={`px-2.5 py-0.5 rounded-md ${tradeFilter === 'WIN' ? 'bg-rose-600 text-white font-bold' : 'text-slate-400'}`}
                      >
                        盈利 ({result.winning_trades_count})
                      </button>
                      <button
                        type="button"
                        onClick={() => setTradeFilter('LOSS')}
                        className={`px-2.5 py-0.5 rounded-md ${tradeFilter === 'LOSS' ? 'bg-emerald-600 text-white font-bold' : 'text-slate-400'}`}
                      >
                        止损 ({result.losing_trades_count})
                      </button>
                    </div>
                  </div>

                  <div className="overflow-x-auto rounded-xl border border-slate-800 max-h-96 overflow-y-auto">
                    <table className="w-full text-left text-xs text-slate-300">
                      <thead className="bg-slate-950/90 text-[11px] font-mono text-slate-400 uppercase border-b border-slate-800 sticky top-0 z-10">
                        <tr>
                          <th className="py-2.5 px-3">#</th>
                          <th className="py-2.5 px-3">标的代码/名称</th>
                          <th className="py-2.5 px-3">🟢 买入点与触发信号</th>
                          <th className="py-2.5 px-3">🔴 卖出点与离场原因</th>
                          <th className="py-2.5 px-3">持仓天数</th>
                          <th className="py-2.5 px-3">净收益率</th>
                          <th className="py-2.5 px-3">规费滑点</th>
                          <th className="py-2.5 px-3 text-right">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                        {filteredTrades.map((t) => {
                          const isWin = t.net_profit > 0;
                          return (
                            <tr 
                              key={t.trade_id} 
                              onClick={() => handleFocusTrade(t)}
                              className="hover:bg-slate-800/40 transition-colors cursor-pointer"
                            >
                              <td className="py-2.5 px-3 text-slate-500 font-bold">{t.trade_id}</td>
                              
                              <td className="py-2.5 px-3 font-sans">
                                <span className="font-bold text-slate-100 block">{t.name}</span>
                                <span className="text-[10px] text-slate-400 font-mono">{t.symbol}</span>
                              </td>

                              <td className="py-2.5 px-3">
                                <div className="flex items-center gap-1.5">
                                  <span className="px-1.5 py-0.2 rounded bg-emerald-500/20 text-emerald-400 text-[10px] font-bold">
                                    买 ¥{t.buy_price.toFixed(2)}
                                  </span>
                                  <span className="text-[10px] text-slate-400">{t.buy_date}</span>
                                </div>
                                <span className="text-[10px] text-emerald-300/80 block mt-0.5 truncate max-w-xs font-sans">
                                  {t.entry_signal || '战法买点共振'}
                                </span>
                              </td>

                              <td className="py-2.5 px-3">
                                <div className="flex items-center gap-1.5">
                                  <span className={`px-1.5 py-0.2 rounded text-[10px] font-bold ${
                                    isWin ? 'bg-rose-500/20 text-rose-400' : 'bg-slate-700/60 text-slate-300'
                                  }`}>
                                    卖 ¥{t.sell_price.toFixed(2)}
                                  </span>
                                  <span className="text-[10px] text-slate-400">{t.sell_date}</span>
                                </div>
                                <span className="text-[10px] text-slate-400 block mt-0.5 truncate max-w-xs font-sans">
                                  {t.exit_reason}
                                </span>
                              </td>

                              <td className="py-2.5 px-3 text-slate-300">{t.holding_days} 天</td>

                              <td className="py-2.5 px-3">
                                <span className={`px-2 py-0.5 rounded font-bold ${
                                  isWin 
                                    ? 'bg-rose-500/10 text-rose-400 border border-rose-500/30' 
                                    : 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                                }`}>
                                  {t.return_pct > 0 ? `+${t.return_pct}%` : `${t.return_pct}%`}
                                </span>
                                <span className="text-[10px] text-slate-500 block mt-0.5">
                                  (¥{t.net_profit > 0 ? `+${t.net_profit}` : t.net_profit})
                                </span>
                              </td>

                              <td className="py-2.5 px-3 text-slate-400">¥{t.total_fee}</td>

                              <td className="py-2.5 px-3 text-right">
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleFocusTrade(t);
                                  }}
                                  className="px-2.5 py-1 rounded-lg bg-indigo-600/20 hover:bg-indigo-600 text-indigo-300 hover:text-white border border-indigo-500/40 text-[10px] transition-colors flex items-center gap-1 ml-auto cursor-pointer"
                                >
                                  <Eye className="w-3 h-3" />
                                  <span>查看K线</span>
                                </button>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* TAB 6: STRATEGY PARAMETER OPTIMIZATION & TUNING */}
              {activeTab === 'PARAMS' && (
                <div className="p-4 sm:p-5 rounded-2xl bg-slate-900/90 border border-slate-800 space-y-5">
                  <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
                    <div>
                      <h4 className="text-xs font-bold text-slate-200 flex items-center gap-2">
                        <Sliders className="w-4 h-4 text-indigo-400" />
                        <span>策略敏感性调参与仓位风控试验</span>
                      </h4>
                      <p className="text-[11px] text-slate-400">调节止盈止损与持仓上限，或点击上方【🤖 AI 诊断与参数调优】获取最优解</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleAIOptimize(false)}
                      disabled={isOptimizing}
                      className="px-3 py-1.5 rounded-xl bg-purple-600/30 hover:bg-purple-600/50 border border-purple-500/40 text-purple-200 font-bold text-xs flex items-center gap-1.5 transition-all cursor-pointer"
                    >
                      <Brain className={`w-3.5 h-3.5 ${isOptimizing ? 'animate-spin' : ''}`} />
                      <span>{isOptimizing ? 'AI 分析中...' : (isDcaStrategy ? '让 AI 调优定投频率与份数' : '让 AI 推荐最佳参数')}</span>
                    </button>
                  </div>

                  {/* AI Diagnosis & Recommendation Card (if generated) */}
                  {renderAIOptimizeCard()}

                  {isDcaStrategy ? (
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] bg-slate-950/70 px-3 py-2 rounded-xl border border-indigo-500/25">
                        <span className="text-indigo-200">
                          🎯 当前独立参数作用域：<strong className="text-white">{currentStrategy?.name || activeDcaStrategyId}</strong>（修改仅影响本方案，不会覆盖另外两个定投方案）
                        </span>
                        <div className="flex items-center gap-2">
                          {prevDcaParamsByStrategy && (
                            <button
                              type="button"
                              onClick={handleRollbackAIOptimization}
                              disabled={isRunning || isComparing}
                              className="px-2.5 py-1 rounded-lg bg-amber-500/20 hover:bg-amber-500/35 border border-amber-400/50 text-amber-200 font-bold text-[10px] cursor-pointer disabled:opacity-50"
                            >
                              ↩️ 撤销本次调优
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={handleResetActiveDcaParams}
                            className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 font-semibold text-[10px] cursor-pointer"
                          >
                            ↺ 恢复默认参数
                          </button>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                      {/* DCA Frequency */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-200 font-semibold">📅 定投频率（买入间隔）</span>
                          <span className="font-mono text-indigo-300 font-bold">每 {dcaIntervalDays} 交易日</span>
                        </div>
                        <div className="grid grid-cols-5 gap-1">
                          {[
                            { l: '每日', v: 1 },
                            { l: '每3日', v: 3 },
                            { l: '每周', v: 5 },
                            { l: '双周', v: 10 },
                            { l: '每月', v: 20 },
                          ].map(opt => (
                            <button
                              key={opt.v}
                              type="button"
                              onClick={() => updateActiveDcaParam('dca_interval_days', opt.v)}
                              className={`py-1 rounded-lg text-[10px] border cursor-pointer ${dcaIntervalDays === opt.v ? 'bg-indigo-600/40 border-indigo-400 text-white font-bold' : 'bg-slate-900 border-slate-800 text-slate-400'}`}
                            >
                              {opt.l}
                            </button>
                          ))}
                        </div>
                        <span className="text-[10px] text-slate-500 block">测试每日/每周/双周/每月哪种节奏底部摊薄效果最好</span>
                      </div>

                      {/* DCA Weekday */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-200 font-semibold">🗓️ 指定买入星期</span>
                          <span className="font-mono text-amber-300 font-bold">{dcaWeekday >= 0 ? ['周一','周二','周三','周四','周五'][dcaWeekday] : '不限'}</span>
                        </div>
                        <div className="grid grid-cols-6 gap-1">
                          {[
                            { l: '不限', v: -1 },
                            { l: '一', v: 0 },
                            { l: '二', v: 1 },
                            { l: '三', v: 2 },
                            { l: '四', v: 3 },
                            { l: '五', v: 4 },
                          ].map(opt => (
                            <button
                              key={opt.v}
                              type="button"
                              onClick={() => updateActiveDcaParam('dca_weekday', opt.v)}
                              className={`py-1 rounded-lg text-[10px] border cursor-pointer ${dcaWeekday === opt.v ? 'bg-amber-500/30 border-amber-400 text-amber-200 font-bold' : 'bg-slate-900 border-slate-800 text-slate-400'}`}
                            >
                              {opt.l}
                            </button>
                          ))}
                        </div>
                        <span className="text-[10px] text-slate-500 block">如 A 股常测“法定砸盘日”周四定投 vs 不限日期</span>
                      </div>

                      {/* Base Tranches */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs gap-2">
                          <span className="text-slate-200 font-semibold">🧱 计划总定投份数</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={2}
                              max={200}
                              value={baseTranches}
                              onChange={(e) => {
                                const v = Math.max(2, Math.min(200, Number(e.target.value) || 2));
                                updateActiveDcaParam('base_tranches', v);
                              }}
                              className="w-16 bg-slate-900 border border-slate-700 rounded px-1.5 py-0.5 text-right font-mono text-emerald-400 font-bold text-xs"
                            />
                            <span className="text-[11px] text-slate-400">份</span>
                          </div>
                        </div>
                        <input
                          type="range" min="4" max="120" step="1"
                          value={Math.min(120, baseTranches)}
                          onChange={(e) => updateActiveDcaParam('base_tranches', Number(e.target.value))}
                          className="w-full accent-indigo-500 cursor-pointer"
                        />
                        <div className="grid grid-cols-4 gap-1">
                          {[8, 20, 50, 100].map(cnt => (
                            <button
                              key={cnt}
                              type="button"
                              onClick={() => updateActiveDcaParam('base_tranches', cnt)}
                              className={`py-0.5 rounded text-[10px] font-mono border cursor-pointer ${baseTranches === cnt ? 'bg-emerald-600/35 border-emerald-400 text-emerald-200 font-bold' : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200'}`}
                            >
                              {cnt}份
                            </button>
                          ))}
                        </div>
                        <span className="text-[10px] text-slate-500 block">支持 2~200 份，日定投/周定投建议设 20~100 份抗漫长阴跌</span>
                      </div>

                      {/* Per-Installment Base Amount */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-emerald-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs gap-2">
                          <span className="text-slate-200 font-semibold">💰 每次基础定投金额</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={0}
                              step={100}
                              value={perInstallmentAmount}
                              onChange={(e) => updateActiveDcaParam('per_installment_amount', Math.max(0, Number(e.target.value) || 0))}
                              className="w-20 bg-slate-900 border border-slate-700 rounded px-1.5 py-0.5 text-right font-mono text-emerald-300 font-bold text-xs"
                            />
                            <span className="text-[11px] text-slate-400">元</span>
                          </div>
                        </div>
                        <div className="grid grid-cols-5 gap-1">
                          {[
                            { l: '自动', v: 0 },
                            { l: '¥500', v: 500 },
                            { l: '¥1000', v: 1000 },
                            { l: '¥2000', v: 2000 },
                            { l: '¥5000', v: 5000 },
                          ].map(opt => (
                            <button
                              key={opt.v}
                              type="button"
                              onClick={() => updateActiveDcaParam('per_installment_amount', opt.v)}
                              className={`py-1 rounded-lg text-[10px] font-mono border cursor-pointer ${perInstallmentAmount === opt.v ? 'bg-emerald-600/35 border-emerald-400 text-emerald-100 font-bold' : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200'}`}
                            >
                              {opt.l}
                            </button>
                          ))}
                        </div>
                        {(() => {
                          const effSlots = targetType === 'SINGLE' ? 1 : Math.max(dcaMaxPositions, 1);
                          const autoBase = Math.round(initialCapital / effSlots / Math.max(baseTranches, 1));
                          const showBase = perInstallmentAmount > 0 ? perInstallmentAmount : autoBase;
                          return (
                            <span className="text-[10px] text-slate-400 block font-mono">
                              {perInstallmentAmount > 0
                                ? `固定每次 ¥${showBase.toLocaleString('zh-CN')}（2x黄金坑 ¥${(showBase * 2).toLocaleString('zh-CN')} · 预计单只上限 ¥${Math.min(initialCapital, showBase * baseTranches).toLocaleString('zh-CN')}）`
                                : `0=按总资金÷份数自动均分（约 ¥${autoBase.toLocaleString('zh-CN')}/次，2x黄金坑 ¥${(autoBase * 2).toLocaleString('zh-CN')}）`}
                            </span>
                          );
                        })()}
                      </div>

                      {/* Max Entry Percentile */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-200 font-semibold">📉 最高买入历史百分位</span>
                          <span className="font-mono text-cyan-400 font-bold">≤ {maxEntryPct}%</span>
                        </div>
                        <input
                          type="range" min="30" max="65" step="5"
                          value={maxEntryPct}
                          onChange={(e) => updateActiveDcaParam('max_entry_pct', Number(e.target.value))}
                          className="w-full accent-cyan-500 cursor-pointer"
                        />
                        <span className="text-[10px] text-slate-500 block">高于此分位停止定投，防止在半山腰接盘假反转</span>
                      </div>

                      {/* TP1 & TP2 */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-200 font-semibold">🎯 一档 / 二档分批止盈</span>
                          <span className="font-mono text-rose-400 font-bold">+{(tp1Pct*100).toFixed(0)}% / +{(tp2Pct*100).toFixed(0)}%</span>
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <input type="range" min="0.10" max="0.30" step="0.02" value={tp1Pct} onChange={(e) => updateActiveDcaParam('tp1_pct', Number(e.target.value))} className="w-full accent-rose-500 cursor-pointer" />
                          <input type="range" min="0.22" max="0.50" step="0.02" value={tp2Pct} onChange={(e) => updateActiveDcaParam('tp2_pct', Number(e.target.value))} className="w-full accent-rose-500 cursor-pointer" />
                        </div>
                        <span className="text-[10px] text-slate-500 block">一档卖30%，二档再卖50%余仓，剩余尾仓破10周线清</span>
                      </div>

                      {/* Max Positions */}
                      <div className="p-3 bg-slate-950 rounded-xl border border-indigo-500/30 space-y-2">
                        <div className="flex items-center justify-between text-xs">
                          <span className="text-slate-200 font-semibold">🧺 最大并发定投 ETF 数</span>
                          <span className="font-mono text-purple-400 font-bold">{dcaMaxPositions} 只</span>
                        </div>
                        <input
                          type="range" min="1" max="6" step="1"
                          value={dcaMaxPositions}
                          onChange={(e) => updateActiveDcaParam('max_positions', Number(e.target.value))}
                          className="w-full accent-purple-500 cursor-pointer"
                        />
                        <span className="text-[10px] text-slate-500 block">长线定投建议 2~4 只互补宽基/行业 ETF</span>
                      </div>
                      </div>
                    </div>
                  ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                    {/* Hard Stop Loss */}
                    <div className="p-3 bg-slate-950 rounded-xl border border-slate-800 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-slate-300 font-semibold">单笔硬止损阈值</span>
                        <span className="font-mono text-emerald-400 font-bold">{(hardStopLossPct * 100).toFixed(1)}%</span>
                      </div>
                      <input
                        type="range"
                        min="0.03"
                        max="0.10"
                        step="0.005"
                        value={hardStopLossPct}
                        onChange={(e) => setHardStopLossPct(Number(e.target.value))}
                        className="w-full accent-indigo-500 cursor-pointer"
                      />
                      <span className="text-[10px] text-slate-500 block">建议 4%~7%，过窄易被正常震荡洗出，过宽承受较大回撤</span>
                    </div>

                    {/* Target Profit */}
                    <div className="p-3 bg-slate-950 rounded-xl border border-slate-800 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-slate-300 font-semibold">预期目标止盈阈值</span>
                        <span className="font-mono text-rose-400 font-bold">{(targetProfitPct * 100).toFixed(1)}%</span>
                      </div>
                      <input
                        type="range"
                        min="0.08"
                        max="0.30"
                        step="0.01"
                        value={targetProfitPct}
                        onChange={(e) => setTargetProfitPct(Number(e.target.value))}
                        className="w-full accent-indigo-500 cursor-pointer"
                      />
                      <span className="text-[10px] text-slate-500 block">短线建议 8%~12%，中线波段建议 15%~25%</span>
                    </div>

                    {/* Max Positions */}
                    <div className="p-3 bg-slate-950 rounded-xl border border-slate-800 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="text-slate-300 font-semibold">最大并发持仓只数</span>
                        <span className="font-mono text-purple-400 font-bold">{maxPositions} 只 (每只{(100/maxPositions).toFixed(0)}%仓)</span>
                      </div>
                      <input
                        type="range"
                        min="1"
                        max="10"
                        step="1"
                        value={maxPositions}
                        onChange={(e) => setMaxPositions(Number(e.target.value))}
                        className="w-full accent-indigo-500 cursor-pointer"
                      />
                      <span className="text-[10px] text-slate-500 block">检验集中持股 (1~2只) vs 分散组合 (5~8只) 的风险收益特征</span>
                    </div>
                  </div>
                  )}

                  <div className="pt-2 flex justify-end">
                    <button
                      type="button"
                      onClick={() => executeBacktest()}
                      disabled={isRunning}
                      className="px-5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-xs flex items-center gap-2 cursor-pointer shadow-md shadow-indigo-600/30"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${isRunning ? 'animate-spin' : ''}`} />
                      <span>应用新参数并重新回测</span>
                    </button>
                  </div>
                </div>
              )}

            </div>
          )}

        </div>

      </div>
    </div>
  );
};
