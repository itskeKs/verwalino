@area:settlement
Feature: Deleting a statement draft
  A tenant statement draft that was started wrongly is deleted for good, after a confirmation that
  names it. Only an audit entry remains, the period can be started again and every other statement
  stays as it was, also when the draft's data basis was confirmed, when it was calculated and when it
  sits in an Abrechnungskreis: that is working data, not booked evidence. Only a draft can go: a
  finalized statement is changed by a correction run, and a draft that a payment names says why it stays.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental property whose two tenancies each have a statement draft for 2026

  Scenario: A wrong draft is deleted and its period can be started again
    When the manager deletes the draft of the first tenancy
    Then the first tenancy's draft is gone and the second tenancy's draft is unchanged
    When the manager creates the statement for the first tenancy and 2026 again
    Then the first tenancy has a new draft for 2026

  Scenario: A draft whose data basis was confirmed is deleted and its period can be started again
    Given the data basis of the first tenancy's draft was confirmed
    When the manager deletes the draft of the first tenancy
    Then the first tenancy's draft is gone and the second tenancy's draft is unchanged
    When the manager creates the statement for the first tenancy and 2026 again
    Then the first tenancy has a new draft for 2026

  Scenario: A draft that was calculated is deleted and its period can be calculated again
    Given the data basis of the first tenancy's draft was confirmed and the draft was calculated
    When the manager deletes the draft of the first tenancy
    Then the first tenancy's draft is gone and the second tenancy's draft is unchanged
    When the manager creates the statement for the first tenancy and 2026 again
    Then the new draft's data basis can be confirmed and the draft calculated

  Scenario: A draft that a payment names stays and says why
    Given a payment names the first tenancy's draft
    When the manager deletes the draft of the first tenancy
    Then the manager is told that the payment keeps the draft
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
  Scenario: The browser deletes a draft whose data basis was confirmed and which was calculated
    Given the data basis of the first tenancy's draft was confirmed and the draft was calculated
    When the manager opens the first tenancy's draft in the browser at 360 pixels and chooses Entwurf löschen
    Then the browser asked for a confirmation that names the tenant and the period of the draft
    And the browser reports the deletion above the statement list, which no longer shows the first tenancy

  @browser
  Scenario: The page of a draft that a payment names says why it cannot be deleted
    Given a payment names the first tenancy's draft
    When the manager opens the first tenancy's draft in the browser at 360 pixels
    Then the page says why the draft stays and offers no deletion
