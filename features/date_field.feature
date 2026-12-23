@browser
Feature: Shared date fields in forms, dialogs and tables
  Scenario Outline: Dates match their neighbours and the calendar follows the field
    Given an administrator of "Verwaltung Alpha" is signed in
    And a finalized annual plan is ready for date field checks
    Then meeting and rent account dates match their neighbours at <width> pixels
    And the task calendar stays on screen and Escape leaves the task open
    And the Hausgeld calendar flips, follows the row and closes out of view

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: An invoice date is required and short German dates are normalized
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental property is ready for invoice date checks
    When the manager saves a new cost without an invoice date at <width> pixels
    Then "Rechnungsdatum *" shows "Bitte geben Sie ein Datum ein."
    And entering "1.7.26" and leaving the invoice date displays "01.07.2026"

    Examples:
      | width |
      | 1280  |
      | 360   |
