Feature: The statement names a refund that touches a year that was already finalized
  A refund (an outgoing payment) counts negative in the annual settlement of the year of its value date. When it is booked only
  after that settlement was finalized, the first settlement that is not finalized counts it once and names it as a line of its
  own with a minus sign, next to the late credits. When a finalized settlement charged a refund and the refund is reversed
  afterwards, the Storno gives the amount back in the settlement of the year it is booked in, which names it in its own
  paragraph. The finalized settlement does not change, and an owner without such a refund sees no new line and no new paragraph.

  @engine_m4_19
  Scenario: A refund booked after its year was finalized is counted once by this year's statement, which names it with a minus sign
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When a refund of 100 euros of Hausgeld, dated 20 December of last year, is booked after that annual settlement was finalized
    Then the draft annual settlement of this year shows paid Hausgeld of 1100 euros for Anna
    And the two years together credit 8300 euros for 8400 euros received and 100 euros refunded
    And the finalized annual settlement of last year keeps its digest, figures and PDF
    When I finalize the annual settlement of this year
    Then its statement and PDF name the refund of 20 December, last year as the closed year and minus 100 euros once
    And the finalized annual settlement of last year keeps its digest, figures and PDF

  @engine_m4_19
  Scenario: A refund that last year charged and that is reversed this year is given back there, and the statement names it
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year, was refunded 100 euros of Hausgeld on 10 November of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the refund of 100 euros is reversed with a Storno
    Then the draft annual settlement of this year shows paid Hausgeld of 1300 euros for Anna
    And the two years together credit 8400 euros for 8400 euros received and 100 euros refunded and returned
    And the finalized annual settlement of last year keeps its digest, figures and PDF
    When I finalize the annual settlement of this year
    Then its statement and PDF name the refund of 10 November, the day of the Storno and the 100 euros given back once
    And the finalized annual settlement of last year keeps its digest, figures and PDF

  @engine_m4_19
  Scenario: An owner without such a refund sees no new line and no new paragraph
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When I finalize the annual settlement of this year
    Then its statement and PDF name no refund and no refund paragraph

  @browser
  @engine_m4_19
  Scenario: The statement page names both refund lines at desktop width and on a 360 pixel phone
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year, was refunded 120 euros of Hausgeld on 10 November of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the refund of 120 euros is reversed with a Storno
    And a refund of 100 euros of Hausgeld, dated 20 December of last year, is booked after that annual settlement was finalized
    And I finalize the annual settlement of this year
    Then on the statement page Anna's Hausgeld gezahlt is 1.220,00 and both refund lines are named without horizontal scrolling
