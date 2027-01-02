@browser
Feature: Costs, receipts and inbox review at desktop and phone widths

  Scenario Outline: Check costs and receipts for a <state> cost
    Given an administrator of "Verwaltung Alpha" is signed in
    And a <state> cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then the router paths of the "costs" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline amounts direction"

    Examples:
      | state     | width |
      | draft     | 1280  |
      | draft     | 1024  |
      | draft     | 360   |
      | confirmed | 1280  |
      | confirmed | 360   |
      | rejected  | 1280  |
      | rejected  | 360   |

  Scenario Outline: Check the receipt with an extraction proposal
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then the receipt with an extraction proposal passes the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline amounts direction"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 700   |
      | 360   |

  Scenario Outline: A shortened hash shows its full value without covering its ring or the actions of its row
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then the full value of every shortened hash covers neither its focus ring nor the actions of its row

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: A failed action is reported next to its button
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then a failed action is reported next to its button

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A failed load keeps the way back and the title of the cost and the receipt
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then a failed load keeps the way back and the title and passes the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule linkline amounts direction"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: A long file name keeps the end of its name in one piece
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at 1280 pixels
    Then the end of a long file name stays in one piece at every width

  Scenario Outline: The property list holds the long name of a property
    Given an administrator of "Verwaltung Alpha" is signed in
    And a draft cost and its receipt for the design review
    When the foundation is opened at <width> pixels
    Then the property list with the long name passes the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue amounts direction"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Check the review screens
    Given an isolated inbox administrator with two accounting scopes
    And the organization has enabled the AI import with its own key and both models
    And a saved mapping and an assignment with a conflicting scope hint
    When the inbox administrator signs in to the browser
    When the foundation is opened at <width> pixels
    Then the router paths of the "review" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline cardbuttons amounts direction"

    Examples:
      | width |
      | 1280  |
      | 360   |

  # Without `rhythm`: the review of an adopted document shows findings about its spacing that have nothing to do with the length of a text.
  Scenario Outline: Long free text on the inbox pages
    Given an isolated inbox administrator with two accounting scopes
    And the organization has enabled the AI import with its own key and both models
    And a saved mapping and an assignment with a conflicting scope hint
    And the browser has no hyphenation dictionary
    When the inbox administrator signs in to the browser
    And the foundation is opened at <width> pixels
    Then the long texts of the inbox pages pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals keyvalue lastrule cardinset linkline dates pagebox cardbuttons amounts direction"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Lists distinguish loading, failure and an empty retry
    Given an administrator of "Verwaltung Alpha" is signed in
    When the foundation is opened at <width> pixels
    Then the cost, receipt, inbox and case list states pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline cardbuttons amounts direction"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A failed extraction gives one explanation and a retry
    Given an administrator of "Verwaltung Alpha" is signed in
    And the organization has enabled the AI import with its own key and both models
    When the reviewer uploads a two-page building-insurance invoice whose second page is a scan whose extraction fails at the provider, confirms it as one document and the inbox processes it
    And the foundation is opened at <width> pixels
    Then the failed extraction offers a retry and passes the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline cardbuttons amounts direction"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A decision on a declaration card keeps the focus on its card
    Given an administrator of "Verwaltung Alpha" is signed in
    And the organization enables declaration import with its synthetic AI key
    When the foundation is opened at <width> pixels
    Then the new declaration import page has one main landmark
    When the manager uploads the fictional Lindenallee declaration in the browser
    And the offline worker finishes processing the scan, which leaves one rule unclear
    Then the declaration review has one main landmark and a decision keeps the focus on its card
    And the approval names the unclear rule once while it is open and no longer after its rejection

    Examples:
      | width |
      | 1280  |
      | 360   |
