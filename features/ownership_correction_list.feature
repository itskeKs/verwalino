@area:weg
Feature: The Eigentümer-Historie shows a corrected entry at once
  A manager who corrects the MEA share or the start of an ownership entry sees the result on the
  unit page without reloading it: the old entry stays in the list marked "Korrigiert" with its old
  values, and the corrected entry stands next to it with the new ones. A second correction of the
  corrected entry shows at once as well.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  @browser
  Scenario Outline: Correcting the MEA share lists the old and the corrected entry without a reload at <width> px
    Given a WEG unit whose owner is assigned from 1 January 2020 with a MEA share of 30
    When I correct the entry on the unit page to the MEA share 50 at <width> px
    Then the unit page lists, without a reload, the entry with the MEA share 30 marked as corrected and the entry with the MEA share 50 unmarked

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: Giving an entry without a MEA share its share lists the old and the corrected entry without a reload at <width> px
    Given a WEG unit whose owner is assigned from 1 January 2020 without a MEA share
    When I correct the entry on the unit page to the MEA share 50 at <width> px
    Then the unit page lists, without a reload, the entry without a MEA share marked as corrected and the entry with the MEA share 50 unmarked

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: Moving the start of an entry lists the old and the corrected entry without a reload at <width> px
    Given a WEG unit whose owner is assigned from 1 January 2020 with a MEA share of 30
    When I correct the entry on the unit page to start on 1 February 2020 at <width> px
    Then the unit page lists, without a reload, the entry from 01.01.2020 marked as corrected and the entry from 01.02.2020 unmarked

    Examples:
      | width |
      | 1280  |
      | 360   |

  @browser
  Scenario Outline: Correcting the corrected entry again lists all three entries without a reload at <width> px
    Given a WEG unit whose owner is assigned from 1 January 2020 with a MEA share of 30
    When I correct the entry on the unit page to the MEA share 50 at <width> px
    And I correct the entry with the MEA share 50 to the MEA share 70 without leaving the page
    Then the unit page lists, without a reload, the entries with the MEA shares 30 and 50 marked as corrected and the entry with the MEA share 70 unmarked

    Examples:
      | width |
      | 1280  |
      | 360   |
