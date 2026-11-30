@area:settlement
Feature: Deleting a statement draft
  A tenant statement draft that was started wrongly is deleted for good, after a confirmation that
  names it. Only an audit entry remains, the period can be started again and every other statement
  stays as it was. Only a draft can go: a finalized statement is changed by a correction run, and a
  draft whose data basis was confirmed keeps its retained evidence and says why it stays.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental property whose two tenancies each have a statement draft for 2026

  Scenario: A wrong draft is deleted and its period can be started again
    When the manager deletes the draft of the first tenancy
    Then the first tenancy's draft is gone and the second tenancy's draft is unchanged
    When the manager creates the statement for the first tenancy and 2026 again
    Then the first tenancy has a new draft for 2026

  Scenario: A draft whose data basis was confirmed stays and says why
    Given the data basis of the first tenancy's draft was confirmed
    When the manager deletes the draft of the first tenancy
    Then the manager is told that the confirmed data basis keeps the draft
    And the first tenancy's draft is still there

  @browser
  Scenario Outline: The browser deletes a draft after a confirmation at <width> pixels
    When the manager opens the first tenancy's draft in the browser at <width> pixels and chooses Entwurf löschen
    Then the browser asked for a confirmation that names the tenant and the period of the draft
    And the browser reports the deletion above the statement list, which no longer shows the first tenancy

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario: The page of a draft with a confirmed data basis says why it cannot be deleted
    Given the data basis of the first tenancy's draft was confirmed
    When the manager opens the first tenancy's draft in the browser at 360 pixels
    Then the page says why the draft stays and offers no deletion
