import type { ReactNode } from "react";
import { CircleCheck, CircleAlert, Info, TriangleAlert } from "lucide-react";
import "./notice.css";

const tones = {
  info: { role: "note", icon: Info },
  warning: { role: "note", icon: TriangleAlert },
  success: { role: "status", icon: CircleCheck },
  error: { role: "alert", icon: CircleAlert },
};

export function Notice({ tone, children }: { tone: keyof typeof tones; children: ReactNode }) {
  const { role, icon: Icon } = tones[tone];
  return <div role={role} className="ui-notice" data-tone={tone}>
    <Icon aria-hidden="true" size={20} />
    <div>{children}</div>
  </div>;
}
