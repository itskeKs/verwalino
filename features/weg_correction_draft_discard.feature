@area:settlement
Feature: Deleting the correction draft of a WEG statement
  A correction of a finalized annual WEG statement that was begun by mistake is deleted for good, with
  everything that hangs on it. Only an audit entry remains, the finalized statement stands as before (its
  figures, its digest and its PDF do not change) and a new correction can be begun. A correction draft that
  has entries of its own in the reserve ledger says why it stays and how to go on (take the entries back and finalize
  the correction), and a finalized correction is never deleted.

  Background:
    Given an administrator of "Verwaltung Alpha" is signed in
    And a WEG whose annual statement for 2025 is finalized

  @engine_m4_20
  Scenario: A correction begun by mistake is deleted and the finalized statement is as before
    Given the manager began a correction of the annual statement and calculated it
    When the manager deletes the correction draft
    Then the correction draft is gone and the annual statement is as before
    When the manager begins a correction of the annual statement again
    Then the annual statement has a new correction draft

  @engine_m4_20
  Scenario: A correction draft with entries of its own in the reserve ledger stays and says why
    Given the manager began a correction of the annual statement and calculated it
    And the correction draft has an entry of its own in the reserve ledger
    When the manager deletes the correction draft
    Then the manager is told that the reserve ledger entries keep the draft and how to go on
    And the correction draft is still there

  @engine_m4_20
  Scenario: A finalized correction is not deleted
    Given the manager finalized a correction of the annual statement
    When the manager deletes the correction draft
    Then the manager is told that only a draft that no run replaces can be deleted
    And the correction draft is still there
