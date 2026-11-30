"""Search-engine basics: canonical URLs, sitemap, robots, verification tags."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from test_security import portal

PUBLIC = ['/', '/research', '/team', '/publications', '/apps', '/gallery', '/contact', '/privacy']


class SeoTests(unittest.TestCase):
    def setUp(self):
        self.client = portal.app.test_client()
        self.host = patch.object(portal, 'CANONICAL_HOST', 'psynr.cau.ac.kr')
        self.host.start()
        self.addCleanup(self.host.stop)

    def get(self, path):
        r = self.client.get(path, base_url='https://psynr.cau.ac.kr')
        self.assertEqual(r.status_code, 200, path)
        return r

    def test_each_page_is_canonical_to_itself_on_school_domain(self):
        for path in PUBLIC:
            html = self.get(path + '?utm_source=x').get_data(as_text=True)
            self.assertIn(f'<link rel="canonical" href="https://psynr.cau.ac.kr{path}">', html, path)
            self.assertIn(f'<meta property="og:url" content="https://psynr.cau.ac.kr{path}">', html, path)

    def test_titles_and_descriptions_are_distinct_and_include_korean(self):
        titles, descs = set(), set()
        for path in PUBLIC[:7]:
            html = self.get(path).get_data(as_text=True)
            title = re.search(r'<title>(.*?)</title>', html, re.S).group(1)
            desc = re.search(r'<meta name="description" content="(.*?)">', html, re.S).group(1)
            self.assertRegex(title + desc, '[가-힣]', path)
            titles.add(title)
            descs.add(desc)
        self.assertEqual(len(titles), 7)
        self.assertEqual(len(descs), 7)

    def test_structured_data_is_valid_json(self):
        html = self.get('/').get_data(as_text=True)
        block = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        graph = json.loads(block)['@graph']
        org = next(n for n in graph if n['@type'] == 'ResearchOrganization')
        self.assertEqual(org['url'], 'https://psynr.cau.ac.kr/')

    def test_sitemap_lists_public_pages_only(self):
        r = self.get('/sitemap.xml')
        self.assertIn('xml', r.headers['Content-Type'])
        ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
        locs = [e.text for e in ET.fromstring(r.data).findall('s:url/s:loc', ns)]
        self.assertIn('https://psynr.cau.ac.kr/', locs)
        self.assertIn('https://psynr.cau.ac.kr/apps/wardy', locs)
        self.assertEqual(len(locs), len(set(locs)))
        for loc in locs:
            self.assertTrue(loc.startswith('https://psynr.cau.ac.kr/'), loc)
            self.assertNotRegex(loc, r'/(portal|api|login|reset-password)')

    def test_robots_points_to_sitemap_and_blocks_private_areas(self):
        body = self.get('/robots.txt').get_data(as_text=True)
        self.assertIn('Sitemap: https://psynr.cau.ac.kr/sitemap.xml', body)
        for path in ('/portal', '/api/', '/login'):
            self.assertIn('Disallow: ' + path, body)

    def test_old_host_sitemap_redirects_to_school_domain(self):
        r = self.client.get('/sitemap.xml', base_url='https://caupsynr-sg.onrender.com')
        self.assertEqual((r.status_code, r.headers['Location']), (301, 'https://psynr.cau.ac.kr/sitemap.xml'))

    def test_verification_tags_only_when_configured(self):
        html = self.get('/').get_data(as_text=True)
        self.assertNotIn('site-verification', html)
        with patch.object(portal, 'GOOGLE_SITE_VERIFICATION', 'g-token'), \
             patch.object(portal, 'NAVER_SITE_VERIFICATION', 'n-token'):
            html = self.get('/').get_data(as_text=True)
        self.assertIn('<meta name="google-site-verification" content="g-token">', html)
        self.assertIn('<meta name="naver-site-verification" content="n-token">', html)


    def test_korean_search_terms_are_visible_text(self):
        team = self.get('/team').get_data(as_text=True)
        for term in ('최윤정', '박현', '정신건강간호연구실', '트라우마 스트레스 연구실', '중앙대학교'):
            self.assertIn(term, team)
        home = self.get('/').get_data(as_text=True)
        self.assertIn('지도교수 최윤정', home)  # footer, on every page


if __name__ == '__main__':
    unittest.main()
