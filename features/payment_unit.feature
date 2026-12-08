Feature: Payment unit
  An owner payment names the unit it pays. When an owner holds two units of one WEG, the payer decides with the purpose of
  the transfer which unit a payment is for, so the manager records that choice when assigning a bank line or booking a
  payment. A payment without a unit keeps its meaning, and a unit the payer never held is refused.

  Background:
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3

  Scenario: One bank line is assigned to two units of the same owner
    Given Bernd Brandt transferred 60 euros on 2 March 2026 for "Hausgeld März Whg 2 und Stellplatz"
    When the manager assigns 40 euros to unit 2 and 20 euros to unit 3 as Hausgeld for March 2026
    Then the bank line is assigned and its two payments name unit 2 with 40 euros and unit 3 with 20 euros
    When the manager reverses the payment for unit 2
    Then the reversal names unit 2 as well

  Scenario: A unit the payer never owned is refused
    When the manager books a Hausgeld payment of 40 euros from Bernd Brandt for unit 1
    Then the payment is refused because Bernd Brandt never owned that unit and nothing is booked

  Scenario: A draft whose payer never owned its unit is not booked
    Given a draft Hausgeld payment of 40 euros from Bernd Brandt for unit 1 that was stored without the check
    When the manager books the draft
    Then the draft is refused because Bernd Brandt never owned that unit and it stays a draft

  Scenario: A payment without a unit keeps its meaning
    When the manager books a Hausgeld payment of 40 euros from Bernd Brandt without a unit
    Then the booked payment names no unit
