Feature: A cost passed on by amounts per flat is never charged above the cost
  When the manager enters an amount per flat for a cost on the key manueller Betrag, "Berechnen" refuses a
  set of amounts that adds up to more than the cost. No statement is produced from it; amounts that add up to
  the cost are charged to the tenants as entered. The cost itself limits what is passed on as well: a tenant
  share above the cost is refused, an unknown tenant share is not the whole cost, and an amount that is no
  whole cent is no input.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: Amounts above the cost are refused and no statement is produced
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 150 euros for the first flat
    Then the calculation is refused naming the cost and the amounts of 150 euros against 100 euros
    And the statement of the first tenant has no cost line and no total

  Scenario: Amounts that add up to the cost are charged as entered
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of every tenant with 60 euros for the first flat and 40 euros for the second
    Then the first tenant owes 60 euros for the cost and the second tenant 40 euros

  Scenario: A tenant share above the cost is refused and no statement is produced
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" with a tenant share of 1200 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 1200 euros for the first flat
    Then the calculation is refused naming the tenant share of 1200 euros against the cost of 1000 euros
    And the statement of the first tenant has no cost line and no total

  Scenario: An unknown tenant share is refused and not charged as the whole cost
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" without a tenant share on the key manueller Betrag
    When the manager calculates the statement of the first tenant with 1000 euros for the first flat
    Then the calculation is refused because the tenant share is not determined
    And the statement of the first tenant has no cost line and no total

  Scenario: A tenant share up to the cost limits the amounts as entered
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 1000 euros of the class "TEILWEISE_PRUEFEN" with a tenant share of 700 euros on the key manueller Betrag
    When the manager calculates the statement of every tenant with 500 euros for the first flat and 200 euros for the second
    Then the first tenant owes 500 euros for the cost and the second tenant 200 euros

  Scenario Outline: An amount that is no whole cent is refused as invalid input
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    When the manager calculates the statement of the first tenant with the amount "<amount>" for the first flat
    Then the request is refused as invalid input naming the amount
    And the statement of the first tenant has no cost line and no total

    Examples:
      | amount    |
      | NaN       |
      | Infinity  |
      | -Infinity |
      | 100.004   |
      | 33.333    |

  # The amounts of one cost in all statements together (#1357): every statement carries only the amounts of its own
  # flat, so the limit is read over the statements of the other tenants too.
  Scenario: Amounts of two statements that together pass the cost are refused
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is calculated with 80 euros for flat 1
    When the manager calculates the statement of tenant 2 with 80 euros for flat 2
    Then the calculation is refused: 80 euros in other statements and 80 euros in this one are 160 euros against 100 euros
    And the statement of tenant 2 has no cost line and no total
    And the statement of tenant 1 owes 80 euros for the cost

  Scenario: Amounts of two statements that stay within the cost are charged as entered
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is calculated with 80 euros for flat 1
    When the manager calculates the statement of tenant 2 with 20 euros for flat 2
    Then the statement of tenant 1 owes 80 euros for the cost and the statement of tenant 2 owes 20 euros

  Scenario: External amounts of two statements that together pass the cost are refused
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key externe Abrechnung
    And the statement of tenant 1 is calculated with 100 euros for flat 1
    When the manager calculates the statement of tenant 2 with 100 euros for flat 2
    Then the calculation is refused: 100 euros in other statements and 100 euros in this one are 200 euros against 100 euros
    And the statement of tenant 2 has no cost line and no total

  Scenario: A finalized statement still counts and stays as it was
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is finalized with 80 euros for flat 1
    When the manager calculates the statement of tenant 2 with 80 euros for flat 2
    Then the calculation is refused: 80 euros in other statements and 80 euros in this one are 160 euros against 100 euros
    And the statement of tenant 1 is finalized and owes 80 euros for the cost

  Scenario: The amount of a flat with two tenants in 2025 is passed on once
    Given a rental property of two flats with a cost of 100 euros on the key manueller Betrag, the first flat let to two tenants in 2025
    And the statement of tenant 1 is calculated with 60 euros for flat 1
    And the statement of tenant 3 is calculated with 40 euros for flat 2
    When the manager calculates the statement of tenant 2 with 60 euros for flat 1
    Then the two tenants of the first flat owe 60 euros together for the cost, 29.75 euros and 30.25 euros

  Scenario: Tenants of the same flat must use the same manual amount
    Given a rental property of two flats with a cost of 100 euros on the key manueller Betrag, the first flat let to two tenants in 2025
    And the statement of tenant 1 is calculated with 60 euros for flat 1
    When the manager calculates the statement of tenant 2 with 80 euros for flat 1
    Then the calculation is refused and shows the previous amount of 60 euros for the flat
    And the statement of tenant 2 has no cost line and no total

  Scenario: A finalized amount still counts when the cost key is corrected
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is finalized with 80 euros for flat 1
    And the cost is corrected to the key externe Abrechnung
    When the manager finalizes the statement of tenant 2 with 100 euros for flat 2
    Then the calculation is refused: 80 euros in other statements and 100 euros in this one are 180 euros against 100 euros
    And the statement of tenant 1 is finalized and owes 80 euros for the cost
    And the statement of tenant 2 has no cost line and no total

  Scenario: A calculated correction draft does not release the original amount
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is finalized with 80 euros for flat 1
    And a correction of the first statement is calculated at 1 euros
    When the manager finalizes the statement of tenant 2 with 99 euros for flat 2
    Then the calculation is refused: 80 euros in other statements and 99 euros in this one are 179 euros against 100 euros
    And the statement of tenant 1 is finalized and owes 80 euros for the cost
    And the statement of tenant 2 has no cost line and no total

  Scenario: A separate statement for the same tenant and period also counts toward the cost
    Given a rental property of two flats, each let for the whole of 2025, with a cost of 100 euros on the key manueller Betrag
    And the statement of tenant 1 is finalized with 80 euros for flat 1
    And a separate statement of tenant 1 is created for the same period
    When the manager finalizes the statement of tenant 1 with 80 euros for flat 1
    Then the calculation is refused: 80 euros in other statements and 80 euros in this one are 160 euros against 100 euros
    And the statement of tenant 1 has no cost line and no total

  Scenario: A correction cannot leave another tenant charged for a non-recoverable cost
    Given a rental property of two flats with a cost of 100 euros on the key manueller Betrag, the first flat let to two tenants in 2025
    And the statement of tenant 1 is finalized with 100 euros for flat 1
    And the statement of tenant 2 is finalized with 100 euros for flat 1
    And the two finalized statements charge 49.59 euros and 50.41 euros for the cost
    And the cost is corrected to be non-recoverable
    When the manager finalizes a correction of the first statement without any amounts
    Then finalization is refused because the other tenant's 50.41 euros exceed the zero tenant limit
    And the correction remains a draft and both finalized statements keep their amounts

  Scenario: Linked corrections replace both tenant statements together after a cost reduction
    Given a rental property of two flats with a cost of 100 euros on the key manueller Betrag, the first flat let to two tenants in 2025
    And the statement of tenant 1 is finalized with 100 euros for flat 1
    And the statement of tenant 2 is finalized with 100 euros for flat 1
    And the two finalized statements charge 49.59 euros and 50.41 euros for the cost
    And the cost is corrected to 80 euros
    And corrections of both statements are created
    When the manager attempts to finalize each correction separately
    Then both separate finalizations are refused and show the previous amount of 100 euros for the flat
    When the manager reviews and finalizes both corrections together
    Then the replacements are finalized at 39.67 euros and 40.33 euros and both originals remain frozen

  Scenario: A stale linked correction preview cannot replace either tenant statement
    Given a rental property of two flats with a cost of 100 euros on the key manueller Betrag, the first flat let to two tenants in 2025
    And the statement of tenant 1 is finalized with 100 euros for flat 1
    And the statement of tenant 2 is finalized with 100 euros for flat 1
    And the cost is corrected to 80 euros
    And corrections of both statements are created
    And the manager reviews the group of corrections
    When the second correction's advance payments change before confirmation
    And the manager confirms the earlier group preview
    Then the confirmation is refused as stale and both corrections remain drafts
    And both originals retain their frozen amounts

  Scenario: Another flat cannot change which tenant receives a manual amount's spare cent
    Given a manual cost of 100 euros in 2024 with two 183-day tenants in A and three 122-day tenants in B
    And the first tenant of A has a finalized statement with 60.01 euros for A alone
    When the manager finalizes the second statement of A with 60.01 euros for A and 0.01 euros for B
    Then A owes 60.01 euros in total, split into 30.01 and 30.00, with the first snapshot unchanged under m3.11.0
