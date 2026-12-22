# Crypto breakout volume comparison

All twelve validation returns were negative after costs. Raising the minimum volume reduced the loss in four comparisons and increased it in two. This experiment produced no recommendation to trade. Both volume settings remain research candidates subject to the existing gates.

## Experiment

The breakout rule compares the latest volume with mean volume over the prior breakout window. The implementation uses `max(0.70, volume_confirmation / 2)`. Previously, every initial random setting from 0.65 to 1.15 mapped to the same 0.70 ratio.

We compared the unchanged catalog setting with a 1.00 minimum. Only the volume parameter and trial identifier changed within each pair. Each replay used 35,040 consecutive Binance spot 15-minute candles, the 1-hour confirmation gate, 10,000 USDT starting equity, 3 basis points in fees and 8 basis points of slippage per side. The risk limits matched the local paper configuration. Standard and slow catalog pages used 20 and 55 bars respectively.

| Market | Page | Return at 0.70 | Return at 1.00 | Trades at 0.70 / 1.00 |
|---|---:|---:|---:|---:|
| BTC/USDT | 0 | −3.0116% | −2.6856% | 217 / 195 |
| BTC/USDT | 24 | −1.7962% | −1.7408% | 132 / 127 |
| ETH/USDT | 0 | −1.3932% | −1.0559% | 217 / 204 |
| ETH/USDT | 24 | −0.4489% | −0.6823% | 129 / 126 |
| SOL/USDT | 0 | −2.1415% | −2.1137% | 233 / 217 |
| SOL/USDT | 24 | −0.3061% | −0.3707% | 132 / 126 |

The figures show historical walk-forward validation including fold-end liquidations. The comparison never scored the reserved final holdout or submitted orders. Excluding cutoff exits also left every variant with a loss. The comparisons use overlapping market periods and cannot establish an edge on new data.

## Evidence and reproduction

The input report was `6d1c2d24-95be-4204-830a-af47cdb63b27`. Development ended on 2026-10-09 at 14:15 UTC for BTC and ETH, and 14:30 UTC for SOL. The development data SHA-256 prefixes were `13a77f954161` for BTC, `8b7aa0388c30` for ETH and `a92cf69beafe` for SOL. Both settings and both pages matched within each market.

From the project root, run the following in PowerShell to repeat the comparison on the latest complete report. Check the report identifier, data digest and settings in the JSON output. Later reports may have different bars and results.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
foreach ($pair in 'BTC/USDT','ETH/USDT','SOL/USDT') {
    foreach ($page in 0,24) {
        .\.venv\Scripts\python.exe scripts/rie_replay.py --symbol $pair --page $page --compare-breakout-volume
    }
}
```
