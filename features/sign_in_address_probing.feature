Feature: Sign-in address probing
  An administrator who keeps entering sign-in addresses that are already taken,
  creating users or inviting them, has to wait before trying further addresses. The
  refusals never say whose address it is. The bound belongs to the organization, so
  administrators of one organization share it, and no other organization is slowed down.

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

  Scenario: Administrators of one organization share the bound on taken addresses
    Given the organizations "Verwaltung Alpha" and "Verwaltung Beta"
    And "Verwaltung Beta" has a second administrator
    When the administrator of "Verwaltung Beta" tries 12 times to create a user with an address of "Verwaltung Alpha"
    And the second administrator of "Verwaltung Beta" tries 8 times to create a user with an address of "Verwaltung Alpha"
    Then the first 20 attempts are refused with the generic receipt
    And the administrator of "Verwaltung Beta" has to wait before creating a user
    And the second administrator of "Verwaltung Beta" has to wait before creating a user
    And the administrator of "Verwaltung Alpha" can create a user with a free address
    When the waiting period of the sign-in address attempts has elapsed
    Then the second administrator of "Verwaltung Beta" can create a user with a free address
