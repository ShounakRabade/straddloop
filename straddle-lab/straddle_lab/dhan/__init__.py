"""DhanHQ expired-options loader: download (resumable, cached), quality checks, conversion into the
lab's CSV format, and backtests over custom periods. Run `python -m straddle_lab.dhan --help`.

The access token is read only from the DHAN_ACCESS_TOKEN environment variable or a .env file. It is
never printed, logged, written to the cache or included in error messages.
"""
