@browser
Feature: Master data and declaration imports
  Scenario Outline: Master data lists, details and editors
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG mandate with a scoped clerk grant exists
    And a rental agreement with an expected deposit of 1800 EUR and a deposit bank account
    And the rental unit and tenant are selected for the design walk
    And two documents are attached to the property, the unit and the person
    And declaration imports are configured for the design records
    When the foundation is opened at <width> pixels
    Then the router paths of the "master data" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox amounts direction"
    And the master data rows remain visible while scrolling
    And a refused unit save shows its reason in view above the buttons
    And a second press and a taken unit number keep what they ask for in view
    And the boxes of the page choices share the left edge of the fields

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Declaration draft and review
    Given an administrator of "Verwaltung Alpha" is signed in
    And the organization enables declaration import with its synthetic AI key
    When the foundation is opened at <width> pixels
    And the manager uploads the fictional Lindenallee declaration in the browser
    And the offline worker finishes processing the slow scan on its first attempt
    Then the router paths of the "declaration" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"
    And the ready declaration summary passes the dialog checks

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Existing declaration draft
    Given an administrator of "Verwaltung Alpha" is signed in
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    When the foundation is opened at <width> pixels
    Then the router paths of the "declaration draft" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"

    Examples:
      | width |
      | 1280  |
      | 360   |

  @engine_m4_19
  Scenario Outline: WEG unit and ownership forms
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    When the foundation is opened at <width> pixels
    Then the router paths of the "ownership" data pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Long free text on the master data pages
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG mandate with a scoped clerk grant exists
    And a rental agreement with an expected deposit of 1800 EUR and a deposit bank account
    And the rental unit and tenant are selected for the design walk
    And the records of the master data pages carry long unbreakable texts
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the long texts of the master data pages pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Long free text on the declaration pages
    Given an administrator of "Verwaltung Alpha" is signed in
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    And the document of the draft carries a long title
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the long texts of the declaration pages pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  @engine_m4_19
  Scenario Outline: Long free text on the ownership page and the page of an owner
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized
    And the WEG has a previous owner and a correction draft
    And the owners of the WEG carry long names
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the long texts of the ownership page pass the design checks "frame font colour radius height stretch fits equal groups apierror native overflow tablefit captions words bounds touching textsize codes decimals rhythm keyvalue dates pagebox"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |
