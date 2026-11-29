import React from "react";
import { AlertTriangle, RotateCcw, Radar } from "lucide-react";
import type { Lang } from "../types";

interface Props {
  lang: Lang;
  /** Any change to this value clears a caught error (e.g. the active tab). */
  resetKey: unknown;
  onError?: (error: Error, info: React.ErrorInfo) => void;
  /** Optional escape hatch shown next to Retry (e.g. jump back to Live Radar). */
  onNavigateHome?: () => void;
  children: React.ReactNode;
}

interface State {
  error: Error | null;
  retryNonce: number;
}

export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null, retryNonce: 0 };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    this.props.onError?.(error, info);
  }

  componentDidUpdate(prevProps: Props): void {
    if (this.state.error && !Object.is(prevProps.resetKey, this.props.resetKey)) {
      this.setState({ error: null });
    }
  }

  private retry = () => {
    this.setState((s) => ({ error: null, retryNonce: s.retryNonce + 1 }));
  };

  render(): React.ReactNode {
    const { error, retryNonce } = this.state;
    if (!error) {
      // Remount the subtree on Retry so it starts from fresh state.
      return <React.Fragment key={retryNonce}>{this.props.children}</React.Fragment>;
    }
    const zh = this.props.lang === "zh";
    return (
      <div className="h-full flex items-center justify-center p-6" role="alert">
        <div className="card w-full max-w-md overflow-hidden animate-in">
          <div className="h-1" style={{ background: "var(--danger)" }} />
          <div className="p-6 space-y-4">
            <div className="flex items-start gap-3">
              <div
                className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                style={{ background: "color-mix(in srgb, var(--danger) 12%, transparent)", color: "var(--danger)" }}
              >
                <AlertTriangle className="w-5 h-5" />
              </div>
              <div className="min-w-0">
                <h2 className="text-[15px] font-bold">{zh ? "此页面出现了问题" : "This view hit a snag"}</h2>
                <p className="text-xs text-[var(--text-muted)] mt-0.5 leading-relaxed">
                  {zh
                    ? "界面渲染时发生错误，其他页面不受影响。错误已记录到运行日志。"
                    : "Something went wrong while rendering. Other views are unaffected and the error was written to the Activity Log."}
                </p>
              </div>
            </div>
            <pre className="font-mono text-[11px] leading-relaxed rounded-lg bg-[var(--bg-subtle)] border border-[var(--border-color)] px-3 py-2 max-h-32 overflow-auto whitespace-pre-wrap break-words text-[var(--text-secondary)]">
              {error.message || String(error)}
            </pre>
            <div className="flex items-center gap-2">
              <button type="button" onClick={this.retry} className="btn btn-primary">
                <RotateCcw className="w-3.5 h-3.5" />
                {zh ? "重试" : "Retry"}
              </button>
              {this.props.onNavigateHome && (
                <button type="button" onClick={this.props.onNavigateHome} className="btn">
                  <Radar className="w-3.5 h-3.5" />
                  {zh ? "返回实时雷达" : "Back to Live Radar"}
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }
}
