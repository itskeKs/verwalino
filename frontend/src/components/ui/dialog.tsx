import * as React from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";

const dialogSelector = "dialog, [role=dialog], [role=alertdialog]";
const interactiveSelector = "button, a[href], [role=button], input, select, textarea, [tabindex]";
let lastFocused: HTMLElement | null = null;
let lastPointer: HTMLElement | null = null;
let lastWasPointer = false;

function rememberFocus(event: FocusEvent | MouseEvent) {
  // Re-activating a restored button by keyboard fires click without a new focusin.
  if (event.type === "click" && event.target !== document.activeElement) return;
  const target = event.target;
  if (target instanceof HTMLElement && target !== document.body && !target.closest(dialogSelector)) {
    lastFocused = target;
    lastWasPointer = false;
  }
}

function rememberPointer(event: PointerEvent) {
  const target = event.target;
  if (!(target instanceof Element) || target.closest(dialogSelector)) return;
  const control = target.closest(interactiveSelector);
  if (control instanceof HTMLElement) {
    lastPointer = control;
    lastWasPointer = true;
  }
}

// Capture the interaction before a controlled dialog can disable or blur its opener.
// Install once for the module's lifetime, including conditionally mounted dialogs.
if (typeof document !== "undefined") {
  document.addEventListener("focusin", rememberFocus, true);
  document.addEventListener("click", rememberFocus, true);
  document.addEventListener("pointerdown", rememberPointer, true);
  import.meta.hot?.dispose(() => {
    document.removeEventListener("focusin", rememberFocus, true);
    document.removeEventListener("click", rememberFocus, true);
    document.removeEventListener("pointerdown", rememberPointer, true);
  });
}

function recentOpener() {
  const candidates = lastWasPointer ? [lastPointer, lastFocused] : [lastFocused, lastPointer];
  return candidates.find(target => target?.isConnected && !target.closest(dialogSelector)) ?? null;
}

function restoreFocus(target: HTMLElement | null) {
  // Restore only when focus fell back to the body after the dialog detached.
  if (document.activeElement !== document.body) return;
  target?.focus();
  if (document.activeElement === target) return;

  const heading = document.querySelector<HTMLElement>("main h1");
  if (heading) {
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
}

const Dialog = DialogPrimitive.Root;

const DialogPortal = DialogPrimitive.Portal;

const DialogOverlay = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={`fixed inset-0 z-50 bg-black/50 ${className || ""}`}
    {...props}
  />
));
DialogOverlay.displayName = DialogPrimitive.Overlay.displayName;

const DialogContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content>
>(({ className, children, onOpenAutoFocus, onCloseAutoFocus, onEscapeKeyDown, ...props }, ref) => {
  const opener = React.useRef<HTMLElement | null>(null);

  return <DialogPortal>
    <DialogOverlay />
    <DialogPrimitive.Content
      ref={ref}
      className={`fixed left-[50%] top-[50%] z-50 grid w-full max-w-lg translate-x-[-50%] translate-y-[-50%] gap-4 border bg-background p-6 shadow-lg duration-200 sm:rounded-lg ${className || ""}`}
      {...props}
      onEscapeKeyDown={event => {
        onEscapeKeyDown?.(event);
        if (document.activeElement?.closest(".ui-select-trigger[aria-expanded=true], .ui-date-calendar")) event.preventDefault();
      }}
      onOpenAutoFocus={event => {
        const active = document.activeElement;
        opener.current = active === document.body ? recentOpener()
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
        lastFocused = null;
        lastPointer = null;
      }}
    >
      {children}
      <DialogPrimitive.Close className="dialog-close absolute right-4 top-4 rounded-sm opacity-70 transition-opacity hover:opacity-100 focus:opacity-100 disabled:pointer-events-none data-[state=open]:bg-accent data-[state=open]:text-muted-foreground">
        <X className="h-4 w-4" />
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
    className={`flex flex-col space-y-1.5 text-center sm:text-left border-b pb-3 ${className || ""}`}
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
    className={`flex flex-col-reverse sm:flex-row sm:justify-end sm:space-x-2 ${className || ""}`}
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
    className={`text-lg font-semibold leading-none tracking-tight ${className || ""}`}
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
