Feature: Dunning interest
  The issued notice and its PDF show the interest reviewed by the manager.

  @browser
  Scenario: Issuing a notice preserves the reviewed interest in its PDF
    Given April rent of 700 EUR with 600 EUR paid on 7 April 2026
    When the administrator saves the dunning settings in the browser
    And the manager issues a first reminder for the April arrears
    And the manager creates an April notice as of 31 October 2026
    Then the reloaded notice shows 3.64 EUR interest and 106.64 EUR in total
    When the manager confirms "Mahnung ausgeben"
    Then the issued notice still shows the reviewed amounts after reload
    And "PDF herunterladen" opens a PDF with the tenant and the reviewed interest
    And the rent account lists the issued interest separately from the open rent

  @browser
  Scenario Outline: The notice detail and its PDF name the premium and the unit's usage it follows from
    Given April rent of 700 EUR with 600 EUR paid on 7 April 2026
    And the April rental unit is "<usage>"
    When the administrator saves the dunning settings in the browser
    And the manager issues a first reminder for the April arrears
    And the manager creates an April notice as of 31 October 2026
    And the manager confirms "Mahnung ausgeben"
    Then the notice detail shows <interest> EUR interest and names <premium> percentage points and the unit's usage as the rule
    And the PDF of the notice names <premium> percentage points and the unit's usage as the rule

    Examples:
      | usage   | interest | premium |
      | WOHNUNG | 3,64     | 5       |
      | GEWERBE | 5,91     | 9       |

  Scenario: April rent paid on the third working day is on time
    Given April rent of 700 EUR with 700 EUR paid on 7 April 2026
    When the manager checks April reminders on 7 April 2026
    Then no April reminder or interest is due

  Scenario: April rent short by 100 EUR accrues interest from 8 April
    Given April rent of 700 EUR with 600 EUR paid on 7 April 2026
    When the manager checks April reminders on 8 April 2026
    Then the April reminder claims 100 EUR due on 7 April and interest from 8 April

  @browser
  Scenario: The unscoped lease account points to unassigned historical notices
    Given an unpaid rental agreement for 700 EUR rent and no advance payment
    When the manager opens that lease account without an accounting scope
    Then the account links to dunning history for notices without a lease assignment

  Scenario: A covered Hausgeld refund bears interest only from the take-back
    Given an administrator of "Verwaltung Alpha" is signed in
    And Anna pays 900 EUR on 1 March for 400 EUR March Hausgeld in 2026
    And the organization enables automatic dunning interest
    And Anna receives a 500 EUR refund without a period on 10 March and another 500 EUR against March on 10 September
    When the manager creates Anna's March notice as of 1 October 2026
    Then the notice claims 500 EUR with 1.96 EUR interest from 10 September only
