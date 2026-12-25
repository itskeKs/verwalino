import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BREAKABLE_TOKEN_LENGTH, BreakableText } from "./BreakableText";

function rendered(text: string) {
  const { container } = render(<p><BreakableText>{text}</BreakableText></p>);
  return container.querySelector("p")!;
}

describe("BreakableText", () => {
  it("keeps a word of up to 30 characters whole", () => {
    const word = "a".repeat(BREAKABLE_TOKEN_LENGTH);
    const paragraph = rendered(`Der ${word} bleibt`);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(0);
    expect(paragraph.textContent).toBe(`Der ${word} bleibt`);
  });

  it("offers a break after every character of a token longer than 30 characters", () => {
    const token = "b".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const paragraph = rendered(token);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(paragraph.textContent).toBe(token);
  });

  it("leaves whitespace and the text content unchanged", () => {
    const text = "  Mietkautionskonto \t Schwarzenberger\n" + "x".repeat(80) + " Ende ";
    const paragraph = rendered(text);
    expect(paragraph.textContent).toBe(text);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(79);
  });

  it("never splits a surrogate pair", () => {
    const token = "😀".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const paragraph = rendered(token);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(paragraph.textContent).toBe(token);
  });
});
