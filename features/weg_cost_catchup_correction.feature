@area:settlement
Feature: A WEG year stays correctable after a later statement caught its payment up
  A payment of a closed year that its statement did not charge is charged once by the next statement, and that statement keeps
  it. A year in between can still be corrected, in any order: its correction calculates and finalizes without charging the
  payment a second time, so the statements in force charge the cost exactly once and never above its amount. Finalized
  statements keep their figures, their digest and their PDF.

  @engine_m4_19
  Scenario: A correction of the year before the statement that caught the payment up charges nothing for it
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    When I correct the 2024 annual statement and calculate it
    Then it calculates and charges no Gartenpflege
    When I finalize the correction of the 2024 annual statement
    Then the finalized annual statements of 2023, 2024 and 2025 keep their digest, figures and PDF
    And the statements in force charge the Gartenpflege of 1200 euros once

  @engine_m4_19
  Scenario: The later year recalculated while the correction of the earlier one is a draft still charges the payment
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    And a correction of the 2024 annual statement is open as a draft
    When I correct the 2025 annual statement and calculate it
    Then it still charges the Gartenpflege of 1200 euros

  @engine_m4_19
  Scenario: The later year corrected first keeps its payment, and the correction of the year before charges nothing for it
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 28 December 2023 for a Gartenpflege of 1200 euros is assigned afterwards
    And the annual statement for 2025 is finalized and charges that Gartenpflege of 1200 euros
    When I correct the 2025 annual statement and finalize it
    And I correct the 2024 annual statement and calculate it
    Then it calculates and charges no Gartenpflege
    When I finalize the correction of the 2024 annual statement
    Then the statements in force charge the Gartenpflege of 1200 euros once

  @engine_m4_19
  Scenario: A line assigned after the later statement goes to its own year, and the line that statement caught up to none of the years before it
    Given a WEG with one owner whose annual statements for 2023 and 2024 are finalized
    And the bank payment of 1 May 2023 of 60 euros for a Gartenpflege of 200 euros is assigned afterwards
    And the annual statement for 2025 is finalized with the rest declared as not paid in the year and charges 60 euros of that Gartenpflege
    And a second bank payment of 14 June 2024 of 140 euros for that Gartenpflege is assigned afterwards
    When I correct the 2023 annual statement and calculate it
    Then it calculates and charges no Gartenpflege
    When I finalize the correction of the 2023 annual statement
    And I correct the 2024 annual statement and calculate it
    Then it charges the Gartenpflege payment of 140 euros of 14 June 2024
    When I finalize the correction of the 2024 annual statement
    Then the statements in force of 2023, 2024 and 2025 charge 0, 140 and 60 euros of the Gartenpflege, each bank line once
    And the finalized annual statements of 2023, 2024 and 2025 keep their digest, figures and PDF
