from django.core.cache import cache
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils.translation import override
from unittest.mock import patch

from bs4 import BeautifulSoup

from walkasjesus_app.models import (
    BibleBooks,
    Commandment,
    LawOfMessiah,
    LawOfMessiahBibleReference,
    Lesson,
    PrimaryBibleReference,
    DirectBibleReference,
    IndirectBibleReference,
    ExampleBibleReference,
    OTLawBibleReference,
    WisdomBibleReference,
    DuplicateBibleReference,
    StudyBibleReference,
    LawOfMessiahDrawing,
)


class DutchTranslationPagesTest(TestCase):
    law_id = 'GB70'
    step_id = 54
    lesson_id = 901

    @classmethod
    def setUpTestData(cls):
        commandment, _ = Commandment.objects.get_or_create(
            id=cls.step_id,
            defaults={
                'title': 'Test Step 54',
                'title_negative': 'Test Step 54 Negative',
            },
        )

        Lesson.objects.get_or_create(
            id=cls.lesson_id,
            defaults={
                'title': 'Test Lesson 901',
                'commandment': commandment,
            },
        )

        law, _ = LawOfMessiah.objects.get_or_create(
            id=cls.law_id,
            defaults={
                'source_dataset': LawOfMessiah.SOURCE_DATASET_NT,
                'title': 'Test Law GB70',
                'commandment': 'Test law commandment',
                'commandment_type': LawOfMessiah.COMMANDMENT_TYPE_POSITIVE,
                'is_unique': True,
            },
        )
        if not law.bible_reference_rows.exists():
            LawOfMessiahBibleReference.objects.create(
                law_of_messiah=law,
                reference_type=LawOfMessiahBibleReference.TYPE_KEY_NT,
                book=BibleBooks.Matthew.name,
                begin_chapter=5,
                begin_verse=3,
                end_chapter=5,
                end_verse=5,
            )

    def setUp(self):
        cache.clear()

    def test_app_information_and_support_in_both_languages(self):
        for language, home_title, home_cta, app_intro, support_title, slug in (
            ('en', 'Walk as Jesus app', 'Discover the Walk as Jesus app!', 'Our app for walking together is in preparation.', 'App support', '/app/support/'),
            ('nl', 'Walk as Jesus-app', 'Ontdek nu de Wandel als Jezus App!', 'Onze app om samen op weg te gaan is in voorbereiding.', 'App-ondersteuning', '/app/ondersteuning/'),
        ):
            with self.subTest(language=language), override(language):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                home = self.client.get(reverse('commandments:index'))
                soup = BeautifulSoup(home.content, 'html.parser')
                splash = soup.select_one('.home-app-hero > a.home-app-splash')
                self.assertIsNotNone(splash)
                self.assertEqual(splash.get_text(strip=True), home_cta)
                self.assertEqual(splash['href'], reverse('commandments:app'))
                self.assertTrue(splash.select_one('img.home-app-splash-art')['src'].endswith('/images/splash.png'))
                app = self.client.get(reverse('commandments:app'))
                self.assertContains(app, home_title)
                self.assertContains(app, app_intro)
                app_soup = BeautifulSoup(app.content, 'html.parser')
                self.assertEqual(app_soup.select_one('.heading-section').get_text().count('77'), 2)
                self.assertEqual(len(app_soup.select('.app-screenshots img')), 3)
                self.assertContains(app, reverse('commandments:app_support'))
                self.assertEqual(reverse('commandments:app_support'), slug)
                support = self.client.get(slug)
                self.assertContains(support, support_title)
                self.assertContains(support, 'mailto:info@walkasjesus.org')

    def test_detail_study_invitations_can_be_dismissed(self):
        for language in ('nl', 'en'):
            for page_name, pk, kind in [
                ('commandments:detail', self.step_id, 'step'),
                ('commandments:law_of_messiah_detail', self.law_id, 'law'),
            ]:
                with self.subTest(language=language, kind=kind), override(language):
                    self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                    response = self.client.get(reverse(page_name, args=[pk]))
                    soup = BeautifulSoup(response.content, 'html.parser')
                    invitation = soup.select_one(f'[data-study-invitation="{kind}"]')
                    self.assertIsNotNone(invitation)
                    self.assertIsNotNone(invitation.select_one('[data-study-invitation-close]'))
                    self.assertIsNotNone(invitation.select_one('[data-study-invitation-hide]'))
                    self.assertIsNotNone(invitation.select_one('[data-study-invitation-error][hidden]'))
                    self.assertEqual(
                        invitation.select_one('[data-study-invitation-hide]').get_text(strip=True),
                        'Deze melding niet meer tonen in deze browser' if language == 'nl'
                        else 'Do not show this suggestion again in this browser',
                    )
                    self.assertIsNotNone(soup.select_one('.navbar-top-actions [data-study-mode-toggle]'))

    @patch('walkasjesus_app.lib.sefaria._topic_index')
    def test_detail_jewish_sources_render_without_loading_sefaria(self, topic_index):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'nl'
        with override('nl'):
            pages = [
                ('commandments:detail', 'commandments:commandment_jewish_sources', self.step_id),
                ('commandments:law_of_messiah_detail', 'commandments:law_of_messiah_jewish_sources', self.law_id),
            ]
            for page_name, context_name, pk in pages:
                with self.subTest(page_name=page_name):
                    response = self.client.get(reverse(page_name, args=[pk]))
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, 'Joodse Bronnen')
                    self.assertContains(response, 'href="#jewishsources"')
                    self.assertContains(response, 'images/s_jew.png')
                    self.assertContains(response, '<h4>Strong-woordenboek</h4>')
                    self.assertContains(response, 'href="#strongdictionary"')
                    self.assertContains(response, 'images/s_aleph.png')
                    self.assertContains(response, f'data-dictionary-search-url="{reverse("commandments:bible_study_search")}"')
                    self.assertContains(response, f'data-detail-jewish-context-url="{reverse(context_name, args=[pk])}"')
                    html = response.content.decode()
                    dictionary = html[html.index('id="strongdictionary"'):html.index('id="jewishsources"')]
                    self.assertIn('id="detail-dictionary-search-input"', dictionary)
                    self.assertNotIn('bs-dictionary-search-bible', dictionary)
                    self.assertLess(html.index('id="biblereferences"'), html.index('id="jewishsources"'))
        topic_index.assert_not_called()

    def test_law_jewish_sources_follow_rabbi_commentary(self):
        law = LawOfMessiah.objects.get(pk=self.law_id)
        law.commentary_rudolph = 'Rabbi commentary'
        law.save(update_fields=['commentary_rudolph'])
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        with override('en'):
            response = self.client.get(reverse('commandments:law_of_messiah_detail', args=[self.law_id]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertLess(html.index('id="commentary"'), html.index('id="jewishsources"'))
        self.assertLess(html.index('href="#commentary"'), html.index('href="#jewishsources"'))

    def test_step_reading_layout_groups_references_and_reorders_resources(self):
        step = Commandment.objects.get(pk=self.step_id)
        for model in (PrimaryBibleReference, DirectBibleReference, IndirectBibleReference,
                      OTLawBibleReference, ExampleBibleReference, WisdomBibleReference,
                      DuplicateBibleReference, StudyBibleReference):
            model.objects.create(commandment=step, book='Matthew', begin_chapter=5, begin_verse=3,
                                 end_chapter=5, end_verse=3)
        for kind in ('sermon', 'song'):
            LawOfMessiahDrawing.objects.create(
                commandment=step, media_type=kind, title=f'Test {kind}', language='en',
                url=f'https://example.org/{kind}', is_public=True,
            )
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        with override('en'), patch('walkasjesus_app.views.detail_view._step_to_law_mapping',
                                   return_value={str(self.step_id): self.law_id}):
            response = self.client.get(reverse('commandments:detail', args=[self.step_id]))
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, 'html.parser')
        settings_link = soup.select_one('a.step-menu-toggle')
        settings_panel = soup.select_one(settings_link['href'])
        self.assertIsNotNone(settings_panel.select_one('#step-view-title'))
        self.assertIsNone(soup.select_one('#step-study-mode').get('checked'))
        groups = soup.select('#biblereferences details.step-bible-group')
        self.assertEqual([group.summary.get_text() for group in groups],
                         ['Direct Bible References', 'Indirect Bible References', 'OT Law Bible References',
                          'Example Bible References', 'Wisdom Bible References', 'Duplicate Bible References',
                          'Study Bible References'])
        self.assertEqual([group.has_attr('open') for group in groups],
                         [True, True, False, False, False, False, False])
        self.assertTrue(all(group.parent.get('class') == ['our-services-text'] for group in groups))
        self.assertTrue(all(group.select_one('li .bible-verse-text') for group in groups))
        self.assertIsNotNone(soup.select_one('#commandment_details .scriptura-commentary-btn'))
        self.assertIsNotNone(soup.select_one('#jewishsources').find_parent(attrs={'data-step-study-section': True}))
        html = response.content.decode()
        sections = ['sermons', 'questions', 'songs', 'strongdictionary', 'jewishsources', 'related-commandments']
        positions = [html.index(f'id="{section}"') for section in sections]
        self.assertEqual(positions, sorted(positions))
        self.assertContains(response, 'js/step-detail.js')
        self.assertNotContains(response, 'id="mediasettings"')
        self.assertNotContains(response, 'Resource Language Settings')

    def test_law_reading_layout_groups_references_and_reorders_resources(self):
        law = LawOfMessiah.objects.get(pk=self.law_id)
        related, _ = LawOfMessiah.objects.get_or_create(id='GB71', defaults={'title': 'Related law'})
        law.related_lawofmessiah = [related.id]
        law.save(update_fields=['related_lawofmessiah'])
        for reference_type, book in [
            (LawOfMessiahBibleReference.TYPE_KEY_NT, 'John'),
            (LawOfMessiahBibleReference.TYPE_KEY_OT, 'Genesis'),
            (LawOfMessiahBibleReference.TYPE_SUPPORTIVE_NT, 'Matthew'),
            (LawOfMessiahBibleReference.TYPE_SUPPORTIVE_OT, 'Genesis'),
        ]:
            LawOfMessiahBibleReference.objects.create(
                law_of_messiah=law, reference_type=reference_type, book=book,
                begin_chapter=1, begin_verse=1, end_chapter=1, end_verse=2,
            )
        for kind in ('sermon', 'song'):
            LawOfMessiahDrawing.objects.create(
                law_of_messiah=law, media_type=kind, title=f'Test {kind}', language='en',
                url=f'https://example.org/{kind}', is_public=True,
            )
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        with override('en'):
            response = self.client.get(reverse('commandments:law_of_messiah_detail', args=[self.law_id]))
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, 'html.parser')
        settings_link = soup.select_one('a.step-menu-toggle')
        self.assertIsNotNone(soup.select_one(settings_link['href']).select_one('[data-study-mode-toggle]'))
        self.assertEqual(soup.select_one('#step-view-title').get_text(),
                         'How would you like to explore this commandment?')
        groups = soup.select('#biblereferences details.step-bible-group')
        self.assertEqual([group.summary.get_text() for group in groups],
                         ['Key NT Scriptures', 'Key OT Scriptures', 'Supportive NT Scriptures', 'Supportive OT Scriptures'])
        self.assertEqual([group.has_attr('open') for group in groups], [True, True, False, False])
        self.assertTrue(all(group.parent.get('class') == ['our-services-text'] for group in groups))
        primary = soup.select('#biblereferences [data-detail-primary-reference]')
        self.assertEqual(len(primary), 1)
        self.assertEqual(primary[0], groups[0].select_one('ul > li'))
        self.assertIsNotNone(primary[0].select_one('.scriptura-commentary-btn'))
        self.assertIsNotNone(soup.select_one('#jewishsources').find_parent(attrs={'data-step-study-section': True}))
        html = response.content.decode()
        positions = [html.index(f'id="{section}"') for section in (
            'sermons', 'questions', 'songs', 'strongdictionary', 'jewishsources', 'related-commandments')]
        self.assertEqual(positions, sorted(positions))
        self.assertNotContains(response, 'Resource Language Settings')

    def test_law_reading_mode_primary_reference_falls_back_to_key_ot(self):
        law = LawOfMessiah.objects.get(pk=self.law_id)
        law.bible_reference_rows.all().delete()
        LawOfMessiahBibleReference.objects.create(
            law_of_messiah=law, reference_type=LawOfMessiahBibleReference.TYPE_KEY_OT,
            book='Genesis', begin_chapter=1, begin_verse=1, end_chapter=1, end_verse=2,
        )
        response = self.client.get(reverse('commandments:law_of_messiah_detail', args=[self.law_id]))
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, 'html.parser')
        primary = soup.select('[data-detail-primary-reference]')
        self.assertEqual(len(primary), 1)
        self.assertIsNotNone(primary[0].select_one('.sefaria-commentary-btn-secondary'))

    def test_navigation_offers_study_controls_instead_of_kids_shortcut(self):
        for page_name, args in [('commandments:index', []), ('commandments:detail', [self.step_id])]:
            with self.subTest(page_name=page_name):
                response = self.client.get(reverse(page_name, args=args))
                self.assertEqual(response.status_code, 200)
                soup = BeautifulSoup(response.content, 'html.parser')
                nav = soup.select_one('#ftco-navbar')
                self.assertIsNotNone(nav.select_one('.navbar-top-actions [data-study-mode-toggle]'))
                self.assertIsNotNone(nav.select_one('.navbar-nav > li:last-child [data-study-mode-toggle]'))
                self.assertIsNone(nav.select_one('.chk-kids-mode'))
                self.assertIsNotNone(soup.select_one('#changeLanguageModal .chk-kids-mode'))
                self.assertEqual(len(soup.select('script[src*="js/step-detail.js"]')), 1)

    def test_detail_jewish_sources_labels_follow_the_render_language(self):
        for page_name, pk in [
            ('commandments:detail', self.step_id),
            ('commandments:law_of_messiah_detail', self.law_id),
        ]:
            for language, label in [('nl', 'Joodse Bronnen'), ('en', 'Jewish Sources'), ('nl', 'Joodse Bronnen')]:
                with self.subTest(page_name=page_name, language=language), override(language):
                    self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                    response = self.client.get(reverse(page_name, args=[pk]))
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, f'<h4>{label}</h4>')
                    help_text = (
                        'Zet de studiehulpmiddelen aan voor commentaar bij iedere passage, meer Bijbelteksten, '
                        'het Strong-woordenboek en Joodse bronnen.' if language == 'nl' else
                        'Enable study tools for commentary at every passage, more Bible references, '
                        'the Strong dictionary and Jewish sources.'
                    )
                    soup = BeautifulSoup(response.content, 'html.parser')
                    self.assertEqual(soup.select_one('.btn-study-mode')['data-jc-tooltip'], help_text)
                    self.assertEqual(soup.select_one('.nav-item-mobile-study')['data-jc-tooltip'], help_text)
                    if page_name == 'commandments:detail':
                        self.assertContains(response, 'Toon studiehulpmiddelen' if language == 'nl' else 'Show study tools')
                    else:
                        self.assertEqual(soup.select_one('#step-view-title').get_text(),
                                         'Hoe wil je dit gebod verkennen?' if language == 'nl' else
                                         'How would you like to explore this commandment?')
                        self.assertContains(response, 'Is er iets dat je niet begrijpt aan dit gebod?' if language == 'nl' else
                                            "Is there anything you don't understand within this commandment?")
                    self.assertEqual(soup.select_one('#step-view-help').get_text(), help_text)
                    html = response.content.decode()
                    self.assertEqual(html.count('class="sefaria-attribution bs-search-translation-note mb-2"'),
                                     2 if language == 'nl' else 0)
                    if language == 'nl':
                        self.assertContains(response, '<em>Nederlandse zoektermen worden automatisch naar het Engels vertaald.</em>', count=2)

    def test_site_settings_offer_translated_typography_controls(self):
        for language, labels in [
            ('en', ['Site Settings', 'Text font', 'Title font', 'Font size', 'Reset fonts and size',
                    'Language and Bible', 'Default (handwritten)', 'Default (Open Sans)']),
            ('nl', ['Site Instellingen', 'Lettertype tekst', 'Lettertype titels', 'Lettergrootte',
                    'Lettertypen en grootte herstellen', 'Taal en Bijbel',
                    'Talen voor media', 'Standaard (handgeschreven)', 'Standaard (Open Sans)']),
        ]:
            with self.subTest(language=language):
                self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
                with override(language):
                    response = self.client.get(reverse('commandments:index'))
                self.assertEqual(response.status_code, 200)
                for label in labels:
                    self.assertContains(response, label)
                self.assertContains(response, 'data-site-setting="textFont"', count=1)
                self.assertContains(response, 'data-site-setting="titleFont"', count=1)
                self.assertContains(response, 'data-site-setting="size"', count=1)
                self.assertContains(response, '<option value="opendyslexic">OpenDyslexic</option>', count=2)
                self.assertContains(response, 'id="frmSiteLanguage"')
                self.assertContains(response, 'id="frmBibleTranslation"')
                html = response.content.decode()
                apply_label = 'Wijzigingen opslaan' if language == 'nl' else 'Apply settings'
                footer_html = html.split('<div class="modal-footer">', 1)[1].split('</div>', 1)[0]
                self.assertHTMLEqual(
                    '<button type="button" class="btn site-settings-button btnSaveLanguages">'
                    f'{apply_label}</button>',
                    footer_html,
                )
                self.assertContains(response, 'class="btn site-settings-button btnSaveLanguages"', count=1)
                section_ids = [
                    'id="site-language-heading"',
                    'id="site-media-heading"',
                    'id="site-kids-heading"',
                    'id="site-typography-heading"',
                ]
                positions = [html.index(section_id) for section_id in section_ids]
                self.assertEqual(positions, sorted(positions))

    def test_nl_step_titles_are_translated_on_listing_and_detail_pages(self):
        commandment = Commandment.objects.get(pk=self.step_id)
        commandment.title = 'Repent and believe the gospel'
        commandment.save(update_fields=['title'])
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'nl'

        with override('nl'):
            listing_url = reverse('commandments:listing')
            detail_url = reverse('commandments:detail', args=[self.step_id])

        for page_url in [listing_url, detail_url]:
            with self.subTest(page_url=page_url):
                response = self.client.get(page_url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8', errors='ignore')
                self.assertIn('Bekeer u en geloof het evangelie', html)
                self.assertNotIn('Repent and believe the gospel', html)

    def test_nl_pages_do_not_show_known_english_law_strings(self):
        with override('nl'):
            next_url = reverse('commandments:index')
        switch_response = self.client.post(
            reverse('commandments:language_switch'),
            {'language': 'nl', 'next': next_url},
        )
        self.assertEqual(switch_response.status_code, 200)
        self.assertEqual(self.client.cookies[settings.LANGUAGE_COOKIE_NAME].value, 'nl')

        page_expectations = [
            {
                'url_name': 'commandments:law_of_messiah_listing',
                'args': [],
                'must_not_contain': [
                    'Volume 1 & 2',
                    'Volume 3',
                ],
                'must_contain': [
                    'Deel 1 & 2',
                    'Deel 3',
                ],
            },
            {
                'url_name': 'commandments:law_of_messiah_detail',
                'args': [self.law_id],
                'must_not_contain': [
                    'Source and License',
                    'Based on <em>The Law of Messiah - Torah from a New Covenant Perspective</em> by Michael Rudolph with Daniel C. Juster.',
                    'License: CC BY-ND 4.0 (Attribution required, NoDerivatives).',
                    'Volume 1 & 2',
                    'Volume 3',
                ],
                'must_contain': [
                    'Bron en licentie',
                    'Bronmateriaal: <em>The Law of Messiah - Torah from a New Covenant Perspective</em> door Michael Rudolph en Daniel C. Juster.',
                    'Licentie: CC BY-ND 4.0 (naamsvermelding vereist, geen afgeleide producten).',
                    'Deel 1 & 2',
                    'Deel 3',
                ],
            },
        ]

        for case in page_expectations:
            with self.subTest(url_name=case['url_name']):
                with override('nl'):
                    page_url = reverse(case['url_name'], args=case['args'])
                response = self.client.get(page_url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8', errors='ignore')

                for forbidden in case['must_not_contain']:
                    self.assertNotIn(forbidden, html)

                for expected in case['must_contain']:
                    self.assertIn(expected, html)

    def test_nl_sample_across_page_types(self):
        with override('nl'):
            next_url = reverse('commandments:index')
        switch_response = self.client.post(
            reverse('commandments:language_switch'),
            {'language': 'nl', 'next': next_url},
        )
        self.assertEqual(switch_response.status_code, 200)
        self.assertEqual(self.client.cookies[settings.LANGUAGE_COOKIE_NAME].value, 'nl')

        sampled_pages = [
            {'url_name': 'commandments:index', 'args': [], 'expected': 'Site Instellingen'},
            {'url_name': 'commandments:listing', 'args': [], 'expected': '77 Stappen'},
            {'url_name': 'commandments:detail', 'args': [self.step_id], 'expected': 'Bijbelteksten'},
            {'url_name': 'commandments:lesson_listing', 'args': [], 'expected': 'Kinderbijbel lessen'},
            {'url_name': 'commandments:lessondetail', 'args': [self.lesson_id], 'expected': 'Les'},
            {'url_name': 'commandments:law_of_messiah_listing', 'args': [], 'expected': 'Wet van Christus'},
            {'url_name': 'commandments:law_of_messiah_detail', 'args': [self.law_id], 'expected': 'Bron en licentie'},
            {'url_name': 'commandments:vision', 'args': [], 'expected': 'Visie'},
            {'url_name': 'commandments:legalism', 'args': [], 'expected': 'Wetticisme?!'},
            {'url_name': 'commandments:privacy', 'args': [], 'expected': 'Privacybeleid'},
            {'url_name': 'commandments:termsandconditions', 'args': [], 'expected': 'Voorwaarden'},
            {'url_name': 'commandments:maimonides_listing', 'args': [], 'expected': 'Maimonides'},
        ]

        for case in sampled_pages:
            with self.subTest(url_name=case['url_name']):
                with override('nl'):
                    page_url = reverse(case['url_name'], args=case['args'])
                response = self.client.get(page_url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode('utf-8', errors='ignore')

                self.assertIn('Site Instellingen', html)
                self.assertNotIn('>Site Settings<', html)
                self.assertIn(case['expected'], html)
