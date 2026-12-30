@area:weg
Feature: Dunning level of special levies
  Every special levy has its own dunning level, also when two levies of one unit fall due in
  the same month. A notice is made for a unit: it demands the unit's levy once, whoever of the
  owners of the unit pays it.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has two owners and an adopted roof repair resolution
    And two roof repair levies of 5000 euros fall due on 5 June and on 25 June 2026

  Scenario: A reminded and paid levy does not escalate the other levy of the month
    Given Anna's unit was reminded about the first levy on 10 June and again on 12 June 2026
    And Anna paid her 3000 euro share of the first levy on 20 June 2026
    When the manager creates a notice for Anna's unit for its June levy arrears as of 28 June 2026
    Then the notice is a level 1 reminder with 0.00 fee and 3000.00 total

  Scenario: A levy reminded twice and still open gets the level 3 notice
    Given Anna's unit was reminded about the first levy on 10 June and again on 12 June 2026
    When the manager creates a notice for Anna's unit for its June levy arrears as of 14 June 2026
    Then the notice is a level 3 dunning with 0.00 fee and 3000.00 total

  Scenario: The levy of a unit is one item of one notice for the unit
    Given a roof repair levy of 1000 euros falls due on 1 June 2026
    When the manager creates a notice for unit 2 for the levy due on 1 June 2026 as of 15 June 2026
    Then the notice is a level 1 reminder with 0.00 fee and 400.00 total
    And the notice is for unit 2 and lists the levy as one item of 400.00 euros due on 1 June 2026
    And the notice is addressed to "Berta Berg"

  Scenario: A levy recorded later for the same day starts at level 1
    Given the owners resolved a fee of 2.50 euros for levels 2 and 3
    And Anna's unit was reminded about the first levy on 10 June and again on 12 June 2026
    And Anna paid her 3000 euro share of the first levy on 20 June 2026
    And a further roof repair levy of 5000 euros was recorded for 5 June 2026
    When the manager creates a notice for Anna's unit for 1 to 5 June as of 28 June 2026
    Then the notice is a level 1 reminder with 0.00 fee and 3000.00 total

  Scenario: A notice for both levies of a day lists both and counts each afterwards
    Given the owners resolved a fee of 2.50 euros for levels 2 and 3
    And Anna's unit was reminded about the first levy on 10 June and again on 12 June 2026
    And a further roof repair levy of 5000 euros was recorded for 5 June 2026
    When the manager creates a notice for Anna's unit for 1 to 5 June as of 14 June 2026
    Then the notice is a level 3 dunning with 2.50 fee and 6002.50 total
    And it lists two levies of 3000.00 euros due on 5 June
    When the manager issues that notice
    And Anna paid her 3000 euro share of the first levy on 20 June 2026
    And the manager creates a notice for Anna's unit for 1 to 5 June as of 28 June 2026
    Then the notice is a level 2 dunning with 2.50 fee and 3002.50 total
