import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "./dialog";
import { Button } from "./button";
import { Confirm, type Confirmation } from "./useConfirm";
import { BreakableText } from "./BreakableText";

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [options, setOptions] = useState<Confirmation | null>(null);
  const pending = useRef<((accepted: boolean) => void) | null>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const confirm = useCallback((request: Confirmation) => new Promise<boolean>(resolve => {
    if (pending.current) return resolve(false);
    pending.current = resolve;
    setOptions(request);
  }), []);
  useEffect(() => () => {
    pending.current?.(false);
    pending.current = null;
  }, []);

  function finish(accepted: boolean) {
    pending.current?.(accepted);
    pending.current = null;
    setOptions(null);
  }

  const cancelButton = <Button type="button" variant={options?.destructive ? "primary" : "outline"}
    ref={cancel} onClick={() => finish(false)}>Abbrechen</Button>;

  return <Confirm.Provider value={confirm}>
    {children}
    {options && <Dialog open onOpenChange={open => { if (!open) finish(false); }}>
      <DialogContent onOpenAutoFocus={event => { event.preventDefault(); cancel.current?.focus(); }}>
        {/* The texts carry names of records. */}
        <DialogTitle><BreakableText>{options.title}</BreakableText></DialogTitle>
        <DialogDescription><BreakableText>{options.description}</BreakableText></DialogDescription>
        <DialogFooter>
          {options.destructive && cancelButton}
          <Button type="button" variant={options.destructive ? "destructive" : "primary"} onClick={() => finish(true)}>{options.action}</Button>
          {!options.destructive && cancelButton}
        </DialogFooter>
      </DialogContent>
    </Dialog>}
  </Confirm.Provider>;
}
