"""
Test on local network forks (Anvil) with real balances of an old wallet.

For each network:
  1. Anvil makes a local fork of the network.
  2. On behalf of the old address (impersonation, only in the fork) everything is moved to a throwaway
     test wallet whose key lives only in the memory of this test.
  3. sweep_wallet.py (the same functions as in a real run: plan, signing, sending)
     moves everything from the test wallet to the NEW address.
  4. Check: all tokens arrived in full, the test wallet has 0 tokens and only a coin remainder
     within the gas reserve, no transfer failed.
Plus edge cases: no coin for gas; enough coin for only some of the tokens.

Nothing is sent on real networks: everything happens in the local fork.
Usage:  .venv/bin/python tests/fork_test.py --old 0x... [--only Base,OP]
"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import sweep_wallet as sw  # noqa: E402
from eth_account import Account  # noqa: E402
from web3 import Web3  # noqa: E402

ANVIL = os.path.join(HERE, "tools", "anvil")

NEW = Account.create().address   # random address
PORT = 18545


ANVIL_ZKSYNC = os.path.join(HERE, "tools", "anvil-zksync")


def start_anvil(rpc, chain, real):
    """Local fork with the real gas price (otherwise Anvil sets its own, many times higher)."""
    if chain["kind"] == "zksync":
        cmd = [ANVIL_ZKSYNC, "--port", str(PORT), "--log", "error", "fork", "--fork-url", rpc]
    else:
        gp = real.eth.gas_price
        base = real.eth.get_block("latest").get("baseFeePerGas")
        cmd = [ANVIL, "--fork-url", rpc, "--port", str(PORT), "--silent",
               "--fork-retry-backoff", "1000", "--retries", "10", "--gas-price", str(gp)]
        if base is not None:
            cmd += ["--base-fee", str(base), "--no-priority-fee"]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{PORT}"
    for _ in range(120):
        if p.poll() is not None:
            raise RuntimeError("anvil did not start: " + p.stderr.read().decode()[:300])
        try:
            if Web3(Web3.HTTPProvider(url)).is_connected():
                return p, url
        except Exception:
            pass
        time.sleep(0.5)
    p.kill()
    raise RuntimeError("anvil did not respond within 60 s")


def rpc(w3, method, params):
    r = w3.provider.make_request(method, params)
    if r.get("error"):
        raise RuntimeError(f"{method}: {r['error']}")
    return r.get("result")


SNAP = {}


def snapshot(w3):
    SNAP["id"] = rpc(w3, "evm_snapshot", [])


def reset(w3):
    """Returns the fork to the state right after startup."""
    rpc(w3, "evm_revert", [SNAP["id"]])
    snapshot(w3)


def token_balances(w3, tokens, who):
    out = {}
    for a in tokens:
        out[a] = w3.eth.contract(address=a, abi=sw.ERC20_ABI).functions.balanceOf(who).call()
    return out


def prepare(w3, chain, old, tokens, native_for_test=None):
    """Moves everything from the old address to a test wallet in the fork. Returns (acct, tokens)."""
    acct = Account.create()
    rpc(w3, "anvil_impersonateAccount", [old])
    native_old = w3.eth.get_balance(old)
    rpc(w3, "anvil_setBalance", [old, hex(native_old + 10**20)])   # so the old address has gas in the fork
    moved = []
    for a in tokens:
        c = w3.eth.contract(address=a, abi=sw.ERC20_ABI)
        bal = c.functions.balanceOf(old).call()
        if bal == 0:
            continue
        try:
            h = c.functions.transfer(acct.address, bal).transact({"from": old, "gasPrice": max(w3.eth.gas_price, w3.eth.get_block("latest").get("baseFeePerGas") or 0) * 2})
            if w3.eth.wait_for_transaction_receipt(h).status == 1:
                moved.append(a)
        except Exception as e:
            print(f"     (could not move token {a} to the test wallet: {type(e).__name__} {str(e)[:120]})")
    rpc(w3, "anvil_stopImpersonatingAccount", [old])
    rpc(w3, "anvil_setBalance", [acct.address, hex(native_old if native_for_test is None else native_for_test)])
    rpc(w3, "anvil_setBalance", [old, "0x0"])
    sw.TOKENS[chain["name"]] = moved   # tokens that Blockscout saw only on the old address
    return acct, moved


def run_case(w3, chain, acct, tokens):
    src = acct.address
    native0 = w3.eth.get_balance(src)
    dst_native0 = w3.eth.get_balance(NEW)
    tok0 = token_balances(w3, tokens, src)
    dst_tok0 = token_balances(w3, tokens, NEW)
    plan = sw.scan_chain(w3, chain, src, NEW, False)   # tokens are already in sw.TOKENS
    if plan["warn"] and plan["native"] == 0:
        res = [("SKIPPED", plan["warn"])]
    else:
        res = sw.execute_chain(w3, chain, acct, NEW, plan)
    native1 = w3.eth.get_balance(src)
    got_native = w3.eth.get_balance(NEW) - dst_native0
    tok1 = token_balances(w3, tokens, src)
    got_tok = {a: v - dst_tok0[a] for a, v in token_balances(w3, tokens, NEW).items()}
    return dict(plan=plan, res=res, native0=native0, native1=native1, got_native=got_native,
                tok0=tok0, tok1=tok1, got_tok=got_tok)


def main_case(w3, chain, old, found):
    acct, tokens = prepare(w3, chain, old, found)
    r = run_case(w3, chain, acct, tokens)
    coin = chain["coin"]
    problems = []
    if any(s != "OK" for s, _ in r["res"]):
        problems.append("not all transfers are OK: " + "; ".join(f"{s} {t}" for s, t in r["res"] if s != "OK"))
    for a in tokens:
        # Aave deposits (aTokens) grow every block: allow dust up to 0.001% of the amount
        dust = r["tok0"][a] // 100000
        if r["tok0"][a] and r["tok1"][a] > dust:
            problems.append(f"token {a}: {r['tok1'][a]} left in the test wallet")
        if abs(r["got_tok"][a] - r["tok0"][a]) > dust:
            problems.append(f"token {a}: received {r['got_tok'][a]} of {r['tok0'][a]} (transfer fee token?)")
    reserve = r["plan"]["native_fee"] + r["plan"]["token_fees"]
    if r["native0"] > reserve and r["native1"] > reserve:
        problems.append(f"test wallet still has {sw.fmt(r['native1'])} {coin}, more than the reserve {sw.fmt(reserve)} {coin}")
    n_tok = sum(1 for a in tokens if r["tok0"][a])
    print(f"   {coin}: had {sw.fmt(r['native0'])} {coin}, received {sw.fmt(r['got_native'])} {coin}, "
          f"left {sw.fmt(r['native1'])} {coin} (gas reserve was {sw.fmt(reserve)} {coin})")
    print(f"   tokens transferred: {sum(1 for a in tokens if r['tok0'][a] and r['tok1'][a] == 0)} of {n_tok}; "
          f"transfers OK: {sum(1 for s, _ in r['res'] if s == 'OK')} of {len(r['res'])}")
    return problems


def edge_cases(w3, chain, old, found):
    """Edge cases: 0 coin for gas; enough coin for only some of the tokens."""
    problems = []
    reset(w3)
    acct, tokens = prepare(w3, chain, old, found, native_for_test=0)
    r = run_case(w3, chain, acct, tokens)
    sent = [s for s, _ in r["res"] if s not in ("SKIPPED",)]
    print(f"   case '0 {chain['coin']} for gas': {r['res']}")
    if sent:
        problems.append("the script sent something with 0 coin for gas")
    if len(tokens) >= 2:
        gp = sw.gas_price(w3, chain)
        one = sw.tx_cost(w3, chain["kind"], 200000, gp)
        reset(w3)
        acct, tokens = prepare(w3, chain, old, found, native_for_test=int(one * 1.2))
        r = run_case(w3, chain, acct, tokens)
        statuses = [s for s, _ in r["res"]]
        print(f"   case 'gas for 1 token': {statuses}")
        if "FAILED" in statuses or "NOT SENT" in statuses:
            problems.append("transfers failed instead of stopping cleanly when gas ran out")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--old", required=True, help="address whose balances are copied")
    ap.add_argument("--edge", default="Avalanche", help="network for the edge cases")
    a = ap.parse_args()
    old = Web3.to_checksum_address(a.old)
    want = {s.strip().lower() for s in a.only.split(",")} if a.only else None
    report = []
    for chain in sw.CHAINS:
        if want and chain["name"].lower() not in want:
            continue
        print(f"\n=== {chain['name']} ===")
        proc = None
        try:
            real = sw.connect(chain)
            if not real:
                raise RuntimeError("the real network is not responding")
            found, _, note = sw.discover_tokens(real, chain, old, True)
            if note:
                print('   WARNING:', note)   # token search on the real network
            if not found and real.eth.get_balance(old) == 0:
                print("   nothing in the old wallet here, skipping")
                report.append((chain["name"], []))
                continue
            last = None
            for fork_rpc in chain["rpc"]:
                try:
                    proc, url = start_anvil(fork_rpc, chain, real)
                    w3 = sw.connect(chain, url)
                    snapshot(w3)
                    problems = main_case(w3, chain, old, found)
                    break
                except Exception as e:     # the public RPC refused the fork: try the next one
                    last = e
                    print(f"   (fork via {fork_rpc} failed: {type(e).__name__}: {str(e)[:150]})")
                    if proc:
                        proc.kill(); proc.wait(); proc = None
            else:
                raise last
            if chain["name"] == a.edge:
                problems += edge_cases(w3, chain, old, found)
        except Exception as e:
            problems = [f"test failed: {type(e).__name__}: {str(e)[:200]}"]
        finally:
            if proc:
                proc.kill()
                proc.wait()
            sw.TOKENS.pop(chain["name"], None)
        for p in problems:
            print("   PROBLEM:", p)
        report.append((chain["name"], problems))
    print("\n================ RESULT ================")
    for name, probs in report:
        print(f"  {name:12} {'OK' if not probs else 'PROBLEMS: ' + str(len(probs))}")
    sys.exit(0 if all(not p for _, p in report) else 1)


if __name__ == "__main__":
    main()
