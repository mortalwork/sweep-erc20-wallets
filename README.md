# sweep-erc20-wallets

A Python script that moves everything from an old (for example, compromised) EVM wallet to a new one
across 18 networks: ERC-20 tokens, ENS names, NFTs from your list, and the native coin of each network
(last, because it pays for gas).

> **Use it only with your own wallets and at your own risk.** Blockchain transfers are irreversible.
> Read the code before entering a key. Run `--check` first, then a trial transfer on one cheap network.

## Networks

Ethereum, Base, Arbitrum, OP, BNB Chain, opBNB, Linea, zkSync Era, Polygon, Avalanche, Gnosis, Mode, Zora,
Scroll, Taiko, Celo, Katana, Robinhood.

## Installation

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Usage

Plan without a key, sends nothing:

```
.venv/bin/python sweep_wallet.py --check 0xOLD --to 0xNEW
```

Real run (key via getpass, new address twice, plan, then `YES`):

```
.venv/bin/python sweep_wallet.py
```

| Flag | What it does |
|---|---|
| `--only Base,OP` | only these networks |
| `--rpc Base=https://...` | custom RPC for a network |
| `--no-discovery` | do not search for tokens automatically |
| `--force-native` | take the native coin even if something was not transferred |

## Settings at the top of the script

- `TOKENS`: tokens that are always transferred.
- `DO_NOT_TOUCH`: tokens that are never transferred (for example, aTokens of Aave deposits).
- `ENS_NAMES`: ENS names that are always checked (others are found via Blockscout).
- `NFTS`: NFTs (ERC-721) to transfer.

## How it behaves

- The key is entered only in the terminal, is not written to files and is not printed. Signing is local.
- Tokens that are not worth the gas, have an unknown price or look like spam are left in place. If the DefiLlama
  price service does not respond, the price rule is turned off and all found tokens are included in the plan
  (the script warns about it before `YES`).
- If something was not transferred or the search is incomplete, the native coin is kept as gas for the next run.
- If the token search is incomplete, the script warns about it before `YES`.
- Gas price and limit include a margin, so a little of the native coin may stay in the old wallet.

## Limitations

- zkSync Era was not tested on a local fork (`anvil-zksync` did not work).
- The L2 fee for posting to Ethereum is not charged on local forks; it was only checked by calculation.
- There is no token discovery on Taiko: add tokens to `TOKENS`.
- Protocol positions, soulbound tokens and airdrop points are not transferred.
- The address is visible to third-party services: public RPCs, Blockscout.

## Tests

[Anvil](https://getfoundry.sh) is required at `tools/anvil`. The tests spend no real money.

```
.venv/bin/python tests/fork_test.py --old 0xADDRESS --only Base
.venv/bin/python tests/e2e_prompt_test.py
.venv/bin/python tests/empty_wallet_test.py
```

## License

[MIT](LICENSE)
