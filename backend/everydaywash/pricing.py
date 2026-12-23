"""Order totals: line amounts, minimum charges, express surcharge, discounts and tax.

Each line carries its own tax rate (0 when the service isn't taxed), so a shop can have several rates. The
surcharge and discount are spread over the lines in proportion to their amounts, then tax is worked out per
rate. When the shop's prices include tax, the total stays as priced and the tax inside it is shown; otherwise
the tax is added on top.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from fastapi import HTTPException

from everydaywash.locale_data import money

ZERO = Decimal(0)


@dataclass
class Line:
    name: str
    unit: str
    qty: Decimal
    unit_price: Decimal
    min_qty: Decimal | None = None
    tax_rate: Decimal = ZERO  # percent
    charged_qty: Decimal = ZERO
    amount: Decimal = ZERO


@dataclass
class Totals:
    lines: list[Line] = field(default_factory=list)
    subtotal: Decimal = ZERO
    surcharge: Decimal = ZERO
    discount: Decimal = ZERO
    tax: Decimal = ZERO
    total: Decimal = ZERO
    taxes: dict[str, Decimal] = field(default_factory=dict)  # rate -> tax at that rate

    @property
    def gross(self) -> Decimal:
        return self.subtotal + self.surcharge


def compute(lines: list[Line], currency: str, *, surcharge_percent=ZERO, surcharge_flat=ZERO, discount=ZERO,
            prices_include_tax: bool = True) -> Totals:
    t = Totals(lines=lines)
    for ln in lines:
        if ln.qty <= 0:
            raise HTTPException(422, f"{ln.name}: the quantity must be more than zero.")
        ln.charged_qty = max(ln.qty, ln.min_qty) if ln.min_qty else ln.qty
        ln.amount = money(ln.charged_qty * ln.unit_price, currency)
    t.subtotal = sum((ln.amount for ln in lines), ZERO)
    t.surcharge = money(t.subtotal * Decimal(surcharge_percent) / 100 + Decimal(surcharge_flat), currency) if lines else ZERO
    discount = money(discount or 0, currency)
    if discount < 0:
        raise HTTPException(422, "The discount can't be negative.")
    if discount > t.gross:
        raise HTTPException(422, "The discount can't be more than the order.")
    t.discount = discount
    net = t.gross - discount
    factor = (net / t.subtotal) if t.subtotal else ZERO
    by_rate: dict[Decimal, Decimal] = {}
    for ln in lines:
        if ln.tax_rate:
            by_rate[Decimal(ln.tax_rate)] = by_rate.get(Decimal(ln.tax_rate), ZERO) + ln.amount * factor
    for rate, base in by_rate.items():
        r = rate / 100
        tax = base - base / (1 + r) if prices_include_tax else base * r
        t.taxes[str(rate.normalize())] = money(tax, currency)
    t.tax = sum(t.taxes.values(), ZERO)
    t.total = money(net if prices_include_tax else net + t.tax, currency)
    return t
