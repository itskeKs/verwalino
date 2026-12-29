@browser
Feature: Account settings
  Every signed-in user opens „Einstellungen“ from the top bar. One design applies to everyone,
  so the page offers no appearance to choose and nothing to save for it.

  Scenario: The administrator finds no design choice on desktop and phone
    When the administrator opens the settings from the top bar on a 1280 pixel screen
    Then the settings offer no design choice
    And the further areas open inside the screen and lead to the bank accounts
    When the administrator opens the settings from the top bar on a 360 pixel screen
    Then the settings offer no design choice
    And the password dialog has touch targets and the drawer leads to the bank accounts

  Scenario Outline: A read-only user finds no design choice at <width> pixels
    When a read-only user opens the settings from the top bar on a <width> pixel screen
    Then the settings offer no design choice

    Examples:
      | width |
      | 1280  |
      | 360   |
