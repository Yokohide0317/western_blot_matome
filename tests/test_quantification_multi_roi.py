from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, configure, group_of, quant_project, start


def test_multi_box_edit_saves_one_move_and_leaves_unselected_boxes(quant_project):
    root, client, initial, _, _ = quant_project
    initial, group = start(client, initial)
    group_id = group['group_id']
    displaced = [dict(lane, background_y=lane['background_y'] + 3 * i) for i, lane in enumerate(LANES)]
    initial = configure(client, initial, group_id, lanes=displaced)
    width = group_of(initial, group_id)['width_px']
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        first, second = [page.locator(f'g.roi[data-lane="{i}"][data-kind="background"]') for i in (1, 2)]
        first.click()
        second.click(modifiers=['Shift'])
        expect(first).to_have_attribute('aria-pressed', 'true')
        expect(second).to_have_attribute('aria-pressed', 'true')
        second.press('ArrowRight')
        exposure = page.get_by_role('combobox', name='定量に使う露光')
        expect(exposure).to_be_enabled()
        moved = client.get('/api/project').json()
        assert moved['project_revision'] == initial['project_revision'] + 1
        expected = [dict(lane, background_x=lane['background_x'] + (i < 2)) for i, lane in enumerate(displaced)]
        assert group_of(moved, group_id)['lanes'] == expected
        with page.expect_response(lambda r: r.url.endswith('/update_quantification') and r.ok):
            page.get_by_role('button', name='上端をそろえる').click()
        expect(exposure).to_be_enabled()
        for i in (0, 1):
            expected[i]['background_y'] = min(displaced[0]['background_y'], displaced[1]['background_y'])
        assert group_of(client.get('/api/project').json(), group_id)['lanes'] == expected
        handle = second.locator('[data-resize="1,0"]')
        with page.expect_response(lambda r: r.url.endswith('/update_quantification') and r.ok):
            handle.press('ArrowRight')
        resized = group_of(client.get('/api/project').json(), group_id)
        assert resized['width_px'] == width + 2
        assert [lane['x'] for lane in resized['lanes']] == [lane['x'] - 1 for lane in displaced]
        page.get_by_role('button', name='元に戻す', exact=True).click()
        expect(exposure).to_be_enabled()
        assert group_of(client.get('/api/project').json(), group_id)['lanes'] == expected
