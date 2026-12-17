"""Spreadsheet pipeline: XLSX / XLS / CSV, multi-sheet, header-row detection."""
import pandas as pd

from .types import CorruptFileError, ExtractedContent, PageContent


def extract_spreadsheet(path, subtype: str) -> ExtractedContent:
    try:
        if subtype == "csv":
            sheets = {"csv": _read_csv(path)}
        else:
            engine = "openpyxl" if subtype == "xlsx" else "xlrd"
            sheets = pd.read_excel(path, sheet_name=None, header=None, engine=engine, dtype=object)
    except Exception as e:
        raise CorruptFileError("cannot parse spreadsheet: file is damaged or unsupported") from e

    out = ExtractedContent(file_type="spreadsheet")
    for idx, (name, raw) in enumerate(sheets.items(), start=1):
        df = _promote_header(raw)
        if df.empty:
            out.warnings.append(f"sheet '{name}' is empty")
            continue
        rows = [
            {str(k): _clean(v) for k, v in r.items()} for r in df.to_dict(orient="records")
        ]
        out.tables[str(name)] = rows
        out.pages.append(
            PageContent(page=idx, label=str(name), method="spreadsheet", text=_to_text(df))
        )
    if not out.pages:
        raise CorruptFileError("spreadsheet contains no data")
    return out


def _read_csv(path) -> pd.DataFrame:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return pd.read_csv(path, header=None, sep=None, engine="python", dtype=object, encoding=enc)
        except UnicodeDecodeError:
            continue
    raise CorruptFileError("cannot decode CSV encoding")


def _promote_header(raw: pd.DataFrame) -> pd.DataFrame:
    """Use the first row with >=2 non-null cells as header (skips title rows)."""
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty:
        return raw
    header_idx = 0
    for i in range(min(len(raw), 15)):
        if raw.iloc[i].notna().sum() >= max(2, int(raw.shape[1] * 0.5)):
            header_idx = i
            break
    header = [
        str(h).strip() if pd.notna(h) else f"col_{j}" for j, h in enumerate(raw.iloc[header_idx])
    ]
    df = raw.iloc[header_idx + 1 :].copy()
    df.columns = _dedupe(header)
    return df.dropna(how="all").reset_index(drop=True)


def _dedupe(cols: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for c in cols:
        n = seen.get(c, 0)
        seen[c] = n + 1
        out.append(c if n == 0 else f"{c}_{n}")
    return out


def _clean(v):
    if pd.isna(v):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _to_text(df: pd.DataFrame) -> str:
    lines = [" | ".join(map(str, df.columns))]
    for _, r in df.iterrows():
        lines.append(" | ".join("" if pd.isna(v) else str(v) for v in r))
    return "\n".join(lines)
