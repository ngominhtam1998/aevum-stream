# Third-Party Notices & Credits

AevumStream is MIT licensed (see [LICENSE](LICENSE)) and builds upon the following open-source projects:

- **Aevum Starter Kit** (MIT, © 2026 PQA Labs — `https://github.com/qday-io/aevum-starter-kit`):
  `tools/check-shanghai.mjs` is reused verbatim to verify Shanghai EVM safety, and `contracts/src/mocks/MockUSD8.sol` is adapted from the starter kit's local `tUSD8` stand-in.
- **OpenZeppelin Contracts v5.1.0** (MIT — `https://github.com/OpenZeppelin/openzeppelin-contracts`):
  `IERC20`, `SafeERC20`, `Ownable`, `Pausable`, `ReentrancyGuard`, `EIP712`, `ECDSA`, `Math`.
- **forge-std v1.9.6** (MIT / Apache-2.0 — `https://github.com/foundry-rs/forge-std`):
  Foundry unit, fuzz, stateful invariant, and fork test harness.
- **Frontend Dependencies**: `viem` (MIT), `react` / `react-dom` (MIT), `lucide-react` (ISC), `vite` (MIT), `typescript` (Apache-2.0).
