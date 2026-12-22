# Paired profit target experiment

The two slow SOL variants survived removal of the largest win during walk-forward validation. Both lost money in the reserved period. None of the 12 candidates qualified for a new paper entry.

## Method

A paired trial reduces the profit target to the original stop distance. The control retains its target. Both use the same entry rule, protective stop, position sizing, market history and costs. A rule with an equal or smaller target is skipped. During crypto evolution, up to three different families with positive, sufficiently supported training results receive these trials before validation. No holdout results determine which controls get a comparison.

For a fixed comparison we used the Donchian catalog controls on pages 0 and 24 of research report `a7e51c7a-eeaa-42c8-be64-7a7557dc5273`. Each pair had identical development-data digests. The backtest used 35,040 Binance 15-minute candles per market, 1-hour confirmation, 10,000 USDT starting equity and the paper risk limits. Fees were 3 basis points and slippage was 8 basis points per side. Both targets used a 2% protective stop.

## Results

All amounts below are historical USDT net of costs. They exclude test-end liquidations and the largest winning rule exit. Every candidate faced the same validation requirements. Only the two validation survivors were tested on the final reserved period.

| Market | Page | Validation at 5% | Validation at 2% | Final at 5% | Final at 2% |
|---|---:|---:|---:|---:|---:|
| BTC/USDT | 0 | −417.29 | −419.78 | Untested | Untested |
| BTC/USDT | 24 | −176.71 | −135.10 | Untested | Untested |
| ETH/USDT | 0 | −330.18 | −360.90 | Untested | Untested |
| ETH/USDT | 24 | −95.87 | −96.30 | Untested | Untested |
| SOL/USDT | 0 | −287.79 | −293.57 | Untested | Untested |
| SOL/USDT | 24 | +27.98 | +30.35 | −126.71 | −93.53 |

With the largest winner included, the slow SOL control lost 73.50 USDT on rule exits in the final period. The paired trial lost 57.57 USDT. These observations do not establish that the shorter target is better. Neither variant was promoted by this experiment.

## Replay validation

Run from the repository root. This command reads the latest complete report and emits the development digest, costs, validation statistics and `net_without_best`. It leaves the final holdout unopened. Changing the report or settings can change the results.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
foreach ($pair in 'BTC/USDT','ETH/USDT','SOL/USDT') {
    foreach ($page in 0,24) {
        .\.venv\Scripts\python.exe scripts/rie_replay.py --symbol $pair --page $page --start 0 --end 1 --compare-risk-target
    }
}
```
