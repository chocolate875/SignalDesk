"""阶段 2.5（hist-1.0.0）四级分层历史预算、免代理多源解析、收盘因果门禁与跨源原子替换单测。"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.history_sources import (
    EastMoneyHistorySource,
    HistoryBudgetManager,
    TencentHistorySource,
    parse_eastmoney_klines,
    parse_tencent_klines,
)
from signaldesk.markets import CN, HK, US
from signaldesk.models import Allocation, HistorySettings, Settings
from signaldesk.service import Monitor
from signaldesk.storage import Store


def test_tiered_budget_classification_and_group_whitelist(tmp_path):
    """验证 T0 必保 / T1 常看 Top-N / T2 懒加载 / T3 跨月冷标的冻结与分组白名单。"""
    store = Store(tmp_path)
    mgr = HistoryBudgetManager(store)
    now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    # 上月浏览时间戳（用于验证跨月冻结 T3）
    last_month_ts = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc).timestamp()

    allocs = [
        Allocation(symbol="NVDA.US", broker_quantity=10, long_quantity=10),  # 持仓 -> T0
        Allocation(symbol="AAPL.US", favorite=True, watch_only=True),  # 收藏 -> T0
        Allocation(symbol="MSFT.US", long_stop_price=380.0, watch_only=True),  # 设价 -> T0
        Allocation(symbol="AMD.US", watch_only=True, watchlist_groups=["核心科技"]),  # 热门 1 -> T1
        Allocation(symbol="META.US", watch_only=True, watchlist_groups=["核心科技"]),  # 热门 2 -> T1
        Allocation(symbol="AVGO.US", watch_only=True, watchlist_groups=["核心科技"]),  # 热门 3 -> T1
        Allocation(symbol="NFLX.US", watch_only=True, watchlist_groups=["核心科技"]),  # 热门 4 -> T1
        Allocation(symbol="ORCL.US", watch_only=True, watchlist_groups=["核心科技"]),  # 热门 5 -> T1
        Allocation(symbol="GOOGL.US", watch_only=True, watchlist_groups=["核心科技"]),  # 挤出 Top-5 且无缓存 -> T2
        Allocation(symbol="TSLA.US", watch_only=True, watchlist_groups=["吃灰池"]),  # 不在白名单但有旧缓存 -> T3
        Allocation(symbol="AMZN.US", watch_only=True, watchlist_groups=["核心科技"]),  # 上月缓存本月未看 -> T3
    ]

    # 制造热度排序：前 5 只本月常看进入 T1，GOOGL 衰减偏低跌出 Top-5 -> T2
    for sym_hot in ("AMD.US", "META.US", "AVGO.US", "NFLX.US", "ORCL.US"):
        mgr.record_view(sym_hot, now_ts=now_ts - 3600)
        mgr.record_view(sym_hot, now_ts=now_ts - 1800)
    mgr.record_view("GOOGL.US", now_ts=now_ts - 20 * 86400)
    mgr.record_view("TSLA.US", now_ts=last_month_ts)
    mgr.record_view("AMZN.US", now_ts=last_month_ts)

    cfg = HistorySettings(
        tiered_budget_enabled=True,
        hot_top_n=5,
        freeze_cross_month_cold=True,
        auto_watchlist_groups=["核心科技"],
    )
    has_local = {"TSLA.US": True, "AMZN.US": True, "GOOGL.US": False}
    tiers = mgr.classify_allocations(allocs, cfg, has_local_bars=has_local, now=now)

    assert tiers["NVDA.US"] == "T0"
    assert tiers["AAPL.US"] == "T0"
    assert tiers["MSFT.US"] == "T0"
    for sym_hot in ("AMD.US", "META.US", "AVGO.US", "NFLX.US", "ORCL.US"):
        assert tiers[sym_hot] == "T1"
    assert tiers["GOOGL.US"] == "T2"
    assert tiers["TSLA.US"] == "T3"
    assert tiers["AMZN.US"] == "T3"
    store.close()


def test_longport_quota_reuse_soft_limit_and_routing(tmp_path):
    """验证本月已用名额复用 0 额外消耗、自动拉新软上限、301607 降级与混合路由分流。"""
    store = Store(tmp_path)
    mgr = HistoryBudgetManager(store)
    now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    month = mgr.month_key(now)

    # 填满 10 只软上限
    for i in range(10):
        mgr.record_longport_used(f"SYM{i}.US", now)
    assert len(mgr.longport_used_symbols(now)) == 10

    cfg = HistorySettings(monthly_new_soft_limit=10, public_fallback_enabled=True)

    # 1) 本月已用集合内的标的，自动增量更新仍放行（0 额外名额消耗）
    ok, reason = mgr.can_use_longport("SYM0.US", cfg, {}, manual=False, now=now)
    assert ok is True and reason == "reused_in_month"

    # 2) 集合外新标的：后台自动拉新被软上限拦截，手动点开仍允许
    ok_auto, r_auto = mgr.can_use_longport("NEW.US", cfg, {}, manual=False, now=now)
    assert ok_auto is False and r_auto == "soft_limit_reached"
    ok_man, r_man = mgr.can_use_longport("NEW.US", cfg, {}, manual=True, now=now)
    assert ok_man is True and r_man == "new_slot"

    # 3) 触发 301607 的标的直接阻断长桥
    ok_301, r_301 = mgr.can_use_longport("NEW.US", cfg, {"NEW.US": month}, manual=True, now=now)
    assert ok_301 is False and r_301 == "301607_blocked"

    # 4) 混合职责分流路由校验（宏观 22 只基准 ETF 严禁调用长桥）
    assert mgr.provider_plan("SPY.US", "macro-live", cfg, longport_allowed=True, longport_available=True) == [
        "eastmoney",
        "tencent",
    ]
    assert mgr.provider_plan("AVGO.US", "backtest-live", cfg, longport_allowed=True, longport_available=True) == [
        "eastmoney",
        "tencent",
        "longport",
    ]
    assert mgr.provider_plan("00700.HK", "live", cfg, longport_allowed=True, longport_available=True) == [
        "eastmoney",
        "tencent",
        "longport",
    ]
    assert mgr.provider_plan("600519.SH", "live", cfg, longport_allowed=True, longport_available=True) == [
        "eastmoney",
        "tencent",
        "longport",
    ]
    assert mgr.provider_plan("NVDA.US", "live", cfg, longport_allowed=True, longport_available=True) == [
        "longport",
        "eastmoney",
        "tencent",
    ]
    # 当长桥满额被阻断时自动降级到东财+腾讯
    assert mgr.provider_plan("NVDA.US", "live", cfg, longport_allowed=False, longport_available=True) == [
        "eastmoney",
        "tencent",
    ]
    store.close()


def test_eastmoney_and_tencent_parsing_volume_normalization_and_causal_close_gate():
    """验证东财/腾讯前复权解析、A 股手->股成交量归一化，以及盘中未收盘 K 线被严格过滤。"""
    # 美东 2026-11-19 12:00（UTC 17:00），当日常规盘尚未收盘（16:00 ET 收盘）
    now_us_intraday = datetime(2026, 11, 19, 17, 0, tzinfo=timezone.utc)
    em_us_payload = {
        "data": {
            "klines": [
                "2026-11-18,140.0,142.5,143.0,139.5,25000000,3550000000.0,2.5,1.8,2.5,1.1",
                "2026-11-19,143.0,145.0,146.0,142.0,12000000,1740000000.0,2.8,1.7,2.5,0.6",  # 盘中未收盘，必须过滤！
            ]
        }
    }
    us_bars = parse_eastmoney_klines(em_us_payload, US, now_us_intraday)
    assert len(us_bars) == 1
    assert us_bars[0]["close"] == 142.5
    assert us_bars[0]["volume"] == 25_000_000  # 美股原生股数，不乘 100
    assert us_bars[0]["confirmed"] is True

    # A 股收盘后（北京时间 2026-11-19 16:00 = UTC 08:00）：两根均已确认，且手数 × 100 归一化为股数
    now_cn_after_close = datetime(2026, 11, 19, 8, 0, tzinfo=timezone.utc)
    em_cn_payload = {
        "data": {
            "klines": [
                "2026-11-18,1440.0,1450.0,1460.0,1435.0,32000,4640000000.0,1.7,0.7,10.0,0.25",
                "2026-11-19,1452.0,1465.0,1470.0,1448.0,28500,4170000000.0,1.5,1.0,15.0,0.22",
            ]
        }
    }
    cn_bars = parse_eastmoney_klines(em_cn_payload, CN, now_cn_after_close)
    assert len(cn_bars) == 2
    assert cn_bars[0]["volume"] == 3_200_000  # 32,000 手 -> 3,200,000 股

    # 腾讯证券解析（A 股手数归一化 + 港股盘中过滤）
    tx_cn_payload = {
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-11-18", "1440.0", "1450.0", "1460.0", "1435.0", "32000"],
                    ["2026-11-19", "1452.0", "1465.0", "1470.0", "1448.0", "28500"],
                ]
            }
        }
    }
    tx_cn_bars = parse_tencent_klines(tx_cn_payload, "sh600519", CN, now_cn_after_close)
    assert len(tx_cn_bars) == 2
    assert tx_cn_bars[1]["volume"] == 2_850_000

    # 港股盘中 11:00 HKT (UTC 03:00)：当日未收盘必须过滤
    now_hk_intraday = datetime(2026, 11, 19, 3, 0, tzinfo=timezone.utc)
    tx_hk_payload = {
        "data": {
            "hk00700": {
                "qfqday": [
                    ["2026-11-18", "415.0", "420.0", "422.0", "413.0", "18000000"],
                    ["2026-11-19", "421.0", "426.0", "428.0", "420.0", "9000000"],
                ]
            }
        }
    }
    tx_hk_bars = parse_tencent_klines(tx_hk_payload, "hk00700", HK, now_hk_intraday)
    assert len(tx_hk_bars) == 1
    assert tx_hk_bars[0]["volume"] == 18_000_000  # 港股原生股数


@pytest.mark.asyncio
async def test_cross_provider_switch_enforces_atomic_full_replace_no_mixing(tmp_path):
    """绝对红线：从长桥 301607 降级切至东方财富时，必须全量原子 replace_bars，严禁跨源混拼旧 K 线。"""
    store = Store(tmp_path)
    monitor = Monitor(store)
    monitor.settings.mode = "live"
    monitor.settings.history.public_fallback_enabled = True
    monitor.settings.history.us_core_provider = "longport"

    # 先写入一条旧长桥历史 K 线（假设不同前复权基准价 999.0，用于验证是否被彻底替换）
    old_lp_bar = {
        "timestamp": "2024-01-02T14:30:00+00:00",
        "session": "regular",
        "open": 999.0,
        "high": 1005.0,
        "low": 995.0,
        "close": 1000.0,
        "volume": 100000,
        "turnover": 100000000.0,
        "confirmed": True,
    }
    store.replace_bars("live", "NVDA.US", "day", [old_lp_bar])
    monitor.history_budget.record_provider("live", "NVDA.US", "longport", last_bar_date="2024-01-02")

    # 模拟长桥抛出 301607 满额异常
    class QuotaErr(Exception):
        code = 301607

    class FakeFeed:
        def history(self, *args, **kwargs):
            raise QuotaErr("monthly history symbol limit exceeded")

    monitor.feed = FakeFeed()

    # 模拟东方财富降级返回全新前复权整段序列（不含 999.0）
    em_bars = [
        {
            "timestamp": f"2026-11-{day:02d}T14:30:00+00:00",
            "session": "regular",
            "open": 140.0 + day * 0.1,
            "high": 142.0 + day * 0.1,
            "low": 139.0 + day * 0.1,
            "close": 141.0 + day * 0.1,
            "volume": 20_000_000,
            "turnover": 2_820_000_000.0,
            "confirmed": True,
        }
        for day in range(2, 18)
    ]
    monitor.public_history_sources["eastmoney"].fetch_daily = AsyncMock(return_value=em_bars)

    # 请求增量更新（action="incremental"），因切源必须强制 full replace！
    changed, prov, full_replaced = await monitor._fetch_and_persist_daily(
        "NVDA.US", "live", action="incremental", manual=False
    )
    assert changed is True
    assert prov == "eastmoney"
    assert full_replaced is True

    # 校验传入 eastmoney 的 count=1000（强制全量而非增量 120）
    call_kwargs = monitor.public_history_sources["eastmoney"].fetch_daily.call_args.kwargs
    assert call_kwargs["count"] == 1000

    # 校验旧长桥 2024-01-02 (999.0) K 线已被彻底清空，绝无跨源混拼！
    stored = store.bars("live", "NVDA.US", "day")
    assert len(stored) == len(em_bars)
    assert all(b["close"] != 1000.0 for b in stored)
    assert monitor.history_budget.provider_record("live", "NVDA.US")["provider"] == "eastmoney"
    store.close()


def test_history_governance_api_backward_compat_and_lan_403(tmp_path):
    """验证旧配置向后兼容、历史治理 API、查看热度接口与局域网只读 403 安全边界。"""
    # 旧版 settings JSON 缺少 history 字段必须无损加载
    legacy_settings = Settings.model_validate({"mode": "demo"})
    assert legacy_settings.history.tiered_budget_enabled is True
    assert legacy_settings.history.public_macro_benchmarks is True

    app = create_app(tmp_path, background=False, lan=True)
    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 200

        # 1) 设置响应自带 history_status
        st = client.get("/api/settings")
        assert st.status_code == 200
        assert "history_status" in st.json()
        assert st.json()["settings"]["history"]["hot_top_n"] == 25

        # 2) 独立状态查询与有效查看热度上报（演示模式不污染实盘热度，未监控代码返回 400）
        hs = client.get("/api/history/status")
        assert hs.status_code == 200
        assert hs.json()["version"] == "hist-1.0.0"

        vw = client.post("/api/stock/NVDA.US/view")
        assert vw.status_code == 200
        assert vw.json()["ok"] is True and vw.json().get("ignored") is True
        assert client.post("/api/stock/ZZZNOTFOUND.US/view").status_code == 400
        assert client.post("/api/stock/ZZZNOTFOUND.US/history/load").status_code == 400

        ld = client.post("/api/stock/NVDA.US/history/load")
        assert ld.status_code == 200
        assert ld.json()["ok"] is True

        # 3) LAN 只读边界：全部治理与写入接口对私有局域网客户端返回 403
        lan_headers = {"host": "192.168.1.33:8765"}
        assert client.get("/api/history/status", headers=lan_headers).status_code == 403
        assert client.post("/api/stock/NVDA.US/view", headers=lan_headers).status_code == 403
        assert client.post("/api/stock/NVDA.US/history/load", headers=lan_headers).status_code == 403


def test_out_of_bounds_calendar_dates_and_special_symbol_mapping(tmp_path):
    """验证日历越界日期（< 2020-01-02 或 CN > 2026-12-31）不抛 DateOutOfBounds，及特殊代码映射。"""
    now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    em_payload = {
        "data": {
            "klines": [
                "2018-05-02,50.0,51.0,52.0,49.5,10000,500000.0,2.0,1.0,1.0,0.1",
                "2026-11-18,1440.0,1450.0,1460.0,1435.0,32000,4640000000.0,1.7,0.7,10.0,0.25",
                "2028-01-05,1500.0,1510.0,1520.0,1495.0,20000,3000000000.0,1.2,0.5,10.0,0.2",
            ]
        }
    }
    cn_bars = parse_eastmoney_klines(em_payload, CN, now)
    assert len(cn_bars) == 1
    assert cn_bars[0]["close"] == 1450.0

    store = Store(tmp_path)
    em = EastMoneyHistorySource(store)
    tx = TencentHistorySource(store)
    assert em._static_secid("700.HK") == "116.00700"
    assert em._static_secid("BRK.B.US") == "106.BRK_B"
    assert EastMoneyHistorySource._norm_ticker("BF.B") == "BF_B"
    assert EastMoneyHistorySource._norm_ticker("BF-B") == "BF_B"
    assert "usBRK_B.N" in tx._candidate_codes("BRK.B.US")
    assert "usBF_B.N" in tx._candidate_codes("BF.B.US")
    assert tx._candidate_codes("700.HK") == ["hk00700"]
    store.close()


@pytest.mark.asyncio
async def test_incremental_fetch_not_full_and_switch_min_bar_guard(tmp_path):
    """验证：① 本地已有 >= 60 根时同源增量只拉增量(120 根)；② 切源若返回残缺样本不覆写完好缓存。"""
    store = Store(tmp_path)
    monitor = Monitor(store)
    monitor.settings.mode = "live"
    monitor.settings.history.public_fallback_enabled = True
    monitor.settings.history.us_core_provider = "eastmoney"

    # 构造 70 根已有本地东财缓存
    from signaldesk.demo import make_bars

    base_bars = make_bars("NVDA.US", "day", datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc))[-70:]
    store.replace_bars("live", "NVDA.US", "day", base_bars)
    monitor.history_budget.record_provider("live", "NVDA.US", "eastmoney", last_bar_date="2026-11-19")

    # 1) 同源增量更新 -> 传给 eastmoney 的 count 应为 120 而非 1000
    monitor.public_history_sources["eastmoney"].fetch_daily = AsyncMock(return_value=base_bars[-10:])
    _, prov, full_replaced = await monitor._fetch_and_persist_daily(
        "NVDA.US", "live", action="incremental", manual=False
    )
    assert prov == "eastmoney"
    assert full_replaced is False
    assert monitor.public_history_sources["eastmoney"].fetch_daily.call_args.kwargs["count"] == 120

    # 2) 切换到 tencent 时若 tencent 仅返回 5 根残缺数据，必须拒绝覆写既有 70 根完好缓存
    monitor.settings.history.us_core_provider = "tencent"
    monitor.public_history_sources["tencent"].fetch_daily = AsyncMock(return_value=base_bars[-5:])
    monitor.public_history_sources["eastmoney"].fetch_daily = AsyncMock(return_value=[])
    _, prov2, _ = await monitor._fetch_and_persist_daily(
        "NVDA.US", "live", action="incremental", manual=False
    )
    assert prov2 is None
    assert len(store.bars("live", "NVDA.US", "day")) == 70
    store.close()


@pytest.mark.asyncio
async def test_tencent_two_window_rejects_missing_latest_window(tmp_path):
    """验证腾讯两段拼接时若近期窗口失败，绝不返回缺失近两年的截断历史。"""
    store = Store(tmp_path)
    tx = TencentHistorySource(store, min_interval=0.0)
    calls = {"n": 0}

    async def fake_fetch_window(client, tx_code, start_str, end_str, limit):
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            # 早年窗口返回数据
            return {"data": {tx_code: {"qfqday": [["2024-06-03", "100", "102", "103", "99", "10000"]]}}}
        # 近期窗口模拟网络失败
        raise RuntimeError("timeout")

    tx._fetch_window = fake_fetch_window  # type: ignore[method-assign]
    bars = await tx.fetch_daily("600519.SH", count=1000, now=datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc))
    assert bars == []
    store.close()


def test_t3_viewed_still_keeps_stale_update_banner_when_bars_outdated(tmp_path):
    """验证 T3 陈旧缓存点开 2 秒转为 T2 后，只要未拿到最新收盘日线仍保留 stale_frozen=True 更新入口。"""
    store = Store(tmp_path)
    monitor = Monitor(store)
    monitor.settings.mode = "live"
    alloc = Allocation(symbol="AMD.US", watch_only=True, watchlist_groups=["普通"])
    store.set("portfolio:live", [alloc.model_dump()])

    from signaldesk.demo import make_bars
    from signaldesk.indicators import enrich

    old_now = datetime(2026, 10, 15, 22, 0, tzinfo=timezone.utc)
    old_bars = make_bars("AMD.US", "day", old_now)[-80:]
    frame = enrich(old_bars, "day", old_now, monitor.settings.rules, US)
    with monitor.frame_lock:
        monitor.frames[("live", "AMD.US", "day")] = frame

    now = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
    # 模拟用户点开 2 秒上报查看，且该标的未入 T1（假定不在白名单）
    monitor.settings.history.auto_watchlist_groups = ["核心科技"]
    monitor.history_budget.record_view("AMD.US", now_ts=now.timestamp())

    meta = monitor._history_meta_for(alloc, frame, "live", now, confirmed_fresh=False)
    assert meta["tier"] == "T2"
    assert meta["stale_frozen"] is True
    assert meta["lazy_pending"] is False
    store.close()
