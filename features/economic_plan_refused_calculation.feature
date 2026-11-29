@browser
Feature: A refused calculation leaves no Hausgeld on the Wirtschaftsplan
  When the shares of the co-owners of a unit no longer add up, "Berechnen" is refused. The refusal
  is in view, and the page shows no Hausgeld of the earlier calculation, also after loading it
  again, until the shares are corrected and the plan is calculated again.

  Scenario: The refusal is in view and no Hausgeld is shown until the shares are corrected
    Given Bernd and Carla own unit 1 with shares of 50 and 50 and Anna owns unit 2, both of 500 MEA, with a draft Wirtschaftsplan of 12000 euros
    When I calculate the Wirtschaftsplan in the browser
    Then Bernd and Carla show a monthly Hausgeld of 250,00 euros each
    When Carla's share of unit 1 is corrected to 30 and I calculate the Wirtschaftsplan in the browser
    Then the refusal naming unit 1 and the sum 80 is in view and no Hausgeld is shown, also after loading the page again, on desktop and phone
    When Carla's share of unit 1 is corrected to 50 and I calculate the Wirtschaftsplan in the browser
    Then Bernd and Carla show a monthly Hausgeld of 250,00 euros each
