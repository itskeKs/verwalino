@browser
Feature: Settings, users, permissions, sources and the public sign-in pages
  Scenario Outline: Review the settings, user, permission, data-domain and source pages with long texts
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And a rental bank account ready for a statement
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    And the access records of the design walk carry long unbreakable texts
    And two legacy originals wait for their classification and one is classified
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the router paths of the "p6" data pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit reach headings captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |
