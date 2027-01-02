# Master data and bounded selectors

Master-data editing, ending, deletion, and paginated selection.

## Shared selectors in responsive forms

At 360 px, shared selectors keep their control, arrow and keyboard focus within
the available panel width even when an option contains a long property name.
The option list retains the complete label; the saved name is unchanged. At
1280 px, standalone controls retain their natural width when it fits, and shared
forms keep their two-column layout.

This applies to Tasks, Letters, Reports, Costs, Special Levies, Meetings,
Resolution Register, Payments account filters, the expanded cost-creation form,
and document upload on person
details. Payment account labels retain both the account and property name.
The [browser regression](../../features/property_selectors.feature) checks
keyboard focus and layout in nine views and the expanded cost form at both widths.
It checks long and short options by exact ID and verifies the new-property form's column layout.
Costs and the expanded cost form use a saved gardening cost for each property;
the checks wait for the matching rows after selection, keeping the table populated
without relying on records from earlier scenarios.
Synthetic [before/after captures](../../DESIGN.md) show the affected selectors.

## Returning from a detail page

Properties, people, team rights and both building and contact data domain lists
store the search submitted with „Suchen“ in the current history entry. Each
submission replaces that entry. Reload and browser Back and Forward restore
the search from older entries only for the same user, organization and role.
Free text stays out of the
list address and links. The list discards an incoming `q` parameter.
Clearing the field, including with ×, immediately shows the unfiltered first
page. Opening the list from the navigation starts with an empty search.
Signing out replaces the current entry with the app’s start address. If the session
expires or the user signs out in another tab, the next reload opens the start page.

Opening a row and following the detail page’s back link restores the first
page of matches, including after visiting a unit and returning to its property.
Extra pages loaded with „Weitere laden“ and scroll position are not restored.
The same links preserve existing URL filters on payments, cost entries, meetings,
dunning notices, settlements and the bank account list. A detail opened directly
or in a new tab has no list address and links back to the unfiltered list.

## What a search finds

Every paged list and picker searches alike. The typed text has to stand somewhere inside one of the searched
fields: first, last or company name of a person; name, street or city of a property; number, location or
building part of a unit; last or first name of an owner; name or e-mail address of a user; the label of a
mandate, an accounting scope or a data domain; the reason of a grant.

The search is generous with German spelling:

- capitals do not matter: „ÄRMEL“ finds „Ärmel“;
- ä, ö, ü and accented letters count as the plain letter: „armel“ finds „Ärmel“, „andre“ finds „André“,
  and a typed „müller“ also finds „Muller“;
- ß counts as ss, both ways: „strasse“ finds „Oswaldstraße“, „straße“ finds „Strasse“;
- umlauts are also read as ae, oe and ue, in the field and in the typed text: „aermel“ and „mueller“ find
  „Ärmel“ and „Müller“, and „müller“ finds „Mueller“;
- a pair of letters is never read as one: „muller“ does not find „Mueller“, „baue“ does not find „Baum“;
- `%`, `_` and `\` are ordinary characters;
- a typed text of nothing but accents finds nothing.

The order of a list and its continuation cursors do not depend on this. There is no index and no database
extension for it: each search compares every row the list may show, so its time grows with their number. For
3,000 people one page of the person search took 45 ms with short names and up to 84 ms with three long fields
full of umlauts, against about 30 ms for a plain `ILIKE` (PostgreSQL 16 on a development machine, as the
application role under row security, median of 7).

`matches()` in `backend/app/repositories/search_fold.py` does both sides, the typed text and the column.
`backend/tests/test_search_fold_guard.py` fails on a `like`, `ilike` or comparable comparison written beside
it. Two searches live in database functions and stay as they were: „Originale suchen“ under the source
admission review finds a title only as written (ignoring capitals), and „Nach Dokument-ID suchen“ under the
source classification finds an ID, which has no umlauts.

## Bounded master-data selectors

`GET /api/properties/page`, `/api/persons/page`, `/api/users/page` and
`/api/units/page` return `{items, next_cursor}`. `limit` defaults to 50 and must be
1–200. `q` is a search string of at most 100 characters
([What a search finds](#what-a-search-finds)). Units optionally filter by `property_id`.
Pages sort by the display key in German alphabetical order (DIN 5007-1).
For example, Adler, Ärmel, Oswald, Özdemir and Zimmermann appear in that order.
Case breaks ties after letters and accents, with lowercase first. Equal keys
sort by UUID. Digits compare one at a time. The key of `/api/persons/page` and
`/api/owner-profiles/page` is the person's name (below); both search the first name,
the last name and the company name.

Continuation cursors are signed, expire after 24 hours and are bound to the
organization, actor, endpoint, search and filter. Invalid/reused cursors return
422. Cursors issued before the switch to German order, and cursors of the two
pages of people issued before companies stood under their names, return 422
with „Die Liste kann an dieser Stelle nicht fortgesetzt werden. Bitte laden Sie
die Liste neu.“ Start again from the first page.
Each request reevaluates current database visibility; a cursor is not an
access grant or a frozen database snapshot. Existing list endpoints keep their
response shape while their consumers migrate incrementally.

PostgreSQL uses `de-DE-x-icu` only for page ordering and cursor comparisons.
An ICU upgrade can reorder pages and log a collation version mismatch. No
index, constraint or stored value depends on this page order. After checking
the upgrade, `ALTER COLLATION "de-DE-x-icu" REFRESH VERSION` clears the warning.

Property/person/user pages use the new contracts. The property selector on bank
accounts searches a bounded page and preserves an existing selection by fetching
that one property's detail. Late responses from a previous query are discarded.
Bank-account display names use a tenant-filtered join instead of loading every
property. Mobile tables scroll inside their own container.

Verification: four PostgreSQL API paging tests passed, including 55 equal names,
50→5 continuation, bounds, tampering, query/organization mismatch and empty
foreign results. Frontend hook tests cover continuation deduplication and stale
responses; affected frontend modules passed 32 tests. Lint/build passed (the
existing approximately 569 kB bundle warning remains). Independent review found
no additional paging issue. Synthetic browser checks passed for 50→55 unique
rows, user list, empty contact search, selected property retention and 390 px
mobile layout.

Reproduce with the disposable pytest seed and
`make test-browser PYTEST_ARGS="-q -k property_listing"`: the journey in
`features/property_listing.feature` checks search, return and clearing with four properties.
The other scenarios create 55 equal-name properties through the API World and
check paging, the bounded bank-account filter with its retained selection and
the empty contact search. `features/user_creation.feature` covers the user list.
No installation, deployment or external account is required.

## Order of unpaged lists and pickers

Lists and pickers without paging come in a stated order from the server, names in the same German
order as the pages:

- persons, tenants, owners and service providers by the person's name (below);
- leases, deposits, open items and reminder candidates by the tenant's name; the SEPA tenant picker and
  preview, the e-mail recipients of a document, the owners and pages of an invitation and the owner inputs
  of a WEG statement by name;
- the suggestions for one bank receipt by confidence, then by name;
- properties, management mandates, bank accounts, meters and users by name, unit numbers in natural
  order (2 before 10);
- letters newest first, the letters of one run by recipient; settlements, receipts and ownership rows
  oldest first;
- the sources of a rule or fact of the building knowledge and the links between its documents by document title;
- the proposals of a declaration import by their heading: units by number in natural order, rules by title,
  assignments by designation, document relations by the title of their document and then of the target;
  legal references, property fields and a new MEA scale, headed by words of a fixed list, follow;
- the co-owners of one unit in a special levy and as landlords in a lease contract or letter by name, the
  meters of a handover protocol by meter number.

A person is ordered by last name, then first name. Last names with the same base letters count as equal, and the
first name decides: „adler“ and „Adler“, „Schäfer“ and „Schafer“, „Straße“ and „Strasse“. „Schaefer“ is another
spelling and comes before „Schäfer“. Case, umlauts and ß decide only between people whose first names are equal too;
the id ends every order.

A company is a person with a company name („Firma“); a company name of spaces only is none. Every list and picker
calls it by that name with its contact after it, „Müller Hausbau GmbH (Zacharias Zimmer)“, or by the company name alone
when it has no contact. It stands under the company name, and companies of one name follow each other by the contact's
last name, then first name. Everybody else is called „Vorname Nachname“. So a list always shows what it is ordered by.

One function gives the name and the key together: `person_name()` in `backend/app/repositories/person_repo.py`.
`person_name_key()` and `person_name_order()` are its key as SQL, for the lists that answer ids; the pages build the same
name with `personName()` in `frontend/src/lib/personName.ts`. A picker that adds a unit or a date starts with the name.
`backend/tests/person_names.json` holds people of every kind with their names, in order, and the tests of both sides read
it: `backend/tests/test_person_names.py` walks every route that lists people and compares the names it shows with that
order, and fails for a function that orders or names people, or a typed answer that refers to them, and is in no list of
the test; `frontend/src/lib/personName.test.ts` fails for a page that joins the parts of a name itself.

A letter, a contract, an invitation and an e-mail's PDF are addressed to the company without its contact
(`person_addressee()`). Refusals and other documents that name one person at a time still have their own wording (#1222).

The SEPA file keeps the order of the tenant ids and names the contact as debtor, and an issued unit reminder keeps the
order of owners it was issued with. The list of issued letters shows the recipient as the letter names it and is ordered by
the person's present name.

`backend/tests/test_list_order_guard.py` reads the source of `backend/app/`. It follows a sort key through the
variables, labels and functions of its file and through every function that orders by a parameter, such as
`list_all()`, to its calls. A key that it cannot follow fails like a wrong one, for example a function or constant
of another file, however it is used. The guard fails, unless the place is listed there with its reason, for

- a statement, or a list built inside one value (`array_agg`), that is read as more than one row and has no
  `ORDER BY` of its own; a statement it cannot follow counts as one without an order;
- `order_by()`, an SQL `ORDER BY` or a call of such a function that sorts a name by the database's default order. Every
  text column of the models is a name unless `CODES` in the guard lists it as a code or key;
- one of these whose first key is or can be an id, foreign keys included, or a stable or subject key, whose text
  holds such things as `unit:10`; also in a statement that locks its rows;
- a `sorted()` or `.sort()` whose key, or whose elements where it has no key, reach a name or fold a text;
- a route that calls a repository function listed as an exemption.

It cannot see these, so a review has to:

- a name in a variable, a field or an SQL alias that is called like something else;
- the elements of a list that is sorted as they are or by position, unless the function that sorts it builds them as a
  literal or a comprehension or with `append`, `add`, `insert`, `extend` or `update`;
- a Python sort by an id, and an order made in another way, for example with `heapq` or inside a database function;
- a service between a route and an exempted repository function;
- whether the stated order is the right one for the reader, for example a date or a yes/no value where a name is
  expected;
- the letters of a unit number: `unit_number_order()` compares digit runs by value and letters by the
  database's default order, capitals first;
- an answer without a response model that refers to people by an id, for example plain dicts with `person_id` in the
  order of their creation: `test_person_names.py` looks for references to people in typed answers only.

## Deleting unused erroneous entries

T56 introduced this workflow.

In property, unit, and person details as well as on a lease, there is an explicit delete dialog
for users with write permission. Without incoming references
and with current source-prepare permission, exactly the chosen record is
removed; linked data is never deleted along with it. For references, 409 states
the reason, for example a lease or a rent history. Source approvals,
creation/import receipts, audit, and saved financial snapshots
are also protected references. Existing RLS/privacy locks remain authoritative.
A person with a tenant/owner/vendor profile is already referenced.
The [UI-only acceptance](../../DEPLOY.md#unused-master-deletion-t56-local-head-0137) verifies cancel,
actual deletion of an empty unit, and the visible lease reason of a
used unit after desktop/phone reload; original leases remain identical.

## Editing and ending master data

T55 introduced this workflow.

Bank accounts can be renamed under **Bankkonten → Bankkonto bearbeiten** (bank accounts → edit bank account) and,
after explicit confirmation, ended or reactivated. Historical transactions
remain visible; inactive accounts are not a source for new payments, imports,
or SEPA suggestions. A pure rename changes no SEPA mandates.
IBAN/BIC that have already been used are protected: create a new account instead.
Exact reversal corrections of booked originals remain possible even after ending.

Vendor details can be edited and ended with contact-prepare permission;
new costs may not select inactive vendors. An admin can
edit/end management mandates, but cannot rewrite a definition already
bound by financial scopes (409). This does not concern SEPA mandates.
Properties have optional **Baujahr** (year built) and **Gesamtfläche (m²)** (total area); the area is stored as
Decimal, not invented from units. Empty entries remain unknown.
The **PLZ** of a property is five digits or empty, stored trimmed. Creating or changing it to anything else answers
422 with `{code: "property_zip_code_invalid", field: "zip_code", message}`; the form shows “PLZ ungültig: Eine
Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115.” under the field and keeps every other entry. A PLZ saved
before the rule stays as it is until it is changed (`PUT` with the unchanged value passes). The CSV master data import
reports a wrong PLZ on its line in the preview (`zip_code`); street and city are not checked.

A **person** is checked too: the PLZ needs at least one digit and only letters, digits, spaces and hyphens (a person has
no country field, so foreign postal codes pass). A person's IBAN can come from any country. Ignoring whitespace, it
must have 15 to 34 characters, begin with two letters and two check digits and pass the mod-97 check. A German IBAN
has 22 characters and only digits after DE. A BIC has 8 or 11 characters; each may be empty. `POST /api/persons` and `PUT /api/persons/{id}` answer 422 with
`{code: "person_<field>_invalid", field, message}` and the form shows the message under the field. A value saved before
the rule stays until it is changed. The CSV master data import carries no IBAN or BIC and reports a wrong PLZ of a
person on its line.

A pair of dates in the wrong order is refused with a sentence that names it: the Leistungszeitraum of a cost or an invoice
review, the end of a management mandate, a lease or an ownership, and the „Stichtag (bis)“ of a Vermögensbericht.
The [UI-only acceptance](../../DEPLOY.md#editable-master-metadata-t55-local-head-0136) verifies the real
rename, 1984 / 1.234,56 m² and unchanged sources after desktop/phone reload.

To rename a unit, open the property and select **Bearbeiten** in the unit row.
If **Nummer \*** exceeds 50 characters, the form keeps the entered name and shows
“Die Bezeichnung darf höchstens 50 Zeichen lang sein.” below the field. Shorten
the name and select **Speichern** again.
