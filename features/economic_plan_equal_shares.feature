Feature: A Wirtschaftsplan of units with equal MEA is never refused for remainder cents
  When every unit of a WEG has the same MEA and the planned costs divide evenly, "Berechnen" and "Finalisieren"
  give every unit its even share to the cent, for any number of units. They are not refused for a remainder
  that does not exist.

  Scenario Outline: Equal units share the planned costs evenly
    Given a WEG of <units> units of 100 MEA, each with its own owner, and a draft Wirtschaftsplan of <total> euros
    When the manager calculates the Wirtschaftsplan
    Then every unit carries 1200 euros a year and 100 euros a month
    When the manager finalizes the Wirtschaftsplan
    Then the finalized Wirtschaftsplan shows every unit with 1200 euros a year and 100 euros a month

    Examples:
      | units | total |
      | 18    | 21600 |
      | 24    | 28800 |
