import { useCallback, useEffect, useState } from "react";

/** 右侧「综合研判」面板的所有可配置功能模块标识 */
export type InspectorModuleId =
  | "forecast"
  | "wave_trend"
  | "market_flow"
  | "extended_hours"
  | "plan_range"
  | "daily_score"
  | "valuation_profile"
  | "risk_check";

/** 模块注册表元信息 */
export interface InspectorModuleMeta {
  id: InspectorModuleId;
  title: string;
  desc: string;
  /** 是否依赖特定数据存在才渲染卡片（例如盘外动态） */
  conditional?: boolean;
}

/**
 * 右侧综合研判默认模块顺序：
 * 「资金与盘口」紧跟买卖点位评级，方便对照短线成交和价格变化。
 */
export const INSPECTOR_MODULES: readonly InspectorModuleMeta[] = [
  {
    id: "forecast",
    title: "买卖点位评级",
    desc: "参考买卖区间、止损赔率、四维评级与风控警示",
  },
  {
    id: "market_flow",
    title: "资金与盘口",
    desc: "大单净流向、短期成交与价格、买卖挂单对比",
  },
  {
    id: "wave_trend",
    title: "波浪与趋势分析",
    desc: "趋势方向、突破/失效边界、平行通道与波浪折叠参考",
  },
  {
    id: "extended_hours",
    title: "盘外动态",
    desc: "夜盘 / 盘前 / 盘后异动结论与近20日日夜拉锯",
    conditional: true,
  },
  {
    id: "plan_range",
    title: "长期计划价位",
    desc: "个人失效价、持仓成本、目标价与60日峰值移动保护",
  },
  {
    id: "daily_score",
    title: "结构评分与学术因子",
    desc: "趋势/动量/量价得分与残差动量、ID、Yang-Zhang 等因子",
  },
  {
    id: "valuation_profile",
    title: "估值与资产特征",
    desc: "个股 PE/美债对照，ETF 自动展示波动与回撤特征",
  },
  {
    id: "risk_check",
    title: "独立风险检查",
    desc: "独立技术规则与基础数据完整性检查",
  },
] as const;

export const INSPECTOR_MODULE_MAP: Record<
  InspectorModuleId,
  InspectorModuleMeta
> = Object.fromEntries(
  INSPECTOR_MODULES.map((item) => [item.id, item]),
) as Record<InspectorModuleId, InspectorModuleMeta>;

export const DEFAULT_INSPECTOR_ORDER: InspectorModuleId[] =
  INSPECTOR_MODULES.map((m) => m.id);

export interface InspectorLayoutConfig {
  order: InspectorModuleId[];
  hidden: InspectorModuleId[];
}

export const DEFAULT_INSPECTOR_LAYOUT: InspectorLayoutConfig = {
  order: [...DEFAULT_INSPECTOR_ORDER],
  hidden: [],
};

export const INSPECTOR_LAYOUT_STORAGE_KEY = "signaldesk:inspector-layout:v1";

const VALID_IDS = new Set<string>(DEFAULT_INSPECTOR_ORDER);

/** 清洗并补全本地持久化配置，确保未知或缺失模块不会导致异常 */
export function normalizeInspectorLayout(
  raw: unknown,
): InspectorLayoutConfig {
  if (!raw || typeof raw !== "object") {
    return { order: [...DEFAULT_INSPECTOR_ORDER], hidden: [] };
  }
  const record = raw as { order?: unknown; hidden?: unknown; layoutVersion?: number };

  const order: InspectorModuleId[] = [];
  const seen = new Set<InspectorModuleId>();
  if (Array.isArray(record.order)) {
    for (const item of record.order) {
      if (typeof item === "string" && VALID_IDS.has(item)) {
        const id = item as InspectorModuleId;
        if (!seen.has(id)) {
          seen.add(id);
          order.push(id);
        }
      }
    }
  }
  const missingFlow = !seen.has("market_flow");
  // 遗漏模块按默认顺序补齐至末尾。
  for (const id of DEFAULT_INSPECTOR_ORDER) {
    if (!seen.has(id)) {
      seen.add(id);
      order.push(id);
    }
  }

  // 旧版会自动把新模块追加到末尾并保存。只在升级时迁移旧默认顺序或末尾的盘口，
  // 保留其他卡片的相对顺序。升级后允许用户自行把盘口移回末尾。
  const flowIndex = order.indexOf("market_flow");
  const oldDefault = order.join(",") ===
    "forecast,wave_trend,market_flow,extended_hours,plan_range,daily_score,valuation_profile,risk_check";
  if (missingFlow || (!record.layoutVersion && (flowIndex === order.length - 1 || oldDefault))) {
    order.splice(flowIndex, 1);
    order.splice(1, 0, "market_flow");
  }

  const hidden: InspectorModuleId[] = [];
  const hiddenSeen = new Set<InspectorModuleId>();
  if (Array.isArray(record.hidden)) {
    for (const item of record.hidden) {
      if (typeof item === "string" && VALID_IDS.has(item)) {
        const id = item as InspectorModuleId;
        if (!hiddenSeen.has(id)) {
          hiddenSeen.add(id);
          hidden.push(id);
        }
      }
    }
  }

  return { order, hidden };
}

/** 切换单个模块的显示/隐藏状态 */
export function toggleInspectorModule(
  cfg: InspectorLayoutConfig,
  id: InspectorModuleId,
): InspectorLayoutConfig {
  const isHidden = cfg.hidden.includes(id);
  return {
    order: cfg.order,
    hidden: isHidden
      ? cfg.hidden.filter((item) => item !== id)
      : [...cfg.hidden, id],
  };
}

/** 按步进上移（-1）或下移（+1）指定模块 */
export function moveInspectorModule(
  cfg: InspectorLayoutConfig,
  id: InspectorModuleId,
  delta: -1 | 1,
): InspectorLayoutConfig {
  const idx = cfg.order.indexOf(id);
  if (idx < 0) return cfg;
  const target = idx + delta;
  if (target < 0 || target >= cfg.order.length) return cfg;
  const next = [...cfg.order];
  const [moved] = next.splice(idx, 1);
  next.splice(target, 0, moved);
  return { order: next, hidden: cfg.hidden };
}

/** 拖拽重排：将 fromId 移动至 toId 所在位置 */
export function reorderInspectorModule(
  cfg: InspectorLayoutConfig,
  fromId: InspectorModuleId,
  toId: InspectorModuleId,
): InspectorLayoutConfig {
  if (fromId === toId) return cfg;
  const fromIdx = cfg.order.indexOf(fromId);
  const toIdx = cfg.order.indexOf(toId);
  if (fromIdx < 0 || toIdx < 0) return cfg;
  const next = [...cfg.order];
  const [moved] = next.splice(fromIdx, 1);
  next.splice(toIdx, 0, moved);
  return { order: next, hidden: cfg.hidden };
}

function readStoredLayout(): InspectorLayoutConfig {
  try {
    const raw = window.localStorage.getItem(INSPECTOR_LAYOUT_STORAGE_KEY);
    if (!raw) return { order: [...DEFAULT_INSPECTOR_ORDER], hidden: [] };
    return normalizeInspectorLayout(JSON.parse(raw));
  } catch {
    return { order: [...DEFAULT_INSPECTOR_ORDER], hidden: [] };
  }
}

/** 管理右侧模块显示开关、排序与本地持久化的状态 Hook */
export function useInspectorLayout() {
  const [layout, setLayout] = useState<InspectorLayoutConfig>(readStoredLayout);

  useEffect(() => {
    try {
      window.localStorage.setItem(
        INSPECTOR_LAYOUT_STORAGE_KEY,
        JSON.stringify({ ...layout, layoutVersion: 2 }),
      );
    } catch {
      // 隐私模式或存储受限时静默保持内存态
    }
  }, [layout]);

  const toggle = useCallback((id: InspectorModuleId) => {
    setLayout((prev) => toggleInspectorModule(prev, id));
  }, []);

  const move = useCallback((id: InspectorModuleId, delta: -1 | 1) => {
    setLayout((prev) => moveInspectorModule(prev, id, delta));
  }, []);

  const reorder = useCallback(
    (fromId: InspectorModuleId, toId: InspectorModuleId) => {
      setLayout((prev) => reorderInspectorModule(prev, fromId, toId));
    },
    [],
  );

  const reset = useCallback(() => {
    setLayout({ order: [...DEFAULT_INSPECTOR_ORDER], hidden: [] });
  }, []);

  const showAll = useCallback(() => {
    setLayout((prev) => ({ order: prev.order, hidden: [] }));
  }, []);

  return { layout, toggle, move, reorder, reset, showAll };
}
