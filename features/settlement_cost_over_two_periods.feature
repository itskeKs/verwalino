Feature: The statements of a cost over two statement periods come from one split
  A cost whose service period spans two statement periods is split once among the tenants and vacancies of its whole
  service period; the statement of each period takes its share of that split. The cents of an exact tie therefore
  fall as they always did, and the statements of both periods add up to the cost to the cent, whichever version of
  the engine computed the earlier one.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: A cost of 3,65 euros from July 2025 to June 2026 by living area over two flats
    Given a rental property of two flats of 50 square metres with a cost of 3,65 euros by living area from 01.07.2025 to 30.06.2026
    And tenant A rents flat 1 from 18.12.2024, tenant B rents flat 2 from 18.12.2024 to 28.03.2026 and tenant C rents flat 2 from 17.04.2026
    When the manager calculates the statements of 2025 and of 2026 of every tenant
    Then the statement of 2025 shows 0,92 euros for tenant A and 0,91 euros for tenant B
    And the statement of 2026 shows 0,91 euros for tenant A, 0,44 euros for tenant B and 0,38 euros for tenant C
    And the statements of the tenants and the vacancy of 0,09 euros add up to the cost of 3,65 euros
