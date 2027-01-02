@browser
Feature: Shared building blocks in their details
  Scenario Outline: A stacked row holds several fields side by side
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the stacked rows of "<path>" are compact

    Examples:
      | width | path       |
      | 1100  | /zahlungen |
      | 1024  | /personen  |

  Scenario Outline: A stacked row starts at the text edge of its card and keeps long captions inside
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the stacked rows of the properties start at the text edge of the card
    And every stacked cell of the rent history holds its text

    Examples:
      | width |
      | 360   |
      | 320   |

  Scenario: A row header is one line beside a wide value
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at 1280 pixels
    Then the key and value tables of the permission pages keep their labels on one line

  Scenario Outline: A badge keeps its edge on a hovered row
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then a filled badge keeps an edge on a hovered row

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A bare link is green and underlined at rest
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the bare links of the settings and permission pages are underlined in the link colour
    And the links of list cells are bold in the link colour

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A dialog keeps its distances and its scrollbar clear of the fields
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the task dialog keeps 8 pixels under its description and a confirmation 16 above its footer
    And the scrollbar of the task dialog stays clear of its fields

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: The filters share a row and a long value stays readable
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the payment filters share one row or fill it
    And a long scope name is readable in its closed field
    And a refused amount has the error colour around it

    Examples:
      | width |
      | 1280  |
      | 768   |
      | 360   |

  Scenario Outline: A search with a choice has one caption
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at <width> pixels
    Then the new scope form shows one caption per choice, in one line with its neighbour

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: The menu of further areas shows its last entry
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at 1280 pixels
    Then the menu of further areas fits without a scrollbar at 800 and 900 pixels height
    And with every group open it ends inside the window and leaves the header in place

  Scenario: The settings cards have one width
    Given an administrator of "Verwaltung Alpha" is signed in
    And the records of the shared details exist
    When the foundation is opened at 1280 pixels
    Then the cards of the settings page have the same width
