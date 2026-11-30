import re
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from src.generate_500kv_blockage_map import generate_blockage_map


class MapComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest('Playwright unavailable')
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception as exc:
            cls.playwright.stop()
            raise unittest.SkipTest(f'Chromium unavailable: {exc}')
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        topology, raw = root / 'topology.md', root / 'raw.xlsx'
        topology.write_text('## 2. 接线\n### 测试\n甲-乙、乙-丙、丙-丁\n## 3. 约定\n', encoding='utf-8')
        book = Workbook()
        sheet = book.active
        sheet.append(['节点名称', '数据项', *[f'{i//4:02}:{i%4*15:02}' for i in range(96)]])
        for name, values in [('甲', list(range(96))), ('乙', [200-i for i in range(96)]),
                             ('丙', [None if i == 5 else -i for i in range(96)]), ('丁', [None]*96)]:
            sheet.append([f'其他{name}站500kV', '电价(元/MWh)', *values])
        book.save(raw)
        book.close()
        cls.url = generate_blockage_map(topology, raw, root).html_path.as_uri()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.directory.cleanup()

    def setUp(self):
        self.page = self.browser.new_page(viewport={'width': 1440, 'height': 1000})
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.set_default_timeout(5000)
        self.page.goto(self.url)

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def node(self, name):
        self.page.locator(f'.node-group[data-node-name="{name}"]').press('Enter')

    def edge(self, name):
        self.page.get_by_role('button', name=re.compile('^' + re.escape(name) + '，')).press('Enter')

    def series(self):
        return self.page.locator('#priceChart path[data-series]').evaluate_all('(paths) => paths.map(p => p.dataset.series)')

    def test_mixed_selections_deduplicate_endpoints_and_toggle(self):
        self.page.locator('#toggleAnalysis').click()
        self.edge('甲-乙')
        self.edge('乙-丙')
        self.node('甲')
        self.assertEqual(self.series(), ['甲', '乙', '丙'])
        self.assertEqual(self.page.locator('#analysisSelection button').count(), 3)
        self.node('甲')
        self.assertEqual(self.series(), ['甲', '乙', '丙'])
        self.page.get_by_role('button', name='取消选择甲-乙', exact=True).click()
        self.assertEqual(self.series(), ['乙', '丙'])
        self.page.locator('#showRegionCurves').click()
        self.assertTrue(self.page.locator('#regionPriceChart').is_hidden())
        self.assertTrue(self.page.locator('#curveEmpty').is_visible())
        self.page.locator('#showTopology').click()
        self.assertEqual(self.series(), ['乙', '丙'])
        self.page.locator('#gapThreshold').fill('150')
        self.page.locator('#gapThreshold').press('Tab')
        self.assertEqual(self.series(), ['乙', '丙'])
        self.page.locator('#clearAnalysis').click()
        self.assertEqual(self.series(), [])
        self.node('丁')
        self.assertIn('缺少', self.page.locator('#priceChart').text_content())
        self.assertEqual(self.page.locator('#analysisLegend [data-node="丁"]').inner_text(), '暂无数据')
        self.page.locator('#clearAnalysis').click()
        self.assertTrue(self.page.locator('#clearAnalysis').is_disabled())

    def test_toggle_keeps_selection_then_restores_single_selection(self):
        self.node('甲')
        self.page.locator('#toggleAnalysis').click()
        self.assertEqual(self.series(), ['甲'])
        self.node('乙')
        self.assertEqual(self.series(), ['甲', '乙'])
        self.page.locator('#toggleAnalysis').click()
        self.assertTrue(self.page.locator('#selectionDetails').is_hidden())
        self.edge('乙-丙')
        self.assertEqual(self.series(), ['乙', '丙'])
        self.assertTrue(self.page.locator('#analysisControls').is_hidden())

    def test_missing_points_readout_and_threshold_changes(self):
        self.page.locator('#toggleAnalysis').click()
        self.node('丙')
        self.node('丁')
        self.assertEqual(self.series(), ['丙', '丁'])
        self.assertEqual(self.page.locator('#priceChart path[data-series="丙"]').get_attribute('d').count('M'), 2)
        from playwright.sync_api import expect
        self.page.locator('#topologyTime').fill('5')
        expect(self.page.locator('#analysisTooltipTime')).to_contain_text('01:15')
        expect(self.page.locator('#mapTimeContext')).to_have_text('时点 01:15')
        self.assertEqual(self.page.locator('#analysisLegend [data-node="丙"]').inner_text(), '暂无数据')
        self.page.locator('#topologyTime').fill('6')
        expect(self.page.locator('#analysisTooltipTime')).to_contain_text('01:30')
        self.assertEqual(self.page.locator('#analysisLegend [data-node="丙"]').inner_text(), '-6.00')
        self.page.locator('#gapThreshold').fill('150')
        self.page.locator('#gapThreshold').press('Tab')
        self.assertEqual(self.series(), ['丙', '丁'])
        self.assertEqual(self.page.locator('#analysisLegend [data-node="丁"]').inner_text(), '暂无数据')
        self.page.locator('#toggleAnalysis').click()
        self.page.locator('#sectionSearch').fill('无匹配的断面')
        expect(self.page.locator('#mapFilterCount')).to_have_text('筛选后 0 条')

    def test_analysis_layout_floats_chart_and_restores_sidebar(self):
        side = self.page.locator('.side')
        original_width = side.bounding_box()['width']
        self.page.locator('#toggleAnalysis').click()
        self.node('甲')
        self.assertTrue(side.is_hidden())
        self.assertGreater(self.page.locator('.map-pane').bounding_box()['width'], 1435)
        panel = self.page.locator('#selectionDetails')
        self.assertEqual(panel.evaluate('(el) => el.parentElement.tagName'), 'BODY')
        self.assertEqual(panel.evaluate('(el) => getComputedStyle(el).position'), 'fixed')
        alpha = panel.evaluate('(el) => Number(getComputedStyle(el).backgroundColor.match(/[\d.]+/g).at(-1))')
        self.assertAlmostEqual(alpha, 0.05, delta=0.001)
        chart = self.page.locator('#priceChart').bounding_box()
        self.assertAlmostEqual(chart['width'], 444, delta=1)
        self.assertAlmostEqual(chart['height'], 345.33, delta=1)
        panel.evaluate('(el) => Promise.allSettled(el.getAnimations().map(a => a.finished))')
        before = panel.bounding_box()
        handle = self.page.locator('#detailTitle').bounding_box()
        transform = self.page.locator('#mapViewport').get_attribute('transform')
        self.page.mouse.move(handle['x'] + 50, handle['y'] + 10)
        self.page.mouse.down()
        self.page.mouse.move(handle['x'] - 70, handle['y'] + 90, steps=5)
        self.page.mouse.up()
        after = panel.bounding_box()
        self.assertAlmostEqual(after['x'], before['x'] - 120, delta=2)
        self.assertEqual(self.page.locator('#mapViewport').get_attribute('transform'), transform)
        self.node('乙')
        self.node('丙')
        self.assertAlmostEqual(self.page.locator('#priceChart').bounding_box()['height'], chart['height'], delta=1)
        self.assertLess(panel.bounding_box()['height'], 520)
        self.assertTrue(self.page.locator('#analysisLegend').is_hidden())
        self.assertEqual(panel.locator('#analysisLegend').count(), 0)
        self.assertTrue(self.page.locator('#sourceText').is_hidden())
        self.assertAlmostEqual(panel.bounding_box()['x'], after['x'], delta=2)
        self.page.locator('#detailTitle').press('ArrowLeft')
        self.assertAlmostEqual(panel.bounding_box()['x'], after['x'] - 10, delta=2)
        self.page.locator('#showRegionCurves').click()
        self.assertTrue(panel.is_hidden())
        self.page.locator('#showTopology').click()
        self.assertTrue(panel.is_visible())
        self.assertEqual(self.page.locator('#focusMode').count(), 0)
        self.page.locator('#toggleAnalysis').click()
        self.assertTrue(side.is_visible())
        self.assertTrue(panel.evaluate('(el) => Boolean(el.closest(".side"))'))
        self.assertAlmostEqual(side.bounding_box()['width'], original_width, delta=1)

    def test_narrow_screen_and_chart_pointer_readout(self):
        self.page.set_viewport_size({'width': 390, 'height': 844})
        self.page.locator('#toggleAnalysis').click()
        self.node('甲')
        self.node('乙')
        panel = self.page.locator('#selectionDetails').bounding_box()
        toolbar = self.page.locator('.map-toolbar').bounding_box()
        self.assertGreaterEqual(panel['y'], toolbar['y'] + toolbar['height'])
        self.assertLessEqual(panel['y'] + panel['height'], 844)
        hit = self.page.locator('#priceChart .price-crosshair-hit')
        hit.scroll_into_view_if_needed()
        hit.hover(position={'x': 100, 'y': 50})
        self.assertRegex(self.page.locator('#analysisLegend [data-node="甲"]').inner_text(), r'^\d+\.00$')
        self.assertEqual(self.series(), ['甲', '乙'])
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 391)

    def test_timeline_colors_cover_start_and_distinguish_missing_prices(self):
        slider = self.page.locator('#topologyTime')
        gradient = slider.evaluate('(el) => el.style.getPropertyValue("--congestion-gradient")')
        self.assertIn('#e7f1f3 0%', gradient)
        self.assertIn('100%', gradient)
        self.assertIn('calc(9px + (100% - 18px)', gradient)
        self.assertIn('零触发', slider.get_attribute('title'))
        self.assertEqual(self.page.evaluate('timelineCongestion[0]'), 0)
        self.assertTrue(self.page.evaluate('CSS.supports("background-image", document.getElementById("topologyTime").style.getPropertyValue("--congestion-gradient"))'))
        # Real gaps must stay gray instead of being painted as zero congestion.
        self.page.evaluate('DATA.nodes.forEach(node => { node.prices[0] = null; }); refreshTimelineBand();')
        self.assertIsNone(self.page.evaluate('timelineCongestion[0]'))
        self.assertIsNone(self.page.evaluate('timelineCongestion[1]'))
        self.assertIn('#cbd5e1 0%', slider.evaluate('(el) => el.style.getPropertyValue("--congestion-gradient")'))
        self.assertIn('数据不足', slider.get_attribute('title'))

    def test_section_row_links_map_peak_and_signed_price_details(self):
        from playwright.sync_api import expect

        row = self.page.locator('#sectionList [data-edge="甲-乙"]')
        row.click()
        expect(row).to_have_attribute('aria-pressed', 'true')
        expect(self.page.locator('#timelineSummary')).to_have_text('00:15 · 1 条线路触发')
        expect(self.page.locator('#edgeEvidence')).to_contain_text('+198.00')
        expect(self.page.locator('#edgeTimeline button')).to_have_count(1)
        self.page.locator('#topologyTime').press('ArrowLeft')
        expect(self.page.locator('#edgeEvidence')).to_contain_text('起始时点')
        self.page.locator('#nextEvent').click()
        expect(self.page.locator('#edgeEvidence')).to_contain_text('00:15 · 触发')

    def test_heatmap_pins_curves_and_ranks_over_common_valid_times(self):
        from playwright.sync_api import expect

        self.page.goto(self.url + '#curves?nodes=甲|乙|丙')
        expect(self.page.locator('#curveHeatRows canvas')).to_have_count(3)
        self.page.get_by_role('button', name='固定 丙 曲线').click()
        expect(self.page.locator('#regionPriceChart path[data-series]')).to_have_count(1)
        expect(self.page.locator('#regionPriceChart path[data-series]')).to_have_attribute('data-series', '丙')
        self.page.locator('#curveCommonTimes').check()
        expect(self.page.locator('#curveRankCoverage')).to_contain_text('共同有效 95/96')
        expect(self.page.locator('#curveRankList [data-node="丙"]')).to_contain_text('有效 95/96 点')

    def test_comparison_readout_follows_pointer_vertically_and_hides_on_leave(self):
        from playwright.sync_api import expect
        self.page.locator('#toggleAnalysis').click()
        self.node('甲')
        self.node('乙')
        tooltip = self.page.locator('#analysisLegend')
        self.assertTrue(tooltip.is_hidden())
        hit = self.page.locator('#priceChart .price-crosshair-hit')
        hit.hover(position={'x': 80, 'y': 60})
        expect(tooltip).to_be_visible()
        index = int(self.page.locator('#topologyTime').input_value())
        self.assertEqual(tooltip.locator('[data-node="甲"]').inner_text(), f'{index:.2f}')
        self.assertEqual(tooltip.locator('[data-node="乙"]').inner_text(), f'{200-index:.2f}')
        rows = tooltip.locator('.analysis-legend-row').all()
        self.assertGreater(rows[1].bounding_box()['y'], rows[0].bounding_box()['y'])
        before = tooltip.bounding_box()
        hit.hover(position={'x': 140, 'y': 120})
        after = tooltip.bounding_box()
        self.assertGreater(abs(after['x'] - before['x']), 20)
        self.assertGreater(abs(after['y'] - before['y']), 20)
        self.assertLessEqual(after['x'] + after['width'], 1440)
        tooltip.evaluate('(el) => el.style.maxHeight = "60px"')
        self.page.mouse.wheel(0, 40)
        expect(tooltip).to_be_visible()
        self.page.wait_for_function('document.getElementById("analysisLegend").scrollTop > 0')
        self.page.mouse.move(0, 0)
        expect(tooltip).to_be_hidden()
        hit.hover()
        expect(tooltip).to_be_visible()
        self.page.locator('#showRegionCurves').click()
        expect(tooltip).to_be_hidden()

    def test_button_zoom_animates_and_drag_interrupts_without_drift(self):
        before = self.page.locator('#mapViewport').get_attribute('transform')
        self.page.locator('#zoomIn').evaluate('(el) => el.click()')
        self.assertTrue(self.page.evaluate('viewMotionFrame > 0'))
        self.page.wait_for_function('(before) => viewMotionFrame > 0 && document.getElementById("mapViewport").getAttribute("transform") !== before', arg=before)
        self.page.mouse.move(20, 300)
        self.page.mouse.down()
        self.assertEqual(self.page.evaluate('viewMotionFrame'), 0)
        stopped = self.page.locator('#mapViewport').get_attribute('transform')
        self.page.mouse.up()
        self.page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        self.assertEqual(self.page.locator('#mapViewport').get_attribute('transform'), stopped)
        self.page.locator('#zoomReset').click()
        self.page.wait_for_function('viewMotionFrame === 0')
        self.assertEqual(self.page.locator('#mapViewport').get_attribute('transform'), before)

    def test_curve_motion_only_affects_added_and_removed_series(self):
        self.page.locator('#toggleAnalysis').click()
        def select(name):
            return self.page.evaluate('''name => {
                selectNode(nodeByName.get(name), nodeGroups.get(name));
                return [...document.querySelectorAll('#priceChart path[data-series]')].map(path =>
                    [path.dataset.series, path.getAnimations().map(a => a.effect.getTiming().duration)]);
            }''', name)
        self.assertEqual(select('甲'), [['甲', [140]]])
        self.assertEqual(select('乙'), [['甲', []], ['乙', [140]]])
        self.assertEqual(select('乙'), [['甲', []]])
        self.assertEqual(self.page.locator('#priceChart [data-exiting-series]').count(), 1)
        select('乙')
        self.page.locator('#clearAnalysis').click()
        self.page.evaluate('() => Promise.allSettled(document.getAnimations().map(a => a.finished))')
        self.assertEqual(self.page.locator('[data-exiting-series]').count(), 0)
        self.assertEqual(self.series(), [])

    def test_reduced_motion_disables_transitions_and_snaps_active_zoom(self):
        self.page.emulate_media(reduced_motion='reduce')
        self.page.locator('#toggleAnalysis').click()
        self.node('甲')
        self.node('乙')
        self.page.locator('#zoomIn').click()
        self.assertEqual(self.page.evaluate('viewMotionFrame'), 0)
        self.assertEqual(self.page.evaluate('document.getAnimations().length'), 0)
        hit = self.page.locator('#priceChart .price-crosshair-hit')
        hit.hover()
        self.assertTrue(self.page.locator('#analysisLegend').is_visible())
        self.page.mouse.move(0, 0)
        self.assertTrue(self.page.locator('#analysisLegend').is_hidden())
        self.page.emulate_media(reduced_motion='no-preference')
        self.page.locator('#zoomIn').evaluate('(el) => el.click()')
        self.assertTrue(self.page.evaluate('viewMotionFrame > 0'))
        self.page.emulate_media(reduced_motion='reduce')
        self.page.wait_for_function('viewMotionFrame === 0')
        self.assertEqual(self.page.evaluate('document.getAnimations().length'), 0)

    def test_view_fades_and_tooltip_movement_does_not_restart_fade(self):
        durations = self.page.locator('#showRegionCurves').evaluate('''el => {
            el.click();
            return document.getElementById('regionCurveView').getAnimations().map(a => a.effect.getTiming().duration);
        }''')
        self.assertEqual(durations, [160])
        self.page.locator('#showTopology').click()
        self.page.locator('#toggleAnalysis').click()
        self.node('甲')
        hit = self.page.locator('#priceChart .price-crosshair-hit')
        hit.hover(position={'x': 70, 'y': 70})
        self.page.evaluate('window.tooltipMotionForTest = uiAnimations.get(document.getElementById("analysisLegend"))')
        hit.hover(position={'x': 100, 'y': 100})
        self.assertTrue(self.page.evaluate('uiAnimations.get(document.getElementById("analysisLegend")) === window.tooltipMotionForTest'))
        self.assertTrue(self.page.locator('#analysisLegend').is_visible())
