import React, { useState, useEffect, Suspense } from 'react';
import axios from 'axios';
import { Header } from './components/Header';
import { PositionItem, WatchlistItem, LLMConfigItem, ThemeId, AlertNotificationItem } from './types';
import { GlobalAlertModal } from './components/GlobalAlertModal';
import { AlertCenterModal } from './components/AlertCenterModal';

const Dashboard = React.lazy(() => import('./components/Dashboard').then((module) => ({ default: module.Dashboard })));
const PortfolioManager = React.lazy(() => import('./components/PortfolioManager').then((module) => ({ default: module.PortfolioManager })));
const AIAnalysisReport = React.lazy(() => import('./components/AIAnalysisReport').then((module) => ({ default: module.AIAnalysisReport })));
const TradeReviewTab = React.lazy(() => import('./components/TradeReviewTab').then((module) => ({ default: module.TradeReviewTab })));
const StockDetailModal = React.lazy(() => import('./components/StockDetailModal').then((module) => ({ default: module.StockDetailModal })));
const SettingsModal = React.lazy(() => import('./components/SettingsModal').then((module) => ({ default: module.SettingsModal })));
const EtfDcaPaperModal = React.lazy(() => import('./components/EtfDcaPaperModal').then((module) => ({ default: module.EtfDcaPaperModal })));
const CycleAtlasModal = React.lazy(() => import('./components/CycleAtlasModal').then((module) => ({ default: module.CycleAtlasModal })));

const LoadingWorkspace = () => (
  <div className="surface-card flex min-h-[320px] items-center justify-center rounded-2xl text-sm text-slate-400">
    正在加载工作台…
  </div>
);

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'dashboard' | 'portfolio' | 'ai' | 'trade_review'>('dashboard');
  const [positions, setPositions] = useState<PositionItem[]>([]);
  const [watchlists, setWatchlists] = useState<WatchlistItem[]>([]);
  const [llmConfigs, setLlmConfigs] = useState<LLMConfigItem[]>([]);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [dataError, setDataError] = useState<string | null>(null);

  // Theme Management
  const [theme, setTheme] = useState<ThemeId>(() => {
    return (localStorage.getItem('app_theme') as ThemeId) || 'indigo';
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('app_theme', theme);
  }, [theme]);

  const [selectedStockSymbol, setSelectedStockSymbol] = useState<string | null>(null);
  const [selectedStockMeta, setSelectedStockMeta] = useState<any>(null);
  const [isSettingsOpen, setIsSettingsOpen] = useState<boolean>(false);
  const [aiTargetScope, setAiTargetScope] = useState<string>('ALL');
  const [aiAutoStartKey, setAiAutoStartKey] = useState<number>(0);

  const [isSearchOpen, setIsSearchOpen] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>('');

  // Real-time Stop-Loss & Take-Profit Unread Alerts & Alert Center
  const [unreadAlerts, setUnreadAlerts] = useState<AlertNotificationItem[]>([]);
  const [isAlertModalOpen, setIsAlertModalOpen] = useState<boolean>(false);
  const [isAlertCenterOpen, setIsAlertCenterOpen] = useState<boolean>(false);
  const [isEtfDcaPaperOpen, setIsEtfDcaPaperOpen] = useState<boolean>(false);
  const [isCycleAtlasOpen, setIsCycleAtlasOpen] = useState<boolean>(false);

  const fetchUnreadAlerts = async () => {
    try {
      const res = await axios.get('/api/v1/stocks/alerts/unread');
      const newAlerts: AlertNotificationItem[] = res.data || [];
      setUnreadAlerts((prev) => {
        const prevIds = new Set(prev.map((a) => a.id));
        const hasFresh = newAlerts.some((a) => !prevIds.has(a.id));
        if (hasFresh && newAlerts.length > 0) {
          setIsAlertModalOpen(true);
        }
        return newAlerts;
      });
    } catch (err) {
      // ignore polling network errors
    }
  };

  const handleMarkAlertsRead = async (alertIds?: number[]) => {
    try {
      await axios.post('/api/v1/stocks/alerts/mark-read', {
        alert_ids: alertIds
      });
      fetchUnreadAlerts();
    } catch (err) {
      console.error('Failed to mark alerts as read:', err);
    }
  };

  // Check if current time is within China A-share trading hours
  const isTradingTime = (): boolean => {
    const now = new Date();
    const day = now.getDay();
    if (day === 0 || day === 6) return false;
    const time = now.getHours() * 100 + now.getMinutes();
    return (time >= 915 && time <= 1135) || (time >= 1255 && time <= 1505);
  };

  useEffect(() => {
    fetchAllData();
    fetchUnreadAlerts();

    // Only periodically poll for unread alerts during active A-share trading hours
    const alertTimer = setInterval(() => {
      if (isTradingTime()) {
        fetchUnreadAlerts();
      }
    }, 15000);

    // Refresh once when window/tab is focused
    const handleFocus = () => {
      fetchUnreadAlerts();
    };
    window.addEventListener('focus', handleFocus);

    return () => {
      clearInterval(alertTimer);
      window.removeEventListener('focus', handleFocus);
    };
  }, []);

  // Global Keyboard Shortcuts (Ctrl+K to Search, Esc to Close)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setIsSearchOpen((prev) => !prev);
      } else if (e.key === 'Escape') {
        setIsSearchOpen(false);
        setIsSettingsOpen(false);
        setSelectedStockSymbol(null);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const fetchAllData = async () => {
    setIsRefreshing(true);
    try {
      const [posRes, watchRes, cfgRes] = await Promise.all([
        axios.get('/api/v1/stocks/positions'),
        axios.get('/api/v1/stocks/watchlists'),
        axios.get('/api/v1/config/llm')
      ]);
      setPositions(posRes.data || []);
      setWatchlists(watchRes.data || []);
      setLlmConfigs(cfgRes.data || []);
      setDataError(null);
    } catch (err) {
      console.error('Failed to load application data:', err);
      setDataError('持仓或配置数据加载失败，请检查后端服务与网络连接。');
    } finally {
      setIsRefreshing(false);
    }
  };

  const activeLLM = llmConfigs.find((c) => c.is_active) || llmConfigs[0];

  const handleSwitchModel = async (provider: string) => {
    try {
      await axios.post('/api/v1/config/llm', {
        provider_name: provider,
        set_active: true
      });
      fetchAllData();
    } catch (err) {
      console.error('Failed to switch model provider:', err);
      setDataError('切换模型失败，当前模型配置未改变。');
    }
  };

  const handleTriggerAIFromDashboard = () => {
    setAiTargetScope('ALL');
    setAiAutoStartKey(Date.now());
    setActiveTab('ai');
  };

  const allKnownStocks = [
    ...positions.map((p) => ({ symbol: p.symbol, name: p.name, type: '持仓' })),
    ...watchlists.map((w) => ({ symbol: w.symbol, name: w.name, type: '自选' }))
  ].filter((v, i, a) => a.findIndex((t) => t.symbol === v.symbol) === i);

  const filteredSearchStocks = searchQuery.trim()
    ? allKnownStocks.filter(
        (s) => s.symbol.includes(searchQuery.trim()) || s.name.includes(searchQuery.trim())
      )
    : allKnownStocks;

  return (
    <div className="app-shell text-slate-100 flex flex-col font-sans" data-theme={theme}>
      {/* Top Header */}
      <Header
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        activeLLM={activeLLM}
        onOpenSettings={() => setIsSettingsOpen(true)}
        onRefreshData={fetchAllData}
        isRefreshing={isRefreshing}
        onOpenSearch={() => setIsSearchOpen(true)}
        currentTheme={theme}
        onThemeChange={setTheme}
        unreadAlertCount={unreadAlerts.length}
        onOpenAlerts={() => setIsAlertCenterOpen(true)}
        onOpenEtfDcaPaper={() => setIsEtfDcaPaperOpen(true)}
        onOpenCycleAtlas={() => setIsCycleAtlasOpen(true)}
      />

      {dataError && (
        <div role="alert" className="fixed bottom-5 right-5 z-50 flex max-w-sm items-center gap-3 rounded-xl border border-red-800/60 bg-slate-900 px-4 py-3 text-sm text-red-100 shadow-2xl shadow-slate-950/50">
          <span>{dataError}</span>
          <button onClick={fetchAllData} className="shrink-0 rounded-lg bg-red-900/50 px-2.5 py-1 text-xs font-semibold hover:bg-red-800">重试</button>
          <button onClick={() => setDataError(null)} className="text-red-300 hover:text-white" aria-label="关闭提示">×</button>
        </div>
      )}

      <Suspense fallback={<LoadingWorkspace />}>

      {/* Main App Workspace */}
      <main className={`app-content flex-1 w-full mx-auto px-4 py-5 sm:px-6 sm:py-7 xl:px-8 transition-all ${
        activeTab === 'ai' || activeTab === 'trade_review' ? 'max-w-[1780px]' : 'max-w-7xl'
      }`}>
        {activeTab === 'dashboard' && (
          <Dashboard
            positions={positions}
            watchlists={watchlists}
            onTriggerAI={handleTriggerAIFromDashboard}
            onSelectStock={(symbol) => setSelectedStockSymbol(symbol)}
          />
        )}

        {activeTab === 'portfolio' && (
          <PortfolioManager
            positions={positions}
            watchlists={watchlists}
            onRefresh={fetchAllData}
            onSelectStock={(symbol) => setSelectedStockSymbol(symbol)}
            onOpenAlertCenter={() => setIsAlertCenterOpen(true)}
          />
        )}

        {(activeTab === 'ai') && (
          <AIAnalysisReport
            activeLLM={activeLLM}
            llmConfigs={llmConfigs}
            onSwitchModel={handleSwitchModel}
            initialScope={aiTargetScope}
            autoStartKey={aiAutoStartKey}
          />
        )}

        {activeTab === 'trade_review' && (
          <TradeReviewTab
            onSelectStock={(symbol, meta) => {
              setSelectedStockSymbol(symbol);
              setSelectedStockMeta(meta || null);
            }}
            onRefreshAll={fetchAllData}
            onOpenSettings={() => setIsSettingsOpen(true)}
          />
        )}

      </main>


      {/* Stock K-Line Detail Modal */}
      {selectedStockSymbol && (
        <StockDetailModal
          symbol={selectedStockSymbol}
          name={selectedStockMeta?.name || selectedStockMeta?.stockName}
          recommendPrice={selectedStockMeta?.recommend_price || selectedStockMeta?.recommendPrice}
          targetPrice={selectedStockMeta?.target_price || selectedStockMeta?.targetPrice}
          stopLossPrice={selectedStockMeta?.stop_loss_price || selectedStockMeta?.stopLossPrice}
          recommendDate={selectedStockMeta?.recommend_date || selectedStockMeta?.recommendDate}
          recommendStatus={selectedStockMeta?.status || selectedStockMeta?.recommendStatus}
          strategyName={selectedStockMeta?.strategy_name || selectedStockMeta?.strategyName}
          strategyNote={selectedStockMeta?.core_thesis || selectedStockMeta?.clean_thesis || selectedStockMeta?.strategyNote}
          onClose={() => {
            setSelectedStockSymbol(null);
            setSelectedStockMeta(null);
          }}
          onTriggerStockAI={(symbol) => {
            setSelectedStockSymbol(null);
            setSelectedStockMeta(null);
            setAiTargetScope(`SINGLE:${symbol}`);
            setAiAutoStartKey(Date.now());
            setActiveTab('ai');
          }}
        />
      )}

      {/* Settings Modal */}
      {isSettingsOpen && (
        <SettingsModal
          llmConfigs={llmConfigs}
          onClose={() => setIsSettingsOpen(false)}
          onRefreshConfigs={fetchAllData}
        />
      )}

      {/* Global Quick Search Modal (Ctrl+K) */}
      {isSearchOpen && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center pt-20 sm:pt-24 p-4 overflow-y-auto"
          onClick={(e) => {
            if (e.target === e.currentTarget) setIsSearchOpen(false);
          }}
        >
          <div
            className="modal-animate-in surface-card rounded-2xl max-w-lg w-full p-4 space-y-3 shadow-2xl border border-indigo-500/40"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-2">
              <span className="text-xs font-bold text-indigo-300">🔍 全局快捷股票搜索 (Esc 退出)</span>
              <span className="px-2 py-0.5 text-[10px] bg-slate-800 text-slate-400 rounded-md font-mono">Ctrl + K</span>
            </div>

            <input
              type="text"
              autoFocus
              placeholder="输入股票代码或中文名称搜索..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3.5 py-2.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500 font-mono"
            />

            <div className="max-h-60 overflow-y-auto space-y-1">
              {filteredSearchStocks.length === 0 ? (
                <div className="text-xs text-slate-500 text-center py-4">未找到匹配的股票</div>
              ) : (
                filteredSearchStocks.map((stk) => (
                  <div
                    key={stk.symbol}
                    onClick={() => {
                      setIsSearchOpen(false);
                      setSearchQuery('');
                      setSelectedStockSymbol(stk.symbol);
                    }}
                    className="p-2.5 bg-slate-950 hover:bg-indigo-950/50 border border-slate-800/80 rounded-xl flex items-center justify-between cursor-pointer transition-colors"
                  >
                    <div className="flex items-center space-x-2">
                      <span className="font-bold text-xs text-slate-100">{stk.name}</span>
                      <span className="text-xs font-mono text-slate-400">({stk.symbol})</span>
                    </div>
                    <span className="text-[10px] px-2 py-0.5 bg-slate-800 text-slate-300 rounded-full font-semibold">
                      {stk.type}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Global Real-time Stop-Loss & Take-Profit Alert Popup Modal */}
      {isAlertModalOpen && unreadAlerts.length > 0 && (
        <GlobalAlertModal
          alerts={unreadAlerts}
          onClose={() => setIsAlertModalOpen(false)}
          onMarkRead={handleMarkAlertsRead}
          onSelectStock={(symbol) => setSelectedStockSymbol(symbol)}
          onOpenAlertCenter={() => {
            setIsAlertModalOpen(false);
            setIsAlertCenterOpen(true);
          }}
        />
      )}

      {/* Centralized Alert Notification Center Modal */}
      {isAlertCenterOpen && (
        <AlertCenterModal
          onClose={() => setIsAlertCenterOpen(false)}
          onSelectStock={(symbol) => setSelectedStockSymbol(symbol)}
          onAlertsChanged={fetchUnreadAlerts}
        />
      )}

      {/* ETF Long-Term DCA Scanner & Live Paper-Trading Simulator Modal */}
      {isEtfDcaPaperOpen && (
        <EtfDcaPaperModal
          isOpen={isEtfDcaPaperOpen}
          onClose={() => setIsEtfDcaPaperOpen(false)}
          onSelectStock={(symbol) => setSelectedStockSymbol(symbol)}
        />
      )}

      {/* A-Share Cycle Atlas & Policy Inflection Library Modal */}
      {isCycleAtlasOpen && (
        <CycleAtlasModal
          isOpen={isCycleAtlasOpen}
          onClose={() => setIsCycleAtlasOpen(false)}
        />
      )}
      </Suspense>
    </div>
  );
};

export default App;
