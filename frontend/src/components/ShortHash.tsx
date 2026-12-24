/**
 * A hash shortened to its first 12 characters. `code` has no accessible name of its own, so the chip is a focusable
 * group named by the full value; the shortened text is hidden from assistive technology and sighted users read the
 * full value from the title or, on focus, from the pseudo-element of `IntakeJourney.css`.
 */
export function ShortHash({ value }: { value: string }) {
  return <code role="group" tabIndex={0} title={value} aria-label={value} className="short-hash">
    <span aria-hidden="true">{value.length > 12 ? `${value.slice(0, 12)}…` : value}</span>
  </code>;
}
