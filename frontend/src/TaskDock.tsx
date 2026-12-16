import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Layers,
  Loader2,
  Trash2,
  X,
} from "lucide-react";
import {
  COMPUTE_JOB_KIND_LABEL,
  type ComputeJobEntry,
  type ComputeJobTarget,
} from "./useComputeJobs";

type Props = {
  jobs: ComputeJobEntry[];
  onCancelOrDismiss: (jobId: string) => void;
  onClearFinished: () => void;
  onJumpTarget: (target: ComputeJobTarget) => void;
};

export function TaskDock({
  jobs,
  onCancelOrDismiss,
  onClearFinished,
  onJumpTarget,
}: Props) {
  const [collapsed, setCollapsed] = useState(false);
  const userToggledRef = useRef(false);
  const prevCountRef = useRef(0);

  // 队列清空后重置手动折叠标记，下次新任务出现时默认展开方便看到进度
  useEffect(() => {
    if (jobs.length === 0) {
      userToggledRef.current = false;
      setCollapsed(false);
    } else if (jobs.length > prevCountRef.current && !userToggledRef.current) {
      setCollapsed(false);
    }
    prevCountRef.current = jobs.length;
  }, [jobs.length]);

  if (jobs.length === 0) return null;

  const running = jobs.filter((j) => j.status === "running");
  const finished = jobs.filter((j) => j.status !== "running");
  const hasError = finished.some((j) => j.status === "error");
  const leadRunning = running[0] ?? null;

  const toggleCollapsed = () => {
    userToggledRef.current = true;
    setCollapsed((v) => !v);
  };

  if (collapsed) {
    return (
      <aside className="task-dock is-collapsed" aria-label="后台计算任务提醒">
        <button
          type="button"
          className={`task-dock-pill ${running.length > 0 ? "is-running" : hasError ? "is-error" : "is-done"}`}
          onClick={toggleCollapsed}
          aria-expanded={false}
          title="展开后台计算任务列表"
        >
          {running.length > 0 ? (
            <Loader2 size={14} className="spin" aria-hidden="true" />
          ) : hasError ? (
            <AlertTriangle size={14} aria-hidden="true" />
          ) : (
            <CheckCircle2 size={14} aria-hidden="true" />
          )}
          <span className="task-dock-pill-text tabular">
            {running.length > 0
              ? `计算中 (${running.length}) · ${leadRunning?.progress ?? 0}%`
              : hasError
                ? `任务提醒 (${jobs.length})`
                : `计算完成 (${finished.length})`}
          </span>
          <ChevronUp size={14} aria-hidden="true" />
        </button>
        {running.length === 0 && (
          <button
            type="button"
            className="task-dock-pill-clear"
            onClick={onClearFinished}
            aria-label="关闭任务气泡"
            title="清空已完成"
          >
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </aside>
    );
  }

  return (
    <aside className="task-dock is-expanded" aria-label="后台计算任务浮层" role="region">
      <header className="task-dock-head">
        <div className="task-dock-head-left">
          {running.length > 0 ? (
            <Loader2 size={14} className="spin task-dock-accent" aria-hidden="true" />
          ) : (
            <Layers size={14} className="task-dock-accent" aria-hidden="true" />
          )}
          <strong>后台计算</strong>
          <span className="task-dock-count tabular">
            {running.length > 0 ? `${running.length} 进行中` : `${finished.length} 已完成`}
          </span>
        </div>
        <div className="task-dock-head-actions">
          {finished.length > 0 && (
            <button
              type="button"
              className="task-dock-icon-btn"
              onClick={onClearFinished}
              title="清空已完成任务"
              aria-label="清空已完成任务"
            >
              <Trash2 size={13} aria-hidden="true" />
            </button>
          )}
          <button
            type="button"
            className="task-dock-icon-btn"
            onClick={toggleCollapsed}
            title="折叠为右下角小气泡"
            aria-label="折叠任务面板"
            aria-expanded={true}
          >
            <ChevronDown size={15} aria-hidden="true" />
          </button>
        </div>
      </header>

      <div className="task-dock-list">
        {jobs.map((job) => {
          const isRunning = job.status === "running";
          const isDone = job.status === "done";
          const kindLabel = COMPUTE_JOB_KIND_LABEL[job.kind] ?? "计算";
          return (
            <div
              key={job.job_id}
              className={`task-dock-item status-${job.status}`}
            >
              <div className="task-dock-row-top">
                <span className="task-dock-kind">{kindLabel}</span>
                <span className="task-dock-title" title={job.title}>
                  {job.title}
                </span>
                <div className="task-dock-row-right">
                  {isDone && job.target && (
                    <button
                      type="button"
                      className="task-dock-jump"
                      onClick={() => onJumpTarget(job.target!)}
                    >
                      <span>查看</span>
                      <ArrowUpRight size={12} aria-hidden="true" />
                    </button>
                  )}
                  <button
                    type="button"
                    className="task-dock-close"
                    onClick={() => onCancelOrDismiss(job.job_id)}
                    aria-label={isRunning ? "取消任务" : "关闭提醒"}
                    title={isRunning ? "取消后台任务" : "关闭"}
                  >
                    <X size={13} aria-hidden="true" />
                  </button>
                </div>
              </div>

              {isRunning ? (
                <>
                  <div
                    className="task-dock-bar"
                    role="progressbar"
                    aria-valuenow={job.progress}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <div
                      className="task-dock-bar-fill"
                      style={{ width: `${Math.max(5, job.progress)}%` }}
                    />
                  </div>
                  <div className="task-dock-meta tabular">
                    <span className="task-dock-detail" title={job.detail}>
                      {job.stage} · {job.detail}
                    </span>
                    <span className="task-dock-pct">
                      {job.progress}% · {job.elapsed_sec.toFixed(1)}s
                    </span>
                  </div>
                </>
              ) : (
                <div className="task-dock-meta tabular">
                  <span className="task-dock-status-line" title={job.error || job.detail}>
                    {isDone ? (
                      <CheckCircle2 size={13} className="task-dock-ok" aria-hidden="true" />
                    ) : (
                      <AlertTriangle size={13} className="task-dock-err" aria-hidden="true" />
                    )}
                    <span>{isDone ? `已完成 · ${job.elapsed_sec.toFixed(1)}s` : job.error || "执行失败"}</span>
                  </span>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
