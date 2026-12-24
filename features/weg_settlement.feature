Feature: WEG settlement and the owner's Hausgeld balance
  The resolved cost adjustment remains separate from payments owed under the plan.

  Scenario: Saved WEG drafts are readable as soon as their success response starts
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    When I save ten 600 euro Hausgeld drafts dated 5 January 2026 and a new plan and annual settlement
    Then every new detail is readable before its save response is cleaned up

  @browser
  Scenario: Saving opens the new payment, plan and annual settlement immediately
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    When I save ten Hausgeld payments and a plan and annual settlement through the UI
    Then all first detail requests succeeded and every payment offered booking

  @engine_m4_19
  Scenario: A settlement credit offsets unpaid Hausgeld without changing the resolution
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    When I finalize their WEG annual settlement
    Then Anna's resolved Spitze is minus 800 euros and her Hausgeld arrears are 600 euros
    And Anna's resulting payment is a 200 euro credit
    And the fully paid owner's payment equals the resolved Spitze
    And the PDF explains the plan, booked payments, arrears and resulting payment
    And finalization has not changed the booked Hausgeld payments

  @engine_m4_19
  Scenario: Booked Hausgeld without an assigned year agrees with the unit ledger
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld without an assigned year
    When I finalize their WEG annual settlement
    Then Anna's resolved Spitze is minus 800 euros and her Hausgeld arrears are 600 euros
    And Anna's resulting payment is a 200 euro credit
    And the fully paid owner's payment equals the resolved Spitze
    And the PDF explains the plan, booked payments, arrears and resulting payment
    And the unit's ledger is unchanged by finalization
    And finalization has not changed the booked Hausgeld payments

  # The statement is finalized first and the resolution of the owners' meeting is linked afterwards (#900): only then
  # is its Abrechnungsspitze „beschlossen“, on the day of the resolution.
  @engine_m4_19
  Scenario: The Abrechnungsspitze is beschlossen only once the accepted resolution of the owners' meeting is linked
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 and rejected another motion
    When I finalize their WEG annual settlement
    Then the statement and its PDF do not say that the Abrechnungsspitze is beschlossen
    When I try to link the rejected resolution and an accepted resolution of another property
    Then both links are refused with a German message and the statement has no resolution
    When I link the accepted resolution of the meeting on 20 April 2027 to the statement
    Then the statement and its PDF say that the Abrechnungsspitze is beschlossen am 20.04.2027
    And the link has not changed the finalized figures, digest and lines of the statement

  @browser
  @engine_m4_19
  Scenario: The statement page links the accepted resolution at desktop width and on a 360 pixel phone
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 and rejected another motion
    When I finalize their WEG annual settlement
    Then on the statement page I link the accepted resolution and Anna's Spitze reads beschlossen am 20.04.2027 without horizontal scrolling

  # The statement counts receipts in the year they were received (value date, #904); the unit's ledger
  # keeps the month a payment is assigned to.
  @engine_m4_19
  Scenario: A payment received in January is not credited in the statement of the year it was assigned to
    Given a successor owns unit 2 from July after the plan was finalized and all costs belong to January through June
    And the successor has booked 1900 euros for December 2026 with a January 2027 value date
    When I finalize their WEG annual settlement
    Then the finalized statement and PDF show the successor's Hausgeld gezahlt as 0 euros and her Rückstand as 2400 euros with unit and ownership dates
    And the Abrechnungsspitze of unit 2 is minus 533,33 euros and belongs to the successor, not to its seller
    And the PDF names the value date as the basis of the paid Hausgeld
    And the unit's ledger is unchanged by finalization
    And finalization has not changed the booked Hausgeld payments

  @browser
  @engine_m4_19
  Scenario: The explanation of the paid Hausgeld names the value date at desktop width and on a 360 pixel phone
    Given a successor owns unit 2 from July after the plan was finalized and all costs belong to January through June
    And the successor has booked 1900 euros for December 2026 with a January 2027 value date
    When I finalize their WEG annual settlement
    Then Clara's Einzelabrechnung shows Hausgeld gezahlt 0,00 and Rückstand 2.400,00 and names the value date without horizontal scrolling

  @engine_m4_20
  Scenario: The payment received in January is credited in the statement of the next year
    Given a successor owns unit 2 from July after the plan was finalized and all costs belong to January through June
    And the successor has booked 1900 euros for December 2026 with a January 2027 value date
    When I finalize their WEG annual settlement
    And I compute the 2027 WEG annual settlement of the same property
    Then the successor's 2027 statement shows Hausgeld gezahlt 1900 euros against a plan Soll of 4800 euros
    And the 2026 and 2027 statements together credit exactly the 1900 euros received

  @browser
  @engine_m4_19
  Scenario: The owner's payment explanation fits desktop and a 360 pixel phone
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    When I finalize their WEG annual settlement
    Then the Einzelabrechnung shows all four amounts and the payment without horizontal scrolling

  @browser
  @engine_m4_19
  Scenario: Reviewing a selected unit preserves its context and never changes payments
    Given Anna Berg's WEG plan is 7200 euros and her cost share is 6400 euros
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    When I finalize their WEG annual settlement
    Then I review Anna's selected unit, return from evidence, switch units and reload at desktop and phone widths
    And finalization has not changed the booked Hausgeld payments

  @engine_m4_20
  Scenario: Plan and asset report use their key date after a July owner change
    Given Karl Weiß owns unit 2 until June and Lena Roth owns it from July
    When I finalize the asset report for their whole year
    Then the plan names Karl at the year start and the report names Lena at the year end
    And the unit owes twelve monthly Hausgeld advances of 400 euros, six while Karl owns it and six while Lena does
    And their issued dunning notices each request only their six unpaid advances
    And the annual settlement still lists both ownership periods

  @engine_m4_20
  Scenario: The plan Soll follows the dated owner after a mid-year change
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 12000 euro costs
    When I compute their WEG annual settlement
    Then Anna's Hausgeld Soll is 6000 euros and she has no Abrechnungsspitze
    And Bernd's Hausgeld Soll is 6000 euros and his Abrechnungsspitze is 0 euros

  # The Abrechnungsspitze is one amount per unit (costs, planned reserve and levy minus Hausgeld Soll); the owner on
  # the key date, the last day of the statement year, receives it, not both owners by the days of each (#899).
  @engine_m4_20
  Scenario Outline: A sold unit's Abrechnungsspitze goes to the owner on the key date
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and <costs> euro costs
    When I compute their WEG annual settlement
    Then Anna has no Abrechnungsspitze and Bernd's is <spitze> euros for unit 1
    And Anna's Hausgeld Soll and Bernd's are 6000 euros each

    Examples:
      | costs | spitze |
      | 13500 | 1500   |
      | 10800 | -1200  |

  # Once the resolution is linked, the Abrechnungsspitze goes to the owner of the unit on the day of the resolution, not
  # to the owner of the last day of the statement year (#901): Clara, who buys on 1 March 2027, receives what Bernd, the
  # owner of 31 December 2026, no longer does; Bernd and Anna keep their own Hausgeld blocks.
  @engine_m4_19
  Scenario: The Abrechnungsspitze goes to the owner on the day of the resolution
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 13500 euro costs
    When I finalize their sold unit's WEG annual settlement
    And Bernd ends his ownership on 28 February 2027 and Clara Roth owns the unit from 1 March 2027
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 of their unit
    Then Clara's Einzelabrechnung shows no Abrechnungsspitze until the resolution is linked
    When I link the accepted resolution of the meeting on 20 April 2027 to their statement
    Then Clara receives the Abrechnungsspitze of unit 1 of 1500 euros on 20.04.2027 and Bernd and Anna receive none

  @engine_m4_19
  Scenario: A unit without an owner on the day of the resolution refuses the link
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 13500 euro costs
    When I finalize their sold unit's WEG annual settlement
    And Bernd ends his ownership on 28 February 2027 and no new owner is entered
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 of their unit
    Then linking the resolution to their statement is refused with a German message and the statement is unchanged

  # The owner of the day alone with a MEA-Anteil that is neither empty, 1 nor 100 is refused like on the key date of the
  # statement (#747): a buyer entered with half a share would bear the whole Spitze (#1219).
  @engine_m4_19
  Scenario: A sole owner with a stale share on the day of the resolution refuses the link until the share is corrected
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 13500 euro costs
    When I finalize their sold unit's WEG annual settlement
    And Bernd ends his ownership on 28 February 2027 and Clara Roth owns the unit from 1 March 2027 with a share of 50
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 of their unit
    Then Clara's Einzelabrechnung shows no Abrechnungsspitze until the resolution is linked
    And linking the resolution to their statement is refused naming Clara Roth, unit 1 and 20.04.2027 and the statement is unchanged
    When I correct Clara's share of the unit to 100
    And I link the accepted resolution of the meeting on 20 April 2027 to their statement
    Then Clara receives the Abrechnungsspitze of unit 1 of 1500 euros on 20.04.2027 and Bernd and Anna receive none

  @browser
  @engine_m4_19
  Scenario: The statement page shows the owner on the day of the resolution at desktop width and on a 360 pixel phone
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 13500 euro costs
    When I finalize their sold unit's WEG annual settlement
    And Bernd ends his ownership on 28 February 2027 and Clara Roth owns the unit from 1 March 2027
    And the owners' meeting on 20 April 2027 accepted the annual settlement 2026 of their unit
    Then on the statement page I link the resolution and Clara's card shows the Spitze of unit 1 on 20.04.2027 and Bernd's and Anna's none without horizontal scrolling

  @browser
  @engine_m4_19
  Scenario: The unit's Abrechnungsspitze and the owner's Hausgeld block fit desktop and a 360 pixel phone
    Given Anna owns the whole unit until June and Bernd owns it from July with a 12000 euro plan and 13500 euro costs
    When I finalize their sold unit's WEG annual settlement
    Then Bernd's Einzelabrechnung shows the unit's Spitze of 1.500,00 provisional on the key date 31.12.2026 and Anna's none without horizontal scrolling

  @browser
  Scenario: The document addressees and key dates fit desktop and a 360 pixel phone
    Given Karl Weiß owns unit 2 until June and Lena Roth owns it from July
    When I finalize the asset report for their whole year
    Then both document pages show their dated addressees at desktop and phone widths
  @browser
  @engine_m4_19
  Scenario Outline: Long owner statements keep complete amounts inside their cards
    Given Anna-Katharina Freifrau von Hohenzollern-Sigmaringen has Anna's WEG plan and costs
    And Anna has booked 6600 euros of Hausgeld and the second owner has paid in full
    When I prepare their <state> WEG annual settlement
    Then the long owner's statement and whole snapshot hash fit desktop and a 360 pixel phone

    Examples:
      | state     |
      | computed  |
      | finalized |

  Scenario: Paid Hausgeld includes the buyer and identifies her missing amount
    Given Karl Weiß owns unit 2 until June and Lena Roth owns it from July
    And Anna, Karl and Lena have booked their twelve, six and six monthly Hausgeld payments
    When I take over their paid Hausgeld from the booked figures
    Then Anna, Karl and Lena have paid 7200, 2400 and 2400 euros
    And clearing Lena's paid amount asks for her missing Hausgeld in German

  @browser
  Scenario: Paid Hausgeld prefill and missing buyer amount fit desktop and phone
    Given Karl Weiß owns unit 2 until June and Lena Roth owns it from July
    And Anna, Karl and Lena have booked their twelve, six and six monthly Hausgeld payments
    Then the paid Hausgeld prefill and Lena's missing amount are visible on desktop and phone


  @engine_m4_19
  Scenario: Costs as planned leave no Spitze when the plan has a reserve
    Given the WEG plan has 7000 euros of costs and 6000 euros of reserve for owners with 600 and 400 MEA
    When I finalize their WEG annual settlement
    Then both owners have zero Spitze with reserve Soll of 3600 and 2400 euros and Hausgeld Soll of 7800 and 5200 euros

  # A cost belongs to the year in which it was paid, whatever its service period; heating and hot water follow their
  # consumption period (#903). The insurance was paid on 15 July 2024, so 2024 carries all of it and 2025 none.
  @engine_m4_20
  Scenario: Building insurance across the year boundary is charged in the year it was paid
    Given a WEG with one unit and one owner has Gebäudeversicherung of 3650 euros for July 2024 through June 2025 paid on 15 July 2024
    When I compute the WEG annual settlements for 2024 and 2025
    Then the 2024 settlement charges 3650 euros of Gesamtkosten and the 2025 settlement charges 0 euros
    And the owner's share is 3650 euros in the 2024 settlement and 0 euros in the 2025 settlement
    And both settlements together charge exactly 3650 euros

  @engine_m4_20
  Scenario: Heating follows its consumption period while the insurance follows its payment
    Given a WEG with one unit and one owner has Gebäudeversicherung of 3650 euros for July 2024 through June 2025 paid on 15 July 2024
    And the WEG has Heizung zentral of 7665 euros for October 2024 through September 2025
    When I compute the WEG annual settlements for 2024 and 2025
    Then the 2024 settlement charges Gebäudeversicherung 3650 and Heizung zentral 1932 euros
    And the 2025 settlement charges no Gebäudeversicherung and Heizung zentral 5733 euros
    And both settlements together charge 11315 euros

  @engine_m4_20
  Scenario: A cost without a payment record refuses the calculation until its payment is declared
    Given a WEG with one unit and one owner has Gebäudeversicherung of 3650 euros for July 2024 through June 2025 paid on 15 July 2024
    And the WEG has Heizung zentral of 7665 euros for October 2024 through September 2025
    And the WEG has Gartenpflege of 480 euros invoiced on 28 December 2024 without a bank line
    When I compute the 2024 WEG annual settlement
    Then the calculation is refused naming the Gartenpflege invoice RE-GARTEN-2024
    When I declare the Gartenpflege paid on 30 December 2024 from the Girokonto and compute again
    Then the 2024 settlement charges 6062 euros of Gesamtkosten
    When I declare the Gartenpflege as not paid in the year and compute again
    Then the 2024 settlement charges 5582 euros of Gesamtkosten

  @browser
  @engine_m4_19
  Scenario: The manager declares an unpaid cost in the browser on desktop and a 360 pixel phone
    Given a WEG with one unit and one owner has Gebäudeversicherung of 3650 euros for July 2024 through June 2025 paid on 15 July 2024
    And the WEG has Heizung zentral of 7665 euros for October 2024 through September 2025
    And the WEG has Gartenpflege of 480 euros invoiced on 28 December 2024 without a bank line
    When the manager computes the 2024 statement and declares the Gartenpflege paid on 30 December 2024
    Then the declaration card and the statement with its payment notes fit desktop and a 360 pixel phone

  @engine_m4_20
  Scenario: Co-owners entered as percentages receive one joint cost total
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with 1000 euros of costs by MEA
    When I compute the WEG annual settlement of the co-owned units
    Then Anna's unit costs 500 euros and Bernd and Carla's unit costs 500 euros once

  @engine_m4_20
  Scenario: A mistaken co-owner share is corrected and the annual settlement then calculates
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with 1000 euros of costs by MEA
    When I correct Carla's share of unit 2 to 30
    And I try to compute the WEG annual settlement of the co-owned units
    Then the calculation is refused in German, names unit 2 and points to correcting its shares
    When I correct Carla's share of unit 2 to 50
    And I compute the WEG annual settlement of the co-owned units
    Then Anna's unit costs 500 euros and Bernd and Carla's unit costs 500 euros once
    And the history of unit 2 shows Carla's two earlier entries as corrected, with who corrected them and when

  @engine_m4_20
  Scenario: A gap in the co-owner list that reaches the key date refuses the calculation and names the owner left
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with 1000 euros of costs by MEA
    When Bernd's ownership of unit 2 ends on 30 November 2026
    And I try to compute the WEG annual settlement of the co-owned units
    Then the calculation is refused in German, names Carla, unit 2 and the days from 01.12.2026 to the key date 31.12.2026

  @engine_m4_20
  Scenario: A sole owner with a share other than 1 or 100 is refused until the share is corrected
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with 1000 euros of costs by MEA
    When I correct Anna's share of unit 1 to 50
    And I try to compute the WEG annual settlement of the co-owned units
    Then the calculation is refused in German, names Anna, unit 1 and the whole year up to the key date 31.12.2026
    When I correct Anna's share of unit 1 to 100
    And I compute the WEG annual settlement of the co-owned units
    Then Anna's unit costs 500 euros and Bernd and Carla's unit costs 500 euros once

  @engine_m4_20
  Scenario: Co-owner shares that do not add up refuse the calculation and name the unit
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 0.5 and 0.5, both units of 500 MEA with 1000 euros of costs by MEA
    When I correct Bernd's share of unit 2 to 0.6
    And I correct Carla's share of unit 2 to 0.3
    And I try to compute the WEG annual settlement of the co-owned units
    Then the calculation is refused in German because the shares of unit 2 do not add up

  Scenario: A Wirtschaftsplan refuses co-owner shares that do not add up and calculates once they are corrected
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 30, both units of 500 MEA with a draft Wirtschaftsplan of 1000 euros
    When I try to compute the Wirtschaftsplan of the co-owned units
    Then the Wirtschaftsplan is refused in German, names unit 2 and the sum 80 and points to correcting its shares
    And no Hausgeld was calculated for its owners
    When I try to finalize the Wirtschaftsplan of the co-owned units
    Then the Wirtschaftsplan is refused in German, names unit 2 and the sum 80 and points to correcting its shares
    And the Wirtschaftsplan is still a draft
    When I correct Carla's share of unit 2 to 50
    And I compute the Wirtschaftsplan of the co-owned units
    Then Anna's yearly Hausgeld is 500 euros and Bernd's and Carla's are 250 euros each
    And the plan records the plan engine version m4.4.0

  Scenario: A calculated Wirtschaftsplan is not finalized once the co-owner shares were changed after the calculation
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with a draft Wirtschaftsplan of 1000 euros
    When I compute the Wirtschaftsplan of the co-owned units
    And I correct Carla's share of unit 2 to 30
    And I try to finalize the Wirtschaftsplan of the co-owned units
    Then the Wirtschaftsplan is refused in German, names unit 2 and the sum 80 and points to correcting its shares
    And the Wirtschaftsplan is still a draft
    And the Wirtschaftsplan shows no amounts, also when it is opened again

  Scenario: A refused calculation leaves no Hausgeld of the earlier calculation and calculates again once the shares are corrected
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with a draft Wirtschaftsplan of 1000 euros
    When I compute the Wirtschaftsplan of the co-owned units
    Then Anna's yearly Hausgeld is 500 euros and Bernd's and Carla's are 250 euros each
    When I correct Carla's share of unit 2 to 30
    And I try to compute the Wirtschaftsplan of the co-owned units
    Then the Wirtschaftsplan is refused in German, names unit 2 and the sum 80 and points to correcting its shares
    And the Wirtschaftsplan shows no amounts, also when it is opened again
    And the Wirtschaftsplan still offers its costs for editing
    When I correct Carla's share of unit 2 to 50
    And I compute the Wirtschaftsplan of the co-owned units
    Then Anna's yearly Hausgeld is 500 euros and Bernd's and Carla's are 250 euros each

  Scenario: A finalized Wirtschaftsplan keeps its Hausgeld whatever happens to the shares afterwards
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with a draft Wirtschaftsplan of 1000 euros
    When I finalize the Wirtschaftsplan of the co-owned units
    And I correct Carla's share of unit 2 to 30
    And I try to compute and to finalize the finalized Wirtschaftsplan
    Then both are refused because the Wirtschaftsplan is finalized
    And Anna's yearly Hausgeld is 500 euros and Bernd's and Carla's are 250 euros each
    And the finalized Wirtschaftsplan is unchanged

  # A special levy is an additional Soll of the owner (#405, ADR-0007 amendment of 2026-11-15).
  # The plan costs 7000 euros (Anna 4200, Berta 2800); the roof repair adds 5000 euros of costs
  # (Anna 3000, Berta 2000), so the costs are 12000 euros (Anna 7200, Berta 4800).
  @engine_m4_20
  Scenario Outline: A special levy for the repair is the owners' additional Soll, not a second cost share
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And Anna and Berta have paid their Hausgeld in full
    And a resolved special levy of <levy> euros is due on <due>
    And Anna has paid <anna paid> euros of the levy and Berta <berta paid> euros
    When I finalize their WEG annual settlement
    Then Anna's Spitze is <anna spitze> euros and Berta's is <berta spitze> euros
    And their levy Soll is <anna soll> and <berta soll> euros and paid <anna paid> and <berta paid> euros
    And Anna's payment is <anna payment> euros and Berta's is <berta payment> euros

    Examples:
      | levy | due             | anna paid | berta paid | anna spitze | berta spitze | anna soll | berta soll | anna payment | berta payment |
      | 5000 | 1 March 2026    | 3000      | 2000       | 0           | 0            | 3000      | 2000       | 0            | 0             |
      | 6000 | 1 March 2026    | 3600      | 2400       | -600        | -400         | 3600      | 2400       | -600         | -400          |
      | 5000 | 1 March 2026    | 1000      | 2000       | 0           | 0            | 3000      | 2000       | 2000         | 0             |
      | 5000 | 1 March 2026    | 3500      | 2000       | 0           | 0            | 3000      | 2000       | -500         | 0             |
      | 5000 | 15 January 2027 | 0         | 0          | 3000        | 2000         | 0         | 0          | 3000         | 2000          |

  @engine_m4_20
  Scenario Outline: A special levy payment counts in the year it was received, whatever month it is assigned to
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And Anna and Berta have paid their Hausgeld in full
    And a resolved special levy of 5000 euros is due on 1 March 2026
    And Anna has paid 3000 euros of the levy assigned to <month> with value date <value date>
    When I finalize their WEG annual settlement
    Then their levy Soll is 3000 and 2000 euros and paid <anna paid> and 0 euros
    And Anna's payment is <anna payment> euros and Berta's is 2000 euros

    Examples:
      | month         | value date       | anna paid | anna payment |
      | March 2026    | 5 March 2026     | 3000      | 0            |
      | March 2026    | 5 January 2027   | 0         | 3000         |
      | December 2025 | 5 January 2026   | 3000      | 0            |
      | December 2026 | 31 December 2026 | 3000      | 0            |
      | January 2027  | 28 December 2026 | 3000      | 0            |

  @engine_m4_19
  Scenario: The finalized statement and PDF show the special levy and keep their figures
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And Anna and Berta have paid their Hausgeld in full
    And a resolved special levy of 5000 euros is due on 1 March 2026
    And Anna has paid 3000 euros of the levy and Berta 2000 euros
    When I finalize their WEG annual settlement
    Then the PDF shows the levy Soll and payment of Anna and Berta
    When Anna pays another 100 euros of the levy
    Then the finalized statement, its digest and its PDF are unchanged

  @engine_m4_20
  Scenario Outline: The owner on the due date owes the levy after a mid-year sale
    Given a successor owns unit 2 from July after the plan was finalized and all costs belong to January through June
    And a resolved special levy of 5000 euros is due on <due>
    When I finalize their WEG annual settlement
    Then the levy Soll is 3000 euros for Anna, <berta> euros for Berta and <clara> euros for her successor Clara

    Examples:
      | due            | berta | clara |
      | 1 March 2026   | 2000  | 0     |
      | 1 October 2026 | 0     | 2000  |

  @engine_m4_20
  Scenario: Co-owners owe the levy jointly
    Given Anna owns unit 1 alone and Bernd and Carla own unit 2 with shares of 50 and 50, both units of 500 MEA with 1000 euros of costs by MEA
    And a resolved special levy of 1000 euros is due on 1 March 2026
    When I compute the WEG annual settlement of the co-owned units
    Then the levy Soll is 500 euros for Anna and 500 euros jointly for Bernd and Carla

  @engine_m4_20
  Scenario: A corrected ownership entry takes no part in a later levy
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And Berta's ownership entry was corrected to start on 1 June 2019
    And a resolved special levy of 5000 euros is due on 1 March 2026
    When I compute the WEG annual settlement with the levy
    Then the levy Soll is 3000 euros for Anna and 2000 euros once for Berta

  @engine_m4_20
  Scenario: A correction after the levy leaves the frozen levy share with its owner
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And a resolved special levy of 5000 euros is due on 1 March 2026
    And Berta's ownership entry was corrected to start on 1 June 2019
    When I compute the WEG annual settlement with the levy
    Then the levy Soll is 3000 euros for Anna and 2000 euros once for Berta

  @engine_m4_20
  Scenario: A sale recorded after the levy moves the levy to the owner on the due date and the settlement calculates
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And a resolved special levy of 5000 euros is due on 1 October 2026
    And the sale of unit 2 from Berta to Clara from July is recorded afterwards
    And Clara has paid 2000 euros of the levy in October
    When I compute the WEG annual settlement with the levy
    Then the levy Soll is 3000 euros for Anna, 0 euros for Berta and 2000 euros for her successor Clara

  @engine_m4_20
  Scenario: A levy due before the sale stays with the seller although the sale is recorded afterwards
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And a resolved special levy of 5000 euros is due on 1 March 2026
    And the sale of unit 2 from Berta to Clara from July is recorded afterwards
    When I compute the WEG annual settlement with the levy
    Then the levy Soll is 3000 euros for Anna, 2000 euros for Berta and 0 euros for her successor Clara

  @browser
  @engine_m4_19
  Scenario: The special levy block fits desktop and a 360 pixel phone
    Given the WEG plan has 7000 euros of costs and the roof repair cost another 5000 euros
    And Anna and Berta have paid their Hausgeld in full
    And a resolved special levy of 5000 euros is due on 1 March 2026
    And Anna has paid 3000 euros of the levy and Berta 2000 euros
    When I finalize their WEG annual settlement
    Then Anna's statement shows the special levy block without horizontal scrolling
