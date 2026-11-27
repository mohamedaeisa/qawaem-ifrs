from __future__ import annotations
"""Ledger and money behaviour: the invariants everything else stands on."""
from datetime import date
from decimal import Decimal

import pytest

import qawaem
coa = qawaem.coa
from qawaem import Entry, Ledger, LedgerError, cr, dr
from qawaem import d, fmt, pct, q2


def new_ledger() -> Ledger:
    return Ledger(coa.ACCOUNTS, date(2024, 1, 1), date(2024, 12, 31))


def entry(eid="E1", when=date(2024, 3, 1), lines=None, memo="قيد اختبار", tags=()):
    return Entry(eid, when, memo, tuple(lines or [dr("1010", "100"), cr("4010", "100")]), tags=tags)


# ------------------------------------------------------------------ money
def test_q2_rounds_half_up():
    assert q2("10.005") == Decimal("10.01")
    assert q2("10.004") == Decimal("10.00")


def test_d_rejects_float():
    with pytest.raises(TypeError):
        d(10.5)


def test_fmt_groups_and_parenthesises_negatives():
    assert fmt("1234567.4") == "1,234,567"
    assert fmt("-2500") == "(2,500)"


def test_pct():
    assert pct("0.2416", 1) == "24.2%"


# ----------------------------------------------------------------- ledger
def test_posting_a_balanced_entry():
    led = new_ledger()
    led.post(entry())
    assert led.total_debits() == led.total_credits() == Decimal("100.00")


def test_unbalanced_entry_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="not balanced"):
        led.post(entry(lines=[dr("1010", "100"), cr("4010", "99")]))


def test_unknown_account_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="unknown account"):
        led.post(entry(lines=[dr("9999", "100"), cr("4010", "100")]))


def test_duplicate_entry_id_is_rejected():
    led = new_ledger()
    led.post(entry())
    with pytest.raises(LedgerError, match="duplicate entry id"):
        led.post(entry())


def test_negative_amount_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="negative"):
        led.post(entry(lines=[dr("1010", "-100"), cr("4010", "-100")]))


def test_line_with_both_sides_is_rejected():
    led = new_ledger()
    from qawaem import Line
    with pytest.raises(LedgerError, match="both debit and credit"):
        led.post(entry(lines=[Line("1010", debit=d("100"), credit=d("1")), cr("4010", "100")]))


def test_zero_line_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="zero"):
        led.post(entry(lines=[dr("1010", "100"), cr("4010", "100"), dr("1020", "0")]))


def test_entry_outside_period_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="outside open period"):
        led.post(entry(when=date(2025, 1, 5)))


def test_memo_is_required():
    led = new_ledger()
    with pytest.raises(LedgerError, match="memo"):
        led.post(entry(memo="  "))


def test_empty_entry_is_rejected():
    led = new_ledger()
    with pytest.raises(LedgerError, match="no lines"):
        led.post(Entry("E9", date(2024, 2, 1), "فراغ", ()))


def test_balances_are_debit_minus_credit():
    led = new_ledger()
    led.post(entry())
    bal = led.balances(date(2024, 12, 31))
    assert bal["1010"] == Decimal("100.00")
    assert bal["4010"] == Decimal("-100.00")
    assert led.natural("4010", bal["4010"]) == Decimal("100.00")


def test_movements_respect_the_window():
    led = new_ledger()
    led.post(entry("E1", date(2024, 1, 15)))
    led.post(entry("E2", date(2024, 6, 15)))
    assert led.movements(date(2024, 1, 1), date(2024, 3, 31))["1010"] == Decimal("100.00")
    assert led.movements(date(2024, 1, 1), date(2024, 12, 31))["1010"] == Decimal("200.00")


def test_reversal_restores_the_books():
    led = new_ledger()
    led.post(entry())
    led.reverse("E1", date(2024, 3, 2))
    bal = led.balances(date(2024, 12, 31))
    assert bal["1010"] == 0 and bal["4010"] == 0
    assert len(led.entries()) == 2


def test_reversal_carries_its_own_id_and_tag():
    led = new_ledger()
    led.post(entry())
    rev = led.reverse("E1", date(2024, 3, 2))
    assert rev.id == "E1-REV"
    assert "reversal" in rev.tags


def test_integrity_reports_balanced():
    led = new_ledger()
    led.post(entry())
    assert led.integrity()["balanced"] is True


def test_year_end_close_zeroes_profit_and_loss_accounts():
    led = new_ledger()
    led.post(entry())
    led.year_end_close(date(2024, 12, 31))
    bal = led.balances(date(2024, 12, 31))
    assert bal["4010"] == 0
    assert bal["3100"] == Decimal("-100.00")


def test_closing_twice_is_refused_because_nothing_is_left():
    led = new_ledger()
    led.post(entry())
    led.year_end_close(date(2024, 12, 31))
    with pytest.raises(LedgerError, match="nothing to close"):
        led.year_end_close(date(2024, 12, 31))


def test_unknown_kind_is_rejected_at_account_level():
    from qawaem import Account
    with pytest.raises(LedgerError, match="unknown account kind"):
        Account("9000", "س", "x", "profit", "revenue")


def test_duplicate_account_code_is_rejected():
    with pytest.raises(LedgerError, match="duplicate account code"):
        Ledger([coa.account("1010"), coa.account("1010")], date(2024, 1, 1), date(2024, 12, 31))


"""IFRS 16 lease mechanics."""
from datetime import date
from decimal import Decimal

import pytest

from qawaem import Lease


def lease(**kwargs) -> Lease:
    base = dict(lease_id="L1", label_ar="مستودع", commencement=date(2025, 1, 1),
                term_years=5, annual_payment="600000", rate="0.12")
    base.update(kwargs)
    return Lease(**base)


def test_pv_of_five_payments_at_12_percent():
    # 600,000 x annuity factor 3.604776203 = 2,162,865.72
    assert lease().pv() == Decimal("2162865.72")


def test_pv_equals_payment_times_annuity_factor():
    l = lease()
    factor = (Decimal(1) - (Decimal(1) / (Decimal("1.12") ** 5))) / Decimal("0.12")
    assert l.pv() == (Decimal("600000") * factor).quantize(Decimal("0.01"))


def test_rou_asset_includes_initial_direct_costs():
    assert lease(initial_direct_costs="50000").rou_asset == Decimal("2212865.72")


def test_schedule_rolls_forward():
    rows = lease().schedule()
    for row in rows[:-1]:
        assert row["closing"] == row["opening"] + row["interest"] - row["payment"]


def test_schedule_ends_at_zero_liability():
    assert lease().schedule()[-1]["closing"] == 0


def test_first_year_interest_is_rate_times_pv():
    assert lease().schedule()[0]["interest"] == Decimal("259543.89")


def test_principal_repayments_sum_to_the_initial_liability():
    rows = lease().schedule()
    principal = sum((r["payment"] - r["interest"] for r in rows), Decimal(0))
    assert principal == lease().pv()


def test_depreciation_sums_to_the_rou_asset():
    rows = lease().schedule()
    assert sum((r["depreciation"] for r in rows), Decimal(0)) == lease().rou_asset


def test_rou_net_book_value_reaches_zero():
    assert lease().schedule()[-1]["rou_nbv"] == 0


def test_expense_is_interest_plus_depreciation():
    row = lease().schedule()[0]
    assert row["expense"] == row["interest"] + row["depreciation"]


def test_front_loaded_expense_exceeds_the_cash_payment():
    # IFRS 16 total expense profile: interest + depreciation is higher early on
    rows = lease().schedule()
    assert rows[0]["expense"] > rows[-1]["expense"]


def test_current_portion_is_next_years_principal():
    l = lease()
    assert l.current_portion(1) == Decimal("381310.85")


def test_maturity_analysis_is_undiscounted_and_covers_the_term():
    total = sum((amount for _, amount in lease().maturity_analysis()), Decimal(0))
    payments = sum((row["payment"] for row in lease().schedule()), Decimal(0))
    assert total == payments
    assert abs(total - Decimal("3000000")) < Decimal("0.05")


def test_payment_in_advance_has_a_higher_pv():
    arrears = lease().pv()
    advance = lease(payment_in_advance=True).pv()
    assert advance > arrears


@pytest.mark.parametrize("field,value", [("term_years", 0), ("annual_payment", 0), ("rate", 0)])
def test_invalid_inputs_are_rejected(field, value):
    with pytest.raises(ValueError):
        lease(**{field: value})


"""IAS 16, IAS 12 and the Egyptian statutory calculators."""
from decimal import Decimal

import pytest

import qawaem as egypt_tax
from qawaem import TempDiff, current_tax, deferred_tax, deferred_tax_movement, tax_reconciliation
from qawaem import Revaluation, straight_line
from qawaem import d


# ------------------------------------------------------------------ IAS 16
def test_revaluation_surplus_goes_to_oci_net_of_tax():
    r = Revaluation("bldg", d("9300000"), d("15000000"), d("0.225"), 30)
    assert r.surplus_gross == Decimal("5700000.00")
    assert r.deferred_tax == Decimal("1282500.00")
    assert r.surplus_net == Decimal("4417500.00")


def test_depreciation_after_revaluation_uses_the_new_carrying_amount():
    r = Revaluation("bldg", d("9300000"), d("15000000"), d("0.225"), 30)
    assert r.new_depreciation() == Decimal("500000.00")


def test_revaluation_decrease_is_refused_here():
    r = Revaluation("bldg", d("9300000"), d("8000000"), d("0.225"), 30)
    with pytest.raises(ValueError, match="revaluation increases only"):
        r.validate()


def test_straight_line_prorates_for_part_years():
    assert straight_line("12000000", 40) == Decimal("300000.00")
    assert straight_line("12000000", 40, months=6) == Decimal("150000.00")


# ------------------------------------------------------------------ IAS 12
def test_taxable_temporary_difference_is_a_liability():
    diff = TempDiff("مباني", d("1000000"), d("600000"), d("0.225"))
    assert diff.difference == Decimal("400000.00")
    assert diff.tax_effect == Decimal("90000.00")
    assert diff.is_liability


def test_deductible_difference_on_a_liability_is_an_asset():
    diff = TempDiff("مخصص", d("330000"), d("0"), d("0.225"), kind="liability")
    assert diff.difference == Decimal("330000.00")
    assert diff.tax_effect == Decimal("-74250.00")
    assert not diff.is_liability


def test_deferred_tax_asset_can_be_capped_for_recoverability():
    diffs = [TempDiff("مخصص كبير", d("1000000"), d("0"), d("0.225"), kind="liability")]
    full = deferred_tax(diffs)
    capped = deferred_tax(diffs, recoverable_dta=d("100000"))
    assert full["dta"] == Decimal("225000.00")
    assert capped["dta"] == Decimal("100000.00")


def test_current_tax_is_zero_on_a_loss():
    assert current_tax("-500000", "0.225") == 0
    assert current_tax("2162500", "0.225") == Decimal("486562.50")


def test_reconciliation_explains_a_permanent_difference():
    r = tax_reconciliation("1630383.01", "393836.18", "0.225",
                           [("تبرعات", d("27000"))])
    assert r["at_statutory"] == Decimal("366836.18")
    assert r["unexplained"] == Decimal("0.00")


def test_deferred_tax_movement_splits_pnl_and_oci():
    m = deferred_tax_movement("-20250", "1169523.68", "1282500")
    assert m["pnl_charge"] == Decimal("-92726.32")
    assert m["checks"] is True


# -------------------------------------------------------------- Egypt tax
def test_corporate_rate_is_22_5_percent():
    assert egypt_tax.corporate_tax("1000000", 2026) == Decimal("225000.00")


def test_vat_standard_and_professional_service_rates():
    assert egypt_tax.vat("100000")["vat"] == Decimal("14000.00")
    assert egypt_tax.vat("100000", service=True)["vat"] == Decimal("10000.00")


def test_salary_tax_below_the_first_ceiling():
    # 100,000 gross less the 20,000 exemption = 80,000 taxable
    assert egypt_tax.salary_tax("100000")["tax"] == Decimal("5750.00")


def test_salary_tax_at_600k_keeps_the_zero_band():
    assert egypt_tax.salary_tax("620000")["tax"] == Decimal("124750.00")


def test_salary_tax_above_600k_drops_the_zero_band():
    # the law removes the 0% band once taxable income exceeds 600,000
    assert egypt_tax.salary_tax("700000")["tax"] == Decimal("148750.00")


def test_salary_tax_above_900k_starts_at_22_5_percent():
    assert egypt_tax.salary_tax("1220000")["tax"] == Decimal("290000.00")


def test_salary_tax_top_band():
    assert egypt_tax.salary_tax("1500000")["tax"] == Decimal("377000.00")


def test_salary_tax_zero_income():
    assert egypt_tax.salary_tax("0")["tax"] == 0


def test_social_insurance_employee_and_employer_shares():
    r = egypt_tax.social_insurance("10000", 2026)
    assert r["employee"] == Decimal("1100.00")
    assert r["employer"] == Decimal("1875.00")
    assert r["total"] == Decimal("2975.00")


def test_social_insurance_caps_at_the_maximum_wage():
    r = egypt_tax.social_insurance("25000", 2026)
    assert r["insurable_wage"] == Decimal("16700.00")
    assert r["employee"] == Decimal("1837.00")
    assert r["employer"] == Decimal("3131.25")


def test_social_insurance_floors_at_the_minimum_wage():
    r = egypt_tax.social_insurance("1000", 2024)
    assert r["insurable_wage"] == Decimal("2000.00")
    assert r["employee"] == Decimal("220.00")


def test_unknown_year_is_refused_rather_than_guessed():
    with pytest.raises(KeyError):
        egypt_tax.params_for(2031)


"""Statement-level invariants on the worked company: the numbers must tie."""
from datetime import date
from decimal import Decimal

import pytest

import qawaem
coa = qawaem.coa
demo = qawaem
st = qawaem
from qawaem import d, q2

B = demo.build()
PL, PL_P = B["pl"], B["pl_prior"]
BS, BS_P = B["bs_cur"], B["bs_prior"]
CF, CF_P = B["cf_cur"], B["cf_prior"]


# --------------------------------------------------------------- the books
def test_ledger_is_balanced():
    assert B["integrity"]["balanced"] is True
    assert B["integrity"]["total_debits"] == B["integrity"]["total_credits"]


def test_every_entry_balances():
    for entry in B["ledger"].entries():
        assert entry.total_debit() == entry.total_credit(), entry.id


# ------------------------------------------------------------- P&L maths
def test_gross_profit_is_revenue_less_cost_of_sales():
    assert PL["gross"] == PL["rev"] - PL["cos"]


def test_operating_profit_flows_from_gross_profit():
    assert PL["op"] == PL["gross"] - PL["selling"] - PL["admin"] + PL["other"]


def test_profit_before_tax_less_finance_costs():
    assert PL["pbt"] == PL["op"] - PL["fin"]


def test_tax_expense_is_current_plus_deferred():
    assert PL["tax"] == PL["tax_c"] + PL["tax_d"]


def test_profit_is_profit_before_tax_less_tax():
    assert PL["profit"] == PL["pbt"] - PL["tax"]


def test_total_comprehensive_income_includes_oci():
    assert PL["tci"] == PL["profit"] + PL["oci"]


def test_oci_is_the_revaluation_surplus_net_of_deferred_tax():
    assert PL["oci"] == Decimal("4417500.00")
    assert PL["oci_rev"] == Decimal("5700000.00") - Decimal("1282500.00")


def test_earnings_per_share_uses_the_share_count():
    assert PL["eps"] == q2(PL["profit"] / B["shares"])


def test_comparatives_are_present_on_every_amount_row():
    for row in B["income"].rows:
        if row.style in ("item", "subtotal", "total"):
            assert row.prior is not None, row.label


def test_prior_year_is_self_consistent():
    assert PL_P["profit"] == PL_P["pbt"] - PL_P["tax"]
    assert PL_P["tax"] == PL_P["tax_c"] + PL_P["tax_d"]


# ------------------------------------------------------- balance sheet
def test_balance_sheet_balances():
    assert BS["check"] == 0
    assert BS_P["check"] == 0


def test_assets_equal_equity_plus_liabilities():
    assert BS["assets"] == BS["eq_liab"]


def test_equity_sections_add_up():
    assert BS["equity"] == BS["capital"] + BS["legal"] + BS["reval"] + BS["retained"]


def test_non_current_assets_add_up():
    assert BS["nca"] == BS["ppe"] + BS["rou"] + BS["dta"] + BS["inv"]


def test_current_liabilities_add_up():
    parts = (BS["ap"] + BS["tax_payable"] + BS["payroll_liab"] + BS["vat_l"]
             + BS["div_payable"] + BS["loan_c"] + BS["lease_c"])
    assert BS["cl"] == parts


def test_ppe_note_closing_nbv_matches_the_balance_sheet():
    total = sum((row["closing_nbv"] for row in B["ppe"]), Decimal(0))
    assert total == BS["ppe"]


def test_ppe_movement_columns_reconcile():
    for row in B["ppe"]:
        assert row["closing_cost"] == row["opening_cost"] + row["additions"] + row["revaluation"]
        assert row["closing_nbv"] == row["closing_cost"] - row["closing_dep"]


def test_lease_liability_in_the_balance_sheet_matches_the_schedule():
    assert BS["lease_nc"] + BS["lease_c"] == B["lease_rows"][0]["closing"]


def test_rou_asset_matches_the_lease_schedule():
    assert BS["rou"] == B["lease_rows"][0]["rou_nbv"]


# ------------------------------------------------------------ cash flow
def test_cash_flow_reconciles_to_the_cash_balance():
    assert CF["gap"] == 0
    assert CF_P["gap"] == 0


def test_indirect_operating_cash_equals_the_cash_book():
    assert CF["op_gap"] == 0
    assert CF_P["op_gap"] == 0


def test_closing_cash_in_the_statement_equals_the_balance_sheet():
    assert CF["close_cash"] == BS["cash"]
    assert CF_P["close_cash"] == BS_P["cash"]


def test_cash_flow_sections_add_to_the_net_movement():
    assert CF["net"] == CF["op_cf"] + CF["inv_cf"] + CF["fin_cf"]


# ------------------------------------------------------------ tax note
def test_deferred_tax_position_matches_the_balance_sheet():
    assert B["position"]["dtl"] == BS["dtl"]
    assert B["position"]["dta"] == BS["dta"]


def test_deferred_tax_movement_closes():
    assert B["movement"]["checks"] is True
    assert B["movement"]["closing"] == q2(BS["dtl"] - BS["dta"])


def test_deferred_tax_on_the_revaluation_is_the_tax_rate_times_the_surplus():
    assert B["movement"]["oci_charge"] == q2(Decimal("5700000") * B["rate"])


def test_effective_tax_rate_is_disclosed_and_plausible():
    assert Decimal("20") < B["recon"]["etr_percent"] < Decimal("28")
    assert B["recon"]["unexplained"] == 0


def test_taxable_income_reconciliation_lands_on_the_tax_charge():
    work = B["tax25"]["work"]
    assert work["taxable"] == work["pbt"] + work["adjustments"]
    assert B["tax25"]["current_tax"] == q2(work["taxable"] * B["rate"])


# ---------------------------------------------------------- equity note
def test_statement_of_changes_in_equity_ties_to_the_balance_sheet():
    assert B["soce"]["check"] == 0
    assert B["soce"]["closing_total"] == BS["equity"]


def test_equity_rows_foot():
    opening = B["soce"]["rows"][0]["values"]
    movements = [sum((row["values"][i] for row in B["soce"]["rows"][1:4]), Decimal(0))
                 for i in range(4)]
    closing = B["soce"]["rows"][-1]["values"]
    for i in range(4):
        assert closing[i] == opening[i] + movements[i]


# ------------------------------------------------------------ lifecycle
def test_closing_the_year_does_not_change_the_statements():
    ledger = B["ledger"]
    before = st.income_statement(ledger, date(2025, 1, 1), B["fy_end"], B["shares"])
    before_bs = st.balance_sheet(ledger, B["fy_end"])
    ledger.year_end_close(B["fy_end"], retained_code=coa.RETAINED,
                          next_year_start=date(2026, 1, 1))
    after = st.income_statement(ledger, date(2025, 1, 1), B["fy_end"], B["shares"])
    after_bs = st.balance_sheet(ledger, B["fy_end"])
    assert [(r.label, r.current) for r in before.rows] == [(r.label, r.current) for r in after.rows]
    assert [(r.label, r.current) for r in before_bs.rows] == [(r.label, r.current) for r in after_bs.rows]


def test_retained_earnings_include_unclosed_profit():
    ledger = demo.build()["ledger"]
    assert st.retained_at(ledger, date(2025, 12, 31)) == B["bs_cur"]["retained"]
