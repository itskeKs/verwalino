Feature: Dunning draft re-read when it is issued
  A draft dunning notice demands what the tenant still owed when it was made. Issuing it reads again what was
  paid since: a draft whose demanded amount is no longer right is refused and the manager makes it again, and a draft
  that nothing moved is issued exactly as it was drafted.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: A payment after the draft refuses the notice of a tenant without an accounting scope
    Given Sonnenweg 5 has no accounting scope and its tenant owes 700 euros rent for January 2026
    And Sonnenweg 5 has a current account
    And the manager prepared a reminder for January 2026 as of 2 March 2026 and did not issue it
    When the tenant pays 300 euros of the January rent on 10 March 2026
    And the manager issues the draft
    Then the issue is refused because the draft demands 700.00 euros but only 400.00 euros of the January rent are open
    And the draft is still a draft
    When the manager prepares the reminder again as of 11 March 2026
    Then the new draft demands 400.00 euros

  Scenario: A payment after the draft refuses the notice of a tenant in an accounting scope
    Given a rental agreement of 700 euros rent in an accounting scope of 2026 with its current account
    And the manager prepared a reminder for January 2026 as of 2 March 2026 and did not issue it
    When the tenant pays 300 euros of the January rent on 10 March 2026
    And the manager issues the draft
    Then the issue is refused because the draft demands 700.00 euros but only 400.00 euros of the January rent are open
    And the draft is still a draft
    When the manager prepares the reminder again as of 11 March 2026
    Then the new draft demands 400.00 euros

  Scenario: A draft that nothing moved is issued as it was drafted
    Given a rental agreement of 700 euros rent in an accounting scope of 2026 with its current account
    And the manager prepared a reminder for January 2026 as of 2 March 2026 and did not issue it
    When the manager issues the draft
    Then the notice is issued with the 700.00 euros the draft demanded

  Scenario: A reminder over a part of a month for a tenant without an accounting scope is issued as it was drafted
    Given Sonnenweg 5 has no accounting scope and its tenant owes 700 euros rent for January 2026
    And Sonnenweg 5 has a current account
    And the manager prepared a reminder from 15 January 2026 to 28 February 2026 as of 2 March 2026 and did not issue it
    Then the draft demands 1083.87 euros
    When the manager issues the draft
    Then the notice is issued with the 1083.87 euros the draft demanded

  Scenario: A payment after a reminder over a part of a month refuses it with the figures of that part
    Given Sonnenweg 5 has no accounting scope and its tenant owes 700 euros rent for January 2026
    And Sonnenweg 5 has a current account
    And the manager prepared a reminder from 15 January 2026 to 28 February 2026 as of 2 March 2026 and did not issue it
    When the tenant pays 200 euros of the January rent on 10 March 2026
    And the manager issues the draft
    Then the issue is refused because the draft demands 383.87 euros but only 183.87 euros of the January rent are open
    And the draft is still a draft
