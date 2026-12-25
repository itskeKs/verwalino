import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BREAKABLE_TOKEN_LENGTH, BreakableText } from "./BreakableText";

function rendered(text: string) {
  const { container } = render(<p><BreakableText>{text}</BreakableText></p>);
  return container.querySelector("p")!;
}

describe("BreakableText", () => {
  it("keeps a word of up to 30 characters whole", () => {
    const word = "Wohngebäudeversicherungsprämie";
    expect([...word]).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    const element = rendered(word);
    expect(element.querySelectorAll("wbr")).toHaveLength(0);
    expect(element.textContent).toBe(word);
  });

  it("opens a break after every character of a token longer than 30 characters", () => {
    const element = rendered("W".repeat(BREAKABLE_TOKEN_LENGTH + 1));
    expect(element.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(element.textContent).toBe("W".repeat(BREAKABLE_TOKEN_LENGTH + 1));
  });

  it("leaves the whitespace and the text content unchanged", () => {
    const text = "Mietkautionskonto  (Musterhaus\tSüd) " + "x".repeat(40) + " Schwarzenberger\n";
    const element = rendered(text);
    expect(element.textContent).toBe(text);
    // Only the 40-character token is broken; the words around it stay whole.
    expect(element.querySelectorAll("wbr")).toHaveLength(39);
  });

  it("counts a token of 30 characters separated by spaces as words, not as one token", () => {
    const element = rendered(`${"a".repeat(20)} ${"b".repeat(20)}`);
    expect(element.querySelectorAll("wbr")).toHaveLength(0);
  });

  it("does not split a surrogate pair", () => {
    const text = "😀".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const element = rendered(text);
    expect(element.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(element.textContent).toBe(text);
    for (const node of element.childNodes) if (node.nodeType === Node.TEXT_NODE) expect(node.textContent).toBe("😀");
  });
});
