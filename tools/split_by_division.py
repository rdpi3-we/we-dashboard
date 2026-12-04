"""
Split EngagementMasterSS.xlsx into per-division Excel files.

Each output file contains only the 'rating2' and 'comment' sheets,
filtered to rows where current_division matches the target division.

A file is written only for a division that has a row in the NEWEST month of the
window (_active_divisions).  A division whose last respondent left earlier
(e.g. an abolished division) gets no file, even if its leavers' rows still fall
inside the 12-month window.

Leave members (leave == "leave") whose current_division is empty (rows that
Admin GAS cleared before 2026-09-06) are included in the file of the division
they have in members.yaml, so that the WE-Dashboard checkbox
"転属・退職メンバーを含む" can display them.  This applies only to divisions that
get a file.

Rows with no division in either current_division or members.yaml are skipped.
Each output file is encrypted with a password read from .streamlit/secrets.toml.

Only the latest MONTHS_WINDOW (12) months are written out.  The window is
derived from the newest (year, month) present in rating2 — not from the clock —
so a standalone run produces the same result as one driven by monthly_update.py.
The same window is applied to the comment sheet so both stay aligned.

Output: EngagementData-{division}.xlsx
"""

import io
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore[no-redef]

import msoffcrypto
import pandas as pd
import yaml

_SECRETS_FILE = Path(__file__).resolve().parent.parent / ".streamlit" / "secrets.toml"
_MEMBERS_YAML = Path(__file__).resolve().parent.parent / "config" / "members.yaml"

SOURCE_FILE = Path(__file__).parent.parent / "Engagement Master.xlsx"
OUTPUT_DIR = Path(__file__).parent.parent
SHEETS = ["rating2", "comment"]

# Number of trailing months kept in the per-division files.
MONTHS_WINDOW = 12


def _load_password() -> str:
    if _SECRETS_FILE.exists():
        with open(_SECRETS_FILE, "rb") as f:
            secrets = tomllib.load(f)
        pwd = secrets.get("EXCEL_PASSWORD")
        if pwd:
            return pwd
    raise FileNotFoundError(
        f"EXCEL_PASSWORD not found in {_SECRETS_FILE}. "
        "Please set it in .streamlit/secrets.toml."
    )


def _load_leave_division_map() -> dict[str, str]:
    """
    Return {mail_address: division} for members with leave == "leave".

    Admin GAS clears current_division for leave members, so we use
    members.yaml as the source of truth for their division.
    """
    if not _MEMBERS_YAML.exists():
        print(f"  Warning: {_MEMBERS_YAML} not found — leave members will not be included.")
        return {}

    with open(_MEMBERS_YAML, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    result = {}
    for member in data.get("members", []):
        if member.get("leave") == "leave":
            addr = member.get("mail_address", "").strip()
            div = member.get("division", "").strip()
            if addr and div:
                result[addr] = div
    return result


def _normalize_str_col(series: pd.Series) -> pd.Series:
    """Strip leading/trailing whitespace and normalize empty strings to NaN."""
    return series.astype(str).str.strip().replace({"nan": pd.NA, "": pd.NA})


def _month_index(year: pd.Series, month: pd.Series) -> pd.Series:
    """Collapse (year, month) into one monotonically increasing integer.

    Comparing on this index keeps the window correct across the year boundary
    (2025-09 .. 2026-08) without any date parsing.  Non-numeric values become
    NaN and are therefore excluded by the .between() test in _apply_window().
    """
    return pd.to_numeric(year, errors="coerce") * 12 + pd.to_numeric(month, errors="coerce")


def _ym_label(index: float) -> str:
    """Render a month index produced by _month_index() back as 'YYYY-MM'."""
    year, month = divmod(int(index) - 1, 12)
    return f"{year}-{month + 1:02d}"


def _recent_window(df: pd.DataFrame, months: int = MONTHS_WINDOW):
    """Return the (first, last) month index of the latest `months` months.

    Returns None when the window cannot be determined (missing year/month
    columns, or no numeric values), in which case no filtering is applied.
    """
    if not {"year", "month"} <= set(df.columns):
        return None
    index = _month_index(df["year"], df["month"]).dropna()
    if index.empty:
        return None
    last = int(index.max())
    return last - months + 1, last


def _apply_window(df: pd.DataFrame, window) -> pd.DataFrame:
    """Keep only rows whose (year, month) falls inside `window`."""
    if window is None or not {"year", "month"} <= set(df.columns):
        return df
    first, last = window
    return df[_month_index(df["year"], df["month"]).between(first, last)].copy()


def _active_divisions(rating2: pd.DataFrame) -> list[str]:
    """Divisions that have a rating2 row in the NEWEST month, in first-seen order
    (blank/NaN dropped).

    "Has a respondent now" is what decides whether a division gets a file: rows of
    people who left earlier (an abolished division's leavers) stay inside the
    12-month window but must not create a file of their own.  Without year/month
    columns (or with no numeric month) every row counts.

    Expects a frame whose current_division was already normalized and windowed.
    """
    if {"year", "month"} <= set(rating2.columns):
        index = _month_index(rating2["year"], rating2["month"])
        if index.notna().any():
            rating2 = rating2[index == index.max()]
    return rating2["current_division"].dropna().unique().tolist()


def list_active_divisions(source: Path = SOURCE_FILE, months: int = MONTHS_WINDOW) -> list[str]:
    """The divisions split_by_division() writes an EngagementData-<division>.xlsx for:
    those with a row in the newest month of the window (see _active_divisions).

    Reads only rating2's year/month/current_division and applies the same
    normalization and the same MONTHS_WINDOW as split_by_division(). Other tools
    (generate_member_yaml.py: which divisions' members.yaml entries are kept) call
    this so that "a division that gets a data file" has a single definition.
    """
    df = pd.read_excel(source, sheet_name="rating2",
                       usecols=lambda c: c in ("year", "month", "current_division"))
    if "current_division" not in df.columns:
        return []
    df["current_division"] = _normalize_str_col(df["current_division"])
    df = _apply_window(df, _recent_window(df, months))
    return _active_divisions(df)


def split_by_division(source: Path = SOURCE_FILE) -> None:
    password = _load_password()

    # Load both sheets up front
    data: dict[str, pd.DataFrame] = {
        sheet: pd.read_excel(source, sheet_name=sheet) for sheet in SHEETS
    }

    # Normalize key string columns to eliminate whitespace mismatches that
    # silently exclude rows from the division filter (e.g. "設計部門 " != "設計部門").
    for sheet in SHEETS:
        for col in ["current_division", "mail_address"]:
            if col in data[sheet].columns:
                data[sheet][col] = _normalize_str_col(data[sheet][col])

    # Keep only the latest MONTHS_WINDOW months.  The window is taken from
    # rating2 and applied to comment as well, so the two sheets never end up
    # covering different periods.
    window = _recent_window(data["rating2"])
    if window is None:
        print("  Warning: rating2 に year/month が無いため期間の絞り込みを行いません。")
    else:
        first, last = window
        print(f"Keeping the latest {MONTHS_WINDOW} months: "
              f"{_ym_label(first)} 〜 {_ym_label(last)}")
        for sheet in SHEETS:
            before = len(data[sheet])
            data[sheet] = _apply_window(data[sheet], window)
            print(f"  {sheet}: {before} → {len(data[sheet])} 行")

    # Derive division list from active members in rating2 (drop nulls/empty)
    active_divisions = _active_divisions(data["rating2"])

    # Load leave member → division mapping from members.yaml
    leave_div_map = _load_leave_division_map()
    leave_divisions = set(leave_div_map.values())
    leave_count = len(leave_div_map)
    print(f"Found {len(active_divisions)} active division(s) in the newest month: {active_divisions}")
    print(f"Found {leave_count} leave member(s) in members.yaml across "
          f"{len(leave_divisions)} division(s): {sorted(leave_divisions)}")
    # A division with no respondent in the newest month (e.g. abolished) gets no file,
    # even when members.yaml lists its leavers or its leavers' rows are inside the window.
    inactive = sorted((set(data["rating2"]["current_division"].dropna()) | leave_divisions)
                      - set(active_divisions))
    if inactive:
        print(f"  No file for division(s) with no row in the newest month: {inactive}")

    for division in active_divisions:
        out_path = OUTPUT_DIR / f"EngagementData-{division}.xlsx"

        # Addresses of leave members belonging to this division
        leave_addrs = {addr for addr, div in leave_div_map.items() if div == division}

        # Rows of this division, per sheet
        per_sheet: dict[str, pd.DataFrame] = {}
        for sheet in SHEETS:
            df = data[sheet]
            # Active members in this division
            active_mask = df["current_division"] == division
            # Leave members whose division (per members.yaml) is this division
            leave_mask = df["mail_address"].isin(leave_addrs) if "mail_address" in df.columns else pd.Series(False, index=df.index)
            filtered = df[active_mask | leave_mask].copy()
            # Sort chronologically so the latest row is always last
            sort_cols = [c for c in ["year", "month"] if c in filtered.columns]
            if sort_cols:
                filtered = filtered.sort_values(sort_cols, kind="stable").reset_index(drop=True)
            per_sheet[sheet] = filtered

        # A division that only survives through members.yaml (no rows in the window)
        # must not produce an empty data file (e.g. an abolished division's leavers).
        if all(len(frame) == 0 for frame in per_sheet.values()):
            print(f"  Skipped: {division} (no rows in the latest {MONTHS_WINDOW} months — "
                  f"no EngagementData file written)")
            continue

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            for sheet in SHEETS:
                per_sheet[sheet].to_excel(writer, sheet_name=sheet, index=False)

        buf.seek(0)
        with open(out_path, "wb") as f:
            office_file = msoffcrypto.OfficeFile(buf)
            office_file.encrypt(password, f)

        active_rows = int((data["rating2"]["current_division"] == division).sum())
        leave_rows = int(data["rating2"]["mail_address"].isin(leave_addrs).sum()) if "mail_address" in data["rating2"].columns else 0
        print(f"  Written: {out_path.name}  "
              f"(rating2: {active_rows} active + {leave_rows} leave rows)")

    print("Done.")


if __name__ == "__main__":
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else SOURCE_FILE
    split_by_division(source)
