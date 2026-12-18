import { useCallback, useEffect, useRef, useState } from "react";

export type NumericCommitResult = {
  ok: boolean;
  value: number | null;
  error: string | null;
};

export type NumericFieldController = {
  commit: () => NumericCommitResult;
  reset: () => void;
  focus: () => void;
};

export class NumericFieldRegistry {
  private fields = new Map<string, NumericFieldController>();

  register(id: string, ctrl: NumericFieldController): () => void {
    this.fields.set(id, ctrl);
    return () => {
      if (this.fields.get(id) === ctrl) {
        this.fields.delete(id);
      }
    };
  }

  commitAll(): { ok: boolean; values: Record<string, number>; firstError: string | null } {
    const values: Record<string, number> = {};
    let firstError: string | null = null;
    for (const [id, ctrl] of this.fields.entries()) {
      const res = ctrl.commit();
      if (!res.ok) {
        if (firstError === null) {
          firstError = res.error || "存在无效的数值输入";
          ctrl.focus();
        }
      } else if (res.value !== null) {
        values[id] = res.value;
      }
    }
    return { ok: firstError === null, values, firstError };
  }
}

export function formatNumericValue(value: number, precision?: number): string {
  if (!Number.isFinite(value)) return "";
  if (precision != null) {
    const rounded = Number(value.toFixed(precision));
    return String(Object.is(rounded, -0) ? 0 : rounded);
  }
  return String(Object.is(value, -0) ? 0 : value);
}

type BufferedNumberInputProps = {
  fieldId?: string;
  registry?: NumericFieldRegistry;
  value: number;
  min?: number;
  max?: number;
  precision?: number;
  integer?: boolean;
  allowEmpty?: boolean;
  disabled?: boolean;
  placeholder?: string;
  className?: string;
  ariaLabel?: string;
  onCommit: (next: number) => void;
  onDraftChange?: (raw: string) => void;
};

/**
 * 阶段 7.1 统一延迟校验数值输入框：
 * - 编辑中保留原始文本（支持全选清空、逐字退格、中间插改、粘贴、输入 "0." 未完成小数、合法 0 值），
 *   逐键输入时不补默认值、不截断、不取整、不跳光标，且不受外部刷新覆盖；
 * - 失焦、按 Enter 或点击运行/保存（via registry.commitAll()）时统一校验范围与精度并格式化；
 * - 空白或非法值保留原文并就地提示，阻止提交；按 Esc 恢复上次有效值。
 */
export function BufferedNumberInput({
  fieldId,
  registry,
  value,
  min,
  max,
  precision,
  integer = false,
  allowEmpty = false,
  disabled = false,
  placeholder,
  className,
  ariaLabel,
  onCommit,
  onDraftChange,
}: BufferedNumberInputProps) {
  const [draft, setDraft] = useState<string>(() => formatNumericValue(value, precision));
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const focusedRef = useRef(false);
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const lastValidRef = useRef<number>(value);

  // 仅当输入框未聚焦且无错误时，随外部 value 同步（防止编辑中被外部轮询或脚本刷新覆盖）
  useEffect(() => {
    lastValidRef.current = value;
    if (!focusedRef.current) {
      const formatted = formatNumericValue(value, precision);
      setDraft(formatted);
      draftRef.current = formatted;
      setError(null);
    }
  }, [value, precision]);

  const validateAndCommit = useCallback((): NumericCommitResult => {
    if (disabled) {
      setError(null);
      return { ok: true, value: lastValidRef.current, error: null };
    }
    const raw = draftRef.current.trim().replace(/,/g, "");
    if (raw === "") {
      if (allowEmpty) {
        setError(null);
        return { ok: true, value: null, error: null };
      }
      const msg = "不能为空，请输入有效数字（按 Esc 恢复上次值）";
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(raw)) {
      const msg = "请输入合法数字格式（按 Esc 恢复）";
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) {
      const msg = "数值无效";
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    if (integer && !Number.isInteger(parsed)) {
      const msg = "请输入整数";
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    if (min != null && parsed < min) {
      const msg = `数值不能小于 ${min}`;
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    if (max != null && parsed > max) {
      const msg = `数值不能大于 ${max}`;
      setError(msg);
      return { ok: false, value: null, error: msg };
    }
    const normalized =
      precision != null
        ? Number(parsed.toFixed(precision))
        : integer
          ? Math.trunc(parsed)
          : parsed;
    const cleanNum = Object.is(normalized, -0) ? 0 : normalized;
    const formatted = formatNumericValue(cleanNum, precision);
    lastValidRef.current = cleanNum;
    setDraft(formatted);
    draftRef.current = formatted;
    setError(null);
    onCommit(cleanNum);
    return { ok: true, value: cleanNum, error: null };
  }, [allowEmpty, disabled, integer, max, min, onCommit, precision]);

  const resetToLastValid = useCallback(() => {
    const formatted = formatNumericValue(lastValidRef.current, precision);
    setDraft(formatted);
    draftRef.current = formatted;
    setError(null);
    onDraftChange?.(formatted);
  }, [onDraftChange, precision]);

  useEffect(() => {
    if (!registry || !fieldId) return;
    return registry.register(fieldId, {
      commit: validateAndCommit,
      reset: resetToLastValid,
      focus: () => inputRef.current?.focus(),
    });
  }, [fieldId, registry, resetToLastValid, validateAndCommit]);

  return (
    <div className="buf-num-wrap">
      <input
        ref={inputRef}
        type="text"
        inputMode={integer ? "numeric" : "decimal"}
        disabled={disabled}
        placeholder={placeholder}
        aria-label={ariaLabel}
        aria-invalid={error ? true : undefined}
        className={[className || "", error ? "is-invalid" : ""].filter(Boolean).join(" ")}
        value={draft}
        onFocus={() => {
          focusedRef.current = true;
        }}
        onChange={(e) => {
          const nextRaw = e.target.value;
          setDraft(nextRaw);
          draftRef.current = nextRaw;
          if (error) setError(null);
          onDraftChange?.(nextRaw);
        }}
        onBlur={() => {
          focusedRef.current = false;
          validateAndCommit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            validateAndCommit();
          } else if (e.key === "Escape") {
            e.preventDefault();
            resetToLastValid();
          }
        }}
      />
      {error && (
        <span className="buf-num-error" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
