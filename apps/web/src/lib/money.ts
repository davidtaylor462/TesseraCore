/** Formats whole minor units with integer arithmetic. USD, EUR and GBP all have two decimals. */
export function formatMoney(cents: number, currency: string): string {
  if (!Number.isSafeInteger(cents)) throw new Error("money must be a whole number of minor units");
  const size = Math.abs(cents);
  const units = String((size - (size % 100)) / 100).replace(/\B(?=(\d{3})+$)/g, ",");
  return `${cents < 0 ? "-" : ""}${units}.${String(size % 100).padStart(2, "0")} ${currency}`;
}
