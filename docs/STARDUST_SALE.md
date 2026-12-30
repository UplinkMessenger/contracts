# Buying Stardust with USDC

[StardustSale](../src/StardustSale.sol) sells existing Stardust on Monad mainnet, chain 143.
The [ABI](../abi/StardustSale.json) describes the interface. The [mainnet record](../deployments/stardust-sale-mainnet.json)
includes the runtime hash, public approval receipts, supply and inventory. See the
[Safe review](STARDUST_PILOT_SAFE.md) for independent verification. Check live availability
before purchasing. Never send USDC directly to the sale.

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
| `available()` | 18-decimal SDUST base units | Minimum of remaining pilot, rolling capacity and inventory in whole tokens. Zero if inactive |
| `MAX_PAYMENT` | 6-decimal USDC base units | 1,000 USDC per purchase |
| `MAX_LIFETIME` | seconds | Deadline is exclusive and at most 600 seconds ahead at execution |

The current UTC hour and all 24 preceding hours count toward the cap. Each purchase therefore
counts for at least 24 hours and at most 25. Sales across midnight cannot double the limit.
Funding, withdrawing, changing price and pausing never reset the cap. The cap applies globally
and a quote does not reserve inventory for anyone.

## December 2026 pilot

The owner Safe approved one allocation at **2,000 SDUST per USDC**. This locks the price and
limits cumulative deliveries to **50,000 SDUST** or **25 USDC gross**. The immutable rolling
ceiling of 2,000,000 SDUST is an additional limit. The smaller lifetime limit always applies.
Each purchase consumes `pilotRemaining`. Time, pauses, withdrawals and extra deposits never
restore it. Reconcile unexpected deposits. There is no automatic refill.

The Safe cancelled the proposed increase to 550,000 SDUST and retained the shared bridge
budget of 500,000 SDUST per day and 50,000 per claim. After pending user rewards took
priority, the monitored issuer used one allocation ID for 50,000 SDUST. That temporarily
left 450,000 of the full bucket before refill and other claims. No new minter was added.
The bridge claim at block 135371361 raised total supply from 98,524 to 148,524 SDUST.
The Safe then transferred the exact allocation to the paused sale. Activation is a separate
owner action. The [allocation template](STARDUST_SALE_ALLOCATION.template.json) is an example
for planning only. Never issue a second voucher for this pilot.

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

Pilot approval disabled price changes on this deployment. Only a separate non-pilot
sale could use `scheduleRate(nextRate)` and `applyRate(expectedRate)` with the 48-hour
notice and seven-day execution window. Review costs quarterly and announce any new
offer in advance.

The permanent proceeds address is `0xBEb2836305Ef8a5D8968200e344C8CC709252A45`.
Each purchase sends USDC there directly. Any later
payment toward operating costs, including to a specified personal wallet, requires a separate
transfer authorized by that treasury and recorded with its purpose and transaction hash.
There is no arbitrary withdrawal destination in the sale.

## Separate future issuance proposal

A larger program requires a separate reviewed sale. A possible later budget would allow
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

The planner protects the full daily rewards budget for future allocations. The one-time
exception above does not carry over. Build the [Rust planner](../tool/stardust_budget.rs) from the contracts repository. It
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
