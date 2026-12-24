Feature: Organization isolation
  Every organization manages only its own data. A user who is signed in to one
  organization never sees, opens or changes the records of another
  organization, not even when they know the other record's id.

  Background:
    Given the organizations "Verwaltung Alpha" and "Verwaltung Beta"
    And each organization has a property, a person and a bank account of its own
    And an administrator of "Verwaltung Alpha" is signed in

  Scenario: Personal appearance cannot change another organization's users
    Given the organizations have independent personal designs
    When Verwaltung Alpha changes its personal design
    Then Verwaltung Beta keeps its personal design

  Scenario: Reusing another organization's sign-in address is refused exactly like an own-organization duplicate
    When the administrator of "Verwaltung Beta" tries to create one user with an own-organization address and one with Alpha's administrator address
    Then both attempts are refused with the same generic receipt
    And Alpha's administrator can still sign in

  Scenario: Another organization cannot read or replace household history
    Given a unit with saved household history belongs to Verwaltung Alpha
    When Verwaltung Beta tries to read or replace that unit's households
    Then the households are not found and Verwaltung Alpha retains its rows

  Scenario: Another organization cannot read or change a commercial preallocation
    Given a shop of 60 square metres and flats of 75 and 65 square metres with annual waste costs of 1200 euros
    When Verwaltung Beta tries to open and calculate Alpha's commercial statement
    Then the commercial statement is not found and Alpha's allocation rule is unchanged

  Scenario: Another organization's WEG financial details look missing
    Given a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha
    When Verwaltung Beta opens those financial details and their input-owner list
    Then the foreign financial records have the same German explanation as missing records

  Scenario: Another organization cannot read or book the Hausgeld of a finalized plan
    Given a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha
    When Verwaltung Beta tries to read and book the monthly Hausgeld of Alpha's plan
    Then the plan looks missing for both requests and Alpha has no booked Hausgeld month

  Scenario: A Hausgeld booking cannot name another organization's unit or payer
    Given a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha
    And Verwaltung Beta has a unit and an owner of its own
    When Verwaltung Alpha tries to book the Hausgeld of its own plan naming Beta's unit and then Beta's owner as the payer
    Then both bookings are answered like a booking that names a record that does not exist
    And Alpha has no booked Hausgeld month

  Scenario: Another organization cannot read a unit's due-date schedule
    Given a payment, economic plan and annual WEG settlement belong to Verwaltung Alpha
    When Verwaltung Beta requests Alpha's unit ledger at a selected due-date cutoff
    Then the foreign unit schedule looks missing and exposes no financial amounts

  Scenario: Another organization's empty annual drafts cannot be deleted
    Given an empty asset report belongs to Verwaltung Alpha
    When Verwaltung Beta tries to delete the empty annual draft
    Then the annual draft is not found and remains available to Verwaltung Alpha

  Scenario: Another organization cannot delete a statement draft
    Given a tenant statement draft belongs to Verwaltung Alpha
    When Verwaltung Beta tries to delete the statement draft
    Then the statement draft is not found and remains available to Verwaltung Alpha

  Scenario: Another organization cannot delete a statement draft whose data basis was confirmed and which was calculated
    Given a calculated tenant statement draft with a confirmed data basis belongs to Verwaltung Alpha
    When Verwaltung Beta tries to delete the statement draft
    Then the statement draft is not found and remains available to Verwaltung Alpha with its calculation

  @engine_m4_20
  Scenario: Another organization cannot delete a WEG correction draft
    Given a calculated correction draft of an annual WEG statement belongs to Verwaltung Alpha
    When Verwaltung Beta tries to delete the correction draft
    Then the correction draft is not found and remains available to Verwaltung Alpha with its calculation

  Scenario: Another organization cannot read a dated rent account or change separate lease advances
    Given a lease with 750 euros rent, 150 euros operating and 90 euros heating advance
    When another organization requests the lease's advance history and statement actions
    Then all separate advance requests are reported as not found

  Scenario Outline: A user sees only the <records> of their own organization
    When the user lists the <records>
    Then the list shows the <records> of "Verwaltung Alpha"
    And the list does not show the <records> of "Verwaltung Beta"

    Examples:
      | records       |
      | properties    |
      | persons       |
      | bank accounts |

  Scenario Outline: A <record> of another organization cannot be opened by its id
    When the user opens the <record> of "Verwaltung Beta" by its id
    Then the <record> is reported as not found

    Examples:
      | record       |
      | property     |
      | person       |
      | bank account |

  Scenario: Another organization's lease documents cannot be opened or created
    Given a lease with a landlord, a tenant and a unit meter
    When another organization's administrator requests its lease documents
    Then the lease documents are reported as not found

  Scenario Outline: A <record> of another organization cannot be changed
    When the user tries to rename the <record> of "Verwaltung Beta" to "Taken over by Alpha"
    Then the change is refused
    And "Verwaltung Beta" still has its <record> unchanged

    Examples:
      | record       |
      | property     |
      | person       |
      | bank account |

  Scenario: Another organization's settlement period offers are not disclosed
    When the user opens the settlement period offers of "Verwaltung Beta"
    Then the property is reported as not found

  Scenario: An overlong name does not reveal another organization's unit
    Given "Verwaltung Beta" has a unit named "Wohnung 1"
    When the user tries to rename the unit of "Verwaltung Beta" to "Wohnung 1 · Südflügel · Aufgang Änne · GartenblickX"
    Then the unit is reported as not found
    And "Verwaltung Beta" still has its unit unchanged

  Scenario: Invalid area does not reveal another organization's property or unit
    Given "Verwaltung Beta" has a unit named "Area check"
    When the user submits an invalid area for that unit and for a new unit in "Verwaltung Beta"
    Then neither attempt reveals the foreign property or unit
    And "Verwaltung Beta" still has its unit unchanged

  Scenario: A duplicate number does not reveal another organization's units
    Given "Verwaltung Beta" has a unit named "Wohnung 2"
    And "Verwaltung Beta" has a unit named "Wohnung 3"
    When the user tries to rename the unit of "Verwaltung Beta" to "Wohnung 2"
    Then the unit is reported as not found
    When the user tries to add or import another "Wohnung 2" into the property of "Verwaltung Beta"
    Then the property is reported as not found for both attempts
    And "Verwaltung Beta" still has its unit unchanged

  Scenario: Signing in again keeps the session in the same organization
    When the administrator signs in again
    Then the signed-in session belongs to "Verwaltung Alpha"
    When the user lists the properties
    Then the list shows the properties of "Verwaltung Alpha"
    And the list does not show the properties of "Verwaltung Beta"

  Scenario Outline: Another organization's Anlage V <view> is not accessible
    When the user opens the Anlage V <view> for the property of "Verwaltung Beta"
    Then the report is reported as not found

    Examples:
      | view     |
      | summary  |
      | download |

  Scenario: Administrators share technical diagnostics without organization records
    When the administrator downloads a diagnostics bundle
    Then the bundle contains technical counts without either organization’s records

  Scenario: A password recovery link changes only the mailbox owner's account
    Given a user who is signed in
    And a test mailbox for password recovery
    When the user requests a password reset link
    And the user submits the captured recovery link
    Then the password reset is accepted without signing in
    And the old session is no longer valid
    And the other organization's administrator remains signed in

  Scenario: An invitation stays inside its own organization
    Given an administrator of "Verwaltung Alpha" is signed in
    And a test mailbox for invitations
    When the administrator invites "kollegin@example.test" as "CLERK"
    Then the test mailbox receives an invitation with a single-use link valid for 72 hours
    When the administrator of "Verwaltung Beta" lists the pending invitations
    Then they see no invitation for the invited address
    When they try to revoke and resend the invitation
    Then the invitation is not found either way
    When the administrator of "Verwaltung Alpha" lists the pending invitations
    Then the invited address is still pending

  Scenario: An invitation refuses an address that belongs to another organization
    Given an administrator of "Verwaltung Alpha" is signed in
    And a test mailbox for invitations
    When the administrator invites the address of "Verwaltung Beta"'s administrator
    Then the invitation is refused like an address of the own organization
    And no invitation is pending and no mail is sent

  Scenario: An organization cannot tell from its answers that another organization invited an address
    Given a test mailbox for invitations
    When the administrator of "Verwaltung Alpha" invites a new address and sends the invitation again twice
    Then the address has received 3 invitation mails
    When the administrator of "Verwaltung Beta" invites that address and, for comparison, an address nobody invited
    Then both invitations are answered and listed alike
    And the address receives no fourth invitation mail

  Scenario: An organization archive cannot be downloaded by another organization
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    Then the archive contains its rental records and the unchanged original
    And the archive contains no credentials or data of the other organization

  Scenario: Import and deletion cancellation affect only the destination organization
    Given a separate organization has rental records for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization
    And the destination administrator confirms and revokes deletion
    Then the source organization still has its original records and session

  Scenario: Another organization's reserve contribution correction cannot be reduced or deleted
    Given an audited draft reserve contribution correction belongs to Verwaltung Alpha
    When Verwaltung Beta tries to reduce and delete that contribution correction
    Then the reserve contribution correction is not found and remains unchanged

  Scenario: Another organization's reserve withdrawal correction cannot be taken back
    Given an audited draft reserve withdrawal correction belongs to Verwaltung Alpha
    When Verwaltung Beta tries to take back that withdrawal correction
    Then the reserve contribution correction is not found and remains unchanged

  Scenario: Another organization's special levy authority cannot be read or linked
    Given Gartenstraße 5 has two owners and an adopted roof repair resolution
    When the manager creates the roof repair levy due on 1 July 2026
    And Verwaltung Beta tries to create, read and link that special levy
    Then the special levy authority is not found and its frozen obligation is unchanged

  @engine_m4_19
  Scenario: Another organization cannot link a resolution to an annual WEG statement
    Given Verwaltung Alpha has finalized an annual WEG statement and its owners' meeting accepted it
    When Verwaltung Beta tries to link that resolution to the statement
    Then the statement looks missing to Verwaltung Beta and still has no resolution

  Scenario: A bank debit cannot cover another organization's cost
    Given each organization has a confirmed cost and an outgoing bank debit
    When Verwaltung Alpha tries to assign its debit to Verwaltung Beta's cost
    Then the foreign cost is not found and both debits remain new

  Scenario: A foreign owner looks missing when recording or assigning rent
    Given a rental receipt and an owner for the rented unit
    And Verwaltung Beta has an owner profile
    When Verwaltung Alpha tries to record and assign rent to the foreign owner and to an unknown owner
    Then both routes report the owners as equally missing
    And the rental receipt remains pending with no payment recorded

  Scenario: A foreign unit looks missing when recording, editing or assigning an owner payment
    Given an owner of a unit and a pending Hausgeld bank line belong to Verwaltung Alpha
    And "Verwaltung Beta" has a unit named "Fremde Einheit"
    When Verwaltung Alpha names the foreign unit and an unknown unit on a new payment, on a draft payment and on the bank line
    Then all three routes report the units as equally missing
    And the bank line remains pending and the draft payment keeps its own unit

  Scenario: Reminder policy belongs to the signed-in organization
    When Verwaltung Alpha saves its own dunning settings
    And Verwaltung Beta saves different dunning settings
    Then each administrator reads only their own dunning settings

  Scenario: Reminder fees of a WEG property belong to the organization of the property
    Given Verwaltung Alpha holds a reminder fee for its WEG property
    When Verwaltung Beta tries to read and change the reminder fees of that property
    Then the property is reported as missing like an unknown property and Alpha keeps its fee

  Scenario: An owner dunning notice cannot be made for a unit of another organization
    Given Verwaltung Alpha has a unit of a WEG property
    When Verwaltung Beta tries to make an owner notice for that unit
    Then the unit is reported as missing like an unknown unit and Alpha has no notice for it

  Scenario: AI settings cannot be read or changed by another organization
    Given Verwaltung Alpha has configured its own AI model
    When Verwaltung Beta tries to read and change Alpha's AI settings
    Then the AI settings are reported missing and Alpha keeps its model

  Scenario: Another organization cannot correct or end an ownership entry
    Given an owner's ownership entry for a unit belongs to Verwaltung Alpha
    When Verwaltung Beta tries to correct that ownership entry
    Then the ownership entry is not found and Verwaltung Alpha's entry stays as entered

  Scenario: Another organization cannot read legal document assents
    Given a hosted signup's legal document assent belongs to Verwaltung Alpha
    When Verwaltung Beta asks for the legal document assents
    Then Verwaltung Beta sees none of Alpha's assents and Alpha keeps its own

  Scenario: Non-administrators do not read legal document assents
    Given a hosted signup's legal document assent belongs to Verwaltung Alpha
    When a clerk of Verwaltung Alpha asks for the legal document assents
    Then the clerk is refused and the administrator still sees the assents

  Scenario: Another organization cannot preview or finalize linked tenant corrections
    Given two tenant correction drafts belong to Verwaltung Alpha
    When Verwaltung Beta tries to preview and finalize the group of corrections
    Then the corrections look missing and both Alpha drafts are unchanged
