// The scheduler delay every vitest file runs under, and the files that do not yet (issue #426).
//
// React hands the effects of a render and its time slices to its scheduler. On a fast machine they
// run before a test looks at the screen; on a slow one (the image build, a shared CI runner) they run
// after, and a test that asserts right after `findBy` fails at random. `schedulerDelay.setup.ts`
// delays that scheduler by SCHEDULER_DELAY_MS for every file, so a test that races it fails on every
// run, here, and not once in a hundred on someone else's machine.

/** Delay of every scheduler task. A documented constant, not a configuration key. */
export const SCHEDULER_DELAY_MS = 15;

/** `VERWALINO_DELAY_ALL=1 npm test -- <file>` delays an exempt file too, to see why it is listed. */
export const DELAY_ALL_ENV = "VERWALINO_DELAY_ALL";

/**
 * Files that assert before the screen has settled and fail under the delay, each with what it reads too
 * early. They run undelayed. Sorted by path; the list only shrinks: a file leaves it when its test waits for
 * the settled state, and no file is added (`schedulerDelay.test.ts`).
 */
export const SCHEDULER_DELAY_EXEMPT: ReadonlyArray<{ file: string; reason: string }> = [
  { file: "src/components/HausgeldBooking.test.tsx", reason: "reads the disabled „Ausgewählte Monate buchen“ right after the offer reloads" },
  { file: "src/components/OrganizationDataCard.test.tsx", reason: "reads the hand-off notice right after the archive download starts" },
  { file: "src/components/ReserveLedgerPanel.test.tsx", reason: "clicks „Korrektur erfassen“ right after the plan reference is gone" },
  { file: "src/components/SepaExport.test.tsx", reason: "clicks „Mandat SIGNED-1 widerrufen“ right after ticking its confirmation" },
  { file: "src/components/intake/ContextDecisionPanel.test.tsx", reason: "reads the cleared quote field right after adopting the new snapshot" },
  { file: "src/components/intake/ExceptionCompletionPanel.test.tsx", reason: "reads the reset „Begründung des Abschlusses“ right after a parent refresh" },
  { file: "src/pages/BankTransactionsPage.test.tsx", reason: "reads the cost options of the split dialog right after its picker appears" },
  { file: "src/pages/DashboardPage.test.tsx", reason: "reads the organization line and the quota card right after their headings appear" },
  { file: "src/pages/IntakePages.test.tsx", reason: "reads the „Empfangen“ tile right after the batch heading appears" },
  { file: "src/pages/MeetingsPage.test.tsx", reason: "reads the „Übernommen“ button right after the resolution form opens" },
  { file: "src/pages/ReportsPage.test.tsx", reason: "reads the Anlage V lines right after the region appears" },
  { file: "src/pages/SecondFactorEnrolmentPage.test.tsx", reason: "reads the recovery-codes heading right after the codes appear" },
  { file: "src/pages/SettlementDetailPage.heating.test.tsx", reason: "fills the per-slice volume fields right after the consumption request" },
  { file: "src/pages/SettlementDetailPage.test.tsx", reason: "reads the heating advance row right after the save request" },
  { file: "src/pages/SettlementsPage.test.tsx", reason: "reads the prefilled November period right after the period request" },
  { file: "src/pages/T56MasterDelete.test.tsx", reason: "reads the deleted lease row gone right after the other lease shows" },
];
