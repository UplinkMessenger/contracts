# Username continuity and migration plan

**Keep the Monad mainnet directory and ERC-721 collection.**
The companion adds a checkout route. It requires **zero**
registrar changes, token migrations, user payments for existing names, new approvals over
existing NFTs or rebindings. The route starts disabled. This document authorizes no transaction.

| Role on Monad chain 143 | Address or source |
| --- | --- |
| UplinkNamesMainnet directory | `0xc7d1a734ebe3dfffa1327dcfaa1df4558a13d8ea` |
| UplinkCollectiblesMainnet, the only directory registrar and username ERC-721 | `0x914c2cc6966be297b95217a4eac0799e6896afbf` |
| UplinkBatchRegistrar, optional checkout helper | [`0x3706ba2996fb2e59e2c2c86136d9a6d2d3a525e1`](../deployments/username-batch-mainnet.json). Verify its runtime hash before enabling issuance. |
| Directory owner | Check the deployment record, current owner and Safe membership independently. Two of the three owners must approve any Safe action. |

The app must resolve an NFT by chain, collection and token ID. A token ID is the unsigned
integer value of SHA-256 over UTF-8 `ghost-name v1|` followed by the canonical bare spelling.
A matching ID at another address or on testnet confers no ownership. A name shown in an old
screenshot, an account tag, a receipt or a plugin listing is insufficient authority.

## Launch gates for the companion

| Gate | Responsible party | Required evidence before advancing |
| --- | --- | --- |
| Baseline | Directory operator and independent indexer | Same finalized block, matching complete ownership inventories, protected namespace and restored private relay state as described below. |
| Contract | Contract reviewers | Pinned compiler and dependencies, reproducible code and constructor, security review, passing offline tests and rehearsal, no outstanding high-risk findings. |
| Authorization | Release owner and issuer operator | Approved manifest and rollout limits, separate deployment approval, verified chain, code, roles and fees. Record the decision privately. Never run initial appointment or activation for a helper. |
| Integration | Rust, relay, app and plugin maintainers | Pinned addresses and bytecode, errors with missing or wrong pins, unchanged old-client behavior, receipt and retry tests, explicit native transaction review. |
| Canary | On-call operator and consenting testers | Successful delivery and refund reconciliation under the limits below. A failed gate stops expansion. |
| General availability | Release owner | Two independent finalized views agree, no open exceptions, rollback rehearsed, support instructions and metrics in place. |

### 1. Record the baseline while the service is running

At the same canonical finalized block on two independent providers, record the height, hash,
timestamp, both creation receipts and start blocks, chain ID, code hashes and decoded roles.
Use hash-pinned reads with `requireCanonical`. Paginate all logs from the relevant deployment
through that height and reject missing pages, removed events, duplicates, fork differences or
unexplained gaps. Recheck the anchor after reading. A node error is never evidence of availability.

* **Collection.** Replay `Transfer` from zero and all subsequent transfers. Check the independent
  `Minted` inventory, `ownerOf`, `balanceOf` by owner, `lookup`, owner epoch, listing revision,
  restrictions, price, currency, expiry, effective binding, mint and binding nonces. Reconcile
  `BindingChanged`, `Listed`, `Cancelled`, `Sold` and `SaleFeePaid`. Record approvals and operator
  grants for incident review. They stay on this collection.
* **Directory.** Replay `Claimed`, `Released`, `Moved` and revocations. Verify `holderOf`,
  `nameOf`, identity nonces, retirement, registration times and outstanding notices. No issued
  key can simultaneously have a free on-chain holder. Check pinned reserved hashes, relay
  moderation, admin and trusted names. A free tag gives no right to its bare spelling.
* **Relay.** Capture a consistent private backup of `handles.json`, `tagged-names.log`,
  `names_chain.json` where present, `username-holds.json`, `premium-keys.json`, and any separate
  batch journal, replay locks, rate limits and configuration. Record the relay cut time and
  checkpoint. Restore to an isolated instance with all outbound traffic and signing disabled.
  Compare counts and protected digests for original bare-name upgrade rights, tagged identities,
  retired tags, active holds, sealed buyers, batch authorizations, pending transactions, exclusions
  and activation dates. Keep originals that coexist with an issued key as private history only.
  Never use them to restore a free public route to that spelling.
* **Clients.** Confirm an existing linked alias, fallback tag, profile selection and ordinary single
  checkout still work after a restart. Preserve the primary choice only while the binding verifies.
  After a gift or sale, clear the previous owner's badge and display choice. Every new owner binds
  by separate consent. No account, messages, verification or team privileges travel with the NFT.

Preserve the original activation timestamp and exclusive 90-day end. The suffix cutover and its
durable marker belong to the free directory. Neither adding a helper nor updating the SDK starts
another priority period. Retain original holders' upgrade rights under the current policy.
Testnet and local preview fixtures never become mainnet claims.

Keep snapshots, wallet-to-identity joins, proofs and recovery materials private. Name hashes can
be guessed. Use encrypted access-controlled storage and keep issuer keys and Safe material out
of exports, test fixtures, logs and repositories.

### 2. Rehearse offline

Run from the contracts repository with the locked dependencies and local Foundry toolchain.

```sh
forge test --offline --match-contract '.*(UplinkCollectibles|UplinkBatch).*'
python3 -B tool/test_check_username_migration.py -v
```

The Python tests supply synthetic data. For a release review, use the same checker against
**independently collected** exports. The checker accepts existing files only. It has no RPC,
wallet, signing or write path. Choose the anchor from the saved relay checkpoint, verify that
block independently, and pin the other exports to it. The relay can checkpoint behind the tip.

```sh
python3 -B tool/check_username_migration.py "$SNAPSHOT" "$TRANSFERS" "$CHECKPOINT" \
  --block-hash "$FINALIZED_HASH" --first-block "$COLLECTION_DEPLOYMENT_BLOCK" \
  --mint-count "$INDEPENDENT_MINT_COUNT" --restored "$SECOND_SNAPSHOT"
```

Append `--companion "$REVIEWED_HELPER"` for the canary and every post-launch check. Give the
checker the collection's original deployment block even after adding a helper. Use a count from
a separate complete scan of the collection's `Minted` events. Snapshot format version 1 uses
lowercase hex and these exact inputs.

| Input | Required contents |
| --- | --- |
| `SNAPSHOT` | JSON object containing the [deployment pins](../tool/check_username_migration.py), numeric `from`, `height`, `timestamp`, `priorityStartsAt`, `priorityEndsAt` in their native block or Unix-second units, `hash` with 0x prefix, and `tokens`. Export getter results, never values copied from the checker. |
| `tokens` | Object indexed by each issued name key (64 hex digits without 0x). Each value has raw 0x-prefixed ABI results for `lookup`, `ownerOf`, `mintNonce`, `bindingNonce` on the collection and `holderOf` on the directory, at the exact same block. Use the integer token ID for `ownerOf`. |
| `TRANSFERS` | JSON array of raw canonical collection ERC-721 `Transfer` logs alone from a second provider, in block and log-index order, with `removed` false. Keep both transfers for helper mints. |
| `CHECKPOINT` | Copy of the authoritative relay's `premium-keys.json`. `issued` is the permanent exclusion set. `keys` can also contain pending lookups. It grants no badge on its own. |
| `SECOND_SNAPSHOT` | Independently rebuilt export using the first format and block. The checker compares every decoded field, including nonces and bindings. |

See the [executable fixture](../tool/test_check_username_migration.py) for complete sample data.
Exit 1 means stop and investigate. Exit 0 establishes consistency of those supplied inputs only.
Operators still verify finality, log completeness, deployment receipts, role and code pins, the private
backup, and the actual signed batch recipients and economics. The checker cannot infer those from
an ownership history. Never compare a later head to an earlier snapshot as if both were simultaneous.
After live traffic, repeat at a new common block and account for each intervening event.

### 3. Deploy and enable only after authorization

1. Record the exact helper source revision, artifact, constructor argument (the existing collection),
   creation receipt, runtime Keccak-256 including immutables, address and deployment height. Verify
   `collection()`, `PRICE()`, item limits and gas bounds. Re-read the collection's `directory()`,
   `signer()`, `pendingSigner()`, `active()`, treasury, USDC, price, fee and priority timestamps.
   Require the directory registrar to equal the existing collection and no pending registrar.
   Check Safe threshold, owners, implementation, modules, guard and fallback against the approved
   record. The initial launch tools assume that original configuration and Safe nonce history.
2. Pin the helper and runtime hash in trusted relay configuration (`GHOST_COLLECTIBLE_BATCH`
   and `GHOST_COLLECTIBLE_BATCH_CODEHASH`, lowercase 0x). Use matching build definitions
   `UPLINK_COLLECTIBLE_BATCH` and `UPLINK_COLLECTIBLE_BATCH_CODEHASH` in the approved wallet.
   Record the deployed **runtime** hash after constructor substitutions. An ABI hash, source
   hash or creation bytecode hash cannot substitute for it. Leave all four settings unset in
   builds and services outside the rollout. An incomplete pair must disable batch issuance
   without interrupting ordinary checkout. Verify both behaviors before signing.
   Keep issuance off until the wallet and issuer agree on the approved deployment.
   Never permit an endpoint, helper, chain, price,
   recipient change or arbitrary signing payload from a plugin. A mismatched pin disables batching.
   Exclude the helper from ordinary mint and gift destinations. Never send an existing NFT to it.
   An ERC-721 `transferFrom` can bypass receiver checks, and the helper cannot return an unsolicited NFT.
3. Use the existing authoritative reservation writer across single, portal and batch checkouts.
   For this rollout issue only unoccupied new names to signed-in users. Keep legacy upgrades,
   especially on-chain records requiring `consumeUpgrade`, in the individual checkout. Verify a
   recipient wallet with its owner before displaying or submitting a gift. A username alone is
   insufficient. Show every recipient, public account linkage, maximum total and gas before signing.
4. Persist the original hold, exclusive deadline, mode, account, payer, recipient, nonce, helper,
   collection and reviewed checkout before replying. The collection voucher names the helper
   as buyer. The issuer's second signature binds that checkout to the exact payer and recipient
   in the helper's own domain. Preserve these fields across retries. Never turn a failed batch
   into a direct mint with the same authorization. A signed voucher can survive an app restart.
5. Start with one item, then two and three only as the deployed policy allows. The issuer's
   initial target is at most three concurrent attempts and twelve starts per account per hour.
   The [helper](../src/UplinkBatchRegistrar.sol) caps a transaction at 50 items. The relay can
   impose a smaller limit. Reject requests beyond policy,
   preserve all per-name limits, and request a new review for each transaction. Simulate exact
   calldata with the actual payer and current gas budget. Requote if terms change. Require
   native MON refunds to be accepted by the payer within the helper's gas allowance. Test partial
   failures and rejected refunds on an isolated chain before a separately authorized live canary.

### 4. Prove delivery and decide whether to expand

Require a finalized successful receipt at the pinned helper on both providers. For each submitted
index require exactly one `Registered` or `Skipped` from the helper matching the reviewed key,
payer and recipient. For a success require `Minted` from the original collection, transfers from
zero to helper and helper to approved recipient within that transaction. The helper is the
`Minted` buyer. Attribute ownership from delivery and subsequent transfers. Check the final owner
at the anchor, fresh epoch, cleared initial binding and listing, and that no newly minted NFT
remains with the helper. Confirm the relay excludes every delivered name, even unbound gifts.

For N attempts and M successes require exactly N MON in, M MON to the pinned treasury,
(N − M) MON refunded to the payer and matching `BatchSettled`. Verify actual value transfers
independently. Skipped items consume gas and must leave no mint or payment from that attempt.
A rejected refund rolls the transaction back. A missing or ambiguous receipt stays pending.
Never infer outcomes from the transaction status or a wallet balance alone.

Track finalized attempts, delivery failures, refund mismatches, gas, missing names, RPC disagreements,
checkpoint lag and stale badges without user identifiers. Require complete reconciliation for each
canary and successful recovery after a relay restart before expansion. Any wrong recipient, duplicate,
unexpected payment, regression in existing single checkout, unknown runtime or divergent finalized
view stops expansion immediately.

## Recovery without replacing the registrar

1. Close batch requests and issuance on every operator. Remove both companion settings from
   the issuer and restart it with the same data directory. Check that `premiumBatchLookup`
   reports a zero limit, `premiumBatch` declines signing and individual checkout remains available
   for unrelated names. Disable the batch UI and retain all locks, receipts and evidence. Already signed items can execute until expiry. Disabling the
   relay feature cannot revoke them. Keep single checkout open for unrelated names only if its
   issuer and state remain trustworthy.
2. For each exposed voucher, the authorized issuer or Safe can call `voidMint(nameKey)` on the
   collection. It advances the per-name nonce across all paths. Reconcile the finalized result
   or wait through the exclusive deadline and recheck both registries before unlocking a key.
   Do not extend or recreate an expired hold. Follow pending transactions to finality, including
   replacement transactions. Reconcile every successful mint and refund before a retry.
3. Revert the UI and issuer routing to the last compatible single-checkout release. Preserve
   new journal fields and all issued keys through rollback. If an older reader cannot understand
   a lock, keep writes disabled until restored. A finalized gift, mint or sale cannot be undone
   by rolling back software. Any corrective transfer needs the current owner's cooperation.
4. Escalate an issuer compromise separately. The Safe can disable issuance with `setSigner(0)`.
   This also stops ordinary claim forwarding and retires the key. A different signer needs seven
   days' notice and acceptance within the following 30 days. Trading can continue while active.
   If broader containment is needed the guardian or Safe can pause the directory. Only the owner
   unpauses. Minted lookups, trading, binding, transfers and free writes are then unavailable.
   Keep exclusions in force and allow owners to cancel listings or unbind. Record the Safe nonce
   and receipt and recheck stale authorizations before reopening.

## Contingency only — future replacement

No general migration or upgrade path exists in this collection. A registrar handover is a
service interruption. It cannot move NFTs, copy listings or authorize a new owner. Exhaust
companion, SDK and issuer changes first. **Never appoint the batch helper as registrar.**

* Before proposing anything, require an independently reviewed successor and separate authorization.
  Specify one authoritative collection per key, enforce exclusions for every old issuance at the
  new contract and every relay, and preserve the original priority clock. A fresh deployment of
  today's collection would restart priority on activation. A successor that leaves existing
  names untransferable, unreachable or claimable twice fails this gate. Rehearse in isolation.
* If new NFTs are unavoidable, require an explicit holder-approved mechanism and prove that the
  original cannot circulate independently of its replacement. There is no authorized snapshot
  remint or administrative burn in v1. Do not copy old operator allowances, signatures, listings
  or account bindings. Publish compatibility instructions, exact downtime, fund handling,
  owner opt-in and recovery for inactive wallets. Do not proceed without a supported path
  for every existing holder. A snapshot alone can never satisfy this requirement.
* Drain issuance and sales, reconcile all open holds, approvals and pending payments, and inventory
  unexpired listings. Capture the final active snapshot **before** the Safe proposes a registrar.
  Proposal immediately makes `active()` false in v1. Minted `lookup`, mint, bind, list, buy and
  transfer then fail. Existing records and `ownerOf` remain. Monitor direct directory writes,
  cancellations and unbindings during the change. A proposal alone does not pause all of them.
* A nonzero replacement waits seven days. Anyone can accept the pending registrar during the
  following 30-day window. Do not rely on a last-minute veto. An expired pending address still
  blocks `active()`. Clearing the registrar to zero removes current service immediately. Restoring
  the original registrar also requires notice and acceptance. No instant rollback is available.
* After any approved change, replay all deltas, preserve retirement and denial state, verify old
  client behavior, reject stale checkout and listing authorizations, and independently reconcile
  every key before resuming writes. If any invariant fails keep both writers closed, publish
  service status and obtain a new Safe decision. No user action should be requested through a plugin.

See [UplinkNames](../src/UplinkNames.sol), [UplinkCollectibles](../src/UplinkCollectibles.sol),
[mainnet terms](../src/UplinkCollectiblesMainnet.sol) and the [displacement test](../test/UplinkCollectibles.t.sol).
