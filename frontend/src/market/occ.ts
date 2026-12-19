/** The OCC option symbol Tradier uses: root, YYMMDD, C or P, strike x 1000 in 8 digits. */
export function occSymbol(underlying: string, expiration: string, type: 'call' | 'put', strike: number): string {
  const root = underlying.toUpperCase().replace(/[./]/g, '')
  const ymd = expiration.slice(2, 4) + expiration.slice(5, 7) + expiration.slice(8, 10)
  return `${root}${ymd}${type === 'call' ? 'C' : 'P'}${String(Math.round(strike * 1000)).padStart(8, '0')}`
}
