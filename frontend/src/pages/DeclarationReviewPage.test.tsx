import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import * as declarationApi from "../api/endpoints";
import { api, ApiError } from "../api/client";
import type { ApprovalPreview, DeclarationCandidate, DeclarationDocument } from "../api/types";
import { DeclarationReviewPage } from "./DeclarationReviewPage";
import { issuePrefix } from "../components/declarations/issuePrefix";
import * as auth from "../auth/useAuth";

const documents: DeclarationDocument[] = [{
  id: "document-1", property_id: null, doc_type: "DECLARATION", document_role: "DECLARATION",
  title: "Teilungserklärung Watelerstraße", original_filename: "teilung.pdf", mime_type: "application/pdf",
  content_byte_size: 10, content_sha256: "sha", sequence_no: 1,
}];

function candidate(overrides: Partial<DeclarationCandidate> = {}): DeclarationCandidate {
  return {
    id: "candidate-1", stable_key: "property:street", candidate_type: "PROPERTY_FIELD", subject_key: "property",
    field_key: "street", operation: "CREATE", previous_value_json: null,
    proposed_value_json: { value: "Watelerstraße 12" }, corrected_value_json: null,
    confidence: "0.98", risk_class: "LOW", requires_individual_review: false, review_status: "PENDING",
    review_comment: null,
    evidence: [{ id: "evidence-1", document_id: "document-1", field_path: "address.street", pdf_page: 5, printed_page: "3", section_ref: "§ 1", quote: "Watelerstraße 12" }],
    issues: [],
    ...overrides,
  };
}

const approveablePreview: ApprovalPreview = {
  import_id: "import-1", draft_revision: 3, can_approve: true, issues: [], pending_candidate_ids: [],
  import_mode: "NEW_PROPERTY",
};

function mockReviewData(items: DeclarationCandidate[] = [candidate()], preview = approveablePreview) {
  vi.spyOn(declarationApi, "listDeclarationCandidates").mockResolvedValue(items);
  vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue(documents);
  vi.spyOn(declarationApi, "getDeclarationApprovalPreview").mockResolvedValue(preview);
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

const STALE = () => new ApiError(409, "Der Entwurf wurde inzwischen geändert. Bitte prüfen Sie den aktuellen Stand erneut.", "STALE_DRAFT_REVISION");

// A draft whose revision rises with every saved decision, as the server's does; a request with any other revision is refused as stale.
function mockRevisionTrackingReview(items: DeclarationCandidate[], gatedReload?: Promise<void>) {
  const draft = { revision: 3, previewCalls: 0 };
  vi.spyOn(declarationApi, "listDeclarationCandidates").mockResolvedValue(items);
  vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValue(documents);
  vi.spyOn(declarationApi, "getDeclarationApprovalPreview").mockImplementation(async () => {
    draft.previewCalls += 1;
    if (draft.previewCalls === 2 && gatedReload) await gatedReload;
    return { ...approveablePreview, draft_revision: draft.revision };
  });
  const review = vi.spyOn(declarationApi, "reviewDeclarationCandidate").mockImplementation(async (_importId, _candidateId, body) => {
    if (body.draft_revision !== draft.revision) throw STALE();
    draft.revision += 1;
    return { draft_revision: draft.revision, candidate: null, candidates: [] };
  });
  return { draft, review };
}

function cardOf(heading: string) {
  return within(screen.getByRole("heading", { name: heading }).closest("article") as HTMLElement);
}

function RouteSwitchButton() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate("/teilungserklaerung/import/import-2/review")}>Zu Import B wechseln</button>;
}

function renderReview(withRouteSwitch = false) {
  vi.spyOn(auth, "useAuth").mockReturnValue({ loading: false, session: { user_id: "publisher", organization_id: "org", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() });
  return render(
    <MemoryRouter initialEntries={["/teilungserklaerung/import/import-1/review"]}>
      <Routes>
        <Route path="/teilungserklaerung/import/:importId/review" element={<>{withRouteSwitch && <RouteSwitchButton />}<DeclarationReviewPage /></>} />
        <Route path="/objekte/:propertyId" element={<p>Objekt property-canonical wurde übernommen.</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.spyOn(api, "get").mockResolvedValue({ mode: "PREPARATION", changed_at: null });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Teilungserklärung review", () => {
  it("preserves additional details when a proposed value is structured", async () => {
    mockReviewData([candidate({ proposed_value_json: { value: "Erdgeschoss", location: "Vorderhaus" } })]);
    renderReview();
    expect(await screen.findByText(/Lage: Vorderhaus/)).toBeVisible();
  });

  it.each([
    ["PREPARATION", "Der objektbezogene Quellschutz ist noch aus."],
    ["ENFORCED", "Mitarbeitende sehen nur ausdrücklich freigegebene Objektdaten"],
    ["PAUSED", "Quellen- und Finanzaktionen sind angehalten."],
  ])("shows the live %s protection state when preparing publication rights", async (mode, message) => {
    vi.mocked(api.get).mockResolvedValue({ mode, changed_at: null });
    mockReviewData();
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    expect(await screen.findByText((text) => text.includes(message))).toBeVisible();
    expect(api.get).toHaveBeenCalledWith("/api/access-preparation/source-security", expect.anything());
    expect(screen.queryByText(/Zugriffsbeschränkung ist noch nicht aktiviert/)).not.toBeInTheDocument();
  });

  it("reports unavailable protection when the current status cannot be loaded", async () => {
    vi.mocked(api.get).mockRejectedValue(new Error("Unavailable"));
    mockReviewData();
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    expect(await screen.findByText(/Der aktuelle Quellschutz ist nicht verfügbar/)).toBeVisible();
    expect(screen.queryByText(/noch nicht aktiviert|Quellschutz ist noch aus/)).not.toBeInTheDocument();
  });

  it("requires an explicit audience choice and reason, then retries the exact submitted grant", async () => {
    mockReviewData([candidate({ review_status: "ACCEPTED" })]);
    const approve = vi.spyOn(declarationApi, "approveDeclarationImport").mockRejectedValue(new Error("Antwort verloren"));
    vi.stubGlobal("crypto", { randomUUID: () => "audience-command-key" });
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    const choice = screen.getByRole("checkbox", { name: /Für mich Lesen/ });
    expect(choice).not.toBeChecked();
    fireEvent.click(choice);
    expect(screen.getByRole("button", { name: "Endgültig übernehmen" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Begründung"), { target: { value: "Objektfreigabe geprüft" } });
    fireEvent.click(screen.getByRole("button", { name: "Endgültig übernehmen" }));
    expect(await screen.findByText("Antwort verloren")).toBeVisible();
    expect(screen.getByLabelText("Begründung")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Endgültig übernehmen" }));
    await waitFor(() => expect(approve).toHaveBeenCalledTimes(2));
    expect(approve.mock.calls[0]).toEqual(approve.mock.calls[1]);
    expect(approve.mock.calls[0][1]).toEqual({
      draft_revision: 3, idempotency_key: "audience-command-key",
      new_property_audience: { label: "Gebäudedaten", reason: "Objektfreigabe geprüft", grants: [
        { user_id: "publisher", capabilities: ["read", "prepare", "approve", "export"], reason: "Objektfreigabe geprüft" },
      ] },
    });
    expect(screen.getByText(/objektbezogene Quellschutz ist noch aus/)).toBeVisible();
  });

  it("does not offer new audience creation for an existing property amendment", async () => {
    mockReviewData([candidate()], { ...approveablePreview, import_mode: "EXISTING_PROPERTY" });
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    expect(screen.queryByRole("checkbox", { name: /Für mich Lesen/ })).not.toBeInTheDocument();
  });

  it("identifies same-number unit fields by their proposed number and usage", async () => {
    mockReviewData(["WOHNUNG", "STELLPLATZ"].flatMap((usage, index) =>
      Object.entries({ usage_type: usage, number: "1" }).map(([field, value]) => candidate({
        id: usage + field, candidate_type: "UNIT_FIELD", subject_key: `unit:1#${index + 1}`, field_key: field,
        proposed_value_json: { kind: "TEXT", value },
      }))),
    );
    renderReview();
    await screen.findByRole("heading", { name: "Einheit 1 (Wohnung): Nummer" });
    expect(screen.getByRole("heading", { name: "Einheit 1 (Stellplatz): Nummer" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\d#\d/);
  });

  it("names new units consistently in headings, assignments and rule scopes", async () => {
    const text = (value: string) => ({ kind: "TEXT", value });
    mockReviewData([
      ...["WOHNUNG", "STELLPLATZ"].map((usage, index) => candidate({
        id: usage, candidate_type: "UNIT_CREATE", subject_key: `unit:1#${index + 1}`, field_key: null,
        proposed_value_json: { number: text("1"), usage_type: text(usage) },
      })),
      candidate({ id: "assignment", candidate_type: "ASSIGNMENT", proposed_value_json: {
        unit_subject_key: text("unit:1#2"),
      } }),
      candidate({ id: "other", candidate_type: "ASSIGNMENT", proposed_value_json: {
        designation: text("Keller"), unit_subject_key: { alternatives: [text("unit:1#1"), text("unit:1#2")] },
      } }),
      candidate({ id: "rule", candidate_type: "RULE", proposed_value_json: {
        scope: { unit_subject_keys: ["unit:1#2"] },
      } }),
    ]);
    renderReview();
    await screen.findByText("Geltungsbereich");
    const assignment = cardOf("Zuordnung");
    expect(assignment.getByLabelText("Korrigierter JSON-Wert")).toHaveValue(
      JSON.stringify({ unit_subject_key: text("1 (Stellplatz)") }, null, 2),
    );
    expect(document.body.textContent).not.toMatch(/\d#\d/);
    expect(screen.getByRole("heading", { name: "Einheit 1 (Wohnung)" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Einheit 1 (Stellplatz)" })).toBeVisible();
    expect(screen.getByText("1 (Wohnung) oder 1 (Stellplatz)")).toBeVisible();
    expect(screen.getByText("1 (Stellplatz)")).toBeVisible();
    expect(screen.getByText("Einheiten 1 (Stellplatz)")).toBeVisible();
  });

  const text = (value: string) => ({ kind: "TEXT", value });
  const units = (numbers = ["1", "1"]) => numbers.map((number, i) => candidate({
    id: "unit-" + i, subject_key: "unit:1#" + (i + 1), candidate_type: "UNIT_CREATE", field_key: null,
    proposed_value_json: { number: text(number), usage_type: text(i ? "STELLPLATZ" : "WOHNUNG") },
  }));

  it.each(["ASSIGNMENT", "RULE"] as const)("resolves ambiguous %s references only by an exact unit label", async candidate_type => {
    const value = (label: string) => candidate_type === "RULE"
      ? { scope: { unit_subject_keys: ["unit:1#1", label] } } : { unit_subject_key: text(label) };
    const { review } = mockRevisionTrackingReview([...units(), candidate({ candidate_type, proposed_value_json: value("unit:1") })]);
    renderReview();
    await screen.findByText("Für „1 (nicht eindeutig)“ kommen in Frage: 1 (Wohnung), 1 (Stellplatz).");
    const card = cardOf(candidate_type === "RULE" ? "Regel" : "Zuordnung");
    expect(card.getByText(/1 \(nicht eindeutig\)$/, { selector: "dd" })).toBeVisible();
    const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    const original = editor.value;
    expect(original).toContain("1 (nicht eindeutig)");
    const submit = (label: string) => {
      fireEvent.change(editor, { target: { value: original.replace("1 (nicht eindeutig)", label) } });
      fireEvent.click(card.getByText("Korrektur speichern"));
    };
    submit("1");
    expect(card.getByText("Die Einheit „1“ ist nicht eindeutig. In Frage kommen: 1 (Wohnung), 1 (Stellplatz).")).toBeVisible();
    submit("7");
    expect(card.getByText("Die Einheit „7“ gibt es in diesem Import nicht. Bitte verwenden Sie die Bezeichnung aus der Überschrift einer Einheit.")).toBeVisible();
    expect(review).not.toHaveBeenCalled();
    submit("1 (Stellplatz)");
    await waitFor(() => expect(review.mock.calls[0][2]).toMatchObject({ corrected_value: value("unit:1#2") }));
  });

  it.each([
    [["1", "1"], ["1", "G1"], false],
    [["1", "2"], ["2", "1"], false],
    [["1", "2"], ["2", "1"], true],
  ] as const)("keeps a draft on the same unit across %s to %s (incomplete: %s)", async (before, after, incomplete) => {
    const assignment = candidate({ candidate_type: "ASSIGNMENT", proposed_value_json: { unit_subject_key: text("unit:1#2") } });
    const items = [...units([...before]), assignment];
    const { review } = mockRevisionTrackingReview(items);
    renderReview();
    await screen.findByText("Zuordnung");
    const card = cardOf("Zuordnung");
    const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    const draft = JSON.stringify({ ...JSON.parse(editor.value), description: text("Keller") });
    fireEvent.change(editor, { target: { value: incomplete ? draft.slice(0, -1) : draft } });
    vi.mocked(declarationApi.listDeclarationCandidates).mockResolvedValue([...units([...before]).map((unit, i) => ({
      ...unit, review_status: "CORRECTED" as const, corrected_value_json: { number: text(after[i]) },
    })), assignment]);
    fireEvent.click(screen.getAllByText("Akzeptieren")[0]);
    await screen.findByRole("heading", { name: "Einheit " + after[1] });
    if (incomplete) fireEvent.change(editor, { target: { value: draft } });
    expect(JSON.parse(editor.value).unit_subject_key.value).toBe(after[1]);
    fireEvent.click(card.getByText("Korrektur speichern"));
    await waitFor(() => expect(review.mock.calls[1]?.[2]).toMatchObject({ corrected_value: {
      unit_subject_key: text("unit:1#2"), description: text("Keller"),
    } }));
  });

  it("keeps an unresolved reference when only another field changes", async () => {
    const { review } = mockRevisionTrackingReview([...units(), candidate({
      candidate_type: "ASSIGNMENT", proposed_value_json: { unit_subject_key: text("unit:1") },
    })]);
    renderReview();
    await screen.findByText("Zuordnung");
    const card = cardOf("Zuordnung");
    const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    fireEvent.change(editor, { target: { value: JSON.stringify({ ...JSON.parse(editor.value), description: text("Hof") }) } });
    fireEvent.click(card.getByText("Korrektur speichern"));
    await waitFor(() => expect(review.mock.calls[0][2]).toMatchObject({ corrected_value: {
      unit_subject_key: text("unit:1"), description: text("Hof"),
    } }));
  });

  it("accepts a corrected number from a fresh card", async () => {
    const [flat, garage] = units();
    garage.review_status = "CORRECTED";
    garage.corrected_value_json = { number: text("G1") };
    const { review } = mockRevisionTrackingReview([flat, garage, candidate({
      candidate_type: "ASSIGNMENT", proposed_value_json: { unit_subject_key: text("unit:1") },
    })]);
    renderReview();
    await screen.findByText("Für „1 (nicht eindeutig)“ kommen in Frage: 1, G1.");
    const card = cardOf("Zuordnung");
    const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    fireEvent.change(editor, { target: { value: editor.value.replace("1 (nicht eindeutig)", "G1") } });
    fireEvent.click(card.getByText("Korrektur speichern"));
    await waitFor(() => expect(review.mock.calls[0][2]).toMatchObject({ corrected_value: { unit_subject_key: text("unit:1#2") } }));
  });

  it("round trips free-text references without translating other text", async () => {
    const key = "unit:1#2";
    const rule = { subject_key: key, scope: { additional_scope: [key, "Hof", "Einheit 1 (Stellplatz)"] },
      effect: { allocation_formula: { parts: [{ label: "Kosten", applies_to: [key] }] } } };
    const { review } = mockRevisionTrackingReview([...units(), candidate({ candidate_type: "RULE", proposed_value_json: rule })]);
    renderReview();
    await screen.findByText("Außerdem Einheit 1 (Stellplatz), Hof, Einheit 1 (Stellplatz)");
    expect(screen.getByText(/gilt für Einheit 1 \(Stellplatz\)/)).toBeVisible();
    const card = cardOf("Regel");
    const editor = card.getByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    expect(editor.value.split("Einheit 1 (Stellplatz)")).toHaveLength(5);
    fireEvent.change(editor, { target: { value: JSON.stringify({ ...JSON.parse(editor.value), summary: "Hof" }) } });
    fireEvent.click(card.getByText("Korrektur speichern"));
    await waitFor(() => expect(review.mock.calls[0][2]).toMatchObject({ corrected_value: { ...rule, summary: "Hof" } }));
  });

  it("round trips equal unit labels in a corrected scope without rewriting the summary", async () => {
    const keys = ["unit:1#2", "unit:1#3"];
    const rule = candidate({ candidate_type: "RULE", proposed_value_json: {
      title: "Zufahrt", scope: { unit_subject_keys: keys },
    } });
    mockReviewData([rule]);
    const review = vi.spyOn(declarationApi, "reviewDeclarationCandidate").mockResolvedValue({
      draft_revision: 4, candidate: null, candidates: [rule],
    });
    renderReview();
    const editor = await screen.findByLabelText<HTMLTextAreaElement>("Korrigierter JSON-Wert");
    const value = JSON.parse(editor.value);
    expect(value.scope.unit_subject_keys).toEqual(["1 (nicht im Import)", "1 (nicht im Import, Eintrag 2)"]);
    fireEvent.change(editor, { target: { value: JSON.stringify({ ...value, summary: "1" }) } });
    fireEvent.click(screen.getByRole("button", { name: "Korrektur speichern" }));
    await waitFor(() => expect(review).toHaveBeenCalledWith("import-1", "candidate-1", {
      draft_revision: 3, decision: "CORRECTED",
      corrected_value: { title: "Zufahrt", scope: { unit_subject_keys: keys }, summary: "1" },
    }, expect.any(String)));
  });

  it("groups candidates and renders source-first review metadata", async () => {
    mockReviewData([
      candidate(),
      candidate({ id: "unit", candidate_type: "UNIT_FIELD", subject_key: "unit:1" }),
      candidate({ id: "assignment", candidate_type: "ASSIGNMENT" }),
      candidate({ id: "rule", candidate_type: "RULE", proposed_value_json: {
        subject_key: "rule:heating", title: "Heizkosten", topic: "heating", summary: "Verteilung der Heizkosten",
        scope: { all_units: true, unit_subject_keys: [], building_parts: [], participant_groups: ["Eigentümer"], additional_scope: [] },
        effect: {
          obligation: "Abrechnung nach Verbrauch", entitlement: "Einsicht in Abrechnung", consequence: "Nachzahlung",
          administrative_note: "Jährlich prüfen", responsibility: ["WEG-Verwaltung"], exceptions: ["Leerstand"],
          allocation_formula: { declared_complete: true, parts: [{ label: "Verbrauch", basis: "Messwerte", share: { kind: "PERCENTAGE", value: "70" }, applies_to: ["all"] }] },
        },
        proposed_status: "EFFECTIVE", supersedes_subject_keys: ["rule:old"], conflicts_with_subject_keys: ["rule:conflict"],
      } }),
      candidate({ id: "clarify", candidate_type: "PROPERTY_FIELD", issues: [{ id: "issue", code: "CONFLICT", severity: "WARNING", message: "Abweichende Angaben", resolution_status: "OPEN", candidate_id: "clarify" }] }),
    ]);
    renderReview();

    expect(await screen.findByRole("heading", { name: "Stammdaten" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Einheiten" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Zuordnungen" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Regeln" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Klärungsbedarf" })).toBeVisible();
    expect(screen.getAllByText("Vorschlag").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Quellen: 1").length).toBeGreaterThan(0);
    expect(screen.getByText("Prüfen: Abweichende Angaben")).toBeVisible();
    expect(screen.getByText("Verantwortung")).toBeVisible();
    expect(screen.getByText("Verteilungsformel")).toBeVisible();
    expect(screen.getByText("Gültigkeit")).toBeVisible();
    expect(screen.getByText("Ablösungen")).toBeVisible();
    expect(screen.getByText("Konflikte")).toBeVisible();
  });

  it("names every kind of proposal in German words and shows its values as labelled rows, never as stored text", async () => {
    const text = (value: string) => ({ kind: "TEXT", value });
    const rule = { subject_key: "rule:heating", title: "Heizkosten", topic: "heating_costs", summary: "Verteilung der Heizkosten",
      scope: { all_units: true, unit_subject_keys: [], building_parts: [], participant_groups: ["Eigentümer"], additional_scope: [] },
      effect: { obligation: "Abrechnung nach Verbrauch", responsibility: ["WEG-Verwaltung"], exceptions: ["Leerstand"],
        allocation_formula: { declared_complete: true, parts: [{ label: "Verbrauch", basis: "Messwerte", share: { kind: "PERCENTAGE", value: "70.5" }, applies_to: [] }] } },
      proposed_status: "EFFECTIVE", valid_from: "2026-01-01", supersedes_subject_keys: ["rule:old"], conflicts_with_subject_keys: [] };
    mockReviewData([
      candidate({ id: "year", field_key: "construction_year", proposed_value_json: { kind: "INTEGER", value: 1998 } }),
      candidate({ id: "type", field_key: "management_type", proposed_value_json: text("WEG") }),
      candidate({ id: "legal", candidate_type: "LEGAL_REFERENCE", subject_key: "legal_reference:1", field_key: null,
        proposed_value_json: { reference_type: text("GRUNDBUCH"), district: text("München"), sheet: text("1234") } }),
      candidate({ id: "unit", candidate_type: "UNIT_CREATE", subject_key: "unit:1", field_key: null, proposed_value_json: {
        number: text("Wohnung 1"), location: text("EG links"), usage_type: text("WOHNUNG"), area: { kind: "DECIMAL", value: "75.50", unit: "m²" },
        mea: { kind: "MEA", numerator: 1250, denominator: 10000 } } }),
      candidate({ id: "area", candidate_type: "UNIT_FIELD", subject_key: "unit:2", field_key: "area", operation: "UPDATE",
        previous_value_json: { kind: "DECIMAL", value: "61.50", unit: "m²" }, proposed_value_json: { kind: "DECIMAL", value: "62.00", unit: "m²" } }),
      candidate({ id: "scale", candidate_type: "MEA_RESCALE", subject_key: "property:1", field_key: "mea_denominator", operation: "UPDATE",
        previous_value_json: { kind: "INTEGER", value: 1000 }, proposed_value_json: { kind: "INTEGER", value: 10000 } }),
      candidate({ id: "assignment", candidate_type: "ASSIGNMENT", subject_key: "assignment:1", field_key: null, proposed_value_json: {
        assignment_type: text("STELLPLATZ"), designation: text("Stellplatz 3"), unit_subject_key: text("unit:1") } }),
      candidate({ id: "relation", candidate_type: "DOCUMENT_RELATION", subject_key: "document-1", field_key: null,
        proposed_value_json: { relation_type: "AMENDS", target_document_key: "document-1" } }),
      candidate({ id: "rule", candidate_type: "RULE", subject_key: "rule:heating", field_key: null, proposed_value_json: rule }),
    ]);
    renderReview();

    await screen.findByRole("heading", { name: "Stammdaten" });
    const cards = [...document.querySelectorAll<HTMLElement>("article.declaration-candidate")];
    expect(cards.map(card => card.querySelector("h3")?.textContent)).toEqual([
      "Baujahr", "Verwaltungsart", "Rechtlicher Bezug: Grundbuch", "Einheit Wohnung 1 · EG links", "Einheit 2: Fläche", "Neue MEA-Skala",
      "Zuordnung: Stellplatz 3", "Dokumentbeziehung: Teilungserklärung Watelerstraße", "Regel: Heizkosten",
    ]);
    const values = cards.map(card => card.querySelector(".declaration-value-grid")?.textContent ?? "");
    expect(values).toEqual([
      "Alter Wert—Vorschlag1998",
      "Alter Wert—VorschlagWEG",
      "VorschlagArtGrundbuchGrundbuchbezirkMünchenGrundbuchblatt1234",
      "VorschlagNummerWohnung 1LageEG linksNutzungsartWohnungFläche75,50 m²Miteigentumsanteil1.250 / 10.000",
      "Alter Wert61,50 m²Vorschlag62,00 m²",
      "Alter Wert1.000Vorschlag10.000",
      "VorschlagArt der ZuordnungStellplatzBezeichnungStellplatz 3EinheitWohnung 1",
      "VorschlagArtÄndertBezogenes DokumentTeilungserklärung Watelerstraße",
      "VorschlagThemaHeizungZusammenfassungVerteilung der HeizkostenGeltungsbereichAlle Einheiten · Betrifft EigentümerPflichtAbrechnung nach VerbrauchVerteilungsformelVerbrauch (Messwerte): 70,5 %VerantwortungWEG-VerwaltungAusnahmenLeerstandGültigkeitGeltend · ab 01.01.2026Ablösungenold",
    ]);
    expect(values.join(" ")).not.toMatch(/[{}"]|_|WOHNUNG|STELLPLATZ|GRUNDBUCH|heating|75\.50/);
  });

  it("shows the hints that belong to no proposal above the budget and proposals, and nothing else there", async () => {
    vi.mocked(api.get).mockResolvedValue({
      mode: "PREPARATION", changed_at: null,
      runs: [{ id: "run", model: "model", stages: [], usage_status: "UNKNOWN" }],
    });
    const hint = {
      id: "hint", code: "DOCUMENT_RELATION_TARGET_UNMATCHED", severity: "INFO", resolution_status: "OPEN", candidate_id: null,
      message: "Das Dokument „Teilungserklärung Watelerstraße“ verweist auf „Aufteilungsplan“ (Seite 5). Der Verweis konnte keinem hochgeladenen Dokument zugeordnet werden; die Beziehung wurde nicht übernommen.",
    };
    const ofCandidate = { id: "own", code: "WARN", severity: "WARNING", message: "Eigener Hinweis", resolution_status: "OPEN", candidate_id: "candidate-1" };
    const resolved = { id: "done", code: "OLD", severity: "WARNING", message: "Erledigt", resolution_status: "RESOLVED", candidate_id: null };
    mockReviewData([candidate({ issues: [ofCandidate] })], { ...approveablePreview, issues: [hint, ofCandidate, resolved] });
    renderReview();

    const block = (await screen.findByRole("heading", { name: "Hinweise zum Import" })).closest("section") as HTMLElement;
    expect(block).toHaveTextContent(`Hinweis: ${hint.message}`);
    expect(block).not.toHaveTextContent("Eigener Hinweis");
    expect(block).not.toHaveTextContent("Erledigt");
    const budget = await screen.findByRole("region", { name: "Verbrauch je Importlauf" });
    expect(block.compareDocumentPosition(budget) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(block.compareDocumentPosition(screen.getByRole("heading", { name: "Klärungsbedarf" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByText("Prüfen: Eigener Hinweis")).toHaveLength(1);
  });

  it("shows no block of import hints when the import has none", async () => {
    mockReviewData();
    renderReview();

    await screen.findByRole("heading", { name: "Stammdaten" });
    expect(screen.queryByRole("region", { name: "Hinweise zum Import" })).not.toBeInTheDocument();
  });

  it("opens the authorized source at its one-based page with the document title", async () => {
    mockReviewData();
    renderReview();

    const source = await screen.findByRole("button", { name: /quelle auf seite 5: teilungserklärung watelerstraße/i });
    expect(source.parentElement).toHaveClass("actions");
    fireEvent.click(source);

    expect(screen.getByTitle("Originalquelle: Teilungserklärung Watelerstraße")).toHaveAttribute(
      "src", "/api/declaration-imports/import-1/documents/document-1/content#page=5",
    );
  });

  it("never exposes bulk selection for individually reviewed or policy-sensitive candidates", async () => {
    mockReviewData([
      candidate({ id: "safe" }),
      candidate({ id: "update", operation: "UPDATE" }),
      candidate({ id: "rule", candidate_type: "RULE" }),
      candidate({ id: "relation", candidate_type: "DOCUMENT_RELATION" }),
      candidate({ id: "scale", candidate_type: "MEA_RESCALE" }),
      candidate({ id: "low-confidence", confidence: "0.62" }),
      candidate({ id: "warning", issues: [{ id: "warn", code: "warn", severity: "WARNING", message: "Warnung", resolution_status: "OPEN", candidate_id: "warning" }] }),
      candidate({ id: "individual", requires_individual_review: true }),
      candidate({ id: "accepted", review_status: "ACCEPTED" }),
      candidate({ id: "corrected", review_status: "CORRECTED" }),
      candidate({ id: "rejected", review_status: "REJECTED" }),
    ]);
    renderReview();

    await screen.findByText("Stammdaten");
    expect(screen.getAllByRole("checkbox", { name: /für sammelfreigabe auswählen/i })).toHaveLength(1);
    expect(screen.getByLabelText("Prüfstatus: Korrigiert")).toBeVisible();
    expect(screen.getByRole("button", { name: /sichere vorschläge akzeptieren/i })).toBeEnabled();
  });

  it("bulk accepts only selected safe candidates through the server-authoritative endpoint", async () => {
    const safe = candidate({ id: "safe" });
    mockReviewData([safe]);
    const bulk = vi.spyOn(declarationApi, "bulkReviewDeclarationCandidates").mockResolvedValue({
      draft_revision: 4, candidate: null, candidates: [safe],
    });
    renderReview();

    fireEvent.click(await screen.findByRole("checkbox", { name: /für sammelfreigabe auswählen/i }));
    fireEvent.click(screen.getByRole("button", { name: /sichere vorschläge akzeptieren/i }));

    await waitFor(() => expect(bulk).toHaveBeenCalledWith("import-1", {
      draft_revision: 3, candidate_ids: ["safe"], decision: "ACCEPTED",
    }, expect.any(String)));
  });

  it("reuses the single-review key after a lost response and replaces it when input changes", async () => {
    mockReviewData([candidate()]);
    const review = vi.spyOn(declarationApi, "reviewDeclarationCandidate").mockRejectedValue(new Error("Antwort verloren"));
    const randomUUID = vi.fn().mockReturnValueOnce("review-key-1").mockReturnValueOnce("review-key-2");
    vi.stubGlobal("crypto", { randomUUID });
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Akzeptieren" }));
    await screen.findByText("Antwort verloren");
    fireEvent.click(screen.getByRole("button", { name: "Akzeptieren" }));
    await waitFor(() => expect(review).toHaveBeenCalledTimes(2));
    expect(review.mock.calls[0]).toEqual(review.mock.calls[1]);
    expect(review.mock.calls[1][3]).toBe("review-key-1");
    await waitFor(() => expect(screen.getByRole("button", { name: "Akzeptieren" })).toBeEnabled());
    fireEvent.change(screen.getByLabelText("Kommentar"), { target: { value: "Geprüft" } });
    fireEvent.click(screen.getByRole("button", { name: "Akzeptieren" }));
    await waitFor(() => expect(review).toHaveBeenCalledTimes(3));
    expect(review.mock.calls[2][3]).toBe("review-key-2");
  });

  it("reuses the bulk-review key after a lost response", async () => {
    mockReviewData([candidate({ id: "safe" })]);
    const bulk = vi.spyOn(declarationApi, "bulkReviewDeclarationCandidates").mockRejectedValue(new Error("Antwort verloren"));
    vi.stubGlobal("crypto", { randomUUID: () => "bulk-key" });
    renderReview();
    fireEvent.click(await screen.findByRole("checkbox", { name: /für sammelfreigabe auswählen/i }));
    fireEvent.click(screen.getByRole("button", { name: /sichere vorschläge akzeptieren/i }));
    await screen.findByText("Antwort verloren");
    fireEvent.click(screen.getByRole("button", { name: /sichere vorschläge akzeptieren/i }));
    await waitFor(() => expect(bulk).toHaveBeenCalledTimes(2));
    expect(bulk.mock.calls[0]).toEqual(bulk.mock.calls[1]);
    expect(bulk.mock.calls[1][2]).toBe("bulk-key");
  });

  it("submits a correction as parsed JSON, not as a display string", async () => {
    const mea = candidate({
      candidate_type: "UNIT_FIELD", field_key: "mea", proposed_value_json: { kind: "MEA", numerator: 17, denominator: 1000 },
      requires_individual_review: true,
    });
    mockReviewData([mea]);
    const review = vi.spyOn(declarationApi, "reviewDeclarationCandidate").mockResolvedValue({ draft_revision: 4, candidate: null, candidates: [mea] });
    renderReview();

    const correction = await screen.findByLabelText("Korrigierter JSON-Wert");
    fireEvent.change(correction, { target: { value: '{"kind":"MEA","numerator":18,"denominator":1000}' } });
    fireEvent.click(screen.getByRole("button", { name: "Korrektur speichern" }));

    await waitFor(() => expect(review).toHaveBeenCalledWith("import-1", "candidate-1", {
      draft_revision: 3, decision: "CORRECTED", corrected_value: { kind: "MEA", numerator: 18, denominator: 1000 },
    }, expect.any(String)));
  });

  it("retains an unsent MEA correction during and after a delayed stale reload", async () => {
    const mea = candidate({ candidate_type: "UNIT_FIELD", field_key: "mea", requires_individual_review: true, proposed_value_json: { kind: "MEA", numerator: 17, denominator: 1000 } });
    const delayedCandidates = deferred<DeclarationCandidate[]>();
    const delayedDocuments = deferred<DeclarationDocument[]>();
    const delayedPreview = deferred<ApprovalPreview>();
    vi.spyOn(declarationApi, "listDeclarationCandidates").mockResolvedValueOnce([mea]).mockImplementationOnce(() => delayedCandidates.promise);
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockResolvedValueOnce(documents).mockImplementationOnce(() => delayedDocuments.promise);
    vi.spyOn(declarationApi, "getDeclarationApprovalPreview").mockResolvedValueOnce(approveablePreview).mockImplementationOnce(() => delayedPreview.promise);
    vi.spyOn(declarationApi, "reviewDeclarationCandidate").mockRejectedValue(STALE());
    renderReview();

    const correction = await screen.findByLabelText("Korrigierter JSON-Wert");
    fireEvent.change(correction, { target: { value: '{"kind":"MEA","numerator":19,"denominator":1000}' } });
    fireEvent.click(screen.getByRole("button", { name: "Korrektur speichern" }));

    await waitFor(() => expect(declarationApi.listDeclarationCandidates).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText("Korrigierter JSON-Wert")).toHaveValue('{"kind":"MEA","numerator":19,"denominator":1000}');
    delayedCandidates.resolve([mea]);
    delayedDocuments.resolve(documents);
    delayedPreview.resolve(approveablePreview);
    expect(await screen.findByText(/parallel geändert/i)).toBeVisible();
    expect(screen.getByLabelText("Korrigierter JSON-Wert")).toHaveValue('{"kind":"MEA","numerator":19,"denominator":1000}');
    expect(declarationApi.listDeclarationCandidates).toHaveBeenCalledTimes(2);
  });

  it("holds the other decisions back until the reload after a decision is done, then sends the next with the revision that decision produced", async () => {
    const reload = deferred<void>();
    const { review } = mockRevisionTrackingReview([candidate({ id: "first", field_key: "street" }), candidate({ id: "second", field_key: "city" })], reload.promise);
    renderReview();

    await screen.findByRole("heading", { name: "Straße" });
    fireEvent.click(cardOf("Straße").getByRole("button", { name: "Akzeptieren" }));
    await waitFor(() => expect(review).toHaveBeenCalledTimes(1));
    expect(review.mock.calls[0][2]).toMatchObject({ draft_revision: 3, decision: "ACCEPTED" });

    // The first decision is saved, its reload is still running: the page shows revision 3.
    const second = cardOf("Ort").getByRole("button", { name: "Akzeptieren" });
    expect(second).toBeDisabled();
    fireEvent.click(second);
    expect(review).toHaveBeenCalledTimes(1);

    reload.resolve();
    expect(await screen.findByText("Entwurfsstand 4")).toBeVisible();
    await waitFor(() => expect(second).toBeEnabled());
    fireEvent.click(second);

    await waitFor(() => expect(review).toHaveBeenCalledTimes(2));
    expect(review.mock.calls[1][1]).toBe("second");
    expect(review.mock.calls[1][2]).toMatchObject({ draft_revision: 4, decision: "ACCEPTED" });
    expect(await screen.findByText("Entwurfsstand 5")).toBeVisible();
    await waitFor(() => expect(second).toBeEnabled());
    expect(screen.queryByText(/parallel geändert/i)).not.toBeInTheDocument();
  });

  it("keeps the textareas of the other proposals usable while a decision runs", async () => {
    const reload = deferred<void>();
    const { review } = mockRevisionTrackingReview([candidate({ id: "first", field_key: "street" }), candidate({ id: "second", field_key: "city" })], reload.promise);
    renderReview();

    await screen.findByRole("heading", { name: "Straße" });
    fireEvent.click(cardOf("Straße").getByRole("button", { name: "Akzeptieren" }));
    await waitFor(() => expect(review).toHaveBeenCalledTimes(1));

    expect(cardOf("Ort").getByLabelText("Kommentar")).toBeEnabled();
    expect(cardOf("Ort").getByLabelText("Korrigierter JSON-Wert")).toBeEnabled();
    reload.resolve();
    await screen.findByText("Entwurfsstand 4");
  });

  it("still reports a real parallel change, reloads the draft and releases the decisions", async () => {
    const { draft, review } = mockRevisionTrackingReview([candidate({ id: "first", field_key: "street" }), candidate({ id: "second", field_key: "city" })]);
    renderReview();

    await screen.findByText("Entwurfsstand 3");
    draft.revision = 4; // another browser tab saved a decision after this page loaded
    fireEvent.click(cardOf("Straße").getByRole("button", { name: "Akzeptieren" }));

    expect(await screen.findByText(/Der Entwurf wurde parallel geändert/)).toBeVisible();
    expect(await screen.findByText("Entwurfsstand 4")).toBeVisible();
    expect(draft.previewCalls).toBe(2);
    await waitFor(() => expect(cardOf("Ort").getByRole("button", { name: "Akzeptieren" })).toBeEnabled());

    fireEvent.click(cardOf("Ort").getByRole("button", { name: "Akzeptieren" }));
    await waitFor(() => expect(review).toHaveBeenCalledTimes(2));
    expect(review.mock.calls[1][2]).toMatchObject({ draft_revision: 4, decision: "ACCEPTED" });
  });

  it("does not hold the other decisions back after a correction that is not valid JSON", async () => {
    const { review } = mockRevisionTrackingReview([candidate({ id: "first", field_key: "street" }), candidate({ id: "second", field_key: "city" })]);
    renderReview();

    await screen.findByRole("heading", { name: "Straße" });
    fireEvent.change(cardOf("Straße").getByLabelText("Korrigierter JSON-Wert"), { target: { value: "{" } });
    fireEvent.click(cardOf("Straße").getByRole("button", { name: "Korrektur speichern" }));

    expect(await screen.findByText("Der korrigierte Wert muss gültiges JSON sein.")).toBeVisible();
    expect(review).not.toHaveBeenCalled();
    expect(cardOf("Ort").getByRole("button", { name: "Akzeptieren" })).toBeEnabled();
    expect(cardOf("Straße").getByRole("button", { name: "Akzeptieren" })).toBeEnabled();
  });

  it("does not enable final approval while the server reports unresolved review work", async () => {
    mockReviewData([candidate()], { ...approveablePreview, can_approve: false, pending_candidate_ids: ["candidate-1"] });
    renderReview();

    expect(await screen.findByRole("button", { name: "Übernahme vorbereiten" })).toBeDisabled();
    expect(screen.getByText("Die Freigabe ist noch nicht möglich: Es ist noch 1 Vorschlag ohne Entscheidung.")).toBeVisible();
  });

  it("names the count of undecided proposals only when there are some and lists each open blocking hint by its message", async () => {
    const blocker = (id: string, message: string) => ({
      id, code: "CONFLICT", severity: "BLOCKER", message, resolution_status: "OPEN", candidate_id: null,
    });
    const blocked = { ...approveablePreview, can_approve: false };
    mockReviewData([candidate({ review_status: "ACCEPTED" })], {
      ...blocked,
      issues: [blocker("i1", "Die Miteigentumsanteile ergeben nicht 1000."), blocker("i2", "Zwei Einheiten tragen dieselbe Nummer."),
        { ...blocker("i3", "Das Baujahr fehlt."), severity: "WARNING" }],
    });
    renderReview();

    const approval = (await screen.findByRole("heading", { name: "Übernahme" })).closest("section")!;
    expect(within(approval).getByText("Die Freigabe ist noch nicht möglich: Es gibt gesperrte Hinweise:")).toBeVisible();
    expect(within(approval).getAllByRole("listitem").map(item => item.textContent)).toEqual([
      "Die Miteigentumsanteile ergeben nicht 1000.", "Zwei Einheiten tragen dieselbe Nummer.",
    ]);
    expect(within(approval).queryAllByRole("button", { name: /Miteigentumsanteile|Einheiten/ })).toHaveLength(0);
    expect(approval).not.toHaveTextContent(/\b0 (offene )?Vorschläge|noch 0/);
  });

  it("says only that there are blocking hints when the preview names no cause", async () => {
    mockReviewData([candidate({ review_status: "ACCEPTED" })], { ...approveablePreview, can_approve: false });
    renderReview();

    expect(await screen.findByText("Die Freigabe ist noch nicht möglich: Es gibt gesperrte Hinweise.")).toBeVisible();
    expect(screen.queryByText(/0 Vorschläge/)).toBeNull();
  });

  // The preview of the server holds two rows for an unclear rule: its own one per rule, which closes the approval, and the
  // warning the reading stored, which stays open after the rule is decided and closes nothing.
  const ownRuleRow = { id: "preview-rule-needs-clarification:candidate-1", code: "RULE_NEEDS_CLARIFICATION", severity: "WARNING",
    message: "Die Regel ist als klärungsbedürftig markiert und kann nicht freigegeben werden.", resolution_status: "OPEN", candidate_id: "candidate-1" };
  const storedRuleRow = { ...ownRuleRow, id: "9f0c0d2e-0000-4000-8000-000000000001", message: "Die Regel benötigt eine fachliche Klärung." };
  const unclearRule = candidate({
    candidate_type: "RULE", proposed_value_json: { title: "Heizkosten" }, issues: [storedRuleRow],
  });
  const approvalSection = async () => (await screen.findByRole("heading", { name: "Übernahme" })).closest("section")!;
  const hints = (section: HTMLElement) => within(section).queryAllByRole("listitem").map(item => item.textContent);

  it("lists an unclear rule once as what closes the approval, without calling its warning a blocking hint", async () => {
    mockReviewData([candidate({ ...unclearRule, review_status: "ACCEPTED" })], { ...approveablePreview, can_approve: false, issues: [storedRuleRow, ownRuleRow] });
    renderReview();

    const approval = await approvalSection();
    expect(within(approval).getByText("Die Freigabe ist noch nicht möglich:")).toBeVisible();
    expect(hints(approval)).toEqual(["Regel: Heizkosten: " + ownRuleRow.message]);
  });

  it("names the undecided proposals before the unclear rules and no blocking hint", async () => {
    mockReviewData([unclearRule], { ...approveablePreview, can_approve: false, pending_candidate_ids: ["candidate-1"], issues: [storedRuleRow, ownRuleRow] });
    renderReview();

    const approval = await approvalSection();
    expect(within(approval).getByText("Die Freigabe ist noch nicht möglich: Es ist noch 1 Vorschlag ohne Entscheidung.")).toBeVisible();
    expect(hints(approval)).toEqual(["Regel: Heizkosten: " + ownRuleRow.message]);
  });

  it("does not list the stored warning of a rule that is already decided", async () => {
    mockReviewData([unclearRule], { ...approveablePreview, can_approve: false, pending_candidate_ids: ["candidate-1"], issues: [storedRuleRow] });
    renderReview();

    const approval = await approvalSection();
    expect(within(approval).getByText("Die Freigabe ist noch nicht möglich: Es ist noch 1 Vorschlag ohne Entscheidung.")).toBeVisible();
    expect(hints(approval)).toEqual([]);
  });

  it("lists a blocking hint beside an unclear rule", async () => {
    const blocker = { id: "i2", code: "CONFLICT", severity: "BLOCKER", message: "Die Miteigentumsanteile ergeben nicht 1000.",
      resolution_status: "OPEN", candidate_id: null };
    mockReviewData([candidate({ ...unclearRule, review_status: "ACCEPTED" })], { ...approveablePreview, can_approve: false, issues: [blocker, storedRuleRow, ownRuleRow] });
    renderReview();

    const approval = await approvalSection();
    expect(within(approval).getByText("Die Freigabe ist noch nicht möglich: Es gibt gesperrte Hinweise:")).toBeVisible();
    expect(hints(approval)).toEqual([blocker.message, "Regel: Heizkosten: " + ownRuleRow.message]);
  });

  it.each(["click", "Enter", "Space"])("jumps to the cited card by %s even with identical headings", async (action) => {
    const user = userEvent.setup();
    const notice = {
      id: "missing-passage", code: "EVIDENCE_QUOTE_NOT_FOUND", severity: "BLOCKER", resolution_status: "OPEN",
      candidate_id: "unit-2", message: "Das belegte Zitat wurde auf der angegebenen Seite nicht gefunden.",
    };
    const unit = candidate({
      id: "unit-2", candidate_type: "UNIT_CREATE", subject_key: "unit:2",
      proposed_value_json: { number: { value: "2" }, location: { value: "Obergeschoss" } },
      issues: [{ ...notice, message: notice.message + " Bitte vergleichen Sie den Wert mit der Seite." }],
    });
    mockReviewData([candidate({ ...unit, id: "other", issues: [] }), unit], {
      ...approveablePreview, can_approve: false, issues: [notice],
    });
    renderReview();
    const approval = await approvalSection();
    const title = "Einheit 2 · Obergeschoss";
    expect(hints(approval)).toEqual([title + ": " + notice.message]);
    const button = within(approval).getByRole("button", { name: title });
    expect(button).toHaveAttribute("type", "button");
    expect(button).toHaveClass("link-button");
    const headings = screen.getAllByRole("heading", { name: title });
    const target = headings.find(heading => heading.closest("article")?.textContent?.includes("Bitte vergleichen"))!;
    const scroll = vi.fn();
    Object.defineProperty(target, "scrollIntoView", { value: scroll });
    const focus = vi.spyOn(target, "focus");
    if (action === "click") {
      await user.click(button);
    } else {
      button.focus();
      await user.keyboard(action === "Enter" ? "{Enter}" : " ");
    }
    expect(target).toHaveFocus();
    expect(target).toHaveAttribute("tabindex", "-1");
    expect(scroll).toHaveBeenCalledWith({ block: "start" });
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
  });

  it("shows a plan refusal only in the approval, with a button only when it names a proposal", async () => {
    const attached = {
      id: "preview-approval:INCOMPLETE_UNIT", code: "INCOMPLETE_UNIT", severity: "BLOCKER",
      resolution_status: "OPEN", candidate_id: "candidate-1", message: "Einer Einheit fehlt die Nummer.",
    };
    const unattached = { ...attached, id: "preview-approval:MEA_TOTAL_INVALID", candidate_id: null,
      message: "Die Anteile ergeben 550 von 1.000." };
    mockReviewData([candidate({ review_status: "ACCEPTED" })], {
      ...approveablePreview, can_approve: false, issues: [attached, unattached],
    });
    renderReview();
    const approval = await approvalSection();
    expect(hints(approval)).toEqual(["Straße: " + attached.message, unattached.message]);
    expect(within(approval).getAllByRole("listitem")[1].querySelector("button")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Hinweise zum Import" })).toBeNull();
    expect(approval).not.toHaveTextContent(/0 (offene )?Vorschläge/);
  });

  it("hides resolved notices on the card and keeps the open hint", async () => {
    const open = { ...storedRuleRow, message: "Bitte die Seite vergleichen." };
    const resolved = { ...open, id: "old", message: "Erledigter Hinweis", resolution_status: "RESOLVED" };
    mockReviewData([candidate({ issues: [resolved, open] })]);
    renderReview();
    await screen.findByRole("heading", { name: "Straße" });
    expect(cardOf("Straße").getByText("Prüfen: Bitte die Seite vergleichen.")).toBeVisible();
    expect(screen.queryByText(/Erledigter Hinweis/)).toBeNull();
  });

  it("shows a refusal of competing values on the card without changing the open count", async () => {
    const message = "Dieser Vorschlag enthält abweichende Fassungen. Bitte speichern Sie die richtige als Korrektur oder lehnen Sie ihn ab.";
    mockReviewData([candidate({
      proposed_value_json: { alternatives: [{ value: "Watelerstraße 12" }, { value: "Watelerstraße 14" }] },
    })], { ...approveablePreview, can_approve: false, pending_candidate_ids: ["candidate-1"] });
    const review = vi.spyOn(declarationApi, "reviewDeclarationCandidate")
      .mockRejectedValue(new ApiError(422, message, "PROPOSAL_HAS_ALTERNATIVES"));
    renderReview();
    const approval = await approvalSection();
    fireEvent.click(cardOf("Straße").getByRole("button", { name: "Akzeptieren" }));
    expect(await cardOf("Straße").findByText(message)).toBeVisible();
    expect(review).toHaveBeenCalledOnce();
    expect(approval).toHaveTextContent("Es ist noch 1 Vorschlag ohne Entscheidung.");
    expect(screen.getByText("Entwurfsstand 3")).toBeVisible();
    expect(cardOf("Straße").getByRole("button", { name: "Korrektur speichern" })).toBeEnabled();
  });

  it("says in German that the server could not be reached", async () => {
    vi.restoreAllMocks();
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    renderReview();

    expect(await screen.findByText("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.")).toBeVisible();
    expect(document.body).not.toHaveTextContent("Failed to fetch");
    vi.unstubAllGlobals();
  });

  it("shows a refused rejection without a comment at the comment field and focuses it", async () => {
    mockReviewData([candidate()]);
    vi.spyOn(declarationApi, "reviewDeclarationCandidate")
      .mockRejectedValue(new ApiError(422, "Bitte begründen Sie Ihre Entscheidung im Kommentarfeld.", "COMMENT_REQUIRED"));
    renderReview();

    fireEvent.click(await screen.findByRole("button", { name: "Ablehnen" }));

    const field = await screen.findByLabelText("Kommentar");
    await waitFor(() => expect(field).toHaveFocus());
    expect(field).toHaveAttribute("aria-invalid", "true");
    expect(field.parentElement).toHaveAttribute("data-field-error", "Bitte begründen Sie die Ablehnung im Kommentarfeld.");
    expect(screen.getByRole("alert")).toHaveTextContent("Bitte begründen Sie die Ablehnung im Kommentarfeld.");
    expect(screen.queryByText(/Eingaben unvollständig|Ihre Entscheidung im Kommentarfeld/)).toBeNull(); // the page's own sentence replaces the server's
    fireEvent.change(field, { target: { value: "Doppelt vorhanden" } });
    expect(field).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("disables the button of the decision on record until the comment changes", async () => {
    mockReviewData([candidate({ review_status: "REJECTED", review_comment: "Doppelt" })]);
    renderReview();

    const reject = await screen.findByRole("button", { name: "Ablehnen" });
    expect(reject).toBeDisabled();
    expect(screen.getByRole("button", { name: "Akzeptieren" })).toBeEnabled();
    fireEvent.change(screen.getByLabelText("Kommentar"), { target: { value: "Doppelt erfasst" } });
    expect(reject).toBeEnabled();
  });

  it("opens an accessible modal and returns focus while discarding its key on close", async () => {
    mockReviewData();
    const randomUUID = vi.fn().mockReturnValueOnce("idempotency-1").mockReturnValueOnce("idempotency-2");
    vi.stubGlobal("crypto", { randomUUID });
    renderReview();

    const trigger = await screen.findByRole("button", { name: "Übernahme vorbereiten" });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog", { name: "Übernahme bestätigen" })).toHaveAttribute("aria-modal", "true");
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));

    await waitFor(() => expect(trigger).toHaveFocus());
    fireEvent.click(trigger);
    expect(randomUUID).toHaveBeenCalledTimes(2);
  });

  it("shows the server's German sentence when the approval is refused", async () => {
    mockReviewData([candidate({ review_status: "ACCEPTED" })]);
    const message = "Mindestens eine Änderung passt nicht zum aktuellen Stand des Objekts, etwa weil das Feld dort leer ist oder inzwischen geändert wurde. Lehnen Sie diesen Vorschlag ab oder laden Sie die Seite neu.";
    vi.stubGlobal("fetch", vi.fn().mockImplementation(() => Promise.resolve(new Response(
      JSON.stringify({ detail: { code: "TARGET_CHANGED", message } }), { status: 409, headers: { "Content-Type": "application/json" } }))));
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    fireEvent.click(screen.getByRole("button", { name: "Endgültig übernehmen" }));
    expect(await screen.findByText(message)).toBeVisible();
    expect(screen.queryByText(/TARGET_CHANGED|Eingaben unvollständig/)).toBeNull();
    await waitFor(() => expect(declarationApi.listDeclarationCandidates).toHaveBeenCalledTimes(2)); // a 409 reloads the draft
  });

  it("reuses one idempotency key after a network failure and navigates to the canonical property", async () => {
    const accepted = candidate({ id: "accepted", review_status: "ACCEPTED", operation: "CREATE" });
    const corrected = candidate({ id: "corrected", review_status: "CORRECTED", operation: "UPDATE" });
    const rejected = candidate({ id: "rejected", review_status: "REJECTED", operation: "CREATE" });
    mockReviewData([accepted, corrected, rejected]);
    const approve = vi.spyOn(declarationApi, "approveDeclarationImport")
      .mockRejectedValueOnce(new Error("Netzwerk nicht erreichbar"))
      .mockResolvedValueOnce({
      import_id: "import-1", status: "APPLIED", property_id: "property-canonical", draft_revision: 4,
      summary: { properties_created: 1, units_created: 2, units_updated: 0, rules_created: 1, documents_bound: 2 },
    });
    const randomUUID = vi.fn().mockReturnValueOnce("idempotency-1").mockReturnValueOnce("idempotency-2");
    vi.stubGlobal("crypto", { randomUUID });
    renderReview();

    const trigger = await screen.findByRole("button", { name: "Übernahme vorbereiten" });
    fireEvent.click(trigger);
    fireEvent.click(trigger);
    expect(randomUUID).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("dialog", { name: "Übernahme bestätigen" })).toHaveTextContent(/Neue Einträge\s*1/);
    expect(screen.getByRole("dialog", { name: "Übernahme bestätigen" })).toHaveTextContent(/Aktualisierungen\s*1/);
    expect(screen.getByRole("dialog", { name: "Übernahme bestätigen" })).toHaveTextContent(/Abgelehnte Vorschläge\s*1/);
    fireEvent.click(screen.getByRole("button", { name: "Endgültig übernehmen" }));

    expect(await screen.findByText("Netzwerk nicht erreichbar")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Endgültig übernehmen" }));

    await waitFor(() => expect(approve).toHaveBeenCalledTimes(2));
    expect(approve).toHaveBeenNthCalledWith(1, "import-1", {
      draft_revision: 3, idempotency_key: "idempotency-1",
    });
    expect(approve).toHaveBeenNthCalledWith(2, "import-1", {
      draft_revision: 3, idempotency_key: "idempotency-1",
    });
    expect(await screen.findByText("Objekt property-canonical wurde übernommen.")).toBeVisible();
  });

  it("isolates dialog, approval key, and review data when the route changes to another import", async () => {
    const nextCandidates = deferred<DeclarationCandidate[]>();
    const nextDocuments = deferred<DeclarationDocument[]>();
    const nextPreview = deferred<ApprovalPreview>();
    vi.spyOn(declarationApi, "listDeclarationCandidates").mockImplementation((id) => id === "import-1" ? Promise.resolve([candidate()]) : nextCandidates.promise);
    vi.spyOn(declarationApi, "listDeclarationDocuments").mockImplementation((id) => id === "import-1" ? Promise.resolve(documents) : nextDocuments.promise);
    vi.spyOn(declarationApi, "getDeclarationApprovalPreview").mockImplementation((id) => id === "import-1" ? Promise.resolve(approveablePreview) : nextPreview.promise);
    const approve = vi.spyOn(declarationApi, "approveDeclarationImport");
    const randomUUID = vi.fn().mockReturnValueOnce("import-a-key").mockReturnValueOnce("import-b-key");
    vi.stubGlobal("crypto", { randomUUID });
    renderReview(true);

    fireEvent.click(await screen.findByRole("button", { name: "Übernahme vorbereiten" }));
    expect(screen.getByRole("dialog", { name: "Übernahme bestätigen" })).toBeVisible();
    fireEvent.click(screen.getByText("Zu Import B wechseln"));

    expect(screen.queryByRole("dialog", { name: "Übernahme bestätigen" })).not.toBeInTheDocument();
    expect(screen.getByText("Wird geladen …")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Endgültig übernehmen" })).not.toBeInTheDocument();
    expect(approve).not.toHaveBeenCalled();

    nextCandidates.resolve([candidate({ id: "candidate-b", proposed_value_json: { value: "Talstraße 8" } })]);
    nextDocuments.resolve(documents);
    nextPreview.resolve({ ...approveablePreview, import_id: "import-2", draft_revision: 8 });

    expect(await screen.findByText("Entwurfsstand 8")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Übernahme vorbereiten" }));
    expect(randomUUID).toHaveBeenCalledTimes(2);
  });
});

it("names an issue severity the page does not know in German", () => {
  expect(["INFO", "BLOCKER", "NEW_CODE"].map(issuePrefix)).toEqual(["Hinweis", "Freigabe gesperrt", "Unbekannt"]);
});
