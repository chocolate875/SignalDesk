import { useEffect, useRef, useState } from "react";
import { Activity } from "lucide-react";
import "./marketFlow.css";

type Sample<T> = T | { reason: string };
type Flow = {
  demo: boolean;
  currency: string;
  volume_unit: string;
  session: string;
  date: string;
  minutes: number;
  time: string;
  reason?: string;
  funds: Sample<{ large: number; medium: number; small: number; time: string }>;
  line?: Sample<{ points: [string, number][] }>;
  trades: Sample<{
    time: string;
    buy: number; sell: number; neutral: number; total: number; ratio: number | null;
    change: number | null; first: number | null; last: number; trend: string;
  }>;
  book: Sample<{
    label: string; levels: number; ratio: number; time: string;
    bid: number; ask: number; buy: number; sell: number;
  }>;
};

type Totals = { net: number | null; total: number; positive: number; covered: number };
type Overview = {
  demo: boolean;
  reason?: string;
  groups: (Totals & { missing?: Record<string, number>; market: string; currency: string; date: string; sectors: Record<string, Totals> })[];
};

function useVisibleFlow<T>(path: string, delay: number) {
  const ref = useRef<HTMLElement>(null);
  const [sample, setSample] = useState<{ path: string; data?: T; error?: string; refreshing?: boolean }>();
  useEffect(() => {
    let visible = false;
    let timer: number | undefined;
    let request: AbortController | undefined;
    async function load() {
      let nextDelay = delay;
      const current = new AbortController();
      request = current;
      const timeout = window.setTimeout(() => current.abort(), 12000);
      try {
        const response = await fetch("/api/market-flow" + path, { signal: current.signal, cache: "no-store" });
        if (!response.ok) throw new Error();
        const data: T & { refresh_seconds?: number } = await response.json();
        if (data.refresh_seconds) nextDelay = data.refresh_seconds * 1000;
        if (request === current) setSample({ path, data });
      } catch {
        if (request === current) setSample({ path, error: "行情暂不可用，稍后自动重试" });
      } finally {
        window.clearTimeout(timeout);
        if (request === current) timer = window.setTimeout(load, nextDelay);
      }
    }
    function update() {
      request?.abort();
      request = undefined;
      window.clearTimeout(timer);
      if (visible && !document.hidden) {
        // Keep the expanded card in the viewport while switching depth or windows.
        setSample(previous => previous && { ...previous, refreshing: true });
        timer = window.setTimeout(load, 150);
      }
    }
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      update();
    });
    observer.observe(ref.current!);
    document.addEventListener("visibilitychange", update);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", update);
      request?.abort();
      request = undefined;
      window.clearTimeout(timer);
    };
  }, [path, delay]);
  return { ref, ...sample, busy: !!sample && (sample.path !== path || sample.refreshing === true) };
}

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 4 });
const fmt = (n: number) => number.format(n);
function money(n: number | null, signed = true) {
  if (n === null) return "—";
  const unit = Math.abs(n) >= 1e8 ? 1e8 : Math.abs(n) >= 1e4 ? 1e4 : 1;
  return (signed && n > 0 ? "+" : "") + fmt(Number((n / unit).toFixed(2))) +
    (unit === 1e8 ? "亿" : unit === 1e4 ? "万" : "");
}
const pct = (n: number | null) => n === null ? "—" : (n > 0 ? "+" : "") + (n * 100).toFixed(1) + "%";
const tone = (n: number | null) => !n ? "" : n > 0 ? "quote-up" : "quote-down";

function Switch({ values, value, set, unit }: {
  values: number[]; value: number; set: (v: number) => void; unit: string;
}) {
  return <div className="flow-switch" role="group" aria-label={unit === "档" ? "盘口深度" : "成交窗口"}>
    {values.map(v => <button key={v} type="button" aria-pressed={v === value}
      onClick={() => set(v)}>{v}{unit}</button>)}
  </div>;
}

function NetLine({ line }: { line: Flow["line"] }) {
  if (!line) return <p>正在读取全单走势…</p>;
  if ("reason" in line) return <p>全单资金走势 · {line.reason}</p>;
  const { points } = line;
  const values = points.map(p => p[1]);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const y = (v: number) => high === low ? 30 : 54 - (v - low) * 48 / (high - low);
  const coords = values.map((v, i) => i * 280 / (values.length - 1) + "," + y(v)).join(" ");
  const last = points[points.length - 1];
  return <figure className="flow-line">
    <figcaption>当日全单净流入 <strong>{money(last[1])}</strong></figcaption>
    <svg viewBox="0 0 280 60" role="img" aria-label={"全单净流入从 " + money(values[0]) + " 到 " + money(last[1])}>
      <line x1="0" x2="280" y1={y(0)} y2={y(0)} stroke="var(--muted)" strokeDasharray="3 3" />
      <polyline fill="none" stroke="var(--accent)" strokeWidth="2" points={coords} />
    </svg>
    <div className="flow-row"><span>{points[0][0]}</span><span>虚线为零</span><span>{last[0]}</span></div>
  </figure>;
}

function FlowBody({ data, levels, setLevels, open, setOpen }: {
  data: Flow; open: boolean; setOpen: (open: boolean) => void; levels: number; setLevels: (n: number) => void;
}) {
  const { funds, book, trades, line } = data;
  const contrast = !("reason" in funds) && !("reason" in trades) && trades.neutral <= 0.5
    && trades.ratio !== null && Math.abs(trades.ratio) >= 0.1 && trades.ratio * funds.large < 0;
  return <>
    <div className="flow-verdict">
      <strong>{"reason" in trades ? trades.reason : trades.trend}</strong>
      {contrast && <div className="flow-source">短线成交方向与当日大单净流向相反</div>}
      {!("reason" in trades) && <div className="flow-row">
        <span>近 {data.minutes} 分钟涨跌 <b className={tone(trades.change)}>{pct(trades.change)}</b></span>
        <span>逐笔估算 {money(trades.total, false)}</span>
      </div>}
    </div>
    <div className="flow-row">
      <span>当日大单</span>
      {"reason" in funds ? funds.reason : <strong className={tone(funds.large)}>
        {funds.large > 0 ? "净流入 " : funds.large < 0 ? "净流出 " : "净额 "}{money(Math.abs(funds.large), false)}
      </strong>}
    </div>
    {!("reason" in trades) && <div className="flow-row">
      <span>近 {data.minutes} 分钟买卖差额比</span>
      <strong>{trades.ratio === null ? "方向不明" : pct(trades.ratio)}</strong>
    </div>}
    <div className="flow-row">
      <span>{"reason" in book ? "当前盘口" : book.levels === 5 ? "五档盘口" : "一档盘口"}</span>
      {"reason" in book ? book.reason : <strong>{book.label} · {pct(book.ratio)}</strong>}
    </div>
    <div className="flow-source flow-times">
      <span>{data.demo ? "演示" : data.session + " · " + data.date} · {data.currency}</span>
      {!("reason" in funds) && <span>资金 {funds.time}</span>}
      {!("reason" in trades) && <span>末笔 {trades.time}</span>}
      {!("reason" in book) && <span>盘口 {book.time}</span>}
    </div>
    <details open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>资金走势与盘口明细</summary>
      {!("reason" in funds) && <div className="flow-row">
        <span>中单净额 {money(funds.medium)}</span><span>小单净额 {money(funds.small)}</span>
      </div>}
      {open && <NetLine line={line} />}
      {!("reason" in trades) && <>
        <div className="flow-row"><span>买向 {money(trades.buy, false)}</span><span>卖向 {money(trades.sell, false)}</span></div>
        {trades.ratio !== null && <p>方向明确的成交额中，买向占 {((1 + trades.ratio) * 50).toFixed(1)}%，卖向占 {((1 - trades.ratio) * 50).toFixed(1)}%。</p>}
        <p>中性及未知占 {(100 * trades.neutral).toFixed(1)}% · 成交价 {trades.first === null ? "—" : fmt(trades.first)} → {fmt(trades.last)}</p>
      </>}
      <div className="flow-row"><strong>挂单深度</strong>
        <Switch values={[1, 5]} value={levels} set={setLevels} unit="档" />
      </div>
      {"reason" in book ? <p>{book.reason}</p> : <>
        {levels !== book.levels && <p>五档不完整，仅展示一档</p>}
        <div className="flow-row"><span>买一 {fmt(book.bid)}</span><span>卖一 {fmt(book.ask)}</span><span>价差 {fmt(book.ask - book.bid)}</span></div>
        <div className="flow-row"><span>买量 {fmt(book.buy)} {data.volume_unit}</span><span>卖量 {fmt(book.sell)} {data.volume_unit}</span></div>
      </>}
      {data.volume_unit === "手" && <p>沪深逐笔成交额按每手 100 股估算，盘口数量以手显示。</p>}
      <p>大单无法识别机构，挂单可撤。末笔显示成交时间，盘口显示本机接收时间，均按交易所时区显示。</p>
      <p>成交按方向已知的金额、盘口按挂单量计算买卖差占双方合计的比例。相差至少 10% 才标出偏向，涨跌不足 0.1% 视为持平。仅描述已发生的变化。</p>
    </details>
  </>;
}

export function MarketFlowCard({ symbol }: { symbol: string }) {
  const [minutes, setMinutes] = useState(5);
  const [levels, setLevels] = useState(1);
  const [open, setOpen] = useState(false);
  const { ref, data, error, busy } = useVisibleFlow<Flow>(
    `/${encodeURIComponent(symbol)}?minutes=${minutes}&levels=${levels}&include_line=${open}`, 5000,
  );
  return <section ref={ref} className="insp-card flow-card" aria-label="资金与盘口" aria-busy={busy}>
    <div className="insp-card-head">
      <h3>资金与盘口{busy && <span className="flow-source">更新中</span>}</h3>
      <Switch values={[1, 5, 15]} value={minutes} set={setMinutes} unit="分" />
    </div>
    {data && !data.reason
      ? <FlowBody data={data} levels={levels} setLevels={setLevels} open={open} setOpen={setOpen} />
      : <p>{error || data?.reason || "正在读取资金与盘口…"}</p>}
  </section>;
}

function PoolRow({ name, row }: { name: string; row: Totals }) {
  return <div className="flow-row">
    <strong>{name}</strong>
    <strong className={tone(row.net)}>{money(row.net)}</strong>
    <span>{row.covered ? "净流入 " + row.positive + " 家 · " : ""}覆盖 {row.covered}/{row.total}</span>
  </div>;
}

export function MarketFlowOverview() {
  const { ref, data, error, busy } = useVisibleFlow<Overview>("", 15000);
  return <section ref={ref} className="flow-card flow-overview" aria-label="自选池大单净额" aria-busy={busy}>
    <div className="insp-card-head">
      <h3><Activity size={16} />自选池大单净额</h3>
      <span>{data?.demo ? "演示 · " : ""}{" "}{busy ? "更新中" : "仅统计有数据的自选标的"}</span>
    </div>
    {!data || data.reason || !data.groups.length
      ? <p>{error || data?.reason || (data ? "尚无自选标的" : "正在读取自选池…")}</p>
      : data.groups.map(group => <details key={group.market + group.currency}>
        <summary>{group.market} · {group.currency} · {group.date}
          <PoolRow name="大单净额" row={group} />
        </summary>
        {group.missing && <p>{Object.entries(group.missing).map(([reason, count]) =>
          `${reason} ${count} 家`).join(" · ")}</p>}
        {Object.entries(group.sectors).map(([name, row]) => <PoolRow key={name} name={name} row={row} />)}
      </details>)}
  </section>;
}
