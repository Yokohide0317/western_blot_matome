from playwright.sync_api import expect

from wb import project as P
from test_app_ui import browser_page
from test_quantification_api import LANES, compute, configure, quant_project, start  # noqa: F401
from test_quantification_ui import distinct_exposures  # noqa: F401


def plot_groups(client, project):
    ids = []
    for capture, lanes in [('C1', LANES), ('C2', [dict(LANES[0], x=66), LANES[1], dict(LANES[2], x=6)])]:
        project, group = start(client, project, capture_id=capture)
        gid = group['group_id']
        project = compute(client, configure(client, project, gid, lanes=lanes), gid)
        ids.append(gid)
    return project, ids


def plot(client, project, group_ids, lane_ids):
    response = client.post(f'/api/quantification_exposure_plot/{group_ids[0]}', json={
        'revision': project['project_revision'],
        'selections': [dict(group_id=gid, lane_id=lane) for gid, lane in zip(group_ids, lane_ids)],
    })
    assert response.status_code == 200, response.text
    return response.json()['points']


def test_plot_sorts_actual_seconds_and_only_plots_explicit_lanes(distinct_exposures):
    _, client, project = distinct_exposures
    project, ids = plot_groups(client, project)
    points = plot(client, project, ids[::-1], [3, 1])
    assert [(p['exposure_s'], p['value'], p['reason']) for p in points] == [(1, 60000, None), (2, 180000, None)]
    points = plot(client, project, ids, [None, 2])
    assert [(p['value'], p['reason']) for p in points] == [(None, '対応未指定'), (None, '飽和')]
    points = plot(client, project, ids, [999, 3])
    assert points[0]['value'] is None and points[0]['reason'] == 'レーンなし'
    assert client.get('/api/project').json() == project


def test_plot_reports_unknown_exposure_without_interpolating(distinct_exposures):
    root, client, _ = distinct_exposures
    location = P.locate(root)
    project = P.load_project(location)
    project.captures[1].exposure_s = None
    P.save_project(project, location, project.project_revision)
    project, ids = plot_groups(client, client.get('/api/project').json())
    point = plot(client, project, ids, [1, 3])[1]
    assert point['exposure_s'] is None and point['value'] is None and point['reason'] == '露光時間不明'


def test_browser_plots_known_exposures(distinct_exposures):
    root, client, project = distinct_exposures
    project, _ = plot_groups(client, project)
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_text('露光時間と強度のプロット', exact=True).click()
        panel = page.get_by_test_id('exposure-plot')
        panel.get_by_role('checkbox').nth(0).check()
        panel.get_by_role('checkbox').nth(1).check()
        first, second = [panel.get_by_role('combobox').nth(n) for n in range(2)]
        first.select_option('1')
        second.select_option('3')
        panel.get_by_role('button', name='プロットを表示').click()
        graph = panel.get_by_role('img', name='露光時間に対する背景補正後強度')
        expect(graph.locator('circle')).to_have_count(2)
        expect(panel.get_by_role('row').nth(2)).to_contain_text('180000')
        second.select_option('2')
        expect(graph).to_have_count(0)
        panel.get_by_role('button', name='プロットを表示').click()
        expect(graph.locator('circle')).to_have_count(1)
        expect(panel.get_by_role('row').nth(2)).to_contain_text('飽和')
    assert client.get('/api/project').json() == project
