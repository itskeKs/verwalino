Feature: Organization export import
  An owner administrator can take the visible organization data and saved
  originals in a documented product archive without exporting credentials.

  Scenario: An administrator downloads the organization's data and originals
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    Then the archive contains its rental records and the unchanged original
    And the archive contains no credentials or data of the other organization

  Scenario: An export above the capacity of this installation is delivered with the statement that it cannot be imported there
    Given a separate organization has rental records and an original for export
    And this installation can import archives of at most 1 KiB
    When its administrator downloads the organization archive
    Then the archive contains its rental records and the unchanged original
    And the download says that the archive cannot be imported on this installation because of its archive size

  Scenario: An export within the capacity of this installation carries no statement
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    Then the download says nothing about the import capacity

  Scenario: An administrator imports into an empty organization with consistent identities
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported organization has equal entity counts and normalized content

  @engine_m4_20
  Scenario: The 2025 Jahresabrechnung keeps the WEG reserve movements and Endbestand after a restore
    Given a separate organization has a finalized 2025 Jahresabrechnung with a reserve withdrawal on a corrected Kostenbeleg and a booked reserve payout
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported reserve ledger shows the same movements and Endbestand

  Scenario: A reversed payment and its Storno are restored linked and unchanged
    Given a separate organization has a booked payment and its Storno for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported organization has equal entity counts and normalized content
    And the imported payments list shows the original linked to its Storno with the archived dates

  Scenario: An organization whose property was created in the property form is restored beside its source
    Given a separate organization has a property from the property form with a unit and a booked rent payment for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization
    Then the imported property list shows the form property and its payment of 700.00 on 15.03.2026

  Scenario: Records made in the property form and by the CSV import keep their deletion refusal after a restore
    Given a separate organization has a property from the property form and a property, a unit and a contact from the CSV import for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then deleting the form property and the CSV property, unit and contact in the imported organization is refused with "Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag fest. Er kann deshalb nicht gelöscht werden."

  Scenario: Records made in the property form and by the CSV import keep their deletion refusal when restored beside their source
    Given a separate organization has a property from the property form and a property, a unit and a contact from the CSV import for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization
    Then deleting the form property and the CSV property, unit and contact in the imported organization is refused with "Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag fest. Er kann deshalb nicht gelöscht werden."
    And the restored receipts name the archived administrator's account, which cannot sign in, as their actor

  Scenario: Records a clerk made in the property form and by the CSV import keep their deletion refusal after a restore
    Given a separate organization has a property from the property form and a property, a unit and a contact from the CSV import that its clerk made for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then deleting the form property and the CSV property, unit and contact in the imported organization is refused with "Ein unveränderlicher Nachweis, zum Beispiel über das Anlegen oder einen Import, hält diesen Eintrag fest. Er kann deshalb nicht gelöscht werden."

  Scenario: An organization whose tasks were created in the task form is restored beside its source
    Given a separate organization has a task on its property and a task without a property from the task form for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization
    Then the imported task list shows both tasks with their titles, due dates and status and the first one linked to the imported property

  Scenario: A rent payment a clerk booked on a scope-classified bank account is restored with the clerk as its reviewer
    Given a separate organization has a rent payment that a clerk booked on a scope-classified bank account for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported organization has equal entity counts and normalized content
    And the imported payments list shows the clerk's payment of 700.00 on 15.03.2026 and the tenant account shows the archived totals
    And the restored binding of that payment names the clerk's account, which cannot sign in, as its reviewer

  Scenario: Booked rent and an operating-cost advance on a scope-classified bank account both survive a restore
    Given a separate organization has rent and an operating-cost advance booked on a scope-classified bank account for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported payments list shows both booked payments of 700.00 rent and 150.00 advance on 15.03.2026
    And the import summary counts both payments and excludes the reused administrator and seeded catalog

  Scenario Outline: A clerk's rent payment that the administrator reversed is restored linked to its Storno whichever the archive lists first
    Given a separate organization has a rent payment that a clerk booked on a scope-classified bank account and the administrator reversed for export
    When its administrator downloads the organization archive
    And the archive lists the Storno <position> the payment it reverses
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported organization has equal entity counts and normalized content
    And the imported payments list shows the original linked to its Storno with the archived dates
    And the imported payments list shows the clerk's payment of 700.00 on 15.03.2026 and the tenant account shows the archived totals

    Examples:
      | position |
      | before   |
      | after    |

  Scenario: An organization whose owner contact has a data domain is restored with it
    Given a separate organization has an owner contact with a data domain for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported owner contact shows its data domain under the contact's name

  Scenario: A contact data domain and its grant that a second administrator made are restored with that administrator as creator and grantor
    Given a separate organization has a contact data domain and a grant to its administrator that a second administrator made for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported contact shows its data domain and its grant with the archived reasons and rights
    And the restored domain and grant name the second administrator's account, which cannot sign in, as creator and grantor

  Scenario: A contact data grant to a clerk and a revoked grant are restored, and the clerk's account stays deactivated
    Given a separate organization has a contact data domain granted to its clerk and another one whose grant was revoked again for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported contacts show both domains with the clerk's grants, their rights and reasons, the revoked one shown as revoked
    And the clerk's account is listed as deactivated

  Scenario: The owner notices of a special levy are restored with the owner accounts
    Given a separate organization has a WEG with two roof repair levies, an issued owner notice and a draft for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization after its source organization was deleted
    Then the imported organization has equal entity counts and normalized content
    And the imported owner notices and owner accounts show the archived levy amounts

  Scenario: Missing dependencies refuse the whole import
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    And a required person is removed from the archive before import
    Then the import lists missing dependencies and writes nothing

  Scenario: An archive that names a colleague's address is refused and the colleague keeps their access
    Given a separate organization has rental records and an original for export
    And the empty organization has a colleague with their own password
    When its administrator downloads the organization archive
    And the archive names the colleague's address in its user list
    And the administrator of the empty organization imports the archive
    Then the import is refused with a sentence that names that address and writes nothing
    And the colleague signs in with their own password

  Scenario: An archive with a Laufendes Konto without an IBAN is refused and nothing is imported
    Given a separate organization has the Laufendes Konto "Hauskonto" with the IBAN "DE89370400440532013000" for export
    When its administrator downloads the organization archive
    And the archive lists the Konto "Hauskonto" without an IBAN
    And the administrator of the empty organization imports the archive
    Then the import is refused with a sentence that names "Hauskonto" and says that a laufendes Konto needs an IBAN
    And the empty organization holds no property and no bank account

  Scenario: An archive whose Laufendes Konto has an IBAN is imported
    Given a separate organization has the Laufendes Konto "Hauskonto" with the IBAN "DE89370400440532013000" for export
    When its administrator downloads the organization archive
    And the archive is imported into an empty organization
    Then the imported organization lists the Laufendes Konto "Hauskonto" with the IBAN "DE89370400440532013000"

  Scenario: Mahneinstellungen and an AI key saved before an import do not block it
    Given a separate organization has rental records and the Mahneinstellungen 0.00, 5.00 and 6.00 without default interest for export
    When its administrator downloads the organization archive
    And the administrator of the empty organization saves the Mahneinstellungen 0.00, 3.00 and 4.00 with default interest
    And the administrator of the empty organization saves an AI key with the provider confirmation
    And the administrator of the empty organization imports the archive
    Then the import succeeds
    And the Mahneinstellungen of the importing organization show 0.00, 5.00 and 6.00 without default interest
    And the AI settings of the importing organization still say that a key is stored

  Scenario: Saved settings beside a property still make an organization non-empty
    Given a separate organization has rental records and the Mahneinstellungen 0.00, 5.00 and 6.00 without default interest for export
    When its administrator downloads the organization archive
    And the administrator of the empty organization saves the Mahneinstellungen 0.00, 3.00 and 4.00 with default interest
    And the administrator of the empty organization saves an AI key with the provider confirmation
    And the administrator of the empty organization creates the property "Lindenhof"
    And the administrator of the empty organization imports the archive
    Then the import is refused with "Daten können nur in eine leere Organisation importiert werden."
    And the Mahneinstellungen of the importing organization show 0.00, 3.00 and 4.00 with default interest

  @browser
  Scenario: Organization data actions confirm the browser download and a completed restore
    Given a separate organization has rental records for export
    When its administrator downloads the organization archive
    And an administrator exports from the organization data card via settings
    And the administrator of an empty organization restores the archive in the browser
    Then the card confirms the import, clears the file and disables another import

  @browser
  Scenario: Import refusals keep technical identifiers in a disclosure
    Given a separate organization has rental records and an original for export
    When its administrator downloads the organization archive
    And a required person is removed from the archive before import
    And the administrator inspects the import refusal in the browser
    Then the import explanation and technical details fit desktop and phone width
