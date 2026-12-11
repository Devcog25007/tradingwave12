"""wave-core: the shared strategy runtime library for TradingWave.

One strategy semantics, three engines: backtest, paper and (later) live all
evaluate the same Strategy DSL with the same indicator library, fill model and
charge models from this package.
"""

__version__ = "0.1.0"
ENGINE_VERSION = "wave-core/0.1.0"
INDICATOR_LIB_VERSION = "ind/0.1.0"

__all__ = ["__version__", "ENGINE_VERSION", "INDICATOR_LIB_VERSION"]
