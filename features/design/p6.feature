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

  Scenario Outline: Review the dialogs, refusals and list states of the settings and user pages
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And a rental bank account ready for a statement
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    And the access records of the design walk carry long unbreakable texts
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the dialogs of the settings and user pages pass the design checks "frame font colour radius loaded height stretch cardbuttons amounts amountfields fits equal groups apierror native overflow tablefit reach headings captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline dialog footer"
    And the lists of the group show their loading, empty and failed states within the design checks "frame font colour radius height stretch cardbuttons fits equal groups apierror native overflow tablefit headings captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline"
    And the second-factor enrolment shows its steps, its refusal and its recovery codes within the design checks "frame font colour radius height stretch cardbuttons fits equal groups apierror native overflow tablefit headings captions words bounds touching textsize codes decimals rhythm keyvalue lastrule cardinset linkline"
    And the settings and the permission area keep their rhythm, tabs, words and explanations

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: A clerk meets one refusal on every page for administrators
    Given an administrator of "Verwaltung Alpha" is signed in
    When the foundation is opened at <width> pixels
    Then a clerk sees one refusal and no administrator control on the pages for administrators within the design checks "frame font colour radius height stretch cardbuttons fits equal groups apierror native overflow headings captions words bounds touching textsize codes rhythm keyvalue lastrule cardinset linkline"

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: The public pages show their refusals and receipts inside the card
    Given an administrator of "Verwaltung Alpha" is signed in
    And the browser has no hyphenation dictionary
    When the foundation is opened at <width> pixels
    Then the public pages show every refusal and receipt in one notice within the card and pass the design checks "font colour radius height stretch cardbuttons fits equal groups apierror native overflow headings captions words bounds touching textsize codes rhythm keyvalue lastrule cardinset linkline"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: A refusal stands in view where the action that caused it stands
    Given the records that earlier scenarios left are removed
    And an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And a rental bank account ready for a statement
    And declaration imports are configured for the design records
    And a property with a reviewed original and a financial account
    And the access records of the design walk carry long unbreakable texts
    And five more colleagues hold grants and five invitations wait for an answer
    When the foundation is opened at <width> pixels
    Then every refusal of a failed action stands inside the screen next to the action that caused it

    Examples:
      | width |
      | 1280  |
      | 360   |
