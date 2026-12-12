"""Step 2 uses the current selection's center, even when its corners leave the image."""
import csv
import io
import math
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from PIL import Image
import pytest
from playwright.sync_api import expect
from pptx import Presentation
from wb import project as P
from wb.geometry import OutOfFrameError, require_band_crop

from test_app_ui import band_stage, browser_page, centre, client_point, drag, wait_for_revision
from test_quantification_api import group_of, post, quant_project  # noqa: F401 - fixture
from test_quantification_placement import assert_measurements, centers_of


CROP = dict(x0=1, x1=89, y0=2, y1=62)


def prepare(client, project):
    return post(client, 'update_display_geometry', project, panel_id='PANEL_K', reference_frame_id='F1',
                rotation_deg=0, rotation_center=[10, 11], crop_rect=CROP, target_width_px=88,
                lane_layout=dict(lane_count=3, centers_x=[26, 44, 64], status='confirmed'))


def footprint(page):
    points = page.locator('svg.canvas polygon.chosen').get_attribute('points')
    return np.array([[float(value) for value in pair.split(',')] for pair in points.split()])


def assert_same_box(before, after):
    np.testing.assert_allclose(after.mean(axis=0), before.mean(axis=0), atol=1e-7)
    np.testing.assert_allclose(np.linalg.norm(after - np.roll(after, 1, axis=0), axis=1),
                               np.linalg.norm(before - np.roll(before, 1, axis=0), axis=1), atol=1e-7)


def enable_synthetic_display(root):
    location = P.locate(root)
    stored = P.load_project(location)
    stored.sources[0] = type(stored.sources[0]).model_validate({**stored.sources[0].model_dump(),
        'display_mapping': dict(lower=0, upper=200, invert=False, saturation_value=65535)})
    P.save_project(stored, location, stored.project_revision)


def test_large_selection_rotates_past_all_four_image_edges(quant_project):
    root, client, _, pixels, raw = quant_project
    enable_synthetic_display(root)
    original_bytes = raw.read_bytes()
    project = client.get('/api/project').json()
    project = prepare(client, project)
    rev = project['project_revision']
    with browser_page(root) as (page, request, url):
        band_stage(page)
        page.get_by_role('button', name='全体', exact=True).click()
        before = footprint(page)
        rotate = page.get_by_role('slider', name='回転', exact=True)
        box = rotate.bounding_box()
        start = (box['x'] + box['width']/2, box['y'] + box['height']/2)
        # Drag near the image edge and across it in SVG coordinates. Using a
        # shorter radius keeps the mouse on screen while the handle goes out.
        cx, cy = before.mean(axis=0)
        end = client_point(page, cx + 47.5 / math.sqrt(2), cy - 47.5 / math.sqrt(2))
        page.mouse.move(*start)
        page.mouse.down()
        page.mouse.move(*end, steps=10)
        expect(page.get_by_test_id('angle')).to_have_text('45°')
        clipped = footprint(page)
        assert_same_box(before, clipped)
        assert all(x < 0 or x > 96 or y < 0 or y > 64 for x, y in clipped)
        assert request.get(f'{url}/api/project').json()['project_revision'] == rev
        page.mouse.up()
        wait_for_revision(page, root, rev + 1)
        np.testing.assert_allclose(footprint(page), clipped, atol=.02)

        page.get_by_role('button', name='角度を右へ回す', exact=True).click(modifiers=['Shift'])
        wait_for_revision(page, root, rev + 2)
        expect(page.get_by_test_id('angle')).to_have_text('45.1°')
        rotate.press('Shift+ArrowRight')
        wait_for_revision(page, root, rev + 3)
        expect(page.get_by_test_id('angle')).to_have_text('46.1°')
        page.get_by_role('button', name='角度を調整', exact=True).click()
        page.get_by_role('slider', name='セレクションの角度').press('ArrowLeft')
        wait_for_revision(page, root, rev + 4)
        expect(page.get_by_test_id('angle')).to_have_text('46°')
        adjusted = footprint(page)
        assert_same_box(before, adjusted)

        page.reload()
        band_stage(page)
        np.testing.assert_allclose(footprint(page), adjusted, atol=1e-7)
        figure = request.get(f'{url}/api/image/panel/PANEL_K/C1.png')
        assert figure.ok, figure.text() if not figure.ok else ''
        with Image.open(io.BytesIO(figure.body())) as img:
            assert img.size == (88, 60)
            assert all(img.getpixel(p) == (255, 255, 255) for p in ((0, 0), (87, 0), (87, 59), (0, 59)))
            assert img.getpixel((44, 30)) != (255, 255, 255)
        for kind in ('png', 'pptx'):
            exported = request.post(f'{url}/api/export', data=dict(kind=kind, expected_revision=rev + 4))
            assert exported.ok, exported.text() if not exported.ok else ''
            path = Path(exported.json()['path'])
            assert path.parent == P.output_dir(root) / 'exports'
            if kind == 'png':
                with Image.open(path) as img:
                    assert (np.asarray(img.convert('L')) == 128).any()
            else:
                images = [shape.image.blob for shape in Presentation(str(path)).slides[0].shapes if hasattr(shape, 'image')]
                assert figure.body() in images

        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_role('combobox', name='定量に使う露光').select_option('C2')
        page.get_by_role('button', name='定量を開始', exact=True).click(timeout=5000)
        calculate = page.get_by_role('button', name='計算', exact=True)
        expect(calculate).to_be_enabled()
        calculate.click()
        csv_link = page.get_by_test_id('quant-csv')
        expect(csv_link).to_be_visible()
        measured = request.get(f'{url}/api/project').json()
        group = group_of(measured)
        assert group['capture_id'] == 'C2'
        assert group['placement_method'] == 'band_selection', group['placement_note']
        assert group['roi_rotation_deg'] == pytest.approx(46, abs=.05)
        assert_measurements(pixels, group)
        assert raw.read_bytes() == original_bytes
        assert np.all(np.diff(centers_of(group)[:, 0]) > 0)
        body = request.get(f"{url}/{csv_link.get_attribute('href')}").body()
        rows = list(csv.reader(io.StringIO(body.decode('utf-8-sig'))))
        index = next(i for i, row in enumerate(rows) if 'net_signal' in row)
        exported = [dict(zip(rows[index], row)) for row in rows[index + 1:]]
        results = group['results']['rows']
        assert [int(row['area_px']) for row in exported] == [r['area_px'] for r in results]
        assert [float(row['net_signal']) if row['net_signal'] else None for row in exported] == [r['net_signal'] for r in results]
        with page.expect_download() as download:
            page.get_by_test_id('quant-excel').click()
        book = load_workbook(io.BytesIO(download.value.path().read_bytes()))
        sheet = book['TargetA (2s)']
        assert [row[3] for row in sheet.iter_rows(min_row=2, values_only=True)] == [r['raw_sum'] for r in results]
        assert [row[5] for row in sheet.iter_rows(min_row=2, values_only=True)] == [r['net_signal'] for r in results]

        band_stage(page)
        page.wait_for_function('document.querySelector(\'.row img[data-capture="C1"]\')?.naturalWidth > 0')
        page.get_by_role('button', name='角度を調整', exact=True).click()
        page.get_by_role('button', name='選択範囲を保って右に90度回転', exact=True).click()
        wait_for_revision(page, root, measured['project_revision'] + 1)
        np.testing.assert_allclose(footprint(page), np.roll(adjusted, 1, axis=0), atol=1e-7)


def test_rotating_after_moving_resizing_and_drawing_uses_the_new_center(quant_project):
    root, client, project, _, _ = quant_project
    project = post(client, 'update_display_geometry', project, panel_id='PANEL_K', reference_frame_id='F1',
                   rotation_deg=12, rotation_center=[50, 40], crop_rect=dict(x0=20, y0=18, x1=60, y1=42),
                   target_width_px=80, lane_layout=dict(lane_count=3, centers_x=[32, 44, 53]))
    rev = project['project_revision']
    with browser_page(root) as (page, _, _):
        band_stage(page)
        original = footprint(page)
        # Move the box in its already rotated lane direction by shifting both edges.
        for edge in ('右端', '左端'):
            page.get_by_role('slider', name=edge, exact=True).press('Shift+ArrowRight')
            rev += 1
            wait_for_revision(page, root, rev)
        moved = footprint(page)
        assert np.linalg.norm(moved.mean(axis=0) - original.mean(axis=0)) == pytest.approx(10)
        page.get_by_role('slider', name='上端', exact=True).press('ArrowUp')
        resized_project = wait_for_revision(page, root, rev + 1)
        resized = footprint(page)
        assert np.linalg.norm(resized[0] - resized[3]) == pytest.approx(25)
        page.get_by_role('button', name='角度を調整', exact=True).click()
        page.get_by_role('button', name='角度を0度に戻す', exact=True).click()
        after = wait_for_revision(page, root, rev + 2)
        assert_same_box(resized, footprint(page))
        old = resized_project.panels[0].display_geometry
        new = after.panels[0].display_geometry
        assert [x - new.crop_rect.x0 for x in new.lane_layout.centers_x] == pytest.approx(
            [x - old.crop_rect.x0 for x in old.lane_layout.centers_x])

        page.get_by_role('button', name='セレクションを追加', exact=True).click()
        drag(page, client_point(page, 8, 12), client_point(page, 70, 49), steps=6)
        redrawn = wait_for_revision(page, root, rev + 3)
        assert len(redrawn.panels) == 2
        new_box = footprint(page)
        np.testing.assert_allclose(new_box.mean(axis=0), [39, 30.5], atol=.1)
        page.get_by_role('button', name='角度を右へ回す', exact=True).click()
        wait_for_revision(page, root, rev + 4)
        assert_same_box(new_box, footprint(page))
        assert abs(footprint(page)[0, 1] - new_box[0, 1]) > .2


def test_resize_and_draw_after_rotation_allow_only_overlapping_selections(quant_project):
    root, client, _, pixels, raw = quant_project
    enable_synthetic_display(root)
    project = client.get('/api/project').json()
    raw_before = raw.read_bytes()
    project = post(client, 'set_lane_boundaries', prepare(client, project), panel_id='PANEL_K', boundaries=[0, .3, .7, 1])
    project = post(client, 'rotate_selection', project, panel_id='PANEL_K', degrees=45)
    rev = project['project_revision']
    with browser_page(root) as (page, request, url):
        band_stage(page)
        before = footprint(page)
        top = page.get_by_role('slider', name='上端', exact=True)
        drag(page, centre(top), client_point(page, *((before[0] + before[1])/2 - [5, 5])))
        resized = wait_for_revision(page, root, rev + 1)
        actual = footprint(page)
        np.testing.assert_allclose(actual[2:], before[2:], atol=.3)
        assert np.linalg.norm(actual[0] - actual[3]) > 66
        assert resized.panels[0].display_geometry.rotation_padding

        add = page.get_by_role('button', name='セレクションを追加', exact=True)
        add.click()
        page.mouse.move(*client_point(page, 45, -20))
        page.mouse.down()
        page.mouse.move(*client_point(page, 48, -8), steps=6)
        expect(page.locator('polygon.draft-box.invalid')).to_be_visible()
        page.mouse.up()
        expect(add).to_have_attribute('aria-pressed', 'true')
        assert request.get(f'{url}/api/project').json()['project_revision'] == rev + 1
        drag(page, client_point(page, 7, 8), client_point(page, 85, 51))
        saved = wait_for_revision(page, root, rev + 2)
        new_panel = saved.panels[-1]
        assert new_panel.panel_id != 'PANEL_K'
        assert new_panel.display_geometry.rotation_padding
        drawn = footprint(page)
        assert drawn[:, 1].min() < -8 and drawn[:, 1].max() > 67
        page.reload()
        band_stage(page)
        page.locator(f'.row[data-panel="{new_panel.panel_id}"]').click()
        np.testing.assert_allclose(footprint(page), drawn, atol=.01)

        image = request.get(f'{url}/api/image/panel/{new_panel.panel_id}/C1.png')
        assert image.ok, image.text() if not image.ok else ''
        with Image.open(io.BytesIO(image.body())) as rendered:
            assert (255, 255, 255) in [rendered.getpixel((0, y)) for y in (0, rendered.height - 1)]
            assert rendered.getpixel((rendered.width//2, rendered.height//2)) != (255, 255, 255)

        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.locator(f'[data-panel="{new_panel.panel_id}"]').click()
        page.get_by_role('button', name='定量を開始', exact=True).click()
        page.get_by_role('button', name='計算', exact=True).click()
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        group = group_of(request.get(f'{url}/api/project').json())
        assert group['placement_method'] == 'band_selection', group['placement_note']
        assert_measurements(pixels, group)
        assert raw.read_bytes() == raw_before


@pytest.mark.parametrize('crop', [dict(x0=-80, y0=-80, x1=-70, y1=-70), dict(CROP, y1=400)])
def test_rotated_crop_endpoints_reject_empty_or_oversized_selections(quant_project, crop):
    _, client, project, _, _ = quant_project
    project = post(client, 'rotate_selection', prepare(client, project), panel_id='PANEL_K', degrees=45)
    geometry = dict(reference_frame_id='F1', rotation_deg=45, rotation_center=[45, 32],
                    crop_rect=crop, target_width_px=88, lane_layout={})
    for operation, payload in [('save_panel_edit', {'display_geometry': geometry}),
                               ('add_panel_selection', {'crop_rect': crop})]:
        response = client.post(f'/api/{operation}', json=dict(panel_id='PANEL_K', **payload,
                               expected_revision=project['project_revision']))
        assert response.status_code == 422, response.text
        assert client.get('/api/project').json() == project


def test_manual_crop_edit_cannot_request_rotation_padding(quant_project):
    _, client, project, _, _ = quant_project
    project = prepare(client, project)
    geometry = dict(reference_frame_id='F1', rotation_deg=0, rotation_center=[45, 32],
                    crop_rect=dict(CROP, x0=-1), target_width_px=88, lane_layout={})
    for extra in ({}, {'rotation_padding': True}):
        response = client.post('/api/save_panel_edit', json=dict(panel_id='PANEL_K',
                               display_geometry=geometry | extra, expected_revision=project['project_revision']))
        assert response.status_code == 422, response.text
        assert client.get('/api/project').json() == project


def test_padding_does_not_accept_a_crop_without_any_image_area():
    # This quadrilateral has an overlapping bounding box, but lies to the
    # right of x+y=21. The image is on the other side of x+y=20.
    disjoint = [(16, 5), (5, 16), (7, 18), (18, 7)]
    with pytest.raises(OutOfFrameError):
        require_band_crop(disjoint, 10, 10, rotation_padding=True)


@pytest.mark.parametrize('degrees', [True, '30', 181, None])
def test_selection_rotation_rejects_invalid_angles(quant_project, degrees):
    _, client, project, _, _ = quant_project
    project = prepare(client, project)
    response = client.post('/api/rotate_selection', json=dict(panel_id='PANEL_K', degrees=degrees,
                           expected_revision=project['project_revision']))
    assert response.status_code == 422, response.text
    assert client.get('/api/project').json() == project
