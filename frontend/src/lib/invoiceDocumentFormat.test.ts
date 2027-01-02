import { expect, it } from 'vitest';
import { formatVatRate } from './invoiceDocumentFormat';

it('shows every parseable VAT rate with at least two decimals and leaves a rate it cannot read as stored', () => {
  expect(formatVatRate('19')).toBe('19,00 %');
  expect(formatVatRate('19.0')).toBe('19,00 %');
  expect(formatVatRate('19.00')).toBe('19,00 %');
  expect(formatVatRate('5.5')).toBe('5,50 %');
  expect(formatVatRate('7.125')).toBe('7,125 %');
  expect(formatVatRate('0')).toBe('0,00 %');
  expect(formatVatRate('19 Prozent')).toBe('19 Prozent');
});
