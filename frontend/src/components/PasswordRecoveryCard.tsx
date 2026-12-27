import { type ReactNode } from "react";
import { PublicAuthLayout } from "./PublicAuthLayout";

/** The card of the recovery, reset and invitation pages: the same public card, at the same place, as sign-in. */
export function PasswordRecoveryCard({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return <PublicAuthLayout title={title} description={description}>{children}</PublicAuthLayout>;
}
