import { Link, useNavigate } from "react-router-dom";
import type { OpenItemsContext } from "../lib/openItemsNavigation";

export function OpenItemsBackLink({ source }: { source: OpenItemsContext }) {
  const navigate = useNavigate();
  return <Link className="link underline dunning-back" to="/offene-posten" state={{ openItems: source }} onClick={event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(-1);
  }}>&larr; Zurück zu den offenen Posten</Link>;
}
