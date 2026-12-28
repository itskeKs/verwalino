@browser
Feature: Work overview, statements, reports and correspondence
  Scenario Outline: Review a draft and the surrounding work pages
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis
    And the overview contains <count> due tasks and letter templates
    And the records of the work pages carry long unbreakable texts
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the router paths of the "settlement" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm direction keyvalue"
    And the router paths of the "overview" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm direction sticky columns"
    And the long texts of the work pages pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm direction keyvalue"
    And the P4 confirmations pass the dialog and footer checks
    And the P4 context rows and overview tiles keep their states apart
    And the statement list shows the result "Nachzahlung 2.730,00 €" and passes the design checks "tablefit captions words bounds touching textsize rhythm direction"
    And the Hausgeld of a unit in the work overview passes the design checks "tablefit captions words bounds touching textsize rhythm direction sticky"

    Examples:
      | width | count |
      | 1280  | 1     |
      | 1024  | 1     |
      | 360   | 1     |
      | 1280  | 2     |
      | 1024  | 2     |
      | 360   | 2     |
      | 1280  | 12    |
      | 1024  | 12    |
      | 360   | 12    |

  Scenario Outline: Reach the records and forms of the work pages by their own controls
    Given an administrator of "Verwaltung Alpha" is signed in
    And a statement draft of a rental property whose Girokonto was saved without an Abrechnungskreis
    And the overview contains 2 due tasks and letter templates
    And a due task without property and assignee
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the work list opens a record by its arrow only
    And a stacked work row shows no field that holds only a dash
    And the cells of a deadline row start on one line
    And a new letter template opens in view with its name focused
    And the DATEV export asks for the period before anything else
    And the footer of the task editor stays in view on a low screen

    Examples:
      | width |
      | 1280  |
      | 360   |
