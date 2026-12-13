from shared.pdf_text import normalize_pdf_text


def test_legacy_polish_glyphs():
    assert normalize_pdf_text('గaką? naగwiększą ha\ueecbuగe so\ueecd ǳiś ﬁgura prze- glądać') == (
        'jaką? największą haftuje sofy dziś figura przeglądać'
    )


def test_chapter_heading():
    assert normalize_pdf_text('U\uf77a\uf775\uf770\uf765ఝ\uf76e\uf769\uf765\uf76e\uf769\uf765') == 'Uzupełnienie'


def test_other_languages_and_polish_accents():
    for text in ['తెలుగు గ ఝ', 'Żółć, źdźbło, łódź, piękna książka']:
        assert normalize_pdf_text(text) == text


def test_legacy_pdf_spacing_uses_geometry():
    from shared.pdf_text import extract_native_pdf_page

    class Page:
        def get_fonts(self):
            return [(1, 'ttf', 'Type0', 'JunicodeWL-Regular')]

        def get_text(self, mode=None):
            if mode != 'rawdict':
                return 'teగsameగ'
            chars = [
                {'c': c, 'bbox': [x, 0, x + 2, 10], 'origin': [x, 8]}
                for c, x in zip('teగsameగ', [0, 2, 4, 9, 11, 13, 15, 17], strict=True)
            ]
            return {'blocks': [{'lines': [{'spans': [{'size': 10, 'chars': chars}]}]}]}

    assert normalize_pdf_text(extract_native_pdf_page(Page())) == 'tej samej'
