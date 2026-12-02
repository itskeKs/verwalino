@area:weg
Feature: A unit's MEA typed with a thousands dot is refused, not stored a thousand times too small
  A manager who writes "1.000" for one thousand means 1000 in German. Read as a decimal point it
  would be stored as 1, a thousandth of the share, and every distribution that reads the unit's MEA
  would be wrong. A unit's MEA is a whole number, so a text that looks like a German thousands
  notation is refused with a sentence that says to write the number without dots, both when a unit
  is added and when its MEA is changed; nothing is stored. The same number written without dots is
  stored as it is. The CSV master import has no MEA column, so no row can carry one.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG property with a confirmed MEA scale of 1000000

  Scenario Outline: Adding a unit with a MEA typed with a thousands dot is refused
    When the manager adds a unit with the MEA "<typed>"
    Then the manager is told to write the MEA "<typed>" as "<whole>"
    And the property has no unit

    Examples:
      | typed     | whole   |
      | 1.000     | 1000    |
      | 10.000    | 10000   |
      | 12.125    | 12125   |
      | 1.000.000 | 1000000 |

  Scenario Outline: A MEA written without a dot is stored as it is written
    When the manager adds a unit with the MEA "<typed>"
    Then the unit is stored with the MEA <stored>

    Examples:
      | typed   | stored  |
      | 1000    | 1000    |
      | 250     | 250     |
      | 1000000 | 1000000 |

  Scenario Outline: Changing a unit's MEA to a text with a thousands dot is refused
    Given the property has a unit of 250 MEA
    When the manager changes the unit's MEA to "<typed>"
    Then the manager is told to write the MEA "<typed>" as "<whole>"
    And the unit's MEA stays 250

    Examples:
      | typed  | whole |
      | 1.000  | 1000  |
      | 10.000 | 10000 |

  Scenario: Changing a unit's MEA to a number without a dot stores it
    Given the property has a unit of 250 MEA
    When the manager changes the unit's MEA to "1000"
    Then the unit is stored with the MEA 1000

  @browser
  Scenario Outline: The unit form refuses a thousands dot at the MEA field and saves the same number written without it at <width> px
    When I add a unit on the property page with the MEA "1.000" at <width> px
    Then the form refuses the MEA at its field, says to write "1000", and nothing is saved
    When I save the unit with the MEA "1000" instead
    Then the property page lists the unit with the MEA 1000

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: The edit form opens a stored MEA without decimals and refuses a thousands dot at <width> px
    Given the property has a unit of 250 MEA
    When I open the edit form of the unit on the property page at <width> px
    Then the form shows the MEA "250"
    When I change the MEA to "10.000" and save the unit
    Then the form refuses the MEA at its field, says to write "10000", and the unit keeps the MEA 250
    When I save the unit with the MEA "300" instead
    Then the property page lists the unit with the MEA 300

    Examples:
      | width |
      | 1280  |
      | 360   |
