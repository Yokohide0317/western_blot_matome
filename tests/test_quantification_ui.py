"""Quantification through the real UI using synthetic pixels."""
import csv
import hashlib
import io
import re

import pytest
import tifffile
from PIL import Image
from wb import project as P

from openpyxl import load_workbook
from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import quant_project, start, configure, compute, LANES, group_of, post
from test_quantification_placement import select, centers_of, assert_measurements
from test_quantification_workbook import multi_group_project


@pytest.fixture
def distinct_exposures(quant_project):
    root, client, _, pixels, _ = quant_project
    other = pixels.copy()
    other[24:30, 6:16] = 3100
    other[42:54, 12:30] = 40000  # a different visible feature, outside the ROIs
    path = root / 'synthetic-second.raw16.tif'
    tifffile.imwrite(path, other, photometric='miniswhite')
    data = path.read_bytes()
    location = P.locate(root)
    stored = P.load_project(location)
    stored.sources.append(stored.sources[0].model_copy(update=dict(
        source_asset_id='RAW2', relative_path=path.name,
        sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
    )))
    stored.frames.append(stored.frames[0].model_copy(update=dict(frame_id='F2', source_asset_id='RAW2')))
    # Same presentation asset, distinct raw assets: preview must follow raw, not figure pixels.
    stored.captures[1].analysis_source_asset_id = 'RAW2'
    P.save_project(stored, location, stored.project_revision)
    return root, client, client.get('/api/project').json()


def test_selecting_exposure_keeps_preview_calculation_and_exports_in_sync(distinct_exposures):
    root, client, initial = distinct_exposures
    # Establish existing results/settings for the figure exposure before changing the dropdown.
    initial, first = start(client, initial)
    first_id = first['group_id']
    initial = configure(client, initial, first_id, lanes=LANES, signal_polarity='low',
                        saturation_value=50, source_confirmed=True)
    initial = compute(client, initial, first_id)
    assert group_of(initial, first_id)['source_confirmed'] is True

    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        image = page.locator('.quant-canvas svg image')
        calculate = page.get_by_role('button', name='計算', exact=True)

        def preview_feature():
            href = image.get_attribute('href')
            png = request.get(f'{url}/{href}')
            assert png.ok, png.text() if not png.ok else ''
            with Image.open(io.BytesIO(png.body())) as rendered:
                return rendered.getpixel((20, 48))

        def painted_feature():
            with Image.open(io.BytesIO(image.screenshot())).convert('RGB') as rendered:
                return rendered.getpixel((round(20 / 96 * rendered.width), round(48 / 64 * rendered.height)))

        expect(exposure).to_have_value('C1')
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        assert preview_feature() == 0
        assert min(painted_feature()) > 245

        with page.expect_response(re.compile(r'/quantification_capture/C2\.png')) as loaded:
            exposure.select_option('C2')
        assert loaded.value.ok
        loaded.value.finished()
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C2\.png'))
        assert preview_feature() == 155
        assert all(95 <= channel <= 105 for channel in painted_feature())  # white/black inverted on screen
        expect(page.locator('g.roi')).to_have_count(6)
        expect(calculate).to_have_count(0)
        expect(page.get_by_test_id('quant-csv')).to_have_count(0)
        assert request.get(url + '/api/project').json() == initial

        page.get_by_role('button', name='定量グループを追加', exact=True).click()
        expect(calculate).to_be_enabled()
        updated = client.get('/api/project').json()
        other = updated['quantification_groups'][-1]
        other_id = other['group_id']
        assert (other['capture_id'], other['source_asset_id'], other['frame_id']) == ('C2', 'RAW2', 'F2')
        assert other['signal_polarity'] == 'low'
        assert other['saturation_value'] == 50
        assert other['source_confirmed'] is False
        assert other['results'] is None
        expect(page.get_by_test_id('quant-results-empty')).to_be_visible()
        expect(image).to_have_attribute('href', re.compile(fr'quantification_source/{other_id}\.png'))
        assert preview_feature() == 155
        assert other['lanes'] == LANES
        expect(page.locator(f'[data-group="{other_id}"]')).to_have_attribute('aria-pressed', 'true')
        expect(image).to_have_attribute('href', re.compile(fr'quantification_source/{other_id}\.png'))
        calculate.click()
        csv_link = page.get_by_test_id('quant-csv')
        expect(csv_link).to_be_visible()
        rendered = request.get(f"{url}/{csv_link.get_attribute('href')}")
        assert rendered.ok
        rows = list(csv.reader(io.StringIO(rendered.body().decode('utf-8-sig'))))
        header_index = next(i for i, row in enumerate(rows) if 'lane_id' in row)
        conditions = dict(rows[:header_index])
        lane = dict(zip(rows[header_index], rows[header_index+1]))
        assert (conditions['capture_id'], conditions['source_asset_id'], conditions['frame_id']) == ('C2', 'RAW2', 'F2')
        assert float(lane['raw_sum']) == 186000
        assert float(lane['background_mean']) == 100
        assert conditions['signal_polarity'] == 'low'
        assert conditions['saturation_value'] == '50'
        assert float(lane['net_signal']) == -180000

        with page.expect_download() as download:
            page.get_by_test_id('quant-excel').click()
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        assert book['TargetA (1s)']['F2'].value == -60000
        assert book['TargetA (2s)']['F2'].value == -180000
        settings = {(title, key): value for title, key, value in book['解析条件'].iter_rows(min_row=2, values_only=True)}
        assert settings['TargetA (2s)', 'capture_id'] == 'C2'
        assert settings['TargetA (2s)', 'source_sha256'] == conditions['source_sha256']
        assert settings['TargetA (1s)', 'signal_polarity'] == 'low'
        assert settings['TargetA (1s)', 'saturation_value'] == 50
        after = client.get('/api/project').json()
        assert group_of(after, first_id) == group_of(initial, first_id)
        assert after['panels'] == initial['panels']

        page.locator(f'[data-group="{first_id}"]').click()
        expect(exposure).to_have_value('C1')
        assert preview_feature() == 0
        expect(csv_link).to_have_attribute('href', re.compile(fr'quantification_csv/{first_id}$'))


def test_excluded_lane_survives_exposure_switch_and_recompute(distinct_exposures):
    root, client, project = distinct_exposures
    project, source = start(client, project)
    configure(client, project, source['group_id'], lanes=LANES)
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        excluded = page.get_by_label('レーン 2 を除外', exact=True)
        excluded.check()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        expect(exposure).to_be_enabled()
        exposure.select_option('C2')
        expect(page.get_by_role('button', name=re.compile('レーン 2 バンドの枠（除外）'))).to_be_visible()
        page.get_by_role('button', name='定量グループを追加', exact=True).click()
        expect(excluded).to_be_checked()
        expect(page.get_by_label('レーン 1 を除外', exact=True)).not_to_be_checked()
        expect(page.get_by_test_id('quant-csv')).to_have_count(0)
        page.get_by_role('button', name='計算', exact=True).click()
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        groups = request.get(url + '/api/project').json()['quantification_groups']
        assert groups[0]['results'] is None
        assert groups[1]['capture_id'] == 'C2'
        row = groups[1]['results']['rows'][1]
        assert (row['lane_id'], row['status'], row['net_signal']) == (2, 'excluded', None)


def test_delete_quantification_requires_confirmation_and_keeps_other_group(distinct_exposures):
    root, client, project = distinct_exposures
    project, _ = start(client, project)
    project, selected = start(client, project, capture_id='C2')
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        chip = page.locator(f'[data-group="{selected["group_id"]}"]')
        chip.click()
        delete = page.get_by_role('button', name='定量グループを削除', exact=True)
        dialogs = []

        def dismiss(dialog):
            dialogs.append(dialog.message)
            dialog.dismiss()

        page.once('dialog', dismiss)
        delete.click()
        assert dialogs and '2s' in dialogs[0]
        assert request.get(url + '/api/project').json() == project
        page.once('dialog', lambda dialog: dialog.accept())
        delete.click()
        expect(chip).to_have_count(0)
        remaining = request.get(url + '/api/project').json()
        assert remaining['quantification_groups'] == project['quantification_groups'][:1]
        assert remaining['captures'] == project['captures']
        assert remaining['panels'] == project['panels']
        page.reload()
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(chip).to_have_count(0)
        expect(page.locator('[data-group][aria-pressed="true"]')).to_have_count(1)


def test_capture_preview_before_any_group(distinct_exposures):
    root, _, initial = distinct_exposures
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        image = page.locator('.quant-canvas svg image')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C1\.png'))
        page.get_by_role('combobox', name='定量に使う露光').select_option('C2')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C2\.png'))
        expect(page.locator('g.roi')).to_have_count(0)
        assert request.get(url + '/api/project').json() == initial


def test_adjusted_layout_survives_preview_chain_and_preserves_existing_group(distinct_exposures):
    root, client, _ = distinct_exposures
    location = P.locate(root)
    stored = P.load_project(location)
    for number in (3, 4):
        capture_id = f'C{number}'
        stored.captures.append(stored.captures[0].model_copy(update={'capture_id': capture_id, 'exposure_s': number}))
        stored.image_sets[0].capture_ids.append(capture_id)
    P.save_project(stored, location, stored.project_revision)
    initial, first = start(client, client.get('/api/project').json())
    initial = configure(client, initial, first['group_id'], lanes=LANES, saturation_value=65535)
    initial, older = start(client, initial, capture_id='C2')
    older_id = older['group_id']
    old_lanes = [dict(lane, x=lane['x'] + 2, background_y=10) for lane in LANES]
    initial = compute(client, configure(client, initial, older_id, lanes=old_lanes), older_id)
    initial = post(client, 'duplicate_panel', initial, panel_id=first['panel_id'])
    other_panel = next(p['panel_id'] for p in initial['panels'] if p['panel_id'] != first['panel_id'])
    older = group_of(initial, older_id)
    old_csv = client.get(f'/api/quantification_csv/{older_id}').content

    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        image = page.locator('.quant-canvas svg image')
        boxes = page.locator('.quant-canvas g.roi')
        band = page.locator('g.roi.band[data-lane="1"]')
        bg = page.locator('g.roi.background[data-lane="1"]')
        calculate = page.get_by_role('button', name='計算', exact=True)
        csv_link = page.get_by_test_id('quant-csv')
        old_chip = page.locator(f'[data-group="{older_id}"]')
        expect(calculate).to_be_enabled()

        def drag(locator, dx, dy):
            box = locator.bounding_box()
            rect = band.locator('rect').first
            scale = rect.bounding_box()['width'] / int(rect.get_attribute('width'))
            x, y = box['x'] + box['width']/2, box['y'] + box['height']/2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + dx*scale, y + dy*scale, steps=5)
            page.mouse.up()
            expect(calculate).to_be_enabled()

        drag(band.locator('rect').first, 3, 1)
        expect(band).to_have_attribute('data-x', '9')
        drag(bg.locator('rect').first, 2, 2)
        expect(bg).to_have_attribute('data-y', '6')
        drag(band.locator('[data-resize="1,1"]'), 2, 1)
        expect(band.locator('rect').first).to_have_attribute('width', '14')
        expect(band.locator('rect').first).to_have_attribute('height', '8')

        def positions():
            expect(boxes).to_have_count(6)
            return boxes.evaluate_all('els => els.map(e => [e.dataset.lane, e.dataset.kind, e.dataset.x, e.dataset.y, '
                                      'e.firstElementChild.getAttribute("width"), e.firstElementChild.getAttribute("height")])')

        adjusted = positions()
        assert adjusted[:2] == [['1', 'background', '6', '5', '14', '8'], ['1', 'band', '7', '24', '14', '8']]
        saved = request.get(url + '/api/project').json()
        for capture in ('C3', 'C4', 'C3', 'C1', 'C2'):
            exposure.select_option(capture)
            expect(image).to_have_attribute('href', re.compile(fr'/quantification_capture/{capture}\.png'))
            assert positions() == adjusted
            expect(csv_link).to_have_count(0)
        expect(old_chip).to_have_attribute('aria-pressed', 'false')
        assert request.get(url + '/api/project').json() == saved
        page.get_by_role('button', name='定量グループを追加', exact=True).click()
        expect(calculate).to_be_enabled()
        expect(csv_link).to_have_count(0)
        assert positions() == adjusted
        created = request.get(url + '/api/project').json()['quantification_groups'][-1]
        assert (created['capture_id'], created['source_asset_id'], created['frame_id']) == ('C2', 'RAW2', 'F2')
        assert created['results'] is None and created['group_id'] != older_id
        assert created['saturation_value'] == 65535 and older['saturation_value'] is None
        calculate.click()
        expect(csv_link).to_be_visible()
        current = group_of(request.get(url + '/api/project').json(), created['group_id'])
        assert_measurements(tifffile.imread(root / 'synthetic-second.raw16.tif'), current)
        assert positions() == adjusted
        csv_body = request.get(f"{url}/{csv_link.get_attribute('href')}").body()
        assert csv_body != old_csv

        page.reload()
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.locator(f'[data-group="{created["group_id"]}"]').click()
        expect(csv_link).to_be_visible()
        assert positions() == adjusted
        assert request.get(f"{url}/{csv_link.get_attribute('href')}").body() == csv_body
        old_chip.click()
        expect(old_chip).to_have_attribute('aria-pressed', 'true')
        expect(csv_link).to_be_visible()
        assert positions() != adjusted
        assert request.get(f"{url}/{csv_link.get_attribute('href')}").body() == old_csv
        assert group_of(request.get(url + '/api/project').json(), older_id) == older
        page.locator(f'[data-panel="{other_panel}"]').click()
        expect(image).to_have_attribute('href', re.compile(r'/quantification_capture/C1\.png'))
        expect(boxes).to_have_count(0)


def test_incompatible_exposure_requires_explicit_fresh_start(distinct_exposures):
    root, client, _ = distinct_exposures
    location = P.locate(root)
    stored = P.load_project(location)
    raw = root / 'synthetic-second.raw16.tif'
    tifffile.imwrite(raw, tifffile.imread(raw)[:, :80], photometric='miniswhite')
    data = raw.read_bytes()
    source = stored.sources[-1]
    assert source.image is not None
    source.sha256, source.size_bytes, source.image.width = hashlib.sha256(data).hexdigest(), len(data), 80
    stored.frames[-1].width = 80
    P.save_project(stored, location, stored.project_revision)
    initial, first = start(client, client.get('/api/project').json())
    initial = configure(client, initial, first['group_id'], lanes=LANES)
    blocked = client.post('/api/start_quantification', json={
        'panel_id': first['panel_id'], 'capture_id': 'C2', 'layout_group_id': first['group_id'],
        'expected_revision': initial['project_revision'],
    })
    assert blocked.status_code == 422
    assert client.get('/api/project').json() == initial

    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        bands = page.locator('g.roi.band')
        expect(bands).to_have_count(3)
        exposure.select_option('C2')
        expect(page.get_by_text('元画像の寸法が異なります', exact=False)).to_be_visible()
        expect(page.get_by_role('button', name='定量グループを追加')).to_be_disabled()
        expect(bands).to_have_count(0)
        assert request.get(url + '/api/project').json() == initial
        exposure.select_option('C1')
        expect(bands.first).to_have_attribute('data-x', '6')
        exposure.select_option('C2')
        page.get_by_role('button', name='新しい枠で開始').click()
        expect(page.get_by_role('button', name='計算', exact=True)).to_be_enabled()
        after = request.get(url + '/api/project').json()
        assert group_of(after, first['group_id']) == group_of(initial, first['group_id'])
        assert after['quantification_groups'][-1]['capture_id'] == 'C2'


def test_failed_box_save_keeps_edit_and_blocks_exposure_switch(distinct_exposures):
    root, client, initial = distinct_exposures
    initial, group = start(client, initial)
    configure(client, initial, group['group_id'], lanes=LANES)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        band = page.locator('g.roi.band[data-lane="1"]')
        expect(band).to_have_attribute('data-x', '6')
        endpoint = '**/api/update_quantification'
        page.route(endpoint, lambda route: route.fulfill(status=503, json={'detail': '保存できませんでした'}), times=1)
        band.press('ArrowRight')
        expect(exposure).to_be_disabled()
        expect(page.get_by_text('枠の変更を保存できませんでした。', exact=True)).to_be_visible()
        expect(band).to_have_attribute('data-x', '7')
        assert group_of(client.get('/api/project').json())['lanes'][0]['x'] == 6
        page.get_by_role('button', name='枠の保存を再試行').click()
        expect(exposure).to_be_enabled()
        exposure.select_option('C2')
        expect(page.locator('.quant-canvas svg image')).to_have_attribute('href', re.compile(r'/quantification_capture/C2\.png'))
        expect(band).to_have_attribute('data-x', '7')
        assert group_of(client.get('/api/project').json())['lanes'][0]['x'] == 7


def test_step2_rotation_follows_capture_before_and_after_start(distinct_exposures):
    root, _, _ = distinct_exposures
    select(root, crop={'x0': 6, 'y0': 20, 'x1': 84, 'y1': 40})
    raw_path = root / 'synthetic-second.raw16.tif'
    raw_before = raw_path.read_bytes()
    pixels = tifffile.imread(raw_path)
    with browser_page(root) as (page, request, url):
        band = page.get_by_role('tab', name='2. バンド選択')
        quant = page.get_by_role('tab', name='3. 定量(Optional)')
        band.click()
        page.get_by_role('button', name='角度を調整', exact=True).click()
        page.get_by_role('button', name='選択範囲を保って右に90度回転', exact=True).click()
        expect(page.get_by_test_id('angle')).to_have_text('90°')
        quant.click()
        svg = page.locator('.quant-canvas svg.canvas')
        expect(svg).to_have_attribute('viewBox', '0 0 64 96')
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        expect(exposure).to_have_value('C1')
        exposure.select_option('C2')
        image = svg.locator('image')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C2\.png'))
        with Image.open(io.BytesIO(image.screenshot())).convert('RGB') as rendered:
            # Raw feature at (20,48) moves to (16,20) after the clockwise turn.
            assert rendered.getpixel((rendered.width // 4, round(20 * rendered.height / 96))) == (100, 100, 100)
        page.get_by_role('button', name='定量を開始', exact=True).click()
        expect(image).to_have_attribute('href', re.compile(r'quantification_source/'))
        expect(svg).to_have_attribute('viewBox', '0 0 64 96')
        lanes = svg.locator('g.roi.band')
        expect(lanes).to_have_count(3)
        assert [int(x) for x in lanes.evaluate_all('els => els.map(e => e.dataset.x)')] == [25, 32, 38]
        background = svg.locator('g.roi.background[data-lane="3"]')
        bounds = background.locator('rect').first.bounding_box()
        x, y = bounds['x'] + bounds['width']/2, bounds['y'] + bounds['height']/2
        unit = bounds['width']/5
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x+2*unit, y, steps=5)
        page.mouse.up()
        expect(background).to_have_attribute('data-x', '40')
        calculate = page.get_by_role('button', name='計算', exact=True)
        calculate.click()
        csv_link = page.get_by_test_id('quant-csv')
        expect(csv_link).to_be_visible()
        saved = group_of(request.get(url + '/api/project').json())
        assert saved['lanes'][2]['background_x'] == 40
        assert_measurements(pixels, saved)
        csv_before = request.get(f"{url}/{csv_link.get_attribute('href')}").body()
        band.click()
        page.get_by_role('button', name='角度を右へ回す', exact=True).click()
        expect(page.get_by_test_id('angle')).to_have_text('90.5°')
        quant.click()
        expect(svg).to_have_attribute('viewBox', '0 0 65 97')
        expect(csv_link).to_be_visible()
        assert group_of(request.get(url + '/api/project').json()) == saved
        assert request.get(f"{url}/{csv_link.get_attribute('href')}").body() == csv_before

        exposure.select_option('C1')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C1\.png'))
        expect(svg).to_have_attribute('viewBox', '0 0 65 97')
        expect(background).to_have_attribute('data-x', '40')
        exposure.select_option('C2')
        expect(image).to_have_attribute('href', re.compile(r'quantification_capture/C2\.png'))
        expect(background).to_have_attribute('data-x', '40')
        expect(csv_link).to_have_count(0)
        page.locator(f'[data-group="{saved["group_id"]}"]').click()
        expect(csv_link).to_be_visible()
        expect(svg).to_have_attribute('viewBox', '0 0 65 97')
        page.get_by_text('計算設定', exact=True).click()
        page.once('dialog', lambda dialog: dialog.accept())
        page.get_by_role('button', name='バンド選択から枠を再配置').click()
        expect(page.get_by_test_id('quant-results-empty')).to_be_visible()
        calculate.click()
        expect(csv_link).to_be_visible()
        fine = group_of(request.get(url + '/api/project').json())
        assert fine['roi_rotation_deg'] == 90.5
        assert_measurements(pixels, fine)
        rows = list(csv.reader(io.StringIO(request.get(f"{url}/{csv_link.get_attribute('href')}").body().decode('utf-8-sig'))))
        assert ['roi_rotation_deg', '90.5'] in rows
        with page.expect_download() as download:
            page.get_by_test_id('quant-excel').click()
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        worksheet = book['TargetA (2s)']
        assert [worksheet.cell(i, 4).value for i in (2, 3, 4)] == [r['raw_sum'] for r in fine['results']['rows']]
        assert raw_path.read_bytes() == raw_before


def test_existing_raw_rois_keep_results_and_drag_in_the_rotated_view(quant_project):
    root, client, initial, pixels, _ = quant_project
    initial, group = start(client, initial)
    gid = group['group_id']
    saved = compute(client, configure(client, initial, gid, lanes=LANES), gid)
    select(root, crop={'x0': 6, 'y0': 20, 'x1': 84, 'y1': 40})
    assert 'roi_rotation_deg' not in group_of(saved)
    csv_before = client.get(f'/api/quantification_csv/{gid}').content
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='2. バンド選択').click()
        page.get_by_role('button', name='角度を調整', exact=True).click()
        page.get_by_role('button', name='選択範囲を保って右に90度回転', exact=True).click()
        expect(page.get_by_test_id('angle')).to_have_text('90°')
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.locator('.quant-canvas svg.canvas')).to_have_attribute('viewBox', '0 0 64 96')
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        assert request.get(f'{url}/api/quantification_csv/{gid}').body() == csv_before
        assert group_of(request.get(url + '/api/project').json()) == group_of(saved)
        background = page.locator('g.roi.background[data-lane="3"]')
        bounds = background.locator('rect').first.bounding_box()
        unit = bounds['width']/6  # RAW height is the on-screen width after rotation.
        x, y = bounds['x'] + bounds['width']/2, bounds['y'] + bounds['height']/2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x+2*unit, y, steps=5)
        page.mouse.up()
        expect(background).to_have_attribute('data-y', '2')
        expect(background).to_have_attribute('data-x', '66')
        page.get_by_role('button', name='計算', exact=True).click()
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        moved = group_of(request.get(url + '/api/project').json())
        assert moved['lanes'][2]['background_y'] == 2
        assert_measurements(pixels, moved)


def test_mouse_resize_keeps_centres_and_downloads_excel(quant_project):
    root, client, project, _, _ = quant_project
    project, group = start(client, project)
    moved = [dict(lane) for lane in LANES]
    moved[1].update(x=39, y=28, background_x=38, background_y=9)
    project = configure(client, project, group['group_id'], lanes=moved)
    project = compute(client, project, group['group_id'])
    def centres(g):
        return [(2*l['x']+g['width_px'], 2*l['y']+g['height_px'],
                 2*l['background_x']+g['width_px'], 2*l['background_y']+g['height_px']) for l in g['lanes']]
    before = centres(group_of(project))
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        box = page.locator('g.roi.band[data-lane="1"]')
        handle = box.locator('[data-resize="1,1"]')
        expect(handle).to_be_visible()
        rect = box.locator('rect').first.bounding_box()
        grip = handle.bounding_box()
        scale_x, scale_y = rect['width']/10, rect['height']/6
        x, y = grip['x']+grip['width']/2, grip['y']+grip['height']/2
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x+2*scale_x,y+scale_y, steps=5)
        page.mouse.up()
        expect(box.locator('rect').first).to_have_attribute('width', '14')
        expect(box.locator('rect').first).to_have_attribute('height', '8')
        expect(page.get_by_test_id('quant-results-empty')).to_be_visible()
        after = request.get(url+'/api/project').json()
        assert centres(group_of(after)) == before
        assert all('width_px' not in l for l in group_of(after)['lanes'])
        page.get_by_role('button', name='計算', exact=True).click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        with page.expect_download() as download:
            page.get_by_test_id('quant-excel').click()
        assert download.value.suggested_filename == 'quantification.xlsx'
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        assert book.worksheets[0]['C2'].value == 14*8
        assert book.worksheets[0]['B2'].value == '=1+1'
        assert book.worksheets[0]['B2'].data_type == 's'
        page.reload()
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(box.locator('rect').first).to_have_attribute('width', '14')
        assert centres(group_of(request.get(url+'/api/project').json())) == before


@pytest.mark.parametrize('missing_kind', ['link', 'display_tiff', 'unrelated_raw'])
def test_no_raw16_explains_why_start_is_disabled(quant_project, missing_kind):
    root, _, _, _, _ = quant_project
    stored = P.load_project(P.locate(root))
    if missing_kind == 'link':
        for capture in stored.captures:
            capture.analysis_source_asset_id = None
    elif missing_kind == 'unrelated_raw':
        # Another capture's raw must not silently replace this panel's image.
        stored.captures[0].analysis_source_asset_id = None
        stored.panels[0].image_set_id = None
        stored.membrane_regions[0].image_set_id = None
    else:
        stored.sources[0].representation_kind = 'presentation_export_candidate'
    P.save_project(stored, P.locate(root), stored.project_revision)
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.get_by_test_id('quant-no-raw')).to_contain_text('raw16元画像がないため定量できません')
        expect(page.get_by_role('button', name='定量を開始', exact=True)).to_be_disabled()
        expect(page.get_by_role('combobox', name='定量に使う露光')).to_be_disabled()
        assert request.get(url + '/api/project').json()['quantification_groups'] == []
        # Optional quantification does not disable the figure workflow.
        expect(page.get_by_role('tab', name='2. バンド選択')).to_be_enabled()


def test_missing_raw16_file_disables_saved_group_compute_and_exports(quant_project):
    root, client, project, _, source_path = quant_project
    project, group = start(client, project)
    project = configure(client, project, group['group_id'], lanes=LANES)
    compute(client, project, group['group_id'])
    source_path.unlink()
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.locator('.quant [role="alert"]').first).to_contain_text('raw16元画像がないため定量できません')
        expect(page.get_by_role('button', name='計算', exact=True)).to_be_disabled()
        expect(page.get_by_test_id('quant-csv')).to_have_count(0)
        expect(page.get_by_test_id('quant-excel')).to_have_count(0)


def test_invert_changes_display_only_and_preserves_raw_results(quant_project, tmp_path):
    from PIL import Image

    root, client, project, _, source_path = quant_project
    project, group = start(client, project)
    project = configure(client, project, group['group_id'], lanes=LANES)
    compute(client, project, group['group_id'])
    raw_before = source_path.read_bytes()
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        before = request.get(url + '/api/project').json()
        csv_before = request.get(url + '/api/quantification_csv/' + group['group_id']).body()
        preview = page.locator('.quant-canvas svg image')
        toggle = page.get_by_role('button', name='白黒反転', exact=True)
        expect(toggle).to_have_attribute('aria-pressed', 'true')
        def background_pixel():
            screenshot = Image.open(io.BytesIO(preview.screenshot())).convert('RGB')
            return screenshot.getpixel((int(screenshot.width * 2 / 96), int(screenshot.height * 50 / 64)))
        inverted = background_pixel()
        assert min(inverted) > 245
        page.screenshot(path=str(tmp_path / 'inverted.png'))
        toggle.click()
        expect(toggle).to_have_attribute('aria-pressed', 'false')
        normal = background_pixel()
        assert max(normal) < 10
        assert inverted == tuple(255 - v for v in normal)
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        assert request.get(url + '/api/project').json() == before
        assert request.get(url + '/api/quantification_csv/' + group['group_id']).body() == csv_before
        assert source_path.read_bytes() == raw_before
        toggle.focus()
        page.keyboard.press('Space')
        expect(toggle).to_have_attribute('aria-pressed', 'true')
        assert background_pixel() == inverted


def test_simple_ui_computes_without_confirmation_and_keeps_settings_during_roi_save(quant_project):
    root, client, project, _, _ = quant_project
    project, group = start(client, project)
    configure(client, project, group['group_id'], lanes=LANES, source_confirmed=False)
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        pane = page.get_by_test_id('quant-pane')
        expect(pane.get_by_label('枠の幅 (px)')).to_have_count(0)
        expect(pane.get_by_label('枠の高さ (px)')).to_have_count(0)
        expect(pane.locator('input:not([type="checkbox"]):visible')).to_have_count(0)
        expect(pane.get_by_text('確認した', exact=False)).to_have_count(0)
        expect(page.get_by_test_id('quant-readout')).not_to_contain_text('px')
        calculate = page.get_by_role('button', name='計算', exact=True)
        expect(calculate).to_be_enabled()
        calculate.click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        assert group_of(request.get(url + '/api/project').json())['source_confirmed'] is False

        page.get_by_text('計算設定', exact=True).click()
        saturation = page.get_by_label('飽和しきい値（任意）')
        saturation.fill('60000')
        expect(calculate).to_be_disabled()
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        expect(exposure).to_be_disabled()
        box = page.locator('g.roi.band[data-lane="1"]')
        x_before = int(box.get_attribute('data-x'))
        box.focus()
        page.keyboard.press('ArrowRight')
        expect(box).to_have_attribute('data-x', str(x_before + 1))
        page.wait_for_function("async () => (await (await fetch('/api/project')).json()).quantification_groups[0].lanes[0].x === " + str(x_before + 1))
        expect(saturation).to_have_value('60000')
        expect(calculate).to_be_disabled()
        page.get_by_role('button', name='設定を保存', exact=True).click()
        expect(calculate).to_be_enabled()
        expect(exposure).to_be_enabled()
        calculate.click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        after = group_of(request.get(url + '/api/project').json())
        assert after['saturation_value'] == 60000
        assert after['source_confirmed'] is False

        page.get_by_label('レーン 1 を除外', exact=True).check()
        expect(page.get_by_test_id('quant-results-empty')).to_be_visible()
        expect(calculate).to_be_enabled()
        calculate.click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        excluded = group_of(request.get(url + '/api/project').json())['results']['rows'][0]
        assert excluded['status'] == 'excluded' and excluded['net_signal'] is None


def test_ui_starts_from_selection_and_repositions_saved_group(quant_project, tmp_path):
    import numpy as np
    root, client, _, _, _ = quant_project
    select(root, boundaries=[0, .2, .6, 1])
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_role('button', name='定量を開始', exact=True).click()
        expect(page.get_by_test_id('quant-placement')).to_contain_text('バンド選択から仮配置')
        box = page.locator('g.roi.band[data-lane="1"]')
        expect(box).to_have_attribute('data-y', '25')
        group = group_of(request.get(url + '/api/project').json())
        np.testing.assert_allclose(centers_of(group), [[13.8, 29], [37.2, 29], [68.4, 29]], atol=.5)
        page.get_by_role('button', name='計算', exact=True).click()
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        select(root, boundaries=[0, .2, .6, 1], crop={'x0': 6, 'y0': 36, 'x1': 84, 'y1': 46})
        page.reload()
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_text('計算設定', exact=True).click()
        place = page.get_by_role('button', name='バンド選択から枠を再配置', exact=True)
        before = request.get(url + '/api/project').json()
        prompts = []

        def cancel(dialog):
            prompts.append(dialog.message)
            dialog.dismiss()

        page.once('dialog', cancel)
        place.click()
        assert len(prompts) == 1 and '計算結果' in prompts[0]
        assert request.get(url + '/api/project').json() == before
        expect(box).to_have_attribute('data-y', '25')
        expect(page.get_by_test_id('quant-excel')).to_be_visible()
        page.once('dialog', lambda dialog: dialog.accept())
        place.click()
        expect(box).to_have_attribute('data-y', '37')
        expect(page.get_by_test_id('quant-results-empty')).to_be_visible()
        assert group_of(request.get(url + '/api/project').json())['group_id'] == group['group_id']
        page.screenshot(path=str(tmp_path / 'auto-placement.png'))


def test_selected_excel_exports_only_the_current_group(quant_project):
    root, client, project, _, _ = quant_project
    project, ids = multi_group_project(client, project)
    project, unfinished = start(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.locator('[data-panel="PANEL_K"]').click()
        page.locator(f'[data-group="{ids[1]}"]').click()
        button = page.get_by_role('button', name='Excel（選択中）', exact=True)
        expect(button).to_be_enabled()
        expect(page.get_by_role('button', name='Excel（全件）')).to_be_disabled()
        with page.expect_download() as download:
            button.click()
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        assert len(book.sheetnames) == 2
        assert book.active['F2'].value == group_of(project, ids[1])['results']['rows'][0]['net_signal']
        page.locator(f'[data-group="{unfinished["group_id"]}"]').click()
        expect(button).to_be_disabled()


def test_one_ui_download_contains_every_group(quant_project):
    root, client, project, _, _ = quant_project
    multi_group_project(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        button = page.get_by_role('button', name='Excel（全件）', exact=True)
        expect(button).to_be_enabled()
        with page.expect_download() as download:
            button.click()
        assert download.value.suggested_filename == 'quantification.xlsx'
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        assert book.sheetnames == ['A (2s)', 'TargetA (1s)', 'TargetA (1s) (2)', '解析条件']


def test_ui_explains_uncomputed_groups_and_surfaces_stale_export_error(quant_project):
    root, client, project, _, _ = quant_project
    project, _ = multi_group_project(client, project)
    project, _ = start(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        expect(page.get_by_role('button', name='Excel（全件）', exact=True)).to_be_disabled()
        expect(page.get_by_text('未計算の定量があります。', exact=False)).to_be_visible()
    # Keep old results on an otherwise valid second group: all groups look
    # calculated, but the server must reject that group's stale fingerprint.
    stored = P.load_project(P.locate(root))
    stored.quantification_groups.pop()
    stored.quantification_groups[1].width_px += 2
    P.save_project(stored, P.locate(root), stored.project_revision)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        button = page.get_by_role('button', name='Excel（全件）', exact=True)
        expect(button).to_be_enabled()
        downloads = []
        page.on('download', lambda download: downloads.append(download))
        button.click()
        expect(page.locator('.toast')).to_contain_text('定量を出力できません')
        expect(button).to_be_enabled()
        assert downloads == []
