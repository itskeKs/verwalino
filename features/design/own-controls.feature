@browser
Feature: Application controls on every route
  Scenario Outline: Own controls and German refusals
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental bank account ready for a statement
    And Gartenstraße 5 has a held meeting on 15 June 2026 with a resolution
    When the foundation is opened at <width> pixels
    Then choices, uploads and refusals use application controls

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Own controls on work routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG mandate with a scoped clerk grant exists
    And a rental bank account ready for a statement
    And a confirmed 100 euro cost item with its receipt exists
    And Gartenstraße 5 has a held meeting on 15 June 2026 with a resolution
    And the work records include a payment and a plan
    When the foundation is opened at <width> pixels
    Then the router paths of the "work" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Own controls on settlement routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis
    When the foundation is opened at <width> pixels
    Then the router paths of the "settlement" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |

  @engine_m4_19
  Scenario Outline: Own controls on weg routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    When the foundation is opened at <width> pixels
    Then the router paths of the "weg" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Own controls on asset report routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has a finalized asset report for 2026 with a declared bank balance of 500 euros
    When the foundation is opened at <width> pixels
    Then the router paths of the "asset report" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Own controls on sources routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    When the foundation is opened at <width> pixels
    Then the router paths of the "sources" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Own controls on inbox routes
    Given an administrator of "Verwaltung Alpha" is signed in
    And the browser administrator has an inbox property and accounting scope
    When the reviewer uploads a text invoice to the inbox
    When the foundation is opened at <width> pixels
    Then the router paths of the "inbox" data pass the design checks "ownControls"

    Examples:
      | width |
      | 1280  |
      | 360   |
