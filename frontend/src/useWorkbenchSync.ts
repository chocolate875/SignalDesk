import { useEffect, useRef, useState } from "react";
import {
  api,
  type BacktestWorkbenchState,
  type WorkbenchMeta,
  type WorkbenchTabId,
} from "./types";
import type { ComputeJobEntry, ComputeJobsController } from "./useComputeJobs";

type View = "builtin" | "scripts";
type Navigate = (page: "backtest", view: View) => void;

// Reuse the panel hydration path without publishing a local recovery as an Agent action.
function recoveredSnapshot(job: ComputeJobEntry): BacktestWorkbenchState {
  const field = {
    strategy_backtest: "last_builtin_backtest",
    strategy_compare: "last_compare",
    python_script: "last_script_backtest",
    causality_check: "last_causality",
    horizon_matrix:
      job.target?.subView === "scripts"
        ? "last_script_horizons"
        : "last_horizons",
    factor_audit: "last_factor_audit",
  }[job.kind];
  return {
    revision: 0,
    updated_at: null,
    last_actor: "",
    last_summary: "",
    navigate_requested: false,
    last_backtest: null,
    last_horizons: null,
    last_compare: null,
    compare_runs: [],
    portfolios: [],
    config: {
      ...job.restore!,
      active_tab: (job.target?.stageTab ?? "curve") as WorkbenchTabId,
    },
    target_view: job.target?.subView,
    last_action: job.kind,
    actions: [],
    [field]: job.result,
  };
}

export function useWorkbenchSync(
  meta: WorkbenchMeta | undefined,
  jobs: ComputeJobsController,
  navigate: Navigate,
  notify: (text: string) => void,
) {
  const [panels, setPanels] = useState<Partial<Record<View, WorkbenchMeta>>>(
    {},
  );
  const [deferred, setDeferred] = useState(false);
  const [retry, setRetry] = useState(0);
  const edited = useRef(false);
  const applied = useRef("");
  const consumed = useRef(new Map<string, number>());
  const firstStamp = useRef<string | null>(null);
  const sequence = useRef(0);
  const latest = useRef(meta);
  latest.current = meta;
  const recovered = useRef(new Set<string>());
  const failed = useRef("");
  const stamp = meta ? `${meta.instance}:${meta.revision}` : "";
  const busy = jobs.runningJobs.length > 0;

  useEffect(() => {
    if (!meta || applied.current === stamp) return;
    firstStamp.current ??= stamp;
    const initial = firstStamp.current === stamp;
    const view = meta.target_view ?? "builtin";
    const record = meta.recent_actions.at(-1);
    if (
      !meta.revision ||
      meta.last_action === "clear_log" ||
      record?.status === "error"
    ) {
      applied.current = stamp;
      setDeferred(false);
      if (!initial && record?.status === "error")
        notify(`${meta.last_actor} · ${meta.last_summary}`);
      if (meta.last_action === "clear_log" || !meta.revision) setPanels({});
      return;
    }
    if (initial && jobs.jobs.some((job) => job.recovered)) {
      applied.current = stamp;
      return;
    }
    if (edited.current || busy) {
      if (!deferred) notify(`${meta.last_actor} 的操作待同步，已保留本地状态`);
      edited.current = true;
      setDeferred(true);
      return;
    }
    let cancelled = false;
    let timer: number | undefined;
    const sync = async () => {
      try {
        const state = await api<BacktestWorkbenchState>("/backtest/workbench");
        if (
          cancelled ||
          state.revision !== meta.revision ||
          state.target_view !== view ||
          latest.current?.revision !== meta.revision
        )
          return;
        if (edited.current) {
          setDeferred(true);
          return;
        }
        applied.current = stamp;
        const key = `${meta.instance}:${view}`;
        const previous = consumed.current.get(key) ?? 0;
        const latestAction = state.actions.at(-1);
        if (latestAction && state.result_revisions) {
          const fresh = Object.entries(state.result_revisions)
            .filter(([, revision]) => revision > previous)
            .map(([kind]) => kind);
          latestAction.updated = [...new Set([...(latestAction.updated ?? []), ...fresh])];
        }
        consumed.current.set(key, state.revision);
        const panel = { ...meta, snapshot: state, syncId: ++sequence.current };
        setPanels((prev) => ({ ...prev, [view]: panel }));
        setDeferred(false);
        if (!initial && meta.navigate_requested) navigate("backtest", view);
        if (!initial && !meta.navigate_requested && meta.last_summary)
          notify(`${meta.last_actor} · ${meta.last_summary}`);
      } catch {
        if (!cancelled) timer = window.setTimeout(sync, 2000);
      }
    };
    void sync();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [stamp, retry, busy, navigate, notify]);

  useEffect(() => {
    const failure = meta?.failure;
    if (!failure || failed.current === failure.request_id) return;
    failed.current = failure.request_id;
    notify(`${failure.actor} · ${failure.summary}`);
  }, [meta?.failure, notify]);

  useEffect(() => {
    for (const job of jobs.jobs) {
      if (
        !job.recovered ||
        !job.target ||
        job.status === "running" ||
        recovered.current.has(job.job_id)
      )
        continue;
      recovered.current.add(job.job_id);
      if (
        !job.restore ||
        !job.result ||
        edited.current ||
        job.status !== "done"
      )
        continue;
      const view = job.target.subView;
      const panel: WorkbenchMeta = {
        revision: 0,
        syncId: ++sequence.current,
        updated_at: null,
        last_action: job.kind,
        last_actor: "",
        last_summary: "",
        active_tab: job.target.stageTab ?? "curve",
        target_view: view,
        navigate_requested: false,
        action_count: 0,
        recent_actions: [],
        snapshot: recoveredSnapshot(job),
      };
      setPanels((prev) => ({ ...prev, [view]: panel }));
    }
  }, [jobs.jobs]);

  return {
    panels,
    deferred,
    busy,
    protect: () => {
      edited.current = true;
    },
    resume: () => {
      edited.current = false;
      setRetry((n) => n + 1);
    },
  };
}
