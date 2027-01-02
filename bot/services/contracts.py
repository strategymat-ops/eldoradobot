import json
import logging
import re
from pathlib import Path

from bot.config import CONTRACTS_DIR, CONTRACT_FOLDER

logger = logging.getLogger(__name__)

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


def load_contract(folder: str | None = None) -> dict:
    """Load contract metadata, ABI, and Solidity info from the selected folder."""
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

    skip_keys = ("abi", "abiFile", "sourceFile", "name", "address", "chainId", "network", "rpcUrl")
    extra = {k: v for k, v in meta.items() if k not in skip_keys}
    address = str(meta.get("address") or sol_info.get("address") or "").strip()
    name = str(meta.get("name") or sol_info.get("name") or folder_name)
    if sol_path and name == "Default Contract" and sol_info.get("name"):
        name = sol_info["name"]

    result = {
        "folder": folder_name,
        "name": name,
        "address": address,
        "chainId": meta.get("chainId", 56),
        "network": str(meta.get("network") or "bsc"),
        "rpcUrl": str(meta.get("rpcUrl") or "https://bsc-dataseed.binance.org"),
        "abi": abi,
        "abiSource": abi_source,
        "sourceFile": sol_path.name if sol_path else "",
        "sourceUrl": f"/api/contract/source?folder={folder_name}" if sol_path else "",
        "pragma": sol_info.get("pragma", ""),
        "contracts": sol_info.get("contracts", []),
        "meta": extra,
    }
    return result
