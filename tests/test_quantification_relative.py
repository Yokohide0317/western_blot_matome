from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, compute, configure, quant_project, start  # noqa: F401


def prepare(client, project, lanes=LANES):
    project, group = start(client, project)
    gid = group['group_id']
    return compute(client, configure(client, project, gid, lanes=lanes), gid), gid


def relative(client, project, gid, lane):
    response = client.post(f'/api/quantification_relative/{gid}', json={
        'revision': project['project_revision'], 'reference_lane_id': lane,
    })
    assert response.status_code == 200, response.text
    return response.json()['rows']


def test_relative_uses_selected_lane_without_clamping(quant_project):
    _, client, project, _, _ = quant_project
    project, gid = prepare(client, project)
    csv = client.get(f'/api/quantification_csv/{gid}').content
    rows = relative(client, project, gid, 1)
    assert [(r['value'], r['percent'], r['reason']) for r in rows] == [
        (1, 100, None), (None, None, '対象: 飽和'), (-0.02, -2, None),
    ]
    assert relative(client, project, gid, 2)[0]['reason'] == '基準: 飽和'
    assert relative(client, project, gid, 99)[0]['reason'] == '基準: レーンなし'
    assert client.get('/api/project').json() == project
    assert client.get(f'/api/quantification_csv/{gid}').content == csv


def test_relative_invalid_reference_never_defaults_to_one(quant_project):
    _, client, project, _, _ = quant_project
    project, gid = prepare(client, project, [dict(LANES[0], excluded=True), LANES[1], dict(LANES[2], x=17)])
    assert relative(client, project, gid, 1)[2]['reason'] == '基準: 除外'
    row = relative(client, project, gid, 3)[2]
    assert row['value'] is None and row['percent'] is None and row['reason'] == 'ゼロ除算'


def test_browser_relative_lane(quant_project):
    root, client, project, _, _ = quant_project
    project, _ = prepare(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_text('基準レーンに対する相対値', exact=True).click()
        button = page.get_by_role('button', name='相対値を表示')
        expect(button).to_be_disabled()
        reference = page.get_by_label('基準レーン', exact=True)
        reference.select_option('1')
        button.click()
        table = page.get_by_test_id('relative-results')
        expect(table.locator('[data-lane="1"]')).to_contain_text('100.00%')
        expect(table.locator('[data-lane="3"]')).to_contain_text('-2.00%')
        reference.select_option('2')
        expect(table).to_have_count(0)
        button.click()
        expect(table.locator('[data-lane="1"]')).to_contain_text('基準: 飽和')
    assert client.get('/api/project').json() == project
