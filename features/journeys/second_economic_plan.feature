@browser @journey
Feature: One finalized economic plan per period and accounting scope

  Scenario Outline: A second economic plan is named before creation and refused at finalization
    Given a property with one owner responsible for the full WEG costs
    And a finalized 2026 economic plan for that property
    When the manager opens the 2026 economic plan form at <width> pixels
    Then the form links the finalized plan and explains how to correct it
    When the manager creates another plan anyway, confirms its basis, calculates and tries to finalize
    Then the period refusal names the finalized plan and links it
    When the manager follows the link in the refusal
    Then the finalized 2026 economic plan opens without the refusal
    And the second economic plan is still a draft

    Examples:
      | width |
      | 1280  |
      | 360   |
