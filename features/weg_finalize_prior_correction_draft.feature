Feature: A WEG statement waits for the correction draft of the year before
  A finalized year stays in force while its correction is a draft, so the next year calculates on the figures of the year
  as it was finalized. Finalizing the next year then would keep an opening balance that the correction changes later.
  A Jahresabrechnung or a Vermögensbericht is therefore not finalized while the year before has a correction draft; the
  refusal names the earlier year and leads to the draft. Calculating stays possible. Once the draft is finalized or
  deleted the statement opens with the closing balance of the year that stands.

  Background:
    Given a WEG with one owner whose 2025 statement is finalized after 11000 euros Hausgeld and 1000 euros reserve share against a Soll of 12000 euros

  @engine_m4_20
  Scenario: The next year calculates but is not finalized while the year before has a correction draft
    Given the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    When I calculate the 2026 statement
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2026 statement
    Then it is refused until the correction draft of the 2025 statement is finalized or deleted
    And the refusal leads to the correction draft of 2025

  @engine_m4_20
  Scenario: The next year opens with the corrected closing balance once the correction is finalized
    Given the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    And the correction of the 2025 statement is finalized with a closing balance of 500 euros
    When I calculate the 2026 statement
    Then its reserve opens with 500 euros and closes with 500 euros
    When I finalize the 2026 statement
    Then it is finalized

  @engine_m4_20
  Scenario: An asset report of the next year waits for the correction draft too
    Given the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open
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

  @engine_m4_20
  Scenario: A correction draft that took back its own reserve entries finalizes with the figures of the statement it corrects
    Given a confirmed Kostenbeleg of 1000 euros without a payment and an accepted Beschluss
    And a correction draft of the 2025 statement is open without a corrected plan
    When the manager records an Entnahmekorrektur of 100 euros, a Sonstige Korrektur of -50 euros and a Sonstige Korrektur of 30 euros on the draft
    Then the reserve of the draft closes with -120 euros
    And the draft cannot be deleted, and the refusal names the button "Korrektur zurücknehmen" that the reserve ledger offers on each of its three entries
    When the manager takes back the Sonstige Korrektur of -50 euros
    Then the reserve of the draft closes with -70 euros
    When the manager takes back the Entnahmekorrektur
    Then the take-back is refused because the positive corrections of the receipt of 30,00 € exceed the remaining withdrawals
    And the reserve of the draft still closes with -70 euros
    When the manager takes back the Sonstige Korrektur of 30 euros and then the Entnahmekorrektur
    Then the reserve of the draft closes with 0 euros and shows no Entnahmen and no Sonstige Korrekturen
    And the draft keeps its six entries and cannot be deleted, and the refusal says that only finalizing is left
    When the manager finalizes the correction draft
    Then the correction shows paid 12000 euros and a reserve closing balance of 0 euros
    And the statement it corrects shows the same figures
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    When I calculate the 2026 statement
    Then its reserve opens with 0 euros and closes with 0 euros
    When I finalize the 2026 statement
    Then it is finalized

  @engine_m4_20
  Scenario: A corrected closing balance stays when an entry of the correction draft is recorded and taken back
    Given the plan of 2025 is corrected to a Soll of 11500 euros and a correction draft of the 2025 statement is open
    And a confirmed Kostenbeleg of 1000 euros without a payment and an accepted Beschluss
    When the manager records an Entnahmekorrektur of 100 euros on the draft
    Then the reserve of the draft closes with 400 euros
    When the manager takes back the Entnahmekorrektur
    Then the reserve of the draft closes with 500 euros
    When the manager finalizes the correction draft
    Then the correction shows paid 11500 euros and a reserve closing balance of 500 euros
    Given a statement for 2026 on a Soll of 12000 euros with 12000 euros Hausgeld booked
    When I calculate the 2026 statement
    Then its reserve opens with 500 euros and closes with 500 euros
    When I finalize the 2026 statement
    Then it is finalized

  @browser
  @engine_m4_20
  Scenario: The manager follows the sentence of a correction draft with the button of the reserve ledger
    Given a confirmed Kostenbeleg of 1000 euros without a payment and an accepted Beschluss
    And a correction draft of the 2025 statement is open without a corrected plan
    When the manager records an Entnahmekorrektur of 100 euros, a Sonstige Korrektur of -50 euros and a Sonstige Korrektur of 30 euros on the draft
    And the manager opens the correction draft at 1280 and 360 pixels
    Then the draft says that it cannot be deleted and names the button "Korrektur zurücknehmen", which the Rücklagenbuch shows on its three entries
    When the manager takes back the three entries on the page with that button
    Then the draft says that only finalizing is left and the Rücklagenbuch shows no such button
