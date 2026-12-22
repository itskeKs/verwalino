@browser
Feature: Shared select field appearance
  Scenario Outline: Selects follow the same field styles as text inputs
    Given an administrator of "Verwaltung Alpha" is signed in
    Then selects match the surrounding text fields at <width> pixels

    Examples:
      | width |
      | 1280  |
      | 360   |
