# Uplink Collectibles

The production collection and directory run on Monad mainnet (143). See the
[username continuity and migration plan](docs/USERNAME_MIGRATION.md) for addresses, offline reconciliation,
release gates and recovery. Existing wallets keep the same NFTs. The [deployed batch helper](deployments/username-batch-mainnet.json) requires a separate
review before enabling it. It never replaces the directory registrar.
See the [batch checkout ABI and receipt guide](docs/BATCH_REGISTRATION.md) and
[read-only Monad gas rehearsal](docs/BATCH_GAS.md).

The [sponsored Stardust checkout](docs/STARDUST_CHECKOUT.md) is a separate, undeployed
companion for registration and resale. Its SDUST payments go to the existing treasury
and sellers. The original collection still charges its native mint fee.

[UplinkCollectibles.sol](src/UplinkCollectibles.sol) implements ERC-721 aliases, paid checkout,
gifts and direct sales. [UplinkCollectiblesMainnet.sol](src/UplinkCollectiblesMainnet.sol) pins the production
network and price and adds a separate activation gate. [UplinkNamesMainnet.sol](src/UplinkNamesMainnet.sol)
extends [UplinkNames.sol](src/UplinkNames.sol) with a single-transaction holder upgrade. A wallet can own
several aliases. Choosing a primary name is a client preference.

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
   upgrades. Snapshot eligible relay-only holders before activation. Keep the snapshot and priority dates
   across relay restarts.
   Keep mainnet checkout disabled until acceptance is complete.
2. Confirm all roles independently. The directory owner must be a contract. Verify its multisig threshold and
   membership separately. The owner, emergency guardian, relay issuer and immutable mint treasury must be distinct.
   Verify the treasury accepts native MON. Rehearse key rotation and the emergency pause on a private fixture.
3. Deploy `UplinkNamesMainnet(owner, guardian)` and then `UplinkCollectiblesMainnet(directory, signer, treasury)`.
   Use the new mainnet directory address in the second constructor. Verify the pinned
   [Circle USDC](https://developers.circle.com/stablecoins/usdc-contract-addresses)
   address `0x754704Bc059F8C67012fEd69BC8A327a5aafb603` and six decimals. Pin the reviewed bytecode and exact
   addresses in trusted clients. Never use the preview addresses, demo wallet or test-only constructor.
4. The directory owner appoints the adapter as registrar. At this stage ordinary free claims and moves can be
   forwarded, while collectible issuance and trading remain disabled. Verify support in all official directories
   and read consistency at finalized blocks before proceeding. Check for pending role changes.
5. Only the directory owner can call `activate()`, once. It requires the adapter's appointment, the correct chain,
   a live issuer, separated roles, no pending registrar or issuer changes, and an unpaused directory. Verify both
   `enabled()` and `active()` after finality before enabling any client checkout. Read `priorityStartsAt()`
   and `priorityEndsAt()` from the finalized collection. Multiply the Unix seconds by 1,000 when configuring
   the relay in milliseconds.
6. For an incident, the directory guardian or owner can pause UplinkNames. Only the owner may unpause. Disabling
   the issuer stops new mint authorizations from executing and stops ordinary claim forwarding. Existing holders
   can still trade while the directory is active and roles are separate. Reconcile finalized records before reopening.

The offline mainnet tests simulate chain id 143, mock the token and use test accounts. They contact no public node.

```sh
forge test --offline --match-path test/UplinkCollectiblesMainnet.t.sol
```

## Mainnet Terminal tool

[mainnet_collectibles.py](tool/mainnet_collectibles.py) only creates the two inactive contracts. Registrar
appointment, activation and all Safe transactions remain separate. Treasury is the deployer address.
The directory owner must report a threshold of 2 and three distinct, nonzero members through `getThreshold()`
and `getOwners()`. Check the displayed addresses, Safe implementation, modules, guardians and control
of every key independently. These two getters alone cannot authenticate a Safe implementation.

Use a trusted checkout, Python 3.9+, Foundry 1.10.1 and solc 0.8.24 with the pinned dependencies.
The tool rebuilds the two contracts offline and checks SHA-256 of each creation artifact. Review source,
compiler settings and the artifact pins together. A mismatch stops the run. The public HTTPS RPC must
support finalized blocks, EIP-1898 canonical block hashes, creation simulations and EIP-1559 fee estimates.
Use a single local journal path throughout and keep it outside the repository.

Run these commands in a private Mac Terminal. All variables in the first command are public addresses,
paths or a public endpoint. Run the rehearsal and preflight before considering the two signing steps.

```sh
python3 -B tool/test_mainnet_collectibles.py -v
settings=(--rpc "$PUBLIC_RPC" --owner "$SAFE" --guardian "$GUARDIAN" --issuer "$ISSUER"
  --deployer "$TREASURY" --state "$HOME/uplink-mainnet-receipts.json"
  --max-gas 8000000 --max-fee-gwei 200)
python3 -B tool/mainnet_collectibles.py "${settings[@]}"
```

The default is read-only. Review the next predicted address, contract, sender, Safe members and worst-case fee.
A 15% gas margin must fit the chosen cap. The tool accepts a maximum of 10,000,000 gas and 500 gwei per gas.
A signing run creates **one** zero-value contract. Network fees apply. Use the encrypted deployer keystore
file and enter its password only at the direct Cast prompt. Never pass a password, raw key or seed to the tool.

```sh
# Directory only. Stop and check the finalized receipt and roles.
python3 -B tool/mainnet_collectibles.py "${settings[@]}" --broadcast --keystore "$KEYSTORE_PATH"
# Review the next contract before submitting a separate deployment.
python3 -B tool/mainnet_collectibles.py "${settings[@]}"
python3 -B tool/mainnet_collectibles.py "${settings[@]}" --broadcast --keystore "$KEYSTORE_PATH"
# Run before any registrar appointment or activation.
python3 -B tool/mainnet_collectibles.py "${settings[@]}" --verify
```

Before broadcast, the tool decodes the signed transaction and checks sender, chain 143, nonce, exact creation
data, no recipient, zero value and fees. The journal records the expected hash **before** sending. After
finality the tool checks the recorded sender, transaction, receipt, code including constructor immutables,
roles, pricing and disabled priority clock. Keep both receipt block numbers for the indexers.

If interrupted, first repeat the read-only command with the same journal. A pending transaction blocks the
next step. To reconcile a finalized pending receipt, use `--resume-tx "$PUBLIC_TX_HASH"` with the same settings.
A missing or unsuccessful receipt needs manual reconciliation of the sender nonce and transaction on chain.
Do not delete the journal and send again. The journal contains only public deployment details.

## Safe appointment and activation

[mainnet_safe.py](tool/mainnet_safe.py) accepts the completed deployment journal and a list of the three
expected public owners. Use this tool for both launch operations. It checks the creation receipts and runtime
of both contracts at finalized state and rereads all roles. It requires the canonical SafeL2 1.4.1 singleton,
the reviewed Safe proxy and compatibility fallback handler, no guard or enabled modules, a two-owner threshold,
and three matching owner addresses. Verify the public roles against the approved launch manifest independently.

```sh
python3 -B tool/test_mainnet_safe.py -v
safe=(--rpc "$PUBLIC_RPC" --state "$HOME/uplink-mainnet-receipts.json"
  --members "$A" "$B" "$C" --deployer "$TREASURY" --max-gas 500000 --max-fee-gwei 200)
python3 -B tool/mainnet_safe.py verify "${safe[@]}"
python3 -B tool/mainnet_safe.py appoint "${safe[@]}"
```

The preview shows the Safe nonce, destination, calldata, EIP-712 digest and maximum payer fee. Compare the
displayed Safe and public roles with the approved addresses. Each operation uses a single zero-value CALL.
The directory call is exactly `setRegistrar(address)` with the verified collection address. The subsequent
collection call is exactly `activate()`. The tool checks the locally computed digest against
`getTransactionHash`. Reimbursement from the Safe is disabled. The payer signs a separate transaction,
with a 15% estimate margin and absolute caps of 1,000,000 gas and 500 gwei per gas.

Use a private Terminal and a trusted RPC. **Two owner signatures authorize the action.** Cast verifies
both signatures locally. The full signed Safe request is then visible to the RPC during simulation, before
the payer signs. Anyone who has the two signatures can submit that exact call at the specified Safe nonce.
Never approve the second signature as a rehearsal. Cancelling the payer prompt cannot revoke the
authorization. For a read-only rehearsal omit all signing options.

```sh
signing=(--broadcast --signer "$A" --owner-keystore "$A_PATH" --signer "$B" --owner-keystore "$B_PATH"
  --payer-keystore "$KEYSTORE_PATH")
# Review the first operation. Unlock the two owner keystores and payer separately when prompted.
python3 -B tool/mainnet_safe.py appoint "${safe[@]}" "${signing[@]}"
python3 -B tool/mainnet_safe.py verify "${safe[@]}"
# Check issuer, holder roster and indexer readiness before signing the second operation.
python3 -B tool/mainnet_safe.py activate "${safe[@]}"
# This step starts the 90-day priority period at inclusion.
python3 -B tool/mainnet_safe.py activate "${safe[@]}" "${signing[@]}"
python3 -B tool/mainnet_safe.py verify "${safe[@]}"
```

Each invocation submits at most one transaction. Keep both the original public journal and the sibling
`.safe.json` file. The latter stores public operation hashes, nonces and fee limits before submission.
It never stores the signatures or raw transaction. A successful receipt must include the Safe's exact
`ExecutionSuccess` event and zero reimbursement. The tool checks the resulting registrar, enabled flag
and 90-day timestamps against the finalized block. Record the activation timestamp and exclusive end
in seconds for the relay. After any interruption, use `verify`. Reconcile a missing receipt or an
unexpected Safe nonce independently before proceeding. Never delete the journals to retry an operation.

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
2. Each adapter takes its corresponding directory address, relay signer and fixed mint treasury. The preview variant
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

**Wallet-only public minting opens after 90 days.** Mainnet activation sets the start time. The contract
disables ordinary `mint` until `priorityEndsAt()`. During this interval an on-chain
record must have `since <= priorityStartsAt()` to upgrade. Original relay holders keep their exclusive
upgrade rights, including after the window ends. There is no automatic release or sweep.

**Uplink issuer policy from December 29, 2026.** The account-bound `holderMint` path also accepts a live
secondary claim for an unoccupied spelling. This expands the original relay-only eligibility policy described
in the deployment source. The issuer verifies a genuine signed-in account, a fresh ten-minute claim, the
absence of conflicting records in both registries and the buyer wallet. It never writes a historical claim.
No exception applies to reserved, privileged, previously issued or occupied names. A hold confers no
directory rights. Registration costs 1 MON plus gas. Linking a name and choosing which linked spelling
to display are separate actions. The choice has no effect on who holds a username.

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
- For a mainnet relay-only holder, use the same domain and nonce with the exact type
  `HolderMint(bytes32 nameKey,bytes16 holder,address buyer,address currency,uint256 price,uint256 nonce,uint64 deadline)`.
  Call `holderMint(nameKey,holder,currency,price,deadline,signature)` with 1 MON. The 16-byte holder ID
  is public in transaction data. Explain that link before requesting approval. Verify the account, its
  original registration or live secondary claim, protected names, identity status and buyer in the issuer. The issuer is responsible
  for eligibility where no on-chain record exists. Read `holderMintDigest` to cross-check a voucher.
- For a mainnet record in UplinkNamesMainnet, use a standard Mint voucher and a separate identity approval.
  Read `upgradeBytes(nameKey,buyer,mintDigest,deadline)` from the directory. The identity signs the SHA-256
  of those 235 bytes. They are the UTF-8 prefix `uplink-collectible-upgrade v1\n` ending in LF followed by
  packed chain id (uint256), directory address, registrar address, nameKey, compressed P-256 key (33 bytes),
  directory nonce (uint64), buyer address, Mint digest (bytes32) and exclusive deadline (uint64).
  The buyer calls `upgrade(nameKey,currency,price,deadline,signature,y,deadline,r,s)`. Use the same deadline
  in both fields. Only the adapter calls `consumeUpgrade` on the directory. Identity approval, voucher,
  delivery and payment settle together. Standalone free releases retain their separate signed operation.
- The isolated preview keeps its original test-only upgrade format. Never mix its signatures or contracts
  with the mainnet flow. Binding an identity to a new collectible is a separate approval on both networks.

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
