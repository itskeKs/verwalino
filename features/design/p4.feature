@browser
Feature: Work overview, statements, reports and correspondence
  Scenario Outline: Review a draft and the surrounding work pages
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis
    And the overview contains <count> due tasks and letter templates
    And the records of the work pages carry long unbreakable texts
    When the foundation is opened at <width> pixels
    Then the router paths of the "settlement" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"
    And the router paths of the "overview" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"
    And the long texts of the work pages pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"
    And the P4 confirmations pass the dialog and footer checks
    And the P4 context rows and overview tiles keep their states apart

    Examples:
      | width | count |
      | 1280  | 1     |
      | 1024  | 1     |
      | 360   | 1     |
      | 1280  | 2     |
      | 1024  | 2     |
      | 360   | 2     |
