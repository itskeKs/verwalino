import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BREAKABLE_TOKEN_LENGTH, BreakableText } from "./BreakableText";
import styles from "./BreakableText.css?raw";

function rendered(text: string) {
  const { container } = render(<p><BreakableText>{text}</BreakableText></p>);
  return container.querySelector("p")!;
}

/** The strings that may break after any character. */
const breakable = (element: Element) => [...element.querySelectorAll(".breakable-token")].map(token => token.textContent);

describe("BreakableText", () => {
  it("keeps a word of up to 30 characters whole", () => {
    const word = "Wohngebäudeversicherungsprämie";
    expect([...word]).toHaveLength(BREAKABLE_TOKEN_LENGTH);
    const element = rendered(word);
    expect(element.innerHTML).toBe(word);
  });

  it("lets a token longer than 30 characters break", () => {
    const token = "W".repeat(BREAKABLE_TOKEN_LENGTH + 1);
    const element = rendered(token);
    expect(breakable(element)).toEqual([token]);
    expect(element.textContent).toBe(token);
  });

  it("leaves the whitespace and the text content unchanged", () => {
    const text = "  Mietkautionskonto  (Musterhaus\tSüd) " + "x".repeat(40) + " Schwarzenberger\n" + "y".repeat(80) + " Ende ";
    const element = rendered(text);
    expect(element.textContent).toBe(text);
    // Only the two long tokens may break; the words around them stay whole.
    expect(breakable(element)).toEqual(["x".repeat(40), "y".repeat(80)]);
  });

  it("counts a token of 30 characters separated by spaces as words, not as one token", () => {
    const text = `Der ${"a".repeat(BREAKABLE_TOKEN_LENGTH)} ${"b".repeat(20)} bleibt`;
    const element = rendered(text);
    expect(element.innerHTML).toBe(text);
  });

  // An element between the characters makes assistive technology spell the word: „H o h e n l o h e“ (#1543).
  it("keeps a long token in one text node, so its name is read as a word", () => {
    const surname = "Hohenlohe-Schillingsfürst-Wartenberg";
    render(<a href="/"><BreakableText>{`Maximiliane-Charlotte ${surname} 😀`}</BreakableText></a>);
    const link = screen.getByRole("link", { name: `Maximiliane-Charlotte ${surname} 😀` });
    expect(link.querySelector("wbr")).toBeNull();
    const token = link.querySelector(".breakable-token")!;
    expect(token.childNodes).toHaveLength(1);
    expect(token.textContent).toBe(surname);
  });

  // A flex container (a link in a stacked table, a button) would lay the words and the long token out side by side as items of its own.
  it("gives a long token no box of its own, so the words beside it stay in its line", () => {
    expect(styles).toMatch(/\.breakable-token\s*\{[^}]*display:\s*contents/);
  });
});
