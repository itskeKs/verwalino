@area:settlement
Feature: Blocked statement finalization
  A statement draft in an Abrechnungskreis whose property still has a bank account without one
  can be neither calculated nor finalized. Finalizing answers with the account and the way out,
  beside the buttons, and the draft stays a draft until the account is assigned.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis

  Scenario: Finalizing the draft names the account and the way out
    When the manager finalizes the statement draft
    Then the manager is told which account needs an Abrechnungskreis
    And the statement is still a draft

  Scenario: Assigning the Abrechnungskreis lets the draft be finalized
    When the administrator assigns the Abrechnungskreis of the rental property to the Girokonto
    And the manager confirms the data basis and finalizes the statement draft
    Then the statement is finalized

  @browser
  Scenario Outline: The browser shows the refusal beside the buttons at <width> pixels
    When the manager chooses Finalisieren on the draft in the browser at <width> pixels
    Then the browser shows one refusal beside the buttons that names the Girokonto and the assignment
    And the draft still shows the status Entwurf

    Examples:
      | width |
      | 1280  |
      | 360   |
