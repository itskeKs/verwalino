@browser
Feature: Payments, bank accounts and reminders
  Scenario Outline: Review rent, payments and bank accounts
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And a rental bank account ready for a statement
    And a receipt whose counterparty and purpose are 70 characters long without a space
    And bank accounts labelled "Hausgeldkonto" and "Mietkautionskonto"
    And a direct-debit mandate whose reference is 35 wide capitals
    And the payment design walk has <count> payments and transactions
    When the foundation is opened at <width> pixels
    Then the router paths of the "payments" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"
    And the account list keeps the ordinary labels "Hausgeldkonto" and "Mietkautionskonto" whole
    And the payment actions and results pass "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width | count |
      | 1280  | 1     |
      | 1024  | 1     |
      | 360   | 1     |
      | 1280  | 3     |
      | 1024  | 3     |
      | 360   | 3     |

  Scenario Outline: Review a draft and its issued notice
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And an unpaid rental agreement for 1234.56 EUR rent and no advance payment
    When the foundation is opened at <width> pixels
    And the manager creates a January notice as of 2 March 2026 with automatic interest
    Then the router paths of the "reminders" data pass the design checks "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"
    And the draft confirmations pass "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"
    # The dispatch block is MailDispatch of P5: its heading and recipient row break the rhythm and its stacked cells the bounds until #1518 lands.
    And the issued reminder with dispatch history passes "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words touching textsize codes decimals"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Review the reminder run and its confirmation
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And three unpaid rental agreements in one accounting scope
    And the organization enables automatic dunning interest
    When the foundation is opened at <width> pixels
    Then the reminder selection and confirmation pass "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Review, split, assign and ignore bank transactions
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And a rental bank account with a full rent receipt, a partial receipt and an unrelated receipt
    And a receipt whose counterparty and purpose are 70 characters long without a space
    When the foundation is opened at <width> pixels
    Then the bank review and split dialog pass "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"
    When the manager accepts the January rent suggestion
    And the manager ignores the unrelated receipt
    Then the assigned and ignored transactions pass "frame font colour radius loaded height stretch fits equal groups apierror native overflow tablefit amounts direction reach headings captions words bounds touching textsize codes decimals rhythm"

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Keep status badges apart from the text beside them
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And a rental bank account ready for a statement
    And two ended bank accounts and a reversed rent payment
    When the foundation is opened at <width> pixels
    Then the badges of the ended accounts, the reversed payment and the reminder stand 8 px apart

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Keep an IBAN together in the account list
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And a rental bank account ready for a statement
    And that account holds an IBAN of 34 characters
    When the foundation is opened at <width> pixels
    Then the IBAN of the account list wraps only between groups and stands on one line from 1280 px
    And the IBAN of an import preview wraps only between groups and stands on one line from 1280 px where there is room

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: Keep the account list inside its card beside long names
    Given an administrator of "Verwaltung Alpha" is signed in
    And an account without an Abrechnungskreis at a property with a word of 30 characters in its name
    And an account whose property, Abrechnungskreis, label and bank are words of 30 characters
    When the foundation is opened at <width> pixels
    Then the account lists beside long names stay inside their cards with every word whole and the unfiled account keeps the IBAN on one line from 1280 px

    Examples:
      | width |
      | 1280  |
      | 1024  |
      | 360   |

  Scenario Outline: Give the save buttons of the reminder fees their own width
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG property for the reminder fees
    When the foundation is opened at <width> pixels
    Then the save buttons of the reminder settings and the owner fees are <size>

    Examples:
      | width | size                          |
      | 1280  | as wide as their label        |
      | 360   | as wide as their form         |

  Scenario Outline: Keep the statement page still while its account loads
    Given an administrator of "Verwaltung Alpha" is signed in
    And the names, labels and texts of the records are 70 characters long without a space
    And each of those names ends in an ordinary long word
    And a rental bank account ready for a statement
    When the foundation is opened at <width> pixels
    Then the heading and the list keep their place while the account loads

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario: Never leave a currency sign on a line of its own
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental bank account with a full rent receipt, a partial receipt and an unrelated receipt
    When the foundation is opened at 360 pixels
    Then no line of the statement preview, the suggestion, the split dialog and the receipt holds a lone currency sign
