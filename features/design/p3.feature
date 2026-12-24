@browser
Feature: Costs, receipts and inbox review at desktop and phone widths

  Scenario Outline: Check costs and receipts for a <state> cost
    Given an administrator of "Verwaltung Alpha" is signed in
    And a <state> cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then the router paths of the "costs" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | state     | width |
      | draft     | 1280  |
      | draft     | 360   |
      | confirmed | 1280  |
      | confirmed | 360   |
      | rejected  | 1280  |
      | rejected  | 360   |

  Scenario Outline: Check the review screens
    Given an isolated inbox administrator with two accounting scopes
    And the organization has enabled the AI import with its own key and both models
    And a saved mapping and an assignment with a conflicting scope hint
    When the inbox administrator signs in to the browser
    When the foundation is opened at <width> pixels
    Then the router paths of the "review" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Lists distinguish loading, failure and an empty retry
    Given an administrator of "Verwaltung Alpha" is signed in
    When the foundation is opened at <width> pixels
    Then the cost, receipt, inbox and case list states pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A failed extraction gives one explanation and a retry
    Given an administrator of "Verwaltung Alpha" is signed in
    And the organization has enabled the AI import with its own key and both models
    When the reviewer uploads a two-page building-insurance invoice whose second page is a scan whose extraction fails at the provider, confirms it as one document and the inbox processes it
    And the foundation is opened at <width> pixels
    Then the failed extraction offers a retry and passes the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width |
      | 1280  |
      | 360   |
