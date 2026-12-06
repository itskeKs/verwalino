@browser
Feature: A new receipt version for a confirmed cost item goes to its correction
  A confirmed cost item and its receipt are never changed in place. On the receipt the manager is told that a
  correction of the cost item is needed first. Once the correction exists, a new version of the receipt is attached
  to it, and the confirmed cost item keeps the first version. A correction can be confirmed while the receipt still
  hangs on the original; the new version then goes past it to the open correction after it.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a confirmed 238 euro cost item with its receipt exists

  Scenario: The new version of the receipt is attached to the correction of its confirmed cost item
    When the manager opens the receipt
    Then the page says in German that a correction of the cost item is needed first
    When the manager creates a correction of the cost item over 283 euro
    And the manager uploads a new version on the receipt page
    Then the correction lists the new version of the receipt
    And the confirmed cost item lists only the first version of the receipt
    And the confirmed cost item and its first version are unchanged

  Scenario: The new version of the receipt goes past a confirmed correction to the open one
    When the manager creates a correction of the cost item over 283 euro
    And the manager confirms that correction
    And the manager opens the receipt
    Then the page says in German that the last correction is confirmed and another one is needed first
    When the manager creates a correction of the last correction over 292 euro
    And the manager uploads a new version on the receipt page
    Then the open correction lists the new version of the receipt
    And the confirmed correction lists no receipt
    And the confirmed cost item lists only the first version of the receipt
    And the confirmed cost item and its first version are unchanged
