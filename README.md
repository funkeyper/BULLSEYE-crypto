# BULLSEYE-Crypto

Passive, defensive cryptocurrency wallet and large-transaction monitoring tool for security researchers and investigators.

## Features

- Displays a live `BULLSEYE` banner and streams real-time terminal updates with UTC timestamps.
- Filters tracked wallets by country (`country_wallets.json`) and flags transactions above a configurable USD threshold.
- Checks confirmed and pending wallet balances (in BTC and live USD value) and alerts on balance changes.
- Tracks seen transaction IDs locally (`crypto_baselines.json`) to avoid duplicate alerts across scans.
- Saves a complete live audit trail to `crypto_bullseye.log`.

## Setup

```bash
pip install -r requirements.txt
python3 crypto_bullseye.py
```

For continuous real-time polling with a live countdown between scans:

```bash
python3 crypto_bullseye.py --live
```

## Responsible Use

BULLSEYE-Crypto is strictly for passive, defensive monitoring using public blockchain explorer responses and authorized APIs. Do not use it to harass individuals, probe private infrastructure, or overload third-party endpoints. Report confirmed financial crime or security incidents through official channels or national cyber response authorities.
