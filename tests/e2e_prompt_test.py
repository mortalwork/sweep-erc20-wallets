"""
End-to-end test of the normal mode (getpass -> address twice -> plan -> YES -> summary)
on a local Avalanche fork with a throwaway test wallet. Real networks are not affected.
"""
import os, subprocess, sys, time
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from eth_account import Account
from web3 import Web3
from fork_test import start_anvil, rpc  # noqa
import sweep_wallet as sw

NEW = Account.create().address   # random address
chain = [c for c in sw.CHAINS if c["name"] == "Avalanche"][0]
real = sw.connect(chain)
proc, url = start_anvil(chain["rpc"][0], chain, real)
try:
    w3 = Web3(Web3.HTTPProvider(url))
    acct = Account.create()
    rpc(w3, "anvil_setBalance", [acct.address, hex(10**18)])
    before = w3.eth.get_balance(NEW)
    stdin = f"{acct.key.hex()}\n{NEW}\n{NEW}\nYES\n"
    out = subprocess.run([sys.executable, os.path.join(HERE, "sweep_wallet.py"), "--only", "Avalanche",
                          "--rpc", f"Avalanche={url}", "--no-discovery"],
                         input=stdin, capture_output=True, text=True, timeout=300).stdout
    out = out.replace(acct.key.hex(), "<KEY>")
    print(out)
    got = w3.eth.get_balance(NEW) - before
    left = w3.eth.get_balance(acct.address)
    print(f"received {sw.fmt(got)} AVAX, left {sw.fmt(left)} AVAX")
    assert acct.key.hex() not in out and acct.key.hex()[2:] not in out, "the key leaked into the output!"
    assert "SUMMARY" in out and got > 0.99 * 10**18 and left < 10**16
    print("E2E OK")
finally:
    proc.kill()
