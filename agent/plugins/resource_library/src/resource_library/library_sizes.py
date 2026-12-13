"""Pure legacy library size parser; no store or runtime initialization."""

def parse_size_bytes(size) -> int:
    """把人类可读大小（'1024.0 KB' / '1.5 MB' / '512' / '2GB'）解析为字节；失败返回 0。"""
    import re
    if size is None:
        return 0
    s = str(size).strip()
    if not s:
        return 0
    m = re.match(r"^([\d.]+)\s*([KMGT]?i?B)?$", s, re.IGNORECASE)
    if not m:
        try:
            return int(float(s))
        except (TypeError, ValueError):
            return 0
    try:
        num = float(m.group(1))
    except ValueError:
        return 0
    unit = (m.group(2) or "B").upper()
    mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4,
            "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4}
    return int(num * mult.get(unit, 1))

