Feature: Anlage V summary
  A landlord can use the property year overview as a mapping aid for Anlage V.
  Income and expenses are assigned transparently and reconcile to the overview.
  Anlage V is the tax form of an owner who lets a unit: the year overview of a WEG property,
  the community's cash picture, offers none.

  Scenario: A landlord sees the year's income and expenses sorted into Anlage V
    Given a rental property with booked rent, advances and confirmed water costs
    When the landlord opens the Anlage V summary for that year
    Then rent, advances and water costs appear on their Anlage V lines
    And mapped and unassigned amounts match the property year overview

  Scenario: A deposit stays visible without increasing income and a tenant backpayment counts as levies
    Given a rental property with booked rent, advances and confirmed water costs
    And a booked deposit of 2250 euros and a tenant backpayment of 75 euros
    When the landlord opens the Anlage V summary for that year
    Then the year overview and CSV show 1459.56 euros income excluding the deposit
    And the deposit stays separate and the backpayment is included in levies
    And mapped and unassigned amounts match the property year overview

  Scenario: A reserve payout finances a repair without reducing the year's income
    Given a WEG with 24000 euros Hausgeld and an 8000 euro repair paid from the reserve in 2026
    Then the year overview shows 24000 euros income, 8000 euros expenses and 16000 euros balance
    And the reserve payout stays separate as pass-through in the overview CSV

  Scenario: Anlage V is refused for a WEG property and its year overview is still answered
    Given a WEG with 24000 euros Hausgeld and an 8000 euro repair paid from the reserve in 2026
    When the landlord asks for the Anlage V summary and its CSV of that WEG for that year
    Then both are refused in German because Anlage V is the form of an owner who lets a unit
    And the year overview shows 24000 euros income, 8000 euros expenses and 16000 euros balance

  @browser
  Scenario: The landlord reads the mapping on wide and narrow screens and downloads it
    Given a rental property with booked rent, advances and confirmed water costs
    When the landlord displays the property year overview in the browser
    Then the Anlage V mapping and reconciliation are readable on wide and narrow screens
    And the landlord can download the Anlage V CSV

  @browser
  Scenario: The year overview of a WEG property shows its tables and no Anlage V panel
    Given a WEG with 24000 euros Hausgeld and an 8000 euro repair paid from the reserve in 2026
    When the landlord displays the property year overview in the browser
    Then the overview shows its income and expense tables and no Anlage V panel on wide and narrow screens
