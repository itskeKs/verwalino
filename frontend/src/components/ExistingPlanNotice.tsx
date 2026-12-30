import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { ApiError } from "../api/client";
import type { EconomicPlan } from "../api/types";
import { formatDate } from "../lib/format";
import { economicPlanStatusLabels as STATUS_LABELS } from "../lib/domainLabels";
import { Notice } from "./ui/notice";

type Props = {
  plans: EconomicPlan[];
  propertyId: string;
  scopeId?: string | null;
  start?: string;
  end?: string;
};

function PlanLink({ id, children }: { id: string; children: ReactNode }) {
  return <Link className="link underline" to={`/wirtschaftsplaene/${id}`}>{children}</Link>;
}

/** The sentence of a `plan_period_conflict` refusal; the name of the plan it carries becomes a link to that plan. */
export function PlanPeriodRefusal({ error }: { error: ApiError }) {
  const { existing_plan_id: id, existing_plan_name: name } =
    (error.payload ?? {}) as { existing_plan_id?: string; existing_plan_name?: string };
  const [before, after] = name ? error.message.split(name) : [error.message];
  if (!id || after === undefined) return <>{error.message}</>;
  return <>{before}<PlanLink id={id}>{name}</PlanLink>{after}</>;
}

export function ExistingPlanNotice({ plans, propertyId, scopeId, start, end }: Props) {
  if (!propertyId || !start || !end) return null;
  const matches = plans.filter(plan => plan.property_id === propertyId
    && plan.period_start === start && plan.period_end === end
    && (!scopeId || plan.accounting_scope_id === scopeId));
  if (!matches.length) return null;

  return <div className="form-full-width">
    <Notice tone="warning" live>
      <p>Für den Zeitraum {formatDate(start)} bis {formatDate(end)} gibt es bereits {matches.length === 1
        ? "einen Wirtschaftsplan" : `${matches.length} Wirtschaftspläne`}:</p>
      <ul>{matches.map(plan => <li key={plan.id}>
        <PlanLink id={plan.id}>
          Wirtschaftsplan {plan.plan_year} ({STATUS_LABELS[plan.status] ?? "Unbekannter Status"})
        </PlanLink>
      </li>)}</ul>
      {matches.some(plan => plan.status === "finalized") &&
        <p>Einen finalisierten Wirtschaftsplan ändern Sie nur über „Korrektur erstellen“.</p>}
    </Notice>
  </div>;
}
