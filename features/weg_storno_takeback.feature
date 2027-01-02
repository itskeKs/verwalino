Feature: The statement names the credit that a Storno of a later year took back
  A payment is credited in the annual settlement of the year it was received. When a finalized settlement credited a
  payment and the payment is reversed afterwards (a returned direct debit), the Storno counts as a negative payment in
  the settlement of the year it is booked in, so that the two years together show what the bank shows. The finalized
  settlement does not change, and the settlement of the later year says which payment was taken back, which year had
  credited it, when it was reversed and how much was taken back.

  @engine_m4_19
  Scenario: A Storno booked in the next year is taken back there and the statement names the credit and its year
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the December payment of last year is reversed with a Storno
    Then the draft annual settlement of this year shows paid Hausgeld of 600 euros for Anna
    And the two years together credit 7800 euros for 8400 euros received and 600 euros returned
    And the finalized annual settlement of last year keeps its digest, figures and PDF
    When I finalize the annual settlement of this year
    Then its statement and PDF name the December payment, last year as the year that credited it, the day of the Storno and the 600 euros taken back
    And the finalized annual settlement of last year keeps its digest, figures and PDF

  @browser
  @engine_m4_19
  Scenario: The statement page names the credit taken back at desktop width and on a 360 pixel phone
    Given Anna owns the only unit of a WEG whose Hausgeld is 600 euros a month
    And Anna has paid the 600 euros of every month of last year and the annual settlement of last year is finalized
    And Anna has paid 600 euros of Hausgeld twice at the start of this year
    When the December payment of last year is reversed with a Storno
    And I finalize the annual settlement of this year
    Then on the statement page Anna's Hausgeld gezahlt is 600,00 and the credit taken back is named without horizontal scrolling
