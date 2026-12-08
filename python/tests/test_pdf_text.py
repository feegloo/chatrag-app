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
