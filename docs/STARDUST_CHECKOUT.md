# Sponsored premium usernames

[UplinkStardustRegistrar](../src/UplinkStardustRegistrar.sol) and its [ABI](../abi/UplinkStardustRegistrar.json)
are a companion to the existing Monad mainnet collection. The [mainnet record](../deployments/stardust-usernames-mainnet.json)
contains the runtime hashes, addresses and finalized receipts for deployment, funding and Safe activation.
The 2-of-3 Safe unpaused the registrar at block 135366993. The initial 5.25 MON reserve covers five
registrations at 1 MON each plus 0.05 MON for linking. Each resale draws only the linking credit.
The 300-purchase UTC daily limit is independent of the available reserve.

Check current pause state, reserve and payer balance before enabling checkout. The relay and client
require matching runtime and configuration pins. Safe activation alone does not enable the app.
Test addresses and signatures are synthetic.

| Operation | Wallet authorization | Settlement |
| --- | --- | --- |
| Register or upgrade | Approve exactly 5,000 SDUST and sign one Purchase | The collection treasury receives 5,000 SDUST. The reserve pays the original 1 MON mint fee. |
| List | Approve the router for the individual ERC-721 and sign a Listing | No NFT transfer or payment until a matching purchase settles. |
| Buy | Approve the exact SDUST price and sign one Buy | Minimum 5,000 SDUST. Treasury receives 3% rounded down to base units. Seller receives the remainder. |
| Cancel listing | Sign a short-lived Cancel, or call cancel directly as owner | The next listing uses a new nonce. No fee or link credit. |

Every successful purchase delivers to the buyer who signed, then credits that address with the
configured amount of MON for a separate binding transaction. The collection checks the wallet
as caller of `bind` and verifies the Uplink identity signature. The buyer decides whether to link.
Credit is ordinary MON and can be spent elsewhere. A later fee increase may require waiting
or obtaining more MON. Quote fees before asking for approval.

## Signing

All amounts are integer base units. Stardust and MON have 18 decimals. Time is in Unix seconds.
The router EIP-712 domain is **Uplink Stardust Registrar**, version **1**, chain **143**, verifying
contract the deployed router. Use the types defined in the contract and the following sequence.

1. Obtain an authenticated hold. Resolve the buyer wallet, name and payment terms in the trusted
   client. Read all nonces and ownership at a common finalized block. The buyer nonce comes from
   `router.nonces(buyer)`. Existing Stardust token nonces are independent.
2. For registration, the issuer signs the collection voucher with the router as mint recipient,
   zero currency address, 1 MON, current collection mint nonce and the hold deadline. Mode 0
   uses public mint. Mode 1 uses holderMint with a nonzero account ID. Mode 2 uses upgrade.
   Only mode 1 accepts a nonzero holder field. The issuer also signs `registrationDigest(order)`
   to commit to the mode, final buyer and purchase nonce.
3. During a free-name upgrade the same Uplink identity signs both the directory upgrade bytes
   and the SHA-256 of the UTF-8 string `uplink-stardust-delivery v1\n` followed by the full
   registration digest. The last string byte is 0x0a. This second authorization binds the final
   buyer even though the directory sees the router as recipient. Pass five ABI-encoded bytes32
   words in the order y, r, s, deliveryR, deliveryS. For other modes leave the proof empty.
4. The buyer signs `purchaseDigest(order)`. The payer submits `register`. It forwards the exact
   SDUST amount to `collection.treasury()`, pays the mint fee from the reserve, and delivers the
   existing collection NFT. No Stardust is burned. There is no Stardust spender role change.
5. For resale, the seller signs `listingDigest(listing)` with name, seller, allowed buyer (zero
   for open offers), gross price, collection epoch and revision, `listingNonces(nameKey)` and
   expiry. The buyer signs `buyDigest(listing,buyer,nonce,deadline)`. Both signatures are checked
   again on chain. Owner changes, collection repricing and cancellation invalidate stale offers.
   Every buyer deadline is exclusive, at most ten minutes ahead and no later than any listing expiry.
6. Before reposting a changed SDUST offer, invalidate the old one with owner `cancel(nameKey)` or
   a seller signature over `cancelDigest(nameKey,seller,epoch,nonce,deadline)` for the payer's
   `cancelWithSig`. A wallet may void its own current buyer nonce via `useNonce()`.
   Removing approval alone leaves a signature usable if the same approval returns before expiry.

## Settlement and recovery

The payer is the only sender for register, buy and cancelWithSig. The relay must rate-limit and
simulate transactions separately. The daily on-chain quota counts successful registrations and
resales together, resetting at 00:00 UTC. It cannot cap failed transaction gas or outside transfers
to fund approvals. Limit those by account, wallet, time and global budget. Refuse self-trades and
suspicious repeated sales. Repeated transactions between related wallets can consume subsidies.

For zero-MON wallets, funding for the exact token approval happens before settlement. Ask the wallet
to sign only the intended approval with its actual network fee. Never ask for unlimited SDUST or
operator-wide NFT approval. Sponsor only the fee shortfall after checking the signed transaction.
A failed checkout rolls back transfers, ownership, quota and nonce changes together. Prior gas,
sponsor top-ups and approvals are separate transactions. Offer to revoke unused approvals.
If settlement is uncertain, reconcile on-chain receipts before submitting another request.

Require a successful finalized receipt from the expected payer to the pinned router.
For a registration, check the SDUST transfer to the treasury, mint to the helper, the collection
Minted event, delivery to the buyer, the router Registered event and final ownership. For a sale,
check both SDUST transfers in fee-then-proceeds order, the collection transfer, router Sold event
and final ownership. A Cancelled event carries the invalidated listing nonce.

## Deployment checks

- Verify the mainnet collection, Stardust contract, treasury, sponsor payer, token owner and guardian.
  Confirm bytecode hashes independently. Keep the existing collection appointed as registrar.
- The constructor takes collection, token, payer, daily purchase limit (1 through 1,000) and
  immutable link credit in wei (at most 0.05 MON). The router starts paused.
- Fund with `fund()`. Plain transfers revert. Reserve at least 1 MON plus the credit per primary
  purchase and the credit per resale. Fund the gas payer separately. A depleted reserve blocks
  purchases. The token owner alone may withdraw unused reserve to itself while paused.
- Only the token owner can unpause. The token guardian or owner can pause purchases at any time.
  Direct owner cancellation remains available. Token or collection pauses also prevent settlement.
- Verify the relay's sponsor limits and client pins before activation. A token approval, hold
  or funded wallet does not by itself indicate a successful registration.

## Offline verification

Run after installing pinned dependencies and Solidity 0.8.24.

```sh
forge test --offline --match-path test/UplinkStardustRegistrar.t.sol
forge test --offline --isolate --hardfork osaka --match-contract SponsoredBindingGasTest --gas-report
forge test --offline --isolate --hardfork cancun --match-contract SponsoredBindingGasTest --gas-report
```

The fixture replays synthetic checkout, sale and cancellation calldata shared with the core.
The binding tests exercise both native P-256 and Solidity fallback in isolated local EVMs.
They do not measure live Monad prices. Always estimate, pad and cap the real transaction first.
