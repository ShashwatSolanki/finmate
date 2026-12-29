import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "@fontsource-variable/dm-sans";
import "./styles.css";
import "./workspace.css";

import { readStoredAuthValue } from "./lib/api";

if (readStoredAuthValue("finmate.theme") === "dark") document.documentElement.dataset.theme = "dark";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
