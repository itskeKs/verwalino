Feature: A cost passed on by amounts per flat is never charged above the cost
  When the manager enters an amount per flat for a cost on the key manueller Betrag, "Berechnen" refuses a
  set of amounts that adds up to more than the cost. No statement is produced from it; amounts that add up to
  the cost are charged to the tenants as entered.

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
