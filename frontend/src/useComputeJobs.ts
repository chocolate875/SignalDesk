import type { WorkbenchConfig } from "./types";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

export type ComputeJobKind =
  | "strategy_backtest"
  | "strategy_compare"
  | "python_script"
  | "causality_check"
  | "horizon_matrix"
  | "factor_audit";

export type ComputeJobTarget = {
  subView: "builtin" | "scripts";
  stageTab?: string;
};

export type ComputeJobEntry = {
  job_id: string;
  kind: ComputeJobKind;
  title: string;
  script_file?: string;
  status: "running" | "done" | "error";
  progress: number;
  stage: string;
  detail: string;
  elapsed_sec: number;
  error?: string;
  result?: unknown;
  restore?: WorkbenchConfig;
  recovered?: boolean;
  target?: ComputeJobTarget;
};

export type StartComputeJobOptions<T = unknown> = {
  kind: ComputeJobKind;
  title: string;
  payload: Record<string, unknown>;
  target?: ComputeJobTarget;
  onProgress?: (job: ComputeJobEntry) => void;
  onDone?: (result: T, job: ComputeJobEntry) => void;
  onError?: (reason: string, job: ComputeJobEntry) => void;
};

export type ComputeJobsController = {
  restoring: boolean;
  jobs: ComputeJobEntry[];
  runningJobs: ComputeJobEntry[];
  startJob: <T = unknown>(opts: StartComputeJobOptions<T>) => Promise<string | null>;
  cancelOrDismiss: (jobId: string) => Promise<void>;
  clearFinished: () => Promise<void>;
  getRunningByKind: (kind: ComputeJobKind, subView?: "builtin" | "scripts") => ComputeJobEntry | null;
};

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type HandlerBag = {
  onProgress?: (job: ComputeJobEntry) => void;
  onDone?: (result: unknown, job: ComputeJobEntry) => void;
  onError?: (reason: string, job: ComputeJobEntry) => void;
};

export const COMPUTE_JOB_KIND_LABEL: Record<ComputeJobKind, string> = {
  strategy_backtest: "策略回测",
  strategy_compare: "多方案 PK",
  python_script: "脚本回测",
  causality_check: "因果体检",
  horizon_matrix: "多起点",
  factor_audit: "因子体检",
};

function defaultTargetFor(kind: ComputeJobKind): ComputeJobTarget {
  switch (kind) {
    case "python_script":
    case "causality_check":
      return { subView: "scripts", stageTab: "curve" };
    case "factor_audit":
      return { subView: "builtin", stageTab: "factors" };
    case "strategy_compare":
      return { subView: "builtin", stageTab: "compare" };
    case "horizon_matrix":
      return { subView: "builtin", stageTab: "horizons" };
    default:
      return { subView: "builtin", stageTab: "curve" };
  }
}

// Only routing metadata survives a refresh. Source code and results stay on the local server.
const routingKey = "sd-running-jobs";
type Routes = Record<string, { kind: ComputeJobKind; target: ComputeJobTarget }>;
function routes(): Routes {
  try { return JSON.parse(sessionStorage.getItem(routingKey) || "{}") ?? {}; }
  catch { return {}; }
}
function remember(id: string, route?: Routes[string]) {
  const saved = routes();
  if (route) saved[id] = route;
  else delete saved[id];
  try { sessionStorage.setItem(routingKey, JSON.stringify(saved)); } catch { /* private browsing */ }
}

export function useComputeJobs(api: ApiFn, enabled: boolean): ComputeJobsController {
  const [restoring, setRestoring] = useState(true);
  const refreshRef = useRef<Promise<unknown> | null>(null);
  const jobRequest = useCallback(async <T,>(path: string, init: RequestInit & { timeoutMs?: number }) => {
    try { return await api<T>(path, init); }
    catch (error) {
      if ((error as { status?: number }).status !== 401) throw error;
      refreshRef.current ??= api("/bootstrap").finally(() => { refreshRef.current = null; });
      await refreshRef.current;
      return api<T>(path, init);
    }
  }, [api]);
  const [jobs, setJobs] = useState<ComputeJobEntry[]>([]);
  const jobsRef = useRef<ComputeJobEntry[]>([]);
  const handlersRef = useRef<Map<string, HandlerBag>>(new Map());
  const targetsRef = useRef<Map<string, ComputeJobTarget>>(new Map());
  const cancellingRef = useRef(new Set<string>());
  const settledRef = useRef<Set<string>>(new Set());
  const dismissedRef = useRef<Set<string>>(new Set());
  const pollTimerRef = useRef<number | null>(null);

  const commitJobs = useCallback((updater: (prev: ComputeJobEntry[]) => ComputeJobEntry[]) => {
    const next = updater(jobsRef.current);
    jobsRef.current = next;
    setJobs(next);
    return next;
  }, []);

  const runningCount = useMemo(
    () => jobs.filter((j) => j.status === "running").length,
    [jobs],
  );

  const settleJob = useCallback(
    async (summary: ComputeJobEntry) => {
      if (settledRef.current.has(summary.job_id)) return;
      settledRef.current.add(summary.job_id);
      const handlers = handlersRef.current.get(summary.job_id);
      const target = summary.target ?? targetsRef.current.get(summary.job_id) ?? defaultTargetFor(summary.kind);

      let full: ComputeJobEntry;
      try {
        full = await jobRequest<ComputeJobEntry>(
          `/backtest/jobs/${encodeURIComponent(summary.job_id)}${summary.recovered ? "?restore=true" : ""}`,
          { timeoutMs: 20000 },
        );
      } catch (err) {
        if ((err as { status?: number })?.status !== 404) {
          settledRef.current.delete(summary.job_id);
          commitJobs((prev) => prev.map((j) => j.job_id === summary.job_id
            ? { ...j, status: "running", stage: "重试读取结果" } : j));
          return;
        }
        full = { ...summary, status: "error", error: "任务记录已过期或服务已重启" };
      }
      if (full.status === "running") {
        settledRef.current.delete(summary.job_id);
        return;
      }
      const merged: ComputeJobEntry = { ...full, target, recovered: summary.recovered };
      remember(summary.job_id);
      if (cancellingRef.current.delete(summary.job_id)) {
        merged.status = "error";
        merged.stage = "已取消";
        merged.error = "任务已取消";
        delete merged.result;
      }
      handlersRef.current.delete(summary.job_id);
      if (dismissedRef.current.has(summary.job_id)) return;
      commitJobs((prev) => prev.map((j) => j.job_id === merged.job_id ? merged : j));
      if (merged.status === "done") {
        handlers?.onDone?.(merged.result, merged);
      } else {
        handlers?.onError?.(merged.error || "计算未完成", merged);
      }
    },
    [jobRequest, commitJobs],
  );

  // 挂载时探测后端仍在进行的异步计算（浏览器刷新后仍可无感续接进度）
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let retry: number | undefined;
    const restore = async () => {
      try {
        const resp = await jobRequest<{ jobs: ComputeJobEntry[] }>("/backtest/jobs", {
          timeoutMs: 8000,
        });
        if (cancelled) return;
        const saved = routes();
        const active = (resp.jobs ?? []).filter(j => j.status === "running" && !dismissedRef.current.has(j.job_id))
          .map(j => ({ ...j, target: saved[j.job_id]?.target ?? targetsRef.current.get(j.job_id) ??
            (j.kind === "horizon_matrix" && j.script_file ? { subView: "scripts" as const, stageTab: "horizons" } : defaultTargetFor(j.kind)),
            recovered: !!saved[j.job_id] }));
        // A task can finish while bootstrap is in flight, or disappear after a server restart.
        for (const [job_id, route] of Object.entries(saved)) {
          if (active.some(j => j.job_id === job_id)) continue;
          active.push({ ...route, job_id, title: COMPUTE_JOB_KIND_LABEL[route.kind], recovered: true,
            status: "running", stage: "恢复计算结果", elapsed_sec: 0, detail: "", progress: 0 });
        }
        setRestoring(false);
        if (active.length > 0) {
          commitJobs((prev) => {
            const existing = new Set(prev.map((x) => x.job_id));
            return [...active.filter((x) => !existing.has(x.job_id)), ...prev];
          });
        }
      } catch {
        if (!cancelled) retry = window.setTimeout(restore, 2000);
      }
    };
    void restore();
    return () => {
      cancelled = true;
      window.clearTimeout(retry);
    };
  }, [jobRequest, commitJobs, enabled]);

  // 仅当存在运行中任务时以 450ms 频率共享轮询，空闲时零网络开销
  useEffect(() => {
    if (!enabled || runningCount === 0) {
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      return;
    }

    let disposed = false;
    const pollOnce = async () => {
      try {
        const resp = await jobRequest<{ jobs: ComputeJobEntry[] }>("/backtest/jobs", {
          timeoutMs: 12000,
        });
        if (disposed) return;
        const serverMap = new Map<string, ComputeJobEntry>();
        for (const item of resp.jobs ?? []) {
          serverMap.set(item.job_id, item);
        }

        const toSettle: ComputeJobEntry[] = [];
        const current = jobsRef.current;
        const nextJobs = current
          .filter((j) => !dismissedRef.current.has(j.job_id))
          .map((cur) => {
            const srv = serverMap.get(cur.job_id);
            if (cur.status !== "running") return cur;
            if (!srv || srv.status !== "running") {
              if (!settledRef.current.has(cur.job_id)) toSettle.push(cur);
              return cur;
            }
            const next: ComputeJobEntry = {
              ...cur,
              ...srv,
              target: cur.target ?? targetsRef.current.get(cur.job_id) ?? defaultTargetFor(srv.kind),
            };
            if (cancellingRef.current.has(cur.job_id)) next.stage = "取消中";
            else handlersRef.current.get(cur.job_id)?.onProgress?.(next);
            return next;
          });

        jobsRef.current = nextJobs;
        setJobs(nextJobs);

        for (const item of toSettle) {
          void settleJob(item);
        }
      } catch (err) {
        const stage = (err as { status?: number }).status === 401 ? "等待重新授权" : "连接中断，正在重试";
        if (!disposed) commitJobs(prev => prev.map(j => j.status === "running" ? { ...j, stage } : j));
      } finally {
        if (!disposed) {
          pollTimerRef.current = window.setTimeout(() => {
            void pollOnce();
          }, 450);
        }
      }
    };

    pollTimerRef.current = window.setTimeout(() => {
      void pollOnce();
    }, 300);

    return () => {
      disposed = true;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, [jobRequest, commitJobs, enabled, runningCount, settleJob]);

  const startJob = useCallback(
    async <T = unknown,>(opts: StartComputeJobOptions<T>): Promise<string | null> => {
      const target = opts.target ?? defaultTargetFor(opts.kind);
      try {
        const started = await api<ComputeJobEntry>("/backtest/jobs/start", {
          method: "POST",
          body: JSON.stringify({
            kind: opts.kind,
            title: opts.title,
            payload: opts.payload,
          }),
          timeoutMs: 20000,
        });
        remember(started.job_id, { kind: opts.kind, target });
        targetsRef.current.set(started.job_id, target);
        handlersRef.current.set(started.job_id, {
          onProgress: opts.onProgress,
          onDone: opts.onDone as ((result: unknown, job: ComputeJobEntry) => void) | undefined,
          onError: opts.onError,
        });
        const entry: ComputeJobEntry = { ...started, target };
        commitJobs((prev) => [entry, ...prev.filter((j) => j.job_id !== entry.job_id)]);
        if (entry.status !== "running") {
          void settleJob(entry);
        } else {
          opts.onProgress?.(entry);
        }
        return started.job_id;
      } catch (err) {
        const msg = err instanceof Error ? err.message : "启动后台计算失败";
        opts.onError?.(msg, {
          job_id: "",
          kind: opts.kind,
          title: opts.title,
          status: "error",
          progress: 0,
          stage: "启动失败",
          detail: msg,
          elapsed_sec: 0,
          error: msg,
          target,
        });
        return null;
      }
    },
    [api, commitJobs, settleJob],
  );

  const cancelOrDismiss = useCallback(
    async (jobId: string) => {
      const job = jobsRef.current.find((j) => j.job_id === jobId);
      if (!job || cancellingRef.current.has(jobId)) return;
      if (job.status === "running") {
        cancellingRef.current.add(jobId);
        commitJobs((prev) => prev.map((j) => j.job_id === jobId
          ? { ...j, stage: "取消中", detail: "等待后台确认" } : j));
      } else {
        dismissedRef.current.add(jobId);
        handlersRef.current.delete(jobId);
        targetsRef.current.delete(jobId);
        commitJobs((prev) => prev.filter((j) => j.job_id !== jobId));
      }
      try {
        await api(`/backtest/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE", timeoutMs: 8000 });
      } catch {
        cancellingRef.current.delete(jobId);
        commitJobs((prev) => prev.map((j) => j.job_id === jobId && j.status === "running"
          ? { ...j, stage: "取消请求未确认", detail: "正在重新查询任务" } : j));
      }
    },
    [api, commitJobs],
  );

  const clearFinished = useCallback(async () => {
    const toRemove: string[] = [];
    commitJobs((prev) =>
      prev.filter((j) => {
        if (j.status !== "running") {
          dismissedRef.current.add(j.job_id);
          toRemove.push(j.job_id);
          return false;
        }
        return true;
      }),
    );
    for (const jid of toRemove) {
      api(`/backtest/jobs/${encodeURIComponent(jid)}`, { method: "DELETE", timeoutMs: 5000 }).catch(
        () => undefined,
      );
    }
  }, [api, commitJobs]);

  const runningJobs = useMemo(() => jobs.filter((j) => j.status === "running"), [jobs]);

  const getRunningByKind = useCallback(
    (kind: ComputeJobKind, subView?: "builtin" | "scripts") =>
      jobs.find(
        (j) =>
          j.status === "running" &&
          j.kind === kind &&
          (!subView || j.target?.subView === subView),
      ) ?? null,
    [jobs],
  );

  return useMemo(
    () => ({
      restoring,
      jobs,
      runningJobs,
      startJob,
      cancelOrDismiss,
      clearFinished,
      getRunningByKind,
    }),
    [cancelOrDismiss, clearFinished, getRunningByKind, jobs, runningJobs, startJob, restoring],
  );
}
