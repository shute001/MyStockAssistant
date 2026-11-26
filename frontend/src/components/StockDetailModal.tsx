import React, { useEffect, useState, useRef, useMemo } from 'react';

import ReactECharts from 'echarts-for-react';

import { 

  X, TrendingUp, Cpu, AlertTriangle, Newspaper, RefreshCw, ExternalLink, 

  Maximize2, Minimize2, BarChart3, Layers, ChevronDown, ChevronUp, Activity, Bell, CheckCircle2, ShieldCheck

} from 'lucide-react';

import { KLineRecord } from '../types';

import axios from 'axios';



export interface StockDetailModalProps {
  symbol: string;
  name?: string;
  onClose: () => void;
  onTriggerStockAI: (symbol: string) => void;
  recommendPrice?: number;
  targetPrice?: number;
  stopLossPrice?: number;
  recommendDate?: string;
  recommendStatus?: string;
  strategyName?: string;
  strategyNote?: string;
}



export const StockDetailModal: React.FC<StockDetailModalProps> = ({
  symbol,
  name: initialName,
  onClose,
  onTriggerStockAI,
  recommendPrice,
  targetPrice,
  stopLossPrice,
  recommendDate,
  recommendStatus,
  strategyName,
  strategyNote
}) => {
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>('day');
  const [klineData, setKlineData] = useState<KLineRecord[]>([]);
  const [stockName, setStockName] = useState<string>(initialName || '');
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [tradeRecords, setTradeRecords] = useState<any[]>([]);
  const [stockNews, setStockNews] = useState<any[]>([]);
  const [isLoadingNews, setIsLoadingNews] = useState(false);
  const [isNewsExpanded, setIsNewsExpanded] = useState<boolean>(true);
  const [dataHealth, setDataHealth] = useState({ status: 'unknown', source: '', updatedAt: '' });
  const [isAlertSubmitting, setIsAlertSubmitting] = useState(false);
  const [isAlertCreated, setIsAlertCreated] = useState(false);
  const [alertFeedback, setAlertFeedback] = useState<string | null>(null);

  // Modern UI states
  const echartsRef = useRef<any>(null);
  const [isMaximized, setIsMaximized] = useState<boolean>(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [mainIndicator, setMainIndicator] = useState<'MA' | 'BOLL' | 'NONE'>('MA');
  const [subIndicator, setSubIndicator] = useState<'VOL' | 'MACD' | 'KDJ' | 'RSI'>('VOL');
  const [zoomRange, setZoomRange] = useState<{ start: number; end: number }>({ start: 60, end: 100 });
  const [showStrategyLines, setShowStrategyLines] = useState<boolean>(true);

  // Sync zoom state on user interactive zoom / pan
  const onDataZoom = (e: any) => {
    let start: number | undefined;
    let end: number | undefined;
    if (e.batch && e.batch.length > 0) {
      start = e.batch[0].start;
      end = e.batch[0].end;
    } else if (e.start !== undefined && e.end !== undefined) {
      start = e.start;
      end = e.end;
    }
    if (start !== undefined && end !== undefined) {
      setZoomRange({ start, end });
    }
  };

  const fetchStockNews = async (force: boolean = false) => {
    setIsLoadingNews(true);
    try {
      const res = await axios.get(`/api/v1/stocks/${symbol}/news?limit=10${force ? '&force_refresh=true' : ''}`);
      setStockNews(res.data?.items || []);
    } catch (err) {
      console.error('Error fetching stock news:', err);
    } finally {
      setIsLoadingNews(false);
    }
  };

  useEffect(() => {
    fetchStockNews();
  }, [symbol]);

  // Active Strategy state (props first, auto-fetch AI suggestion fallback)
  const [activeStrategy, setActiveStrategy] = useState<{
    recommendPrice?: number;
    targetPrice?: number;
    stopLossPrice?: number;
    recommendDate?: string;
    recommendStatus?: string;
    strategyName?: string;
    strategyNote?: string;
  }>({});

  useEffect(() => {
    if (recommendPrice || targetPrice || stopLossPrice) {
      setActiveStrategy({
        recommendPrice,
        targetPrice,
        stopLossPrice,
        recommendDate,
        recommendStatus,
        strategyName,
        strategyNote
      });
      return;
    }

    // Auto-fetch quantitative AI suggestion for this symbol if not provided from screener
    const fetchAutoStrategy = async () => {
      try {
        const res = await axios.get(`/api/v1/stocks/conditions/ai-suggest?symbol=${symbol}`);
        if (res.data) {
          const d = res.data;
          setActiveStrategy({
            recommendPrice: d.current_price ? Number(d.current_price) : undefined,
            targetPrice: d.suggested_target_profit ? Number(d.suggested_target_profit) : undefined,
            stopLossPrice: d.suggested_stop_loss ? Number(d.suggested_stop_loss) : undefined,
            recommendDate: undefined,
            recommendStatus: 'TRACKING',
            strategyName: 'AI量化支撑止损体系',
            strategyNote: `${d.stop_loss_note || ''} · ${d.target_profit_note || ''}`
          });
        }
      } catch (e) {
        // quiet fallback
      }
    };
    fetchAutoStrategy();
  }, [symbol, recommendPrice, targetPrice, stopLossPrice, recommendDate, recommendStatus, strategyName, strategyNote]);

  useEffect(() => {
    const fetchKline = async () => {
      setIsLoading(true);
      try {
        const [klineRes, watchRes, tradeRes] = await Promise.all([
          axios.get(`/api/v1/stocks/${symbol}/kline?days=365&period=${period}`),
          axios.get('/api/v1/stocks/watchlist').catch(() => ({ data: [] })),
          axios.get(`/api/v1/trades?symbol=${symbol}&page_size=200`).catch(() => ({ data: { items: [] } }))
        ]);
        const records: KLineRecord[] = Array.isArray(klineRes.data?.data) ? klineRes.data.data : (Array.isArray(klineRes.data) ? klineRes.data : []);

        // Automatically resolve accurate Chinese stock/ETF name
        axios.get(`/api/v1/stocks/${symbol}/info`).then((res) => {
          if (res.data?.name) {
            setStockName(res.data.name);
          }
        }).catch(() => {});
        setKlineData(records);
        setTradeRecords(tradeRes.data?.items || []);
        setDataHealth({
          status: klineRes.data?.data_health || 'fresh',
          source: klineRes.data?.source || 'tencent',
          updatedAt: klineRes.data?.updated_at || ''
        });

        // Set initial zoom range to show latest ~75 bars

        if (records.length > 0) {

          const defaultBars = 75;

          const startVal = Math.max(0, 100 - (defaultBars / records.length) * 100);

          setZoomRange({ start: Math.round(startVal), end: 100 });

        }



        // Resolve Chinese name

        const match = watchRes.data.find((w: any) => w.symbol === symbol);

        if (match && match.name) {

          setStockName(match.name);

        }

      } catch (err) {

        console.error('Error fetching K-line data:', err);

      } finally {

        setIsLoading(false);

      }

    };

    fetchKline();

  }, [symbol, period]);



  // Quick range jump helpers

  const handleSetQuickRange = (bars: number) => {

    if (!klineData || klineData.length === 0) return;

    if (bars === 0) {

      setZoomRange({ start: 0, end: 100 });

      if (echartsRef.current) {

        echartsRef.current.getEchartsInstance().dispatchAction({

          type: 'dataZoom',

          start: 0,

          end: 100

        });

      }

      return;

    }

    const startVal = Math.max(0, 100 - (bars / klineData.length) * 100);

    setZoomRange({ start: Math.round(startVal), end: 100 });

    if (echartsRef.current) {

      echartsRef.current.getEchartsInstance().dispatchAction({

        type: 'dataZoom',

        start: Math.round(startVal),

        end: 100

      });

    }

  };



  const periodLabel = period === 'day' ? '日K' : period === 'week' ? '周K' : '月K';

  const dates = useMemo(() => klineData.map((d) => d.date), [klineData]);

  const candlestickData = useMemo(() => klineData.map((d) => [d.open, d.close, d.low, d.high]), [klineData]);

  

  // Main Indicators

  const ma5 = useMemo(() => klineData.map((d) => d.ma5 ?? null), [klineData]);

  const ma10 = useMemo(() => klineData.map((d) => d.ma10 ?? null), [klineData]);

  const ma20 = useMemo(() => klineData.map((d) => d.ma20 ?? null), [klineData]);

  const ma60 = useMemo(() => klineData.map((d) => d.ma60 ?? null), [klineData]);



  const bollUp = useMemo(() => klineData.map((d) => d.boll_up ?? null), [klineData]);

  const bollMid = useMemo(() => klineData.map((d) => d.boll_mid ?? null), [klineData]);

  const bollDown = useMemo(() => klineData.map((d) => d.boll_down ?? null), [klineData]);



  // Sub Indicators

  const volumes = useMemo(() => klineData.map((d, idx) => [idx, d.volume, d.close >= d.open ? 1 : -1]), [klineData]);

  const volMa5 = useMemo(() => klineData.map((d) => d.vol_ma5 ?? null), [klineData]);

  const volMa10 = useMemo(() => klineData.map((d) => d.vol_ma10 ?? null), [klineData]);



  const macdDif = useMemo(() => klineData.map((d) => d.macd_dif ?? null), [klineData]);

  const macdDea = useMemo(() => klineData.map((d) => d.macd_dea ?? null), [klineData]);

  const macdHist = useMemo(() => klineData.map((d, idx) => [idx, d.macd_hist ? d.macd_hist * 2 : 0, (d.macd_hist || 0) >= 0 ? 1 : -1]), [klineData]);



  const kdjK = useMemo(() => klineData.map((d) => d.kdj_k ?? null), [klineData]);

  const kdjD = useMemo(() => klineData.map((d) => d.kdj_d ?? null), [klineData]);

  const kdjJ = useMemo(() => klineData.map((d) => d.kdj_j ?? null), [klineData]);



  const rsi6 = useMemo(() => klineData.map((d) => d.rsi6 ?? null), [klineData]);

  const rsi12 = useMemo(() => klineData.map((d) => d.rsi12 ?? null), [klineData]);

  const rsi24 = useMemo(() => klineData.map((d) => d.rsi24 ?? null), [klineData]);



  // Map trade history into B/S markPoints for K-line

  const tradeMarkPoints = useMemo(() => {

    return tradeRecords

      .map((t: any) => {

        const dateStr = t.trade_date ? t.trade_date.split(' ')[0] : '';

        const isBuy = t.trade_type === 'BUY';

        return {

          name: isBuy ? '买入' : '卖出',

          coord: [dateStr, t.price],

          value: isBuy ? `B ${t.price}` : `S ${t.price}`,

          tradeInfo: t,

          itemStyle: {

            color: isBuy ? '#EF4444' : '#10B981',

            borderColor: '#FFFFFF',

            borderWidth: 1.5,

            shadowBlur: 6,

            shadowColor: isBuy ? 'rgba(239,68,68,0.6)' : 'rgba(16,185,129,0.6)'

          },

          label: {

            color: '#FFFFFF',

            fontSize: 10,

            fontWeight: 'bold',

            offset: [0, -3]

          },

          symbol: 'pin',

          symbolSize: 38

        };

      })

      .filter((mp) => dates.includes(mp.coord[0]));

  }, [tradeRecords, dates]);



  // Build Sub Series based on active subIndicator

  const subSeries = useMemo(() => {

    if (subIndicator === 'VOL') {

      return [

        {

          name: '成交量',

          type: 'bar',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: volumes.map((v) => ({

            value: v[1],

            itemStyle: { color: v[2] === 1 ? 'rgba(239, 68, 68, 0.85)' : 'rgba(16, 185, 129, 0.85)' }

          }))

        },

        {

          name: 'VOL5',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: volMa5,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.2, color: '#38BDF8' }

        },

        {

          name: 'VOL10',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: volMa10,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.2, color: '#F59E0B' }

        }

      ];

    } else if (subIndicator === 'MACD') {

      return [

        {

          name: 'MACD柱',

          type: 'bar',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: macdHist.map((h) => ({

            value: h[1],

            itemStyle: { color: h[2] === 1 ? '#EF4444' : '#10B981' }

          }))

        },

        {

          name: 'DIF',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: macdDif,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#38BDF8' }

        },

        {

          name: 'DEA',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: macdDea,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#F59E0B' }

        }

      ];

    } else if (subIndicator === 'KDJ') {

      return [

        {

          name: 'K',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: kdjK,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#F8FAFC' }

        },

        {

          name: 'D',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: kdjD,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#F59E0B' }

        },

        {

          name: 'J',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: kdjJ,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#EC4899' },

          markLine: {

            silent: true,

            symbol: 'none',

            data: [

              { yAxis: 80, lineStyle: { color: '#EF4444', type: 'dashed', width: 0.8 } },

              { yAxis: 20, lineStyle: { color: '#10B981', type: 'dashed', width: 0.8 } }

            ]

          }

        }

      ];

    } else {

      // RSI

      return [

        {

          name: 'RSI6',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: rsi6,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#F59E0B' }

        },

        {

          name: 'RSI12',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: rsi12,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#38BDF8' }

        },

        {

          name: 'RSI24',

          type: 'line',

          xAxisIndex: 1,

          yAxisIndex: 1,

          data: rsi24,

          smooth: true,

          showSymbol: false,

          lineStyle: { width: 1.5, color: '#A855F7' },

          markLine: {

            silent: true,

            symbol: 'none',

            data: [

              { yAxis: 80, lineStyle: { color: '#EF4444', type: 'dashed', width: 0.8 } },

              { yAxis: 20, lineStyle: { color: '#10B981', type: 'dashed', width: 0.8 } }

            ]

          }

        }

      ];

    }

  }, [subIndicator, volumes, volMa5, volMa10, macdHist, macdDif, macdDea, kdjK, kdjD, kdjJ, rsi6, rsi12, rsi24]);



  // Main Overlay Series

  const mainOverlaySeries = useMemo(() => {

    if (mainIndicator === 'MA') {

      return [

        { name: 'MA5', type: 'line', data: ma5, smooth: true, showSymbol: false, lineStyle: { width: 1.5, color: '#38BDF8' } },

        { name: 'MA10', type: 'line', data: ma10, smooth: true, showSymbol: false, lineStyle: { width: 1.5, color: '#F59E0B' } },

        { name: 'MA20', type: 'line', data: ma20, smooth: true, showSymbol: false, lineStyle: { width: 1.5, color: '#EC4899' } },

        { name: 'MA60', type: 'line', data: ma60, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: '#818CF8' } }

      ];

    } else if (mainIndicator === 'BOLL') {

      return [

        { name: 'UP', type: 'line', data: bollUp, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: '#F59E0B' } },

        { name: 'MID', type: 'line', data: bollMid, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: '#38BDF8' } },

        { name: 'DOWN', type: 'line', data: bollDown, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: '#EC4899' } }

      ];

    }

    return [];

  }, [mainIndicator, ma5, ma10, ma20, ma60, bollUp, bollMid, bollDown]);



  // Quantitative & AI Recommendation MarkLines (Staggered positions to avoid crowding)
  const strategyMarkLines = useMemo(() => {
    if (!showStrategyLines) return [];
    const lines: any[] = [];
    const rPrice = activeStrategy.recommendPrice;
    const tPrice = activeStrategy.targetPrice;
    const slPrice = activeStrategy.stopLossPrice;
    const rDate = activeStrategy.recommendDate;

    // 1. 推荐建仓线: 放置在最左侧起始端 (insideStartTop)，彻底避开右侧止盈止损标签
    if (rPrice && rPrice > 0) {
      lines.push({
        yAxis: rPrice,
        name: '建仓基准',
        lineStyle: { color: '#38BDF8', width: 1.5, type: 'dashed' },
        label: {
          show: true,
          position: 'insideStartTop',
          formatter: `🎯 建仓 ¥${Number(rPrice).toFixed(2)}`,
          color: '#38BDF8',
          fontSize: 10,
          fontWeight: '600',
          backgroundColor: 'rgba(15, 23, 42, 0.8)',
          borderColor: 'rgba(56, 189, 248, 0.5)',
          borderWidth: 1,
          padding: [2, 5],
          borderRadius: 4,
          distance: [6, 2]
        }
      });
    }

    // 2. 目标止盈线: 放置在右侧上方 (insideEndTop)
    if (tPrice && tPrice > 0) {
      const profitPct = rPrice ? (((tPrice - rPrice) / rPrice) * 100).toFixed(1) : null;
      lines.push({
        yAxis: tPrice,
        name: '目标止盈',
        lineStyle: { color: '#34D399', width: 1.5, type: 'dashed' },
        label: {
          show: true,
          position: 'insideEndTop',
          formatter: `🏆 止盈 ¥${Number(tPrice).toFixed(2)}${profitPct ? ` (+${profitPct}%)` : ''}`,
          color: '#34D399',
          fontSize: 10,
          fontWeight: '600',
          backgroundColor: 'rgba(15, 23, 42, 0.8)',
          borderColor: 'rgba(52, 211, 153, 0.5)',
          borderWidth: 1,
          padding: [2, 5],
          borderRadius: 4,
          distance: [6, 2]
        }
      });
    }

    // 3. 纪律止损线: 放置在右侧下方 (insideEndBottom)，与上方止盈线上下拉开
    if (slPrice && slPrice > 0) {
      const lossPct = rPrice ? (((slPrice - rPrice) / rPrice) * 100).toFixed(1) : null;
      lines.push({
        yAxis: slPrice,
        name: '纪律止损',
        lineStyle: { color: '#F87171', width: 1.5, type: 'dashed' },
        label: {
          show: true,
          position: 'insideEndBottom',
          formatter: `🛡️ 止损 ¥${Number(slPrice).toFixed(2)}${lossPct ? ` (${lossPct}%)` : ''}`,
          color: '#F87171',
          fontSize: 10,
          fontWeight: '600',
          backgroundColor: 'rgba(15, 23, 42, 0.8)',
          borderColor: 'rgba(248, 113, 113, 0.5)',
          borderWidth: 1,
          padding: [2, 5],
          borderRadius: 4,
          distance: [6, 4]
        }
      });
    }

    // 4. AI推选日垂直标记线
    if (rDate) {
      lines.push({
        xAxis: rDate,
        name: 'AI推选日',
        lineStyle: { color: '#A78BFA', width: 1.2, type: 'dotted' },
        label: {
          show: true,
          position: 'start',
          formatter: '🤖 选股日',
          color: '#C4B5FD',
          fontSize: 9,
          backgroundColor: 'rgba(15, 23, 42, 0.85)',
          borderColor: 'rgba(167, 139, 250, 0.4)',
          borderWidth: 1,
          padding: [1, 4],
          borderRadius: 3
        }
      });
    }
    return lines;
  }, [activeStrategy, showStrategyLines]);

  const option = useMemo(() => {

    return {

      backgroundColor: 'transparent',

      animation: false,

      axisPointer: {

        link: [{ xAxisIndex: 'all' }],

        label: { backgroundColor: '#334155', color: '#F8FAFC' }

      },

      tooltip: {

        trigger: 'axis',

        axisPointer: { 

          type: 'cross',

          crossStyle: { color: '#64748B', width: 1, type: 'dashed' }

        },

        backgroundColor: 'rgba(15, 23, 42, 0.95)',

        borderColor: '#334155',

        borderWidth: 1,

        padding: 12,

        textStyle: { color: '#E2E8F0', fontSize: 12 },

        formatter: (params: any[]) => {

          if (!params || params.length === 0) return '';

          const dataIndex = params[0].dataIndex;

          const record = klineData[dataIndex];

          if (!record) return '';



          const isUp = record.close >= record.open;

          const colorClass = isUp ? '#EF4444' : '#10B981';

          const digits = record.close < 10 ? 3 : 2;



          let html = `<div style="font-weight:bold;margin-bottom:6px;border-bottom:1px solid #334155;padding-bottom:4px;color:#94A3B8;display:flex;justify-content:space-between">

            <span>${record.date} (${periodLabel})</span>

            <span style="color:${colorClass}">${record.pct_chg >= 0 ? '+' : ''}${record.pct_chg?.toFixed(2)}%</span>

          </div>`;

          

          html += `<div style="display:grid;grid-template-columns:auto auto;gap:3px 16px;font-size:12px">`;

          html += `<span>收盘价:</span><span style="font-weight:bold;color:${colorClass};font-family:monospace">¥${record.close?.toFixed(digits)}</span>`;

          html += `<span>开盘价:</span><span style="font-family:monospace">¥${record.open?.toFixed(digits)}</span>`;

          html += `<span>最高价:</span><span style="font-family:monospace">¥${record.high?.toFixed(digits)}</span>`;

          html += `<span>最低价:</span><span style="font-family:monospace">¥${record.low?.toFixed(digits)}</span>`;

          html += `<span>成交量:</span><span style="font-family:monospace">${(record.volume / 100).toLocaleString()} 手</span>`;

          if (record.amount) {

            const amtYi = (record.amount / 100000000).toFixed(2);

            html += `<span>成交额:</span><span style="font-family:monospace">¥${amtYi} 亿</span>`;

          }

          if (record.turnover) {

            html += `<span>换手率:</span><span style="font-family:monospace">${record.turnover.toFixed(2)}%</span>`;

          }



          // Indicator specifics

          if (mainIndicator === 'MA') {

            if (record.ma5) html += `<span>MA5:</span><span style="color:#38BDF8;font-family:monospace">¥${record.ma5.toFixed(digits)}</span>`;

            if (record.ma10) html += `<span>MA10:</span><span style="color:#F59E0B;font-family:monospace">¥${record.ma10.toFixed(digits)}</span>`;

            if (record.ma20) html += `<span>MA20:</span><span style="color:#EC4899;font-family:monospace">¥${record.ma20.toFixed(digits)}</span>`;

            if (record.ma60) html += `<span>MA60:</span><span style="color:#818CF8;font-family:monospace">¥${record.ma60.toFixed(digits)}</span>`;

          } else if (mainIndicator === 'BOLL') {

            if (record.boll_up) html += `<span>BOLL上:</span><span style="color:#F59E0B;font-family:monospace">¥${record.boll_up.toFixed(digits)}</span>`;

            if (record.boll_mid) html += `<span>BOLL中:</span><span style="color:#38BDF8;font-family:monospace">¥${record.boll_mid.toFixed(digits)}</span>`;

            if (record.boll_down) html += `<span>BOLL下:</span><span style="color:#EC4899;font-family:monospace">¥${record.boll_down.toFixed(digits)}</span>`;

          }



          if (subIndicator === 'MACD' && record.macd_dif !== undefined) {

            html += `<div style="grid-column:span 2;border-top:1px dashed #334155;margin:3px 0"></div>`;

            html += `<span>DIF:</span><span style="color:#38BDF8;font-family:monospace">${record.macd_dif?.toFixed(3)}</span>`;

            html += `<span>DEA:</span><span style="color:#F59E0B;font-family:monospace">${record.macd_dea?.toFixed(3)}</span>`;

            html += `<span>MACD柱:</span><span style="color:${(record.macd_hist || 0) >= 0 ? '#EF4444' : '#10B981'};font-family:monospace">${((record.macd_hist || 0) * 2).toFixed(3)}</span>`;

          } else if (subIndicator === 'KDJ' && record.kdj_k !== undefined) {

            html += `<div style="grid-column:span 2;border-top:1px dashed #334155;margin:3px 0"></div>`;

            html += `<span>K:</span><span style="color:#F8FAFC;font-family:monospace">${record.kdj_k?.toFixed(1)}</span>`;

            html += `<span>D:</span><span style="color:#F59E0B;font-family:monospace">${record.kdj_d?.toFixed(1)}</span>`;

            html += `<span>J:</span><span style="color:#EC4899;font-family:monospace">${record.kdj_j?.toFixed(1)}</span>`;

          } else if (subIndicator === 'RSI' && record.rsi6 !== undefined) {

            html += `<div style="grid-column:span 2;border-top:1px dashed #334155;margin:3px 0"></div>`;

            html += `<span>RSI6:</span><span style="color:#F59E0B;font-family:monospace">${record.rsi6?.toFixed(1)}</span>`;

            if (record.rsi12) html += `<span>RSI12:</span><span style="color:#38BDF8;font-family:monospace">${record.rsi12?.toFixed(1)}</span>`;

            if (record.rsi24) html += `<span>RSI24:</span><span style="color:#A855F7;font-family:monospace">${record.rsi24?.toFixed(1)}</span>`;

          }

          

          html += `</div>`;



          // Trade mark highlight

          const dayTrades = tradeRecords.filter((t: any) => t.trade_date && t.trade_date.startsWith(record.date));

          if (dayTrades.length > 0) {

            html += `<div style="margin-top:6px;padding-top:4px;border-top:1px solid #334155">`;

            dayTrades.forEach((t: any) => {

              const isBuy = t.trade_type === 'BUY';

              html += `<div style="font-size:11px;color:${isBuy ? '#FCA5A5' : '#86EFAC'};background:${isBuy ? 'rgba(239,68,68,0.2)' : 'rgba(16,185,129,0.2)'};padding:2px 6px;border-radius:4px;margin-bottom:2px">

                🎯 实盘${isBuy ? '买入' : '卖出'}: ¥${t.price} (${t.volume}股)

              </div>`;

            });

            html += `</div>`;

          }



          return html;

        }

      },

      legend: {

        show: true,

        top: 2,

        left: 'center',

        textStyle: { color: '#94A3B8', fontSize: 11 },

        itemWidth: 14,

        itemHeight: 8

      },

      grid: [

        { left: '4%', right: '3%', top: '8%', height: '56%' },

        { left: '4%', right: '3%', top: '69%', height: '19%' }

      ],

      xAxis: [

        {

          type: 'category',

          data: dates,

          gridIndex: 0,

          scale: true,

          boundaryGap: false,

          axisLine: { onZero: false, lineStyle: { color: '#334155' } },

          splitLine: { show: true, lineStyle: { color: 'rgba(30, 41, 59, 0.6)' } },

          axisLabel: { show: false },

          axisTick: { show: false },

          min: 'dataMin',

          max: 'dataMax'

        },

        {

          type: 'category',

          data: dates,

          gridIndex: 1,

          scale: true,

          boundaryGap: false,

          axisLine: { onZero: false, lineStyle: { color: '#334155' } },

          splitLine: { show: true, lineStyle: { color: 'rgba(30, 41, 59, 0.6)' } },

          axisLabel: { color: '#94A3B8', fontSize: 10 },

          min: 'dataMin',

          max: 'dataMax'

        }

      ],

      yAxis: [

        {

          scale: true,

          gridIndex: 0,

          splitLine: { lineStyle: { color: 'rgba(30, 41, 59, 0.8)' } },

          axisLine: { lineStyle: { color: '#334155' } },

          axisLabel: {

            color: '#94A3B8',

            fontSize: 10,

            formatter: (v: number) => `¥${v.toFixed(1)}`

          }

        },

        {

          scale: true,

          gridIndex: 1,

          splitNumber: 2,

          splitLine: { lineStyle: { color: 'rgba(30, 41, 59, 0.8)' } },

          axisLine: { lineStyle: { color: '#334155' } },

          axisLabel: {

            color: '#94A3B8',

            fontSize: 9,

            formatter: (v: number) => {

              if (subIndicator === 'VOL') {

                return v >= 10000 ? `${(v / 10000).toFixed(0)}万` : v;

              }

              return v.toFixed(1);

            }

          }

        }

      ],

      dataZoom: [

        {

          type: 'inside',

          xAxisIndex: [0, 1],

          start: zoomRange.start,

          end: zoomRange.end,

          zoomOnMouseWheel: true,

          moveOnMouseMove: true,

          moveOnMouseWheel: false

        },

        {

          type: 'slider',

          xAxisIndex: [0, 1],

          bottom: 4,

          height: 18,

          borderColor: '#334155',

          backgroundColor: '#0F172A',

          fillerColor: 'rgba(99, 102, 241, 0.25)',

          handleStyle: { color: '#818CF8', borderColor: '#C7D2FE' },

          textStyle: { color: '#94A3B8', fontSize: 10 },

          start: zoomRange.start,

          end: zoomRange.end

        }

      ],

      series: [

        {

          name: periodLabel,

          type: 'candlestick',

          data: candlestickData,

          itemStyle: {

            color: '#EF4444',      // A股阳线红

            color0: '#10B981',     // A股阴线绿

            borderColor: '#EF4444',

            borderColor0: '#10B981'

          },

          markPoint: {

            data: tradeMarkPoints

          },
          markLine: strategyMarkLines.length > 0 ? {
            symbol: ['none', 'none'],
            data: strategyMarkLines
          } : undefined

        },

        ...mainOverlaySeries,

        ...subSeries

      ]

    };

  }, [dates, candlestickData, tradeMarkPoints, strategyMarkLines, periodLabel, mainIndicator, subIndicator, mainOverlaySeries, subSeries, klineData, tradeRecords, zoomRange]);




  // One-click add to Condition Alert with AI Recheck
  const handleCreateBuyAlert = async () => {
    setIsAlertSubmitting(true);
    setAlertFeedback(null);
    try {
      const buyPrice = recommendPrice || (latest?.close || 0);
      const res = await axios.post('/api/v1/stocks/conditions/add-screener-buy-alert', {
        symbol,
        name: stockName || initialName || symbol,
        target_buy_price: buyPrice,
        strategy_note: strategyNote || (strategyName ? `策略：${strategyName}` : '选股推荐监控'),
        require_ai_recheck: true,
        notify_wechat: true,
        stop_loss_price: stopLossPrice || undefined
      });
      setIsAlertCreated(true);
      setAlertFeedback(res.data?.message || '已成功设置AI复核买入提醒！');
      setTimeout(() => setAlertFeedback(null), 5000);
    } catch (err: any) {
      setAlertFeedback(err.response?.data?.detail || '设置提醒失败，请重试');
      setTimeout(() => setAlertFeedback(null), 4000);
    } finally {
      setIsAlertSubmitting(false);
    }
  };

    const latest = klineData[klineData.length - 1];

  const digits = (latest && latest.close < 10) ? 3 : 2;



  return (

    <div

      className="fixed inset-0 z-[70] flex items-center justify-center p-2 sm:p-4 md:p-6 overflow-y-auto bg-slate-950/85 backdrop-blur-md"

      onClick={(e) => {

        if (e.target === e.currentTarget) onClose();

      }}

    >

      <div

        className={`modal-animate-in surface-card rounded-2xl shadow-2xl border border-slate-700/60 flex flex-col transition-all duration-200 ${

          isMaximized

            ? 'fixed inset-2 md:inset-4 z-[70] p-4 md:p-5 overflow-hidden'

            : 'max-w-[1360px] w-full p-4 sm:p-5 space-y-3.5 my-auto max-h-[92vh] overflow-y-auto'

        }`}

        onClick={(e) => e.stopPropagation()}

      >

        {/* Top Header Toolbar */}

        <div className="flex items-center justify-between border-b border-slate-800 pb-3 flex-wrap gap-2.5">

          {/* Stock Info & Period Switcher */}

          <div className="flex items-center space-x-3 flex-wrap gap-y-1.5">

            <div className="flex items-center space-x-2">

              <div className="w-8 h-8 rounded-xl bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400">

                <TrendingUp className="w-4 h-4" />

              </div>

              <div>

                <h3 className="font-bold text-base sm:text-lg text-slate-100 flex items-center gap-2">

                  <span className="text-white font-bold">{stockName || initialName || '个股K线'}</span>
                  <span className="text-xs font-mono font-normal text-slate-400">({symbol})</span>

                </h3>

              </div>

            </div>



            {/* Current Price Banner */}

            {latest && (

              <div className="flex items-baseline space-x-2 bg-slate-900/90 border border-slate-800 px-2.5 py-1 rounded-xl">

                <span className={`text-base sm:text-lg font-mono font-black ${latest.pct_chg >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>

                  ¥{latest.close?.toFixed(digits)}

                </span>

                <span className={`text-xs font-mono font-bold ${latest.pct_chg >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>

                  {latest.pct_chg >= 0 ? '+' : ''}{latest.pct_chg?.toFixed(2)}%

                </span>

              </div>

            )}



            {/* K-Line Period Switcher */}

            <div className="inline-flex items-center bg-slate-950 p-0.5 rounded-xl border border-slate-800 text-xs shadow-inner">

              {(['day', 'week', 'month'] as const).map((p) => (

                <button

                  key={p}

                  onClick={() => setPeriod(p)}

                  className={`px-3 py-1 rounded-lg font-semibold transition-all ${

                    period === p ? 'bg-indigo-600 text-white shadow-sm' : 'text-slate-400 hover:text-slate-200'

                  }`}

                >

                  {p === 'day' ? '日K' : p === 'week' ? '周K' : '月K'}

                </button>

              ))}

            </div>



            {dataHealth.status === 'mock' && (

              <span className="flex items-center gap-1 rounded-full border border-amber-800/60 bg-amber-950/60 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">

                <AlertTriangle className="w-3.5 h-3.5" /> 演示K线

              </span>

            )}

          </div>



          {/* Right Action Tools: Fullscreen, AI Diagnosis, Close */}

          <div className="flex items-center space-x-2">

            <button

              onClick={() => onTriggerStockAI(symbol)}

              className="px-3 py-1.5 bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white text-xs font-bold rounded-xl flex items-center space-x-1.5 shadow-md hover:shadow-indigo-500/20 transition-all"

            >

              <Cpu className="w-3.5 h-3.5" />

              <span>AI 智算诊断</span>

            </button>



            <button

              onClick={() => setIsMaximized((prev) => !prev)}

              className="p-1.5 text-slate-400 hover:text-slate-100 hover:bg-slate-800/80 rounded-xl border border-slate-800 transition-colors"

              title={isMaximized ? "还原窗口 (Esc)" : "全屏放大看盘"}

            >

              {isMaximized ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}

            </button>



            <button

              onClick={onClose}

              className="p-1.5 text-slate-400 hover:text-slate-100 hover:bg-slate-800/80 rounded-xl border border-slate-800 transition-colors"

              title="按 Esc 或点击空白处关闭"

            >

              <X className="w-4 h-4" />

            </button>

          </div>

        </div>



        {/* 智能选股策略追踪看板 & 一键AI复核买入提醒 */}
        {(activeStrategy.recommendPrice || activeStrategy.targetPrice || activeStrategy.stopLossPrice) && (
          <div className="px-4 py-2.5 rounded-xl bg-gradient-to-r from-slate-900/95 via-indigo-950/60 to-slate-900/95 border border-indigo-500/40 flex flex-wrap items-center justify-between gap-3 shadow-lg">
            <div className="flex items-center gap-3 text-xs flex-wrap">
              <span className="font-bold text-indigo-300 flex items-center gap-1.5">
                <ShieldCheck className="w-4 h-4 text-indigo-400" />
                {activeStrategy.strategyName || '智能策略追踪'}
              </span>
              {activeStrategy.recommendPrice && (
                <span className="text-slate-300">
                  建仓参考: <b className="font-mono text-sky-400">¥{Number(activeStrategy.recommendPrice).toFixed(2)}</b>
                </span>
              )}
              {activeStrategy.targetPrice && (
                <span className="text-slate-300">
                  目标止盈: <b className="font-mono text-emerald-400">¥{Number(activeStrategy.targetPrice).toFixed(2)}</b>
                </span>
              )}
              {activeStrategy.stopLossPrice && (
                <span className="text-slate-300">
                  防守止损: <b className="font-mono text-rose-400">¥{Number(activeStrategy.stopLossPrice).toFixed(2)}</b>
                </span>
              )}
              {activeStrategy.recommendStatus && (
                <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                  activeStrategy.recommendStatus === 'HIT_TARGET' ? 'bg-teal-950 text-teal-300 border border-teal-700' :
                  activeStrategy.recommendStatus === 'HIT_STOP_LOSS' ? 'bg-rose-950 text-rose-300 border border-rose-700' :
                  activeStrategy.recommendStatus === 'CLOSED' ? 'bg-slate-800 text-slate-300 border border-slate-700' :
                  'bg-sky-950 text-sky-300 border border-sky-800'
                }`}>
                  {activeStrategy.recommendStatus === 'HIT_TARGET' ? '🏆 达成止盈' : activeStrategy.recommendStatus === 'HIT_STOP_LOSS' ? '🛡️ 达成止损' : activeStrategy.recommendStatus === 'CLOSED' ? '⏹️ 到期结案' : '⏳ 跟踪中'}
                </span>
              )}
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleCreateBuyAlert}
                disabled={isAlertSubmitting || isAlertCreated}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all shadow-md ${
                  isAlertCreated
                    ? 'bg-emerald-950 text-emerald-300 border border-emerald-700'
                    : 'bg-gradient-to-r from-indigo-600 to-sky-600 hover:from-indigo-500 hover:to-sky-500 text-white'
                }`}
                title="当股价到达设定买入价时，系统触发AI二次盘面研判，确认健康企稳后才发送短信/微信提醒，防接飞刀"
              >
                {isAlertSubmitting ? (
                  <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                ) : isAlertCreated ? (
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Bell className="w-3.5 h-3.5 text-amber-300" />
                )}
                <span>{isAlertCreated ? '已设为【AI复核买入提醒】' : '🔔 设为【AI复核买入提醒】'}</span>
              </button>
            </div>
          </div>
        )}

        {/* 提示消息反馈 */}
        {alertFeedback && (
          <div className="px-3 py-1.5 rounded-lg bg-indigo-950/90 border border-indigo-700/60 text-indigo-200 text-xs flex items-center justify-between">
            <span>💡 {alertFeedback}</span>
            <button onClick={() => setAlertFeedback(null)} className="text-slate-400 hover:text-white text-xs">✕</button>
          </div>
        )}

        {/* Indicator Controls & Zoom Range Bar */}

        <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5 flex-wrap gap-2 text-xs">

          {/* Main Overlay & Sub Indicator Selector */}

          <div className="flex items-center space-x-4 flex-wrap gap-y-1.5">

            {/* Main Chart Switcher */}

            <div className="flex items-center space-x-1.5">

              <span className="text-[11px] font-medium text-slate-400 flex items-center gap-1">

                <Layers className="w-3 h-3 text-indigo-400" /> 主图:

              </span>

              <div className="inline-flex bg-slate-950 p-0.5 rounded-lg border border-slate-800">

                {(['MA', 'BOLL', 'NONE'] as const).map((m) => (

                  <button

                    key={m}

                    onClick={() => setMainIndicator(m)}

                    className={`px-2 py-0.5 rounded font-mono text-[11px] font-semibold transition-all ${

                      mainIndicator === m ? 'bg-indigo-950 text-indigo-300 border border-indigo-700/60' : 'text-slate-400 hover:text-slate-200'

                    }`}

                  >

                    {m === 'MA' ? 'MA均线' : m === 'BOLL' ? 'BOLL布林' : '无'}

                  </button>

                ))}

              </div>

            </div>



            {/* Sub Chart Switcher */}

            <div className="flex items-center space-x-1.5">

              <span className="text-[11px] font-medium text-slate-400 flex items-center gap-1">

                <BarChart3 className="w-3 h-3 text-amber-400" /> 副图指标:

              </span>

              <div className="inline-flex bg-slate-950 p-0.5 rounded-lg border border-slate-800">

                {(['VOL', 'MACD', 'KDJ', 'RSI'] as const).map((sub) => (

                  <button

                    key={sub}

                    onClick={() => setSubIndicator(sub)}

                    className={`px-2.5 py-0.5 rounded font-mono text-[11px] font-bold transition-all ${

                      subIndicator === sub 

                        ? 'bg-amber-950/90 text-amber-300 border border-amber-600/60 shadow-sm' 

                        : 'text-slate-400 hover:text-slate-200'

                    }`}

                  >

                    {sub}

                  </button>

                ))}

              </div>

            </div>

          </div>



          {/* Quick Zoom Time Span Buttons */}

          <div className="flex items-center space-x-1.5">

            <span className="text-[11px] text-slate-500">缩放视野:</span>

            {[

              { label: '近1月', bars: 22 },

              { label: '近3月', bars: 66 },

              { label: '近半年', bars: 130 },

              { label: '近1年', bars: 250 },

              { label: '全部', bars: 0 }

            ].map((span) => (

              <button

                key={span.label}

                onClick={() => handleSetQuickRange(span.bars)}

                className="px-2 py-0.5 rounded bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-300 hover:text-white text-[11px] font-medium transition-colors"

              >

                {span.label}

              </button>

            ))}

          </div>

        </div>



        {/* Chart Canvas Area */}

        {isLoading ? (

          <div className="h-96 flex flex-col items-center justify-center text-slate-400 text-xs space-y-2">

            <RefreshCw className="w-6 h-6 animate-spin text-indigo-400" />

            <span>深度历史 K 线与多周期技术指标加载中...</span>

          </div>

        ) : (

          <div className={`w-full transition-all ${isMaximized ? 'flex-1 min-h-[480px]' : 'h-[420px] sm:h-[480px]'}`}>

            <ReactECharts

              ref={echartsRef}

              option={option}

              style={{ height: '100%', width: '100%' }}

              notMerge={true}

              lazyUpdate={true}

            />

          </div>

        )}



        {/* Interactive Gesture Tip */}

        <div className="flex items-center justify-between text-[11px] text-slate-500 px-1">

          <div className="flex items-center space-x-3">

            <span>💡 提示：按住鼠标左键可<b>左右平移K线</b>；滚动滑轮可<b>缩放时间跨度</b>；拖动底部滑块可精准调节视野。</span>

          </div>

          {dataHealth.updatedAt && (

            <span className="font-mono text-slate-500">

              数据源: {dataHealth.source} ({dataHealth.updatedAt})

            </span>

          )}

        </div>



        {/* Collapsible News & Announcements Section */}

        <div className="bg-slate-950/70 border border-slate-800/90 rounded-2xl overflow-hidden transition-all">

          <div 

            onClick={() => setIsNewsExpanded(!isNewsExpanded)}

            className="flex items-center justify-between p-3.5 cursor-pointer hover:bg-slate-900/50 transition-colors select-none"

          >

            <div className="flex items-center space-x-2">

              <div className="p-1 bg-rose-950/60 border border-rose-800/40 rounded-lg text-rose-400">

                <Newspaper className="w-3.5 h-3.5" />

              </div>

              <h4 className="text-xs sm:text-sm font-bold text-slate-200 flex items-center gap-1.5">

                <span>权威财经报道与重大公告</span>

                <span className="text-[10px] px-1.5 py-0.2 rounded bg-rose-950/80 text-rose-300 border border-rose-700/50">

                  财联社 / 东方财富 / 证券时报

                </span>

                <span className="text-[11px] text-slate-500 font-normal">

                  ({stockNews.length} 条资讯)

                </span>

              </h4>

            </div>



            <div className="flex items-center space-x-2">

              <button

                onClick={(e) => {

                  e.stopPropagation();

                  fetchStockNews(true);

                }}

                disabled={isLoadingNews}

                className="px-2 py-0.5 text-xs text-slate-300 hover:text-white bg-slate-900 hover:bg-slate-800 border border-slate-700/60 rounded-lg flex items-center space-x-1 transition-colors"

                title="强制刷新个股新闻"

              >

                <RefreshCw className={`w-3 h-3 ${isLoadingNews ? 'animate-spin text-indigo-400' : ''}`} />

                <span className="hidden sm:inline text-[11px]">刷新</span>

              </button>

              {isNewsExpanded ? <ChevronUp className="w-4 h-4 text-slate-400" /> : <ChevronDown className="w-4 h-4 text-slate-400" />}

            </div>

          </div>



          {/* News List Content (Collapsible) */}

          {isNewsExpanded && (

            <div className="p-3.5 pt-0 border-t border-slate-800/60">

              {isLoadingNews ? (

                <div className="py-5 text-center text-xs text-slate-500">

                  正在检索【{stockName || symbol}】最新官方公告与财经新闻...

                </div>

              ) : stockNews.length === 0 ? (

                <div className="py-4 text-center text-xs text-slate-500">

                  近期暂未检索到该股票的重大公告或新闻异动，消息面整体平稳。

                </div>

              ) : (

                <div className="space-y-2 max-h-48 overflow-y-auto pr-1 custom-scrollbar">

                  {stockNews.map((news, i) => (

                    <div

                      key={i}

                      className="p-2.5 rounded-xl bg-slate-900/60 border border-slate-800/80 hover:border-slate-700 transition-all flex flex-col space-y-1 group"

                    >

                      <div className="flex items-center justify-between text-xs">

                        <div className="flex items-center space-x-2">

                          <span className="font-mono text-[10px] text-slate-400">

                            {news.publish_time}

                          </span>

                          <span className="px-1.5 py-0.2 rounded text-[10px] font-medium bg-slate-800 text-indigo-300 border border-slate-700/60">

                            {news.source}

                          </span>

                          {news.is_important && (

                            <span className="px-1.5 py-0.2 rounded text-[9px] font-bold bg-rose-950 text-rose-300 border border-rose-700/60">

                              重点事项

                            </span>

                          )}

                        </div>



                        {news.url && (

                          <a

                            href={news.url}

                            target="_blank"

                            rel="noopener noreferrer"

                            className="text-slate-400 group-hover:text-indigo-400 hover:underline text-[11px] flex items-center space-x-0.5"

                          >

                            <span>查看原文</span>

                            <ExternalLink className="w-3 h-3" />

                          </a>

                        )}

                      </div>



                      <a

                        href={news.url || '#'}

                        target="_blank"

                        rel="noopener noreferrer"

                        className="text-xs font-semibold text-slate-200 group-hover:text-rose-300 transition-colors line-clamp-1"

                      >

                        {news.title}

                      </a>



                      {news.content && news.content !== news.title && (

                        <p className="text-[11px] text-slate-400 line-clamp-2 leading-relaxed">

                          {news.content}

                        </p>

                      )}

                    </div>

                  ))}

                </div>

              )}

            </div>

          )}

        </div>

      </div>

    </div>

  );

};

