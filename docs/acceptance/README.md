# Acceptance from the user's side

Tests check that the code does what an issue says; this folder checks that the product works for a
user. It holds the **core journeys**, the flows the product exists for, written in the user's
words, and the **sample data** with the correct results worked out by hand. A blind acceptance run
(an agent or a person who sees only the running product) walks the journeys and compares what it
sees with these results. Agent runs never happen on production; where they do happen is
[below](#where-a-run-happens).

The journeys and the expected values are the owner's: they change only with an owner decision,
never to make a run pass. An expected value comes from the domain (law, a standard, a bank format,
a calculation by hand), never from reading the implementation.

## Files

| File | Holds |
| --- | --- |
| [journeys.md](journeys.md) | The core journeys, each with goal, steps in the user's words and expected results |
| `data/` | Sample files a user would have (a bank export, a scanned document), referenced by the journeys |
| `features/journeys/` (repository root) | The automated twin of each journey: a browser scenario tagged `@journey` that runs in CI ([features/README.md](../../features/README.md#journey-twins)) |

No run results live here: a run reports in the PR comment or in the milestone issue, not as a file
in the repository.

## Writing a journey

- **A goal, not a click path.** "The landlord wants to know who has paid" rather than "click
  Import, then Assign". Where the person has to search or guess, that is a finding.
- **Values, not properties.** "100.00 € open for April" is checkable, "the balance is correct" is not.
- **One sample world.** The journeys build on one invented data set (one property, two tenants,
  one account), so later journeys use what earlier ones created.
- **Who checks.** `agent` by default; `owner` only where an agent cannot go (a real device, real
  mail delivery, real payments, a judgement of tone).
- **Narrow screens.** Name the views a journey also checks at 360 px.

## Twins and findings

A blind run finds what nobody wrote down; a twin keeps it found. The blind run reports everything
it sees, with a class guess per finding; the session that started it confirms each finding and
records it as in [AGENTS.md](../../AGENTS.md#work-comes-from-issues) (bundle, covering issue or
inbox line; a new issue only for the cases named there). Every confirmed finding first fails as a
step in the twin of its journey, then the fix turns it green, so CI holds it from then on and the
next blind run reports only what is new. A twin is written with the first issue that touches its
journey, not in advance.

## The user check in an issue

An issue whose change a user notices carries a "User check" section in the same form: what the
user does, what they then see with concrete values, and who checks. It is written before the
change, and the PR is merged only once it has passed. A change to a core journey updates
[journeys.md](journeys.md) in the same PR.

## Where a run happens

| Run | Environment | Started by |
| --- | --- | --- |
| A user check of one PR | A local instance of the PR's commit on the shared test database, `127.0.0.1:18000`, self-hosted mode | `scripts/acceptance-env.sh` |
| The core journeys at a milestone | A portable install ([AGENTS.md](../../AGENTS.md), "Databases and containers"), removed per [acceptance cleanup](../operations/acceptance-cleanup.md) | `scripts/self-host.sh` |

The per-PR environment is built from the commit, not from the checkout, so it runs beside any
worktree and shows exactly what the PR changed. The script has four subcommands:

- `start <commit>` takes `/tmp/hausverwaltung-acceptance.lock` and `/tmp/verwalino-testdb.lock`
  (a second `start` is refused while either is held), unpacks the commit with `git archive` into a
  scratch directory under `/tmp`, installs and builds it there, brings the test database to the
  commit's migration head and runs the app detached. The database is migrated up when the commit
  carries a newer revision; it is refused when it is ahead of the commit, and also when the schema
  was built by other migration scripts than the commit's (a parallel branch can own the same
  revision number), judged by the same schema-origin note the backend tests keep on the database,
  which `start` writes again after a migration. It prints the URL, the PID and the scratch path
  once `/api/health/live` answers. The test database must already be running; the script starts none.
  On macOS the app process gets `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib` when that directory
  exists, so that WeasyPrint loads and the instance can create PDFs (letters, contract documents).
- `create-organization <name> <admin-email>` creates an empty organization with an administrator
  through the installation's own bootstrap command and prints a sign-in that it has checked. A name
  that already exists in the test database is refused before anything is written, because the
  bootstrap command would add the administrator to that organization; an address that already
  exists is refused too. The script records the id of the organization it created.
- `erase-organization <name>` runs the product's erasure for the organization of this run recorded
  under that name, by its id, once its deletion was confirmed in the product. The seven-day waiting
  time is simulated: the clock of that one command runs eight days ahead, and the output says so.
  No other organization is touched. Afterwards the administrator address can be used again.
- `stop` ends the app after checking that the process is the one `start` launched (and says when
  the app was already gone), removes the scratch directory, releases both locks and reports that the
  port is free. It refuses to signal any other process, and deletes only a directory that carries the
  script's name pattern and marker and is not a link. The record of the run is the acceptance lock,
  not the scratch directory, so a `stop` that was interrupted can simply be run again: a scratch
  directory that is already gone or half removed does not keep the locks. A directory that fails the
  checks is left in place and named, with the exit status 1, after the locks are released. Without an
  acceptance lock `stop` exits 1 and says that nothing was stopped (a repeat after a completed `stop`,
  or a lock that someone removed by hand: it then names a busy port and a test database lock that names
  `acceptance-env` as leftovers to report to the owner, and signals and removes nothing).

The two locks of a running instance have no age limit: an instance holds them for hours, and no other session
removes them. Only the session that started the instance ends it with `stop`. A test run that waits for the test
database lock is told who holds it and how to check before anyone removes it; a direct pytest run that does not
hold the lock refuses to start ([CONTRIBUTING.md](../../CONTRIBUTING.md#running-the-tests)).

The instance runs only the API: it has no provider and no declaration worker. For a user check that needs the
declaration import, the launching session (never the tester) processes the queued import with the offline
worker of the browser twin, once the tester has started it. No provider is called; the output says which model
was asked for which page, and both model ids come from the settings the tester saved in the product. From a
checkout of the PR's commit, with the test database settings and the instance's document directory:

```sh
cd <repository>/backend && . ../scripts/test-env.sh && uv run --locked --extra dev --extra ops \
  python -m tests.offline_declaration_import --organization "<organization name>" \
  --documents "$(sed -n 's/^scratch=//p' /tmp/hausverwaltung-acceptance.lock/instance)/documents"
```

It knows the fictional Lindenallee declaration only, exits with 1 when an import does not reach review and
changes nothing outside the instance's organization.

`--inventory-answer` changes what the stand-in extraction model's inventory says, for a user check of what an inventory answer
can cause; every import the run processes gets that answer. `relation-to-unmatched-document` makes the declaration REFERENCES a
document (`Aufteilungsplan`) that matches none of the import's documents: the import reaches „Fachliche Prüfung“, and the review shows the hint in
„Hinweise zum Import“. `unknown-document` makes the inventory name a document that is not in the import: the import fails with
`UNKNOWN_INVENTORY_DOCUMENT` before any extraction call (the output lists the `inventory` call only), and the import page
explains it in German. With the option, the exit status is 0 when every import ended in the state the option stands for
(`NEEDS_REVIEW`, or `FAILED` with that code), otherwise 1.

`--core-answer` changes the extracted unit records of every import in the run.
`passage-not-on-page` cites „2 Wohnung / Dachgeschoss 450 / 1.000“ on page 1 for its fields, keeping the proposed
values. The review shows a missing passage on „Einheit 2 · Obergeschoss“. `two-locations` gives the same apartment
two locations, „Obergeschoss links“ and „Obergeschoss rechts“, citing the actual passage on page 1. `without-unit-2` omits apartment 2, `no-units` omits every unit and `two-spellings` gives apartment 2 both „Obergeschoss“ and „Obergeschoß“ with separate citations. All options
expect `NEEDS_REVIEW` and return 0 when every import reaches that state. Without the option the original answer applies.

The invoice path needs the same stand-in for the worker and a little around it, which
`python -m tests.offline_invoice_processing <form>` does, run like the command above (from `backend/`, test
database settings sourced). The launching session calls it between the tester's phases, never the tester. It uses the
fakes of the building-insurance journey twin: the reading model returns what the scan prints (Musterversicherung AG,
RE-2026-0042, 15.01.2026, 312,00 EUR, IBAN DE02 1203 0000 0000 2020 51) and the extraction model fills the proposal from it. Every
form refuses with a message and exit status 1 when no instance of `acceptance-env.sh` is running, `process` and `discard` also
when that run does not hold the test database lock; none of them touches the instance's app.

| Form | When | What it does |
| --- | --- | --- |
| `fixtures` | before the tester starts | Writes a scan, a second scan that differs by one pixel (a copy would be refused as a duplicate), an XRechnung and a ZUGFeRD PDF into the instance's `dist/assets` and prints their `/assets/<name>` paths, which a page script in the tester's browser fetches. |
| `stub start` | before the tester sets up the provider | Starts the model-list stub on `127.0.0.1:18111` (never `localhost`, which the app may resolve to `::1`) and prints what to enter: provider „OpenAI-kompatible API“, „Adresse des Anbieters“ `http://127.0.0.1:18111/v1`, any key; the list holds `gpt-5.4-mini` and `gpt-5.6-luna`. It runs detached until `stub stop`, and ends by itself when `acceptance-env.sh stop` has removed the run's record. |
| `process --organization "<name>"` | after each tester phase that queued invoices | Runs the invoice worker over the organization's queue, oldest waiting attempt first, until nothing is claimed, and prints one line per attempt: the invoice, the outcome and the model each stage was asked (`invoice <id> attempt 1: succeeded; reading gpt-5.4-mini (page 1); extraction gpt-5.6-luna (pages 1)`, `no model asked` for a structured invoice), which the session quotes as the provider record. |
| `process … --fail-extraction` | after the phase that queued the scan whose extraction must fail | As above, but the extraction model times out after the reading was paid, for every scan this run processes. The worker takes the oldest waiting attempt first, so run `process` after the first scan, then let the tester upload the second one and run it with the option. |
| `stub stop`, `discard` | after the last phase, before `acceptance-env.sh stop` | `stub stop` ends the stub after checking that the recorded PID is still that process (start time and command line), and says when it was already gone. `discard` removes the run's model metering rows and model-read proposals (migrations 0197 and 0198) from the shared test database, which `stop` leaves behind and which make a later migration-chain test refuse the downgrade. |

`process` refuses an unknown organization, an installation whose `HV_INVOICE_EXTRACTION_ENABLED` is false and a queue with nothing
waiting. An organization without AI setup is processed like any other: each of its scans ends with the product's own outcome, and the
line shows it with `no model asked` (`invoice <id> attempt 1: unavailable (ai_import_disabled); no model asked`). The key the instance
stored cannot be read with the command's own settings (the instance has a random session secret), so the command replaces
`ai_settings_service._cipher` by a stand-in that returns fixed bytes; the switch, the confirmation, the models and the budget are the
product's own, so what the tester has not set up shows as the product's outcome. No real provider is called.

The inbox path (`/posteingang`) needs the same for the inbox worker's two stages and for the extraction stage, which the declaration
worker runs in every stack. `python -m tests.offline_inbox_processing <form>` does them, run like the commands above (from `backend/`, test
database settings sourced). The launching session of the blind acceptance of a change to `/posteingang` or to the intake workers calls it
between the tester's phases, never the tester. It reuses the invoice command's refusals, model-list stub, cipher stand-in and `discard`, and
the fakes of the inbox's journey twin: the reading model returns what the scanned pages print (Mustermann Versicherungen AG, RE-2026-0042,
15.01.2026, 312,00 EUR on page 1; Stadtwerke Test GmbH, 99,00 EUR on pages 3 and 4), and the extraction model fills the proposal from it, with
the page and the passage of each value. Every form refuses with a message and exit status 1 when no instance of `acceptance-env.sh` is running;
`local`, `process`, `status` and `discard` also when that run does not hold the test database lock, and the three that take
`--organization` when no organization has that name or id. None of them touches the instance's app, and none starts a process that outlives it
(except `stub start`, which ends by itself with the instance).

| Form | When | What it does |
| --- | --- | --- |
| `fixtures` | before the tester starts | Writes four samples into the instance's `dist/assets` and prints their `/assets/<name>` paths: `eingang-scan.pdf` (the insurance invoice as one scanned page), `eingang-scan-b.pdf` (the same scan with one pixel changed, for a second upload), `eingang-vier-seiten.pdf` (pages 1 and 2 the insurance invoice with a text layer, pages 3 and 4 a water bill as pictures) and `eingang-e-rechnung.xml` (an XRechnung). It also prints the page script `handIn(...names)` and one call per sample. The session pastes the script with a call appended, in one evaluation, into the tester's browser on `/posteingang`; it puts the named files into the form „Dateien einreichen“ (several names in one call make one batch) and the tester clicks „Stapel einreichen“. |
| `stub start`, `stub stop` | before the tester sets up the provider, and after the last phase | The invoice command's: the model-list stub on `127.0.0.1:18111` with `gpt-5.4-mini` and `gpt-5.6-luna`, ended by its recorded PID. |
| `local --organization "<name>"` | after each tester phase that submitted a batch | Runs the inbox worker's inspection and delivery over the organization's uploads until nothing is claimed and prints how many originals each handled. The product's inspection (type, structure, limits) runs in this process; only the malware scanner is stood in with "clean", because an acceptance host has no ClamAV signatures, so a run that must accept the scanner itself is not done with this form. |
| `process --organization "<name>"` | after `local`, and again after the tester has divided and confirmed a multipage original | Runs the extraction stage (the real `process_once`, its local parse in the isolated child) over the queue, oldest document first, until nothing is claimed, and prints one line per attempt: the document, its pages, the attempt, the outcome and the model each stage was asked (`document <id> (pages 3-4) attempt 1: succeeded; reading gpt-5.4-mini (page 3), gpt-5.4-mini (page 4); extraction gpt-5.6-luna (pages 3,4)`), which the session quotes as the provider record. `no model asked` is the line of the e-invoice and of an organization without AI setup (`unavailable (ai_import_disabled)`); `awaiting_split; no model asked` is the line of an upload of several pages that nobody has divided yet: nothing is sent. |
| `process … --fail-extraction` | after the phase that submitted the scan whose extraction must fail | As above, but the extraction model times out after the reading was paid, for every document this run processes. The stage takes the oldest waiting document first, so run `process` after the first scan, then let the tester submit the second one and run it with the option. |
| `status --organization "<name>"` | at any time | Lists the organization's batches, their files with the inspection each one has passed and the documents of each file (one per page range) with the state and the number of attempts of their extraction (`awaiting_split` while an upload of several pages waits for its division to be confirmed). |
| `discard` | after the last phase, before `acceptance-env.sh stop` | The invoice command's: removes the run's model metering rows and model-read proposals (migrations 0197 and 0198, the inbox's included) from the shared test database, which `stop` leaves behind and which make a later migration-chain test refuse the downgrade. |

`process` refuses when nothing is queued for the extraction of the organization (it says to run `local` first and that a multipage original is
queued again once its division is confirmed), `local` when no upload awaits inspection or delivery, and `status` when the organization has no
batch. The key the instance stored cannot be read with the command's own settings (the instance has a random session secret), so the command
replaces `ai_settings_service._cipher` as the invoice command does; the switch, the confirmation, the models, the budget, the claim, the lease and
the split decision are the product's own, so what the tester has not set up shows as the product's outcome. No real provider is called.

The tester gets the URL and the sign-in, nothing else. While an instance runs, no backend test
process may use the test database, because the lock stays with the run until `stop`. Production
(`docker-compose.prod.yml`) is never involved.

## Handing an export archive to the import form

The test browser can neither save a download nor fill a file field. For a blind run of a change to
the organization export or import, the launching session puts
[`scripts/acceptance/handoff-export-archive.js`](../../scripts/acceptance/handoff-export-archive.js)
and two calls into the tester's brief, with one key per run (for example `archive-<PR>`). The
tester pastes the whole file with the call appended, in one evaluation (the functions do not
survive into the next one), on each page that needs a call:

- `await capture("<key>")` in the source organization, before „Daten exportieren“. It stays active
  until the page reloads and keeps the archive in the browser instead of downloading it. Afterwards
  `await stored("<key>")` shows its name, type and size, because the export shows no message.
- `await deliver("<key>")` on the users page of the target organization, after its sign-in and once
  the import block is shown (it says so when the file field is not there yet: wait, call again), then
  a real click on „Daten importieren“.

The tester reports what each call returned (key, name, type, size). Source and target must be the
same origin in the same browser profile, and runs share the store, so a key is never reused. The
script reads no page content, makes no network call and clicks nothing;
`make test-acceptance-handoff` tests its refusals and a round trip without a browser.

## Runs and rounds per PR

This section is the maintainer brief and the review checklist for a PR's acceptance and review
rounds ([AGENTS.md](../../AGENTS.md), "Work comes from issues").

- **Two blind runs at most per PR.** A repeated run checks only the steps that changed since the
  previous run, not the whole journey again.
- **Count the rounds.** Every verifier or review round on the PR is numbered. After the third
  round the scope is frozen. Limit further review to verifying fixes for the four blocker
  categories below.
- **What still blocks after the freeze.** The PR merges when CI is green and no finding remains in
  the four blocker categories: wrong money amount, organization isolation, GoBD immutability,
  GDPR.
- **Everything else is recorded.** A finding outside those four categories, from a review or a
  blind run, goes to one place as in [AGENTS.md](../../AGENTS.md#work-comes-from-issues): a
  comment line on its class's bundle, on the open issue that covers it, or on the inbox. It is
  not fixed in passing and does not start another round or run, and the merge comment names what
  was recorded where.

## Mandatory last step: cleanup

After every run, including a failed or abandoned run, the launching session must remove the
disposable acceptance stack completely using the
[label-filtered cleanup commands](../operations/acceptance-cleanup.md), or, for a per-PR instance,
run `scripts/acceptance-env.sh stop` (after an invoice or inbox run `stub stop` and `discard` first, while the run still holds the test database lock).
Stop every background process and dev server the run started; remove its scratch directories,
temporary screenshots and inactive lock files. Remove its worktree and local branch only after
the PR is merged or closed, following [Worktrees and cleanup](../../AGENTS.md#worktrees-and-cleanup).
Leave other sessions, the shared test services and production untouched. End the status/report
with one cleanup line; never write a cleanup report into the repository.
