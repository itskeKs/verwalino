@browser
Feature: Responsive property dashboard
  Property details and the work overview remain usable on phones without moving the page sideways.

  Scenario Outline: Find, inspect and complete a long due task
    Given a property with long unit rows and a long due task
    When the manager opens the property and dashboard at <width> pixels
    Then the page stays within its width and the manager can find, inspect and complete the task

    Examples:
      | width |
      | 360   |
      | 1280  |
      | 1440  |
