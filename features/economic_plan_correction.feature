Feature: A correction of a Wirtschaftsplan starts with the positions of the plan it corrects
  "Korrektur erstellen" on a finalized Wirtschaftsplan opens a draft that holds every position of that plan with
  its amount, in the same order, so that the manager changes only what was wrong instead of typing every position
  again. The plan it corrects stays as it was, also after the correction is finalized and replaces it. A plan that
  was frozen without a data basis starts its correction the same way, and "Berechnen" never replaces the positions of
  a correction draft with none: a calculation without any position is refused and says why.

  Scenario: The correction draft shows the positions of the plan it corrects
    Given a finalized Wirtschaftsplan with the positions Gartenpflege 1200 euros, Hausmeister 800 euros and Winterdienst 500 euros
    When the manager creates a correction of the Wirtschaftsplan
    Then the correction draft shows Gartenpflege 1200 euros, Hausmeister 800 euros and Winterdienst 500 euros in that order
    And the Wirtschaftsplan it corrects is unchanged

  Scenario: A corrected position changes the new plan and leaves the old one as it was
    Given a finalized Wirtschaftsplan with the positions Gartenpflege 1200 euros, Hausmeister 800 euros and Winterdienst 500 euros
    When the manager creates a correction of the Wirtschaftsplan
    And the manager changes the first position of the correction to 1250 euros and finalizes it
    Then the new plan totals 2550 euros
    And the old plan still totals 2500 euros and is marked as replaced by the correction

  Scenario: The correction draft of a plan frozen without a data basis shows its positions
    Given a finalized Wirtschaftsplan without a data basis with the positions Gartenpflege 1200 euros and Hausmeister 600 euros
    When the manager creates a correction of the Wirtschaftsplan
    Then the correction draft shows Gartenpflege 1200 euros and Hausmeister 600 euros in that order
    And the Wirtschaftsplan it corrects is unchanged

  Scenario: A corrected position of that draft gives the new sum, never zero
    Given a finalized Wirtschaftsplan without a data basis with the positions Gartenpflege 1200 euros and Hausmeister 600 euros
    When the manager creates a correction of the Wirtschaftsplan
    And the manager changes the first position of the correction to 1300 euros and calculates it
    Then the calculated correction totals 1900 euros

  Scenario: Calculating a correction without any position is refused and keeps its positions
    Given a finalized Wirtschaftsplan without a data basis with the positions Gartenpflege 1200 euros and Hausmeister 600 euros
    When the manager creates a correction of the Wirtschaftsplan
    And the manager calculates the correction without any position
    Then the calculation is refused because the correction has no position
    And the correction draft still shows Gartenpflege 1200 euros and Hausmeister 600 euros in that order
