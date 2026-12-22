import React from "react";

/** One bad field in one reply used to unmount everything: a blank window until the app was restarted. Say it, then retry. */
export default class Boundary extends React.Component<{ children: React.ReactNode; quiet?: boolean }, { err: string }> {
  state = { err: "" };
  static getDerivedStateFromError(e: unknown) { return { err: String(e) }; }
  componentDidCatch() { window.setTimeout(() => this.setState({ err: "" }), 5000); }
  render() {
    if (!this.state.err) return this.props.children;
    return this.props.quiet ? null : <p className="op-error">The app hit an error and is retrying: {this.state.err}</p>;
  }
}
