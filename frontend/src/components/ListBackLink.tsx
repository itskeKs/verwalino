import { Link, type LinkProps } from "react-router-dom";
import { useListReturnLink } from "../lib/listNavigation";

export function ListBackLink({ to, ...props }: Omit<LinkProps, "to" | "state"> & { to: string }) {
  const link = useListReturnLink(to);
  return <Link {...props} {...link} />;
}
