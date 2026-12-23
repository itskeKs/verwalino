export function firstInvalid(input: HTMLSelectElement | HTMLInputElement) {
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
