Feature: Advance credits after a reversal
  The credits of all statements of a tenancy add up to what the tenant paid in advances. When an
  advance is reversed after a statement over its month was finalized, the statement derived next
  takes it back where the finalized statement recorded what it credited. Where the finalized
  statement recorded no breakdown, the advances cannot be reconciled with it: the derivation is
  refused and names that statement. A finalized statement is never recomputed.

  Scenario: A reversed advance is taken back by the statement derived next
    Given an administrator of "Verwaltung Alpha" is signed in
    And a calendar-year tenancy with twelve booked advances of 100 euros
    And the statement for July through December is finalized
    When the manager reverses the advance of July
    And the manager derives the advances of the statement for January through June
    Then the statement for January through June credits 500 euros
    And the two statements together credit 1100 euros

  Scenario: A statement finalized before breakdowns were recorded refuses the statement derived after a reversal
    Given an administrator of "Verwaltung Alpha" is signed in
    And a calendar-year tenancy with twelve booked advances of 100 euros
    And the statement for July through December was finalized before breakdowns were recorded
    When the manager reverses the advance of July
    And the manager derives the advances of the statement for January through June
    Then the derivation is refused and names the statement from 01.07.2025 to 31.12.2025
    And the finalized statement for July through December still credits 600 euros

  Scenario Outline: The lease edit uses the credit frozen for October
    Given an administrator of "Verwaltung Alpha" is signed in
    And a calendar-year lease ending on 31 December 2025
    And the annual statement was finalized with an October advance of <frozen> euros
    When the manager <booking_change> the October advance
    And the manager tries to shorten that lease to 30 September 2025
    Then the lease end change is <outcome>

    Examples:
      | frozen | booking_change | outcome  |
      | 100    | reverses       | refused  |
      | 0      | books          | accepted |
