@browser
Feature: One frame and one look
  Scenario Outline: Foundation capture across work, administration and public screens
    Given a rental bank account ready for a statement
    When the foundation is opened at <width> pixels
    When the foundation screen "/" is displayed
    Then the page passes the design checks "frame font colour radius height apierror textsize flowgate"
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

  Scenario Outline: Rendered controls on work routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG mandate with a scoped clerk grant exists
    And a rental bank account ready for a statement
    And a confirmed 100 euro cost item with its receipt exists
    And Gartenstraße 5 has a held meeting on 15 June 2026 with a resolution
    And the work records include a payment and a plan
    When the foundation is opened at <width> pixels
    Then the router paths of the "work" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Rendered controls on settlement routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis
    When the foundation is opened at <width> pixels
    Then the router paths of the "settlement" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Rendered controls on weg routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    When the foundation is opened at <width> pixels
    Then the router paths of the "weg" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Rendered controls on asset report routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has a finalized asset report for 2026 with a declared bank balance of 500 euros
    When the foundation is opened at <width> pixels
    Then the router paths of the "asset report" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Rendered controls on sources routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    When the foundation is opened at <width> pixels
    Then the router paths of the "sources" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Rendered controls on inbox routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And the browser administrator has an inbox property and accounting scope
    When the reviewer uploads a text invoice to the inbox
    When the foundation is opened at <width> pixels
    Then the router paths of the "inbox" data pass the design checks "font colour radius height stretch fits words bounds captions equal touching groups overflow textsize spacing"

    Examples:
      | width |
      | 1280  |
      | 360   |
