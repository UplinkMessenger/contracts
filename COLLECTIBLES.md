# Uplink Collectibles

This is a local prototype for Monad testnet (10143). It has no public deployment or independent audit.
[UplinkCollectibles.sol](src/UplinkCollectibles.sol) implements ERC-721 aliases, paid checkout, gifts and direct sales.
The existing [UplinkNames.sol](src/UplinkNames.sol) stays unchanged. A wallet can own several aliases.
Choosing a primary name is a client preference.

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
2. The constructor takes the existing UplinkNames address, relay signer and fixed mint treasury. Its only token is
   [Circle's Monad testnet USDC](https://developers.circle.com/stablecoins/usdc-contract-addresses).
   The zero currency address means MON. A shared symbol alone never authorizes a token.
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

The relay validates the canonical spelling, reserved and privileged names, current holder, wallet challenge and
exclusive ten-minute hold. Free claims, checkout and cancellation must use the same authoritative directory.
The contract detects conflicts with free on-chain records. Only the relay knows an off-chain holder or open hold.
Never issue two vouchers for one hold to different buyers. Keep the name blocked through finality.

- `nameKey` is SHA-256 of UTF-8 `ghost-name v1|` followed by the canonical username without @. Its unsigned integer
  value is the token id. A hash of a short name can be guessed. Binding publicly links a wallet with an identity.
- Sign EIP-712 using domain name `Uplink Collectibles`, version `1`, chain id `10143`, and the ERC-721 as verifying contract.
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
calls `buy(nameKey,revision,currency,price)`. Delivery and full seller payment succeed together. The seller can
`cancel(nameKey)`. A replacement listing, cancellation or transfer invalidates older purchase revisions.

Every transfer clears the binding and listing and advances the ownership epoch. The recipient must bind afresh.
A username never conveys account keys, existing conversations, trust, verification, administrator or publisher rights.
