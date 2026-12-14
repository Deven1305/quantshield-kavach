import { Component, type ErrorInfo, type ReactNode } from "react";
import { Icon } from "./icons";

/** One panel's fault stays in that panel: the others keep running, and this one offers to try again. */
export class Guard extends Component<{ name: string; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`panel ${this.props.name} failed`, error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <section className="card flex flex-wrap items-center gap-3 px-4 py-3">
        <Icon name="alert" size={18} className="text-[var(--warning)]" />
        <span className="text-sm">
          <b>{this.props.name}</b> hit an error and paused; the rest of the dashboard is live.
        </span>
        <button className="btn btn-sm ml-auto" onClick={() => this.setState({ error: null })}>
          <Icon name="reset" size={13} /> Reload panel
        </button>
      </section>
    );
  }
}
