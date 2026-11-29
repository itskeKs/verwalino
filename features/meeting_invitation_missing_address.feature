@area:weg
Feature: Meeting invitation without an owner address
  The mail panel of a meeting invitation says which owner has no postal address yet,
  instead of reporting a failed history. The invitation itself stays refused until every
  owner has a complete address, and sending attempts already made stay listed.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has the owner Anna Berg without a postal address and the owner Karl Weiß at Hauptstraße 1, 10115 Berlin

  Scenario: The invitation history names the owner whose postal address is missing
    When the manager creates a meeting for 20 November 2026
    Then the invitation history says that the postal address of Anna Berg is missing
    And the invitation itself is still refused for the missing postal address

  Scenario: Entering the address makes both owners recipients of the invitation
    Given the manager has created a meeting for 20 November 2026
    When the postal address of Anna Berg is entered as Hauptstraße 2, 10115 Berlin
    Then the invitation history offers Anna Berg and Karl Weiß as recipients
    And the invitation history misses nothing

  Scenario: A sending attempt stays in the history when a postal address is removed again
    Given the manager has created a meeting for 20 November 2026
    And the postal address of Anna Berg is entered as Hauptstraße 2, 10115 Berlin
    And the invitation was sent by e-mail to Karl Weiß
    When the postal address of Anna Berg is removed again
    Then the invitation history says that the postal address of Anna Berg is missing
    And the invitation history lists the sending attempt to Karl Weiß
