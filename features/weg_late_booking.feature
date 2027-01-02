Feature: The statement names a payment it credits for a year that was already closed
  A payment is credited in the annual settlement of the year of its value date. When the bank line was overlooked and the
  payment is booked only after that settlement was finalized, no finalized settlement changes: the first settlement that is not
  finalized credits the payment once and says so, naming the payment, its value date and the year that was already closed, so
  that both years together show what the bank shows.

  @engine_m4_19
  Scenario: A payment booked after its year was finalized is credited once by this year's statement, which names it and the closed year
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year but November and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the November payment of last year is booked after that annual settlement was finalized
    Then the draft annual settlement of this year shows paid Hausgeld of 1800 euros for Anna
    And the two years together credit 8400 euros for 8400 euros received
    And the finalized annual settlement of last year keeps its digest, figures and PDF
    When I finalize the annual settlement of this year
    Then its statement and PDF name the November payment, last year as the closed year and the 600 euros once
    And the finalized annual settlement of last year keeps its digest, figures and PDF

  @browser
  @engine_m4_19
  Scenario: The statement page names the late payment at desktop width and on a 360 pixel phone
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year but November and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the November payment of last year is booked after that annual settlement was finalized
    And I finalize the annual settlement of this year
    Then on the statement page Anna's Hausgeld gezahlt is 1.800,00 and the late payment is named without horizontal scrolling
