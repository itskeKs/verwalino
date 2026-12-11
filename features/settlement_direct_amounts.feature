Feature: A cost passed on by amounts per flat is never charged above the cost
  When the manager enters an amount per flat for a cost on the key manueller Betrag, "Berechnen" refuses a
  set of amounts that adds up to more than the cost. No statement is produced from it; amounts that add up to
  the cost are charged to the tenants as entered. The cost itself limits what is passed on as well: a tenant
  share above the cost is refused, an unknown tenant share is not the whole cost, and an amount that is no
  whole cent is no input.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: Amounts above the cost are refused and no statement is produced
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 150 euros for the first flat
    Then the calculation is refused naming the cost and the amounts of 150 euros against 100 euros
    And the statement of the first tenant has no cost line and no total

  Scenario: Amounts that add up to the cost are charged as entered
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of every tenant with 60 euros for the first flat and 40 euros for the second
    Then the first tenant owes 60 euros for the cost and the second tenant 40 euros

  Scenario: A tenant share above the cost is refused and no statement is produced
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" with a tenant share of 1200 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 1200 euros for the first flat
    Then the calculation is refused naming the tenant share of 1200 euros against the cost of 1000 euros
    And the statement of the first tenant has no cost line and no total

  Scenario: An unknown tenant share is refused and not charged as the whole cost
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" without a tenant share on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 1000 euros for the first flat
    Then the calculation is refused because the tenant share is not determined
    And the statement of the first tenant has no cost line and no total

  Scenario: A tenant share up to the cost limits the amounts as entered
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" with a tenant share of 700 euros on the key manueller Betrag
    When the manager calculates the statement of every tenant with 500 euros for the first flat and 200 euros for the second
    Then the first tenant owes 500 euros for the cost and the second tenant 200 euros

  Scenario Outline: An amount that is no whole cent is refused as invalid input
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with the amount "<amount>" for the first flat
    Then the request is refused as invalid input naming the amount
    And the statement of the first tenant has no cost line and no total

    Examples:
      | amount    |
      | NaN       |
      | Infinity  |
      | -Infinity |
      | 100.004   |
      | 33.333    |
