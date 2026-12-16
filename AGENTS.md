# Autonomous AI Options Trading Agent (AOTA)

These standing instructions apply throughout the project workspace.

## Project objective

Build an autonomous, self-learning options trading application that collects real-world market data, recognizes patterns, predicts market direction, analyzes options chains, selects contracts, backtests strategies, executes paper trades, journals results and retrains models with independent validation.

## Development environment

- Use Windows 11, VS Code, Python 3.13.14 and the local Git repository on branch `main`.
- Keep project-specific code, data, models, databases, logs and automation on the D drive within `D:\Projects\AI-Options-Trading-Agent`.
- Run all Python commands and tests with the project's virtual environment interpreter. From the project root, use `.\.venv\Scripts\python.exe` and run tests with `.\.venv\Scripts\python.exe -m pytest`.
- Use Alpaca for paper trading and market data when explicitly authorized. Keep TradingView separate for visual research.

## Mandatory trading restrictions

- Paper trading only. Never implement or enable live trading without separate explicit authorization.
- Limit the initial trading universe to SPY and QQQ. Allow only `BUY_CALL`, `BUY_PUT` and `NO_TRADE` as entry decisions.
- Prohibit 0DTE options, short options positions and margin trading. Prohibit options spreads during the initial phase.
- During initial development, keep order execution disabled and the kill switch active.
- Block order execution if any required risk limit is undefined. Block trading if market data is missing, stale or unreliable.
- Give the independent risk engine final authority over all AI trading recommendations. Never allow AI models to modify their own risk limits.
- Require candidate models to pass independent validation before promotion.
- Enforce safety restrictions in code and verify them with automated tests. Configuration declarations alone are insufficient.

## Security

- Never expose, print, log or commit API credentials. Never access live brokerage credentials.
- Do not read actual credential files without explicit authorization.
- Preserve and verify `.gitignore` protections.
- Do not modify Windows security settings or environment variables without approval.
- Do not modify files outside the project workspace or request unrestricted system access.
- Do not connect to external services without explicit authorization.
- Do not introduce paid services or subscriptions without approval.

## Market data

- Use authorized programmatic market data providers. Verify licensing, accuracy, coverage and historical availability.
- Treat IEX for stocks and Indicative for options as temporary development feeds. Neither is a final production-quality data source.
- Do not extract TradingView data for automated analysis or AI training without verified licensing permissions.
- Prevent look-ahead bias and data leakage.
- Account for realistic transaction costs, bid-ask spreads and slippage in backtests.
- Clearly distinguish paper trading performance from actual market execution.

## Software engineering

- Maintain separate modules for broker integration, market data, feature engineering, strategies, models, risk management, execution, backtesting and learning.
- Write readable Python with type hints, appropriate documentation and explicit error handling.
- Make safety-critical components fail closed.
- Avoid unnecessary dependencies and maintain reproducible dependency versions.
- Preserve independence from specific brokers and data providers where practical.

## Testing

- Add automated tests for significant changes. Cover both successful and failure scenarios.
- Test safety restrictions independently. Never weaken safety controls or tests to obtain passing results.
- Report actual test results accurately. Clearly distinguish implemented, tested and planned functionality.

## Development workflow

- Complete only the explicitly assigned task. Inspect existing files before modifying them, preserve user changes and avoid unrelated refactoring.
- Do not create Git commits without authorization.
- Report modified files, implementation decisions, test results, limitations, blockers and recommendations.
- Do not advance to subsequent development phases automatically. Wait for project owner approval before proceeding.
