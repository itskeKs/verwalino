import { type ReactNode } from "react";
import { BreakableText } from "./ui/BreakableText";
import { Card, CardContent, CardDescription, CardHeader } from "./ui/card";
import { Notice } from "./ui/notice";
import "./PublicAuthLayout.css";

export function PublicAuthLayout({ title, description, children }: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <main className="public-auth" aria-labelledby="public-auth-title">
      <div className="public-auth-layout">
        <header className="public-auth-brand">
          <div className="public-auth-wordmark">Verwalino</div>
          <div className="public-auth-context">
            <p>Immobilienverwaltung</p>
            <p>Mietverwaltung · WEG · Sondereigentum</p>
          </div>
        </header>
        <Card className="public-auth-card">
          <CardHeader className="public-auth-header">
            <h1 id="public-auth-title">{title}</h1>
            <CardDescription><BreakableText>{description}</BreakableText></CardDescription>
          </CardHeader>
          <CardContent className="public-auth-content">{children}</CardContent>
        </Card>
      </div>
    </main>
  );
}

/** The refusal (`alert`) or the receipt (`status`) of a public form: a `Notice` that takes the focus. */
export function PublicAuthMessage({ children, id, role = "alert" }: {
  children: string;
  id?: string;
  role?: "alert" | "status";
}) {
  return <Notice tone={role === "alert" ? "error" : "success"} id={id} autoFocus>{children}</Notice>;
}
