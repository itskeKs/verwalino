Feature: Monthly Hausgeld follows the resolved calendar day
  A selected calendar day moves forward over weekends and public holidays.
  Without a different resolution, the first of the month is selected.

  Scenario: The annual Hausgeld is charged exactly in twelve installments
    Given a finalized plan with annual Hausgeld of 1000 euros for one owner
    When the manager reads the unit's full-year ledger for 2026
    Then the total expected Hausgeld is 1000 euros
    And the first four monthly installments are 83.34 euros and the remaining eight are 83.33 euros

  Scenario: The plan PDF names the installments the ledger charges
    Given a finalized plan with annual Hausgeld of 1000 euros for one owner
    When the manager opens the plan page and its PDF
    Then the PDF shows 83.34 euros for January to April and 83.33 euros for May to December
    And the sentence under the table names both amounts and does not call the installments equal

  Scenario: The plan PDF keeps calling equal installments equal
    Given a finalized plan with annual Hausgeld of 1200 euros for one owner
    When the manager opens the plan page and its PDF
    Then the PDF shows twelve equal installments of 100 euros and its sentence calls them equal

  Scenario: A three-month plan charges its whole planned amount
    Given a finalized plan from 1 July 2026 to 30 September 2026 with planned costs of 3000 euros for one owner
    When the manager opens the plan page and its PDF
    Then both show a monthly Hausgeld of 1000 euros
    When the manager reads the unit's ledger from 1 July 2026 to 30 September 2026
    Then the total expected Hausgeld is 3000 euros
    And the three monthly installments are 1000 euros each

  Scenario: A unit sold before a mid-month plan start owes the whole plan and its owner is the buyer
    Given a finalized plan from 15 July 2026 to 10 September 2026 with planned costs of 3000 euros for one owner
    And the unit is sold with effect from 10 July 2026
    When the manager reads the unit's ledger from 15 July 2026 to 10 September 2026
    Then the total expected Hausgeld is 3000 euros
    And the three monthly installments are 1000 euros each
    And the installment of July is due on 2026-07-15
    And the ledger names only the buyer as owner

  Scenario: The unit owes every installment and the owner on the due date is the one to dun
    Given a finalized plan with annual Hausgeld of 4800 euros for one owner
    And the unit is sold with effect from 16 July 2026
    When the manager reads the unit's ledger for 2026
    Then the unit owes January to December at 400 euros each, 4800 euros in total
    And the installment of July is due on 2026-07-01
    And the installment of August is due on 2026-08-03
    And the ledger names the seller until 15 July 2026 and the buyer from 16 July 2026
    When the manager creates an owner notice for the unit from 2026-08-01 to 2026-12-31 as of 2027-01-15
    Then the notice lists August to December and demands 2000 euros
    When the manager creates an owner notice for the unit from 2026-01-01 to 2026-12-31 as of 2027-01-15
    Then the notice is refused because the owners changed on 16.07.2026
    When the manager reads the Hausgeld booking offer of the plan
    Then the booking offers the unit once a month with 400 euros, owed by the seller from January to July and by the buyer from August to December

  Scenario Outline: The unit ledger distinguishes future Hausgeld from overdue debt
    Given a finalized plan with monthly Hausgeld of 600 euros and due day <day>
    When the manager reads the unit's <month> ledger on <before>
    Then the 600 euros are not yet due and the due date is <due>
    When the manager reads the unit's <month> ledger on <after>
    Then the 600 euros are due with the same due date <due>
    And an owner notice for <month> on <after> names the due date <due>

    Examples:
      | day     | month   | before     | due        | after      |
      | 3       | 2026-07 | 2026-07-02 | 2026-07-03 | 2026-07-04 |
      | 3       | 2026-10 | 2026-10-04 | 2026-10-05 | 2026-10-06 |
      | default | 2026-03 | 2026-03-01 | 2026-03-02 | 2026-03-03 |

  @browser
  Scenario Outline: The plan resolution and owner cutoff remain usable on desktop and phone
    Given a finalized plan with monthly Hausgeld of 600 euros and due day 3
    When the manager records a due day and opens the unit ledger at <width> pixels
    Then the full-year balance stays 7200 euros while July changes from future to due

    Examples:
      | width |
      | 1280  |
      | 360   |
