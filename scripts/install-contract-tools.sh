#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .tools
cd .tools
fetch() {
  curl -fsSL --retry 3 "$1" -o "$2"
  echo "$3  $2" | sha256sum --check
}
fetch https://github.com/foundry-rs/foundry/releases/download/v1.11.0/foundry_v1.11.0_linux_amd64.tar.gz foundry.tar.gz efd0d8fedb6d8d07c33a66ce3743fe146b63d5f7f673f3e5b77538a0e9088b99
tar -xzf foundry.tar.gz forge anvil cast
fetch https://github.com/cakevm/huff-neo/releases/download/v1.7.3/hnc-v1.7.3-x86_64-unknown-linux-gnu.tar.gz hnc.tar.gz f2eae73db4d5548382176320e04d160fbfddb29b4664cc8889646552900d0bd1
tar -xzvf hnc.tar.gz
fetch https://binaries.soliditylang.org/linux-amd64/solc-linux-amd64-v0.8.39+commit.ce47f2c8 solc-0.8.39 b8b0642d46838575d3177628b685564b52f51f2aee546cb4dce781951d23c666
fetch https://binaries.soliditylang.org/linux-amd64/solc-linux-amd64-v0.9.0+commit.e1c1dafd solc-0.9.0 6e88607e4b42b2bf5094d2e4722c2b0f00da68221887f2a65ceaec6e68e1e08c
chmod +x solc-*
mkdir -p "$HOME/.svm/0.8.39"
install -m 755 solc-0.8.39 "$HOME/.svm/0.8.39/solc-0.8.39"
mkdir -p "$HOME/.svm/0.9.0"
install -m 755 solc-0.9.0 "$HOME/.svm/0.9.0/solc-0.9.0"
./forge --version
./anvil --version
./hnc --version
./solc-0.8.39 --version
./solc-0.9.0 --version
