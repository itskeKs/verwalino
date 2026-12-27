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
    Then the router paths of the "p5" data pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline direction"
    And the WEG editors and confirmations pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline direction dialog footer"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Review the previous-year proposal before accounting scopes are introduced
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    When the foundation is opened at <width> pixels
    Then the previous-year proposal passes the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline direction dialog footer"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Review the advance table of a finalized plan whose units have long numbers
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the units of the WEG carry numbers of 50 wide characters without a space
    And the manager began a correction of the annual statement and calculated it
    When the foundation is opened at <width> pixels
    Then the finalized plan of the WEG passes the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline direction"
    And the calculated correction of the WEG passes the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline direction"

    Examples:
      | width |
      | 900   |
      | 960   |
      | 1024  |
      | 360   |

  Scenario Outline: Read the WEG pages in plain German, with forms free of placeholders and every refusal in view
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    And the WEG design records include plans, a levy, reports and meetings
    And the owners of the levy have names, postal addresses and e-mail addresses
    And an invitation to the meeting of the levy was sent by e-mail to its first owner
    When the foundation is opened at <width> pixels
    Then the asset report and the levy name accounts and units in German
    And the creation form of a WEG statement has its hint above the fields and no empty context
    And the previous-year proposal names the rule of its year only after a wrong input
    And the mail dispatch of a meeting fills the row of a phone and ends the refusal of the server with a full stop
    And the correction dialog of the reserve ledger shows its refusal without scrolling

    Examples:
      | width |
      | 1280  |
      | 360   |
