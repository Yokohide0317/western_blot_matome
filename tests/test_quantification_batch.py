import pytest
from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, configure, quant_project, start
from test_quantification_ui import distinct_exposures


@pytest.fixture
def batch_source(distinct_exposures):
    root, client, initial = distinct_exposures
    initial, first = start(client, initial)
    lanes = [dict(lane, excluded=i == 1) for i, lane in enumerate(LANES)]
    initial = configure(client, initial, first['group_id'], lanes=lanes,
                        saturation_value=65000, source_confirmed=True)
    return root, client, initial, first['group_id'], lanes


def test_batch_calculates_separate_results_with_one_layout(batch_source):
    root, client, initial, group_id, lanes = batch_source
    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        page.get_by_text('複数露光を一括定量', exact=True).click()
        batch = page.get_by_role('button', name='選んだ露光を計算')
        expect(batch).to_be_disabled()
        page.get_by_role('checkbox', name='1s', exact=True).check()
        page.get_by_role('checkbox', name='2s', exact=True).check()
        batch.click()
        expect(page.get_by_text('2件の露光を計算しました')).to_be_visible()
        after = client.get('/api/project').json()
        assert after['project_revision'] == initial['project_revision'] + 1
        assert after['panels'] == initial['panels']
        first, second = after['quantification_groups']
        assert first['group_id'] == group_id and first['source_confirmed'] is True
        assert second['source_confirmed'] is False
        assert first['lanes'] == second['lanes'] == lanes
        assert first['results']['rows'][0]['net_signal'] == 60000
        assert second['results']['rows'][0]['net_signal'] == 180000
        assert second['results']['rows'][1]['status'] == 'excluded'
        page.locator(f"[data-group='{second['group_id']}']").click()
        expect(page.get_by_test_id('quant-csv')).to_be_visible()


@pytest.mark.parametrize('ids', [['C1', 'missing'], ['C1', 'C1'], ['C1'], 'C1'])
def test_batch_rejects_invalid_selection_without_saving(batch_source, ids):
    _, client, initial, group_id, _ = batch_source
    response = client.post('/api/compute_quantification_batch', json={
        'expected_revision': initial['project_revision'], 'group_id': group_id, 'capture_ids': ids,
    })
    assert response.status_code == 422
    assert client.get('/api/project').json() == initial


def test_batch_failure_on_later_exposure_does_not_save_earlier_result(batch_source):
    root, client, initial, group_id, _ = batch_source
    (root / 'synthetic-second.raw16.tif').unlink()
    response = client.post('/api/compute_quantification_batch', json={
        'expected_revision': initial['project_revision'], 'group_id': group_id, 'capture_ids': ['C1', 'C2'],
    })
    assert response.status_code == 422
    assert '2s' in response.json()['detail']
    assert client.get('/api/project').json() == initial
