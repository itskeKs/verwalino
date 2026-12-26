import { ListState } from "../components/ui/list-state";
import { Link } from "react-router-dom";
import { Badge, type BadgeTone } from "../components/ui/badge";
import { useMeldungen } from "../components/meldungen/useMeldungen";
import { formatDateTime } from "../lib/format";
import { INTAKE_STAGE_LABELS, type IntakeStage } from "../lib/intakeStages";
import type { MeldungState } from "../api/types";
import { BreakableText } from "../components/ui/BreakableText";

const TONES: Record<MeldungState, BadgeTone> = {
  WAITING: "default",
  RUNNING: "primary",
  REVIEW: "warning",
  FAILED: "destructive",
};

// The word for how far a Posteingang batch has come, from the table the batch page reads; a key it does not know says nothing.
const stageLabel = (stage: string | null) => stage !== null && Object.prototype.hasOwnProperty.call(INTAKE_STAGE_LABELS, stage) ? INTAKE_STAGE_LABELS[stage as IntakeStage] : null;

/** The Meldungen of the signed-in user: one row for each, leading to the page of its subject. */
export function MeldungenPage() {
  const { items, failed, reload } = useMeldungen();
  return (
    <div className="max-w-3xl grid gap-6 [&>*]:!my-0">
      <div className="page-heading">
        <h1>Meldungen</h1>
      </div>
      <ListState flush loading={!items && !failed} error={failed ? "Die Meldungen konnten nicht geladen werden." : null}
        retry={reload} empty={items?.length === 0 ? "Keine Meldungen vorhanden." : null} />
      {items && items.length > 0 && (
        <ul aria-label="Meldungen" className="grid gap-4 list-none p-0 [&>*]:!my-0">
          {items.map((item) => (
            <li key={`${item.kind}:${item.id}`} className="min-w-0">
              <Link to={item.target} className="card meldung-row !gap-2">
                <span className="flex flex-wrap items-start justify-between gap-2">
                  <span className="font-semibold min-w-0"><BreakableText>{item.title}</BreakableText></span>
                  <Badge tone={TONES[item.state]}>{item.state_label}</Badge>
                </span>
                <span className="text-sm"><BreakableText>{item.subject}</BreakableText></span>
                {stageLabel(item.stage) && <span className="text-sm">Stufe: {stageLabel(item.stage)}</span>}
                {item.at && <span className="text-sm text-muted-foreground">{item.kind === "INTAKE_BATCH" ? "Eingang vom" : "Gestartet:"} {formatDateTime(item.at)}</span>}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
