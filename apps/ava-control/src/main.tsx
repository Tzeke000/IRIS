import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import WidgetApp from "./WidgetApp";
import "./styles.css";

const isWidget = new URLSearchParams(window.location.search).get("widget") === "1";

/** One bad field in one reply used to unmount everything: a blank window until the app was restarted. Say it, then retry. */
class Boundary extends React.Component<{ children: React.ReactNode }, { err: string }> {
  state = { err: "" };
  static getDerivedStateFromError(e: unknown) { return { err: String(e) }; }
  componentDidCatch() { window.setTimeout(() => this.setState({ err: "" }), 5000); }
  render() {
    if (!this.state.err) return this.props.children;
    return isWidget ? null : <p className="op-error">The app hit an error and is retrying: {this.state.err}</p>;
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary>{isWidget ? <WidgetApp /> : <App />}</Boundary>
  </React.StrictMode>
);
