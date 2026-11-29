Feature: Objection notice on the operating cost statement
  The statement of a residential tenant tells the tenant until when objections must be raised,
  in the wording the owner decided. The statement of a shop carries no such notice, because the
  rule covers residential leases only.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: A flat's statement tells the tenant when objections must be raised
    Given a shop of 60 square metres and flats of 75 and 65 square metres with annual waste costs of 1200 euros
    When the manager finalizes the statements and downloads their PDFs
    Then each flat's PDF states the objection period in its final wording
    And no PDF calls its wording preliminary

  Scenario: A shop's statement carries no notice on the objection period
    Given a shop of 60 square metres and flats of 75 and 65 square metres with annual waste costs of 1200 euros
    When the manager finalizes the statements and downloads their PDFs
    Then the shop's PDF carries no notice on the objection period
