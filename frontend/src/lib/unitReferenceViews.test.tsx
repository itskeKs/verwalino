import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import * as endpoints from "../api/endpoints";
import { api } from "../api/client";
import type { DeclarationCandidate, PropertyRule } from "../api/types";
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
import { unitNameLookup } from "./candidateDisplay";

vi.mock("../components/AttachmentsPanel", () => ({ AttachmentsPanel: () => null }));
vi.mock("../components/MeterPanel", () => ({ MeterPanel: () => null }));
afterEach(cleanup);

const text = (value: string) => ({ kind: "TEXT", value });
const keys = ["unit:1#1", "unit:1#2", "unit:2#1"];
function proposal(id: string, candidate_type: DeclarationCandidate["candidate_type"], proposed_value_json: Record<string, unknown>): DeclarationCandidate {
  return {
    id, candidate_type, stable_key: id, subject_key: id, operation: "CREATE", field_key: null,
    proposed_value_json, previous_value_json: null, corrected_value_json: null,
    confidence: "0.98", risk_class: "CRITICAL", requires_individual_review: true, review_status: "PENDING",
    review_comment: null, issues: [], evidence: [{ id, document_id: "doc", pdf_page: 1, printed_page: null,
      field_path: "unit_subject_key", section_ref: null, quote: "Zufahrt zum Hof" }],
  };
}

function references(key: string) {
  return {
    scope: { unit_subject_keys: [key], building_parts: [key], participant_groups: [key], additional_scope: [key] },
    effect: { exceptions: ["Haus B", key], responsibility: [key, "Verwaltung"], allocation_formula: { parts: [{ label: "Kosten", applies_to: [key, "Haus A"] }] } },
  };
}

const approvedRule: PropertyRule = {
  id: "rule", kind: "RULE", topic: "REPAIRS", title: "Zufahrt", summary: "Zufahrt freihalten.",
  status: "EFFECTIVE", ...references(keys[1]), sources: [], score: 1, relations: [],
};

function proposals(matched: boolean) {
  const units = keys.flatMap((subject_key, i) => {
    const fields = { number: text(i === 2 ? "2" : "1"), usage_type: text(i === 1 ? "STELLPLATZ" : "WOHNUNG") };
    if (!matched) return [{ ...proposal("new" + i, "UNIT_CREATE", fields), subject_key }];
    return Object.entries(fields).map(([field_key, fact]) => ({
      ...proposal(field_key + i, "UNIT_FIELD", fact), field_key, subject_key, previous_value_json: fact, operation: "KEEP" as const,
    }));
  });
  const rule = { title: "Zufahrt", subject_key: keys[1], ...references(keys[1]) };
  return [
    ...units,
    proposal("ambiguous", "ASSIGNMENT", { unit_subject_key: text("unit:1") }),
    proposal("single", "ASSIGNMENT", { designation: text("Keller"), unit_subject_key: text(keys[2]) }),
    proposal("options", "ASSIGNMENT", { designation: text("Hof"), unit_subject_key: { alternatives: keys.map(text) } }),
    proposal("scope", "RULE", rule),
    proposal("versions", "RULE", { alternatives: [rule, { ...rule, subject_key: keys[0], ...references(keys[0]) }] }),
  ];
}

const files = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw", import: "default", eager: true,
});
const types = /\b(DeclarationCandidate|CandidateEvidence|ApprovalPreview|PropertyRule|KnowledgeHit|KnowledgeAnswerOut|PropertyKnowledgeOverview)\b/;
const candidates = proposals(false);
const preview = { import_id: "i", draft_revision: 1, can_approve: true, issues: [], pending_candidate_ids: [], import_mode: "NEW_PROPERTY" as const };
const overview = { property_id: "p", documents: [], document_relations: [], open_rule_topics: [], rules_by_topic: { REPAIRS: [approvedRule] } };
const props = {
  importId: "i", draftRevision: 1, unitName: unitNameLookup(candidates), documentTitles: new Map([["doc", "Urkunde"]]),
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
    await screen.findByText(/Einheiten 1/);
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
  "../components/knowledge/RuleCard.tsx": () => {
    render(<RuleCard rule={approvedRule} onSource={vi.fn()} />);
    expect(screen.getByText("Einheiten 1 · Gebäudeteile Einheit 1 · Betrifft Einheit 1 · Außerdem Einheit 1")).toBeVisible();
    expect(screen.getByText("Einheit 1; Verwaltung")).toBeVisible();
    expect(screen.getByText(/gilt für Einheit 1, Haus A/)).toBeVisible();
  },
  "../components/knowledge/KnowledgeSearch.tsx": async () => {
    vi.spyOn(endpoints, "searchPropertyKnowledge").mockResolvedValue({ property_id: "p", normalized_query: "1", limit: 20, include_history: false,
      hits: [{ ...approvedRule, kind: "FACT", title: "Einheit", summary: keys[1], effect: { field_key: "unit_subject_key" } }] });
    render(<KnowledgeSearch propertyId="p" onSource={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "1" } });
    expect(await screen.findByText("Einheit 1")).toBeVisible();
  },
  "../components/knowledge/KnowledgeAnswer.tsx": () => render(<KnowledgeAnswer onSource={vi.fn()} answer={{
    status: "ANSWER", answer: "Einheit 1", fact_ids: ["fact"], rule_ids: ["rule"], source_ids: [], sources: [],
  }} />),
};

it("registers every view that handles unit references", () => {
  expect(Object.keys(files).filter(path => types.test(files[path])).sort()).toEqual(Object.keys(cases).sort());
});

function checkVisibleValues() {
  const body = document.body.cloneNode(true) as HTMLElement;
  body.querySelectorAll("textarea[id^=candidate-correction-]").forEach(editor => editor.remove());
  const values = [body.textContent,
    ...Array.from(document.querySelectorAll("[aria-label],[title]"), node => [node.getAttribute("aria-label"), node.getAttribute("title")]).flat()];
  expect(values.join(" ")).not.toMatch(/unit:|\d#\d/);
}

for (const [path, show] of Object.entries(cases)) it("hides import keys in " + path, async () => {
  await show();
  checkVisibleValues();
});

it.each([false, true])("uses the same unit names throughout the review (matched: %s)", async matched => {
  await review(matched);
  checkVisibleValues();
  const card = (id: string) => within(document.getElementById(id)!.closest("article")!);
  expect(card("ambiguous").getByText("1")).toBeVisible();
  expect(card("single").getByText("2")).toBeVisible();
  expect(card("options").getByText("1 (Wohnung) oder 1 (Stellplatz) oder 2")).toBeVisible();
  expect(card("scope").getByText("Einheiten 1 (Stellplatz) · Gebäudeteile Einheit 1 (Stellplatz) · Betrifft Einheit 1 (Stellplatz) · Außerdem Einheit 1 (Stellplatz)")).toBeVisible();
  expect(card("scope").getByText("Einheit 1 (Stellplatz); Verwaltung")).toBeVisible();
  expect(card("scope").getByText(/gilt für Einheit 1 \(Stellplatz\), Haus A/)).toBeVisible();
  expect(card("versions").getByText("Einheit 1 (Wohnung)")).toBeVisible();
  expect(card("versions").getByText("Einheiten 1 (Wohnung) · Gebäudeteile Einheit 1 (Wohnung) · Betrifft Einheit 1 (Wohnung) · Außerdem Einheit 1 (Wohnung)")).toBeVisible();
});
