/**
 * Shared number, money, and text formatting helpers for the SPA.
 *
 * @module
 */

/**
 * Format a USD amount, using an em dash for missing values and a less-than
 * marker for very small non-zero amounts.
 */
export function money(
  value: number | null | undefined,
  symbol = "$",
): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  const amount = Number(value);
  if (amount === 0) return `${symbol}0.00`;
  if (amount < 0.0001) return `<${symbol}0.0001`;
  return amount < 100
    ? `${symbol}${amount.toFixed(4)}`
    : `${symbol}${amount.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** Convert a USD amount to NZD using the supplied rate and format it. */
export function moneyNZD(
  value: number | null | undefined,
  nzdPerUsd: number | null | undefined,
): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  return money(Number(value) * Number(nzdPerUsd ?? 1.84), "NZ$");
}

/** Format a number with locale separators, or an em dash when missing. */
export function number(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  return Number(value).toLocaleString();
}

/** Format a number with a fixed number of decimal places. */
export function decimal(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  return Number(value).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** Return text unchanged, or an em dash for null/undefined/empty values. */
export function text(value: string | null | undefined): string {
  return value === null || value === undefined || value === "" ? "—" : value;
}
