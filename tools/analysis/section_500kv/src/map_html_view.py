"""Self-contained HTML presentation; no workbook, topology or filesystem access."""
from __future__ import annotations
import json

def render_map_html(data: dict[str, object], *, outline: str, SVG_W: int, SVG_H: int,
                    DIAGRAM_PADDING_X: int, DIAGRAM_PADDING_Y: int,
                    curve_css: str, curve_js: str, VIEW_HTML: str,
                    maintenance_css: str = '', maintenance_js: str = '') -> str:
    json_data = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    diagram_mode = data.get("metadata", {}).get("coordinate_mode") == "wiring-diagram"
    try:
        threshold_text = f"{float(data.get('metadata', {}).get('threshold', 80.0)):g}"
    except (TypeError, ValueError):
        threshold_text = "80"
    artifact_title = "广东电网 500kV 接线拓扑与电价分析" if diagram_mode else "广东省电网 500kV 节点断面地图"
    map_label = "广东500kV接线拓扑与节点电价图" if diagram_mode else "广东500kV节点断面地图"
    if diagram_mode:
        substrate = f"""
            <defs>
              <pattern id="schematicGrid" width="40" height="40" patternUnits="userSpaceOnUse">
                <path d="M 40 0 L 0 0 0 40" class="schematic-grid"></path>
              </pattern>
            </defs>
            <rect class="schematic-field" x="24" y="24" width="{SVG_W - 48}" height="{SVG_H - 48}" rx="28"></rect>
            <rect class="schematic-grid-field" x="24" y="24" width="{SVG_W - 48}" height="{SVG_H - 48}" rx="28"></rect>
        """
    else:
        substrate = f'<polygon class="province" points="{outline}"></polygon><polyline class="coast" points="{outline}"></polyline>'
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{artifact_title}</title>
  <style>
    :root {{
      color-scheme: light;
      --ink:#142b3a; --muted:#445e6e; --line:#cfdae0;
      --panel:#fff; --soft:#f2f6f7; --accent:#b82038; --blue:#14566a;
      --navy:#142b3a; --cyan:#14566a; --shadow:none;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Avenir Next", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
      color: var(--ink);
      background: var(--soft);
    }}
    .app {{
      min-height:100dvh;
      display: grid;
      grid-template-columns: minmax(0, 1fr) var(--side-width, 380px);
    }}
    .map-pane {{
      padding:0;
      min-width: 0;
      height:100dvh;
      display:flex;
      flex-direction:column;
      gap:0;
    }}
    .header-actions {{ display:flex; gap:8px; flex-wrap:wrap; justify-content:flex-end; }}
    .icon-button {{
      min-height:32px; font-size:12px; border: 1px solid var(--line); border-radius: 10px; padding: 0 12px;
      background: color-mix(in srgb, var(--panel) 86%, transparent); color: var(--ink); cursor: pointer;
      font-weight: 700; backdrop-filter: blur(14px); transition: .2s ease;
    }}
    .icon-button:hover {{ border-color: var(--cyan); color: var(--cyan); transform: translateY(-1px); }}
    .map-toolbar {{
      min-height: 48px;
      display: flex;
      align-items: center;
      justify-content:flex-end;
      gap:12px;
      padding: 8px 10px;
      flex-wrap:wrap;
      flex-shrink:0;
      border-bottom: 1px solid var(--line);
      background: color-mix(in srgb, var(--panel) 92%, transparent);
      backdrop-filter: blur(16px);
    }}
    .layer-toggles {{ display:flex; align-items:center; flex:1; gap:6px; flex-wrap:wrap; }}
    .node-search {{
      width: 190px; min-height: 32px; border:1px solid var(--line); border-radius:8px;
      padding:0 10px; color:var(--ink); background:var(--soft); outline:none; font-size:12px;
    }}
    .node-search:focus {{ border-color:var(--cyan); box-shadow:0 0 0 3px rgba(56,214,255,.10); }}
    .threshold-control {{
      display:flex; align-items:center; flex-wrap:wrap; gap:6px; min-width:0; margin-right:auto; padding:0 2px;
    }}
    .threshold-label {{ font-size:12px; font-weight:700; color:var(--muted); letter-spacing:.02em; white-space:nowrap; }}
    .threshold-input {{
      width:74px; min-height:32px; border:1px solid var(--line); border-radius:8px; padding:0 8px;
      background:var(--soft); color:var(--ink); font-size:13px; font-weight:700;
      font-variant-numeric:tabular-nums; outline:none;
    }}
    .threshold-input:focus {{ border-color:var(--cyan); box-shadow:0 0 0 3px rgba(56,214,255,.10); }}
    .threshold-unit {{ font-size:12px; color:var(--muted); white-space:nowrap; }}
    .threshold-reset {{
      min-height:28px; border:1px solid var(--line); border-radius:8px; padding:0 8px;
      background:transparent; color:var(--muted); font-size:12px; cursor:pointer;
    }}
    .threshold-reset:hover {{ border-color:var(--cyan); color:var(--cyan); }}
    .threshold-count {{ font-size:12px; font-weight:700; color:var(--accent); white-space:nowrap; }}
    .map-filter-context {{
      display:flex; align-items:center; gap:8px; font-size:12px; font-variant-numeric:tabular-nums;
      color:var(--muted); white-space:nowrap;
    }}
    .toggle {{
      border: 1px solid var(--line); background: var(--soft); color: var(--ink);
      border-radius: 8px; padding: 6px 9px; font-size: 12px; cursor: pointer;
    }}
    .toggle[aria-pressed="true"] {{ color: var(--cyan); border-color: color-mix(in srgb, var(--cyan) 58%, transparent); box-shadow:0 0 16px rgba(52,183,255,.12); }}
    .toggle[aria-pressed="false"] {{ color: var(--muted); background: var(--soft); }}
    .is-hidden {{ display: none; }}
    .map-shell {{
      background: var(--panel);
      overflow: hidden;
      position: relative;
      min-height: 0;
      flex:1;
      display:flex;
      flex-direction:column;
      box-shadow: var(--shadow);
    }}
    .zoom-controls {{ display:flex; align-items:center; gap:6px; flex-shrink:0; }}
    .zoom-controls button {{
      width: 34px;
      height: 34px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: var(--soft);
      color: var(--ink);
      font-size: 18px;
      font-weight: 700;
      cursor: pointer;
      line-height: 1;
    }}
    .zoom-controls .toggle {{ width:auto; white-space:nowrap; padding:6px 9px; font-size:12px; font-weight:400; }}
    .zoom-controls button:hover {{
      background: color-mix(in srgb, var(--blue) 18%, var(--soft));
    }}
    :is(.map-toolbar, .side) :is(button, input, select):focus-visible {{
      outline:2px solid var(--blue);
      outline-offset:2px;
    }}
    .section-list .section-item:focus-visible {{ outline-offset:-2px; }}
    svg {{
      display: block;
      width: 100%;
      height: calc(100vh - 139px);
      min-height: 590px;
      background: #081523;
    }}
    #map {{
      height:0;
      flex:1 1 0;
      min-height:0;
      max-height:none;
      cursor: default;
      touch-action: none;
      overscroll-behavior: contain;
    }}
    #map.is-panning {{ cursor: grabbing; }}
    .province {{
      fill: #10283a;
      stroke: #2b7591;
      stroke-width: 1.4;
    }}
    .coast {{
      fill: none;
      stroke: #27566f;
      stroke-width: 1;
      stroke-dasharray: 4 7;
    }}
    .schematic-field {{ fill:#091a2a; stroke:#1b4a66; stroke-width:1.2; }}
    .schematic-grid-field {{ fill:url(#schematicGrid); opacity:.58; pointer-events:none; }}
    .schematic-grid {{ fill:none; stroke:#16425b; stroke-width:.7; opacity:.32; }}
    .region-area {{
      fill-opacity: .045;
      stroke-width: 1.3;
      stroke-dasharray: 7 6;
      pointer-events: none;
    }}
    .region-label {{
      font-size: 11px;
      font-weight: 800;
      fill: #9fb6ca;
      opacity: .72;
      text-anchor: middle;
      paint-order: stroke;
      stroke: #081523;
      stroke-width: 4px;
      pointer-events: none;
    }}
    .edge {{
      stroke: #4a7188;
      stroke-width: 1.15;
      opacity: 0.32;
      pointer-events: stroke;
      stroke-dasharray: none;
      transition: opacity .16s ease, stroke-width .16s ease, stroke .16s ease;
    }}
    .edge-hit {{
      fill: none;
      stroke: transparent;
      stroke-width: 18;
      pointer-events: stroke;
      cursor: pointer;
      vector-effect: non-scaling-stroke;
    }}
    .edge-hit:focus {{ outline: none; }}
    .edge-hit:focus-visible + .edge {{
      opacity: 1;
      stroke: #38a7d1 !important;
      stroke-width: 3.2 !important;
      filter: drop-shadow(0 0 4px rgba(56,214,255,.55));
    }}
    .edge-hit.section-hit:focus-visible + .edge.section {{
      stroke: #8b0000 !important;
      stroke-width: 10 !important;
    }}
    .edge:not(.section).hover, .edge:not(.section).active {{
      opacity: 1;
      stroke: #38a7d1 !important;
      stroke-width: 3.2 !important;
    }}
    .edge.section {{
      opacity: 1;
      cursor: pointer;
      stroke-linecap: round;
      stroke-dasharray: none;
      filter: drop-shadow(0 1px 2px rgba(120, 0, 0, .30));
    }}
    .edge.section:hover, .edge.section.active {{
      stroke: #8b0000 !important;
      stroke-width: 10 !important;
    }}
    .edge.section:focus {{
      outline: none;
    }}
    .edge.section:focus-visible {{
      stroke: #8b0000 !important;
      stroke-width: 10 !important;
    }}
    .edge.connected {{
      opacity: .95;
      stroke: #38d6ff !important;
      stroke-width: 3.2 !important;
      stroke-dasharray: none;
      filter: drop-shadow(0 0 4px rgba(56,214,255,.55));
    }}
    .edge.section.connected {{ stroke: var(--accent) !important; }}
    .edge.context-dimmed {{ opacity: .055; }}
    .flow-arrow {{ cursor: pointer; outline: none; }}
    .flow-arrow-hit {{
      stroke: transparent;
      stroke-width: 20;
      pointer-events: stroke;
    }}
    .flow-arrow-line {{ stroke:#087ca7; stroke-width:1.3; opacity:.3; pointer-events:none; vector-effect:non-scaling-stroke; }}
    .flow-packet {{ color:#0069d8; pointer-events:none; }}
    .flow-packet path {{ fill:none; stroke:currentColor; stroke-width:2.25; stroke-linecap:round; stroke-linejoin:round; vector-effect:non-scaling-stroke; }}
    .flow-packet .flow-tail {{ opacity:.42; stroke-width:1.8; }}
    .flow-arrow:hover .flow-packet,.flow-arrow:focus-visible .flow-packet {{ color:#ed6600; }}
    .flow-arrow.context-dimmed {{ opacity:.14; }}
    @media (prefers-reduced-motion:reduce) {{ .flow-packet {{ opacity:1!important; }} }}
    .flow-arrow.section-flow .flow-packet {{ color:#d92335; }}
    .flow-arrow.section-flow .flow-arrow-line {{ stroke:#d92335; }}
    .node {{
      fill: #b9eaff;
      stroke: #62b7d9;
      stroke-width: 0.9;
      opacity: .72;
      transition: .16s ease;
    }}
    .node-group {{ cursor:pointer; outline:none; }}
    .node-hit {{ fill:transparent; stroke:none; pointer-events:all; }}
    .node-group:hover .node, .node-group:focus-visible .node, .node-group.active .node {{
      opacity:1; stroke:var(--cyan)!important; stroke-width:3.2; filter:drop-shadow(0 0 8px rgba(56,214,255,.85));
    }}
    .node-group.neighbor .node {{ opacity:1; stroke:#7fe4ff!important; stroke-width:2.1; }}
    .node-group.context-dimmed {{ opacity:.24; }}
    .node-group.search-dimmed {{ opacity:.10; }}
    .node-group.search-match {{ opacity:1!important; }}
    body[data-theme="light"] .node-group.search-match .node {{ opacity:1; fill:#116149!important; stroke:#064e3b!important; stroke-width:3.2; }}
    #nodeLabels .label.search-match {{ fill:#064e3b!important; opacity:1!important; font-weight:800; }}
    .node.blocked {{
      fill: #ffe5e8;
      stroke: #ff3158;
      stroke-width: 2.8;
      opacity: 1;
      filter: drop-shadow(0 1px 3px rgba(120,0,0,.35));
    }}
    .node.missing {{
      fill: #f7f7f7;
      stroke: #a8b0b8;
      stroke-dasharray: 2 2;
    }}
    .label {{
      font-size: 10px;
      font-weight: 600;
      fill: #596b7d;
      paint-order: stroke;
      stroke: #081523;
      stroke-width: 3px;
      pointer-events: all;
      cursor: pointer;
      vector-effect: non-scaling-stroke;
    }}
    .label-leader {{
      fill: none;
      stroke: #7890a3;
      stroke-width: .8;
      stroke-linecap: round;
      opacity: .58;
      pointer-events: none;
      vector-effect: non-scaling-stroke;
    }}
    .label-leader.is-idle {{ display:none; }}
    .blocked-label {{
      font-size: 13px;
      font-weight: 800;
      fill: #7f0010;
      stroke-width: 4px;
    }}
    body[data-theme="light"] svg {{ background:#edf3f5; }}
    body[data-theme="light"] .province {{ fill:#e1ebee; stroke:#9db2bc; }}
    body[data-theme="light"] .coast {{ stroke:#839ca8; }}
    body[data-theme="light"] .schematic-field {{ fill:#fbfdff; stroke:#9db2bc; }}
    body[data-theme="light"] .schematic-grid {{ stroke:#bfced4; opacity:.58; }}
    body[data-theme="light"] .schematic-grid-field {{ opacity:.72; }}
    body[data-theme="light"] .edge {{ stroke:#526b7f; opacity:.58; }}
    body[data-theme="light"] .edge.connected {{ stroke:#006f9f!important; opacity:1; filter:drop-shadow(0 0 3px rgba(0,111,159,.28)); }}
    body[data-theme="light"] .edge.context-dimmed {{ opacity:.10; }}
    body[data-theme="light"] .node {{ fill:#1478a8; stroke:#075985; stroke-width:1.2; opacity:.96; }}
    body[data-theme="light"] .node-group.neighbor .node {{ stroke:#005f8a!important; stroke-width:2.4; }}
    body[data-theme="light"] .node.missing {{ fill:#fff; stroke:#6f7f8d; stroke-width:1.4; }}
    body[data-theme="light"] .label {{ fill:#243b4d; stroke:#fbfdff; stroke-width:5px; }}
    body[data-theme="light"] .label-leader {{ stroke:#6f8799; opacity:.72; }}
    body[data-theme="light"] .blocked-label {{ fill:#991b1b; stroke:#fff7f7; }}
    .topology-timeline {{ flex-shrink:0; padding:6px 8px; border-top:1px solid var(--line); background:var(--panel); }}
    .timeline-heading {{ display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; padding:0 14px; }}
    .timeline-heading p {{ margin:0; color:var(--muted); font-variant-numeric:tabular-nums; }}
    .timeline-actions {{ display:flex; flex-wrap:wrap; gap:6px; }}
    .timeline-actions button, .side-toggle {{
      border:1px solid var(--line); border-radius:6px; background:var(--panel);
      color:var(--blue); padding:4px 8px; min-height:28px; cursor:pointer;
    }}
    .timeline-actions button:focus-visible, .edge-timeline button:focus-visible, .side-toggle:focus-visible {{ outline:2px solid var(--blue); outline-offset:2px; }}
    .timeline-actions button:disabled {{ opacity:.48; cursor:default; }}
    .edge-timeline {{ display:flex; gap:6px; margin:0 14px 4px; height:6px; position:relative; background:var(--soft); border-radius:3px; }}
    .edge-timeline button {{ position:absolute; top:0; height:100%; padding:0; border:0; background:#bf591e; border-radius:2px; cursor:pointer; }}
    .edge-timeline button[aria-current=true] {{ background:#204c76; }}
    .topology-time-controls {{ display:flex; align-items:flex-start; gap:6px; }}
    .topology-timeline .time-slider {{ height:22px; }}
    .topology-timeline .time-slider-track {{ --time-row-top:22px; --time-label-size:12px; min-height:38px; }}
    #topologyTime:focus-visible {{ outline:2px solid var(--blue); outline-offset:3px; border-radius:4px; }}
    .side {{
      background: var(--panel);
      border-left: 1px solid var(--line);
      padding:16px;
      overflow:auto;
      width:var(--side-width, 380px);
      height:100dvh;
      max-height:100dvh;
      display:flex;
      flex-direction:column;
      position:fixed;
      top:0;
      right:0;
    }}
    .side-content {{ display:flex; flex:1; flex-direction:column; min-height:0; }}
    .side-content > * {{ flex-shrink:0; }}
    .side-toggle {{ display:none; }}
    .item-context {{ display:flex; gap:4px 9px; flex-wrap:wrap; margin-top:4px; color:var(--muted); font-size:12px; }}
    .edge-evidence {{ display:grid; gap:7px; margin:9px 0 0; }}
    .edge-evidence p {{ margin:0; overflow-wrap:anywhere; }}
    .edge-evidence .edge-metrics {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; }}
    .edge-metrics div {{ padding:6px; background:var(--soft); border-radius:6px; overflow-wrap:anywhere; }}
    .edge-metrics strong {{ display:block; font-variant-numeric:tabular-nums; }}
    .edge-evidence .edge-caption {{ color:var(--muted); font-size:12px; }}
    .side #priceChart {{ max-height:200px; }}
    .side .detail-divider {{ margin:10px 0; }}
    .side-header {{
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      margin-bottom: 12px;
    }}
    .side-label {{ margin:0; color:var(--ink); }}
    .search {{
      width: 100%; height: 42px; border: 1px solid var(--line); border-radius: 10px;
      padding: 0 12px; color: var(--ink); background: var(--soft); outline: none;
    }}
    .search:focus {{ border-color: #88ace8; box-shadow: 0 0 0 3px rgba(31,99,211,.11); }}
    .section-controls {{ display:flex; align-items:center; gap:8px; }}
    #sectionSearch {{ margin-bottom:10px; }}
    .sort-select {{ border: 0; color: var(--blue); background: transparent; font-size: 12px; }}
    .section-list {{ display:grid; align-content:start; flex:1; min-height:100px; max-height:none; overflow:auto; border-block-start:1px solid var(--line); }}
    .section-item {{
      width: 100%; text-align: left; border:0; border-block-end:1px solid var(--line); background:var(--panel);
      padding: 10px 11px; cursor: pointer; color: var(--ink);
    }}
    .section-item:hover {{ background:var(--soft); }}
    .section-item.active {{ background:color-mix(in srgb, var(--accent) 7%, var(--panel)); box-shadow:inset 3px 0 var(--accent); }}
    .item-top {{ display: flex; justify-content: space-between; gap: 10px; font-size: 13px; font-weight: 750; }}
    .item-gap {{ color: var(--accent); white-space: nowrap; }}
    .detail-divider {{ border: 0; border-top: 1px solid var(--line); margin: 18px 0; }}
    .panel-title {{
      font-size: 19px;
      font-weight: 700;
      margin: 0 0 6px;
    }}
    .chart-wrap {{
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 10px;
      margin-top: 12px;
    }}
    .chart-title {{
      font-size: 13px;
      font-weight: 700;
      color: var(--ink);
      margin: 0 0 6px;
    }}
    #priceChart {{
      width: 100%;
      height:auto;
      min-height:0;
      max-height:none;
      aspect-ratio:360 / 280;
      touch-action:pan-y;
    }}
    .analysis-mode .app {{ grid-template-columns:1fr; }}
    .analysis-mode .side {{ display:none; }}
    .analysis-mode .map-pane {{ height:100dvh; }}
    .analysis-mode .map-shell {{ flex:1; min-height:0; }}
    .analysis-mode #map {{ flex:1; height:100%; min-height:0; max-height:none; aspect-ratio:auto; }}
    .analysis-mode #selectionDetails {{
      position:fixed; z-index:40; width:min(480px, calc(100vw - 24px));
      max-height:calc(100dvh - 112px); overflow:auto; padding:12px;
      border:1px solid rgba(100,130,160,.3); border-radius:12px;
      background:rgba(255,255,255,.05); backdrop-filter:blur(3px);
      box-shadow:0 8px 32px rgba(30,50,70,.12);
    }}
    .analysis-mode #selectionDetails.analysis-float-hidden {{ display:none; }}
    .analysis-mode #detailTitle {{ cursor:grab; touch-action:none; user-select:none; font-size:14px; padding:2px 96px 2px 0; margin:0; }}
    .analysis-mode #detailTitle::before {{ content:'⠿'; color:var(--muted); margin-right:8px; }}
    .analysis-mode #detailTitle:active {{ cursor:grabbing; }}
    .analysis-mode #detailTitle:focus-visible {{ outline:2px solid var(--blue); outline-offset:2px; }}
    .analysis-mode .chart-wrap, .analysis-mode #priceChart {{ background:transparent; }}
    .analysis-mode .chart-wrap {{ padding:4px; margin-top:8px; }}
    .analysis-mode #clearAnalysis {{ position:absolute; right:12px; top:10px; min-height:24px; padding:2px 7px; font-size:12px; }}
    .analysis-mode .analysis-selection {{ max-height:52px; gap:4px; margin-top:6px; }}
    .analysis-mode .analysis-selection button {{ min-height:24px; padding:2px 6px; font-size:12px; }}
    .analysis-mode #sourceText {{ display:none; }}
    .analysis-mode .side-header, .analysis-mode #sectionSearch,
    .analysis-mode #sectionList, .analysis-mode .detail-divider {{ display:none; }}
    .analysis-selection {{ display:flex; flex-wrap:wrap; gap:6px; max-height:120px; overflow:auto; margin-top:8px; }}
    .analysis-selection button, #clearAnalysis {{ min-height:32px; font-size:12px; padding:5px 8px; border:1px solid var(--line); border-radius:6px; background:var(--soft); color:var(--ink); cursor:pointer; }}
    .analysis-legend {{
      position:fixed; z-index:100; min-width:180px; max-width:min(340px, calc(100vw - 24px));
      max-height:calc(100dvh - 24px); overflow:auto; margin:0; padding:8px 10px;
      background:rgba(255,255,255,.92); border:1px solid var(--line); border-radius:8px;
      box-shadow:0 4px 16px rgba(30,50,70,.12); font-size:12px; pointer-events:none;
    }}
    #analysisTooltipTime {{ font-weight:700; margin-bottom:4px; color:var(--muted); }}
    .analysis-legend-row {{ display:flex; align-items:center; gap:6px; padding:5px 0; }}
    .analysis-legend-row i {{ width:18px; border-top:3px solid; flex-shrink:0; }}
    .analysis-legend-row span {{ flex:1; overflow-wrap:anywhere; }}
    .analysis-legend-row b {{ font-variant-numeric:tabular-nums; white-space:nowrap; }}
    .price-crosshair-hit {{ cursor: crosshair; }}
    .source:empty {{ display:none; }}
    .source {{
      margin-top: 16px;
      font-size: 12px;
      color: var(--muted);
      line-height: 1.55;
      overflow-wrap: anywhere;
    }}
    .pill {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      background: #fee3e2;
      color: #9b1117;
      font-size: 12px;
      font-weight: 600;
      margin-left: 6px;
    }}
    .pulse {{ animation:pulse 1.5s ease-in-out infinite; }}
    @keyframes pulse {{ 50% {{ filter:drop-shadow(0 0 9px var(--accent)); }} }}
    @media (prefers-reduced-motion: reduce) {{ *,*::before,*::after {{ animation:none!important; transition:none!important; }} }}
    .empty-list {{ padding: 22px 8px; color: var(--muted); font-size: 13px; text-align: center; }}
    @media (max-width: 920px) {{
      .app {{ grid-template-columns: 1fr; }}
      .map-pane {{ height:auto; }}
      .side {{ border-left: 0; border-top: 1px solid var(--line); max-height:none; position:static; width:auto; height:auto; display:block; }}
      svg {{ height: 62vh; min-height: 480px; }}
      #map {{ flex:none; height:auto; aspect-ratio:1500 / 1020; min-height:0; max-height:none; }}
      .map-shell {{ flex:none; min-height:0; }}
      .section-list {{ max-height:280px; }}
      .side-toggle {{ display:block; width:100%; text-align:left; }}
      .side-content {{ margin-top:10px; }}
      .side-toggle[aria-expanded=false] + .side-content {{ display:none; }}
    }}
    @media (max-width: 560px) {{
      .header-actions {{ display:contents; }}
      .map-toolbar {{ display:flex; gap:6px; }}
      .layer-toggles {{ display:contents; }}
      .zoom-controls {{ flex-wrap:wrap; max-width:100%; }}
      .zoom-controls button {{ width:44px; height:44px; }}
      .map-toolbar :is(.threshold-input, .threshold-reset, .node-search) {{ min-height:44px; }}
      .node-search {{ flex-basis:100%; width:100%; min-width:0; }}
      .side-header {{ flex-wrap:wrap; }}
      .sort-select {{ min-height:44px; }}
      svg {{ height:78vw; min-height:300px; max-height:390px; }}
    }}
  </style>
  <style>{curve_css}</style>
  <style>{maintenance_css}</style>
  <style>
    @page {{ size: A4 landscape; margin: 12mm; }}
    @media print {{
      body {{ background: #fff; }}
      .app {{ display: block; min-height: 0; }}
      .analysis-views {{ background: #fff; color: var(--ink); }}
      .app, .region-price {{ opacity: 1 !important; }}
      .map-pane, .analysis-mode .map-pane {{ height: auto; }}
      .map-shell {{ display: block; }}
      #map {{ display: block; width: 100%; height: 138mm; min-height: 0; break-inside: avoid; }}
      #map[hidden], .side[hidden] {{ display: none !important; }}
      .map-toolbar, .analysis-switch, .timeline-actions, .topology-time-controls,
      .side-toggle, #sectionSearch, #sectionSort, .curve-controls, .curve-picker,
      #curveHeatTime, #curveClearPins, #curveRankReverse, .curve-common-times,
      #clearAnalysis, .analysis-selection button {{ display: none !important; }}
      .side, .analysis-mode .side {{ position: static; display: block; max-height: none; height: auto; border: 0; }}
      .side-content, .side-toggle[aria-expanded=false] + .side-content {{ display: block; }}
      .section-list, .analysis-mode #selectionDetails {{ position: static; width: auto; max-height: none; overflow: visible; }}
      .chart-wrap, .threshold-hit-chart, .region-price svg, .section-list > * {{ break-inside: avoid; }}
      .region-price, .curve-layout, .curve-main, .curve-content {{
        display: block; height: auto; min-height: 0; max-height: none; overflow: visible;
      }}
      *, *::before, *::after {{ animation: none !important; transition: none !important; }}
    }}
  </style>
</head>
<body data-theme="light">
  <div class="app">
    <main class="map-pane">
      <div class="map-shell">
  <nav class="analysis-views" aria-label="分析视图">
    <h1 class="analysis-title">广东电网 500kV 断面分析</h1>
    <div class="analysis-switch" role="group" aria-label="分析视图切换">
      <button type="button" class="view-button" id="showTopology" aria-pressed="true">潮流分析</button>
      <button type="button" class="view-button" id="showRegionCurves" aria-pressed="false">区域电价分析</button>
    </div>
  </nav>

        <div class="map-toolbar">
        <div class="threshold-control" role="group" aria-label="价差阈值">
          <label class="threshold-label" for="gapThreshold" title="相邻节点电价一涨一跌、且两端价差严格大于该值的时点全天累计满 4 个才记为断面">价差阈值</label>
          <input class="threshold-input" id="gapThreshold" type="number" min="0" step="5" inputmode="decimal" value="{threshold_text}" aria-describedby="gapThresholdHint">
          <span class="threshold-unit" id="gapThresholdHint">元/MWh</span>
          <button class="threshold-reset" id="gapThresholdReset" type="button" title="恢复生成时的默认阈值">重置</button>
          <span class="threshold-count" id="thresholdCount" role="status" aria-live="polite">0 条断面</span>
        </div>
        <div class="map-filter-context">
          <span id="mapTimeContext">时点 00:00</span>
          <span id="mapFilterCount" hidden></span>
        </div>
        <div class="zoom-controls" role="group" aria-label="地图操作">
          <button class="toggle" id="toggleAnalysis" type="button" aria-pressed="false" aria-controls="analysisControls">分析模式</button>
          <button class="toggle" id="toggleFlow" type="button" aria-pressed="true">潮流查看</button>
          <button id="zoomIn" type="button" aria-label="放大地图" title="放大地图">+</button>
          <button id="zoomOut" type="button" aria-label="缩小地图" title="缩小地图">−</button>
          <button id="zoomReset" type="button" aria-label="重置地图缩放" title="重置地图缩放">⌂</button>
        </div>
        <input class="node-search" id="nodeSearch" type="search" placeholder="搜索节点" aria-label="搜索节点" title="回车或移开焦点定位">
        </div>
        <svg id="map" viewBox="0 0 {SVG_W} {SVG_H}" role="group" aria-label="{map_label}">
          <g id="mapBackground" aria-hidden="true">{substrate if diagram_mode else ''}</g>
          <g id="mapViewport">
            {'' if diagram_mode else substrate}
            <g id="regions" aria-hidden="true"></g>
            <g id="edges"></g>
            <g id="flowArrows"></g>
            <g id="labelLeaders" aria-hidden="true"></g>
            <g id="nodes"></g>
            <g id="nodeLabels" aria-hidden="true"></g>
          </g>
        </svg>

        <section class="topology-timeline" aria-label="24小时价差触发时间轴">
          <div class="timeline-heading">
            <p id="timelineSummary"></p>
            <div class="timeline-actions">
              <button id="timelinePeak" type="button">跳到触发高峰</button>
              <button id="previousEvent" type="button" disabled>上一段</button>
              <button id="nextEvent" type="button" disabled>下一段</button>
            </div>
          </div>
          <div class="topology-time-controls">
            <div class="topology-time-track time-slider-track"><input id="topologyTime" type="range" min="0" max="95" step="1" value="0" aria-label="价差复盘时点，每格15分钟" class="time-slider">
              <output class="time-slider-readout" id="topologyTimeLabel" for="topologyTime">00:00</output>
              <div class="topology-time-ticks time-slider-ticks" aria-hidden="true"><span data-index="0">00:00</span><span data-index="24">06:00</span><span data-index="48">12:00</span><span data-index="72">18:00</span><span data-index="95">23:45</span></div></div>
          </div>
          <div id="edgeTimeline" class="edge-timeline" aria-label="所选线路触发时段" hidden></div>
        </section>
      </div>
    </main>
    <aside class="side" aria-label="断面与详情">
      <button id="sideToggle" class="side-toggle" type="button" aria-controls="sideContent" aria-expanded="false">展开断面与详情</button>
      <div id="sideContent" class="side-content">
      <section id="selectionDetails" hidden aria-label="所选节点或线路电价">
      <p class="panel-title" id="detailTitle"></p>
      <div id="analysisControls" hidden>
        <button id="clearAnalysis" type="button">清空已选</button>
        <div id="analysisSelection" class="analysis-selection" aria-label="已选节点和线路"></div>
      </div>
      <div id="edgeEvidence" class="edge-evidence" hidden></div>
      <div class="chart-wrap">
        <svg id="priceChart" viewBox="0 0 360 280" role="img" aria-label="所选节点24小时电价曲线"></svg>
      </div>
      <div class="source" id="sourceText"></div>
      <hr class="detail-divider">
      </section>
      <div class="side-header"><h2 class="side-label">断面导航</h2><div class="section-controls"><span class="pill" id="visibleCount">0 条</span>
        <select class="sort-select" id="sectionSort" aria-label="断面排序">
          <option value="gap">按最大价差</option>
          <option value="severity">按严重度</option>
          <option value="duration">按累计时点</option>
        </select></div></div>
      <input class="search" id="sectionSearch" type="search" placeholder="搜索节点、片区或方向" aria-label="搜索断面">
      <div class="section-list" id="sectionList"></div>
      </div>
    </aside>
  </div>
  <div id="analysisLegend" class="analysis-legend" role="tooltip" aria-label="对比曲线逐时电价" hidden></div>
  <div id="nodePriceTooltip" class="curve-tooltip" role="tooltip" hidden>
    <b id="nodePriceValue"></b>
    <div id="mapPriceMaintenance" hidden></div>
  </div>
  <script>
    const DATA = {json_data};
    const uiAnimations = new WeakMap(), tooltipVisibility = new WeakMap(), activeUIMotions = new Set();
    const uiMotionPreference = matchMedia('(prefers-reduced-motion: reduce)');
    const reduceUIMotion = () => uiMotionPreference.matches;
    uiMotionPreference.addEventListener('change', () => {{
      if (reduceUIMotion()) activeUIMotions.forEach(animation => animation.cancel());
    }});
    function animateUI(element, frames, duration) {{
      uiAnimations.get(element)?.cancel();
      if (reduceUIMotion()) return null;
      const animation = element.animate(frames, {{duration, easing:'cubic-bezier(.2,.7,.2,1)'}});
      uiAnimations.set(element, animation); activeUIMotions.add(animation);
      animation.finished.catch(() => {{}}).then(() => activeUIMotions.delete(animation));
      animation.addEventListener('cancel', () => {{
        if (tooltipVisibility.has(element)) element.hidden = !tooltipVisibility.get(element);
      }});
      return animation;
    }}
    function setTooltipVisibility(element, visible, immediate = false) {{
      if (immediate === true || reduceUIMotion()) {{
        uiAnimations.get(element)?.cancel();
        tooltipVisibility.set(element, visible); element.hidden = !visible; return;
      }}
      if (!visible && element.hidden) {{ tooltipVisibility.set(element, false); return; }}
      if (tooltipVisibility.get(element) === visible) return;
      const opacity = element.hidden ? 0 : Number(getComputedStyle(element).opacity);
      tooltipVisibility.set(element, visible); element.hidden = false;
      const animation = animateUI(element, [{{opacity}}, {{opacity:visible ? 1 : 0}}], visible ? 80 : 60);
      if (animation) animation.onfinish = () => {{
        if (tooltipVisibility.get(element) === visible) element.hidden = !visible;
      }};
      else element.hidden = !visible;
    }}


  </script>
  <script>
    const sourceCanvasWidth = Number(DATA.metadata.layout_canvas_width || 1340);
    const sourceCanvasHeight = Number(DATA.metadata.layout_canvas_height || 900);
    if (sourceCanvasWidth !== {SVG_W} || sourceCanvasHeight !== {SVG_H}) {{
      const oldCenterX = sourceCanvasWidth / 2;
      const oldCenterY = sourceCanvasHeight / 2;
      const targetCenterX = {SVG_W} / 2;
      const targetCenterY = {SVG_H} / 2;
      const sourceDiagramScale = Number(DATA.metadata.diagram_scale || 0);
      const targetDiagramScale = DATA.metadata.coordinate_mode === 'wiring-diagram'
        ? Math.min(
            ({SVG_W} - {DIAGRAM_PADDING_X * 2}) / Number(DATA.metadata.diagram_width || {SVG_W}),
            ({SVG_H} - {DIAGRAM_PADDING_Y * 2}) / Number(DATA.metadata.diagram_height || {SVG_H})
          )
        : 0;
      const layoutScale = sourceDiagramScale > 0 && targetDiagramScale > 0
        ? targetDiagramScale / sourceDiagramScale
        : Math.min({SVG_W} / sourceCanvasWidth, {SVG_H} / sourceCanvasHeight);
      const transformPoint = (x, y) => ({{
        x: targetCenterX + (Number(x) - oldCenterX) * layoutScale,
        y: targetCenterY + (Number(y) - oldCenterY) * layoutScale
      }});
      DATA.nodes.forEach(node => Object.assign(node, transformPoint(node.x, node.y)));
      DATA.edges.forEach(edge => {{
        const start = transformPoint(edge.x1, edge.y1);
        const end = transformPoint(edge.x2, edge.y2);
        edge.x1 = start.x;
        edge.y1 = start.y;
        edge.x2 = end.x;
        edge.y2 = end.y;
      }});
      DATA.metadata.layout_canvas_width = {SVG_W};
      DATA.metadata.layout_canvas_height = {SVG_H};
    }}
    const timeAxisWidths = new WeakMap(), observedTimeAxes = new WeakSet();
    const timeAxisResizeObserver = new ResizeObserver(entries => {{
      entries.forEach(entry => {{
        timeAxisWidths.set(entry.target, entry.contentRect.width);
        syncTimeAxisLabels(entry.target, entry.target.parentElement.querySelector('output'), Number(entry.target.value));
      }});
    }});
    function syncTimeAxisLabels(slider, output, index) {{
      if (!observedTimeAxes.has(slider)) {{
        observedTimeAxes.add(slider);timeAxisWidths.set(slider, slider.clientWidth);timeAxisResizeObserver.observe(slider);
      }}
      const maximum = Math.max(1, Number(slider.max));
      const ticks = [...slider.parentElement.querySelectorAll('.time-slider-ticks span')];
      const exact = ticks.some(tick => Number(tick.dataset.index) === index);
      output.hidden = exact;
      const width = Math.max(1, (timeAxisWidths.get(slider) || 1) - 18);
      ticks.forEach(tick => {{
        const at = Number(tick.dataset.index);
        if (tick.dataset.positionMax !== String(maximum)) {{
          tick.style.setProperty('--tick-progress', String(at / maximum));tick.dataset.positionMax = String(maximum);
        }}
        tick.style.visibility = !exact && Math.abs(at-index) / maximum * width < 34 ? 'hidden' : '';
      }});
    }}
    const nodeByName = new Map(DATA.nodes.map(d => [d.name, d]));
    const regionData = DATA.regions || [];
    let sectionEdges = DATA.edges.filter(d => d.is_section);
    const mapSvg = document.getElementById('map');
    const mapViewport = document.getElementById('mapViewport');
    const edgeByName = new Map(DATA.edges.map(edge => [edge.edge, edge]));
    const edgeLines = new Map();
    const edgeHitLines = new Map();
    const sectionEdgeLines = new Map();
    const flowArrowItems = new Map();
    const nodeGroups = new Map();
    const nodeCircles = new Map();
    const nodeLabelItems = [];
    const edgesByNode = new Map(DATA.nodes.map(node => [node.name, []]));
    DATA.edges.forEach(edge => {{
      edgesByNode.get(edge.a)?.push(edge);
      edgesByNode.get(edge.b)?.push(edge);
    }});
    let analysisMode = false;
    const analysisSelections = new Map();
    const analysisColors = new Map();
    let selectedEdgeName = '';
    let selectedNodeName = '';
    let visibleSectionNames = new Set(sectionEdges.map(edge => edge.edge));
    let view = {{ scale: 1, x: 0, y: 0 }};
    let autoFitMap = true;
    const mapCanvas = {{width:{SVG_W}, height:{SVG_H}}};
    let drag = null;
    let trackpadUntil = 0;
    let gestureBaseScale = null;
    let flowVisible = true;
    let topologyTimeSlot = 0, lastTopologyDisplay = -1;
    let nodePriceHover = null;
    const topologyTimes = Array.from({{length:96}}, (_, i) => `${{String(Math.floor(i / 4)).padStart(2,'0')}}:${{String(i % 4 * 15).padStart(2,'0')}}`);
    const topologyTimeIndices = topologyTimes.map(time => DATA.time_headers.indexOf(time));
    // The overview counts each qualifying line once per slot, independent of the list search.
    const timelineCongestion = topologyTimeIndices.map(() => null);
    let timelineMax = 0;
    let eventWindows = [], timelinePeakSlot = -1;
    refreshTimelineBand();

    function refreshTimelineBand() {{
      topologyTimeIndices.forEach((index, slot) => {{
        if (index < 0) {{ timelineCongestion[slot] = null; return; }}
        if (index === 0) {{
          // The first observation has zero triggering intervals, not missing prices.
          timelineCongestion[slot] = DATA.edges.some(edge =>
            [nodeByName.get(edge.a)?.prices[index], nodeByName.get(edge.b)?.prices[index]].every(Number.isFinite)) ? 0 : null;
          return;
        }}
        const hasData = DATA.edges.some(edge => {{
          const a = nodeByName.get(edge.a)?.prices, b = nodeByName.get(edge.b)?.prices;
          return [a?.[index], b?.[index], a?.[index-1], b?.[index-1]].every(Number.isFinite);
        }});
        timelineCongestion[slot] = hasData
          ? sectionEdges.filter(edge => Object.hasOwn(edge.congestion_by_time || {{}}, topologyTimes[slot])).length
          : null;
      }});
      timelineMax = Math.max(0, ...timelineCongestion.filter(Number.isFinite));
      // Match the 96 slot centers to the thumb's 9px inset and split at midpoints.
      const boundary = index => index === 0 ? '0%' : index === 96 ? '100%'
        : `calc(9px + (100% - 18px) * ${{(index - .5) / 95}})`;
      const stops = timelineCongestion.flatMap((value, i) => {{
        const ratio = value === null ? null : (timelineMax ? value / timelineMax : 0);
        const color = ratio === null ? '#cbd5e1' : ratio === 0 ? '#e7f1f3' : `hsl(26 74% ${{87 - ratio * 46}}%)`;
        return [`${{color}} ${{boundary(i)}}`, `${{color}} ${{boundary(i+1)}}`];
      }});
      document.getElementById('topologyTime').style.setProperty('--congestion-gradient', `linear-gradient(to right, ${{stops.join(',')}})`);
      timelinePeakSlot = timelineMax ? timelineCongestion.indexOf(timelineMax) : -1;
      const peak = document.getElementById('timelinePeak');
      peak.disabled = timelinePeakSlot < 0;
      peak.textContent = timelinePeakSlot < 0 ? '跳到触发高峰' : `高峰 ${{topologyTimes[timelinePeakSlot]}} · ${{timelineMax}} 条`;
      renderEdgeTimeline();
    }}

    function timelineStrengthTitle(slot, strength) {{
      const time = topologyTimes[slot];
      if (strength === null) return `${{time}}：数据不足`;
      if (topologyTimeIndices[slot] === 0) return `${{time}} · 0 条线路触发（起始时点，零触发）`;
      return `${{time}} · ${{strength}} 条线路触发`;
    }}

    function updateTimelineReadout() {{
      const label = timelineStrengthTitle(topologyTimeSlot, timelineCongestion[topologyTimeSlot]);
      document.getElementById('topologyTime').title = label;
      document.getElementById('timelineSummary').textContent = label;
      document.getElementById('previousEvent').disabled = !eventWindows.some(window => window.end < topologyTimeSlot);
      document.getElementById('nextEvent').disabled = !eventWindows.some(window => window.start > topologyTimeSlot);
      [...document.getElementById('edgeTimeline').children].forEach((button, i) => {{
        const {{start, end}} = eventWindows[i];
        button.setAttribute('aria-current', String(topologyTimeSlot >= start && topologyTimeSlot <= end));
      }});
      updateEdgeEvidence();
    }}

    function renderEdgeTimeline() {{
      const strip = document.getElementById('edgeTimeline');
      const edge = edgeByName.get(selectedEdgeName);
      eventWindows = [];
      if (edge?.is_section) topologyTimes.forEach((time, slot) => {{
        if (!Object.hasOwn(edge.congestion_by_time || {{}}, time)) return;
        const last = eventWindows.at(-1);
        if (last?.end === slot - 1) last.end = slot;
        else eventWindows.push({{start:slot, end:slot}});
      }});
      strip.replaceChildren();
      strip.hidden = !eventWindows.length;
      eventWindows.forEach(({{start, end}}) => {{
        const button = document.createElement('button');
        button.type = 'button';
        button.style.left = `${{start / 96 * 100}}%`;
        button.style.width = `${{(end - start + 1) / 96 * 100}}%`;
        button.title = start === end ? topologyTimes[start] : `${{topologyTimes[start]}}–${{topologyTimes[end]}}`;
        button.setAttribute('aria-label', `跳到 ${{button.title}} 的触发时段`);
        button.addEventListener('click', () => setTopologyTime(start, false));
        strip.append(button);
      }});
      updateTimelineReadout();
    }}

    function clampView() {{
      const visibleMarginX = mapCanvas.width * .12;
      const visibleMarginY = mapCanvas.height * .12;
      view.x = Math.max(-{SVG_W} * view.scale + visibleMarginX, Math.min(mapCanvas.width - visibleMarginX, view.x));
      view.y = Math.max(-{SVG_H} * view.scale + visibleMarginY, Math.min(mapCanvas.height - visibleMarginY, view.y));
    }}

    let viewMotionFrame = 0;
    function applyView(duration = 0) {{
      cancelAnimationFrame(viewMotionFrame); viewMotionFrame = 0;
      clampView();
      const target = {{...view}};
      const matrix = mapViewport.transform.baseVal.consolidate()?.matrix;
      const previous = matrix ? {{scale:matrix.a, x:matrix.e, y:matrix.f}} : target;
      const paint = () => mapViewport.setAttribute('transform', `translate(${{view.x}} ${{view.y}}) scale(${{view.scale}})`);
      if (!duration || reduceUIMotion()) {{ paint(); return; }}
      const started = performance.now();
      view = previous;
      const frame = now => {{
        const progress = reduceUIMotion() ? 1 : Math.min(1, (now - started) / duration);
        const ease = 1 - (1 - progress) ** 3;
        view = Object.fromEntries(['scale','x','y'].map(key => [key, previous[key] + (target[key] - previous[key]) * ease]));
        paint();
        viewMotionFrame = progress < 1 ? requestAnimationFrame(frame) : 0;
      }};
      viewMotionFrame = requestAnimationFrame(frame);
    }}

    function zoomToScale(targetScale, clientX, clientY, duration = 0) {{
      const rect = mapSvg.getBoundingClientRect();
      autoFitMap = false;
      const px = ((clientX ?? (rect.left + rect.width / 2)) - rect.left) / rect.width * mapCanvas.width;
      const py = ((clientY ?? (rect.top + rect.height / 2)) - rect.top) / rect.height * mapCanvas.height;
      const oldScale = view.scale;
      const nextScale = Math.max(.2, Math.min(5.2, targetScale));
      view.x = px - (px - view.x) * (nextScale / oldScale);
      view.y = py - (py - view.y) * (nextScale / oldScale);
      view.scale = nextScale;
      applyView(duration);
    }}

    function zoomBy(factor, clientX, clientY, duration = 0) {{
      zoomToScale(view.scale * factor, clientX, clientY, duration);
    }}

    function panByWheel(deltaX, deltaY) {{
      const rect = mapSvg.getBoundingClientRect();
      autoFitMap = false;
      view.x -= deltaX / rect.width * mapCanvas.width;
      view.y -= deltaY / rect.height * mapCanvas.height;
      applyView();
    }}

    function isLikelyTrackpadWheel(event) {{
      if (event.deltaMode !== 0) return false;
      const now = Date.now();
      const fineMotion = Math.abs(event.deltaX) > .1
        || !Number.isInteger(event.deltaY)
        || Math.abs(event.deltaY) < 50;
      if (fineMotion) trackpadUntil = now + 220;
      return fineMotion || now < trackpadUntil;
    }}

    document.getElementById('zoomIn').addEventListener('click', () => zoomBy(1.28, undefined, undefined, 220));
    document.getElementById('zoomOut').addEventListener('click', () => zoomBy(1 / 1.28, undefined, undefined, 220));
    document.getElementById('zoomReset').addEventListener('click', () => {{
      autoFitMap = true;
      fitMap(220);
    }});
    mapSvg.addEventListener('wheel', event => {{
      event.preventDefault();
      if (event.ctrlKey || event.metaKey) {{
        const factor = Math.exp(Math.max(-.24, Math.min(.24, -event.deltaY * .012)));
        zoomBy(factor, event.clientX, event.clientY);
        return;
      }}
      if (isLikelyTrackpadWheel(event)) {{
        const deltaX = event.shiftKey && Math.abs(event.deltaX) < .1 ? event.deltaY : event.deltaX;
        const deltaY = event.shiftKey && Math.abs(event.deltaX) < .1 ? 0 : event.deltaY;
        panByWheel(deltaX, deltaY);
        return;
      }}
      zoomBy(event.deltaY < 0 ? 1.16 : 1 / 1.16, event.clientX, event.clientY);
    }}, {{ passive: false }});
    mapSvg.addEventListener('gesturestart', event => {{
      event.preventDefault();
      gestureBaseScale = view.scale;
    }}, {{ passive: false }});
    mapSvg.addEventListener('gesturechange', event => {{
      event.preventDefault();
      if (gestureBaseScale == null) return;
      zoomToScale(gestureBaseScale * Number(event.scale || 1), event.clientX, event.clientY);
    }}, {{ passive: false }});
    mapSvg.addEventListener('gestureend', event => {{
      event.preventDefault();
      gestureBaseScale = null;
    }}, {{ passive: false }});
    mapSvg.addEventListener('pointerdown', event => {{
      if (event.button !== 0) return;
      if (event.target.closest?.('.node-group, .edge, .edge-hit, .flow-arrow')) return;
      cancelAnimationFrame(viewMotionFrame); viewMotionFrame = 0;
      mapSvg.setPointerCapture(event.pointerId);
      drag = {{ id: event.pointerId, x: event.clientX, y: event.clientY, startX: view.x, startY: view.y, moved: false }};
    }});
    mapSvg.addEventListener('pointermove', event => {{
      if (!drag || drag.id !== event.pointerId) return;
      const moveX = event.clientX - drag.x;
      const moveY = event.clientY - drag.y;
      if (!drag.moved && Math.hypot(moveX, moveY) < 4) return;
      if (!drag.moved) {{
        drag.moved = true;
        mapSvg.classList.add('is-panning');
      }}
      const rect = mapSvg.getBoundingClientRect();
      autoFitMap = false;
      view.x = drag.startX + moveX / rect.width * mapCanvas.width;
      view.y = drag.startY + moveY / rect.height * mapCanvas.height;
      applyView();
    }});
    mapSvg.addEventListener('pointerup', event => {{
      if (drag && drag.id === event.pointerId) {{
        const shouldClearSelection = !drag.moved && !analysisMode;
        drag = null;
        mapSvg.classList.remove('is-panning');
        if (shouldClearSelection) clearSelection();
      }}
    }});
    mapSvg.addEventListener('pointercancel', () => {{
      drag = null;
      mapSvg.classList.remove('is-panning');
    }});
    mapSvg.addEventListener('lostpointercapture', () => mapSvg.classList.remove('is-panning'));

    function severityColor(s) {{
      if (!s) return '#dbe3eb';
      const stops = [
        [255, 214, 214],
        [251, 119, 112],
        [197, 22, 29],
        [100, 0, 10]
      ];
      const scaled = Math.max(0, Math.min(1, s)) * (stops.length - 1);
      const i = Math.floor(scaled);
      const t = scaled - i;
      const a = stops[i];
      const b = stops[Math.min(i + 1, stops.length - 1)];
      const rgb = a.map((v, idx) => Math.round(v + (b[idx] - v) * t));
      return `rgb(${{rgb[0]}},${{rgb[1]}},${{rgb[2]}})`;
    }}

    const regionsG = document.getElementById('regions');
    const edgesG = document.getElementById('edges');
    DATA.edges.forEach(edge => {{
      const hitLine = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      [hitLine, line].forEach(element => {{
        element.setAttribute('x1', edge.x1);
        element.setAttribute('y1', edge.y1);
        element.setAttribute('x2', edge.x2);
        element.setAttribute('y2', edge.y2);
      }});
      hitLine.setAttribute('class', edge.is_section ? 'edge-hit section-hit' : 'edge-hit');
      hitLine.setAttribute('tabindex', '0');
      hitLine.setAttribute('role', 'button');
      hitLine.setAttribute('aria-label', edge.is_section
        ? `${{edge.edge}}，最大价差 ${{edge.max_abs_diff.toFixed(0)}} 元每兆瓦时`
        : `${{edge.edge}}，500千伏拓扑线路`);
      line.setAttribute('class', edge.is_section ? 'edge section' : 'edge');
      line.dataset.a = edge.a;
      line.dataset.b = edge.b;
      line.setAttribute('stroke', severityColor(edge.severity));
      line.setAttribute('stroke-width', edge.is_section ? String(4.8 + edge.severity * 4.4) : '1.1');
      const activateEdge = event => {{
        event.preventDefault();
        event.stopPropagation();
        selectEdge(edge, line);
      }};
      hitLine.addEventListener('pointerdown', event => {{
        event.preventDefault();
        event.stopPropagation();
      }});
      hitLine.addEventListener('click', activateEdge);
      hitLine.addEventListener('keydown', event => {{
        if (event.key === 'Enter' || event.key === ' ') activateEdge(event);
      }});
      hitLine.addEventListener('pointerenter', () => line.classList.add('hover'));
      hitLine.addEventListener('pointerleave', () => line.classList.remove('hover'));
      hitLine.addEventListener('focus', () => line.classList.add('hover'));
      hitLine.addEventListener('blur', () => line.classList.remove('hover'));
      line.addEventListener('pointerdown', event => event.stopPropagation());
      line.addEventListener('click', activateEdge);
      edgesG.appendChild(hitLine);
      edgesG.appendChild(line);
      edgeLines.set(edge.edge, line);
      edgeHitLines.set(edge.edge, hitLine);
      if (edge.is_section) sectionEdgeLines.set(edge.edge, line);
    }});

    const flowArrowsG = document.getElementById('flowArrows');
    const flowMotionPreference = matchMedia('(prefers-reduced-motion: reduce)');
    const activeFlowItems = [];
    const flowLineLengths = DATA.edges.map(edge => {{
      const length = Math.max(1, Math.hypot(edge.x2-edge.x1, edge.y2-edge.y1));
      return Math.max(1, length - Math.min(12, length * .2) * 2);
    }}).sort((a,b) => a-b);
    const flowReferenceLength = flowLineLengths.length
      ? (flowLineLengths[Math.floor((flowLineLengths.length-1)/2)] + flowLineLengths[Math.floor(flowLineLengths.length/2)]) / 2 : 1;
    let flowAnimationFrame = 0, flowMotionRunning = false, flowLastFrame = 0, flowClock = 370;
    function renderFlowPackets() {{
      activeFlowItems.forEach(item => {{
        const box = item.bounds;
        if (box[0]*view.scale+view.x > mapCanvas.width || box[2]*view.scale+view.x < 0 ||
            box[1]*view.scale+view.y > mapCanvas.height || box[3]*view.scale+view.y < 0) return;
        const phase = flowClock * item.speed / item.routeLength + (item.phaseOffset || 0);
        item.packets.forEach((packet,index) => {{
          const offset = (((phase + index/item.packets.length) % 1 + 1) % 1) * item.routeLength;
          packet.element.setAttribute('transform', `translate(${{offset.toFixed(2)}} 0)`);
        }});
      }});
    }}
    function advanceFlowFrame(timestamp) {{
      flowAnimationFrame = 0;
      if (!flowMotionRunning) return;
      if (!flowLastFrame) flowLastFrame = timestamp;
      const elapsed = timestamp-flowLastFrame;
      if (elapsed >= 1000/30-1) {{
        flowClock += elapsed;
        flowLastFrame = timestamp;
        renderFlowPackets();
      }}
      flowAnimationFrame = requestAnimationFrame(advanceFlowFrame);
    }}
    function syncFlowMotion() {{
      const running = flowVisible && !document.querySelector('.app').hidden && !document.hidden && !flowMotionPreference.matches;
      if (running === flowMotionRunning) return;
      flowMotionRunning = running;
      if (flowAnimationFrame) cancelAnimationFrame(flowAnimationFrame);
      flowAnimationFrame = 0;flowLastFrame = 0;
      if (running) flowAnimationFrame = requestAnimationFrame(advanceFlowFrame);
      else renderFlowPackets();
    }}
    flowMotionPreference.addEventListener('change', syncFlowMotion);
    document.addEventListener('visibilitychange', syncFlowMotion);
    document.addEventListener('analysisviewchange', syncFlowMotion);

    function flowDirectionLabel(edge) {{
      if (edge.flow_kind === 'bidirectional') return '双向反转';
      return edge.flow_directions?.[0]?.direction || edge.main_direction || '-';
    }}

    function setFlowGeometry(edge, item, direction, time) {{
      if (item.direction === direction && item.time === time && item.group.style.display !== 'none') return;
      if (item.direction !== direction) {{
        const reverse = direction === `${{edge.b}}->${{edge.a}}`;
        const startX = reverse ? edge.x2 : edge.x1, startY = reverse ? edge.y2 : edge.y1;
        const endX = reverse ? edge.x1 : edge.x2, endY = reverse ? edge.y1 : edge.y2;
        const length = Math.max(Math.hypot(endX - startX, endY - startY), 1);
        const inset = Math.min(12, length * .2);
        const dx = (endX - startX) / length, dy = (endY - startY) / length;
        [item.hit, item.line].forEach(element => {{
          element.setAttribute('x1', startX + dx * inset);
          element.setAttribute('y1', startY + dy * inset);
          element.setAttribute('x2', endX - dx * inset);
          element.setAttribute('y2', endY - dy * inset);
        }});
        const routeLength = Math.max(1, length - inset * 2);
        const angle = Math.atan2(dy, dx) * 180 / Math.PI;
        item.route.setAttribute('transform', `translate(${{startX + dx * inset}} ${{startY + dy * inset}}) rotate(${{angle}})`);
        item.routeLength = routeLength;
        // Length-based speed with a square-root scale keeps long routes readable.

        item.direction = direction;
      }}
      const priceIndex = DATA.time_headers.indexOf(time);
      const gap = Math.abs(nodeByName.get(edge.a).prices[priceIndex] - nodeByName.get(edge.b).prices[priceIndex]);
      const congestionFactor = edge.is_section ? Math.max(.25, 1 / (1 + gap / 200)) : 1;
      const nextSpeed = .065 * (edge.is_section ? .4 : .8) * .8 * Math.sqrt(item.routeLength / flowReferenceLength) * congestionFactor;
      if (item.speed != null && item.routeLength) item.phaseOffset = ((item.phaseOffset || 0) + flowClock * (item.speed - nextSpeed) / item.routeLength) % 1;
      item.speed = nextSpeed;
      item.time = time;
      item.title.textContent = `${{time}}｜${{direction}}`;
      item.group.dataset.direction = direction;
      item.group.dataset.time = time;
      item.group.setAttribute('aria-label', `${{edge.edge}} ${{time}} ${{direction}}`);
      if (item.group.style.display === 'none') item.group.style.display = '';
    }}

    function resetFlowArrow(edge) {{
      updateFlowForTime(edge, topologyTimeIndices[topologyTimeSlot]);
    }}

    function resetAllFlowArrows() {{
      DATA.edges.forEach(resetFlowArrow);
      activeFlowItems.length = 0;
      flowArrowItems.forEach(item => {{ if (item.group.style.display !== 'none' && item.routeLength) activeFlowItems.push(item); }});
      if (!flowMotionRunning) renderFlowPackets();
    }}

    function updateFlowForTime(edge, index) {{
      const item = flowArrowItems.get(edge.edge);
      if (!item) return;
      if (edge.is_section && !visibleSectionNames.has(edge.edge)) {{
        if (item.group.style.display !== 'none') item.group.style.display = 'none';
        return;
      }}
      const time = DATA.time_headers[index];
      const direction = edge.flow_by_time?.[time];
      const a = nodeByName.get(edge.a);
      const b = nodeByName.get(edge.b);
      const priceA = a?.prices[index];
      const priceB = b?.prices[index];
      if (!direction || !Number.isFinite(priceA) || !Number.isFinite(priceB)) {{
        if (item.group.style.display !== 'none') item.group.style.display = 'none';
        return;
      }}
      setFlowGeometry(edge, item, direction, time);
    }}

    DATA.edges.filter(edge => edge.flow_kind !== 'none').forEach(edge => {{
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      group.dataset.edge = edge.edge;
      group.setAttribute('class', edge.is_section ? 'flow-arrow section-flow' : 'flow-arrow non-section-flow');
      group.setAttribute('tabindex', '0');
      group.setAttribute('role', 'button');
      group.setAttribute('aria-label', `${{edge.edge}}潮流方向`);
      const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
      const hit = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      hit.setAttribute('class', 'flow-arrow-hit');
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('class', 'flow-arrow-line');
      const route = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      route.setAttribute('class', 'flow-route');
      const count = Math.max(1, Math.min(2, Math.ceil(Math.hypot(edge.x2-edge.x1, edge.y2-edge.y1) / 180)));
      const packets = Array.from({{length:count}}, () => {{
        const packet = document.createElementNS('http://www.w3.org/2000/svg', 'g');
        packet.setAttribute('class', 'flow-packet');
        const tail = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        tail.setAttribute('d', 'M -13.5 -3.75 L -9 0 L -13.5 3.75');tail.setAttribute('class', 'flow-tail');
        const head = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        head.setAttribute('d', 'M -5.25 -3.75 L 0 0 L -5.25 3.75');head.setAttribute('class', 'flow-head');
        packet.append(tail,head);route.append(packet);
        return {{element:packet}};
      }});
      group.append(title, hit, line, route);
      const activate = event => {{
        event.preventDefault();
        event.stopPropagation();
        const edgeLine = edgeLines.get(edge.edge);
        if (edgeLine) selectEdge(edge, edgeLine);
      }};
      group.addEventListener('pointerdown', event => {{
        event.preventDefault();
        event.stopPropagation();
      }});
      group.addEventListener('click', activate);
      group.addEventListener('keydown', event => {{
        if (event.key === 'Enter' || event.key === ' ') activate(event);
      }});
      flowArrowsG.appendChild(group);
      flowArrowItems.set(edge.edge, {{ group, title, hit, line, route, packets, bounds:[Math.min(edge.x1,edge.x2),Math.min(edge.y1,edge.y2),Math.max(edge.x1,edge.x2),Math.max(edge.y1,edge.y2)] }});
      resetFlowArrow(edge);
    }});

    function hideNodePriceTooltip() {{
      document.getElementById('nodePriceTooltip').hidden = true;
      nodePriceHover?.element.removeAttribute('aria-describedby');
      nodePriceHover = null;
    }}
    function showNodePriceTooltip(node, element, clientX, clientY, edge = null) {{
      const tooltip = document.getElementById('nodePriceTooltip');
      if (nodePriceHover?.element !== element) nodePriceHover?.element.removeAttribute('aria-describedby');
      const cached = nodePriceHover?.node === node && nodePriceHover.edge === edge && nodePriceHover.element === element && nodePriceHover.slot === topologyTimeSlot && !tooltip.hidden;
      let box = cached ? nodePriceHover.box : null;
      if (!cached) {{
        element.setAttribute('aria-describedby', 'nodePriceTooltip');
        const priceAt = n => n?.prices[topologyTimeIndices[topologyTimeSlot]];
        const price = priceAt(node);
        document.getElementById('nodePriceValue').textContent = edge
          ? [topologyTimes[topologyTimeSlot], ...[edge.a, edge.b].map(name => {{
              const value = priceAt(nodeByName.get(name));
              return `${{name}}：${{Number.isFinite(value) ? value.toFixed(4) + ' 元/MWh' : '暂无数据'}}`;
            }})].join('\\n')
          : Number.isFinite(price) ? price.toFixed(4) : '暂无数据';
        const records = edge ? (edge.maintenance || [])
          : (edgesByNode.get(node.name) || []).flatMap(item => item.maintenance || []);
        const maintenance = document.getElementById('mapPriceMaintenance');
        maintenance.textContent = [...new Set(records.map(record => `${{record.elementName}}\n开始：${{record.startDate}}`))].join('\\n');
        maintenance.hidden = !records.length;
        tooltip.hidden = false;
        box = tooltip.getBoundingClientRect();
      }}
      nodePriceHover = {{node, edge, element, clientX, clientY, box, slot:topologyTimeSlot}};
      const left = clientX + 16 + box.width < innerWidth - 12 ? clientX + 16 : clientX - box.width - 16;
      tooltip.style.left = `${{Math.max(12, Math.min(innerWidth - box.width - 12, left))}}px`;
      tooltip.style.top = `${{Math.max(12, Math.min(innerHeight - box.height - 12, clientY + 14))}}px`;
    }}
    function bindNodePriceTooltip(element, node, edge = null) {{
      const show = event => showNodePriceTooltip(node, element, event.clientX, event.clientY, edge);
      element.addEventListener('pointerenter', show);
      element.addEventListener('pointermove', show);
      element.addEventListener('pointerleave', event => {{
        if (event.pointerType !== 'touch') hideNodePriceTooltip();
      }});
      element.addEventListener('pointerup', event => {{
        if (event.pointerType === 'touch') show(event);
      }});
      element.addEventListener('focus', () => requestAnimationFrame(() => {{
        if (document.activeElement !== element) return;
        const box = element.getBoundingClientRect();
        showNodePriceTooltip(node, element, box.x + box.width / 2, box.y + box.height / 2, edge);
      }}));
      element.addEventListener('blur', hideNodePriceTooltip);
    }}
    window.addEventListener('scroll', hideNodePriceTooltip, true);
    document.addEventListener('pointerdown', event => {{
      if (nodePriceHover && !nodePriceHover.element.contains(event.target)) hideNodePriceTooltip();
    }});
    window.addEventListener('resize', hideNodePriceTooltip);
    document.getElementById('showRegionCurves').addEventListener('click', hideNodePriceTooltip);
    document.addEventListener('keydown', event => {{ if (event.key === 'Escape') hideNodePriceTooltip(); }});
    const nodesG = document.getElementById('nodes');
    const labelLeadersG = document.getElementById('labelLeaders');
    const nodeLabelsG = document.getElementById('nodeLabels');
    DATA.nodes.forEach(node => {{
      const group = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      group.setAttribute('class', 'node-group');
      group.setAttribute('tabindex', '0');
      group.setAttribute('role', 'button');
      group.setAttribute('aria-label', `${{node.name}}节点电价`);
      group.dataset.nodeName = node.name;
      const hit = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      hit.setAttribute('cx', node.x);
      hit.setAttribute('cy', node.y);
      hit.setAttribute('r', '12');
      hit.setAttribute('class', 'node-hit');
      group.appendChild(hit);
      const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      circle.setAttribute('cx', node.x);
      circle.setAttribute('cy', node.y);
      circle.setAttribute('r', node.blocked ? 7.2 : (node.prices.length ? 3.4 : 2.8));
      circle.setAttribute('class', node.blocked ? 'node blocked' : (node.prices.length ? 'node' : 'node missing'));
      const region = regionData.find(item => item.name === node.region);
      circle.setAttribute('stroke', node.blocked ? '#a40012' : (region?.color || '#9aabbc'));
      group.appendChild(circle);

      const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      label.setAttribute('class', node.blocked ? 'label blocked-label' : 'label');
      label.dataset.nodeName = node.name;
      label.textContent = node.name;
      label.addEventListener('pointerdown', event => event.stopPropagation());
      label.addEventListener('click', event => {{
        event.stopPropagation();
        selectNode(node, group);
      }});
      const leader = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      leader.setAttribute('class', 'label-leader is-idle');
      leader.setAttribute('x1', node.x);
      leader.setAttribute('y1', node.y);
      group.addEventListener('pointerdown', event => event.stopPropagation());
      group.addEventListener('click', event => {{ event.stopPropagation(); selectNode(node, group); }});
      group.addEventListener('keydown', event => {{
        if (event.key === 'Enter' || event.key === ' ') {{ event.preventDefault(); selectNode(node, group); }}
      }});
      nodesG.appendChild(group);
      labelLeadersG.appendChild(leader);
      nodeLabelsG.appendChild(label);
      nodeLabelItems.push({{ node, label, leader }});
      nodeGroups.set(node.name, group);
      nodeCircles.set(node.name, circle);
      bindNodePriceTooltip(group, node);
      bindNodePriceTooltip(label, node);
    }});

    function boxesOverlap(a, b, padding = 4) {{
      return a.x < b.x + b.width + padding
        && a.x + a.width + padding > b.x
        && a.y < b.y + b.height + padding
        && a.y + a.height + padding > b.y;
    }}

    function boxHitsNode(box, node, padding = 3) {{
      const nearestX = Math.max(box.x - padding, Math.min(node.x, box.x + box.width + padding));
      const nearestY = Math.max(box.y - padding, Math.min(node.y, box.y + box.height + padding));
      const radius = node.blocked ? 7.2 : 4.2;
      return Math.hypot(node.x - nearestX, node.y - nearestY) < radius;
    }}

    function segmentsIntersect(a, b, c, d) {{
      const cross = (p, q, r) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x);
      const abC = cross(a, b, c);
      const abD = cross(a, b, d);
      const cdA = cross(c, d, a);
      const cdB = cross(c, d, b);
      return ((abC <= 0 && abD >= 0) || (abC >= 0 && abD <= 0))
        && ((cdA <= 0 && cdB >= 0) || (cdA >= 0 && cdB <= 0));
    }}

    function boxHitsEdge(box, edge, padding = 5) {{
      const left = box.x - padding;
      const right = box.x + box.width + padding;
      const top = box.y - padding;
      const bottom = box.y + box.height + padding;
      const start = {{ x: edge.x1, y: edge.y1 }};
      const end = {{ x: edge.x2, y: edge.y2 }};
      const inside = point => point.x >= left && point.x <= right && point.y >= top && point.y <= bottom;
      if (inside(start) || inside(end)) return true;
      const topLeft = {{ x: left, y: top }};
      const topRight = {{ x: right, y: top }};
      const bottomRight = {{ x: right, y: bottom }};
      const bottomLeft = {{ x: left, y: bottom }};
      return segmentsIntersect(start, end, topLeft, topRight)
        || segmentsIntersect(start, end, topRight, bottomRight)
        || segmentsIntersect(start, end, bottomRight, bottomLeft)
        || segmentsIntersect(start, end, bottomLeft, topLeft);
    }}

    function labelDirections(node) {{
      let awayX = 0;
      let awayY = 0;
      DATA.nodes.forEach(other => {{
        if (other.name === node.name) return;
        const dx = node.x - other.x;
        const dy = node.y - other.y;
        const distanceSquared = dx * dx + dy * dy;
        if (distanceSquared > 0 && distanceSquared < 120 * 120) {{
          awayX += dx / distanceSquared;
          awayY += dy / distanceSquared;
        }}
      }});
      const directions = [
        {{ x: 1, y: -1 }}, {{ x: -1, y: -1 }}, {{ x: 1, y: 1 }}, {{ x: -1, y: 1 }},
        {{ x: 0, y: -1 }}, {{ x: 1, y: 0 }}, {{ x: -1, y: 0 }}, {{ x: 0, y: 1 }}
      ];
      if (Math.abs(awayX) + Math.abs(awayY) < .0001) return directions;
      return directions.sort((a, b) => (b.x * awayX + b.y * awayY) - (a.x * awayX + a.y * awayY));
    }}

    function positionLabel(item, direction, distance) {{
      const {{ node, label }} = item;
      const fontSize = node.blocked ? 13 : 10;
      const diagonal = direction.x !== 0 && direction.y !== 0 ? .76 : 1;
      const dx = direction.x * distance * diagonal;
      const dy = direction.y * distance * diagonal;
      label.setAttribute('text-anchor', direction.x < 0 ? 'end' : (direction.x > 0 ? 'start' : 'middle'));
      label.setAttribute('x', node.x + dx);
      label.setAttribute('y', node.y + dy + (direction.y > 0 ? fontSize * .82 : (direction.y === 0 ? fontSize * .34 : 0)));
      return label.getBBox();
    }}

    function layoutNodeLabels() {{
      const placedBoxes = [];
      const orderedItems = [...nodeLabelItems].sort((a, b) => {{
        const blockedPriority = Number(b.node.blocked) - Number(a.node.blocked);
        if (blockedPriority) return blockedPriority;
        return (edgesByNode.get(b.node.name)?.length || 0) - (edgesByNode.get(a.node.name)?.length || 0);
      }});
      orderedItems.forEach(item => {{
        const directions = labelDirections(item.node);
        const distances = item.node.blocked ? [12, 16, 20, 24, 28, 32, 36, 40] : [8, 12, 16, 20, 24, 28, 32, 36];
        let chosen = null;
        let bestFallback = null;
        distances.some(distance => {{
          let bestAtDistance = null;
          directions.forEach((direction, directionIndex) => {{
            const box = positionLabel(item, direction, distance);
            const inBounds = box.x >= 28 && box.y >= 28
              && box.x + box.width <= {SVG_W - 28}
              && box.y + box.height <= {SVG_H - 28};
            const labelOverlap = placedBoxes.reduce((count, placed) => count + Number(boxesOverlap(box, placed)), 0);
            const nodeOverlap = DATA.nodes.reduce((count, node) => count + Number(node.name !== item.node.name && boxHitsNode(box, node)), 0);
            const edgeOverlap = DATA.edges.reduce((count, edge) => count + Number(boxHitsEdge(box, edge)), 0);
            const score = labelOverlap * 100000 + nodeOverlap * 10000 + (inBounds ? 0 : 1000000)
              + distance * 20 + edgeOverlap * 12 + directionIndex;
            const candidate = {{ direction, distance, box, score, edgeOverlap }};
            if (!bestFallback || score < bestFallback.score) bestFallback = candidate;
            if (inBounds && labelOverlap === 0 && nodeOverlap === 0
                && (!bestAtDistance || edgeOverlap < bestAtDistance.edgeOverlap)) {{
              bestAtDistance = candidate;
            }}
          }});
          if (bestAtDistance) {{
            chosen = bestAtDistance;
            return true;
          }}
          return false;
        }});
        chosen = chosen || bestFallback;
        const finalBox = positionLabel(item, chosen.direction, chosen.distance);
        placedBoxes.push(finalBox);
        item.label.dataset.distance = String(chosen.distance);
        item.label.dataset.edgeOverlaps = String(chosen.edgeOverlap || 0);
        const moved = chosen.distance >= 20 && chosen.distance <= 28;
        item.leader.classList.toggle('is-idle', !moved);
        if (moved) {{
          const targetX = Math.max(finalBox.x, Math.min(item.node.x, finalBox.x + finalBox.width));
          const targetY = Math.max(finalBox.y, Math.min(item.node.y, finalBox.y + finalBox.height));
          const dx = targetX - item.node.x;
          const dy = targetY - item.node.y;
          const length = Math.max(Math.hypot(dx, dy), 1);
          const nodeRadius = item.node.blocked ? 8.5 : 5.5;
          item.leader.setAttribute('x1', item.node.x + dx / length * nodeRadius);
          item.leader.setAttribute('y1', item.node.y + dy / length * nodeRadius);
          item.leader.setAttribute('x2', targetX);
          item.leader.setAttribute('y2', targetY);
        }}
      }});
    }}

    function resizeMapCanvas() {{
      const rect = mapSvg.getBoundingClientRect();
      if (!rect.width || !rect.height) return false;
      const oldWidth = mapCanvas.width, oldHeight = mapCanvas.height;
      mapCanvas.height = {SVG_H};
      mapCanvas.width = rect.width / rect.height * mapCanvas.height;
      mapSvg.setAttribute('viewBox', `0 0 ${{mapCanvas.width}} ${{mapCanvas.height}}`);
      document.querySelectorAll('#mapBackground rect').forEach(rectangle => {{
        rectangle.setAttribute('x', '0'); rectangle.setAttribute('y', '0');
        rectangle.setAttribute('width', mapCanvas.width); rectangle.setAttribute('height', mapCanvas.height);
        rectangle.setAttribute('rx', '0');
      }});
      if (!autoFitMap) {{
        view.x += (mapCanvas.width - oldWidth) / 2;
        view.y += (mapCanvas.height - oldHeight) / 2;
      }}
      return true;
    }}
    function fitMap(duration = 0) {{
      if (!resizeMapCanvas() || !DATA.nodes.length) return;
      const boxes = nodeLabelItems.map(item => item.label.getBBox()).filter(box => box.width && box.height);
      const province = mapViewport.querySelector('.province');
      if (province) boxes.push(province.getBBox());
      const left = Math.min(...DATA.nodes.map(n => n.x - 12), ...boxes.map(b => b.x));
      const right = Math.max(...DATA.nodes.map(n => n.x + 12), ...boxes.map(b => b.x + b.width));
      const top = Math.min(...DATA.nodes.map(n => n.y - 12), ...boxes.map(b => b.y));
      const bottom = Math.max(...DATA.nodes.map(n => n.y + 12), ...boxes.map(b => b.y + b.height));
      const padding = analysisMode ? 6 : 12;
      const scale = Math.min(mapCanvas.width / Math.max(1, right - left + padding * 2), mapCanvas.height / Math.max(1, bottom - top + padding * 2));
      view = {{scale, x:mapCanvas.width / 2 - (left + right) / 2 * scale, y:mapCanvas.height / 2 - (top + bottom) / 2 * scale}};
      applyView(duration);
    }}
    let mapResizeFrame, layoutMotionUntil = 0;
    const mapResizeObserver = new ResizeObserver(() => {{
      cancelAnimationFrame(mapResizeFrame);
      mapResizeFrame = requestAnimationFrame(() => {{
        const duration = Math.max(0, layoutMotionUntil - performance.now());
        if (autoFitMap) fitMap(duration);
        else if (resizeMapCanvas()) applyView(duration);
      }});
    }});
    mapResizeObserver.observe(mapSvg);
    layoutNodeLabels();
    fitMap();
    if (document.fonts?.ready) document.fonts.ready.then(() => {{ layoutNodeLabels(); if (autoFitMap) fitMap(); }});

    let detailsAnimation = null;
    function showSelectionDetails() {{
      const details = document.getElementById('selectionDetails');
      if (!details.hidden) return;
      details.hidden = false;
      detailsAnimation?.cancel();
      if (!analysisMode) detailsAnimation = animateUI(details, [
        {{opacity:0, transform:'translateY(6px)'}},
        {{opacity:1, transform:'translateY(0)'}}
      ], 180);
    }}

    function clearSelection(preserveAnalysis = false) {{
      if (!preserveAnalysis) analysisSelections.clear();
      document.getElementById('analysisControls').hidden = true;
      setTooltipVisibility(document.getElementById('analysisLegend'), false, true);
      resetAllFlowArrows();
      document.querySelectorAll('.flow-arrow').forEach(element => element.classList.remove('context-dimmed'));
      document.querySelectorAll('.edge').forEach(element =>
        element.classList.remove('active', 'connected', 'context-dimmed')
      );
      document.querySelectorAll('.node-group').forEach(element =>
        element.classList.remove('active', 'neighbor', 'context-dimmed')
      );
      document.querySelectorAll('.section-item').forEach(item => {{
        item.classList.remove('active');
        item.setAttribute('aria-pressed', 'false');
      }});
      selectedEdgeName = '';
      selectedNodeName = '';
      renderEdgeTimeline();
      detailsAnimation?.cancel();
      detailsAnimation = null;
      document.getElementById('selectionDetails').hidden = true;
      document.getElementById('detailTitle').textContent = '';
      document.getElementById('priceChart').replaceChildren();
      document.getElementById('sourceText').textContent = '';
      if (analysisMode && !preserveAnalysis) renderAnalysisSelection();
    }}

    function selectEdge(edge, line) {{
      if (analysisMode) {{ toggleAnalysisItem('edge', edge); return; }}
      showSelectionDetails();
      resetAllFlowArrows();
      document.querySelectorAll('.flow-arrow').forEach(element => element.classList.remove('context-dimmed'));
      document.querySelectorAll('.edge.active').forEach(el => el.classList.remove('active'));
      document.querySelectorAll('.edge').forEach(el => el.classList.remove('connected', 'context-dimmed'));
      document.querySelectorAll('.node-group').forEach(el => el.classList.remove('active', 'neighbor', 'context-dimmed'));
      line.classList.add('active');
      nodeGroups.get(edge.a)?.classList.add('active');
      nodeGroups.get(edge.b)?.classList.add('active');
      selectedEdgeName = edge.edge;
      selectedNodeName = '';
      document.querySelectorAll('.section-item').forEach(item => {{
        const active = item.dataset.edge === edge.edge;
        item.classList.toggle('active', active);
        item.setAttribute('aria-pressed', String(active));
      }});
      const a = nodeByName.get(edge.a);
      const b = nodeByName.get(edge.b);
      document.getElementById('detailTitle').innerHTML = `<span style="color:#1261d1">${{escapeHtml(edge.a)}}</span>-<span style="color:#e02020">${{escapeHtml(edge.b)}}</span> <span class="pill">${{escapeHtml(edge.city_label || '未分类')}}</span>`;
      drawChart(a, b, edge);
      setSideOpen(true);
      renderEdgeTimeline();
    }}

    function selectNode(node, group) {{
      if (analysisMode) {{ toggleAnalysisItem('node', node); return; }}
      showSelectionDetails();
      resetAllFlowArrows();
      document.querySelectorAll('.edge.active').forEach(el => el.classList.remove('active'));
      document.querySelectorAll('.node-group').forEach(el => el.classList.remove('active', 'neighbor', 'context-dimmed'));
      group.classList.add('active');
      const relatedEdges = edgesByNode.get(node.name) || [];
      const neighborNames = new Set();
      relatedEdges.forEach(edge => neighborNames.add(edge.a === node.name ? edge.b : edge.a));
      edgeLines.forEach((line, edgeName) => {{
        const connected = relatedEdges.some(edge => edge.edge === edgeName);
        line.classList.toggle('connected', connected);
        line.classList.toggle('context-dimmed', !connected);
      }});
      flowArrowItems.forEach((item, edgeName) => {{
        const connected = relatedEdges.some(edge => edge.edge === edgeName);
        item.group.classList.toggle('context-dimmed', !connected);
      }});
      nodeGroups.forEach((candidateGroup, name) => {{
        candidateGroup.classList.toggle('neighbor', neighborNames.has(name));
        candidateGroup.classList.toggle('context-dimmed', name !== node.name && !neighborNames.has(name));
      }});
      selectedEdgeName = '';
      selectedNodeName = node.name;
      document.querySelectorAll('.section-item').forEach(item => {{
        item.classList.remove('active');
        item.setAttribute('aria-pressed', 'false');
      }});
      document.getElementById('detailTitle').innerHTML = `<span style="color:#168ac0">${{escapeHtml(node.name)}}</span> <span class="pill">${{escapeHtml(node.city || '未分类')}}</span>`;
      drawNodeChart(node);
      setSideOpen(true);
      renderEdgeTimeline();
      if (window.innerWidth <= 920) document.getElementById('detailTitle').scrollIntoView({{ behavior:'smooth', block:'start' }});
    }}

    function animateComparisonPaths(previous, svg = document.getElementById('priceChart')) {{
      const current = [...svg.querySelectorAll('path[data-series]')];
      const oldNames = new Set(previous.map(path => path.dataset.series));
      const newNames = new Set(current.map(path => path.dataset.series));
      current.filter(path => !oldNames.has(path.dataset.series))
        .forEach(path => animateUI(path, [{{opacity:0}}, {{opacity:1}}], 140));
      if (reduceUIMotion()) return;
      previous.filter(path => !newNames.has(path.dataset.series)).forEach(path => {{
        path.removeAttribute('data-series'); path.setAttribute('data-exiting-series', 'true');
        path.setAttribute('pointer-events','none'); path.setAttribute('aria-hidden','true');
        svg.insertBefore(path, svg.firstChild);
        const animation = animateUI(path, [{{opacity:1}}, {{opacity:0}}], 90);
        if (animation) {{ animation.onfinish = () => path.remove(); animation.oncancel = () => path.remove(); }} else path.remove();
      }});
    }}

    function toggleAnalysisItem(kind, item) {{
      const key = kind + ':' + (kind === 'edge' ? item.edge : item.name);
      if (analysisSelections.has(key)) analysisSelections.delete(key);
      else analysisSelections.set(key, {{kind, item}});
      renderAnalysisSelection();
    }}

    function updateAnalysisReadout(index) {{
      document.querySelectorAll('#analysisLegend [data-node]').forEach(label => {{
        const value = nodeByName.get(label.dataset.node)?.prices[index];
        label.textContent = isPriceValue(value) ? value.toFixed(2) : '暂无数据';
      }});
      const time = document.getElementById('analysisTooltipTime');
      if (time) time.textContent = `${{DATA.time_headers[index] || ''}} · 电价（元/MWh）`;
    }}

    function hideAnalysisTooltip(immediate = false) {{
      setTooltipVisibility(document.getElementById('analysisLegend'), false, immediate);
    }}
    function showAnalysisTooltip(event, index) {{
      if (!analysisMode || !analysisSelections.size) return;
      hideNodePriceTooltip();
      updateAnalysisReadout(index);
      const tooltip = document.getElementById('analysisLegend');
      setTooltipVisibility(tooltip, true);
      const box = tooltip.getBoundingClientRect();
      const left = event.clientX + 14 + box.width <= innerWidth - 8
        ? event.clientX + 14 : event.clientX - box.width - 14;
      const top = event.clientY + 14 + box.height <= innerHeight - 8
        ? event.clientY + 14 : event.clientY - box.height - 14;
      tooltip.style.left = Math.max(8, Math.min(innerWidth - box.width - 8, left)) + 'px';
      tooltip.style.top = Math.max(8, Math.min(innerHeight - box.height - 8, top)) + 'px';
    }}
    window.addEventListener('blur', () => hideAnalysisTooltip(true));
    window.addEventListener('resize', () => hideAnalysisTooltip(true));
    document.addEventListener('analysisviewchange', () => hideAnalysisTooltip(true));
    document.addEventListener('scroll', event => {{
      if (event.target !== document.getElementById('analysisLegend')) hideAnalysisTooltip(true);
    }}, true);
    document.addEventListener('pointerdown', event => {{
      if (!event.target.closest?.('#priceChart')) hideAnalysisTooltip(true);
    }});

    function renderAnalysisSelection() {{
      const previousPaths = [...document.querySelectorAll('#priceChart path[data-series]')].map(path => path.cloneNode(true));
      const previousKeys = new Set([...document.querySelectorAll('#analysisSelection [data-selection-key]')].map(el => el.dataset.selectionKey));
      clearSelection(true);
      showSelectionDetails();
      document.getElementById('analysisControls').hidden = false;
      const choices = document.getElementById('analysisSelection');
      const legend = document.getElementById('analysisLegend');
      choices.replaceChildren(); legend.replaceChildren();
      const time = document.createElement('div'); time.id = 'analysisTooltipTime';
      legend.appendChild(time);
      const names = new Set();
      analysisSelections.forEach(({{kind, item}}, key) => {{
        const name = kind === 'edge' ? item.edge : item.name;
        if (kind === 'edge') {{
          names.add(item.a); names.add(item.b);
          edgeLines.get(item.edge)?.classList.add('active');
        }} else {{ names.add(item.name); }}
        const button = document.createElement('button');
        button.type = 'button'; button.textContent = name + ' ×'; button.dataset.selectionKey = key;
        button.setAttribute('aria-label', '取消选择' + name);
        button.addEventListener('click', () => {{ analysisSelections.delete(key); renderAnalysisSelection(); }});
        choices.appendChild(button);
        if (!previousKeys.has(key)) animateUI(button, [{{opacity:0, transform:'translateY(3px)'}}, {{opacity:1, transform:'translateY(0)'}}], 120);
      }});
      document.querySelectorAll('.section-item').forEach(item =>
        item.classList.toggle('active', analysisSelections.has('edge:' + item.dataset.edge)));
      document.getElementById('clearAnalysis').disabled = !analysisSelections.size;
      document.getElementById('detailTitle').textContent = '对比分析';
      const palette = ['#1261d1','#d42b35','#087c62','#9650bd','#b96800','#007e9e','#a83e80','#657024'];
      const series = [...names].map(name => {{
        nodeGroups.get(name)?.classList.add('active');
        if (!analysisColors.has(name)) analysisColors.set(name, palette[analysisColors.size % palette.length]);
        return {{name, color: analysisColors.get(name), prices: nodeByName.get(name)?.prices || []}};
      }});
      if (!series.length) {{
        setChartMessage('点击地图上的节点或线路开始对比');
        animateComparisonPaths(previousPaths);
        return;
      }}
      series.forEach(item => {{
        const row = document.createElement('div'); row.className = 'analysis-legend-row';
        const swatch = document.createElement('i'); swatch.style.borderColor = item.color;
        const name = document.createElement('span'); name.textContent = item.name; name.title = item.name;
        const value = document.createElement('b'); value.dataset.node = item.name;
        row.append(swatch, name, value); legend.appendChild(row);
      }});
      legend.hidden = true;
      drawChart(null, null, null, series);
      animateComparisonPaths(previousPaths);
      updateAnalysisReadout(topologyTimeIndices[topologyTimeSlot]);
      placeAnalysisFloat();
    }}

    document.getElementById('toggleAnalysis').addEventListener('click', event => {{
      const previousEdge = DATA.edges.find(edge => edge.edge === selectedEdgeName);
      const previousNode = nodeByName.get(selectedNodeName);
      layoutMotionUntil = performance.now() + 200;
      analysisMode = !analysisMode;
      document.body.classList.toggle('analysis-mode', analysisMode);
      const details = document.getElementById('selectionDetails');
      (analysisMode ? document.body : document.getElementById('sideContent')).prepend(details);
      const handle = document.getElementById('detailTitle');
      handle.tabIndex = analysisMode ? 0 : -1;
      handle.title = analysisMode ? '拖动移动曲线框；聚焦后用方向键移动' : '';
      if (!analysisMode) {{ details.style.left = ''; details.style.top = ''; details.style.maxHeight = ''; }}
      event.currentTarget.setAttribute('aria-pressed', String(analysisMode));
      clearSelection();
      if (analysisMode && previousEdge) toggleAnalysisItem('edge', previousEdge);
      else if (analysisMode && previousNode) toggleAnalysisItem('node', previousNode);
      if (analysisMode) placeAnalysisFloat();
      animateUI(analysisMode ? details : document.querySelector('.side'), [{{opacity:0, transform:'translateX(8px)'}}, {{opacity:1, transform:'translateX(0)'}}], 180);
      requestAnimationFrame(() => {{ if (autoFitMap) fitMap(200); else if (resizeMapCanvas()) applyView(200); }});
    }});
    let analysisFloatPosition = null, analysisFloatDrag = null;
    function placeAnalysisFloat(x, y) {{
      if (!analysisMode) return;
      const details = document.getElementById('selectionDetails');
      const topLimit = Math.max(8, document.querySelector('.map-toolbar').getBoundingClientRect().bottom + 8);
      details.style.maxHeight = Math.max(120, innerHeight - topLimit - 8) + 'px';
      const box = details.getBoundingClientRect();
      const point = analysisFloatPosition || {{x: innerWidth - box.width - 16, y: 104}};
      analysisFloatPosition = {{
        x: Math.max(8, Math.min(innerWidth - box.width - 8, x ?? point.x)),
        y: Math.max(topLimit, Math.min(innerHeight - box.height - 8, y ?? point.y))
      }};
      details.style.left = analysisFloatPosition.x + 'px';
      details.style.top = analysisFloatPosition.y + 'px';
    }}
    const analysisFloatHandle = document.getElementById('detailTitle');
    analysisFloatHandle.addEventListener('pointerdown', event => {{
      if (!analysisMode || event.button !== 0) return;
      event.preventDefault(); event.stopPropagation();
      const details = document.getElementById('selectionDetails');
      const previousBox = details.getBoundingClientRect();
      uiAnimations.get(details)?.cancel();
      placeAnalysisFloat(previousBox.left, previousBox.top);
      const box = details.getBoundingClientRect();
      analysisFloatDrag = {{id:event.pointerId, x:event.clientX, y:event.clientY, left:box.left, top:box.top}};
      analysisFloatHandle.setPointerCapture(event.pointerId);
    }});
    analysisFloatHandle.addEventListener('pointermove', event => {{
      const drag = analysisFloatDrag;
      if (!drag || drag.id !== event.pointerId) return;
      placeAnalysisFloat(drag.left + event.clientX - drag.x, drag.top + event.clientY - drag.y);
    }});
    ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(type =>
      analysisFloatHandle.addEventListener(type, () => {{ analysisFloatDrag = null; }}));
    analysisFloatHandle.addEventListener('keydown', event => {{
      if (!analysisMode || !['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) return;
      event.preventDefault(); event.stopPropagation();
      const box = document.getElementById('selectionDetails').getBoundingClientRect();
      const step = event.shiftKey ? 40 : 10;
      placeAnalysisFloat(box.left + (event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0),
        box.top + (event.key === 'ArrowUp' ? -step : event.key === 'ArrowDown' ? step : 0));
    }});
    window.addEventListener('resize', () => {{ if (analysisMode) placeAnalysisFloat(); }});
    document.addEventListener('analysisviewchange', () => {{
      document.getElementById('selectionDetails').classList.toggle('analysis-float-hidden', document.querySelector('.app').hidden);
      if (analysisMode && !document.querySelector('.app').hidden) placeAnalysisFloat();
    }});

    document.getElementById('clearAnalysis').addEventListener('click', () => clearSelection());

    function setSideOpen(open) {{
      const toggle = document.getElementById('sideToggle');
      toggle.setAttribute('aria-expanded', String(open));
      toggle.textContent = open ? '收起断面与详情' : '展开断面与详情';
    }}
    document.getElementById('sideToggle').addEventListener('click', event =>
      setSideOpen(event.currentTarget.getAttribute('aria-expanded') === 'false'));
    document.getElementById('timelinePeak').addEventListener('click', () => setTopologyTime(timelinePeakSlot, false));
    document.getElementById('previousEvent').addEventListener('click', () => {{
      const previous = eventWindows.findLast(window => window.end < topologyTimeSlot);
      if (previous) setTopologyTime(previous.start, false);
    }});
    document.getElementById('nextEvent').addEventListener('click', () => {{
      const next = eventWindows.find(window => window.start > topologyTimeSlot);
      if (next) setTopologyTime(next.start, false);
    }});

    function updateEdgeEvidence() {{
      const panel = document.getElementById('edgeEvidence');
      const edge = edgeByName.get(selectedEdgeName);
      panel.hidden = !edge;
      if (!edge) return;
      const time = topologyTimes[topologyTimeSlot], index = topologyTimeIndices[topologyTimeSlot];
      const a = nodeByName.get(edge.a)?.prices[index], b = nodeByName.get(edge.b)?.prices[index];
      const difference = Number.isFinite(a) && Number.isFinite(b) ? b - a : null;
      const price = value => Number.isFinite(value) ? value.toFixed(2) : '—';
      const longest = Math.max(0, ...eventWindows.map(window => window.end - window.start + 1));
      const status = index === 0 && difference !== null ? '起始时点' : index <= 0 || ![a, b, nodeByName.get(edge.a)?.prices[index-1],
        nodeByName.get(edge.b)?.prices[index-1]].every(Number.isFinite)
        ? '缺少前后价格，无法判定' : Object.hasOwn(edge.congestion_by_time || {{}}, time) ? '触发' : '未触发';
      panel.innerHTML = `<p><strong>${{time}} · ${{status}}</strong> <span class="edge-caption">元/MWh</span></p>
        <div class="edge-metrics">
          <div>A · ${{escapeHtml(edge.a)}}<strong>${{price(a)}}</strong></div>
          <div>B · ${{escapeHtml(edge.b)}}<strong>${{price(b)}}</strong></div>
          <div>B − A<strong>${{difference > 0 ? '+' : ''}}${{price(difference)}}</strong></div>
        </div>
        <p class="edge-caption">两端一涨一跌、绝对价差 &gt; ${{gapThresholdApplied}}，全天累计至少 ${{SECTION_MIN_INTERVALS}} 点。</p>
        <p>${{longest ? `累计 ${{edge.intervals}} 点 · 最长连续 ${{longest}} 点` : '该线路未达到全天触发条件'}}</p>`;
      if (edge.maintenance?.length) {{
        const note = document.createElement('p');
        note.className = 'edge-caption';
        note.textContent = '匹配检修：' + edge.maintenance.map(record => `${{record.elementName}} · ${{record.startDate}} 起`).join('；');
        panel.append(note);
      }}
    }}

    function renderSectionList() {{
      const query = document.getElementById('sectionSearch').value.trim().toLowerCase();
      const sort = document.getElementById('sectionSort').value;
      const filtered = sectionEdges.filter(edge =>
        [edge.edge, edge.city_label, edge.group, edge.main_direction, edge.windows].join(' ').toLowerCase().includes(query));
      visibleSectionNames = new Set(filtered.map(edge => edge.edge));
      sectionEdgeLines.forEach((line, name) => line.style.display = visibleSectionNames.has(name) ? '' : 'none');
      resetAllFlowArrows();
      filtered.sort((a, b) => {{
        if (sort === 'gap') return b.max_abs_diff - a.max_abs_diff;
        if (sort === 'duration') return b.intervals - a.intervals;
        return b.severity_score - a.severity_score;
      }});
      const list = document.getElementById('sectionList');
      list.innerHTML = '';
      document.getElementById('visibleCount').textContent = `${{filtered.length}} 条`;
      const filterCount = document.getElementById('mapFilterCount');
      filterCount.hidden = !query;
      filterCount.textContent = `筛选后 ${{filtered.length}} 条`;
      if (!filtered.length) {{
        list.innerHTML = '<div class="empty-list">没有匹配的断面</div>';
        return;
      }}
      filtered.forEach(edge => {{
        const button = document.createElement('button');
        button.type = 'button';
        button.className = `section-item${{(analysisMode ? analysisSelections.has('edge:' + edge.edge) : edge.edge === selectedEdgeName) ? ' active' : ''}}`;
        button.dataset.edge = edge.edge;
        const windows = String(edge.windows || '').split(';').map(value => value.trim()).filter(Boolean);
        const label = windows.slice(0,2).join('、') + (windows.length > 2 ? ` 等 ${{windows.length}} 段` : '');
        button.title = windows.join('、');
        button.innerHTML = `<div class="item-top"><span>${{escapeHtml(edge.edge)}}</span><span class="item-gap">峰值 ${{edge.max_abs_diff.toFixed(2)}} <small>元/MWh</small></span></div>
          <div class="item-context"><span>${{escapeHtml(label)}}</span><span>${{edge.intervals}} 点</span>
          ${{edge.maintenance?.length ? `<span>检修 ${{edge.maintenance.length}}</span>` : ''}}</div>`;
        button.setAttribute('aria-pressed', String(button.classList.contains('active')));
        button.addEventListener('click', () => {{
          const line = edgeLines.get(edge.edge);
          if (!line) return;
          selectEdge(edge, line);
          if (analysisMode) return;
          const slot = topologyTimes.indexOf(edge.max_time);
          if (slot >= 0) setTopologyTime(slot, false);
          const a = nodeByName.get(edge.a), b = nodeByName.get(edge.b);
          autoFitMap = false;
          view.x = mapCanvas.width / 2 - (a.x + b.x) / 2 * view.scale;
          view.y = mapCanvas.height / 2 - (a.y + b.y) / 2 * view.scale;
          applyView(220);
          if (window.innerWidth <= 920) document.getElementById('detailTitle').scrollIntoView({{block:'nearest'}});
        }});
        list.appendChild(button);
      }});
    }}

    document.getElementById('sectionSearch').addEventListener('input', renderSectionList);
    document.getElementById('sectionSort').addEventListener('change', renderSectionList);
    document.getElementById('toggleFlow').addEventListener('click', event => {{
      flowVisible = !flowVisible;
      event.currentTarget.setAttribute('aria-pressed', String(flowVisible));
      flowArrowsG.classList.toggle('is-hidden', !flowVisible);
      if (flowVisible) resetAllFlowArrows();
      syncFlowMotion();
    }});
    function setTopologyTime(slot, reveal = true) {{
      if (topologyTimeFrame) {{ cancelAnimationFrame(topologyTimeFrame); topologyTimeFrame=0; }}
      const nextSlot = Math.max(0, Math.min(95, Math.round(Number(slot) || 0)));
      if (nextSlot === lastTopologyDisplay && (!reveal || flowVisible)) return;
      lastTopologyDisplay = nextSlot;
      topologyTimeSlot = nextSlot;
      const time = topologyTimes[topologyTimeSlot];
      if (analysisMode && analysisSelections.size) updateAnalysisReadout(topologyTimeIndices[topologyTimeSlot]);
      const slider = document.getElementById('topologyTime');
      slider.value = String(topologyTimeSlot);
      updateTimelineReadout();

      slider.parentElement.style.setProperty('--time-progress', String(topologyTimeSlot / 95));
      slider.setAttribute('aria-valuetext', time);
      document.getElementById('topologyTimeLabel').textContent = time;
      document.getElementById('mapTimeContext').textContent = `时点 ${{time}}`;
      syncTimeAxisLabels(slider, document.getElementById('topologyTimeLabel'), topologyTimeSlot);
      if (nodePriceHover) {{
        const {{node, edge, element, clientX, clientY}} = nodePriceHover;
        showNodePriceTooltip(node, element, clientX, clientY, edge);
      }}
      if (reveal) {{
        flowVisible = true;
        document.getElementById('toggleFlow').setAttribute('aria-pressed', 'true');
        flowArrowsG.classList.remove('is-hidden');
        syncFlowMotion();
      }}
      resetAllFlowArrows();
    }}
    let pendingTopologySlot = null, topologyTimeFrame = 0;
    document.getElementById('topologyTime').addEventListener('input', event => {{
      pendingTopologySlot = Number(event.target.value);
      if (topologyTimeFrame) return;
      topologyTimeFrame = requestAnimationFrame(() => {{
        topologyTimeFrame = 0;
        setTopologyTime(pendingTopologySlot);
      }});
    }});
    setTopologyTime(0, false);
    syncFlowMotion();
    const nodeSearch = document.getElementById('nodeSearch');
    function matchingNodes() {{
      const query = nodeSearch.value.trim().toLowerCase();
      return query ? DATA.nodes.filter(node => [node.name, node.region].join(' ').toLowerCase().includes(query)) : [];
    }}
    let committedNodeQuery = '';
    function commitNodeSearch(force = false) {{
      const query = nodeSearch.value.trim().toLowerCase();
      if (!force && query === committedNodeQuery) return;
      committedNodeQuery = query;
      const matches = matchingNodes(), names = new Set(matches.map(node => node.name));
      nodeGroups.forEach((group, name) => {{
        group.classList.toggle('search-match', names.has(name));
        group.classList.toggle('search-dimmed', Boolean(query) && !names.has(name));
      }});
      nodeLabelItems.forEach(item => item.label.classList.toggle('search-match', names.has(item.node.name)));
      const node = matches[0], group = node ? nodeGroups.get(node.name) : null;
      if (!node || !group) return;
      if (!analysisMode || !analysisSelections.has('node:' + node.name)) selectNode(node, group);
      autoFitMap = false;
      view.scale = 2.6;
      view.x = mapCanvas.width / 2 - node.x * view.scale;
      view.y = mapCanvas.height / 2 - node.y * view.scale;
      applyView(220);
    }}
    nodeSearch.addEventListener('input', () => {{ if (!nodeSearch.value.trim()) commitNodeSearch(); }});
    nodeSearch.addEventListener('blur', () => commitNodeSearch());
    nodeSearch.addEventListener('keydown', event => {{
      if (event.key !== 'Enter' || event.isComposing) return;
      event.preventDefault();
      commitNodeSearch(true);
    }});
    renderSectionList();

    // 价差阈值：在网页内实时重算断面判定，不必重新生成文件。
    const DEFAULT_GAP_THRESHOLD = Number.isFinite(Number(DATA.metadata.threshold))
      ? Number(DATA.metadata.threshold) : 80;
    const SECTION_MIN_INTERVALS = Number(DATA.metadata.min_section_intervals) || 4;
    const gapThresholdInput = document.getElementById('gapThreshold');
    const gapThresholdCount = document.getElementById('thresholdCount');
    let gapThresholdApplied = DEFAULT_GAP_THRESHOLD;
    let gapThresholdTimer = 0;

    function isPriceValue(value) {{
      return typeof value === 'number' && Number.isFinite(value);
    }}

    function sectionWindows(records) {{
      const indexes = records.map(record => record.index).sort((a, b) => a - b);
      const bounds = [];
      let start = indexes[0], previous = indexes[0];
      indexes.slice(1).forEach(index => {{
        if (index === previous + 1) {{ previous = index; return; }}
        bounds.push([start, previous]);
        start = previous = index;
      }});
      bounds.push([start, previous]);
      return bounds.map(([begin, end]) => begin === end
        ? DATA.time_headers[begin] : `${{DATA.time_headers[begin]}}-${{DATA.time_headers[end]}}`).join('; ');
    }}

    // Same rule as src/analyze_500kv_section_gaps.py: opposite moves, |gap| > threshold,
    // and at least MIN_SECTION_INTERVALS triggering points accumulated over the day.
    function edgeSectionStats(edge, threshold) {{
      const a = nodeByName.get(edge.a), b = nodeByName.get(edge.b);
      if (!a || !b) return null;
      const records = [];
      for (let index = 1; index < DATA.time_headers.length; index++) {{
        const priceA = a.prices[index], priceB = b.prices[index];
        const previousA = a.prices[index - 1], previousB = b.prices[index - 1];
        if (![priceA, priceB, previousA, previousB].every(isPriceValue)) continue;
        if ((priceA - previousA) * (priceB - previousB) >= 0) continue;
        const difference = priceB - priceA, absDiff = Math.abs(difference);
        if (absDiff <= threshold) continue;
        records.push({{
          index, time: DATA.time_headers[index], absDiff,
          low: difference > 0 ? edge.a : edge.b,
          high: difference > 0 ? edge.b : edge.a,
          direction: difference > 0 ? `${{edge.a}}->${{edge.b}}` : `${{edge.b}}->${{edge.a}}`
        }});
      }}
      if (records.length < SECTION_MIN_INTERVALS) return null;
      const maxRecord = records.reduce((best, record) => record.absDiff > best.absDiff ? record : best, records[0]);
      const counts = new Map();
      records.forEach(record => counts.set(record.direction, (counts.get(record.direction) || 0) + 1));
      const mainDirection = [...counts.entries()]
        .sort((x, y) => (y[1] - x[1]) || (x[0] < y[0] ? 1 : -1))[0][0];
      const congestion = {{}};
      records.forEach(record => {{ congestion[record.time] = record.absDiff; }});
      return {{
        intervals: records.length,
        windows: sectionWindows(records),
        maxAbsDiff: maxRecord.absDiff,
        maxTime: maxRecord.time,
        maxLow: maxRecord.low,
        maxHigh: maxRecord.high,
        mainDirection,
        directionCounts: [...counts.entries()].sort((x, y) => x[0] < y[0] ? -1 : 1)
          .map(([direction, count]) => `${{direction}}:${{count}}`).join('; '),
        congestion
      }};
    }}

    function refreshEdgeStyles() {{
      DATA.edges.forEach(edge => {{
        const line = edgeLines.get(edge.edge);
        if (!line) return;
        line.classList.toggle('section', edge.is_section);
        line.setAttribute('stroke', severityColor(edge.severity));
        line.setAttribute('stroke-width', edge.is_section ? String(4.8 + edge.severity * 4.4) : '1.1');
        line.style.display = '';
        const hit = edgeHitLines.get(edge.edge);
        if (!hit) return;
        hit.classList.toggle('section-hit', edge.is_section);
        hit.setAttribute('aria-label', edge.is_section
          ? `${{edge.edge}}，最大价差 ${{edge.max_abs_diff.toFixed(0)}} 元每兆瓦时`
          : `${{edge.edge}}，500千伏拓扑线路`);
        if (edge.maintenance?.length) hit.setAttribute('aria-label',
          `${{hit.getAttribute('aria-label')}}，${{edge.maintenance.map(record => record.label).join('；')}}`);
      }});
      sectionEdgeLines.clear();
      DATA.edges.filter(edge => edge.is_section)
        .forEach(edge => sectionEdgeLines.set(edge.edge, edgeLines.get(edge.edge)));
    }}

    function refreshBlockedNodes() {{
      const blockedNames = new Set();
      DATA.edges.filter(edge => edge.is_section)
        .forEach(edge => {{ blockedNames.add(edge.a); blockedNames.add(edge.b); }});
      let changed = false;
      DATA.nodes.forEach(node => {{
        const blocked = blockedNames.has(node.name);
        if (node.blocked === blocked) return;
        node.blocked = blocked;
        changed = true;
        const circle = nodeCircles.get(node.name);
        if (circle) {{
          const region = regionData.find(item => item.name === node.region);
          circle.setAttribute('r', blocked ? 7.2 : (node.prices.length ? 3.4 : 2.8));
          circle.setAttribute('class', blocked ? 'node blocked' : (node.prices.length ? 'node' : 'node missing'));
          circle.setAttribute('stroke', blocked ? '#a40012' : (region?.color || '#9aabbc'));
        }}
        nodeLabelItems.filter(item => item.node === node)
          .forEach(item => item.label.classList.toggle('blocked-label', blocked));
      }});
      if (!changed) return;
      layoutNodeLabels();
      if (autoFitMap) fitMap(); else applyView();
    }}

    function refreshFlowSectionStyles() {{
      DATA.edges.forEach(edge => {{
        const item = flowArrowItems.get(edge.edge);
        if (!item) return;
        item.group.classList.toggle('section-flow', edge.is_section);
        item.group.classList.toggle('non-section-flow', !edge.is_section);
        item.direction = '';
        item.time = '';
      }});
      resetAllFlowArrows();
    }}

    function updateThresholdCount(count) {{
      if (gapThresholdCount) gapThresholdCount.textContent = `${{count}} 条断面`;
    }}

    function applyGapThreshold(threshold) {{
      const value = Number.isFinite(threshold) ? Math.max(0, threshold) : DEFAULT_GAP_THRESHOLD;
      if (value === gapThresholdApplied) return;
      gapThresholdApplied = value;
      DATA.edges.forEach(edge => {{
        const stats = edgeSectionStats(edge, value);
        edge.is_section = Boolean(stats);
        edge.intervals = stats ? stats.intervals : 0;
        edge.windows = stats ? stats.windows : '';
        edge.max_abs_diff = stats ? stats.maxAbsDiff : 0;
        edge.max_time = stats ? stats.maxTime : '';
        edge.max_low = stats ? stats.maxLow : '';
        edge.max_high = stats ? stats.maxHigh : '';
        edge.main_direction = stats ? stats.mainDirection : '';
        edge.direction_counts = stats ? stats.directionCounts : '';
        edge.detail_count = stats ? stats.intervals : 0;
        edge.congestion_by_time = stats ? stats.congestion : {{}};
        edge.gap_severity = 0;
        edge.interval_severity = 0;
        edge.severity = 0;
        edge.severity_score = 0;
      }});
      const flagged = DATA.edges.filter(edge => edge.is_section);
      const gapValues = flagged.map(edge => edge.max_abs_diff);
      const intervalValues = flagged.map(edge => edge.intervals);
      const normalize = (score, values) => (!values.length || Math.max(...values) === Math.min(...values))
        ? 1 : (score - Math.min(...values)) / (Math.max(...values) - Math.min(...values));
      flagged.forEach(edge => {{
        edge.gap_severity = normalize(edge.max_abs_diff, gapValues);
        edge.interval_severity = normalize(edge.intervals, intervalValues);
        edge.severity = edge.severity_score = .15 + .85 * (edge.gap_severity + edge.interval_severity) / 2;
      }});
      sectionEdges = flagged;
      refreshEdgeStyles();
      refreshBlockedNodes();
      refreshTimelineBand();
      renderSectionList();
      refreshFlowSectionStyles();
      updateThresholdCount(flagged.length);
    }}

    function readGapThreshold() {{
      const value = Number(gapThresholdInput.value);
      return gapThresholdInput.value.trim() === '' || !Number.isFinite(value) || value < 0 ? null : value;
    }}

    gapThresholdInput.addEventListener('input', () => {{
      clearTimeout(gapThresholdTimer);
      gapThresholdTimer = setTimeout(() => {{
        const value = readGapThreshold();
        if (value !== null) applyGapThreshold(value);
      }}, 140);
    }});
    gapThresholdInput.addEventListener('change', () => {{
      clearTimeout(gapThresholdTimer);
      const value = readGapThreshold();
      if (value === null) {{ gapThresholdInput.value = String(gapThresholdApplied); return; }}
      applyGapThreshold(value);
    }});
    gapThresholdInput.addEventListener('keydown', event => {{
      if (event.key !== 'Enter') return;
      event.preventDefault();
      gapThresholdInput.blur();
    }});
    document.getElementById('gapThresholdReset').addEventListener('click', () => {{
      gapThresholdInput.value = String(DEFAULT_GAP_THRESHOLD);
      applyGapThreshold(DEFAULT_GAP_THRESHOLD);
    }});
    updateThresholdCount(sectionEdges.length);

    function attachPriceCrosshair(svg, options) {{
      const {{ series, x, y, count, margin, width, height, make, onIndexChange, onLeave }} = options;
      if (!count || !series.length) return;
      const plotLeft = margin.left;
      const plotRight = width - margin.right;
      const plotTop = margin.top;
      const plotBottom = height - margin.bottom;
      const tooltipWidth = series.length > 1 ? 188 : 150;
      const tooltipHeight = 25 + series.length * 16;

      const layer = make('g', {{ class: 'price-crosshair', visibility: 'hidden', 'pointer-events': 'none' }});
      const guide = make('line', {{
        y1: plotTop,
        y2: plotBottom,
        stroke: '#60758a',
        'stroke-width': 1.2,
        'stroke-dasharray': '4 4',
        'vector-effect': 'non-scaling-stroke'
      }});
      layer.appendChild(guide);

      const markers = series.map(item => {{
        const marker = make('circle', {{
          r: 4.2,
          fill: item.color,
          stroke: '#ffffff',
          'stroke-width': 1.8,
          'vector-effect': 'non-scaling-stroke'
        }});
        layer.appendChild(marker);
        return marker;
      }});

      const tooltip = make('g', {{ class: 'price-crosshair-tooltip' }});
      if (options.tooltip === false) tooltip.setAttribute('display', 'none');
      tooltip.appendChild(make('rect', {{
        width: tooltipWidth,
        height: tooltipHeight,
        rx: 6,
        fill: 'var(--panel)',
        stroke: 'var(--line)',
        'stroke-width': 1,
        opacity: .96
      }}));
      const timeText = make('text', {{ x: 8, y: 15, 'font-size': 10, 'font-weight': 700, fill: 'var(--ink)' }});
      tooltip.appendChild(timeText);
      const valueTexts = series.map((item, seriesIndex) => {{
        const text = make('text', {{ x: 8, y: 31 + seriesIndex * 16, 'font-size': 10, fill: item.color }});
        tooltip.appendChild(text);
        return text;
      }});
      layer.appendChild(tooltip);
      svg.appendChild(layer);

      function showIndex(index) {{
        const safeIndex = Math.max(0, Math.min(count - 1, index));
        const guideX = x(safeIndex);
        guide.setAttribute('x1', guideX);
        guide.setAttribute('x2', guideX);
        timeText.textContent = `时间：${{DATA.time_headers[safeIndex] || String(safeIndex + 1)}}`;
        series.forEach((item, seriesIndex) => {{
          const value = item.prices[safeIndex];
          valueTexts[seriesIndex].textContent = `${{item.name}}：${{typeof value === 'number' ? value.toFixed(2) + ' 元/MWh' : '暂无'}}`;
          if (typeof value === 'number') {{
            markers[seriesIndex].setAttribute('cx', guideX);
            markers[seriesIndex].setAttribute('cy', y(value));
            markers[seriesIndex].removeAttribute('display');
          }} else {{
            markers[seriesIndex].setAttribute('display', 'none');
          }}
        }});
        const tooltipX = guideX + tooltipWidth + 10 > plotRight
          ? Math.max(plotLeft, guideX - tooltipWidth - 10)
          : guideX + 10;
        tooltip.setAttribute('transform', `translate(${{tooltipX}} ${{plotTop + 6}})`);
        layer.setAttribute('visibility', 'visible');
        onIndexChange?.(safeIndex);
      }}

      function showFromPointer(event) {{
        const bounds = svg.getBoundingClientRect();
        const localX = (event.clientX - bounds.left) / bounds.width * width;
        const ratio = (Math.max(plotLeft, Math.min(plotRight, localX)) - plotLeft) / (plotRight - plotLeft || 1);
        const index = Math.round(ratio * (count - 1));
        showIndex(index);
        options.onPointer?.(event, index);
      }}

      const hit = make('rect', {{
        class: 'price-crosshair-hit',
        x: plotLeft,
        y: plotTop,
        width: plotRight - plotLeft,
        height: plotBottom - plotTop,
        fill: 'transparent',
        'pointer-events': 'all'
      }});
      hit.addEventListener('wheel', event => {{
        if (options.onPointer !== showAnalysisTooltip) return;
        const tooltip = document.getElementById('analysisLegend');
        if (tooltip.hidden || tooltip.scrollHeight <= tooltip.clientHeight) return;
        event.preventDefault(); event.stopPropagation();
        tooltip.scrollTop += event.deltaY;
      }}, {{passive:false}});
      hit.addEventListener('pointerenter', showFromPointer);
      hit.addEventListener('pointermove', showFromPointer);
      hit.addEventListener('pointerdown', showFromPointer);
      hit.addEventListener('pointerleave', () => {{
        layer.setAttribute('visibility', 'hidden');
        onLeave?.();
      }});
      svg.appendChild(hit);
    }}

    function setChartMessage(message) {{
      const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      text.setAttribute('x', '180'); text.setAttribute('y', '140');
      text.setAttribute('text-anchor', 'middle'); text.setAttribute('font-size', '12');
      text.setAttribute('fill', 'var(--muted)'); text.textContent = message;
      document.getElementById('priceChart').replaceChildren(text);
    }}

    function drawNodeChart(node) {{
      document.getElementById('sourceText').textContent = '';
      const svg = document.getElementById('priceChart');
      svg.innerHTML = '';
      const width = 360, height = 280;
      const margin = {{ left: 48, right: 12, top: 24, bottom: 34 }};
      const points = node.prices.map((value, index) => ({{ value, index }})).filter(point => typeof point.value === 'number');
      if (!points.length) {{
        const message = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        message.setAttribute('x', width / 2); message.setAttribute('y', height / 2);
        message.setAttribute('text-anchor', 'middle'); message.setAttribute('fill', '#8296ad');
        message.textContent = '该节点缺少电价数据'; svg.appendChild(message);
        return;
      }}
      const values = points.map(point => point.value);
      const min = Math.min(...values), max = Math.max(...values);
      const count = Math.max(DATA.time_headers.length, node.prices.length, 2);
      const x = index => margin.left + index / (count - 1) * (width - margin.left - margin.right);
      const y = value => margin.top + (max - value) / (max - min || 1) * (height - margin.top - margin.bottom);
      const make = (tag, attrs) => {{
        const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.entries(attrs).forEach(([key, value]) => element.setAttribute(key, value));
        return element;
      }};
      for (let step = 0; step <= 4; step++) {{
        const gridY = margin.top + step / 4 * (height - margin.top - margin.bottom);
        svg.appendChild(make('line', {{ x1:margin.left, y1:gridY, x2:width-margin.right, y2:gridY, stroke:'#27445b', 'stroke-width':1 }}));
        const value = max - step / 4 * (max - min);
        const label = make('text', {{ x:margin.left-7, y:gridY+3, 'text-anchor':'end', 'font-size':9, fill:'#8296ad' }});
        label.textContent = Math.round(value); svg.appendChild(label);
      }}
      const areaPath = points.map((point, index) => `${{index ? 'L' : 'M'}} ${{x(point.index).toFixed(1)}} ${{y(point.value).toFixed(1)}}`).join(' ');
      const fillPath = `${{areaPath}} L ${{x(points.at(-1).index).toFixed(1)}} ${{height-margin.bottom}} L ${{x(points[0].index).toFixed(1)}} ${{height-margin.bottom}} Z`;
      svg.appendChild(make('path', {{ d:fillPath, fill:'rgba(52,183,255,.13)' }}));
      svg.appendChild(make('path', {{ d:areaPath, fill:'none', stroke:'#168ac0', 'stroke-width':2.8, 'stroke-linejoin':'round' }}));
      const tickIndices = [0, Math.round((count-1)/4), Math.round((count-1)/2), Math.round((count-1)*3/4), count-1];
      tickIndices.forEach(index => {{
        const label = make('text', {{ x:x(index), y:height-11, 'text-anchor':'middle', 'font-size':9, fill:'#8296ad' }});
        label.textContent = DATA.time_headers[index] || String(index + 1); svg.appendChild(label);
      }});
      const last = points.at(-1);
      svg.appendChild(make('circle', {{ cx:x(last.index), cy:y(last.value), r:4, fill:'#168ac0', stroke:'#07111f', 'stroke-width':2 }}));
      attachPriceCrosshair(svg, {{
        series: [{{ name: node.name, color: '#168ac0', prices: node.prices }}],
        x, y, count, margin, width, height, make
      }});

    }}

    function drawChart(a, b, edge, comparisonSeries = null) {{
      const series = comparisonSeries || [
        {{ name:a.name, color:'#1261d1', prices:a.prices }},
        {{ name:b.name, color:'#e02020', prices:b.prices }}
      ];
      const svg = document.getElementById('priceChart');
      svg.innerHTML = '';
      const width = 360, height = 280;
      const margin = {{ left: 42, right: 20, top: 18, bottom: 34 }};
      const values = series.flatMap(item => item.prices).filter(isPriceValue);
      if (!values.length) {{
        setChartMessage('缺少节点电价曲线');
        return;
      }}
      const min = Math.min(...values, -50);
      const max = Math.max(...values);
      const x = i => margin.left + i / Math.max(1, DATA.time_headers.length - 1) * (width - margin.left - margin.right);
      const y = v => margin.top + (max - v) / (max - min || 1) * (height - margin.top - margin.bottom);
      const make = (tag, attrs) => {{
        const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
        Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
        return el;
      }};
      for (let t = 0; t <= 4; t++) {{
        const gy = margin.top + t / 4 * (height - margin.top - margin.bottom);
        svg.appendChild(make('line', {{ x1: margin.left, y1: gy, x2: width - margin.right, y2: gy, stroke: '#e1e8ef', 'stroke-width': 1 }}));
      }}
      svg.appendChild(make('line', {{ x1: margin.left, y1: margin.top, x2: margin.left, y2: height - margin.bottom, stroke: '#9aa8b5' }}));
      svg.appendChild(make('line', {{ x1: margin.left, y1: height - margin.bottom, x2: width - margin.right, y2: height - margin.bottom, stroke: '#9aa8b5' }}));

      function pathFor(prices) {{
        let drawing = false;
        return prices.map((value, index) => {{
          if (typeof value !== 'number') {{ drawing = false; return ''; }}
          const command = drawing ? 'L' : 'M';
          drawing = true;
          return `${{command}} ${{x(index).toFixed(1)}} ${{y(value).toFixed(1)}}`;
        }}).filter(Boolean).join(' ');
      }}
      series.forEach(item => svg.appendChild(make('path', {{
        d:pathFor(item.prices), fill:'none', stroke:item.color, 'stroke-width':2.8,
        'data-series':item.name
      }})));

      const ticks = [['00:00', 0], ['06:00', 24], ['12:00', 48], ['18:00', 72], ['23:45', 95]];
      ticks.forEach(([label, idx]) => {{
        const tx = x(idx);
        svg.appendChild(make('line', {{ x1: tx, y1: height - margin.bottom, x2: tx, y2: height - margin.bottom + 4, stroke: '#9aa8b5' }}));
        const text = make('text', {{ x: tx, y: height - 12, 'text-anchor': 'middle', 'font-size': 10, fill: '#657487' }});
        text.textContent = label;
        svg.appendChild(text);
      }});
      [min, max].forEach((val, idx) => {{
        const text = make('text', {{ x: margin.left - 8, y: y(val) + 3, 'text-anchor': 'end', 'font-size': 10, fill: '#657487' }});
        text.textContent = Math.round(val);
        svg.appendChild(text);
      }});

      attachPriceCrosshair(svg, {{
        series, tooltip: !comparisonSeries,
        onPointer: comparisonSeries ? showAnalysisTooltip : null,
        x, y, count: DATA.time_headers.length, margin, width, height, make,
        onIndexChange: index => {{
          const slot = topologyTimes.indexOf(DATA.time_headers[index]);
          if (slot >= 0) setTopologyTime(slot, false);
        }},
        onLeave: () => {{
          if (edge) resetFlowArrow(edge);
          if (comparisonSeries) hideAnalysisTooltip();
        }}
      }});

      document.getElementById('sourceText').textContent = '';
    }}

    function escapeHtml(text) {{
      return String(text).replace(/[&<>"']/g, ch => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[ch]));
    }}

    clearSelection();
  </script>
  {VIEW_HTML}
  <script>{curve_js}</script>
  <script>{maintenance_js}</script>
</body>
</html>
"""
