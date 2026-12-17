import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "./components/ErrorBoundary";
import "./styles.css";
import "./space-theme.css";
import { initializeTheme } from "./lib/themes";
import { initializeAppearance } from "./lib/appearance";
initializeTheme();
initializeAppearance();
const App = lazy(() => import("./App").then(module => ({ default: module.App })));
const PortraitLab = lazy(() => import("./components/PortraitLab").then(module => ({ default: module.PortraitLab })));
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary area="Clipzzz">
      <Suspense fallback={<div className="editor-state">Opening Clipzzz…</div>}>
        {["/portrait", "/portrait-lab"].includes(window.location.pathname) ? <PortraitLab /> : <App />}
      </Suspense>
    </ErrorBoundary>
  </StrictMode>,
);
