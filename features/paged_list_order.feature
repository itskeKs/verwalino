Feature: German alphabetical order across pages

  Scenario Outline: A manager reads names two at a time
    Given an administrator of "Verwaltung Alpha" is signed in
    And the manager has <list> named "Zimmermann, Özdemir, Oswald, Ärmel, Adler"
    When the manager reads those <list> two at a time
    Then the pages contain "Adler, Ärmel" then "Oswald, Özdemir" then "Zimmermann"

    Examples:
      | list       |
      | persons    |
      | properties |
