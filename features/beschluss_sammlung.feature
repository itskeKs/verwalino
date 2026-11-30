Feature: Beschluss Sammlung
  Register entries retain the meeting date separately from the day of entry. A resolution enters
  the register only once its meeting is held: the entry is immutable, a planned meeting can still move.

  Scenario: A later register entry keeps the date and place of its meeting
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has a held meeting on 15 June 2026 with a resolution
    When the manager enters that resolution into the register
    Then the register shows 15 June 2026 as the meeting date and a separate entry date
    And the register extract contains the meeting date and place

  Scenario: A resolution of a planned meeting is entered only after the meeting is held
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has a planned meeting on 15 June 2026 with a resolution
    When the manager tries to enter that resolution into the register
    Then the manager is told in German that the meeting must be held first
    And the register of Gartenstraße 5 has no entry
    When the manager marks the meeting as held
    And the manager enters that resolution into the register
    Then the register shows 15 June 2026 as the meeting date and a separate entry date
