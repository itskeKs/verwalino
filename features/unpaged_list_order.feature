Feature: German order in unpaged lists and pickers

  Scenario Outline: A manager reads the people behind a picker
    Given an administrator of "Verwaltung Alpha" is signed in
    And the manager has people named "Zimmermann Zora, Özdemir Ali, Oswald Olaf, Ärmel Ute, Bauer Dora, Bauer Carl, Adler Emil" with their roles
    And each of them rents a unit of one property
    When the manager reads the <list> twice
    Then both times those people come as "Adler Emil, Ärmel Ute, Bauer Carl, Bauer Dora, Oswald Olaf, Özdemir Ali, Zimmermann Zora"

    Examples:
      | list            |
      | persons         |
      | tenant profiles |
      | owner profiles  |
      | vendors         |
      | leases          |
