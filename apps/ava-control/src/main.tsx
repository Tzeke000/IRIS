import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import WidgetApp from "./WidgetApp";
import Boundary from "./components/Boundary";
import "./styles.css";

const isWidget = new URLSearchParams(window.location.search).get("widget") === "1";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary quiet={isWidget}>{isWidget ? <WidgetApp /> : <App />}</Boundary>
  </React.StrictMode>
);
