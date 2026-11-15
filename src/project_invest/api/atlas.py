from datetime import datetime, timezone

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from project_invest.domain.instruments import Instrument, RESOLUTIONS
from project_invest.domain.models import ResearchJob
from project_invest.services.market_atlas import IngestionSpec


def install_atlas_routes(app, require_access):
    @app.get("/atlas", response_class=HTMLResponse)
    def atlas_page():
        return PAGE

    @app.get("/api/atlas/instruments")
    def instruments(request: Request):
        container = request.app.state.container
        crypto = request.app.state.market_atlas.instruments()
        existing = {item.instrument_id for item in crypto}
        for pair in ("BTC/USDT", "ETH/USDT", "SOL/USDT"):
            identity = f"BINANCE:SPOT:{pair}"
            if identity not in existing:
                crypto.append(Instrument(instrument_id=identity, asset_class="crypto_spot", venue="BINANCE",
                    native_symbol=pair.replace("/", ""), base_currency=pair.split("/")[0], quote_currency="USDT",
                    calendar="24/7", timezone="UTC", provider="binance_public_spot"))
        equities = [Instrument(instrument_id=f"NSE:EQUITY:{symbol}", asset_class="equity", venue="NSE",
                    native_symbol=symbol, base_currency=symbol.removesuffix(".NS"), quote_currency="INR",
                    calendar="NSE (holiday schedule unconfigured)", timezone="Asia/Kolkata", provider="yahoo",
                    resolutions=[container.settings.research_interval, container.settings.trading_interval])
                    for symbol in request.app.state.resolved_symbols if symbol.endswith(".NS")]
        return crypto + equities

    @app.get("/api/atlas/history")
    def history(request: Request, instrument: str, interval: str = "1h", limit: int = Query(1000, ge=1, le=10000)):
        if interval not in RESOLUTIONS:
            raise HTTPException(422, "Unsupported interval")
        atlas = request.app.state.market_atlas
        if instrument.startswith("NSE:EQUITY:"):
            symbol = instrument.removeprefix("NSE:EQUITY:")
            rows = request.app.state.container.storage.load_candles(symbol, interval, stage="processed")[-limit:]
            return {"instrument": instrument, "quote_currency": "INR", "state": "historical" if rows else "unavailable",
                    "bars": [{**row.model_dump(mode="json"), "open_time": row.timestamp.isoformat(), "available_at": None} for row in rows],
                    "warning": "Legacy equity data: session completion and holiday coverage are not certified. Excluded from cross-market studies."}
        bars = atlas.bars(instrument, interval, limit)
        latest = bars[-1].available_at if bars else None
        gaps = sum(max(0, int((b.open_time - a.open_time).total_seconds()) // RESOLUTIONS[interval] - 1)
                   for a, b in zip(bars, bars[1:]))
        return {"instrument": instrument, "state": "unavailable" if latest is None else
                ("stale" if (datetime.now(timezone.utc) - latest).total_seconds() > 2 * RESOLUTIONS[interval] else "fresh"),
                "bars": bars, "missing_intervals_between_bars": gaps,
                "warning": "Completed historical spot candles; freshness is not a live quote. Values remain in their native quote currency."}

    @app.get("/api/atlas/datasets/{fingerprint}")
    def dataset(request: Request, fingerprint: str):
        result = request.app.state.market_atlas.dataset(fingerprint)
        if result is None:
            raise HTTPException(404, "Dataset not found")
        return {"fingerprint": fingerprint, **result}

    @app.post("/api/atlas/ingest", status_code=202)
    def ingest(payload: IngestionSpec, request: Request):
        require_access(request)
        if request.app.state.job_executor is None:
            raise HTTPException(503, "Local job executor is disabled")
        job = ResearchJob(job_type="crypto_ingestion", purpose=f"Spot history: {payload.pair}",
                          experiment_config=payload.model_dump(mode="json"))
        request.app.state.container.storage.create_job(job)
        return job


PAGE = r'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Market Atlas · Project Invest</title>
<style>
:root{color-scheme:dark;font-family:system-ui;background:#0a101b;color:#dce6f5}body{max-width:1250px;margin:auto;padding:24px}
a{color:#7cd6c2}header,form,.controls{display:flex;gap:14px;align-items:center;flex-wrap:wrap}header{justify-content:space-between}
h1{font-size:26px}p,small{color:#9cabbe}section{border:1px solid #29374b;padding:20px;margin:20px 0;background:#101a29;border-radius:8px}
input,select,button{padding:10px;background:#15253a;color:inherit;border:1px solid #405169;border-radius:5px}button{cursor:pointer}button:disabled{opacity:.5}
label{display:grid;gap:6px;font-size:13px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13px}td,th{text-align:right;padding:9px;border-bottom:1px solid #29374b}td:first-child,th:first-child{text-align:left}
.scroll{overflow:auto;max-height:420px}svg{width:100%;height:220px}#message{white-space:pre-wrap}code{overflow-wrap:anywhere}
</style>
<header><div><small>ALPHA GRID / HISTORICAL MARKET DATA</small><h1>Market Atlas</h1></div><a href="/">Back to workstation</a></header>
<p>Inspect cached Indian equities and public cryptocurrency spot history. All timestamps below are UTC. Prices retain their quote currency.</p>
<section><div class="controls"><label>Asset class<select id="class"><option value="crypto_spot">Crypto spot</option><option value="equity">Indian equities</option></select></label>
<label>Instrument<select id="instrument"></select></label><label>Resolution<select id="interval"><option>1h</option><option>1d</option><option>4h</option><option>15m</option><option>5m</option><option>1m</option></select></label><button id="refresh">Read stored history</button></div>
<p id="metadata">Loading instrument registry…</p><svg id="chart" viewBox="0 0 1000 220" role="img" aria-label="Historical closing prices"></svg>
<div class="scroll"><table><thead><tr><th>Opened (UTC)</th><th>Available (UTC)</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead><tbody id="bars"></tbody></table></div></section>
<section><h2>Load public spot history</h2><p>Explicitly queues a bounded data request. Maximum 10,000 intervals. End is exclusive; only completed candles are stored. Refreshing this page does not download data.</p>
<form id="ingest"><label>Spot pair<input id="pair" value="BTC/USDT" required></label><label>Start (UTC)<input id="start" type="date" required></label><label>End (UTC)<input id="end" type="date" required></label>
<label>Operational token (API-only launch)<input id="token" type="password" autocomplete="off" placeholder="Local launcher signs in automatically"></label><button id="submit">Queue history</button></form>
<p id="message" role="status"></p><button id="jobs-refresh">Refresh job status</button><div id="jobs"></div></section>
<script>
const el=id=>document.getElementById(id);let instruments=[];
async function api(url,options={}){const r=await fetch(url,{...options,signal:AbortSignal.timeout(15000)});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));return data;}
function choices(){const selected=instruments.filter(x=>x.asset_class===el('class').value);el('instrument').replaceChildren(...selected.map(x=>new Option(x.instrument_id,x.instrument_id)));el('interval').value=el('class').value==='equity'?'1d':'1h';}
async function history(){el('refresh').disabled=true;try{const id=el('instrument').value;if(!id)throw Error('No instruments configured');const data=await api('/api/atlas/history?'+new URLSearchParams({instrument:id,interval:el('interval').value}));const info=instruments.find(x=>x.instrument_id===id);el('metadata').textContent=`${data.state} · ${data.bars.length} stored bars · ${info.quote_currency} · ${info.provider} · gaps: ${data.missing_intervals_between_bars??'unverified'}. ${data.warning}`;
el('bars').replaceChildren(...data.bars.slice(-200).reverse().map(b=>{const tr=document.createElement('tr');for(const value of [b.open_time,b.available_at??'unverified',b.open,b.high,b.low,b.close,b.volume]){const td=document.createElement('td');td.textContent=value;tr.append(td);}return tr;}));
el('chart').replaceChildren();const values=data.bars.map(x=>x.close);if(values.length>1){const min=Math.min(...values),max=Math.max(...values);const line=document.createElementNS('http://www.w3.org/2000/svg','polyline');line.setAttribute('points',values.map((v,i)=>`${i*1000/(values.length-1)},${200-(v-min)/(max-min||1)*180}`).join(' '));line.setAttribute('fill','none');line.setAttribute('stroke','#7cd6c2');line.setAttribute('stroke-width','2');el('chart').append(line);}
}catch(e){el('metadata').textContent='History unavailable: '+e.message;el('bars').replaceChildren();el('chart').replaceChildren();}finally{el('refresh').disabled=false;}}
async function jobs(){try{const data=await api('/api/jobs');el('jobs').replaceChildren(...data.jobs.filter(j=>j.job_type==='crypto_ingestion').map(j=>{const p=document.createElement('p');p.textContent=`${j.purpose} · ${j.status} · ${j.failure_reason??''}`;if(j.result_reference?.startsWith('atlas-dataset:')){const a=document.createElement('a');a.textContent=' Dataset manifest';a.href='/api/atlas/datasets/'+encodeURIComponent(j.result_reference.split(':')[1]);p.append(a);}return p;}));}catch(e){el('jobs').textContent=e.message;}}
el('class').onchange=()=>{choices();history();};el('instrument').onchange=history;el('interval').onchange=history;el('refresh').onclick=history;el('jobs-refresh').onclick=jobs;
el('ingest').onsubmit=async e=>{e.preventDefault();el('submit').disabled=true;try{const headers={'Content-Type':'application/json'};if(el('token').value)headers.Authorization='Bearer '+el('token').value;const j=await api('/api/atlas/ingest',{method:'POST',headers,body:JSON.stringify({pair:el('pair').value,interval:el('interval').value,start:el('start').value+'T00:00:00Z',end:el('end').value+'T00:00:00Z'})});el('message').textContent='Queued '+j.job_id+'. Use Refresh job status, then Read stored history when complete.';await jobs();}catch(e){el('message').textContent=e.message;}finally{el('submit').disabled=false;}};
const now=new Date();el('end').value=now.toISOString().slice(0,10);el('start').value=new Date(now-7*86400000).toISOString().slice(0,10);
(async()=>{try{instruments=await api('/api/atlas/instruments');choices();await history();await jobs();}catch(e){el('metadata').textContent='Registry unavailable: '+e.message;}})();
</script></html>'''
