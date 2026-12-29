import { useEffect, useState } from "react";
import { Send } from "lucide-react";
import { api } from "./types";
import "./pushSettings.css";

const channels = {
  desktop: "桌面", qq: "QQ", serverchan: "Server酱", bark: "Bark",
};
const events = {
  price_target: "目标观察价", price_stop: "计划失效价", technical: "技术信号", closing_digest: "收盘摘要",
};
type Name = keyof typeof channels;
type EventKey = keyof typeof events;
type Options = { events: EventKey[]; detail: "full" | "brief" | "private"; merge: boolean };
type Settings = {
  desktop_notifications: boolean;
  pause_ordinary: boolean;
  qq: { enabled: boolean; app_id: string; target_openid: string; target_kind: string };
  push: Record<Name, Options> & { serverchan_enabled: boolean; bark_enabled: boolean };
};
const names = Object.keys(channels) as Name[];
type Receipt = { channel: string; result: string; status: string };
const modes = {
  full: "详细 · 显示行情、时间和触发依据",
  brief: "精简 · 只显示标的、事件和时间",
  private: "隐私 · 仅提示有事项待查看",
};
type Props = {
  settings: Settings;
  configured: Record<string, boolean>;
  patch: (section: string | null, field: string, value: unknown) => void;
  secrets: Record<string, string>;
  setSecret: (name: string, value: string) => void;
  busy: boolean;
  save: () => Promise<boolean>;
};

export default function PushSettings({ settings, configured, patch, secrets, setSecret, busy, save }: Props) {
  const [name, select] = useState<Name>("desktop");
  const [testing, setTesting] = useState(false);
  const [results, setResults] = useState<Record<string,string>>({});
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  useEffect(() => {
    api<Receipt[]>("/deliveries").then(setReceipts).catch(() => setReceipts([]));
  }, []);
  const { push, qq } = settings;
  const enabled = (key: Name) => key === "desktop" ? settings.desktop_notifications
    : key === "qq" ? qq.enabled : push[`${key}_enabled`];
  function enable(key: Name, value: boolean) {
    if (key === "desktop") patch(null, "desktop_notifications", value);
    else if (key === "qq") patch("qq", "enabled", value);
    else patch("push", key + "_enabled", value);
  }
  const options = push[name];
  const last = receipts.find(row => row.channel === name);
  const secretLabel = name === "serverchan" ? "SendKey（Turbo）" : name === "bark" ? "设备密钥（api.day.app）" : "AppSecret";
  async function test() {
    setTesting(true);
    try {
      if (!(await save())) return;
      const result = await api<{detail:string}>("/channels/" + name + "/test", {method: "POST"});
      setResults(prev => ({...prev, [name]: result.detail}));
    } catch (error) {
      setResults(prev => ({...prev, [name]: error instanceof Error ? error.message : "测试失败，请重试"}));
    } finally {
      setTesting(false);
    }
  }
  return <div className="push-settings">
    <h3>消息推送</h3>
    <p>按渠道勾选提醒。演示模式仅支持手动测试。</p>
    <table aria-label="按提醒类型选择推送渠道">
      <thead><tr><th scope="col">提醒类型</th>
        {names.map(key => <th key={key} scope="col">{channels[key]}</th>)}
      </tr></thead>
      <tbody>
        <tr className="push-enable"><th scope="row">启用渠道</th>
          {names.map(key => <td key={key}><input type="checkbox" aria-label={"启用" + channels[key]}
            checked={enabled(key)} onChange={e => enable(key, e.target.checked)} /></td>)}
        </tr>
        {(Object.keys(events) as EventKey[]).map(kind => <tr key={kind}>
          <th scope="row">{events[kind]}</th>
          {names.map(key => <td key={key}><input type="checkbox"
            aria-label={channels[key] + " · " + events[kind]} disabled={!enabled(key)}
            checked={enabled(key) && push[key].events.includes(kind)}
            onChange={e => patch("push", key, { ...push[key], events: e.target.checked
              ? [...push[key].events, kind] : push[key].events.filter(k => k !== kind) })}/></td>)}
        </tr>)}
      </tbody>
    </table>
    <label className="push-pause"><input type="checkbox" checked={settings.pause_ordinary}
      onChange={e => patch(null, "pause_ordinary", e.target.checked)}/>暂停普通提醒，失效价仍按上表发送</label>
    <div className="push-tabs" role="group" aria-label="渠道设置">
      {names.map(key => <button key={key} type="button" aria-pressed={name === key}
        onClick={() => select(key)}>{channels[key]}</button>)}
    </div>
    <div key={name}>
      {name === "qq" && <div className="field-grid">
        <label className="field">AppID<input value={qq.app_id} onChange={e => patch("qq", "app_id", e.target.value)} /></label>
        <label className="field">接收目标<select value={qq.target_kind} onChange={e => patch("qq","target_kind",e.target.value)}>
          <option value="user">本人 QQ 单聊</option><option value="group">指定 QQ 群</option>
        </select></label>
      </div>}
      <div className={name === "qq" ? "field-grid" : ""}>
      {name === "qq" && <label className="field">目标 OpenID<input value={qq.target_openid} placeholder="与当前 AppID 绑定"
          onChange={e => patch("qq","target_openid",e.target.value)} /></label>}
      {name !== "desktop" && <label className="field">{secretLabel}
        <input type="password" autoComplete="new-password" value={secrets[name] || ""}
          placeholder={configured[name] ? "已保存，留空保持不变" : "仅填写密钥，不含网址"}
          onChange={e => setSecret(name,e.target.value)} />
      </label>}
      </div>
      <div className="field-grid">
        <label className="field">消息内容<select value={options.detail}
          onChange={e => patch("push", name, {...options, detail:e.target.value})}>
          <option value="full">详细</option><option value="brief">精简</option><option value="private">隐私</option>
        </select></label>
        <label className="field">发送方式<select value={options.merge ? "merge" : "single"}
          onChange={e => patch("push", name, {...options, merge:e.target.value === "merge"})}>
          <option value="merge">智能合并</option><option value="single">逐条发送</option>
        </select></label>
      </div>
      <p>{modes[options.detail]}。{options.merge && "普通技术信号合并，点位穿越立即发送。"}</p>
      {name === "desktop" && <p>桌面通知需要托盘运行，系统勿扰模式可能影响显示。</p>}
      {name === "qq" && <p>请使用 QQ 官方机器人授权的单聊或群 OpenID，不能填写 QQ 号或群号。</p>}
      {!enabled(name) ? <p>在上表启用{channels[name]}后可测试。</p> :
        name !== "desktop" && !configured[name] && !secrets[name]?.trim() &&
        <p role="status">尚未配置{channels[name]}密钥，无法发送。</p>}
      <button className="button secondary" type="button" disabled={busy || testing || !enabled(name)}
        onClick={test}><Send size={14}/>{testing ? "正在测试…" : "保存设置并测试" + channels[name]}</button>
      <p role="status">{results[name] || (last ? "最近投递 · " + (last.result || "等待发送") : "尚无投递记录")}</p>
    </div>
  </div>;
}
