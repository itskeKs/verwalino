Feature: Postal code of a property
  The postal code (PLZ) of a property is five digits. A PLZ that is not is refused at the PLZ
  field and the other entries of the form stay.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: A property with a five-digit PLZ is saved
    When the manager saves the property "Sonnenweg 5" with the PLZ "10115"
    Then the property list shows "Sonnenweg 5" with the PLZ "10115"

  Scenario: A PLZ that is not five digits is not saved
    When the manager saves the property "Sonnenweg 6" with the PLZ "abc"
    Then no property is saved and the manager is told that the PLZ is invalid

  @browser
  Scenario Outline: The form refuses a wrong PLZ at the field at <width> pixels
    When the manager saves a new property "Sonnenweg <width>" with the PLZ "abc" in the browser at <width> pixels
    Then the PLZ field says that the PLZ is invalid and the other entries stay
    When the manager enters the PLZ "10115" in the browser and saves
    Then the Objekte list shows "Sonnenweg <width>" with the PLZ "10115"

    Examples:
      | width |
      | 1280  |
      | 360   |
