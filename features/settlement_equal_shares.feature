Feature: A Betriebskostenabrechnung of equal flats is never refused for remainder cents
  When every flat of a rental property has the same living area and was let for the whole year, "Berechnen"
  gives every tenant the even share of a cost that divides evenly, for any number of flats. It is not
  refused for a remainder that does not exist.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario Outline: Equal flats share a cost by living area evenly
    Given a rental property of <flats> flats of 50 square metres, each let for the whole of 2025, with a cost of <total> euros by living area
    When the manager calculates the statement of every tenant
    Then every tenant owes 1200 euros for the cost
    And the statements add up to the cost of <total> euros
    And every statement records the settlement engine version m3.10.0

    Examples:
      | flats | total |
      | 18    | 21600 |
      | 24    | 28800 |
