# Optional quoted MON username checkout

[UplinkMonRegistrar](../src/UplinkMonRegistrar.sol) and [its ABI](../abi/UplinkMonRegistrar.json)
are prepared for Monad mainnet, chain 143. There is no deployment record. The contract starts
paused. Only the directory owner can activate it. The owner and guardian may pause it.
The original directory, collection, protected names, holder records and NFTs are unchanged.

## Pricing

Uplink targets the same purchase price as 5,000 SDUST at the proposed 2,000 SDUST per USDC.
For the **2.50 USD** target, the issuer and client must agree on reviewed, fresh MON/USD
pricing and integer rounding to native base units. Publish source, observation time, total
and expiry. Do not issue on missing, stale or inconsistent market data, or if the calculated
total is outside the contract's 1 through 1,000 MON bounds. The contract verifies issuer
authorization, amount and age. It cannot independently establish USD value. The app should
display the exact total in MON plus a separate network fee and request explicit approval.

## One registration

1. Check the same directory, hold, eligibility and blocked-name rules as the existing
   checkout. Obtain a collection voucher for this helper as the buyer, native currency,
   exactly 1 MON, current per-name nonce and a deadline no more than ten minutes ahead.
   Mode 0 uses public mint, mode 1 requires the nonzero account holder and holder mint,
   mode 2 requires the on-chain directory upgrade. Only mode 1 accepts a holder field.
2. The live collection issuer also signs the helper's EIP-712 digest. The domain is
   `Uplink MON Registrar`, version `1`, chain 143, verifying contract the helper. The type is
   `Quote(bytes32 checkout,uint8 mode,address buyer,address recipient,address treasury,uint256 total,uint64 quotedAt,uint64 priceExpiry)`.
   The nested collection digest covers the name, holder where applicable, helper, price,
   chain, nonce and deadline. The quote begins at `quotedAt` and expires at `priceExpiry`
   (exclusive), within 120 seconds and no later than the hold deadline. Mirror the contract's
   exact `quoteDigest(order)` and require both signatures before signing the wallet payment.
3. For an upgrade, the identity holder signs the existing directory upgrade bytes naming this
   helper and signs the SHA-256 of the UTF-8 prefix `uplink-mon-delivery v1` followed by a single
   newline byte and the 32-byte quote digest. Pass `abi.encode(y, r, s, deliveryR, deliveryS)`
   as five bytes32. Renew both approvals when the quote changes. Other modes require empty proof.
4. The payer submits the exact `total` with `register(order, voucher, authorization, proof)`.
   The collection sends its included 1 MON to its treasury. The helper forwards the remainder
   to that same immutable treasury and safely delivers the NFT to the authorized recipient.
   A failed treasury payment, rejected gift, expired quote or incorrect final owner reverts
   the whole checkout. Network fees still apply. No ERC-20 approvals or transfers are involved.
5. Verify the final transaction and original collection mint and transfer logs, exact destination,
   payer, amount and `Registered` event from the pinned helper. Account binding is separate.

## Cutover

A new helper cannot reprice a previously issued 1 MON authorization. Before enabling parity,
stop new direct or batch 1 MON voucher issuance and let all outstanding vouchers expire or
confirm their invalidation on-chain. An unmodified batch registrar would still charge 1 MON
per authorized item. Hold that route closed until a priced batch path is reviewed. Do not fall
back to a cheaper route on quote failure or pause. Existing sponsored SDUST registrations use
their own separately authorized helper. The original collection must remain the directory
registrar. This contract has no authority to issue vouchers, grant names, or take ERC-20s.
