import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { focusPageHeading } from "./page-focus";
import { forgetRecentControl, recentControl, returnOptions } from "./focus-return";

const dialogSelector = "dialog, [role=dialog], [role=alertdialog]";

function restoreFocus(target: HTMLElement | null) {
  // Restore only when focus fell back to the body after the dialog detached.
  if (document.activeElement !== document.body) return;
  target?.focus(returnOptions());
  if (document.activeElement === target) return;
  focusPageHeading();
}

const Dialog = DialogPrimitive.Root;

const DialogPortal = DialogPrimitive.Portal;

const DialogOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={`fixed inset-0 z-50 dialog-overlay ${className || ""}`}
    {...props}
  />
));
DialogOverlay.displayName = DialogPrimitive.Overlay.displayName;

const DialogContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content>
>(({ className, children, onOpenAutoFocus, onCloseAutoFocus, onEscapeKeyDown, ...props }, ref) => {
  const opener = React.useRef<HTMLElement | null>(null);

  // Bare titles and descriptions are also used without a DialogHeader.
  const header: React.ReactNode[] = [];
  const body: React.ReactNode[] = [];
  const footer: React.ReactNode[] = [];
  for (const child of React.Children.toArray(children)) {
    const type = React.isValidElement(child) ? child.type : null;
    if (type === DialogHeader || type === DialogTitle || type === DialogDescription) header.push(child);
    else if (type === DialogFooter) footer.push(child);
    else body.push(child);
  }

  return <DialogPortal>
    <DialogOverlay />
    <DialogPrimitive.Content
      ref={ref}
      className={`dialog-content fixed z-50 ${className || ""}`}
      {...props}
      onEscapeKeyDown={event => {
        onEscapeKeyDown?.(event);
        if (document.activeElement?.closest(".ui-select-trigger[aria-expanded=true], .ui-date-calendar")) event.preventDefault();
      }}
      onOpenAutoFocus={event => {
        const active = document.activeElement;
        opener.current = active === document.body ? recentControl()
          : active instanceof HTMLElement && !active.closest(dialogSelector) ? active : null;
        onOpenAutoFocus?.(event);
      }}
      onCloseAutoFocus={event => {
        const target = opener.current;
        opener.current = null;
        onCloseAutoFocus?.(event);
        if (!event.defaultPrevented) {
          // Radix has no registered trigger for our controlled dialogs.
          event.preventDefault();
          restoreFocus(target);
        }
        // The restoration itself may have generated focusin. Forget that interaction too.
        forgetRecentControl(target);
      }}
    >
      {header.length > 0 && <div className="dialog-heading">{header}</div>}
      {body.length > 0 && <div className="dialog-body">{body}</div>}
      {footer}
      <DialogPrimitive.Close className="dialog-close">
        <X size={18} />
        <span className="sr-only">Schließen</span>
      </DialogPrimitive.Close>
    </DialogPrimitive.Content>
  </DialogPortal>;
});
DialogContent.displayName = DialogPrimitive.Content.displayName;

const DialogHeader = React.forwardRef<
  HTMLDivElement,
  React.ComponentPropsWithoutRef<"div">
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={`flex flex-col gap-2 ${className || ""}`}
    {...props}
  />
));
DialogHeader.displayName = "DialogHeader";

const DialogFooter = React.forwardRef<
  HTMLDivElement,
  React.ComponentPropsWithoutRef<"div">
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={`dialog-footer actions sticky bottom-0 ${className || ""}`}
    {...props}
  />
));
DialogFooter.displayName = "DialogFooter";

const DialogTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title
    ref={ref}
    className={`m-0 text-lg font-semibold leading-none tracking-tight ${className || ""}`}
    {...props}
  />
));
DialogTitle.displayName = DialogPrimitive.Title.displayName;

const DialogDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description
    ref={ref}
    className={`text-sm text-muted-foreground ${className || ""}`}
    {...props}
  />
));
DialogDescription.displayName = DialogPrimitive.Description.displayName;

export {
  Dialog,
  DialogPortal,
  DialogOverlay,
  DialogContent,
  DialogHeader,
  DialogFooter,
  DialogTitle,
  DialogDescription,
};
