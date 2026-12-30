"""anpay amounts are integer minor units (150000 = LKR 1,500.00). Never use floats for money."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterable, Mapping, Optional, Union

from .errors import AnpayError

_EXPONENTS = {"LKR": 2, "USD": 2}


class Money:
    @staticmethod
    def exponent(currency: str) -> int:
        try:
            return _EXPONENTS[str(currency).upper()]
        except KeyError:
            raise AnpayError(f"Unsupported currency {currency}.", "unsupported_currency") from None

    @staticmethod
    def to_minor(amount: Union[str, int, Decimal], currency: str) -> int:
        """``"1500.00"``, ``1500`` or ``Decimal("1500")`` → 150000"""
        exp = Money.exponent(currency)
        s = (format(amount, "f") if isinstance(amount, Decimal) else str(amount)).strip()
        m = re.fullmatch(r"([0-9]+)(?:\.([0-9]+))?", s)
        if not m or len(m[2] or "") > exp:
            raise AnpayError(f"Invalid amount {s} for {currency}.", "amount_invalid")
        return int(m[1] + (m[2] or "").ljust(exp, "0"))

    @staticmethod
    def to_decimal(minor: int, currency: str) -> str:
        """150000 → ``"1500.00"``"""
        exp = Money.exponent(currency)
        digits = str(abs(int(minor))).rjust(exp + 1, "0")
        return ("-" if minor < 0 else "") + (f"{digits[:-exp]}.{digits[-exp:]}" if exp else digits)

    @staticmethod
    def format(minor: int, currency: str) -> str:
        """150000 → ``"LKR 1,500.00"``"""
        whole, _, frac = Money.to_decimal(minor, currency).partition(".")
        sign, whole = ("-", whole[1:]) if whole.startswith("-") else ("", whole)
        return f"{str(currency).upper()} {sign}{int(whole):,}" + (f".{frac}" if frac else "")


def _integer(value: Any) -> Optional[int]:
    """The value as an int, or None when it is not a whole number."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = int(value)
        return n if isinstance(value, str) or n == value else None
    except (TypeError, ValueError, OverflowError):
        return None


class LineItems:
    """Optional checkout line items. anpay shows them on its own pages only, never to a gateway."""

    MAX = 100
    NAME_MAX = 120

    @staticmethod
    def fit(items: Optional[Iterable[Mapping[str, Any]]], amount: int) -> Optional[list[dict[str, Any]]]:
        """Clean ``[{name, quantity, unit_amount}]`` and check that it adds up to ``amount``.

        A few minor units of per-line rounding become a "Rounding" line. Anything further off, or nothing
        usable, returns None: the checkout then goes with its description only, so a payment is never blocked.
        """
        out: list[dict[str, Any]] = []
        for i in items or []:
            name = " ".join(re.sub(r"<[^>]*>", "", str(i.get("name") or "")).split())
            qty = _integer(i.get("quantity", 1))
            unit = _integer(i.get("unit_amount"))
            if not name or qty is None or qty < 1 or not unit:
                continue
            out.append({"name": name[:LineItems.NAME_MAX], "quantity": min(qty, 100000), "unit_amount": unit})
        if not out or len(out) > LineItems.MAX:
            return None
        diff = amount - sum(line["quantity"] * line["unit_amount"] for line in out)
        if diff:
            if abs(diff) > len(out) or len(out) >= LineItems.MAX:
                return None
            out.append({"name": "Rounding", "quantity": 1, "unit_amount": diff})
        return out
