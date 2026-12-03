"""Offline checks against saved MOEX notice fixtures."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from run_poc import build_notice, load_fixture  # noqa: E402
from bond_offer_notices.parse import parse_notice  # noqa: E402
from bond_offer_notices.quality import cross_check  # noqa: E402

FIXTURES = ROOT / "fixtures" / "notices"


def notice(notice_id: int) -> dict:
    return build_notice(load_fixture(FIXTURES / f"{notice_id}.json"))


def only_issue(notice_id: int) -> dict:
    parsed = notice(notice_id)
    issues = parsed["issues"]
    if len(issues) != 1:
        raise AssertionError(f"{notice_id} issues={len(issues)}")
    return issues[0]


class ParseTests(unittest.TestCase):
    def test_kv_table_keeps_agent_and_cyrillic_settlement_code(self) -> None:
        issue = only_issue(98939)
        self.assertEqual(issue["isin"], "RU000A108AK6")
        self.assertEqual(issue["trading_code"], "RU000A108AK6")
        self.assertEqual(issue["issuer_name"], 'ООО МФК "Фордевинд"')
        self.assertEqual(issue["participant_role"], "AGENT")
        self.assertEqual(issue["agent_name"], 'ООО "Ренессанс Брокер"')
        self.assertIsNone(issue["buyer_name"])
        self.assertEqual(issue["participant_mc_code"], "MC0089500000")
        self.assertEqual(issue["settlement_code_raw"], "Т0")
        self.assertEqual(issue["settlement_code"], "T0")
        self.assertIsNone(issue["settlement_mode"])
        self.assertEqual(issue["settlement_currency"], "RUB")
        self.assertEqual(issue["purchase_price"], "100")
        self.assertEqual(issue["event_date"], "2026-04-13")
        self.assertEqual(issue["collection_start_date"], "2026-04-02")
        self.assertEqual(issue["collection_end_date"], "2026-04-08")
        self.assertGreaterEqual(len(issue["collection_days"]), 5)
        self.assertEqual(issue["parsing_result"], "success")

    def test_multi_issue_rows_stay_separate_and_buyer_is_not_agent(self) -> None:
        parsed = notice(99426)
        self.assertEqual(parsed["corporate_action_type"], "ADDRESS_ORDER_BUYBACK")
        self.assertEqual(len(parsed["issues"]), 2)
        first, second = parsed["issues"]
        self.assertEqual(first["isin"], "RU000A0ZYEB1")
        self.assertEqual(second["isin"], "RU000A0JXQ44")
        self.assertNotEqual(first["participant_mc_code"], second["participant_mc_code"])
        self.assertEqual(first["participant_role"], "BUYER")
        self.assertIsNone(first["agent_name"])
        self.assertEqual(first["buyer_name"], 'ПАО "Совкомбанк"')
        self.assertEqual(first["settlement_code"], "Z0")
        self.assertEqual(second["participant_mc_code"], "MC0009800000")
        self.assertEqual(first["event_date"], "2026-04-21")
        self.assertEqual(second["event_date"], "2026-04-21")

    def test_ambiguous_settlement_codes_are_not_collapsed(self) -> None:
        issue = only_issue(91422)
        self.assertEqual(issue["corporate_action_type"], "NEGOTIATED_DEAL_BUYBACK")
        self.assertEqual(issue["participant_role"], "ORDER_ADDRESSEE")
        self.assertIsNone(issue["agent_name"])
        self.assertIsNone(issue["settlement_code"])
        self.assertEqual(issue["settlement_codes"], ["T0", "Z0"])
        self.assertIn("AMBIGUOUS_VALUE", issue["quality_flags"])
        self.assertEqual(issue["parsing_result"], "partial")

    def test_cancellation_does_not_invent_isin(self) -> None:
        issue = only_issue(95510)
        self.assertEqual(issue["corporate_action_type"], "BUYBACK_CANCELLED")
        self.assertIsNone(issue["isin"])
        self.assertEqual(issue["trading_code"], "RU000A100EV2")
        self.assertTrue(issue["evidence"].get("trading_code_isin_shaped_but_unlabeled"))
        self.assertIsNone(issue["participant_mc_code"])
        self.assertIn("FIELD_NOT_PRESENT_IN_SOURCE", issue["quality_flags"])
        self.assertEqual(issue["parsing_result"], "partial")

    def test_cyrillic_participant_prefix_is_preserved_and_folded(self) -> None:
        issue = only_issue(104328)
        self.assertEqual(issue["isin"], "RU000A107076")
        self.assertEqual(issue["mc_code_raw"], "ЕС0276600000")
        self.assertEqual(issue["participant_mc_code"], "EC0276600000")
        self.assertIn("ГроттБьерн", issue["agent_name"])

    def test_amendment_keeps_a_different_agent_for_the_same_isin(self) -> None:
        original = notice(104328)
        amended = notice(104368)
        cross_check([original, amended])
        self.assertIn(104328, amended["related_notice_ids"])
        self.assertEqual(amended["issues"][0]["isin"], "RU000A107076")
        self.assertEqual(amended["issues"][0]["participant_mc_code"], "MC0478600000")
        self.assertIn("CONTRADICTION_ACROSS_NOTICES", amended["issues"][0]["quality_flags"])
        self.assertIn("CONTRADICTION_ACROSS_NOTICES", original["issues"][0]["quality_flags"])

    def test_eurobond_keeps_b0_and_does_not_treat_currency_as_settlement_mode(self) -> None:
        issue = only_issue(65358)
        self.assertEqual(issue["isin"], "XS1577961516")
        self.assertEqual(issue["settlement_code"], "B0")
        self.assertIsNone(issue["settlement_mode"])
        self.assertEqual(issue["settlement_currency"], "RUB")
        self.assertEqual(issue["participant_mc_code"], "MC0253800000")
        self.assertEqual(issue["buyer_name"], 'ПАО "Совкомбанк"')

    def test_non_mc_prefix_from_narrative(self) -> None:
        issue = only_issue(65397)
        self.assertEqual(issue["trading_code"], "RU000A1043Z7")
        self.assertEqual(issue["participant_mc_code"], "EC0106000000")
        self.assertEqual(issue["participant_role"], "AGENT")
        self.assertIn("Синара", issue["agent_name"])

    def test_column_number_row_is_not_an_issue(self) -> None:
        parsed = notice(78182)
        self.assertEqual(len(parsed["issues"]), 1)
        issue = parsed["issues"][0]
        self.assertEqual(issue["isin"], "RU000A0JUKX4")
        self.assertEqual(issue["buyer_name"], 'АО "ДОМ.РФ"')
        self.assertEqual(issue["participant_mc_code"], "MC0159100000")
        self.assertNotEqual(issue["buyer_name"], "5")

    def test_unclosed_table_still_splits_issues(self) -> None:
        parsed = notice(95689)
        self.assertEqual(parsed["template"], "multi_table")
        self.assertEqual(len(parsed["issues"]), 7)
        self.assertEqual({issue["parsing_result"] for issue in parsed["issues"]}, {"success"})

    def test_z0_with_cyrillic_mc_letter(self) -> None:
        issue = only_issue(104461)
        self.assertEqual(issue["settlement_code"], "Z0")
        self.assertEqual(issue["participant_mc_code"], "MC0164300000")
        self.assertNotEqual(issue["mc_code_raw"], issue["participant_mc_code"])

    def test_headerless_appendix_keeps_buyer_and_isin(self) -> None:
        html = """
        <p>Режим торгов «Выкуп: Адресные заявки». Код расчетов Z0.</p>
        <table>
        <tr><td>24.02.2022</td><td>RU000A0JVM81</td><td>Облигация Минфина Оренбургской области</td>
        <td>ПАО "Совкомбанк"</td><td>MC0253800000</td><td>период сбора заявок: 11:00-13:00</td></tr>
        <tr><td>24.02.2022</td><td>RU000A0ZYKH5</td><td>Облигация Минфина Оренбургской области</td>
        <td>ПАО "Совкомбанк"</td><td>MC0253800000</td><td>период сбора заявок: 11:00-13:00</td></tr>
        </table>
        """
        parsed = parse_notice(41332, "О проведении 24 февраля 2022 года выкупа облигаций", "2022-02-22", html)
        self.assertEqual(parsed["template"], "multi_table")
        self.assertEqual([issue["isin"] for issue in parsed["issues"]], ["RU000A0JVM81", "RU000A0ZYKH5"])
        self.assertEqual(parsed["issues"][0]["participant_role"], "BUYER")
        self.assertEqual(parsed["issues"][0]["buyer_name"], 'ПАО "Совкомбанк"')
        self.assertIsNone(parsed["issues"][0]["agent_name"])
        self.assertEqual(parsed["issues"][0]["participant_mc_code"], "MC0253800000")
        self.assertEqual(parsed["issues"][0]["settlement_code"], "Z0")

    def test_isin_catalog_keeps_each_eurobond_and_its_price(self) -> None:
        html = """
        <p>Агентом, выкупающим Еврооблигации, выступит ПАО "Совкомбанк" (идентификатор в системе торгов – MC0253800000).</p>
        <p>Валюта выкупа – рубли РФ. Код расчетов Z0.</p>
        <table>
        <tr><td>ISIN</td><td>Наименование</td><td>Цена выкупа, % от номинала</td></tr>
        <tr><td>XS0919504562</td><td>Lukoil International Finance B.V.</td><td>100,0 %</td></tr>
        <tr><td>XS2401571448</td><td>LUKOIL Capital DAC</td><td>90,0 %</td></tr>
        </table>
        """
        parsed = parse_notice(53021, "О проведении выкупа отдельных еврооблигаций", "2022-11-15", html)
        self.assertEqual(parsed["template"], "isin_catalog")
        self.assertEqual([issue["isin"] for issue in parsed["issues"]], ["XS0919504562", "XS2401571448"])
        self.assertEqual(parsed["issues"][0]["purchase_price"], "100.0")
        self.assertEqual(parsed["issues"][1]["purchase_price"], "90.0")
        self.assertEqual(parsed["issues"][0]["participant_role"], "AGENT")
        self.assertEqual(parsed["issues"][0]["participant_mc_code"], "MC0253800000")
        self.assertIsNone(parsed["issues"][0]["buyer_name"])
        self.assertEqual(parsed["issues"][0]["settlement_code"], "Z0")
        self.assertEqual(parsed["issues"][0]["settlement_currency"], "RUB")

    def test_reg_list_keeps_number_series_and_shared_agent(self) -> None:
        html = """
        <p>Уведомление о выкупе, полученного от ООО "Совкомбанк Лизинг".</p>
        <table>
        <tr><td>№ п/п</td><td>Наименование ценной бумаги</td><td>Регистрационный номер выпуска</td><td>Торговый код</td></tr>
        <tr><td>1</td><td>биржевые облигации процентные серии БО-П08</td><td>4B02-08-00303-R-001P</td><td>RU000A10AHM8</td></tr>
        <tr><td>2</td><td>биржевые облигации процентные серии БО-П09</td><td>4B0221401481B001P от 31.12.2019 г.</td><td>RU000A10B3W0</td></tr>
        </table>
        <table>
        <tr><td>Наименование Агента, выкупающего облигации</td><td>ПАО "Совкомбанк" (идентификатор в системе торгов – MC0253800000)</td></tr>
        <tr><td>Код расчетов</td><td>Z0</td></tr>
        <tr><td>Размер лота</td><td>1 облигация</td></tr>
        </table>
        """
        parsed = parse_notice(
            99106,
            'О порядке приобретения отдельных облигаций ООО "Совкомбанк Лизинг" с 08 апреля 2026 год',
            "2026-04-07",
            html,
        )
        self.assertEqual(len(parsed["issues"]), 2)
        first, second = parsed["issues"]
        self.assertEqual(first["registration_number"], "4B02-08-00303-R-001P")
        self.assertEqual(second["registration_number"], "4B0221401481B001P")
        self.assertEqual(first["isin"], "RU000A10AHM8")
        self.assertEqual(first["series"], "БО-П08")
        self.assertEqual(second["series"], "БО-П09")
        self.assertEqual(first["issuer_name"], 'ООО "Совкомбанк Лизинг"')
        self.assertEqual(second["issuer_name"], 'ООО "Совкомбанк Лизинг"')
        self.assertEqual(first["agent_name"], 'ПАО "Совкомбанк"')
        self.assertEqual(first["participant_mc_code"], "MC0253800000")
        self.assertEqual(first["settlement_code"], "Z0")
        self.assertEqual(first["lot_size"], "1 облигация")
        self.assertEqual(first["evidence"]["registration_number_source"], "notice")

    def test_security_name_supplies_issuer_and_series(self) -> None:
        html = """
        <table>
        <tr><td>Дата выкупа</td><td>ISIN код выпуска ценной бумаги</td><td>Наименование выпуска ценной бумаги</td>
        <td>Наименование участника торгов - покупателя ценных бумаг</td><td>Идентификатор участника торгов - покупателя ценных бумаг</td></tr>
        <tr><td>10.01.2022</td><td>RU000A0ZZBV2</td><td>Облигация биржевая БО-08 ПАО "ЛК "Европлан"</td><td>ПАО "Совкомбанк"</td><td>MC0253800000</td></tr>
        <tr><td>12.01.2022</td><td>RU000A0JU0B2</td><td>Облигация биржевая БО-01 АКБ "Держава" ПАО</td><td>АКБ "Держава" ПАО</td><td>MC0012900000</td></tr>
        </table>
        """
        parsed = parse_notice(39415, "О проведении выкупа облигаций в период с 10 по 14 января 2022 года", "2022-01-06", html)
        self.assertEqual(parsed["template"], "multi_table")
        self.assertEqual(parsed["issues"][0]["issuer_name"], 'ПАО "ЛК "Европлан"')
        self.assertEqual(parsed["issues"][0]["series"], "БО-08")
        self.assertEqual(parsed["issues"][1]["issuer_name"], 'АКБ "Держава" ПАО')
        self.assertEqual(parsed["issues"][1]["series"], "БО-01")
        self.assertIsNone(parsed["issues"][0]["registration_number"])

    def test_title_issuer_when_security_name_has_no_legal_form(self) -> None:
        html = "<p>Выкуп отменяется.</p>"
        parsed = parse_notice(
            92244,
            'Об отмене выкупа облигаций серии 001P-01 ООО "Совкомбанк Факторинг"',
            "2025-07-01",
            html,
        )
        issue = parsed["issues"][0]
        self.assertEqual(issue["issuer_name"], 'ООО "Совкомбанк Факторинг"')
        self.assertEqual(issue["series"], "001P-01")


if __name__ == "__main__":
    unittest.main()
