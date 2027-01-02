@browser
Feature: Shared select field appearance
  Scenario Outline: Selects follow the same field styles as text inputs
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental unit and a WEG property are ready for caption checks
    Then selects match the surrounding text fields at <width> pixels
    And visible select captions keep clear of the focus ring at <width> pixels
    And all captions in mixed-field forms use one layout at <width> pixels
    And opening a select below the fold keeps document height at <width> pixels

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: A shallow viewport keeps the document still when opening a select
    Given an administrator of "Verwaltung Alpha" is signed in
    Then clicking the Status select in a shallow viewport does not scroll the document
