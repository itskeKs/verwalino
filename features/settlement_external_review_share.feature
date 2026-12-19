Feature: A tenant share determined for a cost of external review is what the tenants are charged
  When the manager has determined the tenant share of a cost that is passed on after an external review, a
  statement by living area charges that share and never the whole cost. A share above the cost is refused. A
  cost with no determined share is charged whole, as before, and a finalized statement keeps its figure.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario Outline: The determined tenant share is divided between the flats
    Given a rental property of two flats of 50 square metres, each let for the whole of 2025, with a cost of 100 euros for external review by living area, tenant share <share> euros
    When the manager calculates the statement of every tenant
    Then each of the two tenants owes <each> euros for the cost
    And the two tenants owe <share> euros together

    Examples:
      | share | each |
      | 60    | 30   |
      | 100   | 50   |
      | 0     | 0    |

  Scenario: A tenant share above the cost is refused and no statement is produced
    Given a rental property of two flats of 50 square metres, each let for the whole of 2025, with a cost of 100 euros for external review by living area, tenant share 110 euros
    When the manager calculates the statement of the first tenant
    Then the calculation is refused naming the tenant share of 110 euros against the cost of 100 euros
    And the statement of the first tenant has no cost line and no total

  Scenario: A cost without a determined tenant share is charged whole
    Given a rental property of two flats of 50 square metres, each let for the whole of 2025, with a cost of 100 euros for external review by living area, no tenant share
    When the manager calculates the statement of every tenant
    Then each of the two tenants owes 50 euros for the cost

  Scenario: A finalized statement keeps its figure when the share of the cost is corrected
    Given a rental property of two flats of 50 square metres, each let for the whole of 2025, with a cost of 100 euros for external review by living area, tenant share 60 euros
    And the statement of the first tenant is finalized
    And the tenant share of the cost is corrected to 80 euros
    When the manager calculates the statement of the second tenant
    Then the first tenant's statement is finalized and owes 30 euros for the cost
    And the second tenant owes 40 euros for the cost
