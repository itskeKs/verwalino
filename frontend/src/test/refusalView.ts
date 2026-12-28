import { afterEach, beforeEach } from "vitest";
import { installRefusalView } from "../components/ui/refusal-view";

/** Installs the handler that brings a refusal into view for every test of the file, like the app does (main.tsx). */
export function withRefusalView() {
  let uninstall: () => void;
  beforeEach(() => { uninstall = installRefusalView(); });
  afterEach(() => uninstall());
}
