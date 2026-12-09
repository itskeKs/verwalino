Feature: A payment reversal is retained from its booking year in German time
  A reversal (Storno) is a new booking record: its retention counts from the end of the year it was booked in, and the
  year turns at midnight in Germany. In winter that is 23:00 UTC, so a reversal booked at 00:30 on 1 January in Germany
  is booked in the new year although it is still 31 December in UTC (#749). Retention is eight years from the end of
  the booking year, the project's provisional rule.

  Scenario Outline: A reversal is retained from the year of the day it was booked on in Germany
    Given an administrator of "Verwaltung Alpha" is signed in
    And an operating cost advance of 100 euros that was booked on 05.07.2026
    When the advance is reversed on <booked> German time
    Then the reversal is retained until <until>

    Examples:
      | booked           | until      |
      | 31.12.2026 23:30 | 31.12.2034 |
      | 01.01.2027 00:30 | 31.12.2035 |
