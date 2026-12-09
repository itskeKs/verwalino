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

  @browser
  Scenario Outline: The manager makes the notice of unit 2 in the form and reads it as a draft and as a letter
    # The user check of #1127 at both widths. VERWALINO_CAPTURE_DESIGN=1 writes the pictures of DESIGN.md.
    When the manager fills in the form of a notice for unit 2 from 1 January to 31 March 2026 as of 15 April 2026 at <width> px
    Then the form offers the units of the WEG and no single owner
    When the manager creates the notice in the form
    Then the draft is addressed to "Bernd Brandt und Carla Brandt" and demands 80,00 € for January and February only
    When the manager confirms "Mahnung ausgeben"
    Then the list shows the notice under "Bernd Brandt und Carla Brandt" as issued at level 1
    And the letter of the issued notice names "Bernd Brandt und Carla Brandt" and demands 80,00 €

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: Owners at different postal addresses get one notice whose letter has one copy per address
    # Owner decision of 2026-12-06 on #1051 (part K, #1134): one notice, one number of level and amounts, one PDF with a
    # copy of the letter for each distinct postal address, each naming all owners.
    Given Carla Brandt lives at "Seeweg 2, 20095 Hamburg" and Bernd Brandt at "Dachweg 1, 10115 Berlin"
    When the manager creates a notice for unit 2 from 1 January to 31 March 2026 as of 15 April 2026
    And the manager issues the notice
    Then the notice is a level 1 reminder with 0.00 fee and 80.00 total
    And the letter of the issued notice has two copies, each a level 1 reminder of 80,00 € naming "Bernd Brandt und Carla Brandt": one to "Dachweg 1, 10115 Berlin" and one to "Seeweg 2, 20095 Hamburg"

  @browser
  Scenario Outline: The manager makes the notice of unit 2 for owners at different postal addresses and reads both letters
    # The user check of #1134 at both widths. VERWALINO_CAPTURE_DESIGN=1 writes the pictures of DESIGN.md;
    # VERWALINO_CAPTURE_STATE=before on the previous code shows the refusal of the notice.
    Given Carla Brandt lives at "Seeweg 2, 20095 Hamburg" and Bernd Brandt at "Dachweg 1, 10115 Berlin"
    When the manager fills in the form of a notice for unit 2 from 1 January to 31 March 2026 as of 15 April 2026 at <width> px
    And the manager creates the notice of the owners at different addresses in the form
    Then the draft is addressed to "Bernd Brandt und Carla Brandt" and demands 80,00 € for January and February only
    When the manager confirms "Mahnung ausgeben"
    Then the list shows the notice under "Bernd Brandt und Carla Brandt" as issued at level 1
    And the letter of the issued notice has two copies, each a level 1 reminder of 80,00 € naming "Bernd Brandt und Carla Brandt": one to "Dachweg 1, 10115 Berlin" and one to "Seeweg 2, 20095 Hamburg"

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: A notice that names one owner, made before the unit decision, is still read under its owner
    # Before the decision a notice was made per owner: Carla Brandt alone was asked for her former share of 20.00 euros
    # a month of unit 2 for January and February. Such a notice stays as it was made; no form makes one any more.
    Given a draft and an issued notice that name Carla Brandt alone and demand 20.00 euros each for January and February 2026 of unit 2
    When the manager opens the draft that names Carla Brandt alone at <width> px
    Then the draft is read under "Carla Brandt" and demands 40,00 € for January and February only
    And the letter of the issued notice that names Carla Brandt alone names no other owner and demands 40,00 €

    Examples:
      | width |
      | 1280  |
      | 360   |
