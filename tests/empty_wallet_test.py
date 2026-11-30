"""
Checks the transaction format on real networks WITHOUT ANY MONEY.
A throwaway empty wallet (the key is created in memory and discarded) signs a transfer
the same way as sweep_wallet.py and sends it. Expected response: "insufficient funds".
It means the format, signature and chain_id are accepted and only the empty balance is refused.
Usage:  .venv/bin/python tests/empty_wallet_test.py
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sweep_wallet as sw
from eth_account import Account

DST = Account.create().address   # random address
ok_all = True
for chain in sw.CHAINS:
    w3 = sw.connect(chain)
    if not w3:
        ok_all = False
        continue
    acct = Account.create()
    gp = sw.gas_price(w3, chain)
    tx = {"from": acct.address, "to": DST, "value": 10**15, "gas": 21000 if chain["kind"] not in ("arb", "zksync") else 500000,
          "gasPrice": gp, "chainId": chain["id"], "nonce": 0}
    try:
        sw.send(w3, acct, tx)
        print(f"{chain['name']:12} ??? transaction accepted (should not happen)"); ok_all = False
    except Exception as e:
        msg = str(e)
        good = sw.is_low_funds(msg)
        ok_all &= good
        print(f"{chain['name']:12} {'OK ' if good else 'ODD'}  gas price {gp} wei | response: {msg[:110]}")
print("\nALL GOOD" if ok_all else "\nTHERE ARE PROBLEMS")
