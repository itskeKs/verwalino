# Verwalino design contract

DESIGN.md is the authoritative frontend design contract for Verwalino: layout, tokens, UI kit
components and their behaviour, states, copy and formats. Define visual changes here before CSS
tweaks land. New screens follow this contract; changes to the look or copy update it in the same PR.
Named implementation deviations remain documented below as known debt tracked in #48, #49 and #50.
New work follows the contract.

Source files: `frontend/tailwind.config.cjs` (token mapping), `frontend/src/index.css` (tokens, global
classes), `frontend/src/components/ui/` (UI kit), `frontend/src/components/AppShell.tsx`,
`Sidebar.tsx`, `Topbar.tsx` (shell). Copy and format rules also appear in the
[frontend rule](.claude/rules/frontend-ui.md). The current theme is light; dark mode is outside this
contract. All screens use one light design; there is no appearance choice.

`make screenshots` runs the foundation scenarios against synthetic records on the shared
test database. With `VERWALINO_CAPTURE_DESIGN=1` the browser steps write the 1280 and
360 px views to `docs/assets/design/foundation/`. Earlier captures elsewhere in this
document illustrate the workflows at the revisions when they were recorded.

## How to build a screen

Use the [kit and global classes](#components) with the [shared palette](#colour).
Review every screen against the owner's checklist from #1401.

> the design has to hold in its details, not only in its structure. The walk-through and every design
> review therefore check, per screen at 1280 and 360 px, by looking at the rendered page and by
> hovering, focusing and pressing every control:
>
> - the hover, focus and pressed area of a control fills its whole visual cell (found: the figure
>   tiles of the work overview were highlighted only as high as their own content);
> - icons and arrows keep the same inset from a boundary as the text beside them (found: the select
>   arrow sat against the right boundary);
> - no control or list falls back to the browser's or the operating system's own look (found: the
>   option list of a select; #1475);
> - equal elements in a row have equal height, baseline and spacing; nothing is cut off, overlaps or
>   touches a neighbour;
> - hover, focus, selected, disabled, loading, empty and error states exist and are told apart for
>   every control;
> - texts are German, complete and not truncated without a way to read them.
>
> A place that fails one of these is on the walk-through list like a place with the old design.

The property creation/edit form offers an optional shared select labelled
“Bundesland”, with all sixteen states. “Nicht festgelegt – bundesweite Feiertage”
represents an empty value. The adjacent hint explains that statewide holidays
control rent due dates and municipality-only holidays are excluded. Existing
form-grid spacing and responsive behaviour apply.

| Property holiday context | Desktop | 360 px |
| --- | --- | --- |
| Before | [Desktop](docs/assets/design/rent-state-before-1280.png) | [Phone](docs/assets/design/rent-state-before-360.png) |
| After | [Desktop](docs/assets/design/form-objekt-desktop.png) | [Phone](docs/assets/design/form-objekt-360.png) |

## Foundations

### Contract ownership and verification

- One fact has one visual place: show a status, result or action on the surface that owns it.
  An equivalent hidden accessible label may repeat it.
- `frontend/src/lib/styleHygiene.test.ts` keeps classes, stylesheets and tokens consistent (see "Global classes").
- Enforce the contract's behaviour and copy with interaction tests in the area's
  `frontend/src/**/*.test.tsx`; browser features in `features/` verify geometry that jsdom cannot check.
- When the look changes, update this contract and the screenshots in `docs/assets/design/`
  in the same PR.

### Colour

`index.css` defines HSL channels on `:root`. Use `hsl(var(--primary))` and corresponding
semantic tokens so portals share the page palette. No page reads the old `--color-primary`,
`--text-muted` or `--mono` names any more, and `lib/designFoundation.test.ts` keeps the alias stylesheet
out until code needs it again. The CSS guard checks every source stylesheet and rejects stale
exceptions in `lib/designExceptions.json`.

| Tokens | Rendered value | Use |
|---|---|---|
| `--background`, `--card`, `--popover` | `#f9fbf8` | Canvas and surfaces |
| `--foreground`, `--card-foreground`, `--popover-foreground`, `--accent-foreground`, `--secondary-foreground` | `#1b241e` | Text |
| `--primary`, `--ring` | `#234535` | Main action, links, focus and active navigation |
| `--primary-hover` | `#19382a` | Main action hover |
| `--primary-foreground`, `--destructive-foreground` | white | Filled action text |
| `--muted`, `--secondary` | `#eff2ed` | Panels, navigation, headers, disabled fill |
| `--muted-foreground` | `#4a574d` | Secondary text |
| `--accent` | `#e5ece5` | Hover and selection |
| `--row-pressed` | accent darkened by a tenth of the ink | Pressed table row, select option, figure tile, quick action, notice row |
| `--destructive`, `--danger-tint` | `#912922`, `#f7e6e4` | Error ink and tint |
| `--warning`, `--warning-foreground` | `#f5ecd2`, `#6b4e00` | Warning fill and ink |
| `--success`, `--success-foreground` | `#e1efe3`, `#1f5130` | Success fill and ink |
| `--ui-border` | `#c4cdc3` | Dividers and card edges |
| `--ui-input` | `114 9% 50.5%` | Field and outline button boundaries |

### Typography

`--sans` starts with self-hosted Source Sans 3 Variable, followed by Source Sans 3,
system-ui and sans-serif. The root is 15 px with 1.5 line height. Labels, buttons,
cells and headers use 1 rem. Hints, counts and tags use 14 px.
The shared text floor is 14 px, including calendar weekdays. The source guard in
`designFoundation.test.ts` checks CSS sizes and font shorthands, inline TypeScript and JSX
styles, the Tailwind `text-xs` mapping and arbitrary text sizes. It uses the app's 15 px
root for rem and a 14 px parent for relative sizes. The browser audit checks computed
text sizes again after opening forms and dialogs, including inherited and variable sizes.
Phone fields use 16 px.
Page titles use 2.3 rem, weight 600, tracking −.025 em and line height 1.15,
falling to 1.85 rem below 900 px. Second and third levels use 1.35 and 1.1 rem at 600.
Text uses break-word with automatic German heading hyphenation where supported. The title of a
dialog is the exception: it wraps at spaces only (`.dialog-heading`, `hyphens: manual`), so „endgültig“ never breaks as „end-gültig“.
A heading inside a table cell (over a nested table) does not hyphenate either.
Table cells and `.amount` use tabular figures. Amounts stay on one line.

### Spacing, radius, elevation

The page gutter is `clamp(16px, 2.8vw, 40px)`. Tailwind spacing uses the 16 px reference
scale in pixels, independent of the 15 px root. Thus `gap-2` is 8 px and `min-h-11` is 44 px.
Single-line fields, select triggers and date entries are 44 px high. Buttons and summaries
have a 44 px minimum. The zero-specificity base sizes `.btn` and classless buttons to their
content on both axes with a 100% width limit. Long labels wrap inside the button with
8 px of padding above and below. Never clip or truncate an action label.
Buttons, summaries, badges, table headers, tabs and navigation labels wrap only at spaces
and hyphens. Keep each word intact even inside free text that allows emergency
wrapping. An unlayered rule sets `overflow-wrap: normal`, `word-break: normal` and
`hyphens: manual` with `!important` directly on these targets so inherited wrapping and
ordinary component rules cannot split a word. Stack the group or let its cell grow to fit a long word.
A button that carries a record's own text (`btn btn--data`, the buttons
of the document review that name a scope, a document number or an identifier) is the one
exception: it also breaks a token that fits on no line (`overflow-wrap: anywhere !important`, which wins over the rule
above by specificity), so that the label wraps, the button grows and nothing leaves the button or the screen at 360 px.
The `words` check accepts a split there only when the token in one piece is wider than the line the button can offer.

Group adjacent actions explicitly in `.actions` or the existing form, property, dialog,
bank review or select caption groups. The group owns alignment and spacing. A lone button of a card, form or
fieldset sits in an `.actions` group too, also when a paragraph, a list or a plain wrapper stands between, so that it
fills the row at phone width and keeps its natural width above
(`lib/groupButtons.test.ts` fails for one that does not, also when another component, a helper function or a variable renders
it, such as `MasterDataEditor` or `SepaExport`; it takes a box with a message for its own). Below 900 px,
direct action buttons in `.actions`, `.form-actions` and `.property-actions`
stack at full width. Inside a scrolling table, keep the stack
within the visible column after page gutters, card borders and padding, and cell padding.
At phone widths every table stacks each record with its column labels and actions (`ui/table.css`).
The top bar keeps its own 44 px icon targets with 8 px between them.
In the work overview only the 44 px arrow square of a row is a target; the record values beside it are plain text, so
long task titles can wrap and be selected. The square of the open record is filled with forest.
Plain links (`a[href]` and `.link`) count as targets too. Leave at least 8 px between
targets along the axis that separates them. Measure each fragment of an inline link
against nearby controls, excluding the surrounding prose.

#### Form rhythm

The container owns the gap between its children. Use 6 px from a caption to its field,
8 px between closely related controls, `--form-row-gap` (16 px) between fields and
24 px between sections or cards. Nest related controls when they need a smaller gap.
Remove child spacing margins, including heading defaults, so they cannot add to the gap.
In a grid or flex container a child margin that faces a neighbour fails even when the sum
lands on the scale (a 16 px gap plus an 8 px margin is 24 px). The zero-specificity global
defaults (`* + .actions`, caption and heading margins) lose only to a class or an important
utility, so a root, section or card that owns a gap resets them with `[&>*]:!my-0`.

The browser audit (`rhythm`) measures the rendered distance between neighbouring visible
children in every layout container of `main` and of each dialog at 1280 and 360 px, not only
in forms: page roots, sections, cards, header rows, fieldsets and dialogs. It fails when a
distance is off the 6/8/16/24 px scale, when the distances of one axis (rows or columns)
of a container differ, and when a child margin adds to the gap of a grid or flex container.
Named exceptions, and no others:

- table internals (rows draw their own separators);
- control internals: the children of a button, link, summary, badge, select, text field,
  composite select or date field, the top bar and the navigation;
- bullet lists (`ul` with a visible marker) in block flow, whose items are text lines; a list
  with `list-style: none` is a stack of rows and is measured;
- free space that `justify-content: space-*` or `align-content: space-*` hands out;
- an auto margin: it exempts only the one gap it sits on (the other gaps of that row or
  column stay measured, and the auto margin itself is no spacing margin);
- inline-level children (text flow) and out-of-flow children (absolute, fixed);
- an item that spans several rows of a grid, which is a neighbour of none of them;
- a grid item narrower than its track (`max-width`, `justify-self`): the distance between
  the tracks counts, not the alignment slack between the boxes;
- the rendered `legend` of a fieldset, whose margin is 8 px: a legend heads a group, it is no caption of one field, and the
  `touching` check keeps 8 px between it and the label or control that follows.

A `display: contents` wrapper passes its children to the nearest box, so their distances and
margins count there. A sticky child is measured where the flow puts it, not where scrolling
has pinned it, and a `visibility: hidden` placeholder still takes its place. A notice puts
its icon and text 8 px apart. A save confirmation (`Notice` with `confirmation`) stands at its place in the form and
scrolls with the content: it sticks to no edge and so never covers content. It comes into view once when it appears (to
the nearest edge, so nothing moves when it is already in view), so a save far down a long page or list still shows it. The
focus that goes back to the button of the closed form or dialog then leaves the page where it is, until the next key press
or pointer press (`ui/focus-return.ts`); the button may be out of view. It carries its own „Schließen“ button
(`onClose`, an icon-only 44 × 44 px button, `ui/notice.tsx`), and it goes away on its own with the next
edit in a field outside it and with navigation to another page (the page and its state are replaced).
Every save confirmation of the master data pages is such a notice (household, meters, documents, data
protection, tenancy, ownership, person, property), so none stays without „Schließen“ and none stays
after the next edit. When closing it leaves the focus on `body`, the focus returns, without scrolling, to the
control the message came from: the last one used outside a dialog when the message appeared, so the controls the
keyboard passes on its way to „Schließen“ do not count; after a dialog or a confirmation, the control that opened it
(`ui/focus-return.ts`, which the dialog focus return reads too). Where that control is gone or disabled, as after a
form that closed itself on saving, the focus goes to the first control after the notice in its own card that stands
in no list or table (those act on one record each, which the reader did not choose); else to the page heading (the
first `h1` of `main`, `tabindex="-1"`, `ui/page-focus.ts`). The keyboard focus never falls to `body`.

Not measured, so a review has to look at them: a margin before the first or after the last
child of a wrapper, padding used as spacing, the inside of links and buttons, the margin
of a single child, and the legend gap (the check exempts a rendered `legend`; one 8 px rule for every fieldset,
including `.declaration-import-section`, which `touching` holds at its minimum; only a grouped search keeps the
6 px caption gap between its legend and its search field). The check is a guard with these limits, not a proof of the rhythm.

The header of a page or card with actions is one row for all screens (`headerRow` in
`lib/utils.ts`): the title on the left, the actions on the right, centred on one line, 16 px
apart, wrapping below the title on narrow screens. The property, person and unit detail pages
put their `h1` and their `.actions` group into this one row, and so do the card headers with one button
(„Zähler anlegen“, „+ Eigentum“, „+ Mietvertrag“). Below 900 px the `.actions` group or the lone button of a
header row is as wide as the cards below (`.header-row > :is(.actions, .btn, button:not([class]))
{ width: 100% }`), so the stacked buttons have their width; the `stretch` check of the browser audit fails a header group that is narrower
than its row there. A key/value `DataTable` (no `thead`, a
`th scope="row"` and one value cell per row) has, from 900 px, a label column of 28 rem, at most 45 % of the
table, on every page, so the longest label stands on one line beside a wide value; its
rows without a control show no hover, focus-within or press tint. A dialog title and
footer carry no margin, and a dialog without body content renders no empty body.

A stacked caption leaves 6 px to its own field border. In forms, fieldsets and other
stacks of captioned fields, use `--form-row-gap` (16 px) between rows, from a heading
to the first field and above an `.actions` group following a sibling. The zero-specificity
base supplies these defaults. Keep at least 8 px between consecutive visible blocks,
including paragraphs, captions of different fields and action groups.
In the main area, open disclosures leave at least 8 px after the summary and between content blocks.
Action groups wrap with 8 px gaps.
The synthetic „Zähler anlegen“ example shows the same 16 px gap
above the actions at [1280 px](docs/assets/design/foundation/meter-1280.png)
and [360 px](docs/assets/design/foundation/meter-360.png).

Cards use 20 px padding, 16 px below
900 px. Stacked cards (`.card.grid`) use one `minmax(0, 1fr)` column so wide tables
stay inside their wrappers and the CSV confirmation wraps within the card.
Panels and dialogs have square corners, a 1 px divider and no shadow.
Tailwind radii including `full` resolve to zero.

### Icons

Use Lucide icons with accessible names for icon-only actions. Button icons are 18 px
with an 8 px gap. The work search reserves 40 px for its leading icon at a 12 px inset.
A plain unclassed text link outside navigation and table cells is forest and underlined at rest; a link in a cell of a
list is forest, semibold and underlined on hover. A bold `.link` inside a sentence
(a hint that points to another page) is underlined at rest with `link underline` (`.link.underline`, 2 px offset); a plain `.link` is underlined only on hover.
The menu and close controls have 44 × 44 px targets.

### Interaction

Keyboard focus uses a solid 3 px forest outline at +3 px on text links and text actions without a box (`.link`,
`.link-button`, „Zurück zu den Umsätzen“). Every other button draws a current-colour outline at −3 px, inside its boundary,
the close button of a dialog included; so do text fields, textareas and select triggers. A filled button (primary,
destructive, the chosen calendar day, the square of the open record) draws it at −5 px: the ring is white on the fill, at
rest, hovered and pressed, and a 2 px rim of the fill stays around it. Flush with the edge the white ring would stand
beside the light page, where it cannot be seen, and the button would only look smaller. Navigation links
use inset focus. Inside `.dialog-body`, `.today-dossier` and `[data-scroll-region]`
the ring draws inside the boundary. The scrolling dialog body reserves 8 px of scroll padding at both block edges. Select triggers keep the same inset ring for pointer and programmatic focus. Calendar cells have their own inset ring.
Boxed actions fill with accent on hover and muted with a 1 px inset line when
pressed, the close button of a dialog included; the close button of a notice darkens its tint of the notice ink. Primary
and destructive fills darken. Rows and tiles that are one whole target (table rows, the figure tiles,
quick actions and filters of the work overview, the rows of „Meldungen“) fill their whole cell with accent
on hover and focus and with `--row-pressed` when pressed, so the two are told apart; an option of a select list takes
accent under the pointer and `--row-pressed` when pressed. A work row is no target: only its arrow square is, and the row
takes no hover. Hovering a text action underlines it.
Pressed navigation summaries use muted fill and an inset line. Hover uses accent.
Selected rows use accent. The active navigation link adds a 2 px forest bar.
Disabled shared buttons and fields stay opaque, with muted fill and ink, a divider
border and the not-allowed cursor. Native choices retain their existing handling.

The shared dialog remembers the focused control outside the dialog when it opens. If focus
has already fallen back to the document body, it remembers the most recent connected
control focused or pressed with a pointer outside any dialog. On dismissal or submission,
it returns focus to the remembered control when focus has fallen back to the document body.
If the control is gone, disabled or cannot take focus, the first `h1` in `main` receives
focus with `tabindex="-1"`, outside the normal Tab order and without scrolling the page.
The dialog respects a caller that cancels close autofocus or moves focus elsewhere and
forgets the remembered controls after closing; only the one it went back to is kept for a
confirmation that appears afterwards („Form rhythm“, the save confirmation).

The task list right after „Bearbeiten“ of the second task was opened with Enter and closed with Escape,
with synthetic data on the test database:

| State | Before, 1280 px | After, 1280 px | Before, 360 px | After, 360 px |
|---|---|---|---|---|
| Focus after closing | [View](docs/assets/design/dialog-focus/before-task-edit-closed-1280.png) | [View](docs/assets/design/dialog-focus/after-task-edit-closed-1280.png) | [View](docs/assets/design/dialog-focus/before-task-edit-closed-360.png) | [View](docs/assets/design/dialog-focus/after-task-edit-closed-360.png) |

## Layout

### Organization quota card

The dashboard shows a kit `Card` named “Kontingent” for the hosted free plan,
with a semantic `h2` and a responsive one/three-column definition list. It shows
“Speicher”, “Objekte” and “Einheiten” as usage / limit, with German number
formatting and MiB/GiB storage units, using the shared upload-cap formatter. At 90% or
above, a warning `Badge` says
“Fast ausgeschöpft” and the card says “Ihr Kontingent ist zu mindestens 90 %
belegt.” Errors show “Kontingent nicht verfügbar.” with retry; loading shows
“Kontingent wird geladen …”. The card waits for deployment metadata and requests
usage only in hosted mode. Selfhost renders no quota, loading or error card and
never requests the aggregate. Aggregate
usage is available to every authenticated member, independently of source grants.
The declaration-import failure `ORGANIZATION_AI_BUDGET_EXCEEDED` uses “Das
monatliche KI-Budget ist ausgeschöpft. Bitte wenden Sie sich an den Betreiber.” followed by
the sentence every import failure carries (see “Declaration import: consumption per stage and
failure explanations”).
Quota refusals carry a stable `detail.code` and German `detail.message`. The shared
API client reads the code for JSON and multipart refusals, exposes it on `ApiError`,
and preserves the German message in existing error surfaces.
Attachment upload errors with status 413 display the backend's German explanation,
including “Speicherkontingent erschöpft …”, while preserving the file and title.
Declaration, intake and attachment file checks, hints and validation messages read
the public metadata file cap. They and the quota card display MiB, or GiB from
1 GiB upwards, through `formatUploadLimit` in `frontend/src/lib/uploads.ts`: at
most two decimal places, trailing zeros dropped, German decimal comma and
thousands separator (`25 MiB`, `1,5 GiB`, `2 GiB`). Backend 413 upload refusals
and the storage refusal use the same format through `format_upload_limit`. The
fallback is 25 MiB while metadata is loading or unavailable.

### Organization export

The admin-only Users page starts with an “Organisationsdaten” kit card. Its muted
paragraph explains that only released data/originals are included, restricted
data may be missing, and the archive must be protected. Owner-administrators see
“Organisationsdaten exportieren” near the top of “Einstellungen”; the link opens
the Users page and focuses the “Organisationsdaten” heading. “Daten exportieren” is a
large outline button. It makes no request on mount, disables while preparing,
and reads “Export wird vorbereitet …” while busy. An adjacent status also announces preparation.
Server errors appear unchanged
in a German `role="alert"`; a creation that fails on the server reads
„Der Export konnte nicht erstellt werden. Bitte versuchen Sie es später erneut.
Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.
(Request-ID: …)“. Failure keeps the button available for retry and
starts no download. Changing the organization, account or role cancels an active
request. After passing `verwalino-organisation.tar.gz` to the browser's download
mechanism, the action reports “Das Archiv wurde zum Download an Ihren Browser
übergeben.” Text wraps at 360 px.
When the archive exceeds a limit of the import capacity of this installation, a `role="status"` box (bordered,
`bg-secondary/40`, `text-sm`, wrapping) sits under the button row after the download: „Dieses Archiv kann auf dieser
Installation nicht wieder importiert werden: Es überschreitet die Importgrenze (Archiv 36 MiB, Grenze 25 MiB). Es bleibt
gültig für eine Installation mit höherer Kapazität.“ Several limits read „Importgrenzen“ and are listed with „; “, each as
the name of what is counted, its figure and „Grenze“ (Archiv, Entpackt, Metadaten, Eingelesene Metadaten, Größtes
Original, Dateien, Datensätze, Größte Datenzeile); sizes use the upload-limit format (two decimals, `36 MiB`), counts the
German thousands point. The statement is read from the `X-Export-Importable` and `X-Export-Exceeded` headers of the export
response, replaces the previous one with each export, and is absent while the archive can be imported (no „everything OK“
text), after a failed export and before the first export.
The card loads the lightweight organization/lifecycle status to offer
“Daten importieren” to owner-administrators outside cooling-off. Its copy explains
that only an empty destination is accepted; the import request checks admission.
The labelled archive input preserves the file on refusal. German error copy stays
in the alert; raw entity names, source IDs and counts appear only in a collapsed
“Technische Details” disclosure with wrapping text. A successful import clears
the file field, disables the import controls for the rest of the visit, and
reports the processed archive row count in a bordered status block beneath the
import action.
Structured import refusal codes are read from `ApiError.code` and appear as
“Fehlercode: …” in that same disclosure, alongside any entity/source diagnostics.
An `IMPORT_INTEGRITY_REFUSAL` adds conditional guidance for restoring scopes
after a completed source erasure with the original administrator's sign-in
address, and explains that a self-host operator provisions the empty target.
The German alert text and selected archive remain available for retry.
“Organisation löschen” sits in a section of its own below export and import (a border
in the destructive tint, the heading “Organisation löschen” and one line saying that the
preview comes first and the seven-day revocation period starts only after confirmation), so
the destructive button never sits beside “Daten exportieren”; export and import stay
together above it. The button opens a scrollable kit dialog with retained entity
counts/deadlines, erasure categories, the German no-login/operator-retention
notice and a prominent fresh-export recommendation/button immediately before
confirmation. „Jetzt frischen Export erstellen“ shows export progress and its
outcome below that button inside the recommendation box, alongside the same
capacity statement when applicable. Exact
typed organization name enables the destructive confirmation.
Each retention line names what the number counts and until when: “Änderungsnachweise: 6
Datensätze, aufzubewahren bis 31.12.2034” (“1 Datensatz” for one). Entities without their
own label are summed into one line per deadline, “Weitere historische Nachweise: 7
Datensätze, aufzubewahren bis 31.12.2034”, so no two lines read alike. The anonymization
sentence follows the count: “Keine Person wird …”, “1 Person wird …”, “2 Personen werden …”.
During the seven-day cooling-off every signed-in page shows a wrapping status
banner with the earliest execution time (“frühestens ab”). Only the owner-admin sees the
sentence “Bis zur Durchführung können Sie die Löschung widerrufen.” and “Löschung
widerrufen”; every other role reads “Nur Inhaber/Admin kann die Löschung widerrufen.” and
gets no button. “Löschung widerrufen” opens a kit confirm dialog (“Die vorgemerkte Löschung
wird nicht durchgeführt. Ihre Organisation ist danach wieder bearbeitbar.”, “Abbrechen” and
“Löschung widerrufen” in the footer); a refusal shows `role="alert"` inside the open dialog.
After success the banner is replaced by a `role="status"` line “Die Löschung Ihrer
Organisation wurde widerrufen. Ihre Organisation ist wieder bearbeitbar.” with “Hinweis
schließen”. Cancellation remains possible until actual execution,
including when a due operator run has failed.
Import and new deletion actions are hidden during cooling-off. The export and
banner cancellation remain available. On the Objekte list “CSV-Stammdaten importieren”,
“Teilungserklärung importieren”, “+ Neues Objekt” and every “Bearbeiten” are disabled during
cooling-off and a muted line under the heading gives the reason (“Ihre Organisation ist während
der siebentägigen Widerrufsfrist schreibgeschützt.”, the words of the API refusal; the buttons
carry it as `aria-describedby`). Dialog/button text wraps at 360 px.
The deletion dialog stays within 90dvh with internal scrolling and a 16 px
horizontal gutter on phones. It disables CSS transitions so viewport changes
apply the height/width bounds immediately; resizing cannot temporarily move
the fresh-export control outside the viewport.

Settings and archive feedback with synthetic organizations on the test database.

| State | Before, 1280 px | After, 1280 px | Before, 360 px | After, 360 px |
|---|---|---|---|---|
| Settings entry | [View](docs/assets/design/organization-data-feedback/before-settings-1280.png) | [View](docs/assets/design/organization-data-feedback/after-settings-1280.png) | [View](docs/assets/design/organization-data-feedback/before-settings-360.png) | [View](docs/assets/design/organization-data-feedback/after-settings-360.png) |
| Card after a browser download | [View](docs/assets/design/organization-data-feedback/before-export-1280.png) | [View](docs/assets/design/organization-data-feedback/after-export-1280.png) | [View](docs/assets/design/organization-data-feedback/before-export-360.png) | [View](docs/assets/design/organization-data-feedback/after-export-360.png) |
| Successful restore | — | [View](docs/assets/design/organization-data-feedback/after-import-1280.png) | — | [View](docs/assets/design/organization-data-feedback/after-import-360.png) |

![Organization data controls on a narrow screen](docs/assets/design/organization-export-360.png)

![Organization data controls on desktop](docs/assets/design/organization-data-desktop.png)

Synthetic organization with three originals of 12 MiB (an archive of 36,02 MiB against the limit of 25 MiB), taken on the
shared test database. The „before“ captures are the same screens without the statement (before the export, and the state
every export had before #1332):

| Organisationsdaten and deletion preview | 1280 px | 360 px |
|---|---|---|
| Card, before the export | [View](docs/assets/design/organization-import-capacity/card-before-1280.png) | [View](docs/assets/design/organization-import-capacity/card-before-360.png) |
| Card, statement after the export | [View](docs/assets/design/organization-import-capacity/card-after-1280.png) | [View](docs/assets/design/organization-import-capacity/card-after-360.png) |
| Deletion preview, before the export | [View](docs/assets/design/organization-import-capacity/dialog-before-1280.png) | [View](docs/assets/design/organization-import-capacity/dialog-before-360.png) |
| Deletion preview, statement after „Jetzt frischen Export erstellen“ | [View](docs/assets/design/organization-import-capacity/dialog-after-1280.png) | [View](docs/assets/design/organization-import-capacity/dialog-after-360.png) |

![Deletion preview on desktop](docs/assets/design/organization-deletion-desktop.png)

![Deletion preview on a narrow screen](docs/assets/design/organization-deletion-360.png)

![Cooling-off banner on a narrow screen](docs/assets/design/organization-cooling-off-360.png)

![Import refusal with technical details on desktop](docs/assets/design/organization-import-error-desktop.png)

![Import refusal with technical details on a narrow screen](docs/assets/design/organization-import-error-360.png)

### App shell

Every signed-in route uses the same viewport grid. A 3 px forest edge sits above
a 59 px bar with the Verwalino wordmark, role tag, „Meldungen“, „Einstellungen“,
„Passwort ändern“ and „Abmelden“. Targets are at least 44 px with 4 px gaps.
The main scroll region spans the viewport. The desktop navigation row sits on the
muted panel from 900 px. Below that width a menu button opens a full-height drawer
of width `min(320px, 88vw)` with a 3 px forest edge and its own scrollable links.
The phone hides the role and action text while retaining accessible names and count.

The window itself never scrolls: the document is as high as the window, and only the main region moves. Every box that scrolls (`overflow:
auto` or `scroll`, in a stylesheet or as a class) is therefore positioned, normally `position: relative`. A visually hidden text (`.sr-only`:
the „Schließen“ of a notice, the hidden heading row of a stacked table, the carrier of a select) is absolutely positioned and scrolls with
its content only inside a positioned box; otherwise it stays far down the document and stretches it, and the page scrolls away into an
empty screen. `lib/scrollBoxes.test.ts` fails for a scrolling box without a position, and the save scenarios of
`test_save_lifecycle.py` measure the document while a confirmation is shown.

The drawer traps focus. Escape, its close control, the backdrop and route selection
dismiss it and restore toggle focus. Crossing the breakpoint closes the drawer
and transfers navigation focus to the visible toggle or active desktop link.
Other focused controls retain focus. The closing drawer is inert during its 200 ms slide.

First-run setup opens when `GET /api/setup` reports `required: true`; the backend
owns the deployment decision. Required setup takes precedence over login and
signup without requesting deployment metadata. In `hosted` mode it reports
`required: false` and `/setup` redirects to login. While setup status loads, the
existing "Lade…" state applies; if that check fails, login and signed-in pages stay available and setup
requires a later successful app load. This changes route availability without
adding visual elements.

### Public authentication

Public authentication screens align the wordmark and square card at the top
with the shared gutter, canvas, and 3 px forest edge. Below 900 px the wordmark
sits above the form and the supplementary product description is hidden.
Loading uses the same canvas, edge and wordmark with „Lade…“ in a status region.
Refused submissions retain the field values and focus the feedback message where
the page uses `PublicAuthMessage`.

Every public page (login, second factor, sign-up, setup, password recovery, invitation) is one `PublicAuthLayout`
(#1519). From 900 px the context column (420 px at most) and the card (516 px at most) sit at the two ends of one row,
24 px apart at least; below 900 px they stack with 16 px between them. Inside the card the header, the content and the form
are one grid with 16 px between the parts and 8 px between the heading and its description; a field is a
`public-auth-field` (caption, control, 6 px apart), and a hint under a field is a line of its own 8 px below it, outside
the caption group. A refusal or a receipt is a `Notice` (`PublicAuthMessage`: `tone="error"` is `role="alert"`, a success
is `role="status"`), which takes the focus when it appears; a page that reports a state of its own (the ended session on
the login) uses a `Notice` too, `live`, so that it is announced. The footer links sit in a row 16 px under the form; the footer button of the second factor
fills the row at 360 px. No public page draws its own message box, margin or hint. When the server cannot be reached, every public
page shows the same refusal („Der Server ist nicht erreichbar. …“) at its form, not the page's generic failure line.

### Hosted registration

`/signup` and `/signup/confirm` are standalone pages, gated by confirmed hosted
metadata. Selfhost and unavailable metadata redirect to login without submitting.
A mistyped confirmation password shows “Passwort nicht korrekt. Bitte versuchen Sie es erneut.”
and keeps the live token for another attempt (422). Invalid/expired/used links and
throttling return 403 and clear it; success clears it too.
Hosted login adds the text link “Konto erstellen”; selfhost login has no signup link.
Login and signup show "Lade…" while metadata loads; metadata errors leave login available.

Registration uses the shared public-auth card, a wrapping `h1` “Konto erstellen”,
labelled kit `Input` controls and one full-width large primary button. Fields are “Organisation”, “Name”,
“E-Mail”, “Passwort” and “Passwort wiederholen”; passwords explain the 12–128
character requirement. The honeypot is hidden from layout, assistive technology
and keyboard focus. Busy forms retain their inputs and disable their fieldset.
Errors use `role="alert"` and preserve inputs; password mismatch is explained
before submitting. “Zur Anmeldung” remains available.

Hosted registration shows two unticked required checkboxes below the password
fields, one for the “Nutzungsbedingungen” and one for the
“Auftragsverarbeitungsvertrag”. Each label links its document (new tab,
`rel="noreferrer"`) and names the served version: “Ich habe die
Nutzungsbedingungen (Version 2026-11-13) gelesen und akzeptiere diese.” and “Ich
habe den Auftragsverarbeitungsvertrag (Version 2026-11-13) gelesen und akzeptiere
diesen.” Versions and links come from the public metadata (`legal_documents`,
hosted mode only), never from code duplicated in the page. Submitting with an
unticked box keeps the inputs and shows that box's sentence in `role="alert"`
directly under it — “Bitte bestätigen Sie die aktuellen Nutzungsbedingungen.” at
the terms box, “Bitte bestätigen Sie den Auftragsverarbeitungsvertrag.” at the
AV-Vertrag box; the server refusal names the box through its structured `field`.
Nothing is posted until both are ticked. The resend receipt does not show the
boxes.

Settings shows a read-only “Rechtliches” card to OWNER_ADMIN listing each
accepted document — “Nutzungsbedingungen”, “Auftragsverarbeitungsvertrag” — with
version, confirmation time and administrator, e.g. “Nutzungsbedingungen —
Version 2026-11-13, bestätigt am 31.10.2026, 14:05 Uhr durch Sabine Beispiel”
(shared `formatDateTime`, administrators only). It
loads through `GET /api/organizations/legal-assents` and states “Diese Angaben
sind nur zur Ansicht.”

On acceptance the form is replaced by the server's generic `role="status"` receipt:
“Wenn die Adresse frei ist, haben wir eine E-Mail geschickt”. Passwords are cleared.
A muted note explains checking spam and names what the ten-minute interval applies to:
“Erneut senden” requests a new link at the earliest ten minutes after the last mail, and
a repeated registration of the same address sends no further mail in that time either
(one cooldown for both). The outlined button “Erneut senden” requests another link; it
shows the same conditional receipt without claiming delivery. Failure keeps the receipt
and offers retry.

Confirmation uses the same card and heading “E-Mail bestätigen”. It asks for the
chosen “Passwort” with `current-password` autocomplete and a large full-width
“E-Mail bestätigen” button. The query token is removed immediately; no request is
sent until explicit submit. The password proves that confirmation activates the
user’s own registration, including after resend. Busy state says “Bestätigung läuft …”;
duplicate submits and StrictMode never create a second POST. The token is saved in
tab-local `sessionStorage` before removing it from the URL, preserving reloads. It
is cleared after success or a 403, and retained for retryable errors. The password
never enters browser storage. Success reloads the dashboard from the session cookie. Failure shows the German server refusal with `role="alert"`
and “Zur Registrierung”. The HTML uses a no-referrer policy. Inputs and receipt
text must wrap without horizontal scrolling at 360 px.

### Password recovery

Login shows “Passwort vergessen?” only when public metadata confirms mail is
available, in either mode. `/passwort-vergessen` uses the same public-auth card and
labelled kit inputs as signup (`PasswordRecoveryCard` is a thin wrapper of `PublicAuthLayout`), with “E-Mail” and a honeypot hidden
from layout, keyboard and assistive technology. “Link anfordern” submits once;
busy state disables the fieldset and says “Anfrage läuft …”. The form becomes a
conditional `role="status"` receipt that does not claim an account exists or mail
was delivered. It explains the one-hour expiry and checking spam. Failed requests
preserve the address and show `role="alert"`. “Zur Anmeldung” stays available.

`/passwort-zuruecksetzen` uses the same card, with “Neues Passwort”, “Passwort
wiederholen”, a 12–128 character hint and “Passwort speichern”. Password mismatch
is explained before submitting. The query token moves to tab-local sessionStorage
and is removed from the URL; reloads keep it and no GET or effect submits it.
Success clears passwords and stored token, shows “Ihr Passwort wurde geändert.
Alle bisherigen Sitzungen wurden beendet.” and a “Zur Anmeldung” link that reloads
authentication state. There is no automatic login. A 403 clears the token; retryable
errors and policy 422 responses retain it. Password length is validated by the
backend in Unicode code points; “Das Passwort muss zwischen 12 und 128 Zeichen
lang sein.” appears in the alert without browser UTF-16 length constraints. A
malformed request address shows “Bitte geben Sie eine gültige E-Mail-Adresse ein.”
and preserves the entered address. Errors offer “Neuen Link anfordern”. Fields retain useful inputs,
use `new-password` autocomplete and remain labelled and usable at 360 px.

### Second factor (issue #208)

The login of an enrolled account continues inside the same public-auth card:
after the password the heading reads “Code aus der Authenticator-App”, with the
account address in the description, one numeric “6-stelliger Code” input
(`autocomplete="one-time-code"`) and the full-width primary “Anmelden”. “Authenticator-
App nicht zur Hand?” switches to a “Wiederherstellungscode” input under the heading
“Wiederherstellungscode eingeben”; “Zum Authenticator-Code” switches back. “Zurück zur
Anmeldung” (link in the card footer) returns to the password form with the address kept
and the password cleared. A wrong code or recovery code shows the same generic
“Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später
erneut.” alert as a wrong password. After a recovery-code sign-in the
card becomes “Angemeldet” with a `role="status"` receipt (“Angemeldet. Es verbleiben N
Wiederherstellungscodes.”, singular “Es verbleibt 1 Wiederherstellungscode.”) and the
full-width primary “Weiter”; the session is loaded, and the application opens, only
after “Weiter”, so the count is read first. A code from the authenticator app opens
the application at once.

Both second-step screens (code and recovery code) end with a muted note for an
account that lost its authenticator app and its recovery codes: “Weder
Authenticator-App noch Wiederherstellungscodes mehr? Bitten Sie eine Person mit
Admin-Rechten in Ihrer Organisation, den zweiten Faktor zurückzusetzen. Gibt es
niemanden, wenden Sie sich an den Betreiber dieser verwalino-Installation.” The
step is reached only after the password was accepted for an account that has a
factor, so the note tells nobody anything the sign-in did not already show; the
password form, its generic “Anmeldung fehlgeschlagen. …” alert and the lockout answer
carry no such text.

When a browser tab that held a session is refused on its next load (reload, new
probe after “Fertig” or “Weiter”) with a 401, the password form opens with a
`role="status"` notice above it (kit message box, no focus change, so the e-mail field
keeps the focus): “Ihre Sitzung wurde beendet, zum Beispiel weil Ihr Zugang
zurückgesetzt wurde oder die Sitzung abgelaufen ist. Bitte melden Sie sich erneut
an.” The tab remembers only that it held a session, as a flag in tab-local
`sessionStorage` (no role, no identity); the user's own “Abmelden” removes it, so a
visitor who never signed in, or who signed out, sees the plain form. Any other probe
failure shows no notice.

Settings gains a “Zweiter Faktor” card below the other cards, with the gap and
text size of its neighbours (`mt-6`, `p-5 sm:p-6`, `text-sm`): the status
(“eingerichtet”, with the admin-reset path named) or the enrolment flow. Enrolment
shows the QR code for the authenticator app beside the plain secret for manual
entry, printed in groups of four that break only between the groups, then a “Aktueller 6-stelliger Code” field (label and input in a `grid gap-2`,
blocks 20 px apart) and “Zweiten Faktor bestätigen”. Confirmation shows the
ten recovery codes once, in a two-column list (single column below 560 px),
with “Wiederherstellungscodes drucken” (`window.print()`; the action row hides
in print) and “Fertig”; the codes stay until “Fertig” is pressed.

In hosted mode an account without a factor sees only the wizard
`/zweiter-faktor`: the same public-auth card with the heading “Zweiten Faktor
einrichten”, explaining that the factor is prescribed. The app shell stays
unreachable until the enrolment is confirmed; the backend restricts the session
to the second-factor routes, so the wizard renders without shell data. `GET
/api/auth/session` reports the restriction, so a browser reload lands back on
the wizard; after “Fertig” the wizard reloads the session and opens the
application. The card footer carries “Abmelden”, the only other way out of the
wizard; it signs out to the sign-in at `/` (the address leaves `/zweiter-faktor`,
which exists only for a restricted session). The heading and description follow the
flow: “Zweiten Faktor einrichten” with the prescribed-factor description while the
factor is set up; “Wiederherstellungscodes” with a description of what a code is for
while the ten codes are shown, without “Abmelden” (signing out there would lose the
codes, which appear once); “Zweiter Faktor eingerichtet” from “Fertig” until the
application opens. In the settings card, “Fertig” shows the status line “Der zweite
Faktor ist eingerichtet.” until the status reloads, never the set-up intro again.

The user administration adds “Zweiten Faktor zurücksetzen” per row, opening a
kit confirm dialog that names the person and states that a factor the person had set up is
removed with its recovery codes and that the action is recorded in the audit log; the hosted offer
adds that the person sets up a new factor at the next sign-in and that the sessions end
immediately. The dialog promises nothing the account may not have: it can be without a factor. The dialog footer puts the
primary “Abbrechen” before the destructive “Zweiten Faktor zurücksetzen”, like every
destructive decision; a failure shows `role="alert"` inside the open dialog. After success the page shows a `role="status"`
line above the list (“Für … ist jetzt kein zweiter Faktor eingerichtet.”, in the hosted offer
followed by “Die Person richtet bei der nächsten Anmeldung einen ein.”). A deactivated user's
factor can be reset too: its dialog adds “Das Konto von … ist deaktiviert: Die Person kann sich
erst nach einer Reaktivierung wieder anmelden.” (hosted: “… wieder anmelden und den zweiten
Faktor dann neu einrichten.”) and the status line adds “Das Konto ist deaktiviert.” (hosted:
“Das Konto ist deaktiviert; die Person richtet nach einer Reaktivierung bei der nächsten
Anmeldung einen ein.”).

Synthetic captures on the test database (1280 px and 360 px) live in
[docs/assets/design/issue-208-second-factor/](docs/assets/design/issue-208-second-factor/).
Before and after captures of the next-step texts (sign-up receipt, recovery codes, sign-in
second step, ended session, reset dialog for a deactivated user, 1280 px and 360 px):
[docs/assets/design/auth-screen-texts/](docs/assets/design/auth-screen-texts/).

### Navigation groups

`GROUPS` in `components/navigation.ts` defines navigation for the row and drawer.
„Weitere Bereiche“ starts closed on desktop. Escape closes it and restores
summary focus. It is marked as active, like a link of the row, when the open page is one of its entries. In the drawer
the group containing the current secondary route opens.

Detail pages (`/objekte/:id`, `/mandate/:id`, ...) have no nav entry; the parent stays highlighted. „Meldungen“
(`/meldungen`) is the one top-level screen without an entry in `GROUPS`: its entry sits in the topbar, so that it is reachable
from every page at every width without opening a drawer.

| Group | Entries | Visible to |
|---|---|---|
| Übersicht | Heute, Aufgaben, Briefe, Fristenmonitor, Berichte, Mandate | all |
| Stammdaten | Bestand (opens `/objekte`), Personen | all |
| Kosten & Belege | Kostenpositionen, Belege, Posteingang, Klärungsfälle | all |
| Abrechnungen | Abrechnungen (opens `/abrechnungen`) | all |
| WEG | Sonderumlagen, Wirtschaftspläne, WEG-Abrechnungen, Vermögensberichte | all |
| Versammlungen | Versammlungen, Beschluss-Sammlung | all |
| Zahlungen | Bankkonten, Zahlungen, Mietkonto, Kautionen, Offene Posten, Mahnungen | all |
| Verwaltung | Benutzer | `OWNER_ADMIN` |
| Erweitert | Altquellen, Berechtigungen, Seitenauszüge | `OWNER_ADMIN` |
| Persönlich | Einstellungen | all |

Navigation entries are `NavItem`s in `GROUPS` in `components/navigation.ts` (label = German noun, one lucide icon);
their routes are in `App.tsx`. Add a new top-level screen's nav entry to `GROUPS`; detail pages keep their parent's entry.
`FileText` is reused for document entries; the permissions area uses `KeyRound`.

The desktop bar and drawer take their labels from `GROUPS`.
“Bestand” links to `/objekte`, where the page heading is “Objekte”.
“Abrechnungen” links to `/abrechnungen`. All roles see the seven links in
`PRIMARY_PATHS` in order, starting with Heute, Posteingang and Bestand, followed by
Zahlungen, Abrechnungen, Versammlungen and Briefe. “Weitere Bereiche” opens a panel
below its trigger with the remaining links grouped by area. The panel takes at most the height below the header, ends
8 px above the lower edge of the window and scrolls inside when its entries need more, so the header never moves.
Empty groups stay hidden.
Only `OWNER_ADMIN` sees the admin groups.

### Work overview

The work overview now shares its tokens, frame and control rules with every screen. It uses self-hosted
Source Sans 3, forest green `#234535`, a light canvas `#f9fbf8` and dossier surface
`#eff2ed`. At 900 px and wider the desktop navigation is horizontal. The list and
file share a top edge and divide the workspace about 72:28. Below 900 px, choosing
a row opens the file in place of the list with “Vorgangsakte” as its page heading.
It uses the compact dossier heading style on both layouts. The property or record
heading is an `h3` on desktop and an `h2` on the phone.
The browser’s Back button and “Zurück zur Arbeitsübersicht” return to the list
with the same filters, search text and row focus. Long labels can wrap. Hausgeld uses a stacked
`DataTable` on phones and spells out the month („März 2027“). Focus, hover and press
cover a complete metric link; a work row opens its file by the arrow square, which alone takes the hover, focus and
press marks, not by a click on the row. Phones leave out the
empty values of a row. The overview, queue and dossier own their
spacing. Cards sit 24 px apart, fields 16 px apart, related controls 8 px apart
and captions 6 px above their fields.

„Mietkennzahlen laden“ needs an accessible property, a valid month and year, a known
permission context and, where required, a valid Abrechnungskreis. The first request
starts with the button. Changing „Mietmonat“ after a result, during a request or after a failed
request clears the old figures and the error and requests the selected month. A late reply cannot replace
the newer figures. The task search and deadline counts use their own filters.

The shell and list use the same mobile media query `not all and (min-width: 900px)`,
derived from `TODAY_BAR_MIN_WIDTH` in `components/navigation.ts`, to select the
layout for both the controls and their CSS.
The frame uses a dark focus ring on the light Heute navigation links,
“Weitere Bereiche” and topbar buttons. Below the desktop breakpoint the menu
button opens the shared drawer. The brand is
smaller, the organization line wraps above the property filter, the four metrics
form two columns and the action bar stays at the bottom with a full-width button.

The worklist combines open tasks due through the next seven Berlin calendar days
and overdue or due entries from the deadline monitor. A property filter and “Meine
Aufgaben” use the existing task API filters. “Fristen” shows only deadlines and fetches no task pages.
The property filter keeps the organization-wide “Überfällige offene Posten” row
in the list and the metric strip. For a positive count the monitor returns one
`OVERDUE` entry. The list and header count it once as “Überfällig”.
Search checks titles, properties, units, assignees and available context, including
lease dates in the displayed German date format. Each search
batch reads up to five task pages of 50, with a continuation when more are available.
While the deadline monitor loads, an empty list says “Fristen werden geladen…”, never “nicht verfügbar”.
When deadline rows are pending or unavailable, the heading and group counts
indicate that they exclude deadlines. Failed task requests have their own message.

The task API returns no total and orders by creation, so the list is paged and a page
never claims to be the whole list. Deadlines are listed once, with the first task page,
and counted once; “Fristen” shows all of them. When all tasks fit on one page the heading
reads “N Vorgänge” and the groups “Überfällig · N” and “Fällig · N”. When more pages exist,
or a later page is shown, both say what they count: “50 Vorgänge auf dieser Seite · weitere
vorhanden”, “Überfällig · 3 auf dieser Seite”. After a failed task request they say
“N Vorgänge geladen”. While the first task page loads neither the heading nor the groups
carry a count (“Wird geladen …” shows), so the deadlines alone are never read as the
total. “Weitere Aufgaben” and “Vorherige Aufgaben” move between pages, so
an overdue task on a later page appears once that page is loaded.

The empty queue says “Keine fälligen Vorgänge vorhanden.”, “Keine passenden Vorgänge vorhanden.”
with a search or filter, or “Auf dieser Seite gibt es keine Treffer.” on a
paged result. In task views, “Alle Aufgaben” links to `/aufgaben` with a gap
after the message. The link has a 44 px tap target and can wrap to its own line.
The empty queue before ([360 px](docs/assets/design/work-overview/before-empty-360.png),
[1280 px](docs/assets/design/work-overview/before-empty-1280.png)) carried a reload
button; after ([360 px](docs/assets/design/work-overview/after-empty-360.png),
[1280 px](docs/assets/design/work-overview/after-empty-1280.png)) the message and
the link share one row. The current gap is 8 px.
Only a failed task load offers “Erneut laden”, inside the alert.
Retry moves focus to “Fällig”. Every completion attempt refreshes the list.
If completion fails, the alert stays visible even if the task disappears.

The work overview, `/aufgaben` and the bank transaction list show each paging
button only when its destination exists. The latter two use “Zurück” and
“Weiter”. The clicked button stays visible and disabled while its page loads.
After a failed load the next page is unknown, so the forward button disappears.
The previous page remains reachable if a later page fails or an action empties it.

On desktop the first row opens automatically, including its statement when applicable.
The dossier and `/aufgaben` show lease dates as “Vertrag ab 01.01.2025” and name the
unit once. For a mixed property, a task linked to a lease has no Hausgeld section.
For other unit tasks, a selected matching WEG scope must cover the whole property or
explicitly include the unit before the statement can be read. Pending membership
shows “Hausgeld wird geladen…”. A failed membership request shows “Hausgeld derzeit
nicht verfügbar. Die Zugehörigkeit der Einheit zum WEG-Abrechnungskreis konnte nicht
geprüft werden. Laden Sie die Seite erneut.” A known nonmember has no Hausgeld section.
In an organization that requires no accounting scope, the unscoped statement can be read
without a selected scope.
For WEG units the statement for the current finalized plan supplies monthly Hausgeld
advances (“Soll”, “Gezahlt”, “Offen”). “Saldo der Einheit (inkl. Sonderzahlungen)” shows the
statement’s `balance` for the period. Positive balances are amounts owed by the unit and read “Rückstand 500,00 €”,
negative balances read “Guthaben 500,00 €” and zero reads “0,00 €” (the word carries the sign, as for the result of a
statement; `formatBalance` in `lib/format.ts`). In the monthly rows the column “Offen” keeps the plain amount while a month is
owed (its heading names the direction) and reads “Guthaben 200,00 €” for an overpaid month; “Soll” and “Gezahlt” are plain
amounts. Scoped reads require the
selected WEG accounting scope for that property. Missing or ambiguous plans, failed
reads and unavailable inputs use explicit messages. While the deadline context loads,
after a scope change and after a retry, the section says “Hausgeld wird geladen…”. A
failed context request shows “Hausgeld nicht verfügbar. Der Fristenkontext konnte nicht
geladen werden.” with “Hausgeld erneut laden”. Once the context is known, pure WEG and
mixed-property unit tasks show “Hausgeld derzeit nicht verfügbar. Prüfen Sie den
WEG-Abrechnungskreis …” if a required scope is missing or the selected scope does not match.
When the property list failed, a unit task’s file says “Ob für diese Einheit Hausgeld
gilt, ist unbekannt: Die Objektliste konnte nicht geladen werden.” Without a record the
file says “Kein Vorgang zum Anzeigen.”, or “Kein Vorgang zum Anzeigen: Die Aufgaben
konnten nicht geladen werden.” after a failed task request; it never asks to select
from an empty list.

The bottom action completes the selected task for writers, opens the task list for
readers, or opens the deadline monitor for a deadline. For writers the sentence beside
the button reads “Die Aufgabe „<title>“ wird als erledigt markiert.” and the button’s
accessible name is “Erledigen: <title>” (its `aria-label`; the visible text stays “Erledigen”),
so the target is named although the first row is selected on a desktop without a click.

| Synthetic browser capture | 1440 × 900 | 360 px |
| --- | --- | --- |
| Before | [Overview](docs/assets/design/work-overview/before-1440.png) | [Overview](docs/assets/design/work-overview/before-360.png) |
| After | [Overview](docs/assets/design/work-overview/after-1440.png) | [Overview](docs/assets/design/work-overview/after-360.png) · [Dossier](docs/assets/design/work-overview/akte-360.png) |

### Payments, bank accounts and reminders (#1515)

The lists on „Zahlungen“, „Bankkonten“, „Umsätze“, „Mietkonto“, „Offene Posten“ and
„Mahnungen“, the import and SEPA previews and the reminder run use `DataTable`.
At 360 px each value appears under its column heading. A detail table pairs a row
header with its value. The account list groups its links and editing controls in
one `.actions` cell and names the Abrechnungskreis under its property in the column „Objekt und Abrechnungskreis“. IBANs are
grouped in fours; from 1280 px the IBAN column of the account list and of the import preview asks for the printed width (a
`<col>` width), so an IBAN stands on one line while the words of the other columns leave that room and wraps between its groups
otherwise; no table leaves its card. From 1280 px the buttons of an account form one column, each on one line. The statement page of
an account shows only its head until the account is loaded; an ended account offers no import and says „Dieses Bankkonto ist
beendet. Neue Umsätze können nicht importiert werden.“
Amounts in a table column are right-aligned under a right-aligned heading (`numeric`) and
never break between the number and „€“ (a cell with an amount and a direction word, „Guthaben 600,00 €“, is an amount cell too); the audit check `amounts` keeps it and
fails on the old form with the word in brackets after the amount („-600,00 € (Guthaben)“), the check `direction` on a minus beside a direction word. Property
searches keep the server's German order by name and ID.

Free text never widens a table, a card or the page, whatever its length, and an ordinary word is never taken apart.
A counterparty, purpose, reference, bank, account, scope, tenant, property or unit in a cell of
the payment, reminder and bank lists, the import and SEPA previews, the reminder run and the detail tables
goes through `BreakableText`: „Mietkautionskonto“, „Schwarzenberger“ or „Wohngebäudeversicherungsprämie“ (30
characters) stay whole, and only an unbreakable string of more than 30 characters (a mandate reference of 35
capitals, a file name, a pasted ID) wraps inside its column. No column carries a width cap for text. A column then is as wide as its longest word, and the wider tables do not hold such words in the
883 px of a card at 1024 px (the queue of transactions has 638 px beside its „Umsatzakte“): the lists of payments, reminders, bank accounts and transactions, the import preview and the reminder run
(`<DataTable wide="xl">`) stack below 1280 px instead of 1024 px (`ui/table-xl.css`); the SEPA preview stays
side by side. From 1280 px the payments and the reminders hold a word of up to 24
characters in each name column. The design walk keeps „Hausgeldkonto“ and „Mietkautionskonto“ whole beside such rows.
Detail tables, key/value
lists and the dossier of a transaction wrap anywhere; headings and paragraphs of the
reminder pages and the bank review head do too. The grids of the SEPA panel
have one `grid-cols-1` column, its bank and tenant choices may shrink and its free text goes through `BreakableText`. The buttons of a mandate read
„Historie speichern“ and „Mandat widerrufen“: its reference has up to 35 characters and stands in the summary
line above, so the buttons carry it in their accessible name („Mandat widerrufen WWWW…“), not in the visible
label that would run off a phone. The design walk registers a mandate whose reference is 35 W, loads the panel
and opens the preview. The „Umsätze“ page is one column as wide
as the main area (`grid-template-columns: minmax(0, 1fr)`), so the table, its queue and the
„Umsatzakte“ divide that width and the dossier never lies over a row. The design walk of
group P2 uses names, labels, a note, a file name and a receipt of 70 characters without a
space (50 for a unit number, the column's limit), each name ending in an ordinary long word („Schwarzenberger“,
„Mietkautionskonto“, „Wohngebäudeversicherungsprämie“), and a receipt of ordinary long words only, at 1280, 1024
and 360 px; `tablefit` and `bounds` fail when one of them widens a table or the page, `words` fails when a word
of up to 30 characters breaks inside the word anywhere on the page, and `reach` fails when the
centre of a row action is not hit by the action itself.

The page owns 24 px between sections. Forms and cards own 16 px between fields,
with 6 px from caption to field and 8 px between related controls. „Listensaldo“
and its explanation form one group. The reminder run separates the preview,
selection controls and table. Its confirmation puts „Mahnentwürfe anlegen“ first.
Booking, reversing, releasing or discarding a payment and issuing or discarding a
reminder use the app confirmation dialog. „Entwurf verwerfen“ returns to the payment list, which says
„Der Zahlungsentwurf wurde verworfen und aus den Entwürfen entfernt.“ in a closable success notice. A booked payment explains the GoBD
restriction in a warning notice. Save notices with „Schließen“ clear on the next edit.
The line under a heading's title („Offene Posten“: property, unit and contract date) is
a line of its own 8 px under the title; the audit check `headings` keeps it. The notice
of a draft „Rücklagenentnahme“ without evidence stands above the action row. A failed
list or lookup shows the server's sentence in the error notice with the one retry button
„Erneut laden“ (`ListState`), without a prefix of its own.

The „Abrechnungskreis“ choice of a filter or form row stands in a row of its own
(`form-full-width`; `empty:hidden` where the choice waits for an Objekt, so an empty row adds no gap),
so no short field sits beside its search field and choice; „Zeitraum
von“ and „Zeitraum bis“ share the next row, and on „Mietkonto“ „Fällig am“ shares the row
with „Abrufen“. The open SEPA panel is a card with 16 px between its parts and 24 px from
the filter row.

A period reads „März 2027“, or just the year when no month is assigned. Every month
field is a `MonthSelect` and stands before its year: the bank split, the optional „Periode
Monat“ of a new payment („Ohne Monat“ first) and „Monat“ of a payment draft (the update
ignores a blank month, so a month that is set offers no empty choice), and „Monat *“ of
the SEPA export, which starts with „Bitte ausdrücklich wählen“. A rejected rent-account query appears beside
„Abrechnungskreis“. An „Abrechnungskreis“ choice that offers nothing says where scopes
are created and which right it needs (`explainNone` of `AccountingScopeSelector`). The
payment form keeps its inputs and displays a submission refusal inside the form. A refusal of the SEPA export comes into view (`scroll-mt-2`), because the button that caused it lies far below it. A year takes a whole number in a range with the step 1, like „Baujahr“ (the shared refusal names the range): „Periode Jahr“ of a payment and the bank split, „Jahr“ of a payment draft and of the SEPA export. The empty text of a list says what is empty: the ledger of „Mietkonto“ lists every item of the period, so it reads „Keine Posten in diesem Zeitraum vorhanden.“, while „Offene Posten“ reads „Keine offenen Posten vorhanden.“. Amount
feedback sits at „Betrag“: a payment takes a positive amount (the database holds
`amount > 0`, the direction carries the sign), so „0“, „0,00“ and „-5“ are refused at the
field before anything is sent with „Betrag: Bitte einen positiven Betrag wie 1.234,56 mit
höchstens zwei Nachkommastellen eingeben.“ (`positive` of `amountReader`).

### Bank transaction review (#1402)

The account-specific Umsatzliste uses the Heute shell, Source Sans 3, colors,
spacing and selected dossier layout. At 900 px and wider the list and the
“Umsatzakte” share the workspace; the first transaction is selected until another
row's “Umsatz prüfen” arrow is chosen. Each row lists the booking date,
counterparty, purpose, signed amount and status. The selected file additionally
shows the account, direction, value date and counterparty IBAN. On the phone the
rows stack their contents and selecting one opens the file in place of the list.
“Zurück zu den Umsätzen” and browser Back restore the filter, page, scroll
position and row focus. Reloading an open phone file returns to the list. The
selection uses the same breakpoint as Heute.

An open transaction shows “Vorgeschlagene Zuordnung”, its actual suggested
lines and any unallocated amount. With no suggestion or multiple suggestions,
the file says that the transaction can remain open. A booked or otherwise assigned
transaction instead shows “Zuordnung gespeichert” and a link to the account's
payments, or identifies the assignment to an existing cost. Ignored transactions have no booking
actions. The writer's action area names the consequence of accepting a proposal,
opening the split editor or ignoring a transaction. A direct action in flight
shows “Bitte warten…” in the file. A refused direct action shows its error next to
the file's actions while that transaction's file is open, and otherwise in a page
alert that names the transaction by date, amount and purpose; selecting the
transaction again clears it. Readers can inspect the file;
missing account context disables the actions and shows the load or error state.

The split dialog retains the account, booking date, sign and counterparty.
The full selected tenancy label wraps below its shared select, and the actual
remaining amount is shown before the booking action. A rejected split keeps
typed rows; “Abbrechen” returns to the selected open transaction without a
write. The booking action explains whether it books payments, assigns the
existing cost or takes a reserve withdrawal as a draft. After success the
confirmation identifies the transaction and links the returned payment amounts
with their recorded state. Focus moves to the confirmation at every width. The
list reloads under the same account and filter.

The captures use synthetic Sparkasse data on the test database at 1440 × 900 and 360 × 780,
except the split captures at 1440 × 1500 and 360 × 2440. The split captures show the dialog on
“Miete April” after a refused booking of 650,01 € and 150,00 € with the refusal message, the amount
650,01 € and “Restbetrag: -0,01 €” in the frame; a 360 px dialog is 2193 px tall, so the viewport
is raised until the dialog fits. The receipt captures show the confirmation after booking
650,00 € and 150,00 €. The split-dialog, status-filter, cost-assignment
and reserve payout captures linked below show the same dialogs on this page.

| Synthetic browser capture | 1440 × 900 | 360 px |
| --- | --- | --- |
| Before (list as on `main`) | [List](docs/assets/design/bank-transaction-review/before-1440.png) | [List](docs/assets/design/bank-transaction-review/before-360.png) |
| After | [List and file](docs/assets/design/bank-transaction-review/after-1440.png) | [List](docs/assets/design/bank-transaction-review/after-360.png) · [File](docs/assets/design/bank-transaction-review/akte-360.png) |
| Refused split | [Dialog](docs/assets/design/bank-transaction-review/split-1440.png) | [Dialog](docs/assets/design/bank-transaction-review/split-360.png) |
| Booked | [Receipt](docs/assets/design/bank-transaction-review/receipt-1440.png) | [Receipt](docs/assets/design/bank-transaction-review/receipt-360.png) |

### Reviewing a multi-document scan (#1404)

„Posteingang“, „Dokumentenstapel“ and „Belege und Vorschläge“ use the Heute shell, Source Sans 3 and its mobile
navigation. Follow „Stapel öffnen“ and „Belege und Vorschläge ansehen“ to carry the file number
and name into the review. „Zum Dokumentenstapel“ returns focus to that file. Direct source links can lack batch
context and offer „Zum Posteingang“. „Beleg auswählen“ identifies a document by number and original page range.

From 1024 px „Originalseiten“ sits beside the boundary selection. Below that width the sections stack and
„Originalseiten ansehen“ temporarily hides the selection. At either width this button moves focus to the
„Originalseiten“ heading and hides itself until the reviewer returns. From 1024 px the selection stays visible.
The numbered list marks the selected document’s pages. It renders no page images.
With export permission, „Original zur Prüfung öffnen“ downloads the original file. „Zurück zur Aufteilung“
returns focus to „Originalseiten ansehen“. Long filenames wrap within the card and amounts stay on one line.

Browser history keeps the selected document, draft boundaries, base version and reason for the same source,
user, organization and role across reload. A reload always requires a fresh acknowledgement. An unanswered
save preserves the draft. A changed base version requires an explicit reset before saving.

„Seiten 3–4: fehlen“ and „Seiten 1–2: mehrfach enthalten“ group adjacent coverage problems. Saving requires
exact coverage, a reason and acknowledgement. „Aufteilung abbrechen“ restores the saved selection. Below the
checkboxes, a complete draft lists each selected range or the entire XML document and identifies excluded candidates.
Only originals with more than one known page show the provider notice above the grid and the sentence about possible
extraction after saving below the checkboxes, before the list.
„Vorgeschlagener Abrechnungskreis“ labels the proposed destination. A confirmed receipt lists „Bestätigte Kosten“
and links to the retained document under „Übernommene Zuordnung“.

The captures use synthetic data on the test database: property „Musterhaus“ and the four-page scan
`eingang-vier-seiten.pdf` (pages 1–2 an insurance invoice, pages 3–4 a water bill) handed in as one batch, with the
ranges „Seiten 1–2“ and „Seiten 3–4“ created beside „Seiten 1–4“. The viewport is 1440 px or 360 px wide and as
tall as the page, 1024 px for the two-column breakpoint. „Before“ is `main`, which has the earlier shell, against the
same data while the batch waits for its division. The after captures were taken once pages 1–2 and 3–4 were saved
as „Version 1“, so they show a new draft below the saved version. The source captures show the sentence („Ein Original
mit mehreren Seiten wird erst an einen KI-Anbieter übermittelt, wenn Sie die Aufteilung gespeichert haben …“) above
the boundary selection and, below the selection, the draft ranges and exclusions („Beleg 1 (Seiten 1–4) wird nicht
ausgewertet.“, „Beleg 2 umfasst die Seiten 1–2.“, „Beleg 3 umfasst die Seiten 3–4.“). The source and saved captures
still include the earlier second sentence about evaluating each document separately. The refusal captures tick only
„Seiten 1–2“ with a reason and the acknowledgement: „Seiten 3–4: fehlen“ is named in one line and „Aufteilung
speichern“ stays disabled. The return captures show the focus ring on „Originalseiten ansehen“ after a keyboard return
from „Zurück zur Aufteilung“, with „Beleg 3“ selected and that refused draft unchanged. The saved captures show
„Aufteilung als Version 2 gespeichert.“ for pages 1–2 and 3–4 over version 1, with „Beleg 1“ selected; the 360 px
capture is the same page resized after the save. The source and saved captures still show the sentence
„Jeder Beleg wird dabei nur mit seinen eigenen Seiten ausgewertet.“, which the page no longer prints.

| Synthetic browser capture | 1440 px | 360 px |
| --- | --- | --- |
| Before, „Posteingang“ with the batch | [Inbox](docs/assets/design/inbox-page-split/before-inbox-1440.png) | [Inbox](docs/assets/design/inbox-page-split/before-inbox-360.png) |
| After | [Inbox](docs/assets/design/inbox-page-split/after-inbox-1440.png) | [Inbox](docs/assets/design/inbox-page-split/after-inbox-360.png) |
| Before, „Dokumentenstapel“ | [Batch](docs/assets/design/inbox-page-split/before-batch-1440.png) | [Batch](docs/assets/design/inbox-page-split/before-batch-360.png) |
| After | [Batch](docs/assets/design/inbox-page-split/after-batch-1440.png) | [Batch](docs/assets/design/inbox-page-split/after-batch-360.png) |
| Before, „Belege und Vorschläge“ | [Source](docs/assets/design/inbox-page-split/before-source-1440.png) | [Source](docs/assets/design/inbox-page-split/before-source-360.png) |
| After | [Source](docs/assets/design/inbox-page-split/after-source-1440.png) · [at 1024 px](docs/assets/design/inbox-page-split/after-source-1024.png) | [Source](docs/assets/design/inbox-page-split/after-source-360.png) |
| Refused split | [Refusal](docs/assets/design/inbox-page-split/after-refusal-1440.png) | [Refusal](docs/assets/design/inbox-page-split/after-refusal-360.png) |
| Back from the original | [Return](docs/assets/design/inbox-page-split/after-return-1440.png) | [Return](docs/assets/design/inbox-page-split/after-return-360.png) |
| Saved split | [Saved](docs/assets/design/inbox-page-split/after-saved-1440.png) | [Saved](docs/assets/design/inbox-page-split/after-saved-360.png) |

### From open rent items to a reminder draft (#1403)

Under its heading „Offene Posten“ says in one muted line that it lists items of tenancies only, not the owners'
Hausgeld, and links to „Mietkonto“ and its view „Einheit (Hausgeld)“. The owner form of a reminder offers only
finalized Wirtschaftspläne under „Wirtschaftsplan“, as „Mietkonto“ does.

„Offene Posten“, „Mietkonto“, „Mahnungen“ and the notice detail use the
Heute shell and Source Sans 3. The form grids use two columns from 1024 px
and one below it. Controls have a minimum height of 44 px.
Each lease groups its tenant, property, unit and contract dates with the
„Zeitraumsaldo“ for the chosen period. The balance can include future rent.
„Zum Mietkonto“ opens the tenancy for inspection, including for readers.
For a positive balance, „Mahnentwurf vorbereiten“ opens the tenant form
with the selected lease, tenant, period and accounting scope. The source
balance describes the list selection. The „Stichtag“ controls which amounts
are overdue. „Entwurf anlegen“ opens the saved draft, where „Hauptforderung
(Rückstand)“ and „Verzugszinsen“ show the calculated amounts separately.
„Mahnung ausgeben“ is a separate action from saving the draft or sending mail.

When the form opens from the list, Browser Back and „Abbrechen“ restore
the last loaded filters and focus the originating action. The saved draft
offers „Zurück zu den offenen Posten“ on the same history entry, including
after reload, only if the submitted tenant, lease, period and accounting
scope still match the list selection. When „+ Neue Mahnung“ opens the form,
„Abbrechen“ returns focus to that button.
„Auswahl beim Anlegen“ identifies the submitted lease, period and optional
cutoff for the matching tenant draft. The selection comes from browser
history for the current user, role and organization. The detail resolves
the property, unit and scope labels again. Direct links without this history
show only the notice data. The API supplies amounts and status in both cases.
For scoped drafts the page checks approval for „Mahnung ausgeben“ and
preparation for „Entwurf verwerfen“ separately. Readers see neither action.

The captures use synthetic data on the test database: property „Musterhaus“
with the accounting scope „Mietkreis Musterhaus“, the tenants Anna Beispiel
(rent 900,00 €, April paid 800,00 €) and Anne Beispiel in another unit (rent
700,00 €, April paid 650,00 €), the list filtered to April 2026, Stichtag
01.11.2026 and automatic default interest on. The viewport is 1440 px or
360 px wide and as tall as the page, 1024 px for the breakpoint. „Before“ is
`main`, which has the earlier shell, against the same data; the table below
its form lists the drafts that the capture runs discarded as „Verworfen“. The
return captures show the focus ring on „Mahnentwurf vorbereiten“ after a
keyboard return: 1440 px after „Abbrechen“ in the form, 360 px after
„Zurück zu den offenen Posten“ in the saved draft.

| Synthetic browser capture | 1440 px | 360 px |
| --- | --- | --- |
| Before, „Offene Posten“ filtered to April 2026 | [List](docs/assets/design/dunning-open-item/before-list-1440.png) | [List](docs/assets/design/dunning-open-item/before-list-360.png) |
| After | [List](docs/assets/design/dunning-open-item/after-list-1440.png) | [List](docs/assets/design/dunning-open-item/after-list-360.png) |
| Before, form from „Mahnung erstellen“ | [Form](docs/assets/design/dunning-open-item/before-form-1440.png) | [Form](docs/assets/design/dunning-open-item/before-form-360.png) |
| After, form from „Mahnentwurf vorbereiten“ | [Form](docs/assets/design/dunning-open-item/after-form-1440.png) · [at 1024 px](docs/assets/design/dunning-open-item/after-form-1024.png) | [Form](docs/assets/design/dunning-open-item/after-form-360.png) |
| Before, saved draft | [Draft](docs/assets/design/dunning-open-item/before-draft-1440.png) | [Draft](docs/assets/design/dunning-open-item/before-draft-360.png) |
| After, saved draft (100,00 € and 3,66 €) | [Draft](docs/assets/design/dunning-open-item/after-draft-1440.png) | [Draft](docs/assets/design/dunning-open-item/after-draft-360.png) |
| After, return to the filtered list | [List](docs/assets/design/dunning-open-item/after-return-1440.png) | [List](docs/assets/design/dunning-open-item/after-return-360.png) |

### Reviewing a tenant statement (#1405)

„Abrechnungen“ and „Betriebskostenabrechnung“ use the Heute shell, Source Sans 3
and mobile navigation. The form has two columns from 1024 px and one below.
At 360 px each table record stacks with its labels. Names and document numbers
wrap at spaces when possible and within a long unbroken value when necessary,
including linked property names, filenames and checkbox labels. Amounts and individual button words stay intact. Controls have a minimum height
of 44 px, including the compact status and property filters at desktop widths
([before](docs/assets/design/settlement-draft-review/before-filters-1440.png) and
[after](docs/assets/design/settlement-draft-review/after-filters-1440.png) at 1440 px).

The „Abrechnungskontext“ groups „Mieter“, „Objekt“, „Einheit“, „Mietverhältnis“
and „Abrechnungszeitraum“ on the creation form and the statement. At desktop
widths, each label aligns with the first line of its value. The rows are 16 px apart. The „Objekt“ link keeps a
44 px target (a `::after` area) without making its row taller than the others: the area reaches into the gap
between the rows and never into a neighbouring row, so a click on „Mieter“ or „Einheit“ opens nothing.
The result row of a statement and of its preview is labelled by its direction,
„Nachzahlung“ or „Guthaben“, and „Ergebnis“ at zero, and shows the amount without a sign
(„Guthaben 144,60 €“). The „Ergebnis“ column of the list reads the same way in one cell, right-aligned and on one line
(„Guthaben 144,60 €“, „Nachzahlung 144,60 €“, „0,00 €“ at zero, „—“ without a result). The „Zusammenfassung“ of the calculated
statement applies the rule per row (#1401, 2026-12-25): the result row is labelled by the same word as the „Übersicht“ („Guthaben“ /
„Nachzahlung“ / „Ergebnis“) and shows the unsigned amount; a subtotal „… abzüglich Vorauszahlungen“ is a part of the result and shows
word and unsigned amount in its cell („Nachzahlung 120,00 €“, „Guthaben 30,00 €“, zero „0,00 €“); the advance payments are plain
amounts and keep their sign, like the costs, the shares and the „Differenz“ and „Saldo“ of the reports (income less expenses),
which carry no direction. A figure whose label already names its direction gets no second word. A lease reads
„ab 01.01.2020 bis 30.09.2025“ or „ab 01.01.2020 (laufend)“. Missing labels
use „—“. The selected billing dates can cover only part of the lease.
„Anlegen“ opens the saved „Entwurf“. „Vorschau (nicht gespeichert)“ is separate
from „Gespeicherte Berechnung“. An empty draft reads „Noch keine Berechnung gespeichert.“
„Abrechnungsergebnis“ identifies the final result. Mobile rows reuse the column labels
„Zeitraum“, „Objekt“, „Mietvertrag“, „Typ“, „Ergebnis“, „Status“, „Kostenart“,
„Gesamtkosten“, „Umlageschlüssel“, „Anteilsbasis“, „Zeitanteil“ and „Mieteranteil“.
List rows include „Aktion“. The type reads „Betriebskostenabrechnung“. The internal heating table stacks „Einheit / Zeitraum“,
„Grundmenge“, „Verbrauch“ (when recorded) and „Quelle / Hinweis“; an absent
source hint uses „—“. Mobile labels and values use Source Sans 3. The lease select lists only leases of the chosen
property and clears its selection on a property change.
Mail history uses „Person“, „E-Mail“, „Status“, „Vorbereitet am“, „Abgeschlossen am“
and „Versand-PDF“. A missing recipient name appears as „—“ in the statement.

„Kostenposition und Beleg ansehen“ moves focus to „Kostenposition und Beleg“
within the statement. „Gesamtkosten der Abrechnung“, „Zeitanteil“ and
„Mieteranteil“ describe the calculation. „Bruttobetrag der Kostenposition“,
„Leistungszeitraum“ and, when available, „Belegnummer“ describe its source.
While loading, show „Lade Kostenposition und Belege…“. A failed request shows
„Kostenposition und Belege konnten nicht geladen werden.“ Under „Verknüpfte Belege“,
show the filename or „Beleg“, „Version“ and its number, or „Keine Belege verknüpft.“
Document links and „Kostenposition öffnen (neuer Tab)“ open separately.
„Zurück zur Kostenaufstellung“ closes the evidence and focuses the originating
button. A new calculation closes the evidence and focuses „Kostenaufstellung“
of the new result, with the saved-result heading as fallback while no costs
exist. Focus uses a solid 3 px outline in the `ring` token with a +3 px offset.
The evidence heading and
its originating button have clearance above and below for the focus outline.
Deletion confirmations, notices and structured inputs use the same unit
label as the context. No return information is written to history or session storage.

A muted line under „Aus Zahlungen ableiten“ explains what the button does. On
`/berichte` the account setup and the confirmation of the DATEV export appear only after „DATEV-Quellen laden“ has answered. The letter
editor opens under „Briefauswahl“, takes the focus and gives it back when it closes. The dialog „Aufgabe bearbeiten“ says
„Änderungen gelten erst nach dem Speichern.“ and keeps its buttons in the `DialogFooter`. The „Fristenmonitor“ cites the law in the
German form („§ 556 Abs. 3 BGB“).

Free text on the work pages (overview, statements, reports, deadlines, tasks, messages, letters) goes through `BreakableText`
(`ui/BreakableText.tsx`, the rule of „Recurring composites“ below) wherever it is shown: the property, lease, tenant and unit of a statement,
the cost label, category and note, the heating row („Einheit / Zeitraum“, „Quelle / Hinweis“), the statements of a correction group,
the Anlage V label and note, the category of the expenses, the reference and the note of a deadline, the recipient and subject of a
letter and the saved template, the title and subject of a message, the title, note and context of a task (the property in the sentence of a
fixed context included), the property in the heading of a year overview and above the key figures, and the property, title, unit,
assignee, note and deadline of a row and the dossier of the work overview. A heading hyphenates (`hyphens: auto`) only where the browser
has a dictionary (Chromium on Linux has none, one on macOS has), so a name in a heading never relies on it; the P4 walk switches
hyphenation off to see what a browser without one sees. None of these cells, rows or cards has a wrap rule or a width
cap of its own, so a word keeps its column however long the text of the other columns is, and a long string wraps inside its column (the
title and the assignee column of the overview rows never get less than their longest word, the property gives way first; the
header and every row of the list are subgrids of one grid (`.today-list`, from 900 px), so a column starts at the same x under its
header and in every row and the longest word of one row widens it for all; the direction word of a Hausgeld amount never breaks
inside the word). A caption of a stacked table takes the full
width of the table (`display: block`), never the width of its longest word. Amounts and dates are no free text and keep one line
(`numeric`, `time`). `features/design/p4.feature` measures the pages with an 80-character tenant, a 95-character property, a
50-character unit number and an 80-character location, a 90-character task title and a 120-character note, a 90-character letter
template and subject, a 90-character message, an 85-character cost label, category and a 100-character note, and a 66-character file
name, and beside them with the words „Mietkautionskonto“, „Instandhaltungsrücklage“, „Betriebskostennachzahlung“,
„Wohngebäudeversicherungsprämie“ and „Schwarzenberger“, at 1280, 1024 and 360 px. Its `tablefit` and `bounds` checks fail when a table is
wider than its card or a value leaves its cell, its `words` check when a word of up to 30 characters breaks inside the word, its
`captions` check when the caption of a table is narrower than the table, its `columns` check when a column of a list starts at
a different x in two rows of the list or not under its header (the overview), its `direction` check when a minus stands beside
„Guthaben“, „Nachzahlung“ or „Rückstand“ or a direction is written as „(Guthaben)“ behind an amount, and its `sticky` check when a
sticky bar covers the control that has just been focused (the overview sets `--sticky-clearance`, the height of its „Nächster
Schritt“ bar plus the padding under it, and `index.css` makes it the `scroll-margin-block-end` of every control, so a key
press scrolls a row clear of the bar).

An info notice on the draft reads „Eine Berechnung steht
noch aus.“ or „Die gespeicherte Berechnung steht unten zur Prüfung bereit.“
Before the actions, the page says „Berechnen speichert die Berechnung im Entwurf.
Vorschau zeigt eine ungespeicherte Berechnung.“ The consequence appears both
here and in the confirmation after „Abrechnung für {Mieter}, {Einheit},
{Zeitraum} finalisieren?“ The wording is „Beim Finalisieren wird die Abrechnung mit den gespeicherten Vorauszahlungen neu berechnet und unveränderbar gespeichert (GoBD). Änderungen sind nur als Korrekturabrechnung möglich.“

While a correction is in draft, the original says „Für diese Abrechnung wird eine
Korrekturabrechnung vorbereitet.“ The first writable correction links to the other finalized
statement when saved manual amounts identify the same flat and cost for a different lease
in the same mandate. The muted hint takes its own full row below the actions, separated by
the standard 0.5rem gap. Its link wraps within the sentence, keeping the final period on
the last line. A conflicting manual amount names the amount already entered for this unit
and service period. For the same cost version, use that amount. When the other finalized
statement uses an earlier version, correct both via „Korrekturen gemeinsam finalisieren“.
A missing manual allocation prompts for the amounts of the relevant units.

For a writable tenant correction with another correction connected by saved direct cost
inputs in the same property and mandate,
„Korrekturen gemeinsam finalisieren“ opens a scrollable dialog with a 16 px minimum viewport
inset. It says „Die Korrekturen werden zusammen geprüft und nur gemeinsam finalisiert. Die
bisherigen Abrechnungen bleiben unverändert gespeichert. Für alle anderen Angaben gilt die
zuletzt gespeicherte Berechnung der jeweiligen Korrektur.“ The GoBD notice above follows.
The current tenant, unit and period come first, with up to nine other connected drafts.
A notice reports a larger connected set. The server checks actual accounting-scope membership.
Other rows offer „Entfernen“ and then „Rückgängig“, preserving edits and requiring a new preview.
Direct costs use „Manueller Betrag“ or „Externe Abrechnung“ and the cost name once.
Structured inputs distinguish „(bisher)“ and „(korrigiert)“. Joint inputs use „0,00“ as the
format hint. The title and 44 px close control share a center line. Paragraphs, tenant labels,
equal-width fields and comparison text start at the same left edge. Separators sit below
each tenant. A removed statement and „Rückgängig“ share a vertical center line on desktop.
At 360 px both removal and undo stack below their content, and all three comparison cells
share one left edge. The „Neu“ column including
its heading and secondary button and close hovers use the green-grey panel tint. Pressed
buttons darken and disabled buttons retain their resting colors inside the dialog only.
Billable direct amounts are required, including an explicit zero. External charges show their saved dates
or the overlap of the lease, service period and statement for a new charge. „Gemeinsam prüfen“ shows „Abrechnung“,
„Bisher: Kosten / Saldo“ and „Neu: Kosten / Saldo“, repeated as labels on narrow screens; the costs keep their form and the balance names
its direction without a sign („2.015,40 € / Guthaben 144,60 €“, zero „0,00 €“).
Edits and stale results disable „Gemeinsam finalisieren“ until the next successful preview.
The group action follows the same consumption and heating readiness as „Finalisieren“.
During a request the inputs and actions are disabled. A missing-amount refusal marks each
blank field with its own message. Other refusals appear once above the members. The dialog uses German text selected by HTTP status and refusal code.
For an unknown or missing code it shows „Die gemeinsame Prüfung ist nicht möglich. Bitte prüfen Sie die Angaben der einzelnen Korrekturen.“
The dialog marks the rejected amount input when the response identifies it. Success clears earlier single-run errors and shows „{n} Korrekturen finalisiert.“ and one „Abrechnung öffnen“
link per member.

| Joint correction | 1280 px | 360 px |
| --- | --- | --- |
| Before, correction draft of the first tenant with its hint line and „Korrekturen gemeinsam finalisieren“ beside „Finalisieren“ (on its own line at 360 px) | [1280 px](docs/assets/design/settlement-correction-group/before-1280.png) | [360 px](docs/assets/design/settlement-correction-group/before-360.png) |
| Joint comparison after „Gemeinsam prüfen“: 49,59 € and 50,41 € become 39,67 € and 40,33 € (dialog scrolled to the comparison at 360 px) | [1280 px](docs/assets/design/settlement-correction-group/preview-1280.png) | [360 px](docs/assets/design/settlement-correction-group/preview-360.png) |

Readers can review saved results and evidence. Creation, editing, calculation,
preview, finalization and correction controls are hidden for them. A missing
prerequisite can disable an available action. For an unassigned account or
other unclassified inputs, administrators get „Zu den Bankkonten“ or „Bestand
prüfen“ beside the refusal. „Zur Datengrundlage“ focuses the review field for
incomplete financial inputs. Missing unit and cost labels use „Einheit“ and
„Kostenposition“.

The captures use synthetic data on the test database: the property „Wohnanlage am alten
Botanischen Garten mit Vorderhaus und Seitenflügel in der Lindenstraße“ with unit 1, the
tenant Periodentest (lease 01.01.2020 to 30.09.2025) and the successor Nachmieter B from
01.10.2025, a confirmed annual Grundsteuer of 3.650,00 € for 2025 by area with one synthetic
invoice file, and advances of 0,00 €. The statement for 01.01. to 30.09.2025 shows 273 / 365
Tage and 2.730,00 €. The blocked draft belongs to a second property, „Mietobjekt am langen
Sonnenhof mit Vorderhaus und Seitenflügel“ (tenant Ada Synthetisch), whose Girokonto has no
Abrechnungskreis; its captures are taken after „Finalisieren“ was refused. The viewport is
1440 px or 360 px wide and as tall as the page, 1024 px for the breakpoint. „Before“ is
`main`, which has the earlier shell, against the same data and API. The creation-form
captures filter the list by the property and by „Entwurf“ and so show only the drafts of the
property below the form. The „After“ list captures use the same two filters, because the
capture database also holds finalised copies of the statement; the „Before“ list captures
are unfiltered. The preview captures show a draft with a confirmed data basis and no saved
calculation. The historical „finalize“ captures predate the in-app confirmation and show
the focus on „Finalisieren“ before the click. On `main`, „Kostenposition
und Beleg ansehen“ is a link to the cost entry, which the „evidence“ captures show; its
„return“ captures follow the browser Back. The „After“ return captures show the focus ring
on „Kostenposition und Beleg ansehen“ after a keyboard return from „Zurück zur
Kostenaufstellung“. The finalised captures are taken after a reload of the finalised
statement. The heating captures have no „Before“ counterpart. They show the draft of
the successor Ivo Inhaber (from 01.07.2026) of a third property, „Heizhaus am Wasserturm mit
Vorderhaus und Seitenflügel in der Lindenstraße“, with a confirmed Heizung zentral of
4.000,00 € for 2026, one meter of type HEIZUNG with two readings and a second unit without a
meter; „Intern nach HeizkostenV abrechnen“ is ticked, with the consumption share 0,50, the
base key „Wohnfläche (gespeicherte Einheitsbasis)“ and the meter type HEIZUNG. The table
„Einheit / Zeitraum“, „Grundmenge“, „Verbrauch“ and „Quelle / Hinweis“ lists three periods
(two for the unit with the tenant change, one for the unit without a meter) and stacks its
labelled rows at 360 px.

| Synthetic browser capture | 1440 px | 360 px |
| --- | --- | --- |
| Before, „Neue Abrechnung anlegen“ with the lease selected | [View](docs/assets/design/settlement-draft-review/before-form-1440.png) | [View](docs/assets/design/settlement-draft-review/before-form-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-form-1440.png) · [at 1024 px](docs/assets/design/settlement-draft-review/after-form-1024.png) | [View](docs/assets/design/settlement-draft-review/after-form-360.png) |
| Before, saved draft without a calculation | [View](docs/assets/design/settlement-draft-review/before-draft-empty-1440.png) | [View](docs/assets/design/settlement-draft-review/before-draft-empty-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-draft-empty-1440.png) · [at 1024 px](docs/assets/design/settlement-draft-review/after-draft-empty-1024.png) | [View](docs/assets/design/settlement-draft-review/after-draft-empty-360.png) |
| Before, „Vorschau (nicht gespeichert)“ | [View](docs/assets/design/settlement-draft-review/before-preview-1440.png) | [View](docs/assets/design/settlement-draft-review/before-preview-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-preview-1440.png) | [View](docs/assets/design/settlement-draft-review/after-preview-360.png) |
| Before, saved calculation (2.730,00 € for 273 of 365 days) | [View](docs/assets/design/settlement-draft-review/before-calculated-1440.png) | [View](docs/assets/design/settlement-draft-review/before-calculated-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-calculated-1440.png) · [at 1024 px](docs/assets/design/settlement-draft-review/after-calculated-1024.png) | [View](docs/assets/design/settlement-draft-review/after-calculated-360.png) |
| Before, the cost entry that „Kostenposition und Beleg ansehen“ opens | [View](docs/assets/design/settlement-draft-review/before-evidence-1440.png) | [View](docs/assets/design/settlement-draft-review/before-evidence-360.png) |
| After, „Kostenposition und Beleg“ opened | [View](docs/assets/design/settlement-draft-review/after-evidence-1440.png) | [View](docs/assets/design/settlement-draft-review/after-evidence-360.png) |
| Before, after browser Back from the cost entry | [View](docs/assets/design/settlement-draft-review/before-return-1440.png) | [View](docs/assets/design/settlement-draft-review/before-return-360.png) |
| After, back from the evidence | [View](docs/assets/design/settlement-draft-review/after-return-1440.png) | [View](docs/assets/design/settlement-draft-review/after-return-360.png) |
| Before, „Abrechnungen“ with both tenants | [View](docs/assets/design/settlement-draft-review/before-list-1440.png) | [View](docs/assets/design/settlement-draft-review/before-list-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-list-1440.png) · [at 1024 px](docs/assets/design/settlement-draft-review/after-list-1024.png) | [View](docs/assets/design/settlement-draft-review/after-list-360.png) |
| Before, page right before „Finalisieren“ is confirmed | [View](docs/assets/design/settlement-draft-review/before-finalize-1440.png) | [View](docs/assets/design/settlement-draft-review/before-finalize-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-finalize-1440.png) | [View](docs/assets/design/settlement-draft-review/after-finalize-360.png) |
| Before, blocked draft after „Finalisieren“ | [View](docs/assets/design/settlement-draft-review/before-blocked-1440.png) | [View](docs/assets/design/settlement-draft-review/before-blocked-360.png) |
| After, with „Zu den Bankkonten“ | [View](docs/assets/design/settlement-draft-review/after-blocked-1440.png) | [View](docs/assets/design/settlement-draft-review/after-blocked-360.png) |
| Before, finalised statement after a reload | [View](docs/assets/design/settlement-draft-review/before-final-1440.png) | [View](docs/assets/design/settlement-draft-review/before-final-360.png) |
| After | [View](docs/assets/design/settlement-draft-review/after-final-1440.png) | [View](docs/assets/design/settlement-draft-review/after-final-360.png) |
| After, internal heating inputs of a draft | [View](docs/assets/design/settlement-draft-review/after-heating-1440.png) | [View](docs/assets/design/settlement-draft-review/after-heating-360.png) |

### Page patterns

New screens follow these page structures and use a German noun as their `h1`.

- **Page header.** Heute displays the organization and date near the “Arbeitsübersicht” heading.
  A standard page places its `h1` on the left and actions on the right, with secondary actions
  first, the single primary action last, labelled "+ Neues Objekt" (legacy) or an icon `Button` "Neues Mandat".
- **List page** (`PropertiesPage.tsx`, `MandatePage.tsx`): header, optional import panel, `ListSearch`
  (explicit "Suchen" submit), error line, inline create/edit card, table card, "Weitere laden" for the
  next cursor page. Clearing the search field immediately restores the first page. Lists with detail pages store
  the submitted search in their history entry for the current user and organization. Free text never
  enters the navigation URL. Empty and loading text replace the table (see [States](#states)).
- **Detail page** (`PropertyDetailPage.tsx`, `MandateDetailPage.tsx`): back link ("← Alle Objekte"
  or an `ArrowLeft` icon link on kit pages). Returning from a row restores the submitted search and
  filters. A direct visit links back to the bare list. The header has an `h1` and action buttons.
  Kit pages put a `Badge` beside the heading. Stacked cards follow, each with an `h2` or `CardTitle`.
  A key-value `DataTable` with `th scope="row"` comes first, then related lists and
  panels, each with its own "+ Neue ..." action. Loading replaces the page only on its first load
  (`if (loading && !data) return <p>Lade…</p>`). The property, person and unit detail pages retain
  loaded data and mounted panels during a save refresh. These six save surfaces disable browser
  scroll anchoring so closing an inline form does not pull the view to the top. A route
  change starts a fresh detail state; a confirmed loss of access clears protected data. Refresh
  errors stay inline beside the retained data. When the first load fails or the record is not found, the back link and the title
  stay („Objekt“, „Einheit“, „Person“, „Mandat“, „Dokumente & Wissen“, „Abrechnung“, „Zahlung“ and the like), followed by the message
  with „Erneut laden“.
  On the property detail page the first action after the `h1` is the link “Zu den Einheiten” (`btn`, every role): it
  scrolls to the `h2` “Einheiten” below the document and meter panels and moves keyboard focus
  to that heading, so the next Tab stop is in the unit section.
  The unit form takes at most 50 characters in “Nummer *” and 255 in “Lage” and “Gebäudeteil”. A longer name that still
  reaches the server is refused below “Nummer *” with “Die Bezeichnung darf höchstens 50 Zeichen lang sein.”; the field
  keeps the entered name and clears the error when edited.
  A form opened on the page brings the refusal of its save into view, with the focus on the refused field. A second press on
  the button that opened it keeps the typed values, shows the form from its start and focuses the first field; save and cancel
  return the focus to that button (`components/openForm.ts`). A saved person shows the confirmation above the „Kontaktdaten“ card,
  and the focus returns to „Bearbeiten“ without scrolling back to it. A role designation is confirmed in the card „Rollen /
  Profile“, where a refused designation or service provider stands too and comes into view, a change of the service provider
  in „Dienstleister-Details“, and the saved AI settings above their button, where a
  refusal of the save stands too. „Einheit gespeichert.“ stands in the units section, under
  its heading row, and „MEA-Skala gespeichert.“ where the card „MEA-Skala bestätigen“ stood. The new lease starts with no
  tenant chosen: „Mieter *“ reads „Mieter wählen“, as „Eigentümer *“ reads „Eigentümer wählen“.
  The buttons of a unit, lease, ownership, person and meter row sit at the right edge of the row; where a column has no visible
  title its heading „Aktionen“ is for screen readers only.
  Creating or renaming a unit to a number already in the property shows “Eine Einheit mit dieser
  Nummer gibt es in diesem Objekt schon.” in the same field error, with the entry kept for correction.
  Property details offer the MEA scale confirmation and unit MEA field for WEG, MISCH and SEV;
  MIET offers them only when an existing unit has a recorded MEA (including zero). Unset MEA
  is not a recorded share. The confirmation card appears only for writers with an unconfirmed
  scale, labelled “Skala noch nicht bestätigt”. Confirmed scales do not prompt again.
  The unit page's “Eigentümer-Historie” lists every ownership row, corrected ones included. A
  corrected row is muted, shows the `badge--superseded` badge “Korrigiert” with “am <Datum Uhrzeit> von
  <Name>” under the owner, and has no actions. “Korrigieren” (beside “Eigentum beenden”, also on an
  ended row) opens the dialog “Eintrag korrigieren” with “Eigentum ab” and “MEA-Anteil”; a refusal
  stays in the open dialog as `role="alert"` with the entered values kept. The dialog pre-fills the stored
  share in the form's notation, with a decimal comma and without trailing zeros (“12,125”, “30”, “0,5”), so that
  saving it never sends a dot followed by three digits. A share typed that way (“1.000”, “12.500”) is refused in
  the new-ownership form and in the correction with “Der MEA-Anteil „1.000“ ist nicht eindeutig. Schreiben Sie 1000,
  wenn der Punkt ein Tausenderpunkt ist, oder 1,000 mit Dezimalkomma, wenn er ein Dezimalpunkt ist.”: both readings of
  the typed text side by side, each derived from it (for “12.125”: 12125 and 12,125), never a generic example; the typed
  text stays in the field and nothing is saved (screenshots below).
- **Form.** `.form-grid` (two columns, one below 900 px). A `<label>` wraps its control with the caption
  above it; required fields end in ` *` plus native `required`; `form-full-width` spans both columns.
  A stacked caption leaves 6 px of clear space above its control. Beside a control,
  the horizontal gap is 12 px. Fields and buttons in a row share a vertical centre
  within 0.5 px. The inset 3 px
  focus ring remains clear of captions and neighbouring controls. Opt in with
  `.select-caption-stack`, `.select-caption-row` or `.select-caption-grid` for a shared grid
  including its sibling fields. Use `.select-caption-column` for 8 px between rows. Standalone
  text-input caption spacing follows #1401.
  `.form-actions` at the end: submit first (`btn btn--primary`), then "Abbrechen". While saving, the form
  is wrapped in `<fieldset disabled>` and the button label changes ("Speichern…"). Create and edit forms
  open as a card above the list; small edits of master data open `MasterDataEditor` as a dialog.
  Single-choice fields use the shared Select. Native inputs retain checkbox, radio and file semantics. The app draws their visible controls.

Form-grid tracks, direct children and fieldsets may shrink below their content's
intrinsic width. Controls stay within their grid cell at 360 px even when
an unselected option has a long property name. Tasks filters, Letters forms and person document uploads
use this shared behavior. Standalone selectors in Reports, Costs, Special
Levies, Meetings, Resolution Register and Payments are capped at their available
width while retaining their natural desktop width when it fits. Option text remains complete in the shared list, and focus
indicators remain visible without horizontal page scrolling.

### Choices, disclosures and field feedback (#1508)

A choice label is a minimum 44 px hit area with an 8 px gap beside a fixed 20 px
control. In payment reconciliation, Hausgeld booking and the dunning batch the label
(`.choice-cell`, the only content of its own „Auswahl“ cell) fills the entire table cell
and starts its box at the 12 px inset of the header and cell text.
In a stacked row the label lies under the cell's heading „Auswahl“, where the cell has one (the cells of the dunning batch and of Hausgeld booking carry `data-label=""` and show none), and keeps the width of the cell, so heading and box never overlap; the `touching` check of the browser audit fails an element inside a cell that reaches into its heading.
Long captions wrap beside the control. A checkbox shows a tick when
checked and a bar when indeterminate. A selected radio shows a forest dot.
Hover fills the row with accent, press adds an inset line on muted, keyboard focus
draws a 3 px inset outline, disabled rows use muted ink and refused rows use a
destructive inset line; a refused choice shows its message on its own line below the
row. Every invalid field, a text field, a select or a date field, has a destructive border. Main-content summaries have the same minimum height and
interaction surfaces. A summary or file button that was focused with the keyboard keeps
`:focus-visible` when the mouse presses it; the press marks it with `data-pointer` (`ui/pointer-focus.ts`) and
the stylesheet leaves the ring out until the next key press: the ring stays with the keyboard. The handler only sets and clears that
attribute and never moves focus, so a select, a suggestion list or a date field inside a label keeps its own focus. The chevron mirrors the text inset and turns up on opening. Navigation
keeps its own disclosure icons.

Number inputs keep their numeric constraints and keyboard behavior without spin
buttons. Search inputs omit the browser clear button. „Zählertyp“ accepts free
text and offers „HEIZUNG“ and „WARMWASSER“ in the shared select popup style.
A click, typing, Down and Up open the suggestions, arrow keys move the highlight, Enter
accepts it and Escape closes the list without changing the value.

Textareas use the field typography, square corners and 6 px stacked caption gap.
They grow with their content where the browser supports `field-sizing: content`.
Otherwise they retain their row height and scroll internally. Neither mode has a resize grip.

The document captures invalid events, cancels browser bubbles and focuses the
first invalid field. A German message at the field is announced through one
alert region present only during a refusal. Editing the field removes it, and so does the field
leaving the page (a closed form, a replaced view or a changed route). Select and calendar carriers
keep their own feedback, as do forms with `noValidate`. Missing values show
„Bitte füllen Sie dieses Feld aus.“, a missing file „Bitte wählen Sie eine Datei aus.“, malformed email addresses show „Bitte geben
Sie eine gültige E-Mail-Adresse ein.“ and nonnumeric input shows „Bitte eine Zahl
eingeben.“ Length and range messages include the relevant limit. Numeric bounds and
explicit steps use decimal commas, e.g. „Bitte einen gültigen Wert in Schritten von 0,01 eingeben.“
Patterns use „Bitte das verlangte Format einhalten.“ Other invalid values use „Bitte einen gültigen Wert eingeben.“

A button that needs a choice or an entry never does nothing. Either it is disabled while the entry is missing, or its fields are `required`
in a `<form>` and it is a submit button: the press is then refused at the first missing field, in the words above („Abrufen“ on
`/mietkonto`, „Offene Posten laden“, „Hochladen“ on `/belege`). A handler does not return silently for an empty required field.
`lib/requiredFields.test.ts` fails for a `required` control outside a form and for such a silent return.

A refusal is in view after the press, on every page: `ui/refusal-view.ts` listens to every submit and every button, waits for the
message of that action and scrolls the nearest amount that shows it; after a submit the focus goes to the refused field. It waits ten
seconds at most and only until the user does something else (a key, a press or touch other than on the pressed button itself, a wheel, an edit); a later message
does not move the page. The message stands at the field it names, or directly above the buttons of the form when it names none (the
payment form), never only at the top of a long form. It is found by `role="alert"`, which every `Notice tone="error"` has and every
other red text (`.error-text`) carries itself (`lib/refusals.test.ts`). One refusal is one alert: where the error notice of the page
states the sentence that also stands at its field („Vorwegabzug Gewerbe“ of a statement), the text at the field is its description
(`aria-describedby`) without the role. A missing choice is named and marked at its field: „Mieter *“ or „Eigentümer *“ of a new payment,
by its type, and „Mietvertrag *“ of a deposit, read „Bitte wählen Sie einen Eintrag aus.“.

| Synthetic control state | 1280 px | 360 px |
|---|---|---|
| „Mahneinstellungen“ and the focused interest checkbox | [Desktop](docs/assets/design/own-controls/checked-1280.png) | [Phone](docs/assets/design/own-controls/checked-360.png) |
| „Meine ausgehenden Freigaben“ | [Desktop](docs/assets/design/own-controls/radio-selected-1280.png) | [Phone](docs/assets/design/own-controls/radio-selected-360.png) |
| Bank filter beside the property selector | [Desktop](docs/assets/design/own-controls/accounts-1280.png) | [Phone](docs/assets/design/own-controls/accounts-360.png) |
| Disclosure inset | [Desktop](docs/assets/design/own-controls/disclosure-1280.png) | [Phone](docs/assets/design/own-controls/disclosure-360.png) |
| „Dokumente“ in the inbox | [Desktop](docs/assets/design/own-controls/inbox-1280.png) | [Phone](docs/assets/design/own-controls/inbox-360.png) |
| „Kontoauszug“ with a file | [Desktop](docs/assets/design/own-controls/selected-1280.png) | [Phone](docs/assets/design/own-controls/selected-360.png) |
| Expanded meeting text | [Desktop](docs/assets/design/own-controls/grown-1280.png) | [Phone](docs/assets/design/own-controls/grown-360.png) |
| „Baujahr“ below its minimum | [Desktop](docs/assets/design/own-controls/number-0-1280.png) | [Phone](docs/assets/design/own-controls/number-0-360.png) |
| Empty „Aufgabe anlegen“ | [Desktop](docs/assets/design/own-controls/aufgaben-refused-1280.png) | [Phone](docs/assets/design/own-controls/aufgaben-refused-360.png) |

### Shared select (#1475)

The shared `Select` is the only single-choice dropdown control, including on phones.

For „Umlagefähigkeit“, creating a cost manually or from a document, editing it and
creating a correction all use the six labels in `APPORTIONABILITY_LABELS`. When creating
a cost, the trigger shows the category default until the user changes it. The
cost detail shows the same German label for the saved value.

`components/ui/select.tsx` accepts the single-choice select props and ordinary
`option` and `optgroup` children. A labelled button with the combobox role holds the
selected label and `ChevronDown`; an inaccessible native select carries the value,
name, disabled and required constraints and emits real input and change events.
The listbox stays beside the field in the DOM, uses the top layer through a manual
popover and falls back to fixed positioning. Only an open field renders the list.
The carrier determines the selected text, including an empty-value option, which
has the same ink as every other choice. The button receives the forwarded focus ref.

Closed fields match adjacent inputs on all routes. A visually hidden native
carrier shares the trigger's grid cell, sizing inline and table fields by the
widest option. Fields in stretched form labels fill the available width,
including the Tasks create/edit dialog. Inline captions and fields share a
wrapping center-aligned flex row with 12 px between columns and 8 px between lines.
Use one caption arrangement throughout each form, including text, date, and number
fields. Stacked captions use a 6 px gap and the full field width. Labels directly containing a
checkbox or radio anywhere on the page keep the control vertically
centred beside its wrapping caption with an 8 px gap. Group neighbouring inline
fields and actions in a shared row with gaps instead of individual margins.
On phones, grouped labelled fields and buttons fill the available width. On narrow screens the planned-cost table
uses the card’s side padding for horizontal scrolling. The arrow has the same inset as the label
and rotates on opening. The closed field shows its value in full at every width: a long one wraps and the field grows
with it, because two leases of one house or two versions of a template differ at the end of their names. No text of the app is
cut with an ellipsis or a line clamp (`designFoundation.test.ts`). Hover, open, focus, disabled and invalid
field states use the shared tokens.

Field rules use `:is(input, :where(.ui-select-trigger, .ui-select-carrier))`
so the input, trigger and sizing carrier receive the same declarations at the
specificity of an input, including in forms and media queries. A PostCSS test
checks every authored stylesheet for field selectors outside this pattern,
with explicit exceptions for native choices, compound controls and select internals.

Fields use 15 px text on desktop and 16 px on phones, with a 44 px height.
Phone filters fill their row; from 900 px a filter is at most 22 rem, so the filters of a list share
a row. The Costs filters can share a row when two 10 rem columns fit. A search with a choice (`SearchChoice`,
`PropertySelector`) shows one caption: the search field and the choice are each named for assistive
technology, the caption stands 6 px above the search field and the choice 8 px below it. On „Fristen“ the accounting scope spans
both grid columns. „Umsatz aufteilen“ uses up to 48 rem so the payment type
fits on desktop. Long phone values wrap in the list.
On the work overview the property field fills the remaining space, with 8 px
above and below and 12 px between its label and trigger. Both
scope controls fill their container (up to 560 px). The planned-cost category
field fits within the phone viewport while its table still scrolls.

The list uses the trigger's font family, size, line height, corner radius and
border colour. It has the same width and edges as the field at every viewport
width. Except for phone filters, fields narrower than 200 px open a list up to 200 px wide, left-aligned
unless right-alignment is needed to stay on screen. The list always stays within
the viewport with an 8 px margin, including its scrollbar. Labels wrap at word
boundaries; a word longer than the available width may break.

The selected row has a check mark and weight 600. Pointer movement and
keyboard navigation move a single active row. Scrolling the list updates the active row under
a stationary pointer after wheel scrolling, including when the list was opened with
the keyboard. A pointer on the scrollbar has no row underneath it, so using the
scrollbar preserves the keyboard's active row. Keyboard navigation keeps its active row until
the pointer moves, presses or scrolls over another enabled choice. During a press the
list keeps its position. Releasing over an enabled choice in a stationary list commits
that choice. If the list or its anchor moves during a press, the pressed choice
keeps its fill and release inside the list commits it. Leaving the list or
cancelling the pointer gesture cancels the press. Touch scrolling cancels the selection;
a completed touch selection consumes the trailing click. The active row has a full-width accent fill
(the work overview uses its selection colour) and a 3 px inset bar in the ring
colour. When the selected row is active it keeps its check mark and weight. Disabled row text uses the muted foreground.
Touch rows are at least 44 px high. The list scrolls above 20 rem. A list that
scrolls shows it at rest: it draws its own 10 px scrollbar, the thumb in the field
boundary colour with a 3 px inset in the card colour (a thin bar in the same colours
where the browser offers no styled one); there is no fade over the rows. The
closed field keeps 8 px between its text and the arrow. The carrier measures the
widest option at the selected row's weight and reserves space for the 1 em arrow
or check mark, the gap, the list border and its scrollbar. Rows use the field's
horizontal padding. The carrier contributes width only; the visible trigger
matches the 44 px text input. A list without an enabled option omits the check mark. A field
refused on submit takes focus and shows a 3 px current-colour ring at −3 px offset. The list maintains
an 8 px gap below the trigger and shrinks to the available space when five rows
(or all rows for shorter lists) fit. Otherwise it opens above only if there is
more room there, leaving 8 px above the caption or the unlabelled field.
A choice taller than the list itself (a label of a dozen lines on a phone) does not count
for this and never keeps the list shut: it scrolls inside the list, and a chosen one shows from its start.
The list stays closed when neither side has room for the tallest other initially visible choice,
including the selected choice scrolled into view, and the list border and padding. In this case,
Arrow Up and Down, Page Up and Down, Home and End, and type-ahead select directly
and announce the selected value. A mouse press, touch tap, Enter or Space retries
opening by scrolling the nearest scrollable ancestor only. The document and app
frame stay still.
Placement accounts for explicit, wrapping and ARIA labels that intersect the
list horizontally. A grouped search keeps its legend and search control clear.
In dialogs the top-layer list can extend past the dialog edge. It stays within
the visible viewport with 8 px to spare and scrolls independently.
It follows scrolling and resizing and closes without a change when its trigger scrolls out
of view. Moving the pointer over the rows neither moves nor closes it, even when content that
loads later has pushed the trigger away. An empty list says „Keine Einträge“.

Mouse press and touch tap open the app's list; a label click focuses the field.
Clicking a group heading or list background leaves the selection and list intact.
Arrow, Page, Home and End keys move the active row, skipping disabled choices.
Enter, Space, Alt+Up, Tab and an option click commit; Escape and an outside press
dismiss without changing the selection. Escape closes the list inside a dialog
before the dialog itself. Type-ahead folds case and umlauts, cycles on repeated
letters and resets after 500 ms. Changes to the available options update the open
list and clamp its active row to an available choice. Resetting the form restores
the carrier's selection and clears its validation feedback. Every refused required
select reports „Bitte wählen Sie einen Eintrag aus.“ under it, linked by
`aria-describedby` and marked invalid until a valid selection. Focus moves to the
first invalid control in form order, including native fields. A caller's preventing
`onInvalid` handler retains control of validation feedback.

| State | Desktop | Phone |
|---|---|---|
| Reports, focused property and year rows | [1280](docs/assets/design/select/caption-1280.png) | [360](docs/assets/design/select/caption-360.png) |
| Work overview, closed (before) | [1280](docs/assets/design/select/kpi-closed-before-1280.png) | [360](docs/assets/design/select/kpi-closed-before-360.png) |
| Work overview, closed | [1280](docs/assets/design/select/kpi-closed-after-1280.png) | [360](docs/assets/design/select/kpi-closed-after-360.png) |
| Work overview, keyboard focus | [1280](docs/assets/design/select/kpi-focus-after-1280.png) | |
| Work overview, open with selected and pointer-active rows | [1280](docs/assets/design/select/kpi-open-after-1280.png) | [360](docs/assets/design/select/kpi-open-after-360.png) |
| Task dialog (before) | [1280](docs/assets/design/select/task-dialog-before-1280.png) | [360](docs/assets/design/select/task-dialog-before-360.png) |
| Task dialog, closed | [1280](docs/assets/design/select/task-dialog-after-1280.png) | [360](docs/assets/design/select/task-dialog-after-360.png) |
| Task dialog, open | [1280](docs/assets/design/select/task-dialog-open-after-1280.png) | [360](docs/assets/design/select/task-dialog-open-after-360.png) |
| Task dialog, refused submit | [1280](docs/assets/design/select/task-dialog-required-after-1280.png) | |
| Economic plan table, open | [1280](docs/assets/design/select/plan-table-open-after-1280.png) | [360](docs/assets/design/select/plan-table-open-after-360.png) |

The filter names „Mahnstatus“, „Mahnstufe“, „Objektfilter“ and
„Versammlungsstatus“ are exposed to assistive technology.

The Tasks create/edit dialog allows both its form grid item and its fieldset to
shrink with `min-w-0`. This bounds the property selector and surrounding
labels to the dialog, including before selection; page width alone does not detect
clipping inside a modal. The existing single-column form, values and Save/Cancel
behavior remain unchanged. These synthetic long-selection captures use 360 × 800
and 1280 × 900 viewports with keyboard focus on the object selector.

| Tasks dialog | 1280 px before / after | 360 px before / after |
|---|---|---|
| Create | [before](docs/assets/design/property-selectors/task-dialog-create-before-1280.png) · [after](docs/assets/design/property-selectors/task-dialog-create-after-1280.png) | [before](docs/assets/design/property-selectors/task-dialog-create-before-360.png) · [after](docs/assets/design/property-selectors/task-dialog-create-after-360.png) |
| Edit | [before](docs/assets/design/property-selectors/task-dialog-edit-before-1280.png) · [after](docs/assets/design/property-selectors/task-dialog-edit-after-1280.png) | [before](docs/assets/design/property-selectors/task-dialog-edit-before-360.png) · [after](docs/assets/design/property-selectors/task-dialog-edit-after-360.png) |

The following captures use synthetic long and short WEG properties on the disposable
test database. Each selector has keyboard focus; long-name captures follow keyboard
selection. Desktop is 1280 × 900 px and phone is 360 × 900 px.

| Property selector | Desktop before / after | 360 px before / after |
|---|---|---|
| Tasks, unselected | [before](docs/assets/design/property-selectors/before-tasks-empty-1280.png) · [after](docs/assets/design/property-selectors/after-tasks-empty-1280.png) | [before](docs/assets/design/property-selectors/before-tasks-empty-360.png) · [after](docs/assets/design/property-selectors/after-tasks-empty-360.png) |
| Tasks, long name | [before](docs/assets/design/property-selectors/before-tasks-long-1280.png) · [after](docs/assets/design/property-selectors/after-tasks-long-1280.png) | [before](docs/assets/design/property-selectors/before-tasks-long-360.png) · [after](docs/assets/design/property-selectors/after-tasks-long-360.png) |
| Letters, unselected | [before](docs/assets/design/property-selectors/before-letters-empty-1280.png) · [after](docs/assets/design/property-selectors/after-letters-empty-1280.png) | [before](docs/assets/design/property-selectors/before-letters-empty-360.png) · [after](docs/assets/design/property-selectors/after-letters-empty-360.png) |
| Letters, long name | [before](docs/assets/design/property-selectors/before-letters-long-1280.png) · [after](docs/assets/design/property-selectors/after-letters-long-1280.png) | [before](docs/assets/design/property-selectors/before-letters-long-360.png) · [after](docs/assets/design/property-selectors/after-letters-long-360.png) |
| Reports, unselected | [before](docs/assets/design/property-selectors/before-reports-empty-1280.png) · [after](docs/assets/design/property-selectors/after-reports-empty-1280.png) | [before](docs/assets/design/property-selectors/before-reports-empty-360.png) · [after](docs/assets/design/property-selectors/after-reports-empty-360.png) |
| Reports, long name | [before](docs/assets/design/property-selectors/before-reports-long-1280.png) · [after](docs/assets/design/property-selectors/after-reports-long-1280.png) | [before](docs/assets/design/property-selectors/before-reports-long-360.png) · [after](docs/assets/design/property-selectors/after-reports-long-360.png) |

Additional affected selectors use the same synthetic records and keyboard checks.
Costs and expanded cost-form after captures also include a saved `1250.00`
gardening cost for each property. The table remains populated after filtering and
scrolls within its card; the original before captures predate these cost fixtures.
The Payments option combines the account label and full property name.

| View, long selection | Desktop before / after | 360 px before / after |
|---|---|---|
| Costs | [before](docs/assets/design/property-selectors/before-costs-long-1280.png) · [after](docs/assets/design/property-selectors/after-costs-long-1280.png) | [before](docs/assets/design/property-selectors/before-costs-long-360.png) · [after](docs/assets/design/property-selectors/after-costs-long-360.png) |
| Special Levies | [before](docs/assets/design/property-selectors/before-levies-long-1280.png) · [after](docs/assets/design/property-selectors/after-levies-long-1280.png) | [before](docs/assets/design/property-selectors/before-levies-long-360.png) · [after](docs/assets/design/property-selectors/after-levies-long-360.png) |
| Meetings | [before](docs/assets/design/property-selectors/before-meetings-long-1280.png) · [after](docs/assets/design/property-selectors/after-meetings-long-1280.png) | [before](docs/assets/design/property-selectors/before-meetings-long-360.png) · [after](docs/assets/design/property-selectors/after-meetings-long-360.png) |
| Resolution Register | [before](docs/assets/design/property-selectors/before-resolutions-long-1280.png) · [after](docs/assets/design/property-selectors/after-resolutions-long-1280.png) | [before](docs/assets/design/property-selectors/before-resolutions-long-360.png) · [after](docs/assets/design/property-selectors/after-resolutions-long-360.png) |
| Payments account | [before](docs/assets/design/property-selectors/before-payments-long-1280.png) · [after](docs/assets/design/property-selectors/after-payments-long-1280.png) | [before](docs/assets/design/property-selectors/before-payments-long-360.png) · [after](docs/assets/design/property-selectors/after-payments-long-360.png) |
| Person document upload | [before](docs/assets/design/property-selectors/before-person-long-1280.png) · [after](docs/assets/design/property-selectors/after-person-long-1280.png) | [before](docs/assets/design/property-selectors/before-person-long-360.png) · [after](docs/assets/design/property-selectors/after-person-long-360.png) |
| Expanded cost form | [before](docs/assets/design/property-selectors/before-costform-long-1280.png) · [after](docs/assets/design/property-selectors/after-costform-long-1280.png) | [before](docs/assets/design/property-selectors/before-costform-long-360.png) · [after](docs/assets/design/property-selectors/after-costform-long-360.png) |

The Users page creation card follows `.form-grid`: two columns on desktop and
one at the existing mobile breakpoint. Native email, name, initial-password and
role controls have persistent wrapping labels; required captions are “E-Mail *”
and “Startpasswort *”. The fieldset and labels can shrink, and controls fill their
available width. “Benutzer anlegen” is a primary kit Button in `.form-actions`.
The disabled fieldset and “Erstelle…” label identify pending creation. Errors
retain all entries; a successful keyboard submission clears them and refreshes
the user list with the selected role.

| User creation | 1280 px | 360 px |
|---|---|---|
| Before | [Desktop](docs/assets/design/user-creation/before-1280.png) | [Phone](docs/assets/design/user-creation/before-360.png) |
| After | [Desktop](docs/assets/design/user-creation/after-1280.png) | [Phone](docs/assets/design/user-creation/after-360.png) |

The “Umsatz aufteilen” dialog uses the same form grid. Each split row is a
full-width card with labels above its fields, two columns from 768 px and one
column below. The lease/owner target and note span the row. Fieldsets may shrink
so long lease options cannot widen the dialog or clip its explanation. Add/remove
controls stay with the rows; submit and “Abbrechen” share the bottom action row.
The scrollable dialog keeps all fields and actions reachable at 360 px.

| Split dialog | 1280 px | 800 px | 360 px |
|---|---|---|---|
| Before | [Desktop](docs/assets/design/split-dialog/before-1280.png) | [Tablet](docs/assets/design/split-dialog/before-800.png) | [Phone](docs/assets/design/split-dialog/before-360.png) |
| After | [Desktop](docs/assets/design/split-dialog/after-1280.png) | [Tablet](docs/assets/design/split-dialog/after-800.png) | [Phone](docs/assets/design/split-dialog/after-360.png) |
| Bottom actions | [Desktop](docs/assets/design/split-dialog/after-actions-1280.png) | [Tablet](docs/assets/design/split-dialog/after-actions-800.png) | [Phone](docs/assets/design/split-dialog/after-actions-360.png) |

The rent payment picker offers tenancies. If a request still sends an owner
for a rent type, the split dialog keeps the inputs and shows the server message
above the rows: “Dieser Zahlungstyp gehört zu einem Mietverhältnis, nicht zu
einem Eigentümer.”

| Split dialog counterparty error | 1280 px | 360 px |
|---|---|---|
| Before (generic error) | [Desktop](docs/assets/design/payment-counterparty/before-1280.png) | [Phone](docs/assets/design/payment-counterparty/before-360.png) |
| After (rent counterparty error) | [Desktop](docs/assets/design/payment-counterparty/after-1280.png) | [Phone](docs/assets/design/payment-counterparty/after-360.png) |

### Shared date field (#1476)

All date inputs use `DateField` for a calendar date and `DateTimeField` for a
local date and time. The labelled textbox receives the focus ref.
Use the surrounding form's caption layout, including the shared select's
opt-in stacked captions with a 6 px gap.
Inline captions keep their fields in the text flow, and stacked captions and
block-styled fields keep their block layout. Pass `inputClassName` in kit dialogs.
The calendar icon sits at the text inset and fills the end of the field, with a
hit width of at least 44 px on narrow screens and coarse pointers. Read-only fields omit it.

Type or paste a German date with dots or commas, four, six or eight digits,
or an ISO date. Missing years use the current Berlin year. Two-digit years
span 79 years back through 20 years ahead. Valid dates with four-digit years
and clears update the hidden native carrier immediately. Blur, Enter and
opening the calendar commit shorter forms and normalize the display.
Invalid text stays editable. The carrier owns form submission, constraints
and change events. A separate numeric text field accepts local time as
`14:05`, `14.05`, `1405`, `9:05` or `14`. Both parts are needed once entry starts.

The field has one Tab stop. Tap the text for numeric entry or use the icon
or Alt+↓ for „Datum wählen“. The calendar uses the shared popup surface,
8 px gap and viewport margins. It flips above or shifts over the field
when necessary; it never lies over the app header, and opened upwards it
ends above the caption of the field, scrolling inside when the room is short.
Month and year select have the 12 px inset of every select. The six Monday-first rows use 40 px cells (44 px on coarse
pointers), empty adjacent-month cells, muted disabled dates, an inset line
for today and primary fill for the selection. Hover fills the cell; pressed darkens the
hover tone on days, arrows, month, year and the calendar icon. The
3 px keyboard outline sits inside it; on the selected day it uses the selected ink on primary and leaves a rim of the fill.
The calendar is 320 px wide, or 344 px on coarse pointers, so month and year stand whole. Its height is limited
to the viewport minus the 8 px margins. On short screens it scrolls internally
and reveals the keyboard-focused day or header control without scrolling the page.

Arrow keys move a day or week, Home and End go to Monday and Sunday,
Page Up and Page Down move a month (Shift for a year). Navigation stops
at the bounds. Tab cycles through the header controls and grid. Enter or
Space chooses the day. Escape returns to the field without changing the
date and leaves the parent dialog open.

Captures of the running product with synthetic data in Chromium, the
browser clock set to 22 March 2027. The phone viewport uses touch emulation.

| State | Desktop | Phone |
|---|---|---|
| Closed, „Eigentümerversammlungen“ | [1280](docs/assets/design/date-field/closed-1280.png) | [360](docs/assets/design/date-field/closed-360.png) |
| Keyboard focus, „Eigentümerversammlungen“ | [1280](docs/assets/design/date-field/focus-1280.png) | [360](docs/assets/design/date-field/focus-360.png) |
| „Bereich anlegen“, „Gültig bis“: chosen date, today, hover, keyboard focus and dates before „Gültig ab“ disabled | [1280](docs/assets/design/date-field/open-1280.png) | [360](docs/assets/design/date-field/open-360.png) |
| Invalid entry, „Eigentümerversammlungen“ | [1280](docs/assets/design/date-field/invalid-1280.png) | [360](docs/assets/design/date-field/invalid-360.png) |
| Required on submit, „Eigentümerversammlungen“ | [1280](docs/assets/design/date-field/required-1280.png) | [360](docs/assets/design/date-field/required-360.png) |
| Task dialog „Aufgabe anlegen“ | [1280](docs/assets/design/date-field/task-1280.png) | [360](docs/assets/design/date-field/task-360.png) |
| „Hausgeld buchen“ table, value date of one month | [1280](docs/assets/design/date-field/table-1280.png) | [360](docs/assets/design/date-field/table-360.png) |
| Mietkonto in the green look | [1280](docs/assets/design/date-field/rent-1280.png) | [360](docs/assets/design/date-field/rent-360.png) |
| „Teamfreigabe erteilen“, date and time | [1280](docs/assets/design/date-field/time-1280.png) | [360](docs/assets/design/date-field/time-360.png) |
| „Abrechnungen“ › „+ Neue Abrechnung“, period chosen, both date fields prefilled | [1280](docs/assets/design/date-field/settlement-period-1280.png) | [360](docs/assets/design/date-field/settlement-period-360.png) |
| „Fristenmonitor“, „Stichtag“ calendar open at the right edge | [1280](docs/assets/design/date-field/deadline-header-1280.png) | [360](docs/assets/design/date-field/deadline-header-360.png) |
| „Indexmiete berechnen“ dialog, „Zugang der Erklärung“ beside its sibling fields | [1280](docs/assets/design/date-field/unit-dialog-1280.png) | [360](docs/assets/design/date-field/unit-dialog-360.png) |
| „Mahnungen“ › „+ Neue Mahnung“, „Empfängertyp“ „Eigentümer“, the three date fields | [1280](docs/assets/design/date-field/dunning-owner-1280.png) | [360](docs/assets/design/date-field/dunning-owner-360.png) |
| SEPA mandate form, „Tatsächlicher vorheriger Einzug (neues Mandat)“ disabled | [1280](docs/assets/design/date-field/disabled-1280.png) | [360](docs/assets/design/date-field/disabled-360.png) |
| „Berechtigungen“ › „Bestand prüfen“, access proposal with „Ablaufdatum (optional)“, local date and time | [1280](docs/assets/design/date-field/access-proposal-1280.png) | [360](docs/assets/design/date-field/access-proposal-360.png) |
| „Mahngebühren für Eigentümer“, read-only „Beschluss vom (Stufe 1)“ to „(Stufe 3)“ | [1280](docs/assets/design/date-field/readonly-resolution-1280.png) | [360](docs/assets/design/date-field/readonly-resolution-360.png) |

### Payment account type warning (#1347)

Successful draft creation on an unexpected account shows „Zahlung als Entwurf gespeichert.“
at the form and keeps „Entwurf öffnen“ available. A successful booking shows the warning next
to the „Gebucht“ result, including when the draft was opened directly. On „Umsätze“, the
assignment result links to each affected payment by type and amount, including split lines.

The result uses `role="status"` and a warning Notice headed „Hinweis“ with one of two messages.
`DEPOSIT_ACCOUNT_TYPE_MISMATCH` reads „Kautionszahlungen gehören auf ein Kautionskonto.“
`RESERVE_ACCOUNT_TYPE_MISMATCH` reads „Rücklagenzahlungen gehören auf ein Rücklagenkonto.“
On the expected account, the action follows its usual success flow.

The captures predate the shared Notice and show the earlier amber „Hinweis“ badge. They use a
synthetic lease with a 1,500.00 EUR deposit and a current account on the shared test database. The
split assigns 1,500.00 EUR to the deposit and 100.00 EUR to rent.

| Screen | 1280 px | 360 px |
| --- | --- | --- |
| Payment form | [Before](docs/assets/design/payment-account-warnings/payment-form-before-1280.png) · [After](docs/assets/design/payment-account-warnings/payment-form-after-1280.png) | [Before](docs/assets/design/payment-account-warnings/payment-form-before-360.png) · [After](docs/assets/design/payment-account-warnings/payment-form-after-360.png) |
| Booking result | [Before](docs/assets/design/payment-account-warnings/payment-booking-before-1280.png) · [After](docs/assets/design/payment-account-warnings/payment-booking-after-1280.png) | [Before](docs/assets/design/payment-account-warnings/payment-booking-before-360.png) · [After](docs/assets/design/payment-account-warnings/payment-booking-after-360.png) |
| Bank assignment result | [Before](docs/assets/design/payment-account-warnings/bank-assignment-before-1280.png) · [After](docs/assets/design/payment-account-warnings/bank-assignment-after-1280.png) | [Before](docs/assets/design/payment-account-warnings/bank-assignment-before-360.png) · [After](docs/assets/design/payment-account-warnings/bank-assignment-after-360.png) |

### The unit an owner payment pays (#1124)

An owner payment names the unit it pays: the payer decides with the purpose of the transfer which unit a payment is for, and the
administrator records that choice. The form „Neue Zahlung“ (every type but rent, deposit and reserve withdrawal) and every owner
line of the split dialog get one select „Einheit“ under „Eigentümer“, a plain labelled `select` like its neighbours
(`components/PaymentUnitSelect.tsx`, `aria-label="Einheit"`). It lists the units of the payment's property that the chosen owner
ever held (an uncorrected ownership entry of any date, so a seller who still pays arrears keeps his unit; the units of another
property and corrected entries are not offered), by unit number, with „Nicht angegeben“ first. An owner who ever held exactly one
unit of the property starts with it preselected; one who held several or none starts on „Nicht angegeben“. A choice made by hand
stays until the owner changes (on the form also the payment type or the account, in the split dialog the target kind), which takes the select
back to that default.
„Nicht angegeben“ sends no unit: the payment keeps today's meaning. Nothing else is new: no button, no section, no hint text. In the
split dialog the select spans the row (`form-full-width min-w-0`), so 360 px stays one column.

The payments list and the payment page show „Einheit: <Nummer>“ as a second, muted line (`text-sm text-muted-foreground`) under the
counterparty when the payment names a unit, a Storno included; a payment that names none shows nothing, no placeholder. A refusal of the
server appears verbatim in the error line the form and the dialog already have, and the inputs stay: „Der Zahler war nie Eigentümer
dieser Einheit.“ (a unit the payer never held), „Die Einheit gehört nicht zum Objekt dieser Zahlung.“ (a unit of another property) and
„Für diesen Zahlungstyp kann keine Einheit angegeben werden.“ (a type without an owner claim); the select itself does not offer such a
unit, so the refusals answer a request that bypasses the page. The same sentences answer „Buchen“ on the page of a draft whose stored unit its payer never held (#1154), in the action error line that page already has; nothing is booked.

| The unit of an owner payment | 1280 px | 360 px |
|---|---|---|
| Form „Neue Zahlung“, before | [Desktop](docs/assets/design/payment-unit/form-before-1280.png) | [Phone](docs/assets/design/payment-unit/form-before-360.png) |
| Form „Neue Zahlung“, after | [Desktop](docs/assets/design/payment-unit/form-after-1280.png) | [Phone](docs/assets/design/payment-unit/form-after-360.png) |
| Split dialog, before | [Desktop](docs/assets/design/payment-unit/assign-before-1280.png) | [Phone](docs/assets/design/payment-unit/assign-before-360.png) |
| Split dialog, after | [Desktop](docs/assets/design/payment-unit/assign-after-1280.png) | [Phone](docs/assets/design/payment-unit/assign-after-360.png) |
| Payments list, after | [Desktop](docs/assets/design/payment-unit/list-after-1280.png) | [Phone](docs/assets/design/payment-unit/list-after-360.png) |
| Payment page, after | [Desktop](docs/assets/design/payment-unit/detail-after-1280.png) | [Phone](docs/assets/design/payment-unit/detail-after-360.png) |

### Empty tenant and owner selections

In the unit's new tenancy or ownership card, an empty profile list shows a
muted `.empty-hint` above the form. A normal `.link` to “Personen” explains the
next step under “Rollen / Profile”: “Als Mieter kennzeichnen” or
“Als Eigentümer kennzeichnen” (matching the existing person-page action).
The German copy starts “Keine Person als Mieter gekennzeichnet.” or
“Keine Person als Eigentümer gekennzeichnet.” It wraps within the card at
360 px. The hint appears only in the existing write forms and disappears when
the corresponding profile list is populated. Returning through “Objekte” to the
unit reloads the profiles; profile creation remains on the person page.

Synthetic Anna Beispiel and Bernd Test, both initially unmarked, on the shared
test database at 1280 × 900 and 360 × 900:

| Form | Desktop before / after | 360 px before / after |
| --- | --- | --- |
| New tenancy | [before](docs/assets/design/profile-hints/before-tenancy-1280.png) · [after](docs/assets/design/profile-hints/after-tenancy-1280.png) | [before](docs/assets/design/profile-hints/before-tenancy-360.png) · [after](docs/assets/design/profile-hints/after-tenancy-360.png) |
| New ownership | [before](docs/assets/design/profile-hints/before-ownership-1280.png) · [after](docs/assets/design/profile-hints/after-ownership-1280.png) | [before](docs/assets/design/profile-hints/before-ownership-360.png) · [after](docs/assets/design/profile-hints/after-ownership-360.png) |

### Assigning a unit to its owner

The unit page's “Neues Eigentum anlegen” form has two more entries, so that nobody has to find the
small unit number by accident. Neither writes anything; both open the unit page with that form.

- **Person page.** A person with an owner profile gets a `.card` “Eigentümer von Einheiten” below “Rollen
  / Profile”. It holds a `data-table` of the units the person owns (“Einheit 1 · Sonnenhof” as `.link`,
  “Von”, “Bis” or “offen”, “MEA-Anteil”; corrected rows left out) or the `.empty-hint` “Für Sie ist keine
  Einheit sichtbar, die dieser Person als Eigentümer zugeordnet ist.” (the list holds only the rows the viewer
  may read, so the hint does not say that the person owns no unit). Writers with preparation rights for the
  person also get the select “Einheit *” (units of WEG, MISCH and SEV objects, one group per object, placeholder
  „Einheit wählen“), a muted line that the unit asks for the start date and the MEA-Anteil, and the primary
  button “Eigentum zuordnen”. A failed load reads “Die Einheiten und das Eigentum konnten nicht geladen
  werden.” (`role="alert"`) instead of the card's content.
- **Unit list.** In a WEG, MISCH or SEV object every row of “Einheiten” has the `btn btn--small` link
  “Eigentümer zuweisen” beside “Bearbeiten” (writers only; the cell wraps at 360 px). The link's
  accessible name carries the unit (`aria-label` “Eigentümer zuweisen, Einheit 1”), so the rows differ for a
  screen reader.

The unit page opens the form with the person of the person page selected and the cursor in “Gültig ab *”,
or, from the unit list, with the owner still to be chosen and the cursor in “Eigentümer *”; the form's
card is scrolled to the top. The address that asks for this (`?eigentum=neu`, with `&eigentuemer=<id>`) is
removed once the form is open, so a reload does not bring it back.

Synthetic Anna Beispiel, owner of nothing yet, and the unit “1” of the WEG object “Sonnenhof”, on the
shared test database at 1280 × 900 and 360 × 900:

| Screen | Desktop before / after | 360 px before / after |
| --- | --- | --- |
| Person page | [before](docs/assets/design/unit-ownership-entry/before-person-1280.png) · [after](docs/assets/design/unit-ownership-entry/after-person-1280.png) | [before](docs/assets/design/unit-ownership-entry/before-person-360.png) · [after](docs/assets/design/unit-ownership-entry/after-person-360.png) |
| Unit list | [before](docs/assets/design/unit-ownership-entry/before-units-1280.png) · [after](docs/assets/design/unit-ownership-entry/after-units-1280.png) | [before](docs/assets/design/unit-ownership-entry/before-units-360.png) · [after](docs/assets/design/unit-ownership-entry/after-units-360.png) |
| Form opened from the person page | [after](docs/assets/design/unit-ownership-entry/after-form-from-person-1280.png) | [after](docs/assets/design/unit-ownership-entry/after-form-from-person-360.png) |
| Form opened from the unit list | [after](docs/assets/design/unit-ownership-entry/after-form-from-units-1280.png) | [after](docs/assets/design/unit-ownership-entry/after-form-from-units-360.png) |
| Person page with the saved assignment | [after](docs/assets/design/unit-ownership-entry/after-person-assigned-1280.png) | [after](docs/assets/design/unit-ownership-entry/after-person-assigned-360.png) |

### A MEA share typed with a thousands dot

A share like “1.000” is one thousand in German writing and 1 as a decimal, so the API refuses it with the
sentence quoted under the unit page's “Eigentümer-Historie” instead of storing 1. The refusal is the
`.error-text` line above the form (the correction shows it as `role="alert"` in the dialog); the form keeps what
was typed. The dialog “Eintrag korrigieren” opens a stored 12.125000 as “12,125”.

Synthetic owner of the unit “1” of the WEG object “Sonnenhof” on the shared test database at 1280 × 900 and
360 × 900; before is the old code (it saves 1.000000 and the dialog shows “12.125”):

| Screen | Desktop before / after | 360 px before / after |
| --- | --- | --- |
| “1.000” in “Neues Eigentum anlegen” | [before](docs/assets/design/ownership-share-notation/before-refusal-1280.png) · [after](docs/assets/design/ownership-share-notation/after-refusal-1280.png) | [before](docs/assets/design/ownership-share-notation/before-refusal-360.png) · [after](docs/assets/design/ownership-share-notation/after-refusal-360.png) |
| “Eintrag korrigieren” of a stored 12.125000 | [before](docs/assets/design/ownership-share-notation/before-correction-1280.png) · [after](docs/assets/design/ownership-share-notation/after-correction-1280.png) | [before](docs/assets/design/ownership-share-notation/before-correction-360.png) · [after](docs/assets/design/ownership-share-notation/after-correction-360.png) |

### A unit's MEA typed with a thousands dot

The unit form on the property page (“+ Neue Einheit”, “Bearbeiten”) takes the MEA as a whole number. A text like
“1.000” is one thousand in German writing and 1 as a decimal, so the API refuses it, and every text of the same
shape (“10.000”, “1.000.000”), with “Der MEA-Anteil „1.000“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl
ohne Punkt: 1000.” instead of storing 1; the number in the sentence is derived from the typed text. The refusal is
the `.error-text` line with `role="alert"` under the “MEA (Miteigentumsanteil)” field, which carries `aria-invalid`
and `aria-describedby`, and not the line above the page; the form stays open with what was typed, nothing is saved,
and the line goes away with the next keystroke in the field. The edit form opens a stored MEA as a whole number
(“250”, where the API lists “250.000000”), so saving another field of the unit never sends a dot.

Synthetic WEG object “Sonnenhof” with a confirmed scale of 1.000.000 on the shared test database at 1280 × 900 and
360 × 900; before is the old code (it saves the unit with the MEA 1, listed as “1.000000 / 1.000.000”, and the edit form
opens “250.000000”; the sideways-scrolling list hides that column at 360 px). The old code saves “10.000” as 10 and closes
the form, so the last row has an after picture only:

| Screen | Desktop before / after | 360 px before / after |
| --- | --- | --- |
| “1.000” in “Neue Einheit anlegen” | [before](docs/assets/design/unit-mea-notation/before-refusal-1280.png) · [after](docs/assets/design/unit-mea-notation/after-refusal-1280.png) | [before](docs/assets/design/unit-mea-notation/before-refusal-360.png) · [after](docs/assets/design/unit-mea-notation/after-refusal-360.png) |
| “Einheit bearbeiten” of a stored MEA of 250 | [before](docs/assets/design/unit-mea-notation/before-edit-1280.png) · [after](docs/assets/design/unit-mea-notation/after-edit-1280.png) | [before](docs/assets/design/unit-mea-notation/before-edit-360.png) · [after](docs/assets/design/unit-mea-notation/after-edit-360.png) |
| “10.000” in “Einheit bearbeiten” | [after](docs/assets/design/unit-mea-notation/after-edit-refusal-1280.png) | [after](docs/assets/design/unit-mea-notation/after-edit-refusal-360.png) |

### Tenant advance modes

Lease and rent-change forms offer “Vorauszahlungsart”. “Gemeinsam inkl.
Heizkosten” shows one “Betriebskosten-Vorauszahlung inkl. Heizkosten (EUR)”
field. “Betriebs- und Heizkosten getrennt” shows the operating and heating
amounts, with heating initially zero. An existing lease with no stored
choice can retain “Bisherige Vorauszahlungsart”. Dates prefill the mode and
amounts from the same rate. The history and rent account mark a combined
amount “inkl. Heizkosten”. The rent-change dialog scrolls within the viewport
on short or narrow screens.

Statements show one combined credit when the rate includes heating. Separate
rates show the operating and heating credits, both component balances, and
the overall balance. The mixed-year statement lists attributable combined,
operating, and heating credits separately and shows the overall balance.
Payments spanning both modes without a component assignment appear as
“Vorauszahlungen ohne Aufteilung” in the result and PDF. If these payments
appear alongside component credits, the detail summary labels the amount
“Vorauszahlungen”. A draft without calculated lines uses the same neutral
summary label until the calculation supplies the breakdown.
Legacy statements with zero heating advance and no allocated heating cost
lines retain “Geleistete Vorauszahlungen”. Existing payment totals and
MANUAL/DERIVED sources still apply. The derivation action fills the recorded
totals. An entered manual combined amount supplies zero for a previously
unknown separate heating amount.

The create form and detail editor share `parseGermanAmount` in `lib/germanAmount.ts`:
both advance fields accept German amounts such as `1.080,00` and API decimals such as
`1080.00`, sent as cent-exact decimal strings. Invalid input (for example `1,080.00`
or `abc`) stays in the field and prevents submission, with the linked German error
“Bitte geben Sie die Betriebskosten-Vorauszahlung als gültigen EUR-Betrag ein.” or
“Bitte geben Sie die Heizkosten-Vorauszahlung als gültigen EUR-Betrag ein.”
The detail page and the advance proposal render their amounts through `formatMoney`
(see "Number, money, date and size formats"). The advance proposal
uses its own payload, including the lease's advances valid on the acceptance date, and shows the previous amounts.

Synthetic records at 1280 and 360 px show the €990 monthly charge and €20
annual balance. The baseline uses the two advance amounts. The updated view
uses the €240 combined amount.

| View | Before 1280 | After 1280 | Before 360 | After 360 |
|---|---|---|---|---|
| Lease | [Before](docs/assets/design/advance-modes/lease-before-1280.png) | [After](docs/assets/design/advance-modes/lease-after-1280.png) | [Before](docs/assets/design/advance-modes/lease-before-360.png) | [After](docs/assets/design/advance-modes/lease-after-360.png) |
| Dated rate | [Before](docs/assets/design/advance-modes/change-before-1280.png) | [After](docs/assets/design/advance-modes/change-after-1280.png) | [Before](docs/assets/design/advance-modes/change-before-360.png) | [After](docs/assets/design/advance-modes/change-after-360.png) |
| Rent account | [Before](docs/assets/design/advance-modes/ledger-before-1280.png) | [After](docs/assets/design/advance-modes/ledger-after-1280.png) | [Before](docs/assets/design/advance-modes/ledger-before-360.png) | [After](docs/assets/design/advance-modes/ledger-after-360.png) |
| Statement | [Before](docs/assets/design/advance-modes/statement-before-1280.png) | [After](docs/assets/design/advance-modes/statement-after-1280.png) | [Before](docs/assets/design/advance-modes/statement-before-360.png) | [After](docs/assets/design/advance-modes/statement-after-360.png) |

The date defaults to the day after the settlement period ends. Changing it refetches the
proposal; acceptance stays disabled until the returned `accept_from` matches the selected date.
A combined rate proposes one amount with the full cost basis and shows “Die gemeinsame
Vorauszahlung wird geändert.” An explicit separate rate shows both amounts and bases
with “Beide Vorauszahlungen werden geändert.” A legacy rate retains its existing display
when both heating amounts are zero. Acceptance creates one rent change and names the
amounts it saved. Existing form grids,
wrapping labels and horizontally scrollable tables apply at 360 px. Lease and
rent-account form controls stay within their grid cells with long tenant names.

### Property settlement periods

Statement summaries display non-financial notice lines across both columns,
without a second amount. Booked NK payments wholly outside the lease show
“Nicht angerechnet: Zahlungen außerhalb des Mietverhältnisses: X €”, with German
money formatting. Drafts and finalized statements use their persisted lines;
the PDF carries the same notice. Before-start payments appear on the statement
containing the lease start; after-end payments appear on the statement containing
the lease end, once each. Long notices wrap at 360 px.
Captures show the open-tenancy draft before entering the lease end and a newly
created lease-clipped statement afterwards at
[1280 px before](docs/assets/settlement-period/statement-notice-before-1280.png),
[1280 px after](docs/assets/settlement-period/statement-notice-after-1280.png),
[360 px before](docs/assets/settlement-period/statement-notice-before-360.png) and
[360 px after](docs/assets/settlement-period/statement-notice-after-360.png).

Property forms and details call the existing start-month setting "Beginn des
Abrechnungszeitraums". `MonthSelect` lists „Januar“ through „Dezember“. The adjacent
recurring bounds name both months, for example April through March. The API still receives 1–12.
In prose and tables write „März 2027“ for a month with a year. Concrete dates remain in labelled date controls. Statement and batch forms offer
backend period labels (`2025`, `2025/2026`) and prefill both dates while retaining
free date entry. Statement and batch defaults use the backend's most recent
completed property period; offers never include a period that has not ended.
Automatic prefill requires both date fields to be empty, so a
delayed offer never replaces user-entered dates. Explicitly choosing an offer sets
both dates. Single-statement offers intersect the property's dates with the
selected lease's inclusive dates, omit empty intersections and show the actual
span beside the label (e.g. `2025 · 01.01.2025 – 30.09.2025`). Changing the lease
resets both date fields and loads its clipped offers. Batch offers retain the
property dates; creation clips each lease separately. Changing the property
resets the period selection. Plan forms
use a start year and the same offers; their prefilled date controls remain editable
for mid-year accounting scopes and gap-closing transition plans.
Batch results show per-lease straddling errors with unit and tenant labels alongside
the created and already-existing counts.
The WEG statement form adopts the selected plan's persisted dates. The previous-
actuals dialog accepts the property's prior period and does not predict calendar-
year dates. Forms constrain long selects to their grid cells at 360 px.

Before/after property, statement and plan form captures, plus batch and WEG captures,
are in [docs/assets/settlement-period/](docs/assets/settlement-period/), taken on
the disposable database with synthetic records in "Test Hausverwaltung" and
"Verwaltung Alpha" (lease-clipped statements).
The `*-before-review-*` files preserve the prior statement and plan captures;
their refreshed `*-after-*` files show completed November periods and editable
plan dates. Batch captures show per-lease errors beside the actual result counts.
The `statement-before-clipping-*` captures preserve the checked-in November-period
baseline; refreshed `statement-after-*` captures show the selected lease's clipped
span at 1280 px and 360 px.

### Tenant statement draft: deleting it (#556)

The button group „Abrechnung bearbeiten“ of a draft (`SettlementDetailPage`) ends with „Entwurf löschen“
(`btn btn--danger`, after „Finalisieren“), for administrators and clerks only. A destructive `useConfirm` dialog names
what goes: „Entwurf der Betriebskostenabrechnung für <Mieter>, <Einheit>, <Zeitraum> endgültig löschen? Der
Entwurf wird mit seinen Eingaben entfernt, das lässt sich nicht rückgängig machen. Für diesen Zeitraum kann
danach eine neue Abrechnung angelegt werden.“ While the request runs the button reads „Wird gelöscht…“ and
is disabled. The result is reported where the user lands, on the statement list, as a
save confirmation above the table. It says „Der Entwurf für <Mieter>, <Einheit>, <Zeitraum> wurde gelöscht.“, or
„… war bereits gelöscht.“ when another tab was faster (the API answered 404). The message travels in the
router state and is dropped from the history entry at once, so a reload shows none.

A draft whose „Datengrundlage“ was confirmed, that was calculated or that sits in an Abrechnungskreis is
offered the same button and the same confirmation: the confirmation, the calculated result and the
Abrechnungskreis assignment are working data of the draft and go with it (migration 0224). The question
stays as it is; it promises only what is true for every draft, that the draft goes with its inputs and that
a new statement can be created for the period afterwards.

A draft that cannot be deleted shows the German sentence of the API (`delete_restriction`) as a muted line in
the same group instead of the button, and only for the two kinds that stay: a draft that a payment names
(„Auf diesen Entwurf verweist eine Zahlung. Solange sie auf ihn verweist, kann der Entwurf nicht gelöscht
werden; eine gebuchte Zahlung bleibt unverändert erhalten.“) and one that an allocation correction names as
affected („Eine Korrektur der Kostenzuordnung hat diesen Entwurf als betroffen vermerkt. Dieser
aufbewahrungspflichtige Vermerk verhindert das Löschen.“); the draft of a correction run keeps its own
sentence. A refusal at click time shows the red „Fehler:“ banner of the group and takes the button away.
Finalized and replaced statements show neither. No sentence says any more that confirming or calculating
keeps a draft.

Synthetic drafts of two tenants of one rental property on the shared test database, the first with a
confirmed data basis that was calculated (second row) or that a payment names (third row); the page scrolls
inside the app shell, so the captures are centred on the button group. The first PR of #556 showed the
sentence about a confirmed data basis instead of the button (`after-detail-reason-*` in the history of this
folder); that state no longer exists.

| View | 1280 px | 360 px |
|---|---|---|
| Before the first PR of #556, draft detail (no deletion) | [View](docs/assets/design/settlement-draft-delete/before-detail-draft-1280.png) | [View](docs/assets/design/settlement-draft-delete/before-detail-draft-360.png) |
| Draft detail, nothing confirmed (button) | [View](docs/assets/design/settlement-draft-delete/after-detail-draft-1280.png) | [View](docs/assets/design/settlement-draft-delete/after-detail-draft-360.png) |
| Draft detail, data basis confirmed and calculated (button) | [View](docs/assets/design/settlement-draft-delete/after-detail-calculated-1280.png) | [View](docs/assets/design/settlement-draft-delete/after-detail-calculated-360.png) |
| Draft detail, a payment names the draft (sentence, no button) | [View](docs/assets/design/settlement-draft-delete/after-detail-payment-1280.png) | [View](docs/assets/design/settlement-draft-delete/after-detail-payment-360.png) |
| Before, statement list | [View](docs/assets/design/settlement-draft-delete/before-list-1280.png) | [View](docs/assets/design/settlement-draft-delete/before-list-360.png) |
| After, list with the result of a deletion | [View](docs/assets/design/settlement-draft-delete/after-list-deleted-1280.png) | [View](docs/assets/design/settlement-draft-delete/after-list-deleted-360.png) |

### Permissions area

`/berechtigungen` has one admin navigation entry, a kit card overview and wrapping section
navigation: **Übersicht**, **Teamrechte**, **Bestand prüfen**, **Offene Prüfungen**.
Contact and building-data permissions are text links from the area. Altquellen and
Seitenauszüge retain their existing navigation.

The overview reads the confirmed source-security status separately from the inventory.
One shared label map supplies **Vorbereitung**, **Zugriffsregeln aktiv**, **Aktionen pausiert**;
raw state codes are never visible. Each state explains staff access and the next action.
Unavailable status hides the advice; unavailable inventory hides its counts. Reload clears
previous results. Counts use German grouping, may overlap and never certify readiness.

Teamrechte contains the existing accounting scopes and grants. Bestand prüfen retains the
inventory, runtime budget, versioned coverage, retention decision and guarded activation/pause
control. Offene Prüfungen groups the existing source-review and two quarantine lists; each
labels its page count as **N geladen** and, while a continuation exists,
**weitere verfügbar**. Quarantine lists explicitly include already-reviewed observations;
loaded counts are not open-review totals. Existing grant forms and immutable receipts
keep their own confirmation/retry rules.
The entries of a versioned coverage stand, of its decision and of a grant proposal call records and
team members by name, never by id or raw JSON: a record the administrator may not read shows
„Bezeichnung nicht verfügbar“, and a member has one line with the rights of all grants together
(„Freigabe widerrufen“ when every grant is revoked). The chosen stand is named by its date.
„Freigabevorschlag verbindlich annehmen“ and „Altbestandsentscheidung speichern“ stay disabled until
all pages of the stand and the names of the referenced team members have loaded. Acceptance also
requires every proposed area to be present. Saving requires all pages of the decision. A loaded
record marked „Bezeichnung nicht verfügbar“ counts as present. A message next to each disabled
action asks the administrator to load the remaining entries.
The legacy-source page and declaration publication dialog read the same live admin
status and shared state descriptions as the overview, with loading and unavailable states.
Clerks see no admin review link; the combined reviews list omits its self-link.
Section navigation wraps at 360 px; every table stacks its rows and identifiers wrap.
Old source-review, preparation, quarantine and scope-detail routes redirect with their detail
references preserved. See [the operations guide](docs/operations/accounting-scope-setup.md).

### Settings, access and sign-in (#1519)

Group P6 is the last group of #1401: „Einstellungen“, „Benutzer“, the permission pages, the data-domain pages, the source and
quarantine lists, the scope controls and the public sign-in pages. Every table is a `DataTable`; the lists with many columns
(users, invitations, scopes, grants, source and quarantine lists) are `wide="xl"` and stack below 1280 px. A cell without a
heading (the row's actions) carries `data-label=""`, so a stacked row shows no empty caption. Names, e-mail addresses,
scope names, references and file names go through `BreakableText`; the walk uses a 70-character word in each of them.
A key/value group (the overview counts of the permission area, the runtime budget, the preparation status) is a `DataTable`
without a header row (`staticRows`, a row header and its value), not a definition list, so the label column has the same
width on every page.

The page owns 24 px between its sections (`grid gap-6 [&>*]:!my-0`); a card owns 16 px between its parts (`card grid gap-4`),
a fieldset 16 px between its fields. Caption and field are 6 px apart, a checkbox and its caption or the capability boxes of
a grant (`.scope-capabilities`) are 8 px apart, and a hint under a field is its own line 8 px below it. „Exportarchiv“ and
its file field are one caption group. „Daten importieren“ says why it is disabled instead of staying silent. The model
choices of „KI für Ihre Organisation“ show their full text in the list; the empty entry reads „Bitte Modelle laden und auswählen“
before the models are loaded and „Bitte wählen“ (required) or „Kein Modell“ afterwards.

The refusal of a page that only the owner and the administrators may use is one warning notice
(`components/AdminOnlyNotice.tsx`, „Zugriff nur für Inhaber/Admin.“) on the users page, the permission pages, the data-domain
pages and the quarantine lists, under the page title; a page without tabs (the data-domain pages) keeps its `h1` above the notice. A failed list or lookup is an error notice with „Erneut laden“ (`ListState`); a saved
setting is a save confirmation with „Schließen“. The footer of the deletion dialog puts the primary „Abbrechen“ before the destructive „Löschung bestätigen“, like every destructive decision, and the dialog keeps the 8 px inset of the others on a phone.
The tabs of the permission area (**Übersicht**, **Teamrechte**, **Bestand prüfen**, **Offene Prüfungen**) are links with the
button look, 44 px high, and wrap at 360 px. The scope lists and headings, and the visual-disclosure list and its page, show the
management word („WEG“, „Mietobjekt“, „SEV“) of `managementLabel`, never the raw scope code.

A failure that reaches the screen is worded by the shared client, never by the browser: a request that got no answer (offline, server
down) reads „Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.“ (`errorMessage`; the
public pages use `refusalMessage`, which also keeps the server's own German refusal and falls back to the page's wording for any
other failure), and a refused request reads the server's German text. „Failed to fetch“ and its siblings are never shown; a source
scan in `lib/groupButtons.test.ts` fails when a file of the group renders a caught error's `.message`, `String(error)` or `${error}`.
The USD limit of the budget table is a decimal with a comma (`formatDecimal`, „0,05 USD“); the `decimals` check of the walk reads
a dot decimal before „USD“ as it does one before „€“, „%“ and „m²“.

A refusal stands where the action was pressed, inside the screen without scrolling: directly above the button of a long
form („Benutzer anlegen“, „Einladung senden“, „Modelle laden“, „KI-Einstellungen speichern“, the second-factor steps), at
the button of a card whose work is far from it (reload of the budget rule, the access mode, the retention decision and the
grant proposal), in the row of a row action (invitations, grants), under the last field of the dialog „Passwort ändern“ (its
confirmation too, so no field moves), inside the open withdrawal of a visual disclosure, and
above „Weitere laden“ when a further page does not arrive (`MoreResults` with `error`; the top of a list keeps the failed
first page). The refusal of an unconfirmed AI key stands at its confirmation box and takes the focus, which brings it into
view. Every such notice carries `inView` (`ui/notice.tsx`): it scrolls the nearest amount that shows it, so a button at the lower
edge of the screen does not keep its message outside. Everywhere else the shared handler does it („Choices, disclosures and field
feedback“). A list or card that failed to load stands in place of its content and does
not move the page; pressing its „Erneut laden“ and failing again brings the message into view. A repeated refusal of a public form is
a new message that takes the focus. The users page confirms with „Benutzer <E-Mail> angelegt.“, „Benutzer <E-Mail> gespeichert.“ and
„Passwort von <E-Mail> zurückgesetzt.“. The refusal scenario of `features/design/p6.feature` checks this at 1280 and 360 px on a lost connection with the button at
the lower and at the upper edge, and `lib/groupButtons.test.ts` fails for a new error notice of the group that does neither.

Guards: `features/design/p6.feature` walks every route of the group at 1280, 1024 and 360 px with the long values above and the
whole check set; the public routes (`/login`, `/signup`, `/signup/confirm`, `/setup`, `/zweiter-faktor`,
`/passwort-vergessen`, `/passwort-zuruecksetzen`, `/einladung`) run without the `frame` check, since they have no app shell.
`lib/designDebt.test.ts` holds every screen group at zero.

### Manual problem reports

`UsersPage.tsx` places an outline kit Button **Problem melden** above the administrator's
user form. It opens the existing kit Dialog, titled **Problem melden**, with German
Sie-form disclosure of metadata/counts and excluded personal data. It states **Es wird
nichts automatisch gesendet** and asks the user to review and attach the package manually.
The disclosure limits error records to the organization's live API workers in one
container and explains that a worker restart can make its records unavailable.
The support link **Problem im Issue-Tracker melden** comes from `HV_SUPPORT_URL`; the
last remembered server-error request ID appears separately, wraps long IDs, and is never
added to the URL. A failed link lookup is an inline alert; reopening retries it.

**Diagnosepaket herunterladen** is the primary action. During collection it reads
**Diagnosepaket wird erstellt…** and disables duplicate downloads. Failure remains an
inline `role="alert"` and permits retry. Success says only that the download started
(`role="status"`). The dialog remains keyboard-operable and dismissible; completing a
request after dismissal or session replacement cannot initiate a download. Content
scrolls inside 90vh and fits the existing narrow-screen dialog. No new tokens or CSS
components are introduced. See [reporting instructions](DEPLOY.md#diagnostics-and-reporting-a-problem).

### Responsive behaviour (down to 360 px)

Verify screens at 360 px with long German names, four-digit amounts and many rows. The page must not
scroll sideways; wide tables stay within their own horizontal scroll container. Long page headings
wrap when a single word exceeds the available width.

| Width | Behaviour |
|---|---|
| Below 900 px | Menu and drawer, single-column form grid, property cards, 16 px field text |
| From 900 px | Horizontal navigation row, property table, 15 px fields |
| From 1024 px | Two-column work layouts where the journey uses them |

Phone rules use `max-width: 899.98px`. The remaining narrower exceptions have
specific owners and reasons in `frontend/src/lib/designExceptions.json`.

Wide tables use `overflow-x-auto` (`MandatePage.tsx`) or stack (`DataTable wide`). Long
content uses shrinkable grid columns and `overflow-wrap: anywhere` on Heute and in
settlement details. Property details keep the units table in an `overflow-x-auto`
container, wrap the unit actions, and allow upload fields to shrink; the upload action
fits the card below 480 px. On the dashboard, “Fällig” stays on one line while the
page count wraps. Completion, pagination and the retry button in the load error
alert use the existing `.btn` style.
The dashboard's rent KPI form allows its labels to shrink so long property options
stay within the card, including before a property is selected.

The populated `/kosten` list uses `card overflow-x-auto`: its seven columns remain
available by scrolling within the card at 360 px. Dates, categories, properties,
amounts, status, source and keyboard-reachable `Details` links retain their existing
content. Filtering and opening the creation form keep this table containment.
Creation-form selector sizing is tracked separately in #284.

The annual overview, Anlage V and DATEV preview on `/berichte` use `DataTable`.
Narrow rows stack labels and values. The DATEV form groups period and account
fields in grids, with each caption above its control. Categories and payment types
use German names. The preview spells out „Soll“ and „Haben“. The CSV retains
the original export values. A warning explains the risk of duplicate imports.

The dunning notice detail puts `Hauptforderung` and `Zinsen` first in its frozen
interest table, and `Offen`, `Soll`, `Ist` before period and type in its arrears
table. Monetary cells stay unbroken; principal, interest and open amounts are
readable in the initial table viewport at 360 px. Remaining descriptive columns
use the existing horizontal scroll containers. Desktop keeps the complete tables.
New rent and operating-advance interest rows show their frozen `Zinsbeginn` as
`TT.MM.JJJJ` beneath the principal, visible without horizontal scrolling at
360 px. Legacy rows without that stored date show no inferred start date.
Both `Ausgestellt am` locations show the persisted instant as `TT.MM.JJJJ, HH:MM Uhr`
in `Europe/Berlin` through `formatDateTime`, with two-digit day, month, hour and
minute. The API supplies ISO with a timezone.
Existing frozen values and issued PDFs retain their stored contents. New rent
and operating-advance PDFs also name the stored interest start explicitly.

Synthetic April notices from the shared test database; the captures show actual
issue times on 5 November 2026 and the explicitly stored 8 April interest start:

| Dunning notice detail | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-notice/before-1280.png) | [View](docs/assets/design/dunning-notice/before-360.png) |
| After | [View](docs/assets/design/dunning-notice/after-1280.png) | [View](docs/assets/design/dunning-notice/after-360.png) |

A tenant notice's `Eingefrorene Zinsberechnung` card names the applied premium and the usage it
follows from in one sentence below `Basiszinssatz + N Prozentpunkte (§ 288 Abs. 1|2 BGB)`; the
`Verzugszinsen` paragraph of the PDF carries the same sentence. For a commercial unit: „Der Aufschlag
richtet sich nach der Nutzung der Einheit: Die Einheit wird gewerblich genutzt, deshalb wurden 9
Prozentpunkte angewendet (Annahme: kein Verbraucher). Für jede andere Einheit gelten 5
Prozentpunkte.“ For any other unit: „… Die Einheit wird nicht gewerblich genutzt, deshalb wurden 5
Prozentpunkte angewendet. Für eine gewerblich genutzte Einheit gelten 9 Prozentpunkte (Annahme:
kein Verbraucher).“ A notice that stored no rule (issued earlier, and every owner notice) shows
the line without the sentence; its PDF is unchanged.

Synthetic commercial-unit notice (April rent 700,00 EUR, 600,00 EUR paid, second reminder as of
31 October 2026, 5,91 EUR interest) from the shared test database:

| Premium rule | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-premium-rule/before-9-points-1280.png) | [View](docs/assets/design/dunning-premium-rule/before-9-points-360.png) |
| After | [View](docs/assets/design/dunning-premium-rule/after-9-points-1280.png) | [View](docs/assets/design/dunning-premium-rule/after-9-points-360.png) |

A notice without a stored interest calculation (its draft was made while **Verzugszinsen automatisch berechnen**
was off) shows `Verzugszinsen` as „nicht berechnet“ in the `Beträge` card, never as „0,00 €“, and the card ends with a
muted sentence that says why: „Für diese Mahnung wurden keine Verzugszinsen berechnet. Sie werden nur berechnet, wenn
„Verzugszinsen automatisch berechnen“ unter „Mahneinstellungen“ beim Anlegen des Entwurfs eingeschaltet ist; eine später
eingeschaltete Einstellung ändert eine bestehende Mahnung nicht.“ A draft adds „Sollen Verzugszinsen enthalten sein,
löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“, an issued notice „Eine ausgestellte Mahnung ist
unveränderbar.“ The card `Eingefrorene Zinsberechnung` stays absent. A calculated interest that rounds to zero keeps its
figure „0,00 €“ and its card. The sentence wraps within the page width at 360 px.

Synthetic January rent of 400,00 EUR, a notice as of 1 March 2026 made with interest off, as a draft and issued, from
the shared test database; before the change the row read „0,00 €“ and nothing said why (the issued notice differs from
the draft only by its status and the last sentence):

| Notice without interest | 1280 px | 360 px |
|---|---|---|
| Before, draft | [View](docs/assets/design/dunning-no-interest/before-draft-1280.png) | [View](docs/assets/design/dunning-no-interest/before-draft-360.png) |
| After, draft | [View](docs/assets/design/dunning-no-interest/after-draft-1280.png) | [View](docs/assets/design/dunning-no-interest/after-draft-360.png) |
| After, issued | [View](docs/assets/design/dunning-no-interest/after-issued-1280.png) | [View](docs/assets/design/dunning-no-interest/after-issued-360.png) |

When a draft is issued, the API freezes the payment destination together with the
addressee names: the single eligible active current account (LAUFEND) with IBAN
for the notice's property and accounting scope is used automatically; with
several eligible accounts the issue refusal returns them and the detail page
shows a **Zielkonto für die Zahlung** select above the action buttons; with none,
issuance is refused with an actionable German message. The issued tenant PDF
renders the frozen `Objekt`/`Einheit` rows and the destination as `IBAN`
(with `BIC`/`Bank` when stored) instead of the generic „auf unser Konto“.
Previously issued notices keep their established rendering. The PDF was
inspected through text extraction with long synthetic names and addresses;
native mobile PDF gestures and printer output remain untested.

| Dunning destination selection | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-destination/before-1280.png) | [View](docs/assets/design/dunning-destination/before-360.png) |
| After | [View](docs/assets/design/dunning-destination/after-1280.png) | [View](docs/assets/design/dunning-destination/after-360.png) |

A draft whose level moved since it was made (another notice for the same items was issued meanwhile) is
refused at issue and stays a draft with both buttons usable. The detail page shows the API's sentence in its
red `Fehler:` banner and scrolls the banner into view, because the buttons end a long page and the banner
stands above the first card: „Seit dem Anlegen dieses Entwurfs hat sich geändert, wie oft dieselben
Positionen schon angemahnt wurden: Der Entwurf ist als Mahnstufe 1 angelegt, wäre jetzt aber Mahnstufe 2.
Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“ It wraps within the page width at 360 px.

Synthetic January rent of 700,00 EUR with two drafts for it, the first issued, from the shared test
database; before the change the second draft was issued as a second `Zahlungserinnerung`:

| Draft whose level moved | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-draft-level/before-1280.png) | [View](docs/assets/design/dunning-draft-level/before-360.png) |
| After | [View](docs/assets/design/dunning-draft-level/after-1280.png) | [View](docs/assets/design/dunning-draft-level/after-360.png) |

A tenant draft whose open principal differs from what the lease account holds open when the draft is issued (a payment, a
refund or a Storno booked after the draft, a rent change, a lease that ends, or a part month that a draft without an
Abrechnungskreis cut) is refused at issue the same way: it stays a draft with both buttons usable, and the red
`Fehler:` banner shows the API's sentence, which names the item, the amount demanded and the amount open in the account.
The sentence says only what is always true, that the draft and the account disagree, never that something changed since
the draft was made: „Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für Kaltmiete 01/2026 700,00 €, im
Mietkonto sind dafür 400,00 € offen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“ A draft without an
Abrechnungskreis that was made before it stored its period (#1070) is read over whole calendar years, so its sentence
ends with one more sentence, „Wählen Sie dabei als Zeitraum ganze Monate.“; a draft that stores its period (every
draft made since, with or without an Abrechnungskreis) does not get it. Where nothing can be assigned to make the same draft
issuable, the sentence asks for a new draft: when the lease account holds no single position for an item,
„Die Mahnung stimmt nicht mit dem Mietkonto überein: Sie fordert für Kaltmiete 02/2026 700,00 €, dafür gibt es im
Mietkonto keine eindeutige Position. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“
(`dunning_item_missing`, with the whole-months sentence for a draft made before its period was stored), and when a draft
made without an Abrechnungskreis can no longer be read, „Dieser Entwurf wurde ohne Abrechnungskreis angelegt, seine Zahlungen lassen
sich jetzt aber nicht mehr sicher lesen. Löschen Sie diesen Entwurf und erstellen Sie die Mahnung neu.“
(`dunning_scope_required`). While an input of the property has no Abrechnungskreis, the banner shows the sentence of that
refusal as it is, which names what to assign and where („Das Bankkonto „…“ hat noch keinen Abrechnungskreis. Ordnen Sie
ihm unter „Bankkonten“ einen Abrechnungskreis zu …“, `SCOPE_ACCOUNT_UNCLASSIFIED`; „Für dieses Objekt gibt es noch
Zahlungen, Kosten, Abrechnungen oder Wirtschaftspläne ohne Abrechnungskreis. Prüfen Sie diese unter „Berechtigungen“ →
„Bestand prüfen“ …“, `SCOPE_INPUTS_UNCLASSIFIED`), and a refusal of the read that has no sentence of its own asks for the
open assignments first: „Die Mahnung kann nicht ausgegeben werden, weil sich die Zahlungen seit dem Anlegen des Entwurfs
nicht sicher lesen lassen. Erledigen Sie zuerst die offenen Zuordnungen unter „Berechtigungen“ → „Bestand prüfen“ und
geben Sie die Mahnung danach erneut aus.“ (`dunning_payments_unknown`). The page lists these codes (`SHOWN_REFUSALS`) and
shows the API's sentence; the sentences wrap within the page width at 360 px, and before the page listed them it showed
the generic sentence about the notice's status instead.

An owner draft is refused at issue by the same rule and with the same codes (#1065): the page shows the same banner with
the sentence of the API, which says „Eigentümerkonto“ in place of „Mietkonto“ and names the Hausgeldvorschuss or the
Sonderzahlung (with its due date) the draft demands: „Die Mahnung stimmt nicht mit dem Eigentümerkonto überein: Sie fordert
für Hausgeldvorschuss 03/2026 400,00 €, im Eigentümerkonto sind dafür 300,00 € offen. Löschen Sie diesen Entwurf und
erstellen Sie die Mahnung neu.“ The Soll of an owner draft is frozen, so its sentence never carries the whole-months
sentence. No screen changes for it: the banner, its position above the buttons and its wrapping at 360 px are the ones
above.

A refund or payout booked without a year (#1187) is one item per value date, and its due date is what tells two of them
apart: the „Rückstandsaufstellung“ of a draft or of a notice issued under this rule reads „Fällig am 10.03.2026“ in the
„Periode“ column where a dated row reads its month („2026/03“), and the arrears table of the letter reads it in the
„Zeitraum“ column. Such an item stores no year at all (`period_year` null) and its value date; an item without a stored date
keeps „—“ on the page. A notice issued before stores the year 0 and the first of January of the year it was made in for
the same booking, and is a document: its page keeps „—“ and its letter keeps „0“ in the period cell, as issued. The sentence
of a refusal names a new item „Hausgeldvorschuss (fällig am 10.03.2026)“, as it names a special levy.

Synthetic January rent of 700,00 EUR with a draft made without an Abrechnungskreis and 300,00 EUR paid after it, and a
second lease whose February draft (also without an Abrechnungskreis) was made before the lease ended, from the shared
test database, taken before #1070 stored the period of such a draft (the draft was then read over whole
calendar years), so both banners end with the sentence about whole months, which only a draft made before that carries now:

| Draft refused at issue | 1280 px | 360 px |
|---|---|---|
| Before (generic sentence) | [View](docs/assets/design/dunning-draft-principal/before-moved-1280.png) | [View](docs/assets/design/dunning-draft-principal/before-moved-360.png) |
| After, amount moved | [View](docs/assets/design/dunning-draft-principal/after-moved-1280.png) | [View](docs/assets/design/dunning-draft-principal/after-moved-360.png) |
| After, item no longer in the account | [View](docs/assets/design/dunning-draft-principal/after-missing-1280.png) | [View](docs/assets/design/dunning-draft-principal/after-missing-360.png) |

Under **Mahnungen**, the collapsible **Mahneinstellungen** card contains three
labelled EUR fields and **Verzugszinsen automatisch berechnen**. The card uses
the standard responsive form grid, with fees stacked at 360 px. The fees open in
the notation of „Money input“ (`2,50`, `1.250,00`) and accept `2,50`, `1.250,00` and
`2.50`; text that is no non-negative amount keeps the field and shows „Mahngebühr Stufe 2 (EUR): Bitte
eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.“ (`role="alert"`)
instead of saving. Organization
administrators can save the form and receive an inline confirmation. Other members
can read the fees and switch state. New individual notices and batch previews use
the saved organization policy. The batch form uses the same responsive grid; its
„Mindestrückstand (EUR) *“ reads the same notation and, while the text is no non-negative
amount, shows the same message with its label and keeps „Mahnlauf prüfen“ disabled.

From 60 days before the stored statutory base-rate table ends, the card shows
every member the notice „Der amtliche Basiszinssatz ist nur bis 31.12.2026
hinterlegt. Mahnungen mit Verzugszinsen sind danach erst mit dem nächsten Update
möglich.“ until a release extends the table; it wraps at 360 px.

| Base-rate coverage notice | 1280 px | 360 px |
|---|---|---|
| With stored table ending 31.12.2026 | [View](docs/assets/design/dunning-settings/base-rate-notice-1280.png) | [View](docs/assets/design/dunning-settings/base-rate-notice-360.png) |

The note under the fees of the card says what they are for: „Die Mahngebühren gelten nur für Mieter.
Mahnungen an Eigentümer berechnen die Gebühr, die die Eigentümer der WEG beschlossen haben und die am
Objekt hinterlegt ist, sonst keine Gebühr. Die Einstellungen gelten für neue Einzelmahnungen und
Mahnläufe. Die Voreinstellung für Stufe 1 beträgt 0,00 €.“ It wraps at 360 px.

**Reminder fees of owners, held at the property (#1054).** The property page of a WEG or mixed (MISCH)
property has a card **Mahngebühren für Eigentümer** between „Objektdaten“ and the units (other
management types do not show it). A muted sentence says that the fee per dunning level is the one the
owners of the WEG resolved, that without a held fee a reminder to an owner of this property carries no fee
(0,00 €) and that the fees of the Mahneinstellungen apply to tenants only. The card holds one row per level
in the standard responsive form grid (two columns from 480 px, stacked below): the money field „Gebühr
Stufe 1 – Zahlungserinnerung (EUR)“ (and „Stufe 2 – Mahnung“, „Stufe 3 – Letzte Mahnung“; it follows
„Money input“, so `5,00`, `5.00` and `1.250,50` are read, the stored amount pre-fills as `1.250,50`) and
the date input „Beschluss vom (Stufe n)“ next to it. An empty level shows the placeholder „nicht
beschlossen“; a level that was saved as `0,00` shows `0,00` and its date (a resolved fee of nothing, not an
empty level). The administrator saves all levels with one button **Mahngebühren speichern** and receives
the inline confirmation „Mahngebühren gespeichert.“ (`role="status"`); other members see the same fields
read-only and no button. A level needs both an amount and a date: „Stufe 2: Bitte das Datum des
Eigentümerbeschlusses angeben.“; a negative or three-decimal amount is refused in the form with „Gebühr
Stufe 2: Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.“ (the API
answers the same case with „Mahngebühr Stufe 2: Bitte einen Betrag ab 0,00 € mit höchstens zwei
Nachkommastellen eingeben.“), and a held fee cannot be emptied, only changed: „Stufe 2: Eine hinterlegte
Gebühr lässt sich ändern, zum Beispiel auf 0,00 €, aber nicht leeren.“ For a future resolution date, the server
returns a message naming the field (#1191), for example
„Beschluss vom (Stufe 1): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen.“
The card shows this and other errors in its `role="alert"` line and keeps what was typed.
The fee line of a notice that used a held fee reads „Mahngebühr (Beschluss vom 12.03.2026)“
on the notice page and in the PDF; every other notice keeps „Mahngebühr“ (page) and „Mahngebühr (Stufe n)“
(PDF).

| Reminder fees of owners | 1280 px | 360 px |
|---|---|---|
| Property page, before | [View](docs/assets/design/weg-dunning-fee/property-before-1280.png) | [View](docs/assets/design/weg-dunning-fee/property-before-360.png) |
| Property page, after (level 2 held) | [View](docs/assets/design/weg-dunning-fee/property-after-1280.png) | [View](docs/assets/design/weg-dunning-fee/property-after-360.png) |
| Mahneinstellungen note, before | [View](docs/assets/design/weg-dunning-fee/settings-before-1280.png) | [View](docs/assets/design/weg-dunning-fee/settings-before-360.png) |
| Mahneinstellungen note, after | [View](docs/assets/design/weg-dunning-fee/settings-after-1280.png) | [View](docs/assets/design/weg-dunning-fee/settings-after-360.png) |
| Notice of an owner, before (fee 2,50 €) | [View](docs/assets/design/weg-dunning-fee/notice-before-1280.png) | [View](docs/assets/design/weg-dunning-fee/notice-before-360.png) |
| Notice of an owner, after (Beschluss vom 12.03.2026) | [View](docs/assets/design/weg-dunning-fee/notice-after-1280.png) | [View](docs/assets/design/weg-dunning-fee/notice-after-360.png) |

Synthetic records on the test database; the „before“ notice is a notice with a fee of 2,50 € made with the
free override fee, which is stored like a notice of the earlier rule.

When the calculation requires an accounting scope and none was selected,
the existing error above **Neue Mahnung anlegen** says „Wählen Sie einen
eindeutigen Abrechnungskreis und prüfen Sie noch nicht zugeordnete Daten,
bevor Sie die Zahlungen berechnen.“ The form keeps its inputs for retry
and no draft is created.

| Required accounting scope refusal | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-scope-refusal/before-1280.png) | [View](docs/assets/design/dunning-scope-refusal/before-360.png) |
| After | [View](docs/assets/design/dunning-scope-refusal/after-1280.png) | [View](docs/assets/design/dunning-scope-refusal/after-360.png) |

A failed tenant or owner submission announces its existing error and brings it into
view if it is offscreen. The error stays above the creation card; it is fully
readable immediately after submission at 360 px and 1280 px.

| Tenant refusal immediately after submitting | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/dunning-refusal-viewport/before-1280.png) | [View](docs/assets/design/dunning-refusal-viewport/before-360.png) |
| After | [View](docs/assets/design/dunning-refusal-viewport/after-1280.png) | [View](docs/assets/design/dunning-refusal-viewport/after-360.png) |

If no owner charge is overdue, the inline error says „Für den ausgewählten
Eigentümer gibt es im gewählten Zeitraum zum Stichtag keine überfälligen
Beträge.“ The form keeps the selections for retry and brings the full message
into view without manual scrolling.

| Owner refusal immediately after submitting | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/owner-dunning-no-overdue/before-1280.png) | [View](docs/assets/design/owner-dunning-no-overdue/before-360.png) |
| After | [View](docs/assets/design/owner-dunning-no-overdue/after-1280.png) | [View](docs/assets/design/owner-dunning-no-overdue/after-360.png) |

**Owner notice per unit (#1127).** An owner notice is made for a unit, not for one owner, because the co-owners of a unit are one
party with one claim. With „Empfängertyp *“ „Eigentümer“ the form of **Neue Mahnung anlegen** asks for „WEG-Objekt *“ first (it
moved up from below the period, because the units depend on it) and then „Einheit *“, which replaced „Eigentümer *“, in the
standard responsive form grid; the form offers no way to choose a single owner. The select lists the units of the chosen property in natural number order (2 before 10) as
„Einheit 2“, with „ · <Lage>“ where the unit has a location, after the first option „Einheit wählen“. It is disabled
and empty until a „WEG-Objekt *“ is chosen and is emptied again when the property changes; the other fields are as before. The
list column „Empfänger“ and the row „Empfänger“ of the notice page show the addressee, the names of all owners of the unit as
the letter writes them, „Bernd Brandt und Carla Brandt“ (on the page prefixed „Eigentümer: “), where they showed one owner’s name;
a tenant notice and a notice made per owner before the change show their one name as before. The PDF names all owners in the
address block and the salutation (at different postal addresses one copy per address, see „One letter per postal address“ below). The refusals use the existing places: the error above the form at creation and the
„Fehler:“ card of the notice page at issue, each with the sentence of the API verbatim: „Im gewählten Zeitraum wechselten die
Eigentümer der Einheit 2 am 01.07.2026. Bitte wählen Sie einen Zeitraum davor oder danach.“ (the owners of the period differ), „Für
03/2026 sind die Eigentümer der Einheit 2 nicht bekannt.“ and, at issue of a draft made per owner before the change,
„Dieser Entwurf mahnt einen Eigentümer statt der Einheit. Bitte verwerfen Sie ihn und legen Sie die Mahnung für die Einheit
neu an.“ The form keeps its inputs after a refusal.

Synthetic WEG of the shared test database: unit 2 of Bernd Brandt and Carla Brandt, Hausgeld 40,00 EUR a month, March paid by
Bernd naming unit 2, January and February unpaid, notice as of 15 April 2026. The „before“ notice names Carla Brandt alone for
her former share of 20,00 EUR a month (principal 40,00 EUR), a row of the time before the change; the „before“ form is the one of
the refusal table above („Eigentümer *“). The „after“ pictures come from `features/dunning_owner_unit.feature`
(`VERWALINO_CAPTURE_DESIGN=1`).

| Owner notice per unit | 1280 px | 360 px |
|---|---|---|
| Before, form with „Eigentümer *“ | [View](docs/assets/design/owner-dunning-no-overdue/after-1280.png) | [View](docs/assets/design/owner-dunning-no-overdue/after-360.png) |
| After, form with „Einheit *“ filled for unit 2 | [View](docs/assets/design/dunning-unit/after-form-1280.png) | [View](docs/assets/design/dunning-unit/after-form-360.png) |
| Before, draft of Carla Brandt alone (40,00 EUR) | [View](docs/assets/design/dunning-unit/before-draft-1280.png) | [View](docs/assets/design/dunning-unit/before-draft-360.png) |
| After, draft of unit 2 (80,00 EUR, Bernd Brandt und Carla Brandt) | [View](docs/assets/design/dunning-unit/after-draft-1280.png) | [View](docs/assets/design/dunning-unit/after-draft-360.png) |
| After, list with the issued notice of unit 2 | [View](docs/assets/design/dunning-unit/after-list-1280.png) | [View](docs/assets/design/dunning-unit/after-list-360.png) |
| Before, PDF to Carla Brandt alone | [View](docs/assets/design/dunning-unit/before-pdf-1280.png) | [View](docs/assets/design/dunning-unit/before-pdf-360.png) |
| After, PDF to both owners | [View](docs/assets/design/dunning-unit/after-pdf-1280.png) | [View](docs/assets/design/dunning-unit/after-pdf-360.png) |

**One letter per postal address (#1134).** When the owners of a unit live at different postal addresses the one notice is made and
issued like any other, and its one PDF holds one copy of the letter per distinct address, each copy on a page of its own. The
header (title, issue date, level), the table of items, the summary rows with principal, fee, interest and total, the interest
section and the hints are the same on every copy. Only the row „An“ differs: it names the owners who live at the address of the
copy, with the address below the name in the small grey style of the address line. The salutation on every copy names all owners,
„Sehr geehrte/r Bernd Brandt und Carla Brandt,“. An owner without a stored address is an address of his own: his copy shows his
name and no address line. A notice whose owners share one address is one letter as before (the same bytes as a notice of #1127).
There is no form, list or page change: the refusal of such a notice, „Die Eigentümer der Einheit 2 haben verschiedene Anschriften.
Eine Mahnung an verschiedene Anschriften ist noch nicht möglich.“, is gone, and the list and the notice page show the owners
together as before. Carla Brandt lives at „Seeweg 2, 20095 Hamburg“, Bernd Brandt at „Dachweg 1, 10115 Berlin“; the other data are
those of the table above. The pictures come from `features/dunning_owner_unit.feature` (`VERWALINO_CAPTURE_DESIGN=1`, the
„before“ one with `VERWALINO_CAPTURE_STATE=before` on the previous code).

| One letter per postal address | 1280 px | 360 px |
|---|---|---|
| Before, the form refused (Bernd Brandt and Carla Brandt at different addresses) | [View](docs/assets/design/dunning-unit/before-refusal-1280.png) | [View](docs/assets/design/dunning-unit/before-refusal-360.png) |
| After, PDF copy to Bernd Brandt (Dachweg 1, 10115 Berlin) | [View](docs/assets/design/dunning-unit/after-addresses-pdf-1-1280.png) | [View](docs/assets/design/dunning-unit/after-addresses-pdf-1-360.png) |
| After, PDF copy to Carla Brandt (Seeweg 2, 20095 Hamburg) | [View](docs/assets/design/dunning-unit/after-addresses-pdf-2-1280.png) | [View](docs/assets/design/dunning-unit/after-addresses-pdf-2-360.png) |

The frozen calculation shows the statutory premium and a separate table of
**Zinsabschnitte** with the date range, amount, principal, annual and base rates
and day count. The tenant account shows fees and interest in an **Ausgestellte
Mahnungen** section below the account items. Its amounts use German currency
formatting and have no effect on Soll, Ist or Saldo. An unscoped tenant ledger
links to **Mahnungen** for older notices without a verified lease assignment.

Synthetic browser captures at 1280 px and 360 px show the same April arrears
before and after the policy change. The level-2 PDF changes from a 5.00 EUR fee
and 3.70 EUR at one rate to a saved 3.00 EUR fee and 3.64 EUR across two rates.

| Surface | 1280 px | 360 px |
|---|---|---|
| Dunning settings | [before](docs/assets/design/dunning-settings/settings-before-1280.png) · [after](docs/assets/design/dunning-settings/settings-after-1280.png) | [before](docs/assets/design/dunning-settings/settings-before-360.png) · [after](docs/assets/design/dunning-settings/settings-after-360.png) |
| Individual notice form | [before](docs/assets/design/dunning-settings/new-notice-before-1280.png) · [after](docs/assets/design/dunning-settings/new-notice-after-1280.png) | [before](docs/assets/design/dunning-settings/new-notice-before-360.png) · [after](docs/assets/design/dunning-settings/new-notice-after-360.png) |
| Issued detail | [before](docs/assets/design/dunning-settings/detail-before-1280.png) · [after](docs/assets/design/dunning-settings/detail-after-1280.png) | [before](docs/assets/design/dunning-settings/detail-before-360.png) · [after](docs/assets/design/dunning-settings/detail-after-360.png) |
| Tenant ledger | [before](docs/assets/design/dunning-settings/ledger-before-1280.png) · [after](docs/assets/design/dunning-settings/ledger-after-1280.png) | [before](docs/assets/design/dunning-settings/ledger-before-360.png) · [after](docs/assets/design/dunning-settings/ledger-after-360.png) |
| Unscoped tenant ledger history link | [before](docs/assets/design/dunning-settings/ledger-history-before-1280.png) · [after](docs/assets/design/dunning-settings/ledger-history-after-1280.png) | [before](docs/assets/design/dunning-settings/ledger-history-before-360.png) · [after](docs/assets/design/dunning-settings/ledger-history-after-360.png) |
| Dunning batch form | [before](docs/assets/design/dunning-settings/batch-before-1280.png) · [after](docs/assets/design/dunning-settings/batch-after-1280.png) | [before](docs/assets/design/dunning-settings/batch-before-360.png) · [after](docs/assets/design/dunning-settings/batch-after-360.png) |

Issued PDF renderings in A4 format
[before](docs/assets/design/dunning-settings/pdf-before.png) and
[after](docs/assets/design/dunning-settings/pdf-after.png).

### WEG plans, levies, statements, reports and meetings

The six WEG lists and their detail pages use `DataTable`. Below 900 px each row
stacks its labels and values. The wide individual statement stacks below 1024 px.
Plan, meeting and asset report overviews use row headings. The owner balance wraps
its labels above amounts at phone width. The complete snapshot SHA-256 wraps too.
The overviews of a Wirtschaftsplan, a WEG-Abrechnung and a Vermögensbericht show no engine version; their PDFs do.
A „Stichtag (bis)“ before „Zeitraum von“ is refused under that field in „Neuen Vermögensbericht anlegen“ (#1401).

The back link of a detail page („← Alle Wirtschaftspläne“, „← Alle Vermögensberichte“,
„← Alle WEG-Abrechnungen“) is `list-back-link`, a 44 px target like the other detail pages.
A stacked cell whose last line is a link (`td:has(a:not(.btn):last-child)`, in `ui/table.css` for
every table and for `wide` ones; the link may sit in a line of its own, as in the reserve ledger) keeps 12 px of padding below it instead of 6: the link's 44 px target (its
`::after`, 12 px above and below the link) then stays inside the cell. A −6 px margin below the cell takes back
the difference, so the next cell or row starts as far below the link as below any other line (34 px between two
single-line stacked rows, whether or not the first one ends in a link); `table.test.ts` keeps padding and margin in step.
The `bounds` check measures every stacked cell (`td[data-label], td[data-header]`); the
„Versand-PDF öffnen“ link in the dispatch history of a meeting is its case at 360 px, and the
design scenario seeds one mail attempt for it. A stacked cell that holds a choice (`.choice-cell`, the months
of „Hausgeld buchen“) is at least 44 px tall, as tall as its label, and shows no caption: its
cell carries `data-label=""`, so the screen-reader heading „Auswahl“ is not copied above the checkbox, which keeps
its own accessible name („Januar 2027 auswählen“). The `captions` check refuses a captioned choice cell. The
reserve ledger takes the labels of its cells from the table header, and the date of an entry stays on one line (a `whitespace-nowrap` span in its cell), however narrow the
column becomes beside a unit number of 50 characters.
The previous-year proposal's footnote states its rounding in German („kaufmännisch auf
Cent gerundet“), never as the code `HALF_UP`.

The plan editor shows the category name, including „historische Kategorie“ where
applicable, and the German distribution key, for example „Miteigentumsanteile“.
The category ID and code stay out of the caption. Hausgeld choices use written
months such as „März 2027“. Paged property, person and scope choices retain the
server's German order.

Forms follow the shared rhythm. Captions sit 6 px above controls, related controls
8 px apart, fields 16 px apart and sections 24 px apart. The container owns each
gap, including in the coverage review and mail history. Meeting status, the
§ 24 Abs. 7 WEG explanation and every error line use `Notice`. A save confirmation
(„Sonderumlage gespeichert.“, „Prüfung gespeichert. …“, „12 Zahlungen über 480,00 € gebucht.“,
„Der Korrekturentwurf wurde gelöscht.“) is a `Notice` with `confirmation` and „Schließen“; a link
in its sentence is `link underline`, and the owners without a postal address in the
invitation notice are a list of links, 8 px apart. No raw identifier reaches the screen:
a unit or owner without a readable name shows „Einheit (Bezeichnung nicht verfügbar)“
or „—“. The app asks before booking Hausgeld,
finalizing a plan, statement or report, creating a correction plan, marking a meeting
as held or deleting a draft, meeting, TOP or resolution. For irreversible actions
„Abbrechen“ is the primary button and comes first. The previous-year proposal
uses the shared dialog with „Plan aus Vorjahr anlegen“ first. Each of these dialogs
states its consequence in a sentence; none renders an empty description.

Every container owns the gaps between its children on the 6 / 8 / 16 / 24 px scale; no
child adds a margin. A page title with its actions sits in the shared header row
(`headerRow`, "Form rhythm"): the lists with „+ Neu …“, the finalised plan, statement and
report with „PDF herunterladen“ (the plan also with „Korrektur erstellen“). The owner
balance is a 16 px grid whose rows keep 8 px between them. A card without rows renders
no empty table: the hint of an empty list („Keine Wirtschaftspläne vorhanden.“, „Keine
WEG-Abrechnungen vorhanden.“, „Keine Vermögensberichte vorhanden.“, „Keine Versammlungen
vorhanden.“, „Keine Sonderumlagen vorhanden.“, „Keine Einträge in der Beschluss-Sammlung
vorhanden.“, „Keine Tagesordnungspunkte vorhanden.“, „Keine Versandversuche vorhanden.“)
sits in the same `card` shell as the table would, as flush `ListState`, and the
statement that is not yet calculated names its next step the same way. At 360 px the plan editor's
category, amount and „×“ share one width, and so do an asset report item's label,
amount and „×“. A TOP number and its title are one inline heading that wraps inside
the card. The Abrechnungsspitze amount is red when the owner owes it and green when
it is a credit (`weg-amount--owed`, `weg-amount--credit`); it reads „Nachzahlung 600,00 €“ or
„Guthaben 600,00 €“.

A page that waits for its context (the master data of the levy page, the permission of the
dispatch panel, the receipts of the coverage review) shows the shared loading line „Wird geladen …“
(`ListState`), never a sentence of its own. Below 900 px the buttons of one card either all fill
its row or none does: a lone button („+ Position“, „Datengrundlage speichern“, „Aus Zahlenstand übernehmen“, „Hausgeld buchen“, „Alle offenen
Monate auswählen“, „MEA-Stimmen anzeigen (optional)“) sits in an `.actions` row like its neighbours, and the `cardbuttons` check of the P5 design scenarios
refuses a card that mixes the two. A button is a `.btn`, a `button` of any other class or an element with `role=button`
(the parts of a field and the close button of a notice are not). It measures the row a button can fill, the content box of
the box that holds it (the card, or a padded child of the card) without its borders and padding; `test_design_foundation.py`
carries a probe each that fails on a mixed card, on a padded child and on a button of another class. The sentence „Aktueller
Anfangsbestand: …“ of the settlement and the asset report names a balance that is still loading with the same
„Wird geladen …“ and goes on without a second full stop. The detail pages of the group (plan, WEG statement, asset
report) show a failed read with „Erneut laden“.

Words the pages take from stored or wire values: a stored bank line of an asset report („Bankkonto Girokonto (LAUFEND)“,
written by the engine) shows as „Bankkonto — Girokonto (Laufendes Konto)“ with the kind from `bankAccountTypeLabels`
(`lib/domainLabels.ts`, also the badge of „Bankkonten“), never the code and never „Bankkonto“ twice; a stored line stays
as it is and an unknown code stays as stored. The allocations of a special levy name every unit „Einheit {Nummer}“, as
the statement review does, not „Wohnung“. The text of the server in the refusal of the mail dispatch ends with a full stop
before „Vor einem erneuten Versuch die Historie prüfen.“, and the two actions of the dispatch card sit in `.actions`, so
that they fill the row of a phone like the buttons of the other cards. The rule of the „Zieljahr“ of the previous-year
proposal appears only after a year was typed that breaks it. The hint of the creation form of a WEG statement spans the
row of its two-column grid, so that „WEG-Objekt“ and „Wirtschaftsplan (Soll)“ share the first row. The refusal of a reserve
correction dialog (`DialogError` in `ReserveLedgerPanel.tsx`: „Korrektur erfassen“, „Korrektur ändern / löschen“,
„Korrektur zurücknehmen“) scrolls itself into view in the scrolling form each time „Speichern“ is pressed. The
fourth scenario of the P5 feature carries a probe for each of these; the scenario of the wide unit numbers also opens a
calculated correction of the statement (a finalized one keeps the unit numbers of the day it was frozen), so its unit buttons
are measured at 900, 960, 1024 and 360 px.

A choice label that stands among the text of a card (the confirmations and receipts of „Datengrundlage
bestätigen“, the confirmations of „Korrektur“, the confirmation of the CSV import and the page-level choices „Archivierte anzeigen“,
„Archivierte Unterlagen anzeigen“ and „Datenbereich anlegen …“) carries `choice-hang`: its 8 px of padding hang into the
card's own, so its box starts at the text edge of the heading and paragraphs around it, as the box of a choice
in a table cell starts at the text of its column. A choice list that scrolls hangs itself and pads the 8 px back. The votes of a
resolution by MEA take German notation („520,5“; „1.000“ is ambiguous and refused with a hint, as in every quantity field); a refused one is named under its own field, which takes the focus.

A money field is one column of the form grid: half a card from 900 px, the whole row below. So the
Anfangsbestand, the paid Hausgeld of each owner, the account balances, the reserve proposal and the amount
of a special levy sit in `form-grid` containers. The amount of an item row („Forderungen“, „Verbindlichkeiten“)
keeps its 12 rem beside its label, a field in a table cell fills the cell (planned costs, previous-year
proposal, Hausgeld months) and a field in a dialog fills its one column. No money field sets a width of its
own; the `amountfields` check refuses one outside the form grid, a table cell, a dialog and an item row.

A select in a filter row takes a column of the form grid as well: the filter card of the levy page
(„WEG-Objekt“, „Abrechnungskreis“, „Aktualisieren“) and its form „Sonderumlage anlegen“ are form grids whose
title, notices and buttons span the row.

Free text in these tables follows the one rule for all tables („Tables“ under „Recurring composites“ below), the names and places in the
lists of the meetings, the resolution register, the plans and the WEG statements and in the dispatch history included. The tables of group P5 that are not
`wide` wrap anywhere on their own.
The P5 design scenario seeds one 76-character word without a space (a unit number: 50) for every kind of free text
(property, owner, e-mail address, unit, meeting place, agenda item, wording and note of a resolution) and measures the
pages at 1280, 1024 and 360 px; `tablefit` refuses a table wider than its card. No cell of those tables carries
`break-words`: it would override the wrapping the table inherits and keep a word without a space as the minimum
width of its column. A second scenario opens the finalized plan of the WEG, whose owner table is not `wide` and sits
side by side from 900 px, with 50-character unit numbers of the widest letter („WWW…“) at 900, 960, 1024 and 360 px: a label that keeps its word whole
holds the table at about 900 px, a label that wraps anywhere at about 390 px.

An amount in a table (a cell whose text is an amount, or an amount among its text) stays on one line, and a cell that
holds nothing but amounts is `.numeric`: right-aligned from 900 px, with its heading, in every table that has a
heading row (the Rücklage of the plan list, the shares of a special levy, the ledger entries, the position amounts of a statement or a report). A
table without a heading row is a list of facts and keeps its values at the start. An amount with a direction shows
the word and the unsigned amount („Guthaben 144,60 €“, „Nachzahlung 2.730,00 €“), lists included, never a minus
sign (`directedAmount` in `lib/directedAmount.ts`); a neutral balance (a running balance, a column that sums both
directions) keeps its sign. The neutral sum of the WEG pages is „Σ Abrechnungsspitze“ of the statement list and of the
statement page: one owner owes 1.000,00 €, another is owed 1.300,00 €, the sum reads „-300,00 €“, never „Guthaben 300,00 €“.
Such a cell is still right-aligned and on one line. The `amounts` check of the P5
design scenarios refuses an amount that is split across lines, an amount cell or heading that is not aligned
right and a minus sign beside „Guthaben“, „Nachzahlung“, „Rückstand“, „Zahlung“ or „Rückzahlung“, in a cell, a list item
or a paragraph. A stacked cell that holds nothing shows no caption (the `captions` check): the third cell of a booked
month of „Hausgeld buchen“ has an empty `data-label`.

The statements of the owners of one run are tables of the same four columns. From 1024 px the key takes 22 %
and each amount 16 % of the card (a `colgroup` of the table in `WegSettlementDetailPage.tsx`), so „Gesamt“ and
„Betrag“ stand at the same place in the card of every owner.

Synthetic long-owner statements from the test database, at 1280 px and 360 px wide
(the capture height fits the entire owner card):

| State | 1280 px | 360 px |
| --- | --- | --- |
| Computed before / after | [before](docs/assets/design/weg-statements/computed-before-1280.png) · [after](docs/assets/design/weg-statements/computed-after-1280.png) | [before](docs/assets/design/weg-statements/computed-before-360.png) · [after](docs/assets/design/weg-statements/computed-after-360.png) |
| Finalized before / after | [before](docs/assets/design/weg-statements/finalized-before-1280.png) · [after](docs/assets/design/weg-statements/finalized-after-1280.png) | [before](docs/assets/design/weg-statements/finalized-before-360.png) · [after](docs/assets/design/weg-statements/finalized-after-360.png) |
| Snapshot hash before / after | [before](docs/assets/design/weg-statements/hash-before-1280.png) · [after](docs/assets/design/weg-statements/hash-after-1280.png) | [before](docs/assets/design/weg-statements/hash-before-360.png) · [after](docs/assets/design/weg-statements/hash-after-360.png) |
| Table scrolled to complete amounts | — | [computed](docs/assets/design/weg-statements/computed-amount-after-360.png) · [finalized](docs/assets/design/weg-statements/finalized-amount-after-360.png) |
| Planned reserve Soll (#401) before / after | [before](docs/assets/design/weg-statements/computed-reserve-before-1280.png) · [after](docs/assets/design/weg-statements/computed-reserve-after-1280.png) | [before](docs/assets/design/weg-statements/computed-reserve-before-360.png) · [after](docs/assets/design/weg-statements/computed-reserve-after-360.png) |
| Paid source before / after | [before](docs/assets/design/weg-statements/paid-source-before-1280.png) · [after](docs/assets/design/weg-statements/paid-source-after-1280.png) | [before](docs/assets/design/weg-statements/paid-source-before-360.png) · [after](docs/assets/design/weg-statements/paid-source-after-360.png) |
| Owner lines with the reserve Soll (#401, after) | [after](docs/assets/design/weg-statements/computed-lines-after-1280.png) | [after](docs/assets/design/weg-statements/computed-lines-after-360.png) |

For engine `m4.4.0`, both the draft input note and owner balance source explain that
separate booked reserve payments count only against Hausgeld Soll still uncovered by
Hausgeld payments; excess remains in the reserve. Earlier run versions retain their
source copy. The original computed screenshots above remain the baseline; #401 reserve
Soll and paid-source changes have separate before/after captures.


The plan tables „Hausgeld-Vorschüsse je Eigentümer“ and „Geplante Kosten (berechnet)“
stack on phones. Owner names and cost labels wrap. Desktop retains every column.

The `monatlich` cell of an owner-advance row shows the Hausgeld installments the owner
account charges, not the stored first installment alone: the annual advance split into one
installment per plan month (largest remainder, the spare cents to the first months), as one
amount when all are equal and otherwise as one line per run of equal installments with its
months in muted small text (`83,34 € (Januar–April)`, `83,33 € (Mai–Dezember)`, formats in "Number, money,
date and size formats"). At 360 px the installments stack under the column label. The plan PDF keeps abbreviated month names and prints the amounts with `EUR` in its `Monatlich (Hausgeld)` column.

The advance column of an owner-advance row is headed `Jahresvorschuss` for a twelve-month plan and
`Vorschuss im Zeitraum` for a shorter one; the plan PDF heads its plan-amount column `Planbetrag (Jahr)`
or `Planbetrag (Zeitraum)` and its advance column alike (#751). A year is a period whose last day is
the day before the next anniversary of its first day (`lib/planPeriod.ts`), so 01.07.–30.06. and
15.07.–14.07. are years and 15.03.–28.02. is not. The draft editor's `Geplant (Jahr)`,
`Jahresbetrag` and `Rücklagenzuführung (Jahr)` keep their wording.

Synthetic test-database plan with one owner and one unit (1000/1000 MEA), planned costs of
3.000,00 € and zero reserve, finalized; the 360 px views are scrolled to the amounts. Before views
show main revision `cd8d1737`, after views this change.

| Plan period | 1280 px | 360 px |
| --- | --- | --- |
| 01.07.–30.09.2026 | [before](docs/assets/design/economic-plan-period-labels/period-before-1280.png) · [after](docs/assets/design/economic-plan-period-labels/period-after-1280.png) | [before](docs/assets/design/economic-plan-period-labels/period-before-360.png) · [after](docs/assets/design/economic-plan-period-labels/period-after-360.png) |
| 01.01.–31.12.2026 | [before](docs/assets/design/economic-plan-period-labels/year-before-1280.png) · [after](docs/assets/design/economic-plan-period-labels/year-after-1280.png) | [before](docs/assets/design/economic-plan-period-labels/year-before-360.png) · [after](docs/assets/design/economic-plan-period-labels/year-after-360.png) |

Synthetic test-database plan with one owner and one unit (1000/1000 MEA), planned costs of
1.000,00 € and zero reserve, 1.000,00 € being 4 × 83,34 € + 8 × 83,33 €; the 360 px views are
scrolled to the amounts. Before views show main revision `4057fd78`, after views this change.

| Installments state | 1280 px | 360 px |
| --- | --- | --- |
| Calculated | [before](docs/assets/design/economic-plan-installments/calculated-before-1280.png) · [after](docs/assets/design/economic-plan-installments/calculated-after-1280.png) | [before](docs/assets/design/economic-plan-installments/calculated-before-360.png) · [after](docs/assets/design/economic-plan-installments/calculated-after-360.png) |
| Finalized | [before](docs/assets/design/economic-plan-installments/finalized-before-1280.png) · [after](docs/assets/design/economic-plan-installments/finalized-after-1280.png) | [before](docs/assets/design/economic-plan-installments/finalized-before-360.png) · [after](docs/assets/design/economic-plan-installments/finalized-after-360.png) |

Each owner-advance row shows `Einheit {number} – {location}` below the owner's
name (location omitted when empty). The existing unit reference is resolved against
the property's current units in calculated and finalized views; these are current
labels, not snapshot labels. Missing current numbers or lookup data show
`Einheit (Bezeichnung nicht verfügbar)`, never the stored unit ID. A missing
unit reference shows `Einheit nicht zugeordnet`. A failed unit lookup leaves the
stored plan and amounts visible with the same unavailable-label fallback.

Synthetic unit-identity views use one long-named owner with `01 – Vorderhaus`
(250/1000 MEA) and `02 – Hinterhaus` (750/1000 MEA), 1200.00 EUR annual costs and
zero reserve. The rows retain annual/monthly advances of 300.00/25.00 EUR and
900.00/75.00 EUR respectively. Before views show revision
`f354dc020b18af0406da8776f79b0fc82bdc025f`; after views show this change in
the previous design, refreshed after integrating main revision
`1d61cc06903b92cde036367ce3e76e736600b405`.

| Unit identity state | 1280 px | 360 px |
| --- | --- | --- |
| Calculated | [before](docs/assets/design/economic-plan-unit-identity/calculated-before-1280.png) · [after](docs/assets/design/economic-plan-unit-identity/calculated-after-1280.png) | [before](docs/assets/design/economic-plan-unit-identity/calculated-before-360.png) · [after](docs/assets/design/economic-plan-unit-identity/calculated-after-360.png) |
| Finalized | [before](docs/assets/design/economic-plan-unit-identity/finalized-before-1280.png) · [after](docs/assets/design/economic-plan-unit-identity/finalized-after-1280.png) | [before](docs/assets/design/economic-plan-unit-identity/finalized-before-360.png) · [after](docs/assets/design/economic-plan-unit-identity/finalized-after-360.png) |
| Scrolled annual/monthly amounts | — | [calculated](docs/assets/design/economic-plan-unit-identity/calculated-amounts-after-360.png) · [finalized](docs/assets/design/economic-plan-unit-identity/finalized-amounts-after-360.png) |

Synthetic test-database plans with eight units at 125/1000 MEA, long owner names,
and 12345.67 EUR each for Grundsteuer and the reserve contribution:

| Economic plan state / table | 1280 px | 360 px |
| --- | --- | --- |
| Calculated owner advances | [before](docs/assets/design/economic-plan-tables/calculated-before-1280.png) · [after](docs/assets/design/economic-plan-tables/calculated-after-1280.png) | [before](docs/assets/design/economic-plan-tables/calculated-before-360.png) · [after](docs/assets/design/economic-plan-tables/calculated-after-360.png) |
| Finalized owner advances | [before](docs/assets/design/economic-plan-tables/finalized-before-1280.png) · [after](docs/assets/design/economic-plan-tables/finalized-after-1280.png) | [before](docs/assets/design/economic-plan-tables/finalized-before-360.png) · [after](docs/assets/design/economic-plan-tables/finalized-after-360.png) |
| Calculated costs | Included above | [before](docs/assets/design/economic-plan-tables/calculated-costs-before-360.png) · [after](docs/assets/design/economic-plan-tables/calculated-costs-after-360.png) |
| Finalized costs | Included above | [before](docs/assets/design/economic-plan-tables/finalized-costs-before-360.png) · [after](docs/assets/design/economic-plan-tables/finalized-costs-after-360.png) |
| Scrolled calculated amounts | — | [advances](docs/assets/design/economic-plan-tables/calculated-amounts-after-360.png) · [costs](docs/assets/design/economic-plan-tables/calculated-cost-amounts-after-360.png) |
| Scrolled finalized amounts | — | [advances](docs/assets/design/economic-plan-tables/finalized-amounts-after-360.png) · [costs](docs/assets/design/economic-plan-tables/finalized-cost-amounts-after-360.png) |

## Components

New screens use the kit components and tokens. Reuse global classes only for what has no kit
counterpart yet (key-value tables and form grids). Do not add new global
classes or inline `style={{}}` for new domain screens; the existing inline styles
(about 470) are known debt. The shared design layouts above are owned global classes.

### UI kit (`frontend/src/components/ui/`)

| File | Exports | Variants | Use when |
|---|---|---|---|
| `button.tsx` | `Button` | primary, outline, ghost, destructive | Maps to `.btn` with the corresponding modifier. Only sm reduces horizontal padding. All sizes start at 44 px and grow for wrapped labels. |
| `badge.tsx` | `Badge`, `BadgeTone` | default, primary, info, success, warning, destructive, outline | Short labels |
| `card.tsx` | `Card`, `CardHeader`, `CardTitle`, `CardDescription`, `CardContent`, `CardFooter` | Shared panel | Title 1.35 rem at 600 |
| `dialog.tsx` | `Dialog`, `DialogContent`, `DialogHeader`, `DialogTitle`, `DialogDescription`, `DialogFooter`, `DialogPortal`, `DialogOverlay` | Modal | Focused tasks |
| `table.tsx` | `DataTable` | Header labels or cell overrides | Lists and histories |
| `confirm-dialog.tsx`, `useConfirm.ts` | `ConfirmProvider`, `useConfirm` | Primary or destructive | Confirm a single action |
| `notice.tsx` | `Notice` | info, success, warning, error; `live` announces an information or warning | Explanations and outcomes |
| `list-state.tsx` | `ListState` | Loading, error, empty | A paged list with retry |
| `month-select.tsx` | `MonthSelect` | Januar through Dezember; `emptyLabel` adds a leading empty choice | Named months with values 1–12; „Ohne Monat“ for an optional month, „Bitte ausdrücklich wählen“ for one that must be chosen on purpose |
| `date-field.tsx` | `DateField`, `DateTimeField` | Calendar and optional local time | Typed dates and calendar selection |
| `input.tsx`, `label.tsx` | `Input`, `inputClassName`, `Label` | Shared field and caption | Associate by id or wrap the control |

Dialog content uses a 3 px forest top edge and a foreground overlay at 45%,
also used behind the drawer. Desktop width is at most 560 px and the top inset is
`clamp(8px, 10vh, 96px)`. Below 900 px the top and side insets are 8 px.
The height limit leaves the same bottom clearance. The kit keeps direct headings
and footer outside the scrollable `.dialog-body`. Put the primary action first
in DOM order in the sticky `DialogFooter`. The close control is 44 × 44 px, centred on the first line of the title. The
body starts 8 px under the title or description; the footer sits 16 px below what comes before it, also in a dialog
without a body. A long body scrolls, with its scrollbar in the dialog padding, clear of the fields.
The heading never scrolls, so a form dialog keeps only a short line there: the long legal introduction of „Indexmiete
berechnen“ and „Staffelmiete anlegen“ is the first paragraph of the form, under the contract named in the heading.
Native dialogs share the surface and insets and retain their own content structure.

Deviation: the archive form's "Abbrechen" in `MandateDetailPage.tsx` uses the default `primary` variant.
The create form's "Abbrechen" in `MandatePage.tsx` explicitly uses `outline`.

### Global classes (`index.css`)

| Class | Purpose |
|---|---|
| `.card` | Square panel with a divider edge |
| `.btn`, `.btn--primary`, `.btn--danger`, `.btn--ghost`, `.btn--small` | Outline by default, forest, destructive, borderless, 12 px horizontal padding instead of 16 px, wrapping. Classless buttons use the outline appearance. |
| `.actions`, `.amount` | Required for adjacent actions without a component group, with 8 px gaps and wrapping. Amounts use tabular unbroken figures. |
| `.badge` | Square 14 px tag, weight 600, padding 2 × 8 px. Default ink on muted, primary and info forest on accent, success, warning and destructive on tints, or outline. |
| `.data-table` | Muted mixed-case headers at 600, 44 px cells with row dividers and accent hover in lists. Key-value tables use muted labels in a column of 28 rem, at most 45 % of the table, from 900 px. Phone list links have 44 px targets. |
| `.form-grid`, `.form-full-width`, `.form-actions` | form layout |
| `.error-text`, `.empty-hint`, `.muted` | error line (destructive), empty-state line (muted), muted text colour for a hint under a control or heading. `.empty-hint` has 8 px of padding above and below; inside a container that owns the gap to its neighbours (`grid gap-4`) the hint adds none of it (`empty-hint--flush`, `ListState flush`), so it sits 16 px, not 24 px, from its neighbour. The hint of an empty list sits in the same `card` shell as the list would, so the empty and the filled section have the same frame and the same 24 px between sections (the empty „Eigentumshistorie“, „Mietverträge“ and „Einheiten“ of a detail page; inside a card with other content the hint is 16 px from its neighbours). The master data pages (#1514) set it; other groups switch with their pages. |
| `.link`, `.link-button` | text link; button that looks like a link |
| `.topbar-meldungen`, `.topbar-count`, `.topbar-count--open`, `.meldung-row` | the topbar entry „Meldungen“ and its count tag (muted; primary above 0); a Meldung of the list (a `card` that is a link as a whole) |
| `.paged-list` | List page: search, table and page controls in one card. |

Legacy modifiers use two hyphens (`btn--primary`, `badge--warning`); `btn-primary` is a typo. A class in a
`className` literal must be defined in `index.css`, `PublicAuthLayout.css` or by Tailwind: a class nobody
defines does nothing. `frontend/src/lib/styleHygiene.test.ts` fails on such a class, on a stylesheet nothing
imports and on a design token nothing reads.

### Recurring composites

- **Lease documents.** Each lease in unit detail offers “Mietvertrag erstellen” and a retained
  document history. The kit dialog displays “Vorlage; rechtliche Prüfung erforderlich”, an issue
  date, handover date and a clearly labelled free-text agreement block before saving. Its help
  states that rent amounts apply on the chosen document date or the last tenancy day for a later
  document. The PDF link
  appears only after issuance succeeds. Inputs remain available after failure; readers see history
  without creation actions. Labels and long names wrap inside the available width.
  The “Übergabeprotokoll” kit dialog captures move-in/out, date, present parties, latest unit-meter
  readings, repeatable key type/count rows, defects/notes and signature names. It explains that names
  are not an electronic signature. Decimal inputs share the meter panel parser, including German
  grouping (`1.234,5`). Prefills follow the selected handover date; explicit edits survive date changes.
  Unchanged prefilled values reuse existing readings without adding duplicates.
  Meter-load errors block saving with an explicit retry; a failed
  save keeps inputs, and success reveals the retained PDF and refreshes the unit meter history.
  Network and access failures use German feedback and preserve the draft.
  “Briefe” lists the additional landlord/unit/lease placeholders and explains the single selected
  lease used for a recipient with multiple leases. Rent values follow the selected document date.
  `vertrag.mietaufstellung` supplies the complete rent section shared with the built-in contract.
  Positive heating produces separate “Betriebskosten-Vorauszahlung”, “Heizkosten-Vorauszahlung”
  and “Monatliche Gesamtmiete” lines, including in the existing `vertrag.vorauszahlung` placeholder.
  Zero heating keeps that placeholder a single amount and unchanged leases retain the previous
  contract text. Changed rates use “Stand DD.MM.YYYY” instead of “Originalvertrag”. The help names
  the multiline expansion so authors can place the placeholder on its own line.
  At tenancy end the summary uses the last tenancy day's date and monthly total, including at
  zero heating. The contract's document date remains separate. A circular continues to select
  tenants on its **Stichtag**, which also appears as the date on the letter.

  Synthetic browser captures for the dated rent controls and the
  [issued contract PDF](docs/assets/design/dated-rent-documents/contract-pdf.png).

  | Surface | Before at 1280 px | After at 1280 px | Before at 360 px | After at 360 px |
  | --- | --- | --- | --- | --- |
  | Letter placeholder help | [Before](docs/assets/design/dated-rent-documents/letters-before-1280.png) | [After](docs/assets/design/dated-rent-documents/letters-after-1280.png) | [Before](docs/assets/design/dated-rent-documents/letters-before-360.png) | [After](docs/assets/design/dated-rent-documents/letters-after-360.png) |
  | Contract dialog | [Before](docs/assets/design/dated-rent-documents/contract-before-1280.png) | [After](docs/assets/design/dated-rent-documents/contract-after-1280.png) | [Before](docs/assets/design/dated-rent-documents/contract-before-360.png) | [After](docs/assets/design/dated-rent-documents/contract-after-360.png) |
  | Contract dialog for an ended tenancy | [Before](docs/assets/design/dated-rent-documents/ended-before-1280.png) | [After](docs/assets/design/dated-rent-documents/ended-after-1280.png) | [Before](docs/assets/design/dated-rent-documents/ended-before-360.png) | [After](docs/assets/design/dated-rent-documents/ended-after-360.png) |

  The same ended tenancy yields EUR 850 in the
  [April contract](docs/assets/design/dated-rent-documents/ended-contract-pdf.png) and
  [February circular](docs/assets/design/dated-rent-documents/ended-letter-pdf.png).

- **Tables.** Use `DataTable` inside the panel. Keep native headings and body rows. Below 900 px `ui/table.css`
  stacks each row and places its heading 6 px above the value. From 900 px a stacked row (both wider kinds below) is
  a grid of label-over-value cells, at least 17.5 rem each and 16 px apart (with the cell insets that is room for an
  ordinary word of 30 characters, also in the semibold of a link); its actions, a choice and a cell that spans the
  table take the whole row, and its buttons keep their natural width. The outermost table of a card hangs into the
  card padding by the 12 px cell inset, so the text of a stacked row starts at the text edge of the card and the row
  tint reaches 12 px beyond it on both sides; in a grid row it reaches 12 px beyond it above and below as well.
  Blank headings leave actions unlabelled. A cell can override the heading with `data-label`
  or suppress it with an empty label. The last header covering a column supplies its label.
  Spanning body cells occupy the full stacked width without an inferred label. New rows
  inherit labels. Use `.numeric` for amounts and numbers. Values stay on one line and
  align right on desktop, then align to the start when stacked. The row tint covers the
  full row on hover, focus within and press. A table of records that are not targets (`staticRows`: the
  meters and their readings) takes no hover or press tint; a row that holds the focus keeps its tint. A
  link that is the only link of its cell draws the keyboard focus on the whole cell, inside it with a 3 px
  ring, not around its words. A cell with two links, or with a link inside `<strong>` or another element, keeps the
  ring around the words of the link: only a link that is the only link among the direct children of its cell gets the cell ring (#1401: the focus area of a control fills its visual cell; `ui/table.css`,
  guarded by `ui/table.test.ts`). A row whose only cell hosts a nested `DataTable` (a
  detail row, such as the rent history under a lease) is a frame and takes no tint of its own, at
  every width: only the rows of the nested table tint, against the unchanged background of the
  frame (`ui/table.css`, kept above every row state rule by `ui/table.test.ts`). The nested table
  sits inside the frame cell's 12 px padding: its left edge aligns with the text of the cells above,
  it ends 12 px before the outer table's right edge, and its own cells keep their 12 px padding.
  Cells retain 12 px of horizontal padding.
  Every stacked cell has the same distance between label and value: a link keeps its 44 px
  target without growing its cell. A cell with a blank heading holds the row's actions, and below 900 px each
  button fills the row. An empty cell without a label disappears. Headings and button labels
  never break inside a word; values may. A table whose columns do not fit before 1024 px
  (`<DataTable wide>`: the property, unit and deposit lists, the ownership table of a unit, the rent history nested in
  the lease table) stacks below 1024 px instead of 900 px. A table with several columns of names, whose
  words stay whole (`<DataTable wide="xl">`: the lists of the persons, the mandates and the users, the lease table of a unit, the payment, reminder
  and bank account lists, the statement import preview and the reminder run), stacks below 1280 px (`ui/table-xl.css`,
  kept equal to the grid rules of `ui/table.css` by `ui/table.test.ts`).
  Never put a `style` attribute or a text utility class on a cell: it would change the value
  but not the generated label, so format inside the cell with a `span`.
  **Free text, one rule for all tables.** Free text (whatever a user typed or a document said: a name, a place, an e-mail
  address, a number, a note, a file name) in a table cell, a list row or a line of a card goes through `BreakableText`: a word of up to 30 characters
  never breaks inside the word; a longer unbreakable string may break after any character. It stays one text node (`.breakable-token`), never
  an element between its characters, so a screen reader reads a long name as a name and does not spell it. Columns
  carry no width cap for text. A date or an amount beside it stays on one line: `.numeric` for an amount, a
  `whitespace-nowrap` span for a date in a table that is not `wide`. A button that names a record carries `btn--data` instead („Spacing, radius, elevation“). The
  `words`, `tablefit`, `amounts` and `dates` checks measure it; `lib/intakeFreeText.test.ts` fails for a plain string on the inbox pages.
  The hidden heading row of a stacked table is positioned against its `.table-wrap`, not against the body, where it would make the
  document taller than the app shell and let a phone scroll past the end of the page (the `pagebox` check).
  Master data, deposits and the CSV preview use the same stacked layout. A row header
  names the value in each key-value row, including privacy and mandate details.
  The people, unit and reminder lists, reminder breakdowns, dispatch history, the lease table
  of a unit and the rent history of a lease use `DataTable`.
  `DataTable` takes an optional `aria-label` for a table that its heading does not name.
  Tenant statements use row headers for overview, preview and totals. The statement
  list, cost lines, heating periods, correction comparison, Hausgeld, deadlines and
  letter history use the same stacked tables. The calculation engine version stays
  off the page. Paged property, person and scope choices retain the server's German
  order by name and cursor key.
  No screen group has legacy sites left: `lib/designDebt.test.ts` expects no raw `<table>`, native browser dialog,
  hand-made dialog, month field, inline font, colour, alias or palette colour in any file, and no table-styling rule
  outside `ui/table.css` and `ui/table-xl.css` (the calendar's day grid and the select inside a cell are the two named
  exceptions). The remaining stylesheet exceptions are listed once in `lib/designExceptions.json`.
- **Status badges.** One label-and-tone map per domain next to the page, never the raw enum;
  shared display names come from `lib/domainLabels.ts` and quantities from `formatDecimal`
  (German separators, original precision).
  Heute groups records under “Überfällig” and “Fällig”. A positive overdue-open-item count
  appears under “Überfällig” and uses the destructive “Überfällig” badge in the Fristenmonitor.
  Mandate types in `MandatePage.tsx`
  (WEG primary, MIET success, SEV warning); `components/SourceBadge.tsx` (E-Rechnung primary, PDF-Import
  info, Manuell default, unknown outline); legacy maps `STATUS_CSS` in `CostEntriesPage.tsx` and
  `SettlementsPage.tsx`. `InvoiceProcessingStatus.tsx` and the rule pill in `knowledge/RuleCard.tsx` are
  plain `role="status"` text/pills, not `Badge`. Property badges read „Mietobjekt“, „WEG“, „SEV“ or „Mischobjekt“.
- **Heute metrics.** The date and heading sit next to a four-column metric strip, which wraps to
  two columns on phones. A count of one is labelled “Frist überfällig” or “Überfälliger Posten”. A positive “Überfällige Posten” count adds one overdue entry to “Fristen
  überfällig”. “Überfällige Posten” displays the underlying count. A successful
  no-overdue result becomes zero in an unscoped legacy or MIET view. A WEG view without a reported
  count shows “Für diesen Bereich nicht ausgewiesen”. Failed or unavailable data shows “Nicht verfügbar”.
  Dashboard rent metrics remain under “Mietkennzahlen”.

  | "Überfällige Posten" | Before at 1280 px | After at 1280 px | Before at 360 px | After at 360 px |
  | --- | --- | --- | --- | --- |
  | Fresh organization, no scope (zero) | [Before](docs/assets/design/overdue-items-zero-state/before-fresh-1280.png) | [After](docs/assets/design/overdue-items-zero-state/after-fresh-1280.png) | [Before](docs/assets/design/overdue-items-zero-state/before-fresh-360.png) | [After](docs/assets/design/overdue-items-zero-state/after-fresh-360.png) |
  | Rental scope „Gartenhof Miete 2026“ (zero) | [Before](docs/assets/design/overdue-items-zero-state/before-rental-1280.png) | [After](docs/assets/design/overdue-items-zero-state/after-rental-1280.png) | [Before](docs/assets/design/overdue-items-zero-state/before-rental-360.png) | [After](docs/assets/design/overdue-items-zero-state/after-rental-360.png) |
  | WEG scope „Gartenhof WEG 2026“ (zero, unchanged) | [Before](docs/assets/design/overdue-items-zero-state/before-weg-1280.png) | [After](docs/assets/design/overdue-items-zero-state/after-weg-1280.png) | [Before](docs/assets/design/overdue-items-zero-state/before-weg-360.png) | [After](docs/assets/design/overdue-items-zero-state/after-weg-360.png) |
  | Tenancy from 2026-01-01 without payment (24) | [Before](docs/assets/design/overdue-items-zero-state/before-arrears-1280.png) | [After](docs/assets/design/overdue-items-zero-state/after-arrears-1280.png) | [Before](docs/assets/design/overdue-items-zero-state/before-arrears-360.png) | [After](docs/assets/design/overdue-items-zero-state/after-arrears-360.png) |
- **Notices.** A square `Notice` has a 4 px leading bar and an icon beside the message.
  A save confirmation (`confirmation`) has a „Schließen“ icon button on its right (44 × 44 px, `.notice-close`) and
  clears with the next edit outside it, one task after the edit's own handlers ran, so a controlled field keeps the keystroke
  that closed it. A `SearchChoice` with nothing to offer (no search text, no choice)
  says why in an info `Notice` (`none`): „Bereich für neuen Upload“ on a mandate names the missing Bereich, the
  page where it is created („Teamrechte“, „Bereich anlegen“) and the right „Vorbereiten“ (#1514).
  Information and warnings use `note`, success uses `status`, errors use `alert`. An information or warning that appears
  without an action of the reader („Sitzung beendet“) is `live` and uses `status`.
  The deadline monitor marks provisional deadlines „provisorisch“. Tasks, notifications
  and letter history use `ListState` for loading, empty results and failures.
  The letter receipt, batch result and saved advance proposal use closable save confirmations.
  Payment account mismatches keep the success receipt and add a separate warning.
- **Panels.** `<section class="card" aria-labelledby>` with an `h2`, a sentence saying what the action does
  and what it does not do, the form, then outcome lines: `role="status"` for the receipt, `role="alert"`
  for errors, `<details>` for history. A precondition that is not a failure (a meeting invitation whose
  owners lack a postal address) is a `role="note"` line naming what is missing with a link to where it is
  entered, never the error line, and the controls it blocks are not rendered (`MailDispatch.tsx`).
  The „Zähler“ panel of a property or unit is such a card: its header row holds the title and „Zähler anlegen“,
  creating or saving shows a success `Notice` („Zähler angelegt.“, „Zähler gespeichert.“, „Stand gespeichert.“),
  and its read-only rows take no hover tint (`DataTable staticRows`). „Zählertyp“ is free text (the API stores any
  text of up to 50 characters, not a list of values): a new meter starts with an empty field and the placeholder
  „z. B. Kaltwasser“; the stored codes `KALTWASSER`, `WARMWASSER`, `HEIZUNG`, `STROM` and `GAS` are shown as
  „Kaltwasser“, „Warmwasser“, „Heizung“, „Strom“ and „Gas“ (`meterTypeLabel`, `lib/domainLabels.ts`), any other
  text as it was typed, and saving a meter whose type field is unchanged keeps the stored text. A refused meter names only what is
  missing or too long and marks those fields.
  Examples: `AttachmentsPanel.tsx`, `MeterPanel.tsx`, `DsgvoPanel.tsx`, and the `components/intake/*Panel.tsx` family.
  Additional panel files: `MailDispatch.tsx`, `FinancialCoverageReview.tsx`, `SourceSecurityPanel.tsx`,
  `FinancialCorrectionControls.tsx`; source links use `knowledge/KnowledgeSourceButton.tsx`.
- **Dialogs.** Default is `ui/dialog.tsx`: `MasterDataEditor.tsx` (edit fields), `MasterDataDelete.tsx`
  (confirm: title, description naming the consequence, primary „Abbrechen“ before destructive „Löschen bestätigen“, and the button that opens it is destructive too; Esc and outside
  click are blocked while the request runs), `AttachmentsPanel.tsx` (archive with reason), `Topbar.tsx`
  (password). The declaration approval summary
  and the knowledge source viewer use the kit and restore focus on close. Master data changes,
  account closure, privacy actions and mandate document deletion use `useConfirm`.
  Tenant statements use the same dialog to derive advances, finalize, discard a draft
  and start a correction. The finalization question names the tenant, unit and period.
  Deleting a draft puts „Abbrechen“ first. Deleting a task is a request inside its own `ui/dialog.tsx` dialog, like
  `MasterDataDelete.tsx`: „Abbrechen“ first, Esc and outside click blocked while the request runs, and a failed delete keeps the
  dialog open with the refusal inside it (the page shows no second notice). The letter confirmation puts
  „Jetzt erstellen“ first.
  Other mechanisms include inline `role="dialog"` cards (`PreviousPlan.tsx`,
  `DunningBatch.tsx`), the anchored calendar dialog (`ui/date-field.tsx`, with its own grid focus, Tab cycle
  and focus restoration), and no browser confirmation any more (`lib/designDebt.test.ts` counts `window.confirm`, `window.alert` and
  `window.prompt` and expects none, so a new one fails it).
  For a single decision, await `useConfirm()` from the shell provider. Name the consequence
  and action („E-Mail versenden“). Keep the description in the dialog heading. For destructive
  decisions put primary „Abbrechen“ before the danger button. Otherwise put the primary
  action before outline „Abbrechen“. Focus starts on
  „Abbrechen“. Escape, closing and outside clicks also resolve to false.
- **Selectors.** `PropertySelector.tsx`, `SearchChoice.tsx` (generic, any paged endpoint),
  `AccountingScopeSelector.tsx` (wraps `SearchChoice`): `fieldset` + `legend` (the one caption), a search input above a shared
  `Select` with an empty option ("Alle Objekte", "Bitte wählen"), the current selection survives new
  searches, errors as `role="alert"`, "Weitere laden" for more pages. An option of `AccountingScopeSelector` names the type of its scope in German („Mietobjekt“, „WEG“, „SEV“, „Mischobjekt“), never by its code, and so does the sentence of the reminder run that asks for a scope. Options keep the
  server's order: German alphabetical order, persons by last name then first name (case, umlauts and
  ß do not separate equal last names), a company under its company name, unit numbers
  naturally ([order](docs/operations/selector-pages.md#order-of-unpaged-lists-and-pickers)). The full
  property list is sorted in the browser with German numeric collation. Paged selectors differ in one
  point: digits compare one at a time.
- **Upload.** All ten upload sites use `FileField`. The transparent input covers an outline
  button labelled „Datei auswählen“ or „Dateien auswählen“. The status beside it wraps
  below when necessary and shows „Keine Datei ausgewählt“, one filename or a count
  such as „3 Dateien ausgewählt“. The status follows the input after the selection
  handler runs; a draft that takes the files and clears the chooser names them through `heldStatus` (the declaration
  upload shows the file name, or „2 Dateien ausgewählt“, never „Keine Datei ausgewählt“ above its own list).
  A stacked upload leaves 8 px between its caption and the button, and at least 8 px above the caption.
  The declaration chooser has one clickable legend, „PDF-Dateien auswählen“.
  The inbox labels its multi-file chooser „Dokumente“. The system chooser still opens on activation. Examples include `AttachmentsPanel.tsx` (documents, metadata upload limit stated in the copy), `MasterImport.tsx` (CSV with
  preview table and row errors), the mandate upload in `MandateDetailPage.tsx`. These forms have no drag
  and drop or progress bar; controls are disabled while requests run. CSV import and attachments report
  outcomes in `role="status"` lines. `DeclarationImportPage.tsx` shows the form for a draft only; a started
  import has its own status page without a progress bar (see "Declaration import: status page of a
  started import").
- **Money and date fields.** Use the [shared date field](#shared-date-field-1476) for German display and ISO values.
  Use `<input type="text" inputMode="decimal">` with placeholder `700,00`; the
  user types `1234,56`, `1.234,56` or `1234.56` and `parseGermanAmount` in `lib/germanAmount.ts` turns it into
  the decimal string `1234.56` (see "German amounts in the money forms"). The API carries money as decimal
  strings: no floats.

## States

`ListSearch` accepts a `ListState` for the submitted query. On „Personen“ it shows
„Wird geladen …“, a German error with „Erneut laden“, or the empty sentence, one at a time.
An empty list reads „Keine Personen vorhanden.“ and a search miss reads „Keine Personen für
diese Suche gefunden.“ An optional action follows the empty sentence. Retrying preserves
the search. The older page-specific states below remain during conversion.

Captures of the shared states (dispatch history, dispatch confirmation, the four notice tones and
the offline people search) are taken once at the full walk of #1401, not per change.

Shared disabled controls use the opaque muted palette described under Interaction.
Stringifying an API refusal returns its message without a type prefix. A lost reply keeps its original exception so callers can retry with the same key.
The shared errorMessage helper displays „Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.“
The sign-in page uses `refusalMessage`: the server's refusal as sent, the sentence above for a lost reply, and for any other failure,
also an answer without a text of the server (a gateway's error page), „Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder
versuchen Sie es später erneut.“ The other public forms use the same helper with their own sentence; an HTTP status text is never shown there.
Cancellation passes through unchanged.


The property year overview at `/berichte` appends an "Anlage V" section using
`Card`, `CardHeader`, `CardTitle`, `CardDescription` and `CardContent`. Its two
section tables show German mapping labels, judgement notes and money as
`1.234,56 €` from decimal strings. Tables stack on narrow
screens and notes wrap. "Nicht zugeordnet" lists the German name, amount and reason of each
unassigned type, including explicit exclusions: „Kaution (durchlaufend)“ as in the income table above it, never the stored
code (`KAUTION`), and no note starts with a review marker such as „[§/fachlich]“ (`INCOME_LABELS` in `engine/anlage_v.py`). The reconciliation table shows assigned,
unassigned, original overview totals and differences without client arithmetic.
The panel always states "Zuordnungshilfe, keine Steuerberatung"; zero mapped rows
do not assert tax completeness. A real CSV link uses the same displayed selection
and reports export errors inline. Loading and retry belong to the panel, leaving
the overview visible; changing property, year or scope removes the old panel and
suppresses late responses/downloads. The existing year-overview CSV stays separate.
The section belongs to MIET and MISCH properties: Anlage V is the form of an owner who lets a unit,
not of the community, so the overview of a WEG property shows its tables and CSV and no Anlage V
section. The page decides that from the property's management type (`offersAnlageV` in
`lib/anlageV.ts`), as the API does (`offers_anlage_v`).
The income table labels deposits "Kaution (durchlaufend)", reserve payouts
"Rücklagenentnahme (durchlaufend)" and tenant backpayments "Nachzahlung (Mieter)".
The server's income total excludes trust deposits and reserve payouts while
retaining their original row amounts. The unassigned list retains these amounts;
its reconciliation total excludes non-income rows, as the server note explains.

| Reserve payout row (#406) | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/reserve-payout-report/before-1280.png) | [view](docs/assets/design/reserve-payout-report/before-360.png) |
| After | [view](docs/assets/design/reserve-payout-report/after-1280.png) | [view](docs/assets/design/reserve-payout-report/after-360.png) |

Every async region provides loading, empty, error and success copy using the patterns below.
Failed requests preserve the user's input.

Loading, error and success are inline text, there is no toast, spinner or skeleton component; the only moving
indicator is the running step of the declaration import status page (a lucide icon, see its section).

| State | Markup | Copy patterns (German text verbatim; `{...}` is a value) |
|---|---|---|
| Loading | `<p>`, often `role="status"`; page-level `if (loading) return` | "Lade…", "Aufgaben werden geladen…", "Mietkennzahlen werden geladen…". Buttons: "Laden…". One ellipsis character `…`, never three dots. |
| Busy (saving) | button label swaps, form `fieldset disabled` | "Speichern…", "Löschung läuft…" |
| Empty | `<p class="empty-hint">` or muted `<p>`; kit pages a `Card` with centred text | "Keine Objekte vorhanden.", "Keine Zahlungen vorhanden." (36 "Keine X vorhanden." in 31 files, the voice of the master data pages: „Keine Mietänderungen vorhanden.“, „Keine Haushaltsangaben vorhanden.“, „Keine Vertragsdokumente vorhanden.“, „Keine freigegebenen Regeln vorhanden.“); "Keine Mandate vorhanden." (17 "Noch kein ..." remain in the other groups, none on a master data page); "Keine fälligen Vorgänge." Mostly a bare sentence; a next step only for admins ("Legen Sie oben mit der Schaltfläche Neues Mandat Ihren ersten Verwaltungsauftrag an."). An empty result is reported as empty, never as success. |
| Error | `<p role="alert" class="error-text">` (116 uses), sometimes a red bordered box; a retry button in the same line | "Die Eingänge konnten nicht geladen werden. Bitte erneut versuchen.", "Klärungsfälle derzeit nicht verfügbar. Bitte erneut laden.", "Nicht authentifiziert. Bitte erneut anmelden." (401), "Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Auftrag; Ihre Angaben bleiben erhalten.", fallback "Eingaben unvollständig oder ungültig. Bitte die angegebenen Felder prüfen." (`api/client.ts`). Server `detail` strings are shown as they arrive. Failed requests keep the user's input ("bleiben erhalten"). |
| Success | A save confirmation is a `Notice` with `confirmation` and „Schließen“ (master data pages); elsewhere `<p role="status">` below the action (62 files), receipt style | "<Objekt> gespeichert." plus what it does not do: "Prüfvermerk gespeichert · <Zeitpunkt> · Offene Punkte bleiben bestehen."; "Dokument archiviert."; "{n} Mahnentwürfe angelegt."; "Passwort erfolgreich geändert. Sie werden abgemeldet." |
| Permission denied | hidden, not disabled: `{canWrite && ...}` (25 uses) | Role model `OWNER_ADMIN`, `CLERK` (write), `READ_ONLY` (`api/types.ts`); `canWrite` = admin or clerk. Page block: "Zugriff nur für Inhaber/Admin." (`error-text`); notices: "Hinweis: Sie sind als „Lesender Benutzer“ angemeldet und können Daten nur ansehen.", "Nur Lesezugriff. Vorlagen und bereits erstellte Briefe können eingesehen werden."; 403 mapped to "Keine Berechtigung für diese Dokumentaktion."; 401/403/404 on detail pages: "Dieser Fall ist nicht mehr zugänglich."; the declaration-import routes redirect silently to `/objekte` for `READ_ONLY` (`App.tsx`). |
| Confirm | `useConfirm` (`ui/confirm-dialog.tsx`) | Question plus consequence: "Dokument wirklich löschen?", "WEG-Jahresabrechnung finalisieren? Danach unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.", "„{Name}“ unwiderruflich löschen? Bestehende Referenzen oder Quellschutz können das Löschen verhindern." |

Principle from [AGENTS.md](AGENTS.md#design-rules): report real outcomes only, no placeholder text and no
"everything OK" when there is nothing to report. Unavailable data shows `—` or "Nicht verfügbar", not zero.

Hide write actions for `READ_ONLY`. Admin-only pages say "Zugriff nur für Inhaber/Admin." or sit in an
admin-only nav group.

## Copy and formats

### Names of people and companies (#1538)

One name per person, from `personName()` (`frontend/src/lib/personName.ts`): „Vorname Nachname“, and for a company its
name with the contact after it, „Müller Hausbau GmbH (Zacharias Zimmer)“, or the company name alone without a contact. Lists,
pickers, headings and dialogs use it; a page never joins the parts itself (`lib/personName.test.ts`). The name comes first in
an option that adds a unit or a date („Müller Hausbau GmbH (Zacharias Zimmer) — 3 OG links (ab 01.01.2026 (laufend))“),
because the list is ordered by it. „Personen“ has one column „Name“ and no column „Firma“; „Vorname“, „Nachname“ and „Firma“
stand apart only where they are entered and in „Kontaktdaten“ of the person. A name that cannot be loaded reads „—“ or
„Name nicht verfügbar“, never a part of an id. A long name wraps in the open list, in a table cell and in a heading; the
closed field keeps one line with an ellipsis and the full name as its title, like every shared select.

### Master data and imports

Use German domain labels for CSV row types, field names and categorical values.
The CSV import names the file format in German on the screen: the primary „CSV-Vorlage herunterladen“ link
comes first, then a table of all 17 columns (`CSV_COLUMNS` in `MasterImport.tsx`, kept equal to the backend
format by `test_master_import_columns_documented.py`). The technical column names (`kind`, `key`,
`management_type` …) and the valid values (`MIET`, `WOHNUNG` …) stay as they are in the file and are set in
`code`; each has its German explanation, the kinds of rows that fill it and whether it is required. The
preview shows the kind as „Objekt“, „Einheit“ or „Person“ (a word the file made up as typed, in quotation
marks), the filled columns by their German label and no stored key; the „Zeilenfehler“ heading and its list
are 16 px apart, and every refusing place has a German label (`csv_text`, `header`, `row`, `data_audience`).
The filled columns of a preview row are a key/value list: only the label is muted (`keyTerm`, `lib/utils.ts`),
the value is regular like every other cell value. The result of an import names each created record by its
kind, the key of the file and what the file said for it („Objekt P1 · Gartenhof“, „Einheit U1 · Nummer 1“, „Person C1 · Ada
Test“), never by its stored id, and links to the record. Times the API writes as text (the upload time of a mandate
document, `2026-12-24 18:15:40.073756+00:00`) go through the one German formatter („24.12.2026, 19:15 Uhr“).
The server's refusal sentences are German; the response carries no codes, so they are shown as sent.
Declaration proposals name themselves: the heading identifies the item („Einheit Wohnung 1 ·
EG links“, „Regel: Heizkosten“, „Zuordnung: Stellplatz 3“, „Rechtlicher Bezug: Grundbuch“,
„Dokumentbeziehung: …“, a property field by its label) and the values are labelled rows with
translated codes and decimal commas (`lib/candidateDisplay.ts`). Only the correction field shows the stored value
as JSON, with unit labels in place of unit keys.
Every key the backend schema can send has one German label in `importLabels`
(`lib/domainLabels.ts`; `test_declaration_candidate_labels.py` fails for a key without one).
A key that still has none is not dropped: it shows as „Weitere Angabe „floor level““ next to
the known rows, as do unknown scope, effect and rule keys. A rule with conflicting
alternatives lists every alternative as its own block of rows („Fassung 1 · Zusammenfassung“,
„Fassung 2 · Klärungsbedarf“, …) under a heading that names the number of readings.
The row lists of a rule (`.declaration-rule-details`, `.knowledge-rule-details`) wrap: a label
keeps its 180 px column and never breaks inside a word, and a value that does not fit beside
it drops below the label. All free text of the master data and declaration pages (properties, units, persons, mandates,
deposits, attachments, meters, the knowledge page and the review of a declaration import) follows the one rule of „Tables“
above. `features/design/p1.feature` seeds one unbreakable
value (40 to 100 characters, a property name of 95) per kind of free text, some of them ending in an ordinary long word („Mietkautionskonto“,
„Schwarzenberger“, „Wohngebäudeversicherungsprämie“), and measures the lists and details of the properties, units, persons, mandates and
deposits, the import and review of a declaration with the knowledge page (its API answers are replaced by long texts) and the
ownership table of a WEG unit with the page of its owner at 1280, 1024 and 360 px. The scenarios switch the browser's hyphenation dictionary off, so the
result does not depend on the machine. The lists of the persons and of the mandates and the lease table of a unit hold several
columns of such words and are `wide="xl"` tables: they stack below 1280 px, and the buttons of a lease row keep their label on one line.
The knowledge page titles each rule topic through `ruleTopicLabel` (an unknown topic reads
„Weitere Regelungen“), lists rules of topics that read alike under one heading and states
a rule's scope as a sentence (`lib/ruleDisplay.ts`). Its source viewer footer holds the
primary „PDF neu laden“ and the plain „PDF separat öffnen“ at one height.
`formatDecimal` preserves precision in area fields („75,50“) and formats fractional file
sizes („1,5 MB“). Paged property, person and scope searches follow the server's
lowercase sort with an ID tie-breaker. They do not apply German dictionary order.
Show save outcomes in a `Notice` in the page flow. Clear stale success messages on
failure. Keep the unit share refusal by its field. The declaration import shows a
preparation message only while waiting for the draft, with one file picker for the PDFs.

### Date field feedback

Link the alert under the field with `aria-describedby`. Show the required
message on refused submission and format or range errors on commit. Insert
the actual bounds in the two range messages.

- „Bitte geben Sie ein Datum ein.“
- „Bitte geben Sie ein gültiges Datum im Format TT.MM.JJJJ ein.“
- „Bitte geben Sie ein Datum ab dem 15.01.2026 ein.“
- „Bitte geben Sie ein Datum bis zum 31.12.2026 ein.“
- „Bitte geben Sie eine Uhrzeit im Format HH:MM ein.“

### Tone and wording

When declaration import is disabled, the import page shows “Der Import von
Teilungserklärungen ist für Ihre Organisation nicht eingerichtet. Bitte wenden
Sie sich an Ihre Administration.” for draft creation, upload and start refusals.
The message omits the machine code and request ID; upload feedback stays with
the affected file.

- Use German UI text with real umlauts and formal **Sie**: 47 files address the user as Sie/Ihr, none
  uses du ("Geben Sie Ihr aktuelles Passwort und das neue Passwort ein."). Instructions are otherwise
  impersonal ("Bitte erneut versuchen.", "Bitte ein Objekt auswählen.").
- Headings and nav entries are nouns ("Objekte", "Offene Posten"); buttons are verbs or verb phrases:
  "Speichern", "Abbrechen", "Bearbeiten", "Anlegen" (create: "Mandat anlegen", "Benutzer anlegen"),
  "Hochladen", "Löschen", "Schließen", "Erneut laden". Cancel is always "Abbrechen". "Archivieren" means
  keep-and-hide, "Löschen" means remove; copy says which.
- A refusal of the server is German, written where the backend raises it, and a missing and a foreign
  record answer with the same sentence. `backend/tests/test_copy_hygiene.py` reads the refusals written
  in the source (HTTP errors, `message` texts and the `detail` of a `JSONResponse` or `json.dumps` whose content is a dict in the
  same file) and fails on an English one, or on a detail without a sentence that the client does not word (#643).
  `backend/tests/german_answers.py` judges by the same rule the JSON refusals the app answers to a backend test, and every other
  text of their body that reads as an English sentence. Values are no words there (quoted text, addresses, identifiers,
  numbers); it does not see the browser scenarios or the list of a request validation.
- Separators and punctuation: middle dot ` · ` between facts in one line; German quotes „..."; "z. B."
  with a space; one ellipsis character `…` without a space before it ("Lade…", "Speichern…"), never
  three dots. Technical labels may stay English-derived codes (MEA, GoBD, SEPA, DATEV).
- An empty value shows the em dash `—` on every page (a person without a phone, a unit without a
  location, an amount not yet known); never `-` or `–`. A count agrees with its noun: `countOf` in
  `lib/format.ts` gives "1 Kontakt", "2 Kontakte", "1 geeigneter Rückstand".
- A MEA reads in German notation, without the API's six decimals: "600 / 1.000" (`formatLegalMea` in
  `lib/mea.ts`; the draft Wirtschaftsplan shares and the declaration review, including „Neue MEA-Skala“ and the
  numerator and denominator of a proposal, read `formatMeaFraction` and `formatMeaNumber`, so 1250 of 10000 reads
  "1.250 / 10.000" on the review and on the unit page alike). An ownership's „MEA-Anteil“ on the
  unit page and the person page reads "250" (`formatMeaShare`), never "250,000000"; `callSites.test.ts` fails a MEA
  written through `formatDecimal`. Visible text names no
  developer reference: no id, no ADR number, no bracketed tag such as "[§18]" in a person's GDPR block.
- Roles have one name each, in `lib/roles.ts`: "Inhaber/Admin", "Sachbearbeiter:in", "Lesender
  Benutzer". The top bar, the users page and the read-only hint of the dashboard read it.
- The payment type is called "Zahlungstyp" everywhere (field `payment_type`), never "Zahlungsart".
- Page titles: each page renders its own `h1`; `document.title` is the static "Verwalino".
- Spelling: visible copy keeps umlauts and ß ("wählen", "Rücklage", "Eigentümer", "Durchführung");
  enum values such as `UMLAGEFAEHIG`, URL paths and template placeholders stay ASCII.
  `frontend/src/lib/copyHygiene.test.ts` fails on the transliterated spellings that occurred (the word
  list is `frontend/src/lib/transliteratedSpellings.json`; extend it when a new one appears) and on
  three dots, "z.B.", a hyphen or en dash as the empty value, a role named outside `lib/roles.ts` and
  "Zahlungsart". The backend source test `backend/tests/test_copy_hygiene.py` reads the same word list
  for the texts the backend writes: the PDF renderers, the engine and statement labels and the mail
  templates. Deviation: the WEG annual statement PDF and the WEG engine are exempt there, and the WEG
  settlement page and the dunning notices page from the punctuation rules, until the open changes that
  own them have landed; the guard fails on an exemption whose file no longer holds what it is exempt
  for, so the entry goes with the fix.
- Cost category labels are stored by migration 0005 partly with ASCII spellings ("Muellbeseitigung",
  "Entwaesserung / Abwasser"). Every place that shows a label (the cost form, the statement lines and
  PDF, the reports, the DATEV sources, the previous-plan proposal) reads it through
  `category_display_label` in `backend/app/models/cost_category.py`, so it shows with umlauts without
  a data migration. The WEG statement lines still read the stored label.
- A new cost starts as "Prüfung nötig". Its page says why it needs "Bestätigen": only confirmed
  positions count in statements, reports and the DATEV export, and a confirmed position can only be
  corrected.
- Payment types: `PAYMENT_TYPE_LABELS` in `lib/paymentTypes.ts` names each type once ("Rücklagenanteil",
  "Rücklagenentnahme"); the payment, rent account, open items, dunning and report pages read it; the
  bank assignment list keeps its own map typed by the API's payment type, which also has `NACHZAHLUNG`;
  change a spelling there too.

Spelling change on the pages outside the property, unit, person and cost screens (synthetic data, test database):

| Screen | 1280 px | 360 px |
|---|---|---|
| New payment, owner type | [before](docs/assets/design/ascii-copy/before-payments-1280.png) · [after](docs/assets/design/ascii-copy/after-payments-1280.png) | [before](docs/assets/design/ascii-copy/before-payments-360.png) · [after](docs/assets/design/ascii-copy/after-payments-360.png) |
| New dunning notice, owner recipient | [before](docs/assets/design/ascii-copy/before-dunning-1280.png) · [after](docs/assets/design/ascii-copy/after-dunning-1280.png) | [before](docs/assets/design/ascii-copy/before-dunning-360.png) · [after](docs/assets/design/ascii-copy/after-dunning-360.png) |
| Meeting detail | [before](docs/assets/design/ascii-copy/before-meeting-1280.png) · [after](docs/assets/design/ascii-copy/after-meeting-1280.png) | [before](docs/assets/design/ascii-copy/before-meeting-360.png) · [after](docs/assets/design/ascii-copy/after-meeting-360.png) |
| Resolution register, no property | [before](docs/assets/design/ascii-copy/before-resolutions-1280.png) · [after](docs/assets/design/ascii-copy/after-resolutions-1280.png) | [before](docs/assets/design/ascii-copy/before-resolutions-360.png) · [after](docs/assets/design/ascii-copy/after-resolutions-360.png) |
| New bank account, reserve type | [before](docs/assets/design/ascii-copy/before-bankaccounts-1280.png) · [after](docs/assets/design/ascii-copy/after-bankaccounts-1280.png) | [before](docs/assets/design/ascii-copy/before-bankaccounts-360.png) · [after](docs/assets/design/ascii-copy/after-bankaccounts-360.png) |
| Rent account, owner view | [before](docs/assets/design/ascii-copy/before-mietkonto-1280.png) · [after](docs/assets/design/ascii-copy/after-mietkonto-1280.png) | [before](docs/assets/design/ascii-copy/before-mietkonto-360.png) · [after](docs/assets/design/ascii-copy/after-mietkonto-360.png) |

### Property page: knowledge documents and uploaded files

One word names one list on the property page. The block „Dokumente & Wissen“ counts what the answers of
the building knowledge rest on, the knowledge documents and the rules a declaration import fills when it
is applied („Übernommen“): „1 Quelldokument · 0 Regeln“. The word follows the number („1 Quelldokument“,
„2 Quelldokumente“, „1 Regel“, „2 Regeln“). A muted sentence under the count says where they are found:
“Die Quelldokumente finden Sie unter „Dokumente & Wissen öffnen“. Die Liste „Dokumente“ weiter unten zeigt
die zu diesem Objekt hochgeladenen Dateien.” The list „Dokumente“ is the attachments panel
(`AttachmentsPanel.tsx`); the original files of an import stay with the import and are not attachments of the
property, so the count and the list differ by design.

Property page after a declaration import (synthetic data, test database):

| Screen | 1280 px | 360 px |
|---|---|---|
| Block „Dokumente & Wissen“, one document, no uploaded file | [before](docs/assets/design/knowledge-documents/before-1280.png) · [after](docs/assets/design/knowledge-documents/after-1280.png) | [before](docs/assets/design/knowledge-documents/before-360.png) · [after](docs/assets/design/knowledge-documents/after-360.png) |

### Lease and manual cost amount validation

Lease create/edit and manual cost entry reuse the rent-change amount parser
without floating-point conversion. Inputs accept decimal comma or dot and
strict German grouping with a decimal comma (“2.250,00” → “2250.00”).
Malformed grouping, negative values, non-finite values, more than two decimal
places and amounts beyond twelve integer digits are refused before sending.
The cost VAT percentage uses the same separators within its three-integer-digit
storage bound. Both valid advances remain independent, including zero heating.
Optional empty amounts stay absent/null; entered zero remains zero.

A failed amount check keeps all inputs. The form shows a German alert naming
the first invalid field, marks that input with `aria-invalid` and connects it to
the alert with `aria-describedby`. For example, the lease says “Bitte geben Sie
die Kaltmiete als gültigen EUR-Betrag ein.” and the cost form says “Bitte geben
Sie den Bruttobetrag als gültigen EUR-Betrag ein.”. VAT rate uses “gültigen
Prozentsatz”. Correcting and submitting revalidates the form.

For a residential deposit above three net base rents, the server returns the
existing form alert with “Die Kaution darf höchstens drei Nettokaltmieten betragen
(2.250,00 €).” at 750 EUR rent. The form retains the entered 2,400 EUR so it can be
corrected to the permitted 2,250 EUR and saved. This business refusal uses the
existing server-error surface; commercial units are exempt.

The running test stack supplies the synthetic money-input evidence below.
“Before” is the failed save on main; “after” shows the reloaded lease form or
saved cost list. Error images show the retained “abc” and its associated alert.

| State | Lease 1280 / 360 px | Cost 1280 / 360 px |
|---|---|---|
| Before | [1280](docs/assets/design/money-inputs-lease-1280-before.png) / [360](docs/assets/design/money-inputs-lease-360-before.png) | [1280](docs/assets/design/money-inputs-cost-1280-before.png) / [360](docs/assets/design/money-inputs-cost-360-before.png) |
| After | [1280](docs/assets/design/money-inputs-lease-1280.png) / [360](docs/assets/design/money-inputs-lease-360.png) | [1280](docs/assets/design/money-inputs-cost-1280.png) / [360](docs/assets/design/money-inputs-cost-360.png) |
| Invalid | [1280](docs/assets/design/money-inputs-lease-invalid-1280.png) / [360](docs/assets/design/money-inputs-lease-invalid-360.png) | [1280](docs/assets/design/money-inputs-cost-invalid-1280.png) / [360](docs/assets/design/money-inputs-cost-invalid-360.png) |

### Number, money, date and size formats

Use the money and date contracts below; carry amounts as decimal strings.

In the asset report's “Vermögensaufstellung”, the four reserve development rows
appear under “Erhaltungsrücklage” as “Anfangsbestand”, “Zuführungen”, “Entnahmen”
and “Endbestand”, without repeating the stored internal labels. Every amount in
the holdings table uses the same shared German currency formatter as the
reserve ledger (`3.000,00 €`), including bank balances, receivables, payables and
signed reserve adjustments.
The closing row remains bold and retains its calculation explanation. Other
report positions retain their existing labels, notes, order and values.
The four reserve notes display the legacy word `Zufuehrungen` as `Zuführungen`,
preserving all other stored wording, including shorter historical closing formulas.

Synthetic finalized report from the test database (1280 and 360 px):

| | Desktop | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/asset-report-reserve/before-1280.png) | [View](docs/assets/design/asset-report-reserve/before-360.png) |
| After | [View](docs/assets/design/asset-report-reserve/asset-report-1280.png) | [View](docs/assets/design/asset-report-reserve/asset-report-360.png) |

`frontend/src/lib/format.ts` provides the shared display helpers below; every
displayed money, date, datetime, percentage and IBAN value renders through them.
`frontend/src/lib/format.test.ts` tests the helpers, and
`frontend/src/lib/callSites.test.ts` fails when a hand-rolled date, a `toLocaleDateString`
call, an amount followed by `EUR` or a raw date or timestamp field returns to a call site.
Inputs show and accept what the user types: they are not display call sites; see
"German amounts in the money forms" for them.

| What | Contract | Implemented by |
|---|---|---|
| Money | `1.234,56 €`: `.` thousands, `,` decimals, always two, sign first (`-1.234,56 €`), no float arithmetic | Shared `formatMoney(cents)` in `lib/format.ts`, fed by `centsFromDecimal()` for API decimal strings; used by every money call site |
| Result of a statement, a balance with a direction | The direction is a word and the amount has no sign: „Guthaben 144,60 €“, „Nachzahlung 144,60 €“, zero „0,00 €“ without a word (the row of a statement is labelled „Ergebnis“), never „-144,60 €“ next to „Guthaben“. In a table cell word and amount share one line, right-aligned; in the key/value row of a statement the word is the label | `directedMoney` and `formatDirectedMoney` in `lib/format.ts`; `formatBalance` there for a rent or Hausgeld balance („Rückstand 500,00 €“, „Guthaben 500,00 €“, zero „0,00 €“; the Hausgeld Saldo of the work overview); `settlementResult` in `lib/settlementContext.ts` for the statement detail, its preview and the „Ergebnis“ column of the list, `settlementDirected` for a part of the result (a subtotal of the „Zusammenfassung“, the balance of a correction preview). A figure whose label names its direction needs no second word; a neutral figure (an advance payment, a cost, a share, income less expenses) keeps its sign |
| Date | `TT.MM.JJJJ`, e.g. `05.03.2026`, from the ISO API value | Shared `formatDate(iso)` in `lib/format.ts` |
| Date and time | `TT.MM.JJJJ, HH:MM Uhr`, e.g. `31.10.2026, 14:05 Uhr`, Europe/Berlin calendar, no seconds | Shared `formatDateTime(iso)` in `lib/format.ts`; `formatDate(iso)` maps timestamps to the Europe/Berlin calendar date |
| Elapsed time | `42 s`, `2 Min. 5 s`, `1 Std. 2 Min.`: whole seconds under a minute, minutes with seconds under an hour, then hours with minutes; never negative | Shared `formatElapsed(seconds)` in `lib/format.ts`; used by the running step of the declaration import status page |
| Long date | weekday and month in words ("Freitag, 30. Oktober 2026") | `dateLabel` in `WorkOverview.tsx` |
| Monthly Hausgeld installments | One amount when all installments are equal (`100,00 €`), otherwise one line per run of equal installments with its calendar months, counted from the plan's first month: `83,34 € (Januar–April)` above `83,33 € (Mai–Dezember)`; month names `Januar Februar März April Mai Juni Juli August September Oktober November Dezember`; a single month is named alone (`333,34 € (Juli)`) | Shared `hausgeldInstallmentRuns(annual, periodStart, periodEnd)` in `lib/hausgeldInstallments.ts`; used by the owner-advance table of the economic plan |
| Plain numbers | `Intl.NumberFormat("de-DE")` / `toLocaleString("de-DE")` (`1.234.567`) | `PropertyDetailPage.tsx`, `AttachmentsPanel.tsx` |
| File size | Documents of an object, unit, person and mandate, receipts and inbox documents: `512 B`, `12 KB` (whole), `1,5 MB` (one decimal, comma); 1.572.864 bytes read `1,5 MB` on every page. The number and the unit are joined by a non-breaking space (`\u00a0`), so a narrow screen never wraps between them | Shared `formatFileSize(bytes)` in `lib/format.ts` (`AttachmentsPanel.tsx`, `MandateDetailPage.tsx`, `InvoiceDocumentsPage.tsx`, `InvoiceDocumentDetailPage.tsx`, `IntakeBatchPage.tsx`) |
| Percentage | `19 %`, `5,5 %`: decimal comma, no trailing zeros, a normal space before the sign; a value that is no plain decimal renders as stored | Shared `formatPercent(value)` in `lib/format.ts`; used by the rate of the invoice proposal. For cost and receipt VAT rates, `formatDecimal` preserves the stored precision (`19,00 %`); the inbox and invoice proposal pages use `formatVatRate`, which shows at least two decimals (`19,00 %` for a stored `19.0`). |
| IBAN | grouped in blocks of four (`DE75 5121 0800 1245 1261 99`); SEPA confirmation input removes whitespace and upper-cases it, so pasting grouped or ungrouped is accepted | Shared `formatIban(iban)` in `lib/format.ts` for displays; `normalizedIban` in `components/SepaExport.tsx` for the confirmation input |
| Empty value | `—` on every page, never `-` or `–` (also as a returned value: `return "—"`) | Guarded by `lib/copyHygiene.test.ts` |
| Date input | Display `TT.MM.JJJJ`, send `YYYY-MM-DD`. Append `THH:MM` for local time. | `parseGermanDate`, `parseGermanTime` and `formatDate` |
| Money input | accept `1234,56`, `1.234,56` and `1234.56`, send `1234.56`; a stored amount pre-fills as `1.234,56` | `parseGermanAmount`, `amountReader` and `amountInputValue` in `lib/germanAmount.ts` (see below) |
| Quantity input | accept `1234,5`, `1.234,5` and `1234.5` (up to six decimals, no sign), send `1234.5` as typed, without padding; a stored quantity pre-fills as `1.234,5000` | `parseGermanQuantity`, `amountReader().quantity` and `quantityInputValue` in `lib/germanAmount.ts` (see below) |

An amount with a direction shows the word and the unsigned amount, lists included: a credit `Guthaben 144,60 €`, what is due and
unpaid `Rückstand 100,00 €`, a settlement `Nachzahlung 2.730,00 €`, a balance that also holds what is not yet due `Offen 1.900,00 €`;
never `-144,60 €`, never a minus beside the word and never the word in brackets after the amount (`formatBalance`,
`formatDirectedMoney` with `OPEN_BALANCE_WORDS` or `OWED_PLAIN_WORDS`, all in `lib/format.ts`; the audit
checks `amounts` and `direction` fail on each). The word is the one that is true of the amount: „Rückstand“ only for what is due,
„Offen“ for a balance that mixes both. A figure whose label already names its direction shows no word on the owed side: the column
„Offen“ and the row „noch nicht fällig“ keep a positive amount plain, and read `Guthaben 50,00 €` when it is a credit. Zero is
plain, `0,00 €`. A neutral figure keeps its sign: a running balance, a bank transaction (the sign is the direction of the
booking) and a column that sums both directions.

### German amounts in the money forms

Every money input reads what the user typed with the one parser `parseGermanAmount` (`lib/germanAmount.ts`) and
sends the API decimal `1234.56`; the API never sees the text of the field.

- **Accepted:** `1234,56`, `1.234,56`, `1234.56`, a whole number (`600`), a leading minus where the field allows a
  negative amount (an account balance), at most twelve integer digits and two decimals. `-0,00` is `0.00`.
- **Refused, never guessed:** a thousands dot without the decimal comma (`1.234`, which could be read two ways),
  three decimals (`0.001`), `1,234.56`, a euro sign, spaces and any other text. Typing `abc` or `6.000,0x` keeps
  the text in the field, sends nothing and shows “Rücklagenzuführung (Jahr): Bitte eine Zahl wie 1.234,56 mit
  höchstens zwei Nachkommastellen eingeben.” with the label of the field in front (“nichtnegative Zahl” for a
  field that does not take a minus, “positiven Betrag” for a payment, which refuses `0,00` too); the invalid input
  is `aria-invalid` and described by the message where the field has its own message line.
- **Empty and zero:** a field the user left empty is “nothing entered” (not sent, or the “Unbekannt” of an
  account balance or a paid Hausgeld, or an optional field); a typed `0,00` is the amount `0.00`. The “Kontostand” of
  an asset report is not optional: while one account is empty, “Berechnen”, “Finalisieren” and “Datengrundlage
  speichern” send nothing and name the account at its field (`aria-invalid`, described by the message, `role="alert"`):
  “Kontostand · Girokonto: Bitte den Kontostand zum Stichtag eingeben, bei einem leeren Konto 0,00.” The new
  tenancy's “Heizkosten-Vorauszahlung (EUR) *” starts empty with the placeholder `0,00` instead of assuming zero.
- **Stored amounts open in the same notation:** a field filled from a stored amount shows `600,00` or
  `1.250,50` (`amountInputValue`, no euro sign), never `600.00`; the “Kontostand” fields of an asset report draft
  open with what its last saved “Datengrundlage” holds (`12.345,67`, `0,00`, `-250,00`; an account with none stays
  empty and is never filled with `0,00`); saving it unchanged sends the same decimal, and the
  edit forms of a tenancy send only the amounts the user changed. Money placeholders read `700,00`, not `0.00`.
- **Where it applies:** the cost item of a receipt (“Kostenposition aus Beleg erstellen”) and the edit and correction
  forms of a cost item (“Bruttobetrag”, “USt-Betrag”, “USt-Satz (%)”, “Umlagefähiger Betrag (Mieter)”), the economic plan
  (create form, positions, “Rücklagenzuführung (Jahr)”, the amounts of “Plan aus Vorjahres-Ist” and the monthly
  amounts of “Hausgeld buchen”), the asset report (reserve opening balance, account balances, receivables and
  payables), the WEG settlement (opening balance, paid Hausgeld, the corrections of the Rücklagenbuch: “Betrag”,
  “Korrigierter Anfangsbestand (gesamt)”, “Verbleibender Korrekturbetrag”), the settlement's external and manual
  amounts and its two advance totals (“Vorauszahlungssummen ändern”), a new payment, a special levy (“Betrag
  (EUR)”), the split of a bank transaction (“Betrag (EUR)”), the dunning forms (“Mindestrückstand (EUR)” of the
  Mahnlauf, “Mahngebühr Stufe 1–3 (EUR)” of the Mahneinstellungen) and the tenancy forms, which `rentAmount` serves
  through the same parser, and the amount fields of the intake panels: „Brutto · Zeile n“ and „Umsatzsteuer · Zeile n“
  of „Kostenaufteilung vorschlagen“ (they open with the reviewed invoice's amounts, `1.250,50`), „Exakter Mieterbetrag · Zeile n“ of
  „Behandlung der Kosten prüfen“ and „Bruttobetrag geprüft“ and „Umsatzsteuerbetrag (optional)“ of „Rechnungsfelder prüfen“
  (they open with the extracted or last reviewed amounts). These fields stay plain text inputs without `inputMode`, because
  a credit note's minus sign is not on the decimal keypad; they hold up to `-999.999.999.999,99`. An empty field keeps the
  general message of its panel, a text that is no amount names the field („Exakter Mieterbetrag · Zeile 1: Bitte eine Zahl wie
  1.234,56 …“) and sends nothing; the VAT rate is a percentage and keeps its own check. The “Datengrundlage bestätigen”
  card saves the same decimals and refuses while an amount is invalid. A field that cannot be sent while its text is
  invalid (the Mahnlauf's “Mindestrückstand (EUR) *”, the amounts of “Plan aus Vorjahres-Ist”) shows the same message at once and stays `aria-invalid`; the others show it on
  saving. “Mahngebühr Stufe 1–3 (EUR)” keeps what is typed, so `1.2` is not turned into `1,2` on the way to `1.200,00`.
- **Quantities (one parser, other decimals):** a consumption, a base area and a share of the statement are read by the
  same parser with their own allowed digits (`parseGermanQuantity`: eighteen integer digits, no sign, no padding). The decimals
  follow what the server takes: a heating slice (`Grundmenge`, `Heizverbrauch`) is exact to six decimals (`HeatingSliceIn`),
  but the „Verbrauchsanteil“ (any decimal from 0.50 to 0.70, `HeatingConfigIn`) and the „Verbrauch (…)“ of a unit (`Decimal(...)`,
  no check) have no limit of decimals, so a stored `0.6666666666` loads, shows as `0,6666666666` and is sent back unchanged
  (`ANY_DECIMALS`). `1.234,5` and `1234,5` are `1234.5`, `1,5` and `1.5` are `1.5`, `1234.5000` is sent as `1234.5000`. A thousands
  dot without the decimal comma is ambiguous and refused (`1.234`, `12.345`, `1.000`), as are `1,234.50`, a minus, more than six
  decimals of a slice and any other text. A field that holds only spaces is nothing entered, for the field and for the actions alike. The field keeps the text as typed (no `.` to `,` rewriting while typing) and shows
  „Grundmenge …: Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma und höchstens sechs Nachkommastellen
  eingeben.“ (without „und höchstens sechs Nachkommastellen“ where the server has no limit) beside the field (`aria-invalid`, `role="alert"`, the label of the field in front). „Grundmenge“ and „Heizverbrauch“
  of the internal heating cost table and „Verbrauchsanteil“ keep „Berechnen“, „Vorschau“ and „Finalisieren“ disabled
  while a text is invalid, with the explanation line „Interne Heizkosten: gültige Angaben …“; the „Verbrauch (…)“ of a
  unit shows its refusal at the field and again above the buttons when one of them is clicked. A stored quantity opens in German (`quantityInputValue`:
  `75,50`, `1.234,5000`; a whole quantity without a thousands dot, `1000`, because the parser refuses `1.000`) and is sent back
  unchanged.
- **Guard:** `frontend/src/lib/moneyInputs.test.ts` lists every `inputMode="decimal"` input and every hand-written
  `replace(",", ".")` of the application: converted (`parsed`) or no amount (`other`, with its reason). A new one fails the
  test until it is listed; a text input without `inputMode` that sends its raw text is not seen by it. The amount fields of the
  intake panels carry no `inputMode`; the test lists their four files (`api/allocationProposals.ts`, `AllocationProposalPanel`,
  `AllocationTreatmentPanel`, `InvoiceReviewPanel`) and fails when one drops the parser import, calls `Number(` or `parseFloat(`,
  or no longer opens a stored amount with `amountInputValue`. `lib/germanAmount.test.ts` holds the accepted and refused formats.

Synthetic records on the test database, captured by the browser scenarios that reach each form
(`VERWALINO_CAPTURE_DESIGN=1`; `VERWALINO_CAPTURE_STATE=before` on the previous frontend, `after` otherwise), at 1280 and
360 px. A page picture shows the page content, a card picture the one form card. What each pair shows:

- **Economic plan, create form** (`economic_plan_reserve.feature`): “Rücklagenzuführung (Jahr)” starts as `0.00` before
  and as `0,00` after.
- **Economic plan, calculated** (`german_amount_forms.feature`): before, “Invalid decimal for planned_amount: 4.000,00”
  under “Datengrundlage speichern”; after, “Hausgeld-Vorschüsse je Eigentümer” with 7.800,00 € and 5.200,00 € for the
  owners at 600/400 and the planned costs 4.000,00 €, 3.000,00 € and 6.000,00 €. At 360 px the owner table scrolls
  sideways inside its card, so that picture shows the owners and only the start of the “Jahresvorschuss” column.
- **Cost item from a receipt** (`german_amount_forms.feature`): before, the form still filled with `238,00` and the
  refusal “Eingaben unvollständig oder ungültig. Bitte die angegebenen Felder prüfen.” above the page, naming no
  field; after, the saved cost item with “Bruttobetrag” 238,00 €.
- **Stored tenancy, edit form** (`german_amount_forms.feature`, the form card): “Kaltmiete (EUR) *”,
  “Betriebskosten-Vorauszahlung (EUR) *” and “Heizkosten-Vorauszahlung (EUR) *” read `700.00`, `150.00` and `0.00`
  before and `700,00`, `150,00` and `0,00` after.
- **WEG settlement, card “Berechnung & begründete Rücklagenwerte”** (`weg_settlement.feature`, after “Aus Zahlenstand
  übernehmen”): the paid Hausgeld reads `7200.00`, `2400.00` and `2400.00` before and `7.200,00`, `2.400,00` and
  `2.400,00` after; the placeholder of “Rücklagen-Anfangsbestand” is `0.00` before and `700,00` after.
- **Asset report, card “Vermögenswerte erfassen”** (`maintenance_reserve_ledger.feature`, the empty draft): the
  placeholder of “Rücklage Anfangsbestand” is `0.00` before and `700,00` after.
- **Asset report, card “Vermögenswerte erfassen” after a reload** (`asset_report_kontostand.feature`, #1155): the
  fields “Kontostand · Girokonto” and “Kontostand · Rücklagenkonto” are empty before although `12.345,67` and `-250,00`
  were saved with the Datengrundlage, and show `12.345,67` and `-250,00` after. A draft without a saved balance
  shows both fields empty and, after “Berechnen”, the refusal under “Kontostand · Girokonto” (only the after picture,
  `asset-report-balances-missing-after-<width>.png`; before, the same click sent an empty value and the page showed
  “Invalid decimal for balance:” in the error card).

The settlement's external and manual amounts and the new payment have no picture: no browser scenario reaches the
first, and the one that reaches the payment form (`deposits.feature`) runs at the default desktop width only and types
`900.00`, which both frontends accept. Their changes, the amounts the asset report saves and the refusal messages of
every form (`abc` in a field) are covered by the component tests only (`SettlementDetailPage.test.tsx`,
`PaymentsPage.test.tsx`, `AssetReportDetailPage.test.tsx` and the tests of the other pages); no scenario was added just
for a picture.

| Form | Before 1280 px | After 1280 px | Before 360 px | After 360 px |
| --- | --- | --- | --- | --- |
| Economic plan, create form | [View](docs/assets/design/german-amount-forms/plan-create-before-1280.png) | [View](docs/assets/design/german-amount-forms/plan-create-after-1280.png) | [View](docs/assets/design/german-amount-forms/plan-create-before-360.png) | [View](docs/assets/design/german-amount-forms/plan-create-after-360.png) |
| Economic plan, calculated | [View](docs/assets/design/german-amount-forms/plan-before-1280.png) | [View](docs/assets/design/german-amount-forms/plan-after-1280.png) | [View](docs/assets/design/german-amount-forms/plan-before-360.png) | [View](docs/assets/design/german-amount-forms/plan-after-360.png) |
| Cost item from a receipt | [View](docs/assets/design/german-amount-forms/receipt-before-1280.png) | [View](docs/assets/design/german-amount-forms/receipt-after-1280.png) | [View](docs/assets/design/german-amount-forms/receipt-before-360.png) | [View](docs/assets/design/german-amount-forms/receipt-after-360.png) |
| Stored tenancy, edit form | [View](docs/assets/design/german-amount-forms/tenancy-before-1280.png) | [View](docs/assets/design/german-amount-forms/tenancy-after-1280.png) | [View](docs/assets/design/german-amount-forms/tenancy-before-360.png) | [View](docs/assets/design/german-amount-forms/tenancy-after-360.png) |
| WEG settlement, paid Hausgeld and opening balance | [View](docs/assets/design/german-amount-forms/weg-settlement-before-1280.png) | [View](docs/assets/design/german-amount-forms/weg-settlement-after-1280.png) | [View](docs/assets/design/german-amount-forms/weg-settlement-before-360.png) | [View](docs/assets/design/german-amount-forms/weg-settlement-after-360.png) |
| Asset report, opening balance | [View](docs/assets/design/german-amount-forms/asset-report-before-1280.png) | [View](docs/assets/design/german-amount-forms/asset-report-after-1280.png) | [View](docs/assets/design/german-amount-forms/asset-report-before-360.png) | [View](docs/assets/design/german-amount-forms/asset-report-after-360.png) |
| Asset report, Kontostand after a reload | [View](docs/assets/design/german-amount-forms/asset-report-balances-before-1280.png) | [View](docs/assets/design/german-amount-forms/asset-report-balances-after-1280.png) | [View](docs/assets/design/german-amount-forms/asset-report-balances-before-360.png) | [View](docs/assets/design/german-amount-forms/asset-report-balances-after-360.png) |
| Asset report, Kontostand missing (after only) | | [View](docs/assets/design/german-amount-forms/asset-report-balances-missing-after-1280.png) | | [View](docs/assets/design/german-amount-forms/asset-report-balances-missing-after-360.png) |

### Unit areas, dunning fees and bank split amounts

- Unit creation and editing accept `75,50` or `75.50` for “Fläche (m²)” and
  “Beheizte Fläche (m²)”. A rejected area shows the German explanation below the
  affected field and associates it with the input. For example: “Fläche: Bitte eine
  Zahl wie 75,50 mit höchstens zwei Nachkommastellen eingeben.” Editing the location
  preserves the stored area values unless a new area is entered.
- The individual tenant and owner fee fields accept `0,00` as an explicit zero.
  An empty field uses the standard fee. Invalid text leaves the form open and shows
  “Mahngebühr: Bitte einen Betrag wie 0,00 eingeben.”
- “Betrag (EUR)” in the split dialog accepts `2.250,00` and is read by the same parser as every other
  money input (`parseGermanAmount`). The remaining amount and
  the booking use the same exact value. Invalid input leaves all split rows editable
  and identifies the amount by row, starting with “Betrag in Splitzeile 1: Bitte einen
  positiven Betrag wie 2.250,00 eingeben”. On submission, the dialog scrolls the
  validation message into view, including at 360 × 640 px.
- Grouped money requires the decimal comma in these controls. A plain decimal
  point remains available with up to two fractional digits.

Synthetic data in the portable installation, captured at both viewport widths.

| Form | 1280 px | 360 px |
| --- | --- | --- |
| Unit area | [before](docs/assets/design/german-form-inputs/unit-area-before-1280.png) · [after](docs/assets/design/german-form-inputs/unit-area-after-1280.png) | [before](docs/assets/design/german-form-inputs/unit-area-before-360.png) · [after](docs/assets/design/german-form-inputs/unit-area-after-360.png) |
| Tenant dunning fee | [before](docs/assets/design/german-form-inputs/fee-tenant-before-1280.png) · [after](docs/assets/design/german-form-inputs/fee-tenant-after-1280.png) | [before](docs/assets/design/german-form-inputs/fee-tenant-before-360.png) · [after](docs/assets/design/german-form-inputs/fee-tenant-after-360.png) |
| Owner dunning fee | [before](docs/assets/design/german-form-inputs/fee-owner-before-1280.png) · [after](docs/assets/design/german-form-inputs/fee-owner-after-1280.png) | [before](docs/assets/design/german-form-inputs/fee-owner-before-360.png) · [after](docs/assets/design/german-form-inputs/fee-owner-after-360.png) |
| Deposit split | [before](docs/assets/design/german-form-inputs/deposit-before-1280.png) · [after](docs/assets/design/german-form-inputs/deposit-after-1280.png) | [before](docs/assets/design/german-form-inputs/deposit-before-360.png) · [after](docs/assets/design/german-form-inputs/deposit-after-360.png) |

### Economic plan draft reserve

A new draft without saved input rows pre-fills “Rücklagenzuführung (Jahr)” with
the amount from “Übersicht”, including zero. A blank or invalid reserve blocks
“Berechnen” and “Finalisieren” without changing the cost rows. The field shows
“Rücklagenzuführung (Jahr): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei
Nachkommastellen eingeben.” underneath, with an alert associated through
`aria-describedby` and `aria-invalid` on the input. An invalid cost amount shows the same
message with “<Kategorie> – Jahresbetrag” in front. Editing the reserve or an amount clears
the alert. Decimal comma, thousands dot and decimal dot are accepted (“6.000,00”, “6000,00”,
“6000.00”); the editor opens with the stored amounts in German notation (“6.200,20”) and the
request carries an exact decimal string.

The screenshots use synthetic WEG records on a disposable PostgreSQL installation.
EUR 7,200.00 in planned costs and zero reserve produce a EUR 600.00 monthly advance.
At 360 px, the result capture is scrolled horizontally to show the monthly amount.

| Draft reserve | 1280 px | 360 px |
|---|---|---|
| Before: blank editor and failed calculation | [Desktop](docs/assets/design/economic-plan-reserve/before-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/before-360.png) |
| After: stored zero in the editor | [Desktop](docs/assets/design/economic-plan-reserve/after-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/after-360.png) |
| After: calculated advance | [Desktop](docs/assets/design/economic-plan-reserve/result-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/result-360.png) |
| After: cleared reserve, costs retained | [Desktop](docs/assets/design/economic-plan-reserve/invalid-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/invalid-360.png) |

After “Berechnen”, reopening a manual draft restores the calculated cost rows
and reserve in the editor. If either changes, the previous calculated amounts
are hidden and “Finalisieren” is disabled until another calculation succeeds.
The editor explains: “Die Berechnung passt nicht zu den aktuellen Eingaben.
Bitte vor dem Finalisieren neu berechnen.” Data-basis confirmation remains
required. The 360 px after image scrolls the cost table to the annual amount.

| Reopened calculated draft | 1280 px | 360 px |
|---|---|---|
| Before: missing editor row | [Desktop](docs/assets/design/economic-plan-reserve/reopen-before-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/reopen-before-360.png) |
| After: editable 7,200 EUR cost | [Desktop](docs/assets/design/economic-plan-reserve/reopen-after-1280.png) | [Phone](docs/assets/design/economic-plan-reserve/reopen-after-360.png) |

### Economic plan refused calculation

When “Berechnen” or “Finalisieren” of a draft is refused by the calculation (for example co-owner
shares that add up to neither 1 nor 100), the draft shows no result of an earlier calculation: the
refusal discards the draft's stored lines and addressees, so `Hausgeld-Vorschüsse je Eigentümer`,
`Geplante Kosten (berechnet)` and the document addressees disappear, and they stay away after
loading the page again. The cost rows and the reserve of the last calculation stay editable. After a
refusal the page loads the plan again and replaces what it shows; any other failed request leaves
the shown plan as the server holds it. The “Fehler:” notice is scrolled into view
(`scrollIntoView({ block: "nearest" })` on the page's scroll area) when its text appears, because the
buttons that raise it sit below it. A finalized plan is never touched by a refusal.

Synthetic test-database WEG with two units of 500 MEA, Bernd and Carla owning unit 1 with shares of 50
and 50, 12.000,00 € of planned costs and zero reserve (250,00 € per month each). Carla's share is then
corrected to 30 and the plan is calculated again. Before views show main revision `cd8d1737`, after
views this change.

| Refused calculation | 1280 px | 360 px |
|---|---|---|
| Right after “Berechnen” | [before](docs/assets/design/economic-plan-refused-calculation/refused-before-1280.png) · [after](docs/assets/design/economic-plan-refused-calculation/refused-after-1280.png) | [before](docs/assets/design/economic-plan-refused-calculation/refused-before-360.png) · [after](docs/assets/design/economic-plan-refused-calculation/refused-after-360.png) |
| Same page scrolled to its end | [before](docs/assets/design/economic-plan-refused-calculation/refused-below-before-1280.png) · [after](docs/assets/design/economic-plan-refused-calculation/refused-below-after-1280.png) | [before](docs/assets/design/economic-plan-refused-calculation/refused-below-before-360.png) · [after](docs/assets/design/economic-plan-refused-calculation/refused-below-after-360.png) |
| After loading the page again | [before](docs/assets/design/economic-plan-refused-calculation/reloaded-before-1280.png) · [after](docs/assets/design/economic-plan-refused-calculation/reloaded-after-1280.png) | [before](docs/assets/design/economic-plan-refused-calculation/reloaded-before-360.png) · [after](docs/assets/design/economic-plan-refused-calculation/reloaded-after-360.png) |

### Rent and owner account due-date split

“Mietkonto” retains the full reporting period and adds the labelled date input
“Fällig am *” for the tenant and the unit view, defaulting to the local current date. Changing
it clears the previous result until “Abrufen” loads the selected cutoff.
The legacy summary table keeps “Soll gesamt”, “Ist gesamt” and “Saldo”; a positive
Saldo has no arrears suffix or warning colour. A tenant account whose lease was also
paid into accounts of other accounting scopes adds the row “davon Zahlungen aus anderen
Abrechnungskreisen” directly below “Ist gesamt”, one signed amount through `formatMoney`
and without any payment, account or date; it is absent when no such payment counts. Two rows follow:
“davon fällig” (positive: “Rückstand 100,00 €”; negative: “Guthaben 100,00 €”) and “noch nicht fällig”
(a credit reads “Guthaben 50,00 €”; a positive amount is plain, the label says it is owed). “Saldo” holds due and
not yet due amounts, so a positive one is no arrears and reads “Offen 1.900,00 €”, a credit “Guthaben 600,00 €”. The “Offen” column of the
detail rows is plain when positive and reads “Guthaben 50,00 €” for a credit (`OWED_PLAIN_WORDS`); “Soll”, “Ist” and the other-scope line
keep their sign through `formatMoney`. The detail rows keep the same amounts
and show the backend due classification
below the period: “fällig” or “noch nicht fällig” for nonzero signed amounts,
“ausgeglichen” for zero. Positive open amounts remain neutral; credits
never carry an arrears label. “Offene Posten” reads its period balance like the “Saldo”, “Zeitraumsaldo: Offen 755,40 €” or
“Zeitraumsaldo: Guthaben 144,60 €” (it includes what is not yet due, as its note says), and its “Offen” column like the detail rows.
Unit rows also show “Fällig am DD.MM.YYYY” from the backend, including the
resolved working-day shift. The full-period balance stays visible as the cutoff changes.

The unit view („Einheit (Hausgeld)“, one claim and one account per unit, #1125) says which Soll it shows, who owns
the unit and why a due date moved. The select “Einheit *” lists the units of WEG objects as
“<WEG-Objekt> · Einheit <Nummer>” (by object name, then number in natural order) and offers the finalized plans of the
chosen unit's object only. The card “Kontoauszug” opens with the line “Eigentümer im Zeitraum: Bernd Brandt, Carla
Brandt”; an owner who changes inside the period carries the dates, “Bernd Brandt (bis 30.06.2026), Dora Dietz (ab
01.07.2026)”, and a unit nobody owns in the period reads “Eigentümer im Zeitraum: keiner eingetragen”. A row whose due date falls
in a gap of the ownership history adds the muted line “Eigentümer unbekannt” below the period; no payment settles that claim. The plan option without
a plan reads “Ohne Wirtschaftsplan (nur Sonderumlagen und Ist)”. A muted note, under the form
until “Abrufen” loads the account and then directly under “Kontoauszug”, says: “Ohne
Wirtschaftsplan wird kein Hausgeld-Soll gezeigt, nur Sonderumlagen. „Hausgeld buchen“
bucht Zahlungen, nicht das Soll. Als Ist zählen die Zahlungen der Eigentümer des Objekts, soweit
sie dieser Einheit zugerechnet werden.” With a plan chosen, that note is gone and a muted note under the
form words the plan's due day and the rule as the plan page does: “Fälligkeit: jeweils zum
N. des Monats. Fällt der Termin auf einen Samstag, Sonntag oder Feiertag, gilt der nächste
Werktag. Liegt er vor dem Beginn des Plans, gilt der erste Werktag des Plans; liegt er nach
dem Ende des Plans, gilt der letzte Tag des Plans.” A Hausgeld row whose due date is not the
plan's due day of that month adds the line “Verschoben vom DD.MM.YYYY” below “Fällig am DD.MM.YYYY”; a Sonderumlage row never does.
A receipt missing either period field first covers eligible claims in due-date order. Only the remainder
appears separately as a credit row (green, negative “Offen”, no arrears label). A named month stays fixed.
Synthetic WEG „Gartenstraße 5“ (unit 2 of Bernd Brandt and Carla Brandt, 50 : 50, 40,00 EUR a month; unit 3 of Bernd
Brandt, 20,00 EUR a month; plan 2026, due day 1), the Hausgeld of January paid by Bernd and Carla, 01.01.–31.03.2026; before = the account of the owner
Bernd Brandt, after = the account of unit 2 (#1125):

| Screen | Before desktop | Before 360 px | After desktop | After 360 px |
|---|---|---|---|---|
| Unit account with the plan | [View](docs/assets/design/mietkonto-unit/before-unit-with-plan-1280.png) | [View](docs/assets/design/mietkonto-unit/before-unit-with-plan-360.png) | [View](docs/assets/design/mietkonto-unit/after-unit-with-plan-1280.png) | [View](docs/assets/design/mietkonto-unit/after-unit-with-plan-360.png) |
| Unit account without a plan | [View](docs/assets/design/mietkonto-unit/before-unit-without-plan-1280.png) | [View](docs/assets/design/mietkonto-unit/before-unit-without-plan-360.png) | [View](docs/assets/design/mietkonto-unit/after-unit-without-plan-1280.png) | [View](docs/assets/design/mietkonto-unit/after-unit-without-plan-360.png) |

Earlier state (#753), the account of an owner, shown for the record: a synthetic owner with a unit in two WEGs (Hausgeld
400 EUR and 200 EUR a month, due day 1, the March Hausgeld of both paid), no accounting scope, 2026:

| Screen | Before desktop | Before 360 px | After desktop | After 360 px |
|---|---|---|---|---|
| Owner without a plan | [View](docs/assets/design/mietkonto-owner-soll/before-owner-without-plan-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/before-owner-without-plan-360.png) | [View](docs/assets/design/mietkonto-owner-soll/after-owner-without-plan-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/after-owner-without-plan-360.png) |
| Owner with the plan of one WEG | [View](docs/assets/design/mietkonto-owner-soll/before-owner-with-plan-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/before-owner-with-plan-360.png) | [View](docs/assets/design/mietkonto-owner-soll/after-owner-with-plan-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/after-owner-with-plan-360.png) |
| Plan page | [View](docs/assets/design/mietkonto-owner-soll/before-plan-page-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/before-plan-page-360.png) | [View](docs/assets/design/mietkonto-owner-soll/after-plan-page-1280.png) | [View](docs/assets/design/mietkonto-owner-soll/after-plan-page-360.png) |

Synthetic lease of 600 EUR monthly (500 EUR rent, 100 EUR advance) over 2025, with 100 EUR
paid into the first rental scope's account and 900 EUR into the second one's in June,
read in the first scope:

| Summary table | 1280 px | 360 px |
|---|---|---|
| Before: only the first scope's 100 EUR counts, 7.100,00 € open | [Desktop](docs/assets/design/rent-account-other-scopes/before-1280.png) | [Phone](docs/assets/design/rent-account-other-scopes/before-360.png) |
| After: both count, 6.200,00 € open | [Desktop](docs/assets/design/rent-account-other-scopes/after-1280.png) | [Phone](docs/assets/design/rent-account-other-scopes/after-360.png) |

The economic-plan detail displays “Fälligkeit: jeweils zum N. des Monats”
below its title, using the stored day and showing 1 for historical NULL; a muted line below it
names the rule that moves a due date, in the words of the owner account above.
The creation form defaults to 1, accepts days 1–28, and treats an empty entry
as the default. Historical explicit values remain visible as stored.
For historical days 29–31 absent from a month, owner rows show the derived
month-end date after its working-day shift; the plan label keeps the stored day.

Synthetic 600 EUR monthly Hausgeld, due day 3, at desktop and 360 px:

| Screen | Before desktop | Before 360 px | After desktop | After 360 px |
|---|---|---|---|---|
| New plan | [View](docs/assets/design/hausgeld-due/before-create-1280.png) | [View](docs/assets/design/hausgeld-due/before-create-360.png) | [View](docs/assets/design/hausgeld-due/after-create-1280.png) | [View](docs/assets/design/hausgeld-due/after-create-360.png) |
| Finalized plan | [View](docs/assets/design/hausgeld-due/before-plan-1280.png) | [View](docs/assets/design/hausgeld-due/before-plan-360.png) | [View](docs/assets/design/hausgeld-due/after-plan-1280.png) | [View](docs/assets/design/hausgeld-due/after-plan-360.png) |
| Owner ledger | [View](docs/assets/design/hausgeld-due/before-ledger-1280.png) | [View](docs/assets/design/hausgeld-due/before-ledger-360.png) | [View](docs/assets/design/hausgeld-due/after-ledger-1280.png) | [View](docs/assets/design/hausgeld-due/after-ledger-360.png) |

| Historical day 31, February 2026 | 1280 px | 360 px |
|---|---|---|
| Stored plan day | [View](docs/assets/design/hausgeld-due/legacy-plan-1280.png) | [View](docs/assets/design/hausgeld-due/legacy-plan-360.png) |
| Derived due date 02.03.2026 | [View](docs/assets/design/hausgeld-due/legacy-ledger-1280.png) | [View](docs/assets/design/hausgeld-due/legacy-ledger-360.png) |

The existing form grid wraps the date input at 360 px. Synthetic full-year
900 EUR rent, 100 EUR unpaid in April, cutoff 01.11.2026:

| | 1280 px | 360 px |
|---|---|---|
| Before | [View](docs/assets/design/rent-account-due/before-1280.png) | [View](docs/assets/design/rent-account-due/before-360.png) |
| After | [View](docs/assets/design/rent-account-due/after-1280.png) | [View](docs/assets/design/rent-account-due/after-360.png) |
| Future rows | [View](docs/assets/design/rent-account-due/future-1280.png) | [View](docs/assets/design/rent-account-due/future-360.png) |

## E-Mail

Transactional mail uses `backend/app/mail/` and the website brand. The shared
HTML5 layout is a centred presentation table, at most 600 px wide, with inline
styles, square corners and an Outlook conditional 600 px wrapper. The dark
header carries the lowercase text wordmark **verwalino** and a subtle 3 px accent
rule. A hidden preheader repeats the opening sentence for inbox previews.

| Role | Light | Dark |
| --- | --- | --- |
| Outer background | `#F3F4F2` | `#1C2420` |
| Content card | `#FFFFFF` | `#26312A` |
| Card border / fact separators | `#D2D6D0` | `#435047` |
| Main text | `#232724` | `#EFF1E9` |
| Secondary text | `#555F57` | `#B4BFB4` |
| Header band | `#17211B` | `#111A15` |
| Wordmark | `#EFF1E9` | `#EFF1E9` |
| Accent / button | `#B62930` | `#F18280` |
| Button text | `#FFFFFF` | `#1C2420` |
| Note box | `#E7EBE4` | `#2C382F` |
| Note left border | `#7E8980` | `#7E8980` |

Body type is `'IBM Plex Sans', Arial, Helvetica, sans-serif`, 16 px / 1.6;
headings are 24 px / 1.25, weight 700, in normal case. The uppercase eyebrow
uses `'IBM Plex Mono', Consolas, 'Courier New', monospace`, 12 px, letter spacing
`.065em`, in the accent colour. Fact rows use a two-column table, body type and tabular
numbers. Header padding is 24 × 32 px, card padding 32 px, footer padding
24 × 32 px. Below 480 px the outer and inner padding shrink and the button
fills the available width. Dark mode uses `prefers-color-scheme` overrides;
base inline styles also work without stylesheet support.

Each action is one table button with 14 × 24 px padding on its anchor, 16 px
type, weight 600, and square corners. Directly underneath, the full wrapping
URL follows “Falls die Schaltfläche nicht funktioniert, öffnen Sie diesen Link:”.
Validity and security hints use a 14 px note box with a 3 px left border.
Text/background pairs meet 4.5:1 contrast in both schemes.

The 13 px / 1.5 footer sits outside the card. Every kind explains why the
recipient receives it (“Sie erhalten diese E-Mail, weil …”). Hosted mail names
“fogu UG (haftungsbeschränkt), Im Großenbruch 34, 66583 Spiesen-Elversberg”,
`hallo@verwalino.de`, and the imprint/privacy links. Self-hosted mail says
“Diese E-Mail wurde von einer selbst betriebenen Verwalino-Installation versendet.”
and directs questions to the administration that provided access. It includes no
fogu details or product-site links; deletion questions also go to that administration.
The internal operator alert identifies automatic alerts of hosted operations.

Subjects start with `Verwalino: ` and state the event or requested action.
Use formal “Sie”, “Guten Tag,” or “Guten Tag <Name>,”, short concrete sentences,
no marketing, exclamation marks or emoji, and no sign-off. Unverified-address
mail contains no names, organization names or other free text. The new address
in a change notice is masked, for example `m•••@example.de`.

Every mail has a separately written plain-text alternative: `VERWALINO`, heading,
body wrapped around 72 columns, links on their own line, `Label: Wert` facts and
a `-- ` footer separator. It is never extracted from HTML. Dates use `31.10.2026`,
times use Europe/Berlin (`31.10.2026, 14:05 Uhr`), binary sizes use `1,6 GiB`,
and percentages use a normal space (`80 %`).

There are no images, webfonts, remote stylesheets or other fetched resources.
This avoids sending recipient IP addresses to a third party when a mail is
opened, works offline and keeps self-hosted installations independent of the
product website. Fonts fall back to the locally available stack.

Run `make mail-previews` for the synthetic HTML/plain-text gallery and full-page
600/375 px light/dark PNGs under `backend/build/mail-previews/`, without a database
or SMTP. See the [preview workflow](docs/operations/mail-previews.md).
Representative captures are listed below, including the
[confirmation](docs/assets/design/mail/signup_confirmation-600-light.png),
[reset in dark mode](docs/assets/design/mail/password_reset-600-dark.png), and
[self-hosted footer](docs/assets/design/mail/signup_confirmation-selfhost-600-light.png).

### Missing financial records

The payment, economic-plan and WEG settlement detail views display exactly
“Zahlung nicht gefunden.”, “Wirtschaftsplan nicht gefunden.” and
“WEG-Abrechnung nicht gefunden.” for missing records. The WEG input-owner
companion read uses the same missing-run text. These six detail/list pages render
API failures through `ApiError.message`, without the “ApiError:” class prefix.
The existing German 401 notices, inline error styles and non-API fallbacks remain.

The following before/after captures use the running local API and frontend with
the disposable test database and synthetic organizations. Detail requests use
the genuinely absent all-zero UUID. To exercise list-load failures, the browser
replays that detail endpoint's actual 404 response for the corresponding list GET;
this is a presentation check, not a claim that a normal list request returns 404.
Desktop is 1280 px and phone is 360 px. No production data is used.

| View | Desktop before / after | 360 px before / after |
|---|---|---|
| Missing payment | [before](docs/assets/design/missing-weg-objects/before-zahlungen-missing-1280.png) · [after](docs/assets/design/missing-weg-objects/after-zahlungen-missing-1280.png) | [before](docs/assets/design/missing-weg-objects/before-zahlungen-missing-360.png) · [after](docs/assets/design/missing-weg-objects/after-zahlungen-missing-360.png) |
| Missing economic plan | [before](docs/assets/design/missing-weg-objects/before-wirtschaftsplaene-missing-1280.png) · [after](docs/assets/design/missing-weg-objects/after-wirtschaftsplaene-missing-1280.png) | [before](docs/assets/design/missing-weg-objects/before-wirtschaftsplaene-missing-360.png) · [after](docs/assets/design/missing-weg-objects/after-wirtschaftsplaene-missing-360.png) |
| Missing WEG settlement | [before](docs/assets/design/missing-weg-objects/before-weg-abrechnungen-missing-1280.png) · [after](docs/assets/design/missing-weg-objects/after-weg-abrechnungen-missing-1280.png) | [before](docs/assets/design/missing-weg-objects/before-weg-abrechnungen-missing-360.png) · [after](docs/assets/design/missing-weg-objects/after-weg-abrechnungen-missing-360.png) |
| Payment list load failure | [before](docs/assets/design/missing-weg-objects/before-zahlungen-list-1280.png) · [after](docs/assets/design/missing-weg-objects/after-zahlungen-list-1280.png) | [before](docs/assets/design/missing-weg-objects/before-zahlungen-list-360.png) · [after](docs/assets/design/missing-weg-objects/after-zahlungen-list-360.png) |
| Economic-plan list load failure | [before](docs/assets/design/missing-weg-objects/before-wirtschaftsplaene-list-1280.png) · [after](docs/assets/design/missing-weg-objects/after-wirtschaftsplaene-list-1280.png) | [before](docs/assets/design/missing-weg-objects/before-wirtschaftsplaene-list-360.png) · [after](docs/assets/design/missing-weg-objects/after-wirtschaftsplaene-list-360.png) |
| WEG list load failure | [before](docs/assets/design/missing-weg-objects/before-weg-abrechnungen-list-1280.png) · [after](docs/assets/design/missing-weg-objects/after-weg-abrechnungen-list-1280.png) | [before](docs/assets/design/missing-weg-objects/before-weg-abrechnungen-list-360.png) · [after](docs/assets/design/missing-weg-objects/after-weg-abrechnungen-list-360.png) |

### Missing property detail

Property detail loading displays exactly “Objekt nicht gefunden.” for
`ApiError.status === 404`, without the “ApiError:” class prefix or the backend's
English detail. The existing “Nicht authentifiziert.” notice for 401 and
`String(err)` fallback for other load errors remain, using the same inline error style.

These captures use an absent property ID against the running local API and frontend
with synthetic organizations on the test database, at 1280 px and 360 px. The before
images preserve the original reproduction; the after images show the current design
after integration with main on 2026-11-07.

| View | Desktop before / after | 360 px before / after |
|---|---|---|
| Missing property | [before](docs/assets/design/missing-property/before-1280.png) · [after](docs/assets/design/missing-property/after-1280.png) | [before](docs/assets/design/missing-property/before-360.png) · [after](docs/assets/design/missing-property/after-360.png) |

### Master-data save lifecycle

Property units, person creation/editing and profile designation, unit ownership/lease saves,
and bank account creation/editing confirm only successful write responses with inline
`role="status"` receipts that stay at the top of the scrolling content while their page is open (for example “Einheit gespeichert.”, “Person gespeichert.”,
“Mieterprofil gespeichert.”, “Mietvertrag gespeichert.” and “Bankkonto gespeichert.”).
A failed write retains useful form inputs and its error; it does not create a receipt.
The properties, persons and bank account lists stay mounted during save refreshes. Search/filter changes
start a new list. Transaction assignment retains the table during refresh and applies the
server-confirmed status immediately, disabling the completed row's actions; the existing
“Umsatz zugeordnet.” receipt and draft-only reserve receipt keep their meanings.
The transaction receipt sits outside the import card, including on `?import=1`, so it remains
visible while assigning a receipt further down a long imported statement. Confirmed access loss
also closes the persons inline editor and transaction split dialog, discards their private state
and invalidates late work; transient failures keep useful inputs. Bank account edits update their
canonical row from the successful response before the next edit can open.


Before/after captures use the real local browser and shared disposable test database with
synthetic rental records at 1280 and 360 px. After captures follow the saves without a manual reload.

| View | Desktop before / after | 360 px before / after |
|---|---|---|
| Property units | [before](docs/assets/design/save-lifecycle/before-property-1280.png) · [after](docs/assets/design/save-lifecycle/after-property-1280.png) | [before](docs/assets/design/save-lifecycle/before-property-360.png) · [after](docs/assets/design/save-lifecycle/after-property-360.png) |
| Persons | [before](docs/assets/design/save-lifecycle/before-persons-1280.png) · [after](docs/assets/design/save-lifecycle/after-persons-1280.png) | [before](docs/assets/design/save-lifecycle/before-persons-360.png) · [after](docs/assets/design/save-lifecycle/after-persons-360.png) |
| Person profiles | [before](docs/assets/design/save-lifecycle/before-person-1280.png) · [after](docs/assets/design/save-lifecycle/after-person-1280.png) | [before](docs/assets/design/save-lifecycle/before-person-360.png) · [after](docs/assets/design/save-lifecycle/after-person-360.png) |
| Unit leases | [before](docs/assets/design/save-lifecycle/before-unit-1280.png) · [after](docs/assets/design/save-lifecycle/after-unit-1280.png) | [before](docs/assets/design/save-lifecycle/before-unit-360.png) · [after](docs/assets/design/save-lifecycle/after-unit-360.png) |
| Bank accounts | [before](docs/assets/design/save-lifecycle/before-accounts-1280.png) · [after](docs/assets/design/save-lifecycle/after-accounts-1280.png) | [before](docs/assets/design/save-lifecycle/before-accounts-360.png) · [after](docs/assets/design/save-lifecycle/after-accounts-360.png) |
| Transaction assignment | [before](docs/assets/design/save-lifecycle/before-assignment-1280.png) · [after](docs/assets/design/save-lifecycle/after-assignment-1280.png) | [before](docs/assets/design/save-lifecycle/before-assignment-360.png) · [after](docs/assets/design/save-lifecycle/after-assignment-360.png) |

When a proposed lease end would change finalized advance credits, the unit's
lease form keeps the entered date and displays the statement period in its
inline error. For example, “Das Mietende würde Vorauszahlungen der finalisierten
Abrechnung vom 01.01.2026 bis 31.12.2026 ändern.”
If the available booking history cannot establish the effect, the same alert
reads “Die Buchungshistorie der finalisierten Abrechnung vom 02.10.2025 bis
16.10.2025 ist unvollständig. Änderungen der Vorauszahlungen lassen sich daher
nicht sicher prüfen.”

| View | Desktop before / after | 360 px before / after |
|---|---|---|
| Lease end refusal | [before](docs/assets/design/lease-end-refusal-before-1280.png) · [after](docs/assets/design/lease-end-refusal-after-1280.png) | [before](docs/assets/design/lease-end-refusal-before-360.png) · [after](docs/assets/design/lease-end-refusal-after-360.png) |

Delayed-refresh and post-import regression captures use the same synthetic test environment.
Contact access-loss captures inject a synthetic HTTP 401 response into the delayed list read;
they verify frontend invalidation, not a server-side permission change. Account follow-up edits
and the sixty-receipt import/assignment use the real API. Each pair is desktop/360 px.

| Case | Desktop before / after | 360 px before / after |
|---|---|---|
| Contact editor after access loss | [before](docs/assets/design/save-lifecycle/r1-before-persons-access-loss-1280.png) · [after](docs/assets/design/save-lifecycle/r1-after-persons-access-loss-1280.png) | [before](docs/assets/design/save-lifecycle/r1-before-persons-access-loss-360.png) · [after](docs/assets/design/save-lifecycle/r1-after-persons-access-loss-360.png) |
| Account follow-up edit | [before](docs/assets/design/save-lifecycle/r1-before-accounts-followup-1280.png) · [after](docs/assets/design/save-lifecycle/r1-after-accounts-followup-1280.png) | [before](docs/assets/design/save-lifecycle/r1-before-accounts-followup-360.png) · [after](docs/assets/design/save-lifecycle/r1-after-accounts-followup-360.png) |
| Assignment after importing a long statement | [before](docs/assets/design/save-lifecycle/r1-before-assignment-after-import-1280.png) · [after](docs/assets/design/save-lifecycle/r1-after-assignment-after-import-1280.png) | [before](docs/assets/design/save-lifecycle/r1-before-assignment-after-import-360.png) · [after](docs/assets/design/save-lifecycle/r1-after-assignment-after-import-360.png) |

## Screenshots

The declaration import upload refusal uses a synthetic draft and PDF against
the portable installer with import disabled.

| Declaration import upload refusal | Desktop (1280 px) | Mobile (360 px) |
|---|---|---|
| Before | [Before](docs/assets/design/declaration-import-disabled-before-1280.png) | [Before](docs/assets/design/declaration-import-disabled-before-360.png) |
| After | [After](docs/assets/design/declaration-import-disabled-after-1280.png) | [After](docs/assets/design/declaration-import-disabled-after-360.png) |

Mobile keyboard navigation uses the shared test database and synthetic long property names.
The closed-focus images show the first Tab after loading the dashboard; the Escape images show
the result of opening navigation and pressing Escape. Desktop layout and existing routes stay the
same. The current dashboard and property-list images below are refreshed on the same test stack.

| Navigation state | Before | After |
|---|---|---|
| Dashboard, 1280 px | [Before](docs/assets/design/navigation-before-dashboard-1280.png) | [After](docs/assets/design/navigation-dashboard-1280.png) |
| Dashboard, 360 px | [Before](docs/assets/design/navigation-before-dashboard-360.png) | [After](docs/assets/design/navigation-dashboard-360.png) |
| First keyboard focus, 360 px | [Before](docs/assets/design/navigation-before-closed-focus-360.png) | [After](docs/assets/design/navigation-closed-focus-360.png) |
| Open drawer, 360 px | [Before](docs/assets/design/navigation-before-open-360.png) | [After](docs/assets/design/navigation-open-360.png) |
| Escape result, 360 px | [Before](docs/assets/design/navigation-before-escape-360.png) | [After](docs/assets/design/navigation-escape-360.png) |
| Closed toggle resized to 1280 px | [Before](docs/assets/design/navigation-before-closed-resize-1280.png) | [After](docs/assets/design/navigation-closed-resize-1280.png) |

The resize pair follows keyboard selection of “Objekte” at 360 px and widening the closed drawer
to 1280 px. Before the correction focus fell to the page body; afterward the active “Objekte”
navigation link receives visible focus without another keyboard or pointer action.

### Costs, receipts and inbox review (#1516)

The cost list, receipt list and linked receipts use `DataTable`. On phones each record stacks
its labels, values and actions. Cost and receipt details use row headers for key-value pairs.
The filter row and CSV download have separate action groups. The shared select exposes full
option text when open.

Each container of these pages owns the distance between its children through its gap (6, 8, 16
or 24 px). In `IntakeJourney.css` no direct child of a page root, card, form, fieldset or action
group inside `.p3-page` or `.intake-journey` carries a block margin, so the `* + .actions` rule
and the heading and paragraph defaults cannot add to the gap; the page root counts as a
container. A `legend` is no grid item of its fieldset and keeps its 8 px bottom margin. The
title of a page, card or panel and its action (`„Fälle aktualisieren“`, `„Liste aktualisieren“`,
`„Zuordnung aktualisieren“`) are one `headerRow`, as on the master data pages; only the batch
cards of the inbox list keep an `.actions` group, whose heading grows to the free width. The
failed item of an inbox batch stacks its inputs at 16 px and puts every button (download, upload,
retry) in one `.actions` row. A list that is empty (`ListState flush`, „Keine Belege vorhanden.“,
„Keine Kostenpositionen vorhanden.“, „Keine zugänglichen Eingänge vorhanden.“, „Keine geprüfte
Aufteilung vorhanden.“) keeps the `card` shell of the filled list on the cost and receipt lists,
and sits 16 px from its neighbours elsewhere. A container never renders an empty list: the
case completion shows a heading above a list only when the list has entries (an empty `ol` in
a `grid gap-4` adds a second 16 px gap). A key/value pair that is no table (the proposed
„Abrechnungskreis“ of an assignment) is a `dl` of a muted term and a bold value 6 px apart
(`keyTerm`, `keyValue`). The values of a key/value `DataTable` align to the start like its labels, even an amount („Bruttobetrag“
in „Details“): right alignment (`numeric`) belongs to the cells of a table column, where the amounts of rows are compared. The
`keyvalue` check of the browser audit fails, for every table without a header row whose first row has a row header: a row that
is no row header and one value, a value aligned to the end, a row under 44 px (side by side), labels that differ in inset or fill,
label columns that do not start (measured from the table's own edge) and end alike (side by side), a value column under 120 px, and a
label of more than one line beside values wider than 300 px, unless an unbroken string of the user wraps in a label column of full width. It leaves out a table
whose first row has no row header, which cannot be told from a table that lost its header row, and the label column of a stacked
table, where a label is a block over its value. The rows of a list (the history of a case, its duplicate hints, the scope hints
of a document) are a `record-list` in `IntakeJourney.css`: 16 px between the rows and one rule between neighbours, none after
the last row, which would float above the edge of its card; the `lastrule` check fails a rule below the last row of a list, also a row ruled above and below (a row boxed on every side is a tile). The
cards of a page that hold a section have one inset (`.card`, 20 px, 16 px under 900 px), also the usage card of a document („Verbrauch der
KI-Verarbeitung“, `card grid gap-4` without a padding of its own); the `cardinset` check compares the cards that start with a heading or with a header row that holds it
(the tiles of figures at the top of a batch have none and keep their smaller inset). A link in a sentence („Objekt öffnen · Abrechnungskreis
öffnen“ of „Gespeicherte Zuordnung“) keeps its 44 px target as a hit area (`::after`, as a link in a table does), not as a 44 px box, which would
make its line 44 px tall and put the visible text 8 px further from its neighbours than the 16 px gap; the `linkline` check fails a link in
a paragraph of more than that link whose box is taller than its lines (the back link is a paragraph of its own and keeps its box).

A failed action says so where it happened, as a `Notice` with `role="alert"` (never a plain `error-text` line above the first
card, which at 360 px is far from the button): the refusal of „Integrität prüfen“ stands directly under the buttons of the
receipt, the failed retry under the status and its button „Verarbeitung erneut starten“, a refused cost item in its form; the
refusal of „Bestätigen“ or „Verwerfen“ on a cost stands under the buttons of its card, and a refused edit or correction in its
form. A failed load of a cost or a receipt keeps the way back and the title around the failure („← Alle Kostenpositionen“ and
„Kostenposition“, „← Alle Belege“ and „Beleg“, then the message with „Erneut laden“): the page does not turn into a bare message.
The same holds for every detail page.

The back link of a cost, receipt, inbox, case and review page has one form, the one of the master data detail pages: a `p` with a
`link` that has the `list-back-link` class and starts with the arrow „← “ (`&larr;`): „← Alle Kostenpositionen“, „← Alle Belege“,
„← Zum Posteingang“, „← Zum Dokumentenstapel“, „← Alle Klärungsfälle“. A page that has no list to return to has no back link:
„Gespeicherte Zuordnung“ (`/zuordnungen/:versionId`) is opened from the review of a document, and the browser's Back button returns
there. The processing status of a receipt („wartet auf
Verarbeitung“ …), its explanation and the retry button sit under the title, not above it; the status line is 8 px from the `h1`
like the line under the title of the inbox pages. The link to the documents of a file of an inbox batch („Belege
und Vorschläge ansehen“), its download, upload and retry are one `.actions` row, not two containers. The confirmation of a
revoked mapping („Widerruf bestätigt, Version N …“) is the save confirmation with „Schließen“ like „Speicherung bestätigt“.

Free text wraps wherever it is shown, by the one rule of „Tables“ under „Recurring composites“: the file names of the receipt list and of the linked receipts (`FileName` breaks the beginning of a
name and keeps its end in one piece), the property of the cost list (a 95-character name made that table 1328 px wide
in a 1208 px card) and the property of the property list (`/objekte`, which the scenario „The property list
holds the long name of a property“ measures at 1280, 1024 and 360 px). The other cells of the group's tables are dates, amounts, badges, hashes and the fixed vocabulary of the cost
plan (category, distribution key), which cannot grow; the key/value tables are not `wide` and break any token
(`overflow-wrap: anywhere`), as do the headings, labels and cards of the group. `features/design/p3.feature` measures the lists and
details with a 61-character file name, a 95-character property, an 80-character cost number and a 90-character supplier of an
extraction proposal at 1280, 1024 and 360 px, and the review of an adopted document and the form of a new batch with 95-character scopes,
properties, document numbers, reasons and quotations; its `tablefit` check also holds the day grid of an open calendar to its popover (only
the walk up to a scrolling ancestor stops at `.ui-date-calendar`).

A file name is shown through `FileName` (`components/ui/file-name.tsx`), in headings, cells and sentences alike: the last three
characters of its stem and its extension („27X.PDF“) are one `white-space: nowrap` span, so a narrow box breaks the name before that
end and never inside it („.pd“ and „f“ on two lines). The name is `hyphens: manual` (`.file-name`), also in a heading, which hyphenates
its words: a hyphen the browser adds („Hausverwaltun-g_2026“) is no part of the name. The scenario „A long file name keeps the end of
its name in one piece“ measures the end of the name on one line at every width from 320 to 480 px and from 1024 to 1150 px, and the
hyphens of the name in the list and in the title.

The full value of a shortened SHA-256 chip (`ShortHash`) appears above the chip, 12 px from its edge, so it covers neither the
3 px focus ring (3 px off the chip) nor the actions that follow the chip in its row („Details“, „Ansehen“), whatever the width.
It has the surface of the other floating lists (`--popover` with `--popover-foreground`, the 1 px `--ui-input` border and the
shadow of the select list), so a hovered row (`--accent`) does not swallow it. `features/design/p3.feature` focuses and hovers
every chip of the cost and the receipt at 1280, 1024 and 360 px and finds the ring and the actions free.

The cost and receipt pages show German category names, distribution keys and apportionability.
„Miteigentumsanteile (MEA)“ explains the abbreviation. File types read „PDF“ or „XML“.
File sizes of receipts and inbox documents read `1,5 MB` through `formatFileSize`
(1.572.864 bytes), never `KiB` or a dot decimal. The VAT rate keeps the stored precision
(`19,00 %`). A link inside a sentence of a notice or hint („Zur bestätigten Version“, „Korrektur der
Kostenposition erstellen“, „Zuordnung prüfen oder widerrufen“) is `link underline`.
A shortened SHA-256 value is a focusable group named by the full value and shows that
text on hover or focus. The receipt list shows no hash; the receipt page shows the SHA-256 of the file and no internal id
of the version chain. „Kostenposition aus Beleg erstellen“ says „Die erkannten Felder wurden vorbelegt. …“ only when the
receipt has a proposal, otherwise „Es liegen keine erkannten Angaben vor. Bitte erfassen Sie die Daten, bevor Sie den
Entwurf speichern.“ A cost without linked receipts reads „Keine Belege vorhanden.“ like the
receipt list. A failed reload of a cost keeps the loaded cost and shows the error as a `Notice`
with „Erneut laden“; the receipt page does the same, and its loading and failure states are
`ListState` (the page itself, no `Lade…` line). Correction history, GoBD warnings and integrity
results use `Notice`. A save confirmation of the inbox pages („Aufteilung als Version N gespeichert.“,
„Abschlussnachweis gespeichert.“, „Auszug gespeichert.“, „Freigabebefehl gespeichert.“,
„Speicherung bestätigt“ and the recorded action of a Klärungsfall) is a `Notice` with `confirmation` and
„Schließen“. Without a loaded extraction result the assignment card does not ask for property
hints, so a failed extraction shows one explanation and one retry. The usage card of an invoice
or inbox document (`ModelUsage`) is a `card grid gap-4` like the one of the declaration import.
No month picker or confirmation is introduced. The existing discard action stays immediate.
Paged property and person choices keep the server's German ordering.

The following historical comparison predates stacking. The cost list uses six synthetic costs for Aprilhaus and Maihaus, including a
confirmed gardening cost dated `2026-12-31` for `1250.00`. The mobile before image
shows the table widening the main page; the after image retains all columns in a
scrollable card. Desktop keeps the same columns and values.

| Cost table | 1280 px | 360 px |
|---|---|---|
| Before | [Desktop](docs/assets/design/cost-table-before-1280.png) | [Phone](docs/assets/design/cost-table-before-360.png) |
| After | [Desktop](docs/assets/design/cost-table-after-1280.png) | [Phone](docs/assets/design/cost-table-after-360.png) |

Property MEA guidance uses new synthetic MIET and WEG properties on the disposable test
database, showing the page top and new-unit card at 1280 and 360 CSS px. MIET has neither the scale
confirmation nor the unit MEA field; WEG retains both and shows a German scale status.

| MEA guidance | Desktop | 360 px |
|---|---|---|
| MIET before | [Desktop](docs/assets/design/mea-miet-before-1280.png) | [Phone](docs/assets/design/mea-miet-before-360.png) |
| MIET after | [Desktop](docs/assets/design/mea-miet-1280.png) | [Phone](docs/assets/design/mea-miet-360.png) |
| WEG before | [Desktop](docs/assets/design/mea-weg-before-1280.png) | [Phone](docs/assets/design/mea-weg-before-360.png) |
| WEG after | [Desktop](docs/assets/design/mea-weg-1280.png) | [Phone](docs/assets/design/mea-weg-360.png) |
| MIET unit before | [Desktop](docs/assets/design/mea-miet-unit-before-1280.png) | [Phone](docs/assets/design/mea-miet-unit-before-360.png) |
| MIET unit after | [Desktop](docs/assets/design/mea-miet-unit-1280.png) | [Phone](docs/assets/design/mea-miet-unit-360.png) |
| WEG unit before | [Desktop](docs/assets/design/mea-weg-unit-before-1280.png) | [Phone](docs/assets/design/mea-weg-unit-before-360.png) |
| WEG unit after | [Desktop](docs/assets/design/mea-weg-unit-1280.png) | [Phone](docs/assets/design/mea-weg-unit-360.png) |

The person privacy panel labels a `BOOKED_PAYMENT` binding as
“Empfänger einer gebuchten Zahlung” in both the erasure preview and the
on-screen disclosure. A retained outgoing repayment leaves the recipient's name
readable after requesting erasure and reports processing restriction. The
screenshots below use only synthetic test records; the before images show the
untranslated category on the fixed backend, and the after images show its German
label after the same request/disclosure flow. The existing layout is unchanged.

| Person privacy | Desktop | 360 px |
|---|---|---|
| Before label | [Desktop](docs/assets/design/dsgvo-payment-before-desktop.png) | [Phone](docs/assets/design/dsgvo-payment-before-360.png) |
| After label | [Desktop](docs/assets/design/dsgvo-payment-after-desktop.png) | [Phone](docs/assets/design/dsgvo-payment-after-360.png) |

Settlement structured inputs state that manual consumption refers to the entire
property settlement year, including for clipped lease statements. Draft persons-key
statements link to each unit household editor; they do not offer per-run count overrides.
Consumption suggestions display a day-fallback reason beside the actual reading
basis when an interim measurement is missing.

Taken from the running dev stack of `scripts/dev-local.sh` (backend `:18000`, Vite `127.0.0.1:13000`) against the
disposable test database with synthetic data (organisation "Muster Hausverwaltung", fictitious addresses, persons and
amounts). Desktop is 1280 px wide at 1x; the 360 px images are 2x. File names are fixed so the table
stays valid when they are retaken. The review-list screenshots were refreshed with
synthetic browser-intercepted API responses, without starting a backend or accessing a database.

| Screen | Page | Desktop | 360 px |
|---|---|---|---|
| Permissions | `/berechtigungen` | [`after-overview-desktop.png`](docs/assets/permissions/after-overview-desktop.png) | [`after-overview-360.png`](docs/assets/permissions/after-overview-360.png) |
| Team rights | `/berechtigungen/teamrechte` | [Desktop](docs/assets/permissions/after-team-desktop.png) | [Phone](docs/assets/permissions/after-team-360.png) |
| Preparation | `/berechtigungen/bestand` | [Desktop](docs/assets/permissions/after-inventory-desktop.png) | [Phone](docs/assets/permissions/after-inventory-360.png) |
| Review lists | `/berechtigungen/pruefungen` | [Desktop](docs/assets/permissions/after-reviews-desktop.png) | [Phone](docs/assets/permissions/after-reviews-360.png) |
| Legacy source status | `/altquellen` | [Desktop](docs/assets/permissions/after-legacy-desktop.png) | [Phone](docs/assets/permissions/after-legacy-360.png) |
| Declaration publication | `/teilungserklaerung/import/:id/review`, "Übernahme vorbereiten" | [Desktop](docs/assets/permissions/after-publication-desktop.png) | [Phone](docs/assets/permissions/after-publication-360.png) |
| Emergency pause | `/berechtigungen` (paused) | [Desktop](docs/assets/permissions/paused-overview-desktop.png) | [Phone](docs/assets/permissions/paused-overview-360.png) |
| Heute work overview | `/` | [desktop](docs/assets/design/work-overview/after-1440.png) | [phone](docs/assets/design/work-overview/after-360.png) |
| Bank transaction review | `/bankkonten/:id/umsaetze` | [desktop](docs/assets/design/bank-transaction-review/after-1440.png) | [phone](docs/assets/design/bank-transaction-review/after-360.png) |
| Dashboard rent KPI selector | `/`, long property option | [`dashboard-kpis-desktop.png`](docs/assets/design/dashboard-kpis-desktop.png) | [`dashboard-kpis-360.png`](docs/assets/design/dashboard-kpis-360.png) |
| Hosted dashboard quota | `/`, free plan at 90% | [`dashboard-quota-1280.png`](docs/assets/design/dashboard-quota-1280.png) | [`dashboard-quota-360.png`](docs/assets/design/dashboard-quota-360.png) |
| List | `/objekte` | [desktop](docs/assets/design/themes-klar-properties-1280.png) | [phone](docs/assets/design/themes-klar-properties-360.png) |
| Detail | `/objekte/:id` | [`detail-objekt-desktop.png`](docs/assets/design/detail-objekt-desktop.png) | [`detail-objekt-360.png`](docs/assets/design/detail-objekt-360.png) |
| Detail upload | `/objekte/:id`, documents card | [`detail-upload-desktop.png`](docs/assets/design/detail-upload-desktop.png) | [`detail-upload-360.png`](docs/assets/design/detail-upload-360.png) |
| Public login | `/login` | [Desktop](docs/assets/design/login-desktop.png) | [Phone](docs/assets/design/login-360.png) |
| Login error | `/login`, incorrect credentials | [Desktop](docs/assets/design/login-error-1280.png) | [Phone](docs/assets/design/login-error-360.png) |
| Login pending | `/login`, request in progress | — | [Phone](docs/assets/design/login-pending-360.png) |
| Signup password mismatch | `/signup`, focused error after submit | — | [Phone](docs/assets/design/signup-error-360.png) |
| Login before redesign | `/login` | [Desktop](docs/assets/design/login-before-desktop.png) | [Phone](docs/assets/design/login-before-360.png) |
| Hosted signup | `/signup` | [`signup-desktop.png`](docs/assets/design/signup-desktop.png) | [`signup-360.png`](docs/assets/design/signup-360.png) |
| Signup confirmation, retryable password error | `/signup/confirm` | [`signup-confirm-desktop.png`](docs/assets/design/signup-confirm-desktop.png) | [`signup-confirm-360.png`](docs/assets/design/signup-confirm-360.png) |
| Signup receipt | `/signup`, accepted request | — | [`signup-receipt-360.png`](docs/assets/design/signup-receipt-360.png) |
| Password reset request | `/passwort-vergessen` | [`password-reset-request-1280.png`](docs/assets/design/password-reset-request-1280.png) | [`password-reset-request-360.png`](docs/assets/design/password-reset-request-360.png) |
| Password reset | `/passwort-zuruecksetzen` | [`password-reset-1280.png`](docs/assets/design/password-reset-1280.png) | [`password-reset-360.png`](docs/assets/design/password-reset-360.png) |
| Reset receipt | `/passwort-vergessen`, accepted request | — | [`password-reset-receipt-360.png`](docs/assets/design/password-reset-receipt-360.png) |
| Reset success | `/passwort-zuruecksetzen`, accepted reset | — | [`password-reset-success-360.png`](docs/assets/design/password-reset-success-360.png) |
| Invitation accept | `/einladung` | [`einladung-desktop.png`](docs/assets/design/user-invitation/einladung-desktop.png) | [`einladung-phone.png`](docs/assets/design/user-invitation/einladung-phone.png) |
| User invitation | `/users`, „Benutzer einladen“ | [`users-invite-desktop.png`](docs/assets/design/user-invitation/users-invite-desktop.png) | [`users-invite-phone.png`](docs/assets/design/user-invitation/users-invite-phone.png) |
| Pending invitations | `/users`, „Offene Einladungen“ | — | [`users-pending-phone.png`](docs/assets/design/user-invitation/users-pending-phone.png) |
| Form | `/objekte`, "+ Neues Objekt" | [`form-objekt-desktop.png`](docs/assets/design/form-objekt-desktop.png) | [`form-objekt-360.png`](docs/assets/design/form-objekt-360.png) |
| Dialog | "Passwort ändern" in the topbar | [`dialog-password-desktop.png`](docs/assets/design/dialog-password-desktop.png) | [`dialog-password-360.png`](docs/assets/design/dialog-password-360.png) |

<a href="docs/assets/design/list-objekte-desktop.png"><img src="docs/assets/design/list-objekte-desktop.png" alt="List page: Objekte" width="720"></a>
<a href="docs/assets/design/dialog-password-desktop.png"><img src="docs/assets/design/dialog-password-desktop.png" alt="Dialog: Passwort ändern" width="720"></a>

The hosted quota images use the running frontend with synthetic API responses.
Signup and confirmation images use synthetic deployment metadata and API responses
to exercise layout, feedback, pending, receipt and retry states. Password recovery
images use the same visual method. Login baseline/normal images also use synthetic
responses; the login-error images come from the real test application and synthetic
account in `features/public_auth_design.feature`. That scenario verifies correction
of an invalid password through successful login at 1280 and 360 px. Visual captures
of registration do not prove live mail delivery or account activation.

The historical greeting captures for “Sabine Muster Hausverwaltung” are
[desktop before](docs/assets/design/issue-176-before-dashboard-desktop.png) and
[phone before](docs/assets/design/issue-176-before-dashboard-360.png).

The property-detail images focus on the units card at 360 and 1280 px, using twelve
long synthetic unit rows from `features/responsive_property_dashboard.feature`.
The unit editor's name error is shown in the #214 captures below. Both pairs
show the same rejected 51-character input on synthetic data.

| Unit editor | 1280 px | 360 px |
|---|---|---|
| Before: no field error | [Desktop](docs/assets/design/unit-name-validation/before-1280.png) | [Phone](docs/assets/design/unit-name-validation/before-360.png) |
| After: inline error | [Desktop](docs/assets/design/unit-name-validation/after-1280.png) | [Phone](docs/assets/design/unit-name-validation/after-360.png) |

Submitting “Wohnung 1” twice in a synthetic rental property used to save two rows.
The unit form now keeps the second entry, explains the conflict below the number
field, and leaves the original row as the only saved unit.

| Duplicate number submission | 1280 px | 360 px |
|---|---|---|
| Before: duplicate saved | [Desktop](docs/assets/design/duplicate-unit-number/before-1280.png) | [Phone](docs/assets/design/duplicate-unit-number/before-360.png) |
| After: duplicate refused | [Desktop](docs/assets/design/duplicate-unit-number/after-1280.png) | [Phone](docs/assets/design/duplicate-unit-number/after-360.png) |

Earlier dashboard due-task captures from that feature remain in `issue-52-before-*`.
The upload card is captured in
`detail-upload-360.png` and `detail-upload-desktop.png`. The `issue-52-before-*`
images preserve the original baseline. The dashboard KPI images show the
form with a long property option; its baseline captures are
[`issue-52-before-dashboard-kpis-desktop.png`](docs/assets/design/issue-52-before-dashboard-kpis-desktop.png)
and [`issue-52-before-dashboard-kpis-360.png`](docs/assets/design/issue-52-before-dashboard-kpis-360.png).
These images use 1x device scale.

The two detail upload views were refreshed with synthetic rental data for #1508.
Older captures preserve the previous file button and the spelling "Strasse" (now „Straße“).

### Property year mapping aid

The report comparison uses the same synthetic property, 1,234.56 EUR rent, 150 EUR
advances, 100.03 EUR water costs and 9,876.54 EUR unassigned metering costs on the
disposable test database. These report captures use 1280 and 360 CSS px at 1x.
The after images focus the new panel; the supplemental images show unassigned
amounts, reconciliation and download. The reconciliation table scrolls horizontally
within the card on narrow screens.

| View | Before | After |
| --- | --- | --- |
| Desktop | [Year overview](docs/assets/design/reports-before-desktop.png) | [Anlage V](docs/assets/design/reports-after-desktop.png) |
| 360 px | [Year overview](docs/assets/design/reports-before-360.png) | [Anlage V](docs/assets/design/reports-after-360.png) |
| Desktop reconciliation | — | [Unassigned amounts and reconciliation](docs/assets/design/reports-after-desktop-reconciliation.png) |
| 360 px reconciliation | — | [Unassigned amounts and reconciliation](docs/assets/design/reports-after-360-reconciliation.png) |

### Transactional mail

Synthetic, database-free captures from `make mail-previews`, at 1× pixel density.

| Kind | 600 px light | 600 px dark | 375 px light | 375 px dark |
| --- | --- | --- | --- | --- |
| `ai_budget_exhausted` | [600-light](docs/assets/design/mail/ai_budget_exhausted-600-light.png) | — | — | — |
| `email_change_confirm` | [600-light](docs/assets/design/mail/email_change_confirm-600-light.png) | — | — | — |
| `email_change_notice` | [600-light](docs/assets/design/mail/email_change_notice-600-light.png) | — | — | — |
| `export_ready` | [600-light](docs/assets/design/mail/export_ready-600-light.png) | — | — | — |
| `operator_alert` | [600-light](docs/assets/design/mail/operator_alert-600-light.png) | — | — | — |
| `operator_notice` | [600-light](docs/assets/design/mail/operator_notice-600-light.png) | — | — | — |
| `organization_deleted` | [600-light](docs/assets/design/mail/organization_deleted-600-light.png) | — | — | — |
| `organization_deletion_scheduled` | [600-light](docs/assets/design/mail/organization_deletion_scheduled-600-light.png) | — | — | — |
| `password_changed` | [600-light](docs/assets/design/mail/password_changed-600-light.png) | — | — | — |
| `password_reset` | [600-light](docs/assets/design/mail/password_reset-600-light.png) | [600-dark](docs/assets/design/mail/password_reset-600-dark.png) | [375-light](docs/assets/design/mail/password_reset-375-light.png) | [375-dark](docs/assets/design/mail/password_reset-375-dark.png) |
| `quota_storage_full` | [600-light](docs/assets/design/mail/quota_storage_full-600-light.png) | — | — | — |
| `quota_storage_warning` | [600-light](docs/assets/design/mail/quota_storage_warning-600-light.png) | — | — | — |
| `signup_confirmation` | [600-light](docs/assets/design/mail/signup_confirmation-600-light.png) | [600-dark](docs/assets/design/mail/signup_confirmation-600-dark.png) | [375-light](docs/assets/design/mail/signup_confirmation-375-light.png) | [375-dark](docs/assets/design/mail/signup_confirmation-375-dark.png) |
| `signup_welcome` | [600-light](docs/assets/design/mail/signup_welcome-600-light.png) | — | — | — |
| `user_invitation` | [600-light](docs/assets/design/mail/user_invitation-600-light.png) | — | — | — |
| Self-hosted confirmation | [600-light](docs/assets/design/mail/signup_confirmation-selfhost-600-light.png) | — | — | — |

### Maintenance reserve ledger

WEG annual settlement and asset-report details share `ReserveLedgerPanel`, a
card with distinct planned (Soll) and cash (Ist) totals, opening, withdrawals,
signed adjustments and closing. Late closed-year cash has its own signed total
and “Nachträgliche Buchungen zum abgeschlossenen Jahr” rows with the original
value dates. Rows show dates, movement types, owner names and linked payment
notes, cost document numbers and resolution register numbers. Register links
open the property's collection at the referenced entry. At 360 px the table fits its card without sideways scrolling;
date and amount columns stay compact, while movement labels and reasons wrap.
Rows retain the server's date, creation timestamp and ID order across reloads.
Only a finalized run shows “Finalisierter Rücklagenstand · unveränderbarer
Snapshot.” A draft that reads a frozen sibling ledger keeps its draft wording
and keeps the ledger correction control disabled with its finalized-period reason.
Computed WEG and asset-report lines place late cash after the opening balance
and wrap long labels within their cells.
Money uses German grouping/comma decimals with `€`, dates `DD.MM.YYYY`.

“Korrektur erfassen” opens the existing accessible dialog. Staff choose a signed
component adjustment or a funded payout, supply its mandatory reason, and save.
Typed withdrawal adjustments are labelled “Entnahmekorrektur”; booked payouts
remain “Finanzierte Entnahme”. The reason for target reserve values sits inside
the two-column form grid at full width on both detail pages.
Both detail pages display contributions and withdrawals in the ledger; neither
offers editable derived-total fields. Their opening forms show “Aktueller Anfangsbestand” above the opening input
and ask for the corrected total plus a reason. The earliest draft can be
re-attested; each signed difference remains a “Korrektur Anfangsbestand” row
with its reason. The correction dialog also asks for the corrected total, prefills
the current opening and previews the read-only signed difference (for example,
“Differenz: +500,00 €”). It submits the corrected total and the opening it saw;
the server saves only the difference against the current ledger. If another
client changed the opening, the dialog retains the inputs and shows
“Der Anfangsbestand wurde inzwischen geändert. Bitte laden Sie das Rücklagenbuch neu.”
The opening option and its dialog use “Anfangsbestand korrigieren”
and explains that the difference and reason remain recorded in the ledger.
Import wording is reserved for the first-import instructions on the calculation form.
Funded payouts select the existing booking, confirmed cost and registered
resolution. Evidence groups constrain long document/resolution options to their
form width; payout capture and bank split fields stack at 360 px.
“Entnahmekorrektur” and other manual adjustments require both
“Bestätigter Kostenbeleg *” and “Beschluss-Sammlung *”; negative amounts have the
same rule. “Anfangsbestand” permits the existing first-year import. “Zuführungskorrektur”
requires “Einheit *” from the property's units, a positive amount and “Begründung *”,
without cost or resolution selectors. The selected unit shows “Noch zuordenbar: … €”
using the server's remaining booked-Hausgeld allowance. An excessive correction
shows “Sie können dieser Einheit noch höchstens … € als Zuführung zuordnen.”,
using the same remaining allowance, and retains the unit, amount and reason. There is no
“Allgemeine Zuführungskorrektur”. Payment-specific Hausgeld assignments retain
“Gebuchte Zuführung” and their existing cash proof. The dialog preserves useful inputs after refusal. A successful
change refetches the run and ledger and invalidates the displayed coverage review;
saving a corrected opening target also refreshes the ledger. Finalized ledger
snapshots keep “Korrektur erfassen” visible and disabled, with the explanation
“Die Rücklage dieses Zeitraums ist finalisiert.” The correction form uses German
application validation (`noValidate`). Its content scrolls within the viewport,
its actions stay fixed below the scrolling fields, and its close target is at
least 44 × 44 px, including at 360 px with an error visible. Negative balances and missing funding
links have explicit German feedback; unlinked cash payouts block computation.
Hausgeld without a determinable reserve ratio appears as “Ohne Planbezug” with
its full signed payment amount and blocks computation. A covering finalized plan
or a reasoned, payment-specific contribution correction resolves it. The
“Gebuchte Zuführung” form offers “Zahlung ohne Planbezug” for these entries. A payment
assignment stays between zero and the signed payment amount; structured reserve
refusals display their German message while retaining the amount and reason.

A correction that the draft can take back offers “Korrektur zurücknehmen” in its row (an Entnahmekorrektur or a Sonstige Korrektur;
a Zuführungskorrektur keeps “Korrektur ändern / löschen”). The server marks the rows (`can_take_back`): an entry inherited from the
finalized statement a correction draft corrects, the opening, the link of a booked payment and a counter-entry offer no action. The
dialog “Korrektur zurücknehmen” is the reduction dialog in its plainest form: “Die Korrektur bleibt im Rücklagenbuch sichtbar. Eine
Gegenbuchung in gleicher Höhe mit Ihrer Begründung hebt sie auf.”, the row (kind, amount, Kostenbeleg), “Begründung *” with the
personal-data hint, “Zurücknehmen” and “Abbrechen”. A refusal shows the server's sentence in the dialog and keeps the reason. The
counter-entry row reads “Rücknahme einer Entnahmekorrektur” or “Rücknahme einer sonstigen Korrektur” (a Zuführungskorrektur keeps
“Verringerung …” and “Wiederherstellung einer Zuführungskorrektur”); the original row says “Zurückgenommen”, derived from the
counter-entry in the same list, and offers no action. No new component, token or layout rule: the dialog and the row action reuse
`components/ui/dialog` and `btn`. The plan rows (“Geplant (Soll)”, 24 in the example) are hidden in the screenshots so that the
corrections fit one screen; the page shows them.

| Reserve ledger of a correction draft (#1143) | 1280 px | 360 px |
|---|---|---|
| Before: no action on an Entnahmekorrektur or a Sonstige Korrektur | [Desktop](docs/assets/design/reserve-take-back/before-1280.png) | [Phone](docs/assets/design/reserve-take-back/before-360.png) |
| After: „Korrektur zurücknehmen“ on the three own corrections | [Desktop](docs/assets/design/reserve-take-back/after-1280.png) | [Phone](docs/assets/design/reserve-take-back/after-360.png) |
| The dialog | [Desktop](docs/assets/design/reserve-take-back/dialog-1280.png) | [Phone](docs/assets/design/reserve-take-back/dialog-360.png) |
| After a take-back: counter-entry row and „Zurückgenommen“ | [Desktop](docs/assets/design/reserve-take-back/taken-back-1280.png) | [Phone](docs/assets/design/reserve-take-back/taken-back-360.png) |
| A refused take-back keeps the reason | [Desktop](docs/assets/design/reserve-take-back/refusal-1280.png) | [Phone](docs/assets/design/reserve-take-back/refusal-360.png) |

Payment capture offers “Rücklagenentnahme”, defaults its direction to “Ausgang” (leaving the type sets
“Eingang” again), and requires a confirmed cost receipt AND an accepted resolution before booking.
Its manual form bypasses native browser constraint bubbles so the app's German
missing-evidence message and structured server refusals reach the alert surface,
with entered values retained. Other payment types retain HTML constraints with the shared German feedback.
Payout details show the linked cost document number and resolution register
number with its wording as read-only links to the existing cost and register pages.
Loading failures identify the unavailable evidence in German and retain the links.
Evidence selectors, including the funded-payout picker, offer only confirmed, non-superseded costs and accepted
resolutions, while keeping an already-linked invalid entry visible as the current value.
Both selectors are available when editing an imported payment draft. Bank
assignment offers “Als Entwurf übernehmen” when either reference is missing,
then explains in German how to complete the evidence on the payment. Imported
drafts offer evidence editing. An unbooked reserve payout with incomplete evidence
offers “Zuordnung lösen” using the existing button and native confirmation pattern.
Confirmation explains that the draft is discarded and the bank line returns to
“Neu”; success navigates to that account's bank transactions. Bound refusals retain
the draft and show the server's German message. Complete evidence or booking hides
the release button; ledger references and other bank-split payments are checked
by the server. Imported drafts have no “Entwurf verwerfen” action. It keeps
reserve payouts neutral with no tenant or owner target. The payment
detail and bank-assignment vocabulary use the same German name. This type does
not create a tenant or owner receivable.

Draft unit contribution corrections offer “Korrektur ändern / löschen” beside
an original, including one whose remaining amount is zero. The dialog shows the unit and
remaining correction, accepts “Verbleibender Korrekturbetrag” and a mandatory
“Begründung”, and offers “Korrektur speichern” and “Korrektur löschen”. The
description explains that each change appends a new counter-entry and restoration
stays within the original amount and booked Hausgeld backing. Deletion creates a
retained counter-entry; the original and every reduction remain visible with
“Verbleibende Korrektur” and “Verringerung einer Zuführungskorrektur”. Positive
counter-entries show “Wiederherstellung einer Zuführungskorrektur”. Finalized
periods offer no change control. Refusals show
the German server message and preserve the amount and reason. If no positive
remainder can be kept, the message says “Für diese Korrektur ist kein positiver
Restbetrag mehr möglich. Bitte verwenden Sie „Korrektur löschen“.”, naming the
visible delete action; a positive limit keeps “Sie können für diese Korrektur
höchstens … € beibehalten.” The same shared
panel and scrollable dialog apply to both reserve pages at 1280 and 360 px.
In both “Korrektur erfassen” and “Korrektur ändern / löschen”, the reason
field is immediately followed by the muted hint “Bitte keine personenbezogenen
Daten eintragen.”, linked to the textarea with `aria-describedby`. The hint is
entry guidance and does not itself validate or scrub the free text.

| Reason hint evidence | 1280 px before / after | 360 px before / after |
| --- | --- | --- |
| WEG settlement: capture correction | [before](docs/assets/design/reserve-reason-hint/weg-create-before-1280.png) · [after](docs/assets/design/reserve-reason-hint/weg-create-after-1280.png) | [before](docs/assets/design/reserve-reason-hint/weg-create-before-360.png) · [after](docs/assets/design/reserve-reason-hint/weg-create-after-360.png) |
| WEG settlement: change / delete correction | [before](docs/assets/design/reserve-reason-hint/weg-reduce-before-1280.png) · [after](docs/assets/design/reserve-reason-hint/weg-reduce-after-1280.png) | [before](docs/assets/design/reserve-reason-hint/weg-reduce-before-360.png) · [after](docs/assets/design/reserve-reason-hint/weg-reduce-after-360.png) |
| Asset report: capture correction | [before](docs/assets/design/reserve-reason-hint/asset-create-before-1280.png) · [after](docs/assets/design/reserve-reason-hint/asset-create-after-1280.png) | [before](docs/assets/design/reserve-reason-hint/asset-create-before-360.png) · [after](docs/assets/design/reserve-reason-hint/asset-create-after-360.png) |
| Asset report: change / delete correction | [before](docs/assets/design/reserve-reason-hint/asset-reduce-before-1280.png) · [after](docs/assets/design/reserve-reason-hint/asset-reduce-after-1280.png) | [before](docs/assets/design/reserve-reason-hint/asset-reduce-before-360.png) · [after](docs/assets/design/reserve-reason-hint/asset-reduce-after-360.png) |

Deleting an already-zero correction reports “Diese Korrektur ist bereits vollständig
aufgehoben. Es ist kein Restbetrag mehr vorhanden.” and preserves the reason.
The same dialog can restore the correction from zero with a new reason.
The opening-total payload uses `corrected_opening_balance` with the seen opening;
`amount` remains a signed difference.

Restoration and zero-remainder feedback use synthetic records on both reserve pages:

| State | Desktop | 360 px |
| --- | --- | --- |
| WEG before restoration | [view](docs/assets/design/reserve-correction-restoration/weg-before-1280.png) | [view](docs/assets/design/reserve-correction-restoration/weg-before-360.png) |
| WEG restoration cap | [view](docs/assets/design/reserve-correction-restoration/weg-after-1280.png) | [view](docs/assets/design/reserve-correction-restoration/weg-after-360.png) |
| WEG already zero | [view](docs/assets/design/reserve-correction-restoration/weg-zero-1280.png) | [view](docs/assets/design/reserve-correction-restoration/weg-zero-360.png) |
| Asset report before restoration | [view](docs/assets/design/reserve-correction-restoration/asset-before-1280.png) | [view](docs/assets/design/reserve-correction-restoration/asset-before-360.png) |
| Asset report restoration cap | [view](docs/assets/design/reserve-correction-restoration/asset-after-1280.png) | [view](docs/assets/design/reserve-correction-restoration/asset-after-360.png) |
| Asset report already zero | [view](docs/assets/design/reserve-correction-restoration/asset-zero-1280.png) | [view](docs/assets/design/reserve-correction-restoration/asset-zero-360.png) |

Each retained screenshot is linked below. WEG and asset-report before/after
captures show the next open period before and after a late 999.00 € receipt.
All records and account/owner names are synthetic and were created only on the
disposable test database.

| Screen / state | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| WEG before late cash | [before](docs/assets/reserve-ledger/weg-before-1280.png) | [before](docs/assets/reserve-ledger/weg-before-360.png) |
| WEG with late cash | [after](docs/assets/reserve-ledger/ledger-rows-after-1280.png) | [after](docs/assets/reserve-ledger/ledger-rows-after-360.png) |
| Asset report before late cash | [before](docs/assets/reserve-ledger/asset-before-1280.png) | [before](docs/assets/reserve-ledger/asset-before-360.png) |
| Asset report with late cash | [after](docs/assets/reserve-ledger/asset-after-1280.png) | [after](docs/assets/reserve-ledger/asset-after-360.png) |
| WEG reserve reason form | [form](docs/assets/reserve-ledger/weg-form-1280.png) | [form](docs/assets/reserve-ledger/weg-form-360.png) |
| Asset report reserve reason form | [form](docs/assets/reserve-ledger/asset-form-1280.png) | [form](docs/assets/reserve-ledger/asset-form-360.png) |
| Correction before evidence gate | — | [dialog](docs/assets/reserve-ledger/override-dialog-360.png) |
| Payout funding | — | [dialog](docs/assets/reserve-ledger/funding-dialog-360.png) |
| Payout evidence before filtering | [before](docs/assets/reserve-ledger/funding-options-before-1280.png) | [before](docs/assets/reserve-ledger/funding-options-before-360.png) |
| Payout evidence after filtering | [after](docs/assets/reserve-ledger/funding-options-after-1280.png) | [after](docs/assets/reserve-ledger/funding-options-after-360.png) |
| Payout detail | [detail](docs/assets/reserve-ledger/payment-detail-after-1280.png) | [detail](docs/assets/reserve-ledger/payment-detail-after-360.png) |


Evidence capture uses synthetic records at both widths. The browser
journey verifies both required references, imported-draft retention, a draft
bank assignment, and subsequent booking after evidence completion, including
field bounds and console health.

| Evidence capture | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Withdrawal correction | [after](docs/assets/reserve-ledger/correction-1280.png) | [after](docs/assets/reserve-ledger/correction-360.png) |
| Payment draft capture | [form](docs/assets/reserve-ledger/payment-capture-1280.png) | [form](docs/assets/reserve-ledger/payment-capture-360.png) |
| Imported draft evidence editing | [form](docs/assets/reserve-ledger/imported-payment-edit-1280.png) | [form](docs/assets/reserve-ledger/imported-payment-edit-360.png) |
| Bank payout kept as draft | [dialog](docs/assets/reserve-ledger/bank-payout-draft-1280.png) | [dialog](docs/assets/reserve-ledger/bank-payout-draft-360.png) |
| WEG opening review before / after | [before](docs/assets/reserve-ledger/round10-weg-opening-before-1280.png) · [after](docs/assets/reserve-ledger/round10-weg-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round10-weg-opening-before-360.png) · [after](docs/assets/reserve-ledger/round10-weg-opening-after-360.png) |
| Asset-report opening review before / after | [before](docs/assets/reserve-ledger/round10-asset-opening-before-1280.png) · [after](docs/assets/reserve-ledger/round10-asset-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round10-asset-opening-before-360.png) · [after](docs/assets/reserve-ledger/round10-asset-opening-after-360.png) |
| Payout release before / after | [before](docs/assets/reserve-ledger/round10-release-before-1280.png) · [after](docs/assets/reserve-ledger/round10-release-after-1280.png) | [before](docs/assets/reserve-ledger/round10-release-before-360.png) · [after](docs/assets/reserve-ledger/round10-release-after-360.png) |
| Released bank line | [new](docs/assets/reserve-ledger/round10-released-bank-line-1280.png) | [new](docs/assets/reserve-ledger/round10-released-bank-line-360.png) |
| WEG audited opening entries | [ledger](docs/assets/reserve-ledger/round10-weg-ledger-after-1280.png) | [ledger](docs/assets/reserve-ledger/round10-weg-ledger-after-360.png) |
| Asset-report audited opening entries | [ledger](docs/assets/reserve-ledger/round10-asset-ledger-after-1280.png) | [ledger](docs/assets/reserve-ledger/round10-asset-ledger-after-360.png) |
| Unit contribution correction before / after | [before](docs/assets/reserve-ledger/round13b-contribution-before-1280.png) · [after](docs/assets/reserve-ledger/round13b-contribution-after-1280.png) | [before](docs/assets/reserve-ledger/round13b-contribution-before-360.png) · [after](docs/assets/reserve-ledger/round13b-contribution-after-360.png) |
| WEG opening-only review | [after](docs/assets/reserve-ledger/round13b-weg-after-1280.png) | [after](docs/assets/reserve-ledger/round13b-weg-after-360.png) |
| Asset-report opening-only review | [after](docs/assets/reserve-ledger/round13b-asset-after-1280.png) | [after](docs/assets/reserve-ledger/round13b-asset-after-360.png) |
| Draft caption before / after | [before](docs/assets/reserve-ledger/round13c-draft-before-1280.png) · [after](docs/assets/reserve-ledger/round13c-draft-after-1280.png) | [before](docs/assets/reserve-ledger/round13c-draft-before-360.png) · [after](docs/assets/reserve-ledger/round13c-draft-after-360.png) |
| Opening correction wording before / after | [before](docs/assets/reserve-ledger/round13c-opening-before-1280.png) · [after](docs/assets/reserve-ledger/round13c-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round13c-opening-before-360.png) · [after](docs/assets/reserve-ledger/round13c-opening-after-360.png) |
| Manual payout refusal | [after](docs/assets/reserve-ledger/round13c-payout-refusal-1280.png) | [after](docs/assets/reserve-ledger/round13c-payout-refusal-360.png) |
| Booked payout evidence | [after](docs/assets/reserve-ledger/round13c-payout-detail-1280.png) | [after](docs/assets/reserve-ledger/round13c-payout-detail-360.png) |
| WEG opening total and difference | [before](docs/assets/reserve-ledger/round16-weg-opening-before-1280.png) · [after](docs/assets/reserve-ledger/round16-weg-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round16-weg-opening-before-360.png) · [after](docs/assets/reserve-ledger/round16-weg-opening-after-360.png) |
| Asset-report opening total and difference | [before](docs/assets/reserve-ledger/round16-asset-opening-before-1280.png) · [after](docs/assets/reserve-ledger/round16-asset-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round16-asset-opening-before-360.png) · [after](docs/assets/reserve-ledger/round16-asset-opening-after-360.png) |
| WEG correction with error | — | [before](docs/assets/reserve-ledger/round16-weg-error-before-360.png) · [after](docs/assets/reserve-ledger/round16-weg-error-after-360.png) |
| Asset-report correction with error | — | [before](docs/assets/reserve-ledger/round16-asset-error-before-360.png) · [after](docs/assets/reserve-ledger/round16-asset-error-after-360.png) |
| Withdrawal correction with scrolling fields and error | — | [after](docs/assets/reserve-ledger/round16-withdrawal-error-after-360.png) |
| WEG opening total request | [before](docs/assets/reserve-ledger/round16-weg-opening-after-1280.png) · [after](docs/assets/reserve-ledger/round17-weg-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round16-weg-opening-after-360.png) · [after](docs/assets/reserve-ledger/round17-weg-opening-after-360.png) |
| Asset-report opening total request | [before](docs/assets/reserve-ledger/round16-asset-opening-after-1280.png) · [after](docs/assets/reserve-ledger/round17-asset-opening-after-1280.png) | [before](docs/assets/reserve-ledger/round16-asset-opening-after-360.png) · [after](docs/assets/reserve-ledger/round17-asset-opening-after-360.png) |
| WEG contribution reduction | [before](docs/assets/reserve-ledger/round18-weg-contribution-before-1280.png) · [after](docs/assets/reserve-ledger/round18-weg-contribution-after-1280.png) | [before](docs/assets/reserve-ledger/round18-weg-contribution-before-360.png) · [after](docs/assets/reserve-ledger/round18-weg-contribution-after-360.png) |
| Asset-report contribution reduction | [before](docs/assets/reserve-ledger/round18-asset-contribution-before-1280.png) · [after](docs/assets/reserve-ledger/round18-asset-contribution-after-1280.png) | [before](docs/assets/reserve-ledger/round18-asset-contribution-before-360.png) · [after](docs/assets/reserve-ledger/round18-asset-contribution-after-360.png) |


### Empty WEG draft deletion (#199)

WEG annual-settlement and asset-report details share `WegDraftDelete`. An empty
draft displays the destructive “Entwurf löschen” action below the title. The app
asks “Diesen leeren Entwurf endgültig löschen?”. Successful deletion
returns to the corresponding list. A draft with dependencies shows the server's
German structured refusal message in place of the action. A conflict discovered
after confirmation appears as an alert and removes the now-unavailable action;
other failures preserve the page and allow retry. Finalized pages have no delete
action. The server refreshes deletion eligibility after computation and reserve
changes. Existing card and danger-button styles wrap at 360 px.

Synthetic records on the shared test database, 1280 × 900 and 360 × 900:

| State | Desktop | 360 px |
| --- | --- | --- |
| Asset draft before | [view](docs/assets/design/draft-deletion/asset-before-1280.png) | [view](docs/assets/design/draft-deletion/asset-before-360.png) |
| Asset draft after | [view](docs/assets/design/draft-deletion/asset-after-1280.png) | [view](docs/assets/design/draft-deletion/asset-after-360.png) |
| WEG draft before | [view](docs/assets/design/draft-deletion/weg-before-1280.png) | [view](docs/assets/design/draft-deletion/weg-before-360.png) |
| WEG draft after | [view](docs/assets/design/draft-deletion/weg-after-1280.png) | [view](docs/assets/design/draft-deletion/weg-after-360.png) |
| Opening import of 12,500 euros and ledger refusal | [view](docs/assets/design/draft-deletion/asset-imported-1280.png) | [view](docs/assets/design/draft-deletion/asset-imported-360.png) |
| Booked 2024 Hausgeld refusal | [view](docs/assets/design/draft-deletion/asset-booking-refusal-1280.png) | [view](docs/assets/design/draft-deletion/asset-booking-refusal-360.png) |


Saving the input-coverage declaration on either reserve detail page refreshes
its run metadata as well as the ledger, replacing the delete action immediately
when the saved opening creates protected evidence. Delete-control keys are
namespaced per run, separate from the reserve panel; repeated monthly plan rows
use distinct rendered identities even when they share a source row ID.

Same-screen coverage-save verification after the deletion rework: each pair uses
a fresh synthetic report. The opening import uses the report's input fields and
“Datengrundlage speichern”; the after image is captured without reloading or
navigating. All four cases have no console errors or horizontal overflow.

| State | Desktop | 360 px |
| --- | --- | --- |
| Asset eligible before saving coverage | [view](docs/assets/design/draft-deletion/rework/asset-eligible-1280.png) | [view](docs/assets/design/draft-deletion/rework/asset-eligible-360.png) |
| Asset protected immediately after import | [view](docs/assets/design/draft-deletion/rework/asset-imported-1280.png) | [view](docs/assets/design/draft-deletion/rework/asset-imported-360.png) |
| WEG eligible before saving coverage | [view](docs/assets/design/draft-deletion/rework/weg-eligible-1280.png) | [view](docs/assets/design/draft-deletion/rework/weg-eligible-360.png) |
| WEG protected immediately after import | [view](docs/assets/design/draft-deletion/rework/weg-imported-1280.png) | [view](docs/assets/design/draft-deletion/rework/weg-imported-360.png) |

### Contribution correction without remaining backing

The refusal keeps the entered 100,00 € and reason while directing the manager to
“Korrektur löschen”. These captures use a synthetic 300,00 € correction after
its backing Hausgeld was reversed, on both pages and at both viewport widths.

| Page | Desktop (1280 px) | 360 px |
| --- | --- | --- |
| WEG settlement | [before](docs/assets/design/reserve-correction-deletion/weg-before-1280.png) · [after](docs/assets/design/reserve-correction-deletion/weg-after-1280.png) | [before](docs/assets/design/reserve-correction-deletion/weg-before-360.png) · [after](docs/assets/design/reserve-correction-deletion/weg-after-360.png) |
| Asset report | [before](docs/assets/design/reserve-correction-deletion/asset-before-1280.png) · [after](docs/assets/design/reserve-correction-deletion/asset-after-1280.png) | [before](docs/assets/design/reserve-correction-deletion/asset-before-360.png) · [after](docs/assets/design/reserve-correction-deletion/asset-after-360.png) |


### WEG annual statement: Spitze and Hausgeld (#204)

The owner table shows “Rücklagenzuführung laut Wirtschaftsplan (Soll)” as a separate
summary row between the actual cost sum and plan advances when nonzero (#401).
Each owner block starts with its actual cost share and a wrapping definition list:
“Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)” (“beschlossen am TT.MM.JJJJ” once a resolution is linked, #900),
“Hausgeld-Soll laut Wirtschaftsplan”,
“Hausgeld gezahlt”, “Rückstand / Guthaben aus Hausgeld” and the bold “Zahlbetrag”.
Use German EUR formatting, explicit payment/credit direction and tabular numerals.
Labels wrap above amounts when needed at 360 px; the five amounts require no horizontal
scrolling. The explanation identifies the linked plan, booked and non-reversed payments
(including refunds), unit and owner dates. It distinguishes the resolved Spitze from
arrears owed under the plan. Manual declarations do not replace bookings. The old summary
rows are replaced by this block only when the snapshot contains the new result fields;
legacy finalized statements retain their original rows. Reuse `settlement-detail` to wrap
identifiers and keep the existing detail tables within the phone viewport.

| WEG owner balance | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-owner-balance/before-1280.png) | [view](docs/assets/design/weg-owner-balance/before-360.png) |
| After | [view](docs/assets/design/weg-owner-balance/after-1280.png) | [view](docs/assets/design/weg-owner-balance/after-360.png) |

### Reviewing a selected WEG unit (#1406)

WEG-Jahresabrechnungen uses the Heute shell and Source Sans 3. The list identifies
„Zeitraum“, „Objekt“, „Σ Abrechnungsspitze“, „Status“ and „Aktion“. The sum
covers the entire statement. Only opening „Details“ restores the selection. The
„Abrechnungskontext“ names „WEG-Objekt“, „Abrechnungszeitraum“, „Einheit“,
„Eigentümer“ and „Status“ before the review; the creation form names only what is chosen,
from the „WEG-Objekt“ on, never a card of „—“. Unknown values appear as „—“. The review status is „Entwurf“, „Finalisiert“ or
„Beschlossen am TT.MM.JJJJ“ when a resolution is linked. The initial loading and
failure states read „Lade…“ and „Nicht verfügbar“. A saved selection is scoped to
user, organization, role and run, reread only after a successful access check and
validated against the returned units and owners. Denied access clears it.

„Einzelabrechnungen“ shows the owner above the „Einheit {Nummer}“ button.
The accessible name is „Einheit {Nummer} · {Eigentümer}“. Without a unit number
the owner appears above „Einzelabrechnung“ and names the button for screen readers.
An object-wide reserve keeps the „Rücklage des Objekts“ button. Choosing a row focuses the corresponding heading.
The selection and the selected statement sit in two columns from 1024 px; on a
phone „Zurück zur Auswahl“ restores focus to the selected row. A return to the
list and reopening the run, or reloading it, restores a saved selection.
Without a selection the review shows owner summaries and no unit amounts.
The selected row keeps its background and border on hover. The badge resets
heading tracking and wraps between words. On a phone, paid Hausgeld labels and
unit labels sit above their values. Resolution controls leave space for the
3 px inset focus ring.

Each selected owner's balance row ends in „ · {Name} · alle Einheiten“, including
„Abrechnungsspitze erhalten (vorläufig)“ and any Sonderumlage rows. The notice
reads „Die erhaltene Abrechnungsspitze, die Hausgeld- und Sonderumlage-Beträge
sowie der Zahlbetrag gelten für {Name} und alle Einheiten des Eigentümers im
Abrechnungsobjekt.“ Older statements include „Kostenanteil (Ist) · {Name} · alle Einheiten“ and begin the notice with „Der Kostenanteil, die Abrechnungsspitze“.
The button and heading „Rücklage des Objekts“ identify the reserve development.
Its context shows „—“ for both „Einheit“ and „Eigentümer“ and it has no owner notice.

The selected unit's „Abrechnungsspitze der Einheit (vorläufig)“ (or „beschlossen
am TT.MM.JJJJ“) shows „Nachzahlung“ or „Guthaben“ and the unsigned amount (#1401). The
owner rows are „Hausgeld-Soll des Eigentümers laut Wirtschaftsplan“, „Hausgeld
des Eigentümers gezahlt“, „Saldo aus Hausgeld des Eigentümers“ („Rückstand 600,00 €“ or
„Guthaben 600,00 €“) and „Zahlbetrag des Eigentümers“ („Zahlung“ or „Guthaben“). As the only owner of Einheit 1 (the single-unit fixture of the browser
twin) Anna Berg's saved 2026 amounts are 7.200,00 € plan, 6.400,00 € unit costs,
6.600,00 € paid, Guthaben 800,00 € provisional assessment, Rückstand 600,00 € and Guthaben 200,00 €
resulting credit; the pictures below show her with two units. The units' cost calculations and the owner's
payment result are separate, with no arithmetic in the browser. The prior
all-owner labels and historical findings remain as documented below.

„Kostenaufstellung ansehen“ opens the frozen table and moves focus to
„Kostenaufstellung · {Name} · alle Einheiten“. The introduction reads
„Gespeicherte Kostenpositionen für {Name}, alle Einheiten.“ Under „Kostenaufstellung“ the reserve
reads „Gespeicherte Positionen der Rücklage.“ and legacy owners without results
see „Gespeicherte Positionen“. „Zurück zur Einzelabrechnung“ closes it and restores focus. The review
says „Die Prüfung der Einzelabrechnung ändert keine gebuchten Zahlungen.“ Every
mobile table cell stacks with its label, including the Rücklagenbuch („Datum“,
„Art / Beleg“, „Betrag“) and frozen cost rows („Position“, „Schlüssel“, „Gesamt“,
„Betrag“). Missing keys and totals display „—“. The overview uses a definition list. Long user values wrap, while codes,
dates, amounts and button words stay intact. Controls are at least 44 px tall,
checkboxes do not shrink and focus follows the same ring and clearance as #1405.

A draft reads „Eine Berechnung steht noch aus.“ or „Die gespeicherte Berechnung
steht zur Prüfung bereit.“. Before the actions show „Berechnen speichert die
Berechnung im Entwurf. Finalisieren speichert sie unveränderbar (GoBD). Gebuchte
Zahlungen bleiben unverändert.“ The finalization question repeats that booked
payments remain unchanged. Cancelling leaves the selected unit intact. A new
calculation or status change focuses its heading. A refused action preserves
the statement and selection, focuses the alert and scrolls it into view.
The alert and resolution section have 8 px scroll margins for the focus ring.
„Zum Beschluss“ and „Zu den Versammlungen“ are underlined on their own lines
with 44 px targets, each in a paragraph of its own 8 px below its sentence (a link inside a sentence keeps a hit area
instead of a box; the `linkline` check fails a 44 px box there). A 1 rem gap separates the review and correction cards from
the following controls and surrounds the data confirmation card and its checkbox row.
A 401 clears the selection and prompts the user to sign in again. A denied run load clears the selection. Transport
failures use the German fallback. A finalized statement without a resolution
shows „Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.“
near the status. Writers can jump to the resolution form with „Zum Beschluss“.

Missing plan: „Für diese Abrechnung fehlt der Wirtschaftsplan. Bitte zuerst einen
finalisierten Wirtschaftsplan anlegen.“ The existing list form likewise explains
its plan prerequisite. Writers get „Zu den Wirtschaftsplänen“. A reader without
calculation reads „Noch nicht berechnet. Bitte lassen Sie die Abrechnung berechnen.“
Writers read „Noch nicht berechnet. Klicken Sie „Berechnen“.“ Readers can review
results and download the PDF; creation, deletion, manual reserve and calculation
controls, correction creation, plan substitution and resolution linking are
reserved for writers. The structured unclassified-account and input refusals
link administrators to „Zu den Bankkonten“ or „Bestand prüfen“. Incomplete inputs
link to „Zur Datengrundlage“ and focus the confirmation field. If no eligible
resolution exists, writers see „Es gibt noch keinen angenommenen Beschluss. Bitte
erfassen Sie zuerst einen Beschluss der Eigentümerversammlung.“ and „Zu den
Versammlungen“. The resolution hint explains that the owners on the resolution
day receive the unchanged unit assessment.

Load failures have the German fallback „Nicht authentifiziert. Bitte melden Sie sich erneut an.“, „Kein Zugriff. Bitte
wenden Sie sich an die Verwaltung.“, „WEG-Abrechnungen konnten nicht geladen
werden.“ or „WEG-Abrechnung konnte nicht geladen werden.“ and „Erneut laden“.
Creation falls back to „WEG-Abrechnung konnte nicht angelegt werden.“ Only
HTTP 409 and 422 append „Bitte prüfen Sie die Eingaben und versuchen Sie es erneut.“
Action failure reads
„Datengrundlage konnte nicht gespeichert werden. Bitte erneut versuchen.“,
„Rücklagenbuch konnte nicht geladen werden.“, „Korrektur konnte nicht gespeichert
werden. Bitte erneut versuchen.“, „Korrektur konnte nicht geändert werden. Bitte erneut
versuchen.“, „Korrektur konnte nicht zurückgenommen werden. Bitte erneut versuchen.“,
„Aktion fehlgeschlagen. Bitte erneut versuchen.“; payment prefill failure reads
„Zahlenstand konnte nicht geladen werden. Bitte erneut versuchen.“; a resolution
load failure reads „Beschlüsse konnten nicht geladen werden. Bitte erneut laden.“
and „Bitte laden Sie die Abrechnung erneut.“. Domain refusals retain their German
server explanations: the server words access and missing-record refusals in German itself
(„Wirtschaftsplan nicht gefunden.“, „Abrechnung nicht gefunden.“, „Objekt nicht gefunden.“, „Bankkonto nicht gefunden.“);
the page still shows the detail „Forbidden“, which the server no longer sends, as „Kein Zugriff. Bitte wenden Sie sich an die
Verwaltung.“. Missing owner or property labels use „—“.

Synthetic browser captures (#1406) of „WEG Gartenstraße 5“ in a throw-away organization on the test
database: a statement of three units, Einheit 1 (MEA 500) and Einheit 3 (MEA 100) of Anna Berg and Einheit 2
(MEA 400) of Berta Vollständig, a confirmed Gartenpflege of 10.666,67 € per year with a receipt whose file name has 80
characters, booked Hausgeld of 6.600,00 € (Anna Berg) and 4.800,00 € (Berta Vollständig) per year, and a second
property „WEG Hofweg 9 Sperrtest“ without a Wirtschaftsplan. The organization holds one such statement for each of
the years 2022 to 2026.

Amounts in the pictures: Anna Berg owns two units here, so every picture with her selected shows one owner split
over two units. Einheit 1 reads 5.333,33 € costs, 6.000,00 € plan and −666,67 € assessment (`after-unit-anna-*`,
`after-costs-*`, `after-finalize-*`, `after-refusal-finalize-*`, `after-receipt-unit-360`, `after-final-unit-*`,
`after-linked-unit-*`); Einheit 3 reads 1.066,67 €, 1.200,00 € and −133,33 € (`after-unit-anna-3-*`); the owner rows
under both keep the totals of the owner, 7.200,00 € plan, 6.600,00 € paid, 600,00 € arrears and −200,00 € resulting
credit with −800,00 € assessment received, and her cost table adds up to 6.400,00 € (`after-costs-*`). Einheit 2 of
Berta Vollständig, her only unit, reads 4.266,67 € costs, 4.800,00 € plan and −533,33 € assessment
(`after-unit-berta-*`, `after-linked-berta-*`). Pictures without a selection show the owner summaries with the owner
totals. The 6.400,00 € unit costs of the text above are the single-unit fixture of the browser twin, in which Anna
Berg owns only Einheit 1 (7.200,00 € plan, −800,00 € assessment); no picture shows that fixture.

„Before“ is `main` (`e175c804`) served by Vite against the same API, captured in the 2026 statement of that
organization, so its pictures carry 2026 dates. `main` has no unit selection, so the selected-unit captures have no
„Before“. „After“ is the page of the branch at `e3724e28`: the list without unit and owner columns, no unit card
before a selection, owner-wide rows and the cost table marked „ · {Name} · alle Einheiten“, the choice „Rücklage des
Objekts“ for the lines without an owner (context „—“ for „Einheit“ and „Eigentümer“, intro „Gespeicherte Positionen
der Rücklage.“ in the opened cost table), the hint about the missing resolution with „Zum Beschluss“ and „Zu den
Versammlungen“ underlined on their own lines, refused actions focusing their alert with room for the focus ring,
German text for a failed load, badge spacing, stacked rows at 360 px with „—“ in empty „Schlüssel“ and „Gesamt“
cells, and a 1 rem gap (15 px) after the review, correction and data confirmation cards.

All „After“ pictures were taken in one pass on a statement of 2022 that was seeded for the purpose with the same costs,
plan and bookings as the other years (Gartenpflege paid on 03.02.2022, Hausgeld booked on 01.12.2022, accepted
resolution of the meeting on 20.04.2023), because the statements of 2023 to 2026 were already finalised and linked;
their dates read 2022 and „Beschlossen am 20.04.2023“, and the list shows five rows, the draft of 2022 and four linked
statements. Every „After“ state was captured before the next one-way step (data basis, calculation, finalisation,
resolution), in the order of the table, in headless Chromium with the locale de-DE and reduced to 256 colours. The
shell scrolls inside `main`, so a full-page capture grows the viewport to the content; the longest capture,
`after-calculated-360.png`, is 16.044 px high. The list, denied and failed captures keep the viewport (1440 × 900,
360 × 740), so the list at 360 px shows only its first rows. States that follow an action were taken right
after it: the unit selections, the opened cost table, the return, the receipt list and the refusal of „Finalisieren“ by
keyboard, so the focus ring shows where the page moved the focus, the form and the refusal of „Berechnen“ by mouse; the
list, calculated, finalised and linked states were taken after a fresh load without a ring. „Berechnen“ on the
untouched draft is refused by the page because the paid Hausgeld fields are blank (`after-refusal-*`);
the calculation followed „Aus Zahlenstand übernehmen“ and a saved „Datengrundlage bestätigen“.
„WEG-Jahresabrechnung finalisieren? Danach unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.“ appears in the
app dialog. The earlier „finalize“ captures show the moment before the click with the
focus on „Finalisieren“. The refusal capture after the question was taken while the saved data basis held 4.799,00 € for
Berta Vollständig and the form sent 4.800,00 €; the finalised and linked captures followed a data basis saved with the
amounts of the form. The „no accepted resolution“ capture answers the meeting list with an empty list: the hint at the
top stays and the resolution box says „Es gibt noch keinen angenommenen Beschluss. Bitte erfassen Sie zuerst einen
Beschluss der Eigentümerversammlung.“ The denied and failed loads answer the request with 403 and 500. The list after a
selection no longer differs from the list, because it shows no unit or owner; that state has no „After“ capture.

| WEG unit statement review (#1406) | Before 1440 px | Before 360 px | After 1440 px | After 360 px |
| --- | --- | --- | --- | --- |
| List with the uncomputed draft | [View](docs/assets/design/weg-unit-statement/before-list-1440.png) | [View](docs/assets/design/weg-unit-statement/before-list-360.png) | [View](docs/assets/design/weg-unit-statement/after-list-1440.png) | [View](docs/assets/design/weg-unit-statement/after-list-360.png) |
| List after unit 1 of Anna Berg was selected (the sum covers the entire association) | [View](docs/assets/design/weg-unit-statement/before-list-selected-1440.png) | [View](docs/assets/design/weg-unit-statement/before-list-selected-360.png) | same as the list above | same as the list above |
| „+ Neue WEG-Abrechnung“, „WEG Hofweg 9 Sperrtest (WEG)“ without a Wirtschaftsplan | [View](docs/assets/design/weg-unit-statement/before-form-no-plan-1440.png) | [View](docs/assets/design/weg-unit-statement/before-form-no-plan-360.png) | [View](docs/assets/design/weg-unit-statement/after-form-no-plan-1440.png) · [at 1024 px](docs/assets/design/weg-unit-statement/after-form-no-plan-1024.png) | [View](docs/assets/design/weg-unit-statement/after-form-no-plan-360.png) |
| Draft without a saved calculation | [View](docs/assets/design/weg-unit-statement/before-draft-empty-1440.png) | [View](docs/assets/design/weg-unit-statement/before-draft-empty-360.png) | [View](docs/assets/design/weg-unit-statement/after-draft-empty-1440.png) | [View](docs/assets/design/weg-unit-statement/after-draft-empty-360.png) |
| „Berechnen“ without the paid Hausgeld: refusal with „Zur Datengrundlage“ | [View](docs/assets/design/weg-unit-statement/before-refusal-1440.png) | [View](docs/assets/design/weg-unit-statement/before-refusal-360.png) | [View](docs/assets/design/weg-unit-statement/after-refusal-1440.png) | [View](docs/assets/design/weg-unit-statement/after-refusal-360.png) |
| Computed draft, no unit selected (owner summaries without unit cards) | [View](docs/assets/design/weg-unit-statement/before-calculated-1440.png) | [View](docs/assets/design/weg-unit-statement/before-calculated-360.png) | [View](docs/assets/design/weg-unit-statement/after-calculated-1440.png) · [at 1024 px](docs/assets/design/weg-unit-statement/after-calculated-1024.png) | [View](docs/assets/design/weg-unit-statement/after-calculated-360.png) |
| Selected „Einheit 1 · Anna Berg“ (two-unit Anna: Einheit 1 reads 5.333,33 € costs) | — | — | [View](docs/assets/design/weg-unit-statement/after-unit-anna-1440.png) · [at 1024 px](docs/assets/design/weg-unit-statement/after-unit-anna-1024.png) | [View](docs/assets/design/weg-unit-statement/after-unit-anna-360.png) |
| Selected „Einheit 3 · Anna Berg“, the second unit of the same owner (1.066,67 € costs) | — | — | [View](docs/assets/design/weg-unit-statement/after-unit-anna-3-1440.png) | [View](docs/assets/design/weg-unit-statement/after-unit-anna-3-360.png) |
| Selected „Einheit 2 · Berta Vollständig“ (single unit, 4.266,67 € costs) | — | — | [View](docs/assets/design/weg-unit-statement/after-unit-berta-1440.png) | [View](docs/assets/design/weg-unit-statement/after-unit-berta-360.png) |
| Selected „Rücklage des Objekts“ („Einheit“ and „Eigentümer“ read „—“, focus on its heading) | — | — | [View](docs/assets/design/weg-unit-statement/after-reserve-1440.png) | [View](docs/assets/design/weg-unit-statement/after-reserve-360.png) |
| „Kostenaufstellung ansehen“ opened for Anna (focus on „Kostenaufstellung · Anna Berg · alle Einheiten“) | — | — | [View](docs/assets/design/weg-unit-statement/after-costs-1440.png) | [View](docs/assets/design/weg-unit-statement/after-costs-360.png) |
| Returned with „Zurück zur Einzelabrechnung“ by keyboard (focus ring on „Kostenaufstellung ansehen“) | — | — | [View](docs/assets/design/weg-unit-statement/after-costs-return-1440.png) | [View](docs/assets/design/weg-unit-statement/after-costs-return-360.png) |
| „Freigegebene Belege auswählen“ opened, receipt file name of 80 characters (1440 px: all owners; 360 px: Anna selected) | [View](docs/assets/design/weg-unit-statement/before-receipt-1440.png) | [View](docs/assets/design/weg-unit-statement/before-receipt-360.png) | [View](docs/assets/design/weg-unit-statement/after-receipt-1440.png) | [View](docs/assets/design/weg-unit-statement/after-receipt-unit-360.png) |
| Right before „Finalisieren“, focus on the button (Anna selected, Einheit 1) | [View](docs/assets/design/weg-unit-statement/before-finalize-1440.png) | [View](docs/assets/design/weg-unit-statement/before-finalize-360.png) | [View](docs/assets/design/weg-unit-statement/after-finalize-1440.png) | [View](docs/assets/design/weg-unit-statement/after-finalize-360.png) |
| After the question: „Datengrundlage unvollständig oder geändert.“ | [View](docs/assets/design/weg-unit-statement/before-refusal-finalize-1440.png) | [View](docs/assets/design/weg-unit-statement/before-refusal-finalize-360.png) | [View](docs/assets/design/weg-unit-statement/after-refusal-finalize-1440.png) | [View](docs/assets/design/weg-unit-statement/after-refusal-finalize-360.png) |
| Finalised, no resolution linked, an accepted resolution exists | [View](docs/assets/design/weg-unit-statement/before-final-1440.png) | [View](docs/assets/design/weg-unit-statement/before-final-360.png) | [View](docs/assets/design/weg-unit-statement/after-final-1440.png) | [View](docs/assets/design/weg-unit-statement/after-final-360.png) |
| Finalised, Anna selected (Einheit 1) | — | — | [View](docs/assets/design/weg-unit-statement/after-final-unit-1440.png) | [View](docs/assets/design/weg-unit-statement/after-final-unit-360.png) |
| Finalised, no accepted resolution exists (meeting list answered empty) | — | — | [View](docs/assets/design/weg-unit-statement/after-final-no-resolution-1440.png) | [View](docs/assets/design/weg-unit-statement/after-final-no-resolution-360.png) |
| Resolution linked (Before: „Beschlossen am 20.04.2027“, After: „Beschlossen am 20.04.2023“) | [View](docs/assets/design/weg-unit-statement/before-linked-1440.png) | [View](docs/assets/design/weg-unit-statement/before-linked-360.png) | [View](docs/assets/design/weg-unit-statement/after-linked-1440.png) | [View](docs/assets/design/weg-unit-statement/after-linked-360.png) |
| Resolution linked, Anna selected (Einheit 1) | — | — | [View](docs/assets/design/weg-unit-statement/after-linked-unit-1440.png) | [View](docs/assets/design/weg-unit-statement/after-linked-unit-360.png) |
| Resolution linked, Berta selected | — | — | [View](docs/assets/design/weg-unit-statement/after-linked-berta-1440.png) | [View](docs/assets/design/weg-unit-statement/after-linked-berta-360.png) |
| Statement load refused (403) | [View](docs/assets/design/weg-unit-statement/before-denied-1440.png) | [View](docs/assets/design/weg-unit-statement/before-denied-360.png) | [View](docs/assets/design/weg-unit-statement/after-denied-1440.png) | [View](docs/assets/design/weg-unit-statement/after-denied-360.png) |
| List load failed (500) | [View](docs/assets/design/weg-unit-statement/before-list-failed-1440.png) | [View](docs/assets/design/weg-unit-statement/before-list-failed-360.png) | [View](docs/assets/design/weg-unit-statement/after-list-failed-1440.png) | [View](docs/assets/design/weg-unit-statement/after-list-failed-360.png) |

### WEG annual statement: the Spitze of a unit (#899)

From engine `m4.14.0` the Abrechnungsspitze is one amount per unit and belongs to the owners of the unit on the
key date, the last day of the statement year. The page initially shows owner summaries. Only after selection
does the matching unit block appear above the recipient's Hausgeld block. It is a `weg-owner-balance` section labelled
“Abrechnungsspitze Einheit N” with the heading “Einheit N: Eigentümer am TT.MM.JJJJ” and the same wrapping
definition list: “Kosten der Einheit (Ist)”, “zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)” and
“abzüglich Sonderumlage-Soll der Einheit” (both only when not zero), “abzüglich Hausgeld-Soll der Einheit laut
Wirtschaftsplan”, the Spitze as “Abrechnungsspitze der Einheit (vorläufig)” and, for a co-owner whose share
differs from it, the bold “Ihr Anteil an der Abrechnungsspitze (vorläufig)”. “vorläufig” stays until a
resolution is linked to the statement (#900, below). The Hausgeld block below it keeps the owner's own figures (“Hausgeld-Soll
laut Wirtschaftsplan”, “Hausgeld gezahlt”, “Rückstand / Guthaben aus Hausgeld”, the levy rows, the bold
“Zahlbetrag”) and shows “Abrechnungsspitze erhalten (vorläufig)”, the sum of the shares, only for an owner who
receives one; the line “Kostenanteil (Ist)” is dropped, the unit block and the cost table show the costs. A former
owner has no Spitze row, no unit block and no cost table, and one sentence per unit says that on the key date
another owner owns it and receives its Spitze.
Amounts, direction text and the 360 px rules are those of the block above; the unit block needs no horizontal
scrolling either. Statements of earlier engines keep the old rows (“Abrechnungsspitze (vorläufig, § 28 Abs. 2
WEG)”, #900); the unchanged PDF includes every unit block for which the owner receives a share.

| WEG unit Spitze (#899) | 1280 px | 360 px |
| --- | --- | --- |
| Before: Bernd (owner on the key date), the Spitze split by days | [view](docs/assets/design/weg-unit-spitze/before-bernd-1280.png) | [view](docs/assets/design/weg-unit-spitze/before-bernd-360.png) |
| After: Bernd, the unit's Spitze and his Hausgeld block | [view](docs/assets/design/weg-unit-spitze/after-bernd-1280.png) | [view](docs/assets/design/weg-unit-spitze/after-bernd-360.png) |
| Before: Anna (seller) | [view](docs/assets/design/weg-unit-spitze/before-anna-1280.png) | [view](docs/assets/design/weg-unit-spitze/before-anna-360.png) |
| After: Anna, no Spitze | [view](docs/assets/design/weg-unit-spitze/after-anna-1280.png) | [view](docs/assets/design/weg-unit-spitze/after-anna-360.png) |

### WEG annual statement: costs by payment (#903)

From engine `m4.15.0` a cost line names its payment instead of its service days: the note under the position reads
“gezahlt am 15.07.2024” (several bank lines: the dates separated by commas), “laut Erklärung gezahlt am 30.12.2024” for a
payment the manager declared, and for a part payment “(Zahlung 500,00 € von 1.200,00 €)” after the date. A payment of an
earlier year that its finalized statement did not charge is charged by the next statement and carries its own date in the
note (“gezahlt am 15.12.2024”). Only heating and
hot water keep a time share (“92 / 365 Tage” in the PDF column “Zeitanteil”). Page and PDF carry one sentence above the owner
blocks (below the cost table in the PDF): “Kosten werden im Jahr der Zahlung berücksichtigt (Wertstellung des Bankumsatzes oder
vom Verwalter erklärtes Zahlungsdatum, je Position angegeben); Heizung und Warmwasser (zentral) folgen ihrem Verbrauchszeitraum.”
A statement of an earlier engine shows neither the sentence nor the payment notes.

A refusal of “Berechnen” or “Finalisieren” because payments are unknown is shown in the red “Fehler:” card with its German
message, naming the invoice and both ways out. Its costs open the `card` section “Zahlung der Kosten klären” in the draft
form, above “Datengrundlage bestätigen”: one `fieldset` per cost, its legend “<Kostenart> · Rechnung <Nr.> vom TT.MM.JJJJ ·
offen <Betrag>”, a select “Zahlung · <Kostenart> · Rechnung <Nr.>” (“Bitte wählen”, “Gezahlt am Datum”, “Im Abrechnungsjahr nicht gezahlt”) and, for “Gezahlt am …”, a date field “Zahlungsdatum · …” and a select
“Gemeinschaftskonto · …” with the accounts of the object except deposit accounts. A date without an account is refused in
German before anything is sent: “<Kostenart>: Bitte geben Sie das Zahlungsdatum und das Gemeinschaftskonto der Zahlung an.”
The form uses the existing `form-grid`, labels and selects, wraps at 360 px and needs no horizontal scrolling.

| WEG costs by payment (#903) | 1280 px | 360 px |
| --- | --- | --- |
| The card after a refusal | [view](docs/assets/design/weg-cost-payments/declaration-open-1280.png) | [view](docs/assets/design/weg-cost-payments/declaration-open-360.png) |
| A payment declared with date and account | [view](docs/assets/design/weg-cost-payments/declaration-chosen-1280.png) | [view](docs/assets/design/weg-cost-payments/declaration-chosen-360.png) |
| The statement lines with their payment notes | [view](docs/assets/design/weg-cost-payments/statement-1280.png) | [view](docs/assets/design/weg-cost-payments/statement-360.png) |

### WEG annual statement: the resolution of the owners' meeting (#900)

A finalized statement shows the card “Beschluss der Eigentümerversammlung” (a `card` section with that label, below
“PDF herunterladen”). Without a link it says “Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.”
and offers the one-time choice of the special levy page: the full-width select “Beschluss einmalig zuordnen” with the
placeholder „Beschluss wählen“ and one option per accepted resolution of the property
(“TT.MM.JJJJ · TOP n · Wortlaut”, “ohne TOP” without an agenda item; the date is that of the Beschluss-Sammlung entry,
else of the meeting; only accepted resolutions that are entered in the Beschluss-Sammlung or belong to a held meeting
are offered), the muted hint “Der Beschlussbezug wird einmalig festgeschrieben. Die Kosten der Abrechnung und die Prüfsumme bleiben unverändert.“ Where the statement has unit results it adds „Die Abrechnungsspitze der Einheit bleibt unverändert und wird den Eigentümern am Tag des Beschlusses zugeordnet.” and the button “Beschluss zuordnen”, disabled until a resolution is
chosen. A refusal appears in the page's error card with the server's German message. With a link the card says “Die
Abrechnungsspitze ist am TT.MM.JJJJ beschlossen.” and offers nothing, and the Spitze rows of the unit and Hausgeld
blocks read “(beschlossen am TT.MM.JJJJ)” instead of “(vorläufig)”; the explanation reads “… und ist am TT.MM.JJJJ
beschlossen (§ 28 Abs. 2 WEG).” A linked statement of an earlier engine reads “Abrechnungsspitze (beschlossen am
TT.MM.JJJJ, § 28 Abs. 2 WEG)”, and without a link “Abrechnungsspitze (vorläufig, § 28 Abs. 2 WEG)” and “Die
Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist; …”: no statement says “beschlossen” without a
link, whatever its engine. The PDF has the same rows.

| WEG statement resolution (#900) | 1280 px | 360 px |
| --- | --- | --- |
| Before: Anna's card, „(vorläufig)“, no resolution card (desktop: the #899 capture of the same card) | [view](docs/assets/design/weg-owner-balance/after-1280.png) | [view](docs/assets/design/weg-statement-resolution/before-anna-360.png) |
| After: the card before the link, the choice among the accepted resolutions | [view](docs/assets/design/weg-statement-resolution/choice-beschluss-1280.png) | [view](docs/assets/design/weg-statement-resolution/choice-beschluss-360.png) |
| After: the card with the linked resolution | [view](docs/assets/design/weg-statement-resolution/after-beschluss-1280.png) | [view](docs/assets/design/weg-statement-resolution/after-beschluss-360.png) |
| After: Anna's Spitze „beschlossen am 20.04.2027“ | [view](docs/assets/design/weg-statement-resolution/after-anna-1280.png) | [view](docs/assets/design/weg-statement-resolution/after-anna-360.png) |

### WEG annual statement: the owners on the day of the resolution (#901)

Once a resolution is linked, the Spitze of each unit belongs to the owners of the unit on the day of the resolution
instead of the owners of the key date, and the cards move with it. Only the selected unit's block appears on the page. Its heading names that day
(“Einheit N: Eigentümer am TT.MM.JJJJ”, the day of the resolution) and the Spitze rows read “(beschlossen am
TT.MM.JJJJ)”; the explanation says the Spitze goes to the owners of the unit “am Tag des Beschlusses” (“am Stichtag
TT.MM.JJJJ” for a statement whose link froze no recipients). An owner of the day who owned no unit in the statement
period has no line in the statement but gets a card of their own with a `weg-owner-balance` section
“Hausgeld-Abgleich · Name” with only the rows “Abrechnungsspitze erhalten (beschlossen am TT.MM.JJJJ)” and the bold
“Zahlbetrag”, the direction text and the sentence “Für Sie weist diese Abrechnung keine eigenen Hausgeld-Beträge des
Abrechnungszeitraums aus, nur die Abrechnungsspitze.”; no Hausgeld row is shown for them (the statement has none), no
“Eigentümerzuordnung im Abrechnungszeitraum”, no cost table. An owner of the period who is no recipient keeps their
card, Hausgeld rows and cost table, shows no unit block and no “Abrechnungsspitze erhalten” row, and one sentence per unit
says “Einheit N: Am TT.MM.JJJJ ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.” with the day
of the resolution; their Zahlbetrag no longer includes the Spitze. Amounts, direction text and the 360 px rules are
those of the blocks above. The unchanged PDF includes all applicable unit blocks (the recipient's name is the one frozen
with the link). A statement whose link froze no recipients keeps the key date, the labels and the sentences of #899 and #900.

| WEG Spitze on the day of the resolution (#901) | 1280 px | 360 px |
| --- | --- | --- |
| Before: Bernd (owner of the key date) after the link: still the Spitze, „Eigentümer am 31.12.2026“ | [view](docs/assets/design/weg-spitze-resolution-day/before-bernd-1280.png) | [view](docs/assets/design/weg-spitze-resolution-day/before-bernd-360.png) |
| After: Bernd, no Spitze, his own Hausgeld block | [view](docs/assets/design/weg-spitze-resolution-day/after-bernd-1280.png) | [view](docs/assets/design/weg-spitze-resolution-day/after-bernd-360.png) |
| After: Clara (owner on 20.04.2027), the unit's Spitze „Eigentümer am 20.04.2027“ | [view](docs/assets/design/weg-spitze-resolution-day/after-clara-1280.png) | [view](docs/assets/design/weg-spitze-resolution-day/after-clara-360.png) |

### WEG annual statement: payments by value date (#904)

The source note under the balance block names the basis of the paid amounts. A statement of engine
`m4.12.0` or later says “… im Abrechnungszeitraum (nach Wertstellung, einschließlich Erstattungen).”
and, in the levy paragraph, “… Sonderzahlungen dieses Eigentümers und Objekts mit Wertstellung im
Abrechnungszeitraum.”; a statement of an earlier engine keeps “(Periodenzuordnung, einschließlich
Erstattungen)” and the old levy sentence. The page reads the run's `engine_version`, the PDF the frozen
payload's, so a finalized statement is never relabelled. No new component, row or colour: the longer
sentence wraps inside the existing paragraph and needs no horizontal scrolling at 360 px. The captures
use synthetic data on the test database: Clara Nachfolgerin owns unit 2 from 01.07.2026 with a plan Soll
of 2.400,00 €; 1.900,00 € of Hausgeld assigned to December 2026 arrive on 05.01.2027. Before: “Hausgeld
gezahlt” 1.900,00 €, “Rückstand / Guthaben aus Hausgeld” 500,00 € and “Periodenzuordnung”; after:
0,00 €, 2.400,00 € and “nach Wertstellung”.

| WEG payments by value date | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-value-date/before-1280.png) | [view](docs/assets/design/weg-value-date/before-360.png) |
| After | [view](docs/assets/design/weg-value-date/after-1280.png) | [view](docs/assets/design/weg-value-date/after-360.png) |

### WEG annual statement: the year before counted payments by the assigned month (#907)

A statement of engine `m4.16.0` that follows a year finalized by the assigned month (engines `m4.4.0` to `m4.11.0`) carries one
more sentence in the source note under the balance block, after the reserve-cover sentence and before “Offene oder ungebuchte
Zahlungen zählen nicht.”: “Die Abrechnung für den vorherigen Zeitraum 01.01.2025 bis 31.12.2025 zählte Zahlungen nach dem
zugeordneten Monat: Was sie bereits berücksichtigt hat, zählt hier nicht erneut; in ihrem Zeitraum eingegangene Zahlungen für
spätere Monate werden hier einmalig nachgeholt, soweit sie nicht schon berücksichtigt wurden.” The dates are the period of that
year. The sentence is shown for every such statement, whether or not a payment was carried over, and holds in each case: it
promises nothing about a payment booked after the finalization of that year (the statement catches those up as well, whatever month they are assigned to, and the sentence does not list them). The page reads the run's
`payment_transition` (the frozen `inputs.payment_transition`), the PDF the frozen payload; every other statement shows no such
sentence. No new component, row or colour: the sentence wraps inside the existing paragraph and needs no horizontal scrolling at
360 px. The captures use synthetic data on the test database: Anna Alt with a plan Soll of 12.000,00 € in 2026; Hausgeld of
600,00 € for December 2025 received on 05.01.2026 and of 400,00 € for January 2026 received on 28.12.2025; 2025 finalized by an
engine that counted by the assigned month (it credited the 600,00 €). Before: “Hausgeld gezahlt” 600,00 € (the December payment a
second time, the January payment in no year); after: 400,00 € and the sentence (together with the 600,00 € of 2025 the 1.000,00 €
received).

| WEG: the year before counted payments by the assigned month | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-payment-transition/before-1280.png) | [view](docs/assets/design/weg-payment-transition/before-360.png) |
| After | [view](docs/assets/design/weg-payment-transition/after-1280.png) | [view](docs/assets/design/weg-payment-transition/after-360.png) |

### WEG annual statement: reserve share of a payer without a unit (#917)

From engine `m4.17.0` a separately paid reserve share of an owner who holds no unit in the statement's period but owned one
of the accounting scope at another time (a seller paying after the year of the sale, a buyer paying before his first year)
counts in full in „Hausgeld gezahlt“, with „Hausgeld-Soll laut Wirtschaftsplan“ 0,00 €, so the row „Rückstand / Guthaben
aus Hausgeld“ shows the amount as a credit. The credited amount leaves the reserve: the Rücklagenbuch shows the payment and,
dated the last day of the period, one correction row of the same amount with the opposite sign, reason „Rücklagenanteil
in der Abrechnung dem Eigentümer ohne Einheit gutgeschrieben“ (the table and its rows are those of the other
corrections, no new component), so „Zuführung“ and the balance do not grow by it. The owner has no line „Zuführung
Erhaltungsrücklage (Ihr Anteil)“ and no notice „Bitte prüfen Sie die Eigentümerzuordnung“; a person who never owned a unit
keeps both and is credited nothing. The balance block, its rows and the page need no new component, row or colour: only
the figures of that owner change, and the page's own source note is not touched. The PDF source note of such an owner
replaces the sentence of the cover („Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht
bereits durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage.“) by one sentence at the same place,
before „Offene oder ungebuchte Zahlungen zählen nicht.“: „Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen
gesondert gebuchte Rücklagenzahlungen voll; kein Hausgeld-Soll begrenzt sie.“, and in the statement that follows a year
counted by the assigned month „Bei einem Eigentümer ohne Einheit im Abrechnungszeitraum zählen gesondert gebuchte
Rücklagenzahlungen voll, soweit die Abrechnung des vorherigen Zeitraums sie nicht bereits berücksichtigt hat; kein
Hausgeld-Soll begrenzt sie.“ It is chosen by the frozen engine version (`m4.17.0` or later) and by the owner's frozen
facts: an ownership period at another time in the payload, none in the statement's period and a plan Soll of 0,00. A
statement of an earlier engine, every owner who holds a unit and a person who never owned one keep their PDF bytes. No
capture: the layout does not change.

### WEG annual statement: one standing statement per period (#1067)

A finalized WEG statement stays in force while its correction is a draft, so a few refusals are new copy and nothing
else changes on the page. They use the existing error surfaces and the server's German text, unchanged and complete, with
no new component, row or colour: the error line of the list of statements (creating a statement or an asset report), the
„Fehler:“ block with `role="alert"` of the statement page (calculating and „Finalisieren“), the `role="alert"` line of the
„Korrektur“ card (`FinancialCorrectionControls`, „Korrekturentwurf anlegen“) and the error line of the Rücklagenbuch card
(reading the ledger). A second statement of a period and the correction or finalization of a chain that does not count
answer „Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts.“ (the words used before for an
overlapping period of other bounds). The „Korrektur“ card shows that text for a 409 with the code
`settlement_period_conflict`, without the button „Ausgang der Korrektur prüfen“, because nothing was created and a second
attempt cannot succeed; every other 409 of the card keeps „Ausgang noch nicht bestätigt. Prüfen Sie zuerst, ob ein
Korrekturentwurf angelegt wurde.“ with that button. Older data that holds finalized statements of one period from two
Abrechnungskreise of one object makes the Rücklagenbuch and every calculation on top of it answer „Für den Zeitraum
{Beginn} bis {Ende} gibt es finalisierte WEG-Abrechnungen zweier Abrechnungskreise dieses Objekts. Die
Rücklagenentwicklung lässt sich darauf nicht berechnen.“ with the dates as `TT.MM.JJJJ`; a user who may not read a statement
of the history gets „Rücklagenabrechnung nicht gefunden.“, as for a ledger that does not exist. The draft correction's own
Rücklagenbuch is the card of every draft, with the draft caption, not the frozen snapshot of the statement it corrects.

| Screen (synthetic records on the test database) | 1280 px | 360 px |
| --- | --- | --- |
| „Korrektur“ card of the statement of the chain that does not count, „Korrekturentwurf anlegen“ refused | [before](docs/assets/design/standing-statement/correction-refused-before-1280.png) · [after](docs/assets/design/standing-statement/correction-refused-after-1280.png) | [before](docs/assets/design/standing-statement/correction-refused-before-360.png) · [after](docs/assets/design/standing-statement/correction-refused-after-360.png) |

### WEG correction draft: deleting it (#1116)

The card at the top of a draft statement (`WegDraftDelete`, shared by `WegSettlementDetailPage` and `AssetReportDetailPage`) offers
„Entwurf löschen“ (`btn btn--danger`) on the draft of a correction as on any other draft, where it showed the server's sentence
„Nur nicht ersetzte Entwürfe können gelöscht werden.“ before. A correction draft carries `corrected_run_id` in its detail response and
the app dialog names its period and says that the corrected statement stays: „Den Korrekturentwurf der Abrechnung {P} löschen?
Die finalisierte Abrechnung {P} bleibt unverändert.“ (Vermögensbericht: „Den Korrekturentwurf des Vermögensberichts {P} löschen?
Der finalisierte Vermögensbericht {P} bleibt unverändert.“), `{P}` = „01.01.2025 bis 31.12.2025“ (`formatDate`); the question of an
ordinary draft stays „Diesen leeren Entwurf endgültig löschen?“. On success the page opens the corrected statement (`/weg-abrechnungen/{id}`
or `/vermoegensberichte/{id}`) and shows `<p role="status">` „Der Korrekturentwurf wurde gelöscht.“ between the heading and the GoBD
notice; the message travels in the router state and is dropped from the history entry at once (the pattern of the tenant statement
list), so a reload shows none, and the card „Korrektur“ below offers „Korrekturentwurf anlegen“ again. A draft that cannot be deleted
keeps the muted server sentence in the same card (a payment that names it, entries of its own in the reserve ledger); a correction
draft with entries of its own in the reserve ledger says how to go on (#1137) and names only what the Rücklagenbuch offers on those
entries, with the labels of its buttons (#1178): „Dieser Korrekturentwurf hat eigene Einträge im Rücklagenbuch und kann nicht gelöscht
werden. Wenn die Korrektur nicht gewollt ist, heben Sie die Einträge im Rücklagenbuch mit „Korrektur zurücknehmen“ auf und finalisieren
Sie danach den Korrekturentwurf.“ (an Entnahmekorrektur or a Sonstige Korrektur; „Korrektur ändern / löschen“ for a Zuführungskorrektur,
„… mit „Korrektur zurücknehmen“ oder „Korrektur ändern / löschen“ auf …“ for both); once every entry is taken back „… Finalisieren Sie
den Korrekturentwurf.“; with the link of a booked payment „… Die Verknüpfung einer gebuchten Zahlung kann nicht zurückgenommen werden;
der Korrekturentwurf kann nur mit ihr finalisiert werden.“, after „Wenn die Korrektur nicht gewollt ist, heben Sie die übrigen Einträge
im Rücklagenbuch mit … auf.“ where other entries still offer a button. An ordinary draft keeps „Entwürfe mit Rücklagenbuch-Einträgen
können nicht gelöscht werden.“; the page shows whichever sentence the server sends; a finalized statement shows neither button nor
sentence. No new component, colour or token.

Synthetic Jahresabrechnung 2025 of a WEG with two owners, twelve Hausgeld payments of 600,00 € booked, finalized and corrected; „Before“
is the rule of `main` (database at revision 0224), „After“ this change (0225), taken on the test database; the page scrolls inside the app
shell, so the captures show its top.

| View | 1280 px | 360 px |
|---|---|---|
| Before, correction draft (calculated): the refusal sentence | [View](docs/assets/design/weg-correction-draft-delete/before-draft-1280.png) | [View](docs/assets/design/weg-correction-draft-delete/before-draft-360.png) |
| After, the same draft: „Entwurf löschen“ | [View](docs/assets/design/weg-correction-draft-delete/after-draft-1280.png) | [View](docs/assets/design/weg-correction-draft-delete/after-draft-360.png) |
| After the deletion: the corrected statement with the notice | [View](docs/assets/design/weg-correction-draft-delete/after-original-1280.png) | [View](docs/assets/design/weg-correction-draft-delete/after-original-360.png) |

The sentence of a correction draft with entries of its own (#1178): synthetic correction draft of a Jahresabrechnung 2025 with an
Entnahmekorrektur of 100,00 €, a Sonstige Korrektur of -50,00 € and one of 30,00 € on the Kostenbeleg „Dachrinne“; „Before“ is the
sentence of `main`, „After“ this change, taken on the test database by the `@browser` scenario of
`features/weg_finalize_prior_correction_draft.feature` (`VERWALINO_CAPTURE_DESIGN=1`), which also takes the three entries back with the
button the sentence names.

| View | 1280 px | 360 px |
|---|---|---|
| Before: the sentence names „Stornieren“ | [View](docs/assets/design/weg-correction-draft-sentence/before-sentence-1280.png) | [View](docs/assets/design/weg-correction-draft-sentence/before-sentence-360.png) |
| After: the sentence names „Korrektur zurücknehmen“ | [View](docs/assets/design/weg-correction-draft-sentence/after-sentence-1280.png) | [View](docs/assets/design/weg-correction-draft-sentence/after-sentence-360.png) |
| After: the Rücklagenbuch of that draft, the button on each of the three entries | [View](docs/assets/design/weg-correction-draft-sentence/after-ledger-1280.png) | [View](docs/assets/design/weg-correction-draft-sentence/after-ledger-360.png) |

### WEG annual statement and Vermögensbericht: finalizing waits for the correction draft of the year before (#1117)

„Finalisieren“ of a Jahresabrechnung and of a Vermögensbericht is refused while the year before has a correction draft, so the
refusal is new copy on the two existing error surfaces and nothing else changes on the pages: the „Fehler:“ block under the
heading of the statement page (`WegSettlementDetailPage`) and of the Vermögensbericht page (`AssetReportDetailPage`), which show
the server's German text unchanged and complete. „Diese Abrechnung kann erst finalisiert werden, wenn der Korrekturentwurf der
Abrechnung 01.01.2025 bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diese Abrechnung schon jetzt.“ names
the earlier year with its dates as `TT.MM.JJJJ`; the Vermögensbericht reads „Dieser Vermögensbericht kann erst finalisiert
werden, … Berechnen können Sie diesen Vermögensbericht schon jetzt.“, and „des Vermögensberichts“ replaces „der Abrechnung“
where the year before is a Vermögensbericht. The one addition is the link „Korrekturentwurf öffnen“ (`CorrectionDraftLink`:
the existing `link` class, a paragraph of its own at the end of the block with a top margin of 0.5 rem, no colour, icon or button).
It opens the draft on its own page, `/weg-abrechnungen/:id` for a Jahresabrechnung or `/vermoegensberichte/:id` for a
Vermögensbericht; the refusal names the draft only by its id, so the page reads the draft once to tell which. A draft that
cannot be read leaves the text without a link. The link belongs to the message that raised it: when another message replaces
it („Berechnen“ refused for another reason, a new attempt) the link goes with it. „Berechnen“ keeps working meanwhile and shows
the opening balance of the year that stands in the Rücklagenbuch card.

| Screen (synthetic records on the test database) | 1280 px | 360 px |
| --- | --- | --- |
| Jahresabrechnung 2026 after „Finalisieren“ while 2025 has a correction draft (before: finalized with the opening balance of the old figures) | [before](docs/assets/design/finalize-previous-correction-draft/statement-refused-before-1280.png) · [after](docs/assets/design/finalize-previous-correction-draft/statement-refused-after-1280.png) | [before](docs/assets/design/finalize-previous-correction-draft/statement-refused-before-360.png) · [after](docs/assets/design/finalize-previous-correction-draft/statement-refused-after-360.png) |
| Vermögensbericht 2026 after „Finalisieren“ while 2025 has a correction draft | [before](docs/assets/design/finalize-previous-correction-draft/report-refused-before-1280.png) · [after](docs/assets/design/finalize-previous-correction-draft/report-refused-after-1280.png) | [before](docs/assets/design/finalize-previous-correction-draft/report-refused-before-360.png) · [after](docs/assets/design/finalize-previous-correction-draft/report-refused-after-360.png) |

### Vermögensbericht: finalizing waits for the correction draft of its own period (#1139)

„Finalisieren“ of a Vermögensbericht is also refused while the Jahresabrechnung of its own period, whose ledger it copies, has a
correction draft. Nothing new is drawn: the refusal uses the „Fehler:“ block and the link „Korrekturentwurf öffnen“ of
`AssetReportDetailPage` described above (`CorrectionDraftLink`), and only the server's German text differs. It is the sentence of
the year before and names the period of the Jahresabrechnung: „Dieser Vermögensbericht kann erst finalisiert werden, wenn der
Korrekturentwurf der Abrechnung 01.01.2025 bis 31.12.2025 finalisiert oder gelöscht ist. Berechnen können Sie diesen Vermögensbericht
schon jetzt.“ The link opens the draft, here a Jahresabrechnung (`/weg-abrechnungen/:id`). The page recognizes both refusals by
their codes (`weg_previous_year_correction_draft`, `weg_period_correction_draft`; `lib/correctionDraft.ts`) and treats them alike.
„Berechnen“ keeps working and shows the reserve of the statement that stands in the Rücklagenbuch card; once the correction is
finalized the same page shows the corrected closing balance.

| Screen (synthetic records on the test database) | 1280 px | 360 px |
| --- | --- | --- |
| Vermögensbericht 2025 after „Finalisieren“ while the Jahresabrechnung 2025 has a correction draft (before: finalized with the old reserve) | [before](docs/assets/design/finalize-period-correction-draft/report-refused-before-1280.png) · [after](docs/assets/design/finalize-period-correction-draft/report-refused-after-1280.png) | [before](docs/assets/design/finalize-period-correction-draft/report-refused-before-360.png) · [after](docs/assets/design/finalize-period-correction-draft/report-refused-after-360.png) |

### WEG annual statement: the reserve ledger from the payment record (#1120)

From engine `m4.19.0` the Rücklagenbuch of a statement is computed from its payment record, so a Storno or a late booking is
booked once where the record puts it and no longer moves money between closed years. `ReserveLedgerPanel` (the card of a
Jahresabrechnung and of a Vermögensbericht) shows three more kinds of row and one more line, with no new component, column,
colour or token:

- A row with `correction` `PINNED`, `COUNTER` or `KEPT` shows its `reason` as its label in the cell „Art / Beleg“, in place of
  „Nachträgliche Buchungen zum abgeschlossenen Jahr · Gebuchte Zuführung“, and does not repeat it below; the owner name stays
  below as for every row. The pinned row is what comes back into the reserve (or leaves it) for an entry pinned to a payment,
  dated the last day of the period: „Rücklagenanteil zurückgenommen (Zahlung vom TT.MM.JJJJ)“, the date being the value date of
  the payment that was reversed. The counter-entry of an older late booking: „Gegenbuchung der nachträglichen Rücklagenbuchung der
  Abrechnung {Zeitraum}“, with `{Zeitraum}` as „01.01.2025 bis 31.12.2025“. The row of an older late booking that a correction
  keeps: „Rücklagenanteil bereits im Hausgeld-Soll enthalten“. Every other row, the split row of the record among them, keeps its
  kind label and shows its reason below as before.
- The line „Anpassung aus Korrekturen früherer Abrechnungen“ stands in the summary list directly after „Anfangsbestand“ with the
  amount of `opening_corrections`, the part of the opening that comes from corrections of earlier statements made after the year
  before was finalized. „Anfangsbestand“ already contains it: the line says how much of it. It is not shown when the amount is
  0,00 € or absent (a statement of an earlier engine, a ledger without such a correction).
- The page of a Vermögensbericht („Vermögensaufstellung“) and its PDF show under „Anfangsbestand“ the note of the line
  „Erhaltungsruecklage Anfangsbestand“ in the words of the statement (the muted italic note every line has): „Anfangsbestand laut
  Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €“, the amount with its sign; without an adjustment
  the note stays „Anfangsbestand laut Rücklagenbuch“.
- A statement or Vermögensbericht whose reserve would rest on an opening typed in by the first program version (v0.1.x) that is
  not the closing of the year before shows the refusal of R3 with no new copy: „Die Abrechnung 01.01.2026 bis 31.12.2026 wurde mit
  einer älteren Programmversion finalisiert. Diese Abrechnung lässt sich darauf nicht sicher aufbauen, weil ihr Anfangsbestand nicht
  zum Endbestand des Vorjahres passt. Bitte legen Sie für die Abrechnung 01.01.2026 bis 31.12.2026 einen Korrekturentwurf an,
  finalisieren Sie ihn und berechnen Sie diese Abrechnung danach erneut.“ (in the Rücklagenbuch and on „Berechnen“ and
  „Finalisieren“, as every refusal of this code). Such data cannot be made on this version, so there is no capture of it.
- The page of the statement says in its source note under the balance block what the paid Hausgeld counts. A statement of engine
  `m4.19.0` or later reads „Quelle: Soll aus dem verknüpften Wirtschaftsplan; gezahlt aus gebuchten Hausgeldzahlungen dieses
  Eigentümers und Objekts mit Wertstellung im Abrechnungszeitraum, einschließlich Erstattungen. Eine Zahlung, die erst nach dem
  Abschluss ihres Jahres gebucht wurde, zählt einmal in der ersten noch nicht finalisierten Abrechnung; der Storno einer bereits
  abgerechneten Zahlung zählt in der Abrechnung des Jahres, in dem er gebucht wurde.“; the sentences about the payment of the
  year before (`payment_transition`), „Offene oder ungebuchte Zahlungen zählen nicht.“ and the owner change follow unchanged.
  An older statement keeps its sentence („… gezahlt aus gebuchten, nicht stornierten Hausgeldzahlungen …“).

At 360 px the card fits without sideways scrolling and the long reasons wrap in their cell. The captures use synthetic data on the
test database (one owner holds the whole WEG, Hausgeld-Soll 12.000,00 € a year, no reserve part in the plan). First check, the
Jahresabrechnung 2026: in 2025 the owner paid 11.000,00 € Hausgeld and a Rücklagenanteil of 1.000,00 € (2025 finalized, closing
0,00 €); the Rücklagenanteil is reversed on 10.02.2026 and 12.000,00 € Hausgeld are paid in 2026. Before, the +1.000,00 €
stood in the closed year (a row dated 31.12.2025 under the label of a late booking with the reason below it); after, the ledger
lists the Storno with -1.000,00 € and, dated 31.12.2026, the row „Rücklagenanteil zurückgenommen (Zahlung vom 20.11.2025)“ with
+1.000,00 €, and closes at 0,00 € as before. Second check, the Jahresabrechnung 2027: 2025 and
2026 finalized (closing 0,00 € each), then the Wirtschaftsplan 2025 corrected to a Soll of 11.500,00 € and the corrected statement
finalized (paid 11.500,00 €, closing 500,00 €); before, 2027 opens and closes at 0,00 € and the difference is nowhere named; after, it opens at
500,00 € with the line „Anpassung aus Korrekturen früherer Abrechnungen“ of 500,00 € and closes at 500,00 €, while 2026 keeps its
closing of 0,00 €. The counter-entry and the kept row need statements finalized by older program versions and are covered by the
guard rows of `backend/tests/test_weg_record_rows.py`, not by a capture.

| Screen (synthetic records on the test database) | 1280 px | 360 px |
| --- | --- | --- |
| Jahresabrechnung 2026, Rücklagenbuch after a Rücklagenanteil reversed after its year | [before](docs/assets/design/weg-reserve-ledger-record/before-2026-ledger-1280.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2026-ledger-1280.png) | [before](docs/assets/design/weg-reserve-ledger-record/before-2026-ledger-360.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2026-ledger-360.png) |
| Jahresabrechnung 2026, „Hausgeld-Abgleich“ with the source note of the paid Hausgeld | [before](docs/assets/design/weg-reserve-ledger-record/before-2026-paid-1280.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2026-paid-1280.png) | [before](docs/assets/design/weg-reserve-ledger-record/before-2026-paid-360.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2026-paid-360.png) |
| Jahresabrechnung 2027, Rücklagenbuch after a correction of 2025 made after 2026 was finalized | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-ledger-1280.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-ledger-1280.png) | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-ledger-360.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-ledger-360.png) |
| Jahresabrechnung 2027, „Hausgeld-Abgleich“ with the same source note | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-paid-1280.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-paid-1280.png) | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-paid-360.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-paid-360.png) |
| Vermögensbericht 2027 without Jahresabrechnung, „Vermögensaufstellung“ after the same correction of 2025 | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-asset-report-1280.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-asset-report-1280.png) | [before](docs/assets/design/weg-reserve-ledger-record/before-2027-asset-report-360.png) · [after](docs/assets/design/weg-reserve-ledger-record/after-2027-asset-report-360.png) |

### WEG annual statement: the credits a Storno took back (#1121)

From engine `m4.19.0` the statement of the year in which a Storno was booked says which credit it took back and which statement
had credited it. The owner's „Hausgeld-Abgleich“ section shows, after the source note („Quelle: …“) and before the special levy
note, one paragraph and one list of the existing paragraph and list styles: „Zurückgenommene Gutschriften: Eine Zahlung, die eine
abgeschlossene Abrechnung gutgeschrieben hat und die danach storniert wurde, mindert die Abrechnung des Zeitraums, in dem das Storno
gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.“ and per credit taken back one line:
„Hausgeld, Zahlung vom 01.12.2025: gutgeschrieben in der Abrechnung 01.01.2025 bis 31.12.2025, storniert am 10.02.2026,
zurückgenommen 600,00 €“. The type is „Hausgeld“, „Rücklagenanteil“ or „Sonderumlage“; the date is the value date of the payment
that was reversed; the periods are those of the statements that credited it (one: „in der Abrechnung A“, several:
„in den Abrechnungen A und B“ or „A, B und C“, in period order, and no clause where none can be read); „storniert am“ is the
Berlin day of the Storno; the amount is what the Storno took back (what the credited year took of a Rücklagenanteil, the levy of a
Sonderumlage), always shown without a minus sign. Only the take-back of a credit has a line here: the Storno of a refund gives back what
the refund charged the owner, so it shows no line of this paragraph (it has its own, see the refunds below; the „Hausgeld gezahlt“ figure
includes it as before). The
figures of the balance block are the ones the existing rows show: the take-back is part of „Hausgeld gezahlt“ (or „Sonderumlage
gezahlt“). The paragraph and the list are shown only for an owner who has a take-back that names the statement that credited it, so
a statement finalized by an earlier engine looks as it did. The PDF carries the same paragraph and list in the same place, with the
amount as „600,00 EUR“. No new component, row or colour: the lines wrap inside the section and need no horizontal scrolling at 360 px. The captures use synthetic data on the test database: Anna Berg with a
Hausgeld-Soll of 7.200,00 € in both years, twelve payments of 600,00 € for the last year (finalized), 1.200,00 € received at the
start of this year and the December payment returned by a Storno of this year. Before: „Hausgeld gezahlt“ 600,00 € and no paragraph
(the credit of 7.200,00 € of the last year stays, and nothing says which payment was taken back); after: 600,00 €, the paragraph and
the line of the December payment.

| WEG: the statement names the credit a Storno took back | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-storno-takeback/before-1280.png) | [view](docs/assets/design/weg-storno-takeback/before-360.png) |
| After | [view](docs/assets/design/weg-storno-takeback/after-1280.png) | [view](docs/assets/design/weg-storno-takeback/after-360.png) |

### WEG annual statement: the payments credited for a closed year (#1122)

From engine `m4.19.0` the statement that credits a payment, or the part of a payment, that the finalized statement of its year does not
contain (booked after that statement was finalized, left to a later year by its engine, or held by it only in part) says so. The owner's
„Hausgeld-Abgleich“ section shows, after the source note („Quelle: …“) and the credits taken back of #1121 (when there are any), and
before the special levy note, one paragraph and one list of the existing paragraph and list styles: „Nachträglich gebuchte Zahlungen:
Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal in dieser Abrechnung;
die abgeschlossene Abrechnung bleibt unverändert.“ (one sentence that states only what the key means, that what the closed statement does
not contain counts once in this one, and so holds for every line: it says nothing of when the payment was booked, because an older statement
can leave a payment that was booked before its finalization to a later year, such as a prepayment of 20.12.2025 for January, and nothing
of how much of the payment the closed statement holds, because an assigned-month statement counts the months of a payment that lie in its
period) and per payment one line: „Hausgeld, Zahlung vom 20.11.2025 (Abrechnung 01.01.2025 bis
31.12.2025 bereits abgeschlossen): 600,00 €“. The type is „Hausgeld“, „Rücklagenanteil“ or „Sonderumlage“; the date is the value date of
the payment; the period in brackets is that of the statement that closed the year, never of one of its corrections, and the brackets
are left out where that statement cannot be read; the amount is what this statement counts of the payment, always positive, and never
the amount of the whole payment where the closed statement holds a part of it: a payment of 1.200,00 € assigned to the whole short year
01.01. to 30.06.2025 is held by that statement for 600,00 € (6 of 12 months), so the next statement shows „Hausgeld, Zahlung vom
15.06.2025 (Abrechnung 01.01.2025 bis 30.06.2025 bereits abgeschlossen): 600,00 €“ and the two statements count the payment once; for a
Rücklagenanteil it is all that the statement counts of it, also where the Hausgeld Soll leaves nothing for it to cover. A refund booked late counts
negative and is a line of the same list (see the refunds below); a payment that is booked late and reversed before the statement is finalized has none. The paragraph and the
list are shown only for an owner who has such a payment that names the statement that closed its year, so a statement finalized by
an earlier engine looks as it did. The PDF carries the same paragraph and list in the same place, with the amount as „600,00 EUR“. No
new component, row or colour: the lines wrap inside the section and need no horizontal scrolling at 360 px. The captures use
synthetic data on the test database: Anna Berg with a Hausgeld-Soll of 7.200,00 € in both years, eleven payments of 600,00 € for last
year (November missing, finalized), 1.200,00 € received at the start of this year and the November payment of last year booked after
that. Before: „Hausgeld gezahlt“ 1.800,00 € and no paragraph (the 600,00 € of November counts and nothing says that it belongs to the
year that was already closed); after: 1.800,00 €, the paragraph and the line of the November payment.

| WEG: the statement names the payment credited for a closed year | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-late-booking/before-1280.png) | [view](docs/assets/design/weg-late-booking/before-360.png) |
| After | [view](docs/assets/design/weg-late-booking/after-1280.png) | [view](docs/assets/design/weg-late-booking/after-360.png) |

### WEG annual statement: the refunds that touch a finalized year (#1260)

From engine `m4.19.0` the statement that counts a refund (an outgoing payment) that touches a year that was already finalized names it,
in two cases, with the texts the owner decided on #651. The counting is the one it was (a refund counts once, in the first statement
that is not finalized); only the naming is new, and no component, row or colour is: the lines wrap inside the owner's „Hausgeld-Abgleich“
section and need no horizontal scrolling at 360 px.

1. A refund booked after its year was finalized is one more line of the list under „Nachträglich gebuchte Zahlungen“ (above), in the
   pattern of a late credit, with „Rückzahlung“ in place of „Zahlung“ and the amount unsigned, because the word carries the direction (#1401;
   the PDF keeps „−100,00 EUR“): „Hausgeld, Rückzahlung vom 20.12.2025 (Abrechnung 01.01.2025 bis 31.12.2025 bereits abgeschlossen):
   100,00 €“. The type is „Hausgeld“, „Rücklagenanteil“ or „Sonderumlage“; the date is the value date of the refund; the amount is
   what this statement counts of it. The paragraph above the lines is the one of the late credits, unchanged.
2. A refund that a finalized year charged and that is reversed later is given back by the statement of the year of the Storno, which
   shows, after the credits taken back („Zurückgenommene Gutschriften“) and before „Nachträglich gebuchte Zahlungen“, its own paragraph
   and list of the existing paragraph and list styles: „Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene
   Abrechnung belastet hat und die danach storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde
   (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.“ and per refund one line: „Hausgeld, Rückzahlung vom 10.11.2026,
   storniert am 14.02.2027, wieder gutgeschrieben 100,00 €“. The date is the value date of the refund, „storniert am“ the Berlin day of
   the Storno, the amount what the Storno gives back, shown without a sign (the sentence of the paragraph is the mirror of the one of the
   credits taken back and was not part of the decision).

Both are shown only for an owner who has such a refund whose entry names it in the frozen record, so a statement finalized before the
keys, an owner without such a refund and a refund that nets with its Storno in the statement look as they did. The PDF carries the same
paragraphs and lines in the same places, with the amounts as „−100,00 EUR“ and „100,00 EUR“. The captures use synthetic data on the test
database: Anna Berg with a Hausgeld-Soll of 7.200,00 € in both years, twelve payments of 600,00 € for last year and a refund of 120,00 €
(10 November of last year), finalized (7.080,00 €); 1.200,00 € received at the start of this year; the refund of 120,00 € reversed
this year; and a refund of 100,00 € dated 20 December of last year booked after the finalization. Before: „Hausgeld gezahlt“ 1.220,00 € and
neither paragraph nor line (the 120,00 € given back and the 100,00 € refunded are in the figure and nothing names them); after:
1.220,00 €, the paragraph „Zurückgenommene Rückzahlungen“ with its line and the line of the late refund.

| WEG: the statement names the refunds that touch a finalized year | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-refund-lines/before-1280.png) | [view](docs/assets/design/weg-refund-lines/before-360.png) |
| After | [view](docs/assets/design/weg-refund-lines/after-1280.png) | [view](docs/assets/design/weg-refund-lines/after-360.png) |

### WEG annual statement: special levy (#405)

When the frozen result carries levy figures for an owner, the balance block gains three rows of
the same definition list between “Rückstand / Guthaben aus Hausgeld” and the bold “Zahlbetrag”:
“Sonderumlage-Soll”, “Sonderumlage gezahlt” and “Rückstand / Guthaben aus Sonderumlage”. They
wrap above the amount at 360 px like the Hausgeld rows and need no new component or colour. One
paragraph after the source note explains the levy Soll (levies due in the period, shared out
on the due date), the booked Sonderzahlungen and that the Zahlbetrag includes the levy balance.
The PDF balance table carries the same three rows and paragraph. An owner without levy figures and
every legacy statement keep the block unchanged. The captures use synthetic data on the test
database: plan 7.000,00 €, costs 12.000,00 € including a 5.000,00 € roof repair, levy 5.000,00 €
due 01.03.2026 (Anna 3.000,00 €, Berta 2.000,00 €), Hausgeld and levy paid in full. Before: the
owners paid the repair twice (Abrechnungsspitze 3.000,00 € and 2.000,00 €).

| WEG special levy | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/weg-special-levy/before-1280.png) | [view](docs/assets/design/weg-special-levy/before-360.png) |
| After | [view](docs/assets/design/weg-special-levy/after-1280.png) | [view](docs/assets/design/weg-special-levy/after-360.png) |


Dated document recipients (#207): the economic-plan and asset-report detail pages
show a “Dokumentempfänger” card after computation. Each entry identifies the unit,
frozen owner name and “Eigentümer am DD.MM.YYYY”. The plan uses its period start;
the report uses its period end. Concurrent co-owners remain separate entries.
The existing multi-copy PDF download starts each recipient's copy on a new page.
The card wraps long names at 360 px. Legacy final snapshots without recipients
retain their existing display.

| Document | Before desktop | Before 360 px | After desktop | After 360 px |
| --- | --- | --- | --- | --- |
| Plan | [view](docs/assets/design/dated-owner-documents/plan-before-1280.png) | [view](docs/assets/design/dated-owner-documents/plan-before-360.png) | [view](docs/assets/design/dated-owner-documents/plan-after-1280.png) | [view](docs/assets/design/dated-owner-documents/plan-after-360.png) |
| Asset report | [view](docs/assets/design/dated-owner-documents/report-before-1280.png) | [view](docs/assets/design/dated-owner-documents/report-before-360.png) | [view](docs/assets/design/dated-owner-documents/report-after-1280.png) | [view](docs/assets/design/dated-owner-documents/report-after-360.png) |

PDF output: [unit 2 plan](docs/assets/design/dated-owner-documents/plan-pdf.png),
[unit 2 asset report](docs/assets/design/dated-owner-documents/report-pdf.png).
All examples use synthetic data on the disposable test database.
Annual income correction (#169), synthetic journey 5 receipts through 31 October 2026:

| View | Before | After |
| --- | --- | --- |
| Desktop | [Income with deposit](docs/assets/design/reports-income-before-1280.png) | [Income excluding deposit](docs/assets/design/reports-income-1280.png) |
| 360 px | [Income with deposit](docs/assets/design/reports-income-before-360.png) | [Income excluding deposit](docs/assets/design/reports-income-360.png) |


### Dated household editor

Unit details include a “Personen im Haushalt” card with saved German dates and
singular/plural counts (“2 Personen ab 01.01.2026”, “Leerstand: 1 Person ab
01.01.2026”). “Haushalt bearbeiten” opens separate dated Belegung and Leerstand
rows. “Belegung hinzufügen” starts with an empty count; “Leerstand hinzufügen”
offers 1 as an editable suggestion. Only “Haushalt speichern” persists the whole
list; removing all rows saves an empty history. A paragraph explains both
independent validity streams and the owner's vacancy share. Readonly members see
saved rows. Loading, read errors with retry, retained inputs after save failures,
and a confirmed save status use the existing card/form/button/error patterns.
Rows and action buttons wrap at 360 px.

Draft statement inputs link to “Haushalt für Einheit … bearbeiten” and explain
that saved person-days are used. New position notes show the unit's person-days
and the building-wide denominator. Frozen older statement output is unchanged.
The following captures use only synthetic records through the locked local
browser harness (API :18000, Vite :13000).

| Household history | Desktop | 360 px |
|---|---|---|
| Before | [Desktop](docs/assets/design/persons-household-before-1280.png) | [Phone](docs/assets/design/persons-household-before-360.png) |
| After | [Desktop](docs/assets/design/persons-household-after-1280.png) | [Phone](docs/assets/design/persons-household-after-360.png) |

| Persons statement | Desktop | 360 px |
|---|---|---|
| Before | [Desktop](docs/assets/design/persons-statement-before-1280.png) | [Phone](docs/assets/design/persons-statement-before-360.png) |
| After | [Desktop](docs/assets/design/persons-statement-after-1280.png) | [Phone](docs/assets/design/persons-statement-after-360.png) |


### Frozen vacancy attribution

A computed/finalized tenant statement with saved vacancy person-days shows a
“Leerstand – Eigentümeranteile” card. A short paragraph identifies the saved
calculation and the owner's share. Each list item shows the frozen unit and cost
label, German-formatted person-days/days, and the owner amount in euros. The list
wraps at 360 px; no unrelated cost-table layout changes. The statement's current
accounting-scope unit set limits the rows. The card uses stored results without
showing owner identities or rereading household values. Snapshots without saved
person-day attribution and existing PDFs retain their old rendering.

| Vacancy attribution | Desktop | 360 px |
|---|---|---|
| Before | [Desktop](docs/assets/design/persons-vacancy-before-1280.png) | [Phone](docs/assets/design/persons-vacancy-before-360.png) |
| After | [Desktop](docs/assets/design/persons-vacancy-after-1280.png) | [Phone](docs/assets/design/persons-vacancy-after-360.png) |

### Resolution register dates

The Beschluss-Sammlung table shows “Datum der Versammlung” first and “Eingetragen am”
second, both as `DD.MM.YYYY`. The meeting date is the immutable copy made when the
resolution is registered; the entry date remains visible independently. Existing
horizontal table scrolling applies at 360 px; no editor is offered for either date.
The matching new PDF extract uses the same labels and order, followed by the place
and wording. Before/after images below use synthetic records on the shared test
stack. The live entry uses the real registration day, not the fixed historic
01.11.2026 value used in deterministic migration and PDF tests.

| Register dates | Desktop | 360 px |
| --- | --- | --- |
| Before | [Desktop](docs/assets/design/register-dates-before-1280.png) | [Phone](docs/assets/design/register-dates-before-360.png) |
| After | [Desktop](docs/assets/design/register-dates-after-1280.png) | [Phone](docs/assets/design/register-dates-after-360.png) |


### Special-levy resolution reference

The Sonderumlagen creation card adds the required “Beschluss *” selector. Choices
are recorded adopted resolutions of the selected property, labelled with German
meeting date, TOP and wording. Source loading failures remain visible and can be
retried; changing the property clears the selection. Existing amount/date inputs
remain intact after a refused save.
Clicking “Sonderumlage anlegen” without a selection keeps the native required
constraint and displays “Eine Sonderumlage braucht einen Beschluss.” in the
page's alert instead of the browser's default validation bubble. No request is sent.

Unlinked historical levy cards show “ohne Beschlussbezug”. A writer who selects
the same prepare scope can use “Beschluss einmalig zuordnen” and “Beschluss
zuordnen”. The hint explains that the reference is permanent and the amount,
due date and shares remain unchanged. After confirmation, the form becomes the
resolution link, for example “15.05.2026 · TOP 3”. The allocation table stacks inside its card on phones.

In the Beschluss-Sammlung, disclosed levy links sit beneath the wording, for
example “Sonderumlage 1.200,00 €, fällig 01.07.2026”. They open the levy card in its
explicit read scope. The register table stacks at 360 px. Register access alone grants no financial disclosure.

| Resolution levy | Desktop | 360 px |
| --- | --- | --- |
| Levy before | [Desktop](docs/assets/design/levy-page-before-1280.png) | [Phone](docs/assets/design/levy-page-before-360.png) |
| Levy after | [Desktop](docs/assets/design/levy-page-after-1280.png) | [Phone](docs/assets/design/levy-page-after-360.png) |
| Missing resolution before | [Desktop](docs/assets/design/levy-missing-resolution-before-1280.png) | [Phone](docs/assets/design/levy-missing-resolution-before-360.png) |
| Missing resolution after | [Desktop](docs/assets/design/levy-missing-reference-after-1280.png) | [Phone](docs/assets/design/levy-missing-reference-after-360.png) |
| Register before | [Desktop](docs/assets/design/levy-register-before-1280.png) | [Phone](docs/assets/design/levy-register-before-360.png) |
| Register after | [Desktop](docs/assets/design/levy-register-after-1280.png) | [Phone](docs/assets/design/levy-register-after-360.png) |

### Special-levy save feedback (#763)

The Sonderumlagen page has two Abrechnungskreis selects. The one in the filter card above the list
keeps the label “Abrechnungskreis” (read scope); the one in the creation form is labelled
“Abrechnungskreis der Sonderumlage” (prepare scope). `AccountingScopeSelector` takes an optional
`label` for this, every other page keeps “Abrechnungskreis”. “Bitte WEG-Objekt und Abrechnungskreis
wählen.” below the form is the hint of the filter.

“Sonderumlage anlegen” is enabled while the form has no Abrechnungskreis. Pressing it then “Bitte den Abrechnungskreis der Sonderumlage wählen.” as an error `Notice`
directly under that select, sends no request and keeps the inputs. The alert goes away when an
Abrechnungskreis is chosen or the property changes.

A save that the server confirms shows “Sonderumlage gespeichert.” (a success `Notice` with `confirmation` and
„Schließen“ at the end of the create form), lists the new levy and empties “Betrag (EUR) *”; the resolution and the due date stay. A
refused save shows no confirmation and keeps all inputs. The confirmation disappears when a form field
changes, when the next save or “Beschluss zuordnen” starts and when the property changes.

| Save feedback | Desktop | 360 px |
| --- | --- | --- |
| Saved, before | [Desktop](docs/assets/design/levy-saved-before-1280.png) | [Phone](docs/assets/design/levy-saved-before-360.png) |
| Saved, after | [Desktop](docs/assets/design/levy-saved-after-1280.png) | [Phone](docs/assets/design/levy-saved-after-360.png) |
| Missing Abrechnungskreis | [Desktop](docs/assets/design/levy-missing-scope-after-1280.png) | [Phone](docs/assets/design/levy-missing-scope-after-360.png) |


### Bank account form: the IBAN of a Laufendes Konto (#618)

In „Neues Bankkonto anlegen“ the caption of the IBAN field reads „IBAN *“ while the Kontotyp is
„Laufendes Konto“ (the default) and „IBAN“ for „Rücklage“ and „Kaution“. The field carries no native
`required`: an empty field is sent as `null`, and the API's refusal (422 with `detail.field: "iban"`,
„Ein laufendes Konto braucht eine IBAN.“) is shown in the form itself, so the text is the same in every
browser language. The message is a `role="alert"` paragraph (`error-text`) directly under the field, wired
to it with `aria-describedby` and `aria-invalid="true"`; it disappears when the IBAN is edited. All other
entries stay in the open form and no page-level alert appears. A refusal of an IBAN made of spaces only
(„Die IBAN darf nicht leer sein. Lassen Sie das Feld frei, wenn das Konto keine IBAN hat.“) is shown the
same way, and in the „Bankkonto bearbeiten“ dialog as its alert. The captures use synthetic data on the
test database: a rental property, the type „Laufendes Konto“, Bezeichnung „Girokonto Mietobjekt“, Bank
„Commerzbank“ and the IBAN left empty. Before: the account is saved and the list shows „-“ in the IBAN
column; after: the form stays open and the refusal sits under „IBAN *“. No new component or colour; the
message wraps inside the field's grid cell at 360 px.

| Bank account IBAN | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/bank-account-iban/before-1280.png) | [view](docs/assets/design/bank-account-iban/before-360.png) |
| After | [view](docs/assets/design/bank-account-iban/after-1280.png) | [view](docs/assets/design/bank-account-iban/after-360.png) |

The same sentence answers the „Bankkonto bearbeiten“ dialog when its IBAN is emptied on a Laufendes Konto
(#1311): `PATCH /api/bank-accounts/{id}` applies the rule of create, the dialog stays open as it is (the
generic `.error-text` `role="alert"` line above „Änderungen speichern“, no field-level wiring in this shared
dialog), the emptied IBAN field and the other entries stay as typed, and the list keeps the stored IBAN until a
save succeeds. No frontend code changed: the dialog already showed the message of a refused save. Synthetic
account „Girokonto Mietobjekt“ (Laufendes Konto, IBAN DE89 3704 0044 0532 0130 00, Bank „Commerzbank“) on the test
database; the IBAN field emptied and „Änderungen speichern“ pressed. Before: the dialog closes, „Bankkonto
gespeichert.“ appears and the list shows „—“ in the IBAN column; after: the dialog stays open with the refusal and
the list shows the IBAN.

| Bank account edit, emptied IBAN | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/bank-account-iban/edit-before-1280.png) | [view](docs/assets/design/bank-account-iban/edit-before-360.png) |
| After | [view](docs/assets/design/bank-account-iban/edit-after-1280.png) | [view](docs/assets/design/bank-account-iban/edit-after-360.png) |

An IBAN that is no SEPA IBAN or has a wrong check digit is refused the same way, under the field on creation and as the
dialog's alert on edit (for example „Die Prüfziffer der IBAN ist ungültig. Bitte prüfen Sie die IBAN.“). An empty
Bezeichnung is refused with „Bitte geben Sie eine Bezeichnung ein.“ (#1401).

### Person form: PLZ, IBAN and BIC (#1401)

„Neue Person anlegen“ and „Person bearbeiten“ show a refusal of the PLZ, the IBAN or the BIC under that field, wired like
the IBAN of the bank account form (`aria-invalid`, `aria-describedby`, a `role="alert"` `error-text` paragraph); it
disappears when the field is edited, and no notice stands above the buttons. Every other refusal of the save keeps its
notice there. A person's IBAN may come from any country. The check ignores whitespace and verifies
the structure and check digits. Bank accounts still require a SEPA IBAN.

### Property form: the PLZ (#611) and deleting a planned meeting (#529)

In „Neues Objekt anlegen“ and „Objekt bearbeiten“ the PLZ must be five digits or empty. A refusal of the
API (422 with `detail.field: "zip_code"`) is shown under the PLZ field, not above the form: „PLZ ungültig: Eine
Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115.“ as a `role="alert"` paragraph (`error-text`) wired to the
input with `aria-describedby` and `aria-invalid="true"`; it disappears when the PLZ is edited, and every other entry
stays in the open form. Any other refusal of the save keeps its place above the form. The captures use synthetic data
on the test database: Name „Sonnenweg 1280“ and „Sonnenweg 360“, Straße „Sonnenweg 5“, Stadt „Teststadt“ and the
PLZ „abc“. Before: the property is saved with the PLZ „abc“ (found in the paged list by its name); after: the form stays open,
scrolled to its heading, and the refusal sits under „PLZ“. No new component or colour; the message wraps inside the field's grid cell at 360 px.

| Property PLZ | 1280 px | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/property-postal-code/before-1280.png) | [view](docs/assets/design/property-postal-code/before-360.png) |
| After | [view](docs/assets/design/property-postal-code/after-1280.png) | [view](docs/assets/design/property-postal-code/after-360.png) |

„Versammlung löschen“ on a planned meeting asks „Versammlung löschen? Nur geplante Versammlungen können gelöscht
werden.“ and, when TOPs or Beschlüsse exist, names them after that sentence („1 TOP und 2 Beschlüsse dieser Versammlung
werden mit gelöscht.“, „1 TOP … wird mit gelöscht.“ for a single one, „Beschluss“/„Beschlüsse“ and „TOP“/„TOPs“ by
count) in the app dialog. If the meeting was held or a Beschluss is in the Beschluss-Sammlung,
the page displays the API's German refusal in an error notice. The dialog text is asserted
in `MeetingDetailPage.test.tsx` and in the
browser scenarios of `features/meeting_deletion.feature`, which also take the captures below with synthetic data on the
test database (Gartenstraße 5, a planned meeting on 20.11.2027 with the TOP „Genehmigung der Jahresabrechnung“, or with
the Beschluss „Die Jahresabrechnung wird genehmigt.“ already entered into the Beschluss-Sammlung). Before: the
deletion answered „Internal Server Error (Request-ID: …)“ in the red box; after: the meeting list without the deleted
meeting (the meeting of the other scenario, which stays, is still listed), or the German reason in the red box.

| Meeting deletion | 1280 px | 360 px |
| --- | --- | --- |
| With a TOP, before | [view](docs/assets/design/meeting-deletion/deleted-before-1280.png) | [view](docs/assets/design/meeting-deletion/deleted-before-360.png) |
| With a TOP, after | [view](docs/assets/design/meeting-deletion/deleted-after-1280.png) | [view](docs/assets/design/meeting-deletion/deleted-after-360.png) |
| With a registered Beschluss, before | [view](docs/assets/design/meeting-deletion/refused-before-1280.png) | [view](docs/assets/design/meeting-deletion/refused-before-360.png) |
| With a registered Beschluss, after | [view](docs/assets/design/meeting-deletion/refused-after-1280.png) | [view](docs/assets/design/meeting-deletion/refused-after-360.png) |

### Bank accounts without an Abrechnungskreis (#671)

The Bankkonten table has a column “Abrechnungskreis”: the scope's label, or the badge
“Nicht zugeordnet” (`badge--review`) for an account saved without one, ended accounts included.
Administrators see “Abrechnungskreis zuordnen” in the row's actions; clerks see the badge only. The
button opens a `ui/dialog.tsx` dialog with the account's label in its description, the permanence
note (the assignment is recorded with the reason, cannot be changed, leaves booked payments and
settlements unchanged and limits the account to team members with read rights for the scope), the
`AccountingScopeSelector` (prepare capability, the account's property, scope type from the account
type as in the creation form), a hint to “Teamrechte” for a missing scope, the required field
“Begründung *” and “Zuordnung speichern” / “Abbrechen”. A refusal stays in the dialog as an alert in
German, chosen by status code, and keeps the inputs. After success the list reloads and says
“Abrechnungskreis zugeordnet.”

The checkbox “Nur Konten ohne Abrechnungskreis” filters the loaded list (URL parameter
`ohne_abrechnungskreis=1`); the overview counter “Konten ohne Abrechnungskreis” on Berechtigungen
and Bestand prüfen is a link to that filter while the count is above zero. With the filter on and
every account classified the page says “Alle Bankkonten haben einen Abrechnungskreis.”

A refused calculation names the account in one alert: when the Sonderumlagen page's list and its
creation fail with the same error code (`SCOPE_ACCOUNT_UNCLASSIFIED`), only the latest message is shown,
even if it names another account than the earlier one. Failures with different causes stay separate.
The account label in the dialog description wraps at any character (a 255-character name does not widen
the dialog at 360 px) and a dialog taller than the screen scrolls inside it.

On the statement draft (`/abrechnungen/:id`) the buttons “Berechnen”, “Vorschau” and “Finalisieren” sit in a
`role="group"` named “Abrechnung bearbeiten”, and every refusal of an action appears in a `role="alert"` card
inside that group, directly above the buttons: it is the sentence the server sent (for an unclassified account
the one above), so a click on “Finalisieren” never fails off screen. When the meter basis cannot be loaded the
three buttons are disabled and a second alert in the group says “Berechnen, Vorschau und Finalisieren sind
gesperrt, solange die Zählerbasis nicht geladen ist.” followed by the server's reason and “Zählerbasis erneut
laden”, whether or not “Strukturierte Eingaben” is open. Both alerts are one card wide at 360 px.
The button “Strukturierte Eingaben anzeigen” appears only when the draft has something to enter there (an external or a
manual amount, a meter value or a Personenzahl). “Datengrundlage speichern” of a draft without an advance payment names
the missing one and points at “Ändern”: „Die Betriebskosten-Vorauszahlung fehlt. Bitte tragen Sie den Betrag über
„Ändern“ ein, auch wenn er 0,00 ist.“ (likewise for the Heizkosten, or one sentence for both).

| Account scope | Desktop | 360 px |
| --- | --- | --- |
| List before | [Desktop](docs/assets/design/account-scope-list-before-1280.png) | [Phone](docs/assets/design/account-scope-list-before-360.png) |
| List after | [Desktop](docs/assets/design/account-scope-list-after-1280.png) | [Phone](docs/assets/design/account-scope-list-after-360.png) |
| Filtered list, table scrolled to the action | | [Phone](docs/assets/design/account-scope-list-filtered-360.png) |
| Assignment dialog | [Desktop](docs/assets/design/account-scope-dialog-after-1280.png) | [Phone](docs/assets/design/account-scope-dialog-after-360.png) |
| Dialog, 255-character label | | [Phone](docs/assets/design/account-scope-dialog-long-label-360.png) |
| Levy refusal before | [Desktop](docs/assets/design/account-scope-refusal-before-1280.png) | [Phone](docs/assets/design/account-scope-refusal-before-360.png) |
| Levy refusal after | [Desktop](docs/assets/design/account-scope-refusal-after-1280.png) | [Phone](docs/assets/design/account-scope-refusal-after-360.png) |
| Statement finalize refusal before | [Desktop](docs/assets/design/settlement-finalize-refusal-before-1280.png) | [Phone](docs/assets/design/settlement-finalize-refusal-before-360.png) |
| Statement finalize refusal after | [Desktop](docs/assets/design/settlement-finalize-refusal-after-1280.png) | [Phone](docs/assets/design/settlement-finalize-refusal-after-360.png) |
| Statement meter basis refusal before | [Desktop](docs/assets/design/settlement-meter-basis-before-1280.png) | [Phone](docs/assets/design/settlement-meter-basis-before-360.png) |
| Statement meter basis refusal after | [Desktop](docs/assets/design/settlement-meter-basis-after-1280.png) | [Phone](docs/assets/design/settlement-meter-basis-after-360.png) |


### Bank transactions: the empty list under a Status filter (#771)

The Umsätze list of a bank account starts on the Status filter „Neu“. When that filter leaves no
movement, the list no longer reads „Keine Umsätze vorhanden.“ (which is only true under „Alle“) but
names the filter: a `div.empty-hint` holds the line „Keine Umsätze mit Status Neu.“ (likewise
„Zugeordnet“, „Ignoriert“) and below it a wrapping row of `link-button`s that set the filter without
touching the select by hand: „Zugeordnete Umsätze anzeigen“ (only while the filter is „Neu“, so a booked
movement is one click away) and „Alle Umsätze anzeigen“; at 360 px they stand one under the other. A
click resets the list to its first page and moves the focus to the Status select. Under „Alle“ the list
says „Keine Umsätze vorhanden.“ and offers nothing. A movement card shows „Nicht aufgeteilt: {Betrag}“ only while a suggestion leaves an amount open
(several open components, a partial payment); a suggestion that covers the whole movement shows no
„Nicht aufgeteilt: 0,00 €“. The „Umsatz aufteilen“ dialog's description ends with „Splitbeträge immer
positiv, z. B. 700,00.“; the sentence about the server-side booking permission is gone. The captures use
synthetic data on the test database: a rental account with a full rent receipt (January), a partial
receipt (February, which keeps „Nicht aufgeteilt: 600,00 €“) and an unrelated receipt, shown before
anything is booked and after all three are booked.

| Bank transactions | Desktop | 360 px |
| --- | --- | --- |
| Fully covered suggestion (Januar) before | [Desktop](docs/assets/design/bank-status-filter/before-cards-1280.png) | [Phone](docs/assets/design/bank-status-filter/before-cards-360.png) |
| Fully covered suggestion (Januar) after | [Desktop](docs/assets/design/bank-status-filter/after-cards-1280.png) | [Phone](docs/assets/design/bank-status-filter/after-cards-360.png) |
| Split dialog before | [Desktop](docs/assets/design/bank-status-filter/before-dialog-1280.png) | [Phone](docs/assets/design/bank-status-filter/before-dialog-360.png) |
| Split dialog after | [Desktop](docs/assets/design/bank-status-filter/after-dialog-1280.png) | [Phone](docs/assets/design/bank-status-filter/after-dialog-360.png) |
| Empty list before | [Desktop](docs/assets/design/bank-status-filter/before-empty-1280.png) | [Phone](docs/assets/design/bank-status-filter/before-empty-360.png) |
| Empty list after | [Desktop](docs/assets/design/bank-status-filter/after-empty-1280.png) | [Phone](docs/assets/design/bank-status-filter/after-empty-360.png) |
| After „Zugeordnete Umsätze anzeigen“ | | [Phone](docs/assets/design/bank-status-filter/after-offer-zugeordnet-360.png) |

### Commercial preallocation in tenant drafts (#202)

The draft detail offers a “Vorwegabzug Gewerbe” card only when the property has
at least one commercial unit. Eligible active cost positions use fieldsets with
the existing form-grid: “Vorwegabzug” selects “Kein Vorwegabzug”, “Prozent” or
“Festbetrag”; the latter two reveal “Gewerbeanteil (%)” or “Festbetrag (EUR)”
and the full-width “Begründung” textarea. Decimal comma/dot parsing reuses the
existing exact string parser. No default share is inferred. Blank reasons and
invalid values keep inputs, show a German alert and associate the invalid field
with its explanation. Server refusals retain the entered rule.
Loaded rules are displayed without becoming edit commands. Requests send only
positions explicitly edited or removed in this tab. Successful calculation or
finalization refreshes the displayed rules from the response and clears those
commands; preview and failed requests retain unsaved edits.

The card explains that “Berechnen” saves a position rule for every affected
tenant statement, “Vorschau” is temporary, and first finalization locks the rule.
Internal heating and direct-amount positions do not offer the incompatible rule.
The existing statement note displays “Vorwegabzug Gewerbe” with its actual
amount and reason. PDF rules use a full-width explanation immediately below the
cost position, with escaped/wrapped text. Legacy frozen rows retain their layout.

Synthetic test-database evidence (1280 and 360 px):

| Commercial preallocation | Desktop | 360 px |
| --- | --- | --- |
| Before | [View](docs/assets/design/commercial-preallocation/before-1280.png) | [View](docs/assets/design/commercial-preallocation/before-360.png) |
| After | [View](docs/assets/design/commercial-preallocation/after-1280.png) | [View](docs/assets/design/commercial-preallocation/after-360.png) |


### Existing-cost bank assignment (#164)

For outgoing transactions, “Umsatz aufteilen” defaults to “Bestehende Kostenposition”.
The “Zuordnen als” selector retains “Zahlung (z. B. Erstattung oder Rücklagenentnahme)”
for the existing payment form. Incoming transactions retain their payment split.
The cost form uses the shared full-width form grid and bottom actions. Native
selectors stay within the dialog at 360 px, including long German option labels.
“Kostenposition” lists only current confirmed same-property costs with remaining
bank coverage; labels show document number (or invoice date), “offen” and “gesamt”.
Selecting one shows “Nach Zuordnung noch offen”. Excessive coverage disables
“Kostenposition zuordnen” with a German error. Failed requests keep the selection;
“Kostenpositionen neu laden” refreshes availability. Empty and loading states report
the actual cost list. Successful matching reports “Umsatz zugeordnet.” and updates
the bank status. No payment/cost creation is implied by this action.

Synthetic −60.00 EUR electricity debit and a confirmed 120.00 EUR position:

| | Desktop | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/bank-cost-assignment/before-1280.png) | [view](docs/assets/design/bank-cost-assignment/before-360.png) |
| After | [view](docs/assets/design/bank-cost-assignment/after-1280.png) | [view](docs/assets/design/bank-cost-assignment/after-360.png) |

For a reviewed allocation correction with assigned debits, “Bankumsätze übernehmen”
shows each covered old part with its covered amount and an initially empty successor
selector. Options identify the proposed parts by their visible position and amount;
the selection uses the reviewed line ID. Parts below the required amount are
disabled, and confirmation requires valid selections whose combined coverage fits
each target. The controls use the same full-width fields as the existing review.
The original bank link stays visible on the original transaction.

Synthetic 119.00 EUR invoice, old parts 59.00 and 60.00 EUR, and a 60.00 EUR debit:

| Reviewed correction | Desktop | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/bank-cost-correction/before-1280.png) | [view](docs/assets/design/bank-cost-correction/before-360.png) |
| After | [view](docs/assets/design/bank-cost-correction/after-1280.png) | [view](docs/assets/design/bank-cost-correction/after-360.png) |

### WEG paid Hausgeld input errors (#183)

“Aus Zahlenstand übernehmen” fills every authorized period/plan owner, including a
mid-year buyer; owners without booked payments receive `0.00`. Clearing Lena Roth's
amount and pressing “Berechnen” keeps the inputs and displays the server message:
“Bitte geben Sie das tatsächlich gezahlte Hausgeld für Lena Roth an, auch bei 0,00 €.”
Malformed or non-finite amounts ask for a valid Hausgeld amount for the named owner.
The existing action-error card uses `detail.message`; classification uses the structured
code, field and owner identifier. The plan Soll and frozen statement displays are unchanged.

Synthetic Gartenstraße 5, Anna/Karl/Lena paid 7200/2400/2400 EUR; Lena's amount then cleared:

| | Desktop | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/issue-183-before/paid-hausgeld-1280.png) | [view](docs/assets/design/issue-183-before/paid-hausgeld-360.png) |
| After | [view](docs/assets/design/issue-183-after/paid-hausgeld-1280.png) | [view](docs/assets/design/issue-183-after/paid-hausgeld-360.png) |


### Organization AI settings

In Einstellungen an `OWNER_ADMIN` sees the card „KI für Ihre Organisation“. Visible
labels identify the provider (OpenAI, OpenAI-compatible API, Anthropic), for a compatible API
„Adresse des Anbieters“, the password-only write-only API-key field, the model list,
two model selectors („Dokumente einlesen“, „Informationen extrahieren“), import/Q&A switches and optional monthly USD limit. The key status explains preserve,
replace and remove behavior; removal turns both functions off. Errors keep useful
inputs, and a confirmed save clears the typed key and states that the next request
or job uses the change. Keys are never read back or stored in browser persistence.

All provider-listed model IDs remain selectable in two shared selects fed from the
same list: „Dokumente einlesen“ (the document reading model) and „Informationen
extrahieren“ (the extraction model, also used for property questions); each has one
sentence of help. The same model may be chosen for both, and saving keeps the choice
that was not touched. „geprüft“ means actual evaluation promotion evidence; the
initial registry is empty. A model with an unknown price shows, under the monthly
limit, one sentence per role: „Für das Modell „Dokumente einlesen“ ist kein Preis
bekannt. …“ or „Für das Modell „Informationen extrahieren“ ist kein Preis bekannt. …“,
each stating that the monthly limit is not enforced for it. While the import switch is
on and no reading model is chosen, a sentence under „Dokumente einlesen“ says that the
import needs one and that uploaded documents stay. The import screen explains the same
state in German to every role (structured code
`DECLARATION_IMPORT_DOCUMENT_MODEL_MISSING`, never shown) and points to the
administration. German copy explains shared
UTC monthly reservation accounting and document transmission to the selected provider. Changing provider or endpoint clears the key and both model choices and disables both functions until reconfigured. Local endpoints require an explicit key value, including a placeholder for a service without authentication. The import processing notice names the organization's configured provider rather than OpenAI.

Storing or replacing the key requires the provider confirmation: a checkbox at the
key field states that the organization chose and contracted the provider itself
(data processing, storage location and no training use) and instructs the operator
of this installation to transmit documents and extracted text to that provider; the
wording is provisional until the reviewed AV-Vertrag of #26 and names the kinds of document this installation sends: „Dokumente
(Teilungserklärungen, Rechnungen und Dokumente im Posteingang)“ where it processes invoices (text version 3), „Dokumente
(Teilungserklärungen und Dokumente im Posteingang)“ where it does not (the operator's `HV_INVOICE_EXTRACTION_ENABLED=false`; text
version 4); the settings answer carries `invoice_processing_enabled` and `inbox_processing_enabled` for this, the
refusal message names the same, and the confirmation is recorded as the version of the text that was shown. One table in the
backend (`CONFIRMATION_TEXTS`) says which kinds each text version names (1 declarations, 2 declarations and invoices, 3 all
three, 4 declarations and inbox documents), and every path asks it whether the newest confirmation of the destination names its
kind. Saving without the tick
is refused with a German message at the field (structured code
`ORGANIZATION_AI_CONFIRMATION_REQUIRED`) and no key is stored. A key stored before
this requirement keeps the checkbox visible without re-entering it and stays unused
until confirmed once; the confirmed state names who confirmed and when. A confirmation of an earlier text keeps what its text named
and asks once more, without entering the key again, for the rest that this installation sends: while `invoice_confirmation_required`
or `inbox_confirmation_required` is set, the key field shows the checkbox again with the sentence „Die Bestätigung vom … von …
galt, bevor <missing> ausgewertet wurden. <still covered> sind davon nicht betroffen. <missing> werden erst nach einer neuen
Bestätigung an den Anbieter übermittelt; bis dahin bleiben sie in Verwalino und können von Hand erfasst werden. Den Schlüssel
müssen Sie dafür nicht erneut eingeben.“ (`<missing>` and `<still covered>` are the kinds in the order „Rechnungen“, „Dokumente im
Posteingang“ that this installation sends and the confirmation does not, or does, name; „Teilungserklärungen“ are always covered). Removing the
key ends the instruction; the record of earlier confirmations stays. The form
uses existing Button, Input, Label, card, spacing and error/status styles; it stays
usable at 360 px with long model names.


| Organization AI settings | Desktop | 360 px |
|---|---|---|
| Before (key entered, no confirmation step) | [view](docs/assets/design/ai-settings/ai-confirmation-before-1280.png) | [view](docs/assets/design/ai-settings/ai-confirmation-before-360.png) |
| Provider confirmation checkbox | [view](docs/assets/design/ai-settings/ai-confirmation-checkbox-1280.png) | [view](docs/assets/design/ai-settings/ai-confirmation-checkbox-360.png) |
| Confirmation refused | [view](docs/assets/design/ai-settings/ai-confirmation-refused-1280.png) | [view](docs/assets/design/ai-settings/ai-confirmation-refused-360.png) |
| Confirmed state | [view](docs/assets/design/ai-settings/ai-confirmation-confirmed-1280.png) | [view](docs/assets/design/ai-settings/ai-confirmation-confirmed-360.png) |
| Model roles before (one „Modell“ selector) | [view](docs/assets/design/ai-settings/models-before-1280.png) | [view](docs/assets/design/ai-settings/models-before-360.png) |
| Model roles after („Dokumente einlesen“, „Informationen extrahieren“) | [view](docs/assets/design/ai-settings/models-after-1280.png) | [view](docs/assets/design/ai-settings/models-after-360.png) |
| Import on, reading model not chosen | [view](docs/assets/design/ai-settings/models-missing-reading-model-1280.png) | [view](docs/assets/design/ai-settings/models-missing-reading-model-360.png) |
| Import screen without a reading model | [view](docs/assets/design/ai-settings/models-import-refused-1280.png) | [view](docs/assets/design/ai-settings/models-import-refused-360.png) |

The one switch of the card is labelled after what the installation sends, from the same two settings fields: „Teilungserklärungen
importieren sowie Rechnungen und Dokumente im Posteingang auswerten“ where invoices are processed, „Teilungserklärungen importieren
sowie Dokumente im Posteingang auswerten“ where they are not (the operator switched invoice processing off). It is described (`aria-describedby`) in one
paragraph: documents without structured e-invoice data (scans, PDFs) go to the chosen provider, XRechnung and ZUGFeRD are read
directly and not sent, they are sent only after the current confirmation text was accepted, every request counts towards the
monthly limit and a document shows its own usage. The intro of the card says the same, and the sentence about a missing „Dokumente
einlesen“ model adds that scanned documents of those kinds are then not read. Where an installation sent neither kind
(`invoice_processing_enabled` and `inbox_processing_enabled` both false; no installation is built so today) the card would be about
declarations alone: the switch reads „Teilungserklärungen importieren“ without a description paragraph. The invoice words and the
confirmation names never appear for a kind the installation does not send. Until the settings are loaded the intro claims nothing
about invoices or the inbox.

### Invoice processing: outcomes and usage (#500)

The invoice screen (`/belege/:id`) states how the processing ended under its status line, in one paragraph from one map
(`lib/invoiceProcessing.ts`, `INVOICE_PROCESSING_MESSAGES`, keyed by the reason code the backend stores with the attempt;
`backend/tests/test_invoice_reason_texts.py` fails for a stored code without a text): what happened, that the original is kept
and nothing was applied (“Das Original bleibt erhalten; es wurde nichts übernommen.”), and what to do (enter the values by hand
with „Kostenposition erstellen“, start again, change settings, ask the operator). Texts that follow a request to a model add
that starting again „verursacht erneut Kosten“. There is no text while the invoice waits, runs or succeeded; a code without a
text shows “Die Verarbeitung konnte nicht abgeschlossen werden. …”, never the code. The organization's consent is read again
before every request, so the four setup reasons (switch off, confirmation, reading model, key) can also end an invoice that is
already being read: their text says „Es wird nichts (mehr) an einen KI-Anbieter übermittelt“ and points to the usage card for
what was requested before, instead of claiming that nothing was sent. So does a provider, endpoint, key or model that was replaced
during the run (`ai_settings_changed`): its text says the settings were changed while the invoice was being read, that the
current settings apply to a new start and that starting again „verursacht erneut Kosten“. A provider that could not be reached
(`provider_unreachable`: the name did not resolve, the address is not permitted or the connection was not made) says so, that the
request was not sent and caused no costs, and offers to start again once the provider is reachable; it does not say that starting
again „verursacht erneut Kosten“. „Dokument ansehen“ stays in every state.
The retry button reads „Verarbeitung erneut starten“ and is also offered after a cancellation caused by a lost permission; a
refused start (all three attempts used) is explained in German, not with the server's message.

The card „Verbrauch der KI-Verarbeitung“ (`components/InvoiceModelUsage.tsx`, from `GET /api/invoice-documents/{id}/model-usage`)
sits below the actions and appears once a request was made. It reuses the blocks of „Verbrauch je Importlauf“: one block
per stage and model („Dokumente einlesen“ with the number of calls, „Informationen extrahieren“) and „Gesamt“, over all attempts
of the invoice including failed and ended ones. Usage the provider did not report is shown as „Reservierte Eingabetoken“ with
„Konservative Kostenschätzung“, a model without a price as „kein Preis bekannt“, never as 0,00 USD. It loads again when the
status changes; if it cannot be loaded the card is replaced by one alert sentence and no amount. A request that never left the
host (`provider_unreachable`) is not a request: it is neither listed nor counted, so an invoice whose attempts all failed that way
has no card.

The card „Extrahierte Felder“ of a proposal lists ten rows, each with its value and the certainty of the model or of the parser
in brackets, and „nicht erkannt“ in grey italics where the invoice states nothing (an unchanged wording for every row). The
values are shown as a person reviews them against the invoice, in the formats of "Number, money, date and size formats":
„Rechnungsdatum“ and both „Leistungszeitraum“ rows as `15.01.2026`, „Bruttobetrag“ and „USt-Betrag“ as `312,00 €`, „USt-Satz“ as
`19,00 %` and „Kategorievorschlag“ as the label of the category from the cost categories the page loads for „Kostenposition
erstellen“ („Unbekannte Kostenart“ if the list has no matching category). A stored value that a format cannot read, as an older proposal may hold,
is shown as stored, never as an invalid date or `NaN`. The last row is „IBAN des Rechnungsstellers“: the issuer's account as
the invoice states it, grouped in blocks of four like every IBAN (`formatIban`), for the person to compare with the invoice
before paying. Only a valid IBAN reaches the row; one the model misread, or one with a wrong check digit, reads „nicht erkannt“,
as does a proposal that was stored before the field existed. Nothing else uses the value: it is not copied into the cost
position and matches no bank line.

The rows are a key/value `DataTable` named „Extrahierte Felder“ (a row header and one value cell per row), the same table as
„Dokumenteigenschaften“ above it on the page: the same 12 px inset, 44 px rows, muted label fill and label column. The
certainty sits after the value in brackets, one space after it, in the text of the cell. Below 900 px the rows stack like every
table, so a vendor name, a date, a document number or an amount never breaks inside a word at 360 px; only a value wider than
a line by itself, such as a long code, breaks inside the word, and the IBAN breaks only between its groups of four. The journey
twin checks at both widths that no word of a value is cut across two lines, and `features/design/p3.feature` audits the card
(the receipt answer carries a proposal) at 1280, 1024 and 360 px.

Screenshots come from the real-browser twin of Journey 2 on the test database with synthetic data
(`features/journeys/invoice_model_processing.feature`; `VERWALINO_CAPTURE_DESIGN=1` writes the "after" files, the same
run with `VERWALINO_CAPTURE_STATE=before` against the previous frontend the "before" files):

| Invoice screen (#500) | Before, 1280 px | Before, 360 px | After, 1280 px | After, 360 px |
|---|---|---|---|---|
| Processing failed at the provider: explanation, retry, original kept | [view](docs/assets/design/invoice-processing/invoice-provider-failure-before-1280.png) | [view](docs/assets/design/invoice-processing/invoice-provider-failure-before-360.png) | [view](docs/assets/design/invoice-processing/invoice-provider-failure-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-provider-failure-after-360.png) |
| Provider could not be reached (#833): explanation that the request was not sent and caused no costs, retry, original kept; no usage card (before: the failure text of the model with „erneut Kosten“ and a card with reserved tokens); captured on the local stack on the test database, with synthetic data and a provider address nobody listens on | [view](docs/assets/design/invoice-processing/invoice-provider-unreachable-before-1280.png) | [view](docs/assets/design/invoice-processing/invoice-provider-unreachable-before-360.png) | [view](docs/assets/design/invoice-processing/invoice-provider-unreachable-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-provider-unreachable-after-360.png) |
| AI evaluation not set up: explanation, nothing sent | [view](docs/assets/design/invoice-processing/invoice-ai-not-set-up-before-1280.png) | [view](docs/assets/design/invoice-processing/invoice-ai-not-set-up-before-360.png) | [view](docs/assets/design/invoice-processing/invoice-ai-not-set-up-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-ai-not-set-up-after-360.png) |
| Scan read by both models: proposal and usage card below the actions | [view](docs/assets/design/invoice-processing/invoice-proposal-before-1280.png) | [view](docs/assets/design/invoice-processing/invoice-proposal-before-360.png) | [view](docs/assets/design/invoice-processing/invoice-proposal-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-proposal-after-360.png) |
| Card „Extrahierte Felder“ of the scan with the row „IBAN des Rechnungsstellers“ (no such row before; the card itself is not captured before) | none | none | [view](docs/assets/design/invoice-processing/invoice-fields-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-fields-after-360.png) |
| Card „Verbrauch der KI-Verarbeitung“ (no such card before) | none | none | [view](docs/assets/design/invoice-processing/invoice-usage-after-1280.png) | [view](docs/assets/design/invoice-processing/invoice-usage-after-360.png) |
| AI settings card of an installation that processes invoices: one switch for declarations and invoices, invoice paragraph | [view](docs/assets/design/invoice-processing/settings-card-before-1280.png) | [view](docs/assets/design/invoice-processing/settings-card-before-360.png) | [view](docs/assets/design/invoice-processing/settings-card-after-1280.png) | [view](docs/assets/design/invoice-processing/settings-card-after-360.png) |
| AI settings card of an installation that processes no invoices (the local stack, as an installation whose operator switched invoice processing off) as of #500: declarations only; the before files are the card above, which named invoices there. Since #501 the card of such an installation names the inbox, see the inbox rows below | [view](docs/assets/design/invoice-processing/settings-card-after-1280.png) | [view](docs/assets/design/invoice-processing/settings-card-after-360.png) | [view](docs/assets/design/invoice-processing/settings-card-no-invoices-after-1280.png) | [view](docs/assets/design/invoice-processing/settings-card-no-invoices-after-360.png) |

### Receipt: a new version for the receipt of a confirmed cost item (#436, #947)

The card „Neue Version hochladen“ on the receipt screen (`/belege/:id`) follows the cost item the receipt belongs to and the chain of its
corrections (read with `GET /api/cost-entries/:id`, one item after the other until an item has no correction). A confirmed cost item
and its receipt are never changed in place (GoBD), so the card guides the person to the end of that chain instead of letting the
upload fail. The page and the API (`InvoiceDocumentService.create_new_version`, `_correction_end`) apply the same rule: the API starts
at the receipt's own cost item, follows the corrections to the END of the chain and answers by the end alone, whatever the first item
is; `versionCard()` computes the same end first and then maps it to the text, the link, the form and the upload target in one place:

| End of the chain | Another receipt on the end | API | Card |
|---|---|---|---|
| confirmed (the receipt's own item or a correction) | not read | 409 `cost_correction_required` | no form, a correction first |
| rejected, a confirmed item in its chain (`counted_entry_id` or a confirmed item read) | not read | 409 `cost_correction_rejected` | no form, a new correction first |
| rejected, nothing in its chain was ever confirmed | not read | 409 `cost_correction_rejected` | no form, upload the receipt anew |
| open, the receipt's own item | none can exist | accepted, no target | the form, no sentence |
| open, a correction | no | accepted with the end as target (another target: 409 `receipt_destination_mismatch`) | the form, the end as target |
| open, a correction | yes | 409 `cost_has_active_source` | no form, a link to the other receipt |

The first item (the receipt's own cost item) decides only what the card may say about it: „bestätigt und unveränderbar (GoBD)“ is said
of it only when it is confirmed, „verworfen“ only when it is rejected. The states, with the texts as the page shows them:

- the end is the receipt's own cost item and it is confirmed (no correction): the card says „Die Kostenposition dieses Belegs ist
  bestätigt und unveränderbar (GoBD). Zuerst muss für die Kostenposition eine Korrektur erstellt werden; danach lässt sich hier die neue
  Version des Belegs hochladen.“ and links „Korrektur der Kostenposition erstellen“ to the cost item, where „Korrektur erstellen“ starts
  it. There is no file field and no button until the correction exists;
- the end is a correction and it is confirmed (a manual correction needs no receipt to be confirmed), whatever the first item is: the
  card says „Die letzte Korrektur der Kostenposition dieses Belegs ist bestätigt und unveränderbar (GoBD). Zuerst muss für diese
  Korrektur eine weitere Korrektur erstellt werden; danach lässt sich hier die neue Version des Belegs hochladen.“ and links „Weitere
  Korrektur der Kostenposition erstellen“ to that correction, where „Korrektur erstellen“ starts the next one. No file field and no
  button, as without a correction;
- the end is the receipt's own cost item and it is a rejected correction (a confirmed item counts before it; the receipt got there
  when the correction was open, and the correction was rejected afterwards; a rejected correction is no cost item): the card says
  „Die Kostenposition dieses Belegs ist eine Korrektur und wurde verworfen. Zuerst muss eine neue Korrektur erstellt werden; danach
  lässt sich hier die neue Version des Belegs hochladen.“ and links „Neue Korrektur der Kostenposition erstellen“ to that correction,
  where „Neue Korrektur erstellen“ starts it. It does not say „bestätigt und unveränderbar“, which is not true of that item. No file
  field and no button; once the new correction exists the upload goes to it (a card of the open end below);
- the end is a rejected correction after other items (the first item is confirmed, or a rejected correction itself): the card says
  „Die letzte Korrektur der Kostenposition dieses Belegs wurde verworfen. Zuerst muss eine neue Korrektur erstellt werden; danach lässt
  sich hier die neue Version des Belegs hochladen.“ and links „Neue Korrektur der Kostenposition erstellen“ to that correction, where
  „Neue Korrektur erstellen“ starts it. No file field and no button; once the new correction exists the upload goes to it;
- the end is the receipt's own cost item, rejected, and nothing in its chain was ever confirmed (nothing counts, no correction can be
  made on it, and the API refuses the version with `cost_correction_rejected`): the card says „Die Kostenposition dieses Belegs wurde
  verworfen und wird nicht gezählt. Eine neue Version des Belegs lässt sich daran nicht anhängen. Wird der Beleg noch gebraucht, muss er
  unter „Belege“ erneut hochgeladen und aus dem neuen Beleg eine neue Kostenposition erstellt werden.“ and links „Zu den Belegen“ to
  `/belege`. It names no correction. No file field and no button;
- the end is a correction, it is open and no other receipt hangs on it: the form, and the upload carries the end as its target (the
  correction then lists the receipt; the first item keeps its version). With a confirmed first item and one correction the card says
  „Die Kostenposition dieses Belegs ist bestätigt und unveränderbar (GoBD). Die neue Version wird an die Korrektur der Kostenposition
  angehängt; die bestehende Version bleibt an der bestätigten Kostenposition erhalten.“ and links „Zur Korrektur der Kostenposition“.
  With a rejected first item (the receipt hangs on a rejected correction and a new correction follows it) it says „Die neue Version
  wird an die Korrektur der Kostenposition angehängt; die bestehende Version bleibt an der verworfenen Kostenposition erhalten.“ with the
  same link. With more than one correction it says „… wird an die letzte Korrektur der Kostenposition angehängt; …“ and links „Zur
  letzten Korrektur der Kostenposition“; the confirmed or rejected items in between keep no receipt;
- the end is a correction, it is open and another receipt hangs on it (an upload with a cost item as its target is allowed on an open
  correction, and the API allows one active receipt per cost item): the card says „Die Kostenposition dieses Belegs ist bestätigt und
  unveränderbar (GoBD). An der Korrektur der Kostenposition hängt bereits ein anderer Beleg; die neue Version dieses Belegs kann dort
  nicht angehängt werden. Eine neue Version jenes Belegs lässt sich auf seiner Seite hochladen.“ („An der letzten Korrektur der
  Kostenposition hängt bereits …“ with more than one correction) and links „Zum anderen Beleg“, whose page takes a new version of that
  receipt. With a rejected first item the sentence starts at „An der Korrektur der Kostenposition hängt bereits …“ (no GoBD sentence).
  No file field and no button. A replaced version of another receipt on the correction does not count;
- the end is the receipt's own cost item and it is open (a draft or one under review), or the receipt has no cost item: the card as
  before, „Die bestehende Version bleibt erhalten (GoBD). Es wird eine neue Version in der Belegkette angelegt.“ with the file field
  and the button, the upload without a target;
- the receipt shown is itself a version that was replaced („superseded“): the card says „Diese Version des Belegs wurde ersetzt. Eine neue
  Version lässt sich nur an die aktuelle Version des Belegs hochladen.“ and links „Zur aktuellen Version“ (found among the receipts on the
  items of its cost chain; no link when it cannot be found). No file field and no button, whatever the chain looks like;
- the cost item and its corrections, or the receipts on the open end, are still being read: the card promises nothing and offers
  nothing for a state it does not know. It says only „Lade…“ (`role="status"`), with no sentence about a correction, no link, no file
  field and no button;
- one of these two reads failed: the card says, in the error style (`role="alert"`, `.error-text`), „Der Stand der Kostenposition
  dieses Belegs konnte nicht geladen werden. Bitte die Seite neu laden. Beim Hochladen prüft das System, ob und wo die neue Version
  angehängt werden kann, und nennt andernfalls den Grund.“ and says nothing else about the state. The file field and the button stay,
  because the API decides and explains its refusal in German (below): the upload carries the open end as its target when only the
  receipts could not be read, and no target when the cost items could not.

The rule is kept by one table-driven unit test (`InvoiceDocumentDetailPage.test.tsx`): every chain of one to three items that the
backend can produce, each with and without another receipt on its end, against the answer of the API written from its rules.

„Version erstellen“ without a chosen file sends nothing and says „Bitte zuerst die Datei der neuen Version auswählen.“ under the form
(`role="alert"`, `.error-text`); choosing a file removes the sentence. A refusal of the upload (`role="alert"`, `.error-text`) stands in the card under the form, not above the page heading outside the
viewport, and the chosen file stays. Every 409 of the API for the version upload carries a code and a German text:
`cost_correction_required` for a chain that ends in a confirmed item (the text names the item and the correction to create),
`receipt_destination_mismatch` for a target that is not the last item of the chain (for example from a page that was opened before a
correction was confirmed), `cost_correction_chain_broken` for a chain whose pointers lead back into itself (corrupted data; the text asks
for the operator), `receipt_revision_changed` and `cost_has_active_source`. The file field is labelled „Datei der neuen Version“.

Screenshots come from the real-browser scenario `features/receipt_version_correction.feature` on the test database with synthetic data
(`VERWALINO_CAPTURE_DESIGN=1` writes the "after" files, the same run with `VERWALINO_CAPTURE_STATE=before` against the previous
frontend the "before" files):

| Receipt screen (#436) | Before, 1280 px | Before, 360 px | After, 1280 px | After, 360 px |
|---|---|---|---|---|
| Card for a confirmed cost item without a correction (before: the upload form, no hint) | [view](docs/assets/design/receipt-version/no-correction-before-1280.png) | [view](docs/assets/design/receipt-version/no-correction-before-360.png) | [view](docs/assets/design/receipt-version/no-correction-after-1280.png) | [view](docs/assets/design/receipt-version/no-correction-after-360.png) |
| Card once the correction exists (before: the same form, no hint) | [view](docs/assets/design/receipt-version/with-correction-before-1280.png) | [view](docs/assets/design/receipt-version/with-correction-before-360.png) | [view](docs/assets/design/receipt-version/with-correction-after-1280.png) | [view](docs/assets/design/receipt-version/with-correction-after-360.png) |
| Page after the upload (before: the English refusal above the heading; after: the new version attached to the correction) | [view](docs/assets/design/receipt-version/uploaded-before-1280.png) | [view](docs/assets/design/receipt-version/uploaded-before-360.png) | [view](docs/assets/design/receipt-version/uploaded-after-1280.png) | [view](docs/assets/design/receipt-version/uploaded-after-360.png) |
| Card when the last correction is confirmed (before: the form that sent the upload to the confirmed correction, which the API refused; after: no form, one more correction is needed first) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-before-1280.png) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-before-360.png) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-after-1280.png) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-after-360.png) |
| Card with two corrections, the last one open (before: the card of the row above, which reads only the first correction; after: the upload goes to the last correction) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-before-1280.png) | [view](docs/assets/design/receipt-version/two-corrections-confirmed-before-360.png) | [view](docs/assets/design/receipt-version/two-corrections-with-correction-after-1280.png) | [view](docs/assets/design/receipt-version/two-corrections-with-correction-after-360.png) |
| Page after the upload past a confirmed correction (before: not reachable, the upload was refused; after: the new version attached to the last correction) | — | — | [view](docs/assets/design/receipt-version/two-corrections-uploaded-after-1280.png) | [view](docs/assets/design/receipt-version/two-corrections-uploaded-after-360.png) |
| Card when the last correction was rejected (#947; before: the form and the sentence „wird an die Korrektur … angehängt“, the upload was refused; after: no form, a new correction is needed first) | [view](docs/assets/design/receipt-version/last-rejected-before-1280.png) | [view](docs/assets/design/receipt-version/last-rejected-before-360.png) | [view](docs/assets/design/receipt-version/last-rejected-after-1280.png) | [view](docs/assets/design/receipt-version/last-rejected-after-360.png) |
| Card when the open correction has a receipt of its own (#947; before: the form and the sentence „wird an die Korrektur … angehängt“, the upload was refused; after: no form, a link to the other receipt) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/own-receipt-after-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-after-360.png) |
| Card while the receipts on the open correction are being read (#947; before: the sentence „wird an die Korrektur … angehängt“ and the form, which the upload refused when another receipt hung there; after: only „Lade…“, no form) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/loading-after-1280.png) | [view](docs/assets/design/receipt-version/loading-after-360.png) |
| Card when the receipts on the open correction cannot be read (#947; before: the same promise and form; after: „Der Stand der Kostenposition dieses Belegs konnte nicht geladen werden. …“ in the error style, the form stays and the API explains a refusal) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/unreadable-after-1280.png) | [view](docs/assets/design/receipt-version/unreadable-after-360.png) |
| Card on a cost item that was rejected and never confirmed (#947; before: the form, which the upload refused with „Die letzte Korrektur … wurde verworfen“; after: „Die Kostenposition dieses Belegs wurde verworfen und wird nicht gezählt. …“, a link to „Zu den Belegen“, no form) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/rejected-item-after-1280.png) | [view](docs/assets/design/receipt-version/rejected-item-after-360.png) |
| Card on a receipt that hangs on a rejected correction (#947, round 2; before: the form with the generic sentence „Die bestehende Version bleibt erhalten (GoBD). …“, which the upload refused with `cost_correction_rejected`; after: „Die Kostenposition dieses Belegs ist eine Korrektur und wurde verworfen. …“, a link „Neue Korrektur der Kostenposition erstellen“, no form) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/own-correction-rejected-after-1280.png) | [view](docs/assets/design/receipt-version/own-correction-rejected-after-360.png) |
| The same receipt once a new correction follows the rejected one (#947, round 2; before: the same form without a target, which the upload refused with `receipt_destination_mismatch`; after: „… die bestehende Version bleibt an der verworfenen Kostenposition erhalten.“, the upload goes to the new correction) | [view](docs/assets/design/receipt-version/own-receipt-before-1280.png) | [view](docs/assets/design/receipt-version/own-receipt-before-360.png) | [view](docs/assets/design/receipt-version/own-correction-rejected-followed-after-1280.png) | [view](docs/assets/design/receipt-version/own-correction-rejected-followed-after-360.png) |
| Card on a version that was replaced (#947; before: the upload form of the old version; after: no form, a link to the current version) | [view](docs/assets/design/receipt-version/replaced-before-1280.png) | [view](docs/assets/design/receipt-version/replaced-before-360.png) | [view](docs/assets/design/receipt-version/replaced-after-1280.png) | [view](docs/assets/design/receipt-version/replaced-after-360.png) |
| „Version erstellen“ without a chosen file (#947; before: nothing happened; after: the request for the file) | [view](docs/assets/design/receipt-version/no-file-before-1280.png) | [view](docs/assets/design/receipt-version/no-file-before-360.png) | [view](docs/assets/design/receipt-version/no-file-after-1280.png) | [view](docs/assets/design/receipt-version/no-file-after-360.png) |

### Cost item: which version of a correction chain counts (#991)

A cost item is corrected by a new item (the correction); only a confirmed correction replaces the item before it. The cost item
screen (`/kosten/:id`) therefore says, above the details, which version of the chain counts in the statements, the DATEV export
and the reports (the last confirmed one; `counted_entry_id` of `GET /api/cost-entries/:id`), in a card of the colours of the existing
„ersetzt“ notice:

- a **rejected** correction: „Diese Korrektur wurde verworfen und wird nicht gezählt. Gezählt wird die bestätigte Version über
  100,00 €: Zur bestätigten Version.“ (the link goes to that version; without its amount, when it cannot be read, the sentence
  names the version and the link only). The actions are „Neue Korrektur erstellen“ (only when nothing follows the rejected
  correction and a confirmed version exists; no „Bestätigen“, a rejected item is never confirmed). The form „Korrekturversion
  erstellen“ then starts from the confirmed version, not from what was rejected, and says so: „Die neue Korrektur geht von der
  bestätigten Version über 100,00 € aus. Die verworfene Korrektur und die bestätigte Version bleiben unverändert erhalten (GoBD).“
  If a correction followed the rejected one, the card adds „Danach wurde eine neue Korrektur erstellt.“ with a link;
- an **open** correction (`needs_review`): „Diese Korrektur ist noch nicht bestätigt und wird nicht gezählt. Gezählt wird die
  bestätigte Version über 100,00 €: Zur bestätigten Version.“ beside „Bestätigen“ and „Verwerfen“;
- the **confirmed** item whose later correction is not confirmed: „Diese Version gilt weiterhin und wird in Abrechnungen, Exporten
  und Berichten gezählt. Die spätere Korrekturversion ist nicht bestätigt.“ with a link to the correction;
- a **confirmed** item that a confirmed correction replaced: „Diese Position wurde ersetzt. Gezählt wird die bestätigte Version über
  90,00 €: Zur bestätigten Version.“ The link goes to the version that counts (`counted_entry_id`, the last confirmed one of the chain),
  never to the item's own forward pointer, which stays on the first correction of the chain and may be a rejected one (a confirmed
  row is never rewritten); without the amount, when that version cannot be read, the sentence names the version and the link only;
- an entry that was never confirmed names no chain and offers no correction.

Screenshots come from the real-browser scenario `features/rejected_correction_counts.feature` on the test database with synthetic data
(`VERWALINO_CAPTURE_DESIGN=1` writes the "after" files, the same run with `VERWALINO_CAPTURE_STATE=before` against the previous
frontend the "before" files):

| Cost item screen (#991) | Before, 1280 px | Before, 360 px | After, 1280 px | After, 360 px |
|---|---|---|---|---|
| Rejected correction (before: the status badge „Verworfen“ only, no word about what counts, no way to correct again) | [view](docs/assets/design/rejected-correction/rejected-page-before-1280.png) | [view](docs/assets/design/rejected-correction/rejected-page-before-360.png) | [view](docs/assets/design/rejected-correction/rejected-page-after-1280.png) | [view](docs/assets/design/rejected-correction/rejected-page-after-360.png) |
| Confirmed item whose correction was rejected (before: „Diese Position wurde ersetzt durch Korrekturversion.“, as if the correction counted) | [view](docs/assets/design/rejected-correction/confirmed-page-before-1280.png) | [view](docs/assets/design/rejected-correction/confirmed-page-before-360.png) | [view](docs/assets/design/rejected-correction/confirmed-page-after-1280.png) | [view](docs/assets/design/rejected-correction/confirmed-page-after-360.png) |
| Form „Korrekturversion erstellen“ on the rejected correction (before: not reachable) | — | — | [view](docs/assets/design/rejected-correction/new-correction-form-after-1280.png) | [view](docs/assets/design/rejected-correction/new-correction-form-after-360.png) |
| The new correction, open (before: not reachable) | — | — | [view](docs/assets/design/rejected-correction/new-correction-page-after-1280.png) | [view](docs/assets/design/rejected-correction/new-correction-page-after-360.png) |

### Inbox processing: outcomes, evidence and usage (#501)

The documents of the inbox are read by the organization's two models like invoices (`declarations/intake_pipeline.py`); the
screens say so and show where a value was found. The batch page (`/posteingang/:batchId`) names the stage „Auswertung“ (it read
„Texterkennung“ before), and a file whose evaluation did not finish is explained under its stage line, from the same map of
reasons as the invoice screen (`lib/invoiceProcessing.ts`, `invoiceProcessingMessage(…, 'inbox')`; the codes of the inspection
keep their own sentences): what happened, that the original is kept and nothing was applied (“Das Original bleibt erhalten; es
wurde nichts übernommen.”), what the organization or the administration can do and that the established retry stays open. A file whose evaluation waits for
the organization (AI import off, confirmation, reading model or key missing) is counted and badged „Empfangen“ and not
„Gesperrt / fehlgeschlagen“: nothing failed, the original is kept and the evaluation can be requested again. The
source page (`/posteingang/belege/:documentRefId`) calls the states „Wartet auf Auswertung“, „Auswertung läuft“, „Auswertung
nicht möglich“ and „Wartet auf die Aufteilung“, and its retry „Auswertung erneut anfordern“ with the reason field „Grund für die erneute Auswertung“. Each
document of an original shows, below its status line, the card „Verbrauch der KI-Verarbeitung“
(`components/intake/IntakeModelUsage.tsx`, from `GET /api/logical-documents/{id}/model-usage`), built from the blocks of the
invoice card (`components/InvoiceModelUsage.tsx`: one block per stage and model, „Gesamt“, usage the provider did not report as
„Reservierte Eingabetoken“, a model without a price as „kein Preis bekannt“) over all attempts of that document; it is absent
while no request was made.

A multipage upload is not sent as a whole (owner decision of 2026-11-22 on #501): it waits until a reviewer has divided it into documents
or confirmed it as one document under „Seiten zu Belegen zusammenstellen“ (the existing division panel, whose intro now says so and
that choosing only the document with all pages confirms the original as one document; a new range „bleibt ein ungeprüfter Vorschlag;
ausgewertet wird er erst, wenn Sie eine Aufteilung mit ihm gespeichert haben“). While it waits it is the reviewer's turn and nothing
failed: the batch page counts the original under „Zur Sichtung“, names the stage „Aufteilung ausstehend“ (stage `split`) and explains
under it, from the same map (`awaiting_split`), that the original has more than one page and is evaluated only after the division is
confirmed, where to confirm it („Seiten zu Belegen zusammenstellen“: the documents it falls into, or the whole original as one document),
that nothing was sent to an AI provider until then, that each document is then evaluated with only its own pages and that the original
is kept. The source page labels an excluded document „Nicht Teil der Aufteilung“. While a decision is pending, it shows „Wartet auf die Aufteilung“ with the same sentence and offers no retry (there
is nothing to retry); the status line names „Versuch N von höchstens 3“ only once an attempt has made a request to an AI provider (a park
or a refusal before the first request uses none of the three). A document the confirmed division leaves out (the unsplit whole after the
split, or a document whose run was stopped by a new division) says (`not_in_split`) that it does not belong to the confirmed division and is
not evaluated, that nothing more is sent and where what was already requested stands („Verbrauch der KI-Verarbeitung“), and how to include
it; it does not hold the original back
from „Zur Sichtung“. A single page and a structured e-invoice are processed at once and show none of this. A request that never left the host
(`provider_unreachable`) is explained in the inbox words (the Anfrage wurde nicht gesendet, no cost, the usage already incurred under
„Verbrauch der KI-Verarbeitung“) and is not listed on that card.

Every proposed value is a card with its label, the value in the display formats of the invoice page (a date as TT.MM.JJJJ, an amount
as `1.234,56 €`, the VAT rate as `19,00 %`, the category as the name of the cost category; a value a format cannot read as it is
stored), the certainty and where it was found: „Fundstelle auf Seite N · PDF-Text“ for a page with a text layer, „· vom Lesemodell gelesen“ for a page the
organization's reading model read, „Fundstelle im XML · Strukturiertes Feld“ for a structured e-invoice (with its XML path), and
„· Texterkennung (frühere Version)“ for a result of an earlier release; below it the passage as a quotation. A model names the page
and the passage it found a value on, and a value counts as found only if that page belongs to this document, the passage
occurs in the text read from it and the passage shows the value (the same amount, date or text in any common spelling); otherwise the card says „Keine Fundstelle bestätigt: Das Modell hat keine Seite und Textstelle
genannt, die sich in diesem Beleg nachweisen lässt.“ (a result of the local stage keeps „Keine eindeutige Fundstelle
ermittelt.“). The twin checks at both widths that the pages are those of the document, that a scanned page names the reading
model and that nothing scrolls horizontally.

Screenshots come from the real-browser twin of the inbox (`features/journeys/inbox_model_processing.feature`) on the test database
with synthetic data: a four-page scan with an insurance invoice on pages 1 and 2 and a water bill on pages 3 and 4, read by fake
providers. `VERWALINO_CAPTURE_DESIGN=1` writes the "after" files, the same run with `VERWALINO_CAPTURE_STATE=before` against the
frontend of `main` the "before" files; a card that did not exist before is captured as far as the previous frontend has it (the waiting
state has no before: `main` evaluates the whole upload at once):

| Inbox screen (#501) | Before, 1280 px | Before, 360 px | After, 1280 px | After, 360 px |
|---|---|---|---|---|
| Batch page: a file held back because the organization has not confirmed the inbox text, counted as „Empfangen“, explained in German with the original kept (the after pictures also show the sentence about the division of a multipage original) | [view](docs/assets/design/inbox-processing/batch-explained-before-1280.png) | [view](docs/assets/design/inbox-processing/batch-explained-before-360.png) | [view](docs/assets/design/inbox-processing/batch-explained-after-1280.png) | [view](docs/assets/design/inbox-processing/batch-explained-after-360.png) |
| Batch page: a four-page upload that waits for the division („Zur Sichtung“, „Aufteilung ausstehend“, what to do, nothing was sent) | none | none | [view](docs/assets/design/inbox-processing/batch-waits-after-1280.png) | [view](docs/assets/design/inbox-processing/batch-waits-after-360.png) |
| Source page of the same upload: the division panel with its intro and „Wartet auf die Aufteilung“ with the same sentence, no retry | none | none | [view](docs/assets/design/inbox-processing/source-waits-after-1280.png) | [view](docs/assets/design/inbox-processing/source-waits-after-360.png) |
| Source page, pages 1 to 2: proposal with the page and passage of every value (the after pictures show the display formats) | [view](docs/assets/design/inbox-processing/source-proposal-before-1280.png) | [view](docs/assets/design/inbox-processing/source-proposal-before-360.png) | [view](docs/assets/design/inbox-processing/source-proposal-after-1280.png) | [view](docs/assets/design/inbox-processing/source-proposal-after-360.png) |
| Source page, pages 3 to 4 (scan): reading-model passages and the card „Verbrauch der KI-Verarbeitung“ (no such card before) | [view](docs/assets/design/inbox-processing/source-scan-before-1280.png) | [view](docs/assets/design/inbox-processing/source-scan-before-360.png) | [view](docs/assets/design/inbox-processing/source-scan-after-1280.png) | [view](docs/assets/design/inbox-processing/source-scan-after-360.png) |
| AI settings card of the local stack (no invoices) holding a confirmation of the first text: asks once for the inbox, without the key | [view](docs/assets/design/inbox-processing/settings-card-confirmation-before-1280.png) | [view](docs/assets/design/inbox-processing/settings-card-confirmation-before-360.png) | [view](docs/assets/design/inbox-processing/settings-card-confirmation-after-1280.png) | [view](docs/assets/design/inbox-processing/settings-card-confirmation-after-360.png) |

### Declaration import: consumption per stage and failure explanations

The card „Verbrauch je Importlauf“ (import screen and review screen, a kit `card` with an `h2`)
lists per run a `role="group"` block for each stage that made a call, in this order: „Dokumente
einlesen“ (the reading model) and „Informationen extrahieren“ (the extraction model), each with
the model name (wrapping), its tokens and its cost; then a „Gesamt“ block with the run total and
the runtime. Every block is a definition list that is one column up to 640 px and two columns
above, with the usage vocabulary of the total: „Eingabetoken“/„Ausgabetoken“ for provider-reported
usage; „Reservierte …“ while usage is unknown, with the sentence that the Reservierung stays in
the budget („Die Reservierung bleibt vorsorglich im Budget erfasst.“; nothing promises a later clarification, none happens); „Gemeldete …“ and „Konservativ erfasste …“ together when only part was reported;
„Tokenverbrauch unbekannt“ when nothing is known, without a cost row (there is nothing to price).
The cost reads „Geschätzte Kosten“ for reported
usage and „Konservative Kostenschätzung“ otherwise, in USD with at most six decimals, or „kein
Preis bekannt“ for a model without a price, never 0,00 USD. A stage that made no call has no block
(a text-layer document shows no „Dokumente einlesen“; a run that failed in reading shows no
„Informationen extrahieren“), and a failed run keeps what its calls consumed. A stage shows only
what its ledger entries report; whatever the run total holds beyond that (a reservation no entry
attributes, for example of a call that was cancelled) is a third block „Nicht zugeordnet“ with the
wording for reserved tokens, shown only while it is not zero, so that the blocks add up to „Gesamt“.
While the run is still open, that block says instead: „Reserviert für den Aufruf, der gerade läuft. Nach
dessen Abschluss wird der Verbrauch der Stufe zugeordnet.“
A run with tokens and no entry shows that block and the total. A run with neither a stage nor such a
remainder keeps the model name and the total as before. Nothing scrolls horizontally at 360 px.

The import status page's „Ergebnis“ card explains every failure code in German, in one
`role="alert"` paragraph under „Verarbeitung fehlgeschlagen.“: what happened, that the uploaded
original is kept and nothing was applied (“Das hochgeladene Dokument bleibt erhalten; es wurde
nichts übernommen.”), and what to do (choose another model in Einstellungen, import less, contact
the operator). The map lives in `pages/DeclarationImportPage.tsx` (`FAILURE_MESSAGES`); a code
without a text shows only “Der Import kann nicht fortgesetzt werden.”, never the code or English.
For `PROVIDER_INCOMPLETE` the reason reads „Die Antwort des Modells war länger als erlaubt und wurde
abgeschnitten.“ For `PROVIDER_RESERVATION_ESTIMATE_INVALID` it reads „Der Umfang einer Anfrage an
das Modell konnte nicht berechnet werden.“ Both retain the original-document sentence and direct the
user to the administrator to choose another model. The existing retry action remains available for
incomplete answers.

| Synthetic import on the test database | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Cost view before (one model, one total) | [view](docs/assets/design/declaration-cost/cost-before-1280.png) | [view](docs/assets/design/declaration-cost/cost-before-360.png) |
| Cost view after (reading, extraction, total) | [view](docs/assets/design/declaration-cost/cost-after-1280.png) | [view](docs/assets/design/declaration-cost/cost-after-360.png) |
| Failure before (raw code) | [view](docs/assets/design/declaration-cost/failure-before-1280.png) | [view](docs/assets/design/declaration-cost/failure-before-360.png) |
| Failure after (reading model cannot take images) | [view](docs/assets/design/declaration-cost/failure-after-1280.png) | [view](docs/assets/design/declaration-cost/failure-after-360.png) |
| Model answer cut short | [view](docs/assets/design/declaration-cost/incomplete-1280.png) | [view](docs/assets/design/declaration-cost/incomplete-360.png) |
| Request size could not be calculated | [view](docs/assets/design/declaration-cost/estimate-1280.png) | [view](docs/assets/design/declaration-cost/estimate-360.png) |

An inventory answer that does not fit the import's documents is explained the same way:
`UNKNOWN_INVENTORY_DOCUMENT` („Die Antwort des Modells nennt ein Dokument, das nicht zu diesem Import gehört …“) and
`MISSING_INVENTORY_DOCUMENT` („Die Antwort des Modells enthält nicht alle Dokumente dieses Imports …“) each end with
what to do: „Bitte starten Sie einen neuen Import. Besteht das Problem weiter, wenden Sie sich an den Betreiber.“ A relation
whose target matches none of the uploaded documents does not fail the import. The review screen („Teilungserklärung prüfen“) shows the
open issues that belong to no proposal in a card „Hinweise zum Import“ directly below the heading, before „Verbrauch je Importlauf“ (the `card`
of a group with an `h2` and the `.declaration-issues` list, one line per issue as „Hinweis: …“ / „Prüfen: …“; the card is
absent when there are none). A short total reads „Es fehlen Einheiten: Erfasst sind 2 Einheiten mit 550 von 1.000 Miteigentumsanteilen, 450 fehlen.“ With no units it reads „Es wurden keine Einheiten erkannt. Von 1.000 Miteigentumsanteilen ist keiner zugeordnet.“ Both wrap at 360 px. An unmatched relation hint names the document, the relation in plain words (ändert, ergänzt, verweist
auf), the other document as the answer names it, the page, and that the reference could not be matched to an uploaded
document. Synthetic import on the test database; nothing scrolls horizontally at 360 px:

| Inventory answer | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Before: the relation to a document that matches none of the upload failed the import (no text for the code) | [view](docs/assets/design/declaration-inventory/failure-before-1280.png) | [view](docs/assets/design/declaration-inventory/failure-before-360.png) |
| After: an inventory entry of a document outside the import fails it, with its German text | [view](docs/assets/design/declaration-inventory/failure-after-1280.png) | [view](docs/assets/design/declaration-inventory/failure-after-360.png) |
| After: the same relation reaches the review as a hint | [view](docs/assets/design/declaration-inventory/review-hint-after-1280.png) | [view](docs/assets/design/declaration-inventory/review-hint-after-360.png) |

When matched units share a number, review headings use the proposed number and usage, for example
„Einheit 1 (Wohnung): Nummer“ and „Einheit 1 (Stellplatz): Nummer“. The internal suffix stays hidden.
These captures use synthetic review responses.

| Unit field heading | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Before | [view](docs/assets/design/declaration-status/unit-field-before-1280.png) | [view](docs/assets/design/declaration-status/unit-field-before-360.png) |
| After | [view](docs/assets/design/declaration-status/unit-field-after-1280.png) | [view](docs/assets/design/declaration-status/unit-field-after-360.png) |

Unit headings, assignment rows, rule scopes, formulas and the correction editor share the same
labels. A unique number stands alone. For repeated numbers the review adds usage, location and
building part as needed, then „Eintrag 1“, „Eintrag 2“ in proposal order for any remaining
collisions. A heading adds the location only once. Labels follow corrections, including in an
open draft. Correcting a matched number that originally agreed with the stored number changes
the action from „Beibehalten“ to „Ändern“. An unresolved reference reads „1 (nicht eindeutig)“ or „99 (nicht im Import)“.

The JSON editor accepts every unit label in the import and preserves an unchanged unresolved
reference. A proposal with a reference shows „Einheiten stehen hier mit der Bezeichnung aus ihrer
Überschrift, zum Beispiel „2“.“ or, for an ambiguous reference, „Für „1 (nicht eindeutig)“ kommen
in Frage: 1 (Wohnung), 1 (Stellplatz).“ Suggestions omit rejected units. The card refuses an
ambiguous number with „Die Einheit „1“ ist nicht eindeutig. In Frage kommen: 1 (Wohnung),
1 (Stellplatz).“ An unknown label gets „Die Einheit „7“ gibt es in diesem Import nicht. Bitte
verwenden Sie die Bezeichnung aus der Überschrift einer Einheit.“ Approved rule cards show
the number at approval, for example „Einheiten G1“.

| Synthetic review and approved rule | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Before | [view](docs/assets/design/declaration-unit-scope-before-1280.png) | [view](docs/assets/design/declaration-unit-scope-before-360.png) |
| After | [view](docs/assets/design/declaration-unit-scope-after-1280.png) | [view](docs/assets/design/declaration-unit-scope-after-360.png) |

The decisions of the review screen („Teilungserklärung prüfen“) are saved one at a time. While a decision and the reload that follows it
run, the four buttons of every proposal („Akzeptieren“, „Korrektur speichern“, „Klärung anfordern“, „Ablehnen“) are disabled and the
text fields of the other proposals stay editable; the buttons come back when the page shows the new „Entwurfsstand“. The sentence „Der
Entwurf wurde parallel geändert. Aktuelle Daten wurden neu geladen; Ihre Korrektur bleibt erhalten.“ appears only when the server
refuses a decision because the draft changed elsewhere, for example in a second browser tab.
The button of the decision on record is disabled while the comment (and, for „Korrektur speichern“, the corrected value) is
unchanged, so a decided proposal does not offer the same decision again. A refusal that belongs to the comment (the
server answers `COMMENT_REQUIRED` for a rejection without a comment, or for „Klärung anfordern“) shows at the „Kommentar“
field in the field-refusal style („Bitte begründen Sie die Ablehnung im Kommentarfeld.“, „Bitte begründen Sie den
Klärungsbedarf.“), takes the focus and goes away with the next edit; no generic input message replaces it.
Each proposal card shows only its open notices, including the guidance on how to settle a blocker.
If the server refuses acceptance of competing values, the card asks the reviewer to correct or reject the proposal.
The decision and count stay as they were.
Under „Übernahme“ a closed approval shows the number of undecided proposals only when it is above zero
(„Es ist noch 1 Vorschlag ohne Entscheidung.“), open blockers, refusals from the approval plan and the preview's
line for each rule that still needs clarification. A line about a proposal starts with its card heading, as in
„Einheit 2 · Obergeschoss: Das belegte Zitat wurde auf der angegebenen Seite nicht gefunden.“
The underlined heading wraps on narrow screens. Clicking it or pressing Enter or Space scrolls the card heading
into view and focuses it. A scale mismatch links to the affected share or new unit and shows the fraction and
required denominator, for example „Einheit 1: 95.464/2.000.000. MEA-Nenner für das Objekt: 1.000.000.“
A scale change with missing shares links to the scale proposal and lists the units and both denominators.
A duplicate number shows each spelling once, as in „Mehrfach vorhanden: G1, g1.“
Hints use the current decisions and property scale to show only available decisions that still settle
the blocker or explain when none can help, so after rejection of „MEA-Nenner“ the scale notice points
to „MEA-Skala bestätigen“ where available, never to a correction of the share carrying the notice.
A line without a proposal shows the message alone with the relevant values. Preview-only lines appear exclusively under „Übernahme“. „Gesperrte Hinweise“ is named only when a blocker is listed, or when the
preview names no cause („Die Freigabe ist noch nicht möglich: Es gibt gesperrte Hinweise.“). After a decision the focus moves to
the caption „Entscheidung“ of the card, with a ring for the keyboard only.
The `.declaration-issues` lines („Freigabe gesperrt: …“) sit flush with the content of their card, with 8 px between lines.
Synthetic draft with three proposals, the reload after the first decision held back for 2.5 seconds; nothing scrolls horizontally at 360 px:

| State | Desktop (1280 px) | Mobile (360 px) |
| --- | --- | --- |
| Before: a second proposal accepted while the first decision reloads is refused with the sentence | [view](docs/assets/design/review-decisions/before-1280.png) | [view](docs/assets/design/review-decisions/before-360.png) |
| After: the buttons of the second proposal are disabled until the page shows the new Entwurfsstand | [view](docs/assets/design/review-decisions/after-1280.png) | [view](docs/assets/design/review-decisions/after-360.png) |


Provider selection uses the same settings card and shared select. „Adresse des Anbieters“ appears
for compatible APIs, with the hint „Die Adresse der Schnittstelle, zum Beispiel https://…/v1“ and a neutral example address as
placeholder; German copy explains local/self-hosted use and provider data
retention. The `ai-providers-*` captures below show the current frontend with synthetic API
answers, at 1280 and 360 px; a page taller than the window is shown whole.

| Provider selection | Desktop | 360 px |
| --- | --- | --- |
| Settings, OpenAI, nothing saved yet | [view](docs/assets/design/ai-providers-openai-1280.png) | [view](docs/assets/design/ai-providers-openai-360.png) |
| Settings, compatible API saved | [view](docs/assets/design/ai-providers-compatible-1280.png) | [view](docs/assets/design/ai-providers-compatible-360.png) |
| Declaration import, not set up | [view](docs/assets/design/ai-providers-import-not-set-up-1280.png) | [view](docs/assets/design/ai-providers-import-not-set-up-360.png) |
| Declaration import, set up | [view](docs/assets/design/ai-providers-import-ready-1280.png) | [view](docs/assets/design/ai-providers-import-ready-360.png) |


The AI settings card also provides „Zeitlimit pro Anfrage in Sekunden (optional)“.
An empty compatible value shows the 180-second default; explicit values persist for
the selected endpoint. Changing the provider or „Adresse des Anbieters“ resets the field. The form
uses the existing number input, help text and save confirmation.

Import and review pages show „Verbrauch je Importlauf“ with model identity, input
and output tokens, elapsed whole seconds, and provider-scoped estimated cost.
Complete provider reports use the normal token labels. Partial reports use
„Gemeldete …“ beside separate „Konservativ erfasste …“ totals. Reservation-only
runs use „Reservierte Eingabetoken/Ausgabetoken“ and explain that actual usage is
unknown; absent evidence and zero ledger counters show „Tokenverbrauch unbekannt“.
Active/failed status never turns a reservation into observed usage.
Unpriced historical runs show „kein Preis bekannt“ rather than a zero-USD amount.
The responsive definition list uses one column at 360 px and two on desktop.

| Timeout and usage | Desktop (1280 px) | 360 px |
| --- | --- | --- |
| Timeout empty, the default as placeholder | [view](docs/assets/design/ai-providers-timeout-default-1280.png) | [view](docs/assets/design/ai-providers-timeout-default-360.png) |
| Timeout saved, after a reload | [view](docs/assets/design/ai-providers-timeout-saved-1280.png) | [view](docs/assets/design/ai-providers-timeout-saved-360.png) |
| „Verbrauch je Importlauf“, priced models | [view](docs/assets/design/ai-providers-usage-priced-1280.png) | [view](docs/assets/design/ai-providers-usage-priced-360.png) |
| „Verbrauch je Importlauf“, no price known | [view](docs/assets/design/ai-providers-usage-unpriced-1280.png) | [view](docs/assets/design/ai-providers-usage-unpriced-360.png) |


The reservation-display correction uses the synthetic failed run with no provider
usage below. Before captures show the ambiguous token labels; after captures show
explicit reservations on both import and review screens at 1280 and 360 px.

| Reservation-only run | Desktop | 360 px |
| --- | --- | --- |
| Before | [view](docs/assets/design/ai-budget-reserved-before-1280.png) | [view](docs/assets/design/ai-budget-reserved-before-360.png) |
| Import after | [view](docs/assets/design/ai-budget-reserved-after-1280.png) | [view](docs/assets/design/ai-budget-reserved-after-360.png) |

### Declaration import: status page of a started import (#870)

A started import has its own page at `/teilungserklaerung/import/<id>`, the address of the upload wizard.
`pages/DeclarationImportPage.tsx` renders the wizard (steps „Ziel“ to „Ergebnis“, the upload form, „Import
starten“) for a draft only; every other status renders `components/declarations/DeclarationImportStatus.tsx`, and
an address that has not been read yet shows „Import wird geladen…“ (`role="status"`) instead of the form. The page
has no percentage and no `<progress>`: nothing on it is estimated, every figure is something the server recorded
(`GET /api/declaration-imports/{id}`: `status_label`, `started_at`, `steps`).

- The badge beside the title carries the server's `status_label` and is a status region (`role="status"`), so a change is
  announced; the label is said once, there is no second „Importstatus: …“ line, and the page never shows a stage name.
  The labels of statuses, steps and pass kinds come from the one table in `backend/app/declarations/progress.py`.
- Card „Import“: the target text of the wizard, the titles of the uploaded documents (a wrapping list) and
  „Gestartet: TT.MM.JJJJ, HH:MM Uhr“.
- Card „Verarbeitung“ (only while the response lists steps): an ordered list (`aria-label="Verarbeitungsschritte"`)
  with one item per step: a mark (lucide `Check` green = done, `LoaderCircle` in the primary colour and turning =
  running, `Circle` muted = waiting; the turning stops under `prefers-reduced-motion`), the label (bold unless the
  step waits) and a muted line with the state word „Erledigt“, „Läuft“ or „Wartet“, for the running step „seit {Zeit}“
  (counted on every second from the figure of the last answer, `formatElapsed`) and, after ` · `, the count when
  there is one („12 Seiten gelesen“, „2 Modellanfragen abgeschlossen“). The running item carries
  `aria-current="step"`. „Seiten lesen“ is listed only once a page was read, so a text-layer document has four
  steps. A queued import says „Wartet auf Verarbeitung“ and every step waits; a retry says „Neuer Versuch ist
  eingeplant“. „Sie können diese Seite schließen; der serverseitige Importstatus bleibt erhalten. Unter Meldungen finden Sie den
  Import wieder.“ stays while the import is processing; „Meldungen“ is a link (underlined) to `/meldungen`.
- Card „Ergebnis“ (an import that finished or ended): „Bereit für die fachliche Prüfung“ with the primary link „Zur
  fachlichen Prüfung“, „Übernommen“, „Abgebrochen“ or, for a failure, the `role="alert"` paragraph of the section
  above with „Erneut versuchen“ as before. A failed or cancelled import lists no steps.
- An import that finishes while the page is open shows every step done and the link for two seconds
  (`REVIEW_HANDOVER_MS`) and then opens „Teilungserklärung prüfen“; an address opened on an import that already waits
  for review goes there at once.
- At 360 px the cards are one column and long document titles wrap; nothing scrolls sideways.

Synthetic import on the test database (the fictional Lindenallee scan, processed by the offline worker with a held
call; before = the page of `main`, whose bar and raw stage name this replaces):

| State | Before, 1280 px | After, 1280 px | Before, 360 px | After, 360 px |
| --- | --- | --- | --- | --- |
| Waiting for processing | [view](docs/assets/design/declaration-status/queued-before-1280.png) | [view](docs/assets/design/declaration-status/queued-after-1280.png) | [view](docs/assets/design/declaration-status/queued-before-360.png) | [view](docs/assets/design/declaration-status/queued-after-360.png) |
| Extraction running (page read, one request finished) | [view](docs/assets/design/declaration-status/running-before-1280.png) | [view](docs/assets/design/declaration-status/running-after-1280.png) | [view](docs/assets/design/declaration-status/running-before-360.png) | [view](docs/assets/design/declaration-status/running-after-360.png) |
| Finished while the page is open | not shown (opened the review at once) | [view](docs/assets/design/declaration-status/finished-after-1280.png) | not shown | [view](docs/assets/design/declaration-status/finished-after-360.png) |
| Failed (text unchanged) | [view](docs/assets/design/declaration-status/failed-before-1280.png) | [view](docs/assets/design/declaration-status/failed-after-1280.png) | [view](docs/assets/design/declaration-status/failed-before-360.png) | [view](docs/assets/design/declaration-status/failed-after-360.png) |

### Meldungen (#871, #872)

„Meldungen“ is what the signed-in user is asked to look at, read from rows that already exist (no table of its own, no read
state). The first kind is the Teilungserklärung import the user started and that is not finished; the second is the Posteingang
batch the user uploaded that has a file waiting, processed or failed (#872; a failure is listed for 14 days from its latest failure, a file
whose evaluation waits for the organization's AI setup is at rest and none); nobody else is told about either, an administrator
included.

- **Entry** (`components/meldungen/MeldungenLink.tsx`, in the topbar of every page, in front of „Einstellungen“): a lucide `Bell`,
  the word „Meldungen“ and the count as a pill (`.topbar-count`). The word is hidden below 900 px like „Einstellungen“; the icon
  and the count stay, and the link keeps the accessible name „Meldungen, {n} offen“. The count is the number of rows of the list
  (`GET /api/meldungen`). `0` is shown (muted tag); a number the server has not told yet (before the first answer, or when the
  first request failed) is not shown at all, never as `0`. A count above zero uses white on forest.
- **List** (`pages/MeldungenPage.tsx`, `/meldungen`, every role): `h1` „Meldungen“, then one `card` row per Meldung (a link to its
  target, whole card clickable, primary border on hover): the title „Teilungserklärung einlesen“ (bold) with a `Badge` for the state
  on the right (wraps under the title at 360 px), what it is about (the property's name, or „Neues Objekt: {document titles}“, wrapping), and
  „Gestartet: TT.MM.JJJJ, HH:MM Uhr“ (muted; absent when no start was recorded). Newest start first, at most 50. Badge tones:
  waiting `default` („Wartet auf Verarbeitung“, „Neuer Versuch ist eingeplant“), running `primary` („Läuft: {step}“, taken from the
  status page's step labels, „Wird übernommen“), review `warning` („Wartet auf Ihre Prüfung“, leads to „Teilungserklärung prüfen“),
  failed `destructive` („Verarbeitung fehlgeschlagen“). Every other row leads to the status page of the import.
- **Posteingang batch row** (kind `INTAKE_BATCH`, same `card` and `Badge`): the title „Dokumentenstapel“ (the batch page's `h1`), the
  badge (waiting `default` „Wartet auf Verarbeitung“, running `primary` „Läuft“, failed `destructive` „Verarbeitung fehlgeschlagen“),
  the number of files („3 Dateien“, „1 Datei“), „Stufe: {stage}“ with the stage in the words of the batch page („Dateiprüfung“,
  „Dokumentvorbereitung“, „Auswertung“) and „Eingang vom TT.MM.JJJJ, HH:MM Uhr“ (the batch page's own phrase for the upload). The row
  leads to `/posteingang/{batch}`. A stage the table has no word for shows no „Stufe:“ line. The stage words are one table,
  `frontend/src/lib/intakeStages.ts`, which the batch page also reads; the rows of both kinds are sorted together, newest first.
- **States.** No answer yet: „Meldungen werden geladen…“ (`role="status"`). Empty: only „Keine Meldungen vorhanden.“ (`empty-hint`).
  A request that failed: „Die Meldungen konnten nicht geladen werden.“ (`role="alert"`, `error-text`) with „Erneut laden“; the last
  answer stays on screen when there was one.
- **Refresh.** The frame asks on every navigation, once more when an import page sees the import's status change, and, only while a
  Meldung waits or runs and the tab is visible, every 20 seconds (`MELDUNGEN_POLL_MS`), until a request fails (a session that ended,
  a server error) or the answer has not changed for 15 minutes (`MELDUNGEN_POLL_END_MS`, so an import that stays queued does not keep
  a tab asking); the next navigation, a status change an import page reports and showing the tab again ask once more. A user with
  nothing waiting or running causes no request between two navigations; there is no push channel.

The entry and the list read one answer (`MeldungenProvider` in `AppShell`). Which statuses are a Meldung, and every word they
say, come from `backend/app/declarations/progress.py` (the table of the status page); a test fails for a status without a decision. The
same holds for a Posteingang batch: which state of a file is a Meldung is `INTAKE_FILE_STATES` in `backend/app/services/meldungen_service.py`,
and a test fails for a status or stage of the batch page's function without a decision or without a word in `intakeStages.ts`.

Synthetic organization on the test database (the fictional Lindenallee imports in the four states; before = the frame of `main`,
which has no entry):

| Screen | Before, 1280 px | After, 1280 px | Before, 360 px | After, 360 px |
| --- | --- | --- | --- | --- |
| Objekte with four open imports (the entry with the count 4) | [view](docs/assets/design/meldungen/frame-before-1280.png) | [view](docs/assets/design/meldungen/frame-after-1280.png) | [view](docs/assets/design/meldungen/frame-before-360.png) | [view](docs/assets/design/meldungen/frame-after-360.png) |
| Objekte without an open import (the count 0) | none | [view](docs/assets/design/meldungen/frame-empty-after-1280.png) | none | [view](docs/assets/design/meldungen/frame-empty-after-360.png) |
| Meldungen: waiting, failed, waiting for review, running | none | [view](docs/assets/design/meldungen/list-after-1280.png) | none | [view](docs/assets/design/meldungen/list-after-360.png) |
| Meldungen without any | none | [view](docs/assets/design/meldungen/list-empty-after-1280.png) | none | [view](docs/assets/design/meldungen/list-empty-after-360.png) |
| Status page of the running import, with the way back | [view](docs/assets/design/meldungen/status-before-1280.png) | [view](docs/assets/design/meldungen/status-after-1280.png) | [view](docs/assets/design/meldungen/status-before-360.png) | [view](docs/assets/design/meldungen/status-after-360.png) |

Posteingang batches (#872): the same synthetic organization with one import waiting for review and four batches, uploaded and
processed on the test database (before = the same data with no source for batches, which is what `main` answers):

| Screen | Before, 1280 px | After, 1280 px | Before, 360 px | After, 360 px |
| --- | --- | --- | --- | --- |
| Objekte with one import and four batches (the count 5 instead of 1) | [view](docs/assets/design/meldungen/batches-frame-before-1280.png) | [view](docs/assets/design/meldungen/batches-frame-after-1280.png) | [view](docs/assets/design/meldungen/batches-frame-before-360.png) | [view](docs/assets/design/meldungen/batches-frame-after-360.png) |
| Meldungen: the import and four batches (waiting for the inspection, running at the preparation, running at the extraction, failed) | [view](docs/assets/design/meldungen/batches-list-before-1280.png) | [view](docs/assets/design/meldungen/batches-list-after-1280.png) | [view](docs/assets/design/meldungen/batches-list-before-360.png) | [view](docs/assets/design/meldungen/batches-list-after-360.png) |
| Row of a batch that waits for the inspection („Wartet auf Verarbeitung“, „Stufe: Dateiprüfung“) | none | [view](docs/assets/design/meldungen/batches-row-waiting-after-1280.png) | none | [view](docs/assets/design/meldungen/batches-row-waiting-after-360.png) |
| Row of a batch that is prepared („Läuft“, „Stufe: Dokumentvorbereitung“) | none | [view](docs/assets/design/meldungen/batches-row-preparation-after-1280.png) | none | [view](docs/assets/design/meldungen/batches-row-preparation-after-360.png) |
| Row of a batch that is extracted („Läuft“, „Stufe: Auswertung“) | none | [view](docs/assets/design/meldungen/batches-row-extraction-after-1280.png) | none | [view](docs/assets/design/meldungen/batches-row-extraction-after-360.png) |
| Row of a batch with a failed file („Verarbeitung fehlgeschlagen“, „Stufe: Dateiprüfung“) | none | [view](docs/assets/design/meldungen/batches-row-failed-after-1280.png) | none | [view](docs/assets/design/meldungen/batches-row-failed-after-360.png) |

### Hausgeld booking on the economic plan (#186, #1126)

A finalized plan that no correction has replaced shows a card with the button “Hausgeld buchen”
to writers only (read-only sessions, drafts and replaced plans do not see it). The button opens the
form below it and then reads “Hausgeld-Buchung schließen” (`aria-expanded`). The form books per unit
(owner decision of 2026-12-01 on #1051: one claim per unit and month, the full amount comes from one of its owners).
“Bankkonto” lists the active accounts of the plan's property; “Einheit” lists the units of the plan as
“<Einheit> – n offen” or “<Einheit> – alle gebucht”; months that wait on a draft are counted apart (“Einheit 2 – 10 offen, 1 Entwurf”,
“Einheit 2 – 2 Entwürfe”), months whose owner is unknown too (“Einheit 2 – 11 offen, 1 Eigentümer unbekannt”); a single unit is
preselected and the units come in natural order of their names. “Zahler” appears once a unit is chosen and lists the owners
of the unit in the plan period, in the order of their months; with one owner he is preselected, with several the page says
“Wählen Sie den Zahler, um die Monate zu sehen, die er schuldet.” (muted) and shows no month before one is chosen.
For the chosen unit and payer the table lists one row per month of the plan period that the payer owes (months owed by
nobody known are listed for every payer): a checkbox (every month
starts unticked, the user ticks what was paid; one explicit button above the table, “Alle offenen Monate auswählen” and then “Auswahl aufheben”, ticks or clears all open months of that payer), the month (“Januar 2026”) and, in one cell that wraps at 360 px, “Betrag (EUR) und
Wertstellung” as an editable amount input in the money-input format (`40,00`; comma and dot are
accepted, the request carries `40.00`) and a date input prefilled with the plan's due day. The amount is what the
unit's account still has open for the month: the unit's whole monthly amount (`40,00` for a co-owned unit, not half of it for
each owner), or the rest where payments already credited part of it (`20,00`). A booked
month shows the badge “gebucht” below its name, a disabled checkbox and no inputs (the plan's values
are not the booked ones) and is never sent. A month that is held by a Hausgeld payment that is still a draft (a draft holds a
unit's month only where its payer owes that month for that unit, whether it names the unit or none; whoever is chosen as the payer, Bernd's draft without a unit also holds the month of unit 2
when Carla is the payer; a draft of a payer who does not owe the month, such as a former owner's standing order that names the
unit, holds nothing and the month stays bookable) shows the badge “Entwurf” (`badge--draft`; with
“gebucht” side by side when both are true), a disabled checkbox and, instead of the inputs, “Entwurf unter „Zahlungen“ mit Monat buchen oder
verwerfen” (one sentence, the same whether or not the draft names a month: an earlier claim can take the receipt first, and the row carries no flag that tells the two apart, so the text says “mit Monat” and does not promise that booking
alone settles the month; at 360 px it wraps inside its cell); “Alle offenen Monate auswählen” skips it, and the server
refuses it (409, `HAUSGELD_MONTH_DRAFT`) if it is sent anyway, shown as the alert of the form: “Für Einheit 1 gibt es zum Monat 02/2026 bereits einen Zahlungsentwurf. Bitte buchen oder verwerfen Sie ihn unter „Zahlungen“, bevor Sie den Monat hier buchen.”
A draft that names no month (“Periode Jahr” and “Periode Monat” not both filled in) holds the month of its value date where its payer owes it, but
booking it without a period repays open refunds first and then pays the oldest eligible claim. The refusal explains how to assign a month or discard the draft.
“Für Einheit 1 gibt es zum Monat 03/2026 einen Zahlungsentwurf ohne Monat: Er wurde diesem Monat nur nach seiner Wertstellung zugeordnet, weil „Periode Jahr“ und „Periode Monat“ nicht beide ausgefüllt sind. Bei der Buchung gleicht die Zahlung zuerst aus, was der Eigentümer aus Rückzahlungen noch schuldet, und dann die älteste offene Forderung. Öffnen Sie den Entwurf unter „Zahlungen“, tragen Sie über „Bearbeiten“ Monat und Jahr ein und buchen Sie ihn dort, oder verwerfen Sie ihn und buchen Sie den Monat hier.”
A month whose due date falls in a gap of the ownership history
shows the muted text “Eigentümer unbekannt” in place of the inputs, a disabled checkbox and no amount (it is
not offered as 0,00); nobody can pay it, and “Alle offenen Monate auswählen” skips it. An amount of zero or less, more than two decimals or a
missing date marks the input `aria-invalid` and shows “Bitte geben Sie für jeden ausgewählten
Monat einen Betrag über 0,00 € und ein Wertstellungsdatum an.”; “Ausgewählte Monate buchen” stays
disabled until an account, a payer and at least one valid month are chosen and shows the count and the
total next to it. The app dialog names count, total, unit and payer (“12 Zahlungen über
zusammen 480,00 € für Einheit 2, gezahlt von Carla Brandt, buchen? Nach der Buchung sind die Zahlungen unveränderbar
(GoBD). Korrekturen sind nur als Stornobuchung möglich.”). Success shows a save confirmation with „Schließen“,
“12 Zahlungen über 480,00 € gebucht.” and the underlined link “Zahlungen ansehen” (payment list filtered by
account and type) and reloads the offer, so the months read “gebucht”. A refusal of the server shows
its German message as an alert (a payer who does not owe the month: “Anna Albers schuldet das Hausgeld der Einheit 2 für März 2026
nicht.”); after a conflict (409, for example a month booked meanwhile) the offer
is reloaded and the form starts unticked again with the real state, after any other refusal every
entry is kept for a retry. At 360 px the amount and the date
wrap inside their cell; the table container keeps `overflow-x-auto` as a fallback and the plan's own
tables are unchanged.

Synthetic records on the shared test database (twelve rows, a long owner name, Karl Weiß and Lena Roth
sharing unit 2 around a transfer on 1 July), 1280 and 360 px:

| State | Desktop | 360 px |
| --- | --- | --- |
| Before: finalized plan without the action | [view](docs/assets/design/hausgeld-booking/before-1280.png) | [view](docs/assets/design/hausgeld-booking/before-360.png) |
| After: form as loaded, nothing ticked | [view](docs/assets/design/hausgeld-booking/start-1280.png) | [view](docs/assets/design/hausgeld-booking/start-360.png) |
| After: “Alle offenen Monate auswählen” for Anna-Katharina Freifrau von Hohenzollern-Sigmaringen, January edited | [view](docs/assets/design/hausgeld-booking/form-1280.png) | [top](docs/assets/design/hausgeld-booking/form-360.png), [bottom](docs/assets/design/hausgeld-booking/form-360-end.png) |
| After: conflict, a month was booked meanwhile; the offer is reloaded and unticked | [view](docs/assets/design/hausgeld-booking/conflict-1280.png) | [view](docs/assets/design/hausgeld-booking/conflict-360.png) |
| After: booked (1280 px: Karl Weiß, 360 px: Lena Roth), offer reloaded | [view](docs/assets/design/hausgeld-booking/done-1280.png) | [view](docs/assets/design/hausgeld-booking/done-360.png) |
| After: buyer's open months from the transfer (Lena Roth, July to December, all ticked) | [view](docs/assets/design/hausgeld-booking/transfer-1280.png) | [view](docs/assets/design/hausgeld-booking/transfer-360.png) |
| Before (#566): January booked and a draft for February, the draft month is offered like an open one (Anna-Katharina Freifrau von Hohenzollern-Sigmaringen) | [view](docs/assets/design/hausgeld-booking/draft-before-1280.png) | [view](docs/assets/design/hausgeld-booking/draft-before-360.png) |
| After (#566): the same records, February shown as “Entwurf” without inputs and not tickable | [view](docs/assets/design/hausgeld-booking/draft-after-1280.png) | [view](docs/assets/design/hausgeld-booking/draft-after-360.png) |

Per unit (#1126), synthetic WEG „Wohnanlage Brandt“ (unit 2 of Bernd Brandt and Carla Brandt, 50 : 50, 40,00 EUR a month; unit 3 of
Bernd Brandt alone, 20,00 EUR a month; plan 2026, due day 1) on the shared test database, 1280 and 360 px. The states before are the
table above (one owner chosen, one row per owner and month):

| State | Desktop | 360 px |
| --- | --- | --- |
| After: form as loaded for the three units, no unit chosen | [view](docs/assets/design/hausgeld-booking/unit-brandt-start-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-start-360.png) |
| After: unit 2 chosen, two owners, no payer yet: the page asks for the Zahler and shows no month | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-choose-payer-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-choose-payer-360.png) |
| After: Zahler Carla Brandt, twelve rows of 40,00 EUR, nothing ticked | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-carla-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-carla-360.png) |
| After: January to March ticked, 3 Zahlungen · 120,00 € | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-ticked-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-ticked-360.png) |
| After: booked, January to March “gebucht”, “Einheit 2 – … – 9 offen” | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-booked-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit2-booked-360.png) |
| After: unit 3, Bernd Brandt preselected, rows of 20,00 EUR | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit3-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-brandt-unit3-360.png) |
| After: form as loaded for the data of the table above (Karl Weiß until 30 June and Lena Roth from 1 July in unit 2), no unit chosen | [view](docs/assets/design/hausgeld-booking/unit-transfer-start-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-transfer-start-360.png) |
| After: Lena Roth, July to December, all ticked | [view](docs/assets/design/hausgeld-booking/unit-transfer-lena-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-transfer-lena-360.png) |
| After: long owner name, unit 1 of Anna-Katharina Freifrau von Hohenzollern-Sigmaringen, all ticked | [view](docs/assets/design/hausgeld-booking/unit-transfer-long-name-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-transfer-long-name-360.png) |
| After: Karl Weiß, February a draft (its row reads “Entwurf unter „Zahlungen“ mit Monat buchen oder verwerfen”, wrapped at 360 px), April “Eigentümer unbekannt” (Karl until 31 March, Lena from 1 May) | [view](docs/assets/design/hausgeld-booking/unit-unknown-and-draft-1280.png) | [view](docs/assets/design/hausgeld-booking/unit-unknown-and-draft-360.png) |

„Mietkonto“, “Einheit (Hausgeld)”, unit 2 of „Wohnanlage Brandt“, 01.01.–31.03.2026 after the booking: Soll gesamt 120,00 €, Ist gesamt
120,00 €, Saldo 0,00 €, each month “ausgeglichen” ([view](docs/assets/design/hausgeld-booking/unit-mietkonto-unit2-1280.png)).

### Organization deletion: who can act and what each number counts (#778)

The banner, the deletion dialog and the Objekte list during the seven-day cooling-off say who can act and what a number counts; the
rules are in the Organization data section above. The captures use synthetic records on the shared test database: the organization
“Testverwaltung 778” with its administrator, the clerk Clara Klein, the properties „Wohnanlage Am Alten Güterbahnhof, Hinterhaus Süd mit
Gewerbeeinheiten“, „Sonnenweg 5“ and „Haus Lindenallee“, one attachment and one person without a retention duty. The dialog with many kinds
of records shows the real preview answer plus eight entities without a label of their own (bank_transaction 12, meeting 1, resolution 2 and
five more of one record each), added to the answer in the browser because the records that produce them were out of reach on the test stack;
the “Weitere historische Nachweise” lines are the sum of those eight (20), once per deadline. The export failure is a refused export
request (HTTP 500) in the browser.

| Screen | Before 1280 px | Before 360 px | After 1280 px | After 360 px |
| --- | --- | --- | --- | --- |
| Organisationsdaten after a failed export (before: “Organisation löschen” beside “Daten exportieren”; after: a section of its own below the import) | [view](docs/assets/design/organization-deletion-ui/before-data-card-export-error-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-data-card-export-error-360.png) | [view](docs/assets/design/organization-deletion-ui/after-data-card-export-error-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-data-card-export-error-360.png) |
| Deletion dialog, retention lines (before: “1 bis 31.12.2034”, “1 Personen”) | [view](docs/assets/design/organization-deletion-ui/before-deletion-dialog-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-deletion-dialog-360.png) | [view](docs/assets/design/organization-deletion-ui/after-deletion-dialog-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-deletion-dialog-360.png) |
| Deletion dialog for an organization with many kinds of records (before: the same “Weitere historische Nachweise” line again and again) | [view](docs/assets/design/organization-deletion-ui/before-deletion-dialog-many-records-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-deletion-dialog-many-records-360.png) | [view](docs/assets/design/organization-deletion-ui/after-deletion-dialog-many-records-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-deletion-dialog-many-records-360.png) |
| Banner during the cooling-off week, administrator | [view](docs/assets/design/organization-deletion-ui/before-banner-admin-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-banner-admin-360.png) | [view](docs/assets/design/organization-deletion-ui/after-banner-admin-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-banner-admin-360.png) |
| Banner during the cooling-off week, clerk (before: the revoke sentence without a way to revoke) | [view](docs/assets/design/organization-deletion-ui/before-banner-clerk-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-banner-clerk-360.png) | [view](docs/assets/design/organization-deletion-ui/after-banner-clerk-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-banner-clerk-360.png) |
| Objekte during the cooling-off week, administrator (before: every control active) | [view](docs/assets/design/organization-deletion-ui/before-objekte-cooling-off-1280.png) | [view](docs/assets/design/organization-deletion-ui/before-objekte-cooling-off-360.png) | [view](docs/assets/design/organization-deletion-ui/after-objekte-cooling-off-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-objekte-cooling-off-360.png) |
| “Löschung widerrufen” asks first (before: revokes at once) | none | none | [view](docs/assets/design/organization-deletion-ui/after-revoke-dialog-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-revoke-dialog-360.png) |
| Outcome after the revocation (before: the banner just disappears) | none | none | [view](docs/assets/design/organization-deletion-ui/after-revoke-outcome-1280.png) | [view](docs/assets/design/organization-deletion-ui/after-revoke-outcome-360.png) |
