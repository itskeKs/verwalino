Feature: Bank account IBAN
  A Laufendes Konto is the account that rent is paid into and that a dunning notice names as
  the payment destination, so it cannot be saved without an IBAN. A Rücklage or Kaution
  account can still be saved without one.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a rental property for bank accounts exists

  Scenario: A Laufendes Konto is not saved without an IBAN
    When the manager saves the Laufendes Konto "Girokonto Mietobjekt" without an IBAN
    Then no account is saved and the manager is told that a Laufendes Konto needs an IBAN

  Scenario: A Laufendes Konto is saved with an IBAN
    When the manager saves the Laufendes Konto "Girokonto Mietobjekt" with the IBAN "DE89370400440532013000"
    Then the property lists the account "Girokonto Mietobjekt" with the IBAN "DE89370400440532013000"

  Scenario: A Rücklage account is saved without an IBAN
    When the manager saves the Rücklage account "Rücklage Mietobjekt" without an IBAN
    Then the property lists the account "Rücklage Mietobjekt" without an IBAN

  Scenario: A Laufendes Konto keeps its IBAN when an edit empties it
    When the manager saves the Laufendes Konto "Girokonto Mietobjekt" with the IBAN "DE89370400440532013000"
    And the manager empties the IBAN of the account "Girokonto Mietobjekt"
    Then the edit is refused and the manager is told that a Laufendes Konto needs an IBAN
    And the property lists the account "Girokonto Mietobjekt" with the IBAN "DE89370400440532013000"

  Scenario: The IBAN of a Rücklage account can be emptied
    When the manager saves the Rücklage account "Rücklage Mietobjekt" with the IBAN "DE89370400440532013000"
    And the manager empties the IBAN of the account "Rücklage Mietobjekt"
    Then the property lists the account "Rücklage Mietobjekt" without an IBAN

  @browser
  Scenario Outline: The form asks for the IBAN of a Laufendes Konto at <width> pixels
    When the manager saves a new Laufendes Konto "Girokonto Sonnenweg <width>" without an IBAN in the browser at <width> pixels
    Then the IBAN field says that a Laufendes Konto needs an IBAN and the other entries stay
    When the manager enters the IBAN "DE89370400440532013000" in the browser and saves
    Then the Bankkonten list shows "Girokonto Sonnenweg <width>" with the IBAN "DE89 3704 0044 0532 0130 00"

    Examples:
      | width |
      | 1280  |
      | 360   |
