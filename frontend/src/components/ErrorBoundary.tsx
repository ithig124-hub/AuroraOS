import { Component, type ErrorInfo, type ReactNode } from "react";
import { Icon } from "./Icon";

type Props = { children: ReactNode; page?: string; onHome?: () => void };
type State = { error: Error | null };

/** Keeps one broken panel from taking the whole dashboard down. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Aurora panel error", error, info);
  }

  componentDidUpdate(previous: Props) {
    if (previous.page !== this.props.page && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="page">
        <div className="glass panel stack" role="alert">
          <span className="label">Panel error</span>
          <h1>This page could not finish loading</h1>
          <p className="small muted">
            The rest of Aurora is still running. Reload the page to try again. Your files and settings were not changed.
          </p>
          <pre className="tiny faint" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {this.state.error.message}
          </pre>
          <div className="row wrap" style={{ gap: 8 }}>
            <button className="btn btn-primary" onClick={() => window.location.reload()}>
              <Icon name="refresh" size={15} /> Reload page
            </button>
            {this.props.onHome ? (
              <button
                className="btn"
                onClick={() => {
                  this.setState({ error: null });
                  this.props.onHome?.();
                }}
              >
                <Icon name="home" size={15} /> Go to Home
              </button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }
}
