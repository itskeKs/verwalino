@browser
Feature: One frame and one look
  Scenario Outline: Foundation capture across work, administration and public screens
    Given a rental bank account ready for a statement
    When the foundation is opened at <width> pixels
    When the foundation screen "/" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "Passwort ändern" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize dialog"
    When the foundation screen "/objekte" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/objekte/:property" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/personen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/zahlungen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/bankkonten" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/bankkonten/:account/umsaetze" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/kosten" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/abrechnungen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/wirtschaftsplaene" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/versammlungen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/users" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "Benutzer bearbeiten" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize dialog"
    When the foundation screen "/einstellungen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/berechtigungen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/aufgaben" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "Aufgabe anlegen" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize dialog"
    When the foundation screen "list-error" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize"
    When the foundation screen "/login" is displayed
    Then the page passes the design checks "font colour radius height apierror textsize"
    When the foundation screen "/passwort-vergessen" is displayed
    Then the page passes the design checks "font colour radius height apierror textsize"
    When the foundation screen "loading" is displayed
    Then the page passes the design checks "font colour radius apierror textsize"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: The phone menu opens the navigation drawer
    Given a rental bank account ready for a statement
    When the foundation is opened at 360 pixels
    And the foundation screen "drawer" is displayed
    Then the page passes the design checks "font colour radius height apierror textsize"

  Scenario Outline: Controls keep their height on every router path
    Given a rental bank account ready for a statement
    When the foundation is opened at <width> pixels
    Then controls on every router path have the shared height

    Examples:
      | width |
      | 1280  |
      | 360   |
