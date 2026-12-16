# Autonomous AI Options Trading Agent (AOTA)

## 1. Project overview

**Phase 1 is in progress.** The workspace contains a Python environment, dependency files, configuration and an empty application scaffold. There is no runnable trading application yet. Order execution is disabled in the policy and the kill switch is active.

The long-term goal is a standalone Python application that learns from market observations and paper trading outcomes. It will recommend options trades or choose to abstain. An independent risk engine will decide whether a recommendation may proceed, and independently validated models will be eligible for controlled promotion.

## 2. Project objectives

The following capabilities are planned.

- **Observe markets.** Collect real-world market data, recognize patterns independently and analyze market direction and volatility.
- **Evaluate contracts.** Analyze options chains and Greeks, rank eligible contracts and choose `BUY_CALL`, `BUY_PUT` or `NO_TRADE`.
- **Evaluate strategies.** Backtest decisions on historical data using information available at the time of each decision.
- **Manage risk and execute.** Apply independent risk checks before automated paper trading. Journal decisions, rejections and fills for performance analysis.
- **Learn from results.** Retrain candidate models, validate them independently and control which versions are promoted.

## 3. System architecture

The proposed flow separates recommendations, permission to execute and model promotion.

```text
Market Data
  -> Data Processing
  -> Feature Engineering
  -> Strategy and AI Models
       |-- NO_TRADE -----------------------> Trading Journal (no order)
       v
     Options Contract Selection
       v
     Independent Risk Engine
       |-- Reject ------------------------> Trading Journal (no order)
       v Approve only if all safety checks pass
     Paper Execution
       v
     Trading Journal
       -> Performance Analysis
       -> Candidate Model Retraining
       -> Independent Validation
            |-- Fail ---------------------> Keep current model
            v Pass
          Controlled Model Promotion
            -> Strategy and AI Models
```

The journal will also capture skipped and rejected recommendations. Backtesting should reuse the decision and risk logic with historical inputs and simulated fills. Broker and data-provider adapters should isolate provider-specific behavior.

## 4. Technology stack

| Current component | Role |
| --- | --- |
| Windows 11, VS Code and Codex | Local development, editing and assigned engineering work |
| Git | Local version control on `main` |
| Python 3.13.14 | Interpreter verified in the project virtual environment |
| Alpaca Python SDK (`alpaca-py` 0.45.0) | Installed for future market data and paper brokerage integration |
| `python-dotenv` 1.2.4 | Installed for future local configuration loading |
| `pytest` 9.2.0 | Installed test runner |
| TradingView | Separate visual research platform |

Package versions reflect the foundation inspection and lock file. API connectivity is unverified. Model training tools, dashboard technology and potential cloud infrastructure remain future decisions.

## 5. Project directory structure

The tree shows the local workspace. Comments describe intended uses where implementation is pending.

```text
AI-Options-Trading-Agent/
|-- .git/                       Local repository metadata
|-- .venv/                      Project interpreter and packages
|-- backtests/                  Generated backtest results
|-- config/
|   +-- trading_policy.json     Trading restrictions, risk limits and safety flags
|-- data/
|   |-- raw/                    Original market observations
|   +-- processed/              Cleaned and transformed datasets
|-- databases/                  Local persistent storage
|-- docs/                       Design and operational documentation
|-- logs/                       Application logs
|-- models/                     Trained model artifacts
|-- reports/                    Generated performance reports
|-- scripts/                    Project automation
|-- src/
|   |-- backtesting/            Historical simulation
|   |-- broker/                 Brokerage adapters
|   |-- data/                   Market data ingestion and processing
|   |-- execution/              Paper order handling
|   |-- features/               Feature engineering
|   |-- learning/               Retraining and validation
|   |-- models/                 Model definitions and inference
|   |-- risk/                   Independent risk checks
|   +-- strategies/             Decision logic and contract selection
|-- tests/                      Automated tests
|-- .env.example                Non-secret settings template
|-- .gitignore                  Local and generated file exclusions
|-- AGENTS.md                   Standing development instructions
|-- README.md                   Project guide and implementation status
|-- requirements.txt            Direct Python dependencies
+-- requirements-lock.txt       Pinned direct and transitive dependencies
```

## 6. Local development setup

Keep project files, automation and generated artifacts in the D drive workspace. Start PowerShell in the project root.

```powershell
Set-Location -LiteralPath 'D:\Projects\AI-Options-Trading-Agent'
```

**Fresh installation only.** Skip this step when `.venv` exists. With the Windows Python launcher, confirm that the selected interpreter is 3.13.14 before creating the environment.

```powershell
py -3.13 --version
py -3.13 -m venv .venv
```

Use the project interpreter directly for all subsequent commands. Activation is optional.

```powershell
.\.venv\Scripts\python.exe --version
```

For an authorized installation, use the pinned versions in [requirements-lock.txt](requirements-lock.txt). Obtain approval before contacting an external package index.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
```

Check installed dependency consistency with the following command.

```powershell
.\.venv\Scripts\python.exe -m pip check
```

Once tests exist, run them from the project root.

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## 7. Trading and safety policy

[The trading policy](config/trading_policy.json) declares the following controls. **Runtime enforcement and automated safety tests are pending.**

| Area | Configured policy |
| --- | --- |
| Mode | Paper only. Live trading, automatic live promotion and order execution are disabled. The kill switch is active. |
| Universe | SPY and QQQ only |
| Decisions | `BUY_CALL`, `BUY_PUT` or `NO_TRADE` |
| Positions | No same-day expiration (0DTE), short options, options spreads during the initial phase or margin trading |
| Data and broker errors | Block on missing or stale data, API errors or abnormal bid-ask spreads |
| Model authority | Require a validated model. Models cannot change their own risk limits. |

All four risk limits are currently `null`. They cover risk per trade (`max_risk_per_trade_usd`), daily loss (`max_daily_loss_usd`), open positions (`max_open_positions`) and contracts per trade (`max_contracts_per_trade`).

The independent risk engine must have final authority and fail closed. Any undefined required limit, unreliable data or failed safety check must prevent execution. Candidate models must pass independent validation before promotion. Test each restriction independently, including failure cases.

## 8. Security and credential management

[.env.example](.env.example) documents configuration names, empty credential placeholders and paper defaults. Never commit, print, log or otherwise expose actual credentials. Never access live brokerage credentials. Reading actual credential files requires explicit authorization.

[.gitignore](.gitignore) excludes local environment files, secret directories, key files, virtual environments and generated artifacts while allowing the example template. Preserve these rules and check staged changes before any authorized commit. Ignore rules cannot protect secrets copied into tracked files.

## 9. Market data strategy

Alpaca is the initial planned programmatic provider. The template selects IEX for stocks and Indicative for options as temporary development defaults. TradingView is for separate visual research. Do not extract its data for automated analysis or training without verified licensing permission.

Before relying on any feed for training or realistic backtesting, verify usage rights, provider capabilities, accuracy, completeness and historical coverage. Check that quotes and contract histories are available at the required timestamps. Prevent look-ahead bias and leakage by using only information available at decision time and keeping validation data separate from training. Simulate transaction costs, bid-ask spreads and slippage.

## 10. Development roadmap

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Application foundation and API connectivity | In progress, connectivity unverified |
| 2 | Market data pipeline, feature engineering and baseline strategies | Planned |
| 3 | Realistic historical options backtesting | Planned |
| 4 | Machine learning and decision intelligence | Planned |
| 5 | Automated paper trading and journaling | Planned |
| 6 | Candidate retraining, model versioning and independent validation | Planned |
| 7 | Monitoring dashboard and potential cloud deployment | Planned |

Any future live trading requires separate explicit authorization and validation. No phase authorizes it automatically.

## 11. Current implementation status

- **Completed** Local repository initialization, workspace scaffold, virtual environment, dependency installation, policy configuration, environment template and development instructions.
- **Pending** Application modules, runtime safety checks, automated tests and the trading and learning workflows.
- **Unverified** Alpaca connectivity, account permissions, data quality, historical availability and execution behavior.

| Finding | Outstanding item |
| --- | --- |
| AOTA-001 | Initial Git commit pending. |
| AOTA-002 | All four risk limits are undefined. Execution must remain blocked. |
| AOTA-003 | Runtime safety enforcement has not been implemented. |
| AOTA-004 | Git does not track empty directories. A fresh checkout may omit scaffold directories. |
| AOTA-005 | The Codex inspection shell could not resolve Git through PATH. In PowerShell, use `& 'C:\Program Files\Git\cmd\git.exe' status` as a local workaround. |

## 12. Development workflow

Follow [AGENTS.md](AGENTS.md) for standing development instructions.

| Role | Responsibility |
| --- | --- |
| Project owner | Sets scope, reviews results and authorizes changes, commits and phase transitions. |
| ChatGPT | Assists with planning, requirements and review. |
| Codex | Inspects the workspace, completes assigned changes and reports verification, limitations and blockers. |
| Git | Records approved changes and preserves version history. |
| Future standalone Python application | Runs the data, decision, risk, paper execution and learning workflows independently of development conversations. |

Preserve existing user changes and keep work within the assigned scope. Report actual test outcomes and wait for owner approval before proceeding. External connections require explicit authorization.

## 13. Limitations and risk disclosure

AOTA is experimental. Simulated fills, liquidity and timing can differ from actual execution, so paper results cannot establish real-world performance. AI predictions can be wrong and do not guarantee profitable trading.
