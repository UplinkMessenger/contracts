# Batch registration for premium usernames

[UplinkBatchRegistrar](../src/UplinkBatchRegistrar.sol) is an optional checkout helper for the
[existing collection](../src/UplinkCollectiblesMainnet.sol) on Monad mainnet, chain ID 143.
The [deployment receipt and runtime hashes](../deployments/username-batch-mainnet.json) identify the companion. Use the [rollout and migration plan](USERNAME_MIGRATION.md)
before enabling it. Never appoint the helper as the directory registrar. Existing holdings, listings,
bindings and upgrade rights stay in the original contracts.

| Contract | ABI | Address |
| --- | --- | --- |
| UplinkCollectiblesMainnet | [Collection ABI](../abi/UplinkCollectiblesMainnet.json) | `0x914c2cc6966be297b95217a4eac0799e6896afbf` |
| UplinkBatchRegistrar | [Helper ABI](../abi/UplinkBatchRegistrar.json) | `0x3706ba2996fb2e59e2c2c86136d9a6d2d3a525e1` |

The sole constructor argument is the existing collection. Verify `collection()`, the original
directory `0xc7d1a734ebe3dfffa1327dcfaa1df4558a13d8ea`, chain, signer, treasury, code and price
independently. Keep helper selection in trusted client and issuer configuration. The marketplace
should request a native review through the SDK. It never receives signing keys or arbitrary transaction access.

## One checkout

1. Check availability and resolve every recipient to a verified Monad wallet. Require the person
   to review the exact final addresses, payer, network, name list, gift destinations, total and fees.
   A self-registration uses the payer as recipient. Keep on-chain free-name upgrades in the existing
   single-name flow. Never send a token or a plain payment directly to the helper.
2. For each eligible spelling, the issuer checks the normal reservation, eligibility, deadline,
   current nonce and quotas. The issuer signs **two** messages per name using the collection's current
   signer. This requires no extra payer signature. The first is the existing collection
   [mint or holder-mint voucher](../COLLECTIBLES.md) with helper as buyer, currency zero and price
   `1000000000000000000` wei. A zero `holder` selects public mint. A nonzero `bytes16` holder selects
   the account-bound path. Public mint still respects the original priority window.
3. The second signature covers `Delivery(bytes32 checkout,address payer,address recipient)`.
   Use EIP-712 domain name `Uplink Batch Registrar`, version `1`, chain ID `143`, and the helper as
   verifying contract. The checkout is the full digest from the collection's `mintDigest` or
   `holderMintDigest`. It already commits to the name, route, buyer, price, nonce and deadline.
   Compare with `deliveryDigest(checkout,payer,recipient)`. Keep the payer and recipient fixed when
   retrying. A signed authorization may survive cancellation until expiry or confirmed nonce invalidation.
4. Simulate the exact call from the payer, then ask for one wallet confirmation per transaction.
   The only checkout entry point is `register((bytes32,bytes16,address,uint64,bytes,bytes)[])`
   (selector `0x60e9c5d4`). Tuple fields are `nameKey, holder, recipient, deadline, voucher, delivery`.
   Deadlines are exclusive Unix seconds. Signature fields support up to 1,024 bytes each.
   Send exactly one MON per submitted row, including gifts. The helper accepts 1–50 rows.
   Honor smaller app, relay and wallet limits. Linking and selecting a displayed alias remain separate.

## Gas and refunds

Each row runs in a separate call with 450,000 gas for minting and safe delivery. The gas remaining
**after** initial validation must cover `100000 + 465000 × rows`. This excludes intrinsic gas, calldata
and entry validation. Use `eth_estimateGas` for the actual calldata and a bounded margin. Split the
batch and review each chunk again if the gas ceiling would be exceeded. [Monad charges the gas limit](https://docs.monad.xyz/developer-essentials/gas-pricing).
Skipped names still cost network gas.
The [read-only gas rehearsal](BATCH_GAS.md) covers 1, 2, 3 and 50 rows on Monad.

A rejected voucher, unavailable name, failed delivery or exhausted per-item gas budget reverses that
row, including its mint payment. The helper refunds one MON per skipped row to the payer in the same
transaction. A payer contract must accept a native transfer with the helper's 50,000 gas allowance.
A rejected refund, invalid batch size, wrong value, disabled collection or insufficient batch gas
reverts the whole transaction. There is no deferred refund balance or owner withdrawal.

## Reading the receipt

Require a successful finalized transaction at the pinned helper. Read one event per zero-based input
index and a single settlement. Filter by emitting address and match every field to the approved request.

| Event | Meaning |
| --- | --- |
| `Registered(bytes32 indexed nameKey,address indexed payer,address indexed recipient,uint256 index)` | The collection minted to the helper and the helper delivered to the recipient. A different payer and recipient indicate a gift. |
| `Skipped(bytes32 indexed nameKey,address indexed payer,address indexed recipient,uint256 index)` | No mint or payment for that row. Refresh eligibility before offering another attempt. |
| `BatchSettled(address indexed payer,uint256 minted,uint256 refunded)` | The count of successful rows and the native refund in wei. Check `refunded == (rows - minted) × 10^18`. |

A successful transaction can skip every row. The collection's `Minted` event records the helper as
buyer. Verify both ERC-721 transfers (zero to helper and helper to recipient) and follow subsequent
transfers for current ownership. Do not double-count the intermediate transfer as a sale or gift.
A fresh delivery normally ends at epoch and listing revision 2 with no account binding. No change
to the collection's existing 3% sale settlement is required.

## Reproduce locally

With the repository's [pinned dependencies](../README.md#running-the-tests), Foundry and solc already
installed, run these offline from the contracts repository. Use `--write` instead of `--check` only
to intentionally regenerate the checked-in ABI arrays. The tests use an isolated EVM and synthetic wallets.

```sh
python3 -B tool/username_abis.py --check
forge test --offline --match-path test/UplinkBatchRegistrar.t.sol
```
