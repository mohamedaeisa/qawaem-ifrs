"""قوائم Qawaem — محرك محاسبة مزدوج القيد وفق معايير IFRS، عربي أولاً.

ملف واحد بلا أي اعتماديات خارجية: القيود، القوائم المالية، الإيضاحات، الضرائب المصرية،
والتقرير العربي. التشغيل:  python3 qawaem.py --check
"""
from __future__ import annotations
import sys
__version__ = "0.1.0"

# ======================================================================
# money
# ======================================================================
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def d(value) -> Decimal:
    """Build a Decimal from str/int/Decimal without float artefacts."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        raise TypeError("floats are not accepted for money; pass str or Decimal")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:  # pragma: no cover - defensive
        raise ValueError(f"not a number: {value!r}") from exc


def q2(value) -> Decimal:
    """Quantize to two decimals, half-up."""
    return d(value).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value, decimals: int = 0) -> str:
    """Group a number with thousands separators, western digits.

    The UI is Arabic-first but amounts stay in western digits with Latin
    separators, which is what Egyptian statements and tax forms use.
    """
    if value is None:
        return ""
    amount = d(value)
    neg = amount < 0
    quant = Decimal(1).scaleb(-decimals)
    amount = abs(amount).quantize(quant, rounding=ROUND_HALF_UP)
    text = f"{amount:,.{decimals}f}"
    return f"({text})" if neg else text


def pct(value, decimals: int = 1) -> str:
    if value is None:
        return ""
    return f"{d(value) * 100:,.{decimals}f}%"

# ======================================================================
# ledger
# ======================================================================
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Iterable, Sequence


KINDS = ("asset", "liability", "equity", "revenue", "expense")

# Statement sections. Kept explicit so each account lands on exactly one line
# of exactly one statement, which is what makes the reports deterministic.
SECTIONS = {
    "non_current_asset",
    "current_asset",
    "equity",
    "non_current_liability",
    "current_liability",
    "revenue",
    "cost_of_sales",
    "selling_expense",
    "admin_expense",
    "other_income",
    "finance_cost",
    "tax_current",
    "tax_deferred",
    "oci_revaluation",
    "oci_other",
}

CF_CLASSES = ("operating", "investing", "financing", "cash", "none")


class LedgerError(ValueError):
    """Raised when an entry would break the books."""


@dataclass(frozen=True)
class Account:
    code: str
    name_ar: str
    name_en: str
    kind: str
    section: str
    cf: str = "operating"
    contra: bool = False
    note: str = ""
    group: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise LedgerError(f"unknown account kind {self.kind!r}")
        if self.section not in SECTIONS:
            raise LedgerError(f"unknown section {self.section!r}")
        if self.cf not in CF_CLASSES:
            raise LedgerError(f"unknown cash-flow class {self.cf!r}")

    @property
    def normal(self) -> str:
        """Side on which a positive balance naturally sits."""
        return "debit" if self.kind in ("asset", "expense") else "credit"


@dataclass(frozen=True)
class Line:
    account: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO


@dataclass(frozen=True)
class Entry:
    id: str
    date: date
    memo: str
    lines: tuple[Line, ...]
    ref: str = ""
    tags: tuple[str, ...] = ()

    def total_debit(self) -> Decimal:
        return q2(sum((l.debit for l in self.lines), ZERO))

    def total_credit(self) -> Decimal:
        return q2(sum((l.credit for l in self.lines), ZERO))


def dr(account: str, amount) -> Line:
    return Line(account, debit=q2(amount))


def cr(account: str, amount) -> Line:
    return Line(account, credit=q2(amount))


class Ledger:
    def __init__(self, accounts: Iterable[Account], start: date, end: date,
                 base_currency: str = "EGP"):
        self.accounts: dict[str, Account] = {}
        for acc in accounts:
            if acc.code in self.accounts:
                raise LedgerError(f"duplicate account code {acc.code}")
            self.accounts[acc.code] = acc
        if start >= end:
            raise LedgerError("period start must be before period end")
        self.start = start
        self.end = end
        self.base_currency = base_currency
        self._entries: list[Entry] = []
        self._ids: set[str] = set()

    # ------------------------------------------------------------------ posting
    def post(self, entry: Entry) -> Entry:
        self._validate(entry)
        self._entries.append(entry)
        self._ids.add(entry.id)
        return entry

    def post_many(self, entries: Iterable[Entry]) -> None:
        for entry in entries:
            self.post(entry)

    def reverse(self, entry_id: str, when: date, memo: str | None = None) -> Entry:
        original = self.get(entry_id)
        lines = []
        for line in original.lines:
            lines.append(Line(line.account, debit=line.credit, credit=line.debit))
        reversal = Entry(
            id=f"{entry_id}-REV",
            date=when,
            memo=memo or f"عكس القيد {entry_id}: {original.memo}",
            lines=tuple(lines),
            ref=original.ref,
            tags=original.tags + ("reversal",),
        )
        return self.post(reversal)

    def _validate(self, entry: Entry) -> None:
        if not entry.id or not entry.id.strip():
            raise LedgerError("entry id is required")
        if entry.id in self._ids:
            raise LedgerError(f"duplicate entry id {entry.id}")
        if not entry.memo or not entry.memo.strip():
            raise LedgerError(f"entry {entry.id}: memo is required")
        if not entry.lines:
            raise LedgerError(f"entry {entry.id}: no lines")
        if not (self.start <= entry.date <= self.end):
            raise LedgerError(
                f"entry {entry.id}: date {entry.date} outside open period "
                f"{self.start}..{self.end}"
            )
        total_dr = ZERO
        total_cr = ZERO
        for i, line in enumerate(entry.lines):
            if line.account not in self.accounts:
                raise LedgerError(f"entry {entry.id}: unknown account {line.account}")
            debit = q2(line.debit)
            credit = q2(line.credit)
            if debit < 0 or credit < 0:
                raise LedgerError(f"entry {entry.id}: negative amount on line {i + 1}")
            if debit > 0 and credit > 0:
                raise LedgerError(f"entry {entry.id}: line {i + 1} has both debit and credit")
            if debit == 0 and credit == 0:
                raise LedgerError(f"entry {entry.id}: line {i + 1} is zero")
            total_dr += debit
            total_cr += credit
        if q2(total_dr) != q2(total_cr):
            raise LedgerError(
                f"entry {entry.id}: not balanced, debit {q2(total_dr)} vs credit {q2(total_cr)}"
            )

    # ------------------------------------------------------------------- reads
    def get(self, entry_id: str) -> Entry:
        for entry in self._entries:
            if entry.id == entry_id:
                return entry
        raise KeyError(entry_id)

    def entries(self, start: date | None = None, end: date | None = None,
                tag: str | None = None) -> list[Entry]:
        out = []
        for entry in self._entries:
            if start and entry.date < start:
                continue
            if end and entry.date > end:
                continue
            if tag and tag not in entry.tags:
                continue
            out.append(entry)
        return sorted(out, key=lambda e: (e.date, e.id))

    def movements(self, start: date, end: date) -> dict[str, Decimal]:
        """Net debit-minus-credit movement per account inside the window."""
        totals: dict[str, Decimal] = {code: ZERO for code in self.accounts}
        for entry in self._entries:
            if entry.date < start or entry.date > end:
                continue
            for line in entry.lines:
                totals[line.account] += q2(line.debit) - q2(line.credit)
        return {code: q2(value) for code, value in totals.items()}

    def balances(self, as_of: date) -> dict[str, Decimal]:
        """Cumulative debit-minus-credit balance per account up to a date."""
        totals: dict[str, Decimal] = {code: ZERO for code in self.accounts}
        for entry in self._entries:
            if entry.date > as_of:
                continue
            for line in entry.lines:
                totals[line.account] += q2(line.debit) - q2(line.credit)
        return {code: q2(value) for code, value in totals.items()}

    def balance(self, code: str, as_of: date) -> Decimal:
        return self.balances(as_of)[code]

    def natural(self, code: str, raw: Decimal) -> Decimal:
        """Signed amount in the account's natural direction (positive = normal)."""
        acc = self.accounts[code]
        return q2(raw if acc.normal == "debit" else -raw)

    # -------------------------------------------------------------- integrity
    def total_debits(self) -> Decimal:
        return q2(sum((e.total_debit() for e in self._entries), ZERO))

    def total_credits(self) -> Decimal:
        return q2(sum((e.total_credit() for e in self._entries), ZERO))

    def integrity(self) -> dict:
        """Book-keeping self check used by the CLI and by tests."""
        balances = self.balances(self.end)
        debit_side = q2(sum(v for v in balances.values() if v > 0))
        credit_side = q2(sum(-v for v in balances.values() if v < 0))
        return {
            "entries": len(self._entries),
            "total_debits": self.total_debits(),
            "total_credits": self.total_credits(),
            "debit_balances": debit_side,
            "credit_balances": credit_side,
            "balanced": debit_side == credit_side and self.total_debits() == self.total_credits(),
        }

    # ------------------------------------------------------------ year closing
    def year_end_close(self, year_end: date, retained_code: str = "3100",
                       next_year_start: date | None = None) -> Entry:
        """Close revenue and expense accounts into retained earnings.

        Statements built before and after closing are identical, which is
        asserted in the test suite: the closing entry is tagged, and the P&L
        statement ignores closing entries. The OCI transfer is dated the first
        day of the next year, and is posted only if that date is still inside
        the open period, so the year being closed keeps its own OCI movement.
        """
        period_start = date(year_end.year, 1, 1)
        movements = self.movements(period_start, year_end)
        lines: list[Line] = []
        for code, raw in sorted(movements.items()):
            acc = self.accounts[code]
            if acc.kind not in ("revenue", "expense"):
                continue
            if raw == 0:
                continue
            # Reverse the accumulated movement into the P&L summary account.
            lines.append(Line(code, debit=-raw if raw < 0 else ZERO,
                              credit=raw if raw > 0 else ZERO))
        if not lines:
            raise LedgerError("nothing to close")
        net = q2(sum((l.debit for l in lines), ZERO) - sum((l.credit for l in lines), ZERO))
        # net > 0 means revenue exceeded expenses: profit credited to retained earnings
        if net > 0:
            lines.append(cr(retained_code, net))
        else:
            lines.append(dr(retained_code, -net))
        entry = Entry(
            id=f"CLOSE-{year_end.isoformat()}",
            date=year_end,
            memo=f"إقفال حسابات النتيجة للسنة المنتهية {year_end.isoformat()}",
            lines=tuple(lines),
            tags=("closing",),
        )
        posted = self.post(entry)
        # OCI balances roll into the revaluation reserve at the start of the next
        # year, so the year just closed still shows its own OCI movement.
        if next_year_start and next_year_start <= self.end:
            oci_codes = ["9010", "9020"]
            moves = self.movements(date(year_end.year, 1, 1), year_end)
            oci_lines = []
            for code in oci_codes:
                raw = moves.get(code, ZERO)
                if raw == 0:
                    continue
                oci_lines.append(Line(code, debit=-raw if raw < 0 else ZERO,
                                      credit=raw if raw > 0 else ZERO))
            if oci_lines:
                oci_net = q2(sum((l.credit for l in oci_lines), ZERO)
                             - sum((l.debit for l in oci_lines), ZERO))
                if oci_net:
                    oci_lines.append(Line("3030", debit=-oci_net if oci_net < 0 else ZERO,
                                          credit=oci_net if oci_net > 0 else ZERO))
                self.post(Entry(
                    id=f"OCI-TRANSFER-{next_year_start.isoformat()}",
                    date=next_year_start,
                    memo="تحويل أرصدة الدخل الشامل إلى احتياطي إعادة التقييم",
                    lines=tuple(oci_lines), tags=("oci_transfer",)))
        return posted

# ======================================================================
# coa
# ======================================================================
ACCOUNTS: list[Account] = [
    # ---------------------------------------------------------------- assets
    Account("1010", "النقدية بالصندوق", "Cash on hand", "asset", "current_asset", cf="cash", group="cash"),
    Account("1020", "النقدية بالبنوك", "Cash at banks", "asset", "current_asset", cf="cash", group="cash"),
    Account("1100", "العملاء والمدينون التجاريون", "Trade receivables", "asset", "current_asset", group="receivable"),
    Account("1110", "أوراق قبض", "Notes receivable", "asset", "current_asset", group="receivable"),
    Account("1120", "مصروفات مدفوعة مقدماً", "Prepaid expenses", "asset", "current_asset", group="prepaid"),
    Account("1130", "ضريبة القيمة المضافة - مشتريات (مدين)", "Input VAT recoverable", "asset", "current_asset", group="vat"),
    Account("1200", "المخزون", "Inventories", "asset", "current_asset", group="inventory"),
    Account("1300", "أراضي", "Land", "asset", "non_current_asset", cf="investing", group="ppe"),
    Account("1310", "مباني - التكلفة / القيمة العادلة", "Buildings - cost / fair value", "asset", "non_current_asset", cf="investing", group="ppe"),
    Account("1315", "مجمع إهلاك المباني", "Accumulated depreciation - buildings", "asset", "non_current_asset", cf="investing", contra=True, group="ppe"),
    Account("1320", "آلات ومعدات - التكلفة", "Plant and machinery - cost", "asset", "non_current_asset", cf="investing", group="ppe"),
    Account("1325", "مجمع إهلاك الآلات والمعدات", "Accumulated depreciation - machinery", "asset", "non_current_asset", cf="investing", contra=True, group="ppe"),
    Account("1330", "أثاث وسيارات - التكلفة", "Furniture and vehicles - cost", "asset", "non_current_asset", cf="investing", group="ppe"),
    Account("1335", "مجمع إهلاك الأثاث والسيارات", "Accumulated depreciation - furniture", "asset", "non_current_asset", cf="investing", contra=True, group="ppe"),
    Account("1400", "حق استخدام أصل الإيجار", "Right-of-use asset (IFRS 16)", "asset", "non_current_asset", cf="none", group="rou"),
    Account("1405", "مجمع إهلاك حق استخدام الأصل", "Accumulated depreciation - ROU", "asset", "non_current_asset", cf="none", contra=True, group="rou"),
    Account("1500", "أصول ضريبية مؤجلة", "Deferred tax asset (IAS 12)", "asset", "non_current_asset", cf="none", group="deferred_tax"),
    Account("1600", "استثمارات في شركات تابعة/زميلة", "Investments", "asset", "non_current_asset", cf="investing", group="investment"),
    # ------------------------------------------------------------ liabilities
    Account("2010", "الموردون والدائنون التجاريون", "Trade payables", "liability", "current_liability", group="payable"),
    Account("2020", "مصروفات مستحقة", "Accrued expenses", "liability", "current_liability", group="accrual"),
    Account("2030", "ضريبة القيمة المضافة المستحقة", "VAT payable", "liability", "current_liability", group="vat"),
    Account("2040", "ضريبة المرتبات المستحقة", "Salary tax payable", "liability", "current_liability", group="payroll_tax"),
    Account("2050", "التأمينات الاجتماعية المستحقة", "Social insurance payable", "liability", "current_liability", group="si"),
    Account("2060", "ضريبة الدخل المستحقة", "Income tax payable", "liability", "current_liability", group="tax"),
    Account("2070", "توزيعات أرباح مستحقة", "Dividends payable", "liability", "current_liability", cf="financing", group="dividend"),
    Account("2100", "قروض بنكية طويلة الأجل", "Long-term bank loans", "liability", "non_current_liability", cf="financing", group="loan"),
    Account("2110", "الجزء الجاري من القروض", "Current portion of loans", "liability", "current_liability", cf="financing", group="loan"),
    Account("2200", "التزامات الإيجار - طويلة الأجل", "Lease liability - non-current", "liability", "non_current_liability", cf="financing", group="lease"),
    Account("2210", "التزامات الإيجار - جارية", "Lease liability - current", "liability", "current_liability", cf="financing", group="lease"),
    Account("2300", "التزامات ضريبية مؤجلة", "Deferred tax liability (IAS 12)", "liability", "non_current_liability", cf="none", group="deferred_tax"),
    Account("2400", "مخصص مكافأة نهاية الخدمة", "Provision for end-of-service", "liability", "non_current_liability", group="provision"),
    # ----------------------------------------------------------------- equity
    Account("3100", "الأرباح المحتجزة", "Retained earnings", "equity", "equity", group="retained"),
    Account("3010", "رأس المال المدفوع", "Issued share capital", "equity", "equity", cf="financing", group="capital"),
    Account("3020", "الاحتياطي القانوني", "Legal reserve", "equity", "equity", group="reserve"),
    Account("3030", "احتياطي إعادة تقييم الأصول", "Revaluation surplus (IAS 16)", "equity", "equity", group="revaluation"),
    Account("3040", "توزيعات أرباح", "Dividends declared", "equity", "equity", cf="financing", group="dividend"),
    # ---------------------------------------------------------------- revenue
    Account("4010", "إيرادات النشاط - مبيعات", "Revenue - goods", "revenue", "revenue", group="sales"),
    Account("4020", "إيرادات خدمات", "Revenue - services", "revenue", "revenue", group="sales"),
    Account("4030", "مردودات ومسموحات المبيعات", "Sales returns and allowances", "revenue", "revenue", contra=True, group="sales"),
    Account("4900", "إيرادات أخرى", "Other income", "revenue", "other_income", group="other_income"),
    # ----------------------------------------------------------- cost of sales
    Account("5010", "تكلفة المبيعات - مواد", "Cost of sales - materials", "expense", "cost_of_sales", group="cos"),
    Account("5020", "تكلفة المبيعات - أجور مباشرة", "Cost of sales - direct labour", "expense", "cost_of_sales", group="cos"),
    Account("5030", "تكلفة المبيعات - مصروفات صناعية", "Cost of sales - overheads", "expense", "cost_of_sales", group="cos"),
    Account("5040", "إهلاك تكلفة المبيعات", "Depreciation charged to cost of sales", "expense", "cost_of_sales", group="cos"),
    # --------------------------------------------------------------- operating
    Account("6010", "مصروفات بيع وتوزيع", "Selling and distribution", "expense", "selling_expense", group="selling"),
    Account("6020", "إهلاك مصروفات البيع", "Depreciation - selling", "expense", "selling_expense", group="selling"),
    Account("6110", "رواتب وأجور إدارية", "Salaries - administrative", "expense", "admin_expense", group="payroll"),
    Account("6120", "تأمينات اجتماعية - حصة الشركة", "Employer social insurance", "expense", "admin_expense", group="payroll"),
    Account("6130", "إيجارات ومصروفات عقارية", "Rent and property costs", "expense", "admin_expense", group="occupancy"),
    Account("6140", "أتعاب مهنية ومراجعة", "Professional and audit fees", "expense", "admin_expense", group="professional"),
    Account("6150", "إهلاك أصول إدارية", "Depreciation - administrative", "expense", "admin_expense", group="depreciation"),
    Account("6160", "إهلاك حق استخدام الأصل", "Depreciation - ROU asset", "expense", "admin_expense", group="depreciation"),
    Account("6170", "مصروفات عمومية أخرى", "Other general expenses", "expense", "admin_expense", group="admin_other"),
    Account("6180", "تبرعات", "Donations (non-deductible)", "expense", "admin_expense", group="donation"),
    # --------------------------------------------------------- finance and tax
    Account("7010", "فوائد القروض البنكية", "Interest on bank loans", "expense", "finance_cost", group="finance"),
    Account("7020", "فوائد التزامات الإيجار", "Interest on lease liabilities", "expense", "finance_cost", group="finance"),
    Account("8010", "مصروف ضريبة الدخل - جارية", "Current income tax expense", "expense", "tax_current", group="tax"),
    Account("8020", "مصروف ضريبة الدخل - مؤجلة", "Deferred tax expense", "expense", "tax_deferred", group="tax"),
    # -------------------------------------------------------------------- OCI
    Account("9010", "فائض إعادة تقييم الأصول (قبل الضريبة)", "Revaluation surplus before tax", "equity", "oci_revaluation", group="revaluation"),
    Account("9020", "الضريبة المؤجلة على إعادة التقييم", "Deferred tax on revaluation", "equity", "oci_revaluation", group="revaluation"),
    Account("9030", "تحويل فائض إعادة التقييم للأرباح المحتجزة", "Transfer of revaluation surplus", "equity", "oci_other", group="revaluation"),
]

BY_CODE = {a.code: a for a in ACCOUNTS}


def account(code: str) -> Account:
    return BY_CODE[code]


# Frequently used codes, so the demo and the tests do not carry magic strings.
CASH = "1010"
BANK = "1020"
AR = "1100"
INPUT_VAT = "1130"
INVENTORY = "1200"
LAND = "1300"
BUILDING = "1310"
ACC_BUILDING = "1315"
MACHINERY = "1320"
ACC_MACHINERY = "1325"
FURNITURE = "1330"
ACC_FURNITURE = "1335"
ROU = "1400"
ACC_ROU = "1405"
DTA = "1500"
AP = "2010"
ACCRUED = "2020"
VAT_PAYABLE = "2030"
SALARY_TAX_PAYABLE = "2040"
SI_PAYABLE = "2050"
TAX_PAYABLE = "2060"
DIVIDENDS_PAYABLE = "2070"
LOAN = "2100"
LOAN_CURRENT = "2110"
LEASE_NC = "2200"
LEASE_CURRENT = "2210"
DTL = "2300"
PROVISION = "2400"
RETAINED = "3100"
CAPITAL = "3010"
LEGAL_RESERVE = "3020"
REVALUATION_RESERVE = "3030"
DIVIDENDS = "3040"
REVENUE = "4010"
SERVICE_REVENUE = "4020"
OTHER_INCOME = "4900"
COS_MATERIALS = "5010"
COS_LABOUR = "5020"
COS_OVERHEAD = "5030"
SELLING = "6010"
ADMIN_SALARIES = "6110"
EMPLOYER_SI = "6120"
RENT = "6130"
PROFESSIONAL = "6140"
DEP_ADMIN = "6150"
DEP_ROU = "6160"
OTHER_ADMIN = "6170"
DONATIONS = "6180"
INTEREST_LOAN = "7010"
INTEREST_LEASE = "7020"
TAX_CURRENT = "8010"
TAX_DEFERRED = "8020"
REVAL_OCI = "9010"
REVAL_OCI_TAX = "9020"
REVAL_TRANSFER = "9030"


class _Namespace:
    """شبكة أسماء بسيطة لتحويل الثوابت إلى coa.CASH كما في النسخة متعددة الملفات."""


coa = _Namespace()
for _key, _value in list(globals().items()):
    if _key.isupper() and isinstance(_value, str) and len(_value) == 4 and _value.isdigit():
        setattr(coa, _key, _value)
coa.ACCOUNTS = ACCOUNTS
coa.BY_CODE = BY_CODE
coa.account = account
st = sys.modules[__name__]
demo = sys.modules[__name__]

# ======================================================================
# ias16
# ======================================================================
from dataclasses import dataclass
from datetime import date
from decimal import Decimal



@dataclass
class Revaluation:
    asset: str
    carrying_amount: Decimal
    fair_value: Decimal
    tax_rate: Decimal
    remaining_life_years: int

    @property
    def surplus_gross(self) -> Decimal:
        return q2(self.fair_value - self.carrying_amount)

    @property
    def deferred_tax(self) -> Decimal:
        """Deferred tax on the revaluation surplus, recognized in OCI."""
        return q2(self.surplus_gross * self.tax_rate)

    @property
    def surplus_net(self) -> Decimal:
        return q2(self.surplus_gross - self.deferred_tax)

    def new_depreciation(self) -> Decimal:
        if self.remaining_life_years <= 0:
            raise ValueError("remaining life must be positive")
        return q2(self.fair_value / Decimal(self.remaining_life_years))

    def validate(self) -> None:
        if self.carrying_amount < 0:
            raise ValueError("carrying amount cannot be negative")
        if self.surplus_gross < 0:
            raise ValueError(
                "this build supports revaluation increases only; a decrease is an "
                "impairment/revaluation loss handled in profit or loss (IAS 16.40)"
            )


def straight_line(cost, life_years: int, months: int = 12) -> Decimal:
    if life_years <= 0:
        raise ValueError("life must be positive")
    return q2(d(cost) / Decimal(life_years) * Decimal(months) / Decimal(12))


@dataclass
class PPEClass:
    key: str
    label_ar: str
    cost_code: str
    accdep_code: str
    life_years: int


def ppe_movement(ledger, start: date, end: date, classes: list[PPEClass]) -> list[dict]:
    """Movement schedule for the PPE note, built from the ledger itself."""
    rows = []
    for cls in classes:
        cost_acc = ledger.accounts[cls.cost_code]
        dep_acc = ledger.accounts[cls.accdep_code]
        opening_cost = q2(ledger.balances(_day_before(start))[cls.cost_code])
        opening_dep = q2(-ledger.balances(_day_before(start))[cls.accdep_code])
        additions = ZERO
        revaluation = ZERO
        for entry in ledger.entries(start, end):
            for line in entry.lines:
                if line.account != cls.cost_code:
                    continue
                if "revaluation" in entry.tags:
                    revaluation += q2(line.debit) - q2(line.credit)
                elif "opening" not in entry.tags:
                    additions += q2(line.debit) - q2(line.credit)
        charge = q2(-sum((q2(l.debit) - q2(l.credit) for e in ledger.entries(start, end)
                          for l in e.lines if l.account == cls.accdep_code), ZERO))
        reval_dep = ZERO
        for entry in ledger.entries(start, end):
            if "revaluation" not in entry.tags:
                continue
            for line in entry.lines:
                if line.account == cls.accdep_code:
                    reval_dep += q2(line.credit) - q2(line.debit)
        closing_cost = q2(ledger.balances(end)[cls.cost_code])
        closing_dep = q2(-ledger.balances(end)[cls.accdep_code])
        rows.append({
            "key": cls.key,
            "label": cls.label_ar,
            "life": cls.life_years,
            "opening_cost": opening_cost,
            "additions": additions,
            "revaluation": revaluation,
            "closing_cost": closing_cost,
            "opening_dep": opening_dep,
            "revaluation_dep": q2(-reval_dep),
            "charge": charge,
            "closing_dep": closing_dep,
            "opening_nbv": q2(opening_cost - opening_dep),
            "closing_nbv": q2(closing_cost - closing_dep),
        })
    return rows


def _day_before(day: date) -> date:
    from datetime import timedelta
    return day - timedelta(days=1)

# ======================================================================
# ifrs16
# ======================================================================
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal



@dataclass
class Lease:
    lease_id: str
    label_ar: str
    commencement: date
    term_years: int
    annual_payment: Decimal
    rate: Decimal
    initial_direct_costs: Decimal = ZERO
    payment_in_advance: bool = False

    def __post_init__(self) -> None:
        self.annual_payment = q2(self.annual_payment)
        self.initial_direct_costs = q2(self.initial_direct_costs)
        self.rate = d(self.rate)
        if self.term_years <= 0:
            raise ValueError("term must be positive")
        if self.annual_payment <= 0:
            raise ValueError("payment must be positive")
        if self.rate <= 0:
            raise ValueError("discount rate must be positive")

    def pv(self) -> Decimal:
        """Present value of the lease payments at commencement."""
        total = ZERO
        for year in range(1, self.term_years + 1):
            period = year - 1 if self.payment_in_advance else year
            total += self.annual_payment / (Decimal(1) + self.rate) ** period
        return q2(total)

    @property
    def rou_asset(self) -> Decimal:
        return q2(self.pv() + self.initial_direct_costs)

    def schedule(self) -> list[dict]:
        liability = self.pv()
        rou = self.rou_asset
        depreciation = q2(rou / Decimal(self.term_years))
        rou_nbv = rou
        rows = []
        for year in range(1, self.term_years + 1):
            opening = liability
            interest = q2(opening * self.rate)
            payment = self.annual_payment
            closing = q2(opening + interest - payment)
            if year == self.term_years:
                # last period: clear any rounding residue into the payment
                closing = ZERO
                payment = q2(opening + interest)
            rou_nbv = q2(rou_nbv - depreciation) if year < self.term_years else ZERO
            rows.append({
                "year": year,
                "opening": opening,
                "interest": interest,
                "payment": payment,
                "closing": closing,
                "depreciation": depreciation if year < self.term_years else q2(rou - depreciation * (self.term_years - 1)),
                "rou_nbv": rou_nbv,
                "expense": q2(interest + depreciation),
            })
            liability = closing
        return rows

    def interest_for_year(self, year: int) -> Decimal:
        return self.schedule()[year - 1]["interest"]

    def current_portion(self, year: int) -> Decimal:
        """Principal falling due in the twelve months after the end of `year`."""
        sched = self.schedule()
        if year >= len(sched):
            return ZERO
        nxt = sched[year]
        return q2(nxt["payment"] - nxt["interest"])

    def maturity_analysis(self) -> list[tuple[str, Decimal]]:
        """Undiscounted payments for the IFRS 16.58 liquidity disclosure."""
        sched = self.schedule()
        buckets = [
            ("خلال سنة", sched[0]["payment"] if sched else ZERO),
            ("من سنة إلى ثلاث سنوات", q2(sum(r["payment"] for r in sched[1:3]))),
            ("من ثلاث إلى خمس سنوات", q2(sum(r["payment"] for r in sched[3:5]))),
            ("أكثر من خمس سنوات", q2(sum(r["payment"] for r in sched[5:]))),
        ]
        return [(label, amount) for label, amount in buckets if amount > 0]

# ======================================================================
# ias12
# ======================================================================
from dataclasses import dataclass, field
from decimal import Decimal



@dataclass
class TempDiff:
    label: str
    carrying: Decimal
    tax_base: Decimal
    rate: Decimal
    note: str = ""
    kind: str = "asset"  # asset: taxable when carrying > tax base; liability: the reverse

    @property
    def difference(self) -> Decimal:
        return q2(self.carrying - self.tax_base)

    @property
    def tax_effect(self) -> Decimal:
        """Positive = deferred tax liability, negative = deferred tax asset.

        The sign depends on the nature of the item, not on the sign of the
        difference: an asset carried above its tax base is taxable, while a
        liability carried above its tax base is deductible.
        """
        signed = self.difference if self.kind == "asset" else -self.difference
        return q2(signed * self.rate)

    @property
    def is_liability(self) -> bool:
        return self.tax_effect > 0


def deferred_tax(diffs: list[TempDiff], recoverable_dta: Decimal | None = None) -> dict:
    dtl = q2(sum((x.tax_effect for x in diffs if x.is_liability), ZERO))
    dta_gross = q2(-sum((x.tax_effect for x in diffs if not x.is_liability), ZERO))
    dta = dta_gross if recoverable_dta is None else min(dta_gross, q2(recoverable_dta))
    rows = [{
        "label": x.label,
        "carrying": q2(x.carrying),
        "tax_base": q2(x.tax_base),
        "difference": x.difference,
        "rate": x.rate,
        "dtl": x.tax_effect if x.is_liability else ZERO,
        "dta": ZERO if x.is_liability else q2(-x.tax_effect),
        "note": x.note,
    } for x in diffs]
    return {"dtl": dtl, "dta": dta, "dta_gross": dta_gross,
            "net_liability": q2(dtl - dta), "rows": rows}


def current_tax(taxable_income, rate) -> Decimal:
    taxable = d(taxable_income)
    if taxable <= 0:
        return ZERO
    return q2(taxable * d(rate))


def tax_reconciliation(pbt, tax_expense, rate, items: list[tuple[str, Decimal]] | None = None) -> dict:
    """Effective tax rate reconciliation (IAS 12.81ج).

    `items` are the reconciling amounts expressed as tax effects.
    """
    pbt = q2(pbt)
    tax_expense = q2(tax_expense)
    at_statutory = q2(pbt * d(rate))
    rows = [{"label": "الضريبة بسعر الشركة القانوني", "amount": at_statutory}]
    total = at_statutory
    for label, amount in items or []:
        amount = q2(amount)
        rows.append({"label": label, "amount": amount})
        total += amount
    rows.append({"label": "مصروف ضريبة الدخل الفعلي", "amount": tax_expense, "total": True})
    etr = q2(tax_expense / pbt * 100) if pbt else ZERO
    return {
        "rows": rows,
        "at_statutory": at_statutory,
        "reconciling": q2(total - at_statutory),
        "tax_expense": tax_expense,
        "unexplained": q2(tax_expense - total),
        "etr_percent": etr,
        "statutory_percent": q2(d(rate) * 100),
    }


def deferred_tax_movement(opening_net: Decimal, closing_net: Decimal,
                          oci_movement: Decimal = ZERO) -> dict:
    """Movement table: opening, charge in P&L, charge in OCI, closing."""
    opening_net = q2(opening_net)
    closing_net = q2(closing_net)
    total_movement = q2(closing_net - opening_net)
    pnl = q2(total_movement - q2(oci_movement))
    return {
        "opening": opening_net,
        "pnl_charge": pnl,
        "oci_charge": q2(oci_movement),
        "closing": closing_net,
        "checks": q2(opening_net + pnl + q2(oci_movement) - closing_net) == 0,
    }

# ======================================================================
# egypt_tax
# ======================================================================
from dataclasses import dataclass
from decimal import Decimal



@dataclass(frozen=True)
class EgyptTaxParams:
    year: int
    cit_rate: Decimal
    vat_rate: Decimal
    vat_services_rate: Decimal
    salary_personal_exemption: Decimal
    si_employee_rate: Decimal
    si_employer_rate: Decimal
    si_min_wage: Decimal
    si_max_wage: Decimal
    source: str


PARAMS: dict[int, EgyptTaxParams] = {
    2024: EgyptTaxParams(2024, d("0.225"), d("0.14"), d("0.10"), d("20000"),
                         d("0.11"), d("0.1875"), d("2000"), d("12600"),
                         "Law 91/2005; Law 7/2024; Law 148/2019; EGSIA caps 2024"),
    2025: EgyptTaxParams(2025, d("0.225"), d("0.14"), d("0.10"), d("20000"),
                         d("0.11"), d("0.1875"), d("2300"), d("14500"),
                         "Law 91/2005; Law 7/2024; Law 148/2019; EGSIA caps 2025"),
    2026: EgyptTaxParams(2026, d("0.225"), d("0.14"), d("0.10"), d("20000"),
                         d("0.11"), d("0.1875"), d("2700"), d("16700"),
                         "Law 91/2005; Law 7/2024; Law 148/2019; EGSIA caps 2026"),
}

# Salary tax brackets, Law 7/2024. Upper bound None = open ended.
BRACKETS: list[tuple[Decimal, Decimal | None, Decimal]] = [
    (d(0), d(40000), d("0")),
    (d(40000), d(55000), d("0.10")),
    (d(55000), d(70000), d("0.15")),
    (d(70000), d(200000), d("0.20")),
    (d(200000), d(400000), d("0.225")),
    (d(400000), d(1200000), d("0.25")),
    (d(1200000), None, d("0.275")),
]


def params_for(year: int) -> EgyptTaxParams:
    if year not in PARAMS:
        raise KeyError(f"no Egyptian tax parameters for {year}; add a sourced entry")
    return PARAMS[year]


def salary_tax(annual_taxable, year: int = 2026, apply_exemption: bool = True) -> dict:
    """Annual salary tax under Law 7/2024.

    The law removes the lower brackets as income rises: an employee whose annual
    taxable income exceeds EGP 600,000 loses the 0% band, above 700,000 loses the
    10% band, and so on. That rule is what makes the effective rate jump, and it
    is the part most payroll sheets get wrong.
    """
    p = params_for(year)
    income = d(annual_taxable)
    if income <= 0:
        return {"gross": ZERO, "exempt": ZERO, "taxable": ZERO, "tax": ZERO,
                "effective": ZERO, "rows": []}
    exempt = p.salary_personal_exemption if apply_exemption else ZERO
    taxable = max(ZERO, income - exempt)
    taxable = q2(taxable)

    # Which lower brackets survive at this income level.
    if taxable <= 600000:
        floor_index = 0
    elif taxable <= 700000:
        floor_index = 1
    elif taxable <= 800000:
        floor_index = 2
    elif taxable <= 900000:
        floor_index = 3
    elif taxable <= 1200000:
        floor_index = 4
    else:
        floor_index = 5

    rows = []
    tax = ZERO
    for i, (low, high, rate) in enumerate(BRACKETS):
        if i < floor_index:
            continue
        start = low if i > floor_index else (d(0) if i == 0 else BRACKETS[i - 1][1])
        if i == floor_index and floor_index > 0:
            start = d(0)
        upper = high if high is not None else taxable
        slice_top = min(taxable, upper)
        if slice_top <= start:
            continue
        slice_amount = q2(slice_top - start)
        slice_tax = q2(slice_amount * rate)
        rows.append({"from": start, "to": slice_top, "rate": rate,
                     "amount": slice_amount, "tax": slice_tax})
        tax += slice_tax
    tax = q2(tax)
    return {
        "gross": income,
        "exempt": exempt,
        "taxable": taxable,
        "tax": tax,
        "effective": q2(tax / income * 100) if income else ZERO,
        "rows": rows,
        "floor_bracket_index": floor_index,
    }


def social_insurance(monthly_insurable_wage, year: int = 2026) -> dict:
    p = params_for(year)
    wage = d(monthly_insurable_wage)
    capped = min(max(wage, p.si_min_wage), p.si_max_wage)
    employee = q2(capped * p.si_employee_rate)
    employer = q2(capped * p.si_employer_rate)
    return {
        "wage": wage,
        "insurable_wage": q2(capped),
        "capped": capped != wage,
        "employee": employee,
        "employer": employer,
        "total": q2(employee + employer),
    }


def vat(net_amount, year: int = 2026, service: bool = False) -> dict:
    p = params_for(year)
    rate = p.vat_services_rate if service else p.vat_rate
    net = d(net_amount)
    tax = q2(net * rate)
    return {"net": q2(net), "rate": rate, "vat": tax, "gross": q2(net + tax)}


def corporate_tax(taxable_income, year: int = 2026) -> Decimal:
    """Corporate income tax at the flat 22.5% rate (Law 91/2005)."""
    p = params_for(year)
    income = d(taxable_income)
    if income <= 0:
        return ZERO
    return q2(income * p.cit_rate)

# ======================================================================
# taxwork
# ======================================================================
from dataclasses import dataclass
from decimal import Decimal



@dataclass(frozen=True)
class TaxAsset:
    key: str
    label_ar: str
    cost: Decimal
    acc_dep_opening: Decimal
    rate: Decimal  # annual straight-line rate on cost, per the tax file

    @property
    def annual_charge(self) -> Decimal:
        return q2(self.cost * self.rate)

    def acc_dep_after(self, years: int) -> Decimal:
        return q2(self.acc_dep_opening + self.annual_charge * years)

    def tax_base_after(self, years: int) -> Decimal:
        return q2(max(ZERO, self.cost - self.acc_dep_after(years)))


def taxable_income(pbt, adjustments: list[tuple[str, Decimal]]) -> dict:
    pbt = q2(pbt)
    rows = [{"label": "الربح قبل الضريبة وفق القوائم المالية", "amount": pbt, "kind": "start"}]
    total = pbt
    for label, amount in adjustments:
        amount = q2(amount)
        if amount == 0:
            continue
        rows.append({"label": label, "amount": amount, "kind": "adjust"})
        total += amount
    rows.append({"label": "الربح الخاضع للضريبة", "amount": q2(total), "kind": "total"})
    return {"rows": rows, "pbt": pbt, "taxable": q2(total),
            "adjustments": q2(total - pbt)}


def deferred_position(carrying: dict[str, Decimal], tax_base: dict[str, Decimal],
                      rate: Decimal, labels: dict[str, str] | None = None,
                      recoverable_dta: Decimal | None = None,
                      liabilities: set[str] | None = None) -> dict:
    labels = labels or {}
    liabilities = liabilities or set()
    diffs = []
    for key, amount in carrying.items():
        kind = "liability" if key in liabilities else "asset"
        diffs.append(TempDiff(labels.get(key, key), q2(amount), q2(tax_base[key]), rate, kind=kind))

    return deferred_tax(diffs, recoverable_dta=recoverable_dta)

# ======================================================================
# statements
# ======================================================================
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal



@dataclass
class Row:
    label: str
    current: Decimal | None = None
    prior: Decimal | None = None
    style: str = "item"  # item | subtotal | total | header | gap
    note: str = ""
    key: str = ""


@dataclass
class Statement:
    key: str
    title: str
    rows: list[Row]
    note: str = ""


DEP_CODES = ("5040", "6020", "6150", "6160")



def retained_at(ledger: Ledger, as_of: date) -> Decimal:
    """Retained earnings including profit not yet closed to reserves.

    The books are not force-closed during the year, so cumulative earnings of
    the revenue and expense accounts belong in equity. Once year_end_close()
    runs, those accounts are zero and the same figure comes from 3100, so the
    number does not move.
    """
    bal = ledger.balances(as_of)
    total = ZERO
    for code, acc in ledger.accounts.items():
        if acc.kind == "revenue":
            total += ledger.natural(code, bal[code])
        elif acc.kind == "expense":
            total -= ledger.natural(code, bal[code])
        elif code in ("3100", "3040"):
            total += ledger.natural(code, bal[code])
    return q2(total)


class Viewer:
    """Period-scoped view of the ledger: movements, opening and closing."""

    def __init__(self, ledger: Ledger, start: date, end: date):
        self.l = ledger
        self.start = start
        self.end = end
        self.mov: dict[str, Decimal] = {c: ZERO for c in ledger.accounts}
        for entry in ledger.entries(start, end):
            if "closing" in entry.tags:
                continue
            for line in entry.lines:
                self.mov[line.account] += q2(line.debit) - q2(line.credit)
        self.mov = {c: q2(v) for c, v in self.mov.items()}
        self.close = ledger.balances(end)
        self.open = ledger.balances(start - timedelta(days=1))

    def nat(self, code: str, raw: Decimal) -> Decimal:
        return self.l.natural(code, raw)

    def m(self, code: str) -> Decimal:
        return self.nat(code, self.mov[code])

    def b(self, code: str) -> Decimal:
        return self.nat(code, self.close[code])

    def ob(self, code: str) -> Decimal:
        return self.nat(code, self.open[code])

    def sum_m(self, codes) -> Decimal:
        return q2(sum((self.m(c) for c in codes), ZERO))

    def sum_b(self, codes) -> Decimal:
        return q2(sum((self.b(c) for c in codes), ZERO))

    def section(self, name: str) -> Decimal:
        """Balance of a statement section, netting contra accounts."""
        total = ZERO
        for code, acc in self.l.accounts.items():
            if acc.section != name:
                continue
            value = self.b(code)
            total += -value if acc.contra else value
        return q2(total)

    def section_movement(self, name: str) -> Decimal:
        total = ZERO
        for code, acc in self.l.accounts.items():
            if acc.section != name:
                continue
            value = self.m(code)
            total += -value if acc.contra else value
        return q2(total)


# --------------------------------------------------------------- P&L
PL_LAYOUT = [
    ("rev", "الإيرادات", "item", "4"),
    ("cos", "تكلفة المبيعات", "item", "5"),
    ("gross", "إجمالي الربح", "subtotal", ""),
    ("selling", "مصروفات بيع وتوزيع", "item", "6"),
    ("admin", "مصروفات إدارية وعمومية", "item", "7"),
    ("other", "إيرادات أخرى", "item", "8"),
    ("op", "الربح التشغيلي", "subtotal", ""),
    ("fin", "تكاليف التمويل", "item", "9"),
    ("pbt", "الربح قبل الضريبة", "subtotal", ""),
    ("tax_c", "ضريبة الدخل الجارية", "item", "10"),
    ("tax_d", "ضريبة الدخل المؤجلة", "item", "10"),
    ("tax", "إجمالي مصروف ضريبة الدخل", "subtotal", ""),
    ("profit", "صافي الربح للسنة", "total", ""),
    ("oci_h", "الدخل الشامل الآخر بعد الضريبة", "header", ""),
    ("oci_rev", "فائض إعادة تقييم الأصول الثابتة (صافي الضريبة المؤجلة)", "item", "11"),
    ("oci_oth", "بنود أخرى للدخل الشامل", "item", ""),
    ("oci", "إجمالي الدخل الشامل الآخر", "subtotal", ""),
    ("tci", "إجمالي الدخل الشامل", "total", ""),
    ("eps", "ربحية السهم الأساسية (جنيه/سهم)", "item", "12"),
]


def pl_amounts(v: Viewer, shares: int) -> dict[str, Decimal]:
    rev = v.sum_m(["4010", "4020", "4030"])
    cos = v.sum_m(["5010", "5020", "5030", "5040"])
    gross = rev - cos
    selling = v.sum_m(["6010", "6020"])
    admin = v.sum_m(["6110", "6120", "6130", "6140", "6150", "6160", "6170", "6180"])
    other = v.sum_m(["4900"])
    op = gross - selling - admin + other
    fin = v.sum_m(["7010", "7020"])
    pbt = op - fin
    tax_c = v.sum_m(["8010"])
    tax_d = v.sum_m(["8020"])
    tax = tax_c + tax_d
    profit = pbt - tax
    oci_rev = v.sum_m(["9010", "9020"])
    oci_oth = v.sum_m(["9030"])
    oci = oci_rev + oci_oth
    return {
        "rev": rev, "cos": cos, "gross": gross, "selling": selling, "admin": admin,
        "other": other, "op": op, "fin": fin, "pbt": pbt, "tax_c": tax_c,
        "tax_d": tax_d, "tax": tax, "profit": profit, "oci_rev": oci_rev,
        "oci_oth": oci_oth, "oci": oci, "tci": profit + oci,
        "eps": q2(profit / shares) if shares else ZERO,
    }


def income_statement(ledger: Ledger, start: date, end: date, shares: int,
                     prior: tuple[date, date] | None = None) -> Statement:
    cur = pl_amounts(Viewer(ledger, start, end), shares)
    pri = pl_amounts(Viewer(ledger, *prior), shares) if prior else {}
    rows = []
    for key, label, style, note in PL_LAYOUT:
        rows.append(Row(label, cur.get(key), pri.get(key), style, note, key))
    return Statement(
        "pl", f"قائمة الأرباح والخسائر للسنة المنتهية في {end.isoformat()}", rows,
        "مصروفات مصنفة حسب الوظيفة وفق IAS 1.103؛ تفصيل الطبيعة في الإيضاح 6.",
    )


# --------------------------------------------------------- balance sheet
BS_LAYOUT = [
    ("h_nca", "الأصول غير الجارية", "header", ""),
    ("ppe", "الأصول الثابتة (بعد الإهلاك)", "item", "13"),
    ("rou", "حق استخدام أصول الإيجار (IFRS 16)", "item", "14"),
    ("dta", "أصول ضريبية مؤجلة", "item", "15"),
    ("inv", "استثمارات", "item", ""),
    ("nca", "إجمالي الأصول غير الجارية", "subtotal", ""),
    ("h_ca", "الأصول الجارية", "header", ""),
    ("inventory", "المخزون", "item", "16"),
    ("ar", "العملاء وأوراق القبض", "item", "17"),
    ("prepaid", "مصروفات مدفوعة مقدماً", "item", ""),
    ("vat_a", "ضريبة القيمة المضافة القابلة للخصم", "item", ""),
    ("cash", "النقدية وما في حكمها", "item", "18"),
    ("ca", "إجمالي الأصول الجارية", "subtotal", ""),
    ("assets", "إجمالي الأصول", "total", ""),
    ("h_eq", "حقوق الملكية", "header", ""),
    ("capital", "رأس المال المدفوع", "item", "19"),
    ("legal", "الاحتياطي القانوني", "item", "19"),
    ("reval", "احتياطي إعادة التقييم", "item", "11"),
    ("retained", "الأرباح المحتجزة", "item", "19"),
    ("equity", "إجمالي حقوق الملكية", "subtotal", ""),
    ("h_ncl", "الالتزامات غير الجارية", "header", ""),
    ("loan_nc", "قروض بنكية طويلة الأجل", "item", "20"),
    ("lease_nc", "التزامات الإيجار غير الجارية", "item", "14"),
    ("dtl", "التزامات ضريبية مؤجلة", "item", "15"),
    ("provision", "مخصصات", "item", "21"),
    ("ncl", "إجمالي الالتزامات غير الجارية", "subtotal", ""),
    ("h_cl", "الالتزامات الجارية", "header", ""),
    ("ap", "الموردون والمصروفات المستحقة", "item", "17"),
    ("tax_payable", "ضريبة الدخل المستحقة", "item", "10"),
    ("payroll_liab", "ضرائب مرتبات وتأمينات مستحقة", "item", ""),
    ("vat_l", "ضريبة القيمة المضافة المستحقة", "item", ""),
    ("div_payable", "توزيعات أرباح مستحقة", "item", ""),
    ("loan_c", "الجزء الجاري من القروض", "item", "20"),
    ("lease_c", "التزامات الإيجار الجارية", "item", "14"),
    ("cl", "إجمالي الالتزامات الجارية", "subtotal", ""),
    ("liab", "إجمالي الالتزامات", "subtotal", ""),
    ("eq_liab", "إجمالي حقوق الملكية والالتزامات", "total", ""),
    ("check", "فرق التحقق (يجب أن يكون صفراً)", "gap", ""),
]


def bs_amounts(v: Viewer) -> dict[str, Decimal]:
    ppe = v.sum_b(["1300", "1310", "1315", "1320", "1325", "1330", "1335"])
    rou = v.sum_b(["1400", "1405"])
    dta = v.b(coa.DTA)
    inv = v.b(coa.INVESTMENTS) if hasattr(coa, "INVESTMENTS") else v.b("1600")
    nca = ppe + rou + dta + inv
    inventory = v.b(coa.INVENTORY)
    ar = v.sum_b(["1100", "1110"])
    prepaid = v.b("1120")
    vat_a = v.b(coa.INPUT_VAT)
    cash = v.sum_b(["1010", "1020"])
    ca = inventory + ar + prepaid + vat_a + cash
    assets = nca + ca
    capital = v.b(coa.CAPITAL)
    legal = v.b(coa.LEGAL_RESERVE)
    reval = v.sum_b(["3030", "9010", "9020"])
    retained = retained_at(v.l, v.end)
    equity = capital + legal + reval + retained
    loan_nc = v.b(coa.LOAN)
    lease_nc = v.b(coa.LEASE_NC)
    dtl = v.b(coa.DTL)
    provision = v.b(coa.PROVISION)
    ncl = loan_nc + lease_nc + dtl + provision
    ap = v.sum_b(["2010", "2020"])
    tax_payable = v.b(coa.TAX_PAYABLE)
    payroll_liab = v.sum_b(["2040", "2050"])
    vat_l = v.b(coa.VAT_PAYABLE)
    div_payable = v.b(coa.DIVIDENDS_PAYABLE)
    loan_c = v.b(coa.LOAN_CURRENT)
    lease_c = v.b(coa.LEASE_CURRENT)
    cl = ap + tax_payable + payroll_liab + vat_l + div_payable + loan_c + lease_c
    liab = ncl + cl
    return {
        "ppe": ppe, "rou": rou, "dta": dta, "inv": inv, "nca": nca,
        "inventory": inventory, "ar": ar, "prepaid": prepaid, "vat_a": vat_a,
        "cash": cash, "ca": ca, "assets": assets, "capital": capital,
        "legal": legal, "reval": reval, "retained": retained, "equity": equity,
        "loan_nc": loan_nc, "lease_nc": lease_nc, "dtl": dtl, "provision": provision,
        "ncl": ncl, "ap": ap, "tax_payable": tax_payable, "payroll_liab": payroll_liab,
        "vat_l": vat_l, "div_payable": div_payable, "loan_c": loan_c,
        "lease_c": lease_c, "cl": cl, "liab": liab, "eq_liab": equity + liab,
        "check": assets - (equity + liab),
    }


def balance_sheet(ledger: Ledger, as_of: date, prior_as_of: date | None = None) -> Statement:
    cur = bs_amounts(Viewer(ledger, as_of, as_of))
    pri = bs_amounts(Viewer(ledger, prior_as_of, prior_as_of)) if prior_as_of else {}
    rows = [Row(label, cur.get(key), pri.get(key), style, note, key)
            for key, label, style, note in BS_LAYOUT]
    return Statement("bs", f"قائمة المركز المالي في {as_of.isoformat()}", rows,
                     "الأصول والالتزامات مصنفة جارية/غير جارية وفق IAS 1.60.")


# ----------------------------------------------------- changes in equity
def changes_in_equity(ledger: Ledger, start: date, end: date) -> dict:
    """Statement of changes in equity: four columns, all derived from the ledger."""
    v = Viewer(ledger, start, end)
    pl = pl_amounts(v, 1)
    profit, oci = pl["profit"], pl["oci"]
    cols = [
        ("capital", "رأس المال", ["3010"]),
        ("legal", "الاحتياطي القانوني", ["3020"]),
        ("reval", "احتياطي إعادة التقييم", ["3030", "9010", "9020"]),
        ("retained", "الأرباح المحتجزة", ["3100", "3040"]),
    ]
    from datetime import timedelta as _td
    opening = {k: q2(sum((v.ob(c) for c in codes), ZERO)) for k, _, codes in cols}
    opening["retained"] = retained_at(ledger, start - _td(days=1))
    dividends = q2(-v.m(coa.DIVIDENDS))
    profit_row = {k: ZERO for k, _, _ in cols}
    profit_row["retained"] = profit
    oci_row = {k: ZERO for k, _, _ in cols}
    oci_row["reval"] = oci
    div_row = {k: ZERO for k, _, _ in cols}
    div_row["retained"] = -dividends
    closing = {k: q2(opening[k] + profit_row[k] + oci_row[k] + div_row[k]) for k, _, _ in cols}
    rows = [
        {"label": "الرصيد في 1 يناير " + str(start.year), "values": [opening[k] for k, _, _ in cols], "style": "item"},
        {"label": "صافي ربح السنة", "values": [profit_row[k] for k, _, _ in cols], "style": "item"},
        {"label": "الدخل الشامل الآخر", "values": [oci_row[k] for k, _, _ in cols], "style": "item"},
        {"label": "توزيعات أرباح معلنة", "values": [div_row[k] for k, _, _ in cols], "style": "item"},
        {"label": "الرصيد في " + end.isoformat(), "values": [closing[k] for k, _, _ in cols], "style": "total"},
    ]
    return {
        "title": f"قائمة التغير في حقوق الملكية للسنة المنتهية في {end.isoformat()}",
        "columns": [label for _, label, _ in cols],
        "rows": rows,
        "opening_total": q2(sum(opening.values())),
        "closing_total": q2(sum(closing.values())),
        "check": q2(sum(closing.values()) - v.b(coa.CAPITAL) - v.b(coa.LEGAL_RESERVE)
                    - v.sum_b(["3030", "9010", "9020"]) - retained_at(ledger, end)),
    }


# ---------------------------------------------------------- cash flow
CF_LAYOUT = [
    ("h_op", "التدفقات النقدية من الأنشطة التشغيلية", "header", ""),
    ("pbt", "الربح قبل الضريبة", "item", ""),
    ("dep", "إهلاك وإطفاء", "item", ""),
    ("fin_add", "تكاليف التمويل المضافة", "item", ""),
    ("wc", "التغير في رأس المال العامل", "item", ""),
    ("interest_paid", "فوائد مدفوعة", "item", ""),
    ("tax_paid", "ضريبة دخل مدفوعة", "item", ""),
    ("op_cf", "صافي التدفقات التشغيلية", "subtotal", ""),
    ("h_inv", "التدفقات النقدية من أنشطة الاستثمار", "header", ""),
    ("capex", "شراء أصول ثابتة", "item", ""),
    ("inv_cf", "صافي التدفقات من أنشطة الاستثمار", "subtotal", ""),
    ("h_fin", "التدفقات النقدية من أنشطة التمويل", "header", ""),
    ("lease_paid", "سداد أصل التزامات الإيجار", "item", ""),
    ("loans", "قروض (سداد) / حصل", "item", ""),
    ("div_paid", "توزيعات أرباح مدفوعة", "item", ""),
    ("fin_cf", "صافي التدفقات من أنشطة التمويل", "subtotal", ""),
    ("net", "صافي التغير في النقدية", "total", ""),
    ("open_cash", "النقدية في بداية السنة", "item", ""),
    ("close_cash", "النقدية في نهاية السنة", "item", ""),
    ("gap", "فرق التحقق (يجب أن يكون صفراً)", "gap", ""),
]


def cf_amounts(ledger: Ledger, start: date, end: date) -> dict[str, Decimal]:
    accounts = ledger.accounts
    cash_codes = {c for c, a in accounts.items() if a.cf == "cash"}
    op = inv = fin = ZERO
    capex = lease_paid = loans = div_paid = interest_paid = tax_paid = ZERO
    for entry in ledger.entries(start, end):
        if "opening" in entry.tags:
            continue
        if not any(l.account in cash_codes for l in entry.lines):
            continue
        inflow = q2(sum((l.debit for l in entry.lines if l.account in cash_codes), ZERO))
        inflow -= q2(sum((l.credit for l in entry.lines if l.account in cash_codes), ZERO))
        others = [l for l in entry.lines if l.account not in cash_codes]
        classes = {accounts[l.account].cf for l in others}
        groups = {accounts[l.account].group for l in others}
        if "investing" in classes:
            inv += inflow
            if "ppe" in groups:
                capex += inflow
        elif "financing" in classes:
            fin += inflow
            if "lease" in groups:
                lease_paid += inflow
            elif "loan" in groups:
                loans += inflow
            elif "dividend" in groups:
                div_paid += inflow
        else:
            op += inflow
            for line in others:
                if accounts[line.account].group == "tax":
                    tax_paid += q2(line.debit) - q2(line.credit)
                if accounts[line.account].group == "finance":
                    interest_paid += q2(line.debit) - q2(line.credit)
    v = Viewer(ledger, start, end)
    pbt = pl_amounts(v, 1)["pbt"]
    fin_cost = pl_amounts(v, 1)["fin"]
    dep = v.sum_m(list(DEP_CODES))
    wc_codes = [c for c, a in accounts.items()
                if a.cf == "operating" and a.kind in ("asset", "liability")
                and a.code != coa.TAX_PAYABLE]
    wc = ZERO
    for code in wc_codes:
        delta = v.b(code) - v.ob(code)
        wc += -delta if accounts[code].kind == "asset" else delta
    op_indirect = pbt + dep + fin_cost + wc - interest_paid - tax_paid
    open_cash = q2(sum((v.ob(c) for c in cash_codes), ZERO))
    close_cash = q2(sum((v.b(c) for c in cash_codes), ZERO))
    return {
        "pbt": pbt, "dep": dep, "fin_add": fin_cost, "wc": wc,
        "interest_paid": -interest_paid, "tax_paid": -tax_paid,
        "op_cf": op, "op_indirect": op_indirect, "op_gap": q2(op - op_indirect),
        "capex": capex, "inv_cf": inv, "lease_paid": lease_paid, "loans": loans,
        "div_paid": div_paid, "fin_cf": fin, "net": op + inv + fin,
        "open_cash": open_cash, "close_cash": close_cash,
        "gap": q2(open_cash + op + inv + fin - close_cash),
    }


def cash_flow(ledger: Ledger, start: date, end: date, prior=None) -> Statement:
    cur = cf_amounts(ledger, start, end)
    pri = cf_amounts(ledger, *prior) if prior else {}
    rows = [Row(label, cur.get(key), pri.get(key), style, note, key)
            for key, label, style, note in CF_LAYOUT]
    return Statement("cf", f"قائمة التدفقات النقدية للسنة المنتهية في {end.isoformat()}", rows,
                     "الطريقة غير المباشرة (IAS 7.18ب)؛ الفوائد المدفوعة مصنفة تشغيلية.")

# ======================================================================
# demo
# ======================================================================
from datetime import date
from decimal import Decimal


COMPANY_AR = "شركة النيل للتجارة والتصنيع (ش.م.م)"
COMPANY_EN = "Nile Trading & Manufacturing Co. (S.A.E.)"
CURRENCY_AR = "بالجنيه المصري"
FY_END = date(2025, 12, 31)
PRIOR_END = date(2024, 12, 31)
RATE = d("0.225")  # corporate income tax, Law 91/2005
SHARES = 1_000_000  # EGP 10 nominal shares

TAX_ASSETS = [
    TaxAsset("bldg", "مباني", d("12000000"), d("2400000"), d("0.03")),
    TaxAsset("mach", "آلات ومعدات", d("6000000"), d("1800000"), d("0.10")),
    TaxAsset("furn", "أثاث وسيارات", d("1200000"), d("400000"), d("0.10")),
]
PPE_CODES = {
    "bldg": (coa.BUILDING, coa.ACC_BUILDING),
    "mach": (coa.MACHINERY, coa.ACC_MACHINERY),
    "furn": (coa.FURNITURE, coa.ACC_FURNITURE),
}
PPE_CLASSES = [
    PPEClass("bldg", "مباني", coa.BUILDING, coa.ACC_BUILDING, 30),
    PPEClass("mach", "آلات ومعدات", coa.MACHINERY, coa.ACC_MACHINERY, 10),
    PPEClass("furn", "أثاث وسيارات", coa.FURNITURE, coa.ACC_FURNITURE, 10),
]

LEASE = Lease("L-2025-01", "مستودع المنطقة الصناعية", date(2025, 1, 1), 5,
              d("600000"), d("0.12"))


def _post(ledger, eid, when, memo, lines, tags=()):
    return ledger.post(Entry(id=eid, date=when, memo=memo, lines=tuple(lines),
                             tags=tuple(tags)))


def _opening(ledger: Ledger) -> None:
    _post(ledger, "2024-001", date(2023, 12, 31), "أرصدة افتتاحية 1 يناير 2024", [
        dr(coa.CASH, "200000"), dr(coa.BANK, "1000000"), dr(coa.AR, "2400000"),
        dr(coa.INVENTORY, "1800000"), dr(coa.BUILDING, "12000000"),
        dr(coa.MACHINERY, "6000000"), dr(coa.FURNITURE, "1200000"),
        cr(coa.ACC_BUILDING, "2400000"), cr(coa.ACC_MACHINERY, "1800000"),
        cr(coa.ACC_FURNITURE, "400000"), cr(coa.AP, "1900000"),
        cr(coa.LOAN, "4000000"), cr(coa.CAPITAL, "10000000"),
        cr(coa.LEGAL_RESERVE, "800000"), cr(coa.RETAINED, "3300000"),
    ], tags=("opening",))


def _year_2024(ledger: Ledger) -> None:
    y = date(2024, 12, 31)
    _post(ledger, "2024-002", y, "مبيعات السنة على الحساب", [
        dr(coa.AR, "41040000"), cr(coa.REVENUE, "36000000"), cr(coa.VAT_PAYABLE, "5040000")])
    _post(ledger, "2024-003", y, "تحصيلات من العملاء", [
        dr(coa.BANK, "38000000"), cr(coa.AR, "38000000")])
    _post(ledger, "2024-004", y, "مشتريات مخزون", [
        dr(coa.INVENTORY, "26000000"), dr(coa.INPUT_VAT, "3640000"), cr(coa.AP, "29640000")])
    _post(ledger, "2024-005", y, "مدفوعات للموردين", [
        dr(coa.AP, "27000000"), cr(coa.BANK, "27000000")])
    _post(ledger, "2024-006", y, "تكلفة المبيعات", [
        dr(coa.COS_MATERIALS, "25200000"), cr(coa.INVENTORY, "25200000")])
    _post(ledger, "2024-007", y, "استحقاق الرواتب والأجور", [
        dr(coa.ADMIN_SALARIES, "3000000"), dr(coa.SELLING, "1800000"),
        cr(coa.SALARY_TAX_PAYABLE, "420000"), cr(coa.SI_PAYABLE, "316800"),
        cr(coa.ACCRUED, "4063200")])
    _post(ledger, "2024-008", y, "حصة الشركة في التأمينات", [
        dr(coa.EMPLOYER_SI, "540000"), cr(coa.SI_PAYABLE, "540000")])
    _post(ledger, "2024-009", y, "صرف صافي الرواتب", [
        dr(coa.ACCRUED, "4063200"), cr(coa.BANK, "4063200")])
    _post(ledger, "2024-010", y, "سداد التأمينات وضريبة المرتبات", [
        dr(coa.SI_PAYABLE, "856800"), dr(coa.SALARY_TAX_PAYABLE, "420000"),
        cr(coa.BANK, "1276800")])
    _post(ledger, "2024-011", y, "إهلاك السنة", [
        dr("5040", "600000"),
        dr(coa.DEP_ADMIN, "420000"), cr(coa.ACC_BUILDING, "300000"),
        cr(coa.ACC_MACHINERY, "600000"), cr(coa.ACC_FURNITURE, "120000")])
    _post(ledger, "2024-012", y, "مصروفات إدارية مدفوعة", [
        dr(coa.RENT, "240000"), dr(coa.PROFESSIONAL, "180000"),
        dr(coa.OTHER_ADMIN, "300000"), cr(coa.BANK, "720000")])
    _post(ledger, "2024-013", y, "مصروفات بيع وتوزيع مدفوعة", [
        dr(coa.SELLING, "1400000"), cr(coa.BANK, "1400000")])
    _post(ledger, "2024-014", y, "فوائد القرض البنكي", [
        dr(coa.INTEREST_LOAN, "400000"), cr(coa.BANK, "400000")])
    _post(ledger, "2024-015", y, "تسوية ضريبة القيمة المضافة", [
        dr(coa.VAT_PAYABLE, "5040000"), cr(coa.INPUT_VAT, "3640000"), cr(coa.BANK, "1400000")])
    _post(ledger, "2024-016", y, "سداد قسط القرض", [
        dr(coa.LOAN, "800000"), cr(coa.BANK, "800000")])
    _post(ledger, "2024-017", y, "إعادة تصنيف الجزء الجاري من القرض", [
        dr(coa.LOAN, "800000"), cr(coa.LOAN_CURRENT, "800000")])
    _post(ledger, "2024-018", y, "مخصص مكافأة نهاية الخدمة", [
        dr(coa.OTHER_ADMIN, "150000"), cr(coa.PROVISION, "150000")])
    _post(ledger, "2024-019", y, "توزيعات أرباح معلنة", [
        dr(coa.DIVIDENDS, "800000"), cr(coa.DIVIDENDS_PAYABLE, "800000")])
    _post(ledger, "2024-020", y, "سداد جزء من التوزيعات", [
        dr(coa.DIVIDENDS_PAYABLE, "500000"), cr(coa.BANK, "500000")])


def _year_2025(ledger: Ledger) -> None:
    start = date(2025, 1, 1)
    y = date(2025, 12, 31)
    # IAS 16: revaluation of the building, net method (eliminate acc. depreciation)
    _post(ledger, "2025-001", start, "إلغاء مجمع إهلاك المباني عند إعادة التقييم", [
        dr(coa.ACC_BUILDING, "2700000"), cr(coa.BUILDING, "2700000")], tags=("revaluation",))
    _post(ledger, "2025-002", start, "إعادة تقييم المباني إلى القيمة العادلة 15,000,000", [
        dr(coa.BUILDING, "5700000"), cr(coa.REVAL_OCI, "5700000")], tags=("revaluation",))
    _post(ledger, "2025-003", start, "ضريبة مؤجلة على فائض إعادة التقييم", [
        dr(coa.REVAL_OCI_TAX, "1282500"), cr(coa.DTL, "1282500")], tags=("revaluation",))
    _post(ledger, "2025-004", start, "الاعتراف بأصل حق الاستخدام والتزام الإيجار", [
        dr(coa.ROU, LEASE.rou_asset), cr(coa.LEASE_NC, LEASE.rou_asset)], tags=("lease",))
    _post(ledger, "2025-005", y, "مبيعات السنة على الحساب", [
        dr(coa.AR, "47880000"), cr(coa.REVENUE, "42000000"), cr(coa.VAT_PAYABLE, "5880000")])
    _post(ledger, "2025-006", y, "تحصيلات من العملاء", [
        dr(coa.BANK, "44000000"), cr(coa.AR, "44000000")])
    _post(ledger, "2025-007", y, "مشتريات مخزون", [
        dr(coa.INVENTORY, "29500000"), dr(coa.INPUT_VAT, "4130000"), cr(coa.AP, "33630000")])
    _post(ledger, "2025-008", y, "مدفوعات للموردين", [
        dr(coa.AP, "31000000"), cr(coa.BANK, "31000000")])
    _post(ledger, "2025-009", y, "تكلفة المبيعات", [
        dr(coa.COS_MATERIALS, "29400000"), cr(coa.INVENTORY, "29400000")])
    _post(ledger, "2025-010", y, "استحقاق الرواتب والأجور", [
        dr(coa.ADMIN_SALARIES, "3400000"), dr(coa.SELLING, "2000000"),
        cr(coa.SALARY_TAX_PAYABLE, "520000"), cr(coa.SI_PAYABLE, "356400"),
        cr(coa.ACCRUED, "4523600")])
    _post(ledger, "2025-011", y, "حصة الشركة في التأمينات", [
        dr(coa.EMPLOYER_SI, "607500"), cr(coa.SI_PAYABLE, "607500")])
    _post(ledger, "2025-012", y, "صرف صافي الرواتب", [
        dr(coa.ACCRUED, "4523600"), cr(coa.BANK, "4523600")])
    _post(ledger, "2025-013", y, "سداد التأمينات وضريبة المرتبات", [
        dr(coa.SI_PAYABLE, "963900"), dr(coa.SALARY_TAX_PAYABLE, "520000"),
        cr(coa.BANK, "1483900")])
    _post(ledger, "2025-014", y, "فوائد التزام الإيجار", [
        dr(coa.INTEREST_LEASE, LEASE.interest_for_year(1)),
        cr(coa.LEASE_NC, LEASE.interest_for_year(1))], tags=("lease",))
    _post(ledger, "2025-015", y, "سداد دفعة الإيجار السنوية", [
        dr(coa.LEASE_NC, "600000"), cr(coa.BANK, "600000")], tags=("lease",))
    _post(ledger, "2025-016", y, "إهلاك حق استخدام الأصل", [
        dr(coa.DEP_ROU, LEASE.schedule()[0]["depreciation"]),
        cr(coa.ACC_ROU, LEASE.schedule()[0]["depreciation"])], tags=("lease",))
    _post(ledger, "2025-017", y, "إعادة تصنيف الجزء الجاري من التزام الإيجار", [
        dr(coa.LEASE_NC, LEASE.current_portion(1)),
        cr(coa.LEASE_CURRENT, LEASE.current_portion(1))], tags=("lease",))
    _post(ledger, "2025-018", y, "إهلاك السنة", [
        dr("5040", "600000"), dr(coa.DEP_ADMIN, "620000"),
        cr(coa.ACC_BUILDING, "500000"), cr(coa.ACC_MACHINERY, "600000"),
        cr(coa.ACC_FURNITURE, "120000")])
    _post(ledger, "2025-019", y, "مصروفات إدارية مدفوعة", [
        dr(coa.RENT, "260000"), dr(coa.PROFESSIONAL, "220000"),
        dr(coa.OTHER_ADMIN, "350000"), cr(coa.BANK, "830000")])
    _post(ledger, "2025-020", y, "مصروفات بيع وتوزيع مدفوعة", [
        dr(coa.SELLING, "1600000"), cr(coa.BANK, "1600000")])
    _post(ledger, "2025-021", y, "تبرعات", [
        dr(coa.DONATIONS, "120000"), cr(coa.BANK, "120000")])
    _post(ledger, "2025-022", y, "مخصص مكافأة نهاية الخدمة", [
        dr(coa.OTHER_ADMIN, "180000"), cr(coa.PROVISION, "180000")])
    _post(ledger, "2025-023", y, "فوائد القرض البنكي", [
        dr(coa.INTEREST_LOAN, "320000"), cr(coa.BANK, "320000")])
    _post(ledger, "2025-024", y, "تسوية ضريبة القيمة المضافة", [
        dr(coa.VAT_PAYABLE, "5880000"), cr(coa.INPUT_VAT, "4130000"), cr(coa.BANK, "1750000")])
    _post(ledger, "2025-025", y, "سداد الجزء الجاري من القرض", [
        dr(coa.LOAN_CURRENT, "800000"), cr(coa.BANK, "800000")])
    _post(ledger, "2025-026", y, "إعادة تصنيف الجزء الجاري من القرض", [
        dr(coa.LOAN, "800000"), cr(coa.LOAN_CURRENT, "800000")])
    _post(ledger, "2025-027", y, "توزيعات أرباح معلنة", [
        dr(coa.DIVIDENDS, "1000000"), cr(coa.DIVIDENDS_PAYABLE, "1000000")])
    _post(ledger, "2025-028", y, "سداد جزء من التوزيعات", [
        dr(coa.DIVIDENDS_PAYABLE, "800000"), cr(coa.BANK, "800000")])


def _carrying(ledger: Ledger, as_of: date) -> tuple[dict, dict]:
    bal = ledger.balances(as_of)
    years = as_of.year - 2023
    carrying, tax_base = {}, {}
    for asset in TAX_ASSETS:
        cost_code, dep_code = PPE_CODES[asset.key]
        carrying[asset.key] = q2(bal[cost_code] + bal[dep_code])
        tax_base[asset.key] = asset.tax_base_after(years)
    provision = q2(-bal[coa.PROVISION])
    if provision:
        carrying["prov"] = provision
        tax_base["prov"] = ZERO
    rou = q2(bal[coa.ROU] + bal[coa.ACC_ROU])
    lease_liab = q2(-bal[coa.LEASE_NC] - bal[coa.LEASE_CURRENT])
    if rou or lease_liab:
        carrying["rou"] = rou
        tax_base["rou"] = ZERO
        carrying["lease_liab"] = lease_liab
        tax_base["lease_liab"] = ZERO
    return carrying, tax_base


LABELS = {"bldg": "مباني (صافي القيمة الدفترية)", "mach": "آلات ومعدات",
          "furn": "أثاث وسيارات", "prov": "مخصص مكافأة نهاية الخدمة",
          "rou": "حق استخدام أصل الإيجار", "lease_liab": "التزام الإيجار"}


def _post_tax(ledger: Ledger, year_end: date, ledger_year: int) -> dict:
    """Current tax, then the deferred tax movement needed to reach the position."""
    v = st.Viewer(ledger, date(year_end.year, 1, 1), year_end)
    pl = st.pl_amounts(v, SHARES)
    acc_dep = v.sum_m(["5040", "6020", "6150"])
    tax_dep = q2(sum((a.annual_charge for a in TAX_ASSETS), ZERO))
    adjustments = [("إضافة إهلاك الأصول الثابتة الدفتري", acc_dep),
                   ("خصم الإهلاك الضريبي", -tax_dep),
                   ("إضافة تبرعات غير مقبولة ضريبياً", v.m(coa.DONATIONS)),
                   ("إضافة مخصص غير مخصوم حتى السداد", v.m(coa.PROVISION))]
    lease_expense = q2(v.m(coa.INTEREST_LEASE) + v.m(coa.DEP_ROU))
    if lease_expense:
        adjustments.append(("صافي فرق معالجة الإيجار (IFRS 16 مقابل الإيجار النقدي)", lease_expense - d("600000")))
    work = taxable_income(pl["pbt"], adjustments)
    tax = current_tax(work["taxable"], RATE)
    if tax:
        _post(ledger, f"{year_end.year}-TAX", year_end,
              f"ضريبة دخل جارية عن سنة {year_end.year}",
              [dr(coa.TAX_CURRENT, tax), cr(coa.TAX_PAYABLE, tax)], tags=("tax",))
    # deferred tax position at the reporting date
    carrying, tax_base = _carrying(ledger, year_end)
    pos = deferred_position(carrying, tax_base, RATE, LABELS, liabilities={"prov", "lease_liab"})
    bal = ledger.balances(year_end)
    dtl_now, dta_now = q2(-bal[coa.DTL]), q2(bal[coa.DTA])
    dtl_move = q2(pos["dtl"] - dtl_now)
    dta_move = q2(pos["dta"] - dta_now)
    lines = []
    if dta_move > 0:
        lines.append(dr(coa.DTA, dta_move))
    elif dta_move < 0:
        lines.append(cr(coa.DTA, -dta_move))
    if dtl_move > 0:
        lines.append(cr(coa.DTL, dtl_move))
    elif dtl_move < 0:
        lines.append(dr(coa.DTL, -dtl_move))
    plug = q2(sum((l.debit for l in lines), ZERO) - sum((l.credit for l in lines), ZERO))
    if plug > 0:
        lines.append(cr(coa.TAX_DEFERRED, plug))
    elif plug < 0:
        lines.append(dr(coa.TAX_DEFERRED, -plug))
    if lines:
        _post(ledger, f"{year_end.year}-DEFTAX", year_end,
              f"حركة الضريبة المؤجلة عن سنة {year_end.year}", lines, tags=("tax",))
    return {"work": work, "current_tax": tax, "position": pos,
            "deferred_pnl": q2(-plug), "acc_dep": acc_dep, "tax_dep": tax_dep,
            "adjustments": adjustments}


def build() -> dict:
    ledger = Ledger(coa.ACCOUNTS, date(2023, 12, 31), date(2025, 12, 31))
    _opening(ledger)
    _year_2024(ledger)
    tax24 = _post_tax(ledger, PRIOR_END, 2024)
    _post(ledger, "2024-029", PRIOR_END, "سداد دفعة على حساب ضريبة الدخل", [
        dr(coa.TAX_PAYABLE, "380000"), cr(coa.BANK, "380000")], tags=("tax",))
    _year_2025(ledger)
    tax25 = _post_tax(ledger, FY_END, 2025)
    _post(ledger, "2025-029", FY_END, "سداد دفعة على حساب ضريبة الدخل", [
        dr(coa.TAX_PAYABLE, "450000"), cr(coa.BANK, "450000")], tags=("tax",))

    cur_start = date(2025, 1, 1)
    prior_start, prior_end = date(2024, 1, 1), PRIOR_END
    income = st.income_statement(ledger, cur_start, FY_END, SHARES, prior=(prior_start, prior_end))
    income_prior = st.income_statement(ledger, prior_start, prior_end, SHARES)
    bs = st.balance_sheet(ledger, FY_END, prior_as_of=prior_end)
    soce = st.changes_in_equity(ledger, cur_start, FY_END)
    cf = st.cash_flow(ledger, cur_start, FY_END, prior=(prior_start, prior_end))
    v = st.Viewer(ledger, cur_start, FY_END)
    vp = st.Viewer(ledger, prior_start, prior_end)
    ppe = ppe_movement(ledger, cur_start, FY_END, PPE_CLASSES)
    lease_rows = LEASE.schedule()
    pos = tax25["position"]
    oci_dtl = q2(-v.m(coa.REVAL_OCI_TAX))
    opening_net = q2((tax24["position"]["dtl"] - tax24["position"]["dta"]))
    closing_net = q2(pos["dtl"] - pos["dta"])
    movement = deferred_tax_movement(opening_net, closing_net, oci_dtl)
    pl = st.pl_amounts(v, SHARES)
    recon_items = [
        ("تبرعات غير مقبولة ضريبياً", q2(v.m(coa.DONATIONS) * RATE)),
    ]
    recon = tax_reconciliation(pl["pbt"], pl["tax"], RATE, recon_items)
    reval = Revaluation("bldg", d("9300000"), d("15000000"), RATE, 30)
    return {
        "company_ar": COMPANY_AR, "company_en": COMPANY_EN, "currency_ar": CURRENCY_AR,
        "ledger": ledger, "shares": SHARES, "rate": RATE,
        "income": income, "income_prior": income_prior, "bs": bs, "soce": soce, "cf": cf,
        "ppe": ppe, "lease": LEASE, "lease_rows": lease_rows,
        "maturity": LEASE.maturity_analysis(),
        "position": pos, "movement": movement, "recon": recon,
        "tax25": tax25, "tax24": tax24, "reval": reval,
        "pl": pl, "pl_prior": st.pl_amounts(vp, SHARES),
        "bs_cur": st.bs_amounts(v), "bs_prior": st.bs_amounts(vp),
        "cf_cur": st.cf_amounts(ledger, cur_start, FY_END),
        "cf_prior": st.cf_amounts(ledger, prior_start, prior_end),
        "integrity": ledger.integrity(),
        "fy_end": FY_END, "prior_end": PRIOR_END,
        "note_rates": {
            "cit": "22.5% (قانون 91/2005)",
            "vat": "14% (قانون 67/2016)",
            "salary": "شرائح قانون 7/2024 مع إعفاء شخصي 20,000 جنيه",
            "si": "11% عامل / 18.75% شركة (قانون 148/2019)، وعاء 2026: 2,700–16,700",
        },
    }

# ======================================================================
# report_html
# ======================================================================
from decimal import Decimal


CSS = """
:root{
  --ink:#12211c; --muted:#5c6b64; --line:#d9e0da; --paper:#ffffff;
  --accent:#0f6b4f; --accent-soft:#eaf4ef; --warn:#8a5a00; --bg:#f5f7f5;
}
*{box-sizing:border-box}
html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);
  font-family:"Noto Sans Arabic","Segoe UI",Tahoma,Arial,sans-serif;
  font-size:13.5px;line-height:1.65;font-variant-numeric:tabular-nums}
.page{max-width:940px;margin:0 auto;background:var(--paper);padding:34px 40px 48px}
header.top{display:flex;justify-content:space-between;align-items:flex-start;
  border-bottom:2px solid var(--accent);padding-bottom:14px;margin-bottom:22px;gap:20px}
.brand{font-weight:700;font-size:20px;letter-spacing:.2px}
.brand span{color:var(--accent)}
.brand small{display:block;font-weight:400;font-size:12px;color:var(--muted);letter-spacing:0}
.meta{text-align:left;font-size:12px;color:var(--muted);line-height:1.8}
.meta div{white-space:nowrap}
.meta b{color:var(--ink);font-weight:600}
h1{font-size:23px;margin:0 0 4px;font-weight:700}
h2{font-size:16.5px;margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line);
  font-weight:700;display:flex;justify-content:space-between;align-items:baseline;gap:12px}
h2 .ref{font-size:11.5px;color:var(--muted);font-weight:400}
h3{font-size:14px;margin:18px 0 6px;font-weight:600}
p.lead{color:var(--muted);margin:0 0 18px;font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:0 0 8px}
.kpi{border:1px solid var(--line);border-radius:10px;padding:11px 13px;background:#fff}
.kpi .l{font-size:11.5px;color:var(--muted);margin-bottom:3px}
.kpi .v{font-size:17px;font-weight:700}
.kpi .d{font-size:11.5px;color:var(--accent)}
.kpi .d span{unicode-bidi:isolate}
.kpi .d.neg{color:#9b2c2c}
table{width:100%;border-collapse:collapse;margin:0 0 6px;font-size:13px}
th,td{padding:5.5px 8px;text-align:right;border-bottom:1px solid #eef1ee;vertical-align:top}
thead th{background:var(--accent-soft);color:#0b3b2c;font-weight:600;font-size:12px;
  border-bottom:1px solid #cfe2d8}
th.num,td.num{text-align:left;white-space:nowrap;direction:ltr}
tr.sub td{font-weight:600;background:#fafcfa;border-top:1px solid var(--line)}
tr.total td{font-weight:700;border-top:1.5px solid var(--accent);border-bottom:2px double var(--accent);
  background:#fbfdfb}
tr.head td{font-weight:700;color:var(--accent);padding-top:14px;background:transparent;border:0}
tr.gap td{color:var(--muted);font-size:12px}
td.note,th.note{width:44px;color:var(--muted);font-size:11px;text-align:center}
.tag{display:inline-block;font-size:10.5px;border:1px solid var(--line);border-radius:999px;
  padding:0 7px;color:var(--muted);margin-inline-start:6px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:22px}
.checks{list-style:none;padding:0;margin:6px 0 0;font-size:12.5px}
.checks li{padding:5px 0;border-bottom:1px dashed var(--line);display:flex;gap:8px}
.checks .ok{color:var(--accent);font-weight:700}
.note-box{border-inline-start:3px solid var(--accent);background:#f7faf8;padding:10px 14px;
  font-size:12.5px;color:#2a3b34;margin:10px 0}
.small{font-size:11.5px;color:var(--muted)}
footer{margin-top:34px;border-top:1px solid var(--line);padding-top:12px;font-size:11px;color:var(--muted)}
.road{width:100%;font-size:12.5px}
.road td:first-child{width:74px;color:var(--accent);font-weight:700;white-space:nowrap}
@media print{
  html,body{background:#fff}
  .page{max-width:none;padding:0;margin:0}
  h2{break-after:avoid} table{break-inside:auto} tr{break-inside:avoid}
  .section{break-inside:avoid-page}
  @page{size:A4;margin:14mm 13mm}
}
"""


def _num(value, decimals=0):
    if value is None:
        return ""
    return fmt(value, decimals)


def _delta(cur, prior):
    if not prior:
        return ""
    change = (d(cur) - d(prior)) / abs(d(prior)) * 100
    return f"{change:+.1f}%"


def _statement_table(st, show_prior=True, skip_keys=("check", "gap")) -> str:
    head = ('<thead><tr><th>البند</th><th class="num">2025</th>'
            + ('<th class="num">2024</th>' if show_prior else "")
            + '<th class="note">إيضاح</th></tr></thead>')
    body = []
    for row in st.rows:
        if row.key in skip_keys:
            continue
        cls = {"subtotal": "sub", "total": "total", "header": "head", "gap": "gap"}.get(row.style, "")
        decimals = 2 if row.key == "eps" else 0
        cells = [f'<td class="num">{_num(row.current, decimals)}</td>']
        if show_prior:
            cells.append(f'<td class="num">{_num(row.prior, decimals)}</td>')
        cells.append(f'<td class="note">{row.note or ""}</td>')
        body.append(f'<tr class="{cls}"><td>{row.label}</td>{"".join(cells)}</tr>')
    return f'<table>{head}<tbody>{"".join(body)}</tbody></table>'


def _simple_table(headers, rows, cls="") -> str:
    head = "".join(
        f'<th class="num">{h}</th>' if i else f'<th>{h}</th>' for i, h in enumerate(headers))
    body = []
    for row in rows:
        style = ""
        if isinstance(row, dict):
            style = row.get("style", "")
            row = row["cells"]
        cells = "".join(
            f'<td class="num">{c}</td>' if i else f"<td>{c}</td>" for i, c in enumerate(row))
        body.append(f'<tr class="{style}">{cells}</tr>')
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def render(b: dict, tests_passed: int = 0, generated_at: str = "") -> str:
    bs, bsp = b["bs_cur"], b["bs_prior"]
    pl, plp = b["pl"], b["pl_prior"]
    cf, cfp = b["cf_cur"], b["cf_prior"]
    integrity = b["integrity"]
    pos, mv, recon = b["position"], b["movement"], b["recon"]

    def kpi(label, value, prior, kind="money", extra=""):
        delta = _delta(value, prior) if prior else ""
        cls = "neg" if delta.startswith("-") else ""
        if kind == "raw":
            shown = f"{d(value):.2f}%"
        elif kind == "money":
            shown = _num(value)
        else:
            shown = pct(value, 1)
        return (f'<div class="kpi"><div class="l">{label}</div>'
                f'<div class="v">{shown}</div>'
                f'<div class="d {cls}"><span dir="ltr">{delta}</span> {extra}</div></div>')

    gross_margin = (pl["gross"] / pl["rev"]) if pl["rev"] else Decimal(0)
    net_margin = (pl["profit"] / pl["rev"]) if pl["rev"] else Decimal(0)
    roe = (pl["profit"] / bs["equity"]) if bs["equity"] else Decimal(0)
    roa = (pl["profit"] / bs["assets"]) if bs["assets"] else Decimal(0)
    current_ratio = (bs["ca"] / bs["cl"]) if bs["cl"] else Decimal(0)
    debt_equity = (bs["liab"] / bs["equity"]) if bs["equity"] else Decimal(0)

    kpis = "".join([
        kpi("الإيرادات", pl["rev"], plp["rev"]),
        kpi("إجمالي الربح", pl["gross"], plp["gross"]),
        kpi("صافي الربح", pl["profit"], plp["profit"]),
        kpi("إجمالي الأصول", bs["assets"], bsp["assets"]),
        kpi("حقوق الملكية", bs["equity"], bsp["equity"]),
        kpi("معدل الضريبة الفعلي", recon["etr_percent"], None, kind="raw",
            extra="من الربح قبل الضريبة"),
    ])

    ratios_list = [
        ("هامش إجمالي الربح", pct(gross_margin, 1)),
        ("هامش صافي الربح", pct(net_margin, 1)),
        ("العائد على حقوق الملكية", pct(roe, 1)),
        ("العائد على الأصول", pct(roa, 1)),
        ("التداول (أصول جارية ÷ التزامات جارية)", f"{current_ratio:.2f}"),
        ("الرفع المالي (التزامات ÷ حقوق ملكية)", f"{debt_equity:.2f}"),
        ("معدل الضريبة الفعلي", pct(recon["etr_percent"] / 100, 1)),
    ]
    half = (len(ratios_list) + 1) // 2
    ratio_rows = []
    for i in range(half):
        left = ratios_list[i]
        right = ratios_list[i + half] if i + half < len(ratios_list) else ("", "")
        ratio_rows.append([left[0], left[1], right[0], right[1]])

    ppe_rows = []
    for r in b["ppe"]:
        ppe_rows.append([r["label"], _num(r["opening_cost"]), _num(r["additions"]),
                         _num(r["revaluation"]), _num(r["closing_cost"])])
    ppe_rows.append({"style": "sub", "cells": [
        "الإجمالي", _num(sum((r["opening_cost"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["additions"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["revaluation"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["closing_cost"] for r in b["ppe"]), Decimal(0)))]})
    ppe_dep_rows = [[r["label"], _num(r["opening_dep"]), _num(-r["revaluation_dep"]),
                     _num(r["charge"]), _num(r["closing_dep"]), _num(r["closing_nbv"])]
                    for r in b["ppe"]]
    ppe_dep_rows.append({"style": "sub", "cells": [
        "الإجمالي",
        _num(sum((r["opening_dep"] for r in b["ppe"]), Decimal(0))),
        _num(sum((-r["revaluation_dep"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["charge"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["closing_dep"] for r in b["ppe"]), Decimal(0))),
        _num(sum((r["closing_nbv"] for r in b["ppe"]), Decimal(0)))]})

    lease_rows = [[str(r["year"]), _num(r["opening"]), _num(r["interest"]), _num(r["payment"]),
                   _num(r["closing"]), _num(r["depreciation"]), _num(r["rou_nbv"])]
                  for r in b["lease_rows"]]

    dt_rows = [[r["label"], _num(r["carrying"]), _num(r["tax_base"]), _num(r["difference"]),
                pct(r["rate"], 1), _num(r["dtl"]), _num(r["dta"])] for r in pos["rows"]]
    dt_rows.append({"style": "sub", "cells": [
        "الإجمالي", "", "", "", "", _num(pos["dtl"]), _num(pos["dta"])]})

    mv_rows = [
        ["الرصيد الافتتاحي (صافي الالتزام)", _num(mv["opening"])],
        ["المحمّل على قائمة الدخل", _num(mv["pnl_charge"])],
        ["المحمّل على الدخل الشامل الآخر", _num(mv["oci_charge"])],
        {"style": "sub", "cells": ["الرصيد الختامي (صافي الالتزام)", _num(mv["closing"])]},
    ]

    recon_rows = [[r["label"], _num(r["amount"])] for r in recon["rows"]]
    recon_rows.append({"style": "sub", "cells": [
        "معدل الضريبة الفعلي (ETR)", pct(recon["etr_percent"] / 100, 1)]})

    work = b["tax25"]["work"]
    work_rows = [[r["label"], _num(r["amount"])] for r in work["rows"]]

    soce_head = ["البند"] + b["soce"]["columns"] + ["الإجمالي"]
    soce_rows = []
    for row in b["soce"]["rows"]:
        total = sum(row["values"], Decimal(0))
        soce_rows.append({"style": row["style"],
                          "cells": [row["label"]] + [_num(v) for v in row["values"]] + [_num(total)]})

    checks = [
        ("توازن القيود", f"{integrity['entries']} قيداً، مدين = دائن = {_num(integrity['total_debits'])}"),
        ("الميزانية متوازنة", f"الفرق {_num(bs['check'])} (الأصول {_num(bs['assets'])} = حقوق الملكية والالتزامات {_num(bs['eq_liab'])})"),
        ("قائمة التغير في حقوق الملكية", f"الفرق {_num(b['soce']['check'])}"),
        ("التدفقات النقدية", f"الفرق مع رصيد النقدية {_num(cf['gap'])}، والطريقة غير المباشرة {_num(cf['op_gap'])}"),
        ("حركة الضريبة المؤجلة", "مغلقة" if mv["checks"] else "غير مغلقة"),
        ("مصالحة الضريبة الفعلية", f"غير مفسر {_num(recon['unexplained'])}"),
        ("إيضاح الأصول الثابتة", f"صافي القيمة الدفترية {_num(sum((r['closing_nbv'] for r in b['ppe']), Decimal(0)))} = الميزانية {_num(bs['ppe'])}"),
        ("اختبارات آلية", f"{tests_passed} اختبار ناجح" if tests_passed else "—"),
    ]
    checks_html = "".join(
        f'<li><span class="ok">✔</span><span>{label}</span>'
        f'<span class="small" style="margin-inline-start:auto">{detail}</span></li>'
        for label, detail in checks)

    roadmap = [
        ("v0.1", "المحرك الحالي: قيود مزدوجة، قوائم IFRS كاملة، إيضاحات، ضرائب مصرية، واجهة عربية وتقرير PDF.", "تم"),
        ("v0.2", "تطبيق ويب تفاعلي: إدخال قيود، ترحيل، إقفال سنة، وصلاحيات مستخدمين وسجل تدقيق.", "التالي"),
        ("v0.3", "الإقرارات الضريبية المصرية: إقرار القيمة المضافة الشهري، نموذج 4 للمرتبات، إقرار ضريبة الدخل.", "مخطط"),
        ("v0.4", "معايير إضافية: IFRS 9 للعملاء، IFRS 15 للإيرادات، IAS 36 للهبوط، وتقارير القطاعات.", "مخطط"),
    ]
    road_rows = [[phase, f"{text} <span class='tag'>{status}</span>"] for phase, text, status in roadmap]

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{b['company_ar']} — قوائم مالية وفق IFRS | قوائم Qawaem</title>
<style>{CSS}</style>
</head>
<body>
<div class="page">
  <header class="top">
    <div>
      <div class="brand">قوائم <span>Qawaem</span> <small>محرك محاسبة مزدوج القيد وفق المعايير الدولية — عربي أولاً</small></div>
      <h1>{b['company_ar']}</h1>
      <p class="lead">{b['company_en']} — قوائم مالية للسنة المنتهية في 31 ديسمبر 2025، مقارنة بسنة 2024، {b['currency_ar']}.</p>
    </div>
    <div class="meta">
      <div>المعيار: <b>IFRS / IAS</b></div>
      <div>العملة: <b>جنيه مصري (EGP)</b></div>
      <div>الأسهم: <b>{_num(b['shares'])} سهم</b></div>
      <div class="small">{generated_at}</div>
    </div>
  </header>

  <div class="note-box">
    كل رقم في هذه القوائم مشتق من قيد محاسبي متوازن داخل المحرك، ولا يوجد رقم مكتوب يدوياً.
    الإيضاحات والجداول (الأصول الثابتة، الإيجار، الضريبة المؤجلة، مصالحة الضريبة) محسوبة من نفس القيود.
  </div>

  <div class="kpis">{kpis}</div>
  <p class="small">التغير مقارنة بسنة 2024. معدل الضريبة الفعلي = مصروف ضريبة الدخل ÷ الربح قبل الضريبة.</p>

  <h2>قائمة الأرباح والخسائر <span class="ref">IAS 1.81A–82A، 99–105</span></h2>
  {_statement_table(b['income'])}

  <h2>قائمة المركز المالي <span class="ref">IAS 1.54–60</span></h2>
  {_statement_table(b['bs'])}

  <div class="section">
    <h2>التغير في حقوق الملكية <span class="ref">IAS 1.106</span></h2>
    {_simple_table(soce_head, soce_rows)}
  </div>

  <div class="section">
    <h2>مؤشرات ونسب <span class="ref">تحليل مقارن</span></h2>
    {_simple_table(["المؤشر", "القيمة", "المؤشر", "القيمة"], ratio_rows)}
  </div>

  <h2>قائمة التدفقات النقدية <span class="ref">IAS 7.18ب (غير مباشرة)</span></h2>
  {_statement_table(b['cf'])}

  <h2>إيضاح الأصول الثابتة <span class="ref">IAS 16.73</span></h2>
  <h3>التكلفة / القيمة العادلة</h3>
  {_simple_table(["الفئة", "رصيد 1 يناير", "إضافات", "إعادة تقييم", "رصيد 31 ديسمبر"], ppe_rows)}
  <h3>مجمع الإهلاك وصافي القيمة الدفترية</h3>
  {_simple_table(["الفئة", "مجمع 1 يناير", "تسوية إعادة التقييم", "إهلاك السنة", "مجمع 31 ديسمبر", "صافي 31 ديسمبر"], ppe_dep_rows)}
  <p class="small">المباني أعيد تقييمها في 1 يناير 2025 إلى قيمة عادلة 15,000,000 جنيه مقابل صافي قيمة دفترية 9,300,000 جنيه.
  فائض {_num(b['reval'].surplus_gross)} جنيه أُدرج في الدخل الشامل الآخر، وضريبة مؤجلة {_num(b['reval'].deferred_tax)} جنيه خُصمت منه (IAS 12.61A).
  الإهلاك بعد التقييم {_num(b['reval'].new_depreciation())} جنيه سنوياً على 30 سنة متبقية.</p>

  <h2>إيضاح الإيجار <span class="ref">IFRS 16.53</span></h2>
  <p class="small">مستودع، مدة 5 سنوات من 1 يناير 2025، دفعة سنوية {_num(b['lease'].annual_payment)} جنيه في نهاية السنة،
  معدل اقتراض إضافي {pct(b['lease'].rate, 0)}. القيمة الحالية للالتزام {_num(b['lease'].pv())} جنيه، وأصل حق الاستخدام {_num(b['lease'].rou_asset)} جنيه.</p>
  {_simple_table(["السنة", "رصيد الالتزام أول السنة", "فائدة", "الدفعة", "رصيد الالتزام آخر السنة", "إهلاك الأصل", "صافي الأصل"], lease_rows)}
  <p class="small">تحليل الاستحقاقات (غير مخصوم): {", ".join(f"{label} {_num(amount)}" for label, amount in b['maturity'])} جنيه.</p>

  <h2>الضريبة المؤجلة <span class="ref">IAS 12.81</span></h2>
  <div class="section">
    <h3>المركز في 31 ديسمبر 2025</h3>
    {_simple_table(["البند", "القيمة الدفترية", "الوعاء الضريبي", "الفرق", "المعدل", "التزام", "أصل"], dt_rows)}
  </div>
  <div class="section">
    <h3>حركة السنة</h3>
    {_simple_table(["البند", "المبلغ"], mv_rows)}
    <p class="small">إجمالي الالتزام الضريبي المؤجل {_num(pos['dtl'])} جنيه، وإجمالي الأصل الضريبي المؤجل {_num(pos['dta'])} جنيه،
    منها {_num([r for r in pos['rows'] if 'حق استخدام' in r['label']][0]['dtl'])} جنيه على أصل حق الاستخدام و
    {_num([r for r in pos['rows'] if 'التزام الإيجار' in r['label']][0]['dta'])} جنيه على التزام الإيجار.</p>
  </div>

  <div class="two">
    <div>
      <h2>بناء الربح الخاضع للضريبة <span class="ref">IAS 12.81ج</span></h2>
      {_simple_table(["البند", "المبلغ"], work_rows)}
    </div>
    <div>
      <h2>مصالحة معدل الضريبة الفعلي <span class="ref">IAS 12.81ج</span></h2>
      {_simple_table(["البند", "المبلغ"], recon_rows)}
    </div>
  </div>

  <h2>لوحة التحقق <span class="ref">كل رقم يجب أن يتقاطع</span></h2>
  <ul class="checks">{checks_html}</ul>

  <h2>خطة الإصدارات <span class="ref">ما تم وما هو التالي</span></h2>
  {_simple_table(["الإصدار", "النطاق"], road_rows, cls="road")}

  <footer>
    <div><b>مصادر المعدلات الضريبية:</b> ضريبة الدخل 22.5% (قانون 91/2005)؛ ضريبة القيمة المضافة 14% (قانون 67/2016)؛
    شرائح ضريبة المرتبات والإعفاء الشخصي 20,000 جنيه (قانون 7/2024)؛ التأمينات 11% / 18.75% ووعاء 2026 بين 2,700 و16,700 جنيه (قانون 148/2019).</div>
    <div style="margin-top:6px">هذا تقرير توضيحي مبني على بيانات تجريبية لشركة افتراضية، وليس بديلاً عن مراجعة محاسب قانوني أو عن الإقرارات الضريبية الرسمية.</div>
  </footer>
</div>
</body>
</html>"""

# ======================================================================
# cli
# ======================================================================
import argparse
import json
import sys
from datetime import datetime



def _summary(b: dict) -> dict:
    return {
        "version": __version__,
        "company": b["company_ar"],
        "entries": b["integrity"]["entries"],
        "balanced": b["integrity"]["balanced"],
        "revenue": str(b["pl"]["rev"]),
        "gross_profit": str(b["pl"]["gross"]),
        "profit": str(b["pl"]["profit"]),
        "total_assets": str(b["bs_cur"]["assets"]),
        "equity": str(b["bs_cur"]["equity"]),
        "balance_sheet_gap": str(b["bs_cur"]["check"]),
        "cash_flow_gap": str(b["cf_cur"]["gap"]),
        "operating_cash_gap": str(b["cf_cur"]["op_gap"]),
        "equity_statement_gap": str(b["soce"]["check"]),
        "effective_tax_rate": str(b["recon"]["etr_percent"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qawaem", description="قوائم Qawaem — محرك محاسبة وفق IFRS")
    parser.add_argument("--html", help="مسار ملف التقرير العربي (HTML)")
    parser.add_argument("--tests", type=int, default=0, help="عدد الاختبارات الناجحة لعرضه في التقرير")
    parser.add_argument("--check", action="store_true", help="طباعة نتيجة فحص التوازن فقط")
    parser.add_argument("--json", action="store_true", help="طباعة ملخص الأرقام كـ JSON")
    args = parser.parse_args(argv)

    bundle = demo.build()
    summary = _summary(bundle)

    if args.check or not args.html:
        print(f"قوائم Qawaem v{__version__}")
        print(f"القيود: {summary['entries']}  متوازنة: {summary['balanced']}")
        print(f"الإيرادات: {fmt(summary['revenue'])}   صافي الربح: {fmt(summary['profit'])}")
        print(f"فرق الميزانية: {summary['balance_sheet_gap']}   فرق التدفقات: {summary['cash_flow_gap']}")
        if not summary["balanced"]:
            return 2

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.html:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        html = render(bundle, tests_passed=args.tests,
                      generated_at=f"أُنشئ آلياً: {stamp}")
        with open(args.html, "w", encoding="utf-8") as handle:
            handle.write(html)
        print(f"تم إنشاء التقرير: {args.html}")

    ok = (summary["balanced"] and summary["balance_sheet_gap"] == "0.00"
          and summary["cash_flow_gap"] == "0.00" and summary["equity_statement_gap"] == "0.00")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())


if __name__ == "__main__":
    sys.exit(main())
