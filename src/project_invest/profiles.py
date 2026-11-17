from pathlib import Path
from project_invest.services.compute import allocated_cpus, cuda_info


def profile_environment(profile: str, compute: str, root: Path):
    overrides = {
        "PROJECT_INVEST_TRADING_LOOP_SECONDS": "60",
        "PROJECT_INVEST_COMPUTE_MODE": compute,
        "PROJECT_INVEST_RESEARCH_PROCESSES": str(
            allocated_cpus() if compute in {"full-cpu", "cuda"} else 1
        ),
    }
    if compute == "cuda":
        cuda_info()  # Do not silently claim GPU operation when the device is absent.
    if profile == "crypto":
        overrides.update(
            {
                "PROJECT_INVEST_APP_NAME": "Project Invest Crypto",
                "PROJECT_INVEST_BASE_CURRENCY": "USDT",
                "PROJECT_INVEST_STORAGE_BACKEND": "local",
                "PROJECT_INVEST_STORAGE_CACHE_ENABLED": "false",
                "PROJECT_INVEST_MARKET_DATA_PROVIDER": "binance",
                "PROJECT_INVEST_ALLOW_MOCK_DATA": "false",
                "PROJECT_INVEST_USE_MARKET_UNIVERSES": "false",
                "PROJECT_INVEST_MARKET_UNIVERSES": "CRYPTO",
                "PROJECT_INVEST_EXECUTION_MARKETS": "CRYPTO",
                "PROJECT_INVEST_RESEARCH_SYMBOLS": "BTC/USDT,ETH/USDT,SOL/USDT",
                "PROJECT_INVEST_DATA_ROOT": str(root / "runtime" / "crypto_paper"),
                "PROJECT_INVEST_PAPER_QUANTITY_STEP": "0.000001",
                "PROJECT_INVEST_RESEARCH_INTERVAL": "15m",
                "PROJECT_INVEST_TRADING_INTERVAL": "15m",
                "PROJECT_INVEST_LOOKBACK_BARS": "12000",
                "PROJECT_INVEST_TRADING_LOOKBACK_BARS": "480",
                "PROJECT_INVEST_CONFIRMATION_INTERVALS": "1h",
                "PROJECT_INVEST_TRADING_LOOP_SECONDS": "60",
                "PROJECT_INVEST_RESEARCH_LOOP_SECONDS": "21600",
                "PROJECT_INVEST_POPULATION_SIZE": "20",
                "PROJECT_INVEST_GENERATIONS": "3",
                "PROJECT_INVEST_STARTING_CAPITAL": "10000",
            }
        )
    return overrides
