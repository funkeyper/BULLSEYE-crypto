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
    "countries": {}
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


def validate_btc_address(address):
    resp = requests.get(f"https://mempool.space/api/v1/validate-address/{address}", timeout=10)
    resp.raise_for_status()
    return bool(resp.json().get("isvalid", False))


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


def ensure_country_wallets(country_name, config):
    countries = config.setdefault("countries", {})
    matched_key = next((k for k in countries if k.lower() == country_name.lower()), None)

    if matched_key and countries[matched_key].get("wallets"):
        return matched_key

    target_key = matched_key or country_name
    log_live(f"[SETUP] No wallet addresses saved yet under '{target_key}'. Add at least one address to monitor.")

    while True:
        address = input(f"Enter BTC wallet address to monitor for {target_key} (or press Enter to cancel): ").strip()
        if not address:
            return None

        label = input("Wallet label / alias [default Target Wallet]: ").strip() or "Target Wallet"
        log_live("[CHECK] Validating BTC address format live...")
        try:
            if not validate_btc_address(address):
                log_live(f"[BULLSEYE ERROR] '{address}' is not a valid BTC address. Try again.")
                continue
        except Exception as e:
            log_live(f"[WARN] Could not validate online ({e}); saving anyway.")

        entry = countries.setdefault(target_key, {"wallets": []})
        wallets = entry.setdefault("wallets", [])
        if not any(w.get("address") == address for w in wallets):
            wallets.append({"label": label, "chain": "BTC", "address": address})
            save_json(CONFIG_FILE, config)
            log_live(f"[CONFIG] Saved '{label}' ({address}) under '{target_key}'.")

        more = input("Add another wallet address to this country? (y/n) [default n]: ").strip().lower()
        if more != "y":
            break

    return target_key


def run_tx_cycle(country_key, min_usd, config, state):
    wallets = config.get("countries", {}).get(country_key, {}).get("wallets", [])
    log_live(f"=== BULLSEYE LARGE TX MONITOR | Country: {country_key} | Threshold: ${min_usd:,.2f} ===")

    if not wallets:
        log_live(f"[INFO] No wallets configured under '{country_key}'.")
        return

    log_live("[STEP 1/2] Fetching live BTC/USD market price...")
    try:
        btc_usd = get_btc_usd_price()
        log_live(f"[PRICE] BTC/USD = ${btc_usd:,.2f}")
    except Exception as e:
        log_live(f"[BULLSEYE ERROR] Price fetch failed: {e}")
        return

    seen_txs = set(state.get("seen_txs", []))

    for idx, item in enumerate(wallets, start=1):
        label = item.get("label", "Unlabeled")
        address = item.get("address", "").strip()
        chain = item.get("chain", "BTC").upper()

        if not address:
            continue

        log_live(f"[STEP 2/2] ({idx}/{len(wallets)}) Scanning recent transactions for '{label}' ({chain}: {address})")
        if chain != "BTC":
            log_live(f"[SKIP] Chain '{chain}' is not wired up yet; BTC live TX checks active.")
            continue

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
                    f"[BULLSEYE ALERT] [{tag}] Large {chain} TX in {country_key} ({label})! "
                    f"TXID: {txid} | Value: {btc_amount:.4f} BTC (~${usd_value:,.2f})"
                )
            else:
                log_live(
                    f"[TX] [{tag}] {txid[:14]}... | {btc_amount:.4f} BTC (~${usd_value:,.2f})"
                )

    state["seen_txs"] = sorted(seen_txs)[-5000:]
    save_json(STATE_FILE, state)
    log_live(f"[SAVED] Updated {STATE_FILE} and appended live output to {LOG_FILE}.")


def option_monitor_large_transactions(config, state):
    default_min = float(config.get("min_usd_threshold", 50000))
    poll_sec = int(config.get("poll_interval_seconds", 30))

    existing = list(config.get("countries", {}).keys())
    if existing:
        print(f"\nSaved countries: {', '.join(existing)}")

    country = input("Enter country to monitor (e.g., Nigeria): ").strip()
    if not country:
        log_live("[BULLSEYE ERROR] Country name cannot be empty.")
        return

    country_key = ensure_country_wallets(country, config)
    if not country_key:
        log_live("[CANCELLED] No wallet address added for monitoring.")
        return

    add_more = input(f"Do you want to add another wallet address to {country_key} first? (y/n) [default n]: ").strip().lower()
    if add_more == "y":
        while True:
            addr = input("Enter BTC wallet address (or press Enter when done): ").strip()
            if not addr:
                break
            lbl = input("Wallet label / alias [default Target Wallet]: ").strip() or "Target Wallet"
            try:
                if not validate_btc_address(addr):
                    log_live(f"[BULLSEYE ERROR] '{addr}' is not a valid BTC address. Not saved.")
                    continue
            except Exception as e:
                log_live(f"[WARN] Could not validate online ({e}); saving anyway.")
            wallets = config["countries"][country_key].setdefault("wallets", [])
            if not any(w.get("address") == addr for w in wallets):
                wallets.append({"label": lbl, "chain": "BTC", "address": addr})
                save_json(CONFIG_FILE, config)
                log_live(f"[CONFIG] Saved '{lbl}' ({addr}) under '{country_key}'.")

    thresh_raw = input(f"Minimum USD transaction size [default {default_min}]: ").strip()
    min_usd = float(thresh_raw) if thresh_raw else default_min

    mode_raw = input("Run continuously in live mode? (y/n) [default y]: ").strip().lower()
    live_loop = mode_raw != "n"

    if live_loop:
        log_live(f"[LIVE MODE] Continuous large-TX monitoring active every {poll_sec}s. Press Ctrl+C to stop.")
        try:
            while True:
                run_tx_cycle(country_key, min_usd, config, state)
                for remaining in range(poll_sec, 0, -1):
                    print(f"\r[LIVE COUNTDOWN] Next BULLSEYE scan in {remaining}s...   ", end="", flush=True)
                    time.sleep(1)
                print("\r" + " " * 60 + "\r", end="", flush=True)
        except KeyboardInterrupt:
            print()
            log_live("[STOPPED] Live BULLSEYE monitoring stopped by user.")
    else:
        run_tx_cycle(country_key, min_usd, config, state)


def option_check_wallet_balance(state):
    print("\n--- Check Wallet Balance (Live) ---")
    address = input("Enter BTC wallet address to check: ").strip()
    if not address:
        log_live("[BULLSEYE ERROR] Wallet address cannot be empty.")
        return

    label = input("Label for this wallet [default Checked Wallet]: ").strip() or "Checked Wallet"
    watch_live = input("Watch balance continuously in live mode? (y/n) [default n]: ").strip().lower() == "y"
    poll_sec = 30

    def check_once():
        log_live(f"=== BULLSEYE WALLET BALANCE CHECK | {label} ({address}) ===")
        log_live("[STEP 1/2] Fetching live BTC/USD market price...")
        try:
            btc_usd = get_btc_usd_price()
            log_live(f"[PRICE] BTC/USD = ${btc_usd:,.2f}")
        except Exception as e:
            log_live(f"[BULLSEYE ERROR] Price fetch failed: {e}")
            return

        log_live("[STEP 2/2] Fetching live wallet balance from blockchain...")
        try:
            bal = fetch_btc_address_summary(address)
            total_usd = bal["total_btc"] * btc_usd
            conf_usd = bal["confirmed_btc"] * btc_usd
            unconf_usd = bal["unconfirmed_btc"] * btc_usd

            log_live(
                f"[BALANCE] {label} | Total: {bal['total_btc']:.8f} BTC (~${total_usd:,.2f}) "
                f"| Confirmed: {bal['confirmed_btc']:.8f} BTC (~${conf_usd:,.2f}) "
                f"| Pending: {bal['unconfirmed_btc']:.8f} BTC (~${unconf_usd:,.2f}) "
                f"| Total Txs: {bal['tx_count']}"
            )

            wallet_balances = state.setdefault("wallet_balances", {})
            prev_bal = wallet_balances.get(address)
            if prev_bal is not None and abs(bal["total_btc"] - prev_bal) > 1e-8:
                diff_btc = bal["total_btc"] - prev_bal
                diff_usd = diff_btc * btc_usd
                log_live(
                    f"[BULLSEYE BALANCE CHANGE] {label} changed by {diff_btc:+.8f} BTC "
                    f"(~${diff_usd:+,.2f})"
                )
            wallet_balances[address] = bal["total_btc"]
            save_json(STATE_FILE, state)
        except Exception as e:
            log_live(f"[BULLSEYE ERROR] Balance check failed for {address}: {e}")

    if watch_live:
        log_live(f"[LIVE MODE] Continuous balance watch active every {poll_sec}s. Press Ctrl+C to stop.")
        try:
            while True:
                check_once()
                for remaining in range(poll_sec, 0, -1):
                    print(f"\r[LIVE COUNTDOWN] Next balance refresh in {remaining}s...   ", end="", flush=True)
                    time.sleep(1)
                print("\r" + " " * 60 + "\r", end="", flush=True)
        except KeyboardInterrupt:
            print()
            log_live("[STOPPED] Live balance watch stopped by user.")
    else:
        check_once()


def main():
    print(BANNER, flush=True)
    if not os.path.exists(CONFIG_FILE):
        save_json(CONFIG_FILE, DEFAULT_CONFIG)
        log_live(f"[INIT] Created clean {CONFIG_FILE}.")

    config = load_json(CONFIG_FILE, DEFAULT_CONFIG)
    state = load_json(STATE_FILE, {"seen_txs": [], "wallet_balances": {}})

    while True:
        print("\n=== BULLSEYE CRYPTO ===")
        print("1. Monitor Large Transactions (by Country)")
        print("2. Check Wallet Balance")
        choice = input("Select an option (1 or 2, or q to quit): ").strip().lower()

        if choice == "1":
            option_monitor_large_transactions(config, state)
        elif choice == "2":
            option_check_wallet_balance(state)
        elif choice in ("q", "quit", "exit"):
            print("Exiting BULLSEYE.")
            break
        else:
            print("[!] Invalid choice. Enter 1 or 2.")


if __name__ == "__main__":
    main()
