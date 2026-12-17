import { useEffect, useMemo, useRef, useState } from "react";
import { BufferedNumberInput, NumericFieldRegistry } from "./BufferedNumberInput";
import {
  X,
  ShieldCheck,
  Send,
  Settings2,
  KeyRound,
  Bot,
  SlidersHorizontal,
  CheckCircle2,
  ExternalLink,
  LoaderCircle,
  Wifi,
  Smartphone,
  QrCode,
  Copy,
  Database,
  Trash2,
  RefreshCw,
} from "lucide-react";
import { encodeQrMatrix, qrMatrixToSvgPath } from "./qr";
import {
  api,
  time,
  type BacktestCacheStats,
  type HistoryGovernanceStatus,
  type LanStatus,
} from "./types";

type BrokerAuth = {
  method: "oauth" | "apikey" | null;
  pending: boolean;
  message: string;
};

export default function SettingsPanel({
  onClose,
  notify,
  first,
  initialTab = "general",
}: {
  onClose: () => void;
  notify: (s: string) => void;
  first: boolean;
  initialTab?: string;
}) {
  const [data, setData] = useState<any>(null);
  const numRegistryRef = useRef<NumericFieldRegistry>(new NumericFieldRegistry());
  const [tab, setTab] = useState(initialTab);
  const [busy, setBusy] = useState(false);
  const [qqSecret, setQQSecret] = useState("");
  const [brokerPlatform, setBrokerPlatform] = useState<string | null>(null);
  const [method, setMethod] = useState("oauth");
  const [authorizing, setAuthorizing] = useState(false);
  const [authLink, setAuthLink] = useState("");
  const [broker, setBroker] = useState({
    app_key: "",
    app_secret: "",
    access_token: "",
  });
  const [lanBusy, setLanBusy] = useState(false);
  const [lanClock, setLanClock] = useState(() => Date.now());
  const [selectedUrlIdx, setSelectedUrlIdx] = useState(0);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renamingText, setRenamingText] = useState("");
  const [btCache, setBtCache] = useState<BacktestCacheStats | null>(null);
  const [btCacheErr, setBtCacheErr] = useState(false);
  const [btCacheBusy, setBtCacheBusy] = useState(false);
  useEffect(() => {
    api("/settings")
      .then(setData)
      .catch((e) => notify(e.message));
    api<BacktestCacheStats>("/cache/backtest")
      .then((res) => {
        setBtCache(res);
        setBtCacheErr(false);
      })
      .catch(() => setBtCacheErr(true));
  }, []);
  const lanInfo: LanStatus | null = data?.lan ?? null;
  const pairExpiresMs = lanInfo?.pair?.expires_at ? Date.parse(lanInfo.pair.expires_at) : 0;
  const pairRemainingSec = pairExpiresMs > 0 ? Math.max(0, Math.ceil((pairExpiresMs - lanClock) / 1000)) : 0;
  const activePairUrl = useMemo(() => {
    const urls = lanInfo?.pair?.urls ?? [];
    if (!urls.length) return "";
    return urls[Math.min(selectedUrlIdx, urls.length - 1)] ?? urls[0];
  }, [lanInfo?.pair?.urls, selectedUrlIdx]);
  const qrSvg = useMemo(() => {
    if (!activePairUrl || pairRemainingSec <= 0) return null;
    try {
      return qrMatrixToSvgPath(encodeQrMatrix(activePairUrl));
    } catch {
      return null;
    }
  }, [activePairUrl, pairRemainingSec]);

  useEffect(() => {
    if (tab !== "lan" || !pairExpiresMs) return;
    setLanClock(Date.now());
    const id = window.setInterval(() => setLanClock(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [tab, pairExpiresMs]);

  async function refreshLanStatus() {
    const status = await api<LanStatus>("/lan/status");
    setData((old: any) => (old ? { ...old, lan: status } : old));
    return status;
  }

  async function toggleLanEnabled(nextEnabled: boolean) {
    setLanBusy(true);
    try {
      const status = await api<LanStatus>("/lan/enabled", {
        method: "PUT",
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      setData((old: any) =>
        old
          ? {
              ...old,
              lan: status,
              settings: {
                ...old.settings,
                lan: { ...(old.settings.lan ?? {}), enabled: status.enabled },
              },
            }
          : old,
      );
      if (status.listener?.error) {
        notify(status.listener.error);
      } else {
        notify(status.enabled ? "局域网只读看板已启用" : "局域网只读看板已关闭");
      }
    } catch (e: any) {
      notify(e.message);
    } finally {
      setLanBusy(false);
    }
  }

  async function issuePairCode() {
    setLanBusy(true);
    try {
      const status = await api<LanStatus>("/lan/pair-code", { method: "POST" });
      setData((old: any) => (old ? { ...old, lan: status } : old));
      setLanClock(Date.now());
      notify("已生成一次性配对码（3 分钟有效），可用手机扫码或输入配对");
    } catch (e: any) {
      notify(e.message);
    } finally {
      setLanBusy(false);
    }
  }

  async function copyText(text: string, label: string) {
    try {
      await navigator.clipboard.writeText(text);
      notify(`已复制${label}`);
    } catch {
      notify(`复制失败，请手动选中复制${label}`);
    }
  }

  async function revokeDevice(deviceId: string, name: string) {
    setLanBusy(true);
    try {
      const res = await api<{ lan: LanStatus }>(`/lan/devices/${deviceId}`, { method: "DELETE" });
      setData((old: any) => (old ? { ...old, lan: res.lan } : old));
      notify(`已踢出设备「${name}」，其访问令牌立即失效`);
    } catch (e: any) {
      notify(e.message);
    } finally {
      setLanBusy(false);
    }
  }

  async function revokeAllDevices() {
    setLanBusy(true);
    try {
      const res = await api<{ revoked_count: number; lan: LanStatus }>("/lan/devices", { method: "DELETE" });
      setData((old: any) => (old ? { ...old, lan: res.lan } : old));
      notify(res.revoked_count ? `已吊销全部 ${res.revoked_count} 台设备` : "当前无已配对设备");
    } catch (e: any) {
      notify(e.message);
    } finally {
      setLanBusy(false);
    }
  }

  async function saveDeviceName(deviceId: string) {
    const clean = renamingText.trim();
    if (!clean) return;
    setLanBusy(true);
    try {
      const res = await api<{ lan: LanStatus }>(`/lan/devices/${deviceId}`, {
        method: "PATCH",
        body: JSON.stringify({ name: clean }),
      });
      setData((old: any) => (old ? { ...old, lan: res.lan } : old));
      setRenamingId(null);
      notify("设备名称已更新");
    } catch (e: any) {
      notify(e.message);
    } finally {
      setLanBusy(false);
    }
  }
  const auth: BrokerAuth = data?.broker_auth ?? {
    method: data?.credentials?.longport ? "apikey" : null,
    pending: false,
    message: "请重启 SignalDesk 以启用长桥 OAuth 登录。",
  };
  const { pending } = auth;
  useEffect(() => {
    if (!pending) return;
    let disposed = false;
    async function check() {
      try {
        const status = await api<BrokerAuth>("/broker/oauth/status");
        if (disposed) return;
        setData((old: any) => ({ ...old, broker_auth: status }));
        if (!status.pending) setAuthLink("");
      } catch {
        // A later poll can recover from a temporary local connection failure.
      }
    }
    const timer = window.setInterval(check, 2000);
    window.addEventListener("focus", check);
    return () => {
      disposed = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", check);
    };
  }, [pending]);
  async function login() {
    const page = window.open("about:blank", "_blank");
    if (page) page.opener = null;
    setAuthorizing(true);
    try {
      const { url } = await api("/broker/oauth/start", { method: "POST" });
      setAuthLink(url);
      setData((old: any) =>
        old
          ? {
              ...old,
              broker_auth: { ...old.broker_auth, pending: true, message: "" },
            }
          : old,
      );
      if (page && !page.closed) page.location.replace(url);
    } catch (error: any) {
      page?.close();
      notify(error.message);
    } finally {
      setAuthorizing(false);
    }
  }
  const patch = (section: string | null, field: string, value: any) =>
    setData((old: any) => ({
      ...old,
      settings: section
        ? {
            ...old.settings,
            [section]: { ...old.settings[section], [field]: value },
          }
        : { ...old.settings, [field]: value },
    }));
  async function save() {
    const commitRes = numRegistryRef.current.commitAll();
    if (!commitRes.ok) {
      notify(commitRes.firstError || "请先修正无效的数值输入");
      return false;
    }
    setBusy(true);
    try {
      if (qqSecret) {
        await api("/credentials", {
          method: "POST",
          body: JSON.stringify({ service: "qq", app_secret: qqSecret }),
        });
        setQQSecret("");
      }
      if (
        method === "apikey" &&
        (Object.values(broker).some(Boolean) ||
          (brokerPlatform && brokerPlatform !== data.broker_platform))
      ) {
        await api("/credentials", {
          method: "POST",
          body: JSON.stringify({
            service: "longport",
            platform: brokerPlatform ?? data.broker_platform,
            ...broker,
          }),
        });
        setBroker({ app_key: "", app_secret: "", access_token: "" });
        setBrokerPlatform(null);
      }
      const mergedHistory = {
        ...(data.settings.history ?? {}),
        ...(commitRes.values.hot_top_n != null ? { hot_top_n: commitRes.values.hot_top_n } : {}),
        ...(commitRes.values.monthly_new_soft_limit != null
          ? { monthly_new_soft_limit: commitRes.values.monthly_new_soft_limit }
          : {}),
      };
      const mergedRules = {
        ...(data.settings.rules ?? {}),
        ...(commitRes.values.trend_weight != null ? { trend_weight: commitRes.values.trend_weight } : {}),
        ...(commitRes.values.momentum_weight != null ? { momentum_weight: commitRes.values.momentum_weight } : {}),
        ...(commitRes.values.volume_weight != null ? { volume_weight: commitRes.values.volume_weight } : {}),
        ...(commitRes.values.strong_threshold != null ? { strong_threshold: commitRes.values.strong_threshold } : {}),
        ...(commitRes.values.weak_threshold != null ? { weak_threshold: commitRes.values.weak_threshold } : {}),
        ...(commitRes.values.cooldown_minutes != null ? { cooldown_minutes: commitRes.values.cooldown_minutes } : {}),
      };
      const payloadSettings = {
        ...data.settings,
        history: mergedHistory,
        rules: mergedRules,
        agent_api: {
          enabled: data.settings.agent_api?.enabled ?? true,
        },
      };
      const saveRes = await api<{ saved?: boolean; rebuilding?: boolean }>(
        "/settings",
        {
          method: "PUT",
          body: JSON.stringify(payloadSettings),
        },
      );
      notify(
        saveRes?.rebuilding
          ? "设置已保存，正在后台按新规则刷新自选股评分。"
          : "设置已保存。凭据只保存在本机。",
      );
      const refreshed = await api("/settings");
      setData(refreshed);
      return true;
    } catch (e: any) {
      notify(e.message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  const tabs = [
    ["general", "运行方式", Settings2],
    ["lan", "局域网配对", Wifi],
    ["broker", "长桥数据", KeyRound],
    ["history", "历史与额度", Database],
    ["qq", "QQ官方机器人", Send],
    ["agent_api", "Agent 接口", Bot],
    ["rules", "融合规则", SlidersHorizontal],
  ] as const;
  const histStatus: HistoryGovernanceStatus | null = data?.history_status ?? null;
  const histCfg = data?.settings?.history ?? {
    tiered_budget_enabled: true,
    hot_top_n: 25,
    monthly_new_soft_limit: 80,
    freeze_cross_month_cold: true,
    auto_watchlist_groups: [] as string[],
    public_fallback_enabled: true,
    public_macro_benchmarks: true,
    public_asian_history: true,
    public_backtest_history: true,
    us_core_provider: "longport",
  };
  return (
    <div
      className="modal-shade"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        className="settings-modal"
        role="dialog"
        aria-modal="true"
        aria-label="设置与接入"
      >
        <header className="modal-header">
          <div>
            <span className="eyebrow">LOCAL PREFERENCES</span>
            <h2>{first ? "欢迎使用 SignalDesk" : "设置与接入"}</h2>
          </div>
          <button
            className="icon-button"
            onClick={onClose}
            aria-label="关闭设置"
          >
            <X size={20} />
          </button>
        </header>
        <div className="settings-layout">
          <nav>
            {tabs.map(([id, label, Icon]) => (
              <button
                key={id}
                className={tab === id ? "selected" : ""}
                onClick={() => setTab(id)}
              >
                <Icon size={16} />
                {label}
              </button>
            ))}
            <div className="privacy-note">
              <ShieldCheck size={19} />
              <span>
                原始账户与凭据
                <br />
                只保存在这台电脑
              </span>
            </div>
          </nav>
          <div className="settings-content">
            {!data ? (
              <p>正在加载本机设置…</p>
            ) : (
              <>
                {tab === "general" && (
                  <>
                    <h3>运行与通知</h3>
                    <p className="muted">
                      关闭看板后后台继续运行；从托盘可以完全退出。
                    </p>
                    {lanInfo?.enabled && (
                      <div className="notice lan-quick-banner">
                        <div>
                          <b>局域网只读看板已启用</b>
                          <span>
                            {lanInfo.listener?.urls?.[0]
                              ? ` · 地址 ${lanInfo.listener.urls[0]}`
                              : ""}
                            {lanInfo.device_count > 0
                              ? ` · 已配对 ${lanInfo.device_count} 台设备`
                              : ""}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="button secondary"
                          onClick={() => setTab("lan")}
                        >
                          管理配对与设备
                        </button>
                      </div>
                    )}
                    <div className="setting-row">
                      <div>
                        <b>登录 Windows 后自动启动</b>
                        <small>{data.startup.detail}</small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="登录后自动启动"
                        checked={data.startup.enabled}
                        disabled={!data.startup.supported}
                        onChange={async (e) => {
                          try {
                            const startup = await api("/startup", {
                              method: "PUT",
                              body: JSON.stringify({
                                enabled: e.target.checked,
                              }),
                            });
                            setData({ ...data, startup });
                            notify("启动方式已更新");
                          } catch (error: any) {
                            notify(error.message);
                          }
                        }}
                      />
                    </div>
                    <div className="setting-row">
                      <div>
                        <b>Windows 本地通知</b>
                        <small>
                          系统勿扰模式可能影响弹窗；记录始终保留在看板。
                        </small>
                      </div>
                      <input
                        type="checkbox"
                        checked={data.settings.desktop_notifications}
                        onChange={(e) =>
                          patch(null, "desktop_notifications", e.target.checked)
                        }
                      />
                    </div>
                    <div className="setting-row">
                      <div>
                        <b>暂停普通提醒</b>
                        <small>重要关键价风险继续提醒。</small>
                      </div>
                      <input
                        type="checkbox"
                        checked={data.settings.pause_ordinary}
                        onChange={(e) =>
                          patch(null, "pause_ordinary", e.target.checked)
                        }
                      />
                    </div>
                    <label className="field">
                      行情模式
                      <select
                        value={data.settings.mode}
                        onChange={(e) => patch(null, "mode", e.target.value)}
                      >
                        <option value="demo">
                          演示 · 完全合成的数据与持仓
                        </option>
                        <option value="live">实盘 · LongPort只读数据</option>
                      </select>
                    </label>
                    <div className="field">
                      <div className="setting-label-row">
                        <span>Python 策略脚本目录（留空使用项目默认目录）</span>
                        {Boolean(data.settings.strategies_dir) && (
                          <button
                            type="button"
                            className="link-reset-btn"
                            onClick={() => patch(null, "strategies_dir", "")}
                          >
                            恢复默认
                          </button>
                        )}
                      </div>
                      <input
                        type="text"
                        value={data.settings.strategies_dir ?? ""}
                        placeholder="默认：<项目安装目录>/strategies（留空自动跟随项目安装目录）"
                        onChange={(e) =>
                          patch(null, "strategies_dir", e.target.value)
                        }
                      />
                      <small className="muted">
                        当前生效目录（自动跟随项目安装目录）：
                        <code>
                          {data.settings.strategies_dir?.trim()
                            ? data.settings.strategies_dir.trim()
                            : data.strategies_directory ||
                              data.default_strategies_directory ||
                              "strategies/"}
                        </code>
                        （已被 <code>.gitignore</code> 忽略，支持绝对路径或相对项目安装目录的路径，方便 IDE / Agent 直接读写）
                      </small>
                    </div>
                    <div className="notice">
                      演示模式不会自动向 QQ 发送事件。实盘数据与演示数据分开保存。
                    </div>
                  </>
                )}
                {tab === "lan" && (
                  <>
                    <div className="lan-header-row">
                      <div>
                        <h3>局域网只读看板与设备配对</h3>
                        <p className="muted">
                          同一 Wi-Fi / 局域网下的手机或平板扫码即可看盘，配对后自动记住设备 30 天，重启服务免重连。
                        </p>
                      </div>
                      <button
                        type="button"
                        className="icon-button"
                        onClick={() => refreshLanStatus().catch((e) => notify(e.message))}
                        disabled={lanBusy}
                        title="刷新局域网监听与设备状态"
                        aria-label="刷新局域网状态"
                      >
                        <RefreshCw size={16} className={lanBusy ? "spin" : ""} />
                      </button>
                    </div>

                    <div className="setting-row lan-toggle-row">
                      <div>
                        <b>启用局域网只读访问</b>
                        <small>
                          {lanInfo?.cli_forced
                            ? "当前由命令行 --lan 参数强制启动；关闭此开关后重启将恢复仅本机访问。"
                            : lanInfo?.enabled && lanInfo.listener?.listening
                              ? `已在私有局域网端口 ${lanInfo.listener.port} 实时监听，无需重启软件。`
                              : "默认关闭，仅 127.0.0.1 本机可访问；开启后立即监听本机局域网网卡。"}
                        </small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="启用局域网只读访问"
                        checked={Boolean(lanInfo?.enabled)}
                        disabled={lanBusy}
                        onChange={(e) => toggleLanEnabled(e.target.checked)}
                      />
                    </div>

                    {lanInfo?.listener?.error && (
                      <div className="notice lan-error-notice" role="alert">
                        {lanInfo.listener.error}
                      </div>
                    )}

                    {lanInfo?.enabled && (
                      <>
                        <div className="lan-card">
                          <div className="lan-card-head">
                            <b>
                              <Wifi size={15} />
                              本机内网访问地址
                            </b>
                            <span
                              className={`lan-state-pill ${
                                lanInfo.listener?.listening ? "ok" : "warn"
                              }`}
                            >
                              {lanInfo.listener?.listening
                                ? `监听中 · 端口 ${lanInfo.listener.port}`
                                : "未就绪"}
                            </span>
                          </div>
                          {lanInfo.listener?.urls?.length ? (
                            <div className="lan-url-list">
                              {lanInfo.listener.urls.map((url, idx) => {
                                const selected = idx === Math.min(selectedUrlIdx, lanInfo.listener.urls.length - 1);
                                return (
                                  <div
                                    key={url}
                                    className={`lan-url-row ${selected ? "selected" : ""}`}
                                  >
                                    <button
                                      type="button"
                                      className="lan-url-select"
                                      onClick={() => setSelectedUrlIdx(idx)}
                                      title="选中此内网地址用于生成配对二维码"
                                    >
                                      <code className="mono">{url}</code>
                                      {lanInfo.listener.urls.length > 1 && selected && (
                                        <span className="lan-url-tag">当前扫码</span>
                                      )}
                                    </button>
                                    <button
                                      type="button"
                                      className="button secondary lan-mini-btn"
                                      onClick={() => copyText(url, "访问地址")}
                                    >
                                      <Copy size={13} />
                                      复制
                                    </button>
                                  </div>
                                );
                              })}
                            </div>
                          ) : (
                            <p className="muted">
                              未检测到可用的私有局域网 IPv4（10.x / 172.16-31.x / 192.168.x），请确认电脑已接入 Wi-Fi 或路由器。
                            </p>
                          )}
                        </div>

                        <div className="lan-card lan-pair-card">
                          <div className="lan-card-head">
                            <b>
                              <QrCode size={15} />
                              配对新设备（一次性短码 · 3 分钟有效）
                            </b>
                            <button
                              type="button"
                              className="button primary lan-mini-btn"
                              disabled={lanBusy}
                              onClick={issuePairCode}
                            >
                              {lanInfo.pair && pairRemainingSec > 0 ? "刷新配对码" : "生成配对码"}
                            </button>
                          </div>

                          {lanInfo.pair && pairRemainingSec > 0 ? (
                            <div className="lan-pair-body">
                              {qrSvg && (
                                <div className="lan-qr-box" aria-label="手机扫码配对二维码">
                                  <svg
                                    viewBox={`0 0 ${qrSvg.viewBox} ${qrSvg.viewBox}`}
                                    shapeRendering="crispEdges"
                                    role="img"
                                    aria-label="局域网扫码配对二维码"
                                  >
                                    <rect width={qrSvg.viewBox} height={qrSvg.viewBox} fill="#ffffff" />
                                    <path d={qrSvg.path} fill="#0f172a" />
                                  </svg>
                                  <small>手机扫码自动填码</small>
                                </div>
                              )}
                              <div className="lan-pair-info">
                                <span className="lan-code-label">6 位一次性配对码</span>
                                <div className="lan-code-value mono" aria-live="polite">
                                  {lanInfo.pair.formatted}
                                </div>
                                <div className="lan-code-meta">
                                  <span>
                                    剩余{" "}
                                    <b className="mono">
                                      {Math.floor(pairRemainingSec / 60)}:
                                      {String(pairRemainingSec % 60).padStart(2, "0")}
                                    </b>
                                  </span>
                                  <span>·</span>
                                  <span>配对成功即焚</span>
                                </div>
                                <div className="lan-pair-actions">
                                  <button
                                    type="button"
                                    className="button secondary lan-mini-btn"
                                    onClick={() => copyText(lanInfo.pair!.code, "配对码")}
                                  >
                                    <Copy size={13} />
                                    复制短码
                                  </button>
                                  {activePairUrl && (
                                    <button
                                      type="button"
                                      className="button secondary lan-mini-btn"
                                      onClick={() => copyText(activePairUrl, "扫码配对链接")}
                                    >
                                      <Copy size={13} />
                                      复制直连链接
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          ) : (
                            <p className="muted lan-pair-empty">
                              点击右上角「生成配对码」，用手机相机扫描二维码或在手机浏览器打开上方地址并输入 6 位配对码即可完成绑定。
                            </p>
                          )}
                        </div>

                        <div className="lan-card">
                          <div className="lan-card-head">
                            <b>
                              <Smartphone size={15} />
                              已配对设备（{lanInfo.devices?.length ?? 0}）
                            </b>
                            {(lanInfo.devices?.length ?? 0) > 0 && (
                              <button
                                type="button"
                                className="button danger-ghost lan-mini-btn"
                                disabled={lanBusy}
                                onClick={revokeAllDevices}
                              >
                                <Trash2 size={13} />
                                全部吊销
                              </button>
                            )}
                          </div>
                          {lanInfo.devices?.length ? (
                            <div className="lan-device-list">
                              {lanInfo.devices.map((dev) => {
                                const editing = renamingId === dev.id;
                                return (
                                  <div key={dev.id} className="lan-device-row">
                                    <div className="lan-device-main">
                                      {editing ? (
                                        <form
                                          className="lan-rename-form"
                                          onSubmit={(e) => {
                                            e.preventDefault();
                                            saveDeviceName(dev.id);
                                          }}
                                        >
                                          <input
                                            value={renamingText}
                                            onChange={(e) => setRenamingText(e.target.value)}
                                            maxLength={48}
                                            autoFocus
                                            aria-label="修改设备备注名"
                                          />
                                          <button
                                            type="submit"
                                            className="button primary lan-mini-btn"
                                            disabled={lanBusy || !renamingText.trim()}
                                          >
                                            保存
                                          </button>
                                          <button
                                            type="button"
                                            className="button secondary lan-mini-btn"
                                            onClick={() => setRenamingId(null)}
                                          >
                                            取消
                                          </button>
                                        </form>
                                      ) : (
                                        <div className="lan-device-title">
                                          <b>{dev.name}</b>
                                          <span className="lan-device-ip mono">{dev.last_ip || "内网"}</span>
                                        </div>
                                      )}
                                      <small className="lan-device-meta">
                                        最近活跃 {time(dev.last_seen_at)} · 有效期至 {time(dev.expires_at)}
                                      </small>
                                    </div>
                                    {!editing && (
                                      <div className="lan-device-actions">
                                        <button
                                          type="button"
                                          className="button secondary lan-mini-btn"
                                          disabled={lanBusy}
                                          onClick={() => {
                                            setRenamingId(dev.id);
                                            setRenamingText(dev.name);
                                          }}
                                        >
                                          改名
                                        </button>
                                        <button
                                          type="button"
                                          className="button danger-ghost lan-mini-btn"
                                          disabled={lanBusy}
                                          onClick={() => revokeDevice(dev.id, dev.name)}
                                        >
                                          踢出
                                        </button>
                                      </div>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          ) : (
                            <p className="muted lan-pair-empty">
                              还没有已记住的设备。配对成功后会在此展示设备型号与活跃时间，可随时单台踢出或全部吊销。
                            </p>
                          )}
                        </div>
                      </>
                    )}

                    <div className="notice">
                      安全边界：仅接受私有局域网 IPv4 访问且完全只读，自动隐藏持仓股数、成本价、资产金额、券商凭据与所有设置/写接口；后端仅存设备令牌 SHA-256 哈希，连续输错 5 次配对码自动限流 5 分钟。
                    </div>
                  </>
                )}
                {tab === "broker" && (
                  <>
                    <h3>长桥只读连接</h3>
                    <p className="muted">
                      授权 SignalDesk 读取行情、持仓和自选股。OpenAPI
                      行情权限由长桥单独提供。
                    </p>
                    <div className="credential-state" role="status">
                      {auth.method && !auth.message && !pending ? (
                        <CheckCircle2 size={15} />
                      ) : (
                        <KeyRound size={15} />
                      )}
                      {pending
                        ? "等待浏览器授权"
                        : auth.message ||
                          (auth.method === "oauth"
                            ? "已保存长桥 OAuth 授权"
                            : auth.method === "apikey"
                              ? "当前使用 API Key"
                              : "尚未授权")}
                    </div>
                    <label className="field">
                      认证方式
                      <select
                        value={method}
                        onChange={(e) => setMethod(e.target.value)}
                      >
                        <option value="oauth">OAuth 2.0（推荐）</option>
                        <option value="apikey">API Key（兼容）</option>
                      </select>
                    </label>
                    {method === "oauth" ? (
                      <>
                        <p className="muted">
                          在长桥官网确认账户读取和自选股权限，完成后回到这里。
                        </p>
                        <button
                          className="button primary"
                          onClick={login}
                          disabled={busy || authorizing || !data.broker_auth}
                        >
                          {authorizing ? (
                            <LoaderCircle size={15} className="spin" />
                          ) : (
                            <ExternalLink size={15} />
                          )}
                          {authorizing
                            ? "正在连接长桥…"
                            : pending
                              ? "重新发起授权"
                              : auth.method === "oauth"
                                ? "重新登录长桥"
                                : "登录长桥"}
                        </button>
                        {authLink && pending && (
                          <a
                            className="button secondary"
                            href={authLink}
                            target="_blank"
                            rel="noreferrer"
                          >
                            打开本次授权页
                          </a>
                        )}
                      </>
                    ) : (
                      <>
                        <label className="field">
                          凭据签发网站
                          <select
                            value={brokerPlatform ?? data.broker_platform}
                            onChange={(e) => setBrokerPlatform(e.target.value)}
                          >
                            <option value="longbridge">
                              长桥 · open.longbridge.com
                            </option>
                            <option value="longport">
                              LongPort · open.longportapp.com
                            </option>
                          </select>
                        </label>
                        {(
                          ["app_key", "app_secret", "access_token"] as const
                        ).map((key) => (
                          <label className="field" key={key}>
                            {key}
                            <input
                              type="password"
                              autoComplete="off"
                              value={broker[key]}
                              onChange={(e) =>
                                setBroker({ ...broker, [key]: e.target.value })
                              }
                              placeholder={
                                auth.method === "apikey"
                                  ? "留空沿用已保存的值"
                                  : "仅在本机输入"
                              }
                            />
                          </label>
                        ))}
                      </>
                    )}
                    <div className="setting-row">
                      <div>
                        <b>自动同步账号自选股单</b>
                        <small>
                          同步长桥自选分组中的美股、港股和沪深 A 股。
                        </small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="自动同步账号自选股单"
                        checked={data.settings.sync_watchlist ?? true}
                        onChange={(e) =>
                          patch(null, "sync_watchlist", e.target.checked)
                        }
                      />
                    </div>
                    <div className="notice">
                      完成接入后，在「运行方式」中选择「实盘」并保存，即可开始同步。
                    </div>
                  </>
                )}
                {tab === "history" && (
                  <>
                    <h3>历史与额度</h3>
                    <p className="muted">
                      控制长桥月度历史 K 线额度与公开前复权源分流。
                    </p>

                    {histStatus && (
                      <div className="hist-quota-card">
                        <div className="hist-quota-head">
                          <div>
                            <b>{histStatus.month} 长桥历史额度</b>
                            <small>
                              已用 {histStatus.longport_used_count} /{" "}
                              {histStatus.monthly_new_soft_limit} 只
                              {histStatus.quota_blocked_count > 0
                                ? ` · ${histStatus.quota_blocked_count} 只满额`
                                : ""}
                            </small>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                            <span
                              className={`bt-split-badge ${
                                histStatus.quota_blocked_count > 0
                                  ? "tone-danger"
                                  : histStatus.soft_limit_reached
                                    ? "tone-warning"
                                    : "tone-positive"
                              }`}
                            >
                              {histStatus.quota_blocked_count > 0
                                ? "满额降级"
                                : histStatus.soft_limit_reached
                                  ? "达软上限"
                                  : "正常"}
                            </span>
                            <button
                              type="button"
                              className="bt-link-btn"
                              onClick={async () => {
                                try {
                                  const [hs, cs] = await Promise.all([
                                    api<HistoryGovernanceStatus>("/history/status"),
                                    api<BacktestCacheStats>("/cache/backtest"),
                                  ]);
                                  setData((old: any) =>
                                    old ? { ...old, history_status: hs } : old,
                                  );
                                  setBtCache(cs);
                                  setBtCacheErr(false);
                                  notify("已刷新历史额度与缓存状态");
                                } catch (e: any) {
                                  notify(e.message || "刷新历史额度状态失败");
                                }
                              }}
                            >
                              <RefreshCw size={13} aria-hidden="true" />
                              <span>刷新</span>
                            </button>
                          </div>
                        </div>
                        <div className="hist-meter" aria-hidden="true">
                          <div
                            className="hist-meter-fill"
                            style={{
                              width: `${Math.min(
                                100,
                                Math.round(
                                  (histStatus.longport_used_count /
                                    Math.max(1, histStatus.monthly_new_soft_limit)) *
                                    100,
                                ),
                              )}%`,
                            }}
                          />
                        </div>
                        <div className="hist-stats-row tabular">
                          <span>
                            分层：T0 {histStatus.tier_counts.T0} · T1{" "}
                            {histStatus.tier_counts.T1} · T2{" "}
                            {histStatus.tier_counts.T2} · T3{" "}
                            {histStatus.tier_counts.T3}
                          </span>
                          <span>
                            来源：长桥 {histStatus.provider_counts.longport} · 东财{" "}
                            {histStatus.provider_counts.eastmoney} · 腾讯{" "}
                            {histStatus.provider_counts.tencent}
                          </span>
                        </div>
                      </div>
                    )}

                    <div className="setting-row">
                      <div>
                        <b>按常看分层更新（推荐）</b>
                        <small>仅自动更新持仓、收藏与常看标的，其余点开再加载。</small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="按常看分层更新"
                        checked={Boolean(histCfg.tiered_budget_enabled)}
                        onChange={(e) =>
                          patch("history", "tiered_budget_enabled", e.target.checked)
                        }
                      />
                    </div>

                    <div className="field-grid">
                      <label className="field">
                        常看层上限（只）
                        <BufferedNumberInput
                          fieldId="hot_top_n"
                          registry={numRegistryRef.current}
                          integer
                          min={5}
                          max={100}
                          value={histCfg.hot_top_n}
                          ariaLabel="常看层上限"
                          onCommit={(v) => patch("history", "hot_top_n", v)}
                        />
                      </label>
                      <label className="field">
                        月度自动拉新上限（只）
                        <BufferedNumberInput
                          fieldId="monthly_new_soft_limit"
                          registry={numRegistryRef.current}
                          integer
                          min={10}
                          max={500}
                          value={histCfg.monthly_new_soft_limit}
                          ariaLabel="月度自动拉新上限"
                          onCommit={(v) => patch("history", "monthly_new_soft_limit", v)}
                        />
                      </label>
                    </div>

                    <div className="setting-row">
                      <div>
                        <b>跨月冷标的冻结（T3）</b>
                        <small>本月未查看的自选仅读本地缓存，不自动耗新月额度。</small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="跨月冷标的冻结"
                        checked={Boolean(histCfg.freeze_cross_month_cold)}
                        onChange={(e) =>
                          patch("history", "freeze_cross_month_cold", e.target.checked)
                        }
                      />
                    </div>

                    <div className="setting-row">
                      <div>
                        <b>启用公开前复权源（东财 / 腾讯）</b>
                        <small>国内直连；切源整段替换，不混拼数据。</small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="启用公开前复权源"
                        checked={Boolean(histCfg.public_fallback_enabled)}
                        onChange={(e) =>
                          patch("history", "public_fallback_enabled", e.target.checked)
                        }
                      />
                    </div>

                    {histCfg.public_fallback_enabled && (
                      <>
                        <div className="setting-row">
                          <div>
                            <b>宏观基准 ETF 走公开源</b>
                            <small>节省 22 个月度名额。</small>
                          </div>
                          <input
                            type="checkbox"
                            aria-label="宏观基准 ETF 走公开源"
                            checked={Boolean(histCfg.public_macro_benchmarks)}
                            onChange={(e) =>
                              patch("history", "public_macro_benchmarks", e.target.checked)
                            }
                          />
                        </div>
                        <div className="setting-row">
                          <div>
                            <b>港股与 A 股日线走公开源</b>
                            <small>实时报价与估值仍由长桥提供。</small>
                          </div>
                          <input
                            type="checkbox"
                            aria-label="港股与 A 股日线走公开源"
                            checked={Boolean(histCfg.public_asian_history)}
                            onChange={(e) =>
                              patch("history", "public_asian_history", e.target.checked)
                            }
                          />
                        </div>
                        <div className="setting-row">
                          <div>
                            <b>回测临时标的强制走公开源</b>
                            <small>
                              仅走东财/腾讯免代理源并存入独立回测缓存，绝不消耗长桥月度历史额度。
                            </small>
                          </div>
                          <span className="pill-badge">已锁定</span>
                        </div>
                        <label className="field">
                          核心美股历史源
                          <select
                            value={histCfg.us_core_provider ?? "longport"}
                            onChange={(e) =>
                              patch("history", "us_core_provider", e.target.value)
                            }
                          >
                            <option value="longport">长桥优先（满额降级公开源）</option>
                            <option value="eastmoney">东方财富优先</option>
                            <option value="tencent">腾讯证券优先</option>
                          </select>
                        </label>
                      </>
                    )}

                    {(histStatus?.available_groups?.length ?? 0) > 0 && (
                      <div className="hist-groups-box">
                        <b>自动更新分组白名单</b>
                        <small className="muted">
                          不选则覆盖全部分组；勾选后仅自动更新所选分组。
                        </small>
                        <div className="hist-group-chips">
                          {(histStatus?.available_groups ?? []).map((gName) => {
                            const selectedList: string[] = histCfg.auto_watchlist_groups ?? [];
                            const active = selectedList.includes(gName);
                            return (
                              <button
                                key={gName}
                                type="button"
                                className={`bt-chip-btn ${active ? "active" : ""}`}
                                onClick={() => {
                                  const next = active
                                    ? selectedList.filter((x) => x !== gName)
                                    : [...selectedList, gName];
                                  patch("history", "auto_watchlist_groups", next);
                                }}
                              >
                                {gName}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    )}

                    <div className={`setting-row${btCache?.over_limit ? " is-cache-warn" : ""}`}>
                      <div>
                        <b>
                          回测与仿真缓存
                          {btCache?.over_limit && (
                            <span className="bt-cache-warn-pill">
                              已超 {btCache.warn_threshold_mb ?? 512} MB 建议清理
                            </span>
                          )}
                        </b>
                        <small>
                          {btCache
                            ? `${btCache.total_symbols} 只标的 · ${btCache.total_rows.toLocaleString()} 条回测日线 · ${btCache.sim_cache?.snapshots ?? 0} 条仿真快照（约 ${btCache.total_mb_estimate.toFixed(2)} MB）。512 MB 为提醒阈值。内置、脚本和矩阵缓存各限 256 MiB，自动淘汰保留实验快照，手动清理仅保留实验元数据。`
                            : btCacheErr
                              ? "读取失败，请重新打开设置重试。"
                              : "正在统计缓存占用…"}
                        </small>
                      </div>
                      <button
                        type="button"
                        className={btCache?.over_limit ? "button primary" : "button secondary"}
                        disabled={
                          btCacheBusy ||
                          !btCache ||
                          (btCache.total_rows === 0 &&
                            (btCache.sim_cache?.kv_rows ?? 0) === 0 &&
                            Object.values(btCache.sim_cache?.memory ?? {}).every((v) => v === 0))
                        }
                        onClick={async () => {
                          setBtCacheBusy(true);
                          try {
                            const res = await api<{
                              deleted_rows: number;
                              deleted_sim_snapshots?: number;
                              stats: BacktestCacheStats;
                            }>("/cache/backtest/clear", { method: "POST" });
                            setBtCache(res.stats);
                            window.dispatchEvent(new Event("signaldesk-cache-cleared"));
                            try {
                              const hs = await api<HistoryGovernanceStatus>("/history/status");
                              setData((old: any) =>
                                old ? { ...old, history_status: hs } : old,
                              );
                            } catch {
                              // 忽略治理状态刷新异常
                            }
                            notify(
                              `已清理 ${res.deleted_rows.toLocaleString()} 条回测日线、${res.deleted_sim_snapshots ?? 0} 条仿真快照及全部内存计算缓存`,
                            );
                          } catch (e: any) {
                            notify(e.message || "清理回测缓存失败");
                          } finally {
                            setBtCacheBusy(false);
                          }
                        }}
                      >
                        <Trash2 size={14} aria-hidden="true" />
                        <span>{btCacheBusy ? "清理中…" : "清理缓存"}</span>
                      </button>
                    </div>
                  </>
                )}
                {tab === "qq" && (
                  <>
                    <h3>QQ 官方机器人</h3>
                    <p className="muted">
                      通过 QQ 官方 OpenAPI
                      发送单向技术提醒。默认不包含金额、成本和仓位比例。
                    </p>
                    <div className="setting-row">
                      <div>
                        <b>启用 QQ 通知</b>
                        <small>主动消息须有对应平台权限或订阅授权。</small>
                      </div>
                      <input
                        type="checkbox"
                        checked={data.settings.qq.enabled}
                        onChange={(e) =>
                          patch("qq", "enabled", e.target.checked)
                        }
                      />
                    </div>
                    <label className="field">
                      AppID
                      <input
                        value={data.settings.qq.app_id}
                        onChange={(e) => patch("qq", "app_id", e.target.value)}
                      />
                    </label>
                    <label className="field">
                      AppSecret
                      <input
                        type="password"
                        autoComplete="off"
                        value={qqSecret}
                        onChange={(e) => setQQSecret(e.target.value)}
                        placeholder={
                          data.credentials.qq
                            ? "已加密保存，留空保留"
                            : "仅在本机填写"
                        }
                      />
                    </label>
                    <div className="field-grid">
                      <label className="field">
                        接收目标
                        <select
                          value={data.settings.qq.target_kind}
                          onChange={(e) =>
                            patch("qq", "target_kind", e.target.value)
                          }
                        >
                          <option value="user">本人 QQ 单聊</option>
                          <option value="group">指定 QQ 群</option>
                        </select>
                      </label>
                      <label className="field">
                        目标 OpenID
                        <input
                          value={data.settings.qq.target_openid}
                          onChange={(e) =>
                            patch("qq", "target_openid", e.target.value)
                          }
                          placeholder="不是QQ号或群号"
                        />
                      </label>
                    </div>
                    <div className="notice">
                      OpenID 与当前 AppID
                      绑定，可从已有官方机器人的事件/调试记录取得。首版不公开本机回调端口。目标或主动权限未就绪时，看板会明确显示受限。
                    </div>
                    <button
                      className="button secondary"
                      disabled={busy}
                      onClick={async () => {
                        if (!(await save())) return;
                        try {
                          const r = await api("/channels/qq/test", {
                            method: "POST",
                          });
                          notify(r.detail);
                        } catch (e: any) {
                          notify(e.message);
                        }
                      }}
                    >
                      <Send size={14} />
                      保存并向配置目标发送测试
                    </button>
                  </>
                )}
                {tab === "agent_api" && (() => {
                  const agentEnabled = data.settings.agent_api?.enabled ?? true;
                  const baseOrigin =
                    typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8765";
                  const curlSnippet = `curl -c sd_agent.cookie "${baseOrigin}/api/agent/bootstrap"
curl -b sd_agent.cookie "${baseOrigin}/api/dashboard"
curl -b sd_agent.cookie "${baseOrigin}/api/backtest/workbench/schema"`;
                  const pythonSnippet = `import httpx

with httpx.Client(base_url="${baseOrigin}", trust_env=False) as c:
    c.get("/api/agent/bootstrap").raise_for_status()
    dash = c.get("/api/dashboard").json()          # 脱敏实盘行情与指标
    schema = c.get("/api/backtest/workbench/schema").json()
    res = c.post("/api/backtest/workbench/action", json={
        "action": "list_scripts",
        "actor": "Agent",
    }).json()`;
                  const copySnippet = async (label: string, text: string) => {
                    try {
                      await navigator.clipboard.writeText(text);
                      notify(`已复制 ${label}`);
                    } catch {
                      notify("复制失败，请手动选中复制");
                    }
                  };
                  return (
                    <>
                      <h3>本机 Agent 脱敏接口</h3>
                      <p className="muted">
                        向本机外部 Agent（Antigravity / Codex / Claude Code 等）开放统一 HTTP 接口：支持读取脱敏实盘行情与操控全套回测工作台，硬性隔离持仓资金量与系统管理权限。
                      </p>

                      <div className="setting-row">
                        <div>
                          <b>启用本机 Agent 接口（127.0.0.1）</b>
                          <small>
                            关闭保存后 <code>/api/agent/bootstrap</code> 立即拒绝，存量 Agent 会话令牌同步作废；局域网始终返回 <code>403</code>。
                          </small>
                        </div>
                        <input
                          type="checkbox"
                          aria-label="启用本机 Agent 接口"
                          checked={agentEnabled}
                          onChange={(e) =>
                            patch("agent_api", "enabled", e.target.checked)
                          }
                        />
                      </div>

                      <div className="agent-api-boundary-grid">
                        <div className="agent-api-card allow">
                          <h4>允许操作范围</h4>
                          <ul>
                            <li>读取实盘报价、盘前盘后、前复权 K 线、技术指标、筹码、波浪、学术因子与宏观大势</li>
                            <li>读写模拟策略组合、编写/运行本地 <code>.py</code> 策略脚本与因果体检</li>
                            <li>执行单次回测、多起点矩阵、因子体检、实验账本与实时驱动页面画布</li>
                          </ul>
                        </div>
                        <div className="agent-api-card deny">
                          <h4>硬性安全隔离</h4>
                          <ul>
                            <li>自动剥离持仓股数、成本价、仓位权重、浮盈、净资产、现金与账户标识</li>
                            <li>禁止访问设置、券商凭据、OAuth、局域网配对、开机自启与自选/收藏修改（返回 <code>403</code>）</li>
                            <li>全栈严格只读，绝不提供任何下单或改仓写接口</li>
                          </ul>
                        </div>
                      </div>

                      <div className="agent-api-endpoints">
                        <h4>核心接口一览</h4>
                        <div className="agent-api-ep-list">
                          {[
                            ["GET", "/api/agent/bootstrap", "签发独立 agent 作用域会话 Cookie"],
                            ["GET", "/api/dashboard · /api/macro", "脱敏实盘自选行情、评分与宏观四象限"],
                            ["GET", "/api/stock/{symbol}", "个股前复权 K 线、筹码波浪与学术因子"],
                            ["GET", "/api/backtest/workbench/schema", "回测工作台动作契约自描述"],
                            ["POST", "/api/backtest/workbench/action", "实时操控回测页并推送结果至浏览器"],
                          ].map(([methodTag, path, desc]) => (
                            <div className="agent-api-ep-row" key={path}>
                              <span className="agent-api-method">{methodTag}</span>
                              <code>{path}</code>
                              <span className="muted">{desc}</span>
                            </div>
                          ))}
                        </div>
                      </div>

                      <div className="agent-api-snippets">
                        <div className="agent-api-snippet-block">
                          <div className="agent-api-snippet-head">
                            <b>Python (httpx) 最小接入模板</b>
                            <button
                              type="button"
                              className="button secondary compact-btn"
                              onClick={() => copySnippet("Python 调用模板", pythonSnippet)}
                            >
                              <Copy size={13} />
                              复制 Python
                            </button>
                          </div>
                          <pre className="agent-api-code">{pythonSnippet}</pre>
                        </div>

                        <div className="agent-api-snippet-block">
                          <div className="agent-api-snippet-head">
                            <b>curl 最小验证命令</b>
                            <button
                              type="button"
                              className="button secondary compact-btn"
                              onClick={() => copySnippet("curl 验证命令", curlSnippet)}
                            >
                              <Copy size={13} />
                              复制 curl
                            </button>
                          </div>
                          <pre className="agent-api-code">{curlSnippet}</pre>
                        </div>
                      </div>
                    </>
                  );
                })()}
                {tab === "rules" && (
                  <>
                    <h3>可解释的融合规则</h3>
                    <p className="muted">
                      分数描述技术结构，不是上涨概率。风险与流动性独立判断。
                    </p>
                    <div className="field-grid">
                      {(
                        [
                          ["trend_weight", "趋势权重", 0, 1, 2, false],
                          ["momentum_weight", "动量权重", 0, 1, 2, false],
                          ["volume_weight", "量价权重", 0, 1, 2, false],
                          ["strong_threshold", "偏强阈值", 50.1, 100, 1, false],
                          ["weak_threshold", "偏弱阈值", 0, 49.9, 1, false],
                          ["cooldown_minutes", "普通提醒冷却 / 分钟", 1, 1440, 0, true],
                        ] as const
                      ).map(([key, label, lo, hi, prec, isInt]) => (
                        <label className="field" key={key}>
                          {label}
                          <BufferedNumberInput
                            fieldId={key}
                            registry={numRegistryRef.current}
                            min={lo}
                            max={hi}
                            precision={prec}
                            integer={isInt}
                            value={data.settings.rules[key]}
                            ariaLabel={label}
                            onCommit={(v) => patch("rules", key, v)}
                          />
                        </label>
                      ))}
                    </div>
                    <div className="operator-tags">
                      {(data.operators ?? []).map((o: any) => (
                        <span title={o.description} key={o.name}>
                          {o.name}
                        </span>
                      ))}
                    </div>
                    <div className="setting-row">
                      <div>
                        <b>允许大市值强趋势未盈利标的评至「建议买入」</b>
                        <small>
                          默认关闭（PE≤0 亏损公司最高「继续持有」）。开启后，仅对净资产为正、高流动、趋势偏强且尾部波动可控的成长型未盈利标的放宽至「建议买入」，仍永不输出「强烈买入」。
                        </small>
                      </div>
                      <input
                        type="checkbox"
                        aria-label="允许成长型未盈利标的评至建议买入"
                        checked={Boolean(
                          data.settings.rules?.allow_unprofitable_growth_buy,
                        )}
                        onChange={(e) =>
                          patch(
                            "rules",
                            "allow_unprofitable_growth_buy",
                            e.target.checked,
                          )
                        }
                      />
                    </div>
                    <div className="setting-row">
                      <div>
                        <b>学术升级推荐权重（fusion-2.0.0）</b>
                        <small>
                          趋势 45% + 动量 40% + 10日平滑量价 15%（降低单日成交噪音）
                        </small>
                      </div>
                      <button
                        type="button"
                        className="button secondary"
                        onClick={() => {
                          patch("rules", "trend_weight", 0.45);
                          patch("rules", "momentum_weight", 0.4);
                          patch("rules", "volume_weight", 0.15);
                          notify("已预填推荐权重，请点击右下角「保存设置」生效");
                        }}
                      >
                        恢复推荐权重
                      </button>
                    </div>
                    <p className="muted">
                      权重之和必须为1。指标仅使用已确认K线；缺失值和未完成窗口不会被补零。
                    </p>
                  </>
                )}
              </>
            )}
          </div>
        </div>
        <footer className="modal-footer">
          <span>
            <ShieldCheck size={13} />
            凭据不会回显或进入 Git
          </span>
          <button className="button secondary" onClick={onClose}>
            {first ? "先看看演示" : "关闭"}
          </button>
          <button
            className="button primary"
            disabled={!data || busy}
            onClick={save}
          >
            {busy ? (
              <LoaderCircle size={15} className="spin" />
            ) : (
              <Settings2 size={15} />
            )}
            {busy ? "正在保存…" : "保存设置"}
          </button>
        </footer>
      </section>
    </div>
  );
}
