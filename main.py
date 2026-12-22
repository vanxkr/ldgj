#!/usr/bin/env python3
"""
娄底公交实时看板 V13（Railway 部署版）
================================
- 环境变量:
    SESSION_ID  上游会话 ID (必填，从 H5 抓包获取)
    PORT        监听端口 (Railway 自动注入，本地默认 12346)
    HOST        监听地址 (默认 0.0.0.0)
- 新增 /health 端点，用于 Railway 健康检查 / UptimeRobot 保活
- 其余功能同 V12
"""
import os
import time
import json
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI(title="Loudi Bus 实时看板")

BUS_QUERY_UPSTREAM = "https://www.loudigj.cn/WebApi/bus_query.aspx"
SERVICE_UPSTREAM = "http://222.243.55.6:7115/service.aspx"

USER_ID = os.environ.get("USER_ID", "33554778")
SESSION_ID = os.environ.get(
    "SESSION_ID",
    "akcwSTJ3amlabWI0SVIyS2RvdHdENlJNTUNQVUlCMDc.",
)

# 启动信息
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "12346"))


async def call_api(cmd: str, content: dict, upstream: str) -> dict:
    req = {
        "head": {
            "cmd": cmd,
            "server_id": "222.243.55.6",
            "user_id": USER_ID,
            "session_id": SESSION_ID,
            "version": "android:2.23",
            "isCompress": False,
        },
        "content": content,
    }
    req_str = json.dumps(req, ensure_ascii=False, separators=(",", ":"))
    url = f"{upstream}?req={quote(req_str, safe='')}"
    async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


@app.get("/health")
async def health():
    """健康检查 / 保活端点"""
    return {
        "status": "ok",
        "ts": int(time.time() * 1000),
        "session_id_set": bool(SESSION_ID),
    }


@app.get("/api/lines")
async def api_lines(q: str = ""):
    try:
        data = await call_api(
            "search_lines", {"text": q}, upstream=BUS_QUERY_UPSTREAM,
        )
        head = data.get("head", {})
        if str(head.get("result_code")) != "200":
            return JSONResponse(
                {"error": f"upstream: {head.get('describle', 'unknown')}",
                 "raw_head": head},
                status_code=502,
            )
        raw = data.get("content", {}).get("data", "[]")
        items = json.loads(raw) if isinstance(raw, str) else raw

        def sort_key(it):
            num = "".join(c for c in (it.get("name") or "") if c.isdigit())
            return (int(num) if num else 9999, it.get("name") or "")

        items.sort(key=sort_key)
        return {"items": items, "fetched_at": int(time.time() * 1000)}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)


@app.get("/api/line/{line_id}/stations")
async def api_line_stations(line_id: str, type: int = Query(1, ge=1, le=2)):
    try:
        data = await call_api(
            "get_stationinfo_by_line",
            {"lineid": int(line_id), "type": type},
            upstream=SERVICE_UPSTREAM,
        )
        content = data.get("content", {})
        items = content.get("items", [])
        last_station_id = ""
        if items:
            last_item = max(items, key=lambda x: int(x["seq"]))
            last_station_id = last_item["stationid"]
        points = [
            {"seq": int(it["seq"]), "name": it["name"],
             "lat": float(it["lat"]), "lon": float(it["lon"]),
             "stationid": it["stationid"]}
            for it in items
        ]
        mapping = {int(it["seq"]): it["name"] for it in items}
        return {"items": items, "mapping": mapping, "points": points,
                "last_station_id": last_station_id,
                "fetched_at": int(time.time() * 1000)}
    except Exception as e:
        return JSONResponse(
            {"error": str(e), "items": [], "points": [],
             "mapping": {}, "last_station_id": ""},
            status_code=502,
        )


@app.get("/api/line/{line_id}/vehicles")
async def api_line_vehicles(line_id: str, last_station_id: str):
    try:
        data = await call_api(
            "get_Line_Vehicles",
            {"line_id": int(line_id),
             "last_station_id": last_station_id,
             "nuv": int(time.time() * 1000)},
            upstream=SERVICE_UPSTREAM,
        )
        content = data.get("content", {})
        if str(content.get("result")) != "200":
            return JSONResponse(
                {"error": f"upstream result={content.get('result')}"},
                status_code=502,
            )
        return {"items": content.get("items", []),
                "fetched_at": int(time.time() * 1000)}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>娄底公交实时</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<style>
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body { margin: 0; padding: 0; height: 100%; overflow: hidden; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    background: #f2f4f7; color: #222;
  }
  .view { display: none; height: 100%; flex-direction: column; }
  .view.active { display: flex; }

  .home-header {
    padding: 12px 16px 10px; background: #fff;
    box-shadow: 0 1px 3px rgba(0,0,0,.08); z-index: 10; flex-shrink: 0;
  }
  .home-header h1 { font-size: 18px; margin: 0 0 10px; }
  .search-box {
    width: 100%; padding: 10px 12px; border: 1px solid #ddd;
    border-radius: 8px; font-size: 15px; outline: none; -webkit-appearance: none;
  }
  .search-box:focus { border-color: #1677ff; }

  #lines-list {
    flex: 1; overflow-y: auto; padding: 8px 12px; -webkit-overflow-scrolling: touch;
  }
  .line-item {
    background: #fff; border-radius: 10px; padding: 12px 14px; margin-bottom: 8px;
    cursor: pointer; box-shadow: 0 1px 2px rgba(0,0,0,.06);
    display: flex; align-items: center; gap: 12px; transition: transform .05s;
  }
  .line-item:active { transform: scale(.99); opacity: .75; }
  .line-name {
    font-size: 17px; font-weight: 600; color: #1677ff;
    min-width: 68px; flex-shrink: 0;
  }
  .line-meta {
    flex: 1; font-size: 12px; color: #666; line-height: 1.6; min-width: 0;
  }
  .line-meta .route {
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .line-meta .times { color: #999; font-size: 11px; margin-top: 2px; }

  .detail-toolbar {
    padding: 8px 12px; background: #fff; display: flex; align-items: center;
    gap: 8px; box-shadow: 0 1px 3px rgba(0,0,0,.08); z-index: 1000;
    flex-shrink: 0; flex-wrap: wrap;
  }
  .detail-toolbar button {
    padding: 6px 10px; border: none; border-radius: 6px; font-size: 13px;
    cursor: pointer; background: #1677ff; color: #fff; white-space: nowrap;
  }
  .detail-toolbar button.ghost {
    background: #fff; color: #1677ff; border: 1px solid #1677ff;
  }
  .detail-toolbar button:active { opacity: .7; }
  .line-title {
    flex: 1; font-size: 15px; font-weight: 600; text-align: center;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 60px;
  }
  .detail-toolbar select {
    padding: 6px 22px 6px 8px; border: 1px solid #ddd; border-radius: 6px;
    font-size: 13px; background: #fff; max-width: 200px;
    -webkit-appearance: none; appearance: none;
    background-image: url("data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M0 0l5 6 5-6z' fill='%23666'/%3E%3C/svg%3E");
    background-repeat: no-repeat; background-position: right 8px center;
  }
  .detail-meta {
    padding: 4px 12px; font-size: 11px; color: #888;
    background: #fff; flex-shrink: 0; border-top: 1px solid #f0f0f0;
  }
  .detail-container { flex: 1; display: flex; min-height: 0; overflow: hidden; }
  #map { position: relative; z-index: 1; background: #e5e5e5; }
  #vehicles-panel {
    background: #f2f4f7; overflow-y: auto; padding: 8px;
    -webkit-overflow-scrolling: touch;
  }

  @media (orientation: portrait) {
    .detail-container { flex-direction: column; }
    #map { flex: 1; min-height: 200px; }
    #vehicles-panel {
      flex-shrink: 0; max-height: 42vh; border-top: 1px solid #e0e0e0;
    }
  }
  @media (orientation: landscape) {
    .detail-container { flex-direction: row; }
    #map { flex: 1; min-width: 200px; }
    #vehicles-panel {
      flex-shrink: 0; width: min(320px, 38%);
      max-height: none; border-left: 1px solid #e0e0e0;
    }
    .line-title { font-size: 14px; }
  }

  .vehicle-card {
    background: #fff;
    border-radius: 8px;
    padding: 8px 10px;
    margin-bottom: 6px;
    box-shadow: 0 1px 2px rgba(0,0,0,.06);
    font-size: 13px;
    cursor: pointer;
    transition: transform .05s;
  }
  .vehicle-card:active { transform: scale(.99); }

  .vc-line {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    white-space: nowrap;
  }
  .vc-line > * { flex-shrink: 0; }

  .vcode-chip {
    display: inline-block;
    padding: 2px 9px;
    border-radius: 10px;
    color: #fff;
    font-weight: 600;
    font-size: 12px;
    line-height: 1.4;
    box-shadow: 0 1px 2px rgba(0,0,0,.15);
  }
  .badge {
    display: inline-block;
    padding: 1px 7px;
    border-radius: 10px;
    font-size: 11px;
    font-weight: 500;
  }
  .badge.green { background: #e6f7e6; color: #1a8a3a; }
  .badge.gray { background: #eee; color: #666; }

  .vc-speed {
    color: #666;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }
  .vc-next {
    flex: 1 1 auto;
    min-width: 0;
    text-align: right;
    font-weight: 500;
    color: #222;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .empty { color: #999; text-align: center; padding: 20px; font-size: 13px; }
  .error-box {
    color: #c33; background: #fee; padding: 8px 10px; margin: 8px;
    border-radius: 6px; font-size: 12px; word-break: break-all;
  }
  .vehicle-marker { background: transparent; border: none; }
  .leaflet-popup-content { margin: 8px 12px; font-size: 13px; }
  .station-tooltip {
    background: rgba(255,255,255,.95); border: 1px solid #ddd;
    font-size: 11px; padding: 1px 5px; border-radius: 3px;
  }
</style>
</head>
<body>

<div id="home-view" class="view active">
  <div class="home-header">
    <h1>娄底公交 · 实时看板</h1>
    <input type="text" class="search-box" id="search-input"
           placeholder="搜索线路，如 3路 / 168路" autocomplete="off">
  </div>
  <div id="lines-list"><div class="empty">加载中…</div></div>
</div>

<div id="detail-view" class="view">
  <div class="detail-toolbar">
    <button class="ghost" onclick="goHome()">← 返回</button>
    <div class="line-title" id="detail-title">…</div>
    <select id="direction-select" onchange="onDirectionChange()">
      <option value="1">方向 1</option>
      <option value="2">方向 2</option>
    </select>
  </div>
  <div class="detail-meta" id="detail-meta">加载中…</div>
  <div class="detail-container">
    <div id="map"></div>
    <div id="vehicles-panel"><div class="empty">加载中…</div></div>
  </div>
</div>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const PI = Math.PI, a = 6378245.0, ee = 0.00669342162296594323;
function outOfChina(lng, lat) {
  return lng < 72.004 || lng > 137.8347 || lat < 0.8293 || lat > 55.8271;
}
function transformLat(lng, lat) {
  let ret = -100.0 + 2.0*lng + 3.0*lat + 0.2*lat*lat + 0.1*lng*lat + 0.2*Math.sqrt(Math.abs(lng));
  ret += (20.0*Math.sin(6.0*lng*PI) + 20.0*Math.sin(2.0*lng*PI)) * 2.0/3.0;
  ret += (20.0*Math.sin(lat*PI) + 40.0*Math.sin(lat/3.0*PI)) * 2.0/3.0;
  ret += (160.0*Math.sin(lat/12.0*PI) + 320*Math.sin(lat*PI/30.0)) * 2.0/3.0;
  return ret;
}
function transformLng(lng, lat) {
  let ret = 300.0 + lng + 2.0*lat + 0.1*lng*lng + 0.1*lng*lat + 0.1*Math.sqrt(Math.abs(lng));
  ret += (20.0*Math.sin(6.0*lng*PI) + 20.0*Math.sin(2.0*lng*PI)) * 2.0/3.0;
  ret += (20.0*Math.sin(lng*PI) + 40.0*Math.sin(lng/3.0*PI)) * 2.0/3.0;
  ret += (150.0*Math.sin(lng/12.0*PI) + 300.0*Math.sin(lng/30.0*PI)) * 2.0/3.0;
  return ret;
}
function wgs84ToGcj02(lat, lng) {
  if (outOfChina(lng, lat)) return [lat, lng];
  let dLat = transformLat(lng - 105.0, lat - 35.0);
  let dLng = transformLng(lng - 105.0, lat - 35.0);
  const radLat = lat / 180.0 * PI;
  let magic = Math.sin(radLat);
  magic = 1 - ee * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dLat = (dLat * 180.0) / ((a * (1 - ee)) / (magic * sqrtMagic) * PI);
  dLng = (dLng * 180.0) / (a / sqrtMagic * Math.cos(radLat) * PI);
  return [lat + dLat, lng + dLng];
}

const COLOR_PALETTE = [
  '#e53935', '#1e88e5', '#43a047', '#8e24aa',
  '#fb8c00', '#00acc1', '#d81b60', '#6d4c41',
  '#3949ab', '#7cb342', '#f4511e', '#00897b',
  '#5e35b1', '#c62828', '#ad1457', '#2e7d32',
];

const VID_COLOR_STORAGE_KEY = 'loudi_vid_color_map_v2';
let vidColorMap = {};
try {
  const saved = localStorage.getItem(VID_COLOR_STORAGE_KEY);
  if (saved) vidColorMap = JSON.parse(saved);
} catch (e) { vidColorMap = {}; }

function saveVidColorMap() {
  try {
    localStorage.setItem(VID_COLOR_STORAGE_KEY, JSON.stringify(vidColorMap));
  } catch (e) {}
}

function hashIndex(str, n) {
  let h = 5381;
  for (let i = 0; i < str.length; i++) {
    h = ((h << 5) + h + str.charCodeAt(i)) | 0;
  }
  return Math.abs(h) % n;
}

function allocateColor(vid) {
  const key = String(vid);
  if (vidColorMap[key]) return vidColorMap[key];
  const used = new Set(Object.values(vidColorMap));

  const hashCandidate = COLOR_PALETTE[hashIndex(key, COLOR_PALETTE.length)];
  if (!used.has(hashCandidate)) {
    vidColorMap[key] = hashCandidate; saveVidColorMap(); return hashCandidate;
  }
  for (let i = 0; i < COLOR_PALETTE.length; i++) {
    const c = COLOR_PALETTE[i];
    if (!used.has(c)) {
      vidColorMap[key] = c; saveVidColorMap(); return c;
    }
  }
  const fallback = COLOR_PALETTE[hashIndex(key, COLOR_PALETTE.length)];
  vidColorMap[key] = fallback; saveVidColorMap(); return fallback;
}

function vehicleColor(v) {
  return allocateColor(String(v.vid || v.vcode || 'unknown'));
}

let stationsBySeq = {};
function calcNextStation(idx) {
  if (idx === 0) return { seq: 0, name: '起点待发' };
  const nextSeq = idx + 2;
  const nextStation = stationsBySeq[nextSeq];
  if (nextStation) return { seq: nextSeq, name: nextStation.name };
  return { seq: idx + 1, name: '已到终点' };
}

function fmtStation(seq, name) {
  if (!name) return '';
  if (seq && seq > 0) return `${seq}: ${name}`;
  return name;
}

function escapeHtml(s) {
  if (s == null) return '';
  return String(s).replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}
function fmt(ms) {
  const d = new Date(ms);
  const p = n => String(n).padStart(2, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

let map = null, mapInitialized = false;
let lineLayer, stationLayer, vehicleLayer;
let lastStationId = "", vehicles = [];
let currentLineId = "", currentLineName = "", currentDirection = 1;
let stationsCache = {};
let timer = null;

function showView(id) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.getElementById(id).classList.add('active');
}
function goHome() { stopAuto(); window.location.hash = '#/'; }

async function loadLines(q = "") {
  const listEl = document.getElementById('lines-list');
  listEl.innerHTML = '<div class="empty">加载中…</div>';
  try {
    const r = await fetch(`/api/lines?q=${encodeURIComponent(q)}`);
    const data = await r.json();
    if (data.error) throw new Error(data.error);
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="empty">没有匹配的线路</div>';
      return;
    }
    listEl.innerHTML = items.map(it => {
      const up = `${it.first_sx_station || '-'} → ${it.last_sx_station || '-'}`;
      const dn = `${it.first_xx_station || '-'} → ${it.last_xx_station || '-'}`;
      const times = `首班 ${it.first_sx_time || '-'} · 末班 ${it.last_sx_time || '-'} · 票价 ${it.price || '-'} 元`;
      return `
        <div class="line-item" data-id="${escapeHtml(it.id)}" data-name="${escapeHtml(it.name)}">
          <div class="line-name">${escapeHtml(it.name)}</div>
          <div class="line-meta">
            <div class="route">上行: ${escapeHtml(up)}</div>
            <div class="route">下行: ${escapeHtml(dn)}</div>
            <div class="times">${escapeHtml(times)}</div>
          </div>
        </div>`;
    }).join('');
  } catch (e) {
    listEl.innerHTML = `<div class="error-box">加载失败: ${escapeHtml(e.message)}</div>`;
  }
}

document.getElementById('lines-list').addEventListener('click', e => {
  const item = e.target.closest('.line-item');
  if (!item) return;
  goToLine(item.dataset.id, item.dataset.name);
});

let searchTimer = null;
function onSearch() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    loadLines(document.getElementById('search-input').value.trim());
  }, 300);
}
document.getElementById('search-input').addEventListener('input', onSearch);

function goToLine(lineId, lineName) {
  window.location.hash = `#/line/${lineId}?name=${encodeURIComponent(lineName)}`;
}

function parseHash() {
  const h = window.location.hash || '#/';
  const m = h.match(/^#\/line\/(\d+)(?:\?name=(.+))?$/);
  if (m) {
    return { view: 'detail', lineId: m[1],
             lineName: m[2] ? decodeURIComponent(m[2]) : '' };
  }
  return { view: 'home' };
}

async function handleRoute() {
  const route = parseHash();
  if (route.view === 'home') {
    showView('home-view');
    stopAuto();
    loadLines(document.getElementById('search-input').value.trim());
  } else if (route.view === 'detail') {
    showView('detail-view');
    currentLineId = route.lineId;
    currentLineName = route.lineName || `线路 ${route.lineId}`;
    currentDirection = 1;
    document.getElementById('detail-title').textContent = currentLineName;
    document.getElementById('direction-select').value = '1';
    await initDetail();
  }
}
window.addEventListener('hashchange', handleRoute);

async function initDetail() {
  if (!mapInitialized) {
    map = L.map('map', {
      zoomControl: true, attributionControl: false,
    }).setView([27.755, 112.02], 13);
    L.tileLayer(
      'https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}',
      { subdomains: ['1', '2', '3', '4'], maxZoom: 18, minZoom: 3 }
    ).addTo(map);
    lineLayer = L.layerGroup().addTo(map);
    stationLayer = L.layerGroup().addTo(map);
    vehicleLayer = L.layerGroup().addTo(map);
    mapInitialized = true;
    window.addEventListener('resize', () => {
      if (map) setTimeout(() => map.invalidateSize(), 150);
    });
    window.addEventListener('orientationchange', () => {
      if (map) setTimeout(() => map.invalidateSize(), 300);
    });
  } else {
    lineLayer.clearLayers();
    stationLayer.clearLayers();
    vehicleLayer.clearLayers();
  }

  stationsCache = {};
  stationsBySeq = {};
  vehicles = [];
  document.getElementById('detail-meta').textContent = '加载中…';
  document.getElementById('vehicles-panel').innerHTML = '<div class="empty">加载中…</div>';

  await new Promise(r => setTimeout(r, 100));
  if (map) map.invalidateSize();

  try {
    await Promise.all([loadStations(1), loadStations(2)]);
    updateDirectionSelect();
    applyDirection(currentDirection);
    startAuto();
  } catch (e) {
    document.getElementById('vehicles-panel').innerHTML =
      `<div class="error-box">加载失败: ${escapeHtml(e.message)}</div>`;
    document.getElementById('detail-meta').textContent = '加载失败';
  }
}

async function loadStations(type) {
  const r = await fetch(`/api/line/${currentLineId}/stations?type=${type}`);
  const data = await r.json();
  if (data.error) throw new Error(data.error);
  const points = data.points || [];
  const mapping = {};
  points.forEach(p => mapping[p.seq] = p);
  stationsCache[type] = {
    points, mapping,
    last_station_id: data.last_station_id || "",
  };
}

function updateDirectionSelect() {
  const sel = document.getElementById('direction-select');
  [1, 2].forEach(type => {
    const cache = stationsCache[type];
    if (!cache || !cache.points.length) return;
    const sorted = [...cache.points].sort((a, b) => a.seq - b.seq);
    const opt = sel.querySelector(`option[value="${type}"]`);
    if (opt) opt.textContent = `${sorted[0].name} → ${sorted[sorted.length-1].name}`;
  });
}

function applyDirection(type) {
  currentDirection = type;
  const cache = stationsCache[type];
  if (!cache) return;
  stationsBySeq = cache.mapping;
  lastStationId = cache.last_station_id;
  drawRoute(cache.points);
  refreshVehicles();
}

function onDirectionChange() {
  const val = parseInt(document.getElementById('direction-select').value);
  if (val === currentDirection) return;
  applyDirection(val);
}

function drawRoute(points) {
  if (!points || !points.length) return;
  const sorted = [...points].sort((a, b) => a.seq - b.seq);
  const coords = sorted.map(p => wgs84ToGcj02(p.lat, p.lon));
  if (map) map.invalidateSize();

  lineLayer.clearLayers();
  L.polyline(coords, { color: '#1677ff', weight: 4, opacity: 0.65 }).addTo(lineLayer);

  stationLayer.clearLayers();
  const lastSeq = sorted[sorted.length - 1].seq;
  sorted.forEach(p => {
    const [lat, lng] = wgs84ToGcj02(p.lat, p.lon);
    const isEndpoint = p.seq === 1 || p.seq === lastSeq;
    L.circleMarker([lat, lng], {
      radius: isEndpoint ? 6 : 4, color: '#1677ff',
      fillColor: isEndpoint ? '#1677ff' : '#fff',
      fillOpacity: 1, weight: 2,
    })
      .bindTooltip(fmtStation(p.seq, p.name),
                   { direction: 'top', className: 'station-tooltip' })
      .addTo(stationLayer);
  });

  setTimeout(() => {
    if (map) map.fitBounds(L.latLngBounds(coords), { padding: [24, 24] });
  }, 50);
}

function vehicleIcon(vcode, angle, color) {
  const rot = angle || 0;
  const label = (vcode == null ? '' : String(vcode));
  const fillColor = color || '#ff4d4f';
  const W = 76, H = 50;
  const DOT = 28;
  const dotLeft = (W - DOT) / 2;

  const html = `
    <div style="position:relative;width:${W}px;height:${H}px;">
      <div style="position:absolute;left:${dotLeft}px;top:0;width:${DOT}px;height:${DOT}px;">
        <svg xmlns="http://www.w3.org/2000/svg" width="${DOT}" height="${DOT}" viewBox="0 0 28 28">
          <circle cx="14" cy="14" r="12" fill="${fillColor}" stroke="#fff" stroke-width="2.5"/>
          <g transform="rotate(${rot} 14 14)">
            <path d="M14 6 L17.5 13.5 L10.5 13.5 Z" fill="#fff"/>
          </g>
        </svg>
      </div>
      <div style="position:absolute;left:0;right:0;top:${DOT + 3}px;
                  display:flex;justify-content:center;">
        <span style="display:inline-block;max-width:${W}px;
                     padding:2px 6px;border-radius:4px;
                     background:${fillColor};color:#fff;
                     font-size:11px;font-weight:700;line-height:1.3;
                     white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
                     box-shadow:0 1px 3px rgba(0,0,0,.25);
                     border:1px solid rgba(255,255,255,.85);">
          ${escapeHtml(label)}
        </span>
      </div>
    </div>`;

  return L.divIcon({
    html,
    className: 'vehicle-marker',
    iconSize: [W, H],
    iconAnchor: [W / 2, DOT / 2],
    popupAnchor: [0, -DOT / 2],
  });
}

async function refreshVehicles() {
  if (!lastStationId) {
    document.getElementById('detail-meta').textContent = '无可用站点';
    return;
  }
  try {
    const r = await fetch(
      `/api/line/${currentLineId}/vehicles?last_station_id=${encodeURIComponent(lastStationId)}`);
    const data = await r.json();
    if (data.error) throw new Error(data.error);

    vehicles = data.items || [];
    const ts = data.fetched_at || Date.now();
    document.getElementById('detail-meta').textContent =
      `最近更新 ${fmt(ts)} · 在线 ${vehicles.length} 辆 · 站点 ${Object.keys(stationsBySeq).length} 个 · 方向 ${currentDirection}`;

    vehicleLayer.clearLayers();
    vehicles.forEach(v => {
      const lat = parseFloat(v.lat), lng = parseFloat(v.lon);
      if (isNaN(lat) || isNaN(lng)) return;
      const [glat, glng] = wgs84ToGcj02(lat, lng);
      const angle = parseFloat(v.angle) || 0;
      const speed = parseFloat(v.sp || 0);
      const idx = parseInt(v.idx, 10) || 0;
      const nextInfo = calcNextStation(idx);
      const vcode = v.vcode || v.vid || '';
      const color = vehicleColor(v);
      const nextStr = fmtStation(nextInfo.seq, nextInfo.name);

      L.marker([glat, glng], { icon: vehicleIcon(vcode, angle, color) })
        .bindPopup(
          `<div style="display:inline-block;padding:2px 8px;border-radius:10px;` +
          `background:${color};color:#fff;font-weight:700;font-size:13px;` +
          `margin-bottom:4px;">${escapeHtml(vcode)}</div><br>` +
          `下一站: ${escapeHtml(nextStr)}<br>` +
          `速度: ${speed.toFixed(0)} km/h`)
        .addTo(vehicleLayer);
    });

    renderVehicleList();
  } catch (e) {
    document.getElementById('vehicles-panel').innerHTML =
      `<div class="error-box">加载失败: ${escapeHtml(e.message)}</div>`;
    document.getElementById('detail-meta').textContent = '加载失败';
  }
}

function renderVehicleList() {
  const panel = document.getElementById('vehicles-panel');
  if (!vehicles.length) {
    panel.innerHTML = '<div class="empty">暂无车辆数据</div>';
    return;
  }
  const sorted = [...vehicles].sort((a, b) => {
    const ia = parseInt(a.idx, 10) || 0, ib = parseInt(b.idx, 10) || 0;
    return ia - ib;
  });
  panel.innerHTML = sorted.map(v => {
    const idx = parseInt(v.idx, 10) || 0;
    const nextInfo = calcNextStation(idx);
    const speed = parseFloat(v.sp || 0);
    const on = v.on;
    const statusText = on === '3' ? '非运营' : (speed === 0 ? '停靠中' : '行驶中');
    const statusCls = on === '3' ? 'gray' : 'green';
    const color = vehicleColor(v);
    const vcode = v.vcode || v.vid || '';
    const nextStr = fmtStation(nextInfo.seq, nextInfo.name);

    return `
      <div class="vehicle-card">
        <div class="vc-line">
          <span class="vcode-chip" style="background:${color};">${escapeHtml(vcode)}</span>
          <span class="badge ${statusCls}">${statusText}</span>
          <span class="vc-speed">${speed.toFixed(0)} km/h</span>
          <span class="vc-next">${escapeHtml(nextStr)}</span>
        </div>
      </div>`;
  }).join('');
}

function startAuto() {
  stopAuto();
  timer = setInterval(refreshVehicles, 10000);
}
function stopAuto() {
  if (timer) { clearInterval(timer); timer = null; }
}

handleRoute();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(HTML_PAGE)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
