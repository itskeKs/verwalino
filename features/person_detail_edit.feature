@browser
Feature: A person is edited from its detail page
  A manager who has a person open changes its master data there, with the form and the refusals of the person
  list. The saved values show on the page at once and the save is confirmed; an empty last name is refused at its
  field and nothing is saved.

  Scenario Outline: The street of an open person is changed and an empty last name is refused at <width> pixels
    Given an administrator of "Verwaltung Alpha" is signed in
    And a person with a long name and an address that the administrator may edit
    When the manager opens the person from the list at <width> pixels
    Then the header row of the person offers "Bearbeiten" and passes the design checks
    When the manager changes the street to "Lindenweg 12" and saves
    Then the page shows the street "Lindenweg 12" and the confirmation with "Schließen" and passes the design checks
    When the manager opens the form again, empties the last name and saves
    Then the refusal appears at the last name field and the form passes the design checks
    And nothing is saved

    Examples:
      | width |
      | 1280  |
      | 360   |
