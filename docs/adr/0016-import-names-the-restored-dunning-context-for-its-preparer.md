# ADR 0016: The import names the row it restores, so its guard accepts the archived preparer, reviewer, creator or grantor

- Status: accepted for the preparer of a dunning context, the reviewer of a scope binding, the creator of a contact data domain and the grantor of its grants, the grantee, the revocation and the creation time of a contact data grant, and the actor of a property creation receipt and of a CSV master-data import batch, and for reserve movements and payouts
- Date: 2026-11-20 (reviewed scope bindings: 2026-11-22; contact data domains and grants: 2026-11-23; their grantee, revocation and creation time: 2026-11-23; creation receipts and CSV import batches: 2026-12-10, reserve movements and payouts: 2026-12-29)
- Issues: [#694](https://github.com/itskeKs/verwalino/issues/694) (dunning context), [#716](https://github.com/itskeKs/verwalino/issues/716) (scope binding), [#817](https://github.com/itskeKs/verwalino/issues/817) (contact data domain and grant, creator and grantor), [#851](https://github.com/itskeKs/verwalino/issues/851) (contact data grant, grantee, revocation and creation time), [#750](https://github.com/itskeKs/verwalino/issues/750) (creation receipt and CSV import batch), [#1506](https://github.com/itskeKs/verwalino/issues/1506) (reserve ledger); first bullet of "Where the rule does not carry over by itself" in [ADR 0015](0015-import-writes-the-importer-into-actor-bound-columns.md)

## Context

`dunning_scope_context.created_by` records who prepared a notice, and `protect_dunning_context`
(0039) requires it to be the signed-in user. A clerk's notice was refused at import (sqlstate 42501):
its preparer is an inactive placeholder. Writing the importing administrator there, as ADR 0015
does for a task creator, would state that they prepared a notice they did not.

`accounting_scope_binding.reviewed_by` records who reviewed a classification, and the insert policy
`scope_insert` (0032) requires it to be the signed-in user. A clerk who books a payment on a
classified bank account is its reviewer (the trigger `bind_new_payment_to_account` records the
clerk), and a second administrator may classify an account. An archive that holds such a binding was
refused at import, regardless of row order (sqlstate 42501, entity `accounting_scope_binding`). The
importing administrator did not review the classification either.

`person_data_domain.created_by` records which administrator prepared a contact's data domain and
`person_data_grant.granted_by` who granted it, and the trigger `protect_person_data_setup` (0068)
requires each to be the signed-in user. A domain or grant that a second administrator made was refused
at import (sqlstate 42501, "Domain actor mismatch", entity `person_data_domain`), and so was every
domain beside the living source organization, where no archived address is the importing
administrator's. The importing administrator neither prepared the domain nor granted it.

`person_data_grant` also records whom a grant is made to, whether it was revoked and when it was made. The same
trigger takes a new grant only unrevoked and only for an active member, and stamps `created_at` with the clock at every
insert. After an import the only active member is the importing administrator, so an ordinary grant to a clerk, a grant
that was revoked again and a grant whose expiry had passed were refused at `person_data_grant` (sqlstate 42501; the
expired grant through the table's `expires_at > created_at`, which the new stamp broke), also when the importing
administrator made them.

`property_creation_receipt` records which user's request created a property in the form, and
`master_import_batch` which user's CSV master-data import created which properties, units and
persons; `master_delete_reference_kind` (0137) refuses to delete a record one of them names ("Ein
unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag
fest. Er kann deshalb nicht gelöscht werden."). The insert policies
`property_creation_insert` (0061) and `master_import_insert` (0134) require `actor_user_id` to be
the signed-in user. The import left both tables out (#689), so the restored records could be
deleted; restoring them as the importer would record a request the importing administrator did not
make, and their archived actor is a placeholder whenever the importing administrator does not carry
the archived address (owner decision of 2026-12-01 on #750: restore them with the archived actor).

## Decision

1. The preparer stays the archived preparer: `created_by` of a restored context is the account the
   import maps the archived preparer to (the inactive placeholder of a clerk or second administrator),
   never the importer. No column and no second place records a preparer.
2. Migration 0195 gives the condition `created_by = signed-in user` of `protect_dunning_context()`
   one alternative: the import is restoring this very row. The import says so in the
   transaction-local setting `app.organization_import_dunning_context` (JSON `notice_id` and
   `created_by`), set around that one insert and reset after it, like
   `app.organization_import_registrations` (0147). Only `organization_import_service.py` sets it;
   a test fails when the name appears elsewhere under `backend/app`.
3. The reviewer of a scope binding stays the archived reviewer in the same way: `reviewed_by` of a
   restored binding is the account the import maps the archived reviewer to (the inactive
   placeholder of a clerk or second administrator), never the importer. Migration 0200 gives the
   condition `reviewed_by = signed-in user` of the policy `scope_insert` exactly one alternative:
   the function `import_restores_scope_binding(id, organization_id, reviewed_by)`. The import says
   so in the transaction-local setting `app.organization_import_scope_binding` (JSON `binding_id`
   and `reviewed_by`), set around that one insert and reset after it, and only
   `organization_import_service.py` sets it (the same test guards it). The check is a policy, not a
   trigger, so a function carries it; it answers false, and never raises, for a setting that is
   missing, empty, malformed or of another shape, so the policy refuses with its own error. The
   policy stays as written for every other write.
4. The creator of a contact data domain and the grantor of its grant stay the archived accounts in the
   same way: `created_by` of a restored domain and `granted_by` of a restored grant are the accounts the
   import maps the archived creator and grantor to (the inactive placeholder of a second administrator),
   never the importer. Migration 0201 gives the condition `created_by = signed-in user` of the trigger
   function `protect_person_data_setup()` one alternative, and the condition `granted_by = signed-in
   user` of its grant branch one alternative: the function `import_restores_person_data(kind, row,
   organization, actor)`. The import says so in one transaction-local setting per table,
   `app.organization_import_person_data_domain` (JSON `domain_id` and `created_by`) and
   `app.organization_import_person_data_grant` (JSON `grant_id` and `granted_by`), set around that one
   insert and reset after it; a table's guard reads only its own setting, and only
   `organization_import_service.py` sets either (the same test guards both). The check is a function
   the trigger calls, so that a setting that is malformed or of another shape answers false instead of
   raising a cast error before the trigger can refuse; the runtime role cannot call it, only the
   trigger function, which runs with its owner's rights, does. The trigger stays as written for every
   other write, UPDATE and DELETE included.
5. A contact data grant is restored as the archive has it: its grantee (the account the import maps the archived user
   to, usually an inactive placeholder), rights, reason, expiry and revocation unchanged, and the time it was made.
   Migration 0202 gives three conditions of the grant branch of `protect_person_data_setup()` one alternative each,
   each for the one row the import names, in the setting 0201 introduced: `app.organization_import_person_data_grant`
   now names the grant, its grantor and its grantee (JSON `grant_id`, `granted_by`, `user_id`) and is set for every
   grant, because a grant by the importing administrator may still be a grant to a placeholder, revoked or expired.
   One setting authorises one primary-key row. The function `import_restores_person_data` gets two more kinds:
   - `grantee` replaces "the grantee is an active member" for the named grantee, who must be a placeholder of the
     organization. The placeholder needs no membership row: the import inserts memberships in no fixed order relative
     to grants, and an account that cannot sign in holds no role either way.
   - `history` replaces "the insert is unrevoked" and "`created_at` is stamped with the clock": the grant the setting
     names keeps its `revoked_at` and `revoked_by` and its archived `created_at`. No account is involved; `revoked_by`
     is any account of the organization (the composite foreign key sees to that), because who revoked is history and
     revoking gives nobody a right. This is also where the expired grant was refused: the table's CHECK
     `expires_at > created_at` is right and stays, and holds again as it did in the source once the stamp stops
     moving `created_at`. A grant the import does not name is stamped as before.
   Both kinds check, like the other two, that the setting names this row and that the signed-in user is an active
   administrator of the organization; a missing, empty or malformed setting answers false and never raises. The
   access function `has_person_data_capability` is untouched (see "What a restored grant means").

6. A property creation receipt and a CSV master-data import batch keep their archived actor in the
   same way: `actor_user_id` of a restored row is the account the import maps the archived actor to
   (the importing administrator when they carry the archived address, otherwise the inactive
   placeholder), never the importer otherwise. Migration 0234 gives the condition
   `actor_user_id = signed-in user` of each insert policy, `property_creation_insert` and
   `master_import_insert`, exactly one alternative: the function
   `import_restores_receipt(receipt, organization, actor, request_key)`. The import says so in one
   transaction-local setting per table, `app.organization_import_property_creation_receipt` and
   `app.organization_import_master_import_batch` (JSON `actor_user_id` and `request_key`), set around
   that one insert and reset after it. Neither table has an `id` column; the actor and the request
   key are its primary key within the organization, so the setting names one row. Each policy passes
   its own table name, so a table's guard reads only its own setting; an unknown name, a missing,
   empty or malformed setting answer false and never raise. Only `organization_import_service.py`
   sets either setting (the same test guards both). The receipt's property and the identifiers in the
   batch's result are the restored records; the request key is renewed like every request identifier
   of an import. The import can restore only what the archive holds, and a receipt is read only by its
   own actor (`property_creation_read`, `master_import_read`) while the export reads under the
   exporting administrator's row-level security. So migration 0234 gives the actor condition of each
   read policy exactly one alternative as well, `organization_export_reads(organization)`: true only
   while the transaction-local setting `app.organization_export` names this organization and the
   signed-in user is an active administrator of it. Only the export sets it, around its one snapshot
   statement (a test guards that); every request, screen and route still reads a receipt of its own
   actor only. A batch that names a record the exporting administrator may not export is carried with
   the rows (without their CSV line numbers) and recounted counts of the records the archive holds,
   instead of being left out with the refusal of all its records.

7. The import names every reserve ledger entry in `app.organization_import_reserve_ledger_entry`
   (`entry_id`, `created_by`) and each payment carrying reserve cost evidence in
   `app.organization_import_reserve_payout` (`payment_id`, `cost_entry_id`). Each setting lasts for
   one insert. Only that row can defer decisions that depend on the period's later state, subsequent
   corrections or the order of siblings. After statements, bindings and payments come the ledger rows.
   Each waived check has a [restored-state invariant](../operations/organization-export.md) or
   a proof that the marker or another invariant covers it. A test compares the labels in both
   installed guards with this list of checks and their proofs before release.

## What a guard must still check

For reserves the signed-in user must be an active administrator of this organization. The entry's
creator must be that administrator or a same-organization inactive placeholder with password `!`.

The property of the row must have been inserted by the current transaction, and so must the property of
every cost item in the correction chain of the named one, in both directions: its row version carries the
current `xmin` and an `updated_at` other than `now()`. `xmin` alone also fits a committed property that the
transaction updated. So revision 0256 sets `updated_at` to `now()` on every UPDATE of `property`, whatever the
statement sets, while a restored property is inserted with its archived value. A property inserted inside a
savepoint is not recognised; the import uses none.

The property is the root because everything a waived check looks at hangs on it: its statements, payments and
unit contributions, the entry a counter-entry names and the payment a funding link names. A confirmed cost item,
a booked payment and a finalized statement are never deleted, never change their property and hold it by
`ON DELETE RESTRICT`. So a property that has one cannot be replaced, and none of them can be moved into a new
property. A committed draft statement can be moved into one, but its entries keep the property they name. Only a
correction chain leads into another property, so it is checked item by item.

Reserve ledger entries do not hold their property that way, because their foreign key is checked at the end of
the statement. A committed property that only movable rows, such as draft statements, and reserve entries refer
to can therefore be deleted and inserted again in one statement, its drafts moved away and back, and then passes
as a new one. Asking its entries for the current `xmin` would not close this: the erasure of a contact's name
rewrites every reason that holds the name and so gives those entries that `xmin`.

A marked positive adjustment can take the funding of a cost chain below zero, which the live rules never do. A
link made after it would hand that room to a committed cost item. So revision 0256 also refuses every insert and
update of a cost item while the item, the successor it names or an item that names it stands in a chain funded
below zero (`reserve_cost_chain_negative`). Every write counts, not only one of the link: an unconfirmed item can
give its ID to another item within one statement, which then takes over the links that name it.

Raw SQL as `app_rw` can therefore not use a marker for a row in a committed property that it has not replaced as
above: no counter-entry to a frozen or a draft movement, no funding link to a booked payout, no opening,
withdrawal, adjustment or payout, also not through a new statement or a new or corrected cost item. Updating the
property first does not help.

Signed in as an active administrator it can still do the following.

- Insert a new property with a chosen `updated_at` and invent a reserve history in it in the same transaction,
  as the import does, also in the name of an inactive placeholder. The guards skip the checks that depend on order
  and on sibling rows there, so its funding can exceed gross amounts or be negative. The import's own checks of
  the restored state do not run for such SQL.
- Do the same in a committed property that it replaces as above. No confirmed cost item, booked payment or
  finalized statement of it was committed before, but reserve entries may have been, such as an opening, and the
  new rows then add to that ledger.
- Link a cost item of a new or replaced property to a committed one afterwards when its chain is funded at zero or
  above. The movements of both then count in the limits of either, as after any correction.
- Make a second payout on a committed cost item. The trigger judges whole chains as they stand before a write and
  does not bound one item inside a chain. A take-back on an item after its link, or a split at an unconfirmed item,
  can therefore leave the committed item with less funding than its own movements. No marker is needed for this,
  and revision 0255 accepts it too: let an item whose withdrawal an adjustment cancels name the committed one as
  its successor, then take the withdrawal back. The funding of the committed item falls by that amount, and a new
  payout fits.

RLS, scope access, property, period dates, component and counter-entry shape, payment facts,
confirmed cost, individual gross limits and accepted registered resolution checks remain in force.
Only the guards can execute the private definer function. A missing or malformed marker grants nothing.

For the other archived actors the guard checks the following conditions.
- it names this row and this actor, not merely that an import is running;
- the actor is an account of the same organization that cannot act: inactive with the unusable
  password `!` the import writes (a colleague deactivated in the user list keeps their password);
- every other condition holds for the signed-in importing administrator: for a dunning context the
  organization, selected scope, live `prepare` grant and a context before its notice; for a scope
  binding the organization, a live `prepare` grant on the scope, the origin `REVIEWED` and, in
  addition, that the signed-in user is an active administrator of the organization (the import is
  administrator-only; a clerk's `prepare` grant is not enough); for a contact data domain the
  organization and an active administrator of it, for a grant in addition that its grantor is the signed-in
  user or the placeholder the setting names, and that its grantee is an active member or the placeholder the
  setting names; a revoked grant and the archived `created_at` only for the row the setting names; for a creation
  receipt or a CSV import batch the organization, the role administrator or clerk and, for a receipt, the `prepare`
  right on its property, and in addition that the signed-in user is an active administrator; UPDATE and DELETE stay
  refused.

## What it does not cover

- Reserve markers do not authorize updates, deletions or changes to Storno links. The funding and
  unit checks can admit amounts that only another split of the same totals could produce. A forged
  history with matching audit events, times and checksummed snapshots can also pass.

- Scope grants and attachments still take only the importer's own account; each needs its own guard
  under the checks above.
- A grant to a colleague who was deactivated in the user list and keeps their password (no placeholder) is refused, and
  so is a grant to an account of another organization. That is a case of a direct insert, not of an import: an archive
  that names the sign-in address of an account the target organization already holds, other than the importing
  administrator's own, is refused before any row is inserted (`IMPORT_USER_ADDRESS_HELD`, `organization_import_service.py`,
  `test_import_refuses_an_archive_that_names_a_colleagues_address`), so no grant is restored to an account that keeps its
  password (`test_a_grant_to_a_colleague_the_target_already_holds_is_refused_with_the_whole_import`). The import used to set
  such an account inactive with the unusable password `!` and restore the grant to it, which locked a living colleague out
  ([#819](https://github.com/itskeKs/verwalino/issues/819)). Normal writes are as
  strict as before: a new grant needs an active member as grantee, is inserted unrevoked and is stamped with the clock.
- The restore does not reactivate anybody and writes no password: reactivating a placeholder is an administrator's
  act on the user page ([#851](https://github.com/itskeKs/verwalino/issues/851) leaves it out of scope).
- The trigger writes its own audit event for the restore insert (`person_data.domain_prepared` or
  `person_data.grant_prepared`) and names the signed-in importing administrator as actor of that act. For a grant
  restored as revoked it is the same `person_data.grant_prepared` event, never a `person_data.grant_revoked`. The
  archived events, which keep the archived actors (a revocation included), are restored beside it; no actor column of
  the row is affected.
- A binding of the origin `PROVEN_LEGACY` names the user who reconciled it as `reviewed_by` (0040),
  but the policy takes only `REVIEWED`, so an archive with such a binding is still refused; that is
  unchanged.
- A placeholder is recognised by that convention (inactive, password `!`), not by a dedicated column.
- Code that set a setting could attribute a context, a binding, a domain or a grant to a placeholder,
  never to an active user or another organization, and a binding, a domain or a grant only from an
  administrator's session; the one-writer test is the guard.

## What a restored grant means

The access function `has_person_data_capability` answers for the signed-in user: an active member with a membership
role, a live grant (`revoked_at IS NULL`, `expires_at` absent or in the future) that holds the capability. It is
unchanged, so the grants this ADR restores mean, per case:

- A grant to a placeholder gives no access while the account stays deactivated. The account is inactive, which the
  function reads as no role, and no session of it is accepted; its password is the unusable `!`. An administrator can
  reactivate it on the user page (`PATCH /api/users/{id}` with `is_active: true`, the placeholder has its archived
  membership). Reactivation sets no password and the unusable one still matches nothing, but the account is then
  reachable by whoever holds its sign-in address. An administrator's reset (`POST /api/users/{id}/reset-password`) gives it
  a password. So does the self-service reset ("Passwort vergessen?") where the installation can send mail (SMTP and
  `HV_PUBLIC_HOST` are configured, as on the hosted service, see
  [DEPLOY.md](../../DEPLOY.md#password-recovery-configuration)): it finds an active account by its address, mails the
  link to that address and lets the holder set a password without an administrator. While the account is deactivated the
  page finds no account and sends nothing, and without mail it never issues a link, so there the administrator's reset is
  the only way (tests `test_a_reactivated_placeholder_gets_a_password_from_the_administrators_reset`,
  `test_a_reactivated_placeholder_resets_its_own_password_by_mail_where_mail_is_configured` and
  `test_a_reactivated_placeholder_cannot_reset_its_own_password_without_mail`). A placeholder whose archived address was
  taken carries a synthetic address (`…@imported.archive.invalid`) that no mailbox receives, so only the administrator's
  reset reaches it. Reactivating a placeholder therefore gives the account back, with the rights of its restored live
  grants, to the holder of the archived address; nothing in the import decides who that is. The import reactivates nobody
  and sets no password.
- The rights are those `has_person_data_capability` answers: exactly the restored live grants. What they change for what
  the account reads depends on the organization's source-security mode. In the default mode `PREPARATION` the contact
  policies already admit every contact (`person_source_row_access` answers true, migration 0069), with or without a grant,
  as they did in the source; the grants decide once the organization enforces source security.
- A revoked grant gives no access, before and after a reactivation. An expired grant gives none either.
- The importing administrator gains no access to a contact through the grants of other users: the function asks
  for a grant of the signed-in user. Administrators see the grant rows and the domain (the read policies of both
  tables), as they did in the source.
