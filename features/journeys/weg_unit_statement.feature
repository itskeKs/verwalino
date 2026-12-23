@browser @journey
Feature: Review a selected WEG annual-statement unit

  @engine_m4_19
  Scenario: Review Anna's draft and final statement with a long name and receipt
    Given Anna Berg's WEG has a second owner with a long unbroken name and a long receipt filename
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    When I prepare their computed WEG annual settlement
    Then the selected draft and its released receipt fit a 360 pixel phone
    When I finalize their WEG annual settlement
    Then I review Anna's selected unit, return from evidence, switch units and reload at desktop and phone widths
    And finalization has not changed the booked Hausgeld payments
