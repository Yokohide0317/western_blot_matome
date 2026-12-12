"""Saved edits undo/redo through the real UI, without intercepting text undo."""
from playwright.sync_api import expect

from wb import project as P
from test_app_ui import app_project, applied, band_stage, browser_page, wait_for_revision
from test_rendering import small_project
from test_quantification_api import quant_project, start, configure, compute, LANES, group_of
from test_quantification_placement import select


def test_header_history_buttons_reload_branch_and_shortcuts(app_project):
    root, project = applied(app_project)
    P.save_project(project, P.locate(root), project.project_revision, 'import_project')
    original = project.panels[0].label
    with browser_page(root) as (page, request, url):
        undo = page.get_by_role('button', name='元に戻す', exact=True)
        redo = page.get_by_role('button', name='やり直す', exact=True)
        expect(undo).to_be_disabled()
        expect(redo).to_be_disabled()
        page.get_by_role('tab', name='2. バンド選択').click()
        label = page.locator('.inline-label').first
        label.fill('First')
        label.press('Enter')
        expect(undo).to_be_enabled()
        undo.click()
        expect(label).to_have_value(original)
        expect(undo).to_be_disabled()
        expect(redo).to_be_enabled()
        page.reload()
        page.get_by_role('tab', name='2. バンド選択').click()
        expect(redo).to_be_enabled()
        redo.click()
        expect(label).to_have_value('First')
        expect(redo).to_be_disabled()
        page.locator('body').click(position={'x': 1, 'y': 1})
        page.keyboard.press('Control+z')
        expect(label).to_have_value(original)
        expect(redo).to_be_enabled()
        page.keyboard.press('Control+Shift+z')
        expect(label).to_have_value('First')
        expect(redo).to_be_disabled()
        # A text field's native undo must not consume project history.
        before = request.get(url + '/api/project').json()['project_revision']
        label.focus()
        page.keyboard.press('Control+z')
        assert request.get(url + '/api/project').json()['project_revision'] == before
        label.press('Escape')
        page.locator('body').click(position={'x': 1, 'y': 1})
        undo.click()
        expect(label).to_have_value(original)
        label.fill('Branch')
        label.press('Enter')
        expect(undo).to_be_enabled()
        expect(redo).to_be_disabled()


def test_quantification_drag_is_one_undo_step_and_redo_restores_it(quant_project):
    root, client, project, _, source = quant_project
    project, group = start(client, project)
    configure(client, project, group['group_id'], lanes=LANES)
    initial = P.load_project(P.locate(root))
    P.save_project(initial, P.locate(root), initial.project_revision, 'import_project')
    raw_before = source.read_bytes()
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        undo = page.get_by_role('button', name='元に戻す', exact=True)
        redo = page.get_by_role('button', name='やり直す', exact=True)
        expect(undo).to_be_disabled()
        roi = page.locator('g.roi.band[data-lane="1"]')
        rect = roi.locator('rect').first.bounding_box()
        x, y = rect['x'] + rect['width']/2, rect['y'] + rect['height']/2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + rect['width']/2, y, steps=5)
        expect(undo).to_be_disabled()
        page.mouse.up()
        expect(undo).to_be_enabled()
        moved = group_of(request.get(url + '/api/project').json())
        assert moved['lanes'][0]['x'] == LANES[0]['x'] + 5
        undo.click()
        expect(roi).to_have_attribute('data-x', str(LANES[0]['x']))
        expect(undo).to_be_disabled()
        expect(redo).to_be_enabled()
        redo.click()
        expect(roi).to_have_attribute('data-x', str(moved['lanes'][0]['x']))
        expect(redo).to_be_disabled()
        assert source.read_bytes() == raw_before


def test_mac_shortcuts_undo_and_redo_rotation_on_the_angle_slider(quant_project):
    root, _, _, _, _ = quant_project
    select(root)
    initial = P.load_project(P.locate(root))
    initial = P.save_project(initial, P.locate(root), initial.project_revision, 'import_project')
    rev = initial.project_revision
    with browser_page(root) as (page, _, _):
        band_stage(page)
        page.get_by_role('button', name='角度を調整', exact=True).click()
        slider = page.get_by_role('slider', name='セレクションの角度')
        slider.press('ArrowRight')
        changed = wait_for_revision(page, root, rev + 1)
        expect(page.get_by_test_id('angle')).to_have_text('0.1°')
        slider.press('Meta+z')
        restored = wait_for_revision(page, root, rev + 2)
        assert restored.transforms == initial.transforms
        assert restored.panels == initial.panels
        expect(page.get_by_test_id('angle')).to_have_text('0°')
        slider.press('Meta+Shift+z')
        redone = wait_for_revision(page, root, rev + 3)
        assert redone.transforms == changed.transforms
        assert redone.panels == changed.panels
        expect(page.get_by_test_id('angle')).to_have_text('0.1°')


def test_windows_shortcuts_restore_resize_and_reposition_with_results(quant_project):
    root, client, project, _, _ = quant_project
    project, group = start(client, project)
    project = configure(client, project, group['group_id'], lanes=LANES)
    original = group_of(compute(client, project, group['group_id']))
    select(root, crop={'x0': 6, 'y0': 36, 'x1': 84, 'y1': 46})
    initial = P.load_project(P.locate(root))
    initial = P.save_project(initial, P.locate(root), initial.project_revision, 'import_project')
    rev = initial.project_revision
    with browser_page(root) as (page, request, url):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        def saved_group(step):
            wait_for_revision(page, root, rev + step)
            return group_of(request.get(url + '/api/project').json())

        handle = page.locator('g.roi.band[data-lane="1"] [data-resize="1,0"]')
        handle.press('ArrowRight')
        resized = saved_group(1)
        assert resized['width_px'] == original['width_px'] + 2 and resized['results'] is None
        handle.press('Control+z')
        assert saved_group(2) == original
        expect(page.get_by_test_id('quant-csv')).to_be_visible()
        handle.press('Control+y')
        assert saved_group(3) == resized
        handle.press('Control+z')
        assert saved_group(4) == original

        page.get_by_text('計算設定', exact=True).click()
        place = page.get_by_role('button', name='バンド選択から枠を再配置', exact=True)
        page.once('dialog', lambda dialog: dialog.accept())
        place.click()
        placed = saved_group(5)
        assert placed['lanes'] != original['lanes'] and placed['results'] is None
        place.press('Control+z')
        assert saved_group(6) == original
        place.press('Control+y')
        assert saved_group(7) == placed
