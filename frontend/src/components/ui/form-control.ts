export function firstInvalid(input: HTMLSelectElement | Field) {
  return !input.form || Array.from(input.form.elements).find(control =>
    "willValidate" in control && control.willValidate && "validity" in control
    && !(control.validity as ValidityState).valid) === input;
}

export function implicitLabelText(labels: NodeListOf<HTMLLabelElement>, wrapper: HTMLElement | null) {
  function labelText(node: Node): string {
    if (node === wrapper || (node instanceof Element && node.getAttribute("aria-hidden") === "true")) return "";
    if (!node.contains(wrapper)) return node.textContent ?? "";
    return Array.from(node.childNodes, labelText).join("");
  }
  return Array.from(labels, labelText).join(" ").trim();
}

type Field = HTMLInputElement | HTMLTextAreaElement;

function refusal(field: Field) {
  const state = field.validity;
  if (state.badInput) return "Bitte eine Zahl eingeben.";
  if (state.valueMissing) return field.type === "file" ? "Bitte wählen Sie eine Datei aus." : "Bitte füllen Sie dieses Feld aus.";
  if (state.typeMismatch && field.type === "email") return "Bitte geben Sie eine gültige E-Mail-Adresse ein.";
  if (state.tooShort) return `Bitte mindestens ${field.minLength} Zeichen eingeben.`;
  if (state.tooLong) return `Bitte höchstens ${field.maxLength} Zeichen eingeben.`;
  if (state.patternMismatch) return "Bitte das verlangte Format einhalten.";
  if (field instanceof HTMLInputElement) {
    const numeric = (value: string) => value.replace(".", ",");
    if (state.rangeUnderflow) return `Bitte einen Wert ab ${numeric(field.min)} eingeben.`;
    if (state.rangeOverflow) return `Bitte einen Wert bis ${numeric(field.max)} eingeben.`;
    if (state.stepMismatch && field.type === "number" && field.step && field.step !== "any") {
      return `Bitte einen gültigen Wert in Schritten von ${numeric(field.step)} eingeben.`;
    }
  }
  return "Bitte einen gültigen Wert eingeben.";
}

export function installValidation() {
  const live = document.createElement("span");
  live.className = "sr-only";
  live.setAttribute("role", "alert");
  live.id = "field-refusal";
  let current: Field | undefined;
  let caption: HTMLElement | undefined;
  // Watches only while a refusal is shown: a field that is unmounted without an input event
  // (cancel, Escape, navigation) would otherwise leave the alert and its marks behind.
  let watcher: MutationObserver | undefined;

  function clear() {
    watcher?.disconnect();
    watcher = undefined;
    if (current) {
      delete current.dataset.refusal;
      current.removeAttribute("aria-errormessage");
      current.removeAttribute("aria-invalid");
      current = undefined;
    }
    if (caption) delete caption.dataset.fieldError;
    caption = undefined;
    live.remove();
    live.textContent = "";
  }

  function invalid(event: Event) {
    if (current && !current.isConnected) clear();
    const field = event.target;
    if (!(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement)
      || field.form?.noValidate || field.matches(".ui-date-carrier") || event.defaultPrevented) return;
    event.preventDefault();
    if (!firstInvalid(field)) return;
    clear();
    current = field;
    const message = refusal(field);
    field.dataset.refusal = message;
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-errormessage", live.id);
    caption = field.closest<HTMLElement>("label, .ui-file, .public-auth-field") ?? field.parentElement!;
    caption.dataset.fieldError = message;
    document.body.append(live);
    live.textContent = message;
    watcher = new MutationObserver(() => { if (current && !current.isConnected) clear(); });
    watcher.observe(document.body, { childList: true, subtree: true });
    field.focus();
  }

  function edited(event: Event) {
    if (current && (!current.isConnected || event.target === current || event.target === current.form || current.validity.valid)) clear();
  }
  document.addEventListener("invalid", invalid, true);
  document.addEventListener("input", edited, true);
  document.addEventListener("change", edited, true);
  document.addEventListener("reset", edited, true);
  return () => {
    document.removeEventListener("invalid", invalid, true);
    document.removeEventListener("input", edited, true);
    document.removeEventListener("change", edited, true);
    document.removeEventListener("reset", edited, true);
    clear();
  };
}

// Clearing a file input programmatically emits no event for the visible status.
export function clearFileInput(input: HTMLInputElement | null) {
  if (!input) return;
  input.value = "";
  input.dispatchEvent(new Event("input", { bubbles: true }));
}
