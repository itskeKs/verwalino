import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/source-sans-3";
import "./index.css";
import { installValidation } from "./components/ui/form-control";
import { installPointerFocus } from "./components/ui/pointer-focus";
import { installRefusalView } from "./components/ui/refusal-view";
import App from "./App";

installValidation();
installPointerFocus();
installRefusalView();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
