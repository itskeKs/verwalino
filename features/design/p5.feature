@browser @engine_m4_19
Feature: WEG plans, levies, statements, reports and meetings
  Scenario Outline: Review WEG pages, editors and confirmations
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    And the WEG design records include plans, a levy, reports and meetings
    And the WEG records carry names, places and notes of 76 characters without a space
    And an invitation to the meeting of the levy was sent by e-mail to its first owner
    When the foundation is opened at <width> pixels
    Then the router paths of the "p5" data pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline"
    And the WEG editors and confirmations pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline dialog footer"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Review the previous-year proposal before accounting scopes are introduced
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    When the foundation is opened at <width> pixels
    Then the previous-year proposal passes the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline dialog footer"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Review the advance table of a finalized plan whose units have long numbers
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the units of the WEG carry numbers of 50 wide characters without a space
    When the foundation is opened at <width> pixels
    Then the finalized plan of the WEG passes the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline"

    Examples:
      | width |
      | 900   |
      | 960   |
      | 1024  |
      | 360   |
