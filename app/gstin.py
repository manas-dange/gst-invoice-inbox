"""GSTIN format, state code, and mod-36 checksum utilities."""

import re

GSTIN_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_REGEX = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

STATE_CODES: dict[str, str] = {
    "01": "Jammu & Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "26": "Dadra & Nagar Haveli and Daman & Diu",
    "27": "Maharashtra",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman & Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
}


def compute_gstin_checksum(prefix14: str) -> str:
    """Compute the 15th mod-36 check character for a 14-character GSTIN prefix."""
    total = 0
    for idx, ch in enumerate(prefix14.upper()):
        code_point = GSTIN_ALPHABET.index(ch)
        factor = 1 if idx % 2 == 0 else 2
        product = code_point * factor
        total += (product // 36) + (product % 36)
    check_code = (36 - (total % 36)) % 36
    return GSTIN_ALPHABET[check_code]


def make_valid_gstin(state_code: str, pan: str, entity: str = "1") -> str:
    """Build a valid-format 15-character GSTIN with a valid mod-36 check digit."""
    prefix14 = f"{state_code}{pan.upper()}{entity.upper()}Z"
    return prefix14 + compute_gstin_checksum(prefix14)


def is_valid_gstin(gstin: str) -> tuple[bool, str]:
    """Validate GSTIN format, state code, and mod-36 checksum.

    Returns (True, '') if valid, or (False, reason) if invalid.
    """
    cleaned = (gstin or "").strip().upper()
    if len(cleaned) != 15:
        return False, f"GSTIN '{cleaned}' must be 15 characters (got {len(cleaned)})."
    if not GSTIN_REGEX.match(cleaned):
        return False, f"GSTIN '{cleaned}' does not match standard format (2-digit state + 10-char PAN + entity + Z + check digit)."
    state = cleaned[:2]
    if state not in STATE_CODES:
        return False, f"GSTIN '{cleaned}' has unknown state code '{state}'."
    expected = compute_gstin_checksum(cleaned[:14])
    if cleaned[14] != expected:
        return False, f"GSTIN '{cleaned}' failed checksum: expected '{expected}', got '{cleaned[14]}'."
    return True, ""
