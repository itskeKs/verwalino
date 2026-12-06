Feature: Deleting a planned meeting
  A manager can delete a planned owners' meeting after an agenda item (TOP) or a resolution has
  been prepared for it: they are deleted with the meeting. A meeting whose resolution is entered
  into the Beschluss-Sammlung stays, and the manager is told why.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has a planned meeting on 20 November 2027

  Scenario: A planned meeting with an agenda item is deleted with it
    Given the meeting has the agenda item "Genehmigung der Jahresabrechnung"
    When the manager deletes the meeting
    Then the meeting is no longer listed for Gartenstraße 5

  Scenario: A planned meeting with a resolution is deleted with it
    Given the meeting has the resolution "Die Jahresabrechnung wird genehmigt."
    When the manager deletes the meeting
    Then the meeting is no longer listed for Gartenstraße 5

  Scenario: A meeting with a resolution in the Beschluss-Sammlung is not deleted
    Given the meeting has the resolution "Die Jahresabrechnung wird genehmigt."
    And that resolution was entered into the Beschluss-Sammlung while the meeting was still planned
    When the manager deletes the meeting
    Then the manager is told that the meeting stays because a resolution is in the Beschluss-Sammlung
    And the meeting is still listed for Gartenstraße 5

  @browser
  Scenario Outline: The page deletes a planned meeting and its agenda item at <width> pixels
    Given the meeting has the agenda item "Genehmigung der Jahresabrechnung"
    When the manager deletes the meeting in the browser at <width> pixels
    Then the confirmation names the agenda item and the page shows the meeting list without the meeting

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: The page says why a meeting with a resolution in the Beschluss-Sammlung stays at <width> pixels
    Given the meeting has the resolution "Die Jahresabrechnung wird genehmigt."
    And that resolution was entered into the Beschluss-Sammlung while the meeting was still planned
    When the manager deletes the meeting in the browser at <width> pixels
    Then the confirmation names the resolution and the page says in German that the meeting stays

    Examples:
      | width |
      | 1280  |
      | 360   |
