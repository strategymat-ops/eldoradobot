# Папка контрактов для Mini App

Просто положите `contract.sol` (или любой `*.sol`) в выбранную папку — Mini App (`/connect`) автоматически подхватит его через `GET /api/contract` и `GET /api/contract/source`.

## Быстрый старт

```text
contracts/
  default/              # Выбранная по умолчанию папка
    contract.sol        # ← Просто закиньте сюда ваш Solidity-контракт
```

`contract.json` и `abi.json` **не обязательны**:
- **Имя контракта** и `pragma` читаются автоматически из `contract.sol`.
- **ABI** (`constructor`, `event`, `public`/`external` функции) автоматически парсится из `contract.sol`, если `abi.json` отсутствует или пуст.
- **Адрес контракта** (если нужен) можно указать прямо комментарием в `contract.sol`:
  ```solidity
  // address: 0x0000000000000000000000000000000000000000
  ```
  или в необязательном файле `contract.json` (он также позволяет задать `chainId`, `network`, `rpcUrl`).

## Как выбрать другую папку

1. **Через `.env`:**
   ```env
   CONTRACTS_DIR=contracts
   CONTRACT_FOLDER=my_contract
   ```
2. **Через URL:**
   ```text
   /connect?pid=123&folder=my_contract
   /api/contract?folder=my_contract
   /api/contract/source?folder=my_contract
   ```

Изменения в `contract.sol` подхватываются автоматически без перезапуска сервера.
