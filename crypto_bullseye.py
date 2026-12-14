import json
import os
import sys
import time
from datetime import datetime, timezone
import requests

CONFIG_FILE = "country_wallets.json"
STATE_FILE = "crypto_baselines.json"
LOG_FILE = "crypto_bullseye.log"

BANNER = r"""
  ____  _   _ _     _     ____  _____ __   _______
 | __ )| | | | |   | |   / ___|| ____|\ \ / / ____|
 |  _ \| | | | |   | |   \___ \|  _|   \ V /|  _|
 | |_) | |_| | |___| |___ ___) | |___   | | | |___
 |____/ \___/|_____|_____|____/|_____|  |_| |_____|
        [ CRYPTO & WALLET LIVE MONITOR - KALI ]
"""

DEFAULT_CONFIG = {
    "min_usd_threshold": 50000,
    "poll_interval_seconds": 30,
    "countries": {
        "Nigeria": {
            "wallets": []
        },
        "United States": {
            "wallets": []
        }
    }
}


def log_live(message):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    line = f"[{ts}] {message}"
    print(line, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def get_btc_usd_price():
    resp = requests.get("https://mempool.space/api/v1/prices", timeout=10)
    resp.raise_for_status()
    return float(resp.json().get("USD", 0))


def fetch_btc_address_summary(address):
    resp = requests.get(f"https://mempool.space/api/address/{address}", timeout=15)
    resp.raise_for_status()
    data = resp.json()
    chain_stats = data.get("chain_stats", {})
    mempool_stats = data.get("mempool_stats", {})

    confirmed_sats = chain_stats.get("funded_txo_sum", 0) - chain_stats.get("spent_txo_sum", 0)
    unconfirmed_sats = mempool_stats.get("funded_txo_sum", 0) - mempool_stats.get("spent_txo_sum", 0)
    return {
        "confirmed_btc": confirmed_sats / 1e8,
        "unconfirmed_btc": unconfirmed_sats / 1e8,
        "total_btc": (confirmed_sats + unconfirmed_sats) / 1e8,
        "tx_count": chain_stats.get("tx_count", 0) + mempool_stats.get("tx_count", 0),
    }


def fetch_btc_address_txs(address):
    resp = requests.get(f"https://mempool.space/api/address/{address}/txs", timeout=15)
    resp.raise_for_status()
    return resp.json()


def run_cycle(country_name, min_usd, config, state):
    countries = config.get("countries", {})
    matched_key = next((k for k in countries if k.lower() == country_name.lower()), None)

    if not matched_key:
        log_live(f"[BULLSEYE ERROR] Country '{country_name}' not found in {CONFIG_FILE}.")
        log_live(f"[INFO] Available countries: {list(countries.keys())}")
        return

    wallets = countries[matched_key].get("wallets", [])
    log_live(f"=== BULLSEYE LIVE SCAN | Country: {matched_key} | Large TX Threshold: ${min_usd:,.2f} ===")

    if not wallets:
        log_live(f"[INFO] No wallets listed under '{matched_key}' in {CONFIG_FILE} yet.")
        return

    log_live("[STEP 1/3] Fetching live BTC/USD market price...")
    try:
        btc_usd = get_btc_usd_price()
        log_live(f"[PRICE] BTC/USD = ${btc_usd:,.2f}")
    except Exception as e:
        log_live(f"[BULLSEYE ERROR] Price fetch failed: {e}")
        return

    seen_txs = set(state.get("seen_txs", []))
    wallet_balances = state.setdefault("wallet_balances", {})

    for idx, item in enumerate(wallets, start=1):
        label = item.get("label", "Unlabeled")
        address = item.get("address", "").strip()
        chain = item.get("chain", "BTC").upper()

        if not address:
            continue

        log_live(f"[STEP 2/3] ({idx}/{len(wallets)}) Checking wallet '{label}' ({chain}: {address})")
        if chain != "BTC":
            log_live(f"[SKIP] Chain '{chain}' is not wired up yet; BTC live balance & TX checks active.")
            continue

        try:
            bal = fetch_btc_address_summary(address)
            total_usd = bal["total_btc"] * btc_usd
            conf_usd = bal["confirmed_btc"] * btc_usd
            unconf_usd = bal["unconfirmed_btc"] * btc_usd

            log_live(
                f"[BALANCE] {label} | Total: {bal['total_btc']:.6f} BTC (~${total_usd:,.2f}) "
                f"| Confirmed: {bal['confirmed_btc']:.6f} BTC (~${conf_usd:,.2f}) "
                f"| Pending: {bal['unconfirmed_btc']:.6f} BTC (~${unconf_usd:,.2f}) "
                f"| Txs: {bal['tx_count']}"
            )

            prev_bal = wallet_balances.get(address)
            if prev_bal is not None and abs(bal["total_btc"] - prev_bal) > 1e-8:
                diff_btc = bal["total_btc"] - prev_bal
                diff_usd = diff_btc * btc_usd
                log_live(
                    f"[BULLSEYE BALANCE CHANGE] {label} changed by {diff_btc:+.6f} BTC "
                    f"(~${diff_usd:+,.2f})"
                )
            wallet_balances[address] = bal["total_btc"]

        except Exception as e:
            log_live(f"[BULLSEYE ERROR] Balance check failed for {address}: {e}")
            continue

        log_live(f"[STEP 3/3] Inspecting recent transactions for '{label}'...")
        try:
            txs = fetch_btc_address_txs(address)
        except Exception as e:
            log_live(f"[BULLSEYE ERROR] TX fetch failed for {address}: {e}")
            continue

        for tx in txs[:15]:
            txid = tx.get("txid")
            if not txid:
                continue

            total_sats = sum(vout.get("value", 0) for vout in tx.get("vout", []))
            btc_amount = total_sats / 1e8
            usd_value = btc_amount * btc_usd
            is_new = txid not in seen_txs
            seen_txs.add(txid)

            tag = "NEW" if is_new else "SEEN"
            if usd_value >= min_usd:
                log_live(
                    f"[BULLSEYE ALERT] [{tag}] Large {chain} TX in {matched_key} ({label})! "
                    f"TXID: {txid} | Value: {btc_amount:.4f} BTC (~${usd_value:,.2f})"
                )
            else:
                log_live(
                    f"[TX] [{tag}] {txid[:14]}... | {btc_amount:.4f} BTC (~${usd_value:,.2f})"
                )

    state["seen_txs"] = sorted(seen_txs)[-5000:]
    save_json(STATE_FILE, state)
    log_live(f"[SAVED] Updated {STATE_FILE} and appended live output to {LOG_FILE}.")


def main():
    print(BANNER, flush=True)
    if not os.path.exists(CONFIG_FILE):
        save_json(CONFIG_FILE, DEFAULT_CONFIG)
        log_live(f"[INIT] Created starter {CONFIG_FILE}.")

    config = load_json(CONFIG_FILE, DEFAULT_CONFIG)
    default_min = float(config.get("min_usd_threshold", 50000))
    poll_sec = int(config.get("poll_interval_seconds", 30))
    state = load_json(STATE_FILE, {"seen_txs": [], "wallet_balances": {}})

    live_loop = "--live" in sys.argv
    country = input("Enter country to monitor (e.g., Nigeria): ").strip()
    thresh_raw = input(f"Minimum USD transaction size [default {default_min}]: ").strip()
    min_usd = float(thresh_raw) if thresh_raw else default_min

    if live_loop:
        log_live(f"[LIVE MODE] Continuous monitoring active every {poll_sec}s. Press Ctrl+C to stop.")
        try:
            while True:
                run_cycle(country, min_usd, config, state)
                for remaining in range(poll_sec, 0, -1):
                    print(f"\r[LIVE COUNTDOWN] Next BULLSEYE check in {remaining}s...   ", end="", flush=True)
                    time.sleep(1)
                print("\r" + " " * 60 + "\r", end="", flush=True)
        except KeyboardInterrupt:
            log_live("[STOPPED] Live BULLSEYE monitoring stopped by user.")
    else:
        run_cycle(country, min_usd, config, state)


if __name__ == "__main__":
    main()
