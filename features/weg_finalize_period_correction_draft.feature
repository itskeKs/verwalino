Feature: A Vermögensbericht waits for the correction draft of the Jahresabrechnung of its own period
  A Vermögensbericht does not compute the reserve of its period: it copies the ledger of the Jahresabrechnung that stands for the
  period. A finalized Jahresabrechnung stands while its correction is a draft, so a Vermögensbericht finalized then would keep a
  reserve that the correction changes. It is therefore not finalized while that Jahresabrechnung has a correction draft; the refusal
  names the period and leads to the draft. Calculating stays possible. Once the draft is finalized or deleted, the Vermögensbericht
  copies the statement that stands.

  Background:
    Given a WEG with one owner whose 2025 statement is finalized after 11000 euros Hausgeld and 1000 euros reserve share against a Soll of 12000 euros
    And the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open
    And an asset report for 2025

  @engine_m4_20
  Scenario: The asset report calculates but is not finalized while the Jahresabrechnung of its period has a correction draft
    When I calculate the 2025 asset report
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2025 asset report
    Then the asset report is refused until the correction draft of the 2025 statement is finalized or deleted
    And the refusal leads to the correction draft of 2025

  @engine_m4_20
  Scenario: The asset report copies the corrected reserve once the correction is finalized
    Given the correction of the 2025 statement is finalized with a closing balance of 500 euros
    When I calculate the 2025 asset report
    Then its reserve opens with 0 euros and closes with 500 euros
    When I finalize the 2025 asset report
    Then it is finalized

  @engine_m4_20
  Scenario: The asset report keeps the reserve of the statement once the correction draft is deleted
    Given the correction draft of the 2025 statement is deleted
    When I calculate the 2025 asset report
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2025 asset report
    Then it is finalized
    And the 2025 statement still shows 12000 euros paid
