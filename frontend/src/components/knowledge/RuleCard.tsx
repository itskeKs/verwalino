import { knowledgeStatusLabels } from "../../lib/domainLabels";
import { ruleEffectRows, ruleScopeText } from "../../lib/ruleDisplay";
import { useId, useState } from "react";
import type { KnowledgeSource, PropertyRule } from "../../api/types";
import { KnowledgeSourceButton } from "./KnowledgeSourceButton";

export function RuleCard({ rule, onSource }: { rule: PropertyRule; onSource: (source: KnowledgeSource) => void }) {
  const [expanded, setExpanded] = useState(true);
  const detailsId = useId();
  return <article className="knowledge-rule" aria-label={`Regel ${rule.title}`}>
    <header>
      <div>
        <h3><button type="button" className="knowledge-rule-toggle" onClick={() => setExpanded((value) => !value)} aria-expanded={expanded} aria-controls={detailsId} aria-label={`${rule.title} ein-/ausklappen`}>{rule.title}</button></h3>
        <p>{rule.summary}</p>
      </div>
      <span className={`knowledge-status knowledge-status--${rule.status.toLowerCase()}`} role="status">{rule.status === "NEEDS_CLARIFICATION" ? "⚠ " : rule.status === "EFFECTIVE" ? "✓ " : ""}{knowledgeStatusLabels[rule.status]}</span>
    </header>
    {expanded && <div id={detailsId} className="knowledge-rule-expanded">
      <dl className="knowledge-rule-details">
        <div><dt>Geltungsbereich</dt><dd>{ruleScopeText(rule.scope)}</dd></div>
        {ruleEffectRows(rule.effect).map((row, index) => <div key={index}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}
        <div><dt>Gültigkeit</dt><dd>{knowledgeStatusLabels[rule.status]}</dd></div>
      </dl>
      {rule.sources.length > 0 && <div className="knowledge-sources">
        <strong>Quellen</strong>
        {rule.sources.map((source) => <KnowledgeSourceButton key={source.id} source={source} onSource={onSource} />)}
      </div>}
    </div>}
  </article>;
}
