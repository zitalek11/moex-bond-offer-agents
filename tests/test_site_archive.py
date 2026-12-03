"""Offline checks for the public news page parsers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bond_offer_notices.event_type import classify_event  # noqa: E402
from bond_offer_notices.site_archive import parse_article, parse_list_page, slice_news_text  # noqa: E402


LIST_HTML = """
<div class='new-moex-news-list__record'>
  <div class='new-moex-news-list__date'>02.10.2001</div>
  <div class='new-moex-news-list__time'>13:39</div>
  <a href='/n4570' class='new-moex-news-list__link'>На ММВБ определена база расчета индекса</a>
</div>
<div class='new-moex-news-list__record'>
  <div class='new-moex-news-list__date'>03.12.2026</div>
  <div class='new-moex-news-list__time'>15:16</div>
  <a href='/n106647' class='new-moex-news-list__link'>По ценным бумагам RGSS проводится дискретный аукцион</a>
</div>
"""

ARTICLE_HTML = """
<h1 class='news_title'>О проведении размещения облигаций &quot;Пример&quot; ПАО &quot;Тест&quot;</h1>
<div class='news_date'><b>02.10.2001</b> 13:39</div>
<div class='news_text'>
  <p>Текст снаружи</p>
  <div><p>Вложенный блок ISIN RU000A0ZZBV2</p></div>
  <p>После вложения</p>
</div>
<div class='footer'>не текст новости</div>
"""


class SiteArchiveTests(unittest.TestCase):
    def test_list_page_reads_date_title_and_id(self) -> None:
        rows = parse_list_page(LIST_HTML)
        self.assertEqual([row["id"] for row in rows], [4570, 106647])
        self.assertEqual(rows[0]["published_at"], "2001-10-02 13:39")
        self.assertEqual(rows[0]["source_url"], "https://www.moex.com/n4570")
        self.assertIn("ММВБ", rows[0]["title"])

    def test_article_keeps_nested_div_and_decodes_title(self) -> None:
        body = slice_news_text(ARTICLE_HTML)
        self.assertIn("Вложенный блок", body)
        self.assertIn("После вложения", body)
        self.assertNotIn("не текст новости", body)
        article = parse_article(ARTICLE_HTML, notice_id=4570)
        self.assertEqual(article["published_at"], "2001-10-02 13:39")
        self.assertIn('ПАО "Тест"', article["title"])

    def test_event_types_from_titles(self) -> None:
        self.assertEqual(classify_event("По ценным бумагам RGSS проводится дискретный аукцион"), "Дискретный аукцион")
        self.assertEqual(classify_event("О порядке сбора заявок при размещении облигаций"), "Размещение")
        self.assertEqual(classify_event("О проведении выкупа облигаций с 20 по 24 апреля"), "Выкуп / приобретение")
        self.assertEqual(classify_event("Сообщение без известного шаблона"), "Прочее")


if __name__ == "__main__":
    unittest.main()
