import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";
import type { BacktestResult } from "./types";

export function ExecutionDetails({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="bt-chart-card bt-execution-details">
      <summary>
        <strong>{title}</strong>
        <span className="bt-details-action">
          <span className="bt-expand">展开</span>
          <span className="bt-collapse">收起</span>
          <ChevronRight size={16} aria-hidden="true" />
        </span>
      </summary>
      {children}
    </details>
  );
}

export function ExecutionFills({ result }: { result: BacktestResult }) {
  const fills = result.fill_trades;
  if (!fills?.length) return null;
  return (
    <ExecutionDetails title={`模拟成交明细（最近 ${fills.length} 笔，含未平仓买入）`}>
      <div className="fa-table-wrap">
        <table className="bt-table tabular" aria-label="模拟成交明细">
          <thead>
            <tr>
              <th>成交日</th><th>标的</th><th>方向</th><th>股数</th>
              <th>成交价</th><th>费用</th><th>原因</th>
            </tr>
          </thead>
          <tbody>
            {fills.map((fill, index) => (
              <tr key={index}>
                <td>{fill.date}</td><td>{fill.symbol}</td>
                <td>{fill.side === "BUY" ? "买入" : "卖出"}</td>
                <td>{fill.shares}</td><td>{fill.price}</td><td>{fill.fee}</td>
                <td>{fill.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </ExecutionDetails>
  );
}
