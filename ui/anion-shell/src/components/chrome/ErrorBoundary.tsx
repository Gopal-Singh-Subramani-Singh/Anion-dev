import React from "react";
import { RotateCcw } from "lucide-react";

interface State {
  hasError: boolean;
  error: any;
}

export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  State
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: any) {
    return { hasError: true, error };
  }

  componentDidCatch(error: any, info: any) {
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary]", error, info);
  }

  render() {
    if (!this.state.hasError) return this.props.children;

    return (
      <div className="error-boundary">
        <div className="empty-state-title">Something went wrong</div>
        <pre className="mono selectable error-boundary__pre">
          {String(this.state.error?.toString() || "Unknown error")}
        </pre>
        <button
          type="button"
          className="btn btn--secondary"
          onClick={() => window.location.reload()}
        >
          <RotateCcw size={14} /> Reload
        </button>
      </div>
    );
  }
}
