@journey @browser
Feature: Work overview and organization context
  The work overview identifies the signed-in manager’s organization in a separate line.

  Scenario Outline: Organization context remains separate from the work overview heading
    Given a fresh organization named "Sabine Muster Hausverwaltung"
    When the manager opens the dashboard at <width> pixels
    Then the dashboard shows the work overview and the organization above the heading

    Examples:
      | width |
      | 1280  |
      | 360   |
