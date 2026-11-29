@browser
Feature: Economic plan tables stay inside their cards
  Calculated advances and planned costs remain readable by scrolling each table
  on a phone, without moving the whole page sideways.

  Scenario Outline: Complete economic plan amounts remain reachable on phone and desktop
    Given eight equal WEG units with long owner names and five-digit planned costs
    When I calculate and display their <state> economic plan
    Then both economic plan tables scroll independently on a 360 pixel phone and retain their desktop values

    Examples:
      | state      |
      | calculated |
      | finalized  |

  Scenario Outline: One owner's advances identify the unit belonging to each amount
    Given one WEG owner holds Vorderhaus and Hinterhaus with unequal shares
    When I calculate and display their <state> economic plan
    Then each unit identifies its own annual and monthly advance on desktop and phone

    Examples:
      | state      |
      | calculated |
      | finalized  |

  Scenario Outline: An uneven annual advance names the months of its installments
    Given one WEG owner holds a single unit with planned costs of 1000 euros
    When I calculate and display their <state> economic plan
    Then the monthly Hausgeld reads 83,34 € for January to April and 83,33 € for May to December on desktop and phone

    Examples:
      | state      |
      | calculated |
      | finalized  |
