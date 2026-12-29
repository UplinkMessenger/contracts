# Uplink Collectibles

Monad mainnet (143) is the intended network. Neither the mainnet nor preview contract has a public deployment or an
independent audit. [UplinkCollectibles.sol](src/UplinkCollectibles.sol) implements ERC-721 aliases, paid checkout,
gifts and direct sales. [UplinkCollectiblesMainnet.sol](src/UplinkCollectiblesMainnet.sol) pins the production
network and price and adds a separate activation gate. The existing [UplinkNames.sol](src/UplinkNames.sol) stays
unchanged. A wallet can own several aliases. Choosing a primary name is a client preference.

| Contract | Chain | Mint or upgrade | Direct sale | Gift |
| --- | --- | --- | --- | --- |
| UplinkCollectiblesMainnet | Monad 143 | Fixed 1 MON to Uplink | MON or native USDC, 3% of the total to Uplink | No contract fee |
| UplinkCollectibles | Preview 10143 | Signed MON or USDC quote | MON or test USDC, full price to seller | No contract fee |

Free registrations remain free. Users pay the network gas for their own transactions. The relay pays the gas
for ordinary directory claims and moves. The mainnet constructor starts with `enabled() == false`. Its
`MINT_PRICE()` of 10^18 native units is fixed in code. No owner or signer can raise it.

### Mainnet settlement

Use the gross listed price in `buy`, transaction value and any exact USDC approval. The buyer pays that amount plus
network gas. The contract takes a single 3% fee from the agreed price. It pays the immutable Uplink treasury and
the seller in the same currency, and emits `SaleFeePaid` and `Sold`. Both payments and delivery revert together
if one fails. Read `saleFee(gross)` to quote the treasury's share.

- `SALE_FEE_BPS()` is 300. Round `gross × 300 / 10000` down to whole atomic units. The seller receives the remainder.
  For a 5.000001 USDC sale, the buyer pays 5.000001 USDC, Uplink receives 0.150000 USDC and the seller gets 4.850001 USDC.
- `MIN_SALE_PRICE()` is 34 atomic units, or 34 wei of MON or 0.000034 USDC. Every accepted sale pays a positive fee.
- [ERC-2981](https://eips.ethereum.org/EIPS/eip-2981) reports the same treasury and amount to other marketplaces.
  A marketplace using `buy` must skip any second royalty payment. The Uplink contract enforces fees on its sales.
  A plain ERC-721 transfer carries no price. The contract cannot detect side payments or compel another marketplace
  to honor the signal. Wallet gifts remain available without a contract fee.

## Mainnet activation checklist

1. Obtain an independent review. Verify the mainnet UplinkNames code and registrar delay. Reconcile current relay
   holders, valid reservations and any previous testnet records. Preserve existing usernames and require explicit
   upgrades. Configure the holder-priority dates and preserve their durable state across relay restarts.
   Keep mainnet checkout disabled until acceptance is complete.
2. Confirm all roles independently. The directory owner must be a contract. Verify its multisig threshold and
   membership separately. The owner, emergency guardian, relay issuer and immutable mint treasury must be distinct.
   Verify the treasury accepts native MON. Rehearse key rotation and the emergency pause on a private fixture.
3. The only mainnet constructor is `UplinkCollectiblesMainnet(directory, signer, treasury)`. Verify the pinned
   [Circle USDC](https://developers.circle.com/stablecoins/usdc-contract-addresses)
   address `0x754704Bc059F8C67012fEd69BC8A327a5aafb603` and six decimals. Pin the reviewed bytecode and exact
   addresses in trusted clients. Never use the preview addresses, demo wallet or test-only constructor.
4. The directory owner appoints the adapter as registrar. At this stage ordinary free claims and moves can be
   forwarded, while collectible issuance and trading remain disabled. Verify support in all official directories
   and read consistency at finalized blocks before proceeding. Check for pending role changes.
5. Only the directory owner can call `activate()`, once. It requires the adapter's appointment, the correct chain,
   a live issuer, separated roles, no pending registrar or issuer changes, and an unpaused directory. Verify both
   `enabled()` and `active()` after finality before enabling any client checkout.
6. For an incident, the directory guardian or owner can pause UplinkNames. Only the owner may unpause. Disabling
   the issuer stops new mint authorizations from executing and stops ordinary claim forwarding. Existing holders
   can still trade while the directory is active and roles are separate. Reconcile finalized records before reopening.

The offline mainnet tests simulate chain id 143, mock the token and use test accounts. They contact no public node.

```sh
forge test --offline --match-path test/UplinkCollectiblesMainnet.t.sol
```

## Try it on a Mac

Use Python 3.9+, Foundry 1.10.1 with solc 0.8.24 installed, and the locked OpenZeppelin dependency.
Run the following commands from this checkout.

```sh
npm ci --ignore-scripts
forge test --offline --match-path test/UplinkCollectibles.t.sol
python3 tool/local_collectibles.py --smoke-test
python3 tool/local_collectibles.py
```

The last command starts a new loopback-only Anvil node on a random port, disables CORS, generates disposable accounts,
and prints one JSON line. Pass `--json-out <new-file>` to save the public settings too. Stop with Ctrl-C or SIGTERM.
Each launch starts with empty state. The accounts are unlocked to local processes. Keep them separate from real wallets.

- `rpc`, `chainId`, `localOnly` and `chainTime` identify this local node and latest block time in seconds.
- `contract`, `directory` and `usdc` point to its active ERC-721, UplinkNames and six-decimal mock USDC.
- `buyer`, `registrar` and `recipient` are synthetic accounts 0, 1 and 2. Buyer and recipient each have 100 test MON and
  100 mock USDC. Use `eth_signTypedData_v4` with the registrar and the Mint object, then `eth_sendTransaction` with
  the buyer. The smoke test exercises both payments and checks ownership.
- Only `--local-admin` selects [a separate test fixture](test/UplinkCollectibles.t.sol) in which buyer 0 can mint
  `@matt`. The fixture requires the exact local mock token bytecode. Other recipients, including gift and sale buyers,
  are blocked for that name. This grants no app privileges. The default contract always protects it.

## Directory and activation

1. Keep the feature disabled until the relay checks both free names and minted aliases in every official claim path.
   Pin the reviewed chain, directory, adapter, signer, treasury and token addresses. Confirm the deployed directory ABI
   and registrar delay against its actual bytecode. This repository has newer source than the live testnet directory.
2. The constructor takes the existing UplinkNames address, relay signer and fixed mint treasury. The preview variant
   pins [Circle's Monad testnet USDC](https://developers.circle.com/stablecoins/usdc-contract-addresses) at
   `0x534b2f3A21130d7a60830c2Df862319e593943A3`. The zero currency address means MON on either network.
   A shared symbol alone never authorizes a token.
3. The directory owner explicitly proposes the adapter through `UplinkNames.setRegistrar`. A registrar replacement
   needs the directory's notice period and acceptance. Read `active()` before opening checkout. The relay payer sends
   free `claim` and identity `move` calldata through the adapter. The original contract still verifies signatures.
   Read records and submit signed `release` directly to UplinkNames. An existing identity holder must opt in to release.
4. A pending registrar replacement, displacement or directory pause stops minting, binding, transfers and trading.
   Existing minted lookups then revert. Treat this as unavailable. Owners can still cancel listings and unbind.
   Displacement leaves the original ERC-721 records in place. A different registrar could issue conflicting free names.
   Keep the relay's exclusion set, reconcile every name and plan continuity before making any change of registrar.
5. Rotate a compromised relay key without replacing the adapter. The directory owner can disable the signer at once
   with `setSigner(address(0))`. This stops new mints and forwarding while leaving existing holders in control.
   New keys wait seven days and can be accepted for 30 days. Retired signers stay disabled.

## Reserve and check out

**Existing holders get 365 days of priority.** The registrar enforces this policy off-chain. Record the start
and exclusive end of that window, protect the holder's identity and require authenticated holder consent before
issuing an upgrade voucher. A connected wallet alone cannot take over an existing username. At expiry there is
no automatic release, conversion or sweep. Recheck the directory and on-chain records before every later mint.
A held name stays protected. A collectible purchase never changes the old owner's account.

The relay validates the canonical spelling, reserved and privileged names, current holder, wallet challenge and
exclusive ten-minute hold. Free claims, checkout and cancellation must use the same authoritative directory.
The contract detects conflicts with free on-chain records. Only the relay knows an off-chain holder or open hold.
Never issue two vouchers for one hold to different buyers. Keep the name blocked through finality.

- `nameKey` is SHA-256 of UTF-8 `ghost-name v1|` followed by the canonical username without @. Its unsigned integer
  value is the token id. A hash of a short name can be guessed. Binding publicly links a wallet with an identity.
- Sign EIP-712 using domain name `Uplink Collectibles`, version `1`, chain id `143` (`10143` for preview), and
  the ERC-721 as verifying contract.
  The exact type is `Mint(bytes32 nameKey,address buyer,address currency,uint256 price,uint256 nonce,uint64 deadline)`.
  Read `mintNonce(nameKey)` first. Denominate prices in base units. The proposed test price is 10^18 MON units or
  10^6 USDC units. The contract enforces the signed quote. A deadline is the first invalid Unix second.
- The buyer calls `mint(nameKey,currency,price,deadline,signature)` with exactly the quoted MON or a prior exact USDC
  approval to the contract and zero native value. The registrar can invalidate an outstanding quote with
  `voidMint(nameKey)`. Wait for the finalized nonce change or confirmed expiry and reconcile ownership before reuse.
- For an on-chain upgrade, append the signed UplinkNames release fields `y,releaseDeadline,r,s` to the same arguments
  and call `upgrade`. A failed payment rolls back the included release. The legacy signature is independently usable
  by anyone. If a separate release lands first, preserve the holder's reservation and recover through ordinary mint
  after checking the finalized state. Never expose reusable release signatures to a plugin.

## Find, bind and transfer

Read `lookup(nameKey)` at a finalized block for owner, identity id, ownership epoch, sale revision, buyer restriction,
currency, price and deadline. Zero owner means no collectible. Check the directory separately before offering a hold.
A zero identity means unbound. A zero price means no live listing.

The wallet calls `bind(nameKey,x,y,deadline,r,s)` after the P-256 identity signs SHA-256 of `bindingBytes(nameKey,deadline)`.
Its encoded bytes are the UTF-8 prefix `uplink-collectible-bind v1\n` ending in an LF, followed by packed chain id
(uint256), adapter address, name key, wallet address, epoch (uint256), binding nonce (uint256), deadline (uint64).
Binding proofs are accepted within 15 minutes of expiry. `unbind` also voids any outstanding proof.

Use ERC-721 `safeTransferFrom` for a gift. To sell, the owner calls `list(nameKey,buyer,currency,price,deadline)`
with zero buyer for a public sale or a specific wallet for a direct sale. The buyer confirms the expected seller and
calls `buy(nameKey,revision,currency,price)`. Delivery and settlement succeed together. The seller can
`cancel(nameKey)`. A replacement listing, cancellation or transfer invalidates older purchase revisions.

Every transfer clears the binding and listing and advances the ownership epoch. The recipient must bind afresh.
A username never conveys account keys, existing conversations, trust, verification, administrator or publisher rights.
