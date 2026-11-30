@browser
Feature: German amounts in the money forms
  A manager types amounts the German way, with a thousands dot and a decimal comma. The form
  keeps the amount exactly as typed or names the field it cannot read, and a stored amount
  opens in the same notation.

  Scenario Outline: An economic plan calculates the Hausgeld from German amounts
    Given a WEG property whose two owners hold 600 and 400 of 1000 shares
    When the manager enters 4.000,00 and 3.000,00 euros of costs and a reserve of 6.000,00 euros and calculates at <width> pixels
    Then the owners' Hausgeld is 7.800,00 and 5.200,00 euros, together the planned 13.000,00 euros

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A receipt's cost item accepts a German gross amount
    Given a receipt without a cost item exists
    When the manager creates the cost item from the receipt with a gross amount of 238,00 euros at <width> pixels
    Then the cost item is saved with a gross amount of 238 euros and a VAT rate of 19 percent

    Examples:
      | width |
      | 1280  |
      | 360   |

  Scenario Outline: A stored tenancy opens in German notation and saves unchanged
    Given a rental property with a tenancy of 700 euros rent and 150 euros operating advance
    When the manager opens the tenancy for editing at <width> pixels
    Then the form shows 700,00 and 150,00 euros and saving it without a change leaves the tenancy as it was

    Examples:
      | width |
      | 1280  |
      | 360   |
