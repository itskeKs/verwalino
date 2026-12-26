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

  it("keeps a word of exactly 30 characters inside a sentence whole", () => {
    const word = "a".repeat(BREAKABLE_TOKEN_LENGTH);
    const paragraph = rendered(`Der ${word} bleibt`);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(0);
    expect(paragraph.textContent).toBe(`Der ${word} bleibt`);
  });

  it("offers a break after every character of a long token that stands alone", () => {
    const token = "b".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const paragraph = rendered(token);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(paragraph.textContent).toBe(token);
  });

  it("leaves leading and trailing whitespace and the text content unchanged", () => {
    const text = "  Mietkautionskonto \t Schwarzenberger\n" + "x".repeat(80) + " Ende ";
    const paragraph = rendered(text);
    expect(paragraph.textContent).toBe(text);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(79);
  });

  it("never splits a surrogate pair of a long emoji token", () => {
    const token = "😀".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const paragraph = rendered(token);
    expect(paragraph.querySelectorAll("wbr")).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    expect(paragraph.textContent).toBe(token);
  });
});
