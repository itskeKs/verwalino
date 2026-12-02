@area:weg
Feature: A MEA share typed with a thousands dot is refused, not read as a decimal point
  A manager who writes "1.000" for one thousand means 1000 in German. Read as a decimal point it
  would be stored as 1, a thousandth of the share, and every Hausgeld and cost distribution that
  reads it would be wrong. A dot that can be a thousands dot is therefore refused with a sentence
  that offers both readings of what was typed, the whole number and the decimal comma, both when an
  owner is assigned and when an entry is corrected; nothing is stored. What the page itself shows
  and sends back, such as 12.125, still goes through.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG unit of 1000 MEA and an owner who is not yet assigned to it

  Scenario Outline: Assigning an owner with a MEA share typed with a thousands dot is refused
    When the manager assigns the owner to the unit from 1 January 2020 with the MEA share "<typed>"
    Then the manager is offered the whole number "<whole>" and the decimal "<decimal>" for the MEA share
    And the unit has no owner

    Examples:
      | typed  | whole | decimal |
      | 1.000  | 1000  | 1,000   |
      | 12.125 | 12125 | 12,125  |

  Scenario Outline: A MEA share without a thousands dot is stored as it is written
    When the manager assigns the owner to the unit from 1 January 2020 with the MEA share "<typed>"
    Then the owner's MEA share is stored as <stored>

    Examples:
      | typed  | stored |
      | 1000   | 1000   |
      | 0,5    | 0.5    |
      | 12,125 | 12.125 |
      | 30.0   | 30     |

  Scenario Outline: Correcting an entry to a MEA share typed with a thousands dot is refused
    Given the owner is assigned to the unit from 1 January 2020 with a MEA share of 30
    When the manager corrects the entry to the MEA share "<typed>"
    Then the manager is offered the whole number "<whole>" and the decimal "<decimal>" for the MEA share
    And the owner's MEA share stays 30 and the entry is not corrected

    Examples:
      | typed  | whole | decimal |
      | 1.000  | 1000  | 1,000   |
      | 12.125 | 12125 | 12,125  |

  @browser
  Scenario Outline: The unit page refuses a thousands dot and saves the same share written without it at <width> px
    When I assign the owner on the unit page with the MEA share "1.000" at <width> px
    Then the form refuses the share, offers the whole number "1000" and the decimal "1,000", and nothing is saved
    When I assign the owner with the MEA share "1000" instead
    Then the unit page lists the entry with the MEA share 1000

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: The correction opens a stored share with a decimal comma and keeps it at <width> px
    Given the owner is assigned to the unit from 1 January 2020 with a MEA share of 12,125
    When I open the correction of the entry on the unit page at <width> px
    Then the correction shows the MEA share "12,125"
    When I move the start of the entry to 1 February 2020 and save the correction
    Then the unit page lists the corrected entry from 01.02.2020 with the MEA share 12.125

    Examples:
      | width |
      | 1280  |
      | 360   |
