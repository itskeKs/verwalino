@area:weg
Feature: Dunning level and fee of an owner's Hausgeld across WEGs
  Without an Abrechnungskreis, a dunning notice counts only the earlier notices of its own unit
  and the payments of its own WEG. An owner with a unit in two WEGs gets a reminder for the first
  notice of the unit in the second WEG, whatever was demanded or paid for the unit in the first.
  The fee of a notice for a unit is the one that the owners of its WEG resolved for its level, with
  the date of the resolution. A WEG that holds no fee in force on the reference date charges
  0.00, whatever the organization charges tenants. A resolution dated in the future cannot be held.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And Anna owns a unit in Gartenstraße 5 with a Hausgeld of 400 euros a month and one in Lindenweg 2 with 200 euros a month

  Scenario: A notice in one WEG does not raise the level of the first notice in the other WEG
    Given Anna's unit in Gartenstraße 5 was reminded about the Hausgeld of March 2026 as of 20 March 2026
    When the manager creates a notice for Anna's unit in Lindenweg 2 for the Hausgeld of March 2026 as of 20 March 2026
    Then the notice is a level 1 reminder with 0.00 fee and 200.00 total

  Scenario: A second notice in the same WEG still escalates
    Given Anna's unit in Gartenstraße 5 was reminded about the Hausgeld of March 2026 as of 20 March 2026
    And Anna's unit in Lindenweg 2 was reminded about the Hausgeld of March 2026 as of 20 March 2026
    When the manager creates a notice for Anna's unit in Gartenstraße 5 for the Hausgeld of March 2026 as of 25 March 2026
    Then the notice is a level 2 dunning with 0.00 fee and 400.00 total
    And the notice names no fee resolution

  Scenario: A fee that the owners of the WEG resolved is charged with the date of the resolution
    Given the owners of Gartenstraße 5 resolved a fee of 5.00 euros for level 2 on 12 March 2026
    And Anna's unit in Gartenstraße 5 was reminded about the Hausgeld of March 2026 as of 20 March 2026
    When the manager creates a notice for Anna's unit in Gartenstraße 5 for the Hausgeld of March 2026 as of 25 March 2026
    Then the notice is a level 2 dunning with 5.00 fee and 405.00 total
    And the notice names the fee resolution of 12 March 2026

  Scenario: A notice before the resolution date charges no held fee
    Given the owners of Gartenstraße 5 resolved a fee of 5.00 euros for level 1 on 1 December 2026
    When the manager creates a notice for Anna's unit in Gartenstraße 5 for the Hausgeld of March 2026 as of 16 June 2026
    Then the notice is a level 1 reminder with 0.00 fee and 400.00 total
    And the notice names no fee resolution

  Scenario: A notice after the resolution date charges the held fee
    Given the owners of Gartenstraße 5 resolved a fee of 5.00 euros for level 1 on 1 December 2026
    When the manager creates a notice for Anna's unit in Gartenstraße 5 for the Hausgeld of March 2026 as of 5 December 2026
    Then the notice is a level 1 reminder with 5.00 fee and 405.00 total
    And the notice names the fee resolution of 1 December 2026

  Scenario: A fee cannot be held with a resolution date in the future
    When the administrator holds a fee of 5.00 euros for level 1 of Gartenstraße 5 resolved on 1 January 2099
    Then the held fee is refused with "Beschluss vom (Stufe 1): Das Datum des Eigentümerbeschlusses darf nicht in der Zukunft liegen."
    And Gartenstraße 5 holds no reminder fee

  Scenario: The fee of one WEG is not charged in the other WEG
    Given the owners of Gartenstraße 5 resolved a fee of 5.00 euros for level 2 on 12 March 2026
    And Anna's unit in Lindenweg 2 was reminded about the Hausgeld of March 2026 as of 20 March 2026
    When the manager creates a notice for Anna's unit in Lindenweg 2 for the Hausgeld of March 2026 as of 25 March 2026
    Then the notice is a level 2 dunning with 0.00 fee and 200.00 total
    And the notice names no fee resolution

  Scenario: A payment for one WEG does not reduce the amount demanded in the other WEG
    Given Anna paid 400.00 euros of Hausgeld for March 2026 in Gartenstraße 5
    When the manager creates a notice for Anna's unit in Lindenweg 2 for the Hausgeld of March 2026 as of 20 March 2026
    Then the notice is a level 1 reminder with 0.00 fee and 200.00 total
    And the unit account of Lindenweg 2 for March 2026 shows 200.00 open
