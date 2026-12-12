import hashlib
import io
import re

import pytest
import tifffile
from PIL import Image
from playwright.sync_api import expect
from wb import project as P

from test_app_ui import browser_page
from test_quantification_api import LANES, compute, configure, quant_project, start
from test_quantification_ui import distinct_exposures


@pytest.mark.parametrize('query', ['lower=200', 'upper=500', 'lower=-1&upper=500',
                                   'lower=0&upper=65536', 'lower=100&upper=100', 'lower=500&upper=100'])
def test_invalid_display_range_is_rejected(distinct_exposures, query):
    _, client, project = distinct_exposures
    response = client.get(f'/api/quantification_capture/C1.png?{query}')
    assert response.status_code == 422
    assert client.get('/api/project').json() == project


def test_switching_exposures_can_keep_view_and_brightness_without_editing(distinct_exposures):
    root, client, project = distinct_exposures
    # Make the second exposure's automatic range differ from the first.
    location = P.locate(root)
    stored = P.load_project(location)
    source = next(source for source in stored.sources if source.source_asset_id == 'RAW2')
    path = root / source.relative_path
    raw = tifffile.imread(path).clip(max=40000)
    tifffile.imwrite(path, raw, photometric='miniswhite')
    data = path.read_bytes()
    source.sha256, source.size_bytes = hashlib.sha256(data).hexdigest(), len(data)
    P.save_project(stored, location, stored.project_revision)
    project = client.get('/api/project').json()
    for capture in ('C1', 'C2'):
        project, group = start(client, project, capture_id=capture)
        project = configure(client, project, group['group_id'], lanes=LANES)
        project = compute(client, project, group['group_id'])
    first, second = project['quantification_groups']

    def csv_results():
        return [client.get(f'/api/quantification_csv/{g["group_id"]}').content for g in (first, second)]

    def source_hashes():
        return [hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(root.glob('*.tif'))]

    before, raw_hashes = csv_results(), source_hashes()
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        canvas = page.locator('.quant-canvas svg.canvas')
        image = canvas.locator('image')
        mode = page.get_by_role('combobox', name='明暗の範囲')
        zoom = page.get_by_role('button', name='露光間でズームを固定')
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        expect(mode).to_have_value('auto')
        expect(canvas).to_have_attribute('viewBox', '0 0 96 64')
        page.get_by_role('button', name='拡大', exact=True).click()
        zoomed = canvas.get_attribute('viewBox')
        assert zoomed != '0 0 96 64'
        zoom.click()
        mode.select_option('common')

        def inspect_png(expected, pattern):
            expect(image).to_have_attribute('href', pattern)
            result = request.get(f"{url}/{image.get_attribute('href')}")
            assert result.ok
            with Image.open(io.BytesIO(result.body())) as rendered:
                assert rendered.getpixel((10, 25)) == expected

        common = re.compile(r'lower=80&upper=65535$')
        inspect_png(3, common)
        exposure.select_option('C2')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C2\.png'))
        expect(canvas).to_have_attribute('viewBox', zoomed)
        inspect_png(11, common)
        mode.select_option('auto')
        inspect_png(19, re.compile(r'C2\.png\?v=\d+$'))
        mode.select_option('manual')
        page.get_by_role('spinbutton', name='明暗の下限').fill('100')
        page.get_by_role('spinbutton', name='明暗の上限').fill('4100')
        page.get_by_role('button', name='明暗の範囲を適用').click()
        manual = re.compile(r'lower=100&upper=4100$')
        inspect_png(191, manual)
        page.get_by_role('spinbutton', name='明暗の上限').fill('100')
        page.get_by_role('button', name='明暗の範囲を適用').click()
        expect(page.get_by_role('alert')).to_contain_text('上限を下限より大きく')
        inspect_png(191, manual)
        page.locator(f'[data-group="{first["group_id"]}"]').click()
        expect(image).to_have_attribute('href', re.compile(fr'quantification_source/{first["group_id"]}\.png'))
        inspect_png(63, manual)
        expect(canvas).to_have_attribute('viewBox', zoomed)
        zoom.click()
        page.locator(f'[data-group="{second["group_id"]}"]').click()
        expect(image).to_have_attribute('href', re.compile(fr'quantification_source/{second["group_id"]}\.png'))
        expect(canvas).to_have_attribute('viewBox', '0 0 96 64')
        mode.select_option('auto')
        expect(image).not_to_have_attribute('href', re.compile(r'lower='))
    assert client.get('/api/project').json() == project
    assert csv_results() == before
    assert source_hashes() == raw_hashes
