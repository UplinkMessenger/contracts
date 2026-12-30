# Buying Stardust with USDC

[StardustSale](../src/StardustSale.sol) sells existing Stardust on Monad mainnet, chain 143.
The [ABI](../abi/StardustSale.json) describes the interface. This checkout has no deployment
record. Keep client access off until the deployed runtime and permanent settings are verified.
Test prices, balances and destinations are synthetic.

## Supply and price

The sale starts paused with a full sales budget and no promised inventory. Deposit already
issued SDUST by ERC-20 transfer to the verified sale address. Nothing grants this contract
minting, spending, voucher or bridge privileges. No purchase redeems a locked bonus. The sale
accepts USDC in one direction only. It offers no buyback or promise of resale value.

| Setting | Unit | Rule |
| --- | --- | --- |
| `treasury` | address | Permanent USDC recipient chosen at deployment |
| `rate` | whole SDUST per USDC | Integer from 1 through 1,000,000. One USDC must fit the full budget |
| `dailyLimit` | 18-decimal SDUST base units | Immutable rolling cap up to 2,000,000 SDUST |
| `available()` | 18-decimal SDUST base units | Lesser of budget and inventory rounded down to whole tokens. Zero if inactive |
| `MAX_PAYMENT` | 6-decimal USDC base units | 1,000 USDC per purchase |
| `MAX_LIFETIME` | seconds | Deadline is exclusive and at most 600 seconds ahead at execution |

The current UTC hour and all 24 preceding hours count toward the cap. Each purchase therefore
counts for at least 24 hours and at most 25. Sales across midnight cannot double the limit.
Funding, withdrawing, changing price and pausing never reset the cap. The cap applies globally
and a quote does not reserve inventory for anyone.

## Proposed pilot

The [allocation template](STARDUST_SALE_ALLOCATION.template.json) is a non-executable proposal.
It authorizes no payment, mint or contract call. The planned rate is 2,000 SDUST per USDC.
The initial 50,000 SDUST would support **25 USDC gross in total**. A 2,000,000 SDUST rolling
cap supports at most 1,000 USDC per 24 hours at that price **only with sufficient inventory**.
The contract never mints or refills automatically. An ordinary deposit increases available
inventory up to the rolling limit. Anyone can transfer existing SDUST to the contract.
Pause and reconcile unexpected deposits. Additional allocations need their own public approval.
Review pricing quarterly. The minimum notice below also applies to emergency price changes.

### Funding and verification

1. Record the approval, unique allocation ID, finalized chain snapshot, immutable USDC treasury,
   deployed address and runtime hash in a separate public record. Verify the contract starts
   paused and unfunded, has 2,000 as its rate and 2,000,000 × 10¹⁸ as its daily limit, and pins
   the correct assets. Check both providers agree. Check Safe threshold, owners, guardian and
   bridge against the [deployment record](../deployments/stardust-mainnet.json).
2. This is a new supply allocation. Never draw on earned balances, pending rewards, locked bonuses,
   grants or migrated balances. Ensure headroom under the token supply cap, the existing bridge
   claim ceiling and shared mint budget after protecting pending payouts. Keep normal rewards
   first. The current 500,000 SDUST daily budget leaves no extra capacity if all 500,000 are
   protected for rewards. The full pilot in one day would require at least 550,000 capacity
   under that policy, subject to outstanding obligations. Wait for the Safe's separate
   timelocked limit change and its verification. No additional mint role is required.
3. Require a dedicated, approved inventory entry in the relay’s durable monitored payout ledger
   before issuing anything. If that entry type is unavailable, stop here. Never classify inventory
   as a user reward or migration. The existing V2 bridge must remain the sole minter. Its normal
   watcher must recognize the exact voucher ID, recipient Safe and 50,000 × 10¹⁸ amount before
   submission. A direct, unrecorded claim can trigger an emergency stop. Use one durable ID across
   retries. Never publish keys, credentials, voucher signatures or account data in the manifest.
4. Verify finality on two providers. Match the bridge claim and zero-address SDUST transfer to the
   Safe, check the used voucher ID, and reconcile total supply including any other mints and burns.
   Record the claim hash and supply totals. If uncertain, reconcile the original claim before retry.
5. Have the Safe transfer exactly 50,000 SDUST into the still-paused sale. Confirm the Safe debit,
   sale credit, unchanged supply from that transfer and no other deposits. Publish the transaction,
   block hash, reconciled inventory and verification record. Activation requires a separate Safe
   decision. Verify the first available amount and independently reconcile purchases against
   USDC receipts, the reserve and the hourly sales history.

## Wallet flow

1. Verify the chain, sale runtime and configuration, the [SDUST deployment](../deployments/stardust-mainnet.json),
   and native [USDC on Monad](https://developers.circle.com/stablecoins/usdc-contract-addresses).
   The buyer must differ from the sale and treasury. Read `rate()`, `available()` and
   `quote(usdcAmount)` at the same block. Check the buyer's USDC balance and gas funds in MON.
2. Calculate the exact delivery using integers. `usdcAmount * rate` must be positive and divisible
   by 1,000,000. Multiply that quotient by 10¹⁸ for the output. Reject any price mismatch,
   insufficient capacity or fractional SDUST. A quote holds no stock.
3. Review the buyer, treasury, contract, price, output, deadline and network fees. The payer
   approves exactly the quoted USDC amount on the pinned token for this sale. Clear any
   differing allowance first. Wait for confirmation and recheck the quote. A separate approval
   can remain if checkout expires or fails. Offer to revoke it.
4. The same wallet submits `buy(usdcAmount, expectedSdust, deadline)` with zero MON value.
   USDC moves directly from the buyer to the treasury. The sale sends the exact SDUST to
   that buyer. The contract checks both debits and credits and consumes the allowance.
   A revert undoes both transfers. Network fees may still apply.
5. Verify the finalized transaction hash, sender, target, status and logs. Expect USDC
   `Transfer(buyer, treasury, usdcAmount)`, SDUST `Transfer(sale, buyer, expectedSdust)`,
   then `Purchased(buyer, usdcAmount, expectedSdust)` from the sale, with only the buyer
   indexed. A timeout warrants a receipt lookup using the original hash before another purchase.

Never transfer USDC directly to the sale. A plain transfer does not buy Stardust and the
contract has no USDC recovery method.

## Operator controls

The owner is read from the live SDUST token. Verify the owner's multisig configuration before
activation and after any ownership change. Both the token guardian and owner can pause sales.
Only the owner contract can resume them. A token pause also blocks purchases. While the sale
is paused the owner may call `withdraw(sdustAmount)` to return unsold inventory only to itself.

The owner calls `scheduleRate(nextRate)` to announce a change. The old price remains available
until `applyRate(expectedRate)` after 48 hours and within the next seven days. A replacement
starts the full notice period again. The owner can cancel with `cancelRate()`. Announce
proposals and show pending changes to buyers. An outdated expected output reverts.

The proposed permanent proceeds address is `0xBEb2836305Ef8a5D8968200e344C8CC709252A45`.
Confirm wallet control before deployment. Each purchase sends USDC there directly. Any later
payment toward operating costs, including to a specified personal wallet, requires a separate
transfer authorized by that treasury and recorded with its purpose and transaction hash.
There is no arbitrary withdrawal destination in the sale.

## Separate future issuance proposal

The pilot remains a single 50,000 SDUST allocation. A possible later budget would allow
up to 2,000,000 SDUST per day for new sale inventory and separately protect 500,000 SDUST
per day for rewards. This would require up to 2,500,000 SDUST of combined daily issuance
capacity. Limit new sale inventory to **60,000,000 SDUST per UTC calendar month**. Require
fresh Safe approval for that specific month covering the allocation IDs, approved total
and outstanding obligations. The lower of the approved total, monthly balance, headroom
for the rolling day, remaining supply and available shared budget after rewards applies.
Count an allocation exactly once, including the pilot against its month. In a 31-day month,
30 full daily allocations exhaust the monthly allowance. In shorter months the daily ceiling
may bind first. This is an issuance policy to enforce in the monitored allocation system.
The sale itself enforces the rolling sales cap and inventory. Unused allowances lapse. Without renewed
approval, stop new reserve allocations. No sale automatically triggers a new mint.

The existing bridge starts at 500,000 SDUST per day for all claims and 50,000 per voucher.
Its single shared budget does not enforce separate allocations. A reviewed accounting
mechanism must protect committed rewards before any additional sale issuance. Any increase
in bridge limits needs its own approved timelocked proposal and verification. Decline new
inventory if the remaining supply or shared budget cannot cover those commitments.

## Offline inventory preflight

Build the [Rust planner](../tool/stardust_budget.rs) from the contracts repository. It
cannot verify a signature, authorize a budget, enforce a limit on the issuer or mint.
Its result is an upper bound from the supplied snapshot. Use the same finalized block
and an exclusive ledger snapshot for every input.

```sh
rustc --edition 2024 tool/stardust_budget.rs -o /tmp/stardust-budget
/tmp/stardust-budget 2027-01 98524 5000000 0 0 0 0 50000 500000 500000 50000
```

This hypothetical example uses five million unminted obligations and a pilot-sized
monthly permission. The existing 500,000 shared refill leaves a result of **zero**
after protecting rewards. If both the configured refill and available capacity were
550,000, the same example would allow up to **50,000**. No such change has been made.

Pass the UTC month, followed by ten whole SDUST amounts in this order.

| Input | Source |
| --- | --- |
| supply | Outstanding on-chain total, including issued stock |
| obligations | All unissued reward obligations, including locked and pending rewards |
| inventory | Already issued unsold stock, including stock held for sale by the Safe |
| outstanding | Reserved but unissued sale claims, excluded from inventory and obligations |
| rolling | New stock issued or reserved in the last 24 hours, including across month boundaries |
| month | New stock issued or reserved this month, including the pilot |
| budget | This month's approved total, zero without approval, at most 60 million |
| bridge | Finalized mintable after setting aside pending vouchers |
| capacity | Current on-chain daily mint limit |
| demand | Total near-term demand including what inventory and outstanding claims can fill |

Count a reservation once in each applicable time window and retain its ID until finality.
Round liabilities and usage up, available limits down. If any required figure or
authorization cannot be reconciled, stop. After a concurrent payout, refresh the inputs
before using the result. A proposed future budget does not replace an approval.

## Verification

Use `npm ci --ignore-scripts`, then `forge test --offline --match-path test/StardustSale.t.sol`.
The fixture installs test token code on an isolated chain. Regenerate the ABI with
`forge inspect --offline src/StardustSale.sol:StardustSale abi --json > abi/StardustSale.json`.
