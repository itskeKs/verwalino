@area:settlement
Feature: A cost item whose correction was rejected is still counted
  A confirmed cost item is counted in the statement of its year, in the DATEV export and in the reports.
  A correction of it counts only once it is confirmed: while it is open and after it was rejected, the
  confirmed cost item keeps counting. A rejected correction can itself be corrected again, from the
  confirmed cost item; the correction that is confirmed then is counted instead, once. Nothing confirmed is
  rewritten, and a statement that was finalized keeps what it froze. The cost item page says which version
  counts and offers the new correction.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a tenancy with a confirmed cost item of 100 euro for 2026

  Scenario: The statement counts the confirmed cost item while its correction is open and after it was rejected
    Given a draft statement for 2026
    Then the statement counts 100 euro of costs
    When the manager starts a correction of the cost item to 80 euro
    Then the statement counts 100 euro of costs
    When the manager rejects that correction
    Then the statement counts 100 euro of costs
    And the confirmed cost item is as it was confirmed

  Scenario: A new correction after a rejected one is counted once when it is confirmed
    Given a draft statement for 2026
    When the manager starts a correction of the cost item to 80 euro
    And the manager rejects that correction
    And the manager starts a new correction of the rejected one to 90 euro
    Then the statement counts 100 euro of costs
    When the manager confirms the new correction
    Then the statement counts 90 euro of costs

  Scenario: A finalized statement keeps what it froze
    Given a draft statement for 2026
    When the manager starts a correction of the cost item to 80 euro
    And the manager rejects that correction
    And the manager finalizes the draft statement for 2026
    Then the finalized statement counts 100 euro of costs
    When the manager starts a new correction of the rejected one to 90 euro
    And the manager confirms the new correction
    Then the finalized statement still counts 100 euro of costs with the same digest

  @browser
  Scenario Outline: A rejected correction says which version counts and a new correction can be made from it at <width> px
    Given a rejected correction of the cost item to 80 euro
    When I open the rejected correction at <width> px
    Then the page says that the confirmed version of 100 euro counts and offers a new correction
    When I start a new correction on the rejected correction at <width> px and change the amount to 90 euro
    Then the new correction is open and the page says that the confirmed version of 100 euro counts

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: The confirmed cost item says that it still counts after its correction was rejected at <width> px
    Given a rejected correction of the cost item to 80 euro
    When I open the confirmed cost item at <width> px
    Then the page says that this version still counts and that its later correction is not confirmed

    Examples:
      | width |
      | 1280  |
      | 360   |
