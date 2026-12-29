import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import * as endpoints from "../api/endpoints";
import { api } from "../api/client";
import * as auth from "../auth/useAuth";
import { DeclarationReviewPage } from "../pages/DeclarationReviewPage";
import { PropertyKnowledgePage } from "../pages/PropertyKnowledgePage";
import { PropertyDetailPage } from "../pages/PropertyDetailPage";
import { ApprovalSummary } from "../components/declarations/ApprovalSummary";
import { ReviewGroup } from "../components/declarations/ReviewGroup";
import { CandidateDecision } from "../components/declarations/CandidateDecision";
import { EvidenceViewer } from "../components/declarations/EvidenceViewer";
import { RuleCard } from "../components/knowledge/RuleCard";
import { KnowledgeSearch } from "../components/knowledge/KnowledgeSearch";
import { KnowledgeAnswer } from "../components/knowledge/KnowledgeAnswer";
import { approvedRule, keys, proposals } from "../test/unitReferences";
import { unitLabels } from "./unitLabels";

vi.mock("../components/AttachmentsPanel", () => ({ AttachmentsPanel: () => null }));
vi.mock("../components/MeterPanel", () => ({ MeterPanel: () => null }));
afterEach(cleanup);

const files = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});
const types = /\b(DeclarationCandidate|CandidateEvidence|ApprovalPreview|PropertyRule|KnowledgeHit|KnowledgeAnswerOut|PropertyKnowledgeOverview)\b/;
const candidates = proposals(false);
const preview = { import_id: "i", draft_revision: 1, can_approve: true, issues: [], pending_candidate_ids: [], import_mode: "NEW_PROPERTY" as const };
const overview = { property_id: "p", documents: [], document_relations: [], open_rule_topics: [], rules_by_topic: { REPAIRS: [approvedRule] } };
const props = {
  importId: "i", draftRevision: 1, labels: unitLabels(candidates), documentTitles: new Map([["doc", "Urkunde"]]),
  decisionLock: { pending: false, acquire: () => vi.fn(), keepFocus: vi.fn(), takeFocus: () => null },
  onSaved: vi.fn(), onStale: vi.fn(),
};

function session() {
  vi.spyOn(auth, "useAuth").mockReturnValue({ loading: false, session: { user_id: "u", organization_id: "o", role: "OWNER_ADMIN" },
    login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() });
}

async function review(matched = false) {
  session();
  vi.spyOn(api, "get").mockResolvedValue({ mode: "PREPARATION", changed_at: null });
  vi.spyOn(endpoints, "listDeclarationCandidates").mockImplementation(async () => proposals(matched));
  vi.spyOn(endpoints, "listDeclarationDocuments").mockResolvedValue([]);
  vi.spyOn(endpoints, "getDeclarationApprovalPreview").mockResolvedValue(preview);
  render(<MemoryRouter initialEntries={["/i"]}><Routes><Route path="/:importId" element={<DeclarationReviewPage />} /></Routes></MemoryRouter>);
  await screen.findByText("Zuordnung");
}

const cases = {
  "../pages/DeclarationReviewPage.tsx": review,
  "../pages/PropertyKnowledgePage.tsx": async () => {
    vi.spyOn(endpoints, "getPropertyKnowledge").mockResolvedValue(overview);
    render(<MemoryRouter initialEntries={["/p"]}><Routes><Route path="/:propertyId" element={<PropertyKnowledgePage />} /></Routes></MemoryRouter>);
    await screen.findByText(/Einheiten G1/);
  },
  "../pages/PropertyDetailPage.tsx": async () => {
    session();
    vi.spyOn(endpoints, "getPropertyKnowledge").mockResolvedValue(overview);
    vi.spyOn(endpoints, "getProperty").mockResolvedValue({ id: "p", name: "Haus A", management_type: "MIET", fiscal_year_start_month: 1 } as Awaited<ReturnType<typeof endpoints.getProperty>>);
    vi.spyOn(endpoints, "listUnits").mockResolvedValue([]);
    render(<MemoryRouter initialEntries={["/p"]}><Routes><Route path="/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>);
    await screen.findByText("Dokumente & Wissen");
  },
  "../components/declarations/ReviewGroup.tsx": () => render(<ReviewGroup {...props} title="Vorschläge" candidates={candidates} onBulkAccept={vi.fn()} bulkPending={false} />),
  "../components/declarations/CandidateDecision.tsx": () => render(<>{candidates.map(candidate => <CandidateDecision key={candidate.id} {...props} candidate={candidate} />)}</>),
  "../components/declarations/ApprovalSummary.tsx": () => render(<ApprovalSummary preview={preview} candidates={candidates} documents={[]} submitting={false} onConfirm={vi.fn()} onClose={vi.fn()} error={null} />),
  "../components/declarations/EvidenceViewer.tsx": () => render(<EvidenceViewer {...props} evidence={candidates.flatMap(c => c.evidence)} />),
  "../components/knowledge/RuleCard.tsx": () => render(<RuleCard rule={approvedRule} onSource={vi.fn()} />),
  "../components/knowledge/KnowledgeSearch.tsx": async () => {
    vi.spyOn(endpoints, "searchPropertyKnowledge").mockResolvedValue({ property_id: "p", normalized_query: "G1", limit: 20, include_history: false,
      hits: [{ ...approvedRule, kind: "FACT", title: "Einheit", summary: "G1", effect: { field_key: "unit_subject_key" } }] });
    render(<KnowledgeSearch propertyId="p" onSource={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "G1" } });
    await screen.findByText("G1");
  },
  "../components/knowledge/KnowledgeAnswer.tsx": () => render(<KnowledgeAnswer onSource={vi.fn()} answer={{
    status: "ANSWER", answer: "Einheit G1", fact_ids: ["fact"], rule_ids: ["rule"], source_ids: [], sources: [],
  }} />),
};

it("registers every view that handles unit references", () => {
  expect(Object.keys(files).filter(path => types.test(files[path])).sort()).toEqual(Object.keys(cases).sort());
});

function checkVisibleValues() {
  const values = [document.body.textContent, ...Array.from(document.querySelectorAll("textarea"), field => field.value),
    ...Array.from(document.querySelectorAll("[aria-label],[title]"), node => [node.getAttribute("aria-label"), node.getAttribute("title")]).flat()];
  expect(values.join(" ")).not.toMatch(/unit:|\d#\d/);
}

for (const [path, show] of Object.entries(cases)) it("hides import keys in " + path, async () => {
  await show();
  checkVisibleValues();
});

it.each([false, true])("round trips all visible unit names (matched: %s)", async matched => {
  const save = vi.spyOn(endpoints, "reviewDeclarationCandidate").mockResolvedValue({ draft_revision: 2, candidate: null, candidates: [] });
  await review(matched);
  checkVisibleValues();
  const labels = new Map(keys.map((key, index) => {
    const heading = document.getElementById((matched ? "number" : "new") + index)!;
    return [heading.textContent!.replace(/^Einheit /, "").replace(/: Nummer$/, ""), key];
  }));
  expect(labels.size).toBe(keys.length);
  const card = within(document.getElementById("ambiguous")!.closest("article")!);
  const seen = new Set(labels.keys());
  function collect(text: string) {
    if (!text.includes("nicht eindeutig") && !text.includes("nicht im Import")) seen.add(text.replace(/^Einheit /, ""));
  }
  for (const help of screen.getAllByText(/kommen in Frage:|zum Beispiel „/)) {
    const message = help.textContent!;
    if (message.includes("kommen in Frage:")) message.split(": ")[1].slice(0, -1).split(", ").forEach(collect);
    else collect(message.split("„")[1].split("“")[0]);
  }
  for (const id of ["ambiguous", "options", "single", "scope", "versions"]) {
    const article = document.getElementById(id)!.closest("article")!;
    for (const row of article.querySelectorAll("dd")) {
      const text = row.textContent!;
      if (text.startsWith("Einheiten ")) collect(text.slice(10).split(" · ")[0]);
      for (const match of text.matchAll(/Einheit (.+?)(?= · |$)/g)) collect(match[1]);
      if (row.previousElementSibling?.textContent === "Einheit") text.split(" oder ").forEach(collect);
    }
    const value = JSON.parse(article.querySelector("textarea")!.value);
    const reference = value.unit_subject_key;
    if (reference) {
      for (const item of reference.alternatives ?? [reference]) collect(item.value);
    } else {
      for (const rule of value.alternatives ?? [value]) {
        collect(rule.subject_key);
        rule.scope.unit_subject_keys.forEach(collect);
        rule.scope.additional_scope.forEach(collect);
        rule.effect.responsibility.forEach(collect);
        rule.effect.allocation_formula.parts[0].applies_to.forEach(collect);
      }
    }
  }
  const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
  for (const label of seen) {
    expect(labels.has(label)).toBe(true);
    fireEvent.change(editor, { target: { value: JSON.stringify({ unit_subject_key: { kind: "TEXT", value: label } }) } });
    const button = card.getByText("Korrektur speichern");
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    await waitFor(() => expect(save.mock.lastCall?.[2]).toMatchObject({ corrected_value: { unit_subject_key: { value: labels.get(label) } } }));
  }
});
