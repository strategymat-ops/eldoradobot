import hashlib
import json
import logging
import re
from pathlib import Path

from bot.config import CONTRACTS_DIR, CONTRACT_FOLDER

logger = logging.getLogger(__name__)

BSC_NETWORKS: dict[int, dict] = {
    56: {
        "chainId": 56,
        "network": "bsc",
        "name": "BNB Smart Chain Mainnet",
        "shortName": "BSC Mainnet",
        "rpcUrl": "https://bsc-dataseed.binance.org",
        "explorerUrl": "https://bscscan.com",
        "nativeSymbol": "BNB",
        "usdtAddress": "0x55d398326f99059fF775485246999027B3197955",
        "decimals": 18,
    },
    97: {
        "chainId": 97,
        "network": "bsc-testnet",
        "name": "BNB Smart Chain Testnet",
        "shortName": "BSC Testnet",
        "rpcUrl": "https://data-seed-prebsc-1-s1.bnbchain.org:8545",
        "explorerUrl": "https://testnet.bscscan.com",
        "nativeSymbol": "tBNB",
        "usdtAddress": "",
        "decimals": 18,
    },
}

_COMPILE_CACHE: dict[str, dict] = {}

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SAFE_FOLDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ADDRESS_COMMENT_RE = re.compile(r"@?address\s*[:=]\s*(0x[0-9a-fA-F]{40})")
_PRAGMA_RE = re.compile(r"pragma\s+solidity\s+([^;]+);")
_CONTRACT_DECL_RE = re.compile(r"\b(abstract\s+contract|contract)\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_FUNC_RE = re.compile(
    r"^\s*function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*([^{;]*?)(?:\breturns\s*\(([^)]*)\))?\s*(?:\{|;)",
    re.DOTALL,
)
_CONSTRUCTOR_RE = re.compile(r"^\s*constructor\s*\(([^)]*)\)\s*([^{]*)\{", re.DOTALL)
_EVENT_RE = re.compile(r"^\s*event\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)\s*;", re.DOTALL)
_STORAGE_LOCATIONS = {"memory", "calldata", "storage", "indexed"}


def get_contracts_root() -> Path:
    """Return resolved root directory containing contract folders."""
    raw = (CONTRACTS_DIR or "contracts").strip()
    path = Path(raw)
    if not path.is_absolute():
        path = _PROJECT_ROOT / path
    return path.resolve()


def _validate_folder_name(folder: str) -> str:
    name = (folder or "").strip()
    if not name or not _SAFE_FOLDER_RE.match(name) or ".." in name:
        raise ValueError(f"Invalid contract folder name: {folder!r}")
    return name


def resolve_contract_dir(folder: str | None = None) -> tuple[str, Path]:
    """Safely resolve a contract folder inside the configured contracts root."""
    root = get_contracts_root()
    target_name = _validate_folder_name(folder if folder else (CONTRACT_FOLDER or "default"))
    target_dir = (root / target_name).resolve()
    try:
        target_dir.relative_to(root)
    except ValueError as exc:
        raise ValueError("Contract folder escapes contracts root") from exc
    return target_name, target_dir


def list_contract_folders() -> list[str]:
    """List available contract subfolder names inside the contracts root."""
    root = get_contracts_root()
    if not root.exists() or not root.is_dir():
        return []
    return sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and not p.name.startswith(".") and _SAFE_FOLDER_RE.match(p.name)
    )


def _read_json_file(path: Path) -> dict | list:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _find_solidity_file(folder_dir: Path, preferred: str | None = None) -> Path | None:
    """Find contract.sol (or preferred filename, or first *.sol) inside folder_dir."""
    candidates = []
    if preferred:
        candidates.append(preferred.strip())
    candidates.append("contract.sol")

    for name in candidates:
        candidate = (folder_dir / name).resolve()
        try:
            candidate.relative_to(folder_dir)
        except ValueError:
            continue
        if candidate.is_file():
            return candidate

    sol_files = sorted(
        p for p in folder_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".sol" and not p.name.startswith(".")
    )
    return sol_files[0] if sol_files else None


def _strip_comments(source: str) -> str:
    """Strip // and /* */ comments while preserving string literals and newlines."""
    pattern = re.compile(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*.*?\*/)', re.DOTALL)

    def _repl(match: re.Match) -> str:
        tok = match.group(0)
        if tok.startswith("//") or tok.startswith("/*"):
            return "\n" * tok.count("\n")
        return tok

    return pattern.sub(_repl, source)


def _parse_params(raw_params: str, is_event: bool = False) -> list[dict]:
    items = []
    text = raw_params.strip()
    if not text:
        return items

    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())

    for part in parts:
        if not part:
            continue
        tokens = part.split()
        indexed = is_event and ("indexed" in tokens)
        clean_tokens = [t for t in tokens if t not in _STORAGE_LOCATIONS]
        if not clean_tokens:
            continue
        param_type = clean_tokens[0]
        # Handle spacing like "mapping(address => uint256)"
        if len(clean_tokens) >= 2 and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", clean_tokens[-1]):
            param_name = clean_tokens[-1]
            param_type = " ".join(clean_tokens[:-1])
        else:
            param_name = ""
            param_type = " ".join(clean_tokens)
        # Normalize uint -> uint256, int -> int256 for ABI compatibility
        if param_type == "uint":
            param_type = "uint256"
        elif param_type == "int":
            param_type = "int256"
        entry: dict = {"name": param_name, "type": param_type}
        if is_event:
            entry["indexed"] = indexed
        items.append(entry)
    return items


def _extract_top_level_members(clean_source: str) -> list[str]:
    """Extract top-level statements/declarations inside contract bodies (brace depth == 1)."""
    members: list[str] = []
    depth = 0
    buf: list[str] = []
    i = 0
    n = len(clean_source)
    while i < n:
        ch = clean_source[i]
        if ch == "{":
            if depth == 1:
                stmt = "".join(buf).strip()
                if stmt:
                    members.append(stmt + " {")
                buf = []
            else:
                buf = []
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
            if depth == 1:
                buf = []
        elif ch == ";" and depth == 1:
            stmt = "".join(buf).strip()
            if stmt:
                members.append(stmt + ";")
            buf = []
        elif depth == 1:
            buf.append(ch)
        i += 1
    return members


def _parse_solidity_info(source: str) -> dict:
    """Parse contract name, pragma, optional address comment, and lightweight ABI from .sol source."""
    addr_match = _ADDRESS_COMMENT_RE.search(source)
    address = addr_match.group(1) if addr_match else ""

    clean = _strip_comments(source)
    pragma_match = _PRAGMA_RE.search(clean)
    pragma = pragma_match.group(1).strip() if pragma_match else ""

    declared = _CONTRACT_DECL_RE.findall(clean)
    contracts = [name for _kind, name in declared]
    concrete = [name for kind, name in declared if kind == "contract"]
    primary_name = concrete[-1] if concrete else (contracts[-1] if contracts else "")

    abi: list[dict] = []
    for member in _extract_top_level_members(clean):
        m_ctor = _CONSTRUCTOR_RE.match(member)
        if m_ctor:
            mods = m_ctor.group(2)
            abi.append({
                "type": "constructor",
                "inputs": _parse_params(m_ctor.group(1)),
                "stateMutability": "payable" if re.search(r"\bpayable\b", mods) else "nonpayable",
            })
            continue

        m_event = _EVENT_RE.match(member)
        if m_event:
            abi.append({
                "type": "event",
                "name": m_event.group(1),
                "inputs": _parse_params(m_event.group(2), is_event=True),
                "anonymous": bool(re.search(r"\banonymous\b", member)),
            })
            continue

        m_func = _FUNC_RE.match(member)
        if m_func:
            fn_name, raw_in, mods, raw_out = m_func.groups()
            if not re.search(r"\b(public|external)\b", mods):
                continue
            if re.search(r"\bpure\b", mods):
                mutability = "pure"
            elif re.search(r"\bview\b", mods):
                mutability = "view"
            elif re.search(r"\bpayable\b", mods):
                mutability = "payable"
            else:
                mutability = "nonpayable"
            abi.append({
                "type": "function",
                "name": fn_name,
                "inputs": _parse_params(raw_in),
                "outputs": _parse_params(raw_out or ""),
                "stateMutability": mutability,
            })

    return {
        "name": primary_name,
        "contracts": contracts,
        "pragma": pragma,
        "address": address,
        "abi": abi,
    }


def _folder_has_contract(folder_dir: Path) -> bool:
    """Return True if folder_dir contains a .sol file, a configured address, or a non-empty ABI."""
    if not folder_dir.exists() or not folder_dir.is_dir():
        return False
    if _find_solidity_file(folder_dir) is not None:
        return True
    meta_path = folder_dir / "contract.json"
    if meta_path.is_file():
        try:
            meta = _read_json_file(meta_path)
            if isinstance(meta, dict):
                if str(meta.get("address") or "").strip():
                    return True
                if isinstance(meta.get("abi"), list) and meta["abi"]:
                    return True
                abi_name = str(meta.get("abiFile") or "abi.json").strip()
                abi_path = (folder_dir / abi_name).resolve()
                if abi_path.is_file():
                    loaded_abi = _read_json_file(abi_path)
                    if (isinstance(loaded_abi, list) and loaded_abi) or (
                        isinstance(loaded_abi, dict) and loaded_abi.get("abi")
                    ):
                        return True
        except Exception:
            pass
    return False


def _resolve_target_contract_dir(folder: str | None = None) -> tuple[str, Path]:
    """Resolve explicit folder, or auto-detect a custom contract in contracts/ when default is empty."""
    explicit = (folder or "").strip()
    if explicit:
        return resolve_contract_dir(explicit)

    folder_name, folder_dir = resolve_contract_dir(None)
    if folder_name == "default" and not _folder_has_contract(folder_dir):
        root = get_contracts_root()
        if _find_solidity_file(root) is not None:
            return ".", root
        for candidate in list_contract_folders():
            if candidate == "default":
                continue
            cand_dir = (root / candidate).resolve()
            if _folder_has_contract(cand_dir):
                return candidate, cand_dir
    return folder_name, folder_dir


def load_contract_source(folder: str | None = None) -> tuple[str, str, str]:
    """Return (folder_name, filename, source_text) for the .sol file in the selected folder."""
    folder_name, folder_dir = _resolve_target_contract_dir(folder)
    if not folder_dir.exists() or not folder_dir.is_dir():
        raise FileNotFoundError(f"Contract folder '{folder_name}' not found")

    preferred = None
    meta_path = folder_dir / "contract.json"
    if meta_path.is_file():
        meta = _read_json_file(meta_path)
        if isinstance(meta, dict):
            preferred = meta.get("sourceFile")

    sol_path = _find_solidity_file(folder_dir, preferred=preferred)
    if not sol_path:
        raise FileNotFoundError(f"No .sol file found in contract folder '{folder_name}'")

    return folder_name, sol_path.name, sol_path.read_text(encoding="utf-8")


def normalize_chain_id(chain_id=None, network: str | None = None) -> int | None:
    """Normalize chainId or network alias into 56 (BSC Mainnet) or 97 (BSC Testnet) or int."""
    if chain_id is not None and str(chain_id).strip() != "":
        raw = str(chain_id).strip().lower()
        try:
            return int(raw, 16) if raw.startswith("0x") else int(raw)
        except ValueError:
            pass
    if network:
        net = str(network).strip().lower()
        if net in ("bsc-testnet", "testnet", "chapel", "tbsc", "97"):
            return 97
        if net in ("bsc", "bsc-mainnet", "mainnet", "bnb", "56"):
            return 56
    return None


def get_network_info(chain_id: int) -> dict:
    """Return network metadata for BSC Mainnet (56), BSC Testnet (97), or fallback."""
    if chain_id in BSC_NETWORKS:
        return dict(BSC_NETWORKS[chain_id])
    return {
        "chainId": chain_id,
        "network": f"chain-{chain_id}",
        "name": f"Chain {chain_id}",
        "shortName": f"Chain {chain_id}",
        "rpcUrl": "https://bsc-dataseed.binance.org",
        "explorerUrl": "https://bscscan.com",
        "nativeSymbol": "BNB",
        "usdtAddress": "",
        "decimals": 18,
    }


def _normalize_bytecode(raw: str) -> str:
    bc = (raw or "").strip()
    if not bc:
        return ""
    if bc.startswith("0x") or bc.startswith("0X"):
        bc = "0x" + bc[2:]
    else:
        bc = "0x" + bc
    if not re.fullmatch(r"0x[0-9a-fA-F]+", bc) or len(bc) <= 2:
        return ""
    return bc


def _extract_precompiled_artifact(folder_dir: Path, meta: dict, preferred_name: str = "") -> tuple[str, list | None]:
    """Look for precompiled bytecode (and optional ABI) in contract.json, bytecode.txt, or artifact JSONs."""
    if isinstance(meta.get("bytecode"), str):
        bc = _normalize_bytecode(meta["bytecode"])
        if bc:
            return bc, meta.get("abi") if isinstance(meta.get("abi"), list) else None

    bc_file_candidates = []
    if meta.get("bytecodeFile"):
        bc_file_candidates.append(str(meta["bytecodeFile"]).strip())
    bc_file_candidates.extend(["bytecode.txt", "bytecode.hex"])
    for fname in bc_file_candidates:
        fpath = (folder_dir / fname).resolve()
        try:
            fpath.relative_to(folder_dir)
        except ValueError:
            continue
        if fpath.is_file():
            bc = _normalize_bytecode(fpath.read_text(encoding="utf-8", errors="ignore"))
            if bc:
                return bc, None

    json_candidates = []
    if meta.get("artifactFile"):
        json_candidates.append(str(meta["artifactFile"]).strip())
    if preferred_name:
        json_candidates.append(f"{preferred_name}.json")
    json_candidates.extend(["artifact.json", "compiled.json"])

    for jname in json_candidates:
        jpath = (folder_dir / jname).resolve()
        try:
            jpath.relative_to(folder_dir)
        except ValueError:
            continue
        if not jpath.is_file():
            continue
        try:
            data = _read_json_file(jpath)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        raw_bc = data.get("bytecode")
        if isinstance(raw_bc, dict):
            raw_bc = raw_bc.get("object")
        if not raw_bc and isinstance(data.get("data"), dict):
            raw_bc = (data["data"].get("bytecode") or {}).get("object")
        if isinstance(raw_bc, str):
            bc = _normalize_bytecode(raw_bc)
            if bc:
                abi = data.get("abi") if isinstance(data.get("abi"), list) else None
                return bc, abi
    return "", None


def _pick_solc_version(pragma: str) -> str:
    """Pick an appropriate solc version from pragma string."""
    matches = re.findall(r"0\.(\d+)\.(\d+)", pragma or "")
    if matches:
        minor, patch = int(matches[-1][0]), int(matches[-1][1])
        if minor == 8 and patch >= 20:
            return f"0.8.{patch}"
        if minor == 8:
            return f"0.8.{max(patch, 20)}"
        return f"0.{minor}.{patch}"
    return "0.8.20"


def _extract_constructor_state_mutability(abi: list | None) -> str:
    if not isinstance(abi, list):
        return "nonpayable"
    for item in abi:
        if isinstance(item, dict) and item.get("type") == "constructor":
            return str(item.get("stateMutability") or "nonpayable")
    return "nonpayable"


def compile_solidity_source(
    source_text: str,
    solc_version: str | None = None,
    filename: str = "Contract.sol",
) -> dict:
    """Compile arbitrary Solidity source in-memory for the Mini App IDE."""
    code = (source_text or "").strip()
    if not code:
        raise ValueError("Solidity source code is empty")
    if len(code.encode("utf-8")) > 200_000:
        raise ValueError("Solidity source exceeds 200 KB limit")

    try:
        import solcx
    except ImportError as exc:
        raise RuntimeError("py-solc-x is not installed on the server") from exc

    sol_info = _parse_solidity_info(code)
    requested_ver = (solc_version or "").strip()
    if requested_ver and requested_ver.lower() != "auto":
        if not re.fullmatch(r"0\.\d+\.\d+", requested_ver):
            raise ValueError(f"Invalid Solidity compiler version: {requested_ver}")
        version = requested_ver
    else:
        version = _pick_solc_version(sol_info.get("pragma", ""))

    installed = [str(v) for v in solcx.get_installed_solc_versions()]
    if version not in installed:
        logger.info("Installing solc %s for IDE compilation...", version)
        solcx.install_solc(version)

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "Contract.sol")
    if not safe_name.endswith(".sol"):
        safe_name += ".sol"

    standard_input = {
        "language": "Solidity",
        "sources": {
            safe_name: {"content": code},
        },
        "settings": {
            "optimizer": {"enabled": True, "runs": 200},
            "evmVersion": "paris",
            "outputSelection": {
                "*": {
                    "*": ["abi", "evm.bytecode.object"]
                }
            },
        },
    }

    try:
        compiled = solcx.compile_standard(
            standard_input,
            solc_version=version,
            allow_paths=[str(get_contracts_root())],
        )
    except Exception as exc:
        raise ValueError(str(exc)) from exc

    warnings = [
        err.get("formattedMessage") or err.get("message") or ""
        for err in (compiled.get("errors") or [])
        if err.get("severity") == "warning"
    ]

    contracts_out = (compiled.get("contracts") or {}).get(safe_name) or {}
    result_contracts: dict[str, dict] = {}
    for cname, cdata in contracts_out.items():
        raw_bc = ((cdata.get("evm") or {}).get("bytecode") or {}).get("object") or ""
        bc = _normalize_bytecode(raw_bc)
        if not bc:
            continue
        abi = cdata.get("abi") or []
        result_contracts[cname] = {
            "contractName": cname,
            "abi": abi,
            "bytecode": bc,
            "constructorInputs": _extract_constructor_inputs(abi),
            "constructorStateMutability": _extract_constructor_state_mutability(abi),
        }

    if not result_contracts:
        raise ValueError("Compilation produced no deployable contracts (empty bytecode)")

    primary = sol_info.get("name")
    if not primary or primary not in result_contracts:
        primary = list(result_contracts.keys())[-1]

    return {
        "primaryContract": primary,
        "contracts": result_contracts,
        "compiler": f"solc-{version}",
        "warnings": [w for w in warnings if w],
    }


def _extract_constructor_inputs(abi: list | None) -> list[dict]:
    if not isinstance(abi, list):
        return []
    for item in abi:
        if isinstance(item, dict) and item.get("type") == "constructor":
            return item.get("inputs") or []
    return []


def compile_contract_artifact(folder: str | None = None) -> dict:
    """Return {folder, contractName, abi, bytecode, constructorInputs, compiler} for deployment."""
    folder_name, folder_dir = _resolve_target_contract_dir(folder)
    if not folder_dir.exists() or not folder_dir.is_dir():
        raise FileNotFoundError(f"Contract folder '{folder_name}' not found")

    meta: dict = {}
    meta_path = folder_dir / "contract.json"
    if meta_path.is_file():
        loaded_meta = _read_json_file(meta_path)
        if isinstance(loaded_meta, dict):
            meta = loaded_meta

    sol_path = _find_solidity_file(folder_dir, preferred=meta.get("sourceFile"))
    sol_source = sol_path.read_text(encoding="utf-8") if sol_path else ""
    sol_info = _parse_solidity_info(sol_source) if sol_source else {}
    preferred_name = str(meta.get("name") or sol_info.get("name") or "")

    pre_bc, pre_abi = _extract_precompiled_artifact(folder_dir, meta, preferred_name=preferred_name)
    if pre_bc:
        abi = pre_abi or meta.get("abi") or sol_info.get("abi") or []
        return {
            "folder": folder_name,
            "contractName": preferred_name or folder_name,
            "abi": abi,
            "bytecode": pre_bc,
            "constructorInputs": _extract_constructor_inputs(abi),
            "compiler": "precompiled",
        }

    if not sol_path:
        raise FileNotFoundError(
            f"No .sol file or precompiled bytecode found in '{folder_name}'"
        )

    source_hash = hashlib.sha256(sol_source.encode("utf-8")).hexdigest()
    cache_key = f"{folder_dir}:{source_hash}"
    if cache_key in _COMPILE_CACHE:
        return dict(_COMPILE_CACHE[cache_key])

    cache_file = folder_dir / ".compiled_cache.json"
    if cache_file.is_file():
        try:
            cached = _read_json_file(cache_file)
            if isinstance(cached, dict) and cached.get("sourceHash") == source_hash and cached.get("bytecode"):
                _COMPILE_CACHE[cache_key] = cached
                return dict(cached)
        except Exception:
            pass

    try:
        import solcx
    except ImportError as exc:
        raise RuntimeError(
            "py-solc-x is not installed on the server and no precompiled bytecode was found."
        ) from exc

    version = _pick_solc_version(sol_info.get("pragma", ""))
    installed = [str(v) for v in solcx.get_installed_solc_versions()]
    if version not in installed:
        logger.info("Installing solc %s for contract compilation...", version)
        solcx.install_solc(version)

    standard_input = {
        "language": "Solidity",
        "sources": {
            sol_path.name: {"content": sol_source},
        },
        "settings": {
            "optimizer": {"enabled": True, "runs": 200},
            "evmVersion": "paris",
            "outputSelection": {
                "*": {
                    "*": ["abi", "evm.bytecode.object"]
                }
            },
        },
    }

    compiled = solcx.compile_standard(
        standard_input,
        solc_version=version,
        allow_paths=[str(folder_dir), str(get_contracts_root())],
    )

    contracts_out = (compiled.get("contracts") or {}).get(sol_path.name) or {}
    if not contracts_out:
        raise RuntimeError("Solidity compilation produced no contracts")

    target_contract_name = sol_info.get("name")
    if not target_contract_name or target_contract_name not in contracts_out:
        # Pick last contract with non-empty bytecode
        non_empty = [
            k for k, v in contracts_out.items()
            if ((v.get("evm") or {}).get("bytecode") or {}).get("object")
        ]
        target_contract_name = non_empty[-1] if non_empty else next(iter(contracts_out))

    contract_out = contracts_out[target_contract_name]
    raw_bytecode = ((contract_out.get("evm") or {}).get("bytecode") or {}).get("object") or ""
    bytecode = _normalize_bytecode(raw_bytecode)
    if not bytecode:
        raise RuntimeError(f"Compiled contract '{target_contract_name}' has empty bytecode (abstract?)")

    abi = contract_out.get("abi") or sol_info.get("abi") or []
    result = {
        "folder": folder_name,
        "contractName": target_contract_name,
        "abi": abi,
        "bytecode": bytecode,
        "constructorInputs": _extract_constructor_inputs(abi),
        "compiler": f"solc-{version}",
        "sourceHash": source_hash,
    }
    _COMPILE_CACHE[cache_key] = result
    try:
        cache_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return dict(result)


def save_deployment_to_folder(
    folder: str | None,
    chain_id: int,
    address: str,
    constructor_args: list | None = None,
    tx_hash: str = "",
    deployer_address: str = "",
    abi: list | None = None,
    contract_name: str = "",
) -> dict:
    """Persist deployed contract address and constructor arguments into contract.json."""
    folder_name, folder_dir = _resolve_target_contract_dir(folder)
    if not folder_dir.exists() or not folder_dir.is_dir():
        raise FileNotFoundError(f"Contract folder '{folder_name}' not found")

    meta_path = folder_dir / "contract.json"
    meta: dict = {}
    if meta_path.is_file():
        try:
            loaded = _read_json_file(meta_path)
            if isinstance(loaded, dict):
                meta = loaded
        except Exception:
            meta = {}

    net_info = get_network_info(chain_id)
    deployments = meta.get("deployments")
    if not isinstance(deployments, dict):
        deployments = {}

    dep_entry = {
        "address": address,
        "chainId": int(chain_id),
        "network": net_info["network"],
        "txHash": tx_hash,
        "deployerAddress": deployer_address,
        "constructorArgs": constructor_args or [],
    }
    deployments[str(chain_id)] = dep_entry
    meta["deployments"] = deployments

    if contract_name and (not meta.get("name") or meta.get("name") == "Default Contract"):
        meta["name"] = contract_name

    # Update top-level fields if empty or matching this chainId
    if not str(meta.get("address") or "").strip() or normalize_chain_id(meta.get("chainId"), meta.get("network")) == chain_id:
        meta["address"] = address
        meta["chainId"] = int(chain_id)
        meta["network"] = net_info["network"]
        meta["rpcUrl"] = net_info["rpcUrl"]
        if constructor_args is not None:
            meta["constructorArgs"] = constructor_args

    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    # Save ABI into abi.json if abi.json is missing or empty
    if isinstance(abi, list) and abi:
        abi_name = str(meta.get("abiFile") or "abi.json").strip()
        abi_path = (folder_dir / abi_name).resolve()
        try:
            abi_path.relative_to(folder_dir)
            should_write_abi = not abi_path.is_file()
            if not should_write_abi:
                existing = _read_json_file(abi_path)
                if not existing:
                    should_write_abi = True
            if should_write_abi:
                abi_path.write_text(json.dumps(abi, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    return meta


def load_contract(folder: str | None = None, chain_id: int | None = None) -> dict:
    """Load contract metadata, ABI, deployment status per network, and Solidity info."""
    folder_name, folder_dir = _resolve_target_contract_dir(folder)
    if not folder_dir.exists() or not folder_dir.is_dir():
        raise FileNotFoundError(f"Contract folder '{folder_name}' not found")

    meta: dict = {}
    meta_path = folder_dir / "contract.json"
    if meta_path.is_file():
        loaded_meta = _read_json_file(meta_path)
        if not isinstance(loaded_meta, dict):
            raise ValueError("contract.json must contain a JSON object")
        meta = loaded_meta

    sol_path = _find_solidity_file(folder_dir, preferred=meta.get("sourceFile"))
    sol_info: dict = {}
    if sol_path:
        sol_source = sol_path.read_text(encoding="utf-8")
        sol_info = _parse_solidity_info(sol_source)

    abi = meta.get("abi")
    abi_source = "contract.json" if isinstance(abi, list) and abi else ""
    abi_file_name = str(meta.get("abiFile") or "abi.json").strip()
    if not abi and abi_file_name:
        abi_path = (folder_dir / abi_file_name).resolve()
        try:
            abi_path.relative_to(folder_dir)
        except ValueError as exc:
            raise ValueError("abiFile escapes contract folder") from exc
        if abi_path.is_file():
            loaded_abi = _read_json_file(abi_path)
            if isinstance(loaded_abi, dict) and "abi" in loaded_abi:
                abi = loaded_abi["abi"]
            elif isinstance(loaded_abi, list):
                abi = loaded_abi
            else:
                raise ValueError(f"{abi_file_name} must contain a JSON array or an object with 'abi'")
            if abi:
                abi_source = abi_file_name

    if (not abi) and sol_info.get("abi"):
        abi = sol_info["abi"]
        abi_source = sol_path.name if sol_path else "sol"
    if abi is None:
        abi = []

    if not meta_path.is_file() and not sol_path and not (folder_dir / abi_file_name).is_file():
        raise FileNotFoundError(
            f"No contract.sol, contract.json, or {abi_file_name} found in '{folder_name}'"
        )

    default_chain_id = normalize_chain_id(meta.get("chainId"), meta.get("network")) or 56
    target_chain_id = normalize_chain_id(chain_id) or default_chain_id
    net_info = get_network_info(target_chain_id)

    deployments: dict[str, dict] = {}
    raw_deployments = meta.get("deployments")
    if isinstance(raw_deployments, dict):
        for k, v in raw_deployments.items():
            if isinstance(v, dict) and str(v.get("address") or "").strip():
                deployments[str(k)] = dict(v)

    top_address = str(meta.get("address") or sol_info.get("address") or "").strip()
    if top_address and str(default_chain_id) not in deployments:
        deployments[str(default_chain_id)] = {
            "address": top_address,
            "chainId": default_chain_id,
            "network": get_network_info(default_chain_id)["network"],
            "constructorArgs": meta.get("constructorArgs") if isinstance(meta.get("constructorArgs"), list) else [],
        }

    active_dep = deployments.get(str(target_chain_id), {})
    address = str(active_dep.get("address") or "").strip()
    constructor_args = active_dep.get("constructorArgs")
    if not isinstance(constructor_args, list):
        constructor_args = meta.get("constructorArgs") if isinstance(meta.get("constructorArgs"), list) else []

    skip_keys = ("abi", "abiFile", "sourceFile", "name", "address", "chainId", "network", "rpcUrl", "deployments", "bytecode", "bytecodeFile", "artifactFile")
    extra = {k: v for k, v in meta.items() if k not in skip_keys}
    name = str(meta.get("name") or sol_info.get("name") or folder_name)
    if sol_path and name == "Default Contract" and sol_info.get("name"):
        name = sol_info["name"]

    pre_bc, _ = _extract_precompiled_artifact(folder_dir, meta, preferred_name=name)
    can_deploy = bool(sol_path or pre_bc)

    result = {
        "folder": folder_name,
        "name": name,
        "address": address,
        "deployed": bool(re.fullmatch(r"0x[0-9a-fA-F]{40}", address)),
        "chainId": target_chain_id,
        "network": str(net_info["network"]),
        "networkName": str(net_info["name"]),
        "rpcUrl": str(meta.get("rpcUrl") if target_chain_id == default_chain_id and meta.get("rpcUrl") else net_info["rpcUrl"]),
        "explorerUrl": str(net_info["explorerUrl"]),
        "abi": abi,
        "abiSource": abi_source,
        "constructorInputs": _extract_constructor_inputs(abi),
        "constructorArgs": constructor_args,
        "deployerAddress": str(active_dep.get("deployerAddress") or ""),
        "txHash": str(active_dep.get("txHash") or ""),
        "deployments": deployments,
        "networks": {str(k): v for k, v in BSC_NETWORKS.items()},
        "canDeploy": can_deploy,
        "sourceFile": sol_path.name if sol_path else "",
        "sourceUrl": f"/api/contract/source?folder={folder_name}" if sol_path else "",
        "pragma": sol_info.get("pragma", ""),
        "contracts": sol_info.get("contracts", []),
        "meta": extra,
    }
    return result
