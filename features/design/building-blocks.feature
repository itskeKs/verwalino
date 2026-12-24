@browser
Feature: Shared list, table and confirmation states
  Scenario Outline: Review rent, people, units, reminder arrears and delivery
    Given an unpaid rental agreement for 1234.56 EUR rent and no advance payment
    And the organization enables automatic dunning interest
    And an issued reminder with a synthetic delivery history
    And a rent change with a separate heating advance
    When the foundation is opened at <width> pixels
    Then the shared building blocks fit and speak German

    Examples:
      | width |
      | 1280  |
      | 360   |
