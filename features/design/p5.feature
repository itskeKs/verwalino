@browser @engine_m4_19
Feature: WEG plans, levies, statements, reports and meetings
  Scenario Outline: Review WEG pages, editors and confirmations
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    And the WEG design records include plans, a levy, reports and meetings
    When the foundation is opened at <width> pixels
    Then the router paths of the "p5" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"
    And the WEG editors and confirmations pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm dialog footer"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Review the previous-year proposal before accounting scopes are introduced
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    When the foundation is opened at <width> pixels
    Then the previous-year proposal passes the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm dialog footer"

    Examples:
      | width |
      | 1280  |
      | 360   |
