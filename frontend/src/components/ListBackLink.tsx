import { Link, type LinkProps } from "react-router-dom";
import { useListReturnLink } from "../lib/listNavigation";

export function ListBackLink({ to, className, ...props }: Omit<LinkProps, "to" | "state"> & { to: string }) {
  const link = useListReturnLink(to);
  return <Link className={`list-back-link ${className ?? "link"}`} {...props} {...link} />;
}
