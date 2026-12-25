# IGV reference-close repair 2026-12-25

The US pipeline stopped before stocks because the IGV 12/24 daily low exceeded its opening trade. Yahoo reported open104.02999877929688, low104.09500122070312, close104.87000274658203. FinMind reported open104.03, low104.10, close104.87. Both lows are internally impossible; sparse intraday data cannot certify a complete daily low.

Only the industry-relative benchmark adapter may use independently confirmed open/close and adjusted-close history while omitting unverified bounds and recording reference-only evidence. Individual stock OHLC checks remain unchanged. Missing identity, dates, prices, adjustment continuity or independent agreement blocks. No high/low is fabricated, and no QQQ membership or buy gate is approved by this repair.

Seven price tests passed. Offline replay of the actual 586-session IGV response reached12/24, preserving close, independent corroboration and boundsVerified=false. Investigation used six bounded public-price requests.
