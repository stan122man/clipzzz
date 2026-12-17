"""Caption em-size conversion, including real Windows/libass raster checks."""
import copy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageFont

from backend.app.services import fonts
from backend.app.services.exports import build_ass_document
from backend.tests.test_export_command import timeline
from backend.tests.test_fonts import fake_metric_font


def test_installed_font_scaling_selects_matching_family_and_style(monkeypatch):
    monkeypatch.setattr(fonts, "_installed_font_faces", lambda: (
        (("Example", "Example"), 400, False, 1.1),
        (("Example", "Example Bold"), 700, False, 1.3),
        (("Example", "Example Italic"), 400, True, 1.2),
        (("Example", "Example Bold Italic"), 700, True, 1.4),
        (("Other", "Other"), 700, False, 2.0),
    ))
    assert fonts.caption_font_ass_scale(None, "Example", bold=False) == 1.1
    assert fonts.caption_font_ass_scale(None, " example ") == 1.3
    assert fonts.caption_font_ass_scale(None, "Example", bold=False, italic=True) == 1.2
    assert fonts.caption_font_ass_scale(None, "Example", italic=True) == 1.4
    assert fonts.caption_font_ass_scale(None, "Unknown") == 1.0


def test_uploaded_font_keeps_existing_conversion_even_if_system_has_same_family(tmp_path, monkeypatch):
    (tmp_path / "managed.ttf").write_bytes(fake_metric_font())
    monkeypatch.setattr(fonts, "_installed_font_faces", lambda: ((('Clipzzz PT', 'Clipzzz PT'), 700, False, 2.),))
    assert fonts.caption_font_ass_scale(tmp_path, "Clipzzz PT") == 1.282


@pytest.mark.parametrize("size,width,height", [(60, 1080, 1920), (80, 1920, 1080), (60, 1080, 1080)])
def test_conversion_preserves_saved_size_outline_and_position(size, width, height, monkeypatch):
    monkeypatch.setattr(fonts, "_installed_font_faces", lambda: ((('Arial Black', 'Arial Black'), 900, False, 1.4),))
    value = timeline()
    value['output'] = dict(format='source', width=width, height=height, fps=30)
    value['captions']['style'].update(fontSize=size, outlineWidth=20, verticalPosition=88)
    before = copy.deepcopy(value)
    document = build_ass_document(value)
    fields = next(line for line in document.splitlines() if line.startswith('Style:')).split(',')
    css_size = round(size * height / 1920)
    assert float(fields[2]) == pytest.approx(css_size * 1.4)
    assert float(fields[16]) == pytest.approx(round(10 * width / 1080, 3))
    assert int(fields[21]) == round(height * .12 - (css_size * 1.4 - css_size * 1.12) / 2)
    assert value == before


@pytest.mark.skipif(sys.platform != 'win32' or not shutil.which('ffmpeg'), reason='Windows font/libass render check')
@pytest.mark.parametrize('family,filename', [('Arial Black', 'ariblk.ttf'), ('Arial', 'arialbd.ttf'), ('Impact', 'impact.ttf')])
@pytest.mark.parametrize('width,height', [(1080, 1920), (1920, 1080)])
def test_rendered_glyph_height_matches_css_em_size(tmp_path, family, filename, width, height):
    # CSS px size is the font's em size, not its ascender-to-descender height.
    # Compare decoded libass pixels with an em-sized rendering of the exact font.
    font_path = Path(fonts.os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / filename
    if not font_path.is_file():
        pytest.skip('Font not installed')
    value = timeline()
    value.update(clip_start=0, clip_end=.2)
    value['output'] = dict(format='source', width=width, height=height, fps=30)
    value['captions']['style'].update(
        fontFamily=family, fontSize=80, fontWeight=400 if family == 'Impact' else 800,
        outlineWidth=0, shadowEnabled=False, animation='none',
    )
    value['captions']['words'] = [dict(id='a', text='HELLO', start=0, end=.2)]
    (tmp_path / 'caption.ass').write_text(build_ass_document(value), encoding='utf-8-sig')
    data = subprocess.check_output([
        shutil.which('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', f'color=black:s={width}x{height}',
        '-vf', 'ass=caption.ass', '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-',
    ], cwd=tmp_path)
    image = Image.frombytes('RGB', (width, height), data).convert('L').point(lambda v: 255 if v > 100 else 0)
    bbox = image.getbbox()
    reference = ImageFont.truetype(str(font_path), round(80 * height / 1920)).getbbox('HELLO')
    assert bbox is not None
    assert abs((bbox[3] - bbox[1]) - (reference[3] - reference[1])) <= 2
