Feature: Personal design
  Every signed-in user chooses the appearance of their own account.
  The saved choice survives signing out without changing a colleague's appearance.

  Scenario: A saved personal design survives signing in again
    Given a user who is signed in
    Then the personal design is "klar"
    When the user chooses the personal design "warm"
    Then the personal design is "warm"
    When the user signs out and signs in again with the current password
    Then the personal design is "warm"

  @browser
  Scenario: Personal design can be changed from settings on desktop and phone
    Given the personal design settings are open
    When the user saves Warm and reloads the settings
    Then Warm is selected and the object navigation works
    When the user opens the settings on a narrow screen and saves Klar
    Then Klar is selected and the mobile navigation is usable

  @browser
  Scenario: A failed design save announces the error at the save action
    Given the personal design settings are open
    When the user selects Warm and the save request fails on a 360 pixel screen
    Then the save failure is announced at the save action and Klar remains active
    When the connection is restored and the user saves the design again
    Then Warm is saved and applied
    When the user selects Klar and the save request fails on a 360 pixel screen
    Then the save failure is announced at the save action and Warm remains active
    When the connection is restored and the user saves the design again
    Then Klar is saved and applied
    When the user selects Warm and the save request fails on a desktop screen
    Then the save failure is announced at the save action and Klar remains active

  @browser
  Scenario: The design table screenshots come from synthetic records
    Given a synthetic property for the design table
    When the main screens are captured in both designs at 1280 and 360 pixels
    Then every captured screen fits its viewport
    When the Warm navigation bar is measured at its narrowest width on a page other than Heute
    Then the bar is one line and nothing grows sideways
