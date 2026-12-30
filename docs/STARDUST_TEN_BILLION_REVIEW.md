# Stardust supply migration for review

**Design only. No change to the existing supply cap or holder balances is authorized by this document.**
The bridge replacement and inventory program use the current 18-decimal SDUST token.
They can operate without this migration. Do not make this design a deployment input.

## Decision

The current [StardustV2](../src/StardustV2.sol) contract uses a constructor-defined
ERC20Capped limit of 1,000,000,000 SDUST. There is no method to edit that number.
A 10,000,000,000 limit requires a new token and an explicit migration. Keep the
conversion at **one old SDUST to one new SDUST**. An increased maximum does not
multiply holders' balances. The proposed additional nine billion are unissued
headroom. No automatic treasury credit, sale inventory or rewards allocation follows.

At 6.5 million per day, sustained capacity would equal one billion in about 154 days
and ten billion in about 1,538 days, ignoring existing supply, burns and initial bucket
capacity. These are stress cases, not a schedule. Publish monthly issuance, burns,
unclaimed obligations, conversion backing and remaining headroom. Review quarterly.

## Proposed conversion

1. Inventory the production token, bridge, payer, guardian, bonus ledgers, sale, names,
   VPN, send/withdraw, explorer, plugin and analytics consumers. Include contract-held
   balances, liquidity pools, custodians and offline users. Resolve the treatment of
   each contract with its owner. Do not copy allowances, private keys or permits.
2. Rehearse on a finalized Monad fork with a public balance reconciliation. Prove that
   every wrapped or custodial representation is counted only once. Publish replacement
   addresses, code hashes, review results, a policy for clients that cannot update
   and a notice period before activating anything.
3. Use a new token and a single reviewed issuance controller. Separate conversion
   from new issuance. Require Safe governance, a guardian pause, delayed role changes,
   per-claim limits and independent accounting for rewards and inventory. The old
   bridge must be unable to issue again once conversion is enabled. On the existing
   token, replacing the minter with an inert contract still permits a later Safe
   change. Monitor pending roles continuously and halt new issuance and conversion on
   any unexpected proposal. A permanent supply lock requires a separately reviewed
   governance design. Stop if it cannot be established.
4. Drain old rewards and payments through finality. Reconcile every outstanding voucher
   against its original bridge, including expired, pending and cancelled claims. Stop
   old issuance, record the final block hash and freeze the baseline outstanding supply
   S. Keep old balances transferable so holders can convert when ready. Separate
   unissued rewards, including locked balances, from S.
5. Use an opt-in lock-and-mint escrow. A holder authorizes exactly the amount converted.
   In a single transaction verify the exact debit and escrow credit, then mint the same
   amount to that holder. No operator-selected destination. Direct token transfers to
   escrow are not conversions and must not create mint rights. Account for accidental
   transfers without ever releasing backing. No withdrawal of converted funds, replay
   through an imported snapshot, arbitrary migration credit or duplicate bridge claim.
   Support contract wallets and late migration. Do not expire conversion rights.
6. Reserve the entire unconverted amount for holders before new issuance. At every
   transaction enforce `converted <= S`, `escrow backing >= converted` and
   `new supply + (S - converted) + committed but unissued obligations <= 10 billion`.
   Keep all accounting in 18-decimal base units. Old burns after cutover leave unused
   reserved capacity unless individually reconciled. A lower cap must never block a
   valid conversion after the program has opened.
7. Send buyers to the new verified token only after opt-in and an explicit network,
   contract and fee review. Label legacy balances separately. Update the Rust pins,
   bindings, relay, plugin SDK, explorers and reporting. Resolve pending receipts
   against their original contracts. Retire old checkout offers before enabling the
   new ones. Previously purchased usernames remain in their existing NFT contracts.

## Required evidence and stop conditions

Require independent review of the issuance controller and escrow before Safe review.
Test concurrent conversions, duplicate retries, reverts, partial allowances, reentrancy,
wrong chain and wrong asset, zero and dust amounts, cap boundaries, interrupted upgrades,
stale clients, contract-held funds, on-chain order changes and a late offline holder.
Reconcile balances before and after a full fork rehearsal. Publish a snapshot of
aggregate amounts and the reviewed code without account mappings or signer information.

Prior to the first conversion the team can halt and keep the old system. After the first
conversion, pause new issuance and purchases on any mismatch, preserve backing, reconcile
both ledgers and seek a reviewed forward fix. Never restore an earlier database to
reverse a finalized transfer or run two live minters for the same entitlement.
