import React, { useState, useMemo, useEffect } from 'react';
import { Plus, Upload, Trash2, Clipboard, FileText, Check, FolderPlus, Edit3, Layers, ArrowUpDown, ArrowUp, ArrowDown, MoveRight, AlertTriangle, Archive, X, Tag, PlusCircle, BookmarkCheck, Target, ShieldAlert, Bell, Search } from 'lucide-react';
import { PositionItem, WatchlistItem, PortfolioRiskReport } from '../types';
import { AccountFundBar } from './AccountFundBar';
import { StopLossModal } from './StopLossModal';

import axios from 'axios';

// Helper to normalize and extract multiple sector/category tags from a string
export const getWatchlistCategories = (category?: string): string[] => {
  if (!category) return ['默认自选'];
  const parts = category
    .split(/[,，/、|;；\s]+/)
    .map(s => s.trim())
    .filter(Boolean);
  return parts.length > 0 ? Array.from(new Set(parts)) : ['默认自选'];
};

export const INVESTMENT_HORIZONS = [
  { key: '短线博弈', label: '⚡ 短线博弈', desc: '1~5日快进快出 / 严格止损', colorClass: 'text-amber-300 bg-amber-950/80 border-amber-700/60' },
  { key: '中线波段', label: '📈 中线波段', desc: '1~6个月波段 / 依托周线MA20', colorClass: 'text-indigo-300 bg-indigo-950/80 border-indigo-700/60' },
  { key: '长线定投', label: '🌱 长线定投', desc: '低估值/ETF分批定投吸筹', colorClass: 'text-emerald-300 bg-emerald-950/80 border-emerald-700/60' },
  { key: '网格底仓', label: '🛡️ 网格底仓', desc: '底仓持有+高抛低吸做T', colorClass: 'text-purple-300 bg-purple-950/80 border-purple-700/60' },
];

export const getHorizonBadge = (tag?: string) => {
  if (!tag) return INVESTMENT_HORIZONS[2];
  if (tag.includes('短') || tag.includes('高吸') || tag.includes('博弈')) return INVESTMENT_HORIZONS[0];
  if (tag.includes('中') || tag.includes('波段') || tag.includes('趋势')) return INVESTMENT_HORIZONS[1];
  if (tag.includes('长') || tag.includes('定投') || tag.includes('价值')) return INVESTMENT_HORIZONS[2];
  if (tag.includes('网格') || tag.includes('做T') || tag.includes('底仓')) return INVESTMENT_HORIZONS[3];
  return INVESTMENT_HORIZONS[2];
};

interface PortfolioManagerProps {
  positions: PositionItem[];
  watchlists: WatchlistItem[];
  onRefresh: () => void;
  onSelectStock: (symbol: string) => void;
  onOpenAlertCenter?: () => void;
}

export const PortfolioManager: React.FC<PortfolioManagerProps> = ({
  positions,
  watchlists,
  onRefresh,
  onSelectStock,
  onOpenAlertCenter
}) => {
  const [activeTab, setActiveTab] = useState<'position' | 'cleared' | 'watchlist'>('position');
  const [clearedPositions, setClearedPositions] = useState<PositionItem[]>([]);
  const [selectedStopLossPosition, setSelectedStopLossPosition] = useState<PositionItem | null>(null);
  const [riskReport, setRiskReport] = useState<PortfolioRiskReport | null>(null);
  const [isRiskPanelOpen, setIsRiskPanelOpen] = useState<boolean>(false);
  const [isLoadingRisk, setIsLoadingRisk] = useState<boolean>(false);

  const fetchPortfolioRisk = async () => {
    setIsLoadingRisk(true);
    try {
      const res = await axios.get('/api/v1/stocks/portfolio/risk-analysis');
      setRiskReport(res.data);
    } catch (err) {
      console.error('Failed to fetch portfolio risk analysis:', err);
    } finally {
      setIsLoadingRisk(false);
    }
  };

  useEffect(() => {
    if (positions.length > 0) {
      fetchPortfolioRisk();
    } else {
      setRiskReport(null);
    }
  }, [positions.length]);


  useEffect(() => {
    fetchClearedPositions();
  }, []);

  const fetchClearedPositions = async () => {
    try {
      const res = await axios.get('/api/v1/stocks/positions?status=CLEARED');
      setClearedPositions(res.data || []);
    } catch (err) {
      console.error('Failed to fetch cleared positions:', err);
    }
  };

  const [selectedCategory, setSelectedCategory] = useState<string>('ALL');

  // Sorting State
  const [sortField, setSortField] = useState<string | null>(null);
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('desc');

  // Multi-Select Checkboxes State
  const [selectedIds, setSelectedIds] = useState<number[]>([]);

  // Import Modal State
  const [isImportModalOpen, setIsImportModalOpen] = useState(false);
  const [importText, setImportText] = useState('');
  const [parsedPreview, setParsedPreview] = useState<any[]>([]);
  const [importCategory, setImportCategory] = useState<string>('同花顺板块');
  const [isParsing, setIsParsing] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isSyncingKlines, setIsSyncingKlines] = useState(false);

  const handleSyncKlines = async () => {
    setIsSyncingKlines(true);
    try {
      const res = await axios.post('/api/v1/stocks/sync-klines');
      const elapsed = res.data.elapsed_seconds ? `（多线程并发仅耗时 ${res.data.elapsed_seconds} 秒）` : '';
      alert(`🎉 1年K线并发同步完成！${elapsed}\n已成功将 ${res.data.synced} / ${res.data.total} 只自选与持仓标的过去 1 年的日K线及全维量化指标落库存储，AI 交易教练与选股 Agent 已具备毫秒级离线推演能力！`);
    } catch (err) {
      alert('同步失败，请检查网络连接');
    } finally {
      setIsSyncingKlines(false);
    }
  };

  // Manual Add Form State
  const [symbol, setSymbol] = useState('');
  const [name, setName] = useState('');
  const [costPrice, setCostPrice] = useState('');
  const [volume, setVolume] = useState('');
  const [strategyTag, setStrategyTag] = useState('长线定投');
  const [categoryTag, setCategoryTag] = useState('默认自选');

  // Multi-Category Modal & State for individual stock
  const [managingStock, setManagingStock] = useState<WatchlistItem | null>(null);
  const [stockCategories, setStockCategories] = useState<string[]>([]);
  const [newCustomCategory, setNewCustomCategory] = useState<string>('');

  // Compute Distinct Categories and Counts for Watchlists (support multiple sectors per stock)
  const categoryStats = useMemo(() => {
    const counts: Record<string, number> = {};
    watchlists.forEach((w) => {
      const cats = getWatchlistCategories(w.category);
      cats.forEach((cat) => {
        counts[cat] = (counts[cat] || 0) + 1;
      });
    });
    return Object.entries(counts).map(([name, count]) => ({ name, count }));
  }, [watchlists]);

  // All distinct category names for selection
  const allAvailableCategories = useMemo(() => {
    const set = new Set<string>();
    categoryStats.forEach(c => set.add(c.name));
    if (!set.has('默认自选')) set.add('默认自选');
    return Array.from(set);
  }, [categoryStats]);

  // Quick Search & Filter State
  const [searchKeyword, setSearchKeyword] = useState<string>('');
  const [jumpPageInput, setJumpPageInput] = useState<string>('');

  // Filtered Watchlists by Selected Sector Tab & Search
  const filteredWatchlists = useMemo(() => {
    let list = watchlists;
    if (selectedCategory !== 'ALL') {
      list = list.filter((w) => {
        const cats = getWatchlistCategories(w.category);
        return cats.includes(selectedCategory);
      });
    }
    if (searchKeyword.trim()) {
      const q = searchKeyword.trim().toLowerCase();
      list = list.filter((w) =>
        (w.symbol && w.symbol.toLowerCase().includes(q)) ||
        (w.name && w.name.toLowerCase().includes(q))
      );
    }
    return list;
  }, [watchlists, selectedCategory, searchKeyword]);

  // Filtered Positions by Search
  const filteredPositions = useMemo(() => {
    let list = positions;
    if (searchKeyword.trim()) {
      const q = searchKeyword.trim().toLowerCase();
      list = list.filter((p) =>
        (p.symbol && p.symbol.toLowerCase().includes(q)) ||
        (p.name && p.name.toLowerCase().includes(q))
      );
    }
    return list;
  }, [positions, searchKeyword]);

  // Filtered Cleared Positions by Search
  const filteredClearedPositions = useMemo(() => {
    let list = clearedPositions;
    if (searchKeyword.trim()) {
      const q = searchKeyword.trim().toLowerCase();
      list = list.filter((p) =>
        (p.symbol && p.symbol.toLowerCase().includes(q)) ||
        (p.name && p.name.toLowerCase().includes(q))
      );
    }
    return list;
  }, [clearedPositions, searchKeyword]);

  const handleSort = (field: string) => {
    if (sortField === field) {
      if (sortOrder === 'desc') {
        setSortOrder('asc');
      } else {
        setSortField(null);
        setSortOrder('desc');
      }
    } else {
      setSortField(field);
      setSortOrder('desc');
    }
  };

  const renderSortIcon = (field: string) => {
    if (sortField !== field) {
      return <ArrowUpDown className="w-3 h-3 text-slate-500" />;
    }
    return sortOrder === 'asc' ? (
      <ArrowUp className="w-3.5 h-3.5 text-indigo-400 font-bold" />
    ) : (
      <ArrowDown className="w-3.5 h-3.5 text-indigo-400 font-bold" />
    );
  };

  const parsePctChg = (val: string) => {
    if (!val) return 0;
    const cleaned = val.replace('%', '').replace('+', '');
    const num = parseFloat(cleaned);
    return isNaN(num) ? 0 : num;
  };

  // Sorted Watchlists
  const sortedWatchlists = useMemo(() => {
    let list = [...filteredWatchlists];
    if (!sortField) return list;

    list.sort((a: any, b: any) => {
      let valA = a[sortField];
      let valB = b[sortField];

      if (sortField === 'pct_chg') {
        valA = parsePctChg(a.pct_chg);
        valB = parsePctChg(b.pct_chg);
      }

      if (valA === undefined || valA === null) return 1;
      if (valB === undefined || valB === null) return -1;

      if (typeof valA === 'number' && typeof valB === 'number') {
        return sortOrder === 'asc' ? valA - valB : valB - valA;
      }
      return sortOrder === 'asc'
        ? String(valA).localeCompare(String(valB), 'zh-CN')
        : String(valB).localeCompare(String(valA), 'zh-CN');
    });

    return list;
  }, [filteredWatchlists, sortField, sortOrder]);

  // Sorted Positions
  const sortedPositions = useMemo(() => {
    let list = [...filteredPositions];
    if (!sortField) return list;

    list.sort((a: any, b: any) => {
      let valA = a[sortField];
      let valB = b[sortField];

      if (sortField === 'pct_chg') {
        valA = parsePctChg(a.pct_chg);
        valB = parsePctChg(b.pct_chg);
      }

      if (valA === undefined || valA === null) return 1;
      if (valB === undefined || valB === null) return -1;

      if (typeof valA === 'number' && typeof valB === 'number') {
        return sortOrder === 'asc' ? valA - valB : valB - valA;
      }
      return sortOrder === 'asc'
        ? String(valA).localeCompare(String(valB), 'zh-CN')
        : String(valB).localeCompare(String(valA), 'zh-CN');
    });

    return list;
  }, [filteredPositions, sortField, sortOrder]);

  // Pagination State for Positions, Watchlists & Cleared
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [pageSize, setPageSize] = useState<number>(30);

  useEffect(() => {
    setCurrentPage(1);
    setJumpPageInput('');
  }, [activeTab, sortField, sortOrder, selectedCategory, pageSize, searchKeyword]);

  const totalItems = useMemo(() => {
    if (activeTab === 'position') return sortedPositions.length;
    if (activeTab === 'watchlist') return sortedWatchlists.length;
    return filteredClearedPositions.length;
  }, [activeTab, sortedPositions.length, sortedWatchlists.length, filteredClearedPositions.length]);

  const totalPages = useMemo(() => {
    return Math.max(1, Math.ceil(totalItems / pageSize));
  }, [totalItems, pageSize]);

  const paginatedPositions = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return sortedPositions.slice(start, start + pageSize);
  }, [sortedPositions, currentPage, pageSize]);

  const paginatedWatchlists = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return sortedWatchlists.slice(start, start + pageSize);
  }, [sortedWatchlists, currentPage, pageSize]);

  const paginatedClearedPositions = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredClearedPositions.slice(start, start + pageSize);
  }, [filteredClearedPositions, currentPage, pageSize]);

  // Checkbox selection helpers with O(1) Set lookup
  const currentVisibleItems = useMemo(() => {
    if (activeTab === 'position') return paginatedPositions;
    if (activeTab === 'watchlist') return paginatedWatchlists;
    return paginatedClearedPositions;
  }, [activeTab, paginatedPositions, paginatedWatchlists, paginatedClearedPositions]);

  const selectedIdsSet = useMemo(() => new Set(selectedIds), [selectedIds]);

  const isAllSelected = currentVisibleItems.length > 0 && currentVisibleItems.every((item) => selectedIdsSet.has(item.id));

  const toggleSelectAll = () => {
    if (isAllSelected) {
      const currentIds = new Set(currentVisibleItems.map((item) => item.id));
      setSelectedIds(selectedIds.filter((id) => !currentIds.has(id)));
    } else {
      const newIds = Array.from(new Set([...selectedIds, ...currentVisibleItems.map((item) => item.id)]));
      setSelectedIds(newIds);
    }
  };

  const toggleSelectId = (id: number) => {
    if (selectedIdsSet.has(id)) {
      setSelectedIds(selectedIds.filter((i) => i !== id));
    } else {
      setSelectedIds([...selectedIds, id]);
    }
  };

  const selectAllMatchingItems = () => {
    const all = activeTab === 'position' ? sortedPositions : activeTab === 'watchlist' ? sortedWatchlists : filteredClearedPositions;
    setSelectedIds(all.map((item) => item.id));
  };

  // Batch Delete Actions
  const handleBatchDelete = async () => {
    if (selectedIds.length === 0) return;
    if (!confirm(`确定要批量删除已选中的 ${selectedIds.length} 项股票/基金吗？`)) return;

    try {
      const endpoint = activeTab === 'position' ? '/api/v1/stocks/positions/batch-delete' : '/api/v1/stocks/watchlists/batch-delete';
      await axios.post(endpoint, { ids: selectedIds });
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      alert('批量删除失败');
    }
  };

  // Batch Relocate / Append Action
  const handleBatchRelocate = async (targetCategory: string, mode: 'append' | 'replace' = 'append') => {
    if (selectedIds.length === 0 || !targetCategory) return;
    try {
      await axios.post('/api/v1/stocks/watchlists/batch-relocate', {
        ids: selectedIds,
        category: targetCategory,
        mode
      });
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      alert(mode === 'append' ? '批量追加板块失败' : '批量划转板块失败');
    }
  };

  // Stock Multi-Category Modal Handlers
  const handleOpenCategoryModal = (stock: WatchlistItem) => {
    setManagingStock(stock);
    setStockCategories(getWatchlistCategories(stock.category));
    setNewCustomCategory('');
  };

  const handleToggleStockCategory = (cat: string) => {
    setStockCategories((prev) => {
      if (prev.includes(cat)) {
        return prev.filter((c) => c !== cat);
      } else {
        return [...prev, cat];
      }
    });
  };

  const handleAddNewCustomCategory = () => {
    const trimmed = newCustomCategory.trim();
    if (!trimmed) return;
    if (!stockCategories.includes(trimmed)) {
      setStockCategories((prev) => [...prev, trimmed]);
    }
    setNewCustomCategory('');
  };

  const handleSaveStockCategories = async () => {
    if (!managingStock) return;
    try {
      const catsToSave = stockCategories.length > 0 ? stockCategories : ['默认自选'];
      await axios.put(`/api/v1/stocks/watchlists/${managingStock.id}/category`, {
        categories: catsToSave
      });
      setManagingStock(null);
      onRefresh();
    } catch (err) {
      alert('保存板块设置失败');
    }
  };

  const handleRemoveSingleCategory = async (watchlistId: number, catToRemove: string, currentCategoryStr?: string) => {
    const currentCats = getWatchlistCategories(currentCategoryStr);
    const remaining = currentCats.filter((c) => c !== catToRemove);
    try {
      await axios.put(`/api/v1/stocks/watchlists/${watchlistId}/category`, {
        categories: remaining.length > 0 ? remaining : ['默认自选']
      });
      onRefresh();
    } catch (err) {
      alert('移出板块失败');
    }
  };

  // Purge Entire Category (Delete Category AND all its stocks)
  const handlePurgeEntireSector = async (catName: string, count: number) => {
    if (!confirm(`【警告】确定要彻底删除整个板块【${catName}】以及包含的 ${count} 只股票/基金吗？`)) return;
    try {
      await axios.delete(`/api/v1/stocks/categories/${encodeURIComponent(catName)}/purge`);
      if (selectedCategory === catName) {
        setSelectedCategory('ALL');
      }
      setSelectedIds([]);
      onRefresh();
    } catch (err) {
      alert('清空整个板块失败');
    }
  };

  const handleManualAddPosition = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!symbol) return;

    try {
      if (activeTab === 'position') {
        if (!costPrice || !volume) return;
        await axios.post('/api/v1/stocks/positions', {
          symbol,
          name: name || undefined,
          cost_price: parseFloat(costPrice),
          current_volume: parseInt(volume),
          strategy_tag: strategyTag
        });
      } else {
        await axios.post('/api/v1/stocks/watchlists', {
          symbol,
          name: name || undefined,
          category: categoryTag || '默认自选'
        });
      }
      setSymbol('');
      setName('');
      setCostPrice('');
      setVolume('');
      onRefresh();
    } catch (err) {
      alert('添加失败，请检查数据格式');
    }
  };

  const handleUpdateStrategyTag = async (posId: number, newTag: string) => {
    try {
      await axios.patch(`/api/v1/stocks/positions/${posId}/strategy-tag`, {
        strategy_tag: newTag
      });
      onRefresh();
    } catch (err) {
      alert('更新投资周期失败');
    }
  };

  const handleDeletePosition = async (id: number) => {
    if (!confirm('确定删除该持仓项吗？')) return;
    try {
      await axios.delete(`/api/v1/stocks/positions/${id}`);
      onRefresh();
    } catch (err) {
      alert('删除失败');
    }
  };

  const handleDeleteWatchlist = async (id: number) => {
    if (!confirm('确定删除该自选股吗？')) return;
    try {
      await axios.delete(`/api/v1/stocks/watchlists/${id}`);
      onRefresh();
    } catch (err) {
      alert('删除失败');
    }
  };

  const handleChangeCategory = async (watchlistId: number, newCategory: string) => {
    try {
      await axios.put(`/api/v1/stocks/watchlists/${watchlistId}/category`, {
        category: newCategory
      });
      onRefresh();
    } catch (err) {
      alert('调整分类失败');
    }
  };

  const handleAddSectorTab = () => {
    const sectorName = prompt('请输入新板块/分类名称（如：半导体龙头、高股息板块）：');
    if (sectorName && sectorName.trim()) {
      setCategoryTag(sectorName.trim());
      setSelectedCategory(sectorName.trim());
    }
  };

  const handleRenameSector = async (oldName: string) => {
    const newName = prompt(`修改板块名称 [${oldName}] 为：`, oldName);
    if (newName && newName.trim() && newName !== oldName) {
      try {
        await axios.put('/api/v1/stocks/categories/rename', {
          old_name: oldName,
          new_name: newName.trim()
        });
        if (selectedCategory === oldName) {
          setSelectedCategory(newName.trim());
        }
        onRefresh();
      } catch (err) {
        alert('重命名板块失败');
      }
    }
  };

  const handleDeleteSectorOnly = async (catName: string) => {
    if (!confirm(`解散板块 [${catName}]：板块下的股票将归入“默认自选”，确定操作吗？`)) return;
    try {
      await axios.delete(`/api/v1/stocks/categories/${encodeURIComponent(catName)}`);
      if (selectedCategory === catName) {
        setSelectedCategory('ALL');
      }
      onRefresh();
    } catch (err) {
      alert('解散板块失败');
    }
  };

  const handleParseText = async () => {
    if (!importText.trim()) return;
    setIsParsing(true);
    try {
      const res = await axios.post('/api/v1/import/parse-text', {
        text: importText,
        target_type: activeTab === 'position' ? 'POSITION' : 'WATCHLIST'
      });
      setParsedPreview(res.data.items || []);
      if (res.data.default_category) {
        setImportCategory(res.data.default_category);
      }
    } catch (err) {
      alert('解析文本失败，请确保格式包含股票代码与名称/数量');
    } finally {
      setIsParsing(false);
    }
  };

  const [selectedFileName, setSelectedFileName] = useState<string>('');
  const [parseAttempted, setParseAttempted] = useState<boolean>(false);
  const [importTargetType, setImportTargetType] = useState<'POSITION' | 'CLEARED' | 'WATCHLIST'>('POSITION');


  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setSelectedFileName(file.name);
    setIsParsing(true);
    setParseAttempted(true);

    if (file.name.includes('清仓') || file.name.includes('历史持仓')) {
      setImportTargetType('CLEARED');
      setImportCategory('历史清仓');
    } else if (activeTab === 'position') {
      setImportTargetType('POSITION');
      setImportCategory('当前持仓');
    } else if (activeTab === 'cleared') {
      setImportTargetType('CLEARED');
      setImportCategory('历史清仓');
    } else {
      setImportTargetType('WATCHLIST');
    }

    const formData = new FormData();
    formData.append('file', file);
    try {
      const res = await axios.post('/api/v1/import/upload-file', formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      });
      const items = res.data.items || [];
      setParsedPreview(items);
      if (res.data.default_category) {
        setImportCategory(res.data.default_category);
        if (res.data.default_category.includes('清仓') || res.data.default_category.includes('历史持仓')) {
          setImportTargetType('CLEARED');
        }
      }
    } catch (err) {
      alert('解析同花顺导出文件失败，请检查文件格式');
    } finally {
      setIsParsing(false);
    }
  };

  const handleConfirmImport = async () => {
    if (parsedPreview.length === 0) return;
    setIsSubmitting(true);
    try {
      await axios.post('/api/v1/import/confirm', {
        target_type: importTargetType,
        items: parsedPreview.map((item) => ({
          ...item,
          target_type: importTargetType,
          category: importCategory || (importTargetType === 'CLEARED' ? '历史清仓' : '同花顺板块')
        }))
      });
      setIsImportModalOpen(false);
      setImportText('');
      setParsedPreview([]);
      onRefresh();
      fetchClearedPositions();
    } catch (err) {
      alert('确认导入失败');
    } finally {
      setIsSubmitting(false);
    }
  };


  const handlePurgeZeroVolume = async () => {
    if (!confirm('确定一键清理所有 0 股空仓股票吗？（清理后持仓列表将仅保留当前有实际份额的有效股票）')) return;
    try {
      const res = await axios.post('/api/v1/stocks/positions/purge-zero-volume');
      alert(`清理完成！已移除 ${res.data.purged_count} 只 0 股空仓记录。`);
      onRefresh();
    } catch (err) {
      alert('清理 0 股空仓记录失败');
    }
  };

  const zeroVolumeCount = useMemo(() => {
    return positions.filter(p => p.current_volume <= 0).length;
  }, [positions]);

  const renderPaginationBar = () => {
    if (totalItems === 0) return null;
    const startIdx = (currentPage - 1) * pageSize + 1;
    const endIdx = Math.min(currentPage * pageSize, totalItems);

    const handleJumpPage = (e: React.FormEvent) => {
      e.preventDefault();
      const pageNum = parseInt(jumpPageInput, 10);
      if (!isNaN(pageNum) && pageNum >= 1 && pageNum <= totalPages) {
        setCurrentPage(pageNum);
      }
    };

    return (
      <div className="mt-4 pt-3 border-t border-slate-800 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-slate-400 select-none">
        <div className="flex flex-wrap items-center gap-3">
          <span>
            显示第 <strong className="text-slate-200 font-mono">{startIdx}</strong> 到 <strong className="text-slate-200 font-mono">{endIdx}</strong> 条，
            共 <strong className="text-indigo-400 font-mono">{totalItems}</strong> 只标的
            {searchKeyword.trim() && (
              <span className="ml-1 text-slate-400">
                (已筛选，原板块共 {activeTab === 'watchlist' ? (selectedCategory === 'ALL' ? watchlists.length : (categoryStats.find(c => c.name === selectedCategory)?.count || 0)) : positions.length} 只)
              </span>
            )}
          </span>
          <div className="flex items-center space-x-1.5 border-l border-slate-800 pl-3">
            <span>每页：</span>
            <select
              value={pageSize}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="bg-slate-950 border border-slate-800 text-slate-200 rounded px-2 py-1 text-xs focus:outline-none focus:border-indigo-500 font-mono cursor-pointer"
            >
              <option value={15}>15 条/页</option>
              <option value={30}>30 条/页</option>
              <option value={50}>50 条/页</option>
              <option value={100}>100 条/页</option>
              <option value={200}>200 条/页</option>
            </select>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center space-x-1">
            <button
              onClick={() => setCurrentPage(1)}
              disabled={currentPage === 1}
              className="px-2.5 py-1 bg-slate-950 hover:bg-slate-800 border border-slate-800 disabled:opacity-30 disabled:hover:bg-slate-950 rounded text-slate-300 font-medium transition-colors"
            >
              首页
            </button>
            <button
              onClick={() => setCurrentPage(prev => Math.max(1, prev - 1))}
              disabled={currentPage === 1}
              className="px-2.5 py-1 bg-slate-950 hover:bg-slate-800 border border-slate-800 disabled:opacity-30 disabled:hover:bg-slate-950 rounded text-slate-300 font-medium transition-colors"
            >
              上一页
            </button>
            
            <div className="px-3 py-1 font-mono text-slate-300 flex items-center space-x-1 bg-slate-950/80 border border-slate-800/80 rounded">
              <span className="text-indigo-400 font-bold">{currentPage}</span>
              <span className="text-slate-500">/</span>
              <span>{totalPages}</span>
            </div>

            <button
              onClick={() => setCurrentPage(prev => Math.min(totalPages, prev + 1))}
              disabled={currentPage === totalPages}
              className="px-2.5 py-1 bg-slate-950 hover:bg-slate-800 border border-slate-800 disabled:opacity-30 disabled:hover:bg-slate-950 rounded text-slate-300 font-medium transition-colors"
            >
              下一页
            </button>
            <button
              onClick={() => setCurrentPage(totalPages)}
              disabled={currentPage === totalPages}
              className="px-2.5 py-1 bg-slate-950 hover:bg-slate-800 border border-slate-800 disabled:opacity-30 disabled:hover:bg-slate-950 rounded text-slate-300 font-medium transition-colors"
            >
              末页
            </button>
          </div>

          {totalPages > 1 && (
            <form onSubmit={handleJumpPage} className="flex items-center space-x-1 border-l border-slate-800 pl-2">
              <span className="text-[11px] text-slate-500">跳至</span>
              <input
                type="number"
                min={1}
                max={totalPages}
                value={jumpPageInput}
                onChange={(e) => setJumpPageInput(e.target.value)}
                placeholder={String(currentPage)}
                className="w-12 bg-slate-950 border border-slate-800 rounded px-1.5 py-1 text-xs text-center text-slate-100 font-mono focus:outline-none focus:border-indigo-500"
              />
              <span className="text-[11px] text-slate-500">页</span>
              <button
                type="submit"
                className="px-2 py-1 bg-slate-900 hover:bg-indigo-600 border border-slate-700 hover:border-indigo-500 text-slate-300 hover:text-white rounded text-xs transition-colors"
              >
                跳转
              </button>
            </form>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="space-y-6">
      {/* Account Fund Metrics Bar */}
      <AccountFundBar onRefreshParent={onRefresh} />

      {/* P2-2: Portfolio Correlation Matrix & Sector Exposure Risk Banner */}
      {activeTab === 'position' && riskReport && riskReport.holding_count > 0 && (
        <div className="surface-card rounded-2xl border border-slate-800/90 overflow-hidden shadow-lg">
          <div
            onClick={() => setIsRiskPanelOpen((prev) => !prev)}
            className="px-4 py-3 bg-slate-900/70 hover:bg-slate-900/95 cursor-pointer transition-colors flex flex-wrap items-center justify-between gap-3"
          >
            <div className="flex flex-wrap items-center gap-2.5">
              <div className={`p-1.5 rounded-lg border ${
                riskReport.risk_level === 'HIGH'
                  ? 'bg-rose-950/80 border-rose-700/60 text-rose-400'
                  : riskReport.risk_level === 'MEDIUM'
                  ? 'bg-amber-950/80 border-amber-700/60 text-amber-400'
                  : 'bg-emerald-950/80 border-emerald-700/60 text-emerald-400'
              }`}>
                <ShieldAlert className="w-4 h-4" />
              </div>
              <span className="font-bold text-xs sm:text-sm text-slate-100">
                组合相关性与行业暴露风控体检
              </span>
              <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                riskReport.risk_level === 'HIGH'
                  ? 'bg-rose-950/90 text-rose-300 border-rose-700/60'
                  : riskReport.risk_level === 'MEDIUM'
                  ? 'bg-amber-950/90 text-amber-300 border-amber-700/60'
                  : 'bg-emerald-950/90 text-emerald-300 border-emerald-700/60'
              }`}>
                {riskReport.risk_label}
              </span>
              {riskReport.warnings.length > 0 && (
                <span className="text-[11px] text-amber-300/90 hidden lg:inline truncate max-w-md">
                  ⚠️ {riskReport.warnings[0]}
                </span>
              )}
            </div>

            <div className="flex items-center gap-3 text-xs font-mono">
              <span className="text-slate-400">
                沪深300 Beta: <strong className="text-indigo-300">{riskReport.portfolio_beta.toFixed(2)}</strong>
              </span>
              <span className="text-slate-400 hidden sm:inline">
                95%单日VaR: <strong className="text-rose-300">¥{Math.round(riskReport.var_95_1d_amount).toLocaleString()} ({riskReport.var_95_1d_pct}%)</strong>
              </span>
              <span className="text-slate-400">
                止损覆盖: <strong className={riskReport.stop_loss_coverage.coverage_pct >= 80 ? 'text-emerald-400' : 'text-amber-400'}>
                  {riskReport.stop_loss_coverage.protected_count}/{riskReport.stop_loss_coverage.total_count}
                </strong>
              </span>
              <span className="text-[11px] text-indigo-400 font-sans font-semibold">
                {isRiskPanelOpen ? '收起 ▲' : '展开矩阵 ▼'}
              </span>
            </div>
          </div>

          {isRiskPanelOpen && (
            <div className="p-4 bg-slate-950/60 border-t border-slate-800/80 space-y-4 text-xs">
              {/* Warnings List */}
              {riskReport.warnings.length > 0 && (
                <div className="p-3 rounded-xl bg-amber-950/30 border border-amber-800/50 space-y-1.5">
                  {riskReport.warnings.map((w, idx) => (
                    <div key={idx} className="flex items-start gap-2 text-amber-200/95 text-[11px]">
                      <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {/* Left: Sector Exposure Bars + Unprotected Positions */}
                <div className="space-y-3 bg-slate-900/60 border border-slate-800 rounded-xl p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-slate-200">📊 行业/赛道持仓暴露分布 (占总资产%)</span>
                    <span className="text-[10px] text-slate-400 font-mono">
                      年化波动率 {riskReport.annual_volatility_pct}% | HHI {riskReport.hhi_index}
                    </span>
                  </div>
                  <div className="space-y-2">
                    {riskReport.sector_exposures.map((sec) => (
                      <div key={sec.sector} className="space-y-1">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-slate-200 font-medium truncate pr-2" title={sec.stocks.join('、')}>
                            {sec.sector} <span className="text-slate-500">({sec.count}只: {sec.stocks.slice(0, 2).join('、')})</span>
                          </span>
                          <span className={`font-mono font-bold ${sec.is_overweight ? 'text-rose-400' : 'text-indigo-300'}`}>
                            {sec.weight_in_assets_pct}% <span className="text-[10px] text-slate-500">(占持仓{sec.weight_in_holdings_pct}%)</span>
                          </span>
                        </div>
                        <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                          <div
                            className={`h-full rounded-full ${sec.is_overweight ? 'bg-rose-500' : 'bg-indigo-500'}`}
                            style={{ width: `${Math.min(100, sec.weight_in_assets_pct)}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>

                  {riskReport.stop_loss_coverage.unprotected_positions.length > 0 && (
                    <div className="pt-2 border-t border-slate-800/80 flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] text-slate-400">未设止损标的（点击即刻补齐）：</span>
                      {riskReport.stop_loss_coverage.unprotected_positions.map((u) => {
                        const targetPos = positions.find((p) => p.symbol === u.symbol);
                        return (
                          <button
                            key={u.symbol}
                            type="button"
                            onClick={() => targetPos && setSelectedStopLossPosition(targetPos)}
                            className="px-2 py-0.5 rounded bg-rose-950/70 hover:bg-rose-900 border border-rose-700/50 text-rose-300 text-[11px] transition-colors"
                          >
                            + {u.name}({u.weight_in_assets_pct}%)
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Right: 60-Day Return Pairwise Correlation Matrix */}
                <div className="space-y-2.5 bg-slate-900/60 border border-slate-800 rounded-xl p-3.5 overflow-x-auto">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-slate-200">🔗 近60交易日收益率相关性矩阵 (防假分散)</span>
                    <button
                      type="button"
                      onClick={(e) => { e.stopPropagation(); fetchPortfolioRisk(); }}
                      disabled={isLoadingRisk}
                      className="text-[11px] text-indigo-400 hover:text-indigo-300"
                    >
                      {isLoadingRisk ? '测算中...' : '刷新测算'}
                    </button>
                  </div>
                  {riskReport.correlation_matrix.symbols.length <= 1 ? (
                    <div className="py-6 text-center text-slate-500 text-[11px]">
                      当前仅持有 1 只标的，持有 ≥ 2 只标的时自动展示跨标的涨跌相关系数矩阵
                    </div>
                  ) : (
                    <table className="w-full text-[10px] font-mono border-collapse">
                      <thead>
                        <tr>
                          <th className="p-1 text-left text-slate-500 font-sans">标的</th>
                          {riskReport.correlation_matrix.names.slice(0, 8).map((nm, i) => (
                            <th key={i} className="p-1 text-center text-slate-400 font-sans truncate max-w-[56px]" title={nm}>
                              {nm.slice(0, 4)}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {riskReport.correlation_matrix.matrix.slice(0, 8).map((row, rIdx) => (
                          <tr key={rIdx} className="border-t border-slate-800/50">
                            <td className="p-1 text-slate-300 font-sans font-medium truncate max-w-[68px]" title={riskReport.correlation_matrix.names[rIdx]}>
                              {riskReport.correlation_matrix.names[rIdx]?.slice(0, 4)}
                            </td>
                            {row.slice(0, 8).map((val, cIdx) => {
                              const isDiag = rIdx === cIdx;
                              const cellCls = isDiag
                                ? 'text-slate-500 bg-slate-950/60'
                                : val >= 0.7
                                ? 'text-rose-200 bg-rose-900/60 font-bold'
                                : val >= 0.45
                                ? 'text-amber-200 bg-amber-950/50'
                                : val <= -0.15
                                ? 'text-emerald-300 bg-emerald-950/50'
                                : 'text-slate-300';
                              return (
                                <td key={cIdx} className={`p-1 text-center rounded ${cellCls}`}>
                                  {val.toFixed(2)}
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Primary Tab Switcher & Quick Import Banner */}
      <div className="surface-card rounded-2xl p-4 flex flex-col md:flex-row items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-1.5 bg-slate-950 p-1 rounded-xl border border-slate-800">
          <button
            onClick={() => { setActiveTab('position'); setSortField(null); setSelectedIds([]); }}
            className={`px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition-all ${
              activeTab === 'position' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            💼 当前持仓 ({positions.length})
          </button>
          <button
            onClick={() => { setActiveTab('cleared'); setSortField(null); setSelectedIds([]); fetchClearedPositions(); }}
            className={`px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition-all ${
              activeTab === 'cleared' ? 'bg-purple-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            📜 历史清仓归档 ({clearedPositions.length})
          </button>
          <button
            onClick={() => { setActiveTab('watchlist'); setSortField(null); setSelectedIds([]); }}
            className={`px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition-all ${
              activeTab === 'watchlist' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            🌐 板块自选池 ({watchlists.length})
          </button>

          {onOpenAlertCenter && (
            <button
              onClick={onOpenAlertCenter}
              className="px-3.5 py-2 rounded-lg text-xs sm:text-sm font-semibold transition-all text-slate-400 hover:text-amber-300 hover:bg-slate-900 flex items-center space-x-1.5"
              title="统一新增、修改、删除预警监控规则与查看预警通知历史"
            >
              <Bell className="w-3.5 h-3.5 text-amber-400" />
              <span>🔔 预警规则与通知中心</span>
            </button>
          )}
        </div>


        <div className="flex items-center space-x-2">
          <button
            onClick={handleSyncKlines}
            disabled={isSyncingKlines}
            className="flex items-center space-x-1.5 px-3.5 py-2.5 bg-slate-900 hover:bg-slate-800 text-cyan-300 border border-cyan-500/30 hover:border-cyan-400/60 font-semibold text-xs rounded-xl shadow transition-all disabled:opacity-50"
            title="将所有自选与持仓标的过去1年历史日K线及全维量化指标落库存储到本地SQLite"
          >
            <span className={isSyncingKlines ? "animate-spin" : ""}>⚡</span>
            <span>{isSyncingKlines ? '正在并发同步1年K线...' : '并发同步1年K线入库'}</span>
          </button>

          <button
            onClick={() => setIsImportModalOpen(true)}
            className="flex items-center space-x-2 px-4 py-2.5 bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-500 hover:to-indigo-500 text-white font-bold text-xs sm:text-sm rounded-xl shadow-lg shadow-indigo-600/30 transition-all border border-indigo-400/30"
          >
            <Upload className="w-4 h-4 text-white" />
            <span>📥 导入同花顺持仓表 / 板块 (.xls/.htm/.csv)</span>
          </button>
        </div>

      </div>

      {/* Zero Volume Purge Warning Banner */}
      {activeTab === 'position' && zeroVolumeCount > 0 && (
        <div className="bg-amber-950/40 border border-amber-800/60 rounded-2xl p-4 flex flex-col sm:flex-row items-center justify-between gap-3 text-xs text-amber-300 shadow-lg">
          <div className="flex items-center space-x-2.5">
            <AlertTriangle className="w-5 h-5 text-amber-400 flex-shrink-0" />
            <div>
              <span className="font-bold">持仓列表智能诊断：</span>
              <span>检测到当前持仓列表中包含 <strong className="text-amber-200 text-sm font-mono">{zeroVolumeCount}</strong> 只持仓股数为 <strong>0 股</strong> 的已清仓/自选股票。</span>
            </div>
          </div>

          <button
            onClick={handlePurgeZeroVolume}
            className="px-4 py-2 bg-gradient-to-r from-amber-600 to-orange-600 hover:from-amber-500 hover:to-orange-500 text-white font-bold text-xs rounded-xl shadow-md transition-all flex items-center space-x-1.5 flex-shrink-0"
          >
            <Trash2 className="w-3.5 h-3.5" />
            <span>一键清理这 {zeroVolumeCount} 只 0 股空仓股票</span>
          </button>
        </div>
      )}


      {/* Flush-Style Sector/Category Tab Bar (Visible when Watchlist active) */}
      {activeTab === 'watchlist' && (
        <div className="surface-card rounded-2xl p-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => { setSelectedCategory('ALL'); setSelectedIds([]); }}
              className={`px-3.5 py-1.5 rounded-xl text-xs font-semibold transition-all flex items-center space-x-1.5 ${
                selectedCategory === 'ALL'
                  ? 'bg-indigo-600 text-white shadow-md'
                  : 'bg-slate-950 text-slate-400 hover:text-slate-200 border border-slate-800'
              }`}
            >
              <Layers className="w-3.5 h-3.5" />
              <span>全部自选</span>
              <span className="ml-1 px-1.5 py-0.5 text-[10px] bg-slate-800 rounded-full text-slate-300">
                {watchlists.length}
              </span>
            </button>

            {categoryStats.map((cat) => (
              <div key={cat.name} className="relative group flex items-center">
                <button
                  onClick={() => { setSelectedCategory(cat.name); setSelectedIds([]); }}
                  className={`px-3.5 py-1.5 rounded-xl text-xs font-semibold transition-all flex items-center space-x-1.5 ${
                    selectedCategory === cat.name
                      ? 'bg-indigo-600 text-white shadow-md'
                      : 'bg-slate-950 text-slate-400 hover:text-slate-200 border border-slate-800'
                  }`}
                >
                  <span>{cat.name}</span>
                  <span className="px-1.5 py-0.5 text-[10px] bg-slate-800 rounded-full text-slate-300">
                    {cat.count}
                  </span>
                </button>

                {/* Sector Edit/Delete/Purge Action Buttons */}
                {selectedCategory === cat.name && cat.name !== '默认自选' && (
                  <div className="ml-1.5 flex items-center space-x-1">
                    <button
                      onClick={() => handleRenameSector(cat.name)}
                      title="重命名板块"
                      className="p-1 text-slate-400 hover:text-indigo-300 hover:bg-slate-800 rounded-lg"
                    >
                      <Edit3 className="w-3 h-3" />
                    </button>
                    <button
                      onClick={() => handleDeleteSectorOnly(cat.name)}
                      title="解散板块 (留存股票到默认自选)"
                      className="p-1 text-slate-400 hover:text-amber-300 hover:bg-slate-800 rounded-lg"
                    >
                      <FolderPlus className="w-3 h-3" />
                    </button>
                    <button
                      onClick={() => handlePurgeEntireSector(cat.name, cat.count)}
                      title="彻底删除整个板块及其包含的所有股票"
                      className="p-1 text-slate-400 hover:text-red-400 hover:bg-slate-800 rounded-lg"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>

          <button
            onClick={handleAddSectorTab}
            className="px-3 py-1.5 bg-indigo-950/80 hover:bg-indigo-900 border border-indigo-700/50 text-indigo-300 text-xs font-semibold rounded-xl flex items-center space-x-1 transition-all"
          >
            <FolderPlus className="w-3.5 h-3.5 text-indigo-400" />
            <span>+ 新增自定义板块</span>
          </button>
        </div>
      )}

      {/* Batch Action Toolbar (Visible when 1 or more checkboxes are checked) */}
      {selectedIds.length > 0 && (
        <div className="bg-gradient-to-r from-indigo-950 via-slate-900 to-indigo-950 border border-indigo-700/50 rounded-2xl p-3 px-5 flex flex-wrap items-center justify-between gap-4 shadow-xl">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold text-indigo-300 flex items-center gap-1.5">
              <Check className="w-4 h-4 text-indigo-400" />
              已选中 <strong className="text-white text-sm font-mono">{selectedIds.length}</strong> 项股票/基金
            </span>
            {selectedIds.length < totalItems && (
              <button
                type="button"
                onClick={selectAllMatchingItems}
                className="text-xs text-indigo-400 hover:text-indigo-200 underline underline-offset-2 ml-1 cursor-pointer transition-colors"
              >
                选择全部 {totalItems} 只标的
              </button>
            )}
          </div>

          <div className="flex items-center space-x-2.5">
            {activeTab === 'watchlist' && (
              <>
                <select
                  defaultValue=""
                  onChange={(e) => {
                    if (e.target.value) {
                      handleBatchRelocate(e.target.value, 'append');
                      e.target.value = "";
                    }
                  }}
                  className="bg-slate-950 border border-indigo-700/80 text-indigo-200 text-xs rounded-xl px-3 py-1.5 focus:outline-none cursor-pointer"
                  title="为选中的股票追加板块标签（保留该股票原有的其他板块）"
                >
                  <option value="" disabled>➕ 批量加入板块 (保留原有)...</option>
                  {allAvailableCategories.map(cat => (
                    <option key={cat} value={cat}>加入【{cat}】</option>
                  ))}
                </select>

                <select
                  defaultValue=""
                  onChange={(e) => {
                    if (e.target.value) {
                      handleBatchRelocate(e.target.value, 'replace');
                      e.target.value = "";
                    }
                  }}
                  className="bg-slate-950 border border-slate-700 text-slate-300 text-xs rounded-xl px-3 py-1.5 focus:outline-none cursor-pointer"
                  title="将选中的股票唯一划转至此板块（覆盖原有板块）"
                >
                  <option value="" disabled>🔄 批量替换归属板块...</option>
                  {allAvailableCategories.map(cat => (
                    <option key={cat} value={cat}>替换为【{cat}】</option>
                  ))}
                </select>
              </>
            )}

            <button
              onClick={handleBatchDelete}
              className="px-4 py-1.5 bg-red-600/90 hover:bg-red-500 text-white font-semibold text-xs rounded-xl shadow-md transition-all flex items-center space-x-1 cursor-pointer"
            >
              <Trash2 className="w-3.5 h-3.5" />
              <span>批量删除选中项 ({selectedIds.length})</span>
            </button>

            <button
              onClick={() => setSelectedIds([])}
              className="px-3 py-1.5 bg-slate-800 text-slate-300 hover:text-white text-xs font-medium rounded-xl border border-slate-700 cursor-pointer"
            >
              取消全选
            </button>
          </div>
        </div>
      )}

      {/* Main Table & Add Form Area */}
      <div className="grid grid-cols-1 lg:grid-cols-4 gap-6">
        {/* Table View (3 cols) */}
        <div className="surface-card lg:col-span-3 rounded-2xl p-4 sm:p-6 space-y-4">
          {/* Table Header Filter Toolbar */}
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 pb-3 border-b border-slate-800/80">
            <div className="flex items-center space-x-2 text-xs font-semibold text-slate-300">
              {activeTab === 'position' && (
                <span>💼 当前持仓列表 (共 <strong className="text-indigo-400 font-mono">{positions.length}</strong> 只)</span>
              )}
              {activeTab === 'cleared' && (
                <span>📜 历史清仓归档 (共 <strong className="text-purple-400 font-mono">{clearedPositions.length}</strong> 只)</span>
              )}
              {activeTab === 'watchlist' && (
                <span>
                  🌐 自选标的列表 · <strong className="text-indigo-400">{selectedCategory === 'ALL' ? '全部板块' : selectedCategory}</strong> (共 <strong className="text-indigo-400 font-mono">{filteredWatchlists.length}</strong> 只)
                </span>
              )}
            </div>

            {/* Quick Search Box */}
            <div className="relative flex items-center min-w-[220px] sm:w-64">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 pointer-events-none" />
              <input
                type="text"
                value={searchKeyword}
                onChange={(e) => setSearchKeyword(e.target.value)}
                placeholder="搜索代码或名称 (如 600519)..."
                className="w-full bg-slate-950 border border-slate-800 hover:border-slate-700 focus:border-indigo-500 rounded-xl pl-8 pr-7 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none transition-all"
              />
              {searchKeyword && (
                <button
                  type="button"
                  onClick={() => setSearchKeyword('')}
                  className="absolute right-2 text-slate-500 hover:text-slate-300 p-0.5"
                  title="清空搜索"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          </div>

          {activeTab === 'position' ? (
            <div className="overflow-x-auto rounded-xl border border-slate-800 shadow-inner">
              <table className="w-full text-left text-xs whitespace-nowrap">
                <thead className="bg-slate-950 text-[11px] font-semibold text-slate-400 border-b border-slate-800 select-none sticky top-0 z-10">
                  <tr>
                    <th className="py-3 px-2 text-center w-8">
                      <input
                        type="checkbox"
                        checked={isAllSelected}
                        onChange={toggleSelectAll}
                        className="rounded border-slate-700 bg-slate-900 text-indigo-600 focus:ring-0 cursor-pointer"
                      />
                    </th>
                    <th onClick={() => handleSort('symbol')} className="py-3 px-3 cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center space-x-1">
                        <span>证券代码</span>
                        {renderSortIcon('symbol')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('name')} className="py-3 px-3 cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center space-x-1">
                        <span>证券名称</span>
                        {renderSortIcon('name')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('current_volume')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>股票余额</span>
                        {renderSortIcon('current_volume')}
                      </div>
                    </th>
                    <th className="py-3 px-3 text-right">可用余额</th>
                    <th onClick={() => handleSort('cost_price')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>成本价</span>
                        {renderSortIcon('cost_price')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('current_price')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>市价</span>
                        {renderSortIcon('current_price')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('profit_loss')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>盈亏</span>
                        {renderSortIcon('profit_loss')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('profit_ratio')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>盈亏比例(%)</span>
                        {renderSortIcon('profit_ratio')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('today_profit_loss')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>当日盈亏</span>
                        {renderSortIcon('today_profit_loss')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('today_profit_loss_ratio')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>当日盈亏比(%)</span>
                        {renderSortIcon('today_profit_loss_ratio')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('market_value')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>市值</span>
                        {renderSortIcon('market_value')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('position_weight')} className="py-3 px-3 text-right cursor-pointer hover:text-indigo-300">
                      <div className="flex items-center justify-end space-x-1">
                        <span>仓位占比(%)</span>
                        {renderSortIcon('position_weight')}
                      </div>
                    </th>
                    <th className="py-3 px-3 text-center">交易市场</th>
                    <th className="py-3 px-3 text-center min-w-[125px]">
                      <div className="flex items-center justify-center space-x-1" title="短线快进快出 vs 中长线定投波段">
                        <span>投资周期</span>
                      </div>
                    </th>
                    <th className="py-3 px-3 text-center">止损止盈预警</th>
                    <th className="py-3 px-3 text-center">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80 bg-slate-900/60 font-mono text-[12px]">
                  {paginatedPositions.length === 0 ? (
                    <tr>
                      <td colSpan={17} className="py-12 text-center text-xs text-slate-500 font-sans">
                        {searchKeyword.trim() ? (
                          <div className="flex flex-col items-center justify-center space-y-2">
                            <span>未找到包含 “<strong className="text-indigo-300">{searchKeyword}</strong>” 的持仓股票</span>
                            <button
                              type="button"
                              onClick={() => setSearchKeyword('')}
                              className="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs"
                            >
                              清空搜索条件
                            </button>
                          </div>
                        ) : (
                          <span>暂无持仓股票，请前往导入或手动新增</span>
                        )}
                      </td>
                    </tr>
                  ) : (
                    paginatedPositions.map((pos) => {
                      const isProfit = pos.profit_loss >= 0;
                      const isTodayProfit = (pos.today_profit_loss || 0) >= 0;
                      return (
                        <tr key={pos.id} className={`hover:bg-slate-800/60 transition-colors ${selectedIdsSet.has(pos.id) ? 'bg-indigo-950/40' : ''}`}>
                          <td className="py-3 px-2 text-center">
                            <input
                              type="checkbox"
                              checked={selectedIdsSet.has(pos.id)}
                              onChange={() => toggleSelectId(pos.id)}
                              className="rounded border-slate-700 bg-slate-900 text-indigo-600 focus:ring-0 cursor-pointer"
                            />
                          </td>
                          <td className="py-3 px-3 text-slate-300 font-semibold">{pos.symbol}</td>
                          <td
                            onClick={() => onSelectStock(pos.symbol)}
                            className="py-3 px-3 font-sans font-bold text-slate-100 hover:text-indigo-400 cursor-pointer flex items-center space-x-1.5"
                          >
                            <span>{pos.name}</span>
                            {(pos.symbol.startsWith('5') || pos.symbol.startsWith('1') || pos.name.includes('ETF') || pos.name.includes('基金')) && (
                              <span className="px-1.5 py-0.5 text-[9px] font-semibold bg-amber-950/80 text-amber-300 border border-amber-800/50 rounded">
                                ETF
                              </span>
                            )}
                          </td>
                          <td className="py-3 px-3 text-right text-slate-200">{pos.current_volume}</td>
                          <td className="py-3 px-3 text-right text-slate-300">{pos.available_volume ?? pos.current_volume}</td>
                          <td className="py-3 px-3 text-right text-slate-300">{pos.cost_price?.toFixed(3)}</td>
                          <td className="py-3 px-3 text-right font-bold text-slate-100">{pos.current_price?.toFixed(3)}</td>
                          <td className={`py-3 px-3 text-right font-bold ${isProfit ? 'text-red-400' : 'text-emerald-400'}`}>
                            {isProfit ? '+' : ''}{pos.profit_loss?.toFixed(2)}
                          </td>
                          <td className={`py-3 px-3 text-right font-bold ${isProfit ? 'text-red-400' : 'text-emerald-400'}`}>
                            {isProfit ? '+' : ''}{pos.profit_ratio?.toFixed(2)}%
                          </td>
                          <td className={`py-3 px-3 text-right font-bold ${isTodayProfit ? 'text-red-400' : 'text-emerald-400'}`}>
                            {isTodayProfit ? '+' : ''}{pos.today_profit_loss?.toFixed(2)}
                          </td>
                          <td className={`py-3 px-3 text-right font-bold ${isTodayProfit ? 'text-red-400' : 'text-emerald-400'}`}>
                            {isTodayProfit ? '+' : ''}{pos.today_profit_loss_ratio?.toFixed(2)}%
                          </td>
                          <td className="py-3 px-3 text-right font-bold text-slate-100">{pos.market_value?.toFixed(2)}</td>
                          <td className="py-3 px-3 text-right font-semibold text-indigo-300">{pos.position_weight?.toFixed(2)}%</td>
                          <td className="py-3 px-3 text-center font-sans text-xs text-slate-400">{pos.market_name || (pos.symbol.startsWith('6') ? '上海A股' : '深圳A股')}</td>
                          <td className="py-3 px-2 text-center font-sans">
                            <div className="inline-flex flex-col items-center">
                              <select
                                value={getHorizonBadge(pos.strategy_tag).key}
                                onChange={(e) => handleUpdateStrategyTag(pos.id, e.target.value)}
                                className={`text-[11px] font-semibold rounded-lg px-2 py-0.5 border cursor-pointer focus:outline-none transition-all ${getHorizonBadge(pos.strategy_tag).colorClass}`}
                                title="点击快速调整该股票的投资周期定位"
                              >
                                {INVESTMENT_HORIZONS.map((h) => (
                                  <option key={h.key} value={h.key} className="bg-slate-900 text-slate-100 font-sans">
                                    {h.label}
                                  </option>
                                ))}
                              </select>
                              {pos.strategy_tag?.includes('短') && (pos.profit_ratio <= -4 || (pos.pct_chg && parseFloat(pos.pct_chg) <= -3)) && (
                                <span className="text-[10px] text-amber-400 font-bold mt-0.5 animate-pulse" title="短线标的已达破位警戒线，请严格防守或止损">
                                  ⚠️短线防破位
                                </span>
                              )}
                              {(pos.strategy_tag?.includes('长') || pos.strategy_tag?.includes('定投')) && pos.profit_ratio < 0 && (
                                <span className="text-[10px] text-emerald-400 font-medium mt-0.5" title="长线定投标的处于成本线下方，进入估值吸筹区间">
                                  🌱定投加仓位
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="py-3 px-3 text-center font-sans">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedStopLossPosition(pos);
                              }}
                              className={`px-2.5 py-1 rounded-xl text-xs font-semibold flex items-center justify-center space-x-1 mx-auto transition-all shadow-sm ${
                                pos.condition_count && pos.condition_count > 0
                                  ? 'bg-gradient-to-r from-indigo-950 via-purple-950 to-indigo-950 text-indigo-200 border border-indigo-500/60 hover:border-indigo-400 hover:shadow-indigo-500/20'
                                  : 'bg-slate-950 text-slate-400 border border-slate-800 hover:border-slate-700 hover:text-slate-200'
                              }`}
                              title="设置或查看该股票的止损止盈、均线与MACD监控条件"
                            >
                              {pos.condition_count && pos.condition_count > 0 ? (
                                <>
                                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                  <span className="font-mono text-emerald-300 font-bold">{pos.condition_count}</span>
                                  <span>条监控</span>
                                </>
                              ) : (
                                <>
                                  <Target className="w-3 h-3 text-slate-500" />
                                  <span>设条件</span>
                                </>
                              )}
                            </button>
                          </td>
                          <td className="py-3 px-3 text-center">
                            <button
                              onClick={() => handleDeletePosition(pos.id)}
                              className="p-1 text-slate-400 hover:text-red-400 hover:bg-slate-800 rounded transition-colors"
                              title="删除持仓"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>

              {/* Physical Pagination Bar */}
              {renderPaginationBar()}
            </div>


          ) : activeTab === 'cleared' ? (
            <div className="overflow-x-auto space-y-4">
              {/* Top Performance Summary Banner for Cleared Stocks */}
              <div className="bg-gradient-to-r from-purple-950/60 via-slate-900 to-indigo-950/60 border border-purple-800/40 rounded-2xl p-4 grid grid-cols-2 md:grid-cols-4 gap-4 shadow-lg">
                <div className="bg-slate-950/60 rounded-xl p-3 border border-slate-800/60">
                  <div className="text-[11px] text-slate-400">已清仓标的总数</div>
                  <div className="text-lg font-bold font-mono text-purple-300 mt-1">{clearedPositions.length} 只</div>
                </div>
                <div className="bg-slate-950/60 rounded-xl p-3 border border-slate-800/60">
                  <div className="text-[11px] text-slate-400">盈利 / 亏损 标的数</div>
                  <div className="text-sm font-semibold font-mono text-slate-200 mt-1 flex items-center space-x-2">
                    <span className="text-red-400">盈利 {clearedPositions.filter(p => (p.profit_loss || 0) >= 0).length}</span>
                    <span className="text-slate-600">|</span>
                    <span className="text-emerald-400">亏损 {clearedPositions.filter(p => (p.profit_loss || 0) < 0).length}</span>
                  </div>
                </div>
                <div className="bg-slate-950/60 rounded-xl p-3 border border-slate-800/60">
                  <div className="text-[11px] text-slate-400">清仓胜率</div>
                  <div className="text-lg font-bold font-mono text-amber-300 mt-1">
                    {clearedPositions.length > 0
                      ? `${((clearedPositions.filter(p => (p.profit_loss || 0) >= 0).length / clearedPositions.length) * 100).toFixed(1)}%`
                      : '0.0%'}
                  </div>
                </div>
                <div className="bg-slate-950/60 rounded-xl p-3 border border-slate-800/60">
                  <div className="text-[11px] text-slate-400">清仓累计实现盈亏</div>
                  <div className={`text-lg font-bold font-mono mt-1 ${
                    clearedPositions.reduce((acc, p) => acc + (p.profit_loss || 0), 0) >= 0 ? 'text-red-400' : 'text-emerald-400'
                  }`}>
                    {clearedPositions.reduce((acc, p) => acc + (p.profit_loss || 0), 0) >= 0 ? '+' : ''}
                    ¥{clearedPositions.reduce((acc, p) => acc + (p.profit_loss || 0), 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between">
                <div className="text-xs text-purple-300 font-medium flex items-center space-x-1.5">
                  <Archive className="w-4 h-4 text-purple-400" />
                  <span>历史清仓战绩归档明细（共 {clearedPositions.length} 只已清仓股票）</span>
                </div>
                {clearedPositions.length > 0 && (
                  <button
                    onClick={handlePurgeZeroVolume}
                    className="px-3 py-1 bg-red-950/80 hover:bg-red-900 border border-red-800/60 text-red-300 text-xs font-semibold rounded-xl flex items-center space-x-1"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>清空全部 {clearedPositions.length} 条清仓归档</span>
                  </button>
                )}
              </div>
              <table className="w-full text-left text-sm text-slate-300">
                <thead className="bg-slate-950 text-xs font-semibold uppercase text-slate-400 border-b border-slate-800 select-none">
                  <tr>
                    <th className="py-3 px-4">股票/基金名称与代码</th>
                    <th className="py-3 px-4 text-right">买入成本</th>
                    <th className="py-3 px-4 text-right">卖出/市价</th>
                    <th className="py-3 px-4 text-right">最终盈亏</th>
                    <th className="py-3 px-4 text-center">状态</th>
                    <th className="py-3 px-4 text-center">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono text-xs">
                  {paginatedClearedPositions.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-8 text-center text-xs text-slate-500 font-sans">
                        {searchKeyword.trim() ? `未找到匹配 “${searchKeyword}” 的清仓记录` : '暂无历史清仓归档记录'}
                      </td>
                    </tr>
                  ) : (
                    paginatedClearedPositions.map((pos) => {
                      const pnl = pos.profit_loss || 0;
                      const isWin = pnl >= 0;
                      return (
                        <tr key={pos.id} className="hover:bg-slate-800/40 transition-colors">
                          <td className="py-3.5 px-4 font-sans">
                            <div
                              onClick={() => onSelectStock(pos.symbol)}
                              className="font-bold text-slate-100 hover:text-indigo-400 cursor-pointer flex items-center space-x-2"
                            >
                              <span>{pos.name}</span>
                              {pos.symbol.startsWith('15') || pos.symbol.startsWith('51') ? (
                                <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-amber-950/80 text-amber-300 border border-amber-800/50 rounded-md">
                                  ETF基金
                                </span>
                              ) : (
                                <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-slate-800 text-slate-400 rounded-md">
                                  A股股票
                                </span>
                              )}
                            </div>
                            <div className="text-xs font-mono text-slate-400">{pos.symbol}</div>
                          </td>
                          <td className="py-3.5 px-4 text-right text-slate-300">
                            ¥{pos.cost_price?.toFixed(3)}
                          </td>
                          <td className="py-3.5 px-4 text-right font-semibold text-slate-100">
                            ¥{pos.current_price?.toFixed(3)}
                          </td>
                          <td className={`py-3.5 px-4 text-right font-bold ${isWin ? 'text-red-400' : 'text-emerald-400'}`}>
                            {isWin ? '+' : ''}¥{pnl.toFixed(2)}
                          </td>
                          <td className="py-3.5 px-4 text-center font-sans">
                            <span className="px-2.5 py-1 text-[11px] rounded-full bg-purple-950/80 text-purple-300 border border-purple-800/50 font-medium">
                              已清仓 (0 股)
                            </span>
                          </td>
                          <td className="py-3.5 px-4 text-center">
                            <button
                              onClick={() => handleDeletePosition(pos.id)}
                              className="p-1.5 text-slate-400 hover:text-red-400 hover:bg-slate-800 rounded-lg transition-colors"
                              title="删除清仓归档"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
              {renderPaginationBar()}
            </div>
          ) : (

            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm text-slate-300">
                <thead className="bg-slate-950 text-xs font-semibold uppercase text-slate-400 border-b border-slate-800 select-none">
                  <tr>
                    <th className="py-3 px-3 w-10 text-center">
                      <input
                        type="checkbox"
                        checked={isAllSelected}
                        onChange={toggleSelectAll}
                        className="rounded border-slate-700 bg-slate-900 text-indigo-600 focus:ring-0 cursor-pointer"
                      />
                    </th>
                    <th onClick={() => handleSort('name')} className="py-3 px-4 cursor-pointer hover:text-indigo-400 transition-colors">
                      <div className="flex items-center space-x-1">
                        <span>股票/基金名称与代码</span>
                        {renderSortIcon('name')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('category')} className="py-3 px-4 text-center cursor-pointer hover:text-indigo-400 transition-colors">
                      <div className="flex items-center justify-center space-x-1">
                        <span>所属同花顺板块</span>
                        {renderSortIcon('category')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('current_price')} className="py-3 px-4 text-right cursor-pointer hover:text-indigo-400 transition-colors">
                      <div className="flex items-center justify-end space-x-1">
                        <span>最新股价/净值</span>
                        {renderSortIcon('current_price')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('pct_chg')} className="py-3 px-4 text-right cursor-pointer hover:text-indigo-400 transition-colors">
                      <div className="flex items-center justify-end space-x-1">
                        <span>今日涨跌幅</span>
                        {renderSortIcon('pct_chg')}
                      </div>
                    </th>
                    <th onClick={() => handleSort('ma_trend')} className="py-3 px-4 text-center cursor-pointer hover:text-indigo-400 transition-colors">
                      <div className="flex items-center justify-center space-x-1">
                        <span>均线形态</span>
                        {renderSortIcon('ma_trend')}
                      </div>
                    </th>
                    <th className="py-3 px-4 text-center">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {paginatedWatchlists.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="py-12 text-center text-xs text-slate-500 font-sans">
                        {searchKeyword.trim() ? (
                          <div className="flex flex-col items-center justify-center space-y-2">
                            <span>未找到包含 “<strong className="text-indigo-300">{searchKeyword}</strong>” 的自选股票</span>
                            <button
                              type="button"
                              onClick={() => setSearchKeyword('')}
                              className="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs"
                            >
                              清空搜索条件
                            </button>
                          </div>
                        ) : selectedCategory !== 'ALL' ? (
                          <span>板块【<strong className="text-indigo-300">{selectedCategory}</strong>】暂无自选股</span>
                        ) : (
                          <span>暂无自选股票记录，请点击上方导入或手动新增</span>
                        )}
                      </td>
                    </tr>
                  ) : (
                    paginatedWatchlists.map((w) => (
                      <tr key={w.id} className={`hover:bg-slate-800/50 transition-colors ${selectedIdsSet.has(w.id) ? 'bg-indigo-950/30' : ''}`}>
                        <td className="py-3.5 px-3 text-center">
                          <input
                            type="checkbox"
                            checked={selectedIdsSet.has(w.id)}
                            onChange={() => toggleSelectId(w.id)}
                            className="rounded border-slate-700 bg-slate-900 text-indigo-600 focus:ring-0 cursor-pointer"
                          />
                        </td>
                        <td
                          onClick={() => onSelectStock(w.symbol)}
                          className="py-3.5 px-4 font-medium text-slate-100 cursor-pointer"
                        >
                          <div className="flex items-center space-x-2">
                            <span className="font-bold text-slate-100">{w.name}</span>
                            {(w.symbol.startsWith('5') || w.symbol.startsWith('1') || w.name.includes('ETF') || w.name.includes('基金')) ? (
                              <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-amber-950/80 text-amber-300 border border-amber-800/50 rounded-md">
                                ETF基金
                              </span>
                            ) : (
                              <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-slate-800 text-slate-400 rounded-md">
                                A股股票
                              </span>
                            )}
                          </div>
                          <div className="text-xs font-mono text-slate-400">{w.symbol}</div>
                        </td>
                        <td className="py-3.5 px-4 text-center">
                          {/* Multi-Sector Badges with Quick Remove and Manage Button */}
                          <div className="flex flex-wrap items-center justify-center gap-1.5 max-w-[260px] mx-auto">
                            {getWatchlistCategories(w.category).map((cat) => (
                              <span
                                key={cat}
                                className="group inline-flex items-center space-x-1 px-2 py-0.5 rounded-lg text-[11px] font-medium bg-indigo-950/90 text-indigo-200 border border-indigo-800/60 shadow-sm"
                              >
                                <span>{cat}</span>
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleRemoveSingleCategory(w.id, cat, w.category);
                                  }}
                                  title={`从【${cat}】板块中移出`}
                                  className="opacity-60 hover:opacity-100 hover:text-red-400 transition-opacity ml-0.5"
                                >
                                  <X className="w-3 h-3" />
                                </button>
                              </span>
                            ))}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOpenCategoryModal(w);
                              }}
                              title="管理该股票归属的所有板块"
                              className="inline-flex items-center space-x-0.5 px-1.5 py-0.5 rounded-lg text-[10px] text-slate-400 hover:text-indigo-300 hover:bg-slate-800/80 border border-dashed border-slate-700 hover:border-indigo-500/60 transition-all"
                            >
                              <Plus className="w-2.5 h-2.5" />
                              <span>板块</span>
                            </button>
                          </div>
                        </td>
                        <td className="py-3.5 px-4 text-right font-mono font-semibold text-slate-100">
                          ¥{w.current_price?.toFixed(w.current_price && w.current_price < 10 ? 3 : 2)}
                        </td>
                        <td className={`py-3.5 px-4 text-right font-mono font-semibold ${w.pct_chg.startsWith('+') ? 'text-red-400' : (w.pct_chg.startsWith('-') ? 'text-emerald-400' : 'text-slate-300')}`}>
                          {w.pct_chg}
                        </td>
                        <td className="py-3.5 px-4 text-center text-xs text-slate-300">
                          {w.ma_trend}
                        </td>
                        <td className="py-3.5 px-4 text-center">
                          <button
                            onClick={() => handleDeleteWatchlist(w.id)}
                            className="p-1.5 text-slate-400 hover:text-red-400 hover:bg-slate-800 rounded-lg transition-colors"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>

              {/* Physical Pagination Bar for Watchlist */}
              {renderPaginationBar()}
            </div>
          )}
        </div>

        {/* Manual Add Card (1 col) */}
        <div className="surface-card rounded-2xl p-5 space-y-4">
          <h3 className="font-bold text-sm text-slate-200 flex items-center gap-2">
            <Plus className="w-4 h-4 text-indigo-400" />
            {activeTab === 'position' ? '手动新增持仓股' : '手动新增自选股'}
          </h3>

          <form onSubmit={handleManualAddPosition} className="space-y-3.5">
            <div>
              <label className="block text-xs text-slate-400 mb-1">股票/ETF代码 (6位代码)</label>
              <input
                type="text"
                placeholder="如: 600519 或 510300"
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500"
                required
              />
            </div>

            <div>
              <label className="block text-xs text-slate-400 mb-1">名称 (可选)</label>
              <input
                type="text"
                placeholder="如: 贵州茅台 或 沪深300ETF"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500"
              />
            </div>

            {activeTab === 'position' ? (
              <>
                <div>
                  <label className="block text-xs text-slate-400 mb-1">买入成本均价 (元)</label>
                  <input
                    type="number"
                    step="0.001"
                    placeholder="1650.0 或 4.68"
                    value={costPrice}
                    onChange={(e) => setCostPrice(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500"
                    required
                  />
                </div>

                <div>
                  <label className="block text-xs text-slate-400 mb-1">持仓数量 (股/份)</label>
                  <input
                    type="number"
                    placeholder="100 或 1000"
                    value={volume}
                    onChange={(e) => setVolume(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500"
                    required
                  />
                </div>

                <div>
                  <label className="block text-xs text-slate-400 mb-1 flex items-center justify-between">
                    <span>投资周期定位</span>
                    <span className="text-[10px] text-indigo-400">短线快进 vs 中长定投</span>
                  </label>
                  <select
                    value={strategyTag}
                    onChange={(e) => setStrategyTag(e.target.value)}
                    className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500 cursor-pointer"
                  >
                    <option value="短线博弈">⚡ 短线博弈 (1~5日快进快出 / 严格破位止损)</option>
                    <option value="中线波段">📈 中线波段 (1~6个月波段 / 依托周线MA20)</option>
                    <option value="长线定投">🌱 长线定投 (价值低估 / 指数ETF分批吸筹)</option>
                    <option value="网格底仓">🛡️ 网格底仓 (底仓持有 + 高抛低吸做T)</option>
                  </select>
                </div>
              </>
            ) : (
              <div>
                <label className="block text-xs text-slate-400 mb-1 flex items-center justify-between">
                  <span>归属板块分类</span>
                  <span className="text-[10px] text-indigo-400">支持多板块，逗号隔开</span>
                </label>
                <input
                  type="text"
                  placeholder="如: 半导体, 科创50, 核心监控"
                  value={categoryTag}
                  onChange={(e) => setCategoryTag(e.target.value)}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-sm text-slate-100 focus:outline-none focus:border-indigo-500"
                />
              </div>
            )}

            <button
              type="submit"
              className="w-full py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white font-medium text-xs rounded-xl shadow-md transition-all flex items-center justify-center space-x-1"
            >
              <Plus className="w-4 h-4" />
              <span>保存项</span>
            </button>
          </form>
        </div>
      </div>

      {/* Flush Import Modal */}
      {isImportModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6 overflow-y-auto"
          onClick={(e) => {
            if (e.target === e.currentTarget) setIsImportModalOpen(false);
          }}
        >
          <div
            className="modal-animate-in surface-card rounded-2xl max-w-xl w-full p-5 sm:p-6 space-y-4 shadow-2xl border border-slate-700/60 my-auto max-h-[88vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <h3 className="font-bold text-base text-slate-100 flex items-center gap-2">
                <Clipboard className="w-5 h-5 text-indigo-400" />
                <span>同花顺板块 / 历史持仓表快速导入</span>
              </h3>
              <button
                onClick={() => setIsImportModalOpen(false)}
                className="text-slate-400 hover:text-slate-200 p-1 rounded-lg hover:bg-slate-800/50 transition-colors"
                title="按 Esc 或点击空白处退出"
              >
                ✕
              </button>
            </div>

            <div className="space-y-3">
              <p className="text-xs text-slate-400">
                请选择上传同花顺导出的<strong>历史/当前持仓表</strong>或自选股文件 (支持 <strong>.xls / .xlsx / .htm / .csv / .sel / .txt</strong>)：
              </p>

              <textarea
                rows={4}
                placeholder="或直接粘贴同花顺持仓/自选数据，格式如：&#10;600519 贵州茅台 100 1650.50&#10;510300 沪深300ETF 1000 4.68"
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs font-mono text-slate-200 focus:outline-none focus:border-indigo-500"
              />

              <div className="flex flex-col sm:flex-row items-center justify-between gap-3">
                <label className="w-full sm:w-auto cursor-pointer px-4 py-2.5 bg-indigo-950/90 hover:bg-indigo-900 border border-indigo-700/60 text-indigo-300 text-xs font-semibold rounded-xl flex items-center justify-center space-x-1.5 transition-all shadow-md">
                  <Upload className="w-4 h-4 text-indigo-400" />
                  <span>
                    {isParsing
                      ? `🔄 正在解析 ${selectedFileName}...`
                      : selectedFileName
                      ? `📄 已选择: ${selectedFileName} (点击重新选择)`
                      : '选择同花顺持仓/板块文件 (.xls/.xlsx/.htm/.csv)'}
                  </span>
                  <input
                    type="file"
                    accept=".xls,.xlsx,.htm,.html,.csv,.txt,.sel"
                    onChange={handleFileUpload}
                    className="hidden"
                  />
                </label>

                <button
                  onClick={handleParseText}
                  disabled={isParsing || !importText.trim()}
                  className="w-full sm:w-auto px-4 py-2.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-xl border border-slate-700 flex items-center justify-center space-x-1.5"
                >
                  <FileText className="w-4 h-4 text-indigo-400" />
                  <span>{isParsing ? '解析中...' : '解析文本预览'}</span>
                </button>
              </div>

              {parseAttempted && !isParsing && parsedPreview.length === 0 && (
                <div className="bg-amber-950/40 border border-amber-800/60 rounded-xl p-3 text-xs text-amber-300 flex items-start space-x-2">
                  <AlertTriangle className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
                  <div>
                    <div className="font-bold mb-0.5">文件 [{selectedFileName}] 未能直接识别出有效持仓股票</div>
                    <div className="text-[11px] text-amber-400/90 leading-relaxed">
                      💡 极速解决方案：您可以直接用 Excel/记事本打开该文件全选内容复制（Ctrl+A / Ctrl+C），粘贴至上方框中，点击【解析文本预览】即可 100% 提取！
                    </div>
                  </div>
                </div>
              )}

            </div>

            {/* Target Category & Type Selector */}
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5 space-y-3">
              <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 border-b border-slate-900 pb-2">
                <label className="text-xs font-bold text-slate-200">选择数据导入目标分类：</label>
                <div className="flex flex-wrap items-center gap-3 text-xs">
                  <label className="flex items-center space-x-1 cursor-pointer text-indigo-300">
                    <input
                      type="radio"
                      name="targetType"
                      value="POSITION"
                      checked={importTargetType === 'POSITION'}
                      onChange={() => setImportTargetType('POSITION')}
                      className="text-indigo-600 focus:ring-0"
                    />
                    <span>💼 当前持仓 (自动对齐清仓)</span>
                  </label>

                  <label className="flex items-center space-x-1 cursor-pointer text-purple-300">
                    <input
                      type="radio"
                      name="targetType"
                      value="CLEARED"
                      checked={importTargetType === 'CLEARED'}
                      onChange={() => setImportTargetType('CLEARED')}
                      className="text-purple-600 focus:ring-0"
                    />
                    <span>📜 历史清仓归档</span>
                  </label>

                  <label className="flex items-center space-x-1 cursor-pointer text-slate-300">
                    <input
                      type="radio"
                      name="targetType"
                      value="WATCHLIST"
                      checked={importTargetType === 'WATCHLIST'}
                      onChange={() => setImportTargetType('WATCHLIST')}
                      className="text-indigo-600 focus:ring-0"
                    />
                    <span>🌐 板块自选池</span>
                  </label>
                </div>
              </div>

              <div className="flex items-center justify-between">
                <label className="text-xs font-semibold text-slate-400">板块/分组标签名称：</label>
                <input
                  type="text"
                  value={importCategory}
                  onChange={(e) => setImportCategory(e.target.value)}
                  placeholder="如: 当前持仓 / 历史清仓 / 热门板块"
                  className="bg-slate-900 border border-slate-800 rounded-lg px-3 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500 font-medium"
                />
              </div>
            </div>


            {/* Parsed Preview Table */}
            {parsedPreview.length > 0 && (
              <div className="space-y-3 border-t border-slate-800 pt-3">
                <h4 className="text-xs font-bold text-slate-300 flex items-center justify-between">
                  <span>已识别 ({parsedPreview.length} 项持仓/自选股票):</span>
                  <span className="text-[11px] text-emerald-400">一键同步至系统数据库</span>
                </h4>
                <div className="max-h-48 overflow-y-auto border border-slate-800 rounded-xl bg-slate-950 p-2">
                  <table className="w-full text-xs text-slate-300 text-left">
                    <thead>
                      <tr className="text-slate-500 border-b border-slate-800">
                        <th className="py-1.5 px-2">代码</th>
                        <th className="py-1.5 px-2">名称</th>
                        <th className="py-1.5 px-2 text-right">持仓股数</th>
                        <th className="py-1.5 px-2 text-right">持仓成本价</th>
                        <th className="py-1.5 px-2 text-right">浮动盈亏</th>
                      </tr>
                    </thead>
                    <tbody>
                      {parsedPreview.map((item, idx) => (
                        <tr key={idx} className="border-b border-slate-900 hover:bg-slate-900/60">
                          <td className="py-1.5 px-2 font-mono text-indigo-300">{item.symbol}</td>
                          <td className="py-1.5 px-2 font-bold text-slate-100">{item.name}</td>
                          <td className="py-1.5 px-2 text-right font-mono text-slate-200">
                            {item.current_volume ? item.current_volume.toLocaleString() : '-'}
                          </td>
                          <td className="py-1.5 px-2 text-right font-mono text-slate-200">
                            {item.cost_price ? `¥${item.cost_price.toFixed(2)}` : '-'}
                          </td>
                          <td className={`py-1.5 px-2 text-right font-mono font-bold ${
                            item.profit_loss > 0 ? 'text-red-400' : (item.profit_loss < 0 ? 'text-emerald-400' : 'text-slate-400')
                          }`}>
                            {item.profit_loss ? `¥${item.profit_loss.toLocaleString()}` : '-'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="flex justify-end space-x-3 pt-2">
                  <button
                    onClick={() => setIsImportModalOpen(false)}
                    className="px-4 py-2 bg-slate-800 text-slate-300 text-xs rounded-xl hover:bg-slate-700"
                  >
                    取消
                  </button>
                  <button
                    onClick={handleConfirmImport}
                    disabled={isSubmitting}
                    className="px-5 py-2 bg-indigo-600 text-white text-xs font-semibold rounded-xl hover:bg-indigo-500 shadow-md flex items-center space-x-1"
                  >
                    <Check className="w-4 h-4" />
                    <span>确认同步这 {parsedPreview.length} 项至系统</span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Manage Multi-Categories Modal for Individual Stock */}
      {managingStock && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-6 overflow-y-auto bg-slate-950/60 backdrop-blur-sm"
          onClick={(e) => {
            if (e.target === e.currentTarget) setManagingStock(null);
          }}
        >
          <div
            className="modal-animate-in surface-card rounded-2xl max-w-md w-full p-5 sm:p-6 space-y-4 shadow-2xl border border-slate-700/60 my-auto max-h-[88vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <div className="flex items-center space-x-2">
                <Tag className="w-5 h-5 text-indigo-400" />
                <div>
                  <h3 className="font-bold text-sm text-slate-100 flex items-center gap-1.5">
                    <span>设置归属板块</span>
                    <span className="text-xs px-2 py-0.5 rounded bg-indigo-950/80 text-indigo-300 border border-indigo-800/60 font-mono">
                      {managingStock.name || managingStock.symbol}
                    </span>
                  </h3>
                  <p className="text-[11px] text-slate-400">勾选让此股票同时属于多个板块</p>
                </div>
              </div>
              <button
                onClick={() => setManagingStock(null)}
                className="text-slate-400 hover:text-slate-200 p-1 rounded-lg hover:bg-slate-800/50 transition-colors"
                title="关闭"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Current Active Tags Display */}
            <div className="space-y-1.5">
              <div className="text-xs font-semibold text-slate-300 flex items-center justify-between">
                <span>当前所属板块 ({stockCategories.length})：</span>
              </div>
              <div className="flex flex-wrap gap-1.5 min-h-[36px] p-2.5 bg-slate-950 rounded-xl border border-slate-800/80 items-center">
                {stockCategories.length === 0 ? (
                  <span className="text-xs text-slate-500 italic">未归属任何板块（保存时将自动归入默认自选）</span>
                ) : (
                  stockCategories.map(cat => (
                    <span
                      key={cat}
                      className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg text-xs font-medium bg-indigo-900/60 text-indigo-200 border border-indigo-700/50"
                    >
                      <span>{cat}</span>
                      <button
                        type="button"
                        onClick={() => handleToggleStockCategory(cat)}
                        className="hover:text-red-400 transition-colors ml-1"
                        title="移出此板块"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </span>
                  ))
                )}
              </div>
            </div>

            {/* Quick Checkbox List of All Categories */}
            <div className="space-y-2">
              <div className="text-xs font-semibold text-slate-300">快速勾选现有板块：</div>
              <div className="grid grid-cols-2 gap-2 max-h-48 overflow-y-auto p-1.5 bg-slate-950/60 rounded-xl border border-slate-800/80">
                {allAvailableCategories.map(cat => {
                  const isChecked = stockCategories.includes(cat);
                  return (
                    <label
                      key={cat}
                      className={`flex items-center space-x-2 p-2 rounded-lg cursor-pointer text-xs transition-all border ${
                        isChecked
                          ? 'bg-indigo-950/80 text-indigo-200 border-indigo-700/80 font-semibold'
                          : 'bg-slate-900/50 text-slate-400 border-slate-800/50 hover:bg-slate-800/60'
                      }`}
                    >
                      <input
                        type="checkbox"
                        checked={isChecked}
                        onChange={() => handleToggleStockCategory(cat)}
                        className="rounded border-slate-700 bg-slate-900 text-indigo-600 focus:ring-0 cursor-pointer"
                      />
                      <span className="truncate">{cat}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            {/* Add Custom Sector Input */}
            <div className="space-y-1.5 pt-1">
              <div className="text-xs font-semibold text-slate-300">新建并加入新板块：</div>
              <div className="flex items-center space-x-2">
                <input
                  type="text"
                  placeholder="输入新板块名称，如: 华为概念"
                  value={newCustomCategory}
                  onChange={(e) => setNewCustomCategory(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      handleAddNewCustomCategory();
                    }
                  }}
                  className="flex-1 bg-slate-950 border border-slate-800 rounded-xl px-3 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
                />
                <button
                  type="button"
                  onClick={handleAddNewCustomCategory}
                  disabled={!newCustomCategory.trim()}
                  className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 text-xs font-medium rounded-xl border border-slate-700 transition-colors flex items-center space-x-1"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>添加</span>
                </button>
              </div>
            </div>

            {/* Footer Buttons */}
            <div className="flex items-center justify-end space-x-2.5 pt-3 border-t border-slate-800">
              <button
                type="button"
                onClick={() => setManagingStock(null)}
                className="px-4 py-2 bg-slate-800 text-slate-300 text-xs rounded-xl hover:bg-slate-700 transition-colors"
              >
                取消
              </button>
              <button
                type="button"
                onClick={handleSaveStockCategories}
                className="px-5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold rounded-xl shadow-md transition-all flex items-center space-x-1.5"
              >
                <Check className="w-4 h-4" />
                <span>保存多板块配置</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Stop-Loss & Take-Profit Condition Setup Modal */}
      {selectedStopLossPosition && (
        <StopLossModal
          position={selectedStopLossPosition}
          onClose={() => setSelectedStopLossPosition(null)}
          onConditionsUpdated={() => {
            onRefresh();
            fetchPortfolioRisk();
          }}
        />
      )}

    </div>
  );
};
