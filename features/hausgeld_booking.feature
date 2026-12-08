Feature: Booking the monthly Hausgeld of a finalized plan in one step per unit
  The manager books the Hausgeld that was paid during the plan year from the finalized economic plan in one
  confirmation instead of entering one payment per month. Under the owner decision of 1 December 2026 a unit has one
  claim and one account, and the full amount comes from one of its owners. The booking therefore offers one row per
  unit and month with what the account of the unit still has open, asks who paid, and never offers a month again once
  the account of the unit shows it paid.

  Scenario: A year of Hausgeld is booked in one step and is not offered again
    Given Gartenstraße 5 has a finalized plan for 2026 with a monthly Hausgeld of 600 euros for Anna Berg
    When the manager books all twelve months of unit 1 paid by Anna Berg from the bank account with January on 5 January
    Then twelve booked payments of Anna Berg for unit 1 and 2026 exist with a total of 7200 euros
    And the January payment has the value date 5 January 2026
    And the Hausgeld booking offers no open month of unit 1 any more

  Scenario: A buyer is offered the months from the transfer
    Given the second flat of Gartenstraße 5 belongs to Karl Weiß until 30 June 2026 and to Lena Roth from 1 July 2026
    When the manager opens the Hausgeld booking of the plan
    Then unit 2 is offered once a month with 400 euros, owed by Karl Weiß from January to June and by Lena Roth from July to December

  Scenario: A month with a draft payment is shown as a draft and is not booked a second time
    Given Gartenstraße 5 has a finalized plan for 2026 with a monthly Hausgeld of 600 euros for Anna Berg
    And a draft Hausgeld payment of 600 euros for Anna Berg for February 2026 exists
    When the manager opens the Hausgeld booking of the plan
    Then February 2026 of unit 1 is shown as a draft and no other month is
    And booking February 2026 of unit 1 paid by Anna Berg is refused and nothing is booked

  Scenario: A draft without a month holds the month of its value date and the refusal does not promise that booking it settles the month
    Given Gartenstraße 5 has a finalized plan for 2026 with a monthly Hausgeld of 600 euros for Anna Berg
    And a draft Hausgeld payment of 600 euros for Anna Berg dated 2 March 2026 without a period exists
    When the manager opens the Hausgeld booking of the plan
    Then March 2026 of unit 1 is shown as a draft and no other month is
    And booking March 2026 of unit 1 paid by Anna Berg is refused with the sentence for a draft without a month and nothing is booked

  Scenario: A draft of a former owner that names the unit does not hold the month of the new owner
    Given the second flat of Gartenstraße 5 belongs to Karl Weiß until 30 June 2026 and to Lena Roth from 1 July 2026
    And a draft Hausgeld payment of 400 euros from Karl Weiß for unit 2 for September 2026 dated 5 September exists
    When the manager opens the Hausgeld booking of the plan
    Then no month of unit 2 is shown as a draft
    And Lena Roth books September 2026 of unit 2 at 400 euros and when Karl Weiß's draft is booked September stays paid once

  Scenario: Twelve monthly bookings carry the whole yearly reserve into the Rücklagenbuch
    Given Gartenstraße 5 has a finalized plan for 2026 with a yearly Hausgeld of 12000 euros, 1000 euros of it for the reserve
    When the manager books all twelve months of both units from the bank account, each paid by its owner
    Then the Rücklagenbuch of the 2026 statement shows an Ist of 1000 euros against a Soll of 1000 euros
    And the twelve bookings of Berta Vollständig carry 400 euros into the reserve, four of 33.34 euros and eight of 33.33 euros

  Scenario: A co-owner pays the full Hausgeld of a unit and the months are not offered again
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3
    And the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st
    When the manager opens the Hausgeld booking of the plan
    Then unit 2 is offered for January to December with 40 euros each and unit 3 with 20 euros each
    When the manager books January to March of unit 2 at 40 euros each paid by Carla Brandt
    Then three booked payments of Carla Brandt for unit 2 exist with a total of 120 euros
    And the Hausgeld account of unit 2 shows nothing open from January to March
    And the Hausgeld booking offers April to December of unit 2 with 40 euros each and unit 3 with 20 euros each for all twelve months

  Scenario: A payer who does not owe the unit is refused
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3
    And the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st
    When the manager books March of unit 2 at 40 euros paid by Anna Albers
    Then the booking is refused with „Anna Albers schuldet das Hausgeld der Einheit 2 für März 2026 nicht.“ and nothing is booked

  Scenario: Payments booked per owner before the unit was named are credited to both units
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3
    And the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st
    And Bernd Brandt paid 40 euros for March 2026 without a unit and Carla Brandt paid 20 euros for March 2026 without a unit
    When the manager opens the Hausgeld booking of the plan
    Then March 2026 is booked for unit 2 and for unit 3 and no other month of them is

  Scenario: A month in which only one owner paid is offered with what is still open
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3
    And the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st
    And Bernd Brandt paid 40 euros for March 2026 without a unit and Carla Brandt paid nothing
    When the manager opens the Hausgeld booking of the plan
    Then March 2026 is offered for unit 2 with 20 euros and is booked for unit 3
