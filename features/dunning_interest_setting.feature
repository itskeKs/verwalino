Feature: Dunning interest follows the setting of the day the draft is made
  A notice holds interest only when "Verzugszinsen automatisch berechnen" was on when its draft was made. Switching
  it on later changes no existing draft or notice; a notice made after that carries the interest.

  Scenario: Unpaid January rent accrues interest from the day after its due date
    # January 2026 rent is due on the third working day, 6 January (1 January is a holiday, Saturday does not count).
    # The property has no federal state; in BW, BY and ST 6 January is a holiday and the rent is due on 7 January.
    # The base rate of the first half of 2026 is 1.27 %, with 5 points 6.27 % a year. Interest runs from 7 January
    # through 1 March, 25 + 28 + 1 = 54 days: 400.00 x 6.27 x 54 / 36500 = 3.7104, so 3.71 EUR.
    Given a rental agreement of 400 EUR rent and 0 EUR advance payment per month in 2026
    And the organization enables automatic dunning interest
    When the manager creates a notice for January 2026 as of 1 March 2026
    Then the notice demands 400 EUR with 3.71 EUR interest and 403.71 EUR in total

  Scenario: An owner's unpaid January Hausgeld accrues interest from the day after its due date
    # The Hausgeld of January 2026 is due on 2 January (1 January is a holiday). Interest runs from 3 January through
    # 1 March, 29 + 28 + 1 = 58 days at 6.27 %: 400.00 x 6.27 x 58 / 36500 = 3.9853, so 3.99 EUR.
    Given Anna owns a unit with a Hausgeld of 400 euros a month
    And the organization enables automatic dunning interest
    When the manager creates a notice for Anna's Hausgeld of January 2026 as of 1 March 2026
    Then the notice demands 400 EUR with 3.99 EUR interest and 403.99 EUR in total

  Scenario: A draft made while interest was off stays without interest when it is switched on later
    # The draft holds no interest, it is issued as it was, and the next notice for the same rent is made with interest:
    # it is a level 2 dunning with a fee of 2.50 EUR, 400.00 + 2.50 + 3.71 = 406.21 EUR.
    Given a rental agreement of 400 EUR rent and 0 EUR advance payment per month in 2026
    When the manager creates a notice for January 2026 as of 1 March 2026
    Then the notice demands 400 EUR and holds no interest calculation
    When the administrator switches on automatic dunning interest
    And the manager issues the notice
    Then the issued notice demands 400 EUR and holds no interest calculation
    When the manager creates a notice for January 2026 as of 1 March 2026
    Then the notice is a level 2 dunning with 3.71 EUR interest and 406.21 EUR in total

  @browser
  Scenario Outline: The detail of a notice made without interest says so instead of showing 0,00 EUR
    Given a rental agreement of 400 EUR rent and 0 EUR advance payment per month in 2026
    When the manager creates a notice for January 2026 as of 1 March 2026
    And the manager opens the draft in the browser at <width> px
    Then the draft shows its interest as not calculated, says why and asks for a new draft
    When the manager confirms "Mahnung ausgeben"
    Then the issued notice shows its interest as not calculated, says why and that it is immutable

    Examples:
      | width |
      | 1280  |
      | 360   |
