#!/usr/bin/env python3
"""
Moves everything from an old EVM wallet to a new one, network by network.

What it does:
  1. Asks for the private key of the old wallet (not shown on screen, never written anywhere)
     and for the new wallet address, twice.
  2. Goes through the networks in CHAINS and reads native coin and token balances.
     Tokens are found via CoinGecko token lists, the Blockscout explorer
     (where available) and your manual TOKENS list. On Ethereum it also finds ENS names (ENS_NAMES).
  3. Shows the PLAN: what, how much and on which network will be sent. Sends nothing yet.
  4. Only after you type YES does it send: tokens first, then ENS names and NFTs,
     and the native coin (ETH, BNB, POL...) last, because it pays for gas.

Gas is paid by the OLD wallet. A small reserve is left there on purpose,
so that every transfer goes through on the first try.

Usage:
  .venv/bin/python sweep_wallet.py                       normal mode (key, plan, YES)
  .venv/bin/python sweep_wallet.py --check 0xOLD --to 0xNEW
                                                         only show the plan, no key needed
Options:
  --only Base,OP              only these networks
  --rpc Base=http://...       custom RPC for a network (can be repeated)
  --no-discovery              do not search for tokens, use only the TOKENS list
  --force-native              take the native coin even if something was not transferred
"""

import argparse
import getpass
import json
import os
import sys
import time
from decimal import Decimal

try:
    from web3 import Web3
    from web3.exceptions import BadFunctionCallOutput, ContractLogicError
    from web3.middleware import ExtraDataToPOAMiddleware
    from eth_account import Account
    import requests
except ImportError:
    print("Install the dependencies first:  .venv/bin/pip install -r requirements.txt")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------
# NETWORKS. The script checks that the RPC really serves this network (chain_id).
# RPCs are tried in order: if the first one does not respond, the next one is used.
# kind: "opstack" and "scroll" charge a separate fee for posting to Ethereum, which is accounted for.
#       "arb" (Arbitrum, Robinhood) and "zksync" have a floating gas price, so a reserve is kept.
# ll / gecko: network and coin names in the DefiLlama price API.
# cg: network name in CoinGecko token lists. bs: Blockscout explorer (if it works).
# --------------------------------------------------------------------------
CHAINS = [
    dict(name="Ethereum", ll="ethereum", gecko="ethereum", id=1, coin="ETH", kind="",
         rpc=["https://ethereum-rpc.publicnode.com", "https://eth.drpc.org"],
         cg="ethereum", bs="https://eth.blockscout.com", tx="https://etherscan.io/tx/"),
    dict(name="Base", ll="base", gecko="ethereum", id=8453, coin="ETH", kind="opstack",
         rpc=["https://mainnet.base.org", "https://base-rpc.publicnode.com"],
         cg="base", bs="", tx="https://basescan.org/tx/"),
    dict(name="Arbitrum", ll="arbitrum", gecko="ethereum", id=42161, coin="ETH", kind="arb",
         rpc=["https://arb1.arbitrum.io/rpc", "https://arbitrum-one-rpc.publicnode.com"],
         cg="arbitrum-one", bs="", tx="https://arbiscan.io/tx/"),
    dict(name="OP", ll="optimism", gecko="ethereum", id=10, coin="ETH", kind="opstack",
         rpc=["https://mainnet.optimism.io", "https://optimism-rpc.publicnode.com"],
         cg="optimistic-ethereum", bs="https://explorer.optimism.io", tx="https://optimistic.etherscan.io/tx/"),
    dict(name="BNB Chain", ll="bsc", gecko="binancecoin", id=56, coin="BNB", kind="",
         rpc=["https://bsc-dataseed.bnbchain.org", "https://bsc-rpc.publicnode.com"],
         cg="binance-smart-chain", bs="", tx="https://bscscan.com/tx/"),
    dict(name="opBNB", ll="op_bnb", gecko="binancecoin", id=204, coin="BNB", kind="opstack",
         rpc=["https://opbnb-mainnet-rpc.bnbchain.org", "https://opbnb-rpc.publicnode.com"],
         cg="opbnb", bs="", tx="https://opbnb.bscscan.com/tx/"),
    dict(name="Linea", ll="linea", gecko="ethereum", id=59144, coin="ETH", kind="",
         rpc=["https://rpc.linea.build", "https://linea-rpc.publicnode.com"],
         cg="linea", bs="", tx="https://lineascan.build/tx/"),
    dict(name="zkSync Era", ll="era", gecko="ethereum", id=324, coin="ETH", kind="zksync",
         rpc=["https://mainnet.era.zksync.io", "https://zksync.drpc.org"],
         cg="zksync", bs="https://zksync.blockscout.com", tx="https://explorer.zksync.io/tx/"),
    dict(name="Polygon", ll="polygon", gecko="polygon-ecosystem-token", id=137, coin="POL", kind="",
         rpc=["https://polygon-bor-rpc.publicnode.com", "https://polygon.drpc.org"],
         cg="polygon-pos", bs="", tx="https://polygonscan.com/tx/"),
    dict(name="Avalanche", ll="avax", gecko="avalanche-2", id=43114, coin="AVAX", kind="",
         rpc=["https://api.avax.network/ext/bc/C/rpc", "https://avalanche-c-chain-rpc.publicnode.com"],
         cg="avalanche", bs="", tx="https://snowtrace.io/tx/"),
    dict(name="Gnosis", ll="xdai", gecko="xdai", id=100, coin="xDAI", kind="",
         rpc=["https://gnosis-rpc.publicnode.com", "https://rpc.gnosischain.com"], min_gp=10**9,
         cg="xdai", bs="", tx="https://gnosisscan.io/tx/"),
    dict(name="Mode", ll="mode", gecko="ethereum", id=34443, coin="ETH", kind="opstack",
         rpc=["https://mainnet.mode.network", "https://mode.drpc.org"],
         cg="mode", bs="https://explorer.mode.network", tx="https://explorer.mode.network/tx/"),
    dict(name="Zora", ll="zora", gecko="ethereum", id=7777777, coin="ETH", kind="opstack",
         rpc=["https://rpc.zora.energy", "https://zora.drpc.org"],
         cg="zora-network", bs="", tx="https://explorer.zora.energy/tx/"),
    dict(name="Scroll", ll="scroll", gecko="ethereum", id=534352, coin="ETH", kind="scroll",
         rpc=["https://rpc.scroll.io", "https://scroll-rpc.publicnode.com"],
         cg="scroll", bs="https://scrollscan.com", tx="https://scrollscan.com/tx/"),
    dict(name="Taiko", ll="taiko", gecko="ethereum", id=167000, coin="ETH", kind="",
         rpc=["https://rpc.mainnet.taiko.xyz", "https://taiko-rpc.publicnode.com"],
         # Taiko has neither a CoinGecko list nor Blockscout: add tokens to TOKENS
         cg="", bs="", tx="https://taikoscan.io/tx/"),
    dict(name="Celo", ll="celo", gecko="celo", id=42220, coin="CELO", kind="opstack",
         rpc=["https://forno.celo.org", "https://celo-rpc.publicnode.com"],
         cg="celo", bs="https://celo.blockscout.com", tx="https://celoscan.io/tx/"),
    dict(name="Katana", ll="katana", gecko="ethereum", id=747474, coin="ETH", kind="opstack",
         rpc=["https://rpc.katana.network"],
         cg="katana", bs="", tx=""),
    dict(name="Robinhood", ll="robinhood", gecko="ethereum", id=4663, coin="ETH", kind="arb",
         rpc=["https://robinhood-rpc.publicnode.com"],
         cg="robinhood", bs="", tx=""),
]

# --------------------------------------------------------------------------
# ERC-20 TOKENS to transfer in addition to the ones found automatically.
# Take the token contract address from DeBank (click the token) or from a block explorer.
# Example:  "Ethereum": ["0xTokenContractAddress", "0x..."],
# --------------------------------------------------------------------------
TOKENS = {
    # "Ethereum": ["0x..."],
}

# DO NOT TOUCH: the script never transfers these tokens (e.g. protocol deposits).
DO_NOT_TOUCH = {
    # "Ethereum": {"0xcontract_address": "NAME"},
}

# Contracts that are actually the native coin of the network. They must NOT be sent as tokens,
# otherwise the native coin would be sent twice and nothing would be left for gas.
NATIVE_AS_TOKEN = {
    "Celo": {"0x471ece3750da237f93b8e339c536989b8978a438"},
    "Polygon": {"0x0000000000000000000000000000000000001010"},
    "zkSync Era": {"0x000000000000000000000000000000000000800a"},
}

# --------------------------------------------------------------------------
# ENS NAMES (Ethereum). The script finds the old wallet's names via Blockscout,
# and always checks the ones listed here (in case the explorer does not respond). For each name:
#   1) the ETH address the name points to is changed to the NEW wallet (if it pointed to the old one);
#   2) control (manager) -> new wallet;
#   3) the name itself (ownership) -> new wallet.
# The primary name is then chosen manually at app.ens.domains from the new wallet.
# --------------------------------------------------------------------------
ENS_NAMES = []   # e.g. ["example.eth"]

# NFTs (ERC-721) to transfer: network -> [(contract address, token id)].
# An NFT is transferred only if it is currently in the old wallet; others are silently skipped.
NFTS = {
    # "Ethereum": [("0xcontract_address", 1234)],
}

ENS_REGISTRY = Web3.to_checksum_address("0x00000000000C2E074eC69A0dFb2997BA6C7d2e1e")
ENS_BASE_REGISTRAR = Web3.to_checksum_address("0x57f1887a8BF19b14fC0dF6Fd9B2acc9Af147eA85")
ENS_NAME_WRAPPER = Web3.to_checksum_address("0xD4416b13d2b3a9aBAE7AcD5D6C2BbDBE25686401")
ENS_CANNOT_TRANSFER = 4      # NameWrapper fuse: if burned, the name cannot be transferred


def _fn(name, inputs, outputs=(), view=False):
    return {"name": name, "type": "function", "stateMutability": "view" if view else "nonpayable",
            "inputs": [{"name": f"a{i}", "type": t} for i, t in enumerate(inputs)],
            "outputs": [{"name": "", "type": t} for t in outputs]}


ENS_REGISTRY_ABI = [_fn("owner", ["bytes32"], ["address"], True),
                    _fn("resolver", ["bytes32"], ["address"], True)]
ENS_REGISTRAR_ABI = [_fn("ownerOf", ["uint256"], ["address"], True),
                     _fn("nameExpires", ["uint256"], ["uint256"], True),
                     _fn("reclaim", ["uint256", "address"]),
                     _fn("transferFrom", ["address", "address", "uint256"])]
ENS_WRAPPER_ABI = [_fn("getData", ["uint256"], ["address", "uint32", "uint64"], True),
                   _fn("names", ["bytes32"], ["bytes"], True),
                   _fn("safeTransferFrom", ["address", "address", "uint256", "uint256", "bytes"])]
ENS_RESOLVER_ABI = [_fn("addr", ["bytes32"], ["address"], True),
                    _fn("setAddr", ["bytes32", "address"])]
NFT_ABI = [_fn("ownerOf", ["uint256"], ["address"], True),
           _fn("symbol", [], ["string"], True),
           _fn("transferFrom", ["address", "address", "uint256"])]

ERC20_ABI = [
    {"name": "balanceOf", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "a", "type": "address"}], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "decimals", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "uint8"}]},
    {"name": "symbol", "type": "function", "stateMutability": "view",
     "inputs": [], "outputs": [{"name": "", "type": "string"}]},
    {"name": "transfer", "type": "function", "stateMutability": "nonpayable",
     "inputs": [{"name": "to", "type": "address"}, {"name": "v", "type": "uint256"}],
     "outputs": [{"name": "", "type": "bool"}]},
]

OP_WETH = "0x4200000000000000000000000000000000000006"   # the real WETH on OP-stack networks
MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
MULTICALL3_ZKSYNC = "0xF9cda624FBC7e059355ce98a31693d299FACd963"
MULTICALL_ABI = [{"name": "tryAggregate", "type": "function", "stateMutability": "view",
                  "inputs": [{"name": "requireSuccess", "type": "bool"},
                             {"name": "calls", "type": "tuple[]",
                              "components": [{"name": "target", "type": "address"},
                                             {"name": "callData", "type": "bytes"}]}],
                  "outputs": [{"name": "", "type": "tuple[]",
                               "components": [{"name": "success", "type": "bool"},
                                              {"name": "returnData", "type": "bytes"}]}]}]

OP_GAS_ORACLE = "0x420000000000000000000000000000000000000F"
OP_ORACLE_ABI = [
    {"name": "getL1FeeUpperBound", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "s", "type": "uint256"}], "outputs": [{"name": "", "type": "uint256"}]},
    {"name": "getOperatorFee", "type": "function", "stateMutability": "view",
     "inputs": [{"name": "g", "type": "uint256"}], "outputs": [{"name": "", "type": "uint256"}]},
]
SCROLL_GAS_ORACLE = "0x5300000000000000000000000000000000000002"
SCROLL_ORACLE_ABI = [{"name": "getL1Fee", "type": "function", "stateMutability": "view",
                      "inputs": [{"name": "d", "type": "bytes"}], "outputs": [{"name": "", "type": "uint256"}]}]

# Reserves. Priority: transfers go through on the first try, even if a bit more dust
# stays in the old wallet.
GAS_PRICE_BUMP = 1.5        # gas price is 1.5x the current one: does not get stuck if the price jumps
GAS_LIMIT_BUMP = 1.3        # gas limit is 30% above the estimate (unused gas is returned to the old wallet)
L1_FEE_BUMP = 2.0           # Ethereum posting fee: the oracle's upper bound, doubled
L1_TX_SIZE = 300            # transaction size in bytes for that fee estimate (actual ~110-180)
RESERVE_STEPS = [1, 2, 4]   # if the network still reports insufficient gas funds, the reserve grows
NONCE_WAIT = 30             # seconds to wait until the RPC sees the previous transaction
SEND_TRIES = 3              # how many times to try a transfer the network has not accepted yet
RECEIPT_TIMEOUT = 300       # seconds to wait for confirmation

TOKENLIST_DIR = os.path.join(HERE, "tokenlists")
TOKENLIST_MAX_AGE = 7 * 24 * 3600


def fmt(wei, decimals=18):
    """Amount in smallest units (wei) to normal units, without rounding to zero."""
    s = format(Decimal(int(wei)).scaleb(-int(decimals)), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def log(name, msg):
    print(f"  [{name}] {msg}")


# ------------------------------- connection -------------------------------

def connect(chain, override=None, skip=0):
    """Connects to the first working RPC of the network (skip: how many first RPCs to skip)."""
    rpcs = [override] if override else chain["rpc"][skip:]
    for rpc in rpcs:
        try:
            w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 30}))
            w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            real = w3.eth.chain_id
        except Exception as e:
            log(chain["name"], f"RPC {rpc} is not responding ({type(e).__name__})")
            continue
        if real != chain["id"]:
            log(chain["name"], f"RPC {rpc} returned another network (chain_id {real} instead of {chain['id']})")
            continue
        return w3
    log(chain["name"], "no RPC worked, skipping the network")
    return None


# ---------------------------------- gas -----------------------------------

def is_low_funds(err):
    """Whether the network error means "not enough for gas". Linea words it differently."""
    m = str(err).lower()
    return "insufficient funds" in m or "exceeds transaction sender account balance" in m


def is_revert(err):
    """The contract refused (final), as opposed to a network or RPC failure."""
    return isinstance(err, (ContractLogicError, BadFunctionCallOutput)) or "revert" in str(err).lower()


def is_low_nonce(err):
    """The node definitely rejected the transaction because of a stale nonce: nothing was sent."""
    return "nonce too low" in str(err).lower()


def gas_price(w3, chain=None):
    """Gas price in wei with a 1.5x margin. Not below the base fee of the latest block
    or the network minimum (min_gp in CHAINS). RPC-suggested tips are not trusted:
    some nodes return inflated numbers, and we pay the whole gas price."""
    gp = w3.eth.gas_price
    try:
        floor = w3.eth.get_block("latest").get("baseFeePerGas") or 0
    except Exception:
        floor = 0
    minimum = (chain or {}).get("min_gp", 1)
    return max(int(max(gp, floor) * GAS_PRICE_BUMP), minimum)


def gas_limit(estimate):
    """Exactly 21000 for a plain coin transfer, a margin on top of any other estimate."""
    return 21000 if estimate == 21000 else int(estimate * GAS_LIMIT_BUMP)


def l1_fee(w3, kind, gas=0):
    """Separate L2 fee for posting to Ethereum (+ operator fee on OP networks). Upper estimate, wei."""
    total = 0
    if kind == "opstack":
        c = w3.eth.contract(address=OP_GAS_ORACLE, abi=OP_ORACLE_ABI)
        try:
            total += c.functions.getL1FeeUpperBound(L1_TX_SIZE).call()
        except Exception:
            pass
        try:
            total += c.functions.getOperatorFee(gas).call()
        except Exception:
            pass   # older networks have no operator fee
    elif kind == "scroll":
        c = w3.eth.contract(address=SCROLL_GAS_ORACLE, abi=SCROLL_ORACLE_ABI)
        try:
            total += c.functions.getL1Fee(b"\xff" * L1_TX_SIZE).call()
        except Exception:
            pass
    return int(total * L1_FEE_BUMP)


def native_gas_limit(w3, chain, src, dst):
    """Gas limit for a native coin transfer. If estimation fails (happens with tiny balances),
    use 21000 for regular networks and a generous margin for Arbitrum/zkSync."""
    try:
        return gas_limit(w3.eth.estimate_gas({"from": src, "to": dst, "value": 1}))
    except Exception:
        return 21000 if chain["kind"] in ("", "opstack", "scroll") else 1_000_000


def tx_cost(w3, kind, gas, gp):
    """Maximum possible cost of a single transaction, wei."""
    return gas * gp + l1_fee(w3, kind, gas)


# ---------------------------- token discovery -----------------------------

def load_tokenlist(platform):
    """Known tokens of the network from CoinGecko (cached in tokenlists for 7 days).
    Returns a list of addresses, or None if the list could not be fetched."""
    if not platform:
        return None
    os.makedirs(TOKENLIST_DIR, exist_ok=True)
    path = os.path.join(TOKENLIST_DIR, f"{platform}.json")
    fresh = os.path.exists(path) and time.time() - os.path.getmtime(path) < TOKENLIST_MAX_AGE
    if not fresh:
        for wait in (10, 30, 60, 0):
            try:
                r = requests.get(f"https://tokens.coingecko.com/{platform}/all.json", timeout=30)
                if r.status_code in (403, 404):
                    break                       # no list for this network
                r.raise_for_status()
                r.json()
                with open(path, "wb") as f:
                    f.write(r.content)
                break
            except Exception:
                if wait:
                    time.sleep(wait)            # CoinGecko rate limit: wait and try again
    try:
        with open(path) as f:                   # fresh, or the old cache if updating failed
            return [t["address"] for t in json.load(f).get("tokens", [])]
    except Exception:
        return None


def blockscout_tokens(base, addr):
    """ERC-20 from Blockscout: list of (address, has_price, label), or None if it did not respond."""
    if not base:
        return None
    items = None
    for attempt in range(3):
        try:
            r = requests.get(f"{base}/api/v2/addresses/{addr}/token-balances", timeout=30)
            r.raise_for_status()
            items = r.json()
            break
        except Exception:
            time.sleep(3)
    if items is None:
        return None
    out = []
    for it in items:
        tok = it.get("token") or {}
        if tok.get("type") == "ERC-20" and int(it.get("value") or 0) > 0:
            label = f"{tok.get('symbol') or '?'} ({(tok.get('name') or '')[:40]})"
            out.append((tok["address_hash"], tok.get("exchange_rate") is not None, label))
    return out


def balances_multicall(w3, chain, tokens, owner):
    """Balances of many tokens in a few requests. Returns ({address: balance > 0}, whether all were read)."""
    mc_addr = MULTICALL3_ZKSYNC if chain["kind"] == "zksync" else MULTICALL3
    mc = w3.eth.contract(address=mc_addr, abi=MULTICALL_ABI)
    probe = w3.eth.contract(address=MULTICALL3, abi=ERC20_ABI)
    data = probe.encode_abi("balanceOf", [owner])
    found, complete = {}, True
    chunks = [tokens[i:i + 400] for i in range(0, len(tokens), 400)]
    while chunks:
        chunk = chunks.pop(0)
        res = None
        for _ in range(2):
            try:
                res = mc.functions.tryAggregate(False, [(t, data) for t in chunk]).call()
                break
            except Exception:
                time.sleep(2)
        if res is None:
            if len(chunk) > 50:                 # failed: split into smaller chunks
                half = len(chunk) // 2
                chunks[:0] = [chunk[:half], chunk[half:]]
            else:
                complete = False
            continue
        for t, (ok, ret) in zip(chunk, res):
            if ok and len(ret) == 32:
                bal = int.from_bytes(ret, "big")
                if bal > 0:
                    found[t] = bal
    return found, complete


def discover_tokens(w3, chain, owner, discovery=True):
    """Returns (token addresses to transfer, ones skipped as possible spam, warning or "")."""
    name = chain["name"]
    skip = NATIVE_AS_TOKEN.get(name, set())
    wanted = {Web3.to_checksum_address(a) for a in TOKENS.get(name, [])}
    suspicious = []
    note = ""
    if discovery and not chain["cg"] and not chain["bs"]:
        note = "no token discovery for this network: compare with DeBank and add any tokens to TOKENS"
    elif discovery:
        raw = load_tokenlist(chain["cg"])
        listed = []
        for a in raw or []:
            try:
                listed.append(Web3.to_checksum_address(a))
            except Exception:
                pass
        known = set(listed)
        found, complete = balances_multicall(w3, chain, listed, owner) if listed else ({}, True)
        wanted |= set(found)
        if chain["kind"] == "opstack":
            known.add(OP_WETH)
        bs = blockscout_tokens(chain["bs"], owner)
        problems = []
        if raw is None:
            problems.append("could not fetch the CoinGecko token list")
        elif not complete:
            problems.append("some token balances could not be read")
        if chain["bs"] and bs is None:
            problems.append("Blockscout did not respond")
        if problems and (raw is None or not complete) and not bs:
            note = ("token search INCOMPLETE (" + "; ".join(problems) + "). Some tokens may be left behind: "
                    "compare with DeBank or run again in a few minutes")
        for a, priced, label in bs or []:
            a = Web3.to_checksum_address(a)
            if a in wanted:
                continue
            if priced or a in known:
                wanted.add(a)
            else:
                suspicious.append(f"{label} {a}")
    keep = {a.lower() for a in DO_NOT_TOUCH.get(name, {})}
    wanted = [a for a in sorted(wanted) if a.lower() not in skip and a.lower() not in keep]
    return wanted, suspicious, note


# --------------------------------- prices ---------------------------------

def fetch_prices(chain, addrs):
    """USD prices from DefiLlama: ({lowercase_address: price}, native_coin_price) or (None, None)."""
    keys = [f"coingecko:{chain['gecko']}"] + [f"{chain['ll']}:{a}" for a in addrs]
    prices = {}
    for i in range(0, len(keys), 80):
        chunk = keys[i:i + 80]
        data = None
        for wait in (3, 10, 0):
            try:
                r = requests.get("https://coins.llama.fi/prices/current/" + ",".join(chunk), timeout=30)
                r.raise_for_status()
                data = r.json().get("coins", {})
                break
            except Exception:
                if wait:
                    time.sleep(wait)
        if data is None:
            return None, None
        for k, v in data.items():
            if v.get("price") is not None and (v.get("confidence") or 0) >= 0.5:
                prices[k.lower()] = float(v["price"])
    native = prices.get(f"coingecko:{chain['gecko']}")
    if native is None:
        return None, None
    tok = {k.split(":", 1)[1]: p for k, p in prices.items() if not k.startswith("coingecko:")}
    return tok, native


def usd(x):
    return f"${x:,.4f}" if x < 1 else f"${x:,.2f}"


# ---------------------------------- plan ----------------------------------

def read_token(w3, addr, owner):
    c = w3.eth.contract(address=addr, abi=ERC20_ABI)
    bal = c.functions.balanceOf(owner).call()
    try:
        sym = c.functions.symbol().call()
    except Exception:
        sym = addr[:10]
    try:
        dec = c.functions.decimals().call()
    except Exception:
        dec = 18
    return c, bal, str(sym)[:20], dec


# ---------------------------------- ENS -----------------------------------

def namehash(name):
    node = b"\0" * 32
    for label in reversed([x for x in name.lower().split(".") if x]):
        node = Web3.keccak(node + Web3.keccak(text=label))
    return node


ETH_NODE = namehash("eth")


def dns_decode(b):
    """DNS-encoded name (as stored by NameWrapper) -> plain string."""
    out, i = [], 0
    while i < len(b) and b[i]:
        n = b[i]
        out.append(bytes(b[i + 1:i + 1 + n]).decode(errors="replace"))
        i += 1 + n
    return ".".join(out)


def blockscout_ens(base, owner):
    """The old wallet's ENS NFTs from Blockscout: list of (contract, id, name), or None if it did not respond."""
    want = {ENS_BASE_REGISTRAR.lower(), ENS_NAME_WRAPPER.lower()}
    out, params = [], {"type": "ERC-721,ERC-1155"}
    for _ in range(50):
        data = None
        for attempt in range(3):
            try:
                r = requests.get(f"{base}/api/v2/addresses/{owner}/nft", params=params, timeout=30)
                r.raise_for_status()
                data = r.json()
                break
            except Exception:
                time.sleep(3)
        if data is None:
            return None
        for it in data.get("items", []):
            tok = it.get("token") or {}
            c = (tok.get("address_hash") or tok.get("address") or "").lower()
            if c in want:
                out.append((c, int(it["id"]), (it.get("metadata") or {}).get("name")))
        nxt = data.get("next_page_params")
        if not nxt:
            return out
        params = {"type": "ERC-721,ERC-1155", **nxt}
    return out


def ens_label_name(token_id):
    """Label of an unwrapped name by its id (from the ENS metadata service). None on failure."""
    try:
        r = requests.get(f"https://metadata.ens.domains/mainnet/{ENS_BASE_REGISTRAR}/{token_id}", timeout=20)
        n = r.json().get("name") if r.ok else None
        return n if n and n.endswith(".eth") else None
    except Exception:
        return None


def scan_ens(w3, chain, src, dst, gp, discovery=True, hold=None):
    """Plan for ENS names (Ethereum only). Returns (names, notes, search_note)."""
    hold = [] if hold is None else hold     # reasons why the native coin must not be taken
    if chain["name"] != "Ethereum":
        return [], [], ""
    reg = w3.eth.contract(address=ENS_BASE_REGISTRAR, abi=ENS_REGISTRAR_ABI)
    wrap = w3.eth.contract(address=ENS_NAME_WRAPPER, abi=ENS_WRAPPER_ABI)
    registry = w3.eth.contract(address=ENS_REGISTRY, abi=ENS_REGISTRY_ABI)
    note = ""
    cand = {}   # (contract, id) -> name
    if discovery:
        found = blockscout_ens(chain["bs"], src)
        if found is None:
            hold.append("ENS search incomplete")
            note = ("ENS search INCOMPLETE: Blockscout did not respond, only names from ENS_NAMES were checked. "
                    "Compare with app.ens.domains")
        for c, i, n in found or []:
            cand[(c, i)] = n
    for n in ENS_NAMES:
        n = n.lower().strip()
        parts = n.split(".")
        if len(parts) == 2 and parts[1] == "eth":
            cand.setdefault((ENS_BASE_REGISTRAR.lower(), int.from_bytes(Web3.keccak(text=parts[0]), "big")), n)
            cand.setdefault((ENS_NAME_WRAPPER.lower(), int.from_bytes(namehash(n), "big")), n)

    names, notes, now = [], [], time.time()
    for (c, tid), nm in cand.items():
        try:
            if c == ENS_BASE_REGISTRAR.lower():
                exp = reg.functions.nameExpires(tid).call()
                if exp == 0:
                    continue
                if exp < now:
                    notes.append(f"{nm or 'ENS #' + str(tid)[:8]}: expired, skipping")
                    continue
                if reg.functions.ownerOf(tid).call() != src:
                    continue
                node = Web3.keccak(ETH_NODE + tid.to_bytes(32, "big"))
                nm = nm or ens_label_name(tid) or f"ENS #{str(tid)[:8]}…"
            else:
                owner, fuses, exp = wrap.functions.getData(tid).call()
                if owner != src:
                    continue
                node = tid.to_bytes(32, "big")
                nm = dns_decode(wrap.functions.names(node).call()) or nm or f"ENS #{str(tid)[:8]}…"
                if fuses & ENS_CANNOT_TRANSFER:
                    notes.append(f"{nm}: transfer is blocked (CANNOT_TRANSFER fuse), skipping")
                    continue
                exp = exp - 90 * 24 * 3600   # NameWrapper adds a 90-day grace period
            steps = []
            resolver = registry.functions.resolver(node).call()
            if int(resolver, 16):
                res = w3.eth.contract(address=resolver, abi=ENS_RESOLVER_ABI)
                try:
                    if res.functions.addr(node).call() == src:
                        steps.append(("ETH address of the name -> new wallet", res.functions.setAddr(node, dst)))
                except Exception as e:
                    if not is_revert(e):
                        raise          # RPC failure: otherwise the name would keep the old address
            if c == ENS_BASE_REGISTRAR.lower():
                if registry.functions.owner(node).call() != dst:
                    steps.append(("control -> new wallet", reg.functions.reclaim(tid, dst)))
                steps.append(("ownership -> new wallet", reg.functions.transferFrom(src, dst, tid)))
            else:
                steps.append(("name -> new wallet", wrap.functions.safeTransferFrom(src, dst, tid, 1, b"")))
            ok_steps, cost = [], 0
            for label, fn in steps:
                try:
                    gas = gas_limit(fn.estimate_gas({"from": src}))
                except Exception as e:
                    if label.startswith("ETH address") and is_revert(e):
                        notes.append(f"{nm}: the ETH address of the name cannot be changed ({type(e).__name__}), "
                                     f"change it at app.ens.domains from the new wallet")
                        continue
                    raise
                ok_steps.append((label, fn))
                cost += tx_cost(w3, chain["kind"], gas, gp)
            names.append({"name": nm, "label": f"ENS {nm} (valid until {time.strftime('%Y-%m-%d', time.gmtime(exp))})",
                          "short": f"ENS {nm}", "steps": ok_steps, "cost": cost})
        except Exception as e:
            if not is_revert(e):
                hold.append(f"could not read ENS {nm or str(tid)[:8]}")
            notes.append(f"{nm or 'ENS #' + str(tid)[:8]}: could not prepare ({type(e).__name__}: {str(e)[:80]})")
    return names, notes, note


def scan_nfts(w3, chain, src, dst, gp, hold=None):
    """NFTs from the NFTS list that are currently in the old wallet. Returns (plan, notes)."""
    items, notes = [], []
    hold = [] if hold is None else hold
    for addr, tid in NFTS.get(chain["name"], []):
        title = f"NFT {addr[:10]}… #{tid}"
        try:
            c = w3.eth.contract(address=Web3.to_checksum_address(addr), abi=NFT_ABI)
            try:
                title = f"NFT {c.functions.symbol().call()[:20]} #{tid}"
            except Exception:
                pass
            try:
                owner = c.functions.ownerOf(tid).call()
            except Exception as e:
                if not is_revert(e):
                    raise
                continue          # no such NFT (burned)
            if owner != src:
                continue          # the NFT is not in this wallet
            fn = c.functions.transferFrom(src, dst, tid)
            gas = gas_limit(fn.estimate_gas({"from": src}))
            items.append({"name": title, "label": title, "short": title,
                          "steps": [("-> new wallet", fn)], "cost": tx_cost(w3, chain["kind"], gas, gp)})
        except Exception as e:
            if is_revert(e):
                notes.append(f"{title}: transfer simulation failed ({type(e).__name__}), possibly soulbound")
            else:
                hold.append(f"could not read {title}")
                notes.append(f"{title}: could not read ({type(e).__name__})")
    return items, notes


def scan_chain(w3, chain, src, dst, discovery=True):
    """Builds the plan for one network without sending anything. All amounts are in wei / smallest units."""
    name, kind, coin = chain["name"], chain["kind"], chain["coin"]
    plan = {"tokens": [], "native": 0, "native_fee": 0, "token_fees": 0, "balance": 0,
            "warn": "", "skipped": [], "suspicious": [], "discovery_note": "", "cheap": [],
            "native_price": None, "ens": [], "ens_fees": 0, "hold": []}
    gp = gas_price(w3, chain)

    addrs, plan["suspicious"], plan["discovery_note"] = discover_tokens(w3, chain, src, discovery)
    if "INCOMPLETE" in plan["discovery_note"]:
        plan["hold"].append("token search incomplete")
    for addr in addrs:
        try:
            c, bal, sym, dec = read_token(w3, addr, src)
        except Exception as e:
            if not is_revert(e):
                plan["hold"].append(f"could not read token {addr}")
            plan["skipped"].append(f"{addr}: could not read ({type(e).__name__})")
            continue
        if bal == 0:
            continue
        try:
            gas = gas_limit(c.functions.transfer(dst, bal).estimate_gas({"from": src}))
        except Exception as e:
            if not is_revert(e):
                plan["hold"].append(f"could not check the transfer of {sym}")
            plan["skipped"].append(f"{sym} {fmt(bal, dec)}: transfer simulation failed ({type(e).__name__})")
            continue
        cost = tx_cost(w3, kind, gas, gp)
        plan["tokens"].append({"address": addr, "symbol": sym, "balance": bal, "decimals": dec,
                               "cost": cost, "usd": None})

    # Rule: a token is transferred only if it is worth more than the gas for its transfer.
    # Unknown price -> leave it. Tokens from the manual TOKENS list are always transferred.
    forced = {a.lower() for a in TOKENS.get(name, [])}
    tok_prices, native_price = fetch_prices(chain, [t["address"] for t in plan["tokens"]])
    plan["native_price"] = native_price
    if plan["tokens"]:
        if native_price is None:
            note = ("token search INCOMPLETE: prices are unavailable, so the 'leave if cheaper than gas' rule "
                    "was not applied (all tokens are in the plan). Better run again in a few minutes")
            plan["discovery_note"] = (plan["discovery_note"] + "; " if plan["discovery_note"] else "") + note
        else:
            keep = []
            for t in plan["tokens"]:
                gas_usd = t["cost"] / 1e18 * native_price
                price = tok_prices.get(t["address"].lower())
                amount = f"{fmt(t['balance'], t['decimals'])} {t['symbol']}"
                if price is not None:
                    t["usd"] = t["balance"] / 10 ** t["decimals"] * price
                if t["address"].lower() in forced:
                    keep.append(t)
                elif price is None:
                    plan["cheap"].append(f"{amount}: price unknown (gas ~{usd(gas_usd)})")
                elif t["usd"] <= gas_usd:
                    plan["cheap"].append(f"{amount} ≈ {usd(t['usd'])}: not worth more than gas ~{usd(gas_usd)}")
                else:
                    keep.append(t)
            plan["tokens"] = keep
    plan["token_fees"] = sum(t["cost"] for t in plan["tokens"])

    try:
        plan["ens"], ens_notes, ens_note = scan_ens(w3, chain, src, dst, gp, discovery, plan["hold"])
    except Exception as e:     # an ENS failure must not stop the rest
        plan["ens"], ens_notes = [], []
        plan["hold"].append("ENS search incomplete")
        ens_note = f"ENS search INCOMPLETE: error ({type(e).__name__}: {str(e)[:80]}). Compare with app.ens.domains"
    plan["skipped"] += [f"ENS {n}" for n in ens_notes]
    if ens_note:
        plan["discovery_note"] = (plan["discovery_note"] + "; " if plan["discovery_note"] else "") + ens_note
    nfts, nft_notes = scan_nfts(w3, chain, src, dst, gp, plan["hold"])
    plan["ens"] += nfts
    plan["skipped"] += nft_notes
    plan["ens_fees"] = sum(e["cost"] for e in plan["ens"])
    fees = plan["token_fees"] + plan["ens_fees"]

    bal = w3.eth.get_balance(src)
    plan["balance"] = bal
    if bal == 0:
        if plan["tokens"] or plan["ens"]:
            plan["warn"] = f"there are tokens/ENS but 0 {coin} for gas: send a little {coin} to the old wallet"
        return plan
    native_gas = native_gas_limit(w3, chain, src, dst)
    plan["native_fee"] = tx_cost(w3, kind, native_gas, gp)
    plan["native"] = max(bal - fees - plan["native_fee"], 0)
    if (plan["tokens"] or plan["ens"]) and bal < fees:
        plan["warn"] = (f"not enough {coin} for token/ENS gas: need about "
                        f"{fmt(fees)} {coin}, have {fmt(bal)} {coin}")
    return plan


# ------------------------------- transfers --------------------------------

LAST_NONCE = {}   # (network, wallet) -> nonce of our last sent transaction


def next_nonce(w3, chain, src):
    """Nonce from the network ("pending"). A public RPC is several nodes, and one may not see our
    previous transaction yet: wait until the number grows instead of sending with a stale one."""
    last = LAST_NONCE.get((chain["id"], src), -1)
    for _ in range(NONCE_WAIT):
        n = w3.eth.get_transaction_count(src, "pending")
        if n > last:
            return n
        time.sleep(1)
    raise RuntimeError("RPC is lagging: it does not see the previous transaction yet")


def send(w3, acct, tx):
    """Signs, sends and waits for confirmation. Returns (hash, status).
    status: "ok" | "failed" (failed on-chain) | "pending" (confirmation not received in time).
    An exception means that the network did not accept the transaction."""
    signed = acct.sign_transaction(tx)
    h = signed.hash
    try:
        w3.eth.send_raw_transaction(signed.raw_transaction)
    except Exception as e:
        m = str(e).lower()
        code = getattr(getattr(e, "response", None), "status_code", 0) or 0
        rejected = is_low_funds(e) or is_low_nonce(e) or is_revert(e) or 400 <= code < 500
        if "already known" not in m:
            try:
                w3.eth.get_transaction(h)      # the response may be lost although the transaction was sent
            except Exception:
                if rejected or not isinstance(e, (requests.exceptions.RequestException, OSError)):
                    raise e from None          # the network's own answer, not "transaction not found"
                LAST_NONCE[(tx["chainId"], acct.address)] = tx["nonce"]
                return h.to_0x_hex(), "pending"   # unknown whether it was sent: do not repeat
    LAST_NONCE[(tx["chainId"], acct.address)] = tx["nonce"]
    try:
        rcpt = w3.eth.wait_for_transaction_receipt(h, timeout=RECEIPT_TIMEOUT)
    except Exception:                          # timeout or RPC failure: the transaction is already sent
        return h.to_0x_hex(), "pending"
    return h.to_0x_hex(), "ok" if rcpt.status == 1 else "failed"


def link(chain, h):
    return (chain["tx"] + h) if chain["tx"] else h


def has_stuck_tx(w3, src):
    return w3.eth.get_transaction_count(src, "pending") > w3.eth.get_transaction_count(src, "latest")


def send_call(w3, chain, acct, fn, label):
    """Sends one contract call with a gas check. Returns (status, text, stop_network).
    If the network did not accept it (RPC failure, stale nonce), retries up to SEND_TRIES times."""
    src, coin = acct.address, chain["coin"]
    for attempt in range(SEND_TRIES):
        broadcast = False
        try:
            gp = gas_price(w3, chain)
            gas = gas_limit(fn.estimate_gas({"from": src}))
            need = tx_cost(w3, chain["kind"], gas, gp)
            have = w3.eth.get_balance(src)
            if have < need:
                msg = f"{label}: not enough {coin} for gas (need {fmt(need)} {coin}, have {fmt(have)} {coin})"
                log(chain["name"], msg + ", stopping this network")
                return "NOT ENOUGH GAS", msg, True
            tx = fn.build_transaction({"from": src, "chainId": chain["id"], "gas": gas, "gasPrice": gp,
                                       "nonce": next_nonce(w3, chain, src)})
            broadcast = True
            h, status = send(w3, acct, tx)
            break
        except Exception as e:
            again = not is_revert(e) and (not broadcast or is_low_nonce(e))
            if again and attempt < SEND_TRIES - 1:
                log(chain["name"], f"{label}: not accepted ({str(e)[:120]}), trying again")
                time.sleep(3)
                continue
            log(chain["name"], f"{label}: not sent ({str(e)[:200]})")
            return "NOT SENT", f"{label} ({str(e)[:80]})", False
    if status == "pending":
        log(chain["name"], f"{label}: sent, but not confirmed within {RECEIPT_TIMEOUT} s. "
                           f"Check: {link(chain, h)}. Stopping this network.")
        return "UNCONFIRMED", f"{label}  {link(chain, h)}", True
    st = "OK" if status == "ok" else "FAILED"
    log(chain["name"], f"{label}: {st if st == 'OK' else 'FAILED on-chain'}  {link(chain, h)}")
    return st, f"{label}  {link(chain, h)}", False


def execute_ens(w3, chain, acct, plan, results):
    """Transfers ENS names and NFTs. Returns False if the network must be stopped."""
    for e in plan.get("ens", []):
        for label, fn in e["steps"]:
            st, text, stop = send_call(w3, chain, acct, fn, f"{e['short']}: {label}")
            results.append((st, text))
            if stop:
                return False
            if st != "OK" and not label.startswith("ETH address"):
                break        # the next steps for this name make no sense without this one
    return True


def execute_chain(w3, chain, acct, dst, plan, force_native=False):
    """Executes the plan of one network. Returns a list of result rows for the summary."""
    name, kind, coin = chain["name"], chain["kind"], chain["coin"]
    src = acct.address
    results = []

    if has_stuck_tx(w3, src):
        msg = "this wallet has an unconfirmed transaction, network skipped (check the explorer)"
        log(name, msg)
        return [("SKIPPED", msg)]

    for t in plan["tokens"]:
        c = w3.eth.contract(address=t["address"], abi=ERC20_ABI)
        bal = c.functions.balanceOf(src).call()
        if bal == 0:
            continue
        amount = f"{fmt(bal, t['decimals'])} {t['symbol']}"
        st, text, stop = send_call(w3, chain, acct, c.functions.transfer(dst, bal), amount)
        results.append((st, text))
        if stop:
            return results

    if not execute_ens(w3, chain, acct, plan, results):
        return results

    # Something was not transferred or may have been missed: keep the coin, it is gas for the next run.
    reasons = list(plan.get("hold", [])) + [t for st, t in results if st != "OK"]
    if reasons and not force_native:
        msg = f"keeping {coin} as gas for the next run. Reason: " + "; ".join(reasons)[:200]
        log(name, msg)
        results.append(("COIN KEPT", msg))
        return results

    low_nonce_left = SEND_TRIES
    i = 0
    while i < len(RESERVE_STEPS):
        step = RESERVE_STEPS[i]
        bal = w3.eth.get_balance(src)
        gp = gas_price(w3, chain)
        gas = native_gas_limit(w3, chain, src, dst)
        fee = int(tx_cost(w3, kind, gas, gp) * step)
        amount = bal - fee
        if amount <= 0:
            if bal > 0:
                log(name, f"{coin}: {fmt(bal)} {coin} is less than gas, stays in the old wallet")
            return results
        try:
            tx = {"from": src, "to": dst, "value": amount, "gas": gas, "gasPrice": gp,
                  "chainId": chain["id"], "nonce": next_nonce(w3, chain, src)}
            h, status = send(w3, acct, tx)
        except Exception as e:
            if is_low_funds(e) and i < len(RESERVE_STEPS) - 1:
                log(name, f"{coin}: the network reports insufficient gas funds, trying a larger reserve")
                i += 1
                continue
            if is_low_nonce(e) and low_nonce_left > 1:
                low_nonce_left -= 1
                log(name, f"{coin}: the RPC returned a stale nonce, trying again")
                time.sleep(3)
                continue
            log(name, f"{coin}: not sent ({str(e)[:200]})")
            results.append(("NOT SENT", f"{fmt(amount)} {coin} ({str(e)[:80]})"))
            return results
        label = {"ok": "OK", "failed": "FAILED", "pending": "UNCONFIRMED"}[status]
        log(name, f"{fmt(amount)} {coin}: {label}  {link(chain, h)}")
        results.append((label, f"{fmt(amount)} {coin}  {link(chain, h)}"))
        return results
    return results


# --------------------------------- output ---------------------------------

def print_plan(plans, dst):
    print("\n================ PLAN ================")
    for chain, w3, p in plans:
        coin = chain["coin"]
        print(f"\n{chain['name']}:")
        for t in p["tokens"]:
            val = f"  ≈ {usd(t['usd'])}" if t.get("usd") is not None else ""
            print(f"   token {t['symbol']}: {fmt(t['balance'], t['decimals'])} {t['symbol']}{val}")
        for e in p.get("ens", []):
            print(f"   {e['label']}: " + "; ".join(l for l, _ in e["steps"]))
        if p["native"] > 0:
            val = f" ≈ {usd(p['native'] / 1e18 * p['native_price'])}" if p.get("native_price") else ""
            print(f"   {coin}: about {fmt(p['native'])} {coin}{val}  "
                  f"(gas with margin: coin {fmt(p['native_fee'])} {coin}, "
                  f"tokens {fmt(p['token_fees'])} {coin}"
                  + (f", ENS/NFT {fmt(p['ens_fees'])} {coin}" if p.get("ens") else "") + ")")
        elif p["balance"] > 0:
            print(f"   {coin}: {fmt(p['balance'])} {coin} is less than gas, stays in the old wallet")
        for s in p["cheap"]:
            print(f"   leaving (not worth the gas): {s}")
        for s in p["skipped"]:
            print(f"   skipped: {s}")
        for a in p["suspicious"]:
            print(f"   skipped, looks like spam: {a}")
        if p["warn"]:
            print(f"   WARNING: {p['warn']}")
        if p.get("hold"):
            print(f"   WARNING: {coin} will be kept for gas this time ({'; '.join(p['hold'])[:200]})")
        if p["discovery_note"]:
            print(f"   {'WARNING' if 'INCOMPLETE' in p['discovery_note'] else 'Note'}: {p['discovery_note']}")
    if any(p["suspicious"] for _, _, p in plans):
        print("\nTokens that look like spam are not transferred. If one of them is really yours,"
              "\nadd its address to TOKENS at the top of the script.")
    if any(e["short"].startswith("ENS") for _, _, p in plans for e in p.get("ens", [])):
        print("\nENS: after the transfer, go to app.ens.domains from the NEW wallet and, if you want,"
              "\nset the name as primary. The script does not do that.")
    print("\nNative coin amounts are approximate: the exact amount is computed at transfer time.")
    print(f"Everything will be sent to {dst}")


def scan_all(chains, src, dst, overrides, discovery):
    plans = []
    for chain in chains:
        override = overrides.get(chain["name"])
        plan = None
        for skip in range(1 if override else len(chain["rpc"])):
            w3 = connect(chain, override, skip)
            if not w3:
                break
            try:
                plan = scan_chain(w3, chain, src, dst, discovery)
                break
            except Exception as e:
                log(chain["name"], f"could not build the plan ({type(e).__name__}: {str(e)[:120]})")
        if plan is None:
            log(chain["name"], "skipping the network")
            continue
        n = len(plan["tokens"])
        log(chain["name"], f"{fmt(plan['balance'])} {chain['coin']}, tokens: {n}"
                           + (f", ENS/NFT: {len(plan['ens'])}" if plan["ens"] else ""))
        if "INCOMPLETE" in plan["discovery_note"]:
            log(chain["name"], "WARNING: " + plan["discovery_note"])
        if (plan["tokens"] or plan["ens"] or plan["balance"] > 0 or plan["skipped"] or plan["suspicious"] or plan["cheap"]
                or plan["discovery_note"]):
            plans.append((chain, w3, plan))
    return plans


def ask_address(prompt):
    raw = input(prompt).strip()
    if not Web3.is_address(raw):
        print("This does not look like a wallet address.")
        sys.exit(1)
    return Web3.to_checksum_address(raw)


def parse_args():
    ap = argparse.ArgumentParser(description="Move everything from an old EVM wallet to a new one")
    ap.add_argument("--check", metavar="ADDRESS", help="only show the plan for this address, no key, no transfers")
    ap.add_argument("--to", metavar="ADDRESS", help="new wallet address for --check")
    ap.add_argument("--only", help="only these networks, comma-separated, e.g. Base,OP")
    ap.add_argument("--rpc", action="append", default=[], metavar="NETWORK=URL",
                    help="custom RPC for a network, e.g. Base=http://127.0.0.1:8545")
    ap.add_argument("--no-discovery", action="store_true", help="do not search for tokens automatically")
    ap.add_argument("--force-native", action="store_true",
                    help="take the native coin even if something was not transferred (no gas left for a retry)")
    return ap.parse_args()


def select_chains(args):
    chains = CHAINS
    if args.only:
        want = {s.strip().lower() for s in args.only.split(",")}
        chains = [c for c in CHAINS if c["name"].lower() in want]
        if not chains:
            print("No network from --only was found. Available: " + ", ".join(c["name"] for c in CHAINS))
            sys.exit(1)
    overrides = {}
    for item in args.rpc:
        n, _, url = item.partition("=")
        match = [c["name"] for c in CHAINS if c["name"].lower() == n.strip().lower()]
        if not match or not url:
            print(f"Cannot parse --rpc {item}")
            sys.exit(1)
        overrides[match[0]] = url.strip()
    return chains, overrides


def main():
    args = parse_args()
    chains, overrides = select_chains(args)
    discovery = not args.no_discovery

    if args.check:
        if not Web3.is_address(args.check):
            print("--check: this does not look like an address.")
            sys.exit(1)
        src = Web3.to_checksum_address(args.check)
        dst = Web3.to_checksum_address(args.to) if args.to and Web3.is_address(args.to) else src
        print(f"Check without a key. From: {src}\nTo: {dst}\n\nReading balances...\n")
        plans = scan_all(chains, src, dst, overrides, discovery)
        if plans:
            print_plan(plans, dst)
        else:
            print("\nNothing to transfer.")
        print("\nThis was only a check, nothing was sent.")
        return

    print("Moving everything from the old wallet to the new one\n")
    key = getpass.getpass("Private key of the OLD wallet (hidden): ").strip()
    try:
        acct = Account.from_key(key)
    except Exception:
        print("This does not look like a private key.")
        sys.exit(1)
    del key
    print(f"Old wallet: {acct.address}  (check that it is the right one)")
    dst = ask_address("NEW wallet address: ")
    if ask_address("NEW wallet address again (typed or pasted): ") != dst:
        print("The addresses do not match. Check that malware has not replaced the address in your clipboard.")
        sys.exit(1)
    if dst == acct.address:
        print("The new address is the same as the old one.")
        sys.exit(1)
    print(f"\nFrom: {acct.address}\nTo:   {dst}  (starts with {dst[:6]}, ends with {dst[-4:]})\n\nReading balances...\n")

    plans = scan_all(chains, acct.address, dst, overrides, discovery)
    if not plans:
        print("\nNothing to transfer.")
        return
    print_plan(plans, dst)
    incomplete = [c["name"] for c, _, p in plans if "INCOMPLETE" in p["discovery_note"]]
    if incomplete:
        print(f"\nWARNING: token/ENS search is incomplete on {', '.join(incomplete)}. Better not to type YES,"
              f"\nbut to run the script again in a few minutes (or add tokens to TOKENS manually).")

    if input("\nType YES to proceed: ").strip() != "YES":
        print("Cancelled, nothing was sent.")
        return

    print()
    summary = []
    for chain, w3, p in plans:
        if not p["tokens"] and not p["ens"] and p["native"] == 0:
            continue
        if p["warn"] and p["native"] == 0:
            log(chain["name"], f"skipping: no {chain['coin']} for gas")
            summary.append((chain["name"], [("SKIPPED", f"no {chain['coin']} for gas")]))
            continue
        try:
            res = execute_chain(w3, chain, acct, dst, p, args.force_native)
        except Exception as e:
            log(chain["name"], f"error ({type(e).__name__}: {str(e)[:200]})")
            res = [("FAILED", type(e).__name__)]
        summary.append((chain["name"], res))
        time.sleep(1)

    print("\n================ SUMMARY ================")
    for name, res in summary:
        for status, text in res or [("-", "nothing was sent")]:
            print(f"  {name:12} {status:20} {text}")
    print("\nDone. Check the new wallet in DeBank. If something is not OK, run the script again:"
          "\nit will transfer only what is left.")


if __name__ == "__main__":
    main()
