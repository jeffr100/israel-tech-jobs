#!/usr/bin/env python3
"""Offline tests (synthetic data, no network except a local test server):  python3 crawler/test_boards.py"""
import http.server
import json
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crawl  # noqa: E402
import discover  # noqa: E402
from illoc import is_il  # noqa: E402


class Location(unittest.TestCase):
    def test_israel(self):
        for t in ["Omer", "Omer, Israel", "Sharon", "Sharon, Israel", "Ramat Hasharon", "Hod HaSharon", "Tel Aviv-Yafo",
                  "TLV - ISR", "IL - Petah Tikva", "Lod", "Holon, Israel", "Tel Aviv, New York", "תל אביב", "Beer Sheva"]:
            self.assertTrue(is_il(t), t)

    def test_not_israel(self):
        for t in ["Customer Site", "Somerville, MA", "Omer, MI", "Sharon, MA", "Sharon, Massachusetts", "Sharon, PA",
                  "Elad, NJ", "Omer, United States", "Chicago, IL", "Springfield, IL", "London, UK", "Remote", "", None]:
            self.assertFalse(is_il(t), t)


FIX = {
    "workable": ("https://apply.workable.com/api/v1/widget/accounts/acme",
                 {"name": "Acme", "jobs": [{"title": "Dev", "city": "Tel Aviv", "country": "Israel", "shortcode": "A1"},
                                           {"title": "SRE", "city": "Sharon", "state": "MA", "country": "United States", "shortcode": "A2"}]}),
    "bamboohr": ("https://acme.bamboohr.com/careers/list",
                 {"result": [{"id": 1, "jobOpeningName": "QA", "atsLocation": {"city": "Haifa", "country": "Israel"}},
                             {"id": 2, "jobOpeningName": "PM", "atsLocation": {"city": "Somerville", "state": "MA", "country": "United States"}}]}),
    "recruitee": ("https://acme.recruitee.com/api/offers/",
                  {"offers": [{"title": "Dev", "location": "Herzliya, Israel", "careers_url": "https://acme.recruitee.com/o/1"},
                              {"title": "Ops", "location": "Customer Site", "careers_url": "https://acme.recruitee.com/o/2"}]}),
    "breezy": ("https://acme.breezy.hr/json",
               [{"name": "Dev", "url": "u1", "location": {"name": "Omer, Israel"}},
                {"name": "Dev2", "url": "u2", "location": {"name": "Omer, MI"}}]),
    "rippling": ("https://api.rippling.com/platform/api/ats/v1/board/acme/jobs",
                 [{"uuid": "1", "name": "Dev", "url": "u1", "workLocation": {"label": "Tel Aviv, Israel"}},
                  {"uuid": "2", "name": "Dev", "url": "u2", "workLocation": {"label": "Sharon, MA"}}]),
    "gem": ("https://api.gem.com/job_board/v0/acme/job_posts/",
            [{"title": "Dev", "absolute_url": "u1", "offices": [{"location": {"name": "Petah Tikva, Israel"}}]},
             {"title": "Dev", "absolute_url": "u2", "offices": [{"location": {"name": "Austin, TX"}}]}]),
}


class Adapters(unittest.TestCase):
    def test_each_board_keeps_only_israel(self):
        for plat, (url, payload) in FIX.items():
            with mock.patch.object(crawl, "http_json", side_effect=lambda u, **k: payload if u == url else self.fail(u)):
                got = crawl.keep(crawl.ADAPTERS[plat]({"platform": plat, "slug": "acme"}), "Acme")
            self.assertEqual(len(got), 1, plat)
            self.assertTrue(is_il(got[0]["location"]), plat)

    def test_comeet_registered(self):
        self.assertIn("comeet", crawl.ADAPTERS)


class Retry(unittest.TestCase):
    def test_429_retry_after(self):
        calls = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(1)
                if len(calls) == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok": 1}')

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with mock.patch("time.sleep") as sl:
            d = crawl.http_json(f"http://127.0.0.1:{srv.server_port}/x")
        srv.shutdown()
        self.assertEqual(d, {"ok": 1})
        self.assertEqual(len(calls), 2)
        self.assertTrue(any(c.args and c.args[0] >= 1 for c in sl.call_args_list))   # waited at least Retry-After


class Index(unittest.TestCase):
    def test_index_parse_and_check(self):
        pages = {
            "collinfo": json.dumps([{"id": "CC-TEST", "cdx-api": "http://cc/api"}]),
            "numpages": json.dumps({"pages": 1}),
        }
        lines = {
            "apply.workable.com/*": ['{"url": "https://apply.workable.com/acme/j/A1/"}', '{"url": "https://apply.workable.com/api/v1/x"}'],
            "*.bamboohr.com": ['{"url": "https://beta.bamboohr.com/careers/1"}'],
            "www.comeet.com/jobs/*": ['{"url": "https://www.comeet.com/jobs/gamma/49.004"}'],
        }

        def get(url):
            if "collinfo" in url:
                return pages["collinfo"]
            if "showNumPages" in url:
                return pages["numpages"]
            for k, v in lines.items():
                if urllib_quote(k) in url:
                    return "\n".join(v)
            return ""

        def urllib_quote(k):
            import urllib.parse
            return urllib.parse.quote(k, safe="")
        got = discover.index_slugs(get=get, log=lambda *a: None)
        self.assertEqual(got, {("workable", "acme"), ("bamboohr", "beta"), ("comeet", "gamma/49.004")})   # 'api' skipped
        url, payload = FIX["workable"]
        with mock.patch.object(crawl, "http_json", return_value=payload):
            ats, n, careers = discover.check_index_board("workable", "acme")
        self.assertEqual((ats["platform"], n), ("workable", 1))
        with mock.patch.object(crawl, "http_json", return_value={"jobs": [payload["jobs"][1]]}):
            self.assertIsNone(discover.check_index_board("workable", "acme"))   # only a US job: not added


if __name__ == "__main__":
    unittest.main()
