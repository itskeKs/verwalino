Feature: The reserve ledger of a WEG statement follows its payment record
  From engine m4.19.0 the Rücklagenbuch of a statement lists the payments its payment record counts, once over all
  standing statements of the reserve, and takes out of the reserve for the reserve shares exactly what the record says
  (#1120). A Rücklagenanteil credited by a finalized year and reversed later is taken back by the year of the Storno
  with a row of its own; a correction of an earlier year after the later year was finalized changes nothing in the
  later year, and the next year opens with the difference on a line of its own.
  One owner holds the whole WEG. Every figure is computed by hand from the bank statement and the split rule: a
  Rücklagenanteil covers only what the Hausgeld leaves of the Hausgeld-Soll unpaid, and what it covers leaves the reserve.

  @engine_m4_20
  Scenario: A Rücklagenanteil reversed after its year is taken back with its own row in the reserve development
    Given a WEG with one owner whose Wirtschaftsplan 2025 and 2026 each have a Hausgeld-Soll of 12000 euros
    And in 2025 the owner paid 11000 euros Hausgeld and a Rücklagenanteil of 1000 euros and the Jahresabrechnung 2025 is finalized
    When the Rücklagenanteil is reversed on 10.02.2026 and the owner pays 12000 euros Hausgeld in 2026
    And the Jahresabrechnung 2026 is calculated
    Then its reserve development lists the Storno with minus 1000 euros and the row "Rücklagenanteil zurückgenommen" with 1000 euros
    And the reserve of 2026 closes at 0 euros and the paid Hausgeld of 2026 is 11000 euros

  @engine_m4_20
  Scenario: A correction of 2025 after 2026 was finalized opens 2027 with the difference on a line of its own
    Given a WEG with one owner whose Wirtschaftsplan 2025 and 2026 each have a Hausgeld-Soll of 12000 euros
    And in 2025 the owner paid 11000 euros Hausgeld and a Rücklagenanteil of 1000 euros and the Jahresabrechnung 2025 is finalized
    And the owner pays 12000 euros Hausgeld in 2026 and the Jahresabrechnung 2026 is finalized with a reserve closing at 0 euros
    When the Wirtschaftsplan 2025 is corrected to a Hausgeld-Soll of 11500 euros and the corrected Jahresabrechnung 2025 is finalized
    And the owner pays 12000 euros Hausgeld in 2027 and the Jahresabrechnung 2027 is calculated
    Then the corrected Jahresabrechnung 2025 shows 11500 euros paid and a reserve closing at 500 euros
    And the reserve of 2027 opens at 500 euros with the line "Anpassung aus Korrekturen früherer Abrechnungen" of 500 euros and closes at 500 euros
    And the Jahresabrechnung 2026 still shows a reserve closing at 0 euros

  @engine_m4_20
  Scenario: A Vermögensbericht without Jahresabrechnung names the adjustment of its opening as the statement does
    Given a WEG with one owner whose Wirtschaftsplan 2025 and 2026 each have a Hausgeld-Soll of 12000 euros
    And in 2025 the owner paid 11000 euros Hausgeld and a Rücklagenanteil of 1000 euros and the Jahresabrechnung 2025 is finalized
    And the owner pays 12000 euros Hausgeld in 2026 and the Jahresabrechnung 2026 is finalized with a reserve closing at 0 euros
    When the Wirtschaftsplan 2025 is corrected to a Hausgeld-Soll of 11500 euros and the corrected Jahresabrechnung 2025 is finalized
    And the owner pays 12000 euros Hausgeld in 2027 and the Vermögensbericht 2027 is calculated
    Then the line "Erhaltungsrücklage Anfangsbestand" of the Vermögensbericht 2027 shows 500 euros with the note "Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €"

  @browser
  @engine_m4_19
  Scenario: The manager reads the adjustment of the opening on the page of a Vermögensbericht
    Given the synthetic WEG of the user check "correction after the next year" with its Vermögensbericht 2027 calculated
    When the manager opens the Vermögensbericht 2027 at 1280 and 360 pixels
    Then its line "Anfangsbestand" shows 500,00 € with the note "Anfangsbestand laut Rücklagenbuch; darin Anpassung aus Korrekturen früherer Abrechnungen: 500,00 €"

  @browser
  @engine_m4_19
  Scenario Outline: The manager reads the reserve development and the paid Hausgeld of a statement on its page
    Given the synthetic WEG of the user check "<check>" with its Jahresabrechnung <year> calculated
    When the manager opens the Jahresabrechnung <year> and looks for "<row>" at 1280 and 360 pixels
    Then the Rücklagenbuch shows "<row>" with <amount> and the Endbestand <closing>
    And the source note of the paid Hausgeld names the booking of a payment after the close of its year

    Examples: The two user checks of the issue
      | check                                   | year | row                                                     | amount     | closing    |
      | Rücklagenanteil reversed after its year | 2026 | Rücklagenanteil zurückgenommen (Zahlung vom 20.11.2025) | 1.000,00 € | 0,00 €     |
      | correction after the next year          | 2027 | Anpassung aus Korrekturen früherer Abrechnungen         | 500,00 €   | 500,00 €   |
