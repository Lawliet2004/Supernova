import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { isAppPath } from "./lib/routes";
import "./styles.css";

// Two entry points, each code-split: the marketing site and the workspace.
const Landing = lazy(() => import("./landing/Landing"));
const App = lazy(() => import("./App"));

// Apply a saved theme before first paint of either entry.
try {
  const theme = localStorage.getItem("jarvis.theme");
  if (theme === "light" || theme === "dark") document.documentElement.setAttribute("data-theme", theme);
} catch {
  /* storage unavailable */
}

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <Suspense fallback={<div className="fullscreen-state" aria-busy="true"><span className="spinner large" aria-label="Loading" /></div>}>
        {isAppPath(window.location.pathname) ? <App /> : <Landing />}
      </Suspense>
    </StrictMode>,
  );
}
