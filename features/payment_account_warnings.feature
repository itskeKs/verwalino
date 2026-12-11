Feature: Payment account warnings
  Deposits belong on a deposit account. Reserve shares and withdrawals belong
  on a reserve account. The selected account type can trigger a warning while
  saving, booking or assigning still succeeds.

  Scenario: A deposit on the current account saves, books and assigns with a warning
    Given a rental agreement with a deposit of 1500 euros, a current account and a deposit account
    When the manager saves a deposit of 1500 euros on the current account
    Then the deposit is saved with the account type warning
    When the manager books the saved deposit
    Then the deposit is booked with the account type warning
    When the manager assigns a bank receipt on the current account to a deposit and rent
    Then the bank receipt is assigned and only its deposit carries the account type warning

  Scenario: A deposit on the deposit account saves, books and assigns without a warning
    Given a rental agreement with a deposit of 1500 euros, a current account and a deposit account
    When the manager saves a deposit of 1500 euros on the deposit account
    Then the deposit is saved without an account type warning
    When the manager books the saved deposit
    Then the deposit is booked without an account type warning
    When the manager assigns a bank receipt on the deposit account to a deposit and rent
    Then the bank receipt is assigned and neither payment carries an account type warning

  Scenario Outline: A reserve payment on the current account saves with a warning
    Given a homeowners' association with a current account and a reserve account
    When the manager saves a <payment> of 40 euros on the current account
    Then the reserve payment is saved with the account type warning

    Examples:
      | payment            |
      | reserve share      |
      | reserve withdrawal |
