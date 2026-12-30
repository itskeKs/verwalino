@browser @journey
Feature: One finalized economic plan per period and accounting scope

  Scenario Outline: A second economic plan is named before creation and refused at finalization
    Given a property with one owner responsible for the full WEG costs
    And a finalized 2026 economic plan for that property
    When the manager opens the 2026 economic plan form at <width> pixels
    Then the form links the finalized plan and explains how to correct it
    When the manager creates another plan anyway, confirms its basis, calculates and tries to finalize
    Then the second economic plan remains a draft with the period refusal

    Examples:
      | width |
      | 1280  |
      | 360   |
