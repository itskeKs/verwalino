@area:weg
Feature: Dunning notice creditor of an owner
  An issued notice to an owner names the community of owners that is owed the Hausgeld and the
  organization that writes for it, so the owner can see who demands the amount.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And Gartenstraße 5 has two owners and an adopted roof repair resolution
    And a roof repair levy of 5000 euros falls due on 15 June 2026

  Scenario: The issued notice names the community and the organization that represents it
    When the manager issues a notice for Anna's June levy arrears as of 16 June 2026
    Then the issued PDF names "Gemeinschaft der Wohnungseigentümer Gartenstraße 5" as creditor, represented by "Verwaltung Alpha"
