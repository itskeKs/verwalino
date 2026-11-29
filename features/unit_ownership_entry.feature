@browser @area:weg
Feature: A manager finds where a unit is assigned to its owner
  A manager who has marked a person as owner is led to the unit's ownership form from the person's
  page and from the unit list, without searching. The saved assignment is listed on the person's
  page and gives the Hausgeld plan the owner it needs.

  Scenario Outline: The person page leads from the owner mark to the ownership form at <width> px
    Given the WEG object "Sonnenhof" has the unit "1" and Anna Beispiel is not marked as owner
    When I mark Anna as owner and assign her the unit "1" from 1 January 2020 on her page at <width> px
    Then Anna's page lists the unit "1" of "Sonnenhof" from 01.01.2020
    And the Hausgeld plan of "Sonnenhof" for 2026 can be calculated

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: The unit list leads to the ownership form at <width> px
    Given the WEG object "Sonnenhof" has the unit "1" and Anna Beispiel is marked as owner
    When I assign Anna the unit "1" from 1 January 2020 starting at the unit list of "Sonnenhof" at <width> px
    Then Anna's page lists the unit "1" of "Sonnenhof" from 01.01.2020
    And the Hausgeld plan of "Sonnenhof" for 2026 can be calculated

    Examples:
      | width |
      | 1280  |
      | 360   |
