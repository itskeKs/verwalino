Feature: Maintenance reserve ledger
  Reserve planning and cash movements are separate. Final statements retain the
  ledger reviewed at finalization and the next period carries its closing balance.
  Booked evidence references stay frozen: later cost corrections or resolution
  challenges do not alter the ledger.
  Finalization freezes opening imports for that exact period, including correction
  drafts after supersession; evidenced withdrawal and adjustment corrections remain possible.
  An opening import requires the earliest period and no overlapping, different reserve period.
  Unit corrections use the reserve share of booked net Hausgeld (receipts minus
  refunds, net of reversals), less the signed contributions already credited to the unit.
  Both totals are floored at zero before subtraction; direct reserve payments enter neither,
  except that a payer whose separate reserve payment covers her Soll is limited to what the
  ledger's split-payer correction leaves, so a manual correction cannot count the same euros twice.
  Displayed headroom is at least zero; a negative raw headroom prevents computation and finalization.
  Draft unit corrections can be changed or deleted with a reason and retained counter-entry;
  restoration cannot exceed the original correction or its currently booked backing.
  finalization freezes them. A positive remainder stays within its new booked limit.

  @engine_m4_20
  Scenario: Split Hausgeld and reserve receipts fund the planned reserve exactly once
    Given Anna and Bernd have a 7000 euro cost plan and a 6000 euro reserve plan
    When Anna pays 4200 euros Hausgeld and 3600 euros reserve and Bernd pays 5200 euros Hausgeld
    Then Anna has 3600 euros reserve and Bernd has 2400 euros reserve with nothing payable
    And the total reserve contribution and closing balance are both 6000 euros

  Scenario: A half-year asset report counts the reserve part of the Hausgeld once
    Given Anna and Bernd have a 7000 euro cost plan and a 6000 euro reserve plan
    And Anna paid 4200 euros Hausgeld and 3600 euros reserve on 1 February
    When I open the asset report of January to June
    Then it takes 1938.46 euros out of the reserve and closes at 3600 euros
    When I finalize it and open the asset report of July to December
    Then that report opens and closes at 3600 euros
    And it can be finalized with the shown opening typed in

  @engine_m4_20
  Scenario: Booked reserve contributions fund the annual reserve development
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I review its reserve ledger and record the imported opening balance
    And I finalize the WEG settlement with the reviewed ledger
    Then the reserve closing balance includes the cash contribution
    And the finalized reserve ledger remains unchanged

  @browser
  Scenario: A finalized asset report shows plain German reserve lines
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I finalize an asset report with an opening of 3000 euros
    Then the asset report shows four plain reserve labels and every amount in German format on desktop and mobile

  @browser
  @engine_m4_20
  Scenario: Late closed-year cash is visible in the next open reserve period
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I review its reserve ledger and record the imported opening balance
    And I finalize the WEG settlement with the reviewed ledger
    And I prepare the next WEG year and asset report
    Then a late receipt is shown separately with its original date on both reserve pages


  Scenario: A reserve payout needs both cost receipt and resolution before booking
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I try to book a reserve payout without its cost receipt and resolution
    Then booking is refused and the payout remains an editable draft

  Scenario: The earliest draft opening can be re-attested with an audited difference
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I attest opening balances of 5000, 5500 and 5200 with reasons
    Then the opening is 5200 and retains entries of 5000, 500 and minus 300

  Scenario: An imported reserve payout with incomplete evidence (none or one reference) can be released and retyped
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I release an imported reserve payout draft with incomplete evidence (none or one reference)
    Then its bank line is new and can be assigned again

  @browser
  Scenario: Correct the draft opening and release an imported payout on desktop and mobile
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    Then the opening review and payout release work on desktop and mobile

  @browser
  Scenario: Reserve evidence is required in payment and correction forms
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    Then payment and correction forms require cost receipt and resolution on desktop and mobile

  @browser
  @engine_m4_19
  Scenario: Computed reserve drafts and opening corrections use accurate wording
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    Then draft reserve captions and opening corrections remain accurate after computation

  Scenario: A unit contribution correction uses only remaining booked Hausgeld
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    Then only 200 euros remain assignable and a further 300 euros is refused

  Scenario: An accidentally reduced unit correction can be restored within its original amount
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    And I reduce the correction to 100 euros and restore it with a reason
    Then the correction is 300 euros and both counter-entries remain visible

  @browser
  Scenario: Restoring a contribution correction retains its history on desktop and mobile
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    Then I can restore an accidental reduction and see when nothing remains to delete on both reserve pages

  @engine_m4_20
  Scenario: The correction draft of a finalized year takes back its own corrections with counter-entries
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I finalize the annual statement and begin a correction of it
    And I record a withdrawal correction of 100 euros and an adjustment of minus 50 euros against a confirmed receipt with an accepted resolution
    Then the correction draft closes 150 euros below the finalized statement
    When I take back the adjustment and then the withdrawal correction with a reason
    Then each is reversed by one counter-entry and the correction draft closes like the finalized statement

  @engine_m4_20
  Scenario: A take-back cannot raise withdrawals above what the cost record held
    Given a finalized annual statement closing at zero and a correction draft with a confirmed receipt of 1000 euros
    When I record withdrawal corrections of 500 and 400 euros with a positive adjustment of 400 euros between them
    And I correct and confirm the receipt at 100 euros
    Then the correction draft closes at minus 500 euros
    When I take back the positive adjustment of 400 euros with a reason
    Then the take-back is refused because the remaining amount for the receipt is 0,00 €
    And the correction draft closes at minus 500 euros

  Scenario: A positive adjustment only reduces existing receipt withdrawals
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I correct a receipt without withdrawals by plus one euro
    Then the adjustment is refused without increasing the reserve balance

  @browser
  Scenario: Opening correction totals and errors remain usable on desktop and mobile
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    Then the opening correction dialog fits the viewport with an error and visible actions

  Scenario: Derived reserve totals cannot be attested
    Given a WEG with a finalized reserve plan and a booked reserve contribution
    When I attest a derived contribution or withdrawal total
    Then each attestation is refused with the derived-total read-only code

  @browser
  Scenario: A unit contribution correction shows its cap on desktop and mobile
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    Then the unit correction shows remaining headroom and preserves inputs after refusal


  Scenario: Deleting an unbacked draft contribution correction releases finalization
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    And the Hausgeld is reversed and I delete the contribution correction with a reason
    Then the retained reversal restores the reserve balance and the period can be finalized

  @browser
  Scenario: Draft contribution corrections can be reduced and deleted on desktop and mobile
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    Then reducing and deleting the contribution correction remains usable on both reserve pages

  @browser
  Scenario: Both reserve correction dialogs discourage personal data on desktop and mobile
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    Then both correction dialogs show the personal data hint on both reserve pages

  Scenario: Removing an accidentally opened empty year permits the first real reserve import
    Given an empty asset report for 2020 precedes the first real report for 2025
    When I delete the accidentally opened 2020 draft
    Then the 2020 report disappears and I can import 12500 euros for 2025 with a reason

  @browser
  Scenario: An unbacked contribution correction explains how to delete it
    Given a WEG with partially assigned Hausgeld and a finalized reserve plan
    When I correct the unit contribution by 300 euros
    And the backing Hausgeld is reversed
    Then keeping 100 euros directs me to delete the correction on desktop and mobile

  @engine_m4_19
  Scenario: A retained repayment recipient remains identifiable after a deletion request
    Given a retained repayment to Anna and an incidental 300 euro reserve note about Eva
    When I request deletion of the actual repayment recipient Anna
    Then Anna remains identifiable and the repayment evidence and reserve rows stay unchanged
    And the complete finalized statement and its original digest remain identical

  @engine_m4_19
  Scenario: Erasing an unbound incidental contact cleans only the reserve reason copies
    Given a retained repayment to Anna and an incidental 300 euro reserve note about Eva
    When I request deletion of the genuinely unbound incidental contact Eva
    Then only Eva is removed from the live reserve reason and its exact audit copy for 300 euros
    And the complete finalized statement and its original digest remain identical
