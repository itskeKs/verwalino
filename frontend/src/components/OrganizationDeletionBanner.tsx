import { useState } from "react";
import { api } from "../api/client";
import { formatDateTime } from "../lib/format";
import { ROLE_LABELS } from "../lib/roles";
import { useAuth } from "../auth/useAuth";
import { useOrganizationLifecycle } from "../hooks/useOrganizationLifecycle";
import { Button } from "./ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "./ui/dialog";
import { lifecycleChanged } from "../api/organizationLifecycle";

export function OrganizationDeletionBanner() {
  const { session } = useAuth();
  const { organization } = useOrganizationLifecycle();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The deadline of the deletion this account revoked: the outcome stays until it is closed, and the banner
  // does not flash back while the status reloads. A later deletion has another deadline and shows again.
  const [revoked, setRevoked] = useState<string | null>(null);
  const canRevoke = session?.role === "OWNER_ADMIN";
  async function cancel() {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await api.post("/api/organizations/deletion/cancel");
      setRevoked(organization?.deletion?.execute_after ?? "");
      setConfirming(false); lifecycleChanged();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Die Löschung konnte nicht widerrufen werden."); }
    finally { setBusy(false); }
  }
  function close(open: boolean) { if (!open && !busy) { setConfirming(false); setError(null); } }
  const deletion = organization?.deletion;
  const pending = deletion?.status === "cooling_off" && (revoked === null || (deletion.execute_after ?? "") !== revoked);
  return <>
    {revoked !== null && <aside role="status" className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-secondary p-4">
      <p>Die Löschung Ihrer Organisation wurde widerrufen. Ihre Organisation ist wieder bearbeitbar.</p>
      <Button type="button" variant="outline" onClick={() => setRevoked(null)}>Hinweis schließen</Button>
    </aside>}
    {pending && <aside role="status" className="mb-5 space-y-3 rounded-lg border border-border bg-secondary p-4">
      <p>Die Löschung Ihrer Organisation ist vorgemerkt. Ihre Organisation ist schreibgeschützt. Die Löschung wird frühestens ab {formatDateTime(deletion.execute_after!)} durchgeführt.{" "}
        {canRevoke ? "Bis zur Durchführung können Sie die Löschung widerrufen." : `Nur ${ROLE_LABELS.OWNER_ADMIN} kann die Löschung widerrufen.`}</p>
      {canRevoke && <Button type="button" variant="outline" onClick={() => setConfirming(true)}>Löschung widerrufen</Button>}
    </aside>}
    <Dialog open={confirming} onOpenChange={close}>
      <DialogContent onEscapeKeyDown={event => { if (busy) event.preventDefault(); }} onInteractOutside={event => { if (busy) event.preventDefault(); }}>
        <DialogHeader><DialogTitle>Löschung widerrufen</DialogTitle>
          <DialogDescription>Die vorgemerkte Löschung wird nicht durchgeführt. Ihre Organisation ist danach wieder bearbeitbar.</DialogDescription></DialogHeader>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <DialogFooter className="gap-2 sm:gap-0">
          <Button type="button" variant="outline" disabled={busy} onClick={() => close(false)}>Abbrechen</Button>
          <Button type="button" disabled={busy} onClick={() => void cancel()}>{busy ? "Wird widerrufen …" : "Löschung widerrufen"}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </>;
}
