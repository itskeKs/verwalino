Feature: One standing statement per period of a WEG reserve
  A correction of a finalized annual statement starts as a draft. Until it is finalized the finalized statement
  stays in force: the next year opens with its closing balance, and a second statement of the same period is refused,
  while the correction itself stays possible. A draft correction computes its own reserve ledger from its own figures
  instead of showing the ledger of the statement it corrects.

  @engine_m4_20
  Scenario: A second statement for a finalized year is refused while its correction stays possible
    Given a WEG with one owner whose annual statements for 2024 and 2025 are finalized
    When I create a second annual statement for 2025
    Then it is refused because the period overlaps a finalized WEG statement
    And a correction of the finalized 2025 statement can still be created

  @engine_m4_20
  Scenario: The next year calculates while a correction of the year before is a draft
    Given a WEG with one owner whose annual statements for 2024 and 2025 are finalized
    And a correction of the 2025 statement is open as a draft
    When I calculate the annual statement for 2026
    Then it calculates and its reserve ledger opens with the closing balance of the finalized 2025

  @engine_m4_20
  Scenario: A corrected plan lets the draft correction book its own reserve share
    Given a WEG with one owner who paid 11000 euros Hausgeld and 1000 euros reserve share against a Soll of 12000 euros
    When the plan is corrected to a Soll of 11500 euros and the 2025 statement is corrected
    Then the draft correction shows 11500 euros paid and a reserve ledger of plus 1000, minus 500 and a closing balance of 500 euros
