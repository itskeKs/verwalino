@browser
Feature: A new receipt version for a confirmed cost item goes to its correction
  A confirmed cost item and its receipt are never changed in place. On the receipt the manager is told that a
  correction of the cost item is needed first. Once the correction exists, a new version of the receipt is attached
  to it, and the confirmed cost item keeps the first version. A correction can be confirmed while the receipt still
  hangs on the original; the new version then goes past it to the open correction after it. Where no upload can
  succeed, the page says why and what to do instead: after a rejected last correction, for a cost item that was
  rejected and never confirmed, when the open correction has a receipt of its own, and on a version that was replaced.
  The page decides from the end of the chain that starts at the receipt's own cost item, as the upload does, whatever
  that cost item is: a receipt that hangs on a rejected correction is told so and, once a new correction follows it,
  takes its new version there. While the page does not know the state yet, or could not read it, it promises no upload
  target. A click without a chosen file asks for the file.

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

  Scenario: The new version goes to the correction that follows a rejected one
    When the manager creates a correction of the cost item over 283 euro
    And the manager rejects the correction of the cost item
    And the manager opens the receipt
    Then the page says in German that the last correction was rejected and a new one is needed first
    When the manager creates a correction of the last correction over 292 euro
    And the manager uploads a new version on the receipt page
    Then the open correction lists the new version of the receipt
    And the rejected correction lists no receipt
    And the confirmed cost item lists only the first version of the receipt
    And the confirmed cost item and its first version are unchanged

  Scenario: The receipt of a rejected correction follows the correction that is made after it
    When the manager creates a correction of the cost item over 283 euro
    And the manager uploads a new version on the receipt page
    And the manager rejects the correction of the cost item
    And the manager opens the current version of the receipt
    Then the page says in German that the correction of this receipt was rejected and a new one is needed first
    When the manager creates a correction of the last correction over 292 euro
    And the manager opens the current version of the receipt
    Then the page says in German that the new version goes to the correction made after the rejected one
    When the manager uploads a new version on the page of the current receipt
    Then the correction made after the rejected one lists the newest version of the receipt
    And the rejected correction lists its version of the receipt as replaced
    And the confirmed cost item lists only the first version of the receipt
    And the confirmed cost item and its first version are unchanged

  Scenario: A correction with a receipt of its own cannot take the new version
    When the manager creates a correction of the cost item over 283 euro
    And a receipt of its own is attached to that correction
    And the manager opens the receipt
    Then the page says in German that the correction has a receipt of its own and offers no upload
    When the manager follows the link to the other receipt
    Then the page of the other receipt offers the upload of a new version
    And the correction lists only its own receipt
    And the confirmed cost item still lists its receipt as the active first version

  Scenario: The replaced first version of the receipt offers no upload
    When the manager creates a correction of the cost item over 283 euro
    And the manager replaces the first version by uploading a new one
    And the manager opens the first version of the receipt
    Then the page says in German that this version was replaced and links the current version

  Scenario: A click on the upload button without a chosen file asks for the file
    When the manager creates a correction of the cost item over 283 euro
    And the manager opens the receipt
    And the manager presses the upload button without choosing a file
    Then the card asks in German for the file of the new version
    And the correction lists no receipt

  Scenario: A cost item that was rejected before it was ever confirmed takes no new version of its receipt
    Given a 190 euro cost item with its receipt was rejected before it was ever confirmed
    When the manager opens the receipt
    Then the page says in German that the cost item was rejected and the receipt has to be uploaded anew

  Scenario: The card promises nothing while the receipts on the open correction are being read
    When the manager creates a correction of the cost item over 283 euro
    And the receipts on the open correction are not answered
    And the manager opens the receipt
    Then the card only says in German that it is loading and offers no upload

  Scenario: The card promises nothing when the receipts on the open correction cannot be read
    When the manager creates a correction of the cost item over 283 euro
    And the receipts on the open correction cannot be read
    And the manager opens the receipt
    Then the card says in German that the state could not be loaded and names no target
