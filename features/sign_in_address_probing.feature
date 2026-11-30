Feature: Sign-in address probing
  An administrator who keeps entering sign-in addresses that are already taken,
  creating users or inviting them, has to wait before trying further addresses. The
  refusals never say whose address it is, and no other administrator is slowed down.

  Scenario: An administrator who keeps trying taken addresses has to wait and can continue later
    Given the organizations "Verwaltung Alpha" and "Verwaltung Beta"
    When the administrator of "Verwaltung Beta" tries 25 times to create a user with an address of "Verwaltung Alpha"
    Then the first 20 attempts are refused with the generic receipt
    And the remaining 5 attempts are refused with a request to wait
    And the administrator of "Verwaltung Alpha" can create a user with a free address
    When the waiting period of the sign-in address attempts has elapsed
    Then the administrator of "Verwaltung Beta" can create a user with a free address

  Scenario: An administrator who keeps inviting taken addresses has to wait and can continue later
    Given the organizations "Verwaltung Alpha" and "Verwaltung Beta"
    And a test mailbox for invitations
    When the administrator of "Verwaltung Beta" tries 25 times to invite an address of "Verwaltung Alpha"
    Then the first 20 attempts are refused with the generic receipt
    And the remaining 5 attempts are refused with a request to wait
    And the administrator of "Verwaltung Alpha" can invite a free address
    When the waiting period of the sign-in address attempts has elapsed
    Then the administrator of "Verwaltung Beta" can invite a free address
