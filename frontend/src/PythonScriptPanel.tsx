import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  CheckCircle2,
  Code2,
  FileCode2,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import MarkdownView from "./MarkdownView";
import type {
  CausalityCheckResult,
  LocalScriptsList,
  ScriptConfigError,
  ScriptDeclaredConfig,
} from "./types";

type ApiFn = <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>;

export type ScriptLoadedEvent = {
  filename: string;
  code: string;
  declared_universe?: string[];
  declared_config?: ScriptDeclaredConfig;
  declared_config_errors?: ScriptConfigError[];
  source: "init" | "select" | "template" | "external" | "save";
};

type LocalScriptReadResponse = {
  filename: string;
  code: string;
  code_hash?: string;
  declared_universe?: string[];
  declared_config?: ScriptDeclaredConfig;
  declared_config_errors?: ScriptConfigError[];
};

type Props = {
  api: ApiFn;
  active?: boolean;
  filename: string;
  code: string;
  hypothesis: string;
  running: boolean;
  dirty?: boolean;
  causalityResult: CausalityCheckResult | null;
  onChangeFilename: (name: string) => void;
  onChangeCode: (code: string) => void;
  beforeSave?: () => boolean;
  onScriptLoaded?: (evt: ScriptLoadedEvent) => void;
  onChangeHypothesis: (hyp: string) => void;
  onRunScript: () => void;
  onCheckCausality: () => void;
  checkingCausality: boolean;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
};

export default function PythonScriptPanel({
  api,
  active = true,
  filename,
  code,
  hypothesis,
  running,
  dirty = false,
  causalityResult,
  onChangeFilename,
  onChangeCode,
  beforeSave,
  onScriptLoaded,
  onChangeHypothesis,
  onRunScript,
  onCheckCausality,
  checkingCausality,
  onNotice,
  onError,
}: Props) {
  const [list, setList] = useState<LocalScriptsList | null>(null);
  const [saving, setSaving] = useState(false);
  const [pendingExternal, setPendingExternal] = useState<LocalScriptReadResponse | null>(null);
  const [docsOpen, setDocsOpen] = useState(false);
  const [docsLoading, setDocsLoading] = useState(false);
  const [docsContent, setDocsContent] = useState("");
  const [docsQuery, setDocsQuery] = useState("");
  const [confirmDeleteFile, setConfirmDeleteFile] = useState<string | null>(null);

  useEffect(() => {
    if (!confirmDeleteFile) return;
    const t = window.setTimeout(() => setConfirmDeleteFile(null), 5000);
    return () => window.clearTimeout(t);
  }, [confirmDeleteFile]);

  const openOfflineDocs = useCallback(async () => {
    setDocsOpen(true);
    if (docsContent) return;
    setDocsLoading(true);
    try {
      const res = await api<{ title: string; content: string }>("/backtest/docs/python-guide");
      setDocsContent(res.content || "");
    } catch (err) {
      setDocsContent(`加载离线开发手册失败：${err instanceof Error ? err.message : "请检查本地 docs/python-strategy-guide.md"}`);
    } finally {
      setDocsLoading(false);
    }
  }, [api, docsContent]);

  const codeRef = useRef(code);
  codeRef.current = code;
  const filenameRef = useRef(filename);
  filenameRef.current = filename;
  const diskRef = useRef<{ filename: string; code: string; hash: string } | null>(null);
  const initializedRef = useRef(false);

  const applyLoadedScript = useCallback(
    (evt: ScriptLoadedEvent, diskHash?: string) => {
      onChangeFilename(evt.filename);
      onChangeCode(evt.code);
      onScriptLoaded?.(evt);
      setPendingExternal(null);
      if (diskHash) {
        diskRef.current = { filename: evt.filename, code: evt.code, hash: diskHash };
      } else if (evt.source === "template") {
        diskRef.current = null;
      }
    },
    [onChangeCode, onChangeFilename, onScriptLoaded],
  );

  const syncWithDisk = useCallback(
    async (opts?: { silent?: boolean; forceReload?: boolean }) => {
      try {
        const res = await api<LocalScriptsList>("/backtest/scripts");
        setList(res);

        // 首次载入且代码为空：优先载入本地已有 .py 文件，否则载入首个示范模板
        if (!initializedRef.current && !codeRef.current.trim()) {
          initializedRef.current = true;
          if (res.starters.length > 0) {
            const first = res.starters[0];
            applyLoadedScript({
              filename: first.id,
              code: first.code,
              declared_universe: first.declared_universe,
              declared_config: first.declared_config,
              declared_config_errors: first.declared_config_errors,
              source: "init",
            });
          }
          return;
        }
        initializedRef.current = true;

        // 检查当前选中的本地 .py 是否被外部（IDE / Agent）修改
        const curFile = filenameRef.current.trim();
        if (!curFile) return;
        const matched = res.files.find((f) => f.filename === curFile);
        if (!matched) return;

        const prevDisk = diskRef.current;
        const hashChanged =
          !prevDisk || prevDisk.filename !== curFile || prevDisk.hash !== matched.code_hash;
        if (!hashChanged && !opts?.forceReload) return;

        // 若此前是从示范模板载入且本地恰好存在同名 .py，只有显式刷新或已有盘面追踪时同步，避免误覆盖
        if (!prevDisk && !opts?.forceReload) {
          const isStarterSameName = res.starters.some((s) => s.id === curFile && s.code === codeRef.current);
          if (isStarterSameName) return;
        }

        const fresh = await api<LocalScriptReadResponse>(
          `/backtest/scripts/${encodeURIComponent(curFile)}`,
        );
        if (fresh.code === codeRef.current) {
          diskRef.current = {
            filename: fresh.filename,
            code: fresh.code,
            hash: fresh.code_hash || matched.code_hash,
          };
          setPendingExternal(null);
          return;
        }

        const hasUnsavedLocalEdits =
          Boolean(prevDisk && prevDisk.filename === curFile && codeRef.current !== prevDisk.code);
        if (hasUnsavedLocalEdits && !opts?.forceReload) {
          setPendingExternal(fresh);
          return;
        }

        applyLoadedScript(
          {
            filename: fresh.filename,
            code: fresh.code,
            declared_universe: fresh.declared_universe,
            declared_config: fresh.declared_config,
            declared_config_errors: fresh.declared_config_errors,
            source: "external",
          },
          fresh.code_hash || matched.code_hash,
        );
        if (!opts?.silent) {
          onNotice(`检测到外部修改「${fresh.filename}」，已同步代码与参数`);
        }
      } catch (err) {
        if (!opts?.silent) {
          onError(err instanceof Error ? err.message : "读取本地策略脚本目录失败");
        }
      }
    },
    [api, applyLoadedScript, onError, onNotice],
  );

  useEffect(() => {
    void syncWithDisk({ silent: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 窗口切回焦点或脚本页激活期间，轻量探测磁盘 .py 外部变更并自动同步
  useEffect(() => {
    if (!active) return;
    const onFocusOrVisible = () => {
      if (document.visibilityState === "visible") {
        void syncWithDisk({ silent: false });
      }
    };
    window.addEventListener("focus", onFocusOrVisible);
    document.addEventListener("visibilitychange", onFocusOrVisible);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void syncWithDisk({ silent: false });
      }
    }, 3000);
    return () => {
      window.removeEventListener("focus", onFocusOrVisible);
      document.removeEventListener("visibilitychange", onFocusOrVisible);
      window.clearInterval(timer);
    };
  }, [active, syncWithDisk]);

  const handleOpenLocal = async (fname: string) => {
    try {
      const res = await api<LocalScriptReadResponse>(
        `/backtest/scripts/${encodeURIComponent(fname)}`,
      );
      applyLoadedScript(
        {
          filename: res.filename,
          code: res.code,
          declared_universe: res.declared_universe,
          declared_config: res.declared_config,
          declared_config_errors: res.declared_config_errors,
          source: "select",
        },
        res.code_hash || "",
      );
      onNotice(`已载入本地脚本 ${res.filename}`);
    } catch (err) {
      onError(err instanceof Error ? err.message : "读取脚本失败");
    }
  };

  const handleSave = async () => {
    if (beforeSave && !beforeSave()) return;
    if (!filename.trim() || !code.trim()) return;
    setSaving(true);
    try {
      const res = await api<{
        ok: boolean;
        script: {
          filename: string;
          code_hash?: string;
          declared_universe?: string[];
          declared_config?: ScriptDeclaredConfig;
          declared_config_errors?: ScriptConfigError[];
        };
        scripts: LocalScriptsList;
      }>("/backtest/scripts", {
        method: "POST",
        body: JSON.stringify({ filename: filename.trim(), code, overwrite: true }),
      });
      setList(res.scripts);
      applyLoadedScript(
        {
          filename: res.script.filename,
          code,
          declared_universe: res.script.declared_universe,
          declared_config: res.script.declared_config,
          declared_config_errors: res.script.declared_config_errors,
          source: "save",
        },
        res.script.code_hash || "",
      );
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
      if (diskRef.current?.filename === fname) {
        diskRef.current = null;
      }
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
            void syncWithDisk({ silent: false, forceReload: true });
            onNotice("已重新扫描策略脚本目录");
          }}
        >
          <RefreshCw size={12} aria-hidden="true" />
        </button>
      </div>

      {pendingExternal && (
        <div className="py-external-sync-bar" role="status">
          <span>磁盘「{pendingExternal.filename}」已更新</span>
          <button
            type="button"
            className="bt-link-btn"
            onClick={() => {
              applyLoadedScript(
                {
                  filename: pendingExternal.filename,
                  code: pendingExternal.code,
                  declared_universe: pendingExternal.declared_universe,
                  declared_config: pendingExternal.declared_config,
                  source: "external",
                },
                pendingExternal.code_hash || "",
              );
              onNotice(`已同步磁盘最新版「${pendingExternal.filename}」`);
            }}
          >
            载入最新版
          </button>
        </div>
      )}

      {list && list.files.length > 0 && (
        <div className="py-file-group">
          <span className="py-sub-label">本地 .py 文件（可直接由 IDE / Agent 编辑）</span>
          <div className="py-chip-list">
            {list.files.map((f) => (
              <span
                key={f.filename}
                className={`py-file-pill ${confirmDeleteFile === f.filename ? "confirming" : ""}`}
              >
                <button
                  type="button"
                  className={filename === f.filename ? "active" : ""}
                  onClick={() => handleOpenLocal(f.filename)}
                  title={f.summary || f.filename}
                >
                  {f.filename}
                </button>
                {confirmDeleteFile === f.filename ? (
                  <span className="py-del-inline-confirm" role="group" aria-label={`确认删除 ${f.filename}`}>
                    <button
                      type="button"
                      className="py-del-yes"
                      onClick={() => {
                        setConfirmDeleteFile(null);
                        void handleDelete(f.filename);
                      }}
                    >
                      确认删
                    </button>
                    <button
                      type="button"
                      className="py-del-no"
                      onClick={() => setConfirmDeleteFile(null)}
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    className="py-del-x"
                    aria-label={`删除 ${f.filename}`}
                    title={`删除本地脚本 ${f.filename}（需二次确认）`}
                    onClick={() => setConfirmDeleteFile(f.filename)}
                  >
                    <Trash2 size={11} aria-hidden="true" />
                  </button>
                )}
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
                  applyLoadedScript({
                    filename: st.id,
                    code: st.code,
                    declared_universe: st.declared_universe,
                    declared_config: st.declared_config,
                    declared_config_errors: st.declared_config_errors,
                    source: "template",
                  });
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
            <Code2 size={12} aria-hidden="true" /> def on_bar(ctx) → <code>weights / orders</code>
          </span>
          <button
            type="button"
            className="bt-link-btn py-docs-btn"
            onClick={() => void openOfflineDocs()}
            title="离线查阅 Python 策略开发手册（Context API、费率、分批建仓与示例）"
          >
            <BookOpen size={12} aria-hidden="true" />
            <span>开发文档</span>
          </button>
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

      {causalityResult && (causalityResult.checked || !causalityResult.passed) && (
        <div className={`py-causality-box ${causalityResult.passed ? "ok" : "err"}`}>
          {causalityResult.passed ? (
            <CheckCircle2 size={14} aria-hidden="true" />
          ) : (
            <ShieldAlert size={14} aria-hidden="true" />
          )}
          <div>
            {causalityResult.reason}
            {causalityResult.cut_dates?.length ? (
              <details>
                <summary>查看抽查范围</summary>
                <div>截断日 {causalityResult.cut_dates.join("、")}</div>
                <div>量价扰动从 {causalityResult.perturbed_after} 后开始</div>
                <div>{causalityResult.limitations}</div>
              </details>
            ) : null}
          </div>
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
          className={`bt-primary-btn compact ${dirty ? "is-dirty" : ""}`}
          disabled={running || !code.trim()}
          onClick={onRunScript}
        >
          <Play size={13} aria-hidden="true" />
          <span>{running ? "沙箱运行中…" : dirty ? "更新回测" : "运行 Python 策略"}</span>
        </button>
      </div>

      {docsOpen && (
        <div
          className="modal-shade"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setDocsOpen(false);
          }}
        >
          <section className="small-modal py-docs-modal" role="dialog" aria-modal="true" aria-label="Python 策略开发手册">
            <header className="modal-header">
              <div>
                <span className="eyebrow">OFFLINE STRATEGY GUIDE</span>
                <h2>Python 策略开发手册</h2>
              </div>
              <button
                type="button"
                className="icon-button"
                onClick={() => setDocsOpen(false)}
                aria-label="关闭开发文档"
              >
                <X size={20} />
              </button>
            </header>
            <div className="py-docs-toolbar">
              <input
                type="text"
                className="py-input"
                value={docsQuery}
                onChange={(e) => setDocsQuery(e.target.value)}
                placeholder="筛选关键字（如 orders / tranches / custom_fee / ctx.cash / longbridge）"
                aria-label="搜索开发文档关键字"
              />
              <span className="muted">本地离线文档 · docs/python-strategy-guide.md</span>
            </div>
            <div className="py-docs-body">
              {docsLoading ? (
                <p className="muted">正在载入离线开发手册…</p>
              ) : (
                <MarkdownView
                  markdown={
                    docsQuery.trim()
                      ? docsContent
                          .split(/\n(?=## )/)
                          .filter((sec) => sec.toLowerCase().includes(docsQuery.trim().toLowerCase()))
                          .join("\n\n") || "未匹配到包含该关键字的章节。"
                      : docsContent
                  }
                  onUseExampleCode={(exCode, exName) => {
                    applyLoadedScript({
                      filename: exName,
                      code: exCode,
                      source: "template",
                    });
                    setDocsOpen(false);
                    onNotice(`已从开发手册载入示例「${exName}」`);
                  }}
                />
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
