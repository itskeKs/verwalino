import { headerRow, keyTerm } from "../lib/utils";
import { centsFromDecimal, formatDate, formatDateTime, formatDecimal, formatIban, formatMoney, formatMonthYear, formatPercent } from "../lib/format";
import { dunningLevelLabels, dunningStatusLabels } from "../lib/domainLabels";
import { ListState } from "../components/ui/list-state";
import { useConfirm } from "../components/ui/useConfirm";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { Select } from "../components/ui/select";
/**
 * Dunning notice detail page -- view, issue (draft->issued), delete draft,
 * download PDF (issued only). GoBD-compliant: issued notices are immutable.
 *
 * M7 Mahnwesen: dunning notice lifecycle with GoBD immutability.
 * Shows included items (Rückstandsaufstellung), amounts breakdown,
 * and status-dependent actions.
 */

import { ListBackLink } from "../components/ListBackLink";
import { useEffect, useState, useCallback, useRef } from "react";
import { useParams, useNavigate, useLocation } from "react-router-dom";
import {
  getDunningNotice,
  issueDunningNotice,
  deleteDunningNotice,
  dunningPdfUrl,
  listTenantProfiles,
  listOwnerProfiles,
  listPersons,
  listLeases,
  listUnits,
  listProperties,
} from "../api/endpoints";
import type {
  DunningIncludedItem,
  DunningNotice,
  TenantProfile,
  OwnerProfile,
  Person,
} from "../api/types";
import { api, ApiError, errorMessage } from "../api/client";
import { MailDispatch } from "../components/MailDispatch";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";
import { useAuth } from "../auth/useAuth";
import { getOpenItemsContext, openItemsSessionKey, type DraftSelection } from "../lib/openItemsNavigation";
import "./DunningJourney.css";
import { OpenItemsBackLink } from "../components/OpenItemsBackLink";

/**
 * An item without a year at all (null) that has a due date is a refund or payout dated by its value date (#1187). The year 0 is
 * what a notice issued before stored for it, with the first of January of that year as its date; it reads as it was issued.
 * The twin of `is_dated_yearless` in `backend/app/engine/dunning.py`.
 */
const datedWithoutYear = (item: DunningIncludedItem) => item.period_year === null && Boolean(item.due_date);

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  issued: "badge--confirmed",
};

/**
 * 409 refusals of the issue whose German sentence already says what to do next (set up an account, make the draft
 * again, name the account to assign, do the open assignments first); the page shows that sentence instead of the
 * generic one about the notice's status. The two upper-case codes are the refusals of an unclassified input (#973):
 * their sentence names the account and where it is assigned.
 */
const SHOWN_REFUSALS = [
  "dunning_bank_account_missing",
  "dunning_bank_account_ineligible",
  "dunning_level_changed",
  "dunning_principal_changed",
  "dunning_item_missing",
  "dunning_scope_required",
  "dunning_payments_unknown",
  "dunning_unit_owners_changed",
  "dunning_unit_owners_unknown",
  "dunning_owner_draft_per_owner",
  "SCOPE_ACCOUNT_UNCLASSIFIED",
  "SCOPE_INPUTS_UNCLASSIFIED",
];

/**
 * Why a notice shows no interest: its interest is calculated when the draft is made and only when the organization's
 * "Verzugszinsen automatisch berechnen" is on at that moment (a notice without a stored calculation, `interest_snapshot`,
 * holds none). Neither switching it on later nor issuing the draft calculates it; a draft is made anew, an issued notice
 * is immutable (GoBD).
 */
function noInterestReason(status: string) {
  const rule =
    "Für diese Mahnung wurden keine Verzugszinsen berechnet. Sie werden nur berechnet, wenn „Verzugszinsen automatisch " +
    "berechnen“ unter „Mahneinstellungen“ beim Anlegen des Entwurfs eingeschaltet ist; eine später eingeschaltete " +
    "Einstellung ändert eine bestehende Mahnung nicht.";
  if (status === "draft") return `${rule} Sollen Verzugszinsen enthalten sein, löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.`;
  if (status === "issued") return `${rule} Eine ausgestellte Mahnung ist unveränderbar.`;
  return rule;
}

/** The premium that was applied and the unit usage it follows from; the PDF carries the same sentence. */
function premiumRule(premium: 5 | 9) {
  const head = "Der Aufschlag richtet sich nach der Nutzung der Einheit: ";
  return premium === 9
    ? `${head}Die Einheit wird gewerblich genutzt, deshalb wurden 9 Prozentpunkte angewendet (Annahme: kein Verbraucher). Für jede andere Einheit gelten 5 Prozentpunkte.`
    : `${head}Die Einheit wird nicht gewerblich genutzt, deshalb wurden 5 Prozentpunkte angewendet. Für eine gewerblich genutzte Einheit gelten 9 Prozentpunkte (Annahme: kein Verbraucher).`;
}

/** A stored rate as the notice shows it („2,5 %“); a rate the snapshot does not hold reads as a dash. */
const percent = (value: string | null | undefined) => value ? formatPercent(value) : "—";

export function DunningNoticeDetailPage() {
  const confirm = useConfirm();
  const { dunningId } = useParams<{ dunningId: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const source = getOpenItemsContext(location.state, session);
  const submitted = location.state?.draftSelection as DraftSelection | undefined;
  const headingRef = useRef<HTMLHeadingElement>(null);

  const requestId = useRef(0);
  const [notice, setNotice] = useState<DunningNotice | null>(null);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [bankChoices, setBankChoices] = useState<
    { id: string; label: string; iban: string }[] | null
  >(null);
  const [selectedBankId, setSelectedBankId] = useState("");
  const [actionLoading, setActionLoading] = useState(false);
  const actionErrorRef = useRef<HTMLDivElement>(null);
  const selection = submitted && notice && submitted.sessionKey === openItemsSessionKey(session) &&
    notice.id === submitted.noticeId && notice.organization_id === session?.organization_id &&
    notice.tenant_profile_id === submitted.tenantId && (notice.accounting_scope_id ?? null) === submitted.scopeId
    ? submitted : undefined;
  const [selectionDetails, setSelectionDetails] = useState<{ unit: string; scope: string } | null>(null);

  // The notice response does not return the lease and requested period; show the
  // verified browser selection only for the matching newly created notice.
  useEffect(() => {
    if (!selection) return;
    let current = true;
    Promise.all([
      listLeases(), listUnits(), listProperties(),
      selection.scopeId ? api.get<{ label: string }>(`/api/accounting-scopes/${encodeURIComponent(selection.scopeId)}?capability=read`) : Promise.resolve(null),
    ]).then(([leases, units, properties, scope]) => {
      if (!current) return;
      const lease = leases.find(item => item.id === selection.leaseId && item.tenant_profile_id === selection.tenantId);
      const unit = units.find(item => item.id === lease?.unit_id);
      const property = properties.find(item => item.id === unit?.property_id);
      setSelectionDetails({
        unit: lease && unit && property ? `${property.name} · Einheit ${unit.number}${unit.location ? ` · ${unit.location}` : ""} · Vertrag ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : ""}` : "Mietvertrag nicht verfügbar",
        scope: scope?.label ?? "Kein Abrechnungskreis gewählt",
      });
    }).catch(() => { if (current) setSelectionDetails({ unit: "Mietvertrag nicht verfügbar", scope: "Abrechnungskreis nicht verfügbar" }); });
    return () => { current = false; };
  }, [selection]);

  useEffect(() => { if (!loading && notice && source) headingRef.current?.focus(); }, [loading, notice, source]);

  const reload = useCallback(() => {
    if (!dunningId) return;
    const current = ++requestId.current;
    setNotice(null);
    setLoading(true);
    setError(null);
    Promise.all([
      getDunningNotice(dunningId),
      listTenantProfiles(),
      listOwnerProfiles(),
      listPersons(),
    ])
      .then(([dn, tp, op, per]) => {
        if (current !== requestId.current) return;
        setNotice(dn);
        setTenantProfiles(tp);
        setOwnerProfiles(op);
        setPersons(per);
      })
      .catch((err) => {
        if (current !== requestId.current) return;
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (current === requestId.current) setLoading(false); });
    return () => { requestId.current++; };
  }, [dunningId]);

  useEffect(() => {
    return reload();
  }, [reload]);

  // The buttons are at the end of a long page, the refusal sentence above: bring it into view.
  useEffect(() => {
    if (actionError) actionErrorRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [actionError]);

  function getPersonName(personId: string): string {
    const person = persons.find((p) => p.id === personId);
    if (!person) return "—";
    const parts = [person.first_name, person.last_name].filter(Boolean);
    return parts.length > 0 ? parts.join(" ") : "—";
  }

  function getRecipientLabel(): string {
    if (!notice) return "—";
    if (notice.tenant_profile_id) {
      const tp = tenantProfiles.find((t) => t.id === notice.tenant_profile_id);
      return tp ? `Mieter: ${getPersonName(tp.person_id)}` : "—";
    }
    // A notice for a unit names all its owners together (#1127); a notice made per owner before it names the one.
    if (notice.unit_id) return notice.addressee ? `Eigentümer: ${notice.addressee}` : "—";
    if (notice.owner_profile_id) {
      const op = ownerProfiles.find((o) => o.id === notice.owner_profile_id);
      return op ? `Eigentümer: ${getPersonName(op.person_id)}` : "—";
    }
    return "—";
  }

  const isDraft = notice?.status === "draft";
  const isIssued = notice?.status === "issued";
  const scopeId = notice?.accounting_scope_id;
  const grantKey = JSON.stringify([openItemsSessionKey(session), notice?.id, scopeId]);
  const [scopeGrants, setScopeGrants] = useState<{ key: string; approve: boolean; prepare: boolean; failed: boolean } | null>(null);

  // Approval and preparation are distinct live grants on a scoped draft.
  useEffect(() => {
    if (!isDraft || !canWrite || !scopeId) return;
    let current = true;
    const check = (capability: "approve" | "prepare") =>
      api.get<{ id: string }>(`/api/accounting-scopes/${encodeURIComponent(scopeId)}?capability=${capability}`)
        .then(scope => ({ allowed: scope.id === scopeId, failed: false }))
        .catch(error => ({ allowed: false, failed: !(error instanceof ApiError && [403, 404].includes(error.status)) }));
    void Promise.all([check("approve"), check("prepare")]).then(([approve, prepare]) => {
      if (current) setScopeGrants({ key: grantKey, approve: approve.allowed, prepare: prepare.allowed, failed: approve.failed || prepare.failed });
    });
    return () => { current = false; };
  }, [scopeId, grantKey, isDraft, canWrite]);
  const grants = scopeGrants?.key === grantKey ? scopeGrants : null;
  const canIssue = isDraft && canWrite && (!scopeId || grants?.approve);
  const canDiscard = isDraft && canWrite && (!scopeId || grants?.prepare);

  // --- Actions ---

  async function handleIssue() {
    if (!dunningId || !canIssue) return;
    const confirmed = await confirm({
      title: "Mahnung ausgeben?",
      action: "Mahnung ausgeben",
      description: "Nach der Ausgabe ist die Mahnung unveränderbar (GoBD). " +
        "Der Entwurf wird endgültig als Mahnung gespeichert. Die Ausstellung weist keine Zustellung nach.",
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await issueDunningNotice(
        dunningId,
        bankChoices ? selectedBankId || undefined : undefined,
      );
      setNotice(updated);
      setBankChoices(null);
    } catch (err) {
      if (err instanceof ApiError) {
        if ([401, 403, 404].includes(err.status)) {
          setNotice(null);
          setError(err.message);
        } else if (err.status === 409 && err.code === "dunning_bank_selection_required") {
          // Several eligible accounts: the manager picks the destination per
          // notice; retry issues with the selected account.
          const accounts =
            (err.payload as { bank_accounts?: { id: string; label: string; iban: string }[] })
              ?.bank_accounts ?? [];
          setBankChoices(accounts.length > 0 ? accounts : null);
          setSelectedBankId(accounts[0]?.id ?? "");
          setActionError(err.message);
        } else if (err.status === 409 && err.code && SHOWN_REFUSALS.includes(err.code)) {
          setActionError(err.message);
        } else if (err.status === 409) {
          setActionError(
            "Fehler: Die Mahnung kann in diesem Status nicht ausgegeben werden. " +
              "Möglicherweise wurde sie bereits ausgegeben.",
          );
        } else {
          setActionError(err.message);
        }
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDelete() {
    if (!dunningId || !canDiscard) return;
    const action = notice?.accounting_scope_id ? "Entwurf verwerfen" : "Entwurf löschen";
    const confirmed = await confirm({
      title: `${action}?`, action, destructive: true,
      description: notice?.accounting_scope_id
        ? "Er bleibt mit seiner Zuordnung nachvollziehbar und kann nicht mehr ausgestellt werden."
        : "Nur nicht ausgestellte Mahnungen können gelöscht werden.",
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      await deleteDunningNotice(dunningId);
      navigate("/mahnungen");
    } catch (err) {
      if (err instanceof ApiError) {
        if ([401, 403, 404].includes(err.status)) { setNotice(null); setError(err.message); }
        if (err.status === 409) {
          setActionError(
            "Fehler: Ausgestellte Mahnungen können nicht gelöscht werden (GoBD).",
          );
        } else {
          setActionError(err.message);
        }
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  function handleDownloadPdf() {
    if (!dunningId) return;
    window.open(dunningPdfUrl(dunningId), "_blank");
  }

  // --- Render ---

  if (loading) return <ListState loading error={null} empty={null} />;
  if (error || !notice) return (
    <div className="today dunning-journey grid gap-6 [&>*]:!my-0">
      {source && <p><OpenItemsBackLink source={source} /></p>}
      <p><ListBackLink to="/mahnungen" className="link underline">&larr; Alle Mahnungen</ListBackLink></p>
      <h1>Mahnung</h1>
      <ListState loading={false} error={error ?? "Mahnung nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const includedItems = notice.included_items ?? [];
  const issuedAt = notice.issued_at ? formatDateTime(notice.issued_at) : null;

  return (
    <div className="today dunning-journey grid gap-6 [&>*]:!my-0">
      {source && <p><OpenItemsBackLink source={source} /></p>}
      <p>
        <ListBackLink to="/mahnungen" className="link underline">
          &larr; Alle Mahnungen
        </ListBackLink>
      </p>

      <div className={headerRow}>
        {/* The gap keeps the badge apart from the level and the centred row holds both on one line. */}
        <h1 ref={headingRef} tabIndex={-1} className="flex flex-wrap items-center gap-2">
          {dunningLevelLabels[notice.level] ?? `Stufe ${notice.level}`}{" "}
          <span
            className={`badge ${STATUS_CSS[notice.status] ?? ""}`}
          >
            {dunningStatusLabels[notice.status] ?? "—"}
          </span>
        </h1>
      </div>

      {actionError && (
        <div ref={actionErrorRef}><Notice tone="error">
          <strong>Fehler:</strong> {actionError}
        </Notice></div>
      )}

      {/* GoBD notice for issued dunning notices */}
      {isIssued && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Diese Mahnung ist ausgestellt und unveränderbar.
          Die gespeicherten Inhalte dürfen nicht nachträglich geändert werden. Die Ausstellung allein ist kein Zustellnachweis.
          {notice.issued_at && (
            <div className="text-sm">
              Ausgestellt am: {issuedAt}
            </div>
          )}
        </Notice>
      )}

      {isDraft && <p className="muted">Dieser Entwurf ist noch nicht ausgestellt. Mit „Mahnung ausgeben“ wird die Mahnung unveränderbar gespeichert. Der E-Mail-Versand ist ein eigener Schritt nach der Ausgabe.</p>}
      {selection && <section className="card dunning-context grid gap-4 [&>*]:!my-0">
        <h2>Auswahl beim Anlegen</h2>
        <dl>
          <dt>Mietvertrag</dt><dd><BreakableText>{selectionDetails?.unit ?? "Mietvertrag wird geladen…"}</BreakableText></dd>
          <dt>Abrechnungskreis</dt><dd><BreakableText>{selectionDetails?.scope ?? "Abrechnungskreis wird geladen…"}</BreakableText></dd>
          <dt>Zeitraum</dt><dd>{formatDate(selection.periodStart)} – {formatDate(selection.periodEnd)}</dd>
          {selection.referenceDate && <><dt>Gewählter Stichtag</dt><dd>{formatDate(selection.referenceDate)}</dd></>}
          {source && source.leaseId === selection.leaseId && source.scopeId === selection.scopeId && source.periodStart === selection.periodStart && source.periodEnd === selection.periodEnd && <><dt>Zeitraumsaldo der Liste</dt><dd>{source.periodBalance}</dd></>}
        </dl>
      </section>}
      {/* Detail card */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Übersicht</h2>
        <DataTable>
          <tbody>
            <tr>
              <th scope="row"><span className={keyTerm}>Empfänger</span></th>
              <td><BreakableText>{getRecipientLabel()}</BreakableText></td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Stufe</span></th>
              <td>
                Stufe {notice.level} ({dunningLevelLabels[notice.level] ?? "—"})
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>{isDraft ? "Vorgesehenes Ausstellungsdatum" : "Ausstellungsdatum"}</span></th>
              <td>{formatDate(notice.issue_date)}</td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Zahlungsfrist</span></th>
              <td>{formatDate(notice.due_date)}</td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Status</span></th>
              <td>
                <span className={`badge ${STATUS_CSS[notice.status] ?? ""}`}>
                  {dunningStatusLabels[notice.status] ?? "—"}
                </span>
              </td>
            </tr>
            {notice.issued_at && (
              <tr>
                <th scope="row"><span className={keyTerm}>Ausgestellt am</span></th>
                <td>{issuedAt}</td>
              </tr>
            )}
            {notice.note && (
              <tr>
                <th scope="row"><span className={keyTerm}>Notiz</span></th>
                <td><BreakableText>{notice.note}</BreakableText></td>
              </tr>
            )}
          </tbody>
        </DataTable>
      </div>

      {/* Amounts summary */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Beträge</h2>
        <DataTable>
          <tbody>
            <tr>
              <th scope="row"><span className={keyTerm}>Hauptforderung (Rückstand)</span></th>
              <td>
                <span className="amount">{formatMoney(centsFromDecimal(notice.principal_amount))}</span>
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>{notice.fee_resolved_on ? `Mahngebühr (Beschluss vom ${formatDate(notice.fee_resolved_on)})` : "Mahngebühr"}</span></th>
              <td>
                <span className="amount">{formatMoney(centsFromDecimal(notice.fee_amount))}</span>
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Verzugszinsen</span></th>
              {notice.interest_snapshot
                ? <td><span className="amount">{formatMoney(centsFromDecimal(notice.interest_amount))}</span></td>
                : <td>nicht berechnet</td>}
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>
                <strong>Gesamtsumme</strong>
              </span></th>
              <td>
                <span className="amount">{formatMoney(centsFromDecimal(notice.total_amount))}</span>
              </td>
            </tr>
          </tbody>
        </DataTable>
        {!notice.interest_snapshot && <p className="muted">{noInterestReason(notice.status)}</p>}
      </div>

      {notice.interest_snapshot && <section className="card grid gap-4 [&>*]:!my-0">
        <h2>Eingefrorene Zinsberechnung</h2>
        {notice.interest_snapshot.premium
          ? <>
            <p>Basiszinssatz + {formatDecimal(String(notice.interest_snapshot.premium))} Prozentpunkte (§ 288 Abs. {notice.interest_snapshot.premium === 9 ? 2 : 1} BGB)</p>
            {notice.interest_snapshot.premium_rule === "unit_usage" && <p>{premiumRule(notice.interest_snapshot.premium)}</p>}
          </>
          : <>
            <p>Basiszinssatz: {percent(notice.interest_snapshot.base_interest_rate)}</p>
            <p>Jahreszinssatz: {percent(notice.interest_snapshot.annual_rate)} (Basiszinssatz + 5 Prozentpunkte)</p>
          </>}
        <p>Stichtag: <span>{formatDate(notice.interest_snapshot.reference_date)}</span></p>
        <p className="muted">Gespeicherte Werte dieser Mahnung; keine Neuberechnung mit heutigen Zinssätzen.</p>
        <DataTable>
          <thead><tr><th className="numeric">Hauptforderung</th><th className="numeric">Zinsen</th><th>Typ</th><th>Periode</th><th>Fälligkeit</th><th className="numeric">Tage</th></tr></thead>
          <tbody>{notice.interest_snapshot.items.map((item, index) => <tr key={index}>
            <td className="numeric">
              <span>{formatMoney(centsFromDecimal(item.principal))}</span>
              {item.interest_start && ["KALTMIETE", "NK_VORAUSZAHLUNG"].includes(item.payment_type) &&
                <div className="text-xs font-normal">Zinsbeginn:<br />{formatDate(item.interest_start)}</div>}
            </td><td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(item.interest))}</span></td>
            <td>{PAYMENT_TYPE_LABELS[item.payment_type] ?? "—"}</td>
            <td>{item.period_year === null ? "—" : formatMonthYear(item.period_month, item.period_year)}</td>
            <td>{formatDate(item.due_date)}</td><td className="numeric">{item.days}</td>
          </tr>)}</tbody>
        </DataTable>
        {notice.interest_snapshot.premium && <div className="grid gap-4 [&>*]:!my-0">
          <h3>Zinsabschnitte</h3>
          <DataTable>
            <thead><tr><th>Zinszeitraum</th><th className="numeric">Zinsen</th><th className="numeric">Hauptforderung</th><th className="numeric">Jahreszinssatz</th><th className="numeric">Basiszinssatz</th><th className="numeric">Tage</th><th>Typ</th></tr></thead>
            <tbody>{notice.interest_snapshot.items.flatMap((item, index) => item.segments?.map(segment =>
              <tr key={`${index}-${segment.start}`}>
                <td>{formatDate(segment.start)} bis {formatDate(segment.end)}</td>
                <td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(segment.interest))}</span></td>
                <td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(segment.principal))}</span></td>
                <td className="numeric">{percent(segment.annual_rate)}</td>
                <td className="numeric">{percent(segment.base_interest_rate)}</td>
                <td className="numeric">{segment.days}</td>
                <td>{PAYMENT_TYPE_LABELS[item.payment_type] ?? "—"}</td>
              </tr>) ?? [])}</tbody>
          </DataTable>
        </div>}
      </section>}

      {/* Included items (Rückstandsaufstellung) */}
      {includedItems.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Rückstandsaufstellung</h2>
          <DataTable>
              <thead>
                <tr>
                  <th className="numeric">Offen</th>
                  <th className="numeric">Soll</th>
                  <th className="numeric">Ist</th>
                  <th>Periode</th>
                  <th>Typ</th>
                </tr>
              </thead>
              <tbody>
                {includedItems.map((item, idx) => {
                  return (
                    <tr key={idx}>
                      <td className="numeric">
                        <span className="amount font-semibold">
                          {formatMoney(centsFromDecimal(item.open_amount))}
                        </span>
                      </td>
                      <td className="numeric">
                        <span className="amount font-semibold">{formatMoney(centsFromDecimal(item.soll))}</span>
                      </td>
                      <td className="numeric">
                        <span className="amount font-semibold">{formatMoney(centsFromDecimal(item.ist))}</span>
                      </td>
                      <td>
                        {item.period_year
                          ? formatMonthYear(item.period_month, item.period_year)
                          : datedWithoutYear(item) ? `Fällig am ${formatDate(item.due_date!)}` : "—"}
                      </td>
                      <td>
                        {PAYMENT_TYPE_LABELS[item.payment_type] ?? "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
          </DataTable>
        </div>
      )}

      {isIssued && notice.id === dunningId && <MailDispatch kind="dunning" documentId={notice.id} />}

      {canIssue && bankChoices && (
        <div className="select-caption-stack max-w-lg">
          <label htmlFor="dunning-bank-account" style={{ display: "block" }}>
            Zielkonto für die Zahlung
          </label>
          <Select
            id="dunning-bank-account"
            value={selectedBankId}
            onChange={(event) => setSelectedBankId(event.target.value)}
            className="w-full"
          >
            {bankChoices.map((account) => (
              <option key={account.id} value={account.id}>
                {account.label} (IBAN: {formatIban(account.iban)})
              </option>
            ))}
          </Select>
        </div>
      )}

      {isDraft && canWrite && scopeId && !grants && <p role="status">Berechtigungen werden geprüft…</p>}
      {isDraft && canWrite && grants?.failed && <p role="alert" className="error-text">Berechtigungen konnten nicht vollständig geprüft werden. Laden Sie die Seite erneut.</p>}
      {isDraft && !canIssue && !canDiscard && (!canWrite || (grants && !grants.failed)) && <p className="muted">Sie können diesen Entwurf einsehen.</p>}
      {/* Action buttons */}
      <div className="actions [&>*]:!my-0">
        {canIssue && (
            <button
              className="btn btn--primary"
              onClick={handleIssue}
              disabled={actionLoading}
            >
              {actionLoading ? "Ausgeben…" : "Mahnung ausgeben"}
            </button>
        )}
        {canDiscard && (
            <button
              className="btn btn--danger"
              onClick={handleDelete}
              disabled={actionLoading}
            >
              {notice.accounting_scope_id ? "Entwurf verwerfen" : "Entwurf löschen"}
            </button>
        )}
        {isIssued && (
          <button
            className="btn btn--primary"
            onClick={handleDownloadPdf}
          >
            PDF herunterladen
          </button>
        )}
      </div>
    </div>
  );
}
