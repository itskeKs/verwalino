@browser
Feature: The Kontostand of a Vermögensbericht draft is shown again after a reload
  The Kontostand that a manager saves with the Datengrundlage of a Vermögensbericht draft comes back with the draft
  (#1155). After a reload each account shows the balance as saved, in German notation, with 0,00 and a negative balance
  as entered; an account without a saved balance stays empty instead of showing 0,00 and is named before „Berechnen“
  sends anything. Each draft keeps its own balances.

  Scenario Outline: A saved Kontostand opens again after a reload and the draft calculates
    Given a WEG property with two bank accounts and Vermögensbericht drafts for 2025, 2024 and 2023
    When the manager enters 12.345,67 and -250,00 euros for 2025, saves the Datengrundlage and reloads the page at <width> pixels
    Then both accounts show 12.345,67 and -250,00 euros and the draft calculates
    And the 2024 draft, saved with 0,00 and 7,00 euros, shows its own balances
    And the 2023 draft without a saved balance shows both accounts empty and names the Girokonto when it is calculated

    Examples:
      | width |
      | 1280  |
      | 360   |
