import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "../components/ui/dialog";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getPropertyKnowledge, propertyDocumentContentUrl, queryPropertyKnowledge } from "../api/endpoints";
import type { KnowledgeAnswerOut, KnowledgeSource, PropertyKnowledgeOverview, PropertyRule } from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { countOf } from "../lib/format";
import { ruleTopicLabel } from "../lib/domainLabels";
import { headerRow } from "../lib/utils";
import { PropertyDocuments } from "../components/knowledge/PropertyDocuments";
import { RuleCard } from "../components/knowledge/RuleCard";
import { KnowledgeSearch } from "../components/knowledge/KnowledgeSearch";
import { KnowledgeAnswer } from "../components/knowledge/KnowledgeAnswer";
import { BreakableText } from "../components/ui/BreakableText";

export function PropertyKnowledgePage() {
  const { propertyId } = useParams<{ propertyId: string }>();
  const [overview, setOverview] = useState<PropertyKnowledgeOverview | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<KnowledgeAnswerOut | null>(null);
  const [questionError, setQuestionError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [selectedSource, setSelectedSource] = useState<KnowledgeSource | null>(null);
  const [viewerError, setViewerError] = useState(false);
  const answerHeading = useRef<HTMLHeadingElement | null>(null);
  const [viewerKey, setViewerKey] = useState(0);

  const load = useCallback(() => {
    if (!propertyId) return;
    setLoading(true);
    setError(null);
    void getPropertyKnowledge(propertyId, { includeHistory: showHistory })
      .then(setOverview)
      .catch((reason: unknown) => setError(reason instanceof ApiError ? reason.message : "Gebäudewissen konnte nicht geladen werden."))
      .finally(() => setLoading(false));
  }, [propertyId, showHistory]);

  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const openSource = (source: KnowledgeSource) => {
    setViewerError(false);
    setSelectedSource(source);
  };

  async function submitQuestion(event: React.FormEvent) {
    event.preventDefault();
    if (!propertyId || !question.trim()) return;
    setAsking(true);
    setQuestionError(null);
    setAnswer(null);
    try {
      const result = await queryPropertyKnowledge(propertyId, question.trim());
      setAnswer(result);
      window.setTimeout(() => answerHeading.current?.focus(), 0);
    } catch (reason) {
      // The server says why; the page's own sentence stands in for a 503 that brings no text, as a gateway's does.
      setQuestionError(!(reason instanceof ApiError) ? "Die Frage konnte nicht beantwortet werden."
        : errorMessage(reason, reason.status === 503
          ? "Die automatisierte Antwort ist vorübergehend nicht verfügbar. Dokumente, Regeln und Suche bleiben nutzbar." : undefined));
    } finally { setAsking(false); }
  }

  if (loading) return <ListState loading error={null} retry={load} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (error || !overview || !propertyId) return <div className="knowledge-page grid !gap-6 [&>*]:!my-0">
    <p><Link to={`/objekte/${propertyId}`} className="link">← Zum Objekt</Link></p>
    <h1>Dokumente &amp; Wissen</h1>
    <ListState flush loading={false} error={error ?? "Objekt nicht gefunden."} retry={load} empty={null} />
  </div>;

  // The topic is a free text of the reading model: rules of topics that read alike share one heading.
  const topics = new Map<string, PropertyRule[]>();
  for (const [topic, topicRules] of Object.entries(overview.rules_by_topic)) {
    const label = ruleTopicLabel(topic);
    topics.set(label, [...(topics.get(label) ?? []), ...topicRules]);
  }
  const shownTopics = [...topics].map(([label, topicRules]) => [label, topicRules.filter((rule) => showHistory || (rule.status !== "SUPERSEDED" && rule.status !== "RETRACTED"))] as const)
    .filter(([, topicRules]) => topicRules.length > 0);
  const ruleCount = [...topics.values()].flat().length;
  return <div className="knowledge-page grid !gap-6 [&>*]:!my-0">
    <p><Link to={`/objekte/${propertyId}`} className="link">← Zum Objekt</Link></p>
    <div className={`knowledge-page-heading ${headerRow}`}>
      <div className="[&>*]:!my-0"><h1>Dokumente &amp; Wissen</h1><p>Freigegebene Teilungserklärungsdaten mit nachvollziehbaren Quellen.</p></div>
      <span className="knowledge-counts">{countOf(overview.documents.length, "Dokument", "Dokumente")} · {countOf(ruleCount, "Regel", "Regeln")}</span>
    </div>
    <PropertyDocuments documents={overview.documents} relations={overview.document_relations} />

    <section className="knowledge-section grid !gap-4 [&>*]:!my-0" aria-labelledby="knowledge-rules-heading">
      <div className={headerRow}><h2 id="knowledge-rules-heading">Geltende Regeln</h2><button type="button" className="btn btn--small" aria-pressed={showHistory} onClick={() => setShowHistory((value) => !value)}>{showHistory ? "Verlauf ausblenden" : "Verlauf anzeigen"}</button></div>
      <ListState flush loading={false} error={null} retry={load} empty={shownTopics.length ? null : "Keine freigegebenen Regeln vorhanden."} />
      {shownTopics.map(([label, topicRules], index) => <section key={label} className="knowledge-topic" aria-labelledby={`knowledge-topic-${index}`}>
        <h3 id={`knowledge-topic-${index}`}><BreakableText>{label}</BreakableText></h3>
        {topicRules.map((rule) => <RuleCard key={rule.id} rule={rule} onSource={openSource} />)}
      </section>)}
    </section>

    <KnowledgeSearch propertyId={propertyId} onSource={openSource} />

    <section className="knowledge-section grid !gap-4 [&>*]:!my-0" aria-labelledby="knowledge-question-heading">
      <h2 id="knowledge-question-heading">Frage an Gebäudewissen</h2>
      <p className="knowledge-disclosure">Automatisierte Zusammenfassung freigegebener Teilungserklärungsdaten. Sie ändert keine Abrechnung, Reparaturzuständigkeit, Verträge oder Stammdaten.</p>
      <form onSubmit={submitQuestion} className="knowledge-question-form !gap-4">
        <label>Frage an Gebäudewissen<textarea value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={2000} /></label>
        <div className="actions"><button className="btn btn--primary" type="submit" disabled={asking || !question.trim()}>{asking ? "Prüfe…" : "Frage stellen"}</button></div>
      </form>
      {questionError && <Notice tone="error">{questionError}</Notice>}
      {answer && <div ref={(node) => { answerHeading.current = node?.querySelector("#knowledge-answer-heading") ?? null; }}><KnowledgeAnswer answer={answer} onSource={openSource} /></div>}
    </section>

    {selectedSource && <Dialog open onOpenChange={open => { if (!open) setSelectedSource(null); }}>
      <DialogContent aria-label={`Originalquelle: ${selectedSource.document_title}`}
        onOpenAutoFocus={event => { event.preventDefault(); (event.target as HTMLElement).querySelector<HTMLButtonElement>(".dialog-close")?.focus(); }}>
        <DialogTitle>Originalquelle: <BreakableText>{selectedSource.document_title}</BreakableText></DialogTitle>
        <DialogDescription><BreakableText>{`${selectedSource.section ?? ""} ${selectedSource.printed_page ? ` · gedruckte Seite ${selectedSource.printed_page}` : ""}`}</BreakableText></DialogDescription>
        <p><BreakableText>{selectedSource.quote}</BreakableText></p>
        {viewerError && <Notice tone="error">Das PDF konnte nicht geladen werden. Die Quellenangaben bleiben verfügbar.</Notice>}
        <DialogFooter><button type="button" className="btn btn--primary" onClick={() => { setViewerError(false); setViewerKey((value) => value + 1); }}>PDF neu laden</button><a className="btn" href={propertyDocumentContentUrl(propertyId, selectedSource.document_id, selectedSource.pdf_page)} target="_blank" rel="noreferrer">PDF separat öffnen</a></DialogFooter>
        <iframe key={viewerKey} title={`Originalquelle: ${selectedSource.document_title}`} src={propertyDocumentContentUrl(propertyId, selectedSource.document_id, selectedSource.pdf_page)} onError={() => setViewerError(true)} onErrorCapture={() => setViewerError(true)} />
      </DialogContent>
    </Dialog>}
  </div>;
}
