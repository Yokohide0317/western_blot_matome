import io
import re

import pytest
from PIL import Image
from playwright.sync_api import expect

from test_app_ui import browser_page
from test_quantification_api import LANES, build_project, compute, configure, start, synthetic_pixels


@pytest.mark.parametrize(('polarity', 'boundary', 'neighbor'), [('high', 65000, 64999), ('low', 50, 51)])
def test_saturation_overlay_matches_raw_threshold_without_changing_results(tmp_path, polarity, boundary, neighbor):
    pixels = synthetic_pixels()
    pixels[48, 80:82] = [boundary, neighbor]
    root, client, project, _, _ = build_project(tmp_path, pixels)
    project, group = start(client, project)
    group_id = group['group_id']
    project = configure(client, project, group_id, lanes=LANES, signal_polarity=polarity,
                        saturation_value=boundary)
    project = compute(client, project, group_id)
    csv_before = client.get(f'/api/quantification_csv/{group_id}').content
    png = client.get(f'/api/quantification_source/{group_id}.png?saturation=true')
    assert png.status_code == 200
    with Image.open(io.BytesIO(png.content)) as mask:
        assert mask.getpixel((80, 48)) == (255, 0, 0, 255)
        assert mask.getpixel((81, 48)) == (0, 0, 0, 0)

    with browser_page(root) as (page, _, _):
        page.get_by_role('tab', name='3. 定量(Optional)').click()
        toggle = page.get_by_role('button', name='飽和画素を赤で表示')
        expect(toggle).to_have_attribute('aria-pressed', 'false')
        with page.expect_response(re.compile(r'quantification_source/.*saturation=true')) as overlay:
            toggle.click()
        assert overlay.value.ok
        overlay.value.finished()
        canvas = page.locator('.quant-canvas svg.canvas')
        point = canvas.evaluate('''svg => {
          const point = new DOMPoint(80.5, 48.5).matrixTransform(svg.getScreenCTM());
          const rect = svg.getBoundingClientRect();
          return [point.x - rect.x, point.y - rect.y, rect.width, rect.height];
        }''')

        def displayed_color():
            with Image.open(io.BytesIO(canvas.screenshot())).convert('RGB') as rendered:
                x, y, w, h = point
                return rendered.getpixel((round(x * rendered.width / w), round(y * rendered.height / h)))

        assert displayed_color() == (255, 0, 0)
        page.get_by_role('button', name='白黒反転').click()
        assert displayed_color() == (255, 0, 0)
        toggle.click()
        assert displayed_color() != (255, 0, 0)
        assert client.get('/api/project').json() == project
        assert client.get(f'/api/quantification_csv/{group_id}').content == csv_before
