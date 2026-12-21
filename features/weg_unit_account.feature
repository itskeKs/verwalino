Feature: The Hausgeld account is kept per unit
  Under the owner decision of 1 December 2026 the co-owners of a unit are one party with one claim and one account per
  unit. Nobody pays a share: every payment is credited to the unit's one claim, a payment that names its unit to that
  unit, and any other payment to the units its payer owes by his own Soll. A transfer that does not follow the own Soll
  is still weighed by it.

  Background:
    Given a WEG where Anna Albers owns unit 1, Bernd Brandt and Carla Brandt own unit 2 together and Bernd Brandt owns the Stellplatz unit 3
    And the Wirtschaftsplan 2026 of 1200 euros by MEA is finalized with the Hausgeld due on the 1st

  Scenario: The account of a unit names its owners and shows the one claim of the unit
    Given Bernd Brandt paid 40 euros for March 2026 naming unit 2 and Carla Brandt paid nothing
    When the manager opens the Hausgeld account of unit 2 from 1 January to 31 March 2026
    Then the account names Bernd Brandt and Carla Brandt as its owners
    And the account shows 40 euros open for January and for February and nothing open for March
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 March 2026
    Then the account shows 20 euros open for each of January, February and March

  Scenario: A payment without a unit is credited by the own Soll of its payer
    Given Bernd Brandt paid 40 euros for January 2026 without a unit and Carla Brandt paid 20 euros for January 2026 without a unit
    When the manager opens the Hausgeld account of unit 2 from 1 January to 31 January 2026
    Then the account shows nothing open for January and a Soll of 40 euros
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 January 2026
    Then the account shows nothing open for January and a Soll of 20 euros

  Scenario: A transfer that does not follow the own Soll is weighed by it
    Given Bernd Brandt paid 60 euros for March 2026 without a unit and Carla Brandt paid nothing
    When the manager opens the Hausgeld account of unit 2 from 1 March to 31 March 2026
    Then the account shows 10 euros open for March
    When the manager opens the Hausgeld account of unit 3 from 1 March to 31 March 2026
    Then the account shows a credit of 10 euros for March

  Scenario: The Storno of a payment without a unit takes back what each unit was credited
    Given Bernd Brandt paid 40 euros for March 2026 without a unit and the manager reversed that payment
    When the manager opens the Hausgeld account of unit 2 from 1 March to 31 March 2026
    Then the account shows 40 euros open for March
    When the manager opens the Hausgeld account of unit 3 from 1 March to 31 March 2026
    Then the account shows 20 euros open for March

  Scenario: A levy payment without a unit is credited by the own levy of its payer
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And Bernd Brandt paid 400 euros Sonderzahlung for June 2026 without a unit and Carla Brandt paid 200 euros
    When the manager opens the Hausgeld account of unit 2 from 1 June to 30 June 2026
    Then the levy of the account is settled with 400 euros
    When the manager opens the Hausgeld account of unit 3 from 1 June to 30 June 2026
    Then the levy of the account is settled with 200 euros

  Scenario: A levy paid after its due month without a period is credited by the open levy and settles it
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And the Fristenmonitor of 20 July 2026 reports a positive open-item count marked as overdue
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit and Carla Brandt paid 200 euros the same way
    When the manager opens the Hausgeld account of unit 2 from 1 January to 31 December 2026
    Then the levy of the account is settled with 400 euros
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 December 2026
    Then the levy of the account is settled with 200 euros
    And the account holds no credit that names no period
    And the Fristenmonitor of 20 July 2026 counts two overdue items fewer

  Scenario: Two levies paid late one after the other without a period are both settled
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And a second special levy of 1000 euros due on 1 September 2026 is allocated by MEA
    And the Fristenmonitor of 20 October 2026 reports a positive open-item count marked as overdue
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit and Carla Brandt paid 200 euros the same way
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 October 2026 without a period and without a unit and Carla Brandt paid 200 euros the same way
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 December 2026
    Then both levies of the account are settled with 200 euros
    And the account holds no credit that names no period
    When the manager opens the Hausgeld account of unit 2 from 1 January to 31 December 2026
    Then both levies of the account are settled with 400 euros
    And the account holds no credit that names no period
    And the Fristenmonitor of 20 October 2026 counts four overdue items fewer

  Scenario: Two levies paid late are settled whatever the order in which the payments were booked
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And a second special levy of 1000 euros due on 1 September 2026 is allocated by MEA
    And the Fristenmonitor of 20 October 2026 reports a positive open-item count marked as overdue
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 October 2026 without a period and without a unit and Carla Brandt paid 200 euros the same way
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit and Carla Brandt paid 200 euros the same way
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 December 2026
    Then both levies of the account are settled with 200 euros
    And the account holds no credit that names no period
    When the manager opens the Hausgeld account of unit 2 from 1 January to 31 December 2026
    Then both levies of the account are settled with 400 euros
    And the Fristenmonitor of 20 October 2026 counts four overdue items fewer

  Scenario: A levy payment without a period that is larger than the open levy leaves the surplus as a credit on the levy
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And Bernd Brandt paid 500 euros Sonderzahlung on 15 July 2026 without a period and without a unit
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 December 2026
    Then the levy of the account has 200 euros of Soll and 250 euros of Ist and a credit of 50 euros
    And the account holds no credit that names no period

  Scenario: The Storno of a levy paid late without a period opens the levy again with the old amount
    Given a special levy of 1000 euros due on 1 June 2026 is allocated by MEA
    And Bernd Brandt paid 400 euros Sonderzahlung on 15 July 2026 without a period and without a unit and the manager reversed that payment
    When the manager opens the Hausgeld account of unit 3 from 1 January to 31 December 2026
    Then the levy of the account is open with 200 euros

  Scenario: A transfer over two units of one owner is suggested per unit and booked with its units
    Given Bernd Brandt transferred 60 euros on 2 March 2026 for "Hausgeld März Whg 2 und Stellplatz"
    When the manager looks at the suggestion for the bank line
    Then the suggestion names unit 2 with 40 euros and unit 3 with 20 euros
    When the manager accepts the suggestion as it stands
    Then the booked payments name unit 2 with 40 euros and unit 3 with 20 euros
