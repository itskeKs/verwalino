export function ShortHash({ value }: { value: string }) {
  return <code tabIndex={0} title={value} aria-label={value} className="short-hash">
    {value.length > 12 ? `${value.slice(0, 12)}…` : value}
  </code>;
}
