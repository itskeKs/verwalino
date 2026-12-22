import { Link, type LinkProps } from "react-router-dom";
import { useListReturnAddress } from "../lib/listNavigation";

export function ListBackLink({ to, ...props }: Omit<LinkProps, "to"> & { to: string }) {
  const address = useListReturnAddress(to);
  return <Link {...props} to={address} />;
}
