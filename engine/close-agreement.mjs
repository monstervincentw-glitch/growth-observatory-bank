// A cent-rounded Google quote can corroborate a sub-cent daily close.
// Preserve the daily precision; do not widen percentage tolerances globally.
export function reconcileClose(reference, quoted) {
  if (![reference, quoted].every(v => Number.isFinite(v) && v > 0))
    throw Error('Invalid close comparison');
  const difference = Math.abs(reference - quoted);
  const floatNoise = 1e-6;
  const centQuote = Math.abs(quoted * 100 - Math.round(quoted * 100)) < 1e-7;
  if (centQuote && difference <= 0.005 + floatNoise)
    return {close: reference, mode: 'google_cent_precision', referenceClose: reference, googleClose: quoted};
  if (difference / reference <= 0.001)
    return {close: quoted, mode: 'google_corroborated', referenceClose: reference, googleClose: quoted};
  throw Error(`Close mismatch: Google=${quoted}, daily=${reference}, difference=${difference}`);
}
