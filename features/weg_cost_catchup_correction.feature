@area:settlement
Feature: A WEG year stays correctable after a later statement caught its payment up
  A payment of a closed year that its statement did not charge is charged once by the next statement, and that statement keeps
  it. A year in between can still be corrected, in any order: its correction calculates and finalizes without charging the
  payment a second time, so the statements in force charge the cost exactly once and never above its amount. Finalized
  statements keep their figures, their digest and their PDF.

  Scenario: A correction of the year before the statement that caught the payment up charges nothing for it
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    When I correct the 2024 annual statement and calculate it
    Then it calculates and charges no Gartenpflege
    When I finalize the correction of the 2024 annual statement
    Then the finalized annual statements of 2023, 2024 and 2025 keep their digest, figures and PDF
    And the statements in force charge the Gartenpflege of 1200 euros once

  Scenario: The later year recalculated while the correction of the earlier one is a draft still charges the payment
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    And a correction of the 2024 annual statement is open as a draft
    When I correct the 2025 annual statement and calculate it
    Then it still charges the Gartenpflege of 1200 euros

  Scenario: The later year corrected first keeps its payment, and the correction of the year before charges nothing for it
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    When I correct the 2025 annual statement and finalize it
    And I correct the 2024 annual statement and calculate it
    Then it calculates and charges no Gartenpflege
    When I finalize the correction of the 2024 annual statement
    Then the statements in force charge the Gartenpflege of 1200 euros once
