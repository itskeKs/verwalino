import { type HTMLAttributes } from "react";
import { cn } from "../../lib/utils";

export type BadgeTone =
  | "default"
  | "primary"
  | "success"
  | "warning"
  | "destructive"
  | "info"
  | "outline";

interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
}

export function Badge({ className, tone = "default", ...props }: BadgeProps) {
  return <span className={cn("badge", tone !== "default" && `badge--${tone}`, className)} {...props} />;
}
