@area:weg
Feature: Owner dunning draft re-read when it is issued
  A draft dunning notice demands what the owner still owed when it was made. Issuing it reads again what was
  paid since: a draft whose demanded amount is no longer right is refused and the manager makes it again, and a
  draft that nothing moved is issued exactly as it was drafted.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: A payment after the draft refuses the notice of an owner without an accounting scope
    Given Anna owns a unit in Gartenstraße 5 with a Hausgeld of 400 euros a month and no accounting scope
    And the manager prepared a notice for Anna's Hausgeld of March 2026 as of 20 March 2026 and did not issue it
    When Anna pays 100 euros of the Hausgeld of March 2026 on 25 March 2026
    And the manager issues the draft
    Then the issue is refused because the draft demands 400.00 euros for the Hausgeld of March 2026 but only 300.00 euros of it are open
    And the draft is still a draft
    When the manager prepares the notice again as of 26 March 2026
    Then the new draft demands 300.00 euros

  Scenario: A payment after the draft refuses the notice of an owner in an accounting scope
    Given Gartenstraße 5 has two owners and an adopted roof repair resolution
    And two roof repair levies of 5000 euros fall due on 5 June and on 25 June 2026
    And the manager prepared a notice for Anna's June levy arrears as of 28 June 2026 and did not issue it
    When Anna pays her 3000 euro share of the first levy on 29 June 2026
    And the manager issues the draft
    Then the issue is refused because the draft demands 3000.00 euros for the levy due on 5 June 2026 but only 0.00 euros of it are open
    And the draft is still a draft
    When the manager prepares the notice again as of 30 June 2026
    Then the new draft demands 3000.00 euros

  Scenario: A draft that nothing moved is issued as it was drafted
    Given Anna owns a unit in Gartenstraße 5 with a Hausgeld of 400 euros a month and no accounting scope
    And the manager prepared a notice for Anna's Hausgeld of March 2026 as of 20 March 2026 and did not issue it
    When the manager issues the draft
    Then the notice is issued with the 400.00 euros the draft demanded

  Scenario: Refunds that name no period do not stop the notice of an owner without an accounting scope
    Given today is 25 March 2026
    And Anna owns a unit in Gartenstraße 5 with a Hausgeld of 400 euros a month and no accounting scope
    And Anna was refunded 50 euros of the Hausgeld without a period on 10 March 2026
    And Anna was refunded 30 euros of the Hausgeld without a period on 10 June 2026
    And the manager prepared a notice for Anna's Hausgeld of March 2026 as of 20 March 2026 and did not issue it
    Then the draft demands 450.00 euros
    When the manager issues the draft
    Then the notice is issued with the 450.00 euros the draft demanded
