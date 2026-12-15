import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookmarkPlus,
  CandlestickChart as CandleIcon,
  Check,
  ChevronDown,
  GitCompareArrows,
  Layers,
  Loader2,
  Play,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  TrendingUp,
  X,
} from "lucide-react";
import { BacktestChart } from "./BacktestChart";
import { SignalReplayChart } from "./SignalReplayChart";
import type {
  BacktestCatalog,
  BacktestCompareResult,
  BacktestOverlayOptions,
  BacktestRequestPayload,
  BacktestResult,
  BenchmarkId,
  RebalanceFreq,
  Stock,
  StrategyId,
  StrategyMeta,
  StrategyPortfolio,
  StrategyPortfolioItem,
  WatchlistGroup,
  WeightMode,
} from "./types";

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type Props = {
  api: ApiFn;
  stocks: Stock[];
  watchlistGroups: WatchlistGroup[];
  selectedSymbol: string;
  theme: string;
  reverse: boolean;
  isMobile: boolean;
  onJumpMonitor?: (symbol: string) => void;
};

const DEFAULT_OVERLAYS: BacktestOverlayOptions = {
  residual_mom_positive: false,
  avoid_fip_jump: false,
  avoid_max5_lottery: false,
  avoid_tug_of_war: false,
  vol_target_sizing: false,
  atr_trailing_stop: false,
  macro_headwind_defense: false,
};

const PARAM_LABELS: Record<
  string,
  { label: string; min: number; max: number; step: number; suffix?: string }
> = {
  channel_buy_pct: { label: "通道低吸分位上限", min: 10, max: 60, step: 5, suffix: "%" },
  channel_sell_pct: { label: "通道止盈分位阈值", min: 70, max: 110, step: 2, suffix: "%" },
  atr_stop_mult: { label: "移动止损 ATR 倍数", min: 1.5, max: 4.5, step: 0.25, suffix: "×" },
  min_entry_rr: { label: "买点最低盈亏比", min: 1.0, max: 3.5, step: 0.1, suffix: ":1" },
  buy_score: { label: "买入融合分阈值", min: 55, max: 85, step: 2, suffix: "分" },
  sell_score: { label: "卖出融合分阈值", min: 15, max: 45, step: 2, suffix: "分" },
  rsi_buy: { label: "超跌买入 RSI 上限", min: 18, max: 42, step: 2 },
  rsi_sell: { label: "反弹止盈 RSI 下限", min: 55, max: 82, step: 2 },
  max_hold_days: { label: "最长持仓交易日", min: 5, max: 60, step: 5, suffix: "天" },
  entry_window: { label: "突破回看窗口", min: 10, max: 60, step: 5, suffix: "日" },
  exit_window: { label: "离场回看窗口", min: 5, max: 30, step: 5, suffix: "日" },
};

const QUICK_ETFS = ["SPY.US", "QQQ.US", "SOXX.US", "GLD.US"];

function fmtPct(v: number | null | undefined, digits = 1, signed = true): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const prefix = signed && v > 0 ? "+" : "";
  return `${prefix}${v.toFixed(digits)}%`;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toFixed(digits);
}

function toneClass(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-6) return "";
  return v > 0 ? "quote-up" : "quote-down";
}

function normalizeTickerInput(raw: string): string {
  const s = raw.trim().toUpperCase();
  if (!s) return "";
  if (/\.(US|SH|SZ)$/.test(s)) return s;
  const hkMatch = s.match(/^(\d{1,5})\.HK$/);
  if (hkMatch) return `${hkMatch[1].padStart(5, "0")}.HK`;
  if (/^\d{1,5}$/.test(s)) return `${s.padStart(5, "0")}.HK`;
  if (/^\d{6}$/.test(s)) {
    return s.startsWith("6") || s.startsWith("9") ? `${s}.SH` : `${s}.SZ`;
  }
  return `${s}.US`;
}

export function StrategyLab({
  api,
  stocks,
  watchlistGroups,
  selectedSymbol,
  theme,
  reverse,
  isMobile,
  onJumpMonitor,
}: Props) {
  const [catalog, setCatalog] = useState<BacktestCatalog | null>(null);
  const [portfolios, setPortfolios] = useState<StrategyPortfolio[]>([]);
  const [activePortfolioId, setActivePortfolioId] = useState<string | null>(null);

  const [strategyId, setStrategyId] = useState<StrategyId>("wave_pullback");
  const [strategyParams, setStrategyParams] = useState<Record<string, number | boolean>>({});
  const [items, setItems] = useState<StrategyPortfolioItem[]>(() => {
    const initialSym = selectedSymbol || stocks[0]?.symbol || "NVDA.US";
    return [{ symbol: initialSym, weight: 1.0, strategy_id: null }];
  });
  const [weightMode, setWeightMode] = useState<WeightMode>("equal");
  const [rebalance, setRebalance] = useState<RebalanceFreq>("none");
  const [benchmark, setBenchmark] = useState<BenchmarkId>("SPY.US");
  const [costBps, setCostBps] = useState<number>(10);
  const [overlays, setOverlays] = useState<BacktestOverlayOptions>(DEFAULT_OVERLAYS);
  const [computeRobustness, setComputeRobustness] = useState<boolean>(false);

  const [symbolInput, setSymbolInput] = useState("");
  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [saveName, setSaveName] = useState("");
  const [saveDesc, setSaveDesc] = useState("");
  const [savingPortfolio, setSavingPortfolio] = useState(false);

  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [replaySymbol, setReplaySymbol] = useState<string>("");

  const [chartMode, setChartMode] = useState<"equity" | "drawdown" | "compare">("equity");
  const [showMa, setShowMa] = useState(true);
  const [showChannel, setShowChannel] = useState(true);
  const [showLevels, setShowLevels] = useState(false);
  const [proTab, setProTab] = useState<"metrics" | "monthly" | "overlays" | "trades">("metrics");

  const [pkRuns, setPkRuns] = useState<{ label: string; payload: BacktestRequestPayload }[]>([]);
  const [compareResult, setCompareResult] = useState<BacktestCompareResult | null>(null);
  const [comparing, setComparing] = useState(false);
  const [lastRunSig, setLastRunSig] = useState<string>("");

  const initialAutoRan = useRef(false);
  const reqIdRef = useRef(0);

  const stockNameMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const s of stocks) {
      if (s.name) m.set(s.symbol, s.name);
    }
    m.set("SPY.US", "标普500 ETF");
    m.set("QQQ.US", "纳指100 ETF");
    m.set("SOXX.US", "半导体 ETF");
    m.set("GLD.US", "黄金 ETF");
    return m;
  }, [stocks]);

  const featuredStrategies = useMemo(
    () => (catalog?.strategies ?? []).filter((s) => s.category === "featured"),
    [catalog],
  );
  const classicStrategies = useMemo(
    () => (catalog?.strategies ?? []).filter((s) => s.category !== "featured"),
    [catalog],
  );
  const activeStrategy: StrategyMeta | undefined = useMemo(
    () => (catalog?.strategies ?? []).find((s) => s.id === strategyId),
    [catalog, strategyId],
  );

  // 加载策略目录与已保存组合
  useEffect(() => {
    let active = true;
    Promise.all([
      api<BacktestCatalog>("/backtest/strategies"),
      api<{ portfolios: StrategyPortfolio[] }>("/strategy-portfolios"),
    ])
      .then(([cat, pf]) => {
        if (!active) return;
        setCatalog(cat);
        setPortfolios(pf.portfolios ?? []);
        const firstMeta = cat.strategies.find((s) => s.id === "wave_pullback");
        if (firstMeta) {
          setStrategyParams({ ...firstMeta.default_params });
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "加载策略目录失败");
      });
    return () => {
      active = false;
    };
  }, [api]);

  const buildPayload = useCallback(
    (overrideReplay?: string): BacktestRequestPayload => {
      const targetReplay = overrideReplay || replaySymbol || items[0]?.symbol || null;
      return {
        name:
          activeStrategy?.name ??
          (items.length === 1 ? `${items[0].symbol} 回测` : `模拟组合（${items.length}只）`),
        strategy_id: strategyId,
        items: items.map((it) => ({
          symbol: it.symbol,
          weight: it.weight,
          strategy_id: it.strategy_id,
        })),
        weight_mode: weightMode,
        rebalance,
        cost_bps: costBps,
        benchmark,
        strategy_params: strategyParams,
        overlays,
        include_replay_symbol: targetReplay,
        compute_marginal_overlays: true,
        compute_robustness: computeRobustness,
      };
    },
    [
      activeStrategy,
      benchmark,
      computeRobustness,
      costBps,
      items,
      overlays,
      rebalance,
      replaySymbol,
      strategyId,
      strategyParams,
      weightMode,
    ],
  );

  const currentConfigSig = useMemo(
    () =>
      JSON.stringify({
        strategyId,
        items,
        weightMode,
        rebalance,
        benchmark,
        costBps,
        strategyParams,
        overlays,
        computeRobustness,
      }),
    [
      benchmark,
      computeRobustness,
      costBps,
      items,
      overlays,
      rebalance,
      strategyId,
      strategyParams,
      weightMode,
    ],
  );
  const configDirty = Boolean(result && lastRunSig && lastRunSig !== currentConfigSig);

  const executeBacktest = useCallback(
    async (customPayload?: BacktestRequestPayload) => {
      const payload = customPayload ?? buildPayload();
      if (!payload.items.length) {
        setError("请至少选择 1 只标的后再运行回测");
        return;
      }
      const myReqId = ++reqIdRef.current;
      const runSig = currentConfigSig;
      setRunning(true);
      setError("");
      setNotice("");
      try {
        const res = await api<BacktestResult>("/backtest", {
          method: "POST",
          body: JSON.stringify(payload),
          timeoutMs: 45000,
        });
        if (myReqId !== reqIdRef.current) return;
        if (!res.available) {
          setError(res.reason || "历史日线数据不足，暂无法完成回测");
          return;
        }
        setResult(res);
        setLastRunSig(runSig);
        if (res.replay?.symbol) {
          setReplaySymbol(res.replay.symbol);
        }
        if (chartMode === "compare") {
          setChartMode("equity");
        }
      } catch (err) {
        if (myReqId !== reqIdRef.current) return;
        setError(err instanceof Error ? err.message : "回测请求失败，请重试");
      } finally {
        if (myReqId === reqIdRef.current) {
          setRunning(false);
        }
      }
    },
    [api, buildPayload, chartMode, currentConfigSig],
  );

  // 首次进入策略页自动以默认策略 + 当前标的跑一次，避免空白屏
  useEffect(() => {
    if (!catalog || initialAutoRan.current || !items.length) return;
    initialAutoRan.current = true;
    void executeBacktest();
  }, [catalog, executeBacktest, items.length]);

  const handleSelectStrategy = (meta: StrategyMeta) => {
    setStrategyId(meta.id);
    setStrategyParams({ ...meta.default_params });
  };

  const addSymbol = (raw: string) => {
    const sym = normalizeTickerInput(raw);
    if (!sym) return;
    setItems((prev) => {
      if (prev.some((x) => x.symbol === sym)) return prev;
      if (prev.length >= 20) {
        setNotice("单次组合最多支持 20 只标的");
        return prev;
      }
      const nextCount = prev.length + 1;
      const eqW = Number((1 / nextCount).toFixed(2));
      const updated = prev.map((x) => (weightMode === "equal" ? { ...x, weight: eqW } : x));
      const remaining = Math.max(0.05, Number((1 - updated.reduce((s, r) => s + r.weight, 0)).toFixed(2)));
      return [...updated, { symbol: sym, weight: weightMode === "custom" ? remaining : eqW, strategy_id: null }];
    });
    setSymbolInput("");
  };

  const removeSymbol = (sym: string) => {
    setItems((prev) => {
      const next = prev.filter((x) => x.symbol !== sym);
      if (next.length <= 1 && weightMode !== "equal") {
        setWeightMode("equal");
      }
      return next;
    });
  };

  const applySymbolPreset = (syms: string[], label: string) => {
    const unique = Array.from(new Set(syms)).slice(0, 12);
    if (!unique.length) {
      setNotice(`「${label}」中暂无可用标的`);
      return;
    }
    const w = Number((1 / unique.length).toFixed(2));
    setItems(unique.map((s) => ({ symbol: s, weight: w, strategy_id: null })));
    setActivePortfolioId(null);
    setNotice(`已载入「${label}」（${unique.length} 只标的）`);
  };

  const handleSavePortfolio = async () => {
    if (!saveName.trim() || !items.length) return;
    setSavingPortfolio(true);
    setError("");
    try {
      const body = {
        id: activePortfolioId ?? "",
        name: saveName.trim(),
        description: saveDesc.trim(),
        default_strategy_id: strategyId,
        weight_mode: weightMode,
        rebalance,
        items,
      };
      const res = await api<{ portfolio: StrategyPortfolio; portfolios: StrategyPortfolio[] }>(
        activePortfolioId
          ? `/strategy-portfolios/${encodeURIComponent(activePortfolioId)}`
          : "/strategy-portfolios",
        {
          method: activePortfolioId ? "PUT" : "POST",
          body: JSON.stringify(body),
        },
      );
      setPortfolios(res.portfolios ?? []);
      setActivePortfolioId(res.portfolio.id);
      setSaveModalOpen(false);
      setNotice(`已保存模拟组合「${res.portfolio.name}」（与实盘完全隔离）`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存组合失败");
    } finally {
      setSavingPortfolio(false);
    }
  };

  const handleLoadPortfolio = (pf: StrategyPortfolio) => {
    setActivePortfolioId(pf.id);
    setStrategyId(pf.default_strategy_id);
    setWeightMode(pf.weight_mode);
    setRebalance(pf.rebalance);
    setItems(pf.items.map((it) => ({ ...it })));
    const meta = catalog?.strategies.find((s) => s.id === pf.default_strategy_id);
    if (meta) setStrategyParams({ ...meta.default_params });
    setSaveName(pf.name);
    setSaveDesc(pf.description);
    setNotice(`已加载组合「${pf.name}」`);
  };

  const handleDeletePortfolio = async (id: string, name: string) => {
    try {
      const res = await api<{ portfolios: StrategyPortfolio[] }>(
        `/strategy-portfolios/${encodeURIComponent(id)}`,
        { method: "DELETE" },
      );
      setPortfolios(res.portfolios ?? []);
      if (activePortfolioId === id) setActivePortfolioId(null);
      setNotice(`已删除模拟组合「${name}」`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const handleAddToCompare = async () => {
    const payload = buildPayload();
    if (!payload.items.length) return;
    const symTag =
      payload.items.length === 1
        ? payload.items[0].symbol.replace(".US", "")
        : `${payload.items.length}股组合`;
    const ovTag = Object.values(payload.overlays).some(Boolean) ? "+增强" : "";
    const label = `${activeStrategy?.style ?? payload.strategy_id} · ${symTag}${ovTag}`;
    const nextList = [...pkRuns.slice(-3), { label, payload: { ...payload, name: label } }];
    setPkRuns(nextList);
    setNotice(`已加入同屏 PK 队列（共 ${nextList.length} 套方案）`);
    if (nextList.length >= 2) {
      setComparing(true);
      try {
        const cmp = await api<BacktestCompareResult>("/backtest/compare", {
          method: "POST",
          body: JSON.stringify({ runs: nextList.map((r) => r.payload) }),
          timeoutMs: 45000,
        });
        setCompareResult(cmp);
        if (cmp.available) setChartMode("compare");
      } catch (err) {
        setError(err instanceof Error ? err.message : "多方案对比失败");
      } finally {
        setComparing(false);
      }
    }
  };

  const handleRemovePk = async (origIdx: number) => {
    const nextList = pkRuns.filter((_, i) => i !== origIdx);
    setPkRuns(nextList);
    if (nextList.length < 2) {
      setCompareResult(null);
      if (chartMode === "compare") setChartMode("equity");
      return;
    }
    setComparing(true);
    try {
      const cmp = await api<BacktestCompareResult>("/backtest/compare", {
        method: "POST",
        body: JSON.stringify({ runs: nextList.map((r) => r.payload) }),
        timeoutMs: 45000,
      });
      setCompareResult(cmp);
    } catch (err) {
      setError(err instanceof Error ? err.message : "刷新多方案对比失败");
    } finally {
      setComparing(false);
    }
  };

  const handleSwitchReplaySymbol = (sym: string) => {
    setReplaySymbol(sym);
    void executeBacktest(buildPayload(sym));
  };

  const totalCustomWeight = useMemo(
    () => items.reduce((acc, it) => acc + (Number.isFinite(it.weight) ? it.weight : 0), 0),
    [items],
  );
  const activeOverlayCount = useMemo(
    () => Object.values(overlays).filter(Boolean).length,
    [overlays],
  );

  const heldSymbols = useMemo(
    () => stocks.filter((s) => !s.watch_only).map((s) => s.symbol),
    [stocks],
  );
  const favSymbols = useMemo(
    () => stocks.filter((s) => s.favorite).map((s) => s.symbol),
    [stocks],
  );

  return (
    <div className="bt-workbench" data-mobile={isMobile ? "true" : "false"}>
      {/* 左侧 3 步配置轨道 */}
      <aside className="bt-config-rail" aria-label="策略与组合配置">
        <div className="bt-rail-header">
          <div>
            <h1>策略与回测</h1>
            <p>T 日收盘确认 → T+1 开盘成交（零未来函数）</p>
          </div>
          <span className="bt-version-pill">{catalog?.version ?? "bt-1.1.0"}</span>
        </div>

        {/* 第 1 步 · 选策略 */}
        <section className="bt-step-card">
          <div className="bt-step-head">
            <span className="bt-step-num">1</span>
            <h2>选择实战策略</h2>
          </div>

          <div className="bt-strategy-grid" role="radiogroup" aria-label="精选实战策略">
            {featuredStrategies.map((s) => {
              const active = s.id === strategyId;
              return (
                <button
                  key={s.id}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={`bt-strategy-card ${active ? "active" : ""}`}
                  onClick={() => handleSelectStrategy(s)}
                >
                  <div className="bt-strategy-top">
                    <strong>{s.name}</strong>
                    <span className="bt-style-tag">{s.style}</span>
                  </div>
                  <div className="bt-badge-row">
                    {s.badges.map((b) => (
                      <span className="bt-mini-badge" key={b}>
                        {b}
                      </span>
                    ))}
                  </div>
                </button>
              );
            })}
          </div>

          {classicStrategies.length > 0 && (
            <details className="bt-classic-details">
              <summary>
                <span>经典对照（持有 / MACD / 唐奇安）</span>
                <ChevronDown size={14} aria-hidden="true" />
              </summary>
              <div className="bt-classic-row">
                {classicStrategies.map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    className={`bt-chip-btn ${s.id === strategyId ? "active" : ""}`}
                    onClick={() => handleSelectStrategy(s)}
                  >
                    {s.name.replace("经典对照 · ", "").replace("一直拿着不动 · ", "")}
                  </button>
                ))}
              </div>
            </details>
          )}

          {activeStrategy && (
            <div className="bt-rule-brief">
              <div>
                <span>何时买</span>
                <p>{activeStrategy.buy_rule}</p>
              </div>
              <div>
                <span>何时卖</span>
                <p>{activeStrategy.sell_rule}</p>
              </div>
              <div>
                <span>怎么防</span>
                <p>{activeStrategy.stop_rule}</p>
              </div>
              <div className="bt-best-for">适用场景：{activeStrategy.best_for}</div>
            </div>
          )}
        </section>

        {/* 第 2 步 · 自由选标的与组合 */}
        <section className="bt-step-card">
          <div className="bt-step-head">
            <span className="bt-step-num">2</span>
            <h2>选择标的或模拟组合</h2>
            <button
              type="button"
              className="bt-link-btn"
              onClick={() => {
                setSaveName(
                  activePortfolioId
                    ? portfolios.find((p) => p.id === activePortfolioId)?.name ?? ""
                    : `${activeStrategy?.style ?? "自建"}组合`,
                );
                setSaveModalOpen((v) => !v);
              }}
            >
              <BookmarkPlus size={14} aria-hidden="true" />
              <span>保存组合</span>
            </button>
          </div>

          {portfolios.length > 0 && (
            <div className="bt-saved-list" aria-label="已保存模拟组合">
              {portfolios.map((pf) => (
                <div
                  key={pf.id}
                  className={`bt-saved-chip ${activePortfolioId === pf.id ? "active" : ""}`}
                >
                  <button
                    type="button"
                    className="bt-saved-load"
                    onClick={() => handleLoadPortfolio(pf)}
                  >
                    <span>{pf.name}</span>
                    <small>{pf.items.length}只</small>
                  </button>
                  <button
                    type="button"
                    className="bt-saved-del"
                    aria-label={`删除组合 ${pf.name}`}
                    onClick={() => void handleDeletePortfolio(pf.id, pf.name)}
                  >
                    <Trash2 size={13} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {saveModalOpen && (
            <div className="bt-save-box">
              <label className="bt-field">
                <span>组合名称（仅本地模拟，不改动实盘）</span>
                <input
                  type="text"
                  name="portfolio_name"
                  autoComplete="off"
                  value={saveName}
                  onChange={(e) => setSaveName(e.target.value)}
                  placeholder="例如：AI 算力 + 标普防守…"
                />
              </label>
              <label className="bt-field">
                <span>备注（可选）</span>
                <input
                  type="text"
                  name="portfolio_desc"
                  autoComplete="off"
                  value={saveDesc}
                  onChange={(e) => setSaveDesc(e.target.value)}
                  placeholder="记录配权与验证思路…"
                />
              </label>
              <div className="bt-save-actions">
                <button
                  type="button"
                  className="button primary"
                  disabled={savingPortfolio || !saveName.trim()}
                  onClick={() => void handleSavePortfolio()}
                >
                  {savingPortfolio ? "保存中…" : "确认保存"}
                </button>
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setSaveModalOpen(false)}
                >
                  取消
                </button>
              </div>
            </div>
          )}

          {/* 快捷导入自选/持仓/宽基 */}
          <div className="bt-preset-strip">
            {heldSymbols.length > 0 && (
              <button
                type="button"
                className="bt-chip-btn"
                onClick={() => applySymbolPreset(heldSymbols, "当前持仓")}
              >
                当前持仓 ({heldSymbols.length})
              </button>
            )}
            {favSymbols.length > 0 && (
              <button
                type="button"
                className="bt-chip-btn"
                onClick={() => applySymbolPreset(favSymbols, "收藏标的")}
              >
                ★ 收藏 ({favSymbols.length})
              </button>
            )}
            <button
              type="button"
              className="bt-chip-btn"
              onClick={() => applySymbolPreset(QUICK_ETFS, "大类 ETF 参照")}
            >
              大类 ETF
            </button>
            {watchlistGroups.slice(0, 3).map((g) => (
              <button
                key={g.id}
                type="button"
                className="bt-chip-btn"
                onClick={() => applySymbolPreset(g.symbols, g.name)}
              >
                {g.name}
              </button>
            ))}
          </div>

          {/* 自由输入任意代码 */}
          <form
            className="bt-add-symbol-form"
            onSubmit={(e) => {
              e.preventDefault();
              addSymbol(symbolInput);
            }}
          >
            <input
              type="text"
              name="add_symbol"
              autoComplete="off"
              spellCheck={false}
              aria-label="添加回测证券代码"
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value)}
              placeholder="输入任意代码如 NVDA / QQQ / AVGO…"
            />
            <button type="submit" className="button secondary" aria-label="添加标的">
              <Plus size={15} aria-hidden="true" />
              <span>添加</span>
            </button>
          </form>

          {/* 已选标的列表 */}
          <div className="bt-items-list">
            {items.map((it, idx) => (
              <div className="bt-item-row" key={it.symbol}>
                <div className="bt-item-id">
                  <strong translate="no">{it.symbol}</strong>
                  <span>{stockNameMap.get(it.symbol) ?? "自定义代码"}</span>
                </div>
                <div className="bt-item-controls">
                  {weightMode === "custom" && (
                    <label className="bt-weight-input" aria-label={`${it.symbol} 权重百分比`}>
                      <input
                        type="number"
                        min={5}
                        max={100}
                        step={5}
                        value={Math.round(it.weight * 100)}
                        onChange={(e) => {
                          const v = Math.max(0.01, Math.min(1, Number(e.target.value) / 100));
                          setItems((prev) =>
                            prev.map((row, i) => (i === idx ? { ...row, weight: v } : row)),
                          );
                        }}
                      />
                      <span>%</span>
                    </label>
                  )}
                  <select
                    aria-label={`${it.symbol} 独立策略`}
                    value={it.strategy_id ?? ""}
                    onChange={(e) => {
                      const v = (e.target.value || null) as StrategyId | null;
                      setItems((prev) =>
                        prev.map((row, i) => (i === idx ? { ...row, strategy_id: v } : row)),
                      );
                    }}
                  >
                    <option value="">跟随主策略</option>
                    {(catalog?.strategies ?? []).map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name.split(" · ")[0]}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="bt-icon-del"
                    aria-label={`移除 ${it.symbol}`}
                    disabled={items.length <= 1}
                    onClick={() => removeSymbol(it.symbol)}
                  >
                    <X size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>
            ))}
          </div>

          {items.length > 1 && (
            <div className="bt-port-controls">
              <label className="bt-inline-select">
                <span>配权</span>
                <select
                  value={weightMode}
                  onChange={(e) => setWeightMode(e.target.value as WeightMode)}
                >
                  <option value="equal">等权分配</option>
                  <option value="custom">自定义权重</option>
                  <option value="inv_vol">波动率倒数</option>
                </select>
              </label>
              <label className="bt-inline-select">
                <span>再平衡</span>
                <select
                  value={rebalance}
                  onChange={(e) => setRebalance(e.target.value as RebalanceFreq)}
                >
                  <option value="none">不主动再平衡</option>
                  <option value="monthly">月末再平衡</option>
                  <option value="quarterly">季末再平衡</option>
                </select>
              </label>
            </div>
          )}

          {weightMode === "custom" && (
            <div className="bt-weight-summary">
              <span>合计配权 {(totalCustomWeight * 100).toFixed(0)}%</span>
              {totalCustomWeight < 0.999 ? (
                <span>留存现金 {((1 - totalCustomWeight) * 100).toFixed(0)}%</span>
              ) : totalCustomWeight > 1.001 ? (
                <span className="tone-text-danger">超出 100%</span>
              ) : (
                <span>满仓配置</span>
              )}
              <button
                type="button"
                className="bt-link-btn"
                onClick={() => {
                  const eqW = Number((1 / Math.max(1, items.length)).toFixed(2));
                  setItems((prev) => prev.map((r) => ({ ...r, weight: eqW })));
                }}
              >
                一键均分
              </button>
            </div>
          )}
        </section>

        {/* 第 3 步 · 运行与高级开关 */}
        <section className="bt-step-card">
          <div className="bt-run-actions">
            <button
              type="button"
              className="button primary bt-run-btn"
              disabled={running || !items.length}
              onClick={() => void executeBacktest()}
            >
              {running ? (
                <Loader2 size={16} className="spin" aria-hidden="true" />
              ) : (
                <Play size={16} aria-hidden="true" />
              )}
              <span>
                {running
                  ? "因果回测计算中…"
                  : configDirty
                    ? "重新运行更新结果"
                    : "一键运行回测"}
              </span>
            </button>
            <button
              type="button"
              className="button secondary bt-pk-btn"
              disabled={running || comparing || !items.length}
              onClick={() => void handleAddToCompare()}
              title="将当前方案加入多方案同屏曲线 PK"
            >
              <GitCompareArrows size={15} aria-hidden="true" />
              <span>加入 PK{pkRuns.length > 0 ? ` (${pkRuns.length})` : ""}</span>
            </button>
          </div>

          <details className="bt-advanced-details">
            <summary>
              <span className="bt-adv-title">
                <SlidersHorizontal size={14} aria-hidden="true" />
                <span>
                  高级参数、成本与增强开关
                  {activeOverlayCount > 0 ? `（已开 ${activeOverlayCount} 项）` : ""}
                </span>
              </span>
              <ChevronDown size={14} aria-hidden="true" />
            </summary>

            <div className="bt-adv-body">
              <div className="bt-adv-grid">
                <label className="bt-field">
                  <span>对比大盘基准</span>
                  <select
                    value={benchmark}
                    onChange={(e) => setBenchmark(e.target.value as BenchmarkId)}
                  >
                    <option value="SPY.US">标普500（SPY）</option>
                    <option value="QQQ.US">纳指100（QQQ）</option>
                    <option value="60_40">60/40 股债（SPY+IEF）</option>
                  </select>
                </label>
                <label className="bt-field">
                  <span>单边交易成本（bps）</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={2}
                    value={costBps}
                    onChange={(e) => setCostBps(Math.max(0, Math.min(100, Number(e.target.value))))}
                  />
                </label>
              </div>

              {/* 策略参数微调 */}
              {activeStrategy && Object.keys(activeStrategy.default_params).length > 0 && (
                <div className="bt-param-block">
                  <h4>当前策略参数</h4>
                  {Object.entries(activeStrategy.default_params).map(([key, defVal]) => {
                    if (typeof defVal === "boolean") {
                      return (
                        <label className="bt-toggle-row" key={key}>
                          <input
                            type="checkbox"
                            checked={Boolean(strategyParams[key] ?? defVal)}
                            onChange={(e) =>
                              setStrategyParams((prev) => ({ ...prev, [key]: e.target.checked }))
                            }
                          />
                          <span>使用 MA50 / MA200 金叉死叉替代单年线</span>
                        </label>
                      );
                    }
                    const spec = PARAM_LABELS[key] ?? {
                      label: key,
                      min: 0,
                      max: 200,
                      step: 1,
                    };
                    const cur = Number(strategyParams[key] ?? defVal);
                    return (
                      <label className="bt-field" key={key}>
                        <span>
                          {spec.label}：<strong>{cur}{spec.suffix ?? ""}</strong>
                        </span>
                        <input
                          type="range"
                          min={spec.min}
                          max={spec.max}
                          step={spec.step}
                          value={cur}
                          onChange={(e) =>
                            setStrategyParams((prev) => ({
                              ...prev,
                              [key]: Number(e.target.value),
                            }))
                          }
                        />
                      </label>
                    );
                  })}
                </div>
              )}

              {/* 7 项学术 + 宏观增强层 */}
              <div className="bt-overlay-block">
                <h4>
                  <ShieldCheck size={14} aria-hidden="true" />
                  <span>学术与宏观增强层（默认关闭 · 开启即测边际贡献）</span>
                </h4>
                <div className="bt-overlay-list">
                  {(catalog?.overlays ?? []).map((spec) => (
                    <label className="bt-toggle-row" key={spec.key} title={spec.desc}>
                      <input
                        type="checkbox"
                        checked={Boolean(overlays[spec.key])}
                        onChange={(e) =>
                          setOverlays((prev) => ({ ...prev, [spec.key]: e.target.checked }))
                        }
                      />
                      <div>
                        <strong>{spec.label}</strong>
                        <small>{spec.desc}</small>
                      </div>
                    </label>
                  ))}
                </div>
              </div>

              <label className="bt-toggle-row">
                <input
                  type="checkbox"
                  checked={computeRobustness}
                  onChange={(e) => setComputeRobustness(e.target.checked)}
                />
                <span>同时输出关键参数 ±20% 稳健性对比</span>
              </label>
            </div>
          </details>
        </section>

        {(error || notice) && (
          <div
            className={`bt-feedback ${error ? "error" : "info"}`}
            role="status"
            aria-live="polite"
          >
            {error || notice}
          </div>
        )}
      </aside>

      {/* 右侧主成绩单与图表分析区 */}
      <section className="bt-main-stage" aria-label="回测成绩单与复盘图表">
        {!result ? (
          <div className="bt-empty-stage">
            <TrendingUp size={32} aria-hidden="true" />
            <h2>{running ? "正在按 T+1 开盘价执行零未来函数回测…" : "选择策略与标的，一键检验历史收益"}</h2>
            <p>所有指标、波浪拐点与点位锚点均严格单向滚动计算，绝不篡改实盘自选。</p>
          </div>
        ) : (
          <>
            {/* 顶部元信息条 */}
            <header className="bt-result-header">
              <div className="bt-result-title">
                <h2>{result.name}</h2>
                <span className="bt-meta-pill">
                  {result.start_date} 至 {result.end_date}（{result.trading_days} 个交易日）
                </span>
                <span className="bt-meta-pill">单边费率 {result.cost_bps} bps</span>
                {result.cash_reserve_pct > 0 && (
                  <span className="bt-meta-pill">现金留存 {result.cash_reserve_pct}%</span>
                )}
                {result.overlays_enabled.map((ovName) => (
                  <span className="bt-meta-pill accent" key={ovName}>
                    <Check size={12} aria-hidden="true" />
                    {ovName}
                  </span>
                ))}
              </div>
              {configDirty && (
                <div className="bt-dirty-banner" role="status">
                  <span>左侧策略或参数已调整，当前仍显示上次结果。</span>
                  <button
                    type="button"
                    className="bt-link-btn"
                    disabled={running}
                    onClick={() => void executeBacktest()}
                  >
                    立即运行更新
                  </button>
                </div>
              )}
              {result.missing_symbols.length > 0 && (
                <div className="bt-warn-inline">
                  {result.missing_reasons && Object.keys(result.missing_reasons).length > 0
                    ? result.missing_symbols
                        .map((sym) =>
                          result.missing_reasons?.[sym]
                            ? `${sym}（${result.missing_reasons[sym]}）`
                            : sym,
                        )
                        .join("；")
                    : `以下标的暂无足够历史日线已跳过：${result.missing_symbols.join("、")}`}
                </div>
              )}
            </header>

            {/* 首屏 4 张大白话成绩单卡 */}
            <div className="bt-kpi-grid">
              <article className="bt-kpi-card">
                <div className="bt-kpi-label">赚了多少</div>
                <div className={`bt-kpi-value tabular ${toneClass(result.headline.total_return_pct)}`}>
                  {fmtPct(result.headline.total_return_pct, 1)}
                </div>
                <div className="bt-kpi-sub tabular">
                  <span>年化 {fmtPct(result.headline.cagr_pct, 1)}</span>
                  <span>·</span>
                  <span>
                    较一直持有 {fmtPct(result.headline.excess_vs_buy_hold_pct, 1)}
                  </span>
                </div>
                <div className="bt-kpi-foot tabular">
                  较 {result.benchmark_label} {fmtPct(result.headline.excess_vs_benchmark_pct, 1)}
                </div>
              </article>

              <article className="bt-kpi-card">
                <div className="bt-kpi-label">过程稳不稳</div>
                <div className="bt-kpi-value tabular tone-text-danger">
                  {fmtPct(result.headline.max_drawdown_pct, 1, false)}
                </div>
                <div className="bt-kpi-sub tabular">
                  <span>最长水下 {result.headline.max_underwater_days} 个交易日</span>
                </div>
                <div className="bt-kpi-foot tabular">
                  平均仓位 {result.trade_stats.avg_exposure_pct.toFixed(0)}% · Sharpe{" "}
                  {fmtNum(result.metrics.sharpe, 2)}
                </div>
              </article>

              <article className="bt-kpi-card">
                <div className="bt-kpi-label">买卖准不准</div>
                <div className="bt-kpi-value tabular">
                  {result.headline.trade_count}
                  <small> 笔</small>
                </div>
                <div className="bt-kpi-sub tabular">
                  <span>胜率 {fmtPct(result.headline.win_rate_pct, 1, false)}</span>
                  <span>·</span>
                  <span>盈亏比 {fmtNum(result.headline.payoff_ratio, 2)}</span>
                </div>
                <div className="bt-kpi-foot tabular">
                  平均持有{" "}
                  {result.headline.avg_hold_days != null
                    ? `${result.headline.avg_hold_days.toFixed(0)} 天`
                    : "—"}{" "}
                  · 成本损耗 {result.trade_stats.cost_drag_pct.toFixed(2)}%
                </div>
              </article>

              <article className="bt-kpi-card">
                <div className="bt-kpi-label">近一年灵不灵</div>
                <div className="bt-kpi-badge-wrap">
                  <span className={`bt-split-badge tone-${result.headline.split_tone}`}>
                    {result.headline.split_label}
                  </span>
                </div>
                <div className="bt-kpi-sub">
                  {result.split_diagnosis.out_sample ? (
                    <span className="tabular">
                      样本外年化 {fmtPct(result.split_diagnosis.out_sample.cagr_pct, 1)} · Sharpe{" "}
                      {fmtNum(result.split_diagnosis.out_sample.sharpe, 2)}
                    </span>
                  ) : (
                    <span>样本偏短，暂不切分</span>
                  )}
                </div>
                <div className="bt-kpi-foot" title={result.split_diagnosis.summary}>
                  {result.split_diagnosis.split_date
                    ? `切分日 ${result.split_diagnosis.split_date}`
                    : "需 ≥ 90 个交易日"}
                </div>
              </article>
            </div>

            {/* 核心图表 1：净值曲线 / 回撤水下 / 多方案同屏 PK */}
            <section className="bt-chart-card">
              <div className="bt-card-bar">
                <div className="bt-card-title">
                  <Activity size={16} aria-hidden="true" />
                  <h3>
                    {chartMode === "equity"
                      ? "累计收益对比曲线"
                      : chartMode === "drawdown"
                        ? "历史回撤水下图"
                        : "多方案同屏收益 PK"}
                  </h3>
                </div>
                <div className="bt-seg-tabs" role="tablist" aria-label="收益图表视图">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={chartMode === "equity"}
                    className={chartMode === "equity" ? "active" : ""}
                    onClick={() => setChartMode("equity")}
                  >
                    收益对比
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={chartMode === "drawdown"}
                    className={chartMode === "drawdown" ? "active" : ""}
                    onClick={() => setChartMode("drawdown")}
                  >
                    回撤水下
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={chartMode === "compare"}
                    className={chartMode === "compare" ? "active" : ""}
                    disabled={!compareResult?.available}
                    onClick={() => setChartMode("compare")}
                  >
                    多方案 PK ({pkRuns.length})
                  </button>
                </div>
              </div>

              <BacktestChart
                result={result}
                compareResult={compareResult}
                mode={chartMode}
                theme={theme}
                isMobile={isMobile}
              />

              {chartMode === "compare" && compareResult?.series && (
                <div className="bt-table-wrap">
                  <table className="bt-table">
                    <thead>
                      <tr>
                        <th>方案</th>
                        <th>累计收益</th>
                        <th>年化 CAGR</th>
                        <th>最大回撤</th>
                        <th>Sharpe</th>
                        <th>交易/胜率</th>
                        <th>样本外</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {compareResult.series.map((row, idx) => (
                        <tr key={`${row.label}-${idx}`}>
                          <td>
                            <strong>{row.label}</strong>
                          </td>
                          <td className={`tabular ${toneClass(row.total_return_pct)}`}>
                            {fmtPct(row.total_return_pct, 1)}
                          </td>
                          <td className={`tabular ${toneClass(row.cagr_pct)}`}>
                            {fmtPct(row.cagr_pct, 1)}
                          </td>
                          <td className="tabular tone-text-danger">
                            {fmtPct(row.max_drawdown_pct, 1, false)}
                          </td>
                          <td className="tabular">{fmtNum(row.sharpe, 2)}</td>
                          <td className="tabular">
                            {row.trade_count} 笔 / {fmtPct(row.win_rate_pct, 0, false)}
                          </td>
                          <td>
                            <span className={`bt-split-badge tone-${row.split_tone}`}>
                              {row.split_label}
                            </span>
                          </td>
                          <td>
                            <button
                              type="button"
                              className="bt-link-btn"
                              onClick={() => void handleRemovePk(row.orig_index ?? idx)}
                            >
                              移除
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* 核心图表 2：单股 K 线买卖点复盘 */}
            {result.replay && (
              <section className="bt-chart-card">
                <div className="bt-card-bar">
                  <div className="bt-card-title">
                    <CandleIcon size={16} aria-hidden="true" />
                    <h3>单股 K 线买卖复盘</h3>
                    <div className="bt-replay-symbols">
                      {result.items
                        .filter((it) => it.available)
                        .map((it) => (
                          <button
                            key={it.symbol}
                            type="button"
                            disabled={running}
                            className={`bt-chip-btn ${result.replay?.symbol === it.symbol ? "active" : ""}`}
                            onClick={() => handleSwitchReplaySymbol(it.symbol)}
                          >
                            <span translate="no">{it.symbol}</span>
                          </button>
                        ))}
                    </div>
                  </div>
                  <div className="bt-layer-toggles">
                    <button
                      type="button"
                      className={`bt-chip-btn ${showMa ? "active" : ""}`}
                      onClick={() => setShowMa((v) => !v)}
                    >
                      均线
                    </button>
                    <button
                      type="button"
                      className={`bt-chip-btn ${showChannel ? "active" : ""}`}
                      onClick={() => setShowChannel((v) => !v)}
                    >
                      波浪通道
                    </button>
                    <button
                      type="button"
                      className={`bt-chip-btn ${showLevels ? "active" : ""}`}
                      onClick={() => setShowLevels((v) => !v)}
                    >
                      参考点位
                    </button>
                    {onJumpMonitor && (
                      <button
                        type="button"
                        className="bt-link-btn"
                        onClick={() => onJumpMonitor(result.replay!.symbol)}
                      >
                        去看板详查
                      </button>
                    )}
                  </div>
                </div>

                <SignalReplayChart
                  symbol={result.replay.symbol}
                  bars={result.replay.bars}
                  events={result.replay.events}
                  showChannel={showChannel}
                  showLevels={showLevels}
                  showMa={showMa}
                  theme={theme}
                  reverse={reverse}
                  isMobile={isMobile}
                />

                <div className="bt-replay-legend">
                  <span>
                    <i className="bt-dot b" /> B = 次日开盘买入
                  </span>
                  <span>
                    <i className="bt-dot s" /> S = 次日开盘卖出/止盈
                  </span>
                  <span>
                    <i className="bt-dot x" /> X = 触发止损退出（悬浮 K 线查看每笔白话依据）
                  </span>
                  {result.replay.open_position && (
                    <span className="bt-open-pos-tag tabular">
                      期末仍在仓：自 {result.replay.open_position.entry_date} @{" "}
                      {result.replay.open_position.entry_price.toFixed(2)}（浮盈{" "}
                      {fmtPct(result.replay.open_position.unrealized_pnl_pct, 1)}）
                    </span>
                  )}
                </div>
              </section>
            )}

            {/* 二级折叠区：专业量化体检报告 */}
            <details className="bt-pro-details">
              <summary>
                <span className="bt-pro-title">
                  <Layers size={15} aria-hidden="true" />
                  <span>专业量化体检报告（月度热力 / CAPM / PSR / 边际贡献 / 成交明细）</span>
                </span>
                <ChevronDown size={15} aria-hidden="true" />
              </summary>

              <div className="bt-pro-body">
                <div className="bt-seg-tabs" role="tablist" aria-label="专业体检子标签">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={proTab === "metrics"}
                    className={proTab === "metrics" ? "active" : ""}
                    onClick={() => setProTab("metrics")}
                  >
                    风险与统计体检
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={proTab === "monthly"}
                    className={proTab === "monthly" ? "active" : ""}
                    onClick={() => setProTab("monthly")}
                  >
                    月度收益热力
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={proTab === "overlays"}
                    className={proTab === "overlays" ? "active" : ""}
                    onClick={() => setProTab("overlays")}
                  >
                    增强边际贡献 ({result.marginal_overlays.length})
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={proTab === "trades"}
                    className={proTab === "trades" ? "active" : ""}
                    onClick={() => setProTab("trades")}
                  >
                    成交明细 ({result.trades.length})
                  </button>
                </div>

                {proTab === "metrics" && (
                  <div className="bt-pro-grid">
                    <div className="bt-stat-group">
                      <h4>风险与收益效率</h4>
                      <dl className="bt-dl tabular">
                        <div>
                          <dt>年化波动 / 下行波动</dt>
                          <dd>
                            {fmtPct(result.metrics.ann_vol_pct, 1, false)} /{" "}
                            {fmtPct(result.metrics.downside_vol_pct, 1, false)}
                          </dd>
                        </div>
                        <div>
                          <dt>Sharpe / Sortino / Calmar</dt>
                          <dd>
                            {fmtNum(result.metrics.sharpe)} / {fmtNum(result.metrics.sortino)} /{" "}
                            {fmtNum(result.metrics.calmar)}
                          </dd>
                        </div>
                        <div>
                          <dt>日度 95% VaR / CVaR</dt>
                          <dd>
                            {fmtPct(result.metrics.var95_pct, 2, false)} /{" "}
                            {fmtPct(result.metrics.cvar95_pct, 2, false)}
                          </dd>
                        </div>
                        <div>
                          <dt>Sharpe t 统计量 / PSR 置信度</dt>
                          <dd>
                            {fmtNum(result.metrics.sharpe_t_stat)} /{" "}
                            {fmtPct(result.metrics.psr_pct, 1, false)}
                          </dd>
                        </div>
                        <div>
                          <dt>收益偏度 / Profit Factor</dt>
                          <dd>
                            {fmtNum(result.metrics.skew)} /{" "}
                            {fmtNum(result.trade_stats.profit_factor)}
                          </dd>
                        </div>
                      </dl>
                    </div>

                    <div className="bt-stat-group">
                      <h4>相对基准 CAPM 与换手</h4>
                      <dl className="bt-dl tabular">
                        <div>
                          <dt>年化 Alpha / Beta / R²</dt>
                          <dd>
                            {fmtPct(result.metrics.alpha_pct, 2)} / {fmtNum(result.metrics.beta)} /{" "}
                            {fmtNum(result.metrics.r_squared, 3)}
                          </dd>
                        </div>
                        <div>
                          <dt>下行 Beta / 跟踪误差 / IR</dt>
                          <dd>
                            {fmtNum(result.metrics.downside_beta)} /{" "}
                            {fmtPct(result.metrics.tracking_error_pct, 1, false)} /{" "}
                            {fmtNum(result.metrics.info_ratio)}
                          </dd>
                        </div>
                        <div>
                          <dt>上行捕获 / 下行捕获</dt>
                          <dd>
                            {fmtPct(result.metrics.up_capture_pct, 1, false)} /{" "}
                            {fmtPct(result.metrics.down_capture_pct, 1, false)}
                          </dd>
                        </div>
                        <div>
                          <dt>年化换手率 / 单笔期望</dt>
                          <dd>
                            {result.trade_stats.ann_turnover_pct.toFixed(1)}% /{" "}
                            {fmtPct(result.trade_stats.expectancy_pct, 2)}
                          </dd>
                        </div>
                        <div>
                          <dt>样本内 vs 样本外 Sharpe</dt>
                          <dd>
                            {fmtNum(result.split_diagnosis.in_sample?.sharpe)} vs{" "}
                            {fmtNum(result.split_diagnosis.out_sample?.sharpe)}
                          </dd>
                        </div>
                      </dl>
                    </div>

                    {result.robustness.length > 0 && (
                      <div className="bt-stat-group bt-stat-span">
                        <h4>关键参数 ±20% 稳健性体检（检验是否对参数过度敏感）</h4>
                        <div className="bt-table-wrap">
                          <table className="bt-table">
                            <thead>
                              <tr>
                                <th>偏移</th>
                                <th>参数值</th>
                                <th>年化 CAGR</th>
                                <th>最大回撤</th>
                                <th>Sharpe</th>
                              </tr>
                            </thead>
                            <tbody>
                              {result.robustness.map((r) => (
                                <tr key={r.shift}>
                                  <td>
                                    <strong>{r.shift}</strong>
                                  </td>
                                  <td className="tabular">{r.value}</td>
                                  <td className={`tabular ${toneClass(r.cagr_pct)}`}>
                                    {fmtPct(r.cagr_pct, 1)}
                                  </td>
                                  <td className="tabular tone-text-danger">
                                    {fmtPct(r.max_drawdown_pct, 1, false)}
                                  </td>
                                  <td className="tabular">{fmtNum(r.sharpe)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {proTab === "monthly" && (
                  <div className="bt-table-wrap">
                    <table className="bt-table bt-monthly-table">
                      <thead>
                        <tr>
                          <th>年份</th>
                          {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((m) => (
                            <th key={m}>{m}月</th>
                          ))}
                          <th>全年</th>
                        </tr>
                      </thead>
                      <tbody>
                        {result.monthly_matrix.map((row) => (
                          <tr key={row.year}>
                            <td>
                              <strong>{row.year}</strong>
                            </td>
                            {row.months.map((val, idx) => (
                              <td
                                key={idx}
                                className={`tabular bt-heat-cell ${val == null ? "" : val > 0 ? "pos" : val < 0 ? "neg" : ""}`}
                              >
                                {val == null ? "—" : `${val > 0 ? "+" : ""}${val.toFixed(1)}%`}
                              </td>
                            ))}
                            <td className={`tabular ${toneClass(row.ytd_pct)}`}>
                              <strong>{fmtPct(row.ytd_pct, 1)}</strong>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {proTab === "overlays" && (
                  <div>
                    {result.marginal_overlays.length === 0 ? (
                      <p className="bt-muted-note">
                        当前未开启任何学术或宏观增强开关。在左侧「高级参数、成本与增强开关」中勾选任意项并重新运行，即可对照查看每项增强在样本内外的真实边际贡献。
                      </p>
                    ) : (
                      <div className="bt-table-wrap">
                        <table className="bt-table">
                          <thead>
                            <tr>
                              <th>增强项</th>
                              <th>分类</th>
                              <th>Δ年化 CAGR</th>
                              <th>Δ最大回撤</th>
                              <th>ΔSharpe</th>
                              <th>样本内 ΔSR</th>
                              <th>样本外 ΔSR</th>
                              <th>Δ年化换手</th>
                            </tr>
                          </thead>
                          <tbody>
                            {result.marginal_overlays.map((row) => (
                              <tr key={row.key}>
                                <td>
                                  <strong>{row.label}</strong>
                                </td>
                                <td>{row.group}</td>
                                <td className={`tabular ${toneClass(row.delta_cagr_pct)}`}>
                                  {fmtPct(row.delta_cagr_pct, 2)}
                                </td>
                                <td className={`tabular ${toneClass(row.delta_max_dd_pct)}`}>
                                  {fmtPct(row.delta_max_dd_pct, 2)}
                                </td>
                                <td className={`tabular ${toneClass(row.delta_sharpe)}`}>
                                  {row.delta_sharpe != null
                                    ? `${row.delta_sharpe > 0 ? "+" : ""}${row.delta_sharpe.toFixed(2)}`
                                    : "—"}
                                </td>
                                <td className={`tabular ${toneClass(row.in_sample_delta_sharpe)}`}>
                                  {row.in_sample_delta_sharpe != null
                                    ? `${row.in_sample_delta_sharpe > 0 ? "+" : ""}${row.in_sample_delta_sharpe.toFixed(2)}`
                                    : "—"}
                                </td>
                                <td className={`tabular ${toneClass(row.out_sample_delta_sharpe)}`}>
                                  {row.out_sample_delta_sharpe != null
                                    ? `${row.out_sample_delta_sharpe > 0 ? "+" : ""}${row.out_sample_delta_sharpe.toFixed(2)}`
                                    : "—"}
                                </td>
                                <td className="tabular">
                                  {row.delta_turnover_pct != null
                                    ? `${row.delta_turnover_pct > 0 ? "+" : ""}${row.delta_turnover_pct.toFixed(1)}%`
                                    : "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {result.macro_vintage_note && (
                      <p className="bt-muted-note">{result.macro_vintage_note}</p>
                    )}
                  </div>
                )}

                {proTab === "trades" && (
                  <div className="bt-table-wrap">
                    {result.trades.length === 0 ? (
                      <p className="bt-muted-note">
                        当前区间内暂无已平仓交易记录（可能全程持仓未触发退出，或策略未触发入场条件）。
                      </p>
                    ) : (
                      <table className="bt-table">
                        <thead>
                          <tr>
                            <th>标的</th>
                            <th>买入日 / 开盘价</th>
                            <th>退出日 / 开盘价</th>
                            <th>持有</th>
                            <th>净盈亏</th>
                            <th>触发原因</th>
                          </tr>
                        </thead>
                        <tbody>
                          {result.trades
                            .slice()
                            .reverse()
                            .map((tr, idx) => (
                              <tr key={`${tr.symbol}-${tr.entry_date}-${idx}`}>
                                <td translate="no">
                                  <strong>{tr.symbol}</strong>
                                </td>
                                <td className="tabular">
                                  {tr.entry_date} · {tr.entry_price.toFixed(2)}
                                </td>
                                <td className="tabular">
                                  {tr.exit_date} · {tr.exit_price.toFixed(2)}{" "}
                                  <span className={`bt-kind-tag ${tr.exit_kind === "X" ? "x" : "s"}`}>
                                    {tr.exit_kind === "X" ? "止损" : "卖出"}
                                  </span>
                                </td>
                                <td className="tabular">{tr.hold_days} 天</td>
                                <td className={`tabular ${toneClass(tr.pnl_pct)}`}>
                                  <strong>{fmtPct(tr.pnl_pct, 2)}</strong>
                                </td>
                                <td className="bt-reason-cell">
                                  <div>买：{tr.entry_reason}</div>
                                  <div>出：{tr.exit_reason}</div>
                                </td>
                              </tr>
                            ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                )}
              </div>
            </details>

            {/* 底部常驻透明边界声明 */}
            <footer className="bt-disclaimer">{result.disclaimer}</footer>
          </>
        )}
      </section>
    </div>
  );
}
