@area:weg
Feature: One owner notice per unit for all its owners
  The co-owners of a unit are one party with one claim (owner decisions of 2026-12-01 and 2026-12-03 on #1051). A notice
  is made for a unit: it demands the unit's overdue months in full, counts its level per unit and item, and is addressed
  to all owners of the unit together. A payment by any of the owners settles the one claim.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG with the units 1, 2 and 3 of the owners Anna Albers, Bernd Brandt with Carla Brandt, and Bernd Brandt, with a Hausgeld of 40.00, 40.00 and 20.00 euros a month in 2026
    And Bernd paid 40.00 euros of Hausgeld for March 2026 naming unit 2

  Scenario: One notice demands the two unpaid months of the unit for both owners
    When the manager creates a notice for unit 2 from 1 January to 31 March 2026 as of 15 April 2026
    Then the notice is a level 1 reminder with 0.00 fee and 80.00 total
    And the notice is addressed to "Bernd Brandt und Carla Brandt"
    And the notice lists the Hausgeld of January and February only

  Scenario: A second notice for the same months is level 2 and a payment of the other owner refuses its issue
    Given the notice for unit 2 from 1 January to 31 March 2026 as of 15 April 2026 was issued
    When the manager creates a notice for unit 2 from 1 January to 31 March 2026 as of 16 April 2026
    Then the notice is a level 2 dunning with 0.00 fee and 80.00 total
    When Carla paid 40.00 euros of Hausgeld for January 2026 and 40.00 euros for February 2026 naming unit 2
    And the manager issues the notice
    Then the issue is refused because the notice demands 40.00 euros for the Hausgeld of January 2026 but 0.00 euros are open
    And the notice is still a draft

  Scenario: The units of one owner are dunned separately
    When the manager creates a notice for unit 3 from 1 January to 28 February 2026 as of 15 April 2026
    Then the notice is a level 1 reminder with 0.00 fee and 40.00 total
