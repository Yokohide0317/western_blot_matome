from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, compute, configure, quant_project, start  # noqa: F401


def make_groups(client, project):
    project, target = start(client, project, capture_id='C1')
    project = configure(client, project, target['group_id'], lanes=LANES)
    project = compute(client, project, target['group_id'])
    project, control = start(client, project, capture_id='C2')
    project = configure(client, project, control['group_id'], lanes=[
        dict(LANES[0], x=66), LANES[1], dict(LANES[2], x=6),
    ])
    project = compute(client, project, control['group_id'])
    return project, target['group_id'], control['group_id']


def request_preview(client, project, target, control, pairs):
    response = client.post(f'/api/quantification_normalization/{target}', json={
        'revision': project['project_revision'], 'control_group_id': control, 'pairs': pairs,
    })
    assert response.status_code == 200, response.text
    return response.json()['rows']


def test_loading_control_uses_only_explicit_mapping(quant_project):
    _, client, project, _, _ = quant_project
    project, target, control = make_groups(client, project)
    csv = client.get(f'/api/quantification_csv/{target}').content
    rows = request_preview(client, project, target, control, {'1': 3, '2': 2})
    assert [(r['lane_id'], r['value'], r['reason']) for r in rows] == [
        (1, 1, None), (2, None, '対象: 飽和'), (3, None, '対応未指定'),
    ]
    missing = request_preview(client, project, target, control, {'1': 999})
    assert missing[0]['reason'] == 'コントロール: レーンなし'
    assert client.get('/api/project').json() == project
    assert client.get(f'/api/quantification_csv/{target}').content == csv


def test_loading_control_rejects_excluded_zero_and_stale(quant_project):
    _, client, project, _, source = quant_project
    project, target, control = make_groups(client, project)
    # Flat background at x=17 yields a zero control; another lane is excluded.
    project = configure(client, project, control, lanes=[
        dict(LANES[0], x=17), LANES[1], dict(LANES[2], excluded=True),
    ])
    project = compute(client, project, control)
    for lane, reason in [(1, 'ゼロ除算'), (2, 'コントロール: 飽和'), (3, 'コントロール: 除外')]:
        row = request_preview(client, project, target, control, {'1': lane})[0]
        assert row['value'] is None and row['reason'] == reason
    source.unlink()
    row = request_preview(client, project, target, control, {'1': 1})[0]
    assert row['value'] is None and '元画像' in row['reason']


def test_browser_loading_control(quant_project):
    root, client, project, _, _ = quant_project
    project, target, control = make_groups(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.locator(f'[data-group="{target}"]').click()
        page.get_by_text('ローディングコントロール補正', exact=True).click()
        page.get_by_label('コントロールの定量グループ').select_option(control)
        page.get_by_label('対象レーン 1 のコントロール').select_option('3')
        page.get_by_role('button', name='補正を表示').click()
        row = page.get_by_test_id('loading-control-results').locator('[data-lane="1"]')
        expect(row).to_contain_text('1.000')
        expect(page.get_by_test_id('loading-control-results')).to_contain_text('対応未指定')
        page.get_by_label('対象レーン 1 のコントロール').select_option('2')
        expect(row).to_have_count(0)
        page.get_by_role('button', name='補正を表示').click()
        expect(row).to_contain_text('コントロール: 飽和')
    assert client.get('/api/project').json() == project
