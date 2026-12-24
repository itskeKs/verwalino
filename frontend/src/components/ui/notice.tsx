import type { ReactNode } from "react";
import { CircleCheck, CircleAlert, Info, TriangleAlert } from "lucide-react";
import "./notice.css";

const tones = {
  info: { role: "note", icon: Info },
  warning: { role: "note", icon: TriangleAlert },
  success: { role: "status", icon: CircleCheck },
  error: { role: "alert", icon: CircleAlert },
};

// `sticky`: the confirmation of a save stays at the top edge while the form it came from is far down the page.
export function Notice({ tone, sticky, children }: { tone: keyof typeof tones; sticky?: boolean; children: ReactNode }) {
  const { role, icon: Icon } = tones[tone];
  return <div role={role} className="ui-notice" data-tone={tone} data-sticky={sticky || undefined}>
    <Icon aria-hidden="true" size={20} />
    <div>{children}</div>
  </div>;
}
