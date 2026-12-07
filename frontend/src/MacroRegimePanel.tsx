import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Compass,
  Layers,
  LayoutGrid,
  ShieldAlert,
  Waves,
  X,
} from "lucide-react";
import {
  fmt,
  ticker,
  type MacroPillar,
  type MacroRegime,
  type MacroSectorItem,
  type PortfolioRisk,
  type Stock,
} from "./types";

type ModalTab = "overview" | "sectors" | "cross_asset" | "methodology";
type SectorPeriod = "1d" | "5d" | "20d" | "60d";
type HeatmapScope = "market" | "watchlist";

function heatTierClass(val: number | null): string {
  if (val == null || !Number.isFinite(val)) return "heat-muted";
  if (val >= 4) return "heat-pos-3";
  if (val >= 1.5) return "heat-pos-2";
  if (val > 0.15) return "heat-pos-1";
  if (val <= -4) return "heat-neg-3";
  if (val <= -1.5) return "heat-neg-2";
  if (val < -0.15) return "heat-neg-1";
  return "heat-flat";
}

function periodReturn(item: MacroSectorItem, period: SectorPeriod): number | null {
  if (period === "1d") return item.ret_1d_pct;
  if (period === "5d") return item.ret_5d_pct;
  if (period === "60d") return item.ret_60d_pct;
  return item.ret_20d_pct;
}

/** 板块热力与风格轮动分页：全市场 11 大 GICS 行业 + 自选聚合对照 */
function SectorHeatmapView({
  macro,
  stocks,
}: {
  macro: MacroRegime | undefined;
  stocks: Stock[];
}) {
  const [period, setPeriod] = useState<SectorPeriod>("20d");
  const [scope, setScope] = useState<HeatmapScope>("market");
  const sectors = macro?.sectors;
  const breadth = sectors?.breadth;
  const style = sectors?.style;

  const sortedMarketItems = useMemo(() => {
    const list = [...(sectors?.items ?? [])];
    list.sort((a, b) => {
      const va = periodReturn(a, period) ?? Number.NEGATIVE_INFINITY;
      const vb = periodReturn(b, period) ?? Number.NEGATIVE_INFINITY;
      return vb - va;
    });
    return list;
  }, [sectors, period]);

  const watchlistTiles = useMemo(() => {
    return [...stocks]
      .filter((s) => s.change_percent != null)
      .sort((a, b) => (b.change_percent ?? -999) - (a.change_percent ?? -999))
      .slice(0, 24);
  }, [stocks]);

  return (
    <div className="sector-tab-wrap">
      <div className="sector-summary-grid">
        <section className="mr-hero-card sector-kpi-card">
          <div className="mr-hero-card-head">
            <h3>11 大 GICS 板块上涨广度</h3>
            <span
              className={`verdict-chip tone-${
                !breadth?.ma50_ready_count
                  ? "muted"
                  : breadth.narrow_leadership
                    ? "warning"
                    : (breadth.above_ma50_pct ?? 0) >= 60
                      ? "positive"
                      : "neutral"
              }`}
            >
              {!breadth?.ma50_ready_count
                ? "待补齐"
                : breadth.narrow_leadership
                  ? "窄幅抱团背离"
                  : (breadth.above_ma50_pct ?? 0) >= 60
                    ? "广度健康"
                    : "中性分化"}
            </span>
          </div>
          <div className="sector-kpi-metrics">
            <div>
              <small>站上 MA50</small>
              <strong>
                {breadth?.ma50_ready_count
                  ? `${breadth.above_ma50_count}/${breadth.ma50_ready_count}`
                  : "—"}
              </strong>
            </div>
            <div>
              <small>站上 MA200</small>
              <strong>
                {breadth?.ma200_ready_count
                  ? `${breadth.above_ma200_count}/${breadth.ma200_ready_count}`
                  : "—"}
              </strong>
            </div>
            <div>
              <small>20日跑赢 SPY</small>
              <strong>
                {breadth?.available_core_count
                  ? `${breadth.beat_spy_20d_count}/${breadth.total_core_count}`
                  : "—"}
              </strong>
            </div>
          </div>
          <p className="sector-kpi-note">
            {sectors?.summary ??
              "独立拉取标普 11 大一级行业 ETF 与半导体前瞻，客观反映市场广度与轮动。"}
          </p>
        </section>

        <section className="mr-hero-card sector-kpi-card">
          <div className="mr-hero-card-head">
            <h3>进攻 vs 防御风格轮动</h3>
            <span className={`verdict-chip tone-${style?.tone ?? "muted"}`}>
              {style?.label ?? "待补齐"}
            </span>
          </div>
          <div className="sector-kpi-metrics">
            <div>
              <small>XLY / XLP（20日）</small>
              <strong
                className={
                  style?.xly_xlp_20d_pct == null
                    ? ""
                    : style.xly_xlp_20d_pct >= 0
                      ? "quote-up"
                      : "quote-down"
                }
              >
                {style?.xly_xlp_20d_pct != null
                  ? `${style.xly_xlp_20d_pct >= 0 ? "+" : ""}${fmt(style.xly_xlp_20d_pct, 1)}%`
                  : "—"}
              </strong>
            </div>
            <div>
              <small>XLK / XLU（20日）</small>
              <strong
                className={
                  style?.xlk_xlu_20d_pct == null
                    ? ""
                    : style.xlk_xlu_20d_pct >= 0
                      ? "quote-up"
                      : "quote-down"
                }
              >
                {style?.xlk_xlu_20d_pct != null
                  ? `${style.xlk_xlu_20d_pct >= 0 ? "+" : ""}${fmt(style.xlk_xlu_20d_pct, 1)}%`
                  : "—"}
              </strong>
            </div>
            <div>
              <small>HYG / IEF（13周）</small>
              <strong
                className={
                  style?.hyg_ief_63d_pct == null
                    ? ""
                    : style.hyg_ief_63d_pct >= 0
                      ? "quote-up"
                      : "quote-down"
                }
              >
                {style?.hyg_ief_63d_pct != null
                  ? `${style.hyg_ief_63d_pct >= 0 ? "+" : ""}${fmt(style.hyg_ief_63d_pct, 1)}%`
                  : "—"}
              </strong>
            </div>
          </div>
          <p className="sector-kpi-note">
            可选/必选消费（XLY/XLP）与科技/公用事业（XLK/XLU）同步走强指向风险偏好进攻扩散；同步转弱提示资金退守防御板块。
          </p>
        </section>
      </div>

      <div className="sector-controls">
        <div className="sector-seg" role="group" aria-label="热力图范围">
          <button
            type="button"
            className={scope === "market" ? "active" : ""}
            onClick={() => setScope("market")}
          >
            全市场 11 大板块
          </button>
          <button
            type="button"
            className={scope === "watchlist" ? "active" : ""}
            onClick={() => setScope("watchlist")}
          >
            我的自选聚合（当日）
          </button>
        </div>

        {scope === "market" && (
          <div className="sector-seg" role="group" aria-label="板块统计周期">
            {(
              [
                ["1d", "1日"],
                ["5d", "5日"],
                ["20d", "20日"],
                ["60d", "60日"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={period === id ? "active" : ""}
                onClick={() => setPeriod(id)}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      {scope === "market" ? (
        <>
          <div className="sector-heat-grid" role="list" aria-label="美股全市场板块热力图">
            {sortedMarketItems.map((item) => {
              const ret = periodReturn(item, period);
              const rs = period === "60d" ? item.rs_60d_pct : item.rs_20d_pct;
              return (
                <article
                  key={item.symbol}
                  role="listitem"
                  className={`heat-tile ${heatTierClass(ret)} ${!item.core ? "heat-tile-aux" : ""}`}
                  title={`${item.name}（${item.ticker}）· ${item.group_label} · ${item.trend_state}${item.as_of ? ` · 截至 ${item.as_of}` : ""}`}
                >
                  <div className="heat-tile-top">
                    <span className="heat-tile-name">{item.name}</span>
                    <span className="heat-tile-group">{item.group_label}</span>
                  </div>
                  <strong className="heat-tile-val">
                    {ret != null ? `${ret >= 0 ? "+" : ""}${fmt(ret, 2)}%` : "待补齐"}
                  </strong>
                  <div className="heat-tile-foot">
                    <span>{item.ticker}</span>
                    <span>
                      {rs != null
                        ? `RS ${rs >= 0 ? "+" : ""}${fmt(rs, 1)}%`
                        : item.trend_state}
                    </span>
                  </div>
                </article>
              );
            })}
          </div>
          <p className="sector-scope-foot">
            口径说明：独立缓存全市场 11 只标普一级行业 ETF（另附 SOXX 半导体作为景气前瞻，不重复计入 11 板块广度），绝不拿用户自选池冒充全市场走势。
          </p>
        </>
      ) : (
        <>
          {watchlistTiles.length > 0 ? (
            <div className="sector-heat-grid" role="list" aria-label="我的自选股当日热力图">
              {watchlistTiles.map((s) => (
                <article
                  key={s.symbol}
                  role="listitem"
                  className={`heat-tile ${heatTierClass(s.change_percent)}`}
                  title={`${s.name || ticker(s.symbol)}（${s.symbol}）· ${s.market.name}`}
                >
                  <div className="heat-tile-top">
                    <span className="heat-tile-name">{ticker(s.symbol)}</span>
                    <span className="heat-tile-group">{s.market.name}</span>
                  </div>
                  <strong className="heat-tile-val">
                    {s.change_percent != null
                      ? `${s.change_percent >= 0 ? "+" : ""}${fmt(s.change_percent, 2)}%`
                      : "—"}
                  </strong>
                  <div className="heat-tile-foot">
                    <span className="heat-tile-subname">{s.name || "观察标的"}</span>
                    <span>{s.verdict?.action ?? ""}</span>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <p className="muted">当前自选列表尚无有效当日涨跌幅数据。</p>
          )}
          <p className="sector-scope-foot">
            诚实边界：此处仅聚合你当前看板中的自选/持仓标的当日涨跌（存在选择偏差），不作为全市场广度判定依据。
          </p>
        </>
      )}
    </div>
  );
}

function signedPct(val: number | null | undefined, digits = 1): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return `${val >= 0 ? "+" : ""}${fmt(val, digits)}%`;
}

function pctToneClass(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return "";
  if (val > 0) return "quote-up";
  if (val < 0) return "quote-down";
  return "";
}

/** 跨资产黑天鹅冲击诊断、吸收率、大类叙事锚与组合隐形同源风险页 */
function CrossAssetView({
  macro,
  portfolioRisk,
  onSelectSymbol,
}: {
  macro: MacroRegime | undefined;
  portfolioRisk?: PortfolioRisk;
  onSelectSymbol?: (symbol: string) => void;
}) {
  const ca = macro?.cross_asset;
  const shock = ca?.shock;
  const absorption = ca?.absorption;
  const vixTerm = macro?.vix_term;
  const items = ca?.items ?? [];
  const correlations = ca?.correlations ?? [];
  const anchors = ca?.anchors;
  const ar20Pct =
    absorption?.ratio_20d != null ? Math.round(absorption.ratio_20d * 1000) / 10 : null;
  const ar60Pct =
    absorption?.ratio_60d != null ? Math.round(absorption.ratio_60d * 1000) / 10 : null;
  const arDeltaPp =
    absorption?.delta != null ? Math.round(absorption.delta * 1000) / 10 : null;
  const vixTone = !vixTerm || vixTerm.state === "unavailable"
    ? "muted"
    : vixTerm.inverted
      ? "danger"
      : vixTerm.state === "flat"
        ? "warning"
        : "positive";

  return (
    <div className="ca-tab-wrap">
      <div className="ca-hero-grid">
        {/* 左卡：跨资产黑天鹅冲击定性 */}
        <section className={`mr-hero-card ca-shock-card tone-${shock?.tone ?? "muted"}`}>
          <div className="mr-hero-card-head">
            <h3>
              <Waves size={15} />
              跨资产黑天鹅冲击诊断
            </h3>
            <span className={`verdict-chip tone-${shock?.tone ?? "muted"}`}>
              {shock?.label ?? "基准待补齐"}
            </span>
          </div>
          <p className="ca-shock-summary">
            {shock?.summary ??
              "正在同步 SPY / SOXX / IBIT / GLD / TLT / HYG 独立基准日线，完成后自动诊断跨资产冲击类型。"}
          </p>
          {shock?.action_hint && (
            <div className={`ca-action-hint tone-${shock.tone}`}>
              <b>纪律建议：</b>
              <span>{shock.action_hint}</span>
            </div>
          )}
          {shock?.triggers && shock.triggers.length > 0 && (
            <ul className="ca-trigger-list">
              {shock.triggers.map((item, idx) => (
                <li key={idx}>
                  <AlertTriangle size={13} />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* 右卡：系统脆弱度（吸收率）与 VIX / VIX3M 期限结构 */}
        <section className="mr-hero-card ca-stress-card">
          <div className="mr-hero-card-head">
            <h3>
              <ShieldAlert size={15} />
              系统脆弱度与波动期限
            </h3>
            <span
              className={`verdict-chip tone-${
                absorption?.fragile
                  ? "danger"
                  : absorption?.ratio_20d != null
                    ? "positive"
                    : "muted"
              }`}
            >
              {absorption?.label ?? "待补齐"}
            </span>
          </div>

          <div className="ca-ar-block">
            <div className="ca-ar-head">
              <span>跨资产 20 日吸收率（Absorption Ratio）</span>
              <strong className={absorption?.fragile ? "danger-text" : ""}>
                {ar20Pct != null ? `${fmt(ar20Pct, 1)}%` : "—"}
              </strong>
            </div>
            <div className="ca-ar-track" aria-hidden="true">
              <div
                className={`ca-ar-fill ${absorption?.fragile ? "fragile" : ""}`}
                style={{
                  width: `${Math.max(4, Math.min(100, ar20Pct ?? 0))}%`,
                }}
              />
            </div>
            <div className="ca-ar-sub">
              <span>60日基线：{ar60Pct != null ? `${fmt(ar60Pct, 1)}%` : "—"}</span>
              <span>
                差值 Δ：
                {arDeltaPp != null
                  ? `${arDeltaPp >= 0 ? "+" : ""}${fmt(arDeltaPp, 1)}pp`
                  : "—"}
              </span>
            </div>
          </div>

          <div className="ca-vix-block">
            <div className="ca-vix-head">
              <span>期权波动期限（VIX / VIX3M）</span>
              <span className={`verdict-chip tone-${vixTone}`}>
                {vixTerm?.label ?? "待补齐"}
              </span>
            </div>
            <div className="ca-vix-metrics">
              <div>
                <small>VIX（1M）</small>
                <strong>{vixTerm?.vix != null ? fmt(vixTerm.vix, 1) : "—"}</strong>
              </div>
              <div>
                <small>VIX3M（3M）</small>
                <strong>{vixTerm?.vix3m != null ? fmt(vixTerm.vix3m, 1) : "—"}</strong>
              </div>
              <div>
                <small>期限比值</small>
                <strong
                  className={
                    vixTerm?.inverted
                      ? "danger-text"
                      : vixTerm?.state === "flat"
                        ? "amber-text"
                        : ""
                  }
                >
                  {vixTerm?.ratio != null ? `${fmt(vixTerm.ratio, 2)}x` : "—"}
                </strong>
              </div>
            </div>
          </div>
        </section>
      </div>

      {/* 跨资产联动矩阵 */}
      <section className="ca-section-card">
        <div className="mr-hero-card-head">
          <h3>跨资产联动矩阵（股 / AI / 加密 / 黄金 / 长债 / 信用 / 美元）</h3>
          <span className="muted-tag">
            {ca?.as_of ? `截至 ${ca.as_of}` : "同步中"}
          </span>
        </div>
        <div className="ca-table-wrap">
          <table className="ca-matrix-table">
            <thead>
              <tr>
                <th>资产与宏观角色</th>
                <th>1日</th>
                <th>5日</th>
                <th>20日</th>
                <th>60日</th>
                <th>短/长波动 (HV10/60)</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.symbol}>
                  <td>
                    <div className="ca-asset-cell">
                      <b>{item.ticker}</b>
                      <span>{item.name}</span>
                      <small>{item.role_label}</small>
                    </div>
                  </td>
                  <td className={pctToneClass(item.ret_1d_pct)}>
                    {signedPct(item.ret_1d_pct, 2)}
                  </td>
                  <td className={pctToneClass(item.ret_5d_pct)}>
                    {signedPct(item.ret_5d_pct, 1)}
                  </td>
                  <td className={pctToneClass(item.ret_20d_pct)}>
                    {signedPct(item.ret_20d_pct, 1)}
                  </td>
                  <td className={pctToneClass(item.ret_60d_pct)}>
                    {signedPct(item.ret_60d_pct, 1)}
                  </td>
                  <td>
                    {item.vol_accel_ratio != null ? (
                      <span
                        className={`ca-vol-pill ${item.vol_regime_shift ? "shift" : ""}`}
                        title={`HV10 ${fmt(item.hv10_pct, 1)}% / HV60 ${fmt(item.hv60_pct, 1)}%`}
                      >
                        {fmt(item.vol_accel_ratio, 2)}x
                        {item.vol_regime_shift ? " · 跃升" : ""}
                      </span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="sector-scope-foot">
          {ca?.source ?? "独立跨资产基准 ETF 与 FRED 宏观序列缓存，绝不混入用户自选池。"}
        </p>
      </section>

      {/* 关键跨资产滚动相关性突变 */}
      {correlations.length > 0 && (
        <section className="ca-section-card">
          <div className="mr-hero-card-head">
            <h3>跨资产滚动相关性突变（20日 vs 60日）</h3>
            <span className="muted-tag">共同交易日交集 · 零前向填充</span>
          </div>
          <div className="ca-corr-grid">
            {correlations.map((pair) => (
              <article
                key={pair.key}
                className={`ca-corr-card ${pair.spike ? "spike" : ""}`}
              >
                <div className="ca-corr-top">
                  <b>{pair.label}</b>
                  {pair.spike && <span className="verdict-chip tone-danger">骤升共振</span>}
                </div>
                <div className="ca-corr-vals">
                  <span>
                    <small>20日</small>
                    <b>{pair.corr_20d != null ? fmt(pair.corr_20d, 2) : "—"}</b>
                  </span>
                  <span>
                    <small>60日</small>
                    <b>{pair.corr_60d != null ? fmt(pair.corr_60d, 2) : "—"}</b>
                  </span>
                  <span>
                    <small>Δ</small>
                    <b className={pair.spike ? "danger-text" : ""}>
                      {pair.delta != null
                        ? `${pair.delta >= 0 ? "+" : ""}${fmt(pair.delta, 2)}`
                        : "—"}
                    </b>
                  </span>
                </div>
                <p>{pair.hint}</p>
              </article>
            ))}
          </div>
        </section>
      )}

      {/* 三类高波资产专属叙事锚 */}
      {anchors && (
        <section className="ca-section-card">
          <div className="mr-hero-card-head">
            <h3>BTC / AI / 黄金大类专属“叙事锚”</h3>
            <span className="muted-tag">剔除新闻噪音 · 只看定价锚</span>
          </div>
          <div className="ca-anchors-grid">
            {anchors.btc && (
              <article className="ca-anchor-card">
                <h4>{anchors.btc.label}</h4>
                <dl className="ca-anchor-kv">
                  <div>
                    <dt>5日 / 20日</dt>
                    <dd>
                      <span className={pctToneClass(anchors.btc.ret_5d_pct)}>
                        {signedPct(anchors.btc.ret_5d_pct, 1)}
                      </span>
                      {" / "}
                      <span className={pctToneClass(anchors.btc.ret_20d_pct)}>
                        {signedPct(anchors.btc.ret_20d_pct, 1)}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>对 SPY 60日相关</dt>
                    <dd>
                      {anchors.btc.corr_spy_60d != null
                        ? fmt(anchors.btc.corr_spy_60d, 2)
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt>短波加速比 / 净流动性</dt>
                    <dd>
                      {anchors.btc.vol_accel_ratio != null
                        ? `${fmt(anchors.btc.vol_accel_ratio, 2)}x`
                        : "—"}
                      {" · "}
                      {anchors.btc.net_liquidity_dir}
                    </dd>
                  </div>
                </dl>
                <p>{anchors.btc.note}</p>
              </article>
            )}
            {anchors.ai && (
              <article className="ca-anchor-card">
                <h4>{anchors.ai.label}</h4>
                <dl className="ca-anchor-kv">
                  <div>
                    <dt>5日 / 20日</dt>
                    <dd>
                      <span className={pctToneClass(anchors.ai.ret_5d_pct)}>
                        {signedPct(anchors.ai.ret_5d_pct, 1)}
                      </span>
                      {" / "}
                      <span className={pctToneClass(anchors.ai.ret_20d_pct)}>
                        {signedPct(anchors.ai.ret_20d_pct, 1)}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>SOXX/SPY 20日相对强弱</dt>
                    <dd className={pctToneClass(anchors.ai.rs_vs_spy_20d_pct)}>
                      {signedPct(anchors.ai.rs_vs_spy_20d_pct, 1)}
                    </dd>
                  </div>
                  <div>
                    <dt>10Y TIPS 实际利率 21日</dt>
                    <dd>
                      {anchors.ai.real_rate_21d_bp != null
                        ? `${anchors.ai.real_rate_21d_bp >= 0 ? "+" : ""}${fmt(anchors.ai.real_rate_21d_bp, 0)}bp`
                        : "—"}
                    </dd>
                  </div>
                </dl>
                <p>{anchors.ai.note}</p>
              </article>
            )}
            {anchors.gold && (
              <article className="ca-anchor-card">
                <h4>{anchors.gold.label}</h4>
                <dl className="ca-anchor-kv">
                  <div>
                    <dt>金股比 / 金铜比 (20日)</dt>
                    <dd>
                      <span className={pctToneClass(anchors.gold.gld_spy_20d_pct)}>
                        {signedPct(anchors.gold.gld_spy_20d_pct, 1)}
                      </span>
                      {" / "}
                      <span className={pctToneClass(anchors.gold.gld_copx_20d_pct)}>
                        {signedPct(anchors.gold.gld_copx_20d_pct, 1)}
                      </span>
                    </dd>
                  </div>
                  <div>
                    <dt>实际利率背离诊断</dt>
                    <dd className="ca-gold-state">{anchors.gold.real_rate_linkage}</dd>
                  </div>
                </dl>
                <p>{anchors.gold.note}</p>
              </article>
            )}
          </div>
        </section>
      )}

      {/* 组合隐形同源风险（去伪分散） */}
      <section className="ca-section-card">
        <div className="mr-hero-card-head">
          <h3>
            <Layers size={15} />
            组合隐形同源风险（去伪分散 · 零股数成本输入）
          </h3>
          <span className={`verdict-chip tone-${portfolioRisk?.tone ?? "muted"}`}>
            {portfolioRisk?.label ?? "样本待补齐"}
          </span>
        </div>

        <div className="ca-port-kpis">
          <div>
            <small>纳入观察标的</small>
            <strong>
              {portfolioRisk?.available ? `${portfolioRisk.symbol_count} 只` : "—"}
            </strong>
          </div>
          <div>
            <small>有效独立风险因子</small>
            <strong
              className={
                portfolioRisk?.level === "high"
                  ? "danger-text"
                  : portfolioRisk?.level === "elevated"
                    ? "amber-text"
                    : ""
              }
            >
              {portfolioRisk?.effective_factors != null
                ? `${fmt(portfolioRisk.effective_factors, 1)} 个`
                : "—"}
            </strong>
          </div>
          <div>
            <small>60日平均相关性</small>
            <strong>
              {portfolioRisk?.avg_pair_corr != null
                ? fmt(portfolioRisk.avg_pair_corr, 2)
                : "—"}
            </strong>
          </div>
          <div>
            <small>最高两两相关</small>
            <strong>
              {portfolioRisk?.max_pair_corr != null
                ? fmt(portfolioRisk.max_pair_corr, 2)
                : "—"}
            </strong>
          </div>
        </div>

        <p className="ca-port-summary">
          {portfolioRisk?.summary ??
            "基于看板内标的近 60 个交易日前复权收益率相关性矩阵计算，避免持仓看似分散实则暴露在同一流动性/算力因子。"}
        </p>

        {portfolioRisk?.available && portfolioRisk.clusters.length > 0 && (
          <div className="ca-cluster-list" aria-label="高相关同源聚簇配对">
            {portfolioRisk.clusters.map((pair) => (
              <div
                key={`${pair.symbol_a}-${pair.symbol_b}`}
                className="ca-cluster-item"
              >
                <div className="ca-cluster-pair">
                  {onSelectSymbol ? (
                    <>
                      <button
                        type="button"
                        className="ca-sym-btn"
                        onClick={() => onSelectSymbol(pair.symbol_a)}
                        title={`切换查看 ${pair.name_a}（${pair.symbol_a}）`}
                      >
                        {ticker(pair.symbol_a)}
                      </button>
                      <span className="muted">↔</span>
                      <button
                        type="button"
                        className="ca-sym-btn"
                        onClick={() => onSelectSymbol(pair.symbol_b)}
                        title={`切换查看 ${pair.name_b}（${pair.symbol_b}）`}
                      >
                        {ticker(pair.symbol_b)}
                      </button>
                    </>
                  ) : (
                    <b>
                      {ticker(pair.symbol_a)} ↔ {ticker(pair.symbol_b)}
                    </b>
                  )}
                </div>
                <span className="ca-cluster-corr">r = {fmt(pair.corr, 2)}</span>
              </div>
            ))}
          </div>
        )}

        {portfolioRisk?.available && portfolioRisk.clusters.length === 0 && (
          <p className="sector-scope-foot">
            近 {portfolioRisk.window_days} 个交易日内未检出相关系数 ≥ 0.72 的高度同源聚簇配对。
          </p>
        )}
      </section>
    </div>
  );
}

const QUADRANT_SHORT: Record<string, string> = {
  tailwind: "顺风",
  divergence: "背离",
  repair: "修复",
  headwind: "逆风",
  unavailable: "待补齐",
};

const QUADRANT_CELLS: {
  code: string;
  title: string;
  axis: string;
  hint: string;
  tone: string;
}[] = [
  {
    code: "repair",
    title: "修复 · 观察见底",
    axis: "流动性平稳/宽松 × 指数承压",
    hint: "宏观未恶化但大盘弱势，耐心等待右侧企稳",
    tone: "neutral",
  },
  {
    code: "tailwind",
    title: "顺风",
    axis: "流动性平稳/宽松 × 指数多头",
    hint: "环境友好，按个股计划与纪律正常跟踪",
    tone: "positive",
  },
  {
    code: "headwind",
    title: "逆风",
    axis: "流动性偏紧 × 指数承压",
    hint: "下行尾部风险偏高，严守仓位与止损纪律",
    tone: "danger",
  },
  {
    code: "divergence",
    title: "背离 · 警惕见顶",
    axis: "流动性偏紧 × 指数多头",
    hint: "指数强但水位转紧，警惕高位背离与追高",
    tone: "warning",
  },
];

const LIGHT_TONE: Record<string, string> = {
  green: "positive",
  yellow: "warning",
  red: "danger",
  unavailable: "muted",
};

const PILLAR_NUM = ["①", "②", "③", "④", "⑤", "⑥"];

/** 顶栏紧凑「市场大势」触发胶囊：不占用 K 线纵向高度，点击展开全景弹窗 */
export function MacroRegimeTrigger({
  macro,
  open,
  onOpen,
}: {
  macro: MacroRegime | undefined;
  open: boolean;
  onOpen: () => void;
}) {
  const q = macro?.quadrant;
  const rg = macro?.risk_gauge;
  const vixInv = Boolean(macro?.vix_term?.inverted);
  const shockCode = macro?.cross_asset?.shock?.code ?? "";
  const shockLabel = macro?.cross_asset?.shock?.label ?? "";
  const isCrisis = shockCode === "liquidity_crunch" || vixInv;
  const tone = isCrisis ? "danger" : (q?.tone ?? "muted");
  const shortLabel = QUADRANT_SHORT[q?.code ?? "unavailable"] ?? "待补齐";
  const redCount = rg?.red_count ?? 0;
  const totalCount = rg?.total_count ?? 6;
  const redBadgeTone =
    !macro?.available
      ? "muted"
      : isCrisis || redCount >= 3
        ? "danger"
        : redCount >= 1
          ? "warning"
          : "positive";

  return (
    <button
      type="button"
      className={`macro-regime-trigger tone-${tone} ${open ? "active" : ""}`}
      onClick={onOpen}
      aria-expanded={open}
      aria-label="打开市场大势与宏观流动性全景面板"
      title={
        q
          ? `市场大势：${q.label}（${q.liquidity_label} × ${q.trend_label}）· 红灯 ${redCount}/${totalCount}${
              shockLabel && shockCode !== "calm" && shockCode !== "unavailable"
                ? ` · 跨资产：${shockLabel}`
                : ""
            }${vixInv ? " · VIX 期限倒挂" : ""} · 点击展开全景面板`
          : "点击查看市场大势与宏观流动性全景面板"
      }
    >
      <span className={`mr-dot tone-${tone}`} />
      <span className="mr-trigger-name">大势·{shortLabel}</span>
      <span className={`mr-red-pill tone-${redBadgeTone}`}>
        {!macro?.available
          ? "同步中"
          : shockCode === "liquidity_crunch"
            ? "挤兑警戒"
            : vixInv
              ? "VIX倒挂"
              : `红灯 ${redCount}/${totalCount}`}
      </span>
    </button>
  );
}

/** 六分项单卡 */
function PillarCard({ pillar }: { pillar: MacroPillar }) {
  const tone = LIGHT_TONE[pillar.light] ?? "muted";
  const badgeNo = PILLAR_NUM[(pillar.index ?? 1) - 1] ?? `${pillar.index}`;
  const pct = pillar.percentile_10y;

  return (
    <article className={`mr-pillar-card tone-${tone}`}>
      <div className="mr-pillar-head">
        <div className="mr-pillar-title">
          <span className="mr-pillar-num">{badgeNo}</span>
          <h4>{pillar.label}</h4>
        </div>
        <span className={`verdict-chip tone-${tone}`}>
          {pillar.light_label}
        </span>
      </div>

      <div className="mr-pillar-metric-row">
        <strong className="mr-pillar-primary">{pillar.primary_metric}</strong>
        <span className="mr-pillar-chg">{pillar.change_13w_text}</span>
      </div>

      <div className="mr-pct-row">
        <span className="mr-pct-label">10年因果分位</span>
        {pct != null ? (
          <>
            <div className="mr-pct-track" aria-hidden="true">
              <div
                className={`mr-pct-fill tone-${tone}`}
                style={{ width: `${Math.max(2, Math.min(100, pct))}%` }}
              />
            </div>
            <b className="mr-pct-val">{fmt(pct, 1)}%</b>
          </>
        ) : (
          <span className="mr-pct-empty">样本不足或待补齐</span>
        )}
      </div>

      <p className="mr-pillar-summary">{pillar.summary}</p>

      {pillar.details?.length > 0 && (
        <dl className="mr-pillar-kv">
          {pillar.details.map((row) => (
            <div key={row.label}>
              <dt>{row.label}</dt>
              <dd>{row.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="mr-pillar-foot">
        <span>
          {pillar.source}
          {pillar.as_of ? ` · 观测 ${pillar.as_of}` : ""}
          {pillar.as_of && !pillar.fresh ? "（已滞后）" : ""}
        </span>
      </div>
      {pillar.caveat && <p className="mr-pillar-caveat">{pillar.caveat}</p>}
    </article>
  );
}

/** 居中全屏门户弹窗：市场大势四象限 + 下行风险水位 + 六分项指示灯 + 板块热力 + 跨资产黑天鹅诊断 */
export function MacroRegimeModal({
  macro,
  stocks = [],
  portfolioRisk,
  onSelectSymbol,
  onClose,
}: {
  macro: MacroRegime | undefined;
  stocks?: Stock[];
  portfolioRisk?: PortfolioRisk;
  onSelectSymbol?: (symbol: string) => void;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<ModalTab>("overview");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const q = macro?.quadrant;
  const rg = macro?.risk_gauge;
  const pillars = macro?.pillars ?? [];
  const alerts = macro?.alerts ?? [];
  const partialErrCount = Object.keys(macro?.partial_errors ?? {}).length;

  return createPortal(
    <div
      className="modal-shade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        className="small-modal macro-modal"
        role="dialog"
        aria-modal="true"
        aria-label="市场大势与宏观流动性全景"
      >
        <header className="modal-header">
          <div>
            <h2>市场大势与宏观流动性全景</h2>
            <p className="wt-modal-sub">
              来源：{macro?.source ?? "等待同步"} · 最新观测：
              {macro?.as_of ?? "待更新"} · 规则 {macro?.rule_version ?? "macro-1.0.0"}
              {macro?.refresh_failed
                ? " · 最近一次外部宏观拉取失败（沿用本机缓存）"
                : partialErrCount > 0
                  ? ` · ${partialErrCount} 个序列沿用缓存`
                  : ""}
            </p>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="关闭市场大势面板"
          >
            <X size={20} />
          </button>
        </header>

        <div className="wt-modal-tabs" role="tablist" aria-label="市场大势分页">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "overview"}
            className={tab === "overview" ? "active" : ""}
            onClick={() => setTab("overview")}
          >
            <Compass size={14} />
            大势全景与六分项
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "sectors"}
            className={tab === "sectors" ? "active" : ""}
            onClick={() => setTab("sectors")}
          >
            <LayoutGrid size={14} />
            板块热力与轮动
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "cross_asset"}
            className={tab === "cross_asset" ? "active" : ""}
            onClick={() => setTab("cross_asset")}
          >
            <Waves size={14} />
            跨资产冲击与共振
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "methodology"}
            className={tab === "methodology" ? "active" : ""}
            onClick={() => setTab("methodology")}
          >
            <BookOpen size={14} />
            口径与学术依据
          </button>
        </div>

        <div className="macro-modal-body">
          {tab === "sectors" && <SectorHeatmapView macro={macro} stocks={stocks} />}
          {tab === "cross_asset" && (
            <CrossAssetView
              macro={macro}
              portfolioRisk={portfolioRisk}
              onSelectSymbol={onSelectSymbol}
            />
          )}
          {tab === "overview" && (
            <>
              <div className="mr-hero-grid">
                {/* 左侧：流动性方向 × 指数趋势 四象限矩阵 */}
                <section className="mr-hero-card">
                  <div className="mr-hero-card-head">
                    <h3>
                      <Activity size={15} />
                      流动性方向 × 指数趋势四象限
                    </h3>
                    <span className={`verdict-chip tone-${q?.tone ?? "muted"}`}>
                      {q?.label ?? "待补齐"}
                    </span>
                  </div>

                  <div className="mr-quad-matrix" role="grid" aria-label="市场大势四象限">
                    {QUADRANT_CELLS.map((cell) => {
                      const active = q?.code === cell.code;
                      return (
                        <div
                          key={cell.code}
                          className={`mr-quad-cell tone-${cell.tone} ${active ? "active" : ""}`}
                        >
                          <div className="mr-quad-top">
                            <b>{cell.title}</b>
                            {active && <em>当前所处</em>}
                          </div>
                          <small className="mr-quad-axis">{cell.axis}</small>
                          <p>{cell.hint}</p>
                        </div>
                      );
                    })}
                  </div>

                  <p className="mr-hero-desc">
                    {q?.description ??
                      "等待 FRED 宏观数据与基准 ETF 日线同步完成后自动合成四象限。"}
                  </p>
                </section>

                {/* 右侧：下行风险水位（红灯计数 / 6） */}
                <section className="mr-hero-card mr-gauge-card">
                  <div className="mr-hero-card-head">
                    <h3>
                      <ShieldAlert size={15} />
                      下行风险水位
                    </h3>
                    <span className={`verdict-chip tone-${rg?.tone ?? "muted"}`}>
                      {rg?.label ?? "等待数据"}
                    </span>
                  </div>

                  <div className="mr-gauge-score-row">
                    <div className={`mr-gauge-big tone-text-${rg?.tone ?? "muted"}`}>
                      <strong>{rg?.red_count ?? 0}</strong>
                      <span>/ {rg?.total_count ?? 6} 红灯</span>
                    </div>
                    <div className="mr-gauge-counts">
                      <span className="tone-positive">绿灯 {rg?.green_count ?? 0}</span>
                      <span className="tone-warning">黄灯 {rg?.yellow_count ?? 0}</span>
                      <span className="tone-danger">红灯 {rg?.red_count ?? 0}</span>
                    </div>
                  </div>

                  <div className="mr-light-strip" aria-label="六分项红黄绿分布">
                    {pillars.map((p) => (
                      <div
                        key={p.key}
                        className={`mr-light-seg light-${p.light}`}
                        title={`${p.label}：${p.light_label}（${p.primary_metric}）`}
                      >
                        <span>{PILLAR_NUM[(p.index ?? 1) - 1] ?? p.index}</span>
                        <small>{p.label.replace("（NFCI）", "")}</small>
                      </div>
                    ))}
                  </div>

                  <div className="mr-axis-summary">
                    <div>
                      <span>流动性轴（①+②+③）</span>
                      <b>{q?.liquidity_label ?? "待确认"}</b>
                    </div>
                    <div>
                      <span>趋势轴（⑤ SPY/QQQ）</span>
                      <b>{q?.trend_label ?? "待确认"}</b>
                    </div>
                    <div>
                      <span>10Y 实际利率（DFII10）</span>
                      <b>
                        {macro?.real_rate?.ten_year_real != null
                          ? `${fmt(macro.real_rate.ten_year_real, 2)}%`
                          : "—"}
                        {macro?.real_rate?.change_21d_bp != null
                          ? `（21日 ${macro.real_rate.change_21d_bp >= 0 ? "+" : ""}${fmt(macro.real_rate.change_21d_bp, 0)}bp）`
                          : ""}
                      </b>
                    </div>
                  </div>

                  <p className="mr-scope-note">
                    不做 0–100 黑箱大势总分，也不自动覆盖个股评级；红灯越多表示宏观左尾风险越高，应优先严守仓位与止损纪律。
                  </p>
                </section>
              </div>

              {alerts.length > 0 && (
                <div className="mr-alerts-box" role="note" aria-label="宏观联动风险提示">
                  {alerts.map((text, idx) => (
                    <div className="mr-alert-row" key={idx}>
                      <AlertTriangle size={15} />
                      <span>{text}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="mr-pillars-grid">
                {pillars.map((p) => (
                  <PillarCard key={p.key} pillar={p} />
                ))}
              </div>
            </>
          )}

          {tab === "methodology" && (
            <div className="mr-method-wrap">
              <div className="wt-explain-section">
                <h4>一、为什么展示「四象限 + 六分项红灯」而不做 0–100 大势总分？</h4>
                <div className="wt-compare-list">
                  <div className="wt-compare-item">
                    <b>拒绝黑箱加权，只刻画下行风险分布（Growth-at-Risk）</b>
                    <p>
                      Welch &amp; Goyal (2008) 证实单一宏观指标很难稳定跑赢样本外择时；而 Adrian, Boyarchenko &amp; Giannone (2019, AER) 表明，金融条件与信用利差收紧对<strong>市场下行左尾风险（暴跌/深回撤概率）</strong>有显著解释力。因此本面板定位为“风险环境底色”，用 6 个独立指示灯和红灯计数代替黑箱总分。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>严格按真实发布时间对齐 + 因果历史分位</b>
                    <p>
                      所有 FRED 宏观序列均按官方发布时刻截断（如联储 H.4.1 周三数据于周四 16:30 ET 才可见，芝加哥联储 NFCI 周五数据于次周三 09:30 ET 才可见），10 年历史分位仅使用截至当日的历史窗口、缺失值绝不前向填充，杜绝未来函数。
                    </p>
                  </div>
                </div>
              </div>

              <div className="wt-explain-section">
                <h4>二、各分项关键口径与反直觉风险点</h4>
                <div className="wt-compare-list">
                  <div className="wt-compare-item">
                    <b>① 净流动性（WALCL − TGA − ON RRP）与管道压力</b>
                    <p>
                      净流动性属于从业者经验口径（用于衡量美联储扩表/缩表与财政部发债吸水的净效应），必须配合银行准备金（WRESBAL）与货币市场管道利差（<code>SOFR − IORB</code>）交叉验证。当 <code>SOFR &gt; IORB</code> 时意味着隔夜融资成本突破准备金利率，属于最直接的短期资金管道紧绷信号。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>③ 为什么信用利差处于 10 年极低分位（&lt; 10%）反而标黄？</b>
                    <p>
                      Gilchrist &amp; Zakrajšek (2012, AER) 与 López-Salido et al. (2017, QJE) 发现：当信用利差极度压缩至历史 10% 以下时，往往意味着信贷定价过于乐观、风险补偿过薄，随后 1–2 年反而容易出现信用反转与增长放缓，因此低分位提示“过热谨慎”而非标绿。同时因 FRED 的 ICE 高收益 OAS 授权窗口仅近 3 年，10 年分位自动采用 40 年完整的 Moody&apos;s BAA10Y 口径计算。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>④ 10Y−3M 衰退概率与「倒挂解除 ≠ 风险解除」</b>
                    <p>
                      采用纽约联储单变量 Probit 基准模型 Φ(-0.5333 − 0.6330 × (10Y−3M))（Estrella &amp; Mishkin 1998）。历史上衰退往往发生在收益率曲线<strong>结束倒挂并重新陡峭化（降息初期）</strong>的 6 个月内，因此近 6 个月曾倒挂时仍保持黄灯提醒。另引入 10 年期 TIPS 实际利率（DFII10），回应 Asness (2003) 对纯名义 Fed Model 通胀错配的批评。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>⑤ 全市场基准 ETF 广度与 ⑥ VRP 方差溢价</b>
                    <p>
                      绝不用用户自选池冒充全市场广度，而是独立缓存只读基准 ETF：<code>SPY</code>（标普500）、<code>QQQ</code>（纳指100）、<code>RSP/SPY</code>（等权参与度）、<code>IWM/SPY</code>（小盘风险偏好）、<code>HYG/IEF</code>（高收益债/国债偏好）。方差风险溢价 <code>VRP ≈ VIX² − (SPY 20日年化波动)²</code> 转负代表真实波动击穿期权定价（Bollerslev et al. 2009）；若信用利差与高波动同时亮红灯，将触发流动性螺旋警报（Brunnermeier &amp; Pedersen 2009）。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>刻意不纳入的数据：M2 与 FINRA 融资余额</b>
                    <p>
                      美联储 M2 在 2020 年 5 月更改统计定义产生不可比断点，且与美股中短期相关性极弱；FINRA 融资余额滞后近 1 个月发布，属强滞后指标，故二者均不纳入决策底色。
                    </p>
                  </div>
                </div>
              </div>

              <div className="wt-explain-section">
                <h4>三、跨资产黑天鹅冲击、波动状态切换与去伪分散（macro-1.2.0）</h4>
                <div className="wt-compare-list">
                  <div className="wt-compare-item">
                    <b>为什么看跨资产共振与吸收率（Absorption Ratio）而不做新闻情绪黑箱打分？</b>
                    <p>
                      黑天鹅消息往往真假难辨且极易引发追涨杀跌。Kritzman et al. (2011) 提出的<strong>吸收率（Absorption Ratio）</strong>衡量跨大类资产（美股、AI 半导体、比特币、黄金、长债、高收益债）前两大主成分解释的方差占比：吸收率飙升至 ≥ 80% 意味着市场坍缩为同涨同跌的脆弱状态。通过客观比对股/币/金/债的联动指纹，系统可将冲击定性为「全面流动性挤兑」「避险/地缘衰退」「再通胀杀估值」或「局部拥挤踩踏」，而把消息真伪与基本面归因留给用户手动触发官方本地 Agent 复核。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>VIX / VIX3M 期限倒挂与 Yang-Zhang HV10/HV60 状态切换</b>
                    <p>
                      VIX 绝对值往往滞后于暴跌，而当近月期权隐波反超三个月隐波（<code>VIX / VIX3M &gt; 1.0</code> 倒挂）时，代表期权市场已定价迫在眉睫的尾部恐慌。个股与基准层面引入短长波动加速比 <code>HV10 / HV60 ≥ 1.6</code>，联合单日暴跌 <code>≥ 3.0×ATR14</code> 未反包触发「防接飞刀冷静期」（仅封顶评级上限至「持有观察」，不篡改客观评分与参考价位）。
                    </p>
                  </div>
                  <div className="wt-compare-item">
                    <b>组合隐形同源风险（有效独立风险因子 N_eff）</b>
                    <p>
                      仅基于看板内标的近 60 日前复权收益率相关性矩阵特征值分布计算有效独立风险因子数，绝不读取持仓股数、成本或资产金额。若看似分散持有多只 AI、半导体与加密概念股，但有效独立因子不足 3 个，黑天鹅冲击下实际仍暴露在同一流动性风险源。
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        <footer className="modal-footer">
          <span>{macro?.disclaimer ?? "仅作市场整体风险环境参考，不构成投资建议。"}</span>
          <button type="button" className="button primary" onClick={onClose}>
            知道了
          </button>
        </footer>
      </section>
    </div>,
    document.body,
  );
}
