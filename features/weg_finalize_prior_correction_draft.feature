Feature: A WEG statement waits for the correction draft of the year before
  A finalized year stays in force while its correction is a draft, so the next year calculates on the figures of the year
  as it was finalized. Finalizing the next year then would keep an opening balance that the correction changes later.
  A Jahresabrechnung or a Vermögensbericht is therefore not finalized while the year before has a correction draft; the
  refusal names the earlier year and leads to the draft. Calculating stays possible. Once the draft is finalized or
  deleted the statement opens with the closing balance of the year that stands.

  Background:
    Given a WEG with one owner whose 2025 statement is finalized after 11000 euros Hausgeld and 1000 euros reserve share against a Soll of 12000 euros
    And the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open

  Scenario: The next year calculates but is not finalized while the year before has a correction draft
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    When I calculate the 2026 statement
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2026 statement
    Then it is refused until the correction draft of the 2025 statement is finalized or deleted
    And the refusal leads to the correction draft of 2025

  Scenario: The next year opens with the corrected closing balance once the correction is finalized
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    And the correction of the 2025 statement is finalized with a closing balance of 500 euros
    When I calculate the 2026 statement
    Then its reserve opens with 500 euros and closes with 500 euros
    When I finalize the 2026 statement
    Then it is finalized

  Scenario: An asset report of the next year waits for the correction draft too
    Given an asset report for 2026
    When I calculate the 2026 asset report
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2026 asset report
    Then the asset report is refused until the correction draft of the 2025 statement is finalized or deleted
    And the refusal leads to the correction draft of 2025
    Given the correction of the 2025 statement is finalized with a closing balance of 500 euros
    When I calculate the 2026 asset report
    Then its reserve opens with 500 euros and closes with 500 euros
    When I finalize the 2026 asset report
    Then it is finalized
