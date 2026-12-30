# Stardust recurring inventory on Monad

The [deployment record](../deployments/stardust-replacement-mainnet.json) identifies the Safe actions, replacement bridge, reserve and child sale on chain 143. They use the same 18-decimal SDUST token, 1 billion supply cap, native USDC and permanent treasury. See the [separate design for review](STARDUST_TEN_BILLION_REVIEW.md) for any future supply migration.

## State at block 135379908

Two public nodes agreed on the deployed code. The existing pilot had 50,000 SDUST available. The Safe proposed the new minter at nonce 11 and canceled the superseded 650,000 daily increase at nonce 12. The existing 500,000 daily bridge remains active until acceptance. The new sale was deployed paused and empty. Neither the timer nor an app update activates inventory.

## January handoff

1. Recheck chain ID, Safe threshold and members, guardian, signer, token snapshot, balances and runtime hashes using two providers at a common finalized height. Verify the exact proposed bridge and the token's pendingMinterAt. The earliest acceptance is 2027-01-06 18:34:21 UTC. The acceptance window lasts 30 days. Anyone may call acceptMinter() on the token during that window. Check whether it has already been accepted before sending. If any term differs, stop and reconcile.
2. Before the switch, stop issuing old vouchers and drain or expire pending transactions. Preserve pending rewards. Watch through the last reconciled finalized block and freeze writes. Keep a private backup of the ledger and settings. Never reuse an old signature with the new bridge or reset a watcher. Reconcile any unsold pilot stock separately with the Safe. Close the pilot or verify it has sold out before opening the larger sale.
3. Verify the replacement is the active minter and the old authority has ended. Stage the ledger change offline with the relay tool `dart run tool/stardust_bridge_rotation.dart SOURCE NEW_DIRECTORY LAST_RECONCILED_BLOCK`. Verify hashes, wallet links, reward counts, outstanding liabilities, historical voucher IDs, pilot receipt, cutover block and audit record. Preserve original token, snapshot and first mainnet block. Install only reviewed files while stopped, switch GHOST_STARDUST_V2_BRIDGE and GHOST_STARDUST_MAX_PER_CLAIM to the replacement and 500000, and remove the old pilot options. Start the upgraded relay with inventory disabled. Verify reward processing and watcher continuity first. A failed rotation requires reconciliation, never a reset or a silent switch back to the old bridge.
4. Review a fresh two-of-three Safe call to the reserve for `approveMonth(202701, 10000000000000000000000000)` if the current UTC month is January 2027. This example authorizes 10 million SDUST for the opening only, consuming the entire example budget. Set a separate reviewed monthly budget if additional restocks are planned. One approval per UTC month, maximum 46.5 million, in multiples of 500,000. The allowance expires at the next UTC month. Do not sign a stale transaction or old nonce.
5. Confirm the budget on both nodes, then enable GHOST_STARDUST_RESERVE_MONTH for that UTC month on the sole issuing relay. Verify the first 1.5 million delivery, each of the three bridge claims, matching mints, the reserve transfer and the actual sale balance. After an uncertain submission, reconcile all IDs before recovery. Never blindly retry a payment or create a second claim set.
6. After checking the 2,000 SDUST per USDC rate, treasury, token addresses and stock, approve a separate Safe call to unpause the new sale. Verify activated, paused and available on both providers. The wallet uses the pilot until first activation and then stays on the new sale even when it is paused or empty. Pending receipts retain the original spender. Wallet users pay network fees separately.
7. Check the next round at least 24 hours later. The opening deliveries are six rounds of 1.5 million followed by 1 million. After 10 million cumulative opening issuance, a new 1.5 million round requires stock strictly below 500,000. Sales are limited to 1.5 million per rolling day across everyone, with conservative hourly buckets. Actual availability also depends on stock. The relay gives user obligations priority and each allocation must leave 5 million in reward capacity. As supply headroom tightens, funding can stop even with remaining monthly authorization.

## Verification

Run the offline tests with `forge test --offline` and `python3 -B -m unittest discover -s tool -p 'test_*stardust*.py'`. A historical deployment rehearsal uses the following isolated fork, with a synthetic voucher key and synthetic buyer funds. It sends no transactions to the network.

```sh
UPLINK_RESERVE_FORK=2 forge test --offline --match-contract StardustReserveForkTest --fork-url https://rpc.monad.xyz --fork-block-number 135379908 -vv
```

Deployment scripts are bound to their historical nonces. Use the recorded transaction and receipt to verify deployed instances. Never re-deploy to resume a timed handoff.
