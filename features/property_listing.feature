# Paging at fifty rows needs 55 properties; the hosted free plan allows 20, so the claim holds in selfhost mode only.
# Returning restores the submitted search and filters. Free text never enters the navigation URL.
@browser @selfhost
Feature: Property list paging and bounded filters
  Long result sets page in without duplicates. The bank-account property
  filter stays bounded and keeps an explicitly selected property across
  searches.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in

  Scenario: Returning from a property preserves the submitted search
    Given four properties for the return search exist
    When the manager searches properties for "000-Hof Nord"
    Then the property search shows "000-Hof Nord" as its only match
    When the manager opens "000-Hof Nord" and returns to all properties
    Then the property search shows "000-Hof Nord" as its only match
    When the manager switches to the mobile property list
    And the manager opens "000-Hof Nord" and returns to all properties
    Then the property search shows "000-Hof Nord" as its only match
    When the manager empties the property search without submitting
    Then all four return search properties are visible

  Scenario: The property list pages from fifty to fifty-five unique rows
    Given 55 properties named "Paging-selector-acceptance" exist
    When the manager searches properties for "Paging-selector-acceptance"
    Then the property list shows 50 rows
    When the manager loads the next properties
    Then the property list shows 55 unique property links
    And the page fits a 390 pixel wide viewport

  Scenario: The bank-account filter stays bounded and keeps the selected property
    Given 55 properties named "Paging-selector-acceptance" exist
    When the manager opens the bank accounts
    Then the property filter offers at most 51 entries
    When the manager selects the first property in the filter
    And the manager searches the property filter for "no-matching-property"
    Then the property filter still holds the selected property

  Scenario: A contact search without matches reports it
    Given 55 properties named "Paging-selector-acceptance" exist
    When the manager searches persons for "not-a-real-contact"
    Then the page reports that no persons exist
