import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/source-sans-3";
import "./index.css";
import "./styles/legacy-aliases.css";
import { installValidation } from "./components/ui/form-control";
import { installPointerFocus } from "./components/ui/pointer-focus";
import App from "./App";

installValidation();
installPointerFocus();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
