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

export function useComputeJobs(api: ApiFn, enabled: boolean): ComputeJobsController {
  const [jobs, setJobs] = useState<ComputeJobEntry[]>([]);
  const jobsRef = useRef<ComputeJobEntry[]>([]);
  const handlersRef = useRef<Map<string, HandlerBag>>(new Map());
  const targetsRef = useRef<Map<string, ComputeJobTarget>>(new Map());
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
      const target = targetsRef.current.get(summary.job_id) ?? defaultTargetFor(summary.kind);

      try {
        const full = await api<ComputeJobEntry>(
          `/backtest/jobs/${encodeURIComponent(summary.job_id)}`,
          { timeoutMs: 20000 },
        );
        const merged: ComputeJobEntry = { ...full, target };
        commitJobs((prev) =>
          prev.map((j) => (j.job_id === merged.job_id ? merged : j)),
        );
        if (merged.status === "done") {
          handlers?.onDone?.(merged.result, merged);
        } else {
          const reason = merged.error || "计算未完成";
          handlers?.onError?.(reason, merged);
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : "读取任务结果失败";
        const failed: ComputeJobEntry = { ...summary, status: "error", error: msg, target };
        commitJobs((prev) =>
          prev.map((j) => (j.job_id === failed.job_id ? failed : j)),
        );
        handlers?.onError?.(msg, failed);
      } finally {
        handlersRef.current.delete(summary.job_id);
      }
    },
    [api, commitJobs],
  );

  // 挂载时探测后端仍在进行的异步计算（浏览器刷新后仍可无感续接进度）
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    (async () => {
      try {
        const resp = await api<{ jobs: ComputeJobEntry[] }>("/backtest/jobs", {
          timeoutMs: 8000,
        });
        if (cancelled) return;
        const active = (resp.jobs ?? [])
          .filter((j) => j.status === "running" && !dismissedRef.current.has(j.job_id))
          .map((j) => ({
            ...j,
            target: targetsRef.current.get(j.job_id) ?? defaultTargetFor(j.kind),
          }));
        if (active.length > 0) {
          commitJobs((prev) => {
            const existing = new Set(prev.map((x) => x.job_id));
            return [...active.filter((x) => !existing.has(x.job_id)), ...prev].slice(0, 12);
          });
        }
      } catch {
        // 静默忽略初始探测异常
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, commitJobs, enabled]);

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
        const resp = await api<{ jobs: ComputeJobEntry[] }>("/backtest/jobs", {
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
            if (!srv) {
              if (cur.status === "running") {
                const lost: ComputeJobEntry = {
                  ...cur,
                  status: "error",
                  stage: "已中断",
                  detail: "后台任务已结束或服务已重启",
                  error: "后台任务已结束或服务已重启",
                };
                if (!settledRef.current.has(cur.job_id)) {
                  toSettle.push(lost);
                }
                return lost;
              }
              return cur;
            }
            const next: ComputeJobEntry = {
              ...cur,
              ...srv,
              target: cur.target ?? targetsRef.current.get(cur.job_id) ?? defaultTargetFor(srv.kind),
            };
            if (srv.status === "running") {
              handlersRef.current.get(cur.job_id)?.onProgress?.(next);
            } else if (!settledRef.current.has(cur.job_id)) {
              toSettle.push(next);
            }
            return next;
          });

        jobsRef.current = nextJobs;
        setJobs(nextJobs);

        for (const item of toSettle) {
          void settleJob(item);
        }
      } catch {
        // 忽略单次瞬时网络波动，下轮重试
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
  }, [api, enabled, runningCount, settleJob]);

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
        targetsRef.current.set(started.job_id, target);
        handlersRef.current.set(started.job_id, {
          onProgress: opts.onProgress,
          onDone: opts.onDone as ((result: unknown, job: ComputeJobEntry) => void) | undefined,
          onError: opts.onError,
        });
        const entry: ComputeJobEntry = { ...started, target };
        commitJobs((prev) => [entry, ...prev.filter((j) => j.job_id !== entry.job_id)].slice(0, 12));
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
      dismissedRef.current.add(jobId);
      settledRef.current.add(jobId);
      const handlers = handlersRef.current.get(jobId);
      handlersRef.current.delete(jobId);
      targetsRef.current.delete(jobId);
      const targetJob = jobsRef.current.find((j) => j.job_id === jobId);
      commitJobs((prev) => prev.filter((j) => j.job_id !== jobId));
      if (targetJob && targetJob.status === "running") {
        handlers?.onError?.("任务已取消", { ...targetJob, status: "error", error: "任务已取消" });
      }
      try {
        await api(`/backtest/jobs/${encodeURIComponent(jobId)}`, {
          method: "DELETE",
          timeoutMs: 8000,
        });
      } catch {
        // 忽略清理异常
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
      jobs,
      runningJobs,
      startJob,
      cancelOrDismiss,
      clearFinished,
      getRunningByKind,
    }),
    [cancelOrDismiss, clearFinished, getRunningByKind, jobs, runningJobs, startJob],
  );
}
