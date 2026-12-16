import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Code2,
  FileCode2,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import type { CausalityCheckResult, LocalScriptsList } from "./types";

type ApiFn = <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>;

type Props = {
  api: ApiFn;
  filename: string;
  code: string;
  hypothesis: string;
  running: boolean;
  causalityResult: CausalityCheckResult | null;
  onChangeFilename: (name: string) => void;
  onChangeCode: (code: string) => void;
  onChangeHypothesis: (hyp: string) => void;
  onRunScript: () => void;
  onCheckCausality: () => void;
  checkingCausality: boolean;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
};

export default function PythonScriptPanel({
  api,
  filename,
  code,
  hypothesis,
  running,
  causalityResult,
  onChangeFilename,
  onChangeCode,
  onChangeHypothesis,
  onRunScript,
  onCheckCausality,
  checkingCausality,
  onNotice,
  onError,
}: Props) {
  const [list, setList] = useState<LocalScriptsList | null>(null);
  const [saving, setSaving] = useState(false);

  const loadScripts = useCallback(async () => {
    try {
      const res = await api<LocalScriptsList>("/backtest/scripts");
      setList(res);
      if (!code.trim() && res.starters.length > 0) {
        onChangeFilename(res.starters[0].id);
        onChangeCode(res.starters[0].code);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : "读取本地策略脚本目录失败");
    }
  }, [api, code, onChangeCode, onChangeFilename, onError]);

  useEffect(() => {
    void loadScripts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleOpenLocal = async (fname: string) => {
    try {
      const res = await api<{ filename: string; code: string }>(
        `/backtest/scripts/${encodeURIComponent(fname)}`,
      );
      onChangeFilename(res.filename);
      onChangeCode(res.code);
      onNotice(`已载入本地脚本 ${res.filename}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "读取脚本失败");
    }
  };

  const handleSave = async () => {
    if (!filename.trim() || !code.trim()) return;
    setSaving(true);
    try {
      const res = await api<{ ok: boolean; script: { filename: string }; scripts: LocalScriptsList }>(
        "/backtest/scripts",
        {
          method: "POST",
          body: JSON.stringify({ filename: filename.trim(), code, overwrite: true }),
        },
      );
      setList(res.scripts);
      onChangeFilename(res.script.filename);
      onNotice(`已保存至本地策略目录：${res.script.filename}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "保存脚本失败");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (fname: string) => {
    try {
      const res = await api<{ ok: boolean; scripts: LocalScriptsList }>(
        `/backtest/scripts/${encodeURIComponent(fname)}`,
        { method: "DELETE" },
      );
      setList(res.scripts);
      onNotice(`已删除本地脚本 ${fname}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "删除脚本失败");
    }
  };

  return (
    <div className="py-studio">
      <div className="py-dir-hint" title={list?.directory ?? ""}>
        <FileCode2 size={13} aria-hidden="true" />
        <span>
          策略目录：{list?.directory ?? "项目目录/strategies（可在「设置 → 运行方式」自定义）"}
        </span>
        <button
          type="button"
          className="py-dir-refresh"
          title="重新扫描本地策略目录（IDE / Agent 修改后点此刷新）"
          aria-label="刷新策略目录"
          onClick={() => {
            void loadScripts();
            onNotice("已重新扫描策略脚本目录");
          }}
        >
          <RefreshCw size={12} aria-hidden="true" />
        </button>
      </div>

      {list && list.files.length > 0 && (
        <div className="py-file-group">
          <span className="py-sub-label">本地 .py 文件（可直接由 IDE / Agent 编辑）</span>
          <div className="py-chip-list">
            {list.files.map((f) => (
              <span key={f.filename} className="py-file-pill">
                <button
                  type="button"
                  className={filename === f.filename ? "active" : ""}
                  onClick={() => handleOpenLocal(f.filename)}
                  title={f.summary || f.filename}
                >
                  {f.filename}
                </button>
                <button
                  type="button"
                  className="py-del-x"
                  aria-label={`删除 ${f.filename}`}
                  onClick={() => handleDelete(f.filename)}
                >
                  <Trash2 size={11} aria-hidden="true" />
                </button>
              </span>
            ))}
          </div>
        </div>
      )}

      {list && list.starters.length > 0 && (
        <div className="py-file-group">
          <span className="py-sub-label">示范模板（一键载入）</span>
          <div className="py-chip-list">
            {list.starters.map((st) => (
              <button
                key={st.id}
                type="button"
                className={`bt-chip-btn ${filename === st.id ? "active" : ""}`}
                title={st.description}
                onClick={() => {
                  onChangeFilename(st.id);
                  onChangeCode(st.code);
                  onNotice(`已载入示范模板「${st.title}」`);
                }}
              >
                {st.title}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="py-file-row">
        <input
          type="text"
          className="py-input"
          value={filename}
          onChange={(e) => onChangeFilename(e.target.value)}
          placeholder="my_strategy.py"
          aria-label="策略脚本文件名"
        />
        <button
          type="button"
          className="bt-chip-btn"
          disabled={saving || !filename.trim() || !code.trim()}
          onClick={handleSave}
        >
          <Save size={12} aria-hidden="true" />
          <span>{saving ? "保存中…" : "保存 .py"}</span>
        </button>
      </div>

      <input
        type="text"
        className="py-input"
        value={hypothesis}
        onChange={(e) => onChangeHypothesis(e.target.value)}
        placeholder="研究假设（选填，自动记入实验账本）"
        aria-label="本次实验研究假设"
      />

      <div className="py-editor-wrap">
        <div className="py-editor-bar">
          <span>
            <Code2 size={12} aria-hidden="true" /> def on_bar(ctx) → <code>{"{symbol: weight}"}</code>
          </span>
          <span className="py-editor-hint">纯多头 0~1 · 独立子进程沙箱</span>
        </div>
        <textarea
          className="py-editor"
          rows={11}
          spellCheck={false}
          value={code}
          onChange={(e) => onChangeCode(e.target.value)}
          aria-label="Python 策略代码"
        />
      </div>

      {causalityResult?.checked && (
        <div className={`py-causality-box ${causalityResult.passed ? "ok" : "err"}`}>
          {causalityResult.passed ? (
            <CheckCircle2 size={14} aria-hidden="true" />
          ) : (
            <ShieldAlert size={14} aria-hidden="true" />
          )}
          <span>{causalityResult.reason}</span>
        </div>
      )}

      <div className="py-actions">
        <button
          type="button"
          className="bt-link-btn"
          disabled={checkingCausality || running || !code.trim()}
          onClick={onCheckCausality}
        >
          <ShieldCheck size={13} aria-hidden="true" />
          <span>{checkingCausality ? "体检中…" : "未来函数体检"}</span>
        </button>
        <button
          type="button"
          className="bt-primary-btn compact"
          disabled={running || !code.trim()}
          onClick={onRunScript}
        >
          <Play size={13} aria-hidden="true" />
          <span>{running ? "沙箱运行中…" : "运行 Python 策略"}</span>
        </button>
      </div>
    </div>
  );
}
